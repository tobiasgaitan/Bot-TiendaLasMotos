"""
Tienda Las Motos - FastAPI Application
Main application entry point with startup/shutdown lifecycle management.

[BOT-BACKEND-BUGFIX-CONTAINER-CRASH-188]
WHY: All heavy network initialization (Firestore gRPC, Secret Manager, catalog hydration)
is deferred to a background task launched from the lifespan handler. This guarantees
Uvicorn opens the socket on port 8080 IMMEDIATELY, satisfying the TCP startup probe
of Cloud Run before any network I/O completes.
"""

import logging
import asyncio
import sys
import time
import random
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse

from app.core.config import settings

# --- LAZY PROXIES FOR TEST MOCKING COMPATIBILITY ---
class LazyProxy:
    def __init__(self, import_path: str, name: str):
        self._import_path = import_path
        self._name = name
        self._instance = None

    def _get_instance(self):
        if self._instance is None:
            import importlib
            module = importlib.import_module(self._import_path)
            try:
                self._instance = getattr(module, self._name)
            except AttributeError:
                # [BOT-BUILD-CATALOG-READY-RACE-205]
                # Namespace packages (e.g. google.cloud.firestore) are not exposed as
                # attributes of the parent package until explicitly imported. Fall back
                # to importing the fully qualified submodule path so the proxy works
                # reliably across threads and cold-start conditions.
                self._instance = importlib.import_module(f"{self._import_path}.{self._name}")
        return self._instance

    def __getattr__(self, name):
        return getattr(self._get_instance(), name)

    def __call__(self, *args, **kwargs):
        return self._get_instance()(*args, **kwargs)

    def __bool__(self):
        return bool(self._get_instance())

firestore = LazyProxy("google.cloud", "firestore")
get_firebase_credentials_object = LazyProxy("app.core.security", "get_firebase_credentials_object")
ConfigLoader = LazyProxy("app.core.config_loader", "ConfigLoader")
config_service = LazyProxy("app.services.config_service", "config_service")
FinanceConfigLoader = LazyProxy("app.services.config_loader", "FinanceConfigLoader")
storage_service = LazyProxy("app.services.storage_service", "storage_service")
catalog_service = LazyProxy("app.services.catalog_service", "catalog_service")
init_memory_service = LazyProxy("app.services.memory_service", "init_memory_service")
get_shared_genai_client = LazyProxy("app.services.genai_client_service", "get_shared_genai_client")

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)

# [BOT-BUILD-GENAI-SINGLETON-050-R3 / R12a]
# WHY: El warm-up asíncrono del cliente GenAI tiene un timeout único. Centralizarlo
# evita números mágicos duplicados y mantiene los tests sincronizados por construcción.
_GENAI_WARMUP_TIMEOUT_S = 30.0
# [BOT-BUILD-C5-069-GENAI-WARMUP-RETRY-001]
# WHY: Reintento acotado (N=3) ante fallo transitorio de construcción del cliente
# GenAI compartido. B=30.0s por intento (inmutable), D=5.0s de drenaje acotado tras
# timeout, backoff nominal 1s/3s con jitter multiplicativo completo (máx. 6.0s).
# Peor caso de la FRANJA DEL CICLO GENAI: 3*(30+5)+6 = 111.0s. El prefijo del
# catálogo queda acotado por el deadline de hidratación de C5-228 (ver abajo).
_GENAI_WARMUP_DRAIN_S = 5.0
_GENAI_WARMUP_MAX_ATTEMPTS = 3
_GENAI_WARMUP_BACKOFF_NOMINALS_S = (1.0, 3.0)
_GENAI_WARMUP_BACKOFF_MAX_S = 6.0

# [BOT-BUILD-C5-228-229-INIT-RESILIENCE-001]
# WHY: La hidratación de arranque (credenciales, clientes, storage, config y
# catálogo) se recuperaba en etapas A/B/C con clientes reutilizados bajo un
# deadline global duro de 60s (+1s de epsilon de scheduling = 61s en la
# aritmética de presupuesto). Cada etapa: timeout/intento + drenaje acotado,
# N=3, backoff nominal 1s/3s con jitter clampado al deadline restante. Un
# intento que no termina en timeout+drenaje es hung: terminal inmediato sin
# reintento, con la excepción de la tarea abandonada consumida por callback.
_HYDRATION_BUDGET_S = 60.0
_HYDRATION_EPSILON_S = 1.0
_STAGE_A_TIMEOUT_S = 8.0
_STAGE_A_DRAIN_S = 2.0
_STAGE_A_MAX_ATTEMPTS = 3
_STAGE_B_TIMEOUT_S = 6.0
_STAGE_B_DRAIN_S = 2.0
_STAGE_B_MAX_ATTEMPTS = 3
_STAGE_C_TIMEOUT_S = 12.0
_STAGE_C_DRAIN_S = 2.0
_STAGE_C_MAX_ATTEMPTS = 3
_HYDRATION_BACKOFF_NOMINALS_S = (1.0, 3.0)
# Memoria: offload a hilo con cota de 5s, no fatal (defensa en profundidad;
# init_memory_service es O(1) hoy, sin I/O).
_MEMORY_INIT_TIMEOUT_S = 5.0
# Presupuesto total de arranque (pinneado por test H6):
# 2 (delay inicial) + 61 (hidratación 60+1) + 5 (memoria) + 111 (GenAI) + 1
# (commit/overhead) = 180.0s, con 60s de margen frente al probe TCP por
# defecto de Cloud Run (240s).
_STARTUP_INITIAL_DELAY_S = 2.0
_STARTUP_MEMORY_BUDGET_S = 5.0
_STARTUP_COMMIT_OVERHEAD_S = 1.0
_STARTUP_WORST_CASE_S = 180.0
_CLOUD_RUN_TCP_PROBE_BUDGET_S = 240.0
# La cota de 111.0s (3*(30+5)+6) asume disponibilidad del executor por defecto
# de asyncio.to_thread (min(32, cpu+4) hilos => >=5 incluso con 1 vCPU, holgado
# para 3 intentos); la saturación del pool estiraría el wall-clock por
# encolamiento.


