"""Contrato v3 de POST /api/admin/campaign/start (BOT-CAMPAIGN-TARGETS-001).

Cubre:
- request model: targets obligatorio, extra=forbid (rechaza limit/campos desconocidos);
- validación de teléfono +57 + 10 dígitos;
- preflight todo-o-nada sobre lista mixta (cero envíos si algo falla);
- resolución dual de docId (+57... / 57...) y rechazo de doble candidato;
- claim transaccional PENDING -> IN_PROGRESS con concurrencia (un ganador);
- clasificación de errores Meta: solo rechazo definitivo revierte a PENDING;
  retryable/config/uncertain retienen el claim y registran outcome;
- sin consulta de cola legacy ni metadata.source;
- [BOT-BUILD-FRONTERA-WEB-CONSENT-001] gate determinista de elegibilidad de
  consentimiento en el preflight (todo-o-nada 422, estado intacto), flags con
  default seguro y parseo fail-safe, hook de edad apagado por defecto.

Firestore y transporte son dobles en memoria; no se ejecuta ninguna campaña real.
"""

from __future__ import annotations

import asyncio
import copy
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.routers import admin
from app.services.paso1_gate import HABEAS_CONSENT_SOURCE

COLLECTION = "prospectos"
API_KEY = "TEST_MASTER_KEY"


class FakeSnapshot:
    def __init__(self, doc_id: str, exists: bool, data: dict | None):
        self.id = doc_id
        self.exists = exists
        self._data = copy.deepcopy(data) if data is not None else None

    def to_dict(self):
        return copy.deepcopy(self._data) if self._data is not None else None


class FakeSubDocRef:
    def __init__(self, db: "FakeFirestore", collection: str, doc_id: str, sub: str, sub_id: str):
        self._db = db
        self._collection = collection
        self._doc_id = doc_id
        self._sub = sub
        self._sub_id = sub_id

    async def set(self, data: dict):
        bucket = self._db._substore.setdefault(
            (self._collection, self._doc_id, self._sub), {}
        )
        bucket[self._sub_id] = copy.deepcopy(data)


class FakeSubCollection:
    def __init__(self, db: "FakeFirestore", collection: str, doc_id: str, sub: str):
        self._db = db
        self._collection = collection
        self._doc_id = doc_id
        self._sub = sub

    def document(self, sub_id: str | None = None) -> FakeSubDocRef:
        if sub_id is None:
            self._db._auto_id += 1
            sub_id = f"auto_{self._db._auto_id}"
        return FakeSubDocRef(
            self._db, self._collection, self._doc_id, self._sub, sub_id
        )


class FakeDocRef:
    def __init__(self, db: "FakeFirestore", collection: str, doc_id: str):
        self._db = db
        self._collection = collection
        self._doc_id = doc_id

    @property
    def id(self) -> str:
        return self._doc_id

    async def get(self, transaction=None):
        data = self._db._store.get(self._collection, {}).get(self._doc_id)
        return FakeSnapshot(self._doc_id, data is not None, data)

    async def update(self, payload: dict):
        self._db._apply_update(self._collection, self._doc_id, payload)

    def collection(self, name: str) -> FakeSubCollection:
        return FakeSubCollection(self._db, self._collection, self._doc_id, name)


class FakeCollection:
    def __init__(self, db: "FakeFirestore", name: str):
        self._db = db
        self._name = name

    def document(self, doc_id: str) -> FakeDocRef:
        return FakeDocRef(self._db, self._name, doc_id)

    def where(self, *args, **kwargs):
        raise AssertionError("El contrato v3 no debe consultar la cola legacy con where()")


class FakeTransaction:
    """Transacción serializable en memoria (emula la contención de Firestore)."""

    def __init__(self, db: "FakeFirestore"):
        self._db = db
        self._id = "fake-txn"
        self._read_only = False
        self._max_attempts = 1
        self._pending: list[tuple[FakeDocRef, dict]] = []

    def _clean_up(self):
        return None

    async def _begin(self, retry_id=None):
        await self._db._txn_lock.acquire()

    async def _commit(self):
        try:
            for ref, payload in self._pending:
                self._db._apply_update(ref._collection, ref._doc_id, payload)
            self._pending.clear()
        finally:
            self._db._txn_lock.release()

    async def _rollback(self):
        self._pending.clear()
        if self._db._txn_lock.locked():
            self._db._txn_lock.release()

    def update(self, ref: FakeDocRef, payload: dict):
        self._pending.append((ref, copy.deepcopy(payload)))


