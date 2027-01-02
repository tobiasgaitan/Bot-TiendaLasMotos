"""
[BOT-BUILD-PAYLOAD-ORDER-ACK-GATE-001] Gate por acuse del wamid de la imagen.

Invariante: ts_sent(imagen PASO 1) < ts_sent(texto PASO 3/4). El followup espera
el acuse de Meta de la imagen; fail-open en timeout/error. Pines:
  1-3.  acuse sent/delivered/read resuelve el gate y envía el texto
  4.    acuse failed: se envía el followup igual
  5.    timeout: fail-open, se envía el followup
  6.    error del ledger: fallback al delay fijo de 103B
  7.    sin wamid: delay fijo de 103B (comportamiento histórico)
  8.    gate desactivado: delay fijo y cero lecturas del ledger
  9.    settle posterior al acuse y anterior al texto
  10.   _pipeline_egress propaga el wamid de la imagen
  11.   el handler de statuses registra el evento aunque el prospecto esté purgado
  12.   rank guard del ledger (sent<delivered<read) y override de 'failed'
"""

from __future__ import annotations

import pytest
from unittest.mock import AsyncMock, MagicMock, patch

import app.routers.whatsapp as wa
from app.core.utils import PhoneNormalizer

PHONE = "+573001112233"
PHONE_RAW = "573001112233"
WAMID_IMAGE = "wamid.IMAGE"
FOLLOWUP_MOTO = "VICTORY NEW LIFE"


def _followup_payload():
    """Prueba positiva de PASO 1 entregado para la identidad exacta."""
    return {
        "_habeas_followup": "PASO34",
        "moto_interest": FOLLOWUP_MOTO,
        "paso1_delivered_at": "2026-01-01T00:00:00Z",
        "paso1_delivered_moto": FOLLOWUP_MOTO,
    }


def _ms_with_event(event=None, side_effect=None) -> MagicMock:
    ms = MagicMock()
    ms.get_delivery_event = AsyncMock(return_value=event, side_effect=side_effect)
    ms.save_message = AsyncMock()
    return ms


@pytest.fixture(autouse=True)
def _gate_defaults(monkeypatch):
    monkeypatch.setattr(wa.settings, "payload_order_gate_enabled", True)
    monkeypatch.setattr(wa.settings, "payload_order_gate_timeout_s", 0.05)
    monkeypatch.setattr(wa.settings, "payload_order_gate_poll_interval_s", 0.01)
    monkeypatch.setattr(wa.settings, "payload_order_gate_settle_s", 0.0)
    monkeypatch.setattr(wa.memory_service_module, "memory_service", None)
    yield


async def _send_followup(ms, *, image_wamid=WAMID_IMAGE, text_mock=None):
    text_mock = text_mock or AsyncMock(return_value=True)
    with patch.object(wa.memory_service_module, "memory_service", ms), \
         patch.object(wa, "_send_whatsapp_message", text_mock):
        sent = await wa._send_habeas_followup(
            PHONE, _followup_payload(), image_wamid=image_wamid
        )
    return sent, text_mock


@pytest.mark.asyncio
async def test_1_gate_resolves_on_sent():
    ms = _ms_with_event({"status": "sent"})
    sent, text = await _send_followup(ms)
    assert sent is True
    ms.get_delivery_event.assert_awaited_once_with(WAMID_IMAGE)
    text.assert_awaited_once()


@pytest.mark.asyncio
async def test_2_gate_resolves_on_delivered():
    ms = _ms_with_event({"status": "delivered"})
    sent, text = await _send_followup(ms)
    assert sent is True
    text.assert_awaited_once()


@pytest.mark.asyncio
async def test_3_gate_resolves_on_read():
    ms = _ms_with_event({"status": "read"})
    sent, text = await _send_followup(ms)
    assert sent is True
    text.assert_awaited_once()


@pytest.mark.asyncio
async def test_4_gate_failed_sends_followup():
    ms = _ms_with_event({"status": "failed"})
    sent, text = await _send_followup(ms)
    assert sent is True
    text.assert_awaited_once()


@pytest.mark.asyncio
async def test_5_gate_timeout_fail_open_sends_followup(caplog):
    ms = _ms_with_event(None)
    with caplog.at_level("ERROR", logger="app.routers.whatsapp"):
        sent, text = await _send_followup(ms)
    assert sent is True
    text.assert_awaited_once()
    assert "gate_timeout" in caplog.text


@pytest.mark.asyncio
async def test_6_gate_error_falls_back_to_103b_delay():
    ms = _ms_with_event(side_effect=RuntimeError("firestore down"))
    text = AsyncMock(return_value=True)
    delay = AsyncMock(return_value=3.0)
    with patch.object(wa.memory_service_module, "memory_service", ms), \
         patch.object(wa, "_send_whatsapp_message", text), \
         patch.object(wa, "_apply_payload_order_delay", delay):
        sent = await wa._send_habeas_followup(
            PHONE, _followup_payload(), image_wamid=WAMID_IMAGE
        )
    assert sent is True
    delay.assert_awaited_once()
    text.assert_awaited_once()


