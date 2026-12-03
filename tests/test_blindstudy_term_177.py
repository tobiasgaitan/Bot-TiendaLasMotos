"""
[BOT-BUILD-BLINDSTUDY-TERM-177] Plazo solicitado en estudio ciego.

Causa secundaria del defecto de plazo 36: el motor y el copy quemaban 24.
Estos pines certifican:
  - extracción pura de plazo (12–72, default 24, fuera de rango → 24 + log);
  - `plazo_meses` opcional en la declaración de `calculate_credit_score`;
  - la rama ciega ejecuta el motor con el plazo pedido y el copy lo refleja;
  - el intercepto determinista evita retroceder a identidad/Habeas.
"""

from __future__ import annotations

import logging

import pytest
from unittest.mock import MagicMock, patch

from app.core.exceptions import HabeasDataBypassInterrupt
from app.services import credit_term
from app.services.ai_brain import CerebroIA, _resolve_credit_term
from app.services.config_service import config_service
from app.services.financial_service import financial_service


# ── Extracción pura ──────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "text,expected",
    [
        ("¿y a 36 cuotas en cuánto queda?", 36),
        ("mejor a 48 meses", 48),
        ("en 12 meses", 12),
        ("a 72 cuotas", 72),
        ("cuota a 24 meses", 24),
        ("¿cuánto vale la cuota?", 24),
        ("precio 8.500.000", 24),
        ("a 36 millones", 24),
        ("mejor 36", 36),
        ("y a 36", 36),
        ("48", 24),
    ],
)
def test_extract_requested_term(text, expected):
    assert credit_term.extract_requested_term(text, []) == expected


def test_extract_requested_term_out_of_range_defaults_24(caplog):
    caplog.set_level(logging.WARNING, logger="app.services.credit_term")

    assert credit_term.extract_requested_term("a 6 meses", []) == 24
    assert credit_term.extract_requested_term("a 84 cuotas", []) == 24
    assert "[TERM] default_24" in caplog.text


def test_extract_requested_term_uses_last_user_message_and_ignores_bot():
    history = [
        {"role": "user", "content": "a 24 meses"},
        {"role": "model", "content": "las cuotas a 60 meses son..."},
        {"role": "user", "content": "mejor a 48 cuotas"},
    ]

    assert credit_term.extract_requested_term("sí", history) == 48
    assert credit_term.extract_requested_term(
        "sí", [{"role": "model", "content": "a 60 meses"}]
    ) == 24


def test_has_explicit_term_request_ignores_prices_and_millions():
    assert credit_term.has_explicit_term_request("¿y a 36 cuotas?") is True
    assert credit_term.has_explicit_term_request("precio 8.500.000") is False
    assert credit_term.has_explicit_term_request("a 36 millones") is False
    assert credit_term.has_explicit_term_request(
        "sí", [{"role": "user", "content": "a 48 cuotas"}]
    ) is True
    assert credit_term.has_explicit_term_request(
        "sí", [{"role": "model", "content": "a 60 meses"}]
    ) is False


def test_resolve_credit_term_priority_and_fallback(caplog):
    caplog.set_level(logging.WARNING, logger="app.services.ai_brain")

    assert _resolve_credit_term(36, fallback=24) == 36
    assert _resolve_credit_term("48", fallback=24) == 48
    assert _resolve_credit_term(None, fallback=36) == 36
    assert _resolve_credit_term(84, fallback=24) == 24
    assert _resolve_credit_term("abc", fallback=24) == 24
    assert "[TERM] default_24" in caplog.text


# ── Declaración de la tool ───────────────────────────────────────────────────

def test_credit_tool_declares_optional_term_12_to_72():
    cerebro = CerebroIA()
    with patch("app.services.ai_brain.SDK_AVAILABLE", True):
        tools = cerebro._create_tools({})

    declarations = [
        decl for tool in (tools or []) for decl in (tool.function_declarations or [])
    ]
    credit = next((d for d in declarations if d.name == "calculate_credit_score"), None)
    assert credit is not None

    prop = credit.parameters.properties["plazo_meses"]
    assert prop.type.name == "INTEGER"
    assert prop.minimum == 12
    assert prop.maximum == 72
    assert "plazo_meses" not in (credit.parameters.required or [])


# ── Rama ciega: motor y copy con el plazo pedido ─────────────────────────────

class _MockFunctionCall:
    def __init__(self, name, args):
        self.name = name
        self.args = args


class _MockPart:
    def __init__(self, function_call=None, text=""):
        self.function_call = function_call
        self.text = text


class _MockContent:
    def __init__(self, parts):
        self.parts = parts


class _MockCandidate:
    def __init__(self, content):
        self.content = content


class _MockResponse:
    def __init__(self, candidates):
        self.candidates = candidates


def _build_blind_brain():
    cerebro = CerebroIA()
    cerebro.client = MagicMock()
    cerebro._model_id = "gemini-2.0-flash"

    mock_catalog = MagicMock()
    mock_catalog.search_items.return_value = [
        {
            "name": "TVS Sport 100",
            "price": "$9.969.000.*",
            "raw_price": None,
            "category": "Urban",
            "image_url": "https://img.url",
            "summary": "Excelente moto urbana.",
        }
    ]
    cerebro._catalog_service = mock_catalog
    cerebro.motor_financiero = financial_service
    return cerebro


