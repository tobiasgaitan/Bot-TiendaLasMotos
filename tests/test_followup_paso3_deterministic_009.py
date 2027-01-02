"""[BOT-BUILD-FOLLOWUP-PASO3-DETERMINISTIC-009] Pines del short-circuit
PASO 1 + PASO 3/4 determinista para `_paso1_credit_exception`.

Bloques:
  A. Short-circuit: reproduce y emite Habeas sin LLM.
  B. Condiciones y gating fail-closed.
  C. Helper y `_compose_paso1_plus_credit`.
  D. No duplicación / idempotencia.
  E. Contrato PR2 de `_send_habeas_followup`.
  F. Contenido y orden de payloads.
  G. Regresión de cierre PASO 1.
  H. Observabilidad.

No se silencia ningún pin: cada caso verifica comportamiento real, no mocks
vacuos. El short-circuit se ejerce con `_paso1_credit_exception` armada por
`_determine_funnel_phase` (moto canónica + crédito + sin recibo PASO 1).
"""
from __future__ import annotations

import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import app.routers.whatsapp as wa
from app.core.exceptions import HabeasDataBypassInterrupt
from app.services import paso1_gate
from app.services.ai_brain import (
    CerebroIA,
    Paso1CreditExceptionFollowupError,
    _format_initial_phrase,
    _resolve_credit_term,
    resolve_initial_amount,
)
from app.services.paso1_presentation import PASO1_CLOSING_QUESTION

PHONE = "+573192564288"
MOTO = "VICTORY NEW LIFE"
PRICE = "$8.329.000 (incluye SOAT, Matrícula, y tramites)"
IMAGE = "https://img.test/victory-new-life.png"
CREDIT_TEXT = "Hola, quiero cotizar la Victory New Life a crédito"


@pytest.fixture(autouse=True)
def _isolated_gate_state(monkeypatch):
    paso1_gate.reset_paso1_gate_state()
    monkeypatch.delenv("PASO1_GATE_ENABLED", raising=False)
    monkeypatch.delenv("PASO1_CREDIT_EXCEPTION_ENABLED", raising=False)
    yield
    paso1_gate.reset_paso1_gate_state()


def _prospect(**overrides):
    data = {
        "exists": True,
        "phone": PHONE,
        "moto_interest": MOTO,
        "forma_pago": "credito",
        "habeas_data_accepted": False,
        "moto_confirmada": False,
    }
    data.update(overrides)
    return data


def _receipt():
    return {
        "paso1_delivered_at": "2026-12-02T16:07:02Z",
        "paso1_delivered_moto": MOTO,
    }


def _catalog_item(
    name=MOTO,
    *,
    raw_price="8329000",
    price=0.0,
    formatted_price=PRICE,
    image_url=IMAGE,
    cc=125,
    category="motos",
):
    return {
        "name": name,
        "raw_price": raw_price,
        "price": price,
        "formatted_price": formatted_price,
        "image_url": image_url,
        "cc": cc,
        "category": category,
    }


def _catalog_with_moto(moto=MOTO):
    item = _catalog_item(moto)
    catalog = MagicMock()
    catalog._items = [item]
    catalog.search_items = MagicMock(return_value=[item])
    catalog.get_all_items = MagicMock(return_value=[item])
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
    response.usage_metadata = None
    response.text = None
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
    response.usage_metadata = None
    response.text = text
    return response


def _brain(catalog=None, cuota=450000.0):
    brain = CerebroIA(catalog_service=catalog or _catalog_with_moto())
    brain.client = MagicMock()
    motor = MagicMock()
    motor.calculate_payment.return_value = {"cuota_mensual": cuota}
    brain.motor_financiero = motor
    return brain


async def _pensar(brain, prospect, texto=CREDIT_TEXT, history=None):
    with patch("app.services.ai_brain.LANGFUSE_AVAILABLE", False), \
         patch("app.services.ai_brain.SDK_AVAILABLE", True):
        return await brain.pensar_respuesta(
            texto, prospect_data=prospect, history=history or []
        )