class FakeFirestore:
    def __init__(self, docs: dict[str, dict[str, dict]] | None = None):
        self._store = copy.deepcopy(docs or {COLLECTION: {}})
        self._substore: dict[tuple[str, str, str], dict[str, dict]] = {}
        self._auto_id = 0
        self._txn_lock = asyncio.Lock()

    def collection(self, name: str) -> FakeCollection:
        return FakeCollection(self, name)

    def transaction(self, max_attempts: int = 5, read_only: bool = False) -> FakeTransaction:
        return FakeTransaction(self)

    def _apply_update(self, collection: str, doc_id: str, payload: dict):
        data = self._store.setdefault(collection, {}).setdefault(doc_id, {})
        for key, value in payload.items():
            parts = key.split(".")
            target = data
            for part in parts[:-1]:
                nested = target.get(part)
                if not isinstance(nested, dict):
                    nested = {}
                    target[part] = nested
                target = nested
            target[parts[-1]] = value

    def doc(self, doc_id: str) -> dict | None:
        return self._store.get(COLLECTION, {}).get(doc_id)

    def subdocs(self, doc_id: str, sub: str = "historial") -> dict[str, dict]:
        return self._substore.get((COLLECTION, doc_id, sub), {})


def _request(celulares: list[str], **overrides) -> admin.CampaignRequest:
    data = {
        "targets": [{"celular": c} for c in celulares],
        "template_a": "tpl_a",
        "template_b": "tpl_b",
        "language": "es_CO",
        "phone_id": "1021779847693778",
    }
    data.update(overrides)
    return admin.CampaignRequest(**data)


def _pending(celular: str = "573001234567", nombre: str = "Ana") -> dict:
    """Prospecto PENDING elegible: consentimiento Habeas Data verificado.

    [BOT-BUILD-FRONTERA-WEB-CONSENT-001 C-4] Al activar el gate de campaña,
    los casos existentes deben representar leads elegibles (accepted=True +
    source marker canónico). Los casos sin consentimiento viven solo en los
    tests negativos nuevos.
    """
    return {
        "status": "PENDING",
        "celular": celular,
        "nombre": nombre,
        "habeas_data_accepted": True,
        "habeas_data_accepted_source": HABEAS_CONSENT_SOURCE,
    }


async def _invoke(
    db: FakeFirestore,
    request: admin.CampaignRequest,
    *,
    send_side_effect=None,
    save_side_effect=None,
    fields: object = ("nombre",),
    captured: dict | None = None,
):
    import app.services.memory_service as memory_module
    from app.services.memory_service import MemoryService
    from app.services.template_service import template_service
    from app.services.whatsapp_service import whatsapp_service

    template_fields = fields

    async def _get_fields(template_name: str):
        if isinstance(template_fields, dict):
            return template_fields.get(template_name)
        if template_fields is None:
            return None
        return list(template_fields)

    events: list[str] = []
    real_memory = MemoryService(db)
    orig_save_for_doc = real_memory.save_message_for_doc

    async def _save(*args, **kwargs):
        events.append("save")
        if save_side_effect is not None:
            result = save_side_effect(*args, **kwargs)
            if asyncio.iscoroutine(result):
                await result
        return await orig_save_for_doc(*args, **kwargs)

    async def _send(*args, **kwargs):
        events.append("send")
        if send_side_effect is not None:
            result = send_side_effect(*args, **kwargs)
            if asyncio.iscoroutine(result):
                return await result
            return result
        return {"messages": [{"id": "wamid.test.ok"}]}

    save_mock = AsyncMock(side_effect=_save)
    send_mock = AsyncMock(side_effect=_send)
    real_memory.save_message_for_doc = save_mock
    if captured is not None:
        captured["send"] = send_mock
        captured["save"] = save_mock

    with patch.object(admin.firestore, "AsyncClient", return_value=db), \
         patch.object(admin.settings, "admin_api_key", API_KEY), \
         patch.object(template_service, "get_template_fields", new=AsyncMock(side_effect=_get_fields)), \
         patch.object(whatsapp_service, "send_template_message", new=send_mock), \
         patch.object(memory_module, "memory_service", real_memory):
        response = await admin.start_campaign(
            request=request, x_admin_api_key=API_KEY
        )
    return response, send_mock, save_mock, events


# ── Contrato / validación ───────────────────────────────────────────────────


def test_request_model_rejects_limit_and_unknown_fields() -> None:
    base = {
        "targets": [{"celular": "573001234567"}],
        "template_a": "a",
        "template_b": "b",
        "language": "es_CO",
    }
    with pytest.raises(ValidationError) as exc:
        admin.CampaignRequest(**base, limit=10)
    assert exc.value.errors()[0]["type"] == "extra_forbidden"
    assert exc.value.errors()[0]["loc"] == ("limit",)

    with pytest.raises(ValidationError):
        admin.CampaignRequest(**base, campo_desconocido="x")

    with pytest.raises(ValidationError):
        admin.CampaignRequest(**{**base, "targets": []})

    with pytest.raises(ValidationError):
        admin.CampaignRequest(**{k: v for k, v in base.items() if k != "targets"})

    with pytest.raises(ValidationError):
        admin.CampaignTarget(celular="573001234567", extra="x")


def test_phone_validation_canonical_format_plus57_10_digits() -> None:
    assert admin.normalize_campaign_phone("573001234567") == "+573001234567"
    assert admin.normalize_campaign_phone("+573001234567") == "+573001234567"
    assert admin.normalize_campaign_phone("3001234567") == "+573001234567"
    for invalid in ("123", "57300123456", "5730012345678", "", "abc", "+15551234567"):
        with pytest.raises(ValueError):
            admin.normalize_campaign_phone(invalid)


