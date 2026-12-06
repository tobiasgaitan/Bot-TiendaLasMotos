"""Paridad eval↔producción del router híbrido (BOT-PLAN-C5-189-EVAL-PARITY-001).

Pines:
- `_is_matrix_context` reproduce las 11 filas del test de producción.
- `_should_backstop` reproduce los 11 casos de comportamiento de producción.
- Las 2 "mordidas" de arquitectura se replican sobre el router de eval: si el
  gate MATRIZ desaparece, el backstop vuelve a strip en PASO 1/PASO 2.
- El parser de fase usa el último <fase_actual> del prompt acumulado.
- `RoutingHint` sobreescribe estado y `credit_exception` exime el backstop.

No modifica producción: solo importa app.services.hybrid_llm_router como
oráculo de paridad.
"""
from __future__ import annotations

from typing import Any, Optional

import pytest

from app.services import hybrid_llm_router as prod
from scripts.china_eval.common import hybrid_router as ev


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _prompt(
    fase: Optional[str], captured: int, siguiente: Optional[str]
) -> str:
    """Prompt con checklist + fase, en el punto de inyección del eval."""
    items = "".join(
        '<item nombre="x" estado="CAPTURADO"/>' for _ in range(captured)
    )
    sig = (
        ""
        if siguiente is None
        else f"<siguiente_pendiente>{siguiente}</siguiente_pendiente>"
    )
    fase_xml = "" if fase is None else f"<fase_actual>{fase}</fase_actual>"
    return (
        f"<contexto_dinamico><estado_del_embudo>{fase_xml}</estado_del_embudo>"
        f"<estado_perfilamiento>{items}{sig}</estado_perfilamiento>"
        f"</contexto_dinamico>"
    )


def _prod_decision(
    provider: str = "gemini",
    reason: str = "test",
    captured: int = 0,
    siguiente: Optional[str] = None,
    fase: Optional[str] = None,
    credit: bool = False,
) -> prod.RoutingDecision:
    return prod.RoutingDecision(
        provider=provider,
        reason=reason,
        captured_count=captured,
        siguiente_pendiente=siguiente,
        fase=fase,
        credit_exception=credit,
    )


def _eval_decision(
    provider: str = "gemini",
    reason: str = "test",
    captured: int = 0,
    siguiente: Optional[str] = None,
    fase: Optional[str] = None,
    credit: bool = False,
) -> ev.RoutingDecision:
    return ev.RoutingDecision(
        provider=provider,
        reason=reason,
        captured_count=captured,
        siguiente_pendiente=siguiente,
        fase=fase,
        credit_exception=credit,
    )


def _prod_shim(
    content: Optional[str], has_credit_tool: bool = False
) -> prod._ResponseShim:
    tool_calls = (
        [{"name": "calculate_credit_score", "args": {"entidad": "Brilla de Gases"}}]
        if has_credit_tool
        else []
    )
    return prod._ResponseShim(
        text=content,
        parts=[{"type": "text", "text": content or ""}],
        tool_calls=tool_calls,
    )


def _eval_tools(has_credit_tool: bool) -> list[dict[str, Any]]:
    if not has_credit_tool:
        return []
    return [
        {
            "id": "call_1",
            "function": {"name": "calculate_credit_score", "arguments": "{}"},
        }
    ]


def _assert_backstop_parity(
    fase: Optional[str],
    captured: int,
    siguiente: Optional[str],
    content: Optional[str],
    has_credit_tool: bool,
    expected: bool,
    expected_reason: str,
) -> None:
    p_dec = _prod_decision(captured=captured, siguiente=siguiente, fase=fase)
    e_dec = _eval_decision(captured=captured, siguiente=siguiente, fase=fase)

    p_verdict = prod._should_backstop(p_dec, _prod_shim(content, has_credit_tool))
    e_verdict = ev._should_backstop(
        e_dec, content, _eval_tools(has_credit_tool)
    )

    assert p_verdict == e_verdict == (expected, expected_reason)


# ---------------------------------------------------------------------------
# 11 filas de _is_matrix_context (espejo del test de producción)
# ---------------------------------------------------------------------------
_MATRIX_CASES = [
    ("PHASE_3_CREDIT_PROFILING", 0, "Ocupación", True),
    ("PHASE_3_CREDIT_PROFILING", 5, "Gas natural (Brilla)", True),
    (None, 7, "Plan celular", True),
    ("PHASE_3_CREDIT_PROFILING", 8, "COMPLETO", True),
    ("PHASE_2_HABEAS_DATA", 0, None, False),
    ("PHASE_1_PROFILING", 0, None, False),
    ("PHASE_1_PROFILING", 3, "Ocupación", False),
    ("PHASE_1_PROFILING", 0, "Ocupación", False),
    ("PHASE_1_PROFILING", 7, "COMPLETO", False),
    (None, 0, None, False),
    (None, 0, "COMPLETO", False),
]


@pytest.mark.parametrize("fase,captured,siguiente,expected", _MATRIX_CASES)
def test_is_matrix_context_parity(
    fase: Optional[str],
    captured: int,
    siguiente: Optional[str],
    expected: bool,
) -> None:
    p_dec = _prod_decision(captured=captured, siguiente=siguiente, fase=fase)
    e_dec = _eval_decision(captured=captured, siguiente=siguiente, fase=fase)

    assert prod._is_matrix_context(p_dec) is expected
    assert ev._is_matrix_context(e_dec) is expected


