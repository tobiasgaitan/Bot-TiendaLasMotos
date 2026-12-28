"""Fake Firestore compartido async/sync para tests de identidad (BOT-STATE-LATCH-ATOMIC-001).

No es un test recolectable (nombre sin ``test_``). Emula:
- almacén de documentos + subcolecciones con lock thread-safe;
- ``create()`` atómico que lanza ``AlreadyExists`` si el doc existe;
- ``set(merge=True)``/``update()`` con field paths con puntos;
- transacción async serializable (asyncio.Lock) compatible con
  ``@firestore.async_transactional``.
"""
from __future__ import annotations

import asyncio
import copy
import threading
from typing import Any, Optional

from google.api_core.exceptions import AlreadyExists


class FakeSnapshot:
    def __init__(self, doc_id: str, data: Optional[dict]):
        self.id = doc_id
        self.exists = data is not None
        self._data = copy.deepcopy(data) if data is not None else None

    def to_dict(self):
        return copy.deepcopy(self._data) if self._data is not None else None


def _set_field(target: dict, dotted_key: str, value: Any) -> None:
    parts = dotted_key.split(".")
    node = target
    for part in parts[:-1]:
        child = node.get(part)
        if not isinstance(child, dict):
            child = {}
            node[part] = child
        node = child
    node[parts[-1]] = copy.deepcopy(value)


class FakeStore:
    def __init__(self, docs: Optional[dict[tuple[str, str], dict]] = None):
        self._lock = threading.RLock()
        self.docs: dict[tuple[str, str], dict] = copy.deepcopy(docs or {})
        self.subdocs: dict[tuple[str, str, str], dict[str, dict]] = {}
        self._auto = 0

    def get(self, collection: str, doc_id: str) -> Optional[dict]:
        with self._lock:
            data = self.docs.get((collection, doc_id))
            return copy.deepcopy(data) if data is not None else None

    def create(self, collection: str, doc_id: str, payload: dict) -> None:
        with self._lock:
            if (collection, doc_id) in self.docs:
                raise AlreadyExists(f"{collection}/{doc_id} exists")
            self.docs[(collection, doc_id)] = copy.deepcopy(payload)

    def set(self, collection: str, doc_id: str, payload: dict, merge: bool) -> None:
        with self._lock:
            key = (collection, doc_id)
            if not merge:
                self.docs[key] = copy.deepcopy(payload)
                return
            target = self.docs.setdefault(key, {})
            for k, v in payload.items():
                _set_field(target, k, v)

    def update(self, collection: str, doc_id: str, payload: dict) -> None:
        with self._lock:
            key = (collection, doc_id)
            if key not in self.docs:
                raise KeyError(f"update on missing {collection}/{doc_id}")
            target = self.docs[key]
            for k, v in payload.items():
                _set_field(target, k, v)

    def delete(self, collection: str, doc_id: str) -> None:
        with self._lock:
            self.docs.pop((collection, doc_id), None)

    def add_subdoc(self, collection: str, doc_id: str, sub: str, payload: dict) -> str:
        with self._lock:
            self._auto += 1
            sub_id = f"auto_{self._auto}"
            bucket = self.subdocs.setdefault((collection, doc_id, sub), {})
            bucket[sub_id] = copy.deepcopy(payload)
            return sub_id

    def subdocs_for(self, collection: str, doc_id: str, sub: str) -> dict[str, dict]:
        with self._lock:
            return copy.deepcopy(self.subdocs.get((collection, doc_id, sub), {}))


class AsyncFakeDocRef:
    def __init__(self, db: "AsyncFakeDB", collection: str, doc_id: str):
        self._db = db
        self._collection = collection
        self._doc_id = doc_id

    @property
    def id(self) -> str:
        return self._doc_id

    async def get(self, transaction=None):
        return FakeSnapshot(self._doc_id, self._db.store.get(self._collection, self._doc_id))

    async def create(self, payload: dict):
        self._db.store.create(self._collection, self._doc_id, payload)

    async def set(self, payload: dict, merge: bool = False):
        self._db.store.set(self._collection, self._doc_id, payload, merge)

    async def update(self, payload: dict):
        self._db.store.update(self._collection, self._doc_id, payload)

    async def delete(self):
        self._db.store.delete(self._collection, self._doc_id)

    def collection(self, sub: str) -> "AsyncFakeSubCollection":
        return AsyncFakeSubCollection(self._db, self._collection, self._doc_id, sub)


