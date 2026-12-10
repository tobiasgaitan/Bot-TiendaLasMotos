"""
[BOT-BUILD-FIRSTMSG-FALLBACK-103] Autopsia de regresión del primer mensaje.

Pines:
  1. predicado true en primer contacto con crédito
  2. predicado false con recibo
  3. predicado false sin crédito
  4. predicado false con moto no canónica
  5. fase setea flag sin bloqueo
  6. credit tool permitido en excepción
  7. interrupt contiene PASO 1 canónico + PASO 3/4
  8. agotamiento de tool loop devuelve caption canónico
  9. recibo rechaza fallback degradado
 10. recibo acepta copy canónico
 11. replay del incidente (Victory New Life)
 12. no-regresión 104 (primer mensaje sin crédito → N+1)

Router híbrido:
  - _response_to_shim asigna id
  - to_openai_messages tolera id ausente
  - Gemini tool call -> conversión DeepSeek sin KeyError
"""

from __future__ import annotations

import logging
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from app.core.exceptions import HabeasDataBypassInterrupt
from app.routers.whatsapp import _split_habeas_bypass
from app.services import paso1_gate
from app.services.ai_brain import CerebroIA, Paso1CreditExceptionFollowupError
from app.services.hybrid_llm_router import _response_shim_to_parts, _response_to_shim
from app.services.llm_client_service import DualProviderChat, _build_openai_messages
from app.services.paso1_presentation import build_canonical_paso1_caption

PHONE = "+573192564288"
MOTO = "VICTORY NEW LIFE"
PRICE = "$8.329.000 (incluye SOAT, Matrícula, y tramites)"
IMAGE = "https://img.test/victory-new-life.png"
PASO1_TEXT = (
    "¡Hola! Soy Juan Pablo, asesor de Tienda Las Motos.\n"
    f"Ficha Tecnica: {MOTO}\n"
    f"💰 Precio: {PRICE}\n"
    f"![{MOTO}]({IMAGE})\n"
    "¿Te interesa esta moto?"
)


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


def _catalog_with_moto(moto=MOTO):
    item = {
        "name": moto,
        "price": 0.0,
        "raw_price": "8329000",
        "formatted_price": PRICE,
        "image_url": IMAGE,
    }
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


# ── Predicado ────────────────────────────────────────────────────────────────


def test_1_predicate_true_first_contact_credit():
    assert paso1_gate.is_first_contact_credit_exception(
        _prospect(),
        "Hola, quiero cotizar la Victory New Life a crédito",
        [],
        _catalog_with_moto(),
    )


def test_2_predicate_false_with_receipt():
    assert not paso1_gate.is_first_contact_credit_exception(
        _prospect(**_receipt()),
        "Hola, quiero cotizar la Victory New Life a crédito",
        [],
        _catalog_with_moto(),
    )


def test_3_predicate_false_without_credit():
    assert not paso1_gate.is_first_contact_credit_exception(
        _prospect(forma_pago="contado"),
        "Hola, quiero ver la Victory New Life",
        [],
        _catalog_with_moto(),
    )


def test_4_predicate_false_noncanonical_moto():
    assert not paso1_gate.is_first_contact_credit_exception(
        _prospect(moto_interest="Moto Fantasma"),
        "Hola, quiero cotizar la Moto Fantasma a crédito",
        [],
        _catalog_with_moto(),
    )


# ── Fase y tool ──────────────────────────────────────────────────────────────


def test_5_phase_sets_exception_flag_without_block(caplog):
    brain = _brain()
    prospect = _prospect()
    with caplog.at_level(logging.INFO, logger="app.services.ai_brain"):
        phase = brain._determine_funnel_phase(
            prospect,
            [{"role": "user", "content": "Hola, quiero cotizar la Victory New Life a crédito"}],
            count_block=True,
            texto="Hola, quiero cotizar la Victory New Life a crédito",
        )
    assert phase == "PHASE_1_PROFILING"
    assert prospect.get("_paso1_credit_exception") is True
    assert paso1_gate.get_block_count(PHONE) == 0
    assert "[PASO1-CREDIT-EXCEPTION]" in caplog.text