# ---------------------------------------------------------------------------
# 10 casos directos de _should_backstop + 1 ruta productiva = 11
# ---------------------------------------------------------------------------
_BEHAVIOR_CASES = [
    # (fase, cap, siguiente, content, credit_tool, expected, reason)
    ("PHASE_3_CREDIT_PROFILING", 0, "Ocupación", "¿A qué te dedicas?", True, True, "backstop_tool_prematuro"),
    ("PHASE_3_CREDIT_PROFILING", 5, "Gas natural (Brilla)", "¿Tienes gas?", True, True, "backstop_tool_prematuro"),
    ("PHASE_3_CREDIT_PROFILING", 7, "Plan celular", "¿Tienes plan celular?", True, True, "backstop_tool_prematuro"),
    ("PHASE_3_CREDIT_PROFILING", 8, "COMPLETO", "¡Listo!", True, False, ""),
    ("PHASE_3_CREDIT_PROFILING", 5, "Gas natural (Brilla)", "¿Cómo te llamas?", False, True, "backstop_desviacion_orden"),
    ("PHASE_2_HABEAS_DATA", 0, None, None, True, False, ""),
    ("PHASE_1_PROFILING", 0, None, None, True, False, ""),
    (None, 0, None, None, True, False, ""),
    ("PHASE_1_PROFILING", 3, "Ocupación", "¿Quieres ver más detalles de la moto?", False, False, ""),
    ("PHASE_1_PROFILING", 3, "Ocupación", None, True, False, ""),
]


@pytest.mark.parametrize(
    "fase,captured,siguiente,content,credit_tool,expected,reason",
    _BEHAVIOR_CASES,
)
def test_should_backstop_parity(
    fase: Optional[str],
    captured: int,
    siguiente: Optional[str],
    content: Optional[str],
    credit_tool: bool,
    expected: bool,
    reason: str,
) -> None:
    _assert_backstop_parity(
        fase, captured, siguiente, content, credit_tool, expected, reason
    )


def test_paso1_ruta_productiva_parity() -> None:
    """Caso 11: checklist PHASE_1 + 3 capturados → deepseek turno_4, no backstop."""
    prompt = _prompt("PHASE_1_PROFILING", 3, "Ocupación")
    p_dec = prod.route_by_context(prompt, None)
    e_dec = ev.route_by_context(prompt)

    assert p_dec.provider == e_dec.provider == "deepseek"
    assert p_dec.reason == e_dec.reason == "turno_4_profiling"
    assert e_dec.fase == "PHASE_1_PROFILING"
    assert ev._is_matrix_context(e_dec) is False

    content = "¿Quieres ver más detalles de la moto?"
    assert prod._should_backstop(p_dec, _prod_shim(content)) == (False, "")
    assert ev._should_backstop(e_dec, content, []) == (False, "")


# ---------------------------------------------------------------------------
# 2 mordidas: el gate MATRIZ es load-bearing también en el eval
# ---------------------------------------------------------------------------
def test_mordida_sin_gate_paso2_vuelve_a_strip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ev, "_is_matrix_context", lambda decision: True)
    decision = _eval_decision(captured=0, siguiente=None, fase="PHASE_2_HABEAS_DATA")

    assert ev._should_backstop(decision, None, _eval_tools(True)) == (
        True,
        "backstop_tool_prematuro",
    )


def test_mordida_condicion_por_reason_no_cubre_paso1(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        ev,
        "_is_matrix_context",
        lambda decision: decision.reason != "simulacion_ciega_paso2",
    )
    decision = _eval_decision(captured=0, siguiente=None, fase="PHASE_1_PROFILING")

    assert ev._should_backstop(decision, None, _eval_tools(True)) == (
        True,
        "backstop_tool_prematuro",
    )


# ---------------------------------------------------------------------------
# Adaptador: parser de fase, RoutingHint y credit_exception
# ---------------------------------------------------------------------------
def test_parse_profiling_state_usa_ultima_fase() -> None:
    prompt = (
        _prompt("PHASE_1_PROFILING", 1, "Ocupación")
        + "\n"
        + _prompt("PHASE_3_CREDIT_PROFILING", 2, "Ingresos")
    )

    captured, siguiente, fase = ev._parse_profiling_state(prompt)

    assert (captured, siguiente, fase) == (2, "Ingresos", "PHASE_3_CREDIT_PROFILING")


def test_routing_hint_sobreescribe_estado() -> None:
    prompt = _prompt("PHASE_3_CREDIT_PROFILING", 0, "Ingresos")
    hint = ev.RoutingHint(
        captured_count=3,
        siguiente_pendiente="Ocupación",
        fase="PHASE_1_PROFILING",
    )

    decision = ev.route_by_context(prompt, routing_hint=hint)

    assert (decision.captured_count, decision.siguiente_pendiente, decision.fase) == (
        3,
        "Ocupación",
        "PHASE_1_PROFILING",
    )
    assert ev._is_matrix_context(decision) is False


def test_routing_hint_credit_exception_exime_backstop() -> None:
    prompt = _prompt("PHASE_1_PROFILING", 0, None)
    hint = ev.RoutingHint(fase="PHASE_1_PROFILING", credit_exception=True)

    decision = ev.route_by_context(prompt, routing_hint=hint)

    assert decision.provider == "gemini"
    assert decision.reason == "simulacion_ciega_paso2"
    assert decision.credit_exception is True
    assert ev._should_backstop(decision, None, _eval_tools(True)) == (False, "")