async def _pensar_expect_habeas(brain, prospect, texto=CREDIT_TEXT, history=None):
    with patch("app.services.ai_brain.LANGFUSE_AVAILABLE", False), \
         patch("app.services.ai_brain.SDK_AVAILABLE", True):
        with pytest.raises(HabeasDataBypassInterrupt) as excinfo:
            await brain.pensar_respuesta(
                texto, prospect_data=prospect, history=history or []
            )
    return excinfo.value


# ─────────────────────────────────────────────────────────────────────────
# Bloque A — short-circuit
# ─────────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a1_short_circuit_emits_habeas_without_llm():
    brain = _brain()
    prospect = _prospect()

    async def _forbidden(*args, **kwargs):
        raise AssertionError("LLM no debe invocarse en el short-circuit 009")

    with patch.object(brain, "_call_gemini_with_retry_async", side_effect=_forbidden):
        exc = await _pensar_expect_habeas(brain, prospect)

    assert len(exc.args) == 2
    paso1, followup = str(exc.args[0]), str(exc.args[1])
    assert "Ficha Tecnica: VICTORY NEW LIFE" in paso1
    assert "$8.329.000" in paso1
    assert IMAGE in paso1
    assert PASO1_CLOSING_QUESTION in paso1
    assert "cuotas a 24 meses" in followup
    assert "politica-de-privacidad" in followup


@pytest.mark.asyncio
async def test_a2_short_circuit_paso3_verbatim():
    brain = _brain()
    exc = await _pensar_expect_habeas(brain, _prospect())
    followup = str(exc.args[1])
    assert "Si te interesa a crédito con la inicial de $832,900" in followup
    assert "las cuotas a 24 meses serían aproximadamente de $450,000" in followup
    assert "(incluye SOAT y Matrícula)" in followup
    assert "*Nota: Este es un valor aproximado.*" in followup


@pytest.mark.asyncio
async def test_a3_short_circuit_paso4_verbatim():
    brain = _brain()
    exc = await _pensar_expect_habeas(brain, _prospect())
    followup = str(exc.args[1])
    assert "¿me autorizas el tratamiento de tus datos personales" in followup
    assert "https://tiendalasmotos.com/politica-de-privacidad" in followup
    assert "emoji de pulgar arriba (👍)" in followup
    assert "Solo confírmame con un 'Sí'" in followup


@pytest.mark.asyncio
async def test_a4_short_circuit_uses_initial_10_percent():
    brain = _brain()
    exc = await _pensar_expect_habeas(brain, _prospect())
    # 10% de $8.329.000 = $832.900 (formato del copy vigente).
    assert "con la inicial de $832,900" in str(exc.args[1])


@pytest.mark.asyncio
async def test_a5_short_circuit_respects_requested_term():
    brain = _brain()
    exc = await _pensar_expect_habeas(
        brain, _prospect(), texto="Victory New Life a crédito, ¿y a 36 meses?"
    )
    assert "a 36 meses" in str(exc.args[1])


@pytest.mark.asyncio
async def test_a6_short_circuit_paso1_canonical():
    brain = _brain()
    exc = await _pensar_expect_habeas(brain, _prospect())
    paso1 = str(exc.args[0])
    assert paso1.startswith("¡Hola! Soy Juan Pablo")
    assert "Ficha Tecnica:" in paso1
    assert "💰 Precio:" in paso1
    assert "![VICTORY NEW LIFE](" in paso1
    assert paso1.endswith(PASO1_CLOSING_QUESTION)


@pytest.mark.asyncio
async def test_a7_short_circuit_no_paso5_identity():
    brain = _brain()
    exc = await _pensar_expect_habeas(brain, _prospect())
    rendered = f"{exc.args[0]}\n{exc.args[1]}"
    assert "¿Con quién tengo el gusto?" not in rendered
    assert "¿Con quien tengo el gusto?" not in rendered
    assert "¿Desde qué ciudad nos escribes?" not in rendered


@pytest.mark.asyncio
async def test_a8_short_circuit_calculate_helper_called_once():
    brain = _brain()
    original = brain._calculate_payment_helper
    with patch.object(brain, "_calculate_payment_helper", wraps=original) as helper:
        await _pensar_expect_habeas(brain, _prospect())
    assert helper.call_count == 1


