"""
[BOT-BUILD-CIERRE-RUTA-LEGACY-H1] Pines de la ruta de cierre en la rama legacy.

Contrato:
  - `FinancialService.evaluate_profile` expone `cierre_ruta` resuelto por el
    SSOT `ScoringService.resolve_cierre_route`.
  - La rama legacy de `CerebroIA` resuelve/valida la ruta y hace fail-closed a
    R2 cuando el motor no la expone o el score no es numérico.
  - El replay 183 se re-scopea: route-1 (750) conserva la simulación; route-2
    (715) emite revisión humana y no cotiza (ver test_ticket_183_replay.py).

Denominador: 20 pines (18 base + 2 fail-closed por excepción del SSOT).
"""

from __future__ import annotations

import logging
from unittest.mock import MagicMock, patch

import pytest

from app.services.ai_brain import CerebroIA
from app.services.financial_service import FinancialService
from app.services.judge_service import JudgeService
from app.services.scoring_service import ScoringService


# ──────────────────────────────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────────────────────────────

class _FixedScoreScoring(ScoringService):
    """ScoringService real con score controlado (determine/route reales)."""

    def __init__(self, score):
        self._fixed_score = score

    def calculate_score(self, **kwargs):
        return self._fixed_score


class _BadRouteScoring(_FixedScoreScoring):
    """Simula un SSOT que devuelve un valor no contractual."""

    def resolve_cierre_route(self, score, tiene_gas_natural=False):
        return MagicMock()


class _RaisingRouteScoring(_FixedScoreScoring):
    """Simula un SSOT que lanza excepción."""

    def resolve_cierre_route(self, score, tiene_gas_natural=False):
        raise RuntimeError("SSOT down")


class _LegacyMotor:
    """Motor legacy mínimo: solo `evaluate_profile`."""

    def __init__(self, result):
        self._result = result
        self.calls: list = []

    def evaluate_profile(self, **kwargs):
        self.calls.append(kwargs)
        return dict(self._result)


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


TEXTO = "ok, una duda y el credito a 36 meses, en cuanto queda la cuota?"


def _financial_with_score(score):
    financial = FinancialService()
    financial._config_service = MagicMock()
    financial._config_service.get_partners_config.return_value = {}
    financial._scoring_service = _FixedScoreScoring(score)
    return financial


def _base_prospect(**overrides):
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
    prospect.update(overrides)
    return prospect


async def _run_legacy_turn(motor, tool_args, prospect):
    """Ejecuta un turno con tool-call y devuelve el function_response."""
    cerebro = CerebroIA()
    cerebro.client = MagicMock()
    cerebro._catalog_service = _CatalogStub()
    cerebro.motor_financiero = motor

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
                                        "calculate_credit_score", tool_args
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
                    content=_MockContent([_MockPart(text="Ok")])
                )
            ]
        )

    payment_helper = MagicMock(return_value={"cuota_mensual": 345_588})

    with patch.object(cerebro, "_call_gemini_with_retry_async", new=fake_gemini), \
         patch.object(cerebro, "_calculate_payment_helper", new=payment_helper):
        await cerebro._generate_with_retry_async(
            TEXTO,
            context="",
            prospect_data=prospect,
            history=[],
            forced_phase="PHASE_3_CREDIT_PROFILING",
        )

    function_payload = captured_payloads[-1]
    result = function_payload[0].function_response.response["result"]
    return result, prospect, payment_helper


# ──────────────────────────────────────────────────────────────────────
# 1-6. Contrato de FinancialService.evaluate_profile (Capa A)
# ──────────────────────────────────────────────────────────────────────

def test_evaluate_profile_715_returns_route_2():
    financial = _financial_with_score(715)
    result = financial.evaluate_profile({"tiene_gas_natural": "Sí"})

    assert result["score"] == 715
    assert result["strategy"] == "BANCO"
    assert result["entity"] == "Banco de Bogotá"
    assert result["cierre_ruta"] == 2


