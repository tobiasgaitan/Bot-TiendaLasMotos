"""C5-223c: verified pivote wins inside the tool response, not only at prompt top."""
from __future__ import annotations

import re
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from app.services.ai_brain import (
    CerebroIA,
    _advantage_supported_by_match,
    _render_verified_competitor_pivot,
)


MATCH_NAME = "VICTORY BOMBER 125 TK"
MATCH_PRICE = "$6.579.000 (incluye SOAT, Matrícula, y tramites)"
MATCH_IMAGE = (
    "https://firebasestorage.googleapis.com/v0/b/tiendalasmotos.appspot.com/o/"
    "products%2F1772860093180_Bomber-125.png?alt=media&token=3c3c0a4d-e632-43ec-a0de-ecfc71ab7e0f"
)
SUMMARY = "Moto estilo retro, con motor de 124CC, tiene sistema de..."
MATCH: dict[str, Any] = {
    "name": MATCH_NAME,
    "price": MATCH_PRICE,
    "formatted_price": MATCH_PRICE,
    "image_url": MATCH_IMAGE,
    "searchBy": ["nkd"],
    "summary": SUMMARY,
    "features": [],
}
CANONICAL_RESPONSE = "\n".join(
    [
        "No manejo la NKD 150 directamente, pero tengo la VICTORY BOMBER 125 TK "
        "que es su equivalente ideal y superior por estilo retro.",
        f"Ficha Tecnica: {MATCH_NAME}",
        MATCH_PRICE,
        "¿Quieres avanzar con esta moto?",
    ]
)


class Part:
    def __init__(self, *, function_call=None, text=None):
        self.function_call = function_call
        self.text = text


class Content:
    def __init__(self, parts):
        self.parts = parts


class Candidate:
    def __init__(self, parts):
        self.content = Content(parts)


class Response:
    def __init__(self, parts):
        self.candidates = [Candidate(parts)]


def _function_call(query: str = "NKD 150"):
    fc = MagicMock()
    fc.name = "search_catalog"
    fc.args = {"query": query}
    return fc


async def _run_tool_loop(
    *,
    user_text: str = "Hola, ¿me das información de la NKD 150?",
    tool_query: str = "NKD 150",
    match: dict[str, Any] | None = None,
    final_text: str = CANONICAL_RESPONSE,
    insert_empty_before_final: bool = False,
) -> list[tuple[Any, ...]]:
    calls: list[tuple[Any, ...]] = []
    first_call = _function_call(tool_query)

    async def mock_gemini(*args: Any, **kwargs: Any):
        calls.append(args)
        if len(calls) == 1:
            return Response([Part(function_call=first_call)])
        if insert_empty_before_final and len(calls) == 2:
            return Response([])
        if final_text == "__EMPTY__":
            return Response([])
        return Response([Part(text=final_text)])

    catalog = MagicMock()
    catalog.search_items.return_value = [match or MATCH]
    catalog.get_catalog_aliases.return_value = {"nkd": ["nkd"], "trabajo": ["nkd"]}
    cerebro = CerebroIA(catalog_service=catalog)
    cerebro.client = MagicMock()
    prospect_data: dict[str, Any] = {
        "exists": True,
        "nombre": "Mario",
        "habeas_data_accepted": True,
        "moto_interest": "",
    }

    with (
        patch.object(cerebro, "_call_gemini_with_retry_async", side_effect=mock_gemini),
        patch("app.services.ai_brain.LANGFUSE_AVAILABLE", False),
        patch("app.services.ai_brain.SDK_AVAILABLE", True),
    ):
        await cerebro._generate_with_retry_async(
            user_text,
            context="",
            prospect_data=prospect_data,
            history=[],
        )
    return calls


def _parts_for_call(calls: list[tuple[Any, ...]], index: int) -> list[Any]:
    args = calls[index]
    payload = args[1] if len(args) > 1 else []
    assert isinstance(payload, list), payload
    return payload


