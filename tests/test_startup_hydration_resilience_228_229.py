"""
BOT-BUILD-C5-228-229-INIT-RESILIENCE-001
========================================
Recuperación por etapas de la hidratación de arranque en app/main.py.

H1:  etapa A falla una vez (retryable) y luego éxito -> READY en la misma
     instancia, sin nuevo lifespan ([HYDRATION-RECOVERED]).
H2:  etapa C falla una vez y luego éxito -> sin recrear clientes Firestore.
H3:  los 3 intentos de C fallan -> terminal fail-closed observable, sin
     commit de app.state, GenAI no invocado.
H4:  wait_for simulado agota timeout+drenaje de la etapa C -> hung terminal,
     sin reintento (call_count == 1).
H4b: etapa real lenta con presupuesto de hidratación 0.5s -> terminal < 2s.
H4c: el backoff no cabe en el presupuesto restante -> terminal sin dormir
     ni reintentar.
H5:  /health en terminal de hidratación -> 200/starting/failed_closed con
     claves aditivas, sin fuga de str(exc).
H6:  guardia aritmética del presupuesto total (180.0 <= 240.0).
H7:  init_memory_service corre en hilo distinto del event loop, con cota.
H8:  short-circuit C-1 en whatsapp: sin catalog_ready no se ejecuta
     _ensure_services y se responde el mismo 503; con catalog_ready sí.

Nota de conteo: hydration_attempts es la suma acumulada de intentos de las
etapas A+B+C (definición normativa de la clave en /health). En H1 la etapa A
usa 2 intentos (evidencia: firestore.Client invocado 2 veces y log
[HYDRATION-RECOVERED] stage=credentials_clients attempts=2); el total tras
B=1 y C=1 es 4.
Adaptación BOT-IAM-ADC-MIGRATION-001: la etapa A ya no obtiene credenciales
de Secret Manager (FIREBASE_CREDENTIALS); el fallo transitorio de H1/H4c se
inyecta en la creación del cliente Firestore por ADC (misma intención:
recuperación por etapas sin recrear clientes) y H4b firma initialize() sin
argumentos. Los pins ADC (sin kwarg credentials; storage sin args) viven en H2.
"""

import asyncio
import logging
import threading
import time
from contextlib import ExitStack
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException, BackgroundTasks
from fastapi.testclient import TestClient

import app.main as main_module
from app.main import app, lifespan
from app.services.catalog_service import catalog_service
from tests.factories import make_catalog

_SENTINEL_SECRET = "/tmp/sentinel-228-secret"


def _hydration_stack(
    *,
    client_side_effect=None,
    config_side_effect=None,
    storage_side_effect=None,
    genai_factory=None,
    memory_new=None,
):
    stack = ExitStack()
    mocks = {}
    mock_settings = stack.enter_context(patch("app.main.settings"))
    mock_settings.db_timeout = 5
    mock_settings.gcp_project_id = "test-project"
    mock_settings.min_catalog_items = 60
    mocks["settings"] = mock_settings

    # [BOT-IAM-ADC-MIGRATION-001] Sin obtención de credenciales: el fallo
    # transitorio de la etapa A se inyecta en firestore.Client (ADC).
    mocks["firestore"] = stack.enter_context(patch("app.main.firestore"))
    if client_side_effect is not None:
        mocks["firestore"].Client.side_effect = client_side_effect

    mock_config_service = stack.enter_context(patch("app.main.config_service"))
    if config_side_effect is not None:
        mock_config_service.initialize.side_effect = config_side_effect
    mocks["config_service"] = mock_config_service

    mock_config_loader_inst = MagicMock()
    stack.enter_context(
        patch("app.main.ConfigLoader", return_value=mock_config_loader_inst)
    )
    mocks["config_loader_inst"] = mock_config_loader_inst
    stack.enter_context(patch("app.main.FinanceConfigLoader", return_value=MagicMock()))

    mock_storage = stack.enter_context(patch("app.main.storage_service"))
    if storage_side_effect is not None:
        mock_storage.initialize.side_effect = storage_side_effect
    mocks["storage_service"] = mock_storage

    if memory_new is not None:
        stack.enter_context(patch("app.main.init_memory_service", new=memory_new))
        mocks["init_memory_service"] = memory_new
    else:
        mocks["init_memory_service"] = stack.enter_context(
            patch("app.main.init_memory_service")
        )

    mocks["catalog_initialize"] = stack.enter_context(
        patch.object(catalog_service, "initialize")
    )
    stack.enter_context(
        patch.object(catalog_service, "get_all_items", return_value=make_catalog(60))
    )

    if genai_factory is None:
        genai_factory = MagicMock(return_value=MagicMock())
    mocks["genai_factory"] = stack.enter_context(
        patch("app.main.get_shared_genai_client", genai_factory)
    )

    mocks["sleep"] = stack.enter_context(
        patch("app.main.asyncio.sleep", new_callable=AsyncMock)
    )
    return stack, mocks


