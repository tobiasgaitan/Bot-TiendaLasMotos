"""
Admin API Router
Provides administrative endpoints for managing bot behavior remotely.

DESIGN: Self-sufficient with lazy initialization.
Does NOT rely on global memory_service to avoid 503 errors during startup.
"""

import asyncio
import hmac
import json
import logging
import re
import uuid
from dataclasses import dataclass
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Header, Body
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.config import settings
from app.core.utils import PhoneNormalizer

# --- LAZY PROXY FOR TEST MOCKING ---
class LazyProxy:
    def __init__(self, import_path: str, name: str):
        self._import_path = import_path
        self._name = name
        self._instance = None

    def _get_instance(self):
        if self._instance is None:
            import importlib
            module = importlib.import_module(self._import_path)
            self._instance = getattr(module, self._name)
        return self._instance

    def __getattr__(self, name):
        return getattr(self._get_instance(), name)

    def __call__(self, *args, **kwargs):
        return self._get_instance()(*args, **kwargs)

    def __bool__(self):
        return bool(self._get_instance())

firestore = LazyProxy("google.cloud", "firestore")

logger = logging.getLogger(__name__)

# ============================================================================
# REQUEST/RESPONSE MODELS
# ============================================================================

class ResetHandoffRequest(BaseModel):
    """Request model for handoff reset endpoint."""
    phone: str
    status: bool
    
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "phone": "573192564288",
                "status": False
            }
        }
    )


class ResetHandoffResponse(BaseModel):
    """Response model for handoff reset endpoint."""
    success: bool
    message: str
    phone: str
    status: bool


_E164_CO_RE = re.compile(r"^\+57\d{10}$")


def normalize_campaign_phone(raw: str) -> str:
    """Normaliza y valida teléfono de campaña al formato E.164 colombiano.

    Formato canónico: +57 + 10 dígitos = 12 caracteres (p. ej. +573001234567).
    Cualquier otro formato es inválido (fail-closed).
    """
    normalized = PhoneNormalizer.normalize(raw)
    if not _E164_CO_RE.fullmatch(normalized):
        raise ValueError(
            f"Teléfono inválido: se espera formato +57 + 10 dígitos (recibido {raw!r})"
        )
    return normalized


class CampaignTarget(BaseModel):
    """Target individual de campaña; solo admite `celular`."""

    celular: str
    model_config = ConfigDict(extra="forbid")

    @field_validator("celular")
    @classmethod
    def _validate_celular(cls, value: str) -> str:
        return normalize_campaign_phone(value)


class CampaignRequest(BaseModel):
    """Request model for campaign start (contrato v3 BOT-CAMPAIGN-TARGETS-001).

    - `targets` es obligatorio (1..500) y gobierna ambos modos; no existe
      consulta de cola legacy ni campo `limit`.
    - Campos desconocidos se rechazan (422), jamás se ignoran en silencio.
    """
    targets: list[CampaignTarget] = Field(min_length=1, max_length=500)
    template_a: str = Field(min_length=1, max_length=120)
    template_b: str = Field(min_length=1, max_length=120)
    language: str = Field(min_length=1, max_length=16)
    phone_id: Optional[str] = Field(default=None, max_length=64)

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "example": {
                "targets": [{"celular": "573001234567"}],
                "template_a": "reactivacion_v1_a",
                "template_b": "reactivacion_v1_b",
                "language": "es_CO",
                "phone_id": "1021779847693778",
            }
        },
    )


class CampaignResponse(BaseModel):
    """Response model for campaign status."""
    success: bool
    requested: int = 0
    processed: int
    variants: dict
    errors: list = []


# ============================================================================
# ROUTER SETUP
# ============================================================================

router = APIRouter()


# ============================================================================
# HELPER FUNCTIONS
# ============================================================================

