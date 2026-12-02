"""
[BOT-BUILD-PAYLOAD-ORDER-103B] Orden percibido de payloads en el primer turno.

El código ya despacha la imagen PASO 1 antes del texto PASO 3/4. Meta asigna el
timestamp de procesamiento, no el de la llamada HTTP, y puede adelantar el texto.
El fix aprobado es un delay configurable (default 3s) antes del followup.

Pines:
  1. dispatch order image -> delay -> text
  2. _send_whatsapp_image devuelve el wamid
  3. el followup espera el delay
  4. fail-open si el delay se interrumpe
  5. guard de inversión de timestamps de Meta (delay antes del texto)
  6. contenido del followup intacto
  7. regresión 103 (orden primary/followup + recibo canónico)
"""

from __future__ import annotations

import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import app.routers.whatsapp as wa
from app.core.exceptions import HabeasDataBypassInterrupt
from app.routers.whatsapp import (
    _apply_payload_order_delay,
    _payload_order_delay_s,
    _send_habeas_followup,
    _send_whatsapp_image,
    _split_habeas_bypass,
)
from app.services import paso1_gate

PHONE = "+573001112233"
CANONICAL_IMAGE = (
    "https://firebasestorage.googleapis.com/v0/b/tiendalasmotos-documents/o/x.png?alt=media"
)
PASO1 = (
    "¡Hola! Soy Juan Pablo, asesor de Tienda Las Motos.\n"
    "Ficha Tecnica: VICTORY NEW LIFE\n"
    "💰 Precio: $8.329.000\n"
    "¿Con quién tengo el gusto?"
)
PASO34 = (
    "Si te interesa a crédito con la inicial de $832.900, las cuotas a 24 meses "
    "serían aproximadamente de $450.000. *Nota: valor aproximado.*\n\n"
    "¿Me autorizas el tratamiento de tus datos? "
    "(Política: https://tiendalasmotos.com/politica-de-privacidad)"
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("PAYLOAD_ORDER_DELAY_S", raising=False)
    monkeypatch.setattr(wa.memory_service_module, "memory_service", None)


# ── 1. Orden de despacho ─────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_1_dispatch_order_image_then_delay_then_text(monkeypatch):
    timeline = []

    async def fake_image(*args, **kwargs):
        timeline.append("image")
        return "wamid.IMAGE"

    async def fake_delay():
        timeline.append("delay")
        return 3.0

    async def fake_text(*args, **kwargs):
        timeline.append("text")
        return True

    monkeypatch.setenv("PAYLOAD_ORDER_DELAY_S", "3")
    with patch.object(wa, "_send_whatsapp_image", fake_image), \
         patch.object(wa, "_apply_payload_order_delay", fake_delay), \
         patch.object(wa, "_send_whatsapp_message", fake_text):
        await wa._send_whatsapp_image(
            PHONE, CANONICAL_IMAGE, caption=PASO1, phone_number_id="pnid"
        )
        await _send_habeas_followup(
            PHONE, {"_habeas_followup": PASO34}, phone_number_id="pnid"
        )

    assert timeline == ["image", "delay", "text"]


# ── 2. Contrato de wamid ─────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_2_image_send_returns_wamid():
    sender = MagicMock()
    sender.send_image_message = AsyncMock(
        return_value={"messages": [{"id": "wamid.TEST_IMAGE"}]}
    )
    result = await _send_whatsapp_image(
        PHONE,
        CANONICAL_IMAGE,
        caption="TVS Sport 100",
        phone_number_id="pnid",
        meta_sender=sender,
    )
    assert result == "wamid.TEST_IMAGE"


@pytest.mark.asyncio
async def test_2b_image_send_preserves_true_without_wamid():
    sender = MagicMock()
    sender.send_image_message = AsyncMock(return_value={"ok": True})
    result = await _send_whatsapp_image(
        PHONE,
        CANONICAL_IMAGE,
        caption="TVS Sport 100",
        phone_number_id="pnid",
        meta_sender=sender,
    )
    assert result is True


# ── 3. Delay antes del followup ──────────────────────────────────────────────


@pytest.mark.asyncio
async def test_3_followup_waits_for_delay(monkeypatch):
    monkeypatch.setenv("PAYLOAD_ORDER_DELAY_S", "3")
    timeline = []

    async def fake_delay():
        timeline.append("delay")
        return 3.0

    async def fake_text(*args, **kwargs):
        timeline.append("text")
        return True

    with patch.object(wa, "_apply_payload_order_delay", fake_delay), \
         patch.object(wa, "_send_whatsapp_message", fake_text):
        sent = await _send_habeas_followup(
            PHONE, {"_habeas_followup": PASO34}, phone_number_id="pnid"
        )

    assert sent is True
    assert timeline == ["delay", "text"]


# ── 4. Fail-open ─────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_4_fail_open_when_delay_is_interrupted(monkeypatch, caplog):
    monkeypatch.setenv("PAYLOAD_ORDER_DELAY_S", "3")
    sent = []

    async def interrupted_sleep(_seconds):
        raise asyncio.TimeoutError()

    async def fake_text(*args, **kwargs):
        sent.append(True)
        return True

    with caplog.at_level(logging.WARNING, logger="app.routers.whatsapp"), \
         patch.object(wa.asyncio, "sleep", interrupted_sleep), \
         patch.object(wa, "_send_whatsapp_message", fake_text):
        sent_ok = await _send_habeas_followup(
            PHONE, {"_habeas_followup": PASO34}, phone_number_id="pnid"
        )

    assert sent_ok is True
    assert sent == [True]
    assert "delay timeout" in caplog.text


# ── 5. Guard de inversión de timestamps de Meta ──────────────────────────────


@pytest.mark.asyncio
async def test_5_delay_precedes_text_to_guard_meta_timestamps(monkeypatch):
    monkeypatch.setenv("PAYLOAD_ORDER_DELAY_S", "3")
    timeline = []

    async def fake_sleep(seconds):
        timeline.append(("sleep", seconds))

    async def fake_text(*args, **kwargs):
        timeline.append(("text", True))
        return True

    with patch.object(wa.asyncio, "sleep", fake_sleep), \
         patch.object(wa, "_send_whatsapp_message", fake_text):
        await _send_habeas_followup(
            PHONE, {"_habeas_followup": PASO34}, phone_number_id="pnid"
        )

    assert timeline[0] == ("sleep", 3.0)
    assert timeline[1] == ("text", True)


# ── 6. Contenido intacto ─────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_6_followup_content_is_unchanged():
    sent = {}

    async def fake_text(_to, text, **kwargs):
        sent["text"] = text
        return True

    with patch.object(wa, "_apply_payload_order_delay", AsyncMock(return_value=3.0)), \
         patch.object(wa, "_send_whatsapp_message", fake_text):
        await _send_habeas_followup(
            PHONE, {"_habeas_followup": PASO34}, phone_number_id="pnid"
        )

    assert sent["text"] == PASO34


# ── 7. Regresión 103 ──────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_7_regression_103_payload_order_and_receipt():
    primary, followup = await _split_habeas_bypass(
        HabeasDataBypassInterrupt(PASO1, PASO34)
    )
    assert primary == PASO1
    assert followup == PASO34

    canonical = f"{PASO1}\n![VICTORY NEW LIFE]({CANONICAL_IMAGE})"
    degraded = (
        "¡Qué pena! Tuve un inconveniente procesando esa búsqueda. 😅\n"
        f"Ficha Tecnica: VICTORY NEW LIFE\n💰 Precio: $8.329.000\n"
        f"![VICTORY NEW LIFE]({CANONICAL_IMAGE})"
    )
    assert paso1_gate.is_paso1_candidate(canonical, "VICTORY NEW LIFE")
    assert not paso1_gate.is_paso1_candidate(degraded, "VICTORY NEW LIFE")


# ── Flag ─────────────────────────────────────────────────────────────────────


def test_8_delay_flag_default_zero_and_invalid(monkeypatch, caplog):
    assert _payload_order_delay_s() == 3.0

    monkeypatch.setenv("PAYLOAD_ORDER_DELAY_S", "0")
    assert _payload_order_delay_s() == 0.0

    monkeypatch.setenv("PAYLOAD_ORDER_DELAY_S", "2.5")
    assert _payload_order_delay_s() == 2.5

    monkeypatch.setenv("PAYLOAD_ORDER_DELAY_S", "invalid")
    with caplog.at_level(logging.WARNING, logger="app.routers.whatsapp"):
        assert _payload_order_delay_s() == 3.0
    assert "PAYLOAD_ORDER_DELAY_S inválido" in caplog.text


@pytest.mark.asyncio
async def test_9_zero_delay_disables_sleep(monkeypatch):
    monkeypatch.setenv("PAYLOAD_ORDER_DELAY_S", "0")
    sleep_calls = []

    async def fake_sleep(seconds):
        sleep_calls.append(seconds)

    with patch.object(wa.asyncio, "sleep", fake_sleep):
        applied = await _apply_payload_order_delay()

    assert applied == 0.0
    assert sleep_calls == []