def _clear_committed_refs():
    for attr in ("config_loader", "db", "db_async", "finance_config_loader"):
        if hasattr(app.state, attr):
            delattr(app.state, attr)


@pytest.mark.asyncio
async def test_h1_stage_a_transient_failure_recovers_same_instance(caplog):
    """H1: A falla una vez con ConnectionError y luego éxito -> READY."""
    client_side_effect = [ConnectionError("transient-228"), MagicMock()]
    genai_factory = MagicMock(return_value=MagicMock())

    with caplog.at_level(logging.INFO, logger="app.main"):
        stack, mocks = _hydration_stack(
            client_side_effect=client_side_effect, genai_factory=genai_factory
        )
        with stack:
            async with lifespan(app):
                await app.state.startup_task

    assert app.state.catalog_ready is True
    assert app.state.readiness_phase == "ready"
    assert app.state.hydration_failed is False
    assert app.state.hydration_stage == "done"
    # Etapa A: 2 intentos (2 creaciones de cliente Firestore por ADC). Total A+B+C = 2+1+1.
    assert mocks["firestore"].Client.call_count == 2
    assert app.state.hydration_attempts == 4
    assert genai_factory.call_count == 1
    assert any(
        "[HYDRATION-RECOVERED] stage=credentials_clients" in r.message
        and "attempts=2" in r.message
        for r in caplog.records
    ), "Tag de recuperación de la etapa A no emitido"


@pytest.mark.asyncio
async def test_h2_stage_c_failure_recovers_without_recreating_clients():
    """H2: C falla una vez; los clientes Firestore se crean una sola vez."""
    config_side_effect = [ConnectionError("transient-228"), None]
    stack, mocks = _hydration_stack(config_side_effect=config_side_effect)
    with stack:
        async with lifespan(app):
            await app.state.startup_task

    assert app.state.catalog_ready is True
    assert app.state.readiness_phase == "ready"
    # Sin recreación de clientes: el reintento de C reutiliza db_sync de A.
    assert mocks["firestore"].Client.call_count == 1
    assert mocks["firestore"].AsyncClient.call_count == 1
    # [BOT-IAM-ADC-MIGRATION-001] Pins ADC: ningún cliente recibe kwarg
    # credentials explícitas y Storage se inicializa sin argumentos (ADC).
    for _call in mocks["firestore"].Client.call_args_list:
        assert "credentials" not in _call.kwargs
    for _call in mocks["firestore"].AsyncClient.call_args_list:
        assert "credentials" not in _call.kwargs
    mocks["storage_service"].initialize.assert_called_once_with()
    assert mocks["config_service"].initialize.call_count == 2
    db_sync = mocks["firestore"].Client.return_value
    for call in mocks["config_service"].initialize.call_args_list:
        assert call.args[0] is db_sync