# ─────────────────────────────────────────────────────────────────────────
# Bloque B — condiciones y gating
# ─────────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_b1_no_credit_flag_no_short_circuit():
    brain = _brain()
    prospect = _prospect(forma_pago="contado")
    called = {"n": 0}

    async def mock_gemini(*args, **kwargs):
        called["n"] += 1
        return _text_response("PASO1")

    with patch.object(brain, "_call_gemini_with_retry_async", side_effect=mock_gemini):
        result = await _pensar(brain, prospect, texto="Hola, quiero ver la Victory New Life")
    assert not prospect.get("_paso1_credit_exception")
    assert called["n"] >= 1
    assert result


@pytest.mark.asyncio
async def test_b2_no_moto_interest_no_flag():
    brain = _brain()
    prospect = _prospect(moto_interest="")
    with patch.object(
        brain, "_call_gemini_with_retry_async",
        return_value=_text_response("PASO1"),
    ):
        await _pensar(brain, prospect)
    assert not prospect.get("_paso1_credit_exception")


@pytest.mark.asyncio
async def test_b3_noncanonical_moto_no_flag():
    brain = _brain()
    prospect = _prospect(moto_interest="Moto Fantasma")
    with patch.object(
        brain, "_call_gemini_with_retry_async", return_value=_text_response("PASO1")
    ):
        await _pensar(brain, prospect)
    assert not prospect.get("_paso1_credit_exception")


@pytest.mark.asyncio
async def test_b4_price_unavailable_falls_through(caplog):
    catalog = MagicMock()
    item = _catalog_item(raw_price="", formatted_price="")
    catalog._items = [item]
    catalog.search_items = MagicMock(return_value=[item])
    catalog.get_all_items = MagicMock(return_value=[item])
    brain = _brain(catalog=catalog)
    prospect = _prospect()
    with patch.object(
        brain, "_call_gemini_with_retry_async", return_value=_text_response("PASO1")
    ), caplog.at_level(logging.INFO, logger="app.services.ai_brain"):
        result = await _pensar(brain, prospect)
    assert prospect.get("_paso1_credit_exception") is True
    # El turno continúa por el flujo existente (sin cuota inventada); el texto
    # concreto es responsabilidad del pipeline LLM/degradado.
    assert result
    assert "outcome=price_unavailable" in caplog.text


@pytest.mark.asyncio
async def test_b5_nonfinite_price_falls_through(caplog):
    catalog = _catalog_with_moto()
    catalog.search_items.return_value = [
        _catalog_item(raw_price="nan", formatted_price="")
    ]
    brain = _brain(catalog=catalog)
    with patch.object(
        brain, "_call_gemini_with_retry_async", return_value=_text_response("PASO1")
    ), caplog.at_level(logging.INFO, logger="app.services.ai_brain"):
        await _pensar(brain, _prospect())
    assert "outcome=price_unavailable" in caplog.text


@pytest.mark.asyncio
async def test_b6_invalid_initial_falls_through(caplog):
    brain = _brain()
    with patch.object(
        brain, "_call_gemini_with_retry_async", return_value=_text_response("PASO1")
    ), caplog.at_level(logging.INFO, logger="app.services.ai_brain"):
        await _pensar(brain, _prospect(inicial="abc"))
    assert "outcome=inicial_invalid" in caplog.text


@pytest.mark.asyncio
async def test_b7_calculation_failure_falls_through(caplog):
    brain = _brain()
    with patch.object(
        brain, "_calculate_payment_helper", side_effect=RuntimeError("boom")
    ), patch.object(
        brain, "_call_gemini_with_retry_async", return_value=_text_response("PASO1")
    ), caplog.at_level(logging.INFO, logger="app.services.ai_brain"):
        await _pensar(brain, _prospect())
    assert "outcome=calculation_failed" in caplog.text


@pytest.mark.asyncio
async def test_b8_zero_cuota_falls_through(caplog):
    brain = _brain(cuota=0.0)
    with patch.object(
        brain, "_call_gemini_with_retry_async", return_value=_text_response("PASO1")
    ), caplog.at_level(logging.INFO, logger="app.services.ai_brain"):
        await _pensar(brain, _prospect())
    assert "outcome=cuota_unavailable" in caplog.text