_BRILLA_CONFIG = {
    "fngRate": 0.0,
    "coverageRate": 4.0,
    "lifeInsuranceValue": 15000.0,
    "lifeInsuranceType": "fixed",
    "brillaManagementRate": 5.0,
    "interestRate": 1.91,
    "rows": [
        {
            "registrationCreditGeneral": 760000,
            "factors": {"48": 0.035678, "24": 0.0523336, "36": 0.041234},
            "maxCC": 99,
            "id": "0-99",
            "minCC": 0,
        },
        {
            "registrationCreditGeneral": 840000,
            "factors": {"48": 0.035678, "24": 0.0523336, "36": 0.041234},
            "maxCC": 124,
            "id": "100-124",
            "minCC": 100,
        },
        {
            "registrationCreditGeneral": 920000,
            "factors": {"48": 0.035678, "24": 0.0523336, "36": 0.041234},
            "maxCC": 200,
            "category": "URBANA Y/O TRABAJO",
            "id": "125-200",
            "minCC": 125,
        },
        {
            "registrationCreditGeneral": 1120000,
            "factors": {"48": 0.035678, "24": 0.0523336, "36": 0.041234},
            "maxCC": 9999,
            "id": "gt-200",
            "minCC": 201,
        },
    ],
}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tool_args", [{"plazo_meses": 36}, {}, {"plazo_meses": 24}]
)
async def test_blind_branch_uses_requested_term_in_engine_and_copy(tool_args):
    """El texto 'a 36 cuotas' manda sobre el tool-args (incluido un 24 erróneo)."""
    cerebro = _build_blind_brain()
    fc = _MockFunctionCall(name="calculate_credit_score", args=dict(tool_args))
    gemini_response = _MockResponse(
        candidates=[_MockCandidate(content=_MockContent(parts=[_MockPart(function_call=fc)]))]
    )
    spy_calculate = MagicMock(wraps=financial_service.calculate_payment)

    async def mock_call(*args, **kwargs):
        return gemini_response

    prospect = {
        "exists": True,
        "nombre": "Pedro",
        "ciudad": "Cali",
        "moto_interest": "TVS Sport 100",
        "forma_pago": "Crédito",
    }

    with patch.object(cerebro, "_call_gemini_with_retry_async", new=mock_call), \
         patch.object(financial_service, "calculate_payment", new=spy_calculate), \
         patch.object(config_service, "get_financial_entity_config", return_value=_BRILLA_CONFIG), \
         patch.object(config_service, "get_financial_matrix", return_value=_BRILLA_CONFIG["rows"]), \
         patch.object(config_service, "get_financial_config", return_value=_BRILLA_CONFIG), \
         patch.object(config_service, "get_registration_cost", return_value=840000.0):
        with pytest.raises(HabeasDataBypassInterrupt) as exc_info:
            await cerebro.pensar_respuesta("¿y a 36 cuotas?", prospect_data=prospect)

    spy_calculate.assert_called_once_with(
        precio=9129000.0,
        inicial=996900.0,
        plazo_meses=36,
        entidad="Brilla de Gases",
        moto_cc=0.0,
        category="Urban",
    )
    response = str(exc_info.value.args[0])
    assert "a 36 meses" in response
    assert "a 24 meses" not in response


# ── Intercepto determinista: no retrocede a identidad ────────────────────────

@pytest.mark.asyncio
async def test_term_change_prompt_overrides_identity_mandate():
    cerebro = CerebroIA()
    cerebro.client = MagicMock()
    cerebro._catalog_service = None

    prospect = {
        "exists": True,
        "nombre": "",
        "ciudad": "",
        "habeas_data_accepted": True,
        "habeas_data_accepted_source": "explicit_user_affirmative",
        "habeas_data_accepted_sent": True,
        "forma_pago": "Crédito",
        "moto_interest": "TVS Sport 100",
    }

    captured = []

    async def fake_gemini(func, *args, **kwargs):
        captured.append(str(args[0] if args else kwargs.get("contents")))
        return _MockResponse(
            candidates=[
                _MockCandidate(
                    content=_MockContent(
                        parts=[_MockPart(text="Con gusto, te confirmo la cuota solicitada.")]
                    )
                )
            ]
        )

    with patch.object(cerebro, "_call_gemini_with_retry_async", new=fake_gemini):
        await cerebro._generate_with_retry_async(
            "¿y a 36 cuotas?",
            context="",
            prospect_data=prospect,
            history=[],
        )

    assert captured
    prompt = captured[0]
    assert "[CAMBIO DE PLAZO DETECTADO" in prompt
    assert "plazo_meses=36" in prompt
    assert "a 36 meses" in prompt
    assert "El sistema requiere el nombre del prospecto" not in prompt
    assert "Cierre tu mensaje pidiendo su nombre" not in prompt
    # El LLM respondió sin tool → turno forzado determinista con el plazo.
    assert len(captured) == 2
    assert "plazo_meses=36" in captured[1]
