"""
[BOT-BUILD-PASO1-PRESENTATION-104] Contrato de PASO 1 antes del PASO 2 ciego.

Denominador aditivo: N1-N11 (+ N1b, techo de rebotes). El defecto que se ancla:
  - Un prospecto con moto canónica que mencionaba "crédito" en el primer
    mensaje saltaba directo al PASO 2 ciego (cuota + script de Habeas) sin
    haber recibido nunca el PASO 1 (saludo + presentación + imagen + precio +
    pregunta de cierre).

Contrato (Variante A):
  - Turno N: PASO 1 (imagen + precio + moto canónica). El egreso escribe el
    recibo `paso1_delivered_at` + `paso1_delivered_moto` (infraestructura,
    fail-open).
  - Turno N+1: recién entonces el PASO 2 ciego puede dispararse.
  - Exenciones: `habeas_data_accepted(_sent)` o nombre+ciudad (legacy) y la
    evidencia histórica (mensaje model con precio + "Ficha Tecnica" + moto)
    para prospectos pre-deploy.
  - Techo de rebotes: tras N bloqueos del mismo teléfono se degrada a la ruta
    legacy para no perder el lead.
  - Flag PASO1_GATE_ENABLED vía config_loader/env (default True).
"""

import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import app.routers.whatsapp as whatsapp_module
from app.core.exceptions import HabeasDataBypassInterrupt
from app.routers.whatsapp import _maybe_mark_paso1_delivered, _pipeline_egress
from app.services import paso1_gate
from app.services.ai_brain import CerebroIA
from app.services.memory_service import MemoryService

PHONE = "+573001112233"
MOTO = "TVS Raider 125"
OTHER_MOTO = "TVS Sport 100"
PRICE = "$9.999.000"
IMAGE = "![TVS Raider 125](https://img.test/raider125.png)"

PASO1_TEXT = (
    "¡Hola! Soy Juan Pablo, asesor de Tienda Las Motos. Qué gusto saludarte.\n"
    f"Ficha Tecnica: {MOTO}\n"
    f"💰 Precio: {PRICE}\n"
    f"{IMAGE}\n"
    "¿Con quién tengo el gusto?"
)

BLIND_TEXT = (
    "Si te interesa a crédito con la inicial de $650.000, las cuotas a 24 meses "
    "serían aproximadamente de $450.000 (incluye SOAT y Matrícula). "
    "*Nota: Este es un valor aproximado.*\n\n"
    "¿Me autorizas el tratamiento de tus datos personales? "
    "(Política: https://tiendalasmotos.com/politica-de-privacidad)"
)


# ──────────────────────────────────────────────────────────────────────
# Fixtures / helpers
# ──────────────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def _isolated_gate_state(monkeypatch):
    """Aisla el techo de rebotes y el flag entre pines."""
    paso1_gate.reset_paso1_gate_state()
    monkeypatch.delenv("PASO1_GATE_ENABLED", raising=False)
    monkeypatch.delenv("PASO1_GATE_MAX_BLOCKS", raising=False)
    yield
    paso1_gate.reset_paso1_gate_state()


def _prospect(**overrides):
    data = {
        "exists": True,
        "phone": PHONE,
        "moto_interest": MOTO,
        "forma_pago": "credito",
    }
    data.update(overrides)
    return data


def _receipt(moto=MOTO):
    return {
        "paso1_delivered_at": "2026-01-01T00:00:00Z",
        "paso1_delivered_moto": moto,
    }


def _history_with_paso1(moto=MOTO):
    return [
        {"role": "user", "content": "Hola, quiero ver la moto"},
        {"role": "model", "content": PASO1_TEXT if moto == MOTO else PASO1_TEXT.replace(MOTO, moto)},
        {"role": "user", "content": "Sí, a crédito"},
    ]