@pytest.mark.asyncio
async def test_6_credit_tool_allowed_in_exception():
    brain = _brain()
    prospect = _prospect()

    async def mock_gemini(*args, **kwargs):
        return _tool_response("calculate_credit_score", {"ingresos_mensuales": "8000000"})

    with patch.object(brain, "_call_gemini_with_retry_async", side_effect=mock_gemini), \
         patch("app.services.ai_brain.LANGFUSE_AVAILABLE", False), \
         patch("app.services.ai_brain.SDK_AVAILABLE", True):
        with pytest.raises(HabeasDataBypassInterrupt) as excinfo:
            await brain.pensar_respuesta(
                "Hola, quiero cotizar la Victory New Life a crédito",
                prospect_data=prospect,
                history=[],
            )

    assert "Acción denegada" not in str(excinfo.value)
    assert not any("PHASE_1_PROFILING" in str(arg) for arg in excinfo.value.args)


@pytest.mark.asyncio
async def test_7_interrupt_contains_canonical_paso1_and_paso3_4():
    brain = _brain()
    prospect = _prospect()

    async def mock_gemini(*args, **kwargs):
        return _tool_response("calculate_credit_score")

    with patch.object(brain, "_call_gemini_with_retry_async", side_effect=mock_gemini), \
         patch("app.services.ai_brain.LANGFUSE_AVAILABLE", False), \
         patch("app.services.ai_brain.SDK_AVAILABLE", True):
        with pytest.raises(HabeasDataBypassInterrupt) as excinfo:
            await brain.pensar_respuesta(
                "Hola, quiero cotizar la Victory New Life a crédito",
                prospect_data=prospect,
                history=[],
            )

    assert len(excinfo.value.args) == 2
    paso1, followup = str(excinfo.value.args[0]), str(excinfo.value.args[1])
    assert "Juan Pablo" in paso1
    assert "Ficha Tecnica" in paso1
    assert "$8.329.000" in paso1
    assert IMAGE in paso1
    assert "¿Te interesa esta moto?" in paso1
    assert "cuotas a 24 meses" in followup
    assert "politica-de-privacidad" in followup


@pytest.mark.asyncio
async def test_8_tool_loop_exhaustion_returns_canonical_caption():
    # [BOT-BUILD-FOLLOWUP-PASO3-DETERMINISTIC-009] Intención original del pin
    # preservada: agotamiento del tool-loop sin texto final. Se fuerza el fallo
    # controlado del short-circuit (sin datos inventados) para ejercitar el
    # camino LLM con `_paso1_credit_exception` aún armada.
    brain = _brain()
    prospect = _prospect()

    async def mock_gemini(*args, **kwargs):
        # search_catalog repetido: consume los 3 turnos sin texto final.
        return _tool_response("search_catalog", {"query": MOTO})

    with patch.object(
        brain,
        "_build_paso1_credit_exception_followup",
        side_effect=Paso1CreditExceptionFollowupError("price_unavailable"),
    ), patch.object(brain, "_call_gemini_with_retry_async", side_effect=mock_gemini), \
         patch("app.services.ai_brain.LANGFUSE_AVAILABLE", False), \
         patch("app.services.ai_brain.SDK_AVAILABLE", True):
        result = await brain.pensar_respuesta(
            "Hola, quiero cotizar la Victory New Life a crédito",
            prospect_data=prospect,
            history=[],
        )

    assert "¡Qué pena! Tuve un inconveniente" not in result
    assert "Juan Pablo" in result
    assert "Ficha Tecnica" in result
    assert "$8.329.000" in result


@pytest.mark.asyncio
async def test_8b_credit_exception_short_circuits_before_tool_loop():
    # [BOT-BUILD-FOLLOWUP-PASO3-DETERMINISTIC-009] Inversión explícita del pin
    # 8: con la excepción armada, el backend emite PASO 1 + PASO 3/4 sin que el
    # LLM decida invocar calculate_credit_score.
    brain = _brain()
    prospect = _prospect()

    async def mock_gemini(*args, **kwargs):
        raise AssertionError("El LLM no debe invocarse en el short-circuit 009")

    with patch.object(brain, "_call_gemini_with_retry_async", side_effect=mock_gemini), \
         patch("app.services.ai_brain.LANGFUSE_AVAILABLE", False), \
         patch("app.services.ai_brain.SDK_AVAILABLE", True):
        with pytest.raises(HabeasDataBypassInterrupt) as excinfo:
            await brain.pensar_respuesta(
                "Hola, quiero cotizar la Victory New Life a crédito",
                prospect_data=prospect,
                history=[],
            )

    assert len(excinfo.value.args) == 2
    paso1, followup = str(excinfo.value.args[0]), str(excinfo.value.args[1])
    assert "Ficha Tecnica" in paso1
    assert "¿Te interesa esta moto?" in paso1
    assert "cuotas a 24 meses" in followup
    assert "politica-de-privacidad" in followup
    assert prospect.get("_paso1_credit_exception") is True


