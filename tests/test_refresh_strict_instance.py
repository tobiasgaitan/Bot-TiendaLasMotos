"""[BOT-BUILD-C5-083-REFRESH-INSTANCE] Pines estrictos por instancia para refresh_strict."""

from __future__ import annotations

import copy
import hashlib
import threading
from datetime import datetime
from typing import Any

import pytest

from app.core.config_loader import ConfigLoader, ConfigRefreshError

PERSONALITY_PATH = "configuracion/juan_pablo_personality"


class FakeDoc:
    def __init__(self, payload: Any, exists: bool = True):
        self._payload = payload
        self.exists = exists

    def to_dict(self) -> Any:
        if isinstance(self._payload, Exception):
            raise self._payload
        return copy.deepcopy(self._payload)


class FakeDocRef:
    def __init__(self, db: FakeDB, path: str):
        self._db = db
        self._path = path

    def get(self) -> FakeDoc:
        return self._db.get_doc(self._path)


class FakeCollection:
    def __init__(self, db: FakeDB, path: str):
        self._db = db
        self._path = path

    def document(self, name: str) -> FakeDocRef:
        return FakeDocRef(self._db, f"{self._path}/{name}")


class FakeDB:
    def __init__(self, payload: Any = None):
        self.payload = payload if payload is not None else {"system_instruction": "Firestore válida"}
        self.failure: Exception | None = None
        self.docs = {PERSONALITY_PATH: copy.deepcopy(self.payload)}
        self.reads = 0
        self._lock = threading.Lock()

    def collection(self, name: str) -> FakeCollection:
        return FakeCollection(self, name)

    def get_doc(self, path: str) -> FakeDoc:
        assert path == PERSONALITY_PATH
        with self._lock:
            self.reads += 1
        if self.failure is not None:
            raise self.failure
        if isinstance(self.payload, Exception):
            return FakeDoc(self.payload)
        return FakeDoc(copy.deepcopy(self.payload))

    def set_payload(self, payload: Any) -> None:
        self.payload = payload


@pytest.fixture()
def loader_and_db():
    previous_instance = ConfigLoader._instance
    previous_initialized = ConfigLoader._initialized
    ConfigLoader._instance = None
    ConfigLoader._initialized = False

    db = FakeDB({"system_instruction": "anterior", "model_version": "v1"})
    loader = ConfigLoader(db)  # type: ignore[arg-type]
    loader._juan_pablo_personality = {"system_instruction": "anterior", "model_version": "v1"}
    loader._routing_rules = {"financial_keywords": ["antigua"]}
    loader._catalog_config = {"items": ["antiguo"]}
    yield loader, db

    ConfigLoader._instance = previous_instance
    ConfigLoader._initialized = previous_initialized


def _snapshot(loader: ConfigLoader) -> dict[str, Any]:
    return {
        "personality": copy.deepcopy(loader._juan_pablo_personality),
        "routing": copy.deepcopy(loader._routing_rules),
        "catalog": copy.deepcopy(loader._catalog_config),
        "last_loaded": loader._last_loaded,
    }


def _set_previous(loader: ConfigLoader) -> None:
    loader._juan_pablo_personality = {"system_instruction": "último válido", "model_version": "old"}
    loader._routing_rules = {"financial_keywords": ["preservado"]}
    loader._catalog_config = {"items": ["preservado"]}


def test_refresh_strict_reads_firestore_not_memory(loader_and_db):
    loader, db = loader_and_db
    db.set_payload({"system_instruction": "Firestore nueva"})
    loader._last_loaded = datetime.now()

    result = loader.refresh_strict()

    assert loader.get_juan_pablo_personality()["system_instruction"] == "Firestore nueva"
    assert result["changed"] is True
    assert db.reads == 1