def _set_human_help_status_direct(phone_number: str, status: bool) -> None:
    """
    Set the human_help_requested flag for a prospect in Firestore.
    
    This is a self-sufficient implementation that creates its own
    Firestore client and doesn't rely on global services.
    
    Args:
        phone_number: Phone number to update (e.g., "573192564288", "+573192564288", "3192564288")
        status: True to enable human handoff mode (bot muted), False to resume bot
    
    Raises:
        Exception: If Firestore operation fails
    """
    try:
        from app.core.utils import PhoneNormalizer
        
        # Initialize Firestore client (self-sufficient)
        db = firestore.Client()
        
        # Normalize input
        normalized_phone = PhoneNormalizer.normalize(phone_number)
        
        logger.info(
            f"🔧 Admin API: Setting human_help_requested={status} | "
            f"Input: {phone_number} | Normalizado (ID): {normalized_phone}"
        )

        # [M3-DEUDA-VIVA-001 / DV-2] Paridad BOT-PONYTAIL-200 con la vía router
        # (_mark_ponytail_deprioritized, whatsapp.py): al ACTIVAR el handoff
        # (status=True) se desprioriza el ponytail con el campo/valor canónico en
        # el mismo commit Firestore (escritura atómica flag+ponytail). Al reanudar
        # (status=False) NO se toca ponytail_status: la vía router no tiene flujo
        # de reanudación (sin paridad que replicar).
        ponytail_patch = {"ponytail_status": "DEPRIORITIZED"} if status else {}
        ponytail_log = " | ponytail_status=DEPRIORITIZED (BOT-PONYTAIL-200)" if status else ""
        
        prospectos_ref = db.collection(settings.firestore_collection)
        
        # ATTEMPT 1: Direct document ID lookup
        doc_ref = prospectos_ref.document(normalized_phone)
        doc = doc_ref.get()
        
        if doc.exists:
            doc_ref.update({
                "human_help_requested": status,
                "updated_at": firestore.SERVER_TIMESTAMP,
                **ponytail_patch,
            })
            logger.info(
                f"✅ Admin API: Updated human_help_requested={status} for {normalized_phone}{ponytail_log}"
            )
            return
        
        # Fallback: Query by field
        query = prospectos_ref.where("celular", "==", normalized_phone).limit(1)
        docs = query.get()
        
        if docs:
            docs[0].reference.update({
                "human_help_requested": status,
                "updated_at": firestore.SERVER_TIMESTAMP,
                **ponytail_patch,
            })
            logger.info(
                f"✅ Admin API: Updated human_help_requested={status} for {normalized_phone} (Legacy Query){ponytail_log}"
            )
            return
        
        # No existing document found - create new one
        logger.warning(
            f"⚠️ Admin API: No existing prospect found for {phone_number}, creating new document"
        )
        
        # Use normalized phone as document ID
        new_doc_ref = prospectos_ref.document(normalized_phone)
        new_doc_ref.set({
            "celular": normalized_phone,
            "human_help_requested": status,
            "created_at": firestore.SERVER_TIMESTAMP,
            "updated_at": firestore.SERVER_TIMESTAMP,
            **ponytail_patch,
        })
        
        logger.info(
            f"✅ Admin API: Created new prospect with human_help_requested={status} for {normalized_phone}{ponytail_log}"
        )
    except Exception as e:
        logger.error(f"❌ Admin API: Error setting human_help_status: {str(e)}", exc_info=True)
        raise


# ============================================================================
# ADMIN ENDPOINTS
# ============================================================================

