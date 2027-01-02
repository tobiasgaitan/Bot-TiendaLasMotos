"""
[BOT-BUILD-BLINDSTUDY-ARGS-FAQ-183-A] Replay del turno 183.

Turno real (2026-12-03 04:29 UTC, +573192564288):
  "ok, una duda y el credto a 36 meses, en cuanto queda la cuota?"
  Matriz COMPLETA, Habeas aceptado, Victory New Life, score 715.

[BOT-BUILD-CIERRE-RUTA-LEGACY-H1] Re-scoping:
  - route-1 (score 750): conserva la simulación Brilla, inicial en pesos,
    cuota y 36 meses. Es el contrato numérico del 183.
  - route-2 (score 715): el incidente real. No cotiza; emite R2 (revisión
    humana) y no inyecta COPY_PASO_3 ni cuota.

Contrato route-1:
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
    """Solo expone evaluate_profile; calculate_payment cae al servicio real.

    [BOT-BUILD-CIERRE-RUTA-LEGACY-H1] El replay 183 se re-scopea: la simulación
    de cuota es route-1 (750). El incidente 715 es route-2 y no cotiza.
    """

    def __init__(self, score=750, cierre_ruta=1):
        self._score = score
        self._cierre_ruta = cierre_ruta

    def evaluate_profile(self, **kwargs):
        return {
            "score": self._score,
            "strategy": "BANCO",
            "entity": "Banco de Bogotá",
            "rate_key": "banco",
            "link_url": "https://slm.bancodebogota.com/mctn45s5",
            "requires_aval": False,
            "cierre_ruta": self._cierre_ruta,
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
    """Route-1 (score 750): contrato numérico del 183 intacto."""
    cerebro = CerebroIA()
    cerebro.client = MagicMock()
    cerebro._catalog_service = _CatalogStub()
    cerebro.motor_financiero = _ProfileMotor(score=750, cierre_ruta=1)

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


@pytest.mark.asyncio
async def test_replay_h1_route2_does_not_quote_banco() -> None:
    """[BOT-BUILD-CIERRE-RUTA-LEGACY-H1] Replay del incidente real 04:29:
    score 715 → R2 (revisión humana), sin COPY_PASO_3 ni cuota."""
    cerebro = CerebroIA()
    cerebro.client = MagicMock()
    cerebro._catalog_service = _CatalogStub()
    cerebro.motor_financiero = _ProfileMotor(score=715, cierre_ruta=2)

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

    async def fake_gemini(func, *args, **kwargs):
        payload = args[0] if args else None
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
                                    "¡Perfecto! Para continuar con el estudio, "
                                    "envíame una foto clara de tu Cédula, PPT o "
                                    "Cédula de Extranjería. Un compañero revisará "
                                    "estos datos y se contactará contigo."
                                )
                            )
                        ]
                    )
                )
            ]
        )

    spy_calculate = MagicMock(wraps=financial_service.calculate_payment)

    with patch.object(cerebro, "_call_gemini_with_retry_async", new=fake_gemini), \
         patch.object(financial_service, "calculate_payment", new=spy_calculate):
        await cerebro._generate_with_retry_async(
            TEXTO,
            context="",
            prospect_data=prospect,
            history=[],
            forced_phase="PHASE_3_CREDIT_PROFILING",
        )

    # R2 no simula cuota: el motor de pago no se invoca.
    spy_calculate.assert_not_called()

    # El function_response inyecta el copy R2 y ningún artefacto R1.
    function_payload = captured_payloads[-1]
    result = function_payload[0].function_response.response["result"]
    assert "¡Perfecto! Un compañero se contactará contigo para ayudarte con el siguiente paso del estudio de crédito." in result
    assert "Cédula, PPT o Cédula de Extranjería" in result
    assert "COPY_PASO_3" not in result
    assert "cuotas a" not in result
    assert "Link de Pre-aprobación" not in result
    assert "$345,588" not in result
    assert "inicial" not in result.lower()

    # El marcador transitorio lleva la ruta correcta y no hay contexto de cuota.
    score_resultado = prospect.get("_score_resultado", {})
    assert score_resultado.get("cierre_ruta") == 2, score_resultado
    assert score_resultado.get("score") == 715, score_resultado
    assert "financial_context" not in prospect