def _catalog_with_moto(moto=MOTO, price=9_999_000.0):
    catalog = MagicMock()
    catalog._items = [
        {"name": moto, "price": price, "raw_price": str(int(price))}
    ]
    catalog.search_items = MagicMock(
        return_value=[
            {"name": moto, "price": price, "raw_price": str(int(price))}
        ]
    )
    catalog.get_all_items = MagicMock(return_value=catalog._items)
    return catalog


def _tool_response(name="calculate_credit_score", args=None):
    part = MagicMock()
    part.function_call = MagicMock()
    part.function_call.name = name
    part.function_call.args = args or {}
    part.text = None
    part.function_response = None

    content = MagicMock()
    content.parts = [part]
    candidate = MagicMock()
    candidate.content = content
    response = MagicMock()
    response.candidates = [candidate]
    return response


def _text_response(text):
    part = MagicMock()
    part.function_call = None
    part.function_response = None
    part.text = text

    content = MagicMock()
    content.parts = [part]
    candidate = MagicMock()
    candidate.content = content
    response = MagicMock()
    response.candidates = [candidate]
    return response


# ──────────────────────────────────────────────────────────────────────
# N1-N4 — Fase determinista del embudo
# ──────────────────────────────────────────────────────────────────────

def test_n1_turno_fresco_sin_recibo_permanece_en_phase_1(caplog):
    """Turno N sin recibo: reglas 104 (sin crédito y con rollback del flag)."""
    cerebro = CerebroIA()

    # Primer mensaje sin intención crediticia: PHASE_1 por defecto.
    with caplog.at_level(logging.INFO, logger="app.services.ai_brain"):
        phase = cerebro._determine_funnel_phase(
            _prospect(forma_pago="contado"), [{"role": "user", "content": "quiero una moto"}]
        )
    assert phase == "PHASE_1_PROFILING"

    # Primer mensaje con crédito pero excepción 103 apagada: vuelve el gate 104
    # (PHASE_1 + log phase_blocked). Es el rollback sin redeploy.
    paso1_gate.reset_paso1_gate_state()
    with caplog.at_level(logging.INFO, logger="app.services.ai_brain"), \
         patch.dict("os.environ", {"PASO1_CREDIT_EXCEPTION_ENABLED": "false"}):
        blocked_phase = cerebro._determine_funnel_phase(
            _prospect(), [{"role": "user", "content": "quiero una moto a credito"}]
        )
    assert blocked_phase == "PHASE_1_PROFILING"
    assert "[PASO1-GATE] phase_blocked" in caplog.text
    assert "reason=no_paso1_receipt" in caplog.text

    # Kill-switch de rollback: con el flag apagado vuelve la ruta legacy.
    paso1_gate.reset_paso1_gate_state()
    with patch.dict("os.environ", {"PASO1_GATE_ENABLED": "false"}):
        legacy_phase = cerebro._determine_funnel_phase(_prospect(), [])
    assert legacy_phase == "PHASE_2_HABEAS_DATA"


def test_n1b_techo_de_rebotes_degrada_a_ruta_legacy(caplog, monkeypatch):
    """Tras N bloqueos del mismo teléfono el gate degrada a la ruta legacy (no pierde lead)."""
    monkeypatch.setenv("PASO1_GATE_MAX_BLOCKS", "2")
    # La excepción 103 se apaga para ejercitar el techo del gate 104.
    monkeypatch.setenv("PASO1_CREDIT_EXCEPTION_ENABLED", "false")
    cerebro = CerebroIA()
    prospect = _prospect()

    with caplog.at_level(logging.INFO, logger="app.services.ai_brain"):
        phases = [
            cerebro._determine_funnel_phase(prospect, [], count_block=True)
            for _ in range(3)
        ]

    assert phases[:2] == ["PHASE_1_PROFILING", "PHASE_1_PROFILING"]
    assert phases[2] == "PHASE_2_HABEAS_DATA", (
        "Superado el techo, el turno debe degradar a la ruta legacy."
    )
    assert "[PASO1-GATE] phase_degraded" in caplog.text
    assert "reason=rebote_ceiling" in caplog.text

    # Otro teléfono conserva el bloqueo (el techo es por lead, no global).
    other = _prospect(phone="+573009998877")
    assert cerebro._determine_funnel_phase(other, [], count_block=True) == "PHASE_1_PROFILING"