@pytest.mark.asyncio
async def test_b9_paso1_satisfied_no_flag():
    brain = _brain()
    prospect = _prospect(**_receipt())
    with patch.object(
        brain, "_call_gemini_with_retry_async", return_value=_text_response("PASO1")
    ):
        await _pensar(brain, prospect)
    assert not prospect.get("_paso1_credit_exception")


@pytest.mark.asyncio
async def test_b10_competitor_query_skips_short_circuit():
    brain = _brain()
    prospect = _prospect()
    with patch.object(brain, "_is_competitor_query", return_value=True), \
         patch.object(
             brain, "_call_gemini_with_retry_async",
             return_value=_text_response("PASO1"),
         ) as llm:
        result = await _pensar(brain, prospect, texto="quiero una Boxer a crédito")
    assert llm.call_count >= 1
    assert result == "PASO1"


@pytest.mark.asyncio
async def test_b11_abstract_faq_only_skips_short_circuit():
    brain = _brain()
    prospect = _prospect()
    with patch.object(
        brain, "_call_gemini_with_retry_async",
        return_value=_text_response("FAQ requisitos"),
    ) as llm:
        result = await _pensar(
            brain,
            prospect,
            texto="¿Qué requisitos necesito para la Victory New Life a crédito?",
        )
    assert llm.call_count >= 1
    assert result == "FAQ requisitos"


@pytest.mark.asyncio
async def test_b12_gate_disabled_no_flag():
    brain = _brain()
    prospect = _prospect()
    with patch("app.services.ai_brain.paso1_gate.is_gate_enabled", return_value=False), \
         patch.object(
             brain, "_call_gemini_with_retry_async",
             return_value=_text_response("PASO1"),
         ):
        await _pensar(brain, prospect)
    assert not prospect.get("_paso1_credit_exception")


# ─────────────────────────────────────────────────────────────────────────
# Bloque C — helper y `_compose`
# ─────────────────────────────────────────────────────────────────────────


def test_c1_helper_uses_same_match_for_caption_image_and_price():
    match = _catalog_item()
    other = _catalog_item(
        raw_price="9999000",
        formatted_price="$9.999.000",
        image_url="https://img.test/other.png",
    )
    catalog = MagicMock()
    catalog._items = [match]
    catalog.search_items = MagicMock(side_effect=[[match], [other]])
    catalog.get_all_items = MagicMock(return_value=[match])
    brain = _brain(catalog=catalog)
    prospect = _prospect()

    paso1, followup = brain._build_paso1_credit_exception_followup(
        prospect, CREDIT_TEXT, []
    )
    assert IMAGE in paso1
    assert "$8.329.000" in paso1
    assert "other.png" not in paso1
    assert "$9.999.000" not in paso1
    assert followup


def test_c2_helper_does_not_mutate_prospect_catalog_stash():
    brain = _brain()
    prospect = _prospect(
        _catalog_top_name="SENTINEL",
        _catalog_top_image="SENTINEL_IMG",
        _catalog_top_price="SENTINEL_PRICE",
    )
    brain._build_paso1_credit_exception_followup(prospect, CREDIT_TEXT, [])
    assert prospect["_catalog_top_name"] == "SENTINEL"
    assert prospect["_catalog_top_image"] == "SENTINEL_IMG"
    assert prospect["_catalog_top_price"] == "SENTINEL_PRICE"


def test_c3_helper_followup_contains_paso3_before_paso4():
    brain = _brain()
    _, followup = brain._build_paso1_credit_exception_followup(
        _prospect(), CREDIT_TEXT, []
    )
    assert followup.index("Si te interesa a crédito") < followup.index(
        "Para hacer el estudio formal"
    )


def test_c4_resolve_credit_term_contract():
    assert _resolve_credit_term(None, fallback=36) == 36
    assert _resolve_credit_term("99", fallback=36) == 24
    assert _resolve_credit_term("48", fallback=24) == 48


def test_c5_format_initial_phrase_contract():
    assert _format_initial_phrase(0) == "sin inicial"
    assert _format_initial_phrase(832900) == "$832,900"


def test_c6_resolve_initial_default_is_ten_percent():
    assert resolve_initial_amount(None, 1000000) == 100000.0
    assert resolve_initial_amount("", 1000000) == 100000.0