# ── Preflight todo-o-nada ───────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_preflight_mixed_list_fails_422_and_sends_nothing() -> None:
    db = FakeFirestore({COLLECTION: {
        "573001234567": _pending("573001234567"),
        "573001234568": _pending("573001234568"),
    }})
    request = _request(["573001234567", "573001234568", "573009999999"])
    captured: dict = {}
    with pytest.raises(admin.HTTPException) as exc:
        await _invoke(db, request, captured=captured)
    assert exc.value.status_code == 422
    detail = exc.value.detail
    assert detail["invalid_targets"] == [
        {"index": 2, "celular": "+573009999999", "reason": "not_found"}
    ]
    # Cero llamadas de red y estado intacto
    assert captured["send"].await_count == 0
    assert captured["save"].await_count == 0
    assert db.doc("573001234567")["status"] == "PENDING"
    assert db.doc("573001234568")["status"] == "PENDING"


@pytest.mark.asyncio
async def test_preflight_dual_resolves_bare_and_rejects_non_pending(caplog) -> None:
    db = FakeFirestore({COLLECTION: {
        "573001234567": _pending("573001234567"),
        "+573001234567": _pending("+573001234567"),
        "573001234568": {"status": "IN_PROGRESS", "celular": "573001234568"},
    }})
    request = _request(["573001234567", "573001234568"])
    captured: dict = {}
    with pytest.raises(admin.HTTPException) as exc:
        await _invoke(db, request, captured=captured)
    assert exc.value.status_code == 422
    assert captured["send"].await_count == 0
    by_cel = {item["celular"]: item for item in exc.value.detail["invalid_targets"]}
    assert "+573001234567" not in by_cel  # dual ya no es inválido: prevalece bare
    assert by_cel["+573001234568"]["reason"] == "not_pending"


@pytest.mark.asyncio
async def test_campaign_dual_docid_uses_bare_and_leaves_plus_untouched(caplog) -> None:
    db = FakeFirestore({COLLECTION: {
        "573001234567": _pending("573001234567", "Bare"),
        "+573001234567": _pending("+573001234567", "Plus"),
    }})
    with caplog.at_level("CRITICAL"):
        response, send_mock, _save, _events = await _invoke(
            db, _request(["573001234567"])
        )
    assert response.success is True and response.processed == 1
    assert send_mock.await_count == 1
    assert db.doc("573001234567")["status"] == "IN_PROGRESS"
    assert db.doc("+573001234567")["status"] == "PENDING"
    assert len(db.subdocs("573001234567")) == 1
    assert db.subdocs("+573001234567") == {}
    assert "DUAL_DOCID" in caplog.text


@pytest.mark.asyncio
async def test_preflight_rejects_duplicates_after_normalization() -> None:
    db = FakeFirestore({COLLECTION: {"573001234567": _pending()}})
    request = _request(["573001234567", "3001234567"])
    captured: dict = {}
    with pytest.raises(admin.HTTPException) as exc:
        await _invoke(db, request, captured=captured)
    assert exc.value.status_code == 422
    assert captured["send"].await_count == 0
    reasons = [item["reason"] for item in exc.value.detail["invalid_targets"]]
    assert reasons == ["duplicate_target"]


@pytest.mark.asyncio
async def test_ghost_history_failure_reverts_pending_without_send() -> None:
    db = FakeFirestore({COLLECTION: {"573001234567": _pending()}})
    request = _request(["573001234567"])
    failure = RuntimeError("firestore down")

    async def _boom(*args, **kwargs):
        raise failure

    response, send_mock, _save, _events = await _invoke(
        db, request, save_side_effect=_boom
    )
    assert response.success is False
    assert response.processed == 0
    assert response.errors[0]["stage"] == "ghost_history"
    assert send_mock.await_count == 0
    assert db.subdocs("573001234567") == {}
    doc = db.doc("573001234567")
    assert doc["status"] == "PENDING"
    assert doc["metadata"]["campaign_last_attempt"]["outcome"] == "ghost_history_failed"


# ── Plantilla y parámetros Meta ─────────────────────────────────────────────


@pytest.mark.asyncio
async def test_missing_template_config_fails_422_before_claims_and_meta() -> None:
    db = FakeFirestore({COLLECTION: {"573001234567": _pending()}})
    captured: dict = {}
    with pytest.raises(admin.HTTPException) as exc:
        await _invoke(
            db,
            _request(["573001234567"]),
            fields={"tpl_a": None, "tpl_b": ("nombre",)},
            captured=captured,
        )
    assert exc.value.status_code == 422
    assert exc.value.detail["template_config_missing"] == ["tpl_a"]
    assert "template_config_missing" in exc.value.detail["message"]
    assert captured["send"].await_count == 0
    assert captured["save"].await_count == 0
    assert db.doc("573001234567")["status"] == "PENDING"


@pytest.mark.asyncio
async def test_zero_placeholder_template_sends_without_components() -> None:
    db = FakeFirestore({COLLECTION: {"573001234567": _pending()}})
    response, send_mock, _save, _events = await _invoke(
        db,
        _request(["573001234567"]),
        fields={"tpl_a": [], "tpl_b": []},
    )
    assert response.success is True
    assert response.processed == 1
    assert send_mock.await_args.kwargs["components"] == []


