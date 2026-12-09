"""C5-223a: verified pivote instrumentation is flag-only, capped, and PII-safe."""
from __future__ import annotations

import logging
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from app.services.ai_brain import CerebroIA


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


def _records(caplog: pytest.LogCaptureFixture, marker: str) -> list[str]:
    return [record.getMessage() for record in caplog.records if marker in record.getMessage()]


async def _run(
    caplog: pytest.LogCaptureFixture,
    *,
    final_text: str = CANONICAL_RESPONSE,
    prospect_data: dict[str, Any] | None = None,
) -> list[str]:
    calls = []
    fc = MagicMock()
    fc.name = "search_catalog"
    fc.args = {"query": "NKD 150"}

    async def mock_gemini(*args: Any, **kwargs: Any):
        calls.append((args, kwargs))
        if len(calls) == 1:
            return Response([Part(function_call=fc)])
        return Response([Part(text=final_text)])

    catalog = MagicMock()
    catalog.search_items.return_value = [MATCH]
    catalog.get_catalog_aliases.return_value = {"nkd": ["nkd"]}
    cerebro = CerebroIA(catalog_service=catalog)
    cerebro.client = MagicMock()
    prospect = prospect_data or {"exists": True, "nombre": "Tobias Secret", "habeas_data_accepted": True}

    with caplog.at_level(logging.INFO, logger="app.services.ai_brain"):
        with (
            patch.object(cerebro, "_call_gemini_with_retry_async", side_effect=mock_gemini),
            patch("app.services.ai_brain.LANGFUSE_AVAILABLE", False),
            patch("app.services.ai_brain.SDK_AVAILABLE", True),
        ):
            await cerebro._generate_with_retry_async(
                "Hola Tobias Secret, ¿me das información de la NKD 150?",
                context="",
                prospect_data=prospect,
                history=[],
            )
    return [record.getMessage() for record in caplog.records]


@pytest.mark.asyncio
async def test_prompt_instrumentation_flags_and_recency(caplog: pytest.LogCaptureFixture) -> None:
    logs = await _run(caplog)
    prompt_logs = _records(caplog, "[COMPETITOR-PIVOT-PROMPT]")
    assert prompt_logs
    prompt_log = prompt_logs[0]
    assert "force=true" in prompt_log
    assert "force_competitor_pivot=true" in prompt_log
    assert "competitor_pivot_instruction_present=true" in prompt_log
    assert "prompt_has_mandatory_warmth=false" in prompt_log
    assert "prompt_has_paso1=false" in prompt_log
    assert "prompt_has_critical_identity=false" in prompt_log
    assert "prompt_has_faq=false" in prompt_log
    assert "funnel_instruction_empty=true" in prompt_log
    assert "prompt_len=" in prompt_log
    assert "prompt_sha256=" in prompt_log
    assert logs


@pytest.mark.asyncio
async def test_prompt_instrumentation_does_not_log_full_prompt_or_pii(caplog: pytest.LogCaptureFixture) -> None:
    await _run(caplog, prospect_data={"exists": True, "nombre": "Tobias Secret", "habeas_data_accepted": True})
    pivot_logs = [
        message
        for message in _records(caplog, "[COMPETITOR-PIVOT-PROMPT]")
        + _records(caplog, "[COMPETITOR-PIVOT-ADVANTAGE]")
        + _records(caplog, "[COMPETITOR-PIVOT-TOOL]")
    ]
    joined = "\n".join(pivot_logs)
    assert "Tobias Secret" not in joined
    assert "Hola Tobias Secret" not in joined
    assert "¿me das información" not in joined


@pytest.mark.asyncio
async def test_tool_response_instrumentation_shows_no_conflicts_and_reinjection(caplog: pytest.LogCaptureFixture) -> None:
    await _run(caplog)
    tool_logs = _records(caplog, "[COMPETITOR-PIVOT-TOOL]")
    assert tool_logs
    tool_log = tool_logs[0]
    assert "tool_response_generic_warmth=false" in tool_log
    assert "tool_response_has_generic_warmth=false" in tool_log
    assert "tool_response_has_image_markdown=false" in tool_log
    assert "tool_response_has_ficha_summary=false" in tool_log
    assert "tool_response_competitor_reinjection=true" in tool_log
    assert "tool_response_has_competitor_reinjection=true" in tool_log
    assert "pivot_text_part_present=true" in tool_log
    assert "pivot_text_part_is_last=true" in tool_log
    assert "funnel_instruction_empty=true" in tool_log
    assert "tool_response_len=" in tool_log
    assert "tool_response_sha256=" in tool_log


@pytest.mark.asyncio
async def test_advantage_instrumentation_rendered_stage_and_verified_flags(caplog: pytest.LogCaptureFixture) -> None:
    await _run(caplog)
    advantage_logs = _records(caplog, "[COMPETITOR-PIVOT-ADVANTAGE]")
    assert advantage_logs
    rendered_log = next(message for message in advantage_logs if "render_stage=rendered" in message)
    assert "advantage_text='estilo retro'" in rendered_log
    assert "advantage_len=12" in rendered_log
    assert "advantage_supported=true" in rendered_log
    assert "match_advantage_source_present=true" in rendered_log
    assert "match_advantage_source_len=" in rendered_log
    assert "match_advantage_source_sha256=" in rendered_log
    assert "pivot_line_present=true" in rendered_log
    assert "canonical_phrase_present=true" in rendered_log
    assert SUMMARY not in rendered_log


@pytest.mark.asyncio
async def test_advantage_instrumentation_unsupported_stage_keeps_exact_reason(caplog: pytest.LogCaptureFixture) -> None:
    unsupported = CANONICAL_RESPONSE.replace("por estilo retro.", "por potencia.")
    await _run(caplog, final_text=unsupported)
    advantage_logs = _records(caplog, "[COMPETITOR-PIVOT-ADVANTAGE]")
    failed = next(message for message in advantage_logs if "render_stage=advantage_unsupported" in message)
    assert "advantage_text='potencia'" in failed
    assert "advantage_supported=false" in failed
    assert SUMMARY not in failed


@pytest.mark.asyncio
async def test_advantage_instrumentation_advantage_empty_stage(caplog: pytest.LogCaptureFixture) -> None:
    empty_advantage = CANONICAL_RESPONSE.replace("por estilo retro.", "por .")
    await _run(caplog, final_text=empty_advantage)
    advantage_logs = _records(caplog, "[COMPETITOR-PIVOT-ADVANTAGE]")
    assert any("render_stage=advantage_empty" in message for message in advantage_logs)


@pytest.mark.asyncio
async def test_advantage_instrumentation_advantage_truncated_to_160_chars(caplog: pytest.LogCaptureFixture) -> None:
    long_advantage = "x" * 300
    noisy = CANONICAL_RESPONSE.replace("por estilo retro.", f"por {long_advantage}.")
    await _run(caplog, final_text=noisy)
    advantage_logs = _records(caplog, "[COMPETITOR-PIVOT-ADVANTAGE]")
    assert any("advantage_len=300" in message for message in advantage_logs)
    assert all(long_advantage not in message for message in advantage_logs)


@pytest.mark.asyncio
async def test_instrumentation_failure_cannot_break_pivote_render(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Bad regex instrumentation cannot be injected; at least verify render remains fail-closed
    # rather than raising an instrumentation exception.
    await _run(caplog, final_text="No manejo la NKD 150 directamente, pero tengo la moto.")
    advantage_logs = _records(caplog, "[COMPETITOR-PIVOT-ADVANTAGE]")
    assert advantage_logs
