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
# catálogo (init_task) NO está acotado y queda fuera de esta cota (I5 v2).
_GENAI_WARMUP_DRAIN_S = 5.0
_GENAI_WARMUP_MAX_ATTEMPTS = 3
_GENAI_WARMUP_BACKOFF_NOMINALS_S = (1.0, 3.0)
_GENAI_WARMUP_BACKOFF_MAX_S = 6.0
# La cota de 111.0s (3*(30+5)+6) asume disponibilidad del executor por defecto
# de asyncio.to_thread (min(32, cpu+4) hilos => >=5 incluso con 1 vCPU, holgado
# para 3 intentos); la saturación del pool estiraría el wall-clock por
# encolamiento.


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
      1. Firebase credentials (Secret Manager network call)
      2. Firestore sync + async clients (gRPC handshake)
      3. ConfigLoader singleton + load_all() (3x Firestore reads)
      4. CatalogService.initialize() with DI of ConfigLoader (Firestore stream + cache)
      5. FinanceConfigLoader (Firestore read)
      6. Catalog size validation (fail-fast guardrail)
    """
    await asyncio.sleep(2)
    app.state.readiness_phase = "catalog_hydrating"
    try:
        logger.info("⚡ [DEFERRED-INIT] Starting background initialization...")

        # Run all blocking network I/O in a thread to avoid blocking the event loop
        def _sync_initialization():
            """Synchronous initialization block — runs in asyncio.to_thread()."""
            logger.info("🔑 [DEFERRED-INIT] Obtaining Firebase credentials...")
            creds = get_firebase_credentials_object()

            logger.info("🔗 [DEFERRED-INIT] Creating Firestore clients...")
            db_sync = firestore.Client(
                project=settings.gcp_project_id,
                credentials=creds
            )
            db_async_client = firestore.AsyncClient(
                project=settings.gcp_project_id,
                credentials=creds
            )

            logger.info("☁️  [DEFERRED-INIT] Initializing Storage Service...")
            storage_service.initialize(creds)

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

            return creds, db_sync, db_async_client, config_loader_inst, finance_config

        # [BOT-BUILD-CATALOG-READY-RACE-205]
        # Execute all blocking network I/O in a thread with a soft budget and a
        # commit barrier. The thread is shielded from asyncio.wait_for cancellation
        # so that, if the first timeout fires, the orchestrator can still await its
        # natural completion and atomically commit the app.state. This prevents the
        # zombie state where the catalog singleton is hydrated (count>=min) but
        # app.state.catalog_ready remains False.
        init_task = asyncio.create_task(asyncio.to_thread(_sync_initialization))
        try:
            creds, db_obj, db_async_obj, config_loader_obj, finance_config_obj = await asyncio.wait_for(
                asyncio.shield(init_task),
                timeout=float(settings.db_timeout)
            )
        except asyncio.TimeoutError:
            logger.warning(
                f"⚠️ [DEFERRED-INIT-TIMEOUT] Background initialization exceeded the first "
                f"timeout of {settings.db_timeout}s. Awaiting natural completion to preserve "
                f"the atomic commit barrier. The webhook handler will continue rejecting "
                f"with HTTP 503 until the commit completes."
            )
            try:
                creds, db_obj, db_async_obj, config_loader_obj, finance_config_obj = await init_task
            except asyncio.CancelledError:
                raise
            except Exception as timeout_completion_error:
                logger.exception(
                    f"❌ [DEFERRED-INIT-TIMEOUT-FAIL] Background initialization failed after "
                    f"timeout: {timeout_completion_error}. catalog_ready remains False."
                )
                return

        # Memory service initialization (async-native, runs on event loop)
        try:
            init_memory_service(db_async_obj)
        except Exception as mem_error:
            logger.error(f"❌ [DEFERRED-INIT] Failed to initialize Memory Service: {str(mem_error)}", exc_info=True)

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
        app.state.catalog_ready = True
        app.state.readiness_phase = "ready"
        logger.info(
            f"✅ [DEFERRED-INIT-SUCCESS] Background initialization completed. "
            f"{catalog_items_count} catalog items loaded. catalog_ready=True."
        )

    except asyncio.CancelledError:
        logger.warning(
            "⚠️ [DEFERRED-INIT-CANCEL] Deferred initialization cancelled."
        )
        raise
    except Exception as e:
        logger.exception(
            f"❌ [DEFERRED-INIT-CRITICAL] Unhandled exception during background "
            f"initialization: {e}. catalog_ready remains False."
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