def test_evaluate_profile_750_returns_route_1():
    financial = _financial_with_score(750)
    result = financial.evaluate_profile({"tiene_gas_natural": "Sí"})

    assert result["score"] == 750
    assert result["cierre_ruta"] == 1


def test_evaluate_profile_499_gas_si_returns_route_3():
    financial = _financial_with_score(499)
    result = financial.evaluate_profile({"tiene_gas_natural": "Sí"})

    assert result["score"] == 499
    assert result["cierre_ruta"] == 3


def test_evaluate_profile_499_gas_no_returns_route_4():
    financial = _financial_with_score(499)
    result = financial.evaluate_profile({"tiene_gas_natural": "No"})

    assert result["score"] == 499
    assert result["cierre_ruta"] == 4


def test_evaluate_profile_route_is_int_or_none():
    financial = _financial_with_score(715)
    financial._scoring_service = _BadRouteScoring(715)

    result = financial.evaluate_profile({"tiene_gas_natural": "Sí"})

    assert result["cierre_ruta"] is None


def test_evaluate_profile_ssot_exception_returns_none():
    financial = _financial_with_score(715)
    financial._scoring_service = _RaisingRouteScoring(715)

    result = financial.evaluate_profile({"tiene_gas_natural": "Sí"})

    assert result["cierre_ruta"] is None


def test_evaluate_profile_has_gas_natural_alias():
    financial = _financial_with_score(499)
    result = financial.evaluate_profile({"has_gas_natural": "Sí"})

    assert result["cierre_ruta"] == 3


def test_financial_service_resolve_cierre_route_delegates():
    financial = _financial_with_score(715)

    assert financial.resolve_cierre_route(715, "Sí") == 2
    assert financial.resolve_cierre_route(750, "Sí") == 1


# ──────────────────────────────────────────────────────────────────────
# 8-13. Rama legacy de CerebroIA (Capa A + B)
# ──────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_legacy_branch_715_injects_r2_copy_and_no_cuota():
    motor = _LegacyMotor(
        {
            "score": 715,
            "strategy": "BANCO",
            "entity": "Banco de Bogotá",
            "rate_key": "banco",
            "link_url": "https://slm.bancodebogota.com/mctn45s5",
            "requires_aval": False,
        }
    )
    result, prospect, payment_helper = await _run_legacy_turn(
        motor, {"plazo_meses": 24, "tiene_gas_natural": "Sí"}, _base_prospect()
    )

    assert "¡Perfecto! Un compañero se contactará contigo para ayudarte con el siguiente paso del estudio de crédito." in result
    assert "Cédula, PPT o Cédula de Extranjería" in result
    assert "COPY_PASO_3" not in result
    assert "cuotas a" not in result
    assert "Link de Pre-aprobación" not in result
    payment_helper.assert_not_called()
    assert prospect["_score_resultado"]["cierre_ruta"] == 2


@pytest.mark.asyncio
async def test_legacy_branch_750_injects_r1_copy():
    motor = _LegacyMotor(
        {
            "score": 750,
            "strategy": "BANCO",
            "entity": "Banco de Bogotá",
            "rate_key": "banco",
            "link_url": "https://slm.bancodebogota.com/mctn45s5",
            "requires_aval": False,
            "cierre_ruta": 1,
        }
    )
    result, prospect, payment_helper = await _run_legacy_turn(
        motor, {"plazo_meses": 24, "tiene_gas_natural": "Sí"}, _base_prospect()
    )

    assert "COPY_PASO_3" in result
    assert "Link de Pre-aprobación" in result
    payment_helper.assert_called_once()
    assert prospect["_score_resultado"]["cierre_ruta"] == 1


@pytest.mark.asyncio
async def test_legacy_branch_499_gas_si_injects_r3_mandate():
    motor = _LegacyMotor(
        {
            "score": 499,
            "strategy": "BRILLA",
            "entity": "Brilla de Gases",
            "rate_key": None,
            "link_url": None,
            "requires_aval": False,
        }
    )
    result, prospect, payment_helper = await _run_legacy_turn(
        motor, {"plazo_meses": 36, "tiene_gas_natural": "Sí"}, _base_prospect()
    )

    assert "Cédula original" in result
    assert "recibos del gas natural" in result
    assert "COPY_PASO_3" not in result
    payment_helper.assert_not_called()
    assert prospect["_score_resultado"]["cierre_ruta"] == 3