def test_c7_resolve_initial_percentage():
    assert resolve_initial_amount("10%", 1000000) == 100000.0


def test_c8_resolve_initial_invalid_raises():
    with pytest.raises(ValueError):
        resolve_initial_amount("abc", 1000000)


# ─────────────────────────────────────────────────────────────────────��───
# Bloque D — no duplicación / idempotencia
# ─────────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_d1_existing_followup_skips_short_circuit():
    brain = _brain()
    prospect = _prospect(_habeas_followup="PASO34 YA EN COLAturno")
    with patch.object(
        brain, "_build_paso1_credit_exception_followup",
        side_effect=AssertionError("no debe reconstruir"),
    ), patch.object(
        brain, "_call_gemini_with_retry_async",
        return_value=_text_response("PASO1"),
    ):
        await _pensar(brain, prospect)


@pytest.mark.asyncio
async def test_d2_calculate_helper_not_duplicated():
    brain = _brain()
    original = brain._calculate_payment_helper
    with patch.object(brain, "_calculate_payment_helper", wraps=original) as helper:
        await _pensar_expect_habeas(brain, _prospect())
    assert helper.call_count == 1


@pytest.mark.asyncio
async def test_d3_compose_called_once():
    brain = _brain()
    original = brain._compose_paso1_plus_credit
    with patch.object(brain, "_compose_paso1_plus_credit", wraps=original) as compose:
        await _pensar_expect_habeas(brain, _prospect())
    assert compose.call_count == 1


@pytest.mark.asyncio
async def test_d4_llm_not_called_on_success():
    brain = _brain()
    with patch.object(
        brain, "_call_gemini_with_retry_async",
        side_effect=AssertionError("LLM"),
    ) as llm:
        await _pensar_expect_habeas(brain, _prospect())
    assert llm.call_count == 0


@pytest.mark.asyncio
async def test_d5_create_tools_not_called_on_success():
    brain = _brain()
    with patch.object(
        brain, "_create_tools", side_effect=AssertionError("_create_tools")
    ):
        await _pensar_expect_habeas(brain, _prospect())


def test_d6_helper_is_deterministic_and_side_effect_free():
    brain = _brain()
    prospect = _prospect()
    first = brain._build_paso1_credit_exception_followup(prospect, CREDIT_TEXT, [])
    second = brain._build_paso1_credit_exception_followup(prospect, CREDIT_TEXT, [])
    assert first == second


# ─────────────────────────────────────────────────────────────────────────
# Bloque E — contrato PR2 de `_send_habeas_followup`
# ─────────────────────────────────────────────────────────────────────────


async def _run_followup(
    monkeypatch,
    *,
    followup="PASO34",
    image_wamid=None,
    event=None,
    event_error=None,
    text_result=True,
):
    monkeypatch.setattr(wa.settings, "payload_order_gate_enabled", True, raising=False)
    monkeypatch.setattr(wa.settings, "payload_order_gate_timeout_s", 0.05, raising=False)
    monkeypatch.setattr(wa.settings, "payload_order_gate_poll_interval_s", 0.01, raising=False)
    monkeypatch.setattr(wa.settings, "payload_order_gate_settle_s", 0.0, raising=False)
    ms = MagicMock()
    if event_error is not None:
        ms.get_delivery_event = AsyncMock(side_effect=event_error)
    else:
        ms.get_delivery_event = AsyncMock(return_value=event)
    ms.save_message = AsyncMock()
    text = AsyncMock(return_value=text_result)
    delay = AsyncMock(return_value=3.0)
    settle = AsyncMock(return_value=1.0)
    data = (
        {}
        if followup is None
        else {
            "_habeas_followup": followup,
            "moto_interest": MOTO,
            "paso1_delivered_at": "2026-12-02T16:07:02Z",
            "paso1_delivered_moto": MOTO,
        }
    )
    with patch.object(wa.memory_service_module, "memory_service", ms), \
         patch.object(wa, "_send_whatsapp_message", text), \
         patch.object(wa, "_apply_payload_order_delay", delay), \
         patch.object(wa, "_apply_ack_settle", settle):
        sent = await wa._send_habeas_followup(
            PHONE, data, image_wamid=image_wamid
        )
    return sent, text, delay, settle, data