def test_n2_con_recibo_avanza_a_phase_2(caplog):
    """Turno N+1 con recibo vigente: el PASO 2 queda habilitado."""
    cerebro = CerebroIA()
    prospect = _prospect(**_receipt())

    with caplog.at_level(logging.INFO, logger="app.services.ai_brain"):
        phase = cerebro._determine_funnel_phase(prospect, [])

    assert phase == "PHASE_2_HABEAS_DATA"
    assert "[PASO1-GATE] phase_blocked" not in caplog.text


def test_n3_recibo_de_otra_moto_no_habilita_el_paso_2():
    """Un recibo emitido para otra moto no es evidencia del PASO 1 actual."""
    cerebro = CerebroIA()
    prospect = _prospect(**_receipt(OTHER_MOTO))

    assert cerebro._determine_funnel_phase(prospect, []) == "PHASE_1_PROFILING"


def test_n4_evidencia_historica_pre_deploy_avanza_a_phase_2():
    """Prospecto pre-deploy sin recibo: model con precio + Ficha + moto exime."""
    cerebro = CerebroIA()
    prospect = _prospect()

    assert cerebro._determine_funnel_phase(
        prospect, _history_with_paso1()
    ) == "PHASE_2_HABEAS_DATA"

    # La evidencia debe ser de la MISMA moto (N3 aplicado al historial).
    assert cerebro._determine_funnel_phase(
        prospect, _history_with_paso1(OTHER_MOTO)
    ) == "PHASE_1_PROFILING"


# ──────────────────────────────────────────────────────────────────────
# N5-N6 — Gate de la rama ciega
# ──────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_n5_rama_ciega_sin_recibo_no_emite_cuota_ni_interrupt():
    """Sin recibo: la rama ciega devuelve el mandato PASO 1, sin interrupt."""
    cerebro = CerebroIA(catalog_service=_catalog_with_moto())
    cerebro.motor_financiero = MagicMock()

    sent = []

    async def mock_gemini(*args, **kwargs):
        sent.append(args)
        if len(sent) == 1:
            return _tool_response()
        return _text_response("¡Hola! Soy Juan Pablo. ¿En qué moto estás pensando?")

    # Fase PHASE_2 forzada: se ejercita la SEGUNDA capa (rama ciega) aislada
    # del gate de fase, como ocurriría en el turno degradado por el techo.
    with patch.object(cerebro, "_determine_funnel_phase", return_value="PHASE_2_HABEAS_DATA"), \
         patch.object(cerebro, "_call_gemini_with_retry_async", side_effect=mock_gemini), \
         patch("app.services.ai_brain.LANGFUSE_AVAILABLE", False), \
         patch("app.services.ai_brain.SDK_AVAILABLE", True):
        result = await cerebro.pensar_respuesta(
            "quiero la cuota ya", prospect_data=_prospect(), history=[]
        )

    assert result == "¡Hola! Soy Juan Pablo. ¿En qué moto estás pensando?"
    assert len(sent) >= 2, "El bucle debe re-inferir con el mandato de PASO 1"
    payload = str(sent[1][1])
    assert "CONTRATO DE PASO 1" in payload
    assert payload.count("CONTRATO DE PASO 1") == 1, (
        "El gate debe emitir UN solo mandato por invocación (sin duplicar function_response)."
    )
    assert "Error calculando el crédito" not in payload
    assert "PROHIBIDO calcular cuota" in payload
    assert "politica-de-privacidad" not in result


