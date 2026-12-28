import asyncio
import os
import sys

# Asegurar que el path del proyecto esté disponible
sys.path.append(os.getcwd())

from app.services.memory_service import MemoryService
from tests.prospect_firestore_fake import AsyncFakeDB, FakeStore

COLLECTION = "prospectos"
BARE = "573227303760"


async def test_create_prospect_initializes_pending_status():
    """[SYNC-CRM] create_prospect_if_missing inicializa PENDING en doc bare canónico."""
    store = FakeStore()
    memory_service = MemoryService(db=AsyncFakeDB(store))

    await memory_service.create_prospect_if_missing("3227303760")

    doc = store.get(COLLECTION, BARE)
    assert doc is not None, "debe crear doc bare canónico (57...)"
    assert store.get(COLLECTION, "+" + BARE) is None
    assert doc.get("status") == "PENDING"
    assert doc.get("celular") == BARE
    print("✅ create_prospect_if_missing inicializa en PENDING (bare)")


async def test_transition_pending_to_in_progress():
    """[ARCH-BULK-META-010] transition_to_in_progress atómica PENDING -> IN_PROGRESS."""
    store = FakeStore({(COLLECTION, BARE): {"status": "PENDING"}})
    memory_service = MemoryService(db=AsyncFakeDB(store))

    result = await memory_service.transition_to_in_progress("3227303760")

    assert result is True
    assert store.get(COLLECTION, BARE)["status"] == "IN_PROGRESS"
    print("✅ transition_to_in_progress funciona correctamente (PENDING -> IN_PROGRESS)")


async def test_update_whatsapp_status_top_level_sync():
    """[SYNC-CRM] update_whatsapp_status sincroniza top-level y errores en doc resuelto."""
    store = FakeStore({(COLLECTION, BARE): {"status": "PENDING"}})
    memory_service = MemoryService(db=AsyncFakeDB(store))

    await memory_service.update_whatsapp_status(
        phone_number="3227303760",
        status_value="failed",
        wamid="ABC.123",
        errors=[{"message": "Account not registered", "code": 131030}],
    )

    doc = store.get(COLLECTION, BARE)
    assert doc["whatsapp_delivery_status"] == "failed"
    assert doc["last_whatsapp_error"] == "Account not registered"
    assert store.get(COLLECTION, "+" + BARE) is None
    print("✅ update_whatsapp_status sincroniza campos top-level y maneja errores")


async def run_all():
    print("🚀 Iniciando validación de restauración de memoria v9.8.2...\n")
    try:
        await test_create_prospect_initializes_pending_status()
        await test_transition_pending_to_in_progress()
        await test_update_whatsapp_status_top_level_sync()
        print("\n🏆 TODAS LAS PRUEBAS PASARON EXITOSAMENTE (Score: 1.000)")
    except Exception as e:
        print(f"\n❌ ERROR EN LA VALIDACIÓN: {str(e)}")
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(run_all())