def test_refresh_strict_atomically_replaces_complete_snapshot(loader_and_db):
    loader, db = loader_and_db
    old_personality = {"system_instruction": "old", "nested": {"versions": [1]}}
    old_reference = copy.deepcopy(old_personality)
    loader._juan_pablo_personality = old_personality
    loader._routing_rules = {"financial_keywords": ["untouched"]}
    loader._catalog_config = {"items": ["untouched"]}
    routing_before = copy.deepcopy(loader._routing_rules)
    catalog_before = copy.deepcopy(loader._catalog_config)
    firestore_payload = {
        "system_instruction": "new complete",
        "model_version": "v2",
        "catalog_knowledge": ["moto"],
        "nested": {"versions": [2]},
    }
    db.set_payload(firestore_payload)

    loader.refresh_strict()

    assert loader._juan_pablo_personality == firestore_payload
    assert loader._juan_pablo_personality is not old_personality
    assert old_personality == old_reference
    assert loader._routing_rules == routing_before
    assert loader._catalog_config == catalog_before


def test_refresh_strict_firestore_exception_preserves_snapshot(loader_and_db):
    loader, db = loader_and_db
    _set_previous(loader)
    before = _snapshot(loader)
    db.failure = RuntimeError("simulated Firestore failure SECRET-PAYLOAD")

    with pytest.raises(RuntimeError, match="simulated Firestore failure"):
        loader.refresh_strict()

    assert _snapshot(loader) == before
    print("FIRESTORE FAILURE PRESERVED SNAPSHOT: previous in-memory cache + routing + catalog intact")


def test_refresh_strict_missing_document_preserves_snapshot(loader_and_db):
    loader, db = loader_and_db
    _set_previous(loader)
    before = _snapshot(loader)

    class MissingDocRef(FakeDocRef):
        def get(self) -> FakeDoc:
            return FakeDoc(None, exists=False)

    original_collection = db.collection

    class MissingCollection(FakeCollection):
        def document(self, name: str) -> FakeDocRef:
            return MissingDocRef(db, f"{self._path}/{name}")

    def missing_collection(name: str) -> FakeCollection:
        collection = original_collection(name)
        return MissingCollection(collection._db, collection._path)

    db.collection = missing_collection  # type: ignore[method-assign]
    with pytest.raises(ConfigRefreshError):
        loader.refresh_strict()
    assert _snapshot(loader) == before


def test_refresh_strict_document_to_dict_exception_preserves_snapshot(loader_and_db):
    loader, db = loader_and_db
    _set_previous(loader)
    before = _snapshot(loader)
    db.payload = ValueError("to_dict failed")

    with pytest.raises(ValueError, match="to_dict failed"):
        loader.refresh_strict()
    assert _snapshot(loader) == before


def test_refresh_strict_non_dict_payload_preserves_snapshot(loader_and_db):
    loader, db = loader_and_db
    _set_previous(loader)
    before = _snapshot(loader)
    db.payload = ["not", "a", "dict"]

    with pytest.raises(ConfigRefreshError):
        loader.refresh_strict()
    assert _snapshot(loader) == before


@pytest.mark.parametrize("invalid", ["", "   ", None, 123, [], {}, b"bytes"])
def test_refresh_strict_invalid_system_instruction_preserves_snapshot(loader_and_db, invalid):
    loader, db = loader_and_db
    _set_previous(loader)
    before = _snapshot(loader)
    db.payload = {"system_instruction": invalid, "model_version": "v2"}

    with pytest.raises(ConfigRefreshError):
        loader.refresh_strict()
    assert _snapshot(loader) == before


def test_refresh_strict_missing_system_instruction_preserves_snapshot(loader_and_db):
    loader, db = loader_and_db
    _set_previous(loader)
    before = _snapshot(loader)
    db.payload = {"model_version": "v2"}

    with pytest.raises(ConfigRefreshError):
        loader.refresh_strict()
    assert _snapshot(loader) == before


def test_refresh_strict_never_uses_defaults_or_repo_fallback(loader_and_db, monkeypatch):
    loader, db = loader_and_db
    _set_previous(loader)
    before = _snapshot(loader)
    db.failure = RuntimeError("Firestore down")

    def forbidden(*args, **kwargs):  # pragma: no cover - must never run
        raise AssertionError("fallback was called")

    monkeypatch.setattr(ConfigLoader, "_get_default_juan_pablo_personality", forbidden)
    monkeypatch.setattr(ConfigLoader, "_initialize_defaults", forbidden)

    with pytest.raises(RuntimeError, match="Firestore down"):
        loader.refresh_strict()
    assert _snapshot(loader) == before
    assert loader._juan_pablo_personality == {"system_instruction": "último válido", "model_version": "old"}