@router.post("/reset-handoff", response_model=ResetHandoffResponse)
async def reset_handoff(
    request: ResetHandoffRequest = Body(...),
    x_admin_api_key: Optional[str] = Header(None, alias="X-Admin-API-Key")
) -> ResetHandoffResponse:
    """
    Reset the human handoff flag for a specific user.
    
    This endpoint allows the Admin Panel to remotely control the bot's
    mute status for individual users. When status is set to False, the
    bot will resume responding to messages from that user.
    
    DESIGN: Self-sufficient with lazy Firestore initialization.
    Does NOT rely on global memory_service to avoid 503 errors.
    
    Args:
        request: Request body containing phone number and desired status
        x_admin_api_key: API key for authentication (header)
    
    Returns:
        Success response with updated status
        
    Raises:
        HTTPException: 401 if API key is missing or invalid
        HTTPException: 500 if Firestore operation fails
        
    Example:
        POST /api/admin/reset-handoff
        Headers: X-Admin-API-Key: moto_master_2026
        Body: {"phone": "573192564288", "status": false}
    """
    # ========================================================================
    # AUTHENTICATION
    # ========================================================================
    if not x_admin_api_key:
        logger.warning("🔒 Admin API call without API key")
        raise HTTPException(
            status_code=401,
            detail="Missing API key. Provide X-Admin-API-Key header."
        )
    
    if x_admin_api_key != settings.admin_api_key:
        logger.warning(f"🔒 Admin API call with invalid API key: {x_admin_api_key[:10]}...")
        raise HTTPException(
            status_code=401,
            detail="Invalid API key"
        )
    
    # ========================================================================
    # EXECUTE HANDOFF RESET (SELF-SUFFICIENT)
    # ========================================================================
    try:
        logger.info(
            f"🔧 Admin API: Resetting handoff for {request.phone} | "
            f"Setting status to {request.status}"
        )
        
        # Initialize Firestore and update flag (self-sufficient)
        # WHY to_thread: _set_human_help_status_direct performs synchronous
        # Firestore I/O (client + get + update/set). Running it directly on the
        # event loop would block all concurrent requests (Linear Blocking,
        # BOT-INFRA-ASYNC-094).
        await asyncio.to_thread(_set_human_help_status_direct, request.phone, request.status)
        
        # Prepare success response
        status_text = "muted (human mode)" if request.status else "active (bot responding)"
        message = f"Bot status for {request.phone} set to {status_text}"
        
        logger.info(f"✅ Admin API: {message}")
        
        return ResetHandoffResponse(
            success=True,
            message=message,
            phone=request.phone,
            status=request.status
        )
        
    except Exception as e:
        logger.error(
            f"❌ Admin API: Failed to reset handoff for {request.phone}: {str(e)}",
            exc_info=True
        )
        raise HTTPException(
            status_code=500,
            detail=f"Failed to update handoff status: {str(e)}"
        )



def _admin_key_matches(provided_key: str, configured_key: str) -> bool:
    """Constant-time admin key comparison; never reveal comparison details."""
    try:
        return hmac.compare_digest(provided_key, configured_key)
    except (TypeError, ValueError):
        return False


