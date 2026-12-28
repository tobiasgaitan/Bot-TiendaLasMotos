import pytest
import asyncio

from app.services.memory_service import MemoryService
from tests.prospect_firestore_fake import AsyncFakeDB, FakeStore

COLLECTION = "prospectos"


@pytest.mark.asyncio
async def test_reset_concurrency_storm_and_metadata_fluidity():
    """
    [BOT-STATE-LATCH-ATOMIC-001] Ráfaga concurrente de acuses (sent, delivered,
    read) sobre un teléfono sin documento: sent/delivered se ignoran; read crea
    UN único doc BARE canónico (sin duplicado +57) con llaves CRM válidas.
    """
    phone = "573192564288"
    store = FakeStore()
    memory_service = MemoryService(db=AsyncFakeDB(store))

    await asyncio.gather(
        memory_service.update_whatsapp_status(phone, "sent", "wamid.1"),
        memory_service.update_whatsapp_status(phone, "delivered", "wamid.2"),
        memory_service.update_whatsapp_status(phone, "read", "wamid.3"),
    )

    doc = store.get(COLLECTION, phone)
    assert doc is not None, "read debe crear el doc bare canónico"
    assert store.get(COLLECTION, "+" + phone) is None, "no debe crear doc +57"
    assert doc.get("chatbot_status") == "ACTIVE"
    assert doc.get("status") == "PENDING"
    assert doc.get("celular") == phone
    assert doc.get("whatsapp_delivery_status") == "read"
    assert doc.get("metadata", {}).get("whatsapp", {}).get("last_status") == "read"
