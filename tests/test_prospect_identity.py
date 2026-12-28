"""Identidad única de prospectos y atomicidad (BOT-STATE-LATCH-ATOMIC-001).

Cubre:
- docId canónico bare (57...) con resolución dual bare-first/fallback +57...;
- dual: prevalece bare + log CRITICAL DUAL_DOCID (no rechaza, no migra);
- create=True atómico por precondición create() (carreras bare única);
- transition_to_in_progress atómica por transacción (un solo ganador);
- reset-handoff sync + acuse read async concurrentes sobre teléfono sin doc;
- acuses: sent/delivered sin doc se ignoran; read crea bare canónico;
- register_document: prospecto_id bare canónico.
"""
from __future__ import annotations

import asyncio
import logging
from unittest.mock import MagicMock, patch

import pytest

from app.core.utils import PhoneNormalizer
from app.routers import admin
from app.services import prospect_identity
from app.services.memory_service import MemoryService
from tests.prospect_firestore_fake import AsyncFakeDB, FakeStore, SyncFakeDB

COLLECTION = "prospectos"
PHONE_BARE = "573001234567"
PHONE_E164 = "+573001234567"
PHONE_OTHER_BARE = "573001234568"


def _store(docs: dict[str, dict] | None = None) -> FakeStore:
    return FakeStore(
        {(COLLECTION, doc_id): data for doc_id, data in (docs or {}).items()}
    )


def _ms(store: FakeStore) -> MemoryService:
    return MemoryService(db=AsyncFakeDB(store))


def _pending(nombre: str = "Ana") -> dict:
    return {"status": "PENDING", "nombre": nombre, "celular": PHONE_BARE}


def test_docid_candidates_bare_first_and_transport_unchanged() -> None:
    assert prospect_identity.docid_candidates("573001234567") == (
        PHONE_BARE,
        PHONE_E164,
    )
    assert prospect_identity.docid_candidates("+573001234567") == (
        PHONE_BARE,
        PHONE_E164,
    )
    assert prospect_identity.docid_candidates("3001234567") == (
        PHONE_BARE,
        PHONE_E164,
    )
    # Transporte Meta sigue siendo E.164 sin '+'
    assert PhoneNormalizer.normalize("573001234567").lstrip("+") == PHONE_BARE


@pytest.mark.asyncio
async def test_resolver_bare_only_plus_only_dual_none(caplog) -> None:
    # bare-only
    store = _store({PHONE_BARE: _pending()})
    db = AsyncFakeDB(store)
    resolved = await prospect_identity.resolve_existing_async(db, COLLECTION, PHONE_BARE)
    assert resolved is not None and resolved.doc_id == PHONE_BARE and resolved.dual is False

    # plus-only (fallback legado)
    store = _store({PHONE_E164: _pending()})
    db = AsyncFakeDB(store)
    resolved = await prospect_identity.resolve_existing_async(db, COLLECTION, PHONE_BARE)
    assert resolved is not None and resolved.doc_id == PHONE_E164 and resolved.dual is False

    # dual: prevalece bare + log CRITICAL; + no se toca
    store = _store({PHONE_BARE: _pending("Bare"), PHONE_E164: _pending("Plus")})
    db = AsyncFakeDB(store)
    with caplog.at_level(logging.CRITICAL):
        resolved = await prospect_identity.resolve_existing_async(db, COLLECTION, PHONE_BARE)
    assert resolved is not None and resolved.doc_id == PHONE_BARE and resolved.dual is True
    assert "DUAL_DOCID" in caplog.text
    assert store.get(COLLECTION, PHONE_E164)["nombre"] == "Plus"

    # none
    db = AsyncFakeDB(_store())
    assert await prospect_identity.resolve_existing_async(db, COLLECTION, PHONE_BARE) is None