@pytest.mark.asyncio
async def test_h3_stage_c_exhaustion_terminal_no_commit_no_genai(caplog):
    """H3: 3 intentos de C fallan -> terminal, sin commit, GenAI intacto."""
    genai_factory = MagicMock(return_value=MagicMock())
    _clear_committed_refs()

    with caplog.at_level(logging.INFO, logger="app.main"):
        stack, mocks = _hydration_stack(
            config_side_effect=RuntimeError(_SENTINEL_SECRET),
            genai_factory=genai_factory,
        )
        with stack:
            async with lifespan(app):
                await app.state.startup_task

    assert app.state.catalog_ready is False
    assert app.state.genai_client_ready is False
    assert app.state.readiness_phase == "failed_closed"
    assert app.state.hydration_failed is True
    assert app.state.hydration_stage == "config_catalog"
    assert app.state.hydration_last_error_class == "RuntimeError"
    assert app.state.startup_terminal is True
    # Total acumulado: A=1 + B=1 + C=3.
    assert app.state.hydration_attempts == 5
    assert mocks["config_service"].initialize.call_count == 3
    assert mocks["genai_factory"].call_count == 0
    assert any(
        "[HYDRATION-FAILED-TERMINAL] stage=config_catalog" in r.message
        for r in caplog.records
    )
    for attr in ("config_loader", "db", "db_async", "finance_config_loader"):
        assert not hasattr(app.state, attr), (
            f"el terminal de hidratación no debe commitear app.state.{attr}"
        )
    for record in caplog.records:
        assert _SENTINEL_SECRET not in record.message


@pytest.mark.asyncio
async def test_h4_simulated_timeout_plus_drain_hung_no_retry():
    """H4: timeout+drenaje simulados de C agotados -> hung, sin reintento."""
    stage_c_started = threading.Event()
    factory_calls = {"count": 0}

    def counting_config_init(_db):
        factory_calls["count"] += 1
        stage_c_started.set()

    class _StageCTimeoutDrainWaitFor:
        def __init__(self):
            self.raised_timeout = False
            self.prev_timeout = None

        async def __call__(self, aw, timeout):
            try:
                if (
                    timeout == main_module._STAGE_C_TIMEOUT_S
                    and not self.raised_timeout
                ):
                    self.raised_timeout = True
                    # Garantiza que el worker de la etapa C ya entró antes de
                    # declarar el timeout (call_count determinista).
                    await asyncio.to_thread(stage_c_started.wait, 2.0)
                    raise asyncio.TimeoutError
                if (
                    timeout == main_module._STAGE_C_DRAIN_S
                    and self.raised_timeout
                    and self.prev_timeout == main_module._STAGE_C_TIMEOUT_S
                ):
                    raise asyncio.TimeoutError
                return await aw
            finally:
                self.prev_timeout = timeout

    _clear_committed_refs()
    stack, mocks = _hydration_stack(config_side_effect=counting_config_init)
    with stack:
        with patch("app.main.asyncio.wait_for", new=_StageCTimeoutDrainWaitFor()):
            async with lifespan(app):
                await app.state.startup_task

    assert app.state.catalog_ready is False
    assert app.state.hydration_failed is True
    assert app.state.hydration_stage == "config_catalog"
    assert app.state.hydration_last_error_class == "TimeoutError"
    assert factory_calls["count"] == 1, "hung no debe reintentarse"
    assert mocks["config_service"].initialize.call_count == 1


@pytest.mark.asyncio
async def test_h4b_real_slow_stage_terminal_within_small_budget():
    """H4b: etapa B lenta real con presupuesto 0.5s -> terminal < 2s reales."""
    started = threading.Event()
    completed = threading.Event()

    def slow_storage():  # [BOT-IAM-ADC-MIGRATION-001] initialize() sin argumentos (ADC)
        started.set()
        try:
            time.sleep(1.0)
        finally:
            completed.set()

    _clear_committed_refs()
    stack, mocks = _hydration_stack(storage_side_effect=slow_storage)
    with stack:
        with patch.object(main_module, "_HYDRATION_BUDGET_S", 0.5):
            _t0 = time.monotonic()
            async with lifespan(app):
                await app.state.startup_task
            _elapsed = time.monotonic() - _t0

    assert _elapsed < 2.0
    assert app.state.catalog_ready is False
    assert app.state.hydration_failed is True
    assert app.state.hydration_stage == "storage"
    assert app.state.hydration_last_error_class == "TimeoutError"
    assert started.is_set()
    # Unir el hilo abandonado antes de cerrar el test (sin dejar zombies).
    assert await asyncio.to_thread(completed.wait, 2.0)


