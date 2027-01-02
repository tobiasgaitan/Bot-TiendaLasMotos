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
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import BackgroundTasks

import app.routers.whatsapp as wa
from app.core.exceptions import HabeasDataBypassInterrupt
from app.routers.whatsapp import (
    _apply_payload_order_delay,
    _handle_message_background_impl,
    _payload_order_delay_s,
    _send_habeas_followup,
    _send_whatsapp_image,
    _split_habeas_bypass,
)
from app.services import paso1_gate

PHONE = "+573001112233"
PHONE_RAW = "573001112233"
PHONE_NUMBER_ID = "1021779847693778"
CANONICAL_IMAGE = (
    "https://firebasestorage.googleapis.com/v0/b/tiendalasmotos-documents/o/x.png?alt=media"
)
PASO1 = (
    "¡Hola! Soy Juan Pablo, asesor de AUTECO Las Motos.\n"
    "Ficha Tecnica: VICTORY NEW LIFE\n"
    "💰 Precio: $8.329.000\n"
    "¿Te interesa esta moto?"
)
PASO34 = (
    "Si te interesa a crédito con la inicial de $832.900, las cuotas a 24 meses "
    "serían aproximadamente de $450.000. *Nota: valor aproximado.*\n\n"
    "¿Me autorizas el tratamiento de tus datos? "
    "(Política: https://tiendalasmotos.com/politica-de-privacidad)"
)


def _followup_payload():
    """Estado real con recibo exacto vigente (contrato E2E-01-002)."""
    moto = "VICTORY NEW LIFE"
    return {
        "_habeas_followup": PASO34,
        "moto_interest": moto,
        "paso1_delivered_at": "2026-01-01T00:00:00Z",
        "paso1_delivered_moto": moto,
    }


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
            PHONE, _followup_payload(), phone_number_id="pnid"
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
            PHONE, _followup_payload(), phone_number_id="pnid"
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
            PHONE, _followup_payload(), phone_number_id="pnid"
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
            PHONE, _followup_payload(), phone_number_id="pnid"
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
            PHONE, _followup_payload(), phone_number_id="pnid"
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


# ── 10-11. Integración con el outer caller real ──────────────────────────────


def _integration_prospect():
    return {
        "exists": True,
        "status": "IN_PROGRESS",
        "chatbot_status": "ACTIVE",
        "name": "Juan Test",
        "celular": PHONE,
        "ai_summary": "Resumen previo",
        "human_help_requested": False,
        # [BOT-BUILD-E2E-01-002] El followup exige recibo exacto de PASO 1.
        "moto_interest": "VICTORY NEW LIFE",
        "paso1_delivered_at": "2026-01-01T00:00:00Z",
        "paso1_delivered_moto": "VICTORY NEW LIFE",
    }


def _build_integration_ms(prospect):
    ms = MagicMock()
    ms.get_or_create_prospect = AsyncMock(return_value=prospect)
    ms.get_prospect_data = AsyncMock(return_value=prospect)
    ms.get_chat_history = AsyncMock(return_value=[])
    ms.create_prospect_if_missing = AsyncMock()
    ms.update_last_interaction = AsyncMock()
    ms.transition_to_in_progress = AsyncMock()
    ms.save_message = AsyncMock()
    ms.update_prospect_summary = AsyncMock()
    ms.generate_and_update_summary = AsyncMock()
    ms.delete_prospect_completely = AsyncMock(return_value=True)
    ms.reset_phase_latches = AsyncMock(return_value=True)
    return ms


def _build_integration_buffer():
    buffer = MagicMock()
    buffer.add_message = AsyncMock(return_value=True)
    buffer.clear_messages = AsyncMock()
    buffer.clear_buffer = AsyncMock()
    buffer.is_task_active = MagicMock(return_value=True)
    buffer.get_aggregated_message = AsyncMock(return_value=None)
    buffer.debounce_seconds = 0.01
    return buffer


def _build_integration_meta():
    meta = MagicMock()
    meta.mark_as_read = AsyncMock(return_value=True)
    meta.send_text_message = AsyncMock(
        return_value={"messages": [{"id": "wamid.TEXT"}]}
    )
    meta.send_image_message = AsyncMock(
        return_value={"messages": [{"id": "wamid.IMAGE"}]}
    )
    return meta


