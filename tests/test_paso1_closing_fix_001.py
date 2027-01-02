"""
[BOT-BUILD-PASO1-CLOSING-FIX-001] Cierre canónico de PASO 1 + hardening PR2.

Contrato:
  - PASO1_CLOSING_QUESTION es una pregunta genérica sobre la moto; la identidad
    (¿Con quién tengo el gusto?) pertenece al PASO 5 y se retira del egreso.
  - El choke point _send_whatsapp_image sanea captions PASO 1 del LLM.
  - PR2: settle acotado/fail-open, wamid normalizado y dispatch evidencia real.

Pines:
  C1-C10  cierre de PASO 1 (constante, saneamiento, choke point, followup).
  G1-G11  hardening PR2 (wamid, settle, dispatch, flags no finitos).
"""

from __future__ import annotations

import asyncio
import logging
import re
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import app.routers.whatsapp as wa
from app.core.config import Settings
from app.routers.whatsapp import (
    _apply_ack_settle,
    _payload_order_delay_s,
    _restore_paso1_closing_question,
    _send_habeas_followup,
    _send_whatsapp_image,
)
from app.services.ai_brain import CerebroIA
from app.services.paso1_presentation import (
    PASO1_CLOSING_QUESTION,
    build_canonical_paso1_caption,
)

PHONE = "+573001112233"
PNID = "1021779847693778"
IMG = "https://firebasestorage.googleapis.com/v0/b/tiendalasmotos-documents/o/x.png?alt=media"
BAD_IMG = "https://auteco.com.co/foto.webp"
IDENTITY = "¿Con quién tengo el gusto?"
PASO1_BODY = (
    "¡Hola! Soy Juan Pablo, asesor de AUTECO Las Motos.\n"
    "Ficha Tecnica: TVS SPORT 100 ELS\n"
    "💰 Precio: $6.649.999 (incluye SOAT, Matrícula y trámites)"
)
PASO34 = (
    "Si te interesa a crédito con la inicial de $832.900, las cuotas a 24 meses "
    "serían aproximadamente de $450.000. *Nota: Este es un valor aproximado.*\n\n"
    "¿Me autorizas el tratamiento de tus datos? "
    "(Política: https://tiendalasmotos.com/politica-de-privacidad)"
)


def _followup_payload():
    """Estado con recibo exacto de PASO 1 (contrato E2E-01-002)."""
    moto = "TVS SPORT 100 ELS"
    return {
        "_habeas_followup": "PASO34",
        "moto_interest": moto,
        "paso1_delivered_at": "2026-01-01T00:00:00Z",
        "paso1_delivered_moto": moto,
    }


# ─────────────────────────────────────────────────────────────────────────
# Cierre de PASO 1
# ─────────────────────────────────────────────────────────────────────────


def test_c1_builder_uses_canonical_closing_constant():
    caption = build_canonical_paso1_caption(
        top_name="TVS Raider 125", top_price="$9.999.000", top_image=IMG
    )
    assert caption.endswith(PASO1_CLOSING_QUESTION)
    assert IDENTITY not in caption
    assert PASO1_CLOSING_QUESTION == "¿Te interesa esta moto?"


def test_c2_sanitizer_replaces_identity_with_observed_lead_in():
    caption = (
        f"{PASO1_BODY}\n"
        "Para poder asesorarte mejor, ¿con quién tengo el gusto?"
    )
    out = _restore_paso1_closing_question(caption)
    assert out.endswith(PASO1_CLOSING_QUESTION)
    assert "con quién tengo el gusto" not in out.lower()
    assert "para poder asesorarte mejor" not in out.lower()


@pytest.mark.parametrize(
    "identity",
    ["¿Con quien tengo el gusto?", "¿con quién tengo el gusto?", "Con quien tengo el gusto?"],
)
def test_c3_sanitizer_handles_accentless_and_lowercase(identity):
    out = _restore_paso1_closing_question(f"{PASO1_BODY}\n{identity}")
    assert out.endswith(PASO1_CLOSING_QUESTION)
    assert "tengo el gusto" not in out.lower()


def test_c4_sanitizer_does_not_duplicate_canonical():
    caption = f"{PASO1_BODY}\n{PASO1_CLOSING_QUESTION}\n{IDENTITY}"
    out = _restore_paso1_closing_question(caption)
    assert out.lower().count(PASO1_CLOSING_QUESTION.lower()) == 1


@pytest.mark.parametrize(
    "caption",
    [
        PASO34,
        "¡Hola! Soy Juan Pablo, asesor de AUTECO Las Motos. ¿Con quién tengo el gusto?",
        f"Ficha Tecnica: TVS Raider 125\n{IDENTITY}",
    ],
)
def test_c5_sanitizer_leaves_non_paso1_byte_identical(caption):
    assert _restore_paso1_closing_question(caption) == caption