@pytest.mark.asyncio
async def test_alias_moto_interes_resolved_from_template_moto_interest() -> None:
    db = FakeFirestore({COLLECTION: {
        "573154625477": {
            "status": "PENDING",
            "celular": "573154625477",
            "nombre": "Gloria prueba",
            "moto_interes": "TVS Sport 100",
            "habeas_data_accepted": True,
            "habeas_data_accepted_source": HABEAS_CONSENT_SOURCE,
        },
    }})
    response, send_mock, _save, _events = await _invoke(
        db,
        _request(["573154625477"]),
        fields={
            "tpl_a": ["nombre", "moto_interest"],
            "tpl_b": ["nombre", "moto_interest"],
        },
    )
    assert response.success is True
    assert response.processed == 1
    assert send_mock.await_args.kwargs["components"] == [
        {
            "type": "body",
            "parameters": [
                {"type": "text", "text": "Gloria prueba"},
                {"type": "text", "text": "TVS Sport 100"},
            ],
        }
    ]


@pytest.mark.asyncio
async def test_empty_prospect_fields_use_generic_fallback() -> None:
    db = FakeFirestore({COLLECTION: {
        "573001234567": {
            "status": "PENDING",
            "celular": "573001234567",
            "nombre": "   ",
            "moto_interes": None,
            "habeas_data_accepted": True,
            "habeas_data_accepted_source": HABEAS_CONSENT_SOURCE,
        },
    }})
    response, send_mock, _save, _events = await _invoke(
        db,
        _request(["573001234567"]),
        fields={
            "tpl_a": ["nombre", "moto_interes"],
            "tpl_b": ["nombre", "moto_interes"],
        },
    )
    assert response.success is True
    parameters = send_mock.await_args.kwargs["components"][0]["parameters"]
    assert [p["text"] for p in parameters] == ["Cliente", "nuestro catálogo"]


@pytest.mark.asyncio
async def test_components_have_exactly_n_non_empty_params() -> None:
    db = FakeFirestore({COLLECTION: {
        "573001234567": {
            "status": "PENDING",
            "celular": "573001234567",
            "nombre": "Ana",
            "moto_interes": "ADVANCE R 125",
            "habeas_data_accepted": True,
            "habeas_data_accepted_source": HABEAS_CONSENT_SOURCE,
        },
    }})
    response, send_mock, _save, _events = await _invoke(
        db,
        _request(["573001234567"]),
        fields={
            "tpl_a": ["nombre", "moto_interest", "campo_desconocido"],
            "tpl_b": ["nombre"],
        },
    )
    assert response.success is True
    components = send_mock.await_args.kwargs["components"]
    assert len(components) == 1
    parameters = components[0]["parameters"]
    assert len(parameters) == 3
    assert all(p["type"] == "text" and p["text"].strip() for p in parameters)
    assert parameters[2]["text"] == "No disponible"


@pytest.mark.asyncio
async def test_whatsapp_service_dict_path_preserves_params_without_drop() -> None:
    from app.services.whatsapp_service import whatsapp_service

    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json = MagicMock(return_value={"messages": [{"id": "wamid.test"}]})
    mock_response.raise_for_status = MagicMock()

    with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
        mock_post.return_value = mock_response
        await whatsapp_service.send_template_message(
            to_phone="573154625477",
            template_name="contactos_impulsa",
            language_code="en",
            components=[
                {
                    "type": "body",
                    "parameters": [
                        {"type": "text", "text": "Gloria prueba"},
                        {"type": "text", "text": "   "},
                    ],
                }
            ],
        )

    payload = mock_post.call_args.kwargs["json"]
    parameters = payload["template"]["components"][0]["parameters"]
    assert len(parameters) == 2
    assert parameters[0]["text"] == "Gloria prueba"
    assert parameters[1]["text"] == "No disponible"


@pytest.mark.asyncio
async def test_template_service_distinguishes_missing_from_empty_fields() -> None:
    from app.services.template_service import TemplateService

    service = object.__new__(TemplateService)
    service._cache = {}
    service._ttl = 300
    service.db = FakeFirestore({
        "template_configs": {
            "tpl_empty": {"fields": []},
            "contactos_impulsa": {"fields": ["nombre", "moto_interes"]},
        },
    })
    assert await service.get_template_fields("missing_tpl") is None
    assert await service.get_template_fields("tpl_empty") == []
    assert await service.get_template_fields("contactos_impulsa") == ["nombre", "moto_interes"]


# ── Individual / masiva: targets gobiernan ──────────────────────────────────


