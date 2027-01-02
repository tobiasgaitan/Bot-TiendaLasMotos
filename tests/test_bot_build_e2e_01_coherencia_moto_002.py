"""Pines de cierre de guardas fail-closed (BOT-BUILD-E2E-01-COHERENCIA-MOTO-002).

Cubre los 3 hallazgos MEDIUM de la revisión E2E-01:
  1. La rama sticker pasa el `prospect_data` real (no un dict efímero) y no
     envía cuota sin recibo/marca válidos.
  2. `_send_habeas_followup` exige SIEMPRE prueba positiva de PASO 1 entregado
     para la identidad exacta; `moto_interest` ausente ya no abre la guarda.
  3. `receipt_matches_moto` compara exacto (sin substring/prefijo): un recibo
     de TVS RAIDER 125 no satisface TVS RAIDER 125 RACING ni viceversa.
"""
from __future__ import annotations

import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import app.routers.whatsapp as wa
from app.core.exceptions import HabeasDataBypassInterrupt
from app.services import paso1_gate

PHONE = "+573192564288"
PHONE_RAW = "573192564288"
PHONE_NUMBER_ID = "1021779847693778"
BASE_NAME = "TVS RAIDER 125"
RACING_NAME = "TVS RAIDER 125 RACING"
BASE_PRICE_TXT = "$8.579.999"
BASE_IMAGE = "https://img.test/raider125.jpg"
PASO1 = (
    "¡Hola! Soy Juan Pablo, asesor de AUTECO Las Motos.\n"
    f"Ficha Tecnica: {BASE_NAME}\n"
    f"💰 Precio: {BASE_PRICE_TXT}\n"
    f"![{BASE_NAME}]({BASE_IMAGE})\n"
    "¿Te interesa esta moto?"
)
PASO34 = (
    "Si te interesa a crédito con la inicial de $858.000, las cuotas a 24 meses "
    "serían aproximadamente de $431.000. *Nota: valor aproximado.*\n\n"
    "¿Me autorizas el tratamiento de tus datos? "
    "(Política: https://tiendalasmotos.com/politica-de-privacidad)"
)


@pytest.fixture(autouse=True)
def _isolated_gate_state(monkeypatch):
    paso1_gate.reset_paso1_gate_state()
    monkeypatch.setenv("PAYLOAD_ORDER_DELAY_S", "0")
    yield
    paso1_gate.reset_paso1_gate_state()


def _receipt_state(moto=BASE_NAME, followup=PASO34):
    return {
        "_habeas_followup": followup,
        "moto_interest": moto,
        "paso1_delivered_at": "2026-01-01T00:00:00Z",
        "paso1_delivered_moto": moto,
    }


async def _call_followup(data):
    ms = MagicMock()
    ms.save_message = AsyncMock()
    sent_text = AsyncMock(return_value=True)
    delay = AsyncMock(return_value=0.0)
    with patch.object(wa.memory_service_module, "memory_service", ms), \
         patch.object(wa, "_send_whatsapp_message", sent_text), \
         patch.object(wa, "_apply_payload_order_delay", delay):
        ok = await wa._send_habeas_followup(
            PHONE, data, phone_number_id="pnid", image_wamid=None
        )
    return ok, sent_text, delay


# ---------------------------------------------------------------------------
# 1. Rama sticker: usa el prospect_data real y no emite cuota sin recibo
# ---------------------------------------------------------------------------

def _sticker_payload():
    return {
        "from": PHONE_RAW,
        "id": "wamid.sticker_e2e_002",
        "type": "sticker",
        "sticker": {
            "id": "sticker_media_002",
            "mime_type": "image/webp",
            "emoji": "👍",
        },
        "phone_number_id": PHONE_NUMBER_ID,
    }


