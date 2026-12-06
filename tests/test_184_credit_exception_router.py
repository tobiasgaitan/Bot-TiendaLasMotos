"""
[BOT-BUILD-HYBRID-ROUTER-CREDIT-EXCEPTION-184] Pines del ruteo de excepción.

Contrato:
  - `RoutingHint.credit_exception=True` fuerza R8 (simulacion_ciega_paso2)
    después de los overrides explícitos del caller y antes de R1 (COMPLETO).
  - El flag exime el backstop MATRIZ (tool prematuro y desviación de orden).
  - `_is_matrix_context` excluye la excepción y PHASE_2_HABEAS_DATA.
  - La desviación de orden solo se evalúa dentro del contexto MATRIZ.
"""
from __future__ import annotations

import logging
import sys
from dataclasses import replace

import pytest

from app.services.hybrid_llm_router import (
    RoutingDecision,
    RoutingHint,
    _ResponseShim,
    _apply_backstop_async,
    _apply_backstop_sync,
    _build_corrective_contents,
    _is_matrix_context,
    _should_backstop,
    route_by_context,
)


class _FakeToolShim(_ResponseShim):
    """Shim que expone tool_calls sin requerir la estructura genai completa."""

    def __init__(self, text: str | None, tool_calls: list[dict] | None = None):
        super().__init__(
            text=text,
            parts=[{"type": "text", "text": text or ""}],
            tool_calls=tool_calls,
        )


def _credit_tool() -> list[dict]:
    return [{"name": "calculate_credit_score", "args": {}}]


def _exception_hint(**overrides) -> RoutingHint:
    data = {
        "phase": "PHASE_1_PROFILING",
        "captured_count": 0,
        "siguiente_pendiente": "Ocupación",
        "credit_exception": True,
    }
    data.update(overrides)
    return RoutingHint(**data)


# ---------------------------------------------------------------------------
# R8: precedencia
# ---------------------------------------------------------------------------
class TestR8Precedence:
    def test_exception_routes_to_simulacion_ciega_paso2(self) -> None:
        decision = route_by_context([], None, routing_hint=_exception_hint())

        assert decision.provider == "gemini"
        assert decision.reason == "simulacion_ciega_paso2"
        assert decision.credit_exception is True

    def test_exception_wins_over_completo(self) -> None:
        decision = route_by_context(
            [],
            None,
            routing_hint=_exception_hint(
                siguiente_pendiente="COMPLETO",
                captured_count=8,
            ),
        )

        assert decision.reason == "simulacion_ciega_paso2"
        assert decision.credit_exception is True

    def test_exception_wins_over_phase3_matrix(self) -> None:
        decision = route_by_context(
            [],
            None,
            routing_hint=_exception_hint(
                phase="PHASE_3_CREDIT_PROFILING",
                captured_count=5,
            ),
        )

        assert decision.provider == "gemini"
        assert decision.reason == "simulacion_ciega_paso2"

    def test_explicit_provider_override_still_wins(self) -> None:
        decision = route_by_context(
            [],
            None,
            routing_hint=_exception_hint(
                provider="deepseek",
                reason="forced_by_caller",
            ),
        )

        assert decision.provider == "deepseek"
        assert decision.reason == "forced_by_caller"
        assert decision.credit_exception is True

    def test_post_credit_tool_override_still_wins(self) -> None:
        decision = route_by_context(
            [],
            None,
            routing_hint=_exception_hint(
                post_credit_tool=True,
                siguiente_pendiente="COMPLETO",
                captured_count=8,
            ),
        )

        assert decision.reason == "cierre_fase_completo"
        assert decision.credit_exception is True

    def test_without_flag_phase1_stays_conservative(self) -> None:
        hint = RoutingHint(
            phase="PHASE_1_PROFILING",
            captured_count=0,
            siguiente_pendiente="Ocupación",
        )

        decision = route_by_context([], None, routing_hint=hint)

        assert decision.reason == "default_conservador"
        assert decision.credit_exception is False