@pytest.mark.asyncio
async def test_individual_sends_only_selected_plain_docid_target() -> None:
    db = FakeFirestore({COLLECTION: {
        "573001234567": _pending("573001234567", "Ana"),
        "573001111111": _pending("573001111111", "Otro"),
    }})
    response, send_mock, save_mock, events = await _invoke(
        db, _request(["573001234567"])
    )
    assert response.success is True
    assert response.requested == 1
    assert response.processed == 1
    assert response.variants == {"a": 1, "b": 0}
    assert send_mock.await_count == 1
    kwargs = send_mock.await_args.kwargs
    assert kwargs["to_phone"] == "+573001234567"
    assert kwargs["template_name"] == "tpl_a"
    assert kwargs["language_code"] == "es_CO"
    assert kwargs["phone_number_id"] == "1021779847693778"
    # El doc no elegido no se toca
    assert db.doc("573001111111")["status"] == "PENDING"
    doc = db.doc("573001234567")
    assert doc["status"] == "IN_PROGRESS"
    asset = doc["metadata"]["campaign_last_attempt"]
    assert asset["outcome"] == "sent"
    assert asset["wamid"] == "wamid.test.ok"
    assert asset["variant"] == "a"
    assert asset["template"] == "tpl_a"
    # [MEDIUM] Persistencia legacy A/B restaurada
    assert doc["ab_template_sent"] == "variante_a"
    assert "template_timestamp" in doc
    assert "updated_at" in doc
    # [HIGH] Ghost history en la subcolección del docId resuelto (sin '+')
    hist = db.subdocs("573001234567")
    assert len(hist) == 1
    entry = next(iter(hist.values()))
    assert entry["role"] == "model"
    assert "Variante A" in entry["content"]
    assert db.subdocs("+573001234567") == {}
    assert db.subdocs("573001111111") == {}
    # Ghost history antes del transporte
    assert events == ["save", "send"]
    assert save_mock.await_count == 1


@pytest.mark.asyncio
async def test_individual_resolves_plus_docid_candidate() -> None:
    db = FakeFirestore({COLLECTION: {
        "+573001234567": _pending("+573001234567", "Luis"),
    }})
    response, send_mock, _save, _events = await _invoke(
        db, _request(["573001234567"])
    )
    assert response.success is True and response.processed == 1
    assert send_mock.await_args.kwargs["to_phone"] == "+573001234567"
    assert db.doc("+573001234567")["status"] == "IN_PROGRESS"
    assert db.doc("+573001234567")["ab_template_sent"] == "variante_a"
    assert db.doc("573001234567") is None
    assert len(db.subdocs("+573001234567")) == 1
    assert db.subdocs("573001234567") == {}


@pytest.mark.asyncio
async def test_massive_sends_only_to_targets_in_order_with_ab() -> None:
    db = FakeFirestore({COLLECTION: {
        "573001234561": _pending("573001234561", "Uno"),
        "+573001234562": _pending("+573001234562", "Dos"),
        "573001234563": _pending("573001234563", "Tres"),
        "573009999999": _pending("573009999999", "NoElegido"),
    }})
    response, send_mock, _save, _events = await _invoke(
        db,
        _request(["573001234561", "573001234562", "573001234563"]),
        fields=("nombre",),
    )
    assert response.success is True
    assert response.requested == 3
    assert response.processed == 3
    assert response.variants == {"a": 2, "b": 1}
    assert send_mock.await_count == 3
    calls = send_mock.await_args_list
    assert [c.kwargs["to_phone"] for c in calls] == [
        "+573001234561",
        "+573001234562",
        "+573001234563",
    ]
    assert [c.kwargs["template_name"] for c in calls] == ["tpl_a", "tpl_b", "tpl_a"]
    assert db.doc("573009999999")["status"] == "PENDING"
    expected = {
        "573001234561": ("variante_a", "tpl_a"),
        "+573001234562": ("variante_b", "tpl_b"),
        "573001234563": ("variante_a", "tpl_a"),
    }
    for doc_id, (ab_field, tpl) in expected.items():
        doc = db.doc(doc_id)
        assert doc["ab_template_sent"] == ab_field
        assert "template_timestamp" in doc and "updated_at" in doc
        assert doc["metadata"]["campaign_last_attempt"]["template"] == tpl
        assert len(db.subdocs(doc_id)) == 1
    assert db.subdocs("573009999999") == {}


@pytest.mark.asyncio
async def test_pending_without_metadata_source_is_eligible() -> None:
    # Dataset live: PENDING sin metadata.source debe funcionar (sin filtro legacy)
    db = FakeFirestore({COLLECTION: {"573001234567": _pending()}})
    response, _send, _save, _events = await _invoke(db, _request(["573001234567"]))
    assert response.success is True and response.processed == 1


# ── Claim atómico y carrera ─────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_claim_transaction_concurrency_exactly_one_winner() -> None:
    db = FakeFirestore({COLLECTION: {"573001234567": _pending()}})
    first, second = await asyncio.gather(
        admin._claim_target(db, COLLECTION, "+573001234567"),
        admin._claim_target(db, COLLECTION, "+573001234567"),
    )
    assert sorted([first.ok, second.ok]) == [False, True]
    loser = first if not first.ok else second
    assert loser.reason == "not_pending"
    assert db.doc("573001234567")["status"] == "IN_PROGRESS"