@pytest.mark.asyncio
async def test_n6_rama_ciega_con_recibo_se_mantiene_intacta():
    """Con recibo: la rama ciega conserva cuota aproximada + script de Habeas."""
    cerebro = CerebroIA(catalog_service=_catalog_with_moto())
    motor = MagicMock()
    motor.calculate_payment.return_value = {"cuota_mensual": 450000}
    cerebro.motor_financiero = motor

    async def mock_gemini(*args, **kwargs):
        return _tool_response()

    with patch.object(cerebro, "_call_gemini_with_retry_async", side_effect=mock_gemini), \
         patch("app.services.ai_brain.LANGFUSE_AVAILABLE", False), \
         patch("app.services.ai_brain.SDK_AVAILABLE", True):
        with pytest.raises(HabeasDataBypassInterrupt) as excinfo:
            await cerebro.pensar_respuesta(
                "¿cuánto sería la cuota?",
                prospect_data=_prospect(**_receipt()),
                history=[],
            )

    message = str(excinfo.value.args[0])
    assert "aproximadamente de $" in message or "cuotas a 24 meses" in message
    assert "politica-de-privacidad" in message
    assert "emoji de pulgar arriba (👍)" in message


# ──────────────────────────────────────────────────────────────────────
# N7-N10 — Recibo en el egreso (infraestructura, no LLM)
# ──────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_n7_egreso_paso1_escribe_recibo():
    """El egreso de un PASO 1 (imagen + precio + moto) marca el recibo."""
    ms = MagicMock()
    ms.save_message = AsyncMock()
    ms.mark_paso1_delivered = AsyncMock(return_value=True)

    with patch.object(whatsapp_module.memory_service_module, "memory_service", ms), \
         patch.object(whatsapp_module, "_process_and_send_egress_message", AsyncMock()) as send:
        await _pipeline_egress(
            PASO1_TEXT,
            user_phone=PHONE,
            prospect_data={"moto_interest": MOTO},
            catalog=_catalog_with_moto(),
            trace_id="trace-104-n7",
        )

    send.assert_awaited_once()
    ms.mark_paso1_delivered.assert_awaited_once()
    kwargs = ms.mark_paso1_delivered.call_args.kwargs
    assert kwargs["moto"] == MOTO
    assert kwargs["trace_id"] == "trace-104-n7"


@pytest.mark.asyncio
async def test_n8_egreso_cuota_mas_habeas_no_escribe_recibo():
    """La cuota + Habeas (sin imagen de la moto) NO es un PASO 1."""
    ms = MagicMock()
    ms.save_message = AsyncMock()
    ms.mark_paso1_delivered = AsyncMock(return_value=True)

    with patch.object(whatsapp_module.memory_service_module, "memory_service", ms), \
         patch.object(whatsapp_module, "_process_and_send_egress_message", AsyncMock()) as send:
        await _pipeline_egress(
            BLIND_TEXT,
            user_phone=PHONE,
            prospect_data={"moto_interest": MOTO},
            catalog=_catalog_with_moto(),
            trace_id="trace-104-n8",
        )

    send.assert_awaited_once()
    ms.mark_paso1_delivered.assert_not_awaited()


@pytest.mark.asyncio
async def test_n9_fallo_de_firestore_es_fail_open(caplog):
    """Un fallo al marcar el recibo no rompe el egreso (fail-open)."""
    broken_db = MagicMock()
    broken_db.collection.side_effect = RuntimeError("firestore down")
    memory = MemoryService(db=broken_db)

    with caplog.at_level(logging.ERROR, logger="app.services.memory_service"):
        marked = await memory.mark_paso1_delivered(PHONE, moto=MOTO, trace_id="t9")

    assert marked is False
    assert "[PASO1-RECEIPT]" in caplog.text

    # El helper de egreso tampoco propaga el fallo.
    ms = MagicMock()
    ms.mark_paso1_delivered = AsyncMock(side_effect=RuntimeError("boom"))
    with patch.object(whatsapp_module.memory_service_module, "memory_service", ms), \
         patch.object(whatsapp_module, "_process_and_send_egress_message", AsyncMock()) as send:
        await _maybe_mark_paso1_delivered(
            PHONE, PASO1_TEXT,
            prospect_data={"moto_interest": MOTO},
            catalog=_catalog_with_moto(),
            trace_id="t9",
        )

    ms.mark_paso1_delivered.assert_awaited_once()
    with patch.object(whatsapp_module.memory_service_module, "memory_service", ms), \
         patch.object(whatsapp_module, "_process_and_send_egress_message", AsyncMock()) as send:
        await _pipeline_egress(
            PASO1_TEXT,
            user_phone=PHONE,
            prospect_data={"moto_interest": MOTO},
            catalog=_catalog_with_moto(),
            trace_id="t9",
        )
    send.assert_awaited_once()