@pytest.mark.asyncio
async def test_e1_empty_followup_skips_without_dispatch(monkeypatch, caplog):
    with caplog.at_level(logging.WARNING, logger="app.routers.whatsapp"):
        sent, text, delay, settle, _ = await _run_followup(
            monkeypatch, followup=None
        )
    assert sent is False
    assert text.call_count == 0
    assert delay.call_count == 0
    assert settle.call_count == 0
    assert "followup_skipped reason=empty_followup" in caplog.text


@pytest.mark.asyncio
async def test_e2_no_wamid_uses_legacy_delay(monkeypatch):
    sent, text, delay, settle, _ = await _run_followup(
        monkeypatch, image_wamid=None
    )
    assert sent is True
    assert text.call_count == 1
    assert delay.call_count == 1
    assert settle.call_count == 0


@pytest.mark.asyncio
async def test_e3_sent_ack_applies_settle(monkeypatch):
    _, text, delay, settle, _ = await _run_followup(
        monkeypatch, image_wamid="wamid.1", event={"status": "sent"}
    )
    assert text.call_count == 1
    assert settle.call_count == 1
    assert delay.call_count == 0


@pytest.mark.asyncio
async def test_e4_gate_timeout_sends_followup_without_delay(monkeypatch, caplog):
    with caplog.at_level(logging.ERROR, logger="app.routers.whatsapp"):
        _, text, delay, settle, _ = await _run_followup(
            monkeypatch, image_wamid="wamid.1", event=None
        )
    assert text.call_count == 1
    assert delay.call_count == 0
    assert settle.call_count == 0
    assert "gate_timeout" in caplog.text


@pytest.mark.asyncio
async def test_e5_gate_error_falls_back_to_delay(monkeypatch, caplog):
    with caplog.at_level(logging.ERROR, logger="app.routers.whatsapp"):
        _, text, delay, settle, _ = await _run_followup(
            monkeypatch, image_wamid="wamid.1", event_error=RuntimeError("boom")
        )
    assert text.call_count == 1
    assert delay.call_count == 1
    assert settle.call_count == 0
    assert "gate_error" in caplog.text


@pytest.mark.asyncio
async def test_e6_dispatch_failed_keeps_historical_true(monkeypatch, caplog):
    with caplog.at_level(logging.ERROR, logger="app.routers.whatsapp"):
        sent, text, _, _, _ = await _run_followup(
            monkeypatch, image_wamid=None, text_result=False
        )
    assert sent is True  # contrato histórico: no es acuse Meta
    assert text.call_count == 1
    assert "followup_dispatch_failed" in caplog.text


@pytest.mark.asyncio
async def test_e7_followup_consumed_once(monkeypatch):
    _, _, _, _, data = await _run_followup(monkeypatch, image_wamid=None)
    assert "_habeas_followup" not in data


@pytest.mark.asyncio
async def test_e8_non_string_wamid_true_is_no_wamid(monkeypatch):
    _, _, delay, settle, _ = await _run_followup(
        monkeypatch, image_wamid=True
    )
    assert delay.call_count == 1
    assert settle.call_count == 0


# ─────────────────────────────────────────────────────────────────────────
# Bloque F — contenido y orden de payloads
# ─────────────────────────────────────────────────────────────────────────


def _helper_outputs():
    brain = _brain()
    return brain._build_paso1_credit_exception_followup(
        _prospect(), CREDIT_TEXT, []
    )


def test_f1_two_payloads_image_only_in_paso1():
    paso1, followup = _helper_outputs()
    assert "![" in paso1 and "](" in paso1
    assert "![" not in followup and "](" not in followup


def test_f2_paso1_has_exactly_one_image():
    paso1, _ = _helper_outputs()
    assert paso1.count("![") == 1


def test_f3_followup_has_no_ficha():
    _, followup = _helper_outputs()
    assert "Ficha Tecnica" not in followup


def test_f4_followup_order_paso3_then_paso4():
    _, followup = _helper_outputs()
    assert followup.index("cuotas a") < followup.index("me autorizas")


