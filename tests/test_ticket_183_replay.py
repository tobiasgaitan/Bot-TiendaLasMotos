"""
[BOT-BUILD-BLINDSTUDY-ARGS-FAQ-183-A] Replay del turno 183.

Turno real (2026-12-03 04:29 UTC, +573192564288):
  "ok, una duda y el credto a 36 meses, en cuanto queda la cuota?"
  Matriz COMPLETA, Habeas aceptado, Victory New Life, score 715.

Contrato post-fix:
  - la simulación usa Brilla de Gases y la inicial en pesos (10% del precio full);
  - calculate_payment recibe $7.549.000 (neto) + $832.900 + 36m;
  - la cuota es $345.588 y el copy dice el MONTO de la inicial y 36 meses;
  - no aparece "10%" ni "a 24 meses".
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from app.services.ai_brain import CerebroIA
from app.services.config_service import config_service
from app.services.financial_service import financial_service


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


class _CatalogStub:
    def search_items(self, name):
        return [
            {
                "name": "VICTORY NEW LIFE",
                "raw_price": 8_329_000,
                "price": 7_549_000,
                "cc": 110,
                "category": "motos",
            }
        ]


class _ProfileMotor:
    """Solo expone evaluate_profile; calculate_payment cae al servicio real."""

    def evaluate_profile(self, **kwargs):
        return {
            "score": 715,
            "strategy": "BANCO",
            "entity": "Banco de Bogotá",
            "rate_key": "banco",
            "link_url": "https://slm.bancodebogota.com/mctn45s5",
            "requires_aval": False,
        }


_BRILLA_CONFIG = {
    "fngRate": 0.0,
    "coverageRate": 4.0,
    "lifeInsuranceValue": 15000.0,
    "lifeInsuranceType": "fixed",
    "brillaManagementRate": 5.0,
    "interestRate": 1.91,
}

TEXTO = "ok, una duda y el credto a 36 meses, en cuanto queda la cuota?"


@pytest.mark.asyncio
async def test_replay_183_uses_brilla_amount_initial_and_36_months() -> None:
    cerebro = CerebroIA()
    cerebro.client = MagicMock()
    cerebro._catalog_service = _CatalogStub()
    cerebro.motor_financiero = _ProfileMotor()

    prospect = {
        "exists": True,
        "nombre": "Maria",
        "ciudad": "Ciénaga",
        "phone": "+573192564288",
        "moto_interest": "Victory New Life",
        "moto_confirmada": True,
        "forma_pago": "Crédito",
        "habeas_data_accepted": True,
        "ocupacion": "Impulsadora",
        "contrato": "Término fijo",
        "ingresos_mensuales": 1_705_905,
        "gastos_mensuales": 500_000,
        "vivienda": "Propia",
        "plan_celular": "Sí",
        "tiene_gas_natural": "Sí",
        "datacredito": "No sé",
    }

    captured_payloads: list = []
    captured_hints: list = []

    async def fake_gemini(func, *args, **kwargs):
        payload = args[0] if args else None
        captured_hints.append(kwargs.get("routing_hint"))
        if not captured_payloads:
            captured_payloads.append("main")
            return _MockResponse(
                candidates=[
                    _MockCandidate(
                        content=_MockContent(
                            parts=[
                                _MockPart(
                                    function_call=_MockFunctionCall(
                                        "calculate_credit_score",
                                        {"plazo_meses": 24},
                                    )
                                )
                            ]
                        )
                    )
                ]
            )
        captured_payloads.append(payload)
        return _MockResponse(
            candidates=[
                _MockCandidate(
                    content=_MockContent(
                        parts=[
                            _MockPart(
                                text=(
                                    "Si te interesa a crédito con la inicial de "
                                    "$832,900, las cuotas a 36 meses serían "
                                    "aproximadamente de $345,588 (incluye SOAT y "
                                    "Matrícula). *Nota: Este es un valor aproximado.*"
                                )
                            )
                        ]
                    )
                )
            ]
        )

    spy_calculate = MagicMock(wraps=financial_service.calculate_payment)

    with patch.object(cerebro, "_call_gemini_with_retry_async", new=fake_gemini), \
         patch.object(financial_service, "calculate_payment", new=spy_calculate), \
         patch.object(config_service, "get_financial_entity_config", return_value=_BRILLA_CONFIG), \
         patch.object(config_service, "get_financial_config", return_value={}), \
         patch.object(config_service, "get_registration_cost", return_value=780_000):
        await cerebro._generate_with_retry_async(
            TEXTO,
            context="",
            prospect_data=prospect,
            history=[],
            forced_phase="PHASE_3_CREDIT_PROFILING",
        )

    # 1. La simulación ejecuta el motor con el precio neto, la inicial en pesos
    #    y la entidad de paridad web.
    spy_calculate.assert_called_once()
    kwargs = spy_calculate.call_args.kwargs
    assert kwargs["precio"] == 7_549_000.0
    assert kwargs["inicial"] == 832_900.0
    assert kwargs["plazo_meses"] == 36
    assert kwargs["entidad"] == "Brilla de Gases"

    # 2. El function_response lleva monto de inicial, plazo y cuota exactos.
    function_payload = captured_payloads[-1]
    result = function_payload[0].function_response.response["result"]
    assert "Inicial: $832,900" in result
    assert "Plazo: 36 meses" in result
    assert "$345,588" in result
    assert "10%" not in result
    assert "a 24 meses" not in result

    # 2b. El turno post-tool declara routing_hint para no caer en R6 (FAQ).
    post_tool_hint = captured_hints[-1]
    assert post_tool_hint is not None
    assert post_tool_hint.post_credit_tool is True
    assert post_tool_hint.siguiente_pendiente == "COMPLETO"
    assert post_tool_hint.term_request_known is True

    # 3. Contexto numérico para el Juez (C2/C10).
    assert prospect["financial_context"] == {
        "precio": 8_329_000.0,
        "inicial": 832_900.0,
        "plazo_meses": 36,
        "entidad": "Brilla de Gases",
        "cuota": 345_588.0,
    }