@pytest.mark.asyncio
async def test_n10_router_no_inyecta_prelude_paso1():
    """El router nunca antepone texto: el PASO 1 lo redacta el LLM."""
    plain_text = "Te cuento que tenemos financiación disponible."

    with patch.object(whatsapp_module, "_process_and_send_egress_message", AsyncMock()) as send:
        await _pipeline_egress(
            plain_text,
            user_phone=PHONE,
            prospect_data={"moto_interest": MOTO},
            catalog=_catalog_with_moto(),
            trace_id="trace-104-n10",
        )

    send.assert_awaited_once()
    sent_text = send.call_args.args[1]
    assert sent_text == plain_text
    assert "Juan Pablo" not in sent_text


# ──────────────────────────────────────────────────────────────────────
# N11 — Replay del incidente
# ──────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_n11_replay_incidente_turno_1_paso_1_turno_2_cuota_habeas():
    """Replay 104 (sin crédito en el primer mensaje): turno 1 PASO 1; turno 2 cuota."""
    cerebro = CerebroIA(catalog_service=_catalog_with_moto())
    motor = MagicMock()
    motor.calculate_payment.return_value = {"cuota_mensual": 450000}
    cerebro.motor_financiero = motor
    prospect = _prospect(forma_pago="contado")

    # --- TURNO 1: primer mensaje sin mención de crédito (contrato 104 N+1) ---
    turn1_history = [{"role": "user", "content": "Hola, quiero la TVS Raider 125"}]
    assert cerebro._determine_funnel_phase(prospect, turn1_history) == "PHASE_1_PROFILING"

    # El egreso del turno 1 entrega el PASO 1 y sella el recibo.
    ms = MagicMock()
    ms.save_message = AsyncMock()
    ms.mark_paso1_delivered = AsyncMock(return_value=True)
    with patch.object(whatsapp_module.memory_service_module, "memory_service", ms), \
         patch.object(whatsapp_module, "_process_and_send_egress_message", AsyncMock()):
        await _pipeline_egress(
            PASO1_TEXT,
            user_phone=PHONE,
            prospect_data=prospect,
            catalog=_catalog_with_moto(),
            trace_id="trace-104-n11",
        )
    ms.mark_paso1_delivered.assert_awaited_once()

    # --- TURNO 2: el recibo ya está persistido y el usuario responde ---
    prospect.update(_receipt())
    turn2_history = [
        {"role": "user", "content": "Hola, quiero la TVS Raider 125 a crédito"},
        {"role": "model", "content": PASO1_TEXT},
        {"role": "user", "content": "Sí, a crédito"},
    ]
    assert cerebro._determine_funnel_phase(prospect, turn2_history) == "PHASE_2_HABEAS_DATA"

    async def mock_gemini(*args, **kwargs):
        return _tool_response()

    with patch.object(cerebro, "_call_gemini_with_retry_async", side_effect=mock_gemini), \
         patch("app.services.ai_brain.LANGFUSE_AVAILABLE", False), \
         patch("app.services.ai_brain.SDK_AVAILABLE", True):
        with pytest.raises(HabeasDataBypassInterrupt) as excinfo:
            await cerebro.pensar_respuesta(
                "Sí, a crédito", prospect_data=prospect, history=turn2_history
            )

    message = str(excinfo.value.args[0])
    assert "$" in message and "cuotas" in message
    assert "politica-de-privacidad" in message
