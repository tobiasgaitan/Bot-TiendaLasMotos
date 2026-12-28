"""
[BOT-SEC-DOCS-PRIV-IMPL-001] Flujo privado de documentos de identidad (lado bot).

Pins:

  MDP-0  MemoryService.register_document crea documentos/{doc_id} con los
         campos completos y sin URL.
  MDP-1  El flujo CEDULA sube el documento privado, registra la metadata y
         escribe doc_cedula_id (referencia opaca) + flag; nunca escribe
         doc_cedula_url / doc_recibo_gas_url.
  MDP-2  El flujo RECIBO_GAS usa doc_recibo_gas_id / doc_recibo_gas.
  MDP-3  Si register_document falla no se marca el flag del expediente y se
         avisa al usuario (fail-closed, mismo contrato de mensajes).
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.core.utils import PhoneNormalizer
from app.routers.whatsapp import _pipeline_media_vision
from app.services.memory_service import MemoryService

PHONE_E164 = "+573192564288"
PHONE_RAW = "573192564288"
PHONE_NUMBER_ID = "999999"
DOC_ID = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
IMAGE_BYTES = b"\xff\xd8\xff\xe0image-bytes"
UPLOAD_METADATA = {
    "doc_id": DOC_ID,
    "bucket": "tiendalasmotos-documents",
    "object_key": f"documentos/{DOC_ID}",
    "generation": 7,
    "content_type": "image/jpeg",
    "size": len(IMAGE_BYTES),
    "sha256": "a" * 64,
}
PROBLEM_MESSAGE = "Tuve un problemita guardando tu documento. ¿Podrías intentarlo de nuevo?"


def _image_payload() -> dict:
    return {
        "from": PHONE_RAW,
        "id": "wamid.docpriv",
        "type": "image",
        "phone_number_id": PHONE_NUMBER_ID,
        "image": {"id": "media-docpriv-1", "mime_type": "image/jpeg", "caption": ""},
    }


def _harness(tipo: str = "CEDULA", register_side_effect=None) -> dict:
    ms = MagicMock(name="memory_service")
    ms.register_document = AsyncMock(return_value=DOC_ID, side_effect=register_side_effect)
    ms.update_prospect_summary = AsyncMock()
    ms.get_prospect_data = AsyncMock(
        return_value={"doc_cedula": True, "doc_recibo_gas": False}
    )

    storage = MagicMock(name="storage_service")
    storage.download_media = AsyncMock(return_value=IMAGE_BYTES)
    storage.upload_document = MagicMock(return_value=dict(UPLOAD_METADATA))

    vision = MagicMock(name="vision_service")
    vision.analyze_image = AsyncMock(
        return_value=f"QUALITY_CHECK: PASSED | DOCUMENTO_DETECTADO: {tipo}"
    )

    catalog = MagicMock(name="catalog_service")
    catalog.get_vision_catalog_projection = MagicMock(return_value=[])

    sender = AsyncMock(return_value=True)
    return {
        "ms": ms,
        "storage": storage,
        "vision": vision,
        "catalog": catalog,
        "sender": sender,
    }


async def _run_pipeline(h: dict) -> None:
    with patch("app.routers.whatsapp._ensure_services", new_callable=AsyncMock), \
         patch("app.routers.whatsapp.memory_service_module.memory_service", h["ms"]), \
         patch("app.routers.whatsapp.storage_service", h["storage"]), \
         patch("app.routers.whatsapp.catalog_service", h["catalog"]), \
         patch("app.routers.whatsapp.VisionService", return_value=h["vision"]), \
         patch("app.routers.whatsapp.db", MagicMock(name="global_db")), \
         patch("app.routers.whatsapp._send_whatsapp_message", h["sender"]):
        await _pipeline_media_vision(
            _image_payload(),
            user_phone=PHONE_E164,
            msg_type="image",
            phone_number_id=PHONE_NUMBER_ID,
        )


def _summary_fields_calls(ms) -> list:
    return [call.args[2] for call in ms.update_prospect_summary.await_args_list]


# ── MDP-0: register_document ─────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_mdp0_register_document_creates_metadata_doc():
    ms = MemoryService.__new__(MemoryService)
    ms.collection_name = "prospectos"

    recorded = {}

    async def _fake_io(coro, phone, label, timeout=None):
        recorded["label"] = label
        recorded["phone"] = phone
        return MagicMock()

    ms._firestore_io = _fake_io
    doc_ref = MagicMock(name="doc_ref")
    doc_ref.create = MagicMock(return_value="CREATE_SENTINEL")
    collection = MagicMock(name="collection")
    collection.document = MagicMock(return_value=doc_ref)
    ms._db = MagicMock(name="db")
    ms._db.collection = MagicMock(return_value=collection)

    returned = await ms.register_document(
        {
            **UPLOAD_METADATA,
            "prospecto_id": PHONE_E164,
            "tipo": "CEDULA",
            "uploaded_by": "whatsapp-bot",
            "estado": "stored",
        }
    )

    assert returned == DOC_ID
    ms._db.collection.assert_called_once_with("documentos")
    collection.document.assert_called_once_with(DOC_ID)
    payload = doc_ref.create.call_args.args[0]
    # [BOT-STATE-LATCH-ATOMIC-001] identidad canónica única: prospecto_id bare
    assert payload["prospecto_id"] == PHONE_E164.lstrip("+")
    assert payload["tipo"] == "CEDULA"
    assert payload["content_type"] == "image/jpeg"
    assert payload["size"] == len(IMAGE_BYTES)
    assert payload["sha256"] == "a" * 64
    assert payload["bucket"] == "tiendalasmotos-documents"
    assert payload["object_key"] == f"documentos/{DOC_ID}"
    assert payload["generation"] == 7
    assert payload["uploaded_by"] == "whatsapp-bot"
    assert payload["estado"] == "stored"
    assert payload["created_at"] is not None
    assert "url" not in str(sorted(payload)).lower()
    assert recorded["label"] == "register_document.create"


# ── MDP-1 / MDP-2: flujo ────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_mdp1_cedula_flow_stores_opaque_reference_only():
    h = _harness(tipo="CEDULA")
    await _run_pipeline(h)

    h["storage"].upload_document.assert_called_once_with(IMAGE_BYTES, "image/jpeg")
    h["ms"].register_document.assert_awaited_once()
    metadata = h["ms"].register_document.await_args.args[0]
    assert metadata["doc_id"] == DOC_ID
    assert metadata["prospecto_id"] == PHONE_E164
    assert metadata["tipo"] == "CEDULA"
    assert metadata["content_type"] == "image/jpeg"
    assert metadata["size"] == len(IMAGE_BYTES)
    assert metadata["sha256"] == "a" * 64
    assert metadata["bucket"] == "tiendalasmotos-documents"
    assert metadata["object_key"] == f"documentos/{DOC_ID}"
    assert metadata["generation"] == 7
    assert metadata["uploaded_by"] == "whatsapp-bot"
    assert metadata["estado"] == "stored"
    assert "url" not in str(sorted(metadata)).lower()

    h["ms"].update_prospect_summary.assert_awaited_once_with(
        PHONE_E164, "", {"doc_cedula_id": DOC_ID, "doc_cedula": True}
    )
    for fields in _summary_fields_calls(h["ms"]):
        assert "doc_cedula_url" not in fields
        assert "doc_recibo_gas_url" not in fields
        assert not any("url" in key for key in fields)


@pytest.mark.asyncio
async def test_mdp2_recibo_gas_flow_stores_opaque_reference_only():
    h = _harness(tipo="RECIBO_GAS")
    await _run_pipeline(h)

    metadata = h["ms"].register_document.await_args.args[0]
    assert metadata["tipo"] == "RECIBO_GAS"
    h["ms"].update_prospect_summary.assert_awaited_once_with(
        PHONE_E164, "", {"doc_recibo_gas_id": DOC_ID, "doc_recibo_gas": True}
    )
    for fields in _summary_fields_calls(h["ms"]):
        assert "doc_cedula_url" not in fields
        assert "doc_recibo_gas_url" not in fields


# ── MDP-3: fail-closed ─────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_mdp3_registration_failure_does_not_mark_flag_and_warns_user():
    h = _harness(tipo="CEDULA", register_side_effect=RuntimeError("firestore down"))
    await _run_pipeline(h)

    h["ms"].update_prospect_summary.assert_not_called()
    h["sender"].assert_any_call(PHONE_E164, PROBLEM_MESSAGE, phone_number_id=PHONE_NUMBER_ID)