async def _run_sticker_branch(prospect):
    ms = MagicMock()
    ms.create_prospect_if_missing = AsyncMock()
    ms.generate_and_update_summary = AsyncMock()
    ms.get_prospect_data = AsyncMock(return_value=prospect)
    ms.get_chat_history = AsyncMock(return_value=[])
    ms.save_message = AsyncMock()

    storage = MagicMock()
    storage.download_media = AsyncMock(return_value=b"sticker-bytes")

    vision = MagicMock()
    vision.analyze_image = AsyncMock(return_value="[System Note: thumbs_up]")

    cerebro = MagicMock()
    cerebro.pensar_respuesta = AsyncMock(
        side_effect=HabeasDataBypassInterrupt(PASO1, PASO34)
    )

    catalog = MagicMock()
    catalog.get_vision_catalog_projection = MagicMock(return_value=[])

    sent_text = AsyncMock(return_value=True)
    with patch.object(wa.memory_service_module, "memory_service", ms), \
         patch.object(wa, "storage_service", storage), \
         patch.object(wa, "CerebroIA", return_value=cerebro), \
         patch.object(wa, "catalog_service", catalog), \
         patch.object(wa, "_ensure_services", AsyncMock()), \
         patch.object(wa, "_send_whatsapp_message", sent_text), \
         patch.object(wa, "_apply_payload_order_delay", AsyncMock(return_value=0.0)), \
         patch.object(wa, "_send_habeas_followup", wraps=wa._send_habeas_followup) as followup_spy:
        await wa._pipeline_media_vision(
            _sticker_payload(),
            catalog=catalog,
            vision_factory=lambda _db: vision,
            db_client=MagicMock(),
            user_phone=PHONE,
            msg_type="sticker",
            phone_number_id=PHONE_NUMBER_ID,
        )
    return prospect, sent_text, followup_spy


@pytest.mark.asyncio
async def test_sticker_sin_recibo_no_envia_cuota_y_pasa_prospect_real():
    prospect = {
        "exists": True,
        "moto_interest": BASE_NAME,
        "phone": PHONE,
    }
    _prospect, sent_text, followup_spy = await _run_sticker_branch(prospect)

    # Se invocó el helper con el MISMO prospect_data real (no dict efímero).
    followup_spy.assert_awaited_once()
    assert followup_spy.await_args.args[1] is prospect
    assert "_habeas_followup" not in prospect

    # Solo salió el PASO 1; nunca la cuota PASO 3/4.
    assert sent_text.await_count == 1
    sent_messages = [call.args[1] for call in sent_text.await_args_list]
    assert all(PASO34 not in msg for msg in sent_messages)
    assert all("$431.000" not in msg for msg in sent_messages)


@pytest.mark.asyncio
async def test_sticker_con_recibo_exacto_si_despacha_followup():
    prospect = {
        "exists": True,
        "moto_interest": BASE_NAME,
        "paso1_delivered_at": "2026-01-01T00:00:00Z",
        "paso1_delivered_moto": BASE_NAME,
        "phone": PHONE,
    }
    _prospect, sent_text, followup_spy = await _run_sticker_branch(prospect)

    followup_spy.assert_awaited_once()
    assert followup_spy.await_args.args[1] is prospect
    assert sent_text.await_count == 2
    assert sent_text.await_args_list[1].args[1] == PASO34


# ---------------------------------------------------------------------------
# 2. Guarda incondicional de _send_habeas_followup
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize(
    "data",
    [
        # Sin moto_interest y con recibo: no hay identidad que verificar.
        {
            "_habeas_followup": PASO34,
            "paso1_delivered_at": "2026-01-01T00:00:00Z",
            "paso1_delivered_moto": BASE_NAME,
        },
        # Sin moto_interest, aunque haya marca efímera.
        {
            "_habeas_followup": PASO34,
            "_paso1_receipt_marked": True,
            "_paso1_receipt_marked_moto": BASE_NAME,
        },
        # Diccionario efímero antiguo de la rama sticker.
        {"_habeas_followup": PASO34},
        # Moto sin recibo ni marca.
        {"_habeas_followup": PASO34, "moto_interest": BASE_NAME},
    ],
)
async def test_followup_bloqueado_sin_prueba_positiva_para_identidad(data, caplog):
    with caplog.at_level(logging.WARNING, logger="app.routers.whatsapp"):
        ok, sent_text, delay = await _call_followup(data)
    assert ok is False
    sent_text.assert_not_awaited()
    delay.assert_not_awaited()
    assert "_habeas_followup" not in data
    assert "followup_blocked reason=paso1_not_delivered" in caplog.text