@router.post("/refresh-config")
async def refresh_config(
    x_admin_api_key: Optional[str] = Header(None, alias="X-Admin-API-Key")
):
    """Strictly reload this receiving instance's Firestore personality cache.

    Authentication uses ``X-Admin-API-Key`` and ``settings.admin_api_key``.
    Missing, empty, invalid server/caller keys are rejected. Strict Firestore
    validation or read failures return sanitized 503 and preserve the previous
    in-memory snapshot. No defaults or repo fallbacks are used.

    ``POST /api/admin/refresh-config``; no body. Scope is ``instance``; this
    does not claim cluster-wide invalidation across horizontally scaled Cloud
    Run instances.

    200 returns only ``source_digest``, ``revision``, ``instance_id``,
    ``changed``, ``reloaded_at``. No instruction/prompt content is returned.
    401 invalid/missing key; 503 Firestore/validation/ConfigLoader failure.
    """
    provided_key = x_admin_api_key if isinstance(x_admin_api_key, str) else ""
    configured_key = getattr(settings, "admin_api_key", "") or ""

    if (
        not provided_key.strip()
        or not isinstance(configured_key, str)
        or not configured_key.strip()
        or not _admin_key_matches(provided_key, configured_key)
    ):
        logger.warning("🔒 Unauthorized refresh-config attempt")
        raise HTTPException(
            status_code=401,
            detail="Missing or invalid API key. Provide X-Admin-API-Key header.",
        )

    request_id = uuid.uuid4().hex
    try:
        from app.core.config_loader import ConfigLoader

        # Retrieve existing singleton; never reinitialize or replace it.
        config_loader = ConfigLoader()
        logger.info("🔄 Admin API: Strict Firestore refresh request_id=%s", request_id)
        # Synchronous Firestore reads run in a worker thread, not event loop.
        result = await asyncio.to_thread(config_loader.refresh_strict)

        # Construct response explicitly; never return instruction previews or
        # arbitrary internal fields. refresh_strict guarantees these keys.
        response = {
            "source_digest": result["source_digest"],
            "revision": result["revision"],
            "instance_id": result["instance_id"],
            "changed": result["changed"],
            "reloaded_at": result["reloaded_at"],
        }
        logger.info(
            "✅ Admin API: ConfigLoader refreshed request_id=%s revision=%s changed=%s",
            request_id,
            response["revision"],
            response["changed"],
        )
        return response

    except Exception as e:
        # Sanitized error: raw Firestore errors may contain document data,
        # infrastructure details, instructions or secrets. Keep cache untouched;
        # refresh_strict commits only after complete read + validation success.
        logger.error(
            "❌ Admin API: Failed to refresh ConfigLoader request_id=%s error_type=%s",
            request_id,
            type(e).__name__,
        )
        raise HTTPException(
            status_code=503,
            detail={
                "message": "No se pudo recargar configuración desde Firestore.",
                "request_id": request_id,
            },
        ) from None


_META_ERROR_PREFIX_RE = re.compile(r"^Meta API Error \((\d{3})\):\s*(.*)$", re.DOTALL)
_META_RETRYABLE_CODES = frozenset({1, 2, 4, 17, 32, 368, 613, 80007, 130429, 131048, 131056})
_META_CONFIG_CODES = frozenset({10, 190, 200, 131042})
_META_DEFINITIVE_CODES = frozenset({100, 131047, 131051, 132000, 132001, 132005, 132007, 132012, 132015, 132016, 132068, 132069})


@dataclass
class MetaTransportOutcome:
    outcome: str  # sent | rejected_definitive | retryable | config_error | uncertain
    http_status: Optional[int] = None
    meta_code: Optional[int] = None
    meta_subcode: Optional[int] = None
    detail: str = ""


@dataclass
class ClaimOutcome:
    ok: bool
    doc_id: Optional[str] = None
    reason: Optional[str] = None
    status: Optional[str] = None
    data: Optional[dict] = None


def _safe_int(value: Any) -> Optional[int]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _parse_meta_error_payload(body_text: str) -> dict:
    try:
        payload = json.loads(body_text)
    except Exception:
        return {}
    if not isinstance(payload, dict):
        return {}
    error = payload.get("error")
    if isinstance(error, dict):
        return error
    return payload if "code" in payload else {}


