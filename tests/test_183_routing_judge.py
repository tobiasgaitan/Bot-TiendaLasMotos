"""
[BOT-BUILD-BLINDSTUDY-ARGS-FAQ-183-B] Ruteo post-tool y contrato PASO 3 del Juez.

Cubre:
  - R6 (FAQ) exige toolset FAQ EXPLÍCITO; `tools=[]` ya no cae en FAQ.
  - `routing_hint(post_credit_tool=True)` fuerza Gemini para la composición.
  - `is_credit_simulation_turn` + `run_checker` no bypassean el turno 183.
  - C10 rechaza inicial porcentual, plazo distinto y cuota fuera del 1%.
"""

from __future__ import annotations

import pytest

from app.services.agentic_loop_service import (
    AgenticOrchestrator,
    is_credit_simulation_turn,
)
from app.services.hybrid_llm_router import RoutingHint, route_by_context
from app.services.judge_service import JudgeService

TEXTO_183 = "ok, una duda y el credto a 36 meses, en cuanto queda la cuota?"


class _FaqConfig:
    def __init__(self, names):
        self.tools = [
            {
                "function_declarations": [{"name": name} for name in names],
            }
        ]


class TestRouting183B:
    def test_empty_toolset_no_longer_routes_to_faq(self) -> None:
        decision = route_by_context("hola", None)
        assert decision.provider == "gemini"
        assert decision.reason == "default_conservador"

    def test_explicit_faq_toolset_still_routes_to_deepseek(self) -> None:
        decision = route_by_context("requisitos", _FaqConfig(["query_faq"]))
        assert decision.provider == "deepseek"
        assert decision.reason == "tarea_faq_contexto"

    def test_post_credit_tool_hint_forces_gemini(self) -> None:
        hint = RoutingHint(
            phase="PHASE_3_CREDIT_PROFILING",
            captured_count=8,
            siguiente_pendiente="COMPLETO",
            term_request_known=True,
            post_credit_tool=True,
        )
        decision = route_by_context([], None, routing_hint=hint)
        assert decision.provider == "gemini"
        assert decision.reason == "cierre_fase_completo"

    def test_post_credit_tool_hint_with_pending_field(self) -> None:
        hint = RoutingHint(
            phase="PHASE_3_CREDIT_PROFILING",
            captured_count=4,
            siguiente_pendiente="Gastos mensuales",
            post_credit_tool=True,
        )
        decision = route_by_context([], None, routing_hint=hint)
        assert decision.provider == "gemini"
        assert decision.reason == "post_credit_tool"


class TestBypass183B:
    def test_incident_turn_is_credit_simulation(self) -> None:
        assert is_credit_simulation_turn(TEXTO_183) is True

    def test_abstract_faq_is_not_credit_simulation(self) -> None:
        assert is_credit_simulation_turn("¿qué requisitos piden para el crédito?") is False

    def test_run_checker_does_not_bypass_incident_turn(self) -> None:
        orch = AgenticOrchestrator()
        result = orch.run_checker(
            "Si te interesa a crédito con la inicial de $832.900, las cuotas a 36 "
            "meses serían aproximadamente de $345.588.",
            prospect_data={"moto_interest": "Victory New Life"},
            user_prompt=TEXTO_183,
        )
        assert result.get("bypass_strict", False) is False

    def test_run_checker_keeps_bypass_for_abstract_faq(self) -> None:
        orch = AgenticOrchestrator()
        result = orch.run_checker(
            "Reportados: requieren cédula y 10% de inicial obligatoria.",
            prospect_data={"moto_interest": "Victory New Life"},
            user_prompt="¿qué requisitos piden para el crédito?",
        )
        assert result["bypass_strict"] is True


_CONTEXT = {
    "precio": 8_329_000.0,
    "inicial": 832_900.0,
    "plazo_meses": 36,
    "entidad": "Brilla de Gases",
    "cuota": 345_588.0,
}

_GOOD_COPY = (
    "Si te interesa a crédito con la inicial de $832.900, las cuotas a 36 meses "
    "serían aproximadamente de $345.588 (incluye SOAT y Matrícula). "
    "*Nota: Este es un valor aproximado.*"
)


@pytest.fixture
def judge() -> JudgeService:
    return JudgeService(cerebro_ia=None)


class TestJudgePaso3183:
    @pytest.mark.asyncio
    async def test_rejects_percentage_initial_even_with_faq_bypass(self, judge) -> None:
        bad = (
            "Si te interesa a crédito con la inicial del 10%, las cuotas a 36 meses "
            "serían aproximadamente de $345.588."
        )
        approved, reason = await judge.analyze_response(
            user_input=TEXTO_183,
            ai_response=bad,
            prospect_data={"financial_context": _CONTEXT},
            is_faq_bypass=True,
        )
        assert approved is False
        assert "C10" in reason
        assert "porcentaje" in reason.lower()

    @pytest.mark.asyncio
    async def test_rejects_term_mismatch(self, judge) -> None:
        bad = _GOOD_COPY.replace("a 36 meses", "a 24 meses")
        approved, reason = await judge.analyze_response(
            user_input=TEXTO_183,
            ai_response=bad,
            prospect_data={"financial_context": _CONTEXT},
            is_faq_bypass=True,
        )
        assert approved is False
        assert "C10" in reason
        assert "Plazo citado" in reason

    @pytest.mark.asyncio
    async def test_rejects_cuota_mismatch(self, judge) -> None:
        bad = _GOOD_COPY.replace("$345.588", "$362.957")
        approved, reason = await judge.analyze_response(
            user_input=TEXTO_183,
            ai_response=bad,
            prospect_data={"financial_context": _CONTEXT},
            is_faq_bypass=True,
        )
        assert approved is False
        assert "C10" in reason
        assert "Cuota citada" in reason

    @pytest.mark.asyncio
    async def test_approves_correct_copy(self, judge) -> None:
        approved, reason = await judge.analyze_response(
            user_input=TEXTO_183,
            ai_response=_GOOD_COPY,
            prospect_data={"financial_context": _CONTEXT},
            is_faq_bypass=True,
        )
        assert approved is True, reason

    @pytest.mark.asyncio
    async def test_does_not_penalize_faq_percentage_without_quota_copy(self, judge) -> None:
        faq = "Reportados: requieren cédula y 10% de inicial obligatoria."
        approved, reason = await judge.analyze_response(
            user_input="¿qué requisitos piden para el crédito?",
            ai_response=faq,
            prospect_data={},
            is_faq_bypass=True,
        )
        assert approved is True, reason