# ---------------------------------------------------------------------------
# Backstop: exención de la excepción y acotamiento a MATRIZ
# ---------------------------------------------------------------------------
class TestBackstopExemption:
    def test_exception_exempts_premature_credit_tool_with_ocupacion(self) -> None:
        decision = route_by_context([], None, routing_hint=_exception_hint())
        shim = _FakeToolShim(text=None, tool_calls=_credit_tool())

        assert _should_backstop(decision, shim) == (False, "")

    def test_exception_exempts_desviacion_orden(self) -> None:
        decision = route_by_context([], None, routing_hint=_exception_hint())
        shim = _FakeToolShim(text="¿Aceptas la política de privacidad?", tool_calls=[])

        assert _should_backstop(decision, shim) == (False, "")

    def test_matrix_premature_still_backstopped(self) -> None:
        decision = RoutingDecision(
            provider="deepseek",
            reason="turno_1_profiling",
            captured_count=0,
            siguiente_pendiente="Ocupación",
            fase="PHASE_3_CREDIT_PROFILING",
        )
        shim = _FakeToolShim(text="¿A qué te dedicas?", tool_calls=_credit_tool())

        assert _should_backstop(decision, shim) == (True, "backstop_tool_prematuro")

    def test_matrix_desviacion_still_backstopped(self) -> None:
        decision = RoutingDecision(
            provider="deepseek",
            reason="turno_6_profiling",
            captured_count=5,
            siguiente_pendiente="Gas natural (Brilla)",
            fase="PHASE_3_CREDIT_PROFILING",
        )
        shim = _FakeToolShim(text="¿Cómo te llamas?", tool_calls=[])

        assert _should_backstop(decision, shim) == (True, "backstop_desviacion_orden")

    def test_phase2_desviacion_is_not_backstopped(self) -> None:
        decision = RoutingDecision(
            provider="gemini",
            reason="simulacion_ciega_paso2",
            captured_count=0,
            siguiente_pendiente="Ocupación",
            fase="PHASE_2_HABEAS_DATA",
        )
        shim = _FakeToolShim(text="¿Aceptas la política de privacidad?", tool_calls=[])

        assert _should_backstop(decision, shim) == (False, "")


# ---------------------------------------------------------------------------
# _is_matrix_context
# ---------------------------------------------------------------------------
class TestMatrixContext:
    def test_credit_exception_is_not_matrix_even_with_phase3_captures(self) -> None:
        decision = RoutingDecision(
            provider="gemini",
            reason="simulacion_ciega_paso2",
            captured_count=5,
            siguiente_pendiente="Ocupación",
            fase="PHASE_3_CREDIT_PROFILING",
            credit_exception=True,
        )

        assert _is_matrix_context(decision) is False

    def test_phase2_with_captures_is_not_matrix(self) -> None:
        decision = RoutingDecision(
            provider="gemini",
            reason="simulacion_ciega_paso2",
            captured_count=3,
            siguiente_pendiente="Ocupación",
            fase="PHASE_2_HABEAS_DATA",
        )

        assert _is_matrix_context(decision) is False

    def test_phase3_with_captures_is_matrix(self) -> None:
        decision = RoutingDecision(
            provider="deepseek",
            reason="turno_4_profiling",
            captured_count=3,
            siguiente_pendiente="Ingresos",
            fase="PHASE_3_CREDIT_PROFILING",
        )

        assert _is_matrix_context(decision) is True


# ---------------------------------------------------------------------------
# Robustez del hint: extracción fallida de credit_exception → fallback Gemini
# ---------------------------------------------------------------------------
class _ExplodingHint:
    @property
    def credit_exception(self) -> bool:
        raise RuntimeError("hint corrupto")