@pytest.mark.asyncio
async def test_legacy_branch_499_gas_no_injects_r4_copy():
    motor = _LegacyMotor(
        {
            "score": 499,
            "strategy": "BRILLA",
            "entity": "Brilla de Gases",
            "rate_key": None,
            "link_url": None,
            "requires_aval": False,
        }
    )
    result, prospect, payment_helper = await _run_legacy_turn(
        motor, {"plazo_meses": 36, "tiene_gas_natural": "No"},
        _base_prospect(tiene_gas_natural="No")
    )

    assert "no es posible aprobar el crédito" in result
    assert result.rstrip().endswith(
        "Lastimosamente por esta ocasión no es posible aprobar el crédito por las políticas de nuestros aliados financieros."
    )
    assert "COPY_PASO_3" not in result
    payment_helper.assert_not_called()
    assert prospect["_score_resultado"]["cierre_ruta"] == 4


@pytest.mark.asyncio
async def test_score_marker_has_route():
    motor = _LegacyMotor(
        {
            "score": 715,
            "strategy": "BANCO",
            "entity": "Banco de Bogotá",
            "rate_key": "banco",
            "link_url": "https://slm.bancodebogota.com/mctn45s5",
            "requires_aval": False,
            "cierre_ruta": 2,
        }
    )
    _, prospect, _ = await _run_legacy_turn(
        motor, {"plazo_meses": 36, "tiene_gas_natural": "Sí"}, _base_prospect()
    )

    marker = prospect["_score_resultado"]
    assert marker["score"] == 715
    assert marker["strategy"] == "BANCO"
    assert marker["entity"] == "Banco de Bogotá"
    assert marker["cierre_ruta"] == 2


# ──────────────────────────────────────────────────────────────────────
# 14-17. Defensa en profundidad (Capa B)
# ──────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_legacy_branch_missing_route_fail_closed_r2(caplog):
    motor = _LegacyMotor(
        {
            "score": 715,
            "strategy": "BANCO",
            "entity": "Banco de Bogotá",
            "rate_key": "banco",
            "link_url": "https://slm.bancodebogota.com/mctn45s5",
            "requires_aval": False,
        }
    )
    with caplog.at_level(logging.INFO, logger="app.services.ai_brain"):
        result, prospect, payment_helper = await _run_legacy_turn(
            motor, {"plazo_meses": 36, "tiene_gas_natural": "Sí"}, _base_prospect()
        )

    assert "¡Perfecto! Un compañero se contactará contigo para ayudarte con el siguiente paso del estudio de crédito." in result
    assert "COPY_PASO_3" not in result
    payment_helper.assert_not_called()
    assert prospect["_score_resultado"]["cierre_ruta"] == 2
    assert "[CIERRE-RUTA-LEGACY-H1]" in caplog.text
    assert "source=ssot" in caplog.text


@pytest.mark.asyncio
async def test_legacy_branch_non_numeric_score_fail_closed_r2(caplog):
    motor = _LegacyMotor(
        {
            "score": MagicMock(),
            "strategy": "BANCO",
            "entity": "Banco de Bogotá",
            "rate_key": "banco",
            "link_url": "https://slm.bancodebogota.com/mctn45s5",
            "requires_aval": False,
        }
    )
    with caplog.at_level(logging.INFO, logger="app.services.ai_brain"):
        result, prospect, payment_helper = await _run_legacy_turn(
            motor, {"plazo_meses": 36, "tiene_gas_natural": "Sí"}, _base_prospect()
        )

    assert "¡Perfecto! Un compañero se contactará contigo para ayudarte con el siguiente paso del estudio de crédito." in result
    assert "COPY_PASO_3" not in result
    payment_helper.assert_not_called()
    assert prospect["_score_resultado"]["cierre_ruta"] == 2
    assert "source=fail_closed" in caplog.text