@pytest.mark.parametrize(
    "other",
    [
        "¿Quieres ver más información?",
        "¿Te gustaría que hagamos una simulación de cuotas?",
        "¿Te interesa conocer más detalles?",
    ],
)
def test_c6_replaces_any_final_question(other):
    """[BOT-BUILD-F5-PROBE-DEBUG-006] Cualquier cierre final no canónico se sustituye."""
    caption = f"{PASO1_BODY}\n{other}"
    out = _restore_paso1_closing_question(caption)
    assert out.splitlines()[-1] == PASO1_CLOSING_QUESTION


def test_c11_only_final_question_is_normalized():
    caption = f"{PASO1_BODY}\n¿Tienes otra moto en mente?\n¿Te gustaría ver cuotas?"
    out = _restore_paso1_closing_question(caption)
    assert "¿Tienes otra moto en mente?" in out
    assert out.splitlines()[-1] == PASO1_CLOSING_QUESTION


def test_c12_appends_canonical_when_no_question():
    out = _restore_paso1_closing_question(PASO1_BODY)
    assert out.endswith(PASO1_CLOSING_QUESTION)


@pytest.mark.asyncio
async def test_c13_send_whatsapp_image_normalizes_simulation_question():
    sender = MagicMock()
    sender.send_image_message = AsyncMock(
        return_value={"messages": [{"id": "wamid.IMAGE"}]}
    )
    caption = f"{PASO1_BODY}\n¡Es una excelente opción para tu crédito! ¿Te gustaría que hagamos una simulación de cuotas?"

    await _send_whatsapp_image(
        PHONE, IMG, caption=caption, phone_number_id=PNID, meta_sender=sender
    )

    sent_caption = sender.send_image_message.call_args[0][2]
    final_question = re.findall(r"¿[^¿?\n]*\?", sent_caption)[-1]
    assert final_question == PASO1_CLOSING_QUESTION


@pytest.mark.asyncio
async def test_c7_send_whatsapp_image_sanitizes_caption_before_meta():
    sender = MagicMock()
    sender.send_image_message = AsyncMock(
        return_value={"messages": [{"id": "wamid.IMAGE"}]}
    )
    caption = f"{PASO1_BODY}\nPara poder asesorarte mejor, ¿con quién tengo el gusto?"

    await _send_whatsapp_image(
        PHONE, IMG, caption=caption, phone_number_id=PNID, meta_sender=sender
    )

    sent_caption = sender.send_image_message.call_args[0][2]
    assert "tengo el gusto" not in sent_caption.lower()
    assert PASO1_CLOSING_QUESTION in sent_caption


@pytest.mark.asyncio
async def test_c8_send_whatsapp_image_sanitizes_degraded_text_path():
    sender = MagicMock()
    sender.send_image_message = AsyncMock(return_value={"ok": True})
    text_sender = AsyncMock(return_value=True)
    caption = f"{PASO1_BODY}\n{IDENTITY}"

    with patch.object(wa, "_send_whatsapp_message", text_sender):
        await _send_whatsapp_image(
            PHONE, BAD_IMG, caption=caption, phone_number_id=PNID, meta_sender=sender
        )

    sender.send_image_message.assert_not_called()
    sent_text = text_sender.call_args[0][1]
    assert "tengo el gusto" not in sent_text.lower()
    assert PASO1_CLOSING_QUESTION in sent_text


def test_c9_followup_paso34_not_rewritten():
    assert _restore_paso1_closing_question(PASO34) == PASO34


def test_c10_compose_paso1_plus_credit_uses_canonical_closing():
    brain = CerebroIA(catalog_service=None)
    prospect = {
        "phone": PHONE,
        "_catalog_top_name": "TVS Raider 125",
        "_catalog_top_price": "$9.999.000",
        "_catalog_top_image": IMG,
    }
    paso1, followup = brain._compose_paso1_plus_credit(prospect, "CUOTA PASO 3/4")
    assert paso1.endswith(PASO1_CLOSING_QUESTION)
    assert IDENTITY not in paso1
    assert followup == "CUOTA PASO 3/4"


# ─────────────────────────────────────────────────────────────────────────
# Hardening PR2
# ─────────────────────────────────────────────────────────────────────────


@pytest.fixture
def _gate_env(monkeypatch):
    monkeypatch.setattr(wa.settings, "payload_order_gate_enabled", True)
    monkeypatch.setattr(wa.settings, "payload_order_gate_timeout_s", 0.05)
    monkeypatch.setattr(wa.settings, "payload_order_gate_poll_interval_s", 0.01)
    monkeypatch.setattr(wa.settings, "payload_order_gate_settle_s", 0.0)


def _ms_with_event(event=None):
    ms = MagicMock()
    ms.get_delivery_event = AsyncMock(return_value=event)
    ms.save_message = AsyncMock()
    return ms


async def _followup(ms, *, image_wamid, text_result=True):
    text = AsyncMock(return_value=text_result)
    delay = AsyncMock(return_value=3.0)
    with patch.object(wa.memory_service_module, "memory_service", ms), \
         patch.object(wa, "_send_whatsapp_message", text), \
         patch.object(wa, "_apply_payload_order_delay", delay):
        sent = await _send_habeas_followup(
            PHONE, _followup_payload(), image_wamid=image_wamid
        )
    return sent, text, delay