def test_refresh_strict_does_not_modify_firestore(loader_and_db):
    loader, db = loader_and_db
    firestore_before = copy.deepcopy(db.payload)
    db.docs_before = copy.deepcopy(db.docs) if hasattr(db, "docs") else None
    db.payload = {"system_instruction": "solo lectura", "model_version": "v3"}
    firestore_before = copy.deepcopy(db.payload)

    loader.refresh_strict()

    assert db.payload == firestore_before
    assert loader._juan_pablo_personality == firestore_before


def test_refresh_strict_changed_reflects_any_payload_change_not_only_instruction(loader_and_db):
    loader, db = loader_and_db
    loader._juan_pablo_personality = {"system_instruction": "misma", "model_version": "v1"}
    db.payload = {"system_instruction": "misma", "model_version": "v2"}

    result = loader.refresh_strict()

    assert result["changed"] is True
    assert result["source_digest"] == hashlib.sha256("misma".encode("utf-8")).hexdigest()


def test_refresh_strict_idempotent_repeat(loader_and_db):
    loader, db = loader_and_db
    db.payload = {"system_instruction": "misma", "model_version": "v1"}

    first = loader.refresh_strict()
    second = loader.refresh_strict()

    assert first["source_digest"] == second["source_digest"]
    assert first["revision"] == second["revision"]
    assert first["changed"] is True
    assert second["changed"] is False
    assert first["instance_id"] == second["instance_id"]
    assert db.reads == 2


def test_refresh_strict_result_contract_and_digest(loader_and_db):
    loader, db = loader_and_db
    instruction = "Regla de cierre canónica"
    db.payload = {"system_instruction": instruction, "model_version": "v2"}

    result = loader.refresh_strict()

    digest = hashlib.sha256(instruction.encode("utf-8")).hexdigest()
    assert set(result) == {"source_digest", "revision", "instance_id", "changed", "reloaded_at"}
    assert result["source_digest"] == digest
    assert result["revision"] == digest
    assert result["instance_id"]
    assert result["changed"] is True
    assert isinstance(result["reloaded_at"], str)
    parsed = datetime.fromisoformat(result["reloaded_at"].replace("Z", "+00:00"))
    assert parsed.tzinfo is not None
    assert "instruction" not in result
    assert "instruction_preview" not in result
    assert "system_instruction" not in result


def test_refresh_strict_concurrent_reads_never_empty_or_torn(loader_and_db):
    loader, db = loader_and_db
    old_snapshot = {"system_instruction": "old complete", "version": 1, "nested": {"x": [1]}}
    new_snapshot = {"system_instruction": "new complete", "version": 2, "nested": {"x": [2]}}
    loader._juan_pablo_personality = old_snapshot
    db.payload = new_snapshot

    stop = threading.Event()
    violations: list[Any] = []
    reads = [0]

    def reader():
        while not stop.is_set():
            value = loader._juan_pablo_personality
            reads[0] += 1
            if value != old_snapshot and value != new_snapshot:
                violations.append(copy.deepcopy(value))

    threads = [threading.Thread(target=reader, daemon=True) for _ in range(4)]
    for thread in threads:
        thread.start()
    try:
        loader.refresh_strict()
    finally:
        stop.set()
        for thread in threads:
            thread.join(timeout=5)

    assert reads[0] > 0
    assert violations == []
    assert loader._juan_pablo_personality == new_snapshot


def test_refresh_strict_concurrent_refreshes_are_serialized(loader_and_db):
    loader, db = loader_and_db
    barrier = threading.Barrier(8)
    errors: list[Exception] = []

    def worker(version: int):
        try:
            barrier.wait(timeout=5)
            db.payload = {"system_instruction": f"version-{version}", "version": version}
            loader.refresh_strict()
        except Exception as exc:  # pragma: no cover - diagnostic
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(version,)) for version in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert errors == []
    assert loader._juan_pablo_personality is not None
    instruction = loader._juan_pablo_personality["system_instruction"]
    version = loader._juan_pablo_personality.get("version")
    assert instruction == f"version-{version}"
    assert isinstance(version, int)
    assert 0 <= version < 8