class AsyncFakeSubDocRef:
    def __init__(self, db: "AsyncFakeDB", collection: str, doc_id: str, sub: str, sub_id: str):
        self._db = db
        self._collection = collection
        self._doc_id = doc_id
        self._sub = sub
        self._sub_id = sub_id

    async def set(self, payload: dict):
        bucket = self._db.store.subdocs.setdefault(
            (self._collection, self._doc_id, self._sub), {}
        )
        bucket[self._sub_id] = copy.deepcopy(payload)


class AsyncFakeSubCollection:
    def __init__(self, db: "AsyncFakeDB", collection: str, doc_id: str, sub: str):
        self._db = db
        self._collection = collection
        self._doc_id = doc_id
        self._sub = sub

    def document(self, sub_id: Optional[str] = None):
        if sub_id is None:
            self._db.store._auto += 1
            sub_id = f"auto_{self._db.store._auto}"
        return AsyncFakeSubDocRef(
            self._db, self._collection, self._doc_id, self._sub, sub_id
        )


class AsyncFakeCollection:
    def __init__(self, db: "AsyncFakeDB", name: str):
        self._db = db
        self._name = name

    def document(self, doc_id: str) -> AsyncFakeDocRef:
        return AsyncFakeDocRef(self._db, self._name, doc_id)

    def where(self, *args, **kwargs):
        raise AssertionError("Identidad única no debe consultar por campo/where()")


class AsyncFakeTransaction:
    def __init__(self, db: "AsyncFakeDB"):
        self._db = db
        self._id = "fake-async-txn"
        self._read_only = False
        self._max_attempts = 1
        self._pending: list[tuple[AsyncFakeDocRef, dict]] = []

    def _clean_up(self):
        return None

    async def _begin(self, retry_id=None):
        await self._db._txn_lock.acquire()

    async def _commit(self):
        try:
            for ref, payload in self._pending:
                self._db.store.update(ref._collection, ref._doc_id, payload)
            self._pending.clear()
        finally:
            self._db._txn_lock.release()

    async def _rollback(self):
        self._pending.clear()
        if self._db._txn_lock.locked():
            self._db._txn_lock.release()

    def update(self, ref: AsyncFakeDocRef, payload: dict):
        self._pending.append((ref, copy.deepcopy(payload)))


class AsyncFakeDB:
    def __init__(self, store: FakeStore):
        self.store = store
        self._txn_lock = asyncio.Lock()

    def collection(self, name: str) -> AsyncFakeCollection:
        return AsyncFakeCollection(self, name)

    def transaction(self, max_attempts: int = 5, read_only: bool = False):
        return AsyncFakeTransaction(self)


class SyncFakeDocRef:
    def __init__(self, db: "SyncFakeDB", collection: str, doc_id: str):
        self._db = db
        self._collection = collection
        self._doc_id = doc_id

    @property
    def id(self) -> str:
        return self._doc_id

    def get(self, transaction=None):
        return FakeSnapshot(self._doc_id, self._db.store.get(self._collection, self._doc_id))

    def create(self, payload: dict):
        self._db.store.create(self._collection, self._doc_id, payload)

    def set(self, payload: dict, merge: bool = False):
        self._db.store.set(self._collection, self._doc_id, payload, merge)

    def update(self, payload: dict):
        self._db.store.update(self._collection, self._doc_id, payload)

    def delete(self):
        self._db.store.delete(self._collection, self._doc_id)


class SyncFakeCollection:
    def __init__(self, db: "SyncFakeDB", name: str):
        self._db = db
        self._name = name

    def document(self, doc_id: str) -> SyncFakeDocRef:
        return SyncFakeDocRef(self._db, self._name, doc_id)


class SyncFakeDB:
    def __init__(self, store: FakeStore):
        self.store = store

    def collection(self, name: str) -> SyncFakeCollection:
        return SyncFakeCollection(self, name)