def test_sync_resolver_bare_first_fallback_and_dual() -> None:
    store = _store({PHONE_BARE: _pending()})
    resolved = prospect_identity.resolve_existing_sync(
        SyncFakeDB(store), COLLECTION, PHONE_BARE
    )
    assert resolved.doc_id == PHONE_BARE

    store = _store({PHONE_E164: _pending()})
    resolved = prospect_identity.resolve_existing_sync(
        SyncFakeDB(store), COLLECTION, PHONE_BARE
    )
    assert resolved.doc_id == PHONE_E164

    store = _store({PHONE_BARE: _pending(), PHONE_E164: _pending()})
    with patch.object(prospect_identity.logger, "critical") as critical:
        resolved = prospect_identity.resolve_existing_sync(
            SyncFakeDB(store), COLLECTION, PHONE_BARE
        )
    assert resolved.doc_id == PHONE_BARE and resolved.dual is True
    assert critical.called
    assert "DUAL_DOCID" in str(critical.call_args)


@pytest.mark.asyncio
async def test_bare_only_methods_use_bare_doc_and_never_create_plus() -> None:
    store = _store({PHONE_BARE: _pending()})
    ms = _ms(store)

    await ms.save_message(PHONE_BARE, "user", "hola")
    await ms.update_last_interaction(PHONE_BARE)
    await ms.reset_phase_latches(PHONE_BARE)
    assert await ms.set_human_help_status(PHONE_BARE, True) is True
    await ms.update_whatsapp_status(PHONE_BARE, "delivered", "wamid.1")

    assert store.get(COLLECTION, PHONE_E164) is None
    assert len(store.subdocs_for(COLLECTION, PHONE_BARE, "historial")) == 1
    assert store.subdocs_for(COLLECTION, PHONE_E164, "historial") == {}
    doc = store.get(COLLECTION, PHONE_BARE)
    assert doc["human_help_requested"] is True
    assert doc["reset_by"] == "system_reset_command"
    assert doc["whatsapp_delivery_status"] == "delivered"
    assert "fecha" in doc


@pytest.mark.asyncio
async def test_plus_only_methods_operate_on_plus_doc_without_creating_bare() -> None:
    plus_doc = {"status": "PENDING", "nombre": "Legacy", "celular": PHONE_E164}
    store = _store({PHONE_E164: plus_doc})
    ms = _ms(store)

    data = await ms.get_prospect_data(PHONE_BARE)
    assert data["exists"] is True and data["nombre"] == "Legacy"
    await ms.save_message(PHONE_BARE, "user", "hola")
    await ms.update_last_interaction(PHONE_BARE)
    assert await ms.set_human_help_status(PHONE_BARE, True) is True
    await ms.update_whatsapp_status(PHONE_BARE, "delivered", "wamid.2")

    assert store.get(COLLECTION, PHONE_BARE) is None
    assert len(store.subdocs_for(COLLECTION, PHONE_E164, "historial")) == 1
    doc = store.get(COLLECTION, PHONE_E164)
    assert doc["human_help_requested"] is True
    assert doc["whatsapp_delivery_status"] == "delivered"


@pytest.mark.asyncio
async def test_transition_is_atomic_only_one_concurrent_winner() -> None:
    store = _store({PHONE_BARE: _pending()})
    ms = _ms(store)
    results = await asyncio.gather(
        ms.transition_to_in_progress(PHONE_BARE),
        ms.transition_to_in_progress(PHONE_BARE),
    )
    assert sorted(results) == [False, True]
    assert store.get(COLLECTION, PHONE_BARE)["status"] == "IN_PROGRESS"


@pytest.mark.asyncio
async def test_transition_dual_bare_prevails_and_plus_untouched(caplog) -> None:
    store = _store({
        PHONE_BARE: {"status": "PENDING"},
        PHONE_E164: {"status": "PENDING"},
    })
    ms = _ms(store)
    with caplog.at_level(logging.CRITICAL):
        assert await ms.transition_to_in_progress(PHONE_BARE) is True
    assert store.get(COLLECTION, PHONE_BARE)["status"] == "IN_PROGRESS"
    assert store.get(COLLECTION, PHONE_E164)["status"] == "PENDING"
    assert "DUAL_DOCID" in caplog.text