class TestRouteFallbackRobustness:
    def test_credit_exception_extraction_failure_falls_back_to_gemini(self) -> None:
        decision = route_by_context([], None, routing_hint=_ExplodingHint())

        assert decision.provider == "gemini"
        assert decision.reason == "route_fallback_gemini"
        assert decision.captured_count == -1
        assert decision.siguiente_pendiente is None
        assert decision.fase is None
        assert decision.credit_exception is False

    def test_failed_extraction_does_not_exempt_backstop(self) -> None:
        fallback = route_by_context([], None, routing_hint=_ExplodingHint())
        matrix_decision = replace(
            fallback,
            captured_count=1,
            siguiente_pendiente="Ocupación",
            fase="PHASE_3_CREDIT_PROFILING",
        )
        shim = _FakeToolShim(text=None, tool_calls=_credit_tool())

        assert matrix_decision.credit_exception is False
        assert _should_backstop(matrix_decision, shim) == (
            True,
            "backstop_tool_prematuro",
        )


# ---------------------------------------------------------------------------
# _build_corrective_contents: directivas verificables
# ---------------------------------------------------------------------------
def _directive_text(item) -> str:
    if isinstance(item, dict):
        return item["parts"][0]["text"]
    return item.parts[0].text


class TestCorrectiveDirective:
    def test_tool_prematuro_directive(self) -> None:
        result = _build_corrective_contents(["historia"], "backstop_tool_prematuro")
        text = _directive_text(result[-1])

        assert text.startswith("[CORRECCIÓN DE SISTEMA] ")
        assert "ERROR: TOOL-CALL PREMATURO" in text
        assert "calculate_credit_score" in text
        assert "COMPLETO (8/8 campos)" in text
        assert "ERROR: DESVIACIÓN DE ORDEN" not in text

    def test_desviacion_orden_directive(self) -> None:
        result = _build_corrective_contents(["historia"], "backstop_desviacion_orden")
        text = _directive_text(result[-1])

        assert text.startswith("[CORRECCIÓN DE SISTEMA] ")
        assert "ERROR: DESVIACIÓN DE ORDEN" in text
        assert "<siguiente_pendiente>" in text
        assert "MATRIZ" in text
        assert "ERROR: TOOL-CALL PREMATURO" not in text

    def test_preserves_contents_and_dict_fallback(self, monkeypatch) -> None:
        original = [{"role": "user", "parts": [{"text": "hola"}]}]
        result = _build_corrective_contents(original, "backstop_tool_prematuro")

        assert result is not original
        assert result[:-1] == original
        assert len(result) == len(original) + 1

        monkeypatch.setitem(sys.modules, "google.genai", None)
        fallback = _build_corrective_contents("historia", "backstop_desviacion_orden")

        assert fallback[0] == "historia"
        assert isinstance(fallback[-1], dict)
        assert fallback[-1]["role"] == "user"
        assert fallback[-1]["parts"][0]["text"].startswith(
            "[CORRECCIÓN DE SISTEMA] "
        )


# ---------------------------------------------------------------------------
# Observabilidad: backstop_exempt no debe ser ruido INFO
# ---------------------------------------------------------------------------
class TestBackstopExemptLogging:
    @pytest.mark.asyncio
    async def test_backstop_exempt_is_debug_not_info(self, caplog) -> None:
        decision = RoutingDecision(
            provider="gemini",
            reason="simulacion_ciega_paso2",
            captured_count=0,
            siguiente_pendiente="Ocupación",
            fase="PHASE_1_PROFILING",
            credit_exception=True,
        )
        shim = _FakeToolShim(text=None, tool_calls=_credit_tool())

        with caplog.at_level(logging.DEBUG, logger="app.services.hybrid_llm_router"):
            sync_result = _apply_backstop_sync(
                None, shim, decision, "gemini-2.5-flash", [], None, depth=0
            )
            async_result = await _apply_backstop_async(
                None, shim, decision, "gemini-2.5-flash", [], None, depth=0
            )

        assert sync_result is shim
        assert async_result is shim
        exempt_records = [
            record for record in caplog.records if "backstop_exempt" in record.getMessage()
        ]
        assert len(exempt_records) == 2
        assert all(record.levelno == logging.DEBUG for record in exempt_records)
        assert all(record.levelno < logging.INFO for record in exempt_records)