# ── Recibo ───────────────────────────────────────────────────────────────────


def test_9_receipt_rejects_degraded_fallback():
    degraded = (
        "¡Qué pena! Tuve un inconveniente procesando esa búsqueda. "
        "¿Me confirmas la moto que tienes en mente para buscarla mejor? 😅\n"
        f"Ficha Tecnica: {MOTO}\n"
        f"💰 Precio: {PRICE}\n"
        f"⭐ Recomendación TOP: {MOTO}\n"
        f"![{MOTO}]({IMAGE})"
    )
    assert not paso1_gate.is_paso1_candidate(degraded, MOTO, image_delivered=True)


def test_10_receipt_accepts_canonical_copy():
    assert paso1_gate.is_paso1_candidate(PASO1_TEXT, MOTO)


# ── Replay y no-regresión 104 ────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_11_replay_incident_first_message_no_fallback():
    brain = _brain()
    prospect = _prospect()

    async def mock_gemini(*args, **kwargs):
        return _tool_response("calculate_credit_score")

    with patch.object(brain, "_call_gemini_with_retry_async", side_effect=mock_gemini), \
         patch("app.services.ai_brain.LANGFUSE_AVAILABLE", False), \
         patch("app.services.ai_brain.SDK_AVAILABLE", True):
        with pytest.raises(HabeasDataBypassInterrupt) as excinfo:
            await brain.pensar_respuesta(
                "Hola, quiero cotizar la Victory New Life a crédito",
                prospect_data=prospect,
                history=[],
            )

    rendered = "\n".join(str(arg) for arg in excinfo.value.args)
    assert "¡Qué pena!" not in rendered
    assert "Juan Pablo" in rendered
    assert "Ficha Tecnica: VICTORY NEW LIFE" in rendered
    assert "$8.329.000" in rendered
    assert IMAGE in rendered
    assert "¿Te interesa esta moto?" in rendered
    assert "cuotas a 24 meses" in rendered
    assert "politica-de-privacidad" in rendered


def test_12_noncredit_first_message_keeps_104_n_plus_one():
    brain = _brain()
    prospect = _prospect(forma_pago="contado")
    phase = brain._determine_funnel_phase(
        prospect,
        [{"role": "user", "content": "Hola, quiero ver la Victory New Life"}],
        texto="Hola, quiero ver la Victory New Life",
    )
    assert phase == "PHASE_1_PROFILING"
    assert not prospect.get("_paso1_credit_exception")

    prospect.update(_receipt())
    phase_after_receipt = brain._determine_funnel_phase(
        prospect,
        [
            {"role": "user", "content": "Hola, quiero ver la Victory New Life"},
            {"role": "model", "content": PASO1_TEXT},
            {"role": "user", "content": "Sí, a crédito"},
        ],
        texto="Sí, a crédito",
    )
    assert phase_after_receipt == "PHASE_2_HABEAS_DATA"


# ── Router híbrido: hint de excepción (184) ──────────────────────────────────


@pytest.mark.asyncio
async def test_13_routing_hint_carries_credit_exception():
    brain = _brain()
    prospect = _prospect()
    captured = {}

    async def mock_gemini(*args, **kwargs):
        captured["routing_hint"] = kwargs.get("routing_hint")
        return _tool_response("calculate_credit_score")

    # [BOT-BUILD-FOLLOWUP-PASO3-DETERMINISTIC-009] El pin verifica el hint
    # cuando el LLM SÍ se invoca: se fuerza un fallo controlado del
    # short-circuit (sin datos inventados) para ejercitar ese camino.
    with patch.object(
        brain,
        "_build_paso1_credit_exception_followup",
        side_effect=Paso1CreditExceptionFollowupError("price_unavailable"),
    ), patch.object(brain, "_call_gemini_with_retry_async", side_effect=mock_gemini), \
         patch("app.services.ai_brain.LANGFUSE_AVAILABLE", False), \
         patch("app.services.ai_brain.SDK_AVAILABLE", True):
        with pytest.raises(HabeasDataBypassInterrupt):
            await brain.pensar_respuesta(
                "Hola, quiero cotizar la Victory New Life a crédito",
                prospect_data=prospect,
                history=[],
            )

    hint = captured["routing_hint"]
    assert hint is not None
    assert hint.credit_exception is True
    # L2: el flag sobrevive a la re-evaluación de fase de _create_tools.
    assert prospect.get("_paso1_credit_exception") is True


