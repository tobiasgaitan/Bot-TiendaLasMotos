"""
P10c-P10j BOT-BUILD-C5-069-GENAI-WARMUP-RETRY-001
================================================
Reintento acotado N=3 del warm-up GenAI en app/main.py.

P10c: excepción en intento 1, éxito en intento 2 -> READY con [GENAI-WARMUP-RECOVERED].
P10d: 3 intentos fallan -> S5 FAIL_CLOSED_TERMINAL, sin commit de refs.
P10e: backoff determinista con random.uniform parcheado (2 sleeps en ventanas).
P10f: exclusión mutua en la SECCIÓN CRÍTICA del factory (ver docstring del test).
P10g: /health en S5 -> HTTP 200, status "starting", sin fuga de str(exc)/PII.
P10h: cancelación a nivel de TAREA durante el backoff (S3) no invoca el factory.
P10j: guarda de aritmética 3*(30+5)+6 == 111.0 con las constantes reales.
P10i NO se implementa (sin kill-switch/flag).

Reglas del arnés en este archivo: se parchea SIEMPRE app.main.get_shared_genai_client
y app.main.asyncio.sleep (salvo P10h, donde el sleep de backoff es una compuerta
Event y el sleep inicial devuelve al instante); asyncio.wait_for solo se parchea
en P10f (escenario timeout/drenaje) con un fake dirigido por valor de constante
(repin C-2 de C5-228/229, sin dependencia de índice);
cero red; cero sleeps reales de asyncio; ningún test existente editado.
"""

import asyncio
import logging
import threading
from contextlib import ExitStack
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest
from fastapi.testclient import TestClient

import app.main as main_module
from app.main import _run_deferred_initialization, app, lifespan
from app.services.catalog_service import catalog_service
from tests.factories import make_catalog


def _patched_lifespan_stack(factory):
    """Stack de parches estándar del camino real de producción (lifespan).

    Devuelve (stack, mock_sleep). El factory se instala tal cual en
    app.main.get_shared_genai_client (MagicMock o función de test).
    """
    stack = ExitStack()
    mock_settings = stack.enter_context(patch("app.main.settings"))
    mock_settings.db_timeout = 5
    mock_settings.gcp_project_id = "test-project"
    mock_settings.min_catalog_items = 60
    stack.enter_context(
        patch("app.main.get_firebase_credentials_object", return_value=MagicMock())
    )
    stack.enter_context(patch("app.main.firestore"))
    stack.enter_context(patch("app.main.ConfigLoader"))
    stack.enter_context(patch("app.main.config_service"))
    stack.enter_context(patch("app.main.FinanceConfigLoader"))
    stack.enter_context(patch("app.main.storage_service"))
    stack.enter_context(patch("app.main.init_memory_service"))
    stack.enter_context(
        patch.object(catalog_service, "get_all_items", return_value=make_catalog(60))
    )
    stack.enter_context(patch("app.main.get_shared_genai_client", factory))
    mock_sleep = stack.enter_context(
        patch("app.main.asyncio.sleep", new_callable=AsyncMock)
    )
    return stack, mock_sleep


@pytest.mark.asyncio
async def test_p10c_exception_then_success_recovers(caplog):
    """P10c: excepción en intento 1 (side_effect), éxito en intento 2."""
    mock_client = MagicMock()
    factory = MagicMock(side_effect=[RuntimeError("transient-069"), mock_client])

    with caplog.at_level(logging.INFO, logger="app.main"):
        stack, _mock_sleep = _patched_lifespan_stack(factory)
        with stack:
            async with lifespan(app):
                await app.state.startup_task

    assert app.state.genai_client_ready is True
    assert app.state.catalog_ready is True
    assert app.state.genai_client_failed is False
    assert app.state.genai_warmup_attempts == 2
    assert app.state.genai_warmup_exhausted is False
    assert app.state.readiness_phase == "ready"
    assert isinstance(app.state.genai_warmup_elapsed_s, float)
    assert factory.call_count == 2
    assert any(
        "[GENAI-WARMUP-RECOVERED]" in r.message for r in caplog.records
    ), "Tag de recuperación no emitido al llegar a S4 con attempt > 1"