@contextmanager
def _integration_patches(
    *,
    ms,
    buffer,
    meta,
    cerebro,
    catalog,
    pipeline_return,
    egress,
    followup=None,
    sleep=None,
):
    """Patches mínimos para ejecutar el outer caller real sin red ni Firestore."""
    patches = [
        patch("app.routers.whatsapp._ensure_services", new_callable=AsyncMock),
        patch("app.routers.whatsapp.memory_service_module.memory_service", ms),
        patch("app.routers.whatsapp.CerebroIA", return_value=cerebro),
        patch("app.routers.whatsapp.catalog_service", catalog),
        patch("app.routers.whatsapp.message_buffer", buffer),
        patch("app.routers.whatsapp.db", MagicMock()),
        patch(
            "app.routers.whatsapp._pipeline_text_cognitive",
            AsyncMock(return_value=pipeline_return),
        ),
        patch("app.routers.whatsapp._pipeline_egress", egress),
    ]
    if followup is not None:
        patches.append(patch("app.routers.whatsapp._send_habeas_followup", followup))
    if sleep is not None:
        patches.append(patch("app.routers.whatsapp.asyncio.sleep", sleep))
    for p in patches:
        p.start()
    try:
        yield
    finally:
        for p in reversed(patches):
            p.stop()


def _integration_payload(message_id: str, text: str) -> dict:
    return {
        "from": PHONE_RAW,
        "id": message_id,
        "type": "text",
        "phone_number_id": PHONE_NUMBER_ID,
        "text": text,
    }


@pytest.mark.asyncio
async def test_10_outer_caller_orders_egress_before_followup():
    """El call-site real _pipeline_egress → _send_habeas_followup no se invierte."""
    timeline = []
    prospect = _integration_prospect()
    ms = _build_integration_ms(prospect)
    buffer = _build_integration_buffer()
    meta = _build_integration_meta()
    cerebro = MagicMock()
    catalog = MagicMock()
    pipeline_return = (PASO1, {**prospect, "_habeas_followup": PASO34})

    async def fake_egress(*args, **kwargs):
        timeline.append("egress")
        return None

    async def fake_followup(*args, **kwargs):
        timeline.append("followup")
        return True

    with _integration_patches(
        ms=ms,
        buffer=buffer,
        meta=meta,
        cerebro=cerebro,
        catalog=catalog,
        pipeline_return=pipeline_return,
        egress=fake_egress,
        followup=fake_followup,
    ):
        await _handle_message_background_impl(
            _integration_payload(
                "wamid.order_103b_integ",
                "Hola, quiero cotizar la Victory New Life a crédito",
            ),
            BackgroundTasks(),
            catalog=catalog,
            vision_factory=MagicMock(),
            db_client=MagicMock(),
            meta_sender=meta,
        )

    assert timeline == ["egress", "followup"], (
        "El outer caller real debe despachar PASO 1 (egress) antes del followup."
    )


@pytest.mark.asyncio
async def test_11_outer_caller_fail_open_does_not_advance_followup(
    monkeypatch, caplog
):
    """Bajo TimeoutError simulado: egress → intento delay → texto (fail-open)."""
    monkeypatch.setenv("PAYLOAD_ORDER_DELAY_S", "3")
    timeline = []
    prospect = _integration_prospect()
    ms = _build_integration_ms(prospect)
    buffer = _build_integration_buffer()
    meta = _build_integration_meta()
    cerebro = MagicMock()
    catalog = MagicMock()
    pipeline_return = (PASO1, {**prospect, "_habeas_followup": PASO34})

    async def fake_egress(*args, **kwargs):
        timeline.append("egress")
        return None

    async def fake_sleep(seconds):
        timeline.append(("sleep", seconds))
        raise asyncio.TimeoutError()

    async def fake_text(*args, **kwargs):
        timeline.append("text")
        return True

    with _integration_patches(
        ms=ms,
        buffer=buffer,
        meta=meta,
        cerebro=cerebro,
        catalog=catalog,
        pipeline_return=pipeline_return,
        egress=fake_egress,
        sleep=fake_sleep,
    ), patch("app.routers.whatsapp._send_whatsapp_message", fake_text), \
         caplog.at_level(logging.INFO, logger="app.routers.whatsapp"):
        await _handle_message_background_impl(
            _integration_payload(
                "wamid.order_103b_failopen",
                "Hola, quiero cotizar la Victory New Life a crédito",
            ),
            BackgroundTasks(),
            catalog=catalog,
            vision_factory=MagicMock(),
            db_client=MagicMock(),
            meta_sender=meta,
        )

    assert timeline[0] == "egress"
    assert timeline[1] == ("sleep", 3.0)
    assert timeline[2] == "text"
    assert "delay_applied_s=3" in caplog.text
    assert "delay timeout" in caplog.text