@pytest.mark.asyncio
async def test_14_internal_credit_exception_flag_not_leaked_to_prompt():
    brain = _brain()
    prospect = _prospect(_catalog_top_name="SENTINEL_CATALOG_LEAK")
    captured = {"prompts": []}

    async def mock_gemini(*args, **kwargs):
        prompt = kwargs.get("contents")
        if prompt is None and len(args) > 1:
            prompt = args[1]
        captured["prompts"].append(prompt)
        return _tool_response("calculate_credit_score")

    # [BOT-BUILD-FOLLOWUP-PASO3-DETERMINISTIC-009] Igual que el pin 13: el
    # contrato de no-fuga se ejerce en el camino donde el prompt se construye.
    with patch.object(
        brain,
        "_build_paso1_credit_exception_followup",
        side_effect=Paso1CreditExceptionFollowupError("price_unavailable"),
    ), patch.object(brain, "_call_gemini_with_retry_async", side_effect=mock_gemini), \
         patch("app.services.ai_brain.LANGFUSE_AVAILABLE", False), \
         patch("app.services.ai_brain.SDK_AVAILABLE", True):
        with pytest.raises(HabeasDataBypassInterrupt):
            await brain.pensar_respuesta(
                "Hola, quiero cotizar la Victory New Life a crédito",
                prospect_data=prospect,
                history=[],
            )

    # La fixture debe haber inyectado ambos datos internos: sin esto, las
    # aserciones de no-fuga serían vacuas.
    assert prospect.get("_paso1_credit_exception") is True
    assert prospect.get("_catalog_top_name") == "SENTINEL_CATALOG_LEAK"

    prompts = captured["prompts"]
    assert prompts
    string_prompts = [prompt for prompt in prompts if isinstance(prompt, str)]
    assert string_prompts
    assert all(prompt for prompt in string_prompts)
    assert any("VICTORY NEW LIFE" in prompt for prompt in string_prompts)

    for prompt in string_prompts:
        assert "_paso1_credit_exception" not in prompt
        assert "_catalog_top_name" not in prompt
        assert "SENTINEL_CATALOG_LEAK" not in prompt


# ── Router híbrido: ids de tool calls ────────────────────────────────────────


def test_hybrid_response_to_shim_assigns_tool_call_ids():
    shim = _response_to_shim(_tool_response("search_catalog", {"query": MOTO}))
    assert shim._tool_calls
    assert shim._tool_calls[0].get("id")
    assert shim._tool_calls[0]["name"] == "search_catalog"


def test_hybrid_to_openai_messages_tolerates_missing_id():
    chat = DualProviderChat(facade=MagicMock(_role="agentic"), model="test-model")
    shim = _response_to_shim(_tool_response("search_catalog", {"query": MOTO}))
    legacy_calls = [
        {"name": call["name"], "args": call["args"]} for call in shim._tool_calls
    ]
    chat._history = [
        {"role": "user", "parts": []},
        {
            "role": "model",
            "parts": _response_shim_to_parts(shim),
            "tool_calls": legacy_calls,
        },
    ]
    messages = chat.to_openai_messages()
    assistant = next(msg for msg in messages if msg.get("tool_calls"))
    assert assistant["tool_calls"][0]["id"]
    assert assistant["tool_calls"][0]["function"]["name"] == "search_catalog"


def test_hybrid_gemini_tool_call_to_deepseek_conversion_does_not_raise():
    chat = DualProviderChat(facade=MagicMock(_role="agentic"), model="test-model")
    shim = _response_to_shim(_tool_response("search_catalog", {"query": MOTO}))
    legacy_calls = [
        {"name": call["name"], "args": call["args"]} for call in shim._tool_calls
    ]
    chat._history = [
        {"role": "user", "parts": []},
        {
            "role": "model",
            "parts": _response_shim_to_parts(shim),
            "tool_calls": legacy_calls,
        },
    ]
    messages, _ = _build_openai_messages(
        contents=[], config=None, chat_history=chat
    )
    assert any(msg.get("tool_calls") for msg in messages)


@pytest.mark.asyncio
async def test_habeas_bypass_two_payload_split():
    primary, followup = await _split_habeas_bypass(
        HabeasDataBypassInterrupt("PASO 1", "PASO 3/4")
    )
    assert primary == "PASO 1"
    assert followup == "PASO 3/4"


@pytest.mark.asyncio
async def test_habeas_bypass_single_payload_compatibility():
    primary, followup = await _split_habeas_bypass(
        HabeasDataBypassInterrupt("cuota + Habeas")
    )
    assert primary == "cuota + Habeas"
    assert followup == ""