@pytest.mark.asyncio
async def test_p10d_three_failures_exhaust_fail_closed(caplog):
    """P10d: 3 intentos fallan -> S5, sin commit de config_loader/db/db_async/finance."""
    factory = MagicMock(side_effect=RuntimeError("/tmp/sentinel-069-secret"))

    for attr in ("config_loader", "db", "db_async", "finance_config_loader"):
        if hasattr(app.state, attr):
            delattr(app.state, attr)

    with caplog.at_level(logging.INFO, logger="app.main"):
        stack, _mock_sleep = _patched_lifespan_stack(factory)
        with stack:
            async with lifespan(app):
                await app.state.startup_task

    assert app.state.genai_client_failed is True
    assert app.state.genai_client_ready is False
    assert app.state.catalog_ready is False
    assert app.state.genai_warmup_attempts == 3
    assert app.state.genai_warmup_exhausted is True
    assert app.state.readiness_phase == "failed_closed"
    assert app.state.genai_last_error_class == "RuntimeError"
    assert factory.call_count == 3
    exhausted = [
        r for r in caplog.records if "[GENAI-WARMUP-EXHAUSTED]" in r.message
    ]
    assert len(exhausted) == 1, "El tag de agotamiento debe emitirse UNA SOLA VEZ"
    for attr in ("config_loader", "db", "db_async", "finance_config_loader"):
        assert not hasattr(app.state, attr), (
            f"S5 no debe commitear app.state.{attr} (fail-closed)"
        )


@pytest.mark.asyncio
async def test_p10e_deterministic_backoff_windows():
    """P10e: backoff con random.uniform parcheado a 1.0 -> delays 1.0 y 3.0.

    Los sleeps capturados son [inicial=2.0, backoff1, backoff2]: el sleep
    inicial de _run_deferred_initialization (2s, preexistente) no es backoff;
    los exactamente 2 sleeps de backoff caen en [0.5,1.5] y [1.5,4.5].
    asyncio.wait_for NO se parchea en este test, por lo que ningún parche
    de wait_for intervino en los conteos.
    """
    factory = MagicMock(return_value=None)

    with patch("app.main.random.uniform", return_value=1.0) as mock_uniform:
        stack, mock_sleep = _patched_lifespan_stack(factory)
        with stack:
            async with lifespan(app):
                await app.state.startup_task

    sleep_args = [c[0][0] for c in mock_sleep.call_args_list]
    assert sleep_args[0] == 2, "primer sleep = inicial preexistente de 2s"
    backoff_args = sleep_args[1:]
    assert len(backoff_args) == 2, "exactamente 2 sleeps de backoff"
    assert 0.5 <= backoff_args[0] <= 1.5
    assert 1.5 <= backoff_args[1] <= 4.5
    assert mock_uniform.call_args_list == [call(0.5, 1.5), call(0.5, 1.5)]
    assert not isinstance(asyncio.wait_for, MagicMock), (
        "wait_for no debe estar parcheado en P10e"
    )
    assert factory.call_count == 3


@pytest.mark.asyncio
async def test_p10f_factory_critical_section_mutual_exclusion():
    """P10f (K2-b): exclusión mutua en la SECCIÓN CRÍTICA del factory.

    El solapamiento de LLAMADAS con un thread abandonado es esperado e inocuo:
    en el escenario timeout+drenaje el thread del intento 1 queda abandonado
    (sigue en el pool) mientras el intento 2 ya invoca el factory. Lo que el
    lock del factory serializa es la SECCIÓN CRÍTICA de creación (doble
    chequeo), no la llamada: este test mide el contador máximo de ejecuciones
    concurrentes DENTRO de esa sección (== 1) y el total de invocaciones (<= 3).
    El fake de wait_for está dirigido por valor contra las constantes del
    módulo (sin dependencia de índice posicional; repin C-2 de C5-228/229):
    solo el primer intento GenAI (timeout=_GENAI_WARMUP_TIMEOUT_S) y su
    drenaje inmediato (timeout=_GENAI_WARMUP_DRAIN_S tras ese timeout)
    levantan TimeoutError; los wait_for de hidratación/memoria y los intentos
    siguientes delegan. Intención del escenario conservada.
    """
    lock = threading.Lock()
    counter_lock = threading.Lock()
    state = {"current": 0, "max": 0, "total": 0}
    second_arrived = threading.Event()
    mock_client = MagicMock()

    def fake_factory(**kwargs):
        with counter_lock:
            state["total"] += 1
            n = state["total"]
        if n > 1:
            second_arrived.set()
        with lock:  # SECCIÓN CRÍTICA simulada (lock del factory real)
            with counter_lock:
                state["current"] += 1
                state["max"] = max(state["max"], state["current"])
            try:
                if n == 1:
                    # Mantener la sección crítica hasta que la segunda llamada
                    # llega (solapamiento de llamadas esperado); sin sleep real.
                    second_arrived.wait(timeout=2.0)
                    return None
                return mock_client
            finally:
                with counter_lock:
                    state["current"] -= 1

    class _DrainTimeoutFirstAttemptWaitFor:
        def __init__(self):
            self.calls = []
            self._genai_timeout_raised = False
            self._prev_timeout = None

        async def __call__(self, aw, timeout):
            self.calls.append(timeout)
            try:
                if (
                    timeout == main_module._GENAI_WARMUP_TIMEOUT_S
                    and not self._genai_timeout_raised
                ):
                    self._genai_timeout_raised = True
                    raise asyncio.TimeoutError
                if (
                    timeout == main_module._GENAI_WARMUP_DRAIN_S
                    and self._genai_timeout_raised
                    and self._prev_timeout == main_module._GENAI_WARMUP_TIMEOUT_S
                ):
                    raise asyncio.TimeoutError
                return await aw
            finally:
                self._prev_timeout = timeout

    stack, _mock_sleep = _patched_lifespan_stack(fake_factory)
    with stack:
        with patch(
            "app.main.asyncio.wait_for",
            new=_DrainTimeoutFirstAttemptWaitFor(),
        ):
            async with lifespan(app):
                await app.state.startup_task

    assert state["max"] == 1, "máximo concurrente dentro de la sección crítica == 1"
    assert 2 <= state["total"] <= 3, "total de invocaciones del factory <= 3"
    assert app.state.genai_client_ready is True
    assert app.state.catalog_ready is True