@pytest.mark.asyncio
async def test_claim_race_loser_is_partial_failure_not_422(monkeypatch) -> None:
    db = FakeFirestore({COLLECTION: {"573001234567": _pending()}})

    async def _lost_claim(*args, **kwargs):
        return admin.ClaimOutcome(
            False, doc_id="573001234567", reason="not_pending", status="IN_PROGRESS"
        )

    monkeypatch.setattr(admin, "_claim_target", _lost_claim)
    response, send_mock, _save, _events = await _invoke(
        db, _request(["573001234567"])
    )
    assert response.success is False
    assert response.requested == 1
    assert response.processed == 0
    assert response.errors[0]["stage"] == "claim"
    assert response.errors[0]["outcome"] == "claim_lost"
    assert send_mock.await_count == 0


# ── Clasificación de errores Meta ───────────────────────────────────────────


@pytest.mark.parametrize(
    "status,body,expected",
    [
        (400, '{"error":{"code":132001,"message":"Template does not exist"}}', "rejected_definitive"),
        (400, '{"error":{"code":132000,"message":"Number of parameters mismatch"}}', "rejected_definitive"),
        (400, '{"error":{"code":131047,"message":"Re-engagement message"}}', "rejected_definitive"),
        (400, '{"error":{"code":100,"message":"Invalid parameter"}}', "rejected_definitive"),
        (408, "", "retryable"),
        (429, '{"error":{"code":130429}}', "retryable"),
        (400, '{"error":{"code":80007,"is_transient":false}}', "retryable"),
        (400, '{"error":{"message":"x","is_transient":true}}', "retryable"),
        (401, '{"error":{"code":190}}', "config_error"),
        (403, "{}", "config_error"),
        (400, '{"error":{"code":190}}', "config_error"),
        (500, "{}", "uncertain"),
        (400, '{"error":{"message":"sin code"}}', "uncertain"),
        (400, "no-json", "uncertain"),
    ],
)
def test_classify_meta_http_error_examples(status, body, expected) -> None:
    assert admin.classify_meta_http_error(status, body).outcome == expected


@pytest.mark.asyncio
async def test_definitive_meta_rejection_reverts_pending() -> None:
    db = FakeFirestore({COLLECTION: {"573001234567": _pending()}})
    failure = RuntimeError(
        'Meta API Error (400): {"error":{"code":132001,"error_subcode":33,'
        '"message":"Template does not exist"}}'
    )

    async def _send(*args, **kwargs):
        raise failure

    response, _send_mock, _save, _events = await _invoke(
        db, _request(["573001234567"]), send_side_effect=_send
    )
    assert response.success is False
    assert response.processed == 0
    err = response.errors[0]
    assert err["outcome"] == "rejected_definitive"
    assert err["http_status"] == 400
    assert err["meta_code"] == 132001
    doc = db.doc("573001234567")
    assert doc["status"] == "PENDING"
    assert doc["metadata"]["campaign_last_attempt"]["outcome"] == "rejected_definitive"


@pytest.mark.parametrize(
    "failure,expected_outcome,http_status",
    [
        (RuntimeError('Meta API Error (408): {}'), "retryable", 408),
        (RuntimeError('Meta API Error (429): {"error":{"code":130429}}'), "retryable", 429),
        (RuntimeError('Meta API Error (401): {"error":{"code":190}}'), "config_error", 401),
        (RuntimeError('Meta API Error (500): {}'), "uncertain", 500),
        (TimeoutError("timed out"), "uncertain", None),
        (ConnectionError("reset by peer"), "uncertain", None),
    ],
)
@pytest.mark.asyncio
async def test_non_definitive_meta_failure_keeps_claim_without_revert(
    failure, expected_outcome, http_status
) -> None:
    db = FakeFirestore({COLLECTION: {"573001234567": _pending()}})

    async def _send(*args, **kwargs):
        raise failure

    response, _send_mock, _save, _events = await _invoke(
        db, _request(["573001234567"]), send_side_effect=_send
    )
    assert response.success is False
    assert response.processed == 0
    err = response.errors[0]
    assert err["outcome"] == expected_outcome
    assert err["http_status"] == http_status
    doc = db.doc("573001234567")
    assert doc["status"] == "IN_PROGRESS", "no revert ciego en fallo no definitivo"
    attempt = doc["metadata"]["campaign_last_attempt"]
    assert attempt["outcome"] == expected_outcome
    assert attempt["http_status"] == http_status