def classify_meta_http_error(http_status: int, body_text: str) -> MetaTransportOutcome:
    """Clasifica un error HTTP de Meta por código/estructura, no solo por clase.

    - 401/403 => config_error (no revierte)
    - 408/429 => retryable (no revierte)
    - 5xx => uncertain (no revierte)
    - 4xx: parsea `error.code`/`is_transient` de Meta; solo un código
      definitivamente no reintentable revierte a PENDING; el resto queda
      uncertain (sin revert).
    """
    error = _parse_meta_error_payload(body_text)
    code = _safe_int(error.get("code"))
    subcode = _safe_int(error.get("error_subcode"))
    if http_status in (401, 403):
        return MetaTransportOutcome("config_error", http_status, code, subcode, "config/auth HTTP status")
    if http_status in (408, 429):
        return MetaTransportOutcome("retryable", http_status, code, subcode, "retryable HTTP status")
    if http_status >= 500:
        return MetaTransportOutcome("uncertain", http_status, code, subcode, "5xx; delivery state unknown")
    if error.get("is_transient") is True:
        return MetaTransportOutcome("retryable", http_status, code, subcode, "Meta is_transient=true")
    if code in _META_CONFIG_CODES:
        return MetaTransportOutcome("config_error", http_status, code, subcode, "Meta config/auth error code")
    if code in _META_RETRYABLE_CODES:
        return MetaTransportOutcome("retryable", http_status, code, subcode, "Meta retryable error code")
    if code in _META_DEFINITIVE_CODES:
        return MetaTransportOutcome("rejected_definitive", http_status, code, subcode, "Meta definitive rejection code")
    return MetaTransportOutcome("uncertain", http_status, code, subcode, "unclassified Meta error; no revert")


def classify_send_exception(exc: Exception) -> MetaTransportOutcome:
    match = _META_ERROR_PREFIX_RE.match(str(exc))
    if match:
        return classify_meta_http_error(int(match.group(1)), match.group(2))
    return MetaTransportOutcome(
        "uncertain",
        None,
        None,
        None,
        f"{type(exc).__name__}: {str(exc)[:300]}",
    )


def _docid_candidates(normalized_phone: str) -> tuple[str, str]:
    """Candidatos de docId en orden fijo: +57... (formato con +) y 57... (sin +)."""
    return normalized_phone, normalized_phone.lstrip("+")


def _template_field_candidates(field: str) -> tuple[str, ...]:
    """Alias entre variantes español/inglés del mismo campo (moto_interes ↔ moto_interest)."""
    if field.endswith("_interest"):
        return (field, f"{field[:-len('_interest')]}_interes")
    if field.endswith("_interes"):
        return (field, f"{field[:-len('_interes')]}_interest")
    return (field,)


def _fallback_for_template_field(field: str) -> str:
    if field == "nombre":
        return "Cliente"
    if field.startswith("moto_"):
        return "nuestro catálogo"
    return "No disponible"


def _resolve_template_parameter(prospect_data: dict[str, Any], field: str) -> str:
    for candidate in _template_field_candidates(field):
        value = prospect_data.get(candidate)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    fallback = _fallback_for_template_field(field)
    logger.warning(
        "Campo '%s' ausente o vacío en prospecto; usando fallback '%s'.",
        field,
        fallback,
    )
    return fallback


async def _resolve_existing_docs(db: Any, collection_name: str, normalized_phone: str) -> list:
    plus_id, plain_id = _docid_candidates(normalized_phone)
    ref_plus = db.collection(collection_name).document(plus_id)
    ref_plain = db.collection(collection_name).document(plain_id)
    snap_plus, snap_plain = await asyncio.gather(ref_plus.get(), ref_plain.get())
    found = []
    if getattr(snap_plus, "exists", False):
        found.append((plus_id, ref_plus, snap_plus))
    if getattr(snap_plain, "exists", False):
        found.append((plain_id, ref_plain, snap_plain))
    return found