# [BOT-BUILD-C5-228-229-INIT-RESILIENCE-001] Clasificación de errores de
# hidratación: retryable solo si es transitorio; el resto es terminal
# inmediato. RuntimeError es retryable porque incluye el guard de alias de
# CatalogService, que puede enmascarar un fallo de red.
_HYDRATION_TERMINAL_ERROR_NAMES = frozenset({
    "PermissionDenied", "Unauthenticated", "NotFound", "InvalidArgument",
    "TypeError", "AttributeError", "ValueError",
})
_HYDRATION_RETRYABLE_ERROR_NAMES = frozenset({
    "ServiceUnavailable", "DeadlineExceeded", "Aborted", "ResourceExhausted",
    "InternalServerError", "BadGateway", "GatewayTimeout",
})


class _HydrationFailure(Exception):
    """Fallo terminal de una etapa de hidratación (sin str(e) en el mensaje)."""

    def __init__(self, *, stage_id, error_class, attempts, hung=False, budget_exhausted=False):
        super().__init__(stage_id)
        self.stage_id = stage_id
        self.error_class = error_class
        self.attempts = attempts
        self.hung = hung
        self.budget_exhausted = budget_exhausted


def _is_retryable_hydration_error(exc) -> bool:
    if isinstance(exc, (asyncio.TimeoutError, ConnectionError, OSError)):
        return True
    name = type(exc).__name__
    if name in _HYDRATION_TERMINAL_ERROR_NAMES:
        return False
    if name in _HYDRATION_RETRYABLE_ERROR_NAMES:
        return True
    code = getattr(exc, "code", None)
    if isinstance(code, int) and (code == 429 or code >= 500):
        return True
    response = getattr(exc, "response", None)
    status_code = getattr(response, "status_code", None) if response is not None else None
    if isinstance(status_code, int) and (status_code == 429 or status_code >= 500):
        return True
    return isinstance(exc, RuntimeError)


def _consume_abandoned_hydration_task(_task, _stage_id="hydration"):
    if _task.cancelled():
        return
    try:
        _exc = _task.exception()
    except asyncio.CancelledError:
        return
    if _exc is not None:
        logger.warning(
            "⚠️ [HYDRATION-ABANDONED] Abandoned hydration task failed late "
            f"(stage={_stage_id}, error_class={type(_exc).__name__}); result consumed."
        )


async def _run_hydration_stage(*, stage_id, fn, timeout_s, drain_s, max_attempts, deadline_monotonic):
    """Ejecuta una etapa bloqueante en hilo con timeout+drenaje acotados.

    Devuelve (resultado, intentos). Lanza _HydrationFailure en terminal:
    intentos agotados, error no retryable, intento hung (sin terminar en
    timeout+drenaje) o presupuesto restante insuficiente para el backoff.
    CancelledError siempre se propaga, consumiendo la tarea abandonada.
    """
    last_exc = None
    attempts = 0
    for attempt in range(1, int(max_attempts) + 1):
        remaining = deadline_monotonic - time.monotonic()
        if remaining <= 0:
            raise _HydrationFailure(
                stage_id=stage_id,
                error_class=type(last_exc).__name__ if last_exc is not None else "TimeoutError",
                attempts=attempts,
                budget_exhausted=True,
            )
        attempts = attempt
        last_exc = None
        eff_timeout = min(float(timeout_s), remaining)
        task = asyncio.create_task(asyncio.to_thread(fn))

        def _consume(_t, _s=stage_id):
            _consume_abandoned_hydration_task(_t, _s)

        try:
            try:
                return await asyncio.wait_for(asyncio.shield(task), timeout=eff_timeout), attempts
            except asyncio.TimeoutError:
                remaining_after = deadline_monotonic - time.monotonic()
                eff_drain = min(float(drain_s), remaining_after) if remaining_after > 0 else 0.0
                if eff_drain <= 0:
                    task.add_done_callback(_consume)
                    raise _HydrationFailure(
                        stage_id=stage_id, error_class="TimeoutError",
                        attempts=attempts, hung=True,
                    )
                try:
                    return await asyncio.wait_for(asyncio.shield(task), timeout=eff_drain), attempts
                except asyncio.TimeoutError:
                    task.add_done_callback(_consume)
                    raise _HydrationFailure(
                        stage_id=stage_id, error_class="TimeoutError",
                        attempts=attempts, hung=True,
                    )
                except asyncio.CancelledError:
                    task.add_done_callback(_consume)
                    raise
                except Exception as drain_exc:
                    last_exc = drain_exc
        except asyncio.CancelledError:
            task.add_done_callback(_consume)
            raise
        except _HydrationFailure:
            raise
        except Exception as exc:
            last_exc = exc

        if last_exc is None:
            raise _HydrationFailure(
                stage_id=stage_id, error_class="RuntimeError", attempts=attempts,
            )
        if attempt >= int(max_attempts) or not _is_retryable_hydration_error(last_exc):
            raise _HydrationFailure(
                stage_id=stage_id,
                error_class=type(last_exc).__name__,
                attempts=attempts,
            )
        nominals = _HYDRATION_BACKOFF_NOMINALS_S
        nominal = nominals[min(attempt - 1, len(nominals) - 1)]
        delay = nominal * random.uniform(0.5, 1.5)
        remaining_retry = deadline_monotonic - time.monotonic()
        if delay > remaining_retry:
            raise _HydrationFailure(
                stage_id=stage_id,
                error_class=type(last_exc).__name__,
                attempts=attempts,
                budget_exhausted=True,
            )
        logger.warning(
            f"⚠️ [HYDRATION-RETRY] stage={stage_id} attempt={attempt} "
            f"max_attempts={max_attempts} error_class={type(last_exc).__name__} "
            f"delay_s={delay:.3f}"
        )
        await asyncio.sleep(delay)
    raise _HydrationFailure(
        stage_id=stage_id,
        error_class=type(last_exc).__name__ if last_exc is not None else "RuntimeError",
        attempts=attempts,
    )