@pytest.mark.asyncio
async def test_h4c_backoff_does_not_fit_budget_no_second_attempt():
    """H4c: sin presupuesto para el backoff -> terminal sin segundo intento."""
    client_side_effect = ConnectionError("transient-228")
    _clear_committed_refs()
    stack, mocks = _hydration_stack(client_side_effect=client_side_effect)
    with stack:
        with patch.object(main_module, "_HYDRATION_BUDGET_S", 0.5), \
             patch.object(main_module, "_HYDRATION_BACKOFF_NOMINALS_S", (10.0, 10.0)), \
             patch("app.main.random.uniform", return_value=1.0):
            async with lifespan(app):
                await app.state.startup_task

    assert mocks["firestore"].Client.call_count == 1
    assert app.state.catalog_ready is False
    assert app.state.hydration_failed is True
    assert app.state.hydration_stage == "credentials_clients"
    assert app.state.hydration_last_error_class == "ConnectionError"
    # Solo el sleep inicial (2.0); el backoff jamás se durmió.
    sleep_args = [c.args[0] for c in mocks["sleep"].call_args_list]
    assert sleep_args == [2.0]


@pytest.mark.asyncio
async def test_h5_health_exposes_hydration_terminal_additive_keys():
    """H5: /health en terminal de hidratación, sin fuga de str(exc)."""
    _clear_committed_refs()
    stack, _mocks = _hydration_stack(
        config_side_effect=RuntimeError(_SENTINEL_SECRET)
    )
    with stack:
        async with lifespan(app):
            await app.state.startup_task

    assert app.state.hydration_failed is True

    response = TestClient(app).get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "starting"
    assert body["readiness_phase"] == "failed_closed"
    assert body["hydration_failed"] is True
    assert body["hydration_stage"] == "config_catalog"
    assert body["hydration_last_error_class"] == "RuntimeError"
    assert body["startup_terminal"] is True
    assert body["hydration_budget_s"] == 60.0
    assert body["startup_budget_s"] == 180.0
    assert body["catalog_ready"] is False
    assert _SENTINEL_SECRET not in response.text
    assert "Traceback" not in response.text


def test_h6_startup_budget_arithmetic_guard():
    """H6: 2 + 61 + 5 + 111 + 1 == 180.0 <= 240.0, constantes reales."""
    assert main_module._STAGE_A_TIMEOUT_S == 8.0
    assert main_module._STAGE_A_DRAIN_S == 2.0
    assert main_module._STAGE_A_MAX_ATTEMPTS == 3
    assert main_module._STAGE_B_TIMEOUT_S == 6.0
    assert main_module._STAGE_B_DRAIN_S == 2.0
    assert main_module._STAGE_B_MAX_ATTEMPTS == 3
    assert main_module._STAGE_C_TIMEOUT_S == 12.0
    assert main_module._STAGE_C_DRAIN_S == 2.0
    assert main_module._STAGE_C_MAX_ATTEMPTS == 3
    assert main_module._HYDRATION_BUDGET_S == 60.0
    assert main_module._HYDRATION_EPSILON_S == 1.0
    assert main_module._MEMORY_INIT_TIMEOUT_S == 5.0
    genai_worst = (
        main_module._GENAI_WARMUP_MAX_ATTEMPTS
        * (main_module._GENAI_WARMUP_TIMEOUT_S + main_module._GENAI_WARMUP_DRAIN_S)
        + main_module._GENAI_WARMUP_BACKOFF_MAX_S
    )
    assert genai_worst == 111.0
    total = (
        main_module._STARTUP_INITIAL_DELAY_S
        + (main_module._HYDRATION_BUDGET_S + main_module._HYDRATION_EPSILON_S)
        + main_module._STARTUP_MEMORY_BUDGET_S
        + genai_worst
        + main_module._STARTUP_COMMIT_OVERHEAD_S
    )
    assert total == 180.0
    assert main_module._STARTUP_WORST_CASE_S == 180.0
    assert total <= main_module._CLOUD_RUN_TCP_PROBE_BUDGET_S