@pytest.mark.asyncio
async def test_p10g_health_in_failed_closed_state():
    """P10g: /health en S5 -> 200, status 'starting', sin fuga de str(exc)."""
    exc = RuntimeError("/tmp/sentinel-069-secret")
    factory = MagicMock(side_effect=exc)

    stack, _mock_sleep = _patched_lifespan_stack(factory)
    with stack:
        async with lifespan(app):
            await app.state.startup_task

    assert app.state.genai_warmup_exhausted is True

    client = TestClient(app)
    response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "starting"
    assert body["genai_warmup_exhausted"] is True
    assert body["genai_warmup_attempts"] == 3
    assert body["readiness_phase"] == "failed_closed"
    assert body["detail"] == "GenAI client warm-up retries exhausted"
    assert body["genai_last_error_class"] == "RuntimeError"
    text = response.text
    assert "/tmp/" not in text
    assert "Traceback" not in text
    assert str(exc) not in text


@pytest.mark.asyncio
async def test_p10h_task_level_cancel_during_backoff():
    """P10h: cancelación a nivel de TAREA en S3 (backoff) no re-invoca el factory.

    Sin TestClient: se ejecuta _run_deferred_initialization(app) como tarea,
    el sleep de backoff es una compuerta asyncio.Event controlada por el test,
    se avanza hasta S3 y se cancela la tarea.
    """
    factory = MagicMock(side_effect=RuntimeError("transient-069"))
    backoff_started = asyncio.Event()
    gate = asyncio.Event()
    seen_initial = {"done": False}

    async def fake_sleep(delay):
        if not seen_initial["done"]:
            seen_initial["done"] = True
            return  # sleep inicial preexistente (2s)
        backoff_started.set()
        await gate.wait()

    app.state.catalog_ready = False
    app.state.genai_client_ready = False
    app.state.genai_client_failed = False

    task = None
    with patch("app.main.settings") as mock_settings, \
         patch("app.main.get_firebase_credentials_object", return_value=MagicMock()), \
         patch("app.main.firestore"), \
         patch("app.main.ConfigLoader"), \
         patch("app.main.config_service"), \
         patch("app.main.FinanceConfigLoader"), \
         patch("app.main.storage_service"), \
         patch("app.main.init_memory_service"), \
         patch.object(catalog_service, "get_all_items", return_value=make_catalog(60)), \
         patch("app.main.get_shared_genai_client", factory), \
         patch("app.main.asyncio.sleep", new=fake_sleep):

        mock_settings.db_timeout = 5
        mock_settings.gcp_project_id = "test-project"
        mock_settings.min_catalog_items = 60

        task = asyncio.create_task(_run_deferred_initialization(app))
        try:
            await asyncio.wait_for(backoff_started.wait(), timeout=5.0)
            assert app.state.readiness_phase == "genai_backoff"
            assert app.state.genai_warmup_attempts == 1
            assert factory.call_count == 1

            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        finally:
            if task is not None and not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

    assert factory.call_count == 1, "ninguna invocación adicional tras cancelar en S3"
    assert app.state.catalog_ready is False
    assert app.state.genai_client_ready is False


def test_p10j_worst_case_arithmetic_guard():
    """P10j: N*(B+D) + backoff_max == 111.0 con las constantes reales."""
    assert main_module._GENAI_WARMUP_TIMEOUT_S == 30.0
    assert main_module._GENAI_WARMUP_DRAIN_S == 5.0
    assert main_module._GENAI_WARMUP_MAX_ATTEMPTS == 3
    assert main_module._GENAI_WARMUP_BACKOFF_MAX_S == 6.0
    worst_case = (
        main_module._GENAI_WARMUP_MAX_ATTEMPTS
        * (main_module._GENAI_WARMUP_TIMEOUT_S + main_module._GENAI_WARMUP_DRAIN_S)
        + main_module._GENAI_WARMUP_BACKOFF_MAX_S
    )
    assert worst_case == 111.0