@pytest.mark.asyncio
async def test_transition_plus_only_fallback_works() -> None:
    store = _store({PHONE_E164: {"status": "PENDING"}})
    ms = _ms(store)
    assert await ms.transition_to_in_progress(PHONE_BARE) is True
    assert store.get(COLLECTION, PHONE_E164)["status"] == "IN_PROGRESS"
    assert store.get(COLLECTION, PHONE_BARE) is None


@pytest.mark.asyncio
async def test_create_missing_prospect_concurrent_only_one_bare() -> None:
    store = _store()
    ms = _ms(store)
    await asyncio.gather(
        ms.create_prospect_if_missing(PHONE_BARE),
        ms.create_prospect_if_missing(PHONE_BARE),
        ms.create_prospect_if_missing(PHONE_BARE),
    )
    assert store.get(COLLECTION, PHONE_BARE) is not None
    assert store.get(COLLECTION, PHONE_E164) is None
    doc = store.get(COLLECTION, PHONE_BARE)
    assert doc["status"] == "PENDING"
    assert doc["celular"] == PHONE_BARE


@pytest.mark.asyncio
async def test_update_whatsapp_status_missing_sent_delivered_ignored_then_read_creates_bare() -> None:
    store = _store()
    ms = _ms(store)
    await ms.update_whatsapp_status(PHONE_BARE, "sent", "wamid.s")
    await ms.update_whatsapp_status(PHONE_BARE, "delivered", "wamid.d")
    assert store.get(COLLECTION, PHONE_BARE) is None
    assert store.get(COLLECTION, PHONE_E164) is None

    await ms.update_whatsapp_status(PHONE_BARE, "read", "wamid.r")
    doc = store.get(COLLECTION, PHONE_BARE)
    assert doc is not None
    assert store.get(COLLECTION, PHONE_E164) is None
    assert doc["status"] == "PENDING"
    assert doc["celular"] == PHONE_BARE
    assert doc["whatsapp_delivery_status"] == "read"
    assert doc["metadata"]["whatsapp"]["last_status"] == "read"
    assert doc["metadata"]["whatsapp"]["last_wamid"] == "wamid.r"
    assert "whatsapp_read_at" in doc


@pytest.mark.asyncio
async def test_update_whatsapp_status_concurrent_reads_create_single_bare() -> None:
    store = _store()
    ms = _ms(store)
    await asyncio.gather(
        ms.update_whatsapp_status(PHONE_BARE, "read", "wamid.1"),
        ms.update_whatsapp_status(PHONE_BARE, "read", "wamid.2"),
    )
    assert store.get(COLLECTION, PHONE_BARE) is not None
    assert store.get(COLLECTION, PHONE_E164) is None
    assert store.get(COLLECTION, PHONE_BARE)["whatsapp_delivery_status"] == "read"


@pytest.mark.asyncio
async def test_reset_handoff_and_read_acuse_race_on_missing_phone_creates_single_bare() -> None:
    store = _store()
    ms = _ms(store)
    sync_db = SyncFakeDB(store)

    def _reset_handoff_thread() -> None:
        with patch.object(admin, "firestore") as mock_firestore:
            mock_firestore.Client.return_value = sync_db
            mock_firestore.SERVER_TIMESTAMP = "SERVER_TS"
            admin._set_human_help_status_direct(PHONE_BARE, True)

    await asyncio.gather(
        asyncio.to_thread(_reset_handoff_thread),
        ms.update_whatsapp_status(PHONE_BARE, "read", "wamid.race"),
    )

    assert store.get(COLLECTION, PHONE_BARE) is not None
    assert store.get(COLLECTION, PHONE_E164) is None
    doc = store.get(COLLECTION, PHONE_BARE)
    assert doc["human_help_requested"] is True
    assert doc["whatsapp_delivery_status"] == "read"
    assert doc["metadata"]["whatsapp"]["last_status"] == "read"


@pytest.mark.asyncio
async def test_set_human_help_status_creates_bare_when_missing() -> None:
    store = _store()
    ms = _ms(store)
    assert await ms.set_human_help_status(PHONE_BARE, True) is True
    assert store.get(COLLECTION, PHONE_BARE)["human_help_requested"] is True
    assert store.get(COLLECTION, PHONE_E164) is None
