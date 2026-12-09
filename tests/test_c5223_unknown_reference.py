"""C5-223b: UNKNOWN_REFERENCE must fail closed as text, never as image caption."""
from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.routers.whatsapp import (
    UNKNOWN_REFERENCE,
    UNKNOWN_REFERENCE_RESPONSE,
    _pipeline_egress,
)


PHONE = "+573192564288"


def _prospect(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "exists": True,
        "nombre": "Mario",
        "moto_interest": "VICTORY BOMBER 125 TK",
        "_catalog_top_image": "https://example.com/should-not-send.png",
        "_catalog_top_name": "VICTORY BOMBER 125 TK",
        "_competitor_pivot_validated": True,
        "_competitor_pivot_context": {"match_name": "VICTORY BOMBER 125 TK"},
        "_score_resultado": {"score": 1},
    }
    base.update(overrides)
    return base


async def _run(response_text: str, prospect_data: dict[str, Any] | None = None):
    send_msg = AsyncMock(return_value=True)
    send_img = AsyncMock(return_value=True)
    process_egress = AsyncMock()
    ensure_visual_lock = MagicMock(return_value=None)
    maybe_paso1 = AsyncMock()
    memory = MagicMock()
    memory.save_message = AsyncMock()
    prospect = prospect_data if prospect_data is not None else _prospect()

    with (
        patch("app.routers.whatsapp._send_whatsapp_message", send_msg),
        patch("app.routers.whatsapp._send_whatsapp_image", send_img),
        patch("app.routers.whatsapp._process_and_send_egress_message", process_egress),
        patch("app.routers.whatsapp._ensure_visual_lock", ensure_visual_lock),
        patch("app.routers.whatsapp._maybe_mark_paso1_delivered", maybe_paso1),
        patch("app.services.memory_service.memory_service", memory),
    ):
        await _pipeline_egress(
            response_text,
            phone_number_id="phone-number-id",
            prospect_data=prospect,
            catalog=MagicMock(),
            user_phone=PHONE,
        )

    return {
        "send_msg": send_msg,
        "send_img": send_img,
        "process_egress": process_egress,
        "ensure_visual_lock": ensure_visual_lock,
        "maybe_paso1": maybe_paso1,
        "memory": memory,
        "prospect": prospect,
    }


@pytest.mark.asyncio
async def test_unknown_reference_sends_two_line_canonical_text_not_image() -> None:
    result = await _run(UNKNOWN_REFERENCE)
    result["send_msg"].assert_awaited_once_with(
        PHONE,
        UNKNOWN_REFERENCE_RESPONSE,
        phone_number_id="phone-number-id",
    )
    result["send_img"].assert_not_awaited()


@pytest.mark.asyncio
async def test_unknown_reference_response_has_exactly_two_lines() -> None:
    assert UNKNOWN_REFERENCE_RESPONSE.count("\n") == 1
    assert len([line for line in UNKNOWN_REFERENCE_RESPONSE.splitlines() if line.strip()]) == 2


@pytest.mark.asyncio
async def test_unknown_reference_does_not_send_sentinel_or_unrelated_output() -> None:
    result = await _run(UNKNOWN_REFERENCE)
    sent_text = result["send_msg"].await_args.args[1]
    assert sent_text != UNKNOWN_REFERENCE
    assert UNKNOWN_REFERENCE not in sent_text
    assert "$" not in sent_text
    assert "Ficha Tecnica" not in sent_text
    assert "![...]" not in sent_text
    assert "![Nombre" not in sent_text
    assert "VICTORY BOMBER 125 TK" not in sent_text


@pytest.mark.asyncio
async def test_unknown_reference_does_not_send_literal_detente_to_client() -> None:
    result = await _run(UNKNOWN_REFERENCE)
    sent_text = result["send_msg"].await_args.args[1]
    assert "DETENTE AQUÍ" not in sent_text
    assert "No muestres imágenes" not in sent_text
    assert "No muestres precios" not in sent_text


@pytest.mark.asyncio
async def test_unknown_reference_does_not_call_process_and_send_egress_message() -> None:
    result = await _run(UNKNOWN_REFERENCE)
    result["process_egress"].assert_not_awaited()


@pytest.mark.asyncio
async def test_unknown_reference_does_not_call_send_whatsapp_image() -> None:
    result = await _run(UNKNOWN_REFERENCE)
    result["send_img"].assert_not_awaited()


@pytest.mark.asyncio
async def test_unknown_reference_does_not_call_ensure_visual_lock() -> None:
    result = await _run(UNKNOWN_REFERENCE)
    result["ensure_visual_lock"].assert_not_called()


@pytest.mark.asyncio
async def test_unknown_reference_discards_catalog_top_image() -> None:
    result = await _run(UNKNOWN_REFERENCE)
    assert "_catalog_top_image" not in result["prospect"]


@pytest.mark.asyncio
async def test_unknown_reference_discards_catalog_top_name() -> None:
    result = await _run(UNKNOWN_REFERENCE)
    assert "_catalog_top_name" not in result["prospect"]


@pytest.mark.asyncio
async def test_unknown_reference_discards_competitor_pivot_validated() -> None:
    result = await _run(UNKNOWN_REFERENCE)
    assert "_competitor_pivot_validated" not in result["prospect"]


@pytest.mark.asyncio
async def test_unknown_reference_discards_competitor_pivot_context() -> None:
    result = await _run(UNKNOWN_REFERENCE)
    assert "_competitor_pivot_context" not in result["prospect"]


@pytest.mark.asyncio
async def test_unknown_reference_memory_saves_canonical_not_sentinel() -> None:
    result = await _run(UNKNOWN_REFERENCE)
    result["memory"].save_message.assert_awaited_once_with(PHONE, "model", UNKNOWN_REFERENCE_RESPONSE)


@pytest.mark.asyncio
async def test_unknown_reference_exact_sentinel_only() -> None:
    result = await _run(f"{UNKNOWN_REFERENCE}.")
    result["process_egress"].assert_awaited_once()


@pytest.mark.asyncio
async def test_unknown_reference_no_paso1_receipt() -> None:
    result = await _run(UNKNOWN_REFERENCE)
    result["maybe_paso1"].assert_not_awaited()


@pytest.mark.asyncio
async def test_unknown_reference_plain_text_path_still_delegates_to_unified_egress() -> None:
    result = await _run("Respuesta normal sin sentinel.")
    result["send_msg"].assert_not_awaited()
    result["process_egress"].assert_awaited_once()