@pytest.mark.asyncio
async def test_mutacion_dict_efimero_antiguo_no_pasa_la_guarda():
    """Mutación del camino alterno original: aunque el estado real tuviera un
    recibo válido, el dict efímero `{"_habeas_followup": ...}` no lo porta y
    la guarda incondicional lo bloquea."""
    real_state = _receipt_state()
    assert (await _call_followup(dict(real_state)))[0] is True

    ephemeral = {"_habeas_followup": PASO34}
    ok, sent_text, _ = await _call_followup(ephemeral)
    assert ok is False
    sent_text.assert_not_awaited()


@pytest.mark.asyncio
async def test_marca_efimera_solo_vale_para_la_misma_identidad():
    good = {
        "_habeas_followup": PASO34,
        "moto_interest": BASE_NAME,
        "_paso1_receipt_marked": True,
        "_paso1_receipt_marked_moto": BASE_NAME,
    }
    ok, sent_text, _ = await _call_followup(good)
    assert ok is True
    sent_text.assert_awaited_once()

    bad = {
        "_habeas_followup": PASO34,
        "moto_interest": RACING_NAME,
        "_paso1_receipt_marked": True,
        "_paso1_receipt_marked_moto": BASE_NAME,
    }
    ok2, sent_text2, _ = await _call_followup(bad)
    assert ok2 is False
    sent_text2.assert_not_awaited()


@pytest.mark.asyncio
async def test_exencion_legacy_no_abre_el_followup_por_si_sola():
    data = {
        "_habeas_followup": PASO34,
        "moto_interest": BASE_NAME,
        "habeas_data_accepted": True,
        "habeas_data_accepted_sent": True,
        "nombre": "Prospecto",
        "ciudad": "Ciudad",
    }
    # El predicado de fase legacy sigue siendo True (contrato 104)...
    assert paso1_gate.is_paso1_delivered(data) is True
    # ...pero NO autoriza la cuota sin recibo exacto de este PASO 1.
    ok, sent_text, _ = await _call_followup(data)
    assert ok is False
    sent_text.assert_not_awaited()


# ---------------------------------------------------------------------------
# 3. Comparación exacta de recibo (sin prefijo ni subcadena)
# ---------------------------------------------------------------------------

def test_receipt_matches_moto_exacto_sin_prefijo_ni_subcadena():
    base_receipt = {
        "moto_interest": BASE_NAME,
        "paso1_delivered_moto": BASE_NAME,
    }
    racing_receipt = {
        "moto_interest": RACING_NAME,
        "paso1_delivered_moto": RACING_NAME,
    }
    cross_1 = {
        "moto_interest": RACING_NAME,
        "paso1_delivered_moto": BASE_NAME,
    }
    cross_2 = {
        "moto_interest": BASE_NAME,
        "paso1_delivered_moto": RACING_NAME,
    }
    assert paso1_gate.receipt_matches_moto(base_receipt) is True
    assert paso1_gate.receipt_matches_moto(racing_receipt) is True
    assert paso1_gate.receipt_matches_moto(cross_1) is False
    assert paso1_gate.receipt_matches_moto(cross_2) is False
    # Normalización permitida: solo case/acentos/espacios, nunca substring.
    assert paso1_gate.receipt_matches_moto(
        {
            "moto_interest": RACING_NAME,
            "paso1_delivered_moto": "  tvs raider 125 racing ",
        }
    ) is True
    # Sin identidad actual no hay match positivo de recibo.
    assert paso1_gate.receipt_matches_moto(
        {"paso1_delivered_moto": BASE_NAME}
    ) is False


@pytest.mark.asyncio
async def test_followup_bloqueado_con_recibo_de_otra_variante(caplog):
    for moto, receipt in (
        (RACING_NAME, BASE_NAME),
        (BASE_NAME, RACING_NAME),
    ):
        data = _receipt_state(moto=moto)
        data["paso1_delivered_moto"] = receipt
        with caplog.at_level(logging.WARNING, logger="app.routers.whatsapp"):
            ok, sent_text, _ = await _call_followup(data)
        assert ok is False
        sent_text.assert_not_awaited()
    assert caplog.text.count("followup_blocked reason=paso1_not_delivered") >= 2
