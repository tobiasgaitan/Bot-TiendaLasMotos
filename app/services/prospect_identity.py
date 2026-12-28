"""Identidad única de prospectos para Firestore (BOT-STATE-LATCH-ATOMIC-001).

Regla canónica:
- El docId canónico de un prospecto es el teléfono bare: ``57XXXXXXXXXX``.
- Resolución dual (sin migrar datos):
  1. Si existe el doc bare ``57...`` -> prevalece (si también existe ``+57...``
     se registra ``CRITICAL DUAL_DOCID``; no se borra ni migra nada).
  2. Si no existe bare y sí ``+57...`` -> fallback al doc ``+57...`` legado.
  3. Si no existe ninguno -> ``None`` (el llamador decide crear bare o fallar).
- Creación: siempre bare y con precondición atómica ``DocumentReference.create()``.
  Ante ``AlreadyExists`` (carrera concurrente) se re-resuelve y se devuelve el
  documento ganador para actualizarlo; nunca se crea un ``+57...`` nuevo.
- Transporte Meta: ``PhoneNormalizer.normalize(phone).lstrip("+")``.

Ningún otro módulo debe normalizar por su cuenta: toda identidad de prospecto
pasa por ``docid_candidates`` / los resolvedores de este módulo.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Callable, Optional

from google.api_core.exceptions import AlreadyExists
from google.cloud import firestore

from app.core.utils import PhoneNormalizer

logger = logging.getLogger(__name__)


@dataclass
class ResolvedProspect:
    doc_id: str
    ref: Any
    snapshot: Any = None
    dual: bool = False
    created: bool = False
    created_data: Optional[dict] = None

    def data(self) -> dict:
        if self.created_data is not None:
            return dict(self.created_data)
        if self.snapshot is not None and getattr(self.snapshot, "exists", False):
            return self.snapshot.to_dict() or {}
        return {}


@dataclass
class ClaimOutcome:
    ok: bool
    doc_id: Optional[str] = None
    reason: Optional[str] = None
    status: Optional[str] = None
    data: Optional[dict] = None
    dual: bool = False


def docid_candidates(phone_number: str) -> tuple[str, str]:
    """Devuelve (bare, plus) para un teléfono, en ese orden de precedencia."""
    e164 = PhoneNormalizer.normalize(str(phone_number))
    bare = e164.lstrip("+")
    plus = e164 if e164.startswith("+") else f"+{e164}"
    return bare, plus


def bare_doc_id(phone_number: str) -> str:
    return docid_candidates(phone_number)[0]


def _select(
    bare_id: str,
    ref_bare: Any,
    snap_bare: Any,
    plus_id: str,
    ref_plus: Any,
    snap_plus: Any,
) -> Optional[ResolvedProspect]:
    bare_exists = bool(getattr(snap_bare, "exists", False))
    plus_exists = bool(getattr(snap_plus, "exists", False))
    if bare_exists:
        if plus_exists:
            logger.critical(
                "DUAL_DOCID: bare docId %s prevails over legacy plus docId %s; "
                "no migration/cleanup performed",
                bare_id,
                plus_id,
            )
            return ResolvedProspect(bare_id, ref_bare, snap_bare, dual=True)
        return ResolvedProspect(bare_id, ref_bare, snap_bare)
    if plus_exists:
        return ResolvedProspect(plus_id, ref_plus, snap_plus)
    return None


async def resolve_existing_async(
    db: Any,
    collection_name: str,
    phone_number: str,
    *,
    transaction: Any = None,
) -> Optional[ResolvedProspect]:
    bare_id, plus_id = docid_candidates(phone_number)
    col = db.collection(collection_name)
    ref_bare = col.document(bare_id)
    ref_plus = col.document(plus_id)
    if transaction is not None:
        snap_bare = await ref_bare.get(transaction=transaction)
        snap_plus = await ref_plus.get(transaction=transaction)
    else:
        snap_bare = await ref_bare.get()
        snap_plus = await ref_plus.get()
    return _select(bare_id, ref_bare, snap_bare, plus_id, ref_plus, snap_plus)


def resolve_existing_sync(
    db: Any,
    collection_name: str,
    phone_number: str,
    *,
    transaction: Any = None,
) -> Optional[ResolvedProspect]:
    bare_id, plus_id = docid_candidates(phone_number)
    col = db.collection(collection_name)
    ref_bare = col.document(bare_id)
    ref_plus = col.document(plus_id)
    if transaction is not None:
        snap_bare = ref_bare.get(transaction=transaction)
        snap_plus = ref_plus.get(transaction=transaction)
    else:
        snap_bare = ref_bare.get()
        snap_plus = ref_plus.get()
    return _select(bare_id, ref_bare, snap_bare, plus_id, ref_plus, snap_plus)


async def create_bare_or_resolve_async(
    db: Any,
    collection_name: str,
    phone_number: str,
    build_payload: Callable[[str], dict],
) -> tuple[ResolvedProspect, bool]:
    """Resuelve identidad; si no existe, crea bare con precondición ``create()``.

    Carrera concurrente: el perdedor recibe ``AlreadyExists``, re-resuelve y
    recibe el doc ganador (creado=True solo para el ganador).
    """
    resolved = await resolve_existing_async(db, collection_name, phone_number)
    if resolved is not None:
        return resolved, False
    bare_id, _ = docid_candidates(phone_number)
    ref = db.collection(collection_name).document(bare_id)
    payload = build_payload(bare_id)
    try:
        await ref.create(payload)
        return (
            ResolvedProspect(bare_id, ref, created=True, created_data=payload),
            True,
        )
    except AlreadyExists:
        resolved = await resolve_existing_async(db, collection_name, phone_number)
        if resolved is None:
            raise
        return resolved, False


def create_bare_or_resolve_sync(
    db: Any,
    collection_name: str,
    phone_number: str,
    build_payload: Callable[[str], dict],
) -> tuple[ResolvedProspect, bool]:
    resolved = resolve_existing_sync(db, collection_name, phone_number)
    if resolved is not None:
        return resolved, False
    bare_id, _ = docid_candidates(phone_number)
    ref = db.collection(collection_name).document(bare_id)
    payload = build_payload(bare_id)
    try:
        ref.create(payload)
        return (
            ResolvedProspect(bare_id, ref, created=True, created_data=payload),
            True,
        )
    except AlreadyExists:
        resolved = resolve_existing_sync(db, collection_name, phone_number)
        if resolved is None:
            raise
        return resolved, False


async def claim_pending_async(
    db: Any,
    collection_name: str,
    phone_number: str,
    *,
    extra_update: Optional[dict] = None,
) -> ClaimOutcome:
    """Transición atómica PENDING -> IN_PROGRESS.

    Lee ambos candidatos DENTRO de la transacción y aplica bare-first. Dos
    requests concurrentes no pueden reclamar el mismo documento.
    """
    transaction = db.transaction()

    @firestore.async_transactional
    async def _txn(txn):
        resolved = await resolve_existing_async(
            db, collection_name, phone_number, transaction=txn
        )
        if resolved is None:
            return ClaimOutcome(False, reason="not_found")
        data = resolved.data()
        status = data.get("status")
        if status != "PENDING":
            return ClaimOutcome(
                False,
                doc_id=resolved.doc_id,
                reason="not_pending",
                status=status,
                data=data,
                dual=resolved.dual,
            )
        patch = {"status": "IN_PROGRESS", "fecha": firestore.SERVER_TIMESTAMP}
        if extra_update:
            patch.update(extra_update)
        txn.update(resolved.ref, patch)
        return ClaimOutcome(
            True, doc_id=resolved.doc_id, data=data, dual=resolved.dual
        )

    return await _txn(transaction)