@pytest.mark.asyncio
async def test_7_no_wamid_uses_legacy_delay():
    ms = _ms_with_event({"status": "sent"})
    text = AsyncMock(return_value=True)
    delay = AsyncMock(return_value=3.0)
    with patch.object(wa.memory_service_module, "memory_service", ms), \
         patch.object(wa, "_send_whatsapp_message", text), \
         patch.object(wa, "_apply_payload_order_delay", delay):
        sent = await wa._send_habeas_followup(
            PHONE, _followup_payload(), image_wamid=None
        )
    assert sent is True
    delay.assert_awaited_once()
    ms.get_delivery_event.assert_not_called()
    text.assert_awaited_once()


@pytest.mark.asyncio
async def test_8_gate_disabled_uses_legacy_delay(monkeypatch):
    monkeypatch.setattr(wa.settings, "payload_order_gate_enabled", False)
    ms = _ms_with_event({"status": "sent"})
    text = AsyncMock(return_value=True)
    delay = AsyncMock(return_value=3.0)
    with patch.object(wa.memory_service_module, "memory_service", ms), \
         patch.object(wa, "_send_whatsapp_message", text), \
         patch.object(wa, "_apply_payload_order_delay", delay):
        sent = await wa._send_habeas_followup(
            PHONE, _followup_payload(), image_wamid=WAMID_IMAGE
        )
    assert sent is True
    delay.assert_awaited_once()
    ms.get_delivery_event.assert_not_called()
    text.assert_awaited_once()


@pytest.mark.asyncio
async def test_9_settle_after_ack_before_text(monkeypatch):
    monkeypatch.setattr(wa.settings, "payload_order_gate_settle_s", 0.2)
    ms = _ms_with_event({"status": "sent"})
    timeline = []

    async def fake_sleep(seconds):
        timeline.append(("sleep", seconds))

    async def fake_text(*args, **kwargs):
        timeline.append(("text", True))
        return True

    with patch.object(wa.memory_service_module, "memory_service", ms), \
         patch.object(wa.asyncio, "sleep", fake_sleep), \
         patch.object(wa, "_send_whatsapp_message", fake_text):
        await wa._send_habeas_followup(
            PHONE, _followup_payload(), image_wamid=WAMID_IMAGE
        )

    assert timeline == [("sleep", 0.2), ("text", True)]


@pytest.mark.asyncio
async def test_10_pipeline_egress_propagates_image_wamid():
    mock_ms = MagicMock()
    mock_ms.save_message = AsyncMock()
    mock_ms.set_human_help_status = AsyncMock()
    mock_ms.update_prospect_summary = AsyncMock()
    unified = AsyncMock(return_value="wamid.PROPAGATED")

    with patch.object(wa.memory_service_module, "memory_service", mock_ms), \
         patch.object(wa, "_process_and_send_egress_message", unified):
        result = await wa._pipeline_egress(
            "La Raider 125 es excelente.",
            user_phone=PHONE,
            phone_number_id="pnid",
            prospect_data={"exists": True},
            catalog=MagicMock(),
        )

    assert result == "wamid.PROPAGATED"


@pytest.mark.asyncio
async def test_11_status_handler_records_delivery_event_when_prospect_purged():
    ms = MagicMock()
    ms.update_whatsapp_status = AsyncMock()
    ms.record_delivery_event = AsyncMock()
    status_data = {
        "id": "wamid.STATUS",
        "recipient_id": PHONE_RAW,
        "status": "sent",
        "timestamp": "1796850526",
    }
    with patch.object(wa.memory_service_module, "memory_service", ms), \
         patch.object(wa, "_ensure_services", AsyncMock()):
        await wa._handle_statuses_background(status_data)

    ms.update_whatsapp_status.assert_awaited_once()
    ms.record_delivery_event.assert_awaited_once_with(
        wamid="wamid.STATUS",
        phone=PhoneNormalizer.normalize(PHONE_RAW),
        status="sent",
        meta_timestamp=1796850526,
        errors=[],
    )


class _Snap:
    def __init__(self, data):
        self.exists = data is not None
        self._data = data or {}

    def to_dict(self):
        return dict(self._data)


class _Doc:
    def __init__(self, store, key):
        self.store, self.key = store, key

    async def get(self):
        return _Snap(self.store.get(self.key))

    def set(self, payload, merge=False):
        async def _apply():
            if merge:
                self.store.setdefault(self.key, {}).update(payload)
            else:
                self.store[self.key] = dict(payload)

        return _apply()


class _Collection:
    def __init__(self, store, name):
        self.store, self.name = store, name

    def document(self, key):
        return _Doc(self.store, f"{self.name}/{key}")


class _FakeDb:
    def __init__(self):
        self.store = {}

    def collection(self, name):
        return _Collection(self.store, name)


@pytest.mark.asyncio
async def test_12_delivery_event_rank_guard_and_failed_override():
    from app.services.memory_service import MemoryService

    ms = MemoryService.__new__(MemoryService)
    ms._db = _FakeDb()

    await ms.record_delivery_event("wamid.RANK", PHONE, "sent", meta_timestamp=1)
    await ms.record_delivery_event("wamid.RANK", PHONE, "delivered", meta_timestamp=2)
    # Acuse tardío de 'sent': no debe retrodegradar el estado ya persistido.
    await ms.record_delivery_event("wamid.RANK", PHONE, "sent", meta_timestamp=3)
    event = await ms.get_delivery_event("wamid.RANK", phone=PHONE)
    assert event["status"] == "delivered"

    await ms.record_delivery_event("wamid.RANK", PHONE, "failed")
    event = await ms.get_delivery_event("wamid.RANK", phone=PHONE)
    assert event["status"] == "failed"
    assert event["previous_status"] == "delivered"