@pytest.mark.asyncio
async def test_h7_memory_init_offloaded_and_time_bounded():
    """H7: memoria en hilo distinto del loop; timeout no bloquea el commit."""
    seen = {}

    def slow_memory_init(_db):
        seen["thread_ident"] = threading.get_ident()
        time.sleep(0.5)

    stack, _mocks = _hydration_stack(memory_new=slow_memory_init)
    with stack:
        with patch.object(main_module, "_MEMORY_INIT_TIMEOUT_S", 0.05):
            _t0 = time.monotonic()
            async with lifespan(app):
                await app.state.startup_task
            _elapsed = time.monotonic() - _t0

    assert seen["thread_ident"] != threading.main_thread().ident
    assert app.state.memory_service_ready is False
    # El commit no esperó los 0.5s del hilo de memoria (cota 0.05s aplicada).
    assert _elapsed < 0.4
    assert app.state.catalog_ready is True


def _make_webhook_request(*, catalog_ready, body_payload=None):
    request = MagicMock()
    payload = body_payload or b'{"object": "whatsapp_business_account", "entry": []}'

    async def _body():
        return payload

    request.body = _body
    request.headers = {}
    request.app.state.catalog_ready = catalog_ready
    return request


@pytest.mark.asyncio
async def test_h8_webhook_short_circuit_skips_ensure_services_when_not_ready():
    """H8 (webhook): sin catalog_ready, 503 sin _ensure_services; con ready, sí."""
    from app.routers.whatsapp import webhook_handler

    # --- catalog_ready=False: mismo 503, camino perezoso NO ejecutado ---
    request = _make_webhook_request(catalog_ready=False)
    with patch("app.routers.whatsapp.settings") as mock_settings, \
         patch.object(catalog_service, "get_all_items", return_value=[]), \
         patch("app.routers.whatsapp._ensure_services", new_callable=AsyncMock) as mock_ensure:
        mock_settings.min_catalog_items = 60
        mock_settings.whatsapp_app_secret = None
        with pytest.raises(HTTPException) as exc_info:
            await webhook_handler(request, BackgroundTasks())
    assert exc_info.value.status_code == 503
    assert "Catalog not fully loaded (0/60 items)" in exc_info.value.detail
    mock_ensure.assert_not_awaited()

    # --- catalog_ready=True: _ensure_services sí se await y no hay 503 ---
    request = _make_webhook_request(catalog_ready=True)
    with patch("app.routers.whatsapp.settings") as mock_settings, \
         patch.object(catalog_service, "get_all_items", return_value=make_catalog(60)), \
         patch("app.routers.whatsapp._ensure_services", new_callable=AsyncMock) as mock_ensure:
        mock_settings.min_catalog_items = 60
        mock_settings.whatsapp_app_secret = None
        result = await webhook_handler(request, BackgroundTasks())
    assert result["status"] == "ignored"
    mock_ensure.assert_awaited_once()


@pytest.mark.asyncio
async def test_h8_task_processor_short_circuit_skips_ensure_services_when_not_ready():
    """H8 (task_processor): sin catalog_ready, 503 sin _ensure_services."""
    from app.routers.whatsapp import task_processor

    request = MagicMock()
    request.headers = {"X-Task-Token": "secret_token"}

    async def _json():
        return {"object": "whatsapp_business_account", "entry": []}

    request.json = _json
    request.app.state.catalog_ready = False

    with patch("app.routers.whatsapp.settings") as mock_settings, \
         patch.object(catalog_service, "get_all_items", return_value=[]), \
         patch("app.routers.whatsapp._ensure_services", new_callable=AsyncMock) as mock_ensure:
        mock_settings.min_catalog_items = 60
        mock_settings.webhook_verify_token = "secret_token"
        with pytest.raises(HTTPException) as exc_info:
            await task_processor(request, BackgroundTasks())
    assert exc_info.value.status_code == 503
    assert "Catalog not fully loaded (0/60 items)" in exc_info.value.detail
    mock_ensure.assert_not_awaited()