async def _preflight_targets(db: Any, collection_name: str, targets: list) -> list:
    """Preflight todo-o-nada: formato/duplicados/existencia/PENDING antes de red.

    Cualquier fallo => HTTP 422 con detalle y cero llamadas a Meta. No se
    consulta metadata.source ni se usa order_by.
    """
    invalid = []
    resolved = []
    seen: dict[str, int] = {}
    for index, target in enumerate(targets):
        phone = target.celular
        if phone in seen:
            invalid.append({
                "index": index,
                "celular": phone,
                "reason": "duplicate_target",
                "duplicate_of": seen[phone],
            })
            continue
        seen[phone] = index
        found = await _resolve_existing_docs(db, collection_name, phone)
        if not found:
            invalid.append({"index": index, "celular": phone, "reason": "not_found"})
            continue
        if len(found) > 1:
            invalid.append({
                "index": index,
                "celular": phone,
                "reason": "dual_docid_candidates",
                "doc_ids": [doc_id for doc_id, _, _ in found],
            })
            continue
        doc_id, _ref, snap = found[0]
        data = snap.to_dict() or {}
        status = data.get("status")
        if status != "PENDING":
            invalid.append({
                "index": index,
                "celular": phone,
                "reason": "not_pending",
                "status": status,
                "doc_id": doc_id,
            })
            continue
        resolved.append({
            "index": index,
            "celular": phone,
            "doc_id": doc_id,
            "data": data,
        })
    if invalid:
        raise HTTPException(
            status_code=422,
            detail={
                "message": "Targets inválidos; preflight fail-closed: no se envió ningún mensaje.",
                "invalid_targets": invalid,
            },
        )
    return resolved


async def _claim_target(db: Any, collection_name: str, normalized_phone: str) -> ClaimOutcome:
    """Claim atómico PENDING -> IN_PROGRESS con transacción Firestore real.

    Resolución dual (+57... y 57...) y verificación de estado ocurren dentro
    de la misma transacción; dos requests concurrentes no pueden reclamar el
    mismo documento.
    """
    plus_id, plain_id = _docid_candidates(normalized_phone)
    ref_plus = db.collection(collection_name).document(plus_id)
    ref_plain = db.collection(collection_name).document(plain_id)
    transaction = db.transaction()

    @firestore.async_transactional
    async def _txn(txn):
        snap_plus = await ref_plus.get(transaction=txn)
        snap_plain = await ref_plain.get(transaction=txn)
        found = []
        if getattr(snap_plus, "exists", False):
            found.append((plus_id, ref_plus, snap_plus))
        if getattr(snap_plain, "exists", False):
            found.append((plain_id, ref_plain, snap_plain))
        if not found:
            return ClaimOutcome(False, reason="not_found")
        if len(found) > 1:
            return ClaimOutcome(False, reason="dual_docid_candidates")
        doc_id, ref, snap = found[0]
        data = snap.to_dict() or {}
        status = data.get("status")
        if status != "PENDING":
            return ClaimOutcome(False, doc_id=doc_id, reason="not_pending", status=status, data=data)
        txn.update(ref, {"status": "IN_PROGRESS", "fecha": firestore.SERVER_TIMESTAMP})
        return ClaimOutcome(True, doc_id=doc_id, data=data)

    return await _txn(transaction)


async def _record_campaign_attempt(
    db: Any,
    collection_name: str,
    doc_id: str,
    *,
    outcome: str,
    http_status: Optional[int] = None,
    meta_code: Optional[int] = None,
    meta_subcode: Optional[int] = None,
    wamid: Optional[str] = None,
    detail: str = "",
    revert_to_pending: bool = False,
    variant: Optional[str] = None,
    template_name: Optional[str] = None,
    mark_sent: bool = False,
) -> None:
    payload: dict[str, Any] = {
        "metadata.campaign_last_attempt": {
            "outcome": outcome,
            "http_status": http_status,
            "meta_code": meta_code,
            "meta_subcode": meta_subcode,
            "wamid": wamid,
            "variant": variant,
            "template": template_name,
            "detail": (detail or "")[:500],
            "at": firestore.SERVER_TIMESTAMP,
        }
    }
    if mark_sent:
        # [BOT-CAMPAIGN-TARGETS-001 MEDIUM] Compatibilidad con dashboard/legacy:
        # restaurar campos que escribía el handler anterior tras el 200 de Meta.
        payload["ab_template_sent"] = f"variante_{variant}"
        payload["template_timestamp"] = firestore.SERVER_TIMESTAMP
        payload["updated_at"] = firestore.SERVER_TIMESTAMP
    if revert_to_pending:
        payload["status"] = "PENDING"
    await db.collection(collection_name).document(doc_id).update(payload)