def test_f5_paso1_ends_with_canonical_closing():
    paso1, _ = _helper_outputs()
    assert paso1.endswith(PASO1_CLOSING_QUESTION)


def test_f6_paso1_has_no_identity_closing():
    paso1, _ = _helper_outputs()
    assert "¿Con quién" not in paso1
    assert "¿Con quien" not in paso1


def test_f7_helper_does_not_populate_habeas_followup():
    brain = _brain()
    prospect = _prospect()
    brain._build_paso1_credit_exception_followup(prospect, CREDIT_TEXT, [])
    assert "_habeas_followup" not in prospect


def test_f8_helper_does_not_write_score_markers():
    brain = _brain()
    prospect = _prospect()
    brain._build_paso1_credit_exception_followup(prospect, CREDIT_TEXT, [])
    assert "_score_resultado" not in prospect
    assert "financial_context" not in prospect


# ─────────────────────────────────────────────────────────────────────────
# Bloque G — regresión de cierre PASO 1
# ─────────────────────────────────────────────────────────────────────────


def test_g1_closing_constant_is_canonical():
    assert PASO1_CLOSING_QUESTION == "¿Te interesa esta moto?"


def test_g2_restore_replaces_identity_question():
    caption = (
        "¡Hola! Soy Juan Pablo, asesor de AUTECO Las Motos.\n"
        "Ficha Tecnica: VICTORY NEW LIFE\n"
        "💰 Precio: $8.329.000\n"
        "¿Con quién tengo el gusto?"
    )
    restored = wa._restore_paso1_closing_question(caption)
    assert restored.endswith(PASO1_CLOSING_QUESTION)
    assert "¿Con quién" not in restored


def test_g3_restore_leaves_paso34_untouched():
    paso34 = (
        "Si te interesa a crédito, las cuotas a 24 meses serían aproximadamente de $450,000.\n\n"
        "¿me autorizas el tratamiento de tus datos personales? Solo confírmame con un 'Sí'."
    )
    assert wa._restore_paso1_closing_question(paso34) == paso34


def test_g4_followup_not_rewritten_by_restore():
    _, followup = _helper_outputs()
    assert wa._restore_paso1_closing_question(followup) == followup


# ─────────────────────────────────────────────────────────────────────────
# Bloque H — observabilidad
# ─────────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_h1_compose_log_payloads(caplog):
    brain = _brain()
    with caplog.at_level(logging.INFO, logger="app.services.ai_brain"):
        await _pensar_expect_habeas(brain, _prospect())
    assert "[PASO1-COMPOSE]" in caplog.text
    assert "payloads=2" in caplog.text
    assert "has_image=True" in caplog.text
    assert "has_price=True" in caplog.text


@pytest.mark.asyncio
async def test_h2_force_log_source(caplog):
    brain = _brain()
    with caplog.at_level(logging.INFO, logger="app.services.ai_brain"):
        await _pensar_expect_habeas(brain, _prospect())
    assert "[PASO1-CREDIT-FORCE] source=short_circuit outcome=habeas" in caplog.text


@pytest.mark.asyncio
async def test_h3_force_result_log_on_failure(caplog):
    brain = _brain()
    catalog = MagicMock()
    item = _catalog_item(raw_price="", formatted_price="")
    catalog._items = [item]
    catalog.search_items = MagicMock(return_value=[item])
    catalog.get_all_items = MagicMock(return_value=[item])
    brain._catalog_service = catalog
    with caplog.at_level(logging.INFO, logger="app.services.ai_brain"), \
         patch.object(
             brain, "_call_gemini_with_retry_async",
             return_value=_text_response("PASO1"),
         ):
        await _pensar(brain, _prospect())
    assert "[PASO1-CREDIT-FORCE-RESULT] outcome=price_unavailable" in caplog.text


def test_h4_determine_logs_exception_source(caplog):
    brain = _brain()
    prospect = _prospect()
    with caplog.at_level(logging.INFO, logger="app.services.ai_brain"):
        brain._determine_funnel_phase(prospect, [], count_block=True, texto=CREDIT_TEXT)
    assert "[PASO1-CREDIT-EXCEPTION]" in caplog.text
    assert "source=forma_pago" in caplog.text