@pytest.mark.asyncio
async def test_g1_gate_ignores_non_string_wamid_true(_gate_env):
    ms = _ms_with_event({"status": "sent"})
    _, _, delay = await _followup(ms, image_wamid=True)
    ms.get_delivery_event.assert_not_called()
    delay.assert_awaited_once()


@pytest.mark.asyncio
async def test_g2_gate_ignores_non_string_wamid_false(_gate_env):
    ms = _ms_with_event({"status": "sent"})
    _, _, delay = await _followup(ms, image_wamid=False)
    ms.get_delivery_event.assert_not_called()
    delay.assert_awaited_once()


@pytest.mark.asyncio
async def test_g3_apply_ack_settle_fail_open_on_timeout(monkeypatch, caplog):
    monkeypatch.setattr(wa.settings, "payload_order_gate_settle_s", 0.2)

    async def interrupted_sleep(_seconds):
        raise asyncio.TimeoutError()

    with caplog.at_level(logging.WARNING, logger="app.routers.whatsapp"), \
         patch.object(wa.asyncio, "sleep", interrupted_sleep):
        applied = await _apply_ack_settle()

    assert applied == 0.2
    assert "settle timeout" in caplog.text


@pytest.mark.asyncio
async def test_g4_apply_ack_settle_zero_skips_sleep(monkeypatch):
    monkeypatch.setattr(wa.settings, "payload_order_gate_settle_s", 0.0)
    sleep_calls = []

    async def fake_sleep(seconds):
        sleep_calls.append(seconds)

    with patch.object(wa.asyncio, "sleep", fake_sleep):
        applied = await _apply_ack_settle()

    assert applied == 0.0
    assert sleep_calls == []


@pytest.mark.asyncio
async def test_g5_followup_logs_dispatched(_gate_env, caplog):
    ms = _ms_with_event({"status": "sent"})
    with caplog.at_level(logging.INFO, logger="app.routers.whatsapp"):
        sent, _, _ = await _followup(ms, image_wamid="wamid.IMAGE", text_result=True)
    assert sent is True
    assert "followup_dispatched" in caplog.text


@pytest.mark.asyncio
async def test_g6_followup_logs_dispatch_failed(_gate_env, caplog):
    ms = _ms_with_event({"status": "sent"})
    with caplog.at_level(logging.ERROR, logger="app.routers.whatsapp"):
        sent, _, _ = await _followup(ms, image_wamid="wamid.IMAGE", text_result=False)
    assert sent is True  # contrato histórico preservado
    assert "followup_dispatch_failed" in caplog.text


@pytest.mark.asyncio
async def test_g7_followup_logs_skipped_empty(caplog):
    ms = _ms_with_event({"status": "sent"})
    with patch.object(wa.memory_service_module, "memory_service", ms), \
         caplog.at_level(logging.WARNING, logger="app.routers.whatsapp"):
        sent = await _send_habeas_followup(PHONE, {}, image_wamid="wamid.IMAGE")
    assert sent is False
    assert "followup_skipped" in caplog.text


def test_g8_payload_order_delay_rejects_inf(monkeypatch):
    monkeypatch.setenv("PAYLOAD_ORDER_DELAY_S", "inf")
    assert _payload_order_delay_s() == 3.0


def test_g9_payload_order_delay_rejects_nan(monkeypatch):
    monkeypatch.setenv("PAYLOAD_ORDER_DELAY_S", "nan")
    assert _payload_order_delay_s() == 3.0


def test_g10_config_flags_reject_non_finite(monkeypatch, capsys):
    monkeypatch.setenv("PAYLOAD_ORDER_GATE_TIMEOUT_S", "inf")
    monkeypatch.setenv("PAYLOAD_ORDER_GATE_SETTLE_S", "nan")
    monkeypatch.setenv("MEDIA_PREUPLOAD_BUDGET_S", "-1")
    monkeypatch.setenv("MEDIA_CACHE_TTL_DAYS", "40")
    fresh = Settings()
    capsys.readouterr()
    assert fresh.payload_order_gate_timeout_s == 12.0
    assert fresh.payload_order_gate_settle_s == 1.0
    assert fresh.media_preupload_budget_s == 6.0
    assert fresh.media_cache_ttl_days == 25


@pytest.mark.asyncio
async def test_g11_gate_failed_skips_settle(_gate_env):
    ms = _ms_with_event({"status": "failed"})
    settle = AsyncMock(return_value=1.0)
    text = AsyncMock(return_value=True)
    with patch.object(wa.memory_service_module, "memory_service", ms), \
         patch.object(wa, "_send_whatsapp_message", text), \
         patch.object(wa, "_apply_ack_settle", settle):
        await _send_habeas_followup(
            PHONE, _followup_payload(), image_wamid="wamid.IMAGE"
        )
    settle.assert_not_called()
    text.assert_awaited_once()