@router.post("/campaign/start", response_model=CampaignResponse)
async def start_campaign(
    request: CampaignRequest = Body(...),
    x_admin_api_key: Optional[str] = Header(None, alias="X-Admin-API-Key")
):
    """Orchestrator de campaña por targets explícitos (BOT-CAMPAIGN-TARGETS-001 v3).

    No consulta la cola legacy PENDING/BULK_IMPORT_V2.0 ni acepta `limit`.
    Preflight todo-o-nada (formato, duplicados, existencia dual y PENDING)
    antes de cualquier llamada a Meta. Claim atómico por transacción y
    clasificación de outcomes: solo rechazo definitivo de Meta revierte a
    PENDING; retryable/config/uncertain retienen el claim (sin revert ciego).
    """
    # 1. AUTHENTICATION
    if not x_admin_api_key or x_admin_api_key != settings.admin_api_key:
        raise HTTPException(status_code=401, detail="Unauthorized")

    try:
        from app.services.whatsapp_service import whatsapp_service
        from app.services.memory_service import memory_service
        from app.services.template_service import template_service

        db = firestore.AsyncClient()
        collection_name = settings.firestore_collection

        # 2. PREFLIGHT TODO-O-NADA (antes de cualquier llamada a Meta)
        resolved = await _preflight_targets(db, collection_name, request.targets)

        fields_a = await template_service.get_template_fields(request.template_a)
        fields_b = await template_service.get_template_fields(request.template_b)

        missing_templates: list[str] = []
        for template_name, template_fields in (
            (request.template_a, fields_a),
            (request.template_b, fields_b),
        ):
            if template_fields is None and template_name not in missing_templates:
                missing_templates.append(template_name)
        if missing_templates:
            logger.error(
                "❌ Config de plantilla ausente en template_configs: %s",
                ", ".join(missing_templates),
            )
            raise HTTPException(
                status_code=422,
                detail={
                    "message": (
                        "template_config_missing: falta la configuración de la plantilla "
                        "en template_configs; no se envió ningún mensaje."
                    ),
                    "template_config_missing": missing_templates,
                },
            )

        processed_count = 0
        variants_count = {"a": 0, "b": 0}
        errors: list[dict[str, Any]] = []

        for item in resolved:
            index = item["index"]
            to_phone = item["celular"]

            claim = await _claim_target(db, collection_name, to_phone)
            if not claim.ok:
                errors.append({
                    "index": index,
                    "celular": to_phone,
                    "doc_id": claim.doc_id,
                    "stage": "claim",
                    "outcome": "claim_lost",
                    "reason": claim.reason,
                })
                continue

            doc_id = claim.doc_id
            prospect_data = claim.data or item["data"]
            variant = "a" if index % 2 == 0 else "b"
            template_to_use = request.template_a if variant == "a" else request.template_b
            fields_to_use = fields_a if variant == "a" else fields_b

            parameters = [
                {"type": "text", "text": _resolve_template_parameter(prospect_data, field)}
                for field in fields_to_use or []
            ]
            components = []
            if parameters:
                components = [{"type": "body", "parameters": parameters}]

            # Ghost history before transport (persistencia primero).
            # [BOT-CAMPAIGN-TARGETS-001 HIGH] Usar la referencia EXACTA del doc
            # reclamado (p. ej. docId 57... sin '+'); save_message normalizaría
            # a +57... y escribiría la historia en otro documento.
            doc_ref = db.collection(collection_name).document(doc_id)
            try:
                await memory_service.save_message_for_doc(
                    doc_ref,
                    "model",
                    f"[SISTEMA: Campaña de Reactivación Enviada - Variante {variant.upper()}]",
                )
            except Exception as db_err:
                logger.error(f"❌ Error persisting campaign history for documento {doc_id} (to_phone: {to_phone}): {str(db_err)}")
                try:
                    await _record_campaign_attempt(
                        db, collection_name, doc_id,
                        outcome="ghost_history_failed",
                        detail=str(db_err),
                        revert_to_pending=True,
                        variant=variant,
                        template_name=template_to_use,
                    )
                except Exception as revert_err:
                    logger.critical(f"💥 CRITICAL: no se pudo revertir a PENDING {doc_id}: {revert_err}")
                errors.append({
                    "index": index,
                    "celular": to_phone,
                    "doc_id": doc_id,
                    "stage": "ghost_history",
                    "outcome": "local_failure",
                    "error": f"Firestore Error: {str(db_err)}",
                })
                continue

            try:
                send_result = await whatsapp_service.send_template_message(
                    to_phone=to_phone,
                    template_name=template_to_use,
                    components=components,
                    language_code=request.language,
                    phone_number_id=request.phone_id,
                )
            except Exception as send_exc:
                outcome = classify_send_exception(send_exc)
                revert = outcome.outcome == "rejected_definitive"
                logger.error(
                    f"❌ Error transportando campaña a {to_phone} ({doc_id}): "
                    f"outcome={outcome.outcome} http={outcome.http_status} meta_code={outcome.meta_code}"
                )
                try:
                    await _record_campaign_attempt(
                        db, collection_name, doc_id,
                        outcome=outcome.outcome,
                        http_status=outcome.http_status,
                        meta_code=outcome.meta_code,
                        meta_subcode=outcome.meta_subcode,
                        detail=outcome.detail,
                        revert_to_pending=revert,
                        variant=variant,
                        template_name=template_to_use,
                    )
                except Exception as persist_err:
                    logger.critical(f"💥 CRITICAL: no se pudo persistir outcome {doc_id}: {persist_err}")
                errors.append({
                    "index": index,
                    "celular": to_phone,
                    "doc_id": doc_id,
                    "stage": "transport",
                    "outcome": outcome.outcome,
                    "http_status": outcome.http_status,
                    "meta_code": outcome.meta_code,
                    "meta_subcode": outcome.meta_subcode,
                    "error": str(send_exc),
                })
                continue

            wamid = None
            if isinstance(send_result, dict):
                messages = send_result.get("messages") or []
                if messages and isinstance(messages[0], dict):
                    wamid = messages[0].get("id")
            try:
                await _record_campaign_attempt(
                    db, collection_name, doc_id,
                    outcome="sent",
                    wamid=wamid,
                    variant=variant,
                    template_name=template_to_use,
                    mark_sent=True,
                )
            except Exception as update_err:
                logger.critical(f"💥 CRITICAL: falló persistencia de intento enviado para {doc_id}: {update_err}")

            processed_count += 1
            variants_count[variant] += 1

        return CampaignResponse(
            success=len(errors) == 0 and processed_count == len(resolved),
            requested=len(resolved),
            processed=processed_count,
            variants=variants_count,
            errors=errors,
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"💥 Critical error in campaign orchestrator: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/health")
async def admin_health_check():
    """
    Health check endpoint for admin API.
    
    Returns:
        Status information about admin API availability
    """
    # Test Firestore connectivity
    firestore_available = False
    try:
        def _probe_firestore():
            db = firestore.Client()
            # Quick test query
            db.collection(settings.firestore_collection).limit(1).get()
        # WHY to_thread: the probe performs synchronous Firestore I/O and must
        # not block the event loop (Linear Blocking, BOT-INFRA-ASYNC-094).
        await asyncio.to_thread(_probe_firestore)
        firestore_available = True
    except Exception as e:
        logger.error(f"❌ Admin health check: Firestore unavailable: {str(e)}")
    
    return {
        "status": "healthy",
        "service": "Admin API",
        "firestore_available": firestore_available,
        "note": "Self-sufficient with lazy initialization",
        "audit_v702": "verified_campaign_orchestrator_physics"
    }