@pytest.mark.asyncio
async def test_partial_transport_failure_isolates_successful_target() -> None:
    db = FakeFirestore({COLLECTION: {
        "573001234561": _pending("573001234561"),
        "573001234562": _pending("573001234562"),
    }})
    calls = {"n": 0}

    async def _send(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError(
                'Meta API Error (400): {"error":{"code":132000}}'
            )
        return {"messages": [{"id": "wamid.ok.1"}]}

    response, _send_mock, _save, _events = await _invoke(
        db, _request(["573001234561", "573001234562"]), send_side_effect=_send
    )
    assert response.success is False
    assert response.requested == 2
    assert response.processed == 1
    assert response.variants == {"a": 1, "b": 0}
    assert len(response.errors) == 1
    assert response.errors[0]["index"] == 1
    assert db.doc("573001234561")["status"] == "IN_PROGRESS"
    assert db.doc("573001234562")["status"] == "PENDING"


@pytest.mark.asyncio
async def test_auth_unauthorized_does_not_touch_firestore() -> None:
    db = FakeFirestore({COLLECTION: {"573001234567": _pending()}})
    with patch.object(admin.firestore, "AsyncClient", return_value=db), \
         patch.object(admin.settings, "admin_api_key", API_KEY):
        with pytest.raises(admin.HTTPException) as exc:
            await admin.start_campaign(
                request=_request(["573001234567"]), x_admin_api_key="WRONG"
            )
    assert exc.value.status_code == 401
    assert db.doc("573001234567")["status"] == "PENDING"


# ── Gate de elegibilidad de campaña (BOT-BUILD-FRONTERA-WEB-CONSENT-001) ────


@pytest.mark.asyncio
async def test_preflight_rejects_target_without_habeas_consent() -> None:
    original = {"status": "PENDING", "celular": "573001234567", "nombre": "Ana"}
    db = FakeFirestore({COLLECTION: {"573001234567": dict(original)}})
    captured: dict = {}
    with pytest.raises(admin.HTTPException) as exc:
        await _invoke(db, _request(["573001234567"]), captured=captured)
    assert exc.value.status_code == 422
    detail = exc.value.detail
    assert detail["invalid_targets"] == [{
        "index": 0,
        "celular": "+573001234567",
        "reason": "missing_consent",
        "doc_id": "573001234567",
    }]
    assert detail["summary"] == {"missing_consent": 1}
    # Cero claims, cero escrituras, cero llamadas a Meta.
    assert captured["send"].await_count == 0
    assert captured["save"].await_count == 0
    assert db.doc("573001234567") == original
    assert db.subdocs("573001234567") == {}


@pytest.mark.asyncio
async def test_preflight_rejects_consent_without_persisted_evidence() -> None:
    original = {
        "status": "PENDING",
        "celular": "573001234567",
        "nombre": "Ana",
        "habeas_data_accepted": True,
    }
    db = FakeFirestore({COLLECTION: {"573001234567": dict(original)}})
    captured: dict = {}
    with pytest.raises(admin.HTTPException) as exc:
        await _invoke(db, _request(["573001234567"]), captured=captured)
    assert exc.value.status_code == 422
    assert exc.value.detail["invalid_targets"][0]["reason"] == "consent_without_evidence"
    assert exc.value.detail["summary"] == {"consent_without_evidence": 1}
    assert captured["send"].await_count == 0
    assert captured["save"].await_count == 0
    assert db.doc("573001234567") == original


@pytest.mark.asyncio
async def test_preflight_rejects_sent_without_evidence() -> None:
    # habeas_data_accepted_sent=True solo acredita envío del script, NO aceptación.
    original = {
        "status": "PENDING",
        "celular": "573001234567",
        "nombre": "Ana",
        "habeas_data_accepted": True,
        "habeas_data_accepted_sent": True,
        "habeas_data_accepted_source": "",
        "habeas_data_accepted_at": None,
    }
    db = FakeFirestore({COLLECTION: {"573001234567": dict(original)}})
    captured: dict = {}
    with pytest.raises(admin.HTTPException) as exc:
        await _invoke(db, _request(["573001234567"]), captured=captured)
    assert exc.value.status_code == 422
    assert exc.value.detail["invalid_targets"][0]["reason"] == "consent_without_evidence"
    assert captured["send"].await_count == 0
    assert captured["save"].await_count == 0
    assert db.doc("573001234567") == original


@pytest.mark.asyncio
async def test_preflight_accepts_consent_with_source_marker() -> None:
    db = FakeFirestore({COLLECTION: {"573001234567": _pending("573001234567", "Ana")}})
    response, send_mock, _save, _events = await _invoke(
        db, _request(["573001234567"])
    )
    assert response.success is True
    assert response.processed == 1
    assert send_mock.await_count == 1
    assert db.doc("573001234567")["status"] == "IN_PROGRESS"


@pytest.mark.asyncio
async def test_preflight_accepts_consent_with_timestamp() -> None:
    db = FakeFirestore({COLLECTION: {
        "573001234567": {
            "status": "PENDING",
            "celular": "573001234567",
            "nombre": "Ana",
            "habeas_data_accepted": True,
            "habeas_data_accepted_at": "2026-12-29T12:00:00+00:00",
        },
    }})
    response, send_mock, _save, _events = await _invoke(
        db, _request(["573001234567"])
    )
    assert response.success is True
    assert response.processed == 1
    assert send_mock.await_count == 1


@pytest.mark.asyncio
async def test_legacy_name_city_exemption_does_not_apply_to_campaign() -> None:
    original = {
        "status": "PENDING",
        "celular": "573001234567",
        "nombre": "Ana",
        "ciudad": "Bogotá",
    }
    db = FakeFirestore({COLLECTION: {"573001234567": dict(original)}})
    captured: dict = {}
    with pytest.raises(admin.HTTPException) as exc:
        await _invoke(db, _request(["573001234567"]), captured=captured)
    assert exc.value.status_code == 422
    assert exc.value.detail["invalid_targets"][0]["reason"] == "missing_consent"
    assert captured["send"].await_count == 0
    assert captured["save"].await_count == 0
    assert db.doc("573001234567") == original


def test_consent_gate_default_is_true(monkeypatch, capsys) -> None:
    monkeypatch.delenv("CAMPAIGN_CONSENT_GATE_ENABLED", raising=False)
    monkeypatch.delenv("CAMPAIGN_AGE_GATE_ENABLED", raising=False)
    fresh = Settings()
    capsys.readouterr()
    assert fresh.campaign_consent_gate_enabled is True
    assert fresh.campaign_age_gate_enabled is False


@pytest.mark.asyncio
async def test_gate_flag_off_is_documented_rollback_only(monkeypatch, capsys) -> None:
    monkeypatch.setenv("CAMPAIGN_CONSENT_GATE_ENABLED", "false")
    fresh = Settings()
    capsys.readouterr()
    assert fresh.campaign_consent_gate_enabled is False

    db = FakeFirestore({COLLECTION: {
        "573001234567": {"status": "PENDING", "celular": "573001234567", "nombre": "Ana"},
    }})
    monkeypatch.setattr(admin.settings, "campaign_consent_gate_enabled", False)
    response, send_mock, _save, _events = await _invoke(
        db, _request(["573001234567"])
    )
    assert response.success is True
    assert response.processed == 1
    assert send_mock.await_count == 1


def test_gate_flag_parse_failsafe(monkeypatch, capsys) -> None:
    monkeypatch.delenv("CAMPAIGN_AGE_GATE_ENABLED", raising=False)
    for raw in ("", "   ", "maybe", "2", "null", "enabled-ish"):
        monkeypatch.setenv("CAMPAIGN_CONSENT_GATE_ENABLED", raw)
        fresh = Settings()
        capsys.readouterr()
        assert fresh.campaign_consent_gate_enabled is True, raw
        assert fresh.campaign_age_gate_enabled is False, raw
    monkeypatch.setenv("CAMPAIGN_CONSENT_GATE_ENABLED", "false")
    assert Settings().campaign_consent_gate_enabled is False
    monkeypatch.setenv("CAMPAIGN_CONSENT_GATE_ENABLED", "true")
    assert Settings().campaign_consent_gate_enabled is True
    monkeypatch.setenv("CAMPAIGN_AGE_GATE_ENABLED", "quizas")
    assert Settings().campaign_age_gate_enabled is False
    monkeypatch.setenv("CAMPAIGN_AGE_GATE_ENABLED", "true")
    assert Settings().campaign_age_gate_enabled is True
    capsys.readouterr()


@pytest.mark.asyncio
async def test_age_hook_inactive_by_default() -> None:
    from app.services import campaign_eligibility

    eligible_data = {
        "status": "PENDING",
        "habeas_data_accepted": True,
        "habeas_data_accepted_source": HABEAS_CONSENT_SOURCE,
    }
    result = campaign_eligibility.evaluate_campaign_eligibility(eligible_data)
    assert result.eligible is True
    assert result.reason == ""
    assert admin.settings.campaign_age_gate_enabled is False

    # Wired: si el hook se activa, exige edad entera >= 18.
    assert campaign_eligibility.evaluate_campaign_eligibility(
        eligible_data, age_required=True
    ).reason == "missing_age"
    assert campaign_eligibility.evaluate_campaign_eligibility(
        {**eligible_data, "edad": 17}, age_required=True
    ).reason == "minor"
    assert campaign_eligibility.evaluate_campaign_eligibility(
        {**eligible_data, "edad": 18}, age_required=True
    ).eligible is True

    # Endpoint con hook apagado: lead elegible sin `edad` pasa el preflight.
    db = FakeFirestore({COLLECTION: {"573001234567": _pending()}})
    response, send_mock, _save, _events = await _invoke(
        db, _request(["573001234567"])
    )
    assert response.success is True
    assert response.processed == 1
    assert send_mock.await_count == 1


@pytest.mark.asyncio
async def test_422_contract_is_additive() -> None:
    db = FakeFirestore({COLLECTION: {
        "573001234567": _pending("573001234567"),
        "573001234568": {
            "status": "PENDING",
            "celular": "573001234568",
            "nombre": "Sin",
        },
    }})
    with pytest.raises(admin.HTTPException) as exc:
        await _invoke(
            db, _request(["573001234567", "573001234568", "573009999999"])
        )
    assert exc.value.status_code == 422
    detail = exc.value.detail
    # Contrato previo conservado literalmente...
    assert detail["message"] == (
        "Targets inválidos; preflight fail-closed: no se envió ningún mensaje."
    )
    assert detail["invalid_targets"] == [
        {
            "index": 1,
            "celular": "+573001234568",
            "reason": "missing_consent",
            "doc_id": "573001234568",
        },
        {"index": 2, "celular": "+573009999999", "reason": "not_found"},
    ]
    # ...y `summary` solo se agrega con el conteo por razón.
    assert detail["summary"] == {"missing_consent": 1, "not_found": 1}
    assert set(detail.keys()) == {"message", "invalid_targets", "summary"}