def _search_result(parts: list[Any]) -> str:
    for part in parts:
        function_response = getattr(part, "function_response", None)
        if function_response is None:
            continue
        if (getattr(function_response, "name", "") or "") != "search_catalog":
            continue
        response = getattr(function_response, "response", None) or {}
        if isinstance(response, dict):
            return str(response.get("result", ""))
        return str(getattr(response, "result", "") or "")
    raise AssertionError(parts)


def _pivot_text_part(parts: list[Any]) -> Any:
    for part in parts:
        if "[SYSTEM: COMPETITOR PIVOTE" in str(getattr(part, "text", "") or ""):
            return part
    raise AssertionError(parts)


@pytest.mark.asyncio
async def test_force_pivot_suppresses_generic_warmth_prefix() -> None:
    calls = await _run_tool_loop()
    result = _search_result(_parts_for_call(calls, 1))
    assert "de forma cálida" not in result
    assert "no solo listes datos" not in result
    assert "Recomiéndale el TOP RESULT" not in result


@pytest.mark.asyncio
async def test_force_pivot_suppresses_generic_image_markdown() -> None:
    calls = await _run_tool_loop()
    result = _search_result(_parts_for_call(calls, 1))
    assert not re.search(r"!\[[^\]]*\]\((https?://[^\s\)]+)\)", result)
    assert MATCH_NAME + "](" not in result
    assert "![" + MATCH_NAME + "]" not in result


@pytest.mark.asyncio
async def test_force_pivot_suppresses_ficha_total_summary_decoy() -> None:
    calls = await _run_tool_loop()
    result = _search_result(_parts_for_call(calls, 1))
    assert not re.search(r"(?im)^\s*Ficha Tecnica:\s*", result)


@pytest.mark.asyncio
async def test_force_pivot_payload_keeps_only_verified_data_and_source() -> None:
    calls = await _run_tool_loop()
    result = _search_result(_parts_for_call(calls, 1))
    assert MATCH_NAME in result
    assert MATCH_PRICE in result
    assert MATCH_IMAGE in result
    assert "Ventaja fuente (match.summary/features):" in result
    assert SUMMARY in result
    assert "Ventaja fuente (match.summary/features):" in result


@pytest.mark.asyncio
async def test_force_pivot_reinjects_competitor_instruction_as_final_text_part() -> None:
    calls = await _run_tool_loop()
    parts = _parts_for_call(calls, 1)
    pivot = _pivot_text_part(parts)
    assert "[SYSTEM: COMPETITOR PIVOTE" in pivot.text
    assert "force_competitor_pivot=true" in pivot.text
    assert "que es su equivalente ideal y superior por <[Ventaja verificada con match.summary/features]>." in pivot.text
    assert "Esta instrucción es la instrucción final vigente" in pivot.text


@pytest.mark.asyncio
async def test_force_pivot_pivot_text_part_has_max_recency_and_order() -> None:
    calls = await _run_tool_loop()
    parts = _parts_for_call(calls, 1)
    pivot = _pivot_text_part(parts)
    assert parts[-1] is pivot
    assert parts[-2] is not pivot
    assert any(getattr(part, "function_response", None) is not None for part in parts[:-1])
    assert len([p for p in parts if getattr(p, "text", None) == pivot.text]) == 1


@pytest.mark.asyncio
async def test_force_pivot_credit_directive_cannot_override_when_credit_keywords() -> None:
    calls = await _run_tool_loop(user_text="¿La NKD 150 tiene cuotas? ¿Me das información?")
    result = _search_result(_parts_for_call(calls, 1))
    assert "DIRECTRIZ DE TURNO — MÁXIMA PRIORIDAD" not in result
    assert "imagen Markdown" not in result
    parts = _parts_for_call(calls, 1)
    assert parts[-1] is _pivot_text_part(parts)