# [BOT-BACKEND-BUGFIX-CONTAINER-CRASH-188]
# WHY: Module-level initialization of Firestore/Secret Manager was executing
# network calls during Python's import system (before Uvicorn could bind the port).
# ALL heavy initialization is now deferred to the lifespan background task below.
# No network calls occur at import time.


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Application lifespan manager.
    
    [BOT-BACKEND-BUGFIX-CONTAINER-CRASH-188]
    WHY: Heavy initialization (Firestore, catalog hydration, config loading) runs
    in a background task launched via asyncio.create_task(). The lifespan yields
    immediately, allowing Uvicorn to bind port 8080 and satisfy the Cloud Run
    TCP startup probe. The webhook handler's catalog_ready guard (whatsapp.py L362-388)
    rejects requests with HTTP 503 until hydration completes.
    """
    # Startup
    logger.info("🚀 Starting Auteco Las Motos Backend...")
    app.state.catalog_ready = False
    app.state.genai_client_ready = False
    app.state.genai_client_failed = False
    # [BOT-BUILD-C5-069-GENAI-WARMUP-RETRY-001] Estado observable del ciclo GenAI.
    app.state.readiness_phase = "catalog_hydrating"
    app.state.genai_warmup_attempts = 0
    app.state.genai_warmup_exhausted = False
    app.state.genai_last_error_class = None
    app.state.genai_warmup_elapsed_s = 0.0
    # [BOT-BUILD-C5-228-229-INIT-RESILIENCE-001] Estado observable de la
    # hidratación por etapas (telemetría; no forma parte de la barrera I2).
    app.state.hydration_failed = False
    app.state.hydration_stage = None
    app.state.hydration_attempts = 0
    app.state.hydration_last_error_class = None
    app.state.hydration_elapsed_s = 0.0
    app.state.startup_terminal = False
    app.state.memory_service_ready = False

    # [BOT-BUILD-DEUDA-OTEL-03-06] Telemetry status report (zero I/O, non-blocking).
    from app.utils.observability import LANGFUSE_ENABLED
    if LANGFUSE_ENABLED:
        logger.info(f"🔭 Telemetry: ACTIVE (host={settings.langfuse_host})")
    else:
        logger.info("🔭 Telemetry: DISABLED (missing LANGFUSE_* credentials, export silenced)")

    # [BOT-BUILD-DEADLINE-BUDGET-023] Capturar el timestamp de arranque de la
    # instancia para la política de deadline frío/caliente.
    from app.core.deadline_policy import set_instance_started_monotonic
    set_instance_started_monotonic(time.monotonic())

    # WHY: Launch heavy init in background so Uvicorn can open port 8080 immediately.
    # The startup_task is stored in app.state for test awaiting (test_startup_lock.py).
    # [Incidente H-A · HA-2] Camino único de inicialización: la antigua rama inline
    # de modo de pruebas (mocks + fallback DummyConfigLoader) fue erradicada. Los tests
    # ejercitan este mismo camino de producción con servicios mockeados (fixtures de conftest.py).
    app.state.startup_task = asyncio.create_task(
        _run_deferred_initialization(app)
    )

    yield
    
    # Shutdown
    logger.info("👋 Shutting down Auteco Las Motos Backend...")
    # [BOT-BUILD-C5-069-GENAI-WARMUP-RETRY-001] Cancelación en shutdown: si la
    # tarea de inicialización no terminó, cancelarla y consumirla. No se cancela
    # el thread shielded del factory (sigue en el pool hasta terminar).
    _startup_task = getattr(app.state, "startup_task", None)
    if _startup_task is not None and not _startup_task.done():
        logger.warning(
            "⚠️ [DEFERRED-INIT-CANCEL] Cancelling deferred initialization on shutdown."
        )
        _startup_task.cancel()
        try:
            await _startup_task
        except asyncio.CancelledError:
            pass
    from app.services.memory_service import memory_service
    if memory_service:
        await memory_service.shutdown()
    else:
        logger.warning("⚠️ MemoryService not initialized, skipping shutdown flush.")

    # WHY sys.modules: audit_service performs BigQuery network I/O at import time.
    # A direct import here would trigger that I/O during shutdown if the module was
    # never loaded. Flushing only makes sense when the module (and its tracked
    # tasks) already exists. (Zero-Silent-Failures / CLI Readiness exception.)
    audit_module = sys.modules.get("app.services.audit_service")
    if audit_module is not None:
        await audit_module.audit_service.shutdown()
    else:
        logger.info("ℹ️ AuditService module never loaded, skipping audit flush.")

    # [BOT-BUILD-DEUDA-OTEL-03-06] Conditional Langfuse flush on shutdown.
    # WHY sys.modules: avoids triggering the langfuse import during shutdown if the
    # observability module was never loaded. Flush is best-effort and timeout-bounded
    # so it never blocks container teardown in Cloud Run.
    observability_module = sys.modules.get("app.utils.observability")
    if observability_module is not None and getattr(observability_module, "LANGFUSE_ENABLED", False):
        try:
            from langfuse import get_client
            await asyncio.wait_for(asyncio.to_thread(get_client().flush), timeout=5.0)
            logger.info("🔭 [LANGFUSE] Telemetry buffer flushed successfully.")
        except asyncio.TimeoutError:
            logger.warning("⏱️ [LANGFUSE] Telemetry flush timed out (5s); continuing shutdown.")
        except Exception:
            logger.exception("❌ [LANGFUSE] Unexpected error flushing telemetry buffer; continuing shutdown.")
    else:
        logger.info("ℹ️ Telemetry disabled or observability module never loaded, skipping Langfuse flush.")


async def _run_deferred_initialization(app: FastAPI) -> None:
    """
    [BOT-BACKEND-BUGFIX-CONTAINER-CRASH-188]
    Background task that performs all heavy network initialization AFTER Uvicorn
    has bound port 8080. This function runs in a background asyncio task launched
    from the lifespan handler.
    
    WHY this is safe:
    - The webhook handler in whatsapp.py (L362-388) checks app.state.catalog_ready
      and rejects requests with HTTP 503 until this task completes.
      - The /health endpoint returns status "starting" while this runs.
      - All Firestore/Secret Manager calls that previously blocked the import
        are now isolated here.
      
      Sequence (preserves the exact initialization order from the former module-level block):
      Stage A: Firestore sync/async clients por ADC (BOT-IAM-ADC-MIGRATION-001;
               sin lectura de FIREBASE_CREDENTIALS; stage-id sin cambios).
      Stage B: Storage service por ADC.
      Stage C: ConfigService, ConfigLoader.load_all(), CatalogService with DI,
               FinanceConfigLoader construction (no I/O).
      Stage D: Memory service, offloaded to a thread with a bounded wait (non-fatal).
      Stage E: Shared GenAI client warm-up (bounded retry, C5-069).
      Stage F: Atomic app.state commit; catalog size guard stays in whatsapp.py.
    """
    await asyncio.sleep(_STARTUP_INITIAL_DELAY_S)
    app.state.readiness_phase = "catalog_hydrating"
    _hydration_cycle_start = time.monotonic()
    _hydration_deadline = _hydration_cycle_start + float(_HYDRATION_BUDGET_S)
    _hydration_attempts_total = 0

    def _mark_hydration_failed_closed(stage_id, error_class, attempts_total):
        app.state.hydration_failed = True
        app.state.readiness_phase = "failed_closed"
        app.state.hydration_stage = stage_id
        app.state.hydration_attempts = int(attempts_total)
        app.state.hydration_last_error_class = error_class
        app.state.hydration_elapsed_s = time.monotonic() - _hydration_cycle_start
        app.state.startup_terminal = True

    try:
        logger.info("⚡ [DEFERRED-INIT] Starting background initialization...")

        # [BOT-BUILD-C5-228-229-INIT-RESILIENCE-001] Etapas A/B/C con clientes
        # reutilizados (I7): nunca se reintenta el bundle completo. Cada etapa
        # corre en asyncio.to_thread con timeout+drenaje clampados al deadline
        # global de hidratación; un intento hung es terminal inmediato (I4).
        # [BOT-IAM-ADC-MIGRATION-001] Clientes por ADC: sin credenciales de
        # Secret Manager (FIREBASE_CREDENTIALS ya no se lee en el arranque).
        # El stage-id "credentials_clients" se conserva para no romper tests
        # ni las claves observables de /health.
        def _stage_a_ops():
            logger.info("🔗 [DEFERRED-INIT] Creating Firestore clients (ADC)...")
            db_sync = firestore.Client(
                project=settings.gcp_project_id
            )
            db_async_client = firestore.AsyncClient(
                project=settings.gcp_project_id
            )
            return db_sync, db_async_client

        def _stage_b_ops():
            logger.info("☁️  [DEFERRED-INIT] Initializing Storage Service (ADC)...")
            storage_service.initialize()

        def _stage_c_ops(db_sync):
            logger.info("⚡ [DEFERRED-INIT] Initializing Config Service...")
            config_service.initialize(db_sync)

            logger.info("📋 [DEFERRED-INIT] Loading dynamic configurations (load_all)...")
            config_loader_inst = ConfigLoader(db_sync)
            config_loader_inst.load_all()

            logger.info("🏍️  [DEFERRED-INIT] Initializing Catalog Service with DI...")
            # WHY: config_loader is passed as an injected dependency (post-hydration)
            # to eliminate the race condition in CatalogService.load_catalog() where
            # ConfigLoader() was called without `db`, silently producing empty aliases.
            catalog_service.initialize(db_sync, config_loader_inst)

            logger.info("💰 [DEFERRED-INIT] Loading Financial Configuration...")
            finance_config = FinanceConfigLoader(db_sync)
            return config_loader_inst, finance_config

        app.state.hydration_stage = "credentials_clients"
        try:
            (db_obj, db_async_obj), _stage_a_attempts = await _run_hydration_stage(
                stage_id="credentials_clients",
                fn=_stage_a_ops,
                timeout_s=float(_STAGE_A_TIMEOUT_S),
                drain_s=float(_STAGE_A_DRAIN_S),
                max_attempts=int(_STAGE_A_MAX_ATTEMPTS),
                deadline_monotonic=_hydration_deadline,
            )
        except _HydrationFailure as _stage_a_failure:
            _hydration_attempts_total += _stage_a_failure.attempts
            _mark_hydration_failed_closed(
                "credentials_clients", _stage_a_failure.error_class, _hydration_attempts_total,
            )
            logger.error(
                f"❌ [HYDRATION-FAILED-TERMINAL] stage=credentials_clients "
                f"error_class={_stage_a_failure.error_class} attempts={_hydration_attempts_total} "
                f"hung={_stage_a_failure.hung} budget_exhausted={_stage_a_failure.budget_exhausted} "
                f"elapsed_s={app.state.hydration_elapsed_s:.3f}; catalog_ready remains False."
            )
            return
        _hydration_attempts_total += _stage_a_attempts
        app.state.hydration_attempts = _hydration_attempts_total
        if _stage_a_attempts > 1:
            logger.info(
                f"✅ [HYDRATION-RECOVERED] stage=credentials_clients "
                f"attempts={_stage_a_attempts}; result adopted, no instance restart."
            )

        app.state.hydration_stage = "storage"
        try:
            _stage_b_result, _stage_b_attempts = await _run_hydration_stage(
                stage_id="storage",
                fn=_stage_b_ops,
                timeout_s=float(_STAGE_B_TIMEOUT_S),
                drain_s=float(_STAGE_B_DRAIN_S),
                max_attempts=int(_STAGE_B_MAX_ATTEMPTS),
                deadline_monotonic=_hydration_deadline,
            )
        except _HydrationFailure as _stage_b_failure:
            _hydration_attempts_total += _stage_b_failure.attempts
            _mark_hydration_failed_closed(
                "storage", _stage_b_failure.error_class, _hydration_attempts_total,
            )
            logger.error(
                f"❌ [HYDRATION-FAILED-TERMINAL] stage=storage "
                f"error_class={_stage_b_failure.error_class} attempts={_hydration_attempts_total} "
                f"hung={_stage_b_failure.hung} budget_exhausted={_stage_b_failure.budget_exhausted} "
                f"elapsed_s={app.state.hydration_elapsed_s:.3f}; catalog_ready remains False."
            )
            return
        _hydration_attempts_total += _stage_b_attempts
        app.state.hydration_attempts = _hydration_attempts_total
        if _stage_b_attempts > 1:
            logger.info(
                f"✅ [HYDRATION-RECOVERED] stage=storage "
                f"attempts={_stage_b_attempts}; result adopted, no instance restart."
            )

        app.state.hydration_stage = "config_catalog"
        try:
            (config_loader_obj, finance_config_obj), _stage_c_attempts = await _run_hydration_stage(
                stage_id="config_catalog",
                fn=lambda: _stage_c_ops(db_obj),
                timeout_s=float(_STAGE_C_TIMEOUT_S),
                drain_s=float(_STAGE_C_DRAIN_S),
                max_attempts=int(_STAGE_C_MAX_ATTEMPTS),
                deadline_monotonic=_hydration_deadline,
            )
        except _HydrationFailure as _stage_c_failure:
            _hydration_attempts_total += _stage_c_failure.attempts
            _mark_hydration_failed_closed(
                "config_catalog", _stage_c_failure.error_class, _hydration_attempts_total,
            )
            logger.error(
                f"❌ [HYDRATION-FAILED-TERMINAL] stage=config_catalog "
                f"error_class={_stage_c_failure.error_class} attempts={_hydration_attempts_total} "
                f"hung={_stage_c_failure.hung} budget_exhausted={_stage_c_failure.budget_exhausted} "
                f"elapsed_s={app.state.hydration_elapsed_s:.3f}; catalog_ready remains False."
            )
            return
        _hydration_attempts_total += _stage_c_attempts
        app.state.hydration_attempts = _hydration_attempts_total
        app.state.hydration_elapsed_s = time.monotonic() - _hydration_cycle_start
        if _stage_c_attempts > 1:
            logger.info(
                f"✅ [HYDRATION-RECOVERED] stage=config_catalog "
                f"attempts={_stage_c_attempts}; result adopted, no instance restart."
            )

        # Stage D: memoria fuera del event loop con cota de 5s, no fatal.
        # init_memory_service es hoy una asignación O(1) sin I/O; el offload es
        # defensa en profundidad (C5-229 acotado a MEDIUM), no corrección de un
        # bloqueo activo.
        app.state.hydration_stage = "memory"
        _memory_task = asyncio.create_task(asyncio.to_thread(init_memory_service, db_async_obj))
        try:
            await asyncio.wait_for(
                asyncio.shield(_memory_task), timeout=float(_MEMORY_INIT_TIMEOUT_S),
            )
            app.state.memory_service_ready = True
            logger.info("✅ [DEFERRED-INIT] Memory Service initialized.")
        except asyncio.TimeoutError:
            _memory_task.add_done_callback(
                lambda _t: _consume_abandoned_hydration_task(_t, "memory")
            )
            app.state.memory_service_ready = False
            logger.warning(
                "⚠️ [DEFERRED-INIT] Memory Service initialization timed out "
                f"(error_class=TimeoutError, timeout_s={_MEMORY_INIT_TIMEOUT_S}); continuing (non-fatal)."
            )
        except asyncio.CancelledError:
            _memory_task.add_done_callback(
                lambda _t: _consume_abandoned_hydration_task(_t, "memory")
            )
            raise
        except Exception as mem_error:
            app.state.memory_service_ready = False
            logger.error(
                f"❌ [DEFERRED-INIT] Failed to initialize Memory Service "
                f"(error_class={type(mem_error).__name__}); continuing (non-fatal)."
            )
        app.state.hydration_stage = "genai"

        # [BOT-BUILD-GENAI-SINGLETON-050-R2] Warm-up shared GenAI client.
        # Fail-closed: if the shared client cannot be created, keep catalog_ready=False
        # so the existing webhook guard in app/routers/whatsapp.py rejects with HTTP 503.
        # [BOT-BUILD-C5-069-GENAI-WARMUP-RETRY-001] Reintento acotado N=3.
        # I1 Fail-closed: catalog_ready=True SOLO después de genai_client_ready=True
        # y nunca con cliente None. I2/I3: cada intento consulta el fast-path
        # del cache del factory; a nivel de llamada no hay exclusión mutua
        # (el intento N+1 puede arrancar con el thread de N en vuelo). La garantía de
        # exclusión mutua se formula a nivel de SECCIÓN CRÍTICA del factory (su
        # lock serializa la creación con doble chequeo): el solapamiento de
        # llamadas con un thread abandonado es esperado e inocuo, y un éxito
        # tardío se adopta por fast-path en el siguiente intento, deteniendo la
        # cadena. I4: prohibido invalidar ningún cache en producción.
        # I10: toda tarea abandonada tiene su resultado consumido (callback).
        def _consume_abandoned_genai_task(_task):
            if _task.cancelled():
                return
            _exc = _task.exception()
            if _exc is not None:
                logger.warning(
                    "⚠️ [GENAI-WARMUP-RETRY] Abandoned GenAI warm-up task failed late "
                    f"(error_class={type(_exc).__name__}); result consumed."
                )

        _genai_cycle_start = time.monotonic()
        app.state.genai_warmup_attempts = 0
        app.state.genai_warmup_exhausted = False
        app.state.genai_last_error_class = None
        genai_client = None
        _last_error_class = None
        _successful_attempt = 0

        logger.info("🧠 [DEFERRED-INIT] Warming up shared GenAI client...")
        for _attempt in range(1, _GENAI_WARMUP_MAX_ATTEMPTS + 1):
            app.state.readiness_phase = "genai_warming"
            app.state.genai_warmup_attempts = _attempt
            _attempt_error_class = None
            genai_task = asyncio.create_task(
                asyncio.to_thread(
                    get_shared_genai_client,
                    vertexai=True,
                    project="tiendalasmotos",
                    location="us-central1",
                )
            )
            try:
                try:
                    genai_client = await asyncio.wait_for(
                        asyncio.shield(genai_task), timeout=_GENAI_WARMUP_TIMEOUT_S
                    )
                except asyncio.TimeoutError:
                    logger.warning(
                        "⚠️ [DEFERRED-INIT-TIMEOUT] GenAI warm-up exceeded 30s. "
                        "Awaiting bounded drain; the thread will be abandoned if it does not finish in time."
                    )
                    try:
                        genai_client = await asyncio.wait_for(
                            asyncio.shield(genai_task), timeout=_GENAI_WARMUP_DRAIN_S
                        )
                    except asyncio.TimeoutError:
                        _elapsed = time.monotonic() - _genai_cycle_start
                        logger.warning(
                            f"⚠️ [GENAI-WARMUP-DRAIN-TIMEOUT] GenAI warm-up drain exhausted "
                            f"(attempt={_attempt}, drain_budget_s={_GENAI_WARMUP_DRAIN_S}, "
                            f"elapsed_s={_elapsed:.3f})"
                        )
                        _attempt_error_class = "TimeoutError"
                        genai_task.add_done_callback(_consume_abandoned_genai_task)
                        genai_client = None
                    except asyncio.CancelledError:
                        genai_task.add_done_callback(_consume_abandoned_genai_task)
                        raise
                    except Exception as timeout_completion_error:
                        logger.exception(
                            f"❌ [DEFERRED-INIT-TIMEOUT-FAIL] GenAI warm-up failed after timeout: "
                            f"{timeout_completion_error}. catalog_ready remains False."
                        )
                        _attempt_error_class = type(timeout_completion_error).__name__
                        genai_client = None
                except asyncio.CancelledError:
                    genai_task.add_done_callback(_consume_abandoned_genai_task)
                    raise
                except Exception as genai_error:
                    logger.exception(
                        f"❌ [DEFERRED-INIT-CRITICAL] Failed to warm up shared GenAI client: {genai_error}. "
                        "catalog_ready remains False; webhook will reject with HTTP 503."
                    )
                    _attempt_error_class = type(genai_error).__name__
                    genai_client = None
            except asyncio.CancelledError:
                raise

            if genai_client is not None:
                _successful_attempt = _attempt
                break

            if _attempt_error_class is None:
                _attempt_error_class = "NoneType"
                logger.error(
                    "❌ [DEFERRED-INIT-CRITICAL] Shared GenAI client unavailable (factory returned None). "
                    "catalog_ready remains False; webhook will reject with HTTP 503."
                )

            _last_error_class = _attempt_error_class
            app.state.genai_last_error_class = _attempt_error_class
            app.state.genai_warmup_elapsed_s = time.monotonic() - _genai_cycle_start

            if _attempt < _GENAI_WARMUP_MAX_ATTEMPTS:
                _nominal = _GENAI_WARMUP_BACKOFF_NOMINALS_S[_attempt - 1]
                _delay = _nominal * random.uniform(0.5, 1.5)
                app.state.readiness_phase = "genai_backoff"
                logger.warning(
                    f"⚠️ [GENAI-WARMUP-RETRY] GenAI warm-up attempt failed "
                    f"(attempt={_attempt}, max_attempts={_GENAI_WARMUP_MAX_ATTEMPTS}, "
                    f"error_class={_attempt_error_class}, delay_s={_delay:.3f})"
                )
                await asyncio.sleep(_delay)

        app.state.genai_warmup_elapsed_s = time.monotonic() - _genai_cycle_start

        if genai_client is None:
            # S5 FAIL_CLOSED_TERMINAL: sin commit de refs, sin catalog_ready.
            app.state.genai_client_failed = True
            app.state.genai_warmup_exhausted = True
            app.state.readiness_phase = "failed_closed"
            app.state.hydration_stage = "genai"
            app.state.startup_terminal = True
            logger.error(
                f"❌ [GENAI-WARMUP-EXHAUSTED] GenAI warm-up retries exhausted "
                f"(attempts={app.state.genai_warmup_attempts}, "
                f"last_error_class={_last_error_class}, "
                f"elapsed_s={app.state.genai_warmup_elapsed_s:.3f})"
            )
            return

        # S4 READY (I1): genai_client_ready=True ANTES que catalog_ready=True.
        app.state.genai_client_ready = True
        logger.info("✅ [DEFERRED-INIT] Shared GenAI client ready.")
        if _successful_attempt > 1:
            logger.info(
                f"✅ [GENAI-WARMUP-RECOVERED] GenAI warm-up recovered "
                f"(attempt={_successful_attempt}, "
                f"elapsed_s={app.state.genai_warmup_elapsed_s:.3f})"
            )

        # Atomic commit: all references and catalog_ready flag are flipped together.
        app.state.config_loader = config_loader_obj
        app.state.db = db_obj
        app.state.db_async = db_async_obj
        app.state.finance_config_loader = finance_config_obj

        # [BOT-INFRA-BUGFIX-HEALTH-PORT-BINDING-192]
        # WHY: Hard size check (>= 60) is moved EXCLUSIVELY to app/routers/whatsapp.py
        # to avoid blocking the /health endpoint or preventing container startup.
        catalog_items_count = len(catalog_service.get_all_items())
        app.state.hydration_stage = "done"
        app.state.catalog_ready = True
        app.state.readiness_phase = "ready"
        logger.info(
            f"✅ [DEFERRED-INIT-SUCCESS] Background initialization completed. "
            f"{catalog_items_count} catalog items loaded. catalog_ready=True. "
            f"hydration_attempts={_hydration_attempts_total} "
            f"hydration_elapsed_s={app.state.hydration_elapsed_s:.3f}."
        )

    except asyncio.CancelledError:
        logger.warning(
            "⚠️ [DEFERRED-INIT-CANCEL] Deferred initialization cancelled."
        )
        raise
    except Exception as e:
        _terminal_stage = getattr(app.state, "hydration_stage", None) or "credentials_clients"
        _mark_hydration_failed_closed(
            _terminal_stage, type(e).__name__, _hydration_attempts_total,
        )
        logger.error(
            f"❌ [HYDRATION-FAILED-TERMINAL] Unhandled exception during background "
            f"initialization (stage={_terminal_stage}, "
            f"error_class={type(e).__name__}, attempts={_hydration_attempts_total}, "
            f"elapsed_s={app.state.hydration_elapsed_s:.3f}). catalog_ready remains False."
        )


# Create FastAPI application
app = FastAPI(
    title="Auteco Las Motos - WhatsApp Bot API",
    description="Backend API for motorcycle sales automation via WhatsApp",
    version="1.0.0",
    lifespan=lifespan
)


# ============================================================================
# CORS CONFIGURATION (BOT-FIX-902)
# ============================================================================
# Explicit origin whitelist for Admin Panel and local development.
# WHY NOT "*": CORS spec prohibits wildcard origins with allow_credentials=True.
# Using "*" with credentials causes browsers to block the response with 403.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://tiendalasmotos-beta.web.app",
        "https://tiendalasmotos.com",
        "http://localhost:3000",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ============================================================================
# ROUTER INCLUSION
# ============================================================================
# Include routers — deferred imports within routers handle their own deps
from app.routers import whatsapp, admin
app.include_router(whatsapp.router)
app.include_router(admin.router, prefix="/api/admin", tags=["Admin"])


@app.get("/health")
def health_check():
    """
    Health check endpoint for Cloud Run.
    
    [BOT-BACKEND-BUGFIX-CONTAINER-CRASH-188]
    [BOT-INFRA-BUGFIX-HEALTH-PORT-BINDING-192]
    WHY: Always returns HTTP 200 to satisfy the TCP startup probe.
    If the catalog is not yet fully hydrated, it returns 'starting' with a progress detail
    immediately and synchronously, avoiding any external service or storage calls.
    Once ready, it reports 'healthy' with the version and status info.
    """
    catalog_ready = getattr(app.state, "catalog_ready", False)
    genai_client_ready = getattr(app.state, "genai_client_ready", False)
    genai_client_failed = getattr(app.state, "genai_client_failed", False)
    # [BOT-BUILD-C5-069-GENAI-WARMUP-RETRY-001] Claves aditivas (K4 verificado: ningún
    # test/consumidor compara el conjunto exacto de claves de /health).
    # genai_last_error_class solo lleva type(e).__name__ (I8), nunca str(e).
    genai_warmup_exhausted = getattr(app.state, "genai_warmup_exhausted", False)
    if hasattr(app.state, "readiness_phase"):
        readiness_phase = getattr(app.state, "readiness_phase")
    elif genai_warmup_exhausted:
        readiness_phase = "failed_closed"
    elif catalog_ready and genai_client_ready:
        readiness_phase = "ready"
    else:
        readiness_phase = "catalog_hydrating"
    genai_warmup_attempts = getattr(app.state, "genai_warmup_attempts", 0)
    genai_last_error_class = getattr(app.state, "genai_last_error_class", None)
    genai_warmup_elapsed_s = getattr(app.state, "genai_warmup_elapsed_s", 0.0)
    # [BOT-BUILD-C5-228-229-INIT-RESILIENCE-001] Claves aditivas de hidratación.
    # hydration_last_error_class solo lleva type(e).__name__, nunca str(e).
    hydration_failed = getattr(app.state, "hydration_failed", False)
    hydration_stage = getattr(app.state, "hydration_stage", None)
    hydration_attempts = getattr(app.state, "hydration_attempts", 0)
    hydration_last_error_class = getattr(app.state, "hydration_last_error_class", None)
    hydration_elapsed_s = getattr(app.state, "hydration_elapsed_s", 0.0)
    hydration_budget_s = float(_HYDRATION_BUDGET_S)
    startup_budget_s = float(_STARTUP_WORST_CASE_S)
    startup_terminal = bool(
        getattr(app.state, "startup_terminal", False)
        or hydration_failed
        or genai_warmup_exhausted
        or genai_client_failed
    )
    memory_service_ready = getattr(app.state, "memory_service_ready", False)
    if not catalog_ready or not genai_client_ready:
        if genai_warmup_exhausted:
            detail = "GenAI client warm-up retries exhausted"
        elif genai_client_failed:
            detail = "GenAI client initialization failed"
        else:
            detail = "Catalog initialization in progress"
        return {
            "status": "starting",
            "detail": detail,
            "catalog_ready": catalog_ready,
            "genai_client_ready": genai_client_ready,
            "genai_client_failed": genai_client_failed,
            "readiness_phase": readiness_phase,
            "genai_warmup_attempts": genai_warmup_attempts,
            "genai_warmup_exhausted": genai_warmup_exhausted,
            "genai_last_error_class": genai_last_error_class,
            "genai_warmup_elapsed_s": genai_warmup_elapsed_s,
            "hydration_failed": hydration_failed,
            "hydration_stage": hydration_stage,
            "hydration_attempts": hydration_attempts,
            "hydration_last_error_class": hydration_last_error_class,
            "hydration_elapsed_s": hydration_elapsed_s,
            "hydration_budget_s": hydration_budget_s,
            "startup_budget_s": startup_budget_s,
            "startup_terminal": startup_terminal,
            "memory_service_ready": memory_service_ready,
            "service": "Auteco Las Motos Backend",
            "v6_config": None
        }

    # Access config_loader from app state safely without raising AttributeError
    config_loader = getattr(app.state, "config_loader", None)
    
    v6_config = None
    if config_loader is not None:
        try:
            v6_config = {
                "juan_pablo_model": config_loader.get_juan_pablo_personality().get("model_version"),
                "routing_keywords_loaded": len(config_loader.get_routing_rules().get("financial_keywords", [])),
                "catalog_config_items": len(config_loader.get_catalog_config().get("items", []))
            }
        except Exception as e:
            logger.exception("❌ Error retrieving v6_config from config_loader in health check: %s", e)
    else:
        logger.info("ℹ️ app.state.config_loader not yet initialized (background init in progress)")

    catalog_items_count = 0
    try:
        from app.services.catalog_service import catalog_service
        catalog_items_count = len(catalog_service.get_all_items())
    except Exception as e:
        logger.exception("❌ Error retrieving catalog items in health check: %s", e)

    storage_bucket_name = None
    try:
        from app.services.storage_service import storage_service
        storage_bucket_name = storage_service.get_bucket_name()
    except Exception as e:
        logger.exception("❌ Error retrieving storage bucket name in health check: %s", e)

    return {
        "status": "healthy",
        "service": "Auteco Las Motos Backend",
        "version": "6.0.0",
        "catalog_items": catalog_items_count,
        "catalog_ready": catalog_ready,
        "genai_client_ready": genai_client_ready,
        "genai_client_failed": genai_client_failed,
        "readiness_phase": readiness_phase,
        "genai_warmup_attempts": genai_warmup_attempts,
        "genai_warmup_exhausted": genai_warmup_exhausted,
        "genai_last_error_class": genai_last_error_class,
        "genai_warmup_elapsed_s": genai_warmup_elapsed_s,
        "hydration_failed": hydration_failed,
        "hydration_stage": hydration_stage,
        "hydration_attempts": hydration_attempts,
        "hydration_last_error_class": hydration_last_error_class,
        "hydration_elapsed_s": hydration_elapsed_s,
        "hydration_budget_s": hydration_budget_s,
        "startup_budget_s": startup_budget_s,
        "startup_terminal": startup_terminal,
        "memory_service_ready": memory_service_ready,
        "storage_bucket": storage_bucket_name,
        "v6_config": v6_config
    }


@app.get("/robots.txt", response_class=PlainTextResponse)
async def robots_txt():
    """
    Robots.txt endpoint.
    
    Returns:
        Empty robots.txt response with 200 OK for balancer probe.
    """
    return ""


@app.get("/")
async def root():
    """
    Root endpoint.
    
    Returns:
        Welcome message
    """
    return {
        "message": "Auteco Las Motos - WhatsApp Bot API",
        "version": "6.0.0",
        "docs": "/docs"
    }