@pytest.mark.asyncio
async def test_legacy_branch_ssot_exception_fail_closed_r2(caplog):
    motor = _LegacyMotor(
        {
            "score": 715,
            "strategy": "BANCO",
            "entity": "Banco de Bogotá",
            "rate_key": "banco",
            "link_url": "https://slm.bancodebogota.com/mctn45s5",
            "requires_aval": False,
        }
    )
    with patch(
        "app.services.ai_brain.scoring_service.resolve_cierre_route",
        side_effect=RuntimeError("SSOT down"),
    ), caplog.at_level(logging.INFO, logger="app.services.ai_brain"):
        result, prospect, payment_helper = await _run_legacy_turn(
            motor, {"plazo_meses": 36, "tiene_gas_natural": "Sí"}, _base_prospect()
        )

    assert "¡Perfecto! Un compañero se contactará contigo para ayudarte con el siguiente paso del estudio de crédito." in result
    assert "COPY_PASO_3" not in result
    payment_helper.assert_not_called()
    assert prospect["_score_resultado"]["cierre_ruta"] == 2
    assert "source=fail_closed" in caplog.text


@pytest.mark.asyncio
async def test_legacy_branch_uses_crm_gas_when_llm_omits():
    motor = _LegacyMotor(
        {
            "score": 499,
            "strategy": "BRILLA",
            "entity": "Brilla de Gases",
            "rate_key": None,
            "link_url": None,
            "requires_aval": False,
        }
    )
    result, prospect, payment_helper = await _run_legacy_turn(
        motor, {"plazo_meses": 36}, _base_prospect(tiene_gas_natural="Sí")
    )

    assert motor.calls[-1]["tiene_gas_natural"] == "Sí"
    assert "Cédula original" in result
    assert "recibos del gas natural" in result
    payment_helper.assert_not_called()
    assert prospect["_score_resultado"]["cierre_ruta"] == 3


@pytest.mark.asyncio
async def test_legacy_branch_uses_crm_income_when_llm_omits():
    motor = _LegacyMotor(
        {
            "score": 750,
            "strategy": "BANCO",
            "entity": "Banco de Bogotá",
            "rate_key": "banco",
            "link_url": "https://slm.bancodebogota.com/mctn45s5",
            "requires_aval": False,
            "cierre_ruta": 1,
        }
    )
    await _run_legacy_turn(
        motor,
        {"plazo_meses": 36},
        _base_prospect(ingresos_mensuales=1_705_905),
    )

    assert motor.calls[-1]["ingresos_demostrables"] == 1_705_905


# ──────────────────────────────────────────────────────────────────────
# 18-19. Juez C6: falsa negativa documental y detección de "Banco"
# ──────────────────────────────────────────────────────────────────────

def test_c6_r_a_misses_r1_copy_without_banco():
    """Documental: el copy R1 sin el literal "Banco" pasa C6 con score 715.

    El ticket BOT-PLAN-JUDGE-C6-ROUTE-COPY debe convertir esta falsa negativa
    en un rechazo por firma de copy.
    """
    judge = JudgeService(cerebro_ia=MagicMock())
    judge._client = None

    text = (
        "Si te interesa a crédito con la inicial de $832,900, las cuotas a 36 "
        "meses serían aproximadamente de $345,588 (incluye SOAT y Matrícula). "
        "*Nota: Este es un valor aproximado.*"
    )
    prospect = {"score_resultado": 715, "tiene_gas_natural": "Sí"}

    approved, reason = judge._check_scoring_consistency(text, prospect)

    assert approved is True
    assert reason == ""


def test_c6_r_a_catches_banco_entity_for_715():
    judge = JudgeService(cerebro_ia=MagicMock())
    judge._client = None

    prospect = {"score_resultado": 715, "tiene_gas_natural": "Sí"}

    approved, reason = judge._check_scoring_consistency(
        "Te recomiendo Banco de Bogotá para tu crédito.", prospect
    )

    assert approved is False
    assert reason.startswith("R-A:")