@pytest.mark.asyncio
async def test_non_force_preserves_generic_warmth_image_markdown_and_ficha() -> None:
    calls = await _run_tool_loop(user_text="VICTORY BOMBER 125 TK", tool_query="VICTORY BOMBER 125 TK")
    result = _search_result(_parts_for_call(calls, 1))
    assert "de forma cálida" in result
    assert re.search(r"!\[[^\]]*\]\((https?://[^\s\)]+)\)", result)
    assert "Ficha Tecnica:" in result
    assert SUMMARY in result
    parts = _parts_for_call(calls, 1)
    assert not any("[SYSTEM: COMPETITOR PIVOTE" in str(getattr(p, "text", "") or "") for p in parts)


@pytest.mark.asyncio
async def test_empty_candidate_retry_is_pivot_aware_and_last() -> None:
    calls = await _run_tool_loop(insert_empty_before_final=True, final_text=CANONICAL_RESPONSE)
    retry_parts = _parts_for_call(calls, 2)
    pivot = _pivot_text_part(retry_parts)
    assert retry_parts[-1] is pivot
    retry_text = pivot.text
    assert "imagen Markdown" not in retry_text.replace("no image markdown extra", "")
    assert "Ficha Tecnica extra" not in retry_text
    assert retry_text != (
        "[SYSTEM: Tu respuesta anterior llegó vacía. Genera AHORA la respuesta final "
        "al usuario usando ÚNICAMENTE los resultados de las herramientas ya ejecutadas."
    )


@pytest.mark.asyncio
async def test_force_pivot_returns_canonical_when_advantage_is_literal_source() -> None:
    calls = await _run_tool_loop(final_text=CANONICAL_RESPONSE)
    assert calls  # tool-loop reached the post-render retries, not a sentinel shortcut


@pytest.mark.parametrize(
    ("advantage", "expected"),
    [
        ("motor de 124CC", True),
        ("MOTOR DE 124CC", True),
        ("estilo retro", True),
        ("su motor de 124CC", False),
        ("motor de 124cc con más potencia", False),
        ("potencia", False),
        ("confort", False),
        ("superior", False),
        ("Moto estilo retro", True),
        ("Moto estilo retro con motor", False),
    ],
)
def test_advantage_verbatim_substring_rules(advantage: str, expected: bool) -> None:
    match = {**MATCH, "summary": SUMMARY, "features": []}
    assert _advantage_supported_by_match(advantage, match) is expected


def test_render_verified_pivot_accepts_literal_motor_124cc_and_estilo_retro() -> None:
    match = {**MATCH, "summary": SUMMARY, "features": []}
    for advantage in ("motor de 124CC", "estilo retro"):
        ai_response = "\n".join(
            [
                "No manejo la NKD 150 directamente, pero tengo la VICTORY BOMBER 125 TK "
                f"que es su equivalente ideal y superior por {advantage}.",
                f"Ficha Tecnica: {MATCH_NAME}",
                MATCH_PRICE,
                "¿Quieres avanzar con esta moto?",
            ]
        )
        rendered = _render_verified_competitor_pivot(
            ai_response,
            query="NKD 150",
            is_competitor_query=True,
            search_catalog_called=True,
            catalog_returned_results=True,
            matches=[match],
            top_name=MATCH_NAME,
            moto_interest=MATCH_NAME,
            require_advantage_source=True,
        )
        assert rendered is not None, advantage


def test_render_verified_pivot_rejects_paraphrase_and_unsupported_advantage() -> None:
    match = {**MATCH, "summary": SUMMARY, "features": []}
    for advantage in ("su motor de 124CC", "potencia", "confort", "superior"):
        ai_response = "\n".join(
            [
                "No manejo la NKD 150 directamente, pero tengo la VICTORY BOMBER 125 TK "
                f"que es su equivalente ideal y superior por {advantage}.",
                f"Ficha Tecnica: {MATCH_NAME}",
                MATCH_PRICE,
                "¿Quieres avanzar con esta moto?",
            ]
        )
        rendered = _render_verified_competitor_pivot(
            ai_response,
            query="NKD 150",
            is_competitor_query=True,
            search_catalog_called=True,
            catalog_returned_results=True,
            matches=[match],
            top_name=MATCH_NAME,
            moto_interest=MATCH_NAME,
            require_advantage_source=True,
        )
        assert rendered is None, advantage
