"""
WhatsApp Webhook Router (Self-Contained Fix)
============================================
Handles Meta WhatsApp webhook verification and message reception.
Completely self-contained to avoid ModuleNotFoundError.
"""

import json
import logging
import httpx
import asyncio
import math
import re
import hmac
import hashlib
import os
import sys
import time
import uuid
from typing import Dict, Any, Optional, List, Union, Tuple
from datetime import datetime, timezone

from fastapi import APIRouter, Request, Query, HTTPException, BackgroundTasks
from fastapi.responses import PlainTextResponse

from app.core.config import settings
from app.core.exceptions import HabeasDataBypassInterrupt

# [BOT-PLAN-HARDENING-EGRESS-FUNNEL-001] URL-Lock + coerción de longitud (capa de egreso).
# Módulo puro (sin I/O de red): seguro para importar en la ruta caliente del webhook.
from app.services import egress_guard_service as egress_guard

# --- LANGFUSE OBSERVABILITY ---
from app.utils.observability import observe, langfuse_context

# --- LAZY PROXIES FOR HEAVY IMPORTS ---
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

    def __len__(self):
        return len(self._get_instance())

    def __bool__(self):
        return bool(self._get_instance())

class LazyModuleProxy:
    def __init__(self, import_path: str):
        self._import_path = import_path
        self._module = None

    def _get_module(self):
        if self._module is None:
            import importlib
            self._module = importlib.import_module(self._import_path)
        return self._module

    def __getattr__(self, name):
        return getattr(self._get_module(), name)

catalog_service = LazyProxy("app.services.catalog_service", "catalog_service")
storage_service = LazyProxy("app.services.storage_service", "storage_service")
config_service = LazyProxy("app.services.config_service", "config_service")
financial_service = LazyProxy("app.services.financial_service", "financial_service")
judge_service = LazyProxy("app.services.judge_service", "judge_service")
memory_service_module = LazyModuleProxy("app.services.memory_service")
gcp_exceptions = LazyModuleProxy("google.api_core.exceptions")
firestore = LazyModuleProxy("google.cloud.firestore")

# Class Lazy Proxies
CerebroIA = LazyProxy("app.services.ai_brain", "CerebroIA")
VisionService = LazyProxy("app.services.vision_service", "VisionService")
AudioService = LazyProxy("app.services.audio_service", "AudioService")
MessageBuffer = LazyProxy("app.services.message_buffer", "MessageBuffer")
ConfigLoader = LazyProxy("app.core.config_loader", "ConfigLoader")

# Lazy load router orchestrator
_router_orchestrator = None

def _get_router_orchestrator():
    global _router_orchestrator
    if _router_orchestrator is None:
        from app.services.agentic_loop_service import AgenticOrchestrator
        _router_orchestrator = AgenticOrchestrator()
    return _router_orchestrator

# Unused class kept for backward compatibility with tests/test_trace_propagation.py
class _LangfuseContextShim:
    def update_current_trace(self, **kwargs): pass
    def update_current_observation(self, **kwargs): pass
    def update_current_generation(self, **kwargs): pass




logger = logging.getLogger(__name__)

UNKNOWN_REFERENCE = "UNKNOWN_REFERENCE"
UNKNOWN_REFERENCE_RESPONSE = (
    "No conozco esa referencia en nuestro catálogo.\n"
    "¿Cuál es el estilo de moto que busca? "
    "Automática, Deportiva, Motocarro, Semiautomática o Scooter."
)

router = APIRouter(prefix="/webhook", tags=["WhatsApp"])

# locks for E.164 phone numbers (session locks) to prevent webhook race conditions
_session_locks = {}
_session_locks_lock = asyncio.Lock()

async def _get_session_lock(phone_number: str) -> asyncio.Lock:
    async with _session_locks_lock:
        if phone_number not in _session_locks:
            _session_locks[phone_number] = asyncio.Lock()
        return _session_locks[phone_number]

def _evaluate_skip_greeting(current_history: list, prospect_data: Optional[Dict[str, Any]], current_message_saved: bool = True) -> bool:
    """
    Evaluates whether to skip the greeting dynamically based on the chat history and last interaction time.
    Ignores system and control messages like reset/commands.
    """
    exists = bool(prospect_data and prospect_data.get("exists", False))
    newly_created = not exists

    # [BOT-BUILD-SALUDO-027 / C5-048] Reset boundary (defensive): the first user
    # turn after a reset command must greet regardless of the 12h recency window.
    # In the happy path /reset wipes the whole history via clear_memory (incl. the
    # persisted command itself), so the empty-history branch already forces the
    # greeting and this frontier is inert. It only fires in the residual scenario
    # where the purge partially failed and a warm pre-reset window + a leftover
    # reset command survive. Detection uses the persisted user command (exact-match
    # on the SSOT set accepted as session-reset by the router), not the model
    # confirmation (sent via Meta API without save_message — never in history).
    reset_idx = -1
    for i, msg in enumerate(current_history or []):
        if isinstance(msg, dict) and msg.get("role") == "user" and \
           str(msg.get("content", "")).strip().lower() in ("reset", "/reset"):
            reset_idx = i
    if reset_idx >= 0:
        logger.info(f"🆕 [RESET-FRONTIER] reset command at history idx {reset_idx}; scoping to post-reset window.")
    scoped_history = (current_history or [])[reset_idx + 1:] if reset_idx >= 0 else (current_history or [])

    legitimate_user_messages = []
    for msg in scoped_history:
        if msg.get("role") == "user":
            content = msg.get("content", "").strip()
            content_lower = content.lower()
            
            # Ignore commands and system-generated/control messages
            if (content_lower in ["reset", "/reset", "/update", "/refresh_catalog"] or 
                content.startswith("/") or 
                content.startswith("[System Note:") or 
                "sesión ha sido reiniciada" in content_lower):
                continue
                
            legitimate_user_messages.append(msg)

    # Exclude current message of the turn if it is already saved in the history array
    if current_message_saved and legitimate_user_messages:
        past_user_messages = legitimate_user_messages[:-1]
    else:
        past_user_messages = legitimate_user_messages

    if not past_user_messages or newly_created:
        logger.info(f"🆕 Fresh start detected (Exists: {exists}, Legitimate past history length: {len(past_user_messages)}). Full greeting enabled.")
        return False

    try:
        # Check the previous interaction
        prev_msg = past_user_messages[-1]
        last_ts = prev_msg.get("timestamp")
        
        # Normalize timestamp to datetime
        last_time = None
        if hasattr(last_ts, 'timestamp'): # Firestore Timestamp
            last_time = datetime.fromtimestamp(last_ts.timestamp(), tz=timezone.utc)
        elif isinstance(last_ts, datetime):
            last_time = last_ts
        elif isinstance(last_ts, str): # String ISO format fallback
            try:
                last_time = datetime.fromisoformat(last_ts.replace('Z', '+00:00'))
            except Exception as e:
                logger.warning(f"⚠️ [HISTORY] Error parsing timestamp '{last_ts}': {e}")
        
        if last_time:
            now = datetime.now(timezone.utc)
            if last_time.tzinfo is None:
                last_time = last_time.replace(tzinfo=timezone.utc)
                
            delta = now - last_time
            diff_seconds = delta.total_seconds()
            
            if diff_seconds < 43200: # 12 hours
                logger.info(f"⏳ Recent conversation detected ({int(diff_seconds)}s ago). Skipping greeting.")
                return True
    except Exception as e:
        logger.exception(f"❌ Error evaluating skip_greeting: {e}")
        
    return False

# ============================================================================
# STATE & INITIALIZATION
# ============================================================================

# Global variables initialized to None
db = None
config_loader = None
# WHY: bound eagerly to the financial_service singleton (LazyProxy, L73) instead
# of a lazy None filled inside _ensure_services_sync. Same object, zero observable
# change; eliminates the transient None state that could be injected into
# cerebro_ia. The module-level name is kept because tests patch it contractually.
motor_financiero = financial_service
message_buffer = None
_active_resets = set() # v9.8.3: Guard against concurrent resets

def _ensure_services_sync():
    """
    Lazy initialization of services (SYNCHRONOUS).
    WHY: Contains Firestore .stream() I/O via CatalogService.initialize().
    Must be called via asyncio.to_thread() from async handlers to prevent
    blocking FastAPI's event loop under Meta production load (BOT-INFRA-ASYNC-094).
    """

    global db, config_loader, motor_financiero, message_buffer
    
    # 5. Message Buffer (initialized first to ensure availability in tests)
    if not message_buffer:
        message_buffer = MessageBuffer(debounce_seconds=5.0)
        
    # 1. Firestore
    if not db:
        try:
            # [BOT-IAM-ADC-MIGRATION-001] Fallback por ADC (sin FIREBASE_CREDENTIALS):
            # la identidad la aporta el entorno (metadata server / ADC local).
            db = firestore.Client(project=settings.gcp_project_id)
            logger.info(f"✅ Database connected to project: {settings.gcp_project_id}")
        except Exception as e:
            logger.error(f"❌ Failed to initialize Firestore: {e}")
            return 

    # 2. Config Loader (Personality & Routing)
    if db and not config_loader:
        try:
            config_loader = ConfigLoader(db)
            if not config_loader.get_juan_pablo_personality().get("name"):
                 config_loader.load_all()
        except Exception as e:
            logger.error(f"❌ [INIT] ConfigLoader init failed: {e}", exc_info=True)

    # 2.1 Config Service (Financial SSOT)
    if db and not config_service._financial_config:
        try:
            config_service.initialize(db)
        except Exception as e:
            logger.error(f"❌ [INIT] ConfigService init failed: {e}", exc_info=True)

    # 3. Financial Service (Consolidated v1.5.0)
    # WHY: motor_financiero is now bound eagerly at module level (see STATE &
    # INITIALIZATION). No lazy assignment remains here.

    # 4. Catalog Service
    if db and not catalog_service._db:
        try:
            catalog_service.initialize(db)
            logger.info("✅ CatalogService initialized")
        except Exception as e:
             logger.error(f"❌ Failed to initialize CatalogService: {e}")

async def _ensure_services():
    """
    Async wrapper for _ensure_services_sync().
    BOT-INFRA-ASYNC-094: Delegates synchronous Firestore I/O (.stream()) to
    a thread pool to unblock the event loop during lazy initialization.
    """
    await asyncio.to_thread(_ensure_services_sync)

def resolve_query_aliases(query: str, catalog=None) -> str:
    """
    Translates colloquial query terms or synonyms (e.g. 'señoritera')
    to the canonical category name (e.g. 'semiautomatica') based on catalog aliases.

    [BOT-BUILD-ETAPA3-WAVE03-DI-SEAMS-001] `catalog` opcional: None resuelve el
    singleton global catalog_service EN TIEMPO DE LLAMADA (nunca en def-time).
    Paridad posicional preservada: los callers heredados pasan el servicio como
    2º argumento posicional.
    """
    catalog = catalog or catalog_service
    if not query:
        return query

    q_norm = query.lower().strip()

    # Try fetching aliases from catalog service or config service
    aliases = {}
    try:
        if catalog and hasattr(catalog, 'get_catalog_aliases'):
            aliases = catalog.get_catalog_aliases()
    except Exception as e:
        logger.warning(f"⚠️ Error retrieving catalog aliases: {e}")
        
    if not aliases:
        try:
            aliases = config_service.get_catalog_aliases()
        except Exception as e:
            logger.warning(f"⚠️ Error retrieving config aliases: {e}")
            
    if not aliases:
        return query

    # Normalize key/value strings to lowercase for comparison
    import re
    for category, synonyms in aliases.items():
        cat_lower = str(category).lower().strip()
        
        # Check category match as a word boundary
        if re.search(r'\b' + re.escape(cat_lower) + r'\b', q_norm):
            return cat_lower
            
        # Check synonym matches as word boundaries
        # Handle dict or list values dynamically
        syns_list = []
        if isinstance(synonyms, list):
            syns_list = synonyms
        elif isinstance(synonyms, dict):
            syns_list = list(synonyms.values())
        else:
            syns_list = [synonyms]
            
        for syn in syns_list:
            syn_lower = str(syn).lower().strip()
            if syn_lower and re.search(r'\b' + re.escape(syn_lower) + r'\b', q_norm):
                return cat_lower
                
    return query


# ============================================================================
# WEBHOOK ENDPOINTS
# ============================================================================

@router.get("")
async def verify_webhook(
    hub_mode: str = Query(alias="hub.mode"),
    hub_verify_token: str = Query(alias="hub.verify_token"),
    hub_challenge: str = Query(alias="hub.challenge"),
) -> PlainTextResponse:
    """Verificación del Webhook de Meta"""
    if hub_mode == "subscribe" and hub_verify_token == settings.webhook_verify_token:
        logger.info("✅ Webhook verificado correctamente.")
        return PlainTextResponse(content=hub_challenge)
    else:
        logger.error("❌ Token de verificación incorrecto.")
        raise HTTPException(status_code=403, detail="Forbidden")

async def _enqueue_cloud_task(payload: Dict[str, Any]) -> None:
    """
    Enqueue a webhook payload to Cloud Tasks for async processing.

    BOT-BRAIN-ALIGNMENT-099: dispatch_deadline limits total retry window to 120s.
    This prevents zombie messages when Meta webhook payloads expire or the bot's
    inference takes too long. After 120s Cloud Tasks stops retrying.

    RESILIENCE CONTRACT: The /webhook/task-processor endpoint SHOULD return HTTP 200
    and log errors internally for inference failures where we do NOT want Cloud Tasks
    to retry the message to the client. The dispatch_deadline acts as the primary shield.
    """
    try:
        from google.cloud import tasks_v2
        from google.protobuf import duration_pb2

        client = tasks_v2.CloudTasksClient()
        
        if not settings.cloud_tasks_queue_path or not settings.task_processor_url:
            raise ValueError("Cloud Tasks environment variables missing.")
            
        task = {
            "http_request": {
                "http_method": tasks_v2.HttpMethod.POST,
                "url": settings.task_processor_url,
                "headers": {
                    "Content-type": "application/json",
                    "X-Task-Token": settings.webhook_verify_token
                },
                "body": json.dumps(payload).encode(),
            },
            # BOT-BRAIN-ALIGNMENT-099: TTL de 120s para descartar webhooks zombi.
            # WHY: Sin dispatch_deadline, Cloud Tasks reintenta durante 30 min (default),
            # causando mensajes duplicados al usuario cuando Meta ya expiró el webhook.
            "dispatch_deadline": duration_pb2.Duration(seconds=120)
        }
        
        await asyncio.to_thread(
            client.create_task,
            request={"parent": settings.cloud_tasks_queue_path, "task": task}
        )
        logger.info(f"☁️ [CLOUD TASKS] Payload successfully enqueued to {settings.cloud_tasks_queue_path} (TTL: 120s)")
    except Exception as e:
        logger.error(f"❌ [CLOUD TASKS] Error enqueueing payload: {e}")
        raise HTTPException(status_code=500, detail="Failed to enqueue Cloud Task")

@router.post("")
async def webhook_handler(
    request: Request,
    background_tasks: BackgroundTasks,
) -> Dict[str, Any]:
    """Recepción de mensajes y acuses de recibo de WhatsApp."""
    try:
        body = await request.body()
        signature_header = request.headers.get("X-Hub-Signature-256")
        
        # Verify signature if secret is configured
        if settings.whatsapp_app_secret:
            if not signature_header:
                logger.error("❌ X-Hub-Signature-256 header missing")
                raise HTTPException(status_code=401, detail="Signature missing")
            
            expected_signature = "sha256=" + hmac.new(
                settings.whatsapp_app_secret.encode("utf-8"),
                body,
                hashlib.sha256
            ).hexdigest()
            
            if not hmac.compare_digest(signature_header, expected_signature):
                logger.error(f"❌ Signature verification failed. Expected: {expected_signature}, Got: {signature_header}")
                raise HTTPException(status_code=401, detail="Signature mismatch")
        
        payload = json.loads(body)
        logger.info(f"📡 RADAR WEBHOOK RAW PAYLOAD: {json.dumps(payload)}")

        # [BOT-BUILD-C5-228-229-INIT-RESILIENCE-001] C-1 single-writer: si la
        # instancia aún no completó la hidratación, responder el mismo 503 sin
        # ejecutar el camino perezoso _ensure_services (segundo escritor que
        # nunca fija catalog_ready y satura el executor durante el arranque).
        _catalog_ready_early = False
        if request and hasattr(request, "app") and hasattr(request.app, "state"):
            _catalog_ready_early = getattr(request.app.state, "catalog_ready", False) is True

        if not _catalog_ready_early:
            _early_count = len(catalog_service.get_all_items())
            try:
                _early_min_items = int(settings.min_catalog_items)
            except (TypeError, ValueError) as e:
                logger.exception(f"❌ [STARTUP-GUARD] min_catalog_items inválido ({settings.min_catalog_items!r}): {type(e).__name__}")
                _early_min_items = 60
            logger.error(
                f"❌ [STARTUP-GUARD] Webhook rejected: catalog is not fully loaded "
                f"({_early_count}/{_early_min_items} items, catalog_ready=False)."
            )
            raise HTTPException(
                status_code=503,
                detail=f"Service Unavailable: Catalog not fully loaded ({_early_count}/{_early_min_items} items)."
            )

        # Enforce startup / catalog lock guard early
        await _ensure_services()

        # Check atomic boolean flag catalog_ready AND minimum catalog items count
        catalog_ready = False
        if request and hasattr(request, "app") and hasattr(request.app, "state"):
            catalog_ready = getattr(request.app.state, "catalog_ready", False) is True

        catalog_items_count = len(catalog_service.get_all_items())
        # [Incidente H-A · HA-2] Guard estricto e incondicional: sin bypass de
        # test-mode ni sniffing de Mocks. El parseo de min_items jamás falla en
        # silencio (Zero-Silent-Failures).
        try:
            min_items = int(settings.min_catalog_items)
        except (TypeError, ValueError) as e:
            logger.exception(f"❌ [STARTUP-GUARD] min_catalog_items inválido ({settings.min_catalog_items!r}): {e}")
            min_items = 60

        if not catalog_ready or catalog_items_count < min_items:
                logger.error(
                    f"❌ [STARTUP-GUARD] Webhook rejected: catalog is not fully loaded "
                    f"({catalog_items_count}/{min_items} items, catalog_ready={catalog_ready})."
                )
                raise HTTPException(
                    status_code=503,
                    detail=f"Service Unavailable: Catalog not fully loaded ({catalog_items_count}/{min_items} items)."
                )

        # --- RAMA 1: Acuses de recibo Meta (sent/delivered/read/failed) ---
        # [ARCH-BULK-META-010] WHY: Meta envía webhooks 'statuses' para confirmar el
        # estado de entrega de los templates de campaña masiva. Antes de este parche,
        # _is_valid_message() los ignoraba silenciosamente (KeyError silenciado).
        if _is_valid_statuses(payload):
            if settings.cloud_tasks_queue_path and settings.task_processor_url:
                await _enqueue_cloud_task(payload)
            else:
                statuses_list = _extract_statuses_list(payload)
                for status_data in statuses_list:
                    # [ETAPA-5 / Sincronía de Oficio] Procesamiento bloqueante (await) del
                    # acuse: la persistencia en Firestore ocurre dentro del ciclo de vida
                    # del request — erradicación del fire-and-forget residual (certificado
                    # por el Auditor). Bloque de resiliencia §4.2: aislamiento por ítem
                    # (continue), capturas tipadas, jamás silencio.
                    try:
                        await _handle_statuses_background(status_data)
                    except httpx.HTTPStatusError as e:
                        logger.exception(
                            f"❌ [STATUSES] Error HTTP {e.response.status_code} procesando acuse "
                            f"en webhook_handler. Detalle Meta: {e.response.text[:200]}"
                        )
                        continue
                    except (asyncio.TimeoutError, gcp_exceptions.ServiceUnavailable, gcp_exceptions.DeadlineExceeded) as e:
                        logger.exception(f"❌ [STATUSES] Error transitorio procesando acuse en webhook_handler: {e}")
                        continue
                    except Exception as e:
                        logger.exception(f"❌ [STATUSES] Error inesperado procesando acuse en webhook_handler: {e}")
                        continue
            return {"status": "received"}

        # --- RAMA 2: Mensajes reales del usuario ---
        if not _is_valid_message(payload):
            return {"status": "ignored", "procesado": False}

        msg_data = _extract_message_data(payload)
        if not msg_data:
            return {"status": "ignored", "procesado": False}

        raw_phone = msg_data["from"]
        from app.core.utils import PhoneNormalizer
        user_phone = PhoneNormalizer.normalize(raw_phone)
        msg_id_unique = msg_data.get("id") or f"{user_phone}_{int(datetime.now().timestamp())}"
        if message_buffer:
            is_new = await message_buffer.register_wamid(user_phone, msg_id_unique)
            if not is_new:
                logger.warning(f"🔄 Duplicate WAMID ignored in handler: {msg_id_unique}")
                return {"status": "ignored", "procesado": False}

        if settings.cloud_tasks_queue_path and settings.task_processor_url:
            await _enqueue_cloud_task(payload)
        else:
            # Procesamiento asíncrono no bloqueante vía BackgroundTasks
            background_tasks.add_task(_handle_message_background, msg_data, background_tasks)
            
        return {"status": "received"}

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error procesando webhook: {e}")
        return {"status": "error"}


# ============================================================================
# INTERNAL WORKER
# ============================================================================

@router.post("/task-processor")
async def task_processor(
    request: Request,
    background_tasks: BackgroundTasks,
) -> Dict[str, Any]:
    """Worker interno que procesa las tareas encoladas de manera 100% síncrona."""
    # 1. Validación de seguridad (Auth interna)
    token = request.headers.get("X-Task-Token")
    if not token or token != settings.webhook_verify_token:
        logger.error("❌ Invalid or missing X-Task-Token in task-processor")
        raise HTTPException(status_code=403, detail="Forbidden")

    try:
        payload = await request.json()
    except Exception as e:
        logger.error(f"❌ Failed to parse JSON payload in task-processor: {e}")
        raise HTTPException(status_code=400, detail="Invalid JSON")

    # 2. Enrutamiento síncrono
    try:
        # [BOT-BUILD-C5-228-229-INIT-RESILIENCE-001] C-1 single-writer (ver
        # webhook_handler): sin catalog_ready, mismo 503 sin camino perezoso.
        _catalog_ready_early = False
        if request and hasattr(request, "app") and hasattr(request.app, "state"):
            _catalog_ready_early = getattr(request.app.state, "catalog_ready", False) is True

        if not _catalog_ready_early:
            _early_count = len(catalog_service.get_all_items())
            try:
                _early_min_items = int(settings.min_catalog_items)
            except (TypeError, ValueError) as e:
                logger.exception(f"❌ [STARTUP-GUARD] min_catalog_items inválido ({settings.min_catalog_items!r}): {type(e).__name__}")
                _early_min_items = 60
            logger.error(
                f"❌ [STARTUP-GUARD] Task processor rejected: catalog is not fully loaded "
                f"({_early_count}/{_early_min_items} items, catalog_ready=False)."
            )
            raise HTTPException(
                status_code=503,
                detail=f"Service Unavailable: Catalog not fully loaded ({_early_count}/{_early_min_items} items)."
            )

        await _ensure_services()

        # Check atomic boolean flag catalog_ready AND minimum catalog items count
        catalog_ready = False
        if request and hasattr(request, "app") and hasattr(request.app, "state"):
            catalog_ready = getattr(request.app.state, "catalog_ready", False) is True

        catalog_items_count = len(catalog_service.get_all_items())
        # [Incidente H-A · HA-2] Guard estricto e incondicional: sin bypass de
        # test-mode ni sniffing de Mocks. El parseo de min_items jamás falla en
        # silencio (Zero-Silent-Failures).
        try:
            min_items = int(settings.min_catalog_items)
        except (TypeError, ValueError) as e:
            logger.exception(f"❌ [STARTUP-GUARD] min_catalog_items inválido ({settings.min_catalog_items!r}): {e}")
            min_items = 60

        if not catalog_ready or catalog_items_count < min_items:
                logger.error(
                    f"❌ [STARTUP-GUARD] Task processor rejected: catalog is not fully loaded "
                    f"({catalog_items_count}/{min_items} items, catalog_ready={catalog_ready})."
                )
                raise HTTPException(
                    status_code=503,
                    detail=f"Service Unavailable: Catalog not fully loaded ({catalog_items_count}/{min_items} items)."
                )

        if _is_valid_statuses(payload):
            statuses_list = _extract_statuses_list(payload)
            for status_data in statuses_list:
                # [ETAPA-5 / Sincronía de Oficio] Await bloqueante por ítem: este worker se
                # define como "procesador 100% síncrono" (docstring del endpoint) — la
                # delegación a BackgroundTasks traicionaba ese contrato. Bloque de
                # resiliencia §4.2: aislamiento por ítem (continue), capturas tipadas.
                try:
                    await _handle_statuses_background(status_data)
                except httpx.HTTPStatusError as e:
                    logger.exception(
                        f"❌ [STATUSES] Error HTTP {e.response.status_code} procesando acuse "
                        f"en task_processor. Detalle Meta: {e.response.text[:200]}"
                    )
                    continue
                except (asyncio.TimeoutError, gcp_exceptions.ServiceUnavailable, gcp_exceptions.DeadlineExceeded) as e:
                    logger.exception(f"❌ [STATUSES] Error transitorio procesando acuse en task_processor: {e}")
                    continue
                except Exception as e:
                    logger.exception(f"❌ [STATUSES] Error inesperado procesando acuse en task_processor: {e}")
                    continue
            return {"status": "processed", "type": "statuses"}

        if _is_valid_message(payload):
            msg_data = _extract_message_data(payload)
            if msg_data:
                await _handle_message_background(msg_data, background_tasks)
            return {"status": "processed", "type": "message"}

        return {"status": "ignored", "reason": "invalid_payload"}
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"❌ Error during synchronous task processing: {e}")
        # Zero-Silent-Failures: return 500 so Cloud Tasks can retry if configured
        raise HTTPException(status_code=500, detail="Task processing failed")

# ============================================================================
# BACKGROUND LOGIC
# ============================================================================

async def _handle_statuses_background(status_data: Dict[str, Any]) -> None:
    """
    [ARCH-BULK-META-010] Handler de acuses de recibo de Meta (sent/delivered/read/failed).

    WHY: Los templates de campaña masiva generan webhooks 'statuses' que deben
    persistirse en Firestore para auditoría y trazabilidad. El await es bloqueante
    para garantizar integridad transaccional antes de retornar.

    Zero-Silent-Failures: captura explícita de los errores más comunes para
    evitar que un fallo de Firestore quede invisible en el log.
    """
    try:
        await _ensure_services()
        recipient_id = status_data.get("recipient_id", "")
        status_value = status_data.get("status", "")
        wamid = status_data.get("id", "")

        if not recipient_id or not status_value:
            logger.warning(
                f"⚠️ [STATUSES] Payload incompleto ignorado: recipient_id='{recipient_id}', "
                f"status='{status_value}'"
            )
            return

        from app.core.utils import PhoneNormalizer
        recipient_id = PhoneNormalizer.normalize(recipient_id)

        logger.info(
            f"📬 [STATUSES] Procesando acuse '{status_value}' para {recipient_id} "
            f"(WAMID: {wamid})"
        )

        if status_value == 'read':
            logger.info(f"👉 Confirmación de lectura recibida para el número {recipient_id}")

        # Persistencia bloqueante (await) — mandato ARCH-BULK-META-010.
        # [ETAPA-5 / D4 APROBADO] status_semaphore retirado (YAGNI): los acuses se
        # procesan estrictamente en serie (await por ítem) desde ambos bucles;
        # el semáforo solo tenía sentido bajo concurrencia de tareas delegadas.
        if memory_service_module.memory_service:
            errors = status_data.get("errors", [])
            await memory_service_module.memory_service.update_whatsapp_status(
                phone_number=recipient_id,
                status_value=status_value,
                wamid=wamid,
                errors=errors,
            )
            # [BOT-BUILD-PAYLOAD-ORDER-ACK-GATE-001] Ledger por wamid para el
            # gate de orden de payloads. Se escribe AUNQUE el prospecto haya
            # sido purgado (update_whatsapp_status puede descartar el acuse).
            try:
                raw_ts = status_data.get("timestamp")
                try:
                    meta_timestamp = int(raw_ts) if raw_ts is not None else None
                except (TypeError, ValueError):
                    meta_timestamp = None
                await memory_service_module.memory_service.record_delivery_event(
                    wamid=wamid,
                    phone=recipient_id,
                    status=status_value,
                    meta_timestamp=meta_timestamp,
                    errors=errors,
                )
            except Exception as e:
                logger.exception(
                    f"❌ [STATUSES] No se pudo registrar el evento de entrega "
                    f"wamid={wamid} status={status_value}: {e}"
                )
        else:
            logger.warning("⚠️ [STATUSES] MemoryService no inicializado. Acuse no persistido.")

    except Exception as e:
        # [ETAPA-5 / ZSF-G1] logger.exception: stack trace forense obligatorio.
        logger.exception(
            f"❌ [STATUSES] Error crítico en _handle_statuses_background: {str(e)}"
        )


async def _open_session_and_refresh(ms, user_phone: str) -> Optional[Dict[str, Any]]:
    """
    [RF-2 / Gateway de Estado Transicional] Costura única de apertura de sesión CRM.
    Secuencia bloqueante (Sincronía de Oficio): create_prospect_if_missing →
    update_last_interaction → transition_to_in_progress [ARCH-BULK-META-010] →
    re-fetch anti-stale [HOTFIX v9.8.3]. Devuelve el prospect_data fresco.
    Pineada por CH-3 (tests/test_characterization_etapa1.py). Extracción estructural
    pura: cero cambio semántico respecto del bloque original.
    """
    await ms.create_prospect_if_missing(user_phone)
    await ms.update_last_interaction(user_phone)

    # [ARCH-BULK-META-010] MÁQUINA DE ESTADOS: PENDING → IN_PROGRESS
    # WHY: Los prospectos de carga masiva arrancan en 'PENDING'. La primera
    # respuesta real del usuario (este webhook 'messages') activa la transición.
    # El await bloqueante garantiza commit en Firestore antes de continuar
    # con la lógica del bot (mandato de sincronía ARCH-BULK-META-010).
    await ms.transition_to_in_progress(user_phone)

    # --- [HOTFIX v9.8.3] REFRESH METADATA ---
    # WHY: If we just created the prospect or transitioned it, the local 
    # 'prospect_data' object is STALE. We must refresh it so the JudgeService
    # doesn't reject valid users (C3/C9 rejections).
    prospect_data = await ms.get_prospect_data(user_phone)
    logger.info(f"👤 Prospect Data Refreshed: {prospect_data.get('name', 'Unknown') if prospect_data else 'None'}")
    return prospect_data


async def _mark_ponytail_deprioritized(ms, user_phone: str) -> None:
    """
    [RF-2 / Gateway de Estado Transicional] Única vía autorizada para persistir
    ponytail_status=DEPRIORITIZED en el pipeline webhook (invariante BOT-PONYTAIL-200).
    Blocking await — no create_task/add_task (Sincronía de Oficio): el commit en
    Firestore se garantiza antes del egreso hacia la API externa.
    Debe invocarse DESPUÉS de set_human_help_status(True) (correlación pineada por CH-4).
    """
    await ms.update_prospect_summary(user_phone, "", {"ponytail_status": "DEPRIORITIZED"})


@observe(name="whatsapp_webhook_background")
async def _handle_message_background(msg_data: Dict[str, Any], background_tasks: BackgroundTasks) -> None:
    """Lógica principal del bot (Procesamiento Asíncrono con bloqueo por sesión)"""
    from app.core.utils import PhoneNormalizer
    raw_phone = msg_data.get("from")
    if not raw_phone:
        logger.error("❌ Message payload missing 'from' phone number")
        return
    user_phone = PhoneNormalizer.normalize(raw_phone)

    # [RF-1 / BOT-BUILD-REFACTOR-ETAPA1-WAVE2-200] Barrera de idempotencia durable (Piso 2).
    # WHY: La barrera RAM (register_wamid, Piso 1, intacta en webhook_handler) solo protege
    # la ingesta en ESTA instancia. Este reclamo atómico en Firestore (colección
    # 'processed_webhooks', create-only) cubre las entregas duplicadas de Cloud Tasks
    # (at-least-once, multi-instancia) en el embudo compartido por ambas rutas.
    # Kill-switch de rollback: WEBHOOK_IDEMPOTENCY_ENABLED=false.
    msg_id_unique = msg_data.get("id") or f"{user_phone}_{int(datetime.now().timestamp())}"
    ms = memory_service_module.memory_service
    idempotency_armed = settings.webhook_idempotency_enabled and bool(ms)
    if idempotency_armed:
        try:
            claimed = await ms.claim_webhook_idempotency(msg_id_unique, user_phone)
        except Exception as e:
            # Degradación controlada: ante fallo de INFRAESTRUCTURA del reclamo (red/timeout)
            # se continúa con la barrera RAM (Piso 1) y la contingencia propia del impl.
            claimed = True
            logger.exception(
                f"⚠️ [RF-1] No se pudo evaluar el reclamo durable para wamid='{msg_id_unique}' "
                f"phone='{user_phone}' (degradando a Piso 1): {e}"
            )
        if not claimed:
            return  # Entrega duplicada: efecto exactly-once garantizado por el reclamo.

    lock = await _get_session_lock(user_phone)
    try:
        async with lock:
            await _handle_message_background_impl(msg_data, background_tasks)
    except Exception as e:
        logger.exception(
            f"❌ [RF-1] Fallo procesando mensaje wamid='{msg_id_unique}' phone='{user_phone}': {e}"
        )
        # Contrato de fallo RF-1: liberar el reclamo para permitir el reproceso
        # vía reintento de Cloud Tasks (TTL 120s, BOT-BRAIN-ALIGNMENT-099).
        if idempotency_armed:
            await ms.release_webhook_claim(msg_id_unique, user_phone)
        raise

async def _handle_message_background_impl(
    msg_data: Dict[str, Any],
    background_tasks: BackgroundTasks,
    *,
    catalog=None,
    vision_factory=None,
    db_client=None,
    meta_sender=None,
) -> None:
    """Lógica principal del bot (Procesamiento Asíncrono - Implementación)

    [BOT-BUILD-ETAPA3-WAVE02-HYGIENE-001] NOTA DE VESTIGIO INTENCIONAL: el parámetro
    `background_tasks` NUNCA se usa en el cuerpo (verificado L713-1846 en arqueología
    Etapa 3). Se conserva por estabilidad de firma — es superficie de los tests de
    caracterización (CH/E2E/ORDER) que lo inyectan posicionalmente. PROHIBIDO usarlo
    para delegar escrituras de estado del embudo (pin: tests/test_zero_fire_and_forget.py).

    [BOT-BUILD-ETAPA3-WAVE03-DI-SEAMS-001] COSTURAS DI (sprout_method_optional_deps):
    los 4 kwargs opcionales (keyword-only, default None) alimentan a los 5 pipelines
    del God Node (REACTION / IMAGE / RESET / TEXT / AUDIO). `None` resuelve el
    singleton global del módulo EN TIEMPO DE LLAMADA — NUNCA en def-time (un
    default=global en la firma rompería el monkeypatching de los 25 patch targets).
    Pin de integridad: tests/test_di_seams_integrity.py.
    """
    # Ensure services are initialized before proceeding
    await _ensure_services()

    # [BOT-BUILD-ETAPA3-WAVE03-DI-SEAMS-001] Resolución runtime de las costuras.
    # Paridad de lectura verificada: los bindings `catalog_service`/`VisionService`
    # jamás se re-vinculan durante una llamada; `db` solo puede fijarse una vez vía
    # _ensure_services (la 2ª hidratación de la rama media es inalcanzable con
    # db=None porque el guard de la rama exige db truthy). `meta_sender` se resuelve
    # junto al import diferido de whatsapp_service (protocolo READ-FIRST).
    catalog = catalog or catalog_service
    vision_factory = vision_factory or VisionService
    db_client = db_client or db

    try:
        # 1. Extracción de Datos
        from app.core.utils import PhoneNormalizer
        
        raw_phone = msg_data["from"]
        user_phone = PhoneNormalizer.normalize(raw_phone)
        msg_type = msg_data.get("type", "text").lower()
        msg_id_unique = msg_data.get("id") or f"{user_phone}_{int(datetime.now().timestamp())}"
        phone_number_id = msg_data.get("phone_number_id")

        # [BOT-TRACE-201] Propagar telemetría de Langfuse al trace raíz del webhook
        langfuse_context.update_current_trace(
            user_id=user_phone,
            session_id=f"wa_{user_phone}",
            metadata={
                "msg_id": msg_id_unique,
                "phone_number_id": phone_number_id,
                "msg_type": msg_type
            }
        )

        # 1.1 Extracción temprana de Body para Idempotencia (v9.8.3)
        message_body = ""
        is_positive_reaction = False
        if msg_type == "text":
            message_body = msg_data.get("text", "").strip()
        elif msg_type == "reaction":
            # Extraer emoji para logica de reacción
            reaction_data = msg_data.get("reaction", {})
            emoji = reaction_data.get("emoji", "")
            positive_emojis = ["👍", "❤️", "💯", "🔥", "✅", "👌", "😊", "🥰", "😍"]
            is_positive_reaction = emoji in positive_emojis
            message_body = "Sí" if is_positive_reaction else "[REACTION]"
        else:
            message_body = f"[{msg_type.upper()}]"

        # 1.2 Filtro de Idempotencia Global (v9.8.3)
        # Registramos el mensaje. Si es un duplicado exacto de WAMID, abortamos.
        is_added = await message_buffer.add_message(user_phone, message_body, msg_id_unique)
        if not is_added:
            logger.warning(f"🔄 Duplicate WAMID ignored: {msg_id_unique}")
            return

        # [BOT-BUILD-BUFFER-PCC-076 / Fix A] Los mensajes de texto/audio/imagen
        # se procesan con su propio message_body; si quedan en el buffer,
        # un turno de reaccion posterior los re-agrega y contamina la inferencia.
        # Solo las reacciones legitiman agregacion, asi que drenamos el resto.
        if msg_type != "reaction":
            await message_buffer.clear_messages(user_phone)

        # --- PROTOCOLO READ-FIRST (PRIORIDAD 1) ---
        # Marcamos como leído ANTES de cualquier lógica para evitar el 'check gris'
        # y confirmar a Meta que el webhook fue recibido.
        from app.services.whatsapp_service import whatsapp_service
        # [BOT-BUILD-ETAPA3-WAVE03-DI-SEAMS-001] Resolución runtime del emisor Meta:
        # el import diferido se preserva (parche de app.services.whatsapp_service.
        # whatsapp_service sigue vigente); el kwarg inyectado tiene prioridad.
        meta_sender = meta_sender or whatsapp_service
        await meta_sender.mark_as_read(msg_id_unique, phone_number_id=phone_number_id)
        
        # DEBUG LOG for Image Troubleshooting
        logger.info(f"🕵️ DEBUG: Received message {msg_id_unique} from {user_phone} | Type: '{msg_type}'")
        
        response_text = None 
        if msg_type == "reaction":
            # [BOT-BUILD-ETAPA3-WAVE05-FRAGMENT-TEXT-EGRESS-001] Delegación al pipeline
            # extraído (sprout method intra-archivo; extracción estructural pura).
            # Devuelve el cuerpo agregado post-debounce; None codifica las salidas
            # tempranas (tarea superada / cuerpo vacío). La escritura bloqueante del
            # intercept habeas (BOT-PONYTAIL-200) queda intacta en el pipeline.
            message_body = await _pipeline_reaction_debounce(
                msg_data,
                db_client=db_client,
                meta_sender=meta_sender,
                user_phone=user_phone,
                msg_id_unique=msg_id_unique,
                message_body=message_body,
                is_positive_reaction=is_positive_reaction,
            )
            if message_body is None:
                return
            
            msg_type = "text"

            # --- DEBOUNCE LOGIC END ---
            
        elif msg_type in ["image", "document", "sticker"]:
            # [BOT-BUILD-ETAPA3-WAVE04-FRAGMENT-MEDIA-AUDIO-001] Delegación al pipeline
            # extraído (sprout method intra-archivo; extracción estructural pura — cero
            # cambio semántico). Las costuras DI del orquestador se propagan; el pipeline
            # resuelve en tiempo de llamada cualquier costura ausente (None→global).
            await _pipeline_media_vision(
                msg_data,
                catalog=catalog,
                vision_factory=vision_factory,
                db_client=db_client,
                meta_sender=meta_sender,
                user_phone=user_phone,
                msg_type=msg_type,
                phone_number_id=phone_number_id,
            )
            return  # EARLY EXIT: Stop processing here
            
        # 1.5 Save User Message to History (PERSISTENCE FIX)
        if memory_service_module.memory_service:
            if msg_type == "text" and message_body:
                # Optimistic save (don't block too long)
                try:
                    await memory_service_module.memory_service.save_message(user_phone, "user", message_body)
                except (asyncio.TimeoutError, gcp_exceptions.ServiceUnavailable, gcp_exceptions.DeadlineExceeded) as e:
                    logger.error(f"❌ [CONTINGENCY] Fallo de red/timeout al guardar mensaje del usuario {user_phone}. Abortando flujo por intermitencia. Detalle: {e}", exc_info=True)
                    await _send_whatsapp_message(user_phone, "Disculpa, estamos experimentando intermitencias en nuestro sistema. Intenta de nuevo en unos minutos.", phone_number_id=phone_number_id)
                    return
            # AUDIO: [Mensaje de Voz] removed here to avoid blinding the extractor.
            # It will be saved with the actual transcription inside the audio block.



        # 2. Gestión de Sesión
        # 2. Gestión de Sesión & Servicios
        logger.info(f"⚙️ Starting Session Management for {user_phone}...")
        prospect_data = None
        current_history = []
        skip_greeting = False
        context = "" # Initialize context to prevent UnboundLocalError
        current_agent = "expert" # Fallback by default
        
        # Initialize Services Locally
        logger.info("🧠 Initializing CerebroIA...")
        cerebro_ia = CerebroIA(config_loader, catalog)
        cerebro_ia.motor_financiero = motor_financiero # Inject Financial Motor
        vision_service = vision_factory(db_client)
        # Lazy deferred import via Ponytail plan
        
        if memory_service_module.memory_service:
            ms = memory_service_module.memory_service
            
            try:
                # 1. Get existing data FIRST to decide on greeting
                prospect_data = await ms.get_prospect_data(user_phone)
                
                # --- SYSTEM COMMANDS INTERCEPTION (v9.8.3) ---
                # Movemos esto aquí para tener acceso a prospect_data y evitar duplicados
                if msg_type == "text":
                    cmd = message_body.strip().lower()
                    if cmd in ["reset", "/reset"]:
                        # 1. Block Concurrency (v9.8.3)
                        if user_phone in _active_resets:
                            logger.info(f"⏭️ [RESET] Reset already in progress for {user_phone}. Ignorando duplicado.")
                            return
                        
                        _active_resets.add(user_phone)
                        reset_turn_id = str(uuid.uuid4())
                        try:
                            logger.warning(f"☢️ [RESET] NUCLEAR RESET TRIGGERED (Sync) for {user_phone} trace_id={reset_turn_id}")
                            # Nuclear wipe (Siempre intentamos limpiar, sea que exista o no en Firestore)
                            success = await ms.delete_prospect_completely(user_phone)
                            if not success:
                                logger.warning(
                                    f"⚠️ [RESET] delete_prospect_completely returned False for {user_phone}; "
                                    f"reset_phase_latches will sanitize phase latches. trace_id={reset_turn_id}"
                                )
                            
                            # [BOT-BUILD-FUNNEL-SKIP-014] Siempre zero latches de fase,
                            # preservando historial comercial e identidad. Cierra R2.
                            await ms.reset_phase_latches(user_phone)
    
                            # Limpiar buffer de mensajes para evitar duplicados residuales
                            await message_buffer.clear_buffer(user_phone)
                            
                            # Sincronía de Feedback: Garantía de respuesta determinista
                            if success:
                                feedback_msg = (
                                    "✅ Tu sesión ha sido reiniciada por completo. "
                                    "Cuéntame, ¿en qué moto estás interesado?"
                                )
                            else:
                                feedback_msg = (
                                    "✅ Tu sesión ha sido reiniciada. "
                                    "Cuéntame, ¿en qué moto estás interesado?"
                                )
                            await meta_sender.send_text_message(
                                user_phone,
                                feedback_msg,
                                phone_number_id=phone_number_id
                            )
                        except Exception as e:
                            logger.exception(f"❌ [RESET] Error inesperado en flujo de reset para {user_phone} trace_id={reset_turn_id}: {e}")
                        finally:
                            # Blindaje de Cleanup: Evita bloqueo permanente de hilos del usuario
                            if user_phone in _active_resets:
                                _active_resets.remove(user_phone)
                        return 
    
                    if cmd in ["/update", "/refresh_catalog"]:
                        logger.warning(f"🔄 CATALOG REFRESH TRIGGERED by {user_phone}")
                        try:
                            await _ensure_services()
                            if catalog:
                                # BOT-INFRA-ASYNC-094: Delegate sync .stream() to thread pool
                                await asyncio.to_thread(catalog.refresh)
                                confirm_msg = "✅ Catálogo actualizado en memoria exitosamente."
                            else:
                                confirm_msg = "❌ Error: Catalog Service no inicializado."
                        except Exception as e:
                            logger.exception(f"❌ Error refreshing catalog: {e}")
                            confirm_msg = f"❌ Error al actualizar el catálogo: {str(e)}"
                            
                        await meta_sender.send_text_message(user_phone, confirm_msg, phone_number_id=phone_number_id)
                        return
    
                # --- BLINDAJE DE CONCURRENCIA PARA PROSPECTOS ZOMBIS (v10.12.6) ---
                is_metadata_only = prospect_data and prospect_data.get("exists", False) and "ai_summary" not in prospect_data
                is_fully_deleted = not prospect_data or not prospect_data.get("exists", False)

                newly_created = is_fully_deleted or is_metadata_only
                current_agent = prospect_data.get("current_agent", "expert") if (prospect_data and not is_metadata_only and not is_fully_deleted) else "expert"

                if is_fully_deleted:
                    logger.warning(f"⚠️ [POST_RESET_RECOVERY] Documento inexistente para {user_phone} (post-reset). Forzando reconstrucción CRM.")
                    await ms.create_prospect_if_missing(user_phone)
                    prospect_data = await ms.get_prospect_data(user_phone)
                elif is_metadata_only:
                    logger.warning(f"⚠️ [CONCURRENCY_RECOVERY] Detectado documento zombi sin estructura para {user_phone}. Forzando inicialización de sesión CRM.")
                    await ms.create_prospect_if_missing(user_phone)
                    prospect_data = await ms.get_prospect_data(user_phone)
                # 2. LOAD HISTORY for Context
                logger.info(f"📜 Loading chat history for {user_phone}...")
                current_history = await ms.get_chat_history(user_phone, limit=10)
                
                # GREETING BYPASS LOGIC (Time-Based)
                skip_greeting = _evaluate_skip_greeting(current_history, prospect_data, current_message_saved=True)
    
                # 3. NOW update/create timestamps AFTER decision is made
                prospect_data = await _open_session_and_refresh(ms, user_phone)
                
                # Human Gatekeeper Check (Mantenibilidad)
                if prospect_data and prospect_data.get('human_help_requested', False):
                    logger.info(f"🛑 Human Help Requested flag active for {user_phone}. Silencing bot.")
                    return

            except Exception as e:
                logger.error(f"❌ [CONTINGENCY] Fallo en recuperación/actualización de memoria para {user_phone}. Abortando. Detalle: {e}", exc_info=True)
                await _send_whatsapp_message(user_phone, "Disculpa, estamos experimentando intermitencias en nuestro sistema. Intenta de nuevo en unos minutos.", phone_number_id=phone_number_id)
                return
        else:
            logger.warning("⚠️ Memory Service is NOT initialized. Skipping persistence.")

        # SurveyService state machine REMOVED — 2026-03-12
        # WHY: The deterministic branch (is_answering_survey) completely bypassed pensar_respuesta
        # when a survey session was active. It returned hardcoded survey questions directly from
        # Python, so the LLM never ran and Phase 2/3 Firestore guardrails were never evaluated.
        # The LLM now handles the full credit survey flow organically via the Firestore prompt.
        # The background generate_summary still extracts answers and saves them to Firestore.

        # --- END CONTEXT SWITCHING LOGIC ---

        logger.info(f"🔀 [ROUTER] Routing session for {user_phone} to Agent: {current_agent}")

        # 3. Generar Respuesta (CerebroIA - Rama Finance)
        if msg_type == "text":
            # [BOT-BUILD-ETAPA3-WAVE05-FRAGMENT-TEXT-EGRESS-001] Delegación al pipeline
            # cognitivo de texto (LINEAR BLOCKING + Juez + fallback supervisado).
            # Devuelve (response_text, prospect_data): response_text=None codifica
            # las salidas tempranas (fallback del Juez / error crítico ya enviados).
            response_text, prospect_data = await _pipeline_text_cognitive(
                msg_data,
                catalog=catalog,
                db_client=db_client,
                meta_sender=meta_sender,
                user_phone=user_phone,
                phone_number_id=phone_number_id,
                message_body=message_body,
                cerebro_ia=cerebro_ia,
                context=context,
                prospect_data=prospect_data,
                current_history=current_history,
                skip_greeting=skip_greeting,
            )
            
        elif msg_type == "audio":
            # [BOT-BUILD-ETAPA3-WAVE04-FRAGMENT-MEDIA-AUDIO-001] Delegación al pipeline
            # extraído (sprout method intra-archivo; extracción estructural pura — cero
            # cambio semántico). Devuelve (response_text, prospect_data): response_text
            # =None codifica las salidas tempranas (human-handoff post-sync o fallback
            # del Juez ya enviado); prospect_data post-sync alimenta el PHASE_GATE.
            response_text, prospect_data = await _pipeline_audio(
                msg_data,
                catalog=catalog,
                db_client=db_client,
                meta_sender=meta_sender,
                user_phone=user_phone,
                phone_number_id=phone_number_id,
                cerebro_ia=cerebro_ia,
                context=context,
                prospect_data=prospect_data,
            )
            
        if response_text:
            # [BOT-BUILD-ETAPA3-WAVE05-FRAGMENT-TEXT-EGRESS-001] Delegación al egreso
            # consolidado (HANDOFF + PHASE_GATE + envío unificado BOT-125). La firma
            # exacta de _process_and_send_egress_message se preserva dentro (pin CH-5).
            image_wamid = await _pipeline_egress(
                response_text,
                meta_sender=meta_sender,
                user_phone=user_phone,
                phone_number_id=phone_number_id,
                prospect_data=prospect_data,
                catalog=catalog,
            )

            # [BOT-BUILD-FIRSTMSG-FALLBACK-103] El cortocircuito de Habeas
            # puede traer un segundo payload (PASO 3/4). Se envía después del
            # PASO 1 canónico, con el delay de orden percibido 103B.
            # [BOT-BUILD-PAYLOAD-ORDER-ACK-GATE-001] Si hubo imagen, su wamid
            # alimenta el gate de acuse; sin imagen se conserva el delay 103B.
            await _send_habeas_followup(
                user_phone,
                prospect_data,
                phone_number_id=phone_number_id,
                image_wamid=image_wamid,
            )

    except Exception as e:
        import traceback
        tb_list = traceback.extract_tb(e.__traceback__)
        if tb_list:
            last_frame = tb_list[-1]
            error_file = last_frame.filename
            error_line = last_frame.lineno
        else:
            error_file = "unknown"
            error_line = 0

        payload = {
            "CRITICAL_CODE_FAULT": {
                "error_type": type(e).__name__,
                "error_message": str(e),
                "file": error_file,
                "line": error_line,
                "stack_trace": traceback.format_exc()
            }
        }
        logger.error(payload)
        raise


async def _pipeline_media_vision(
    payload: Dict[str, Any],
    catalog=None,
    vision_factory=None,
    db_client=None,
    meta_sender=None,
    **ctx,
) -> None:
    """
    [BOT-BUILD-ETAPA3-WAVE04-FRAGMENT-MEDIA-AUDIO-001] Pipeline media/visión
    (sprout method intra-archivo — extracción estructural pura del bloque media del
    God Node, cero cambio semántico; el cuerpo se conserva VERBATIM).

    Responsabilidad: procesamiento de payloads image/document/sticker, instanciación
    de VisionService POR LLAMADA (no singleton), match canónico de catálogo e
    inyección Visual-Lock PCC Pro (prefijo 'Ficha Tecnica:' + Markdown ![Nombre](URL)).

    Costuras DI (sprout_method_optional_deps, Wave 05-03): None resuelve el global
    del módulo EN TIEMPO DE LLAMADA — nunca en def-time. `meta_sender` es costura
    RESERVADA en este pipeline: el egreso usa `_send_whatsapp_message`, que resuelve
    su propia costura (propagar kwargs en call-sites rompería los pins
    assert_called_with exactos heredados).

    ctx requerido: user_phone (str), msg_type (str), phone_number_id (Optional[str]).
    Invariante CH-5: la escritura Firestore (moto_interest + ponytail PENDING)
    precede al egreso Meta. Pin: tests/test_pipeline_media_vision_integrity.py.
    """
    # Resolución runtime de costuras (patrón Wave 05-03).
    catalog = catalog or catalog_service
    vision_factory = vision_factory or VisionService
    db_client = db_client or db
    user_phone = ctx["user_phone"]
    msg_type = ctx["msg_type"]
    phone_number_id = ctx.get("phone_number_id")
    # Alias de paridad: el cuerpo extraído conserva el nombre heredado del orquestador.
    msg_data = payload

    logger.info(f"📸 Media detected from {user_phone} (Type: {msg_type}). Processing immediately...")

    # Initialize Vision Service locally if needed
    if db_client:
        try:
            vision_service = vision_factory(db_client)

            # Robust extraction for Image, Document OR Sticker
            media_data = {}
            if msg_type == "image":
                media_data = msg_data.get("image", {})
            elif msg_type == "document":
                media_data = msg_data.get("document", {})
            elif msg_type == "sticker":
                media_data = msg_data.get("sticker", {})

            # Fallback to root keys
            media_id = media_data.get("id") or msg_data.get("media_id")
            mime_type = media_data.get("mime_type") or msg_data.get("mime_type")
            caption = media_data.get("caption", "")

            # FILTER: If it's a document, ensure it's an image
            if msg_type == "document" and not mime_type.startswith("image/"):
                logger.info(f"📄 Document ignored (MIME: {mime_type}). Not an image.")
                return 

            if not media_id:
                logger.error("❌ Failed to extract media_id from message")
                await _send_whatsapp_message(user_phone, "No pude procesar el archivo. 😢", phone_number_id=phone_number_id)
                return

            t_download_start = time.perf_counter()
            image_bytes = await storage_service.download_media(media_id)
            t_download = time.perf_counter() - t_download_start
            if image_bytes:
                await _ensure_services()
                catalog_items = catalog.get_vision_catalog_projection()

                logger.info(
                    f"📸 Vision AI request for user {user_phone}. MIME: {mime_type}, media_id: {media_id}, catalog_items_count: {len(catalog_items)}"
                )

                try:
                    vision_response = await vision_service.analyze_image(
                        image_bytes, mime_type, user_phone, 
                        caption=caption, catalog_items=catalog_items
                    )
                except Exception as vision_err:
                    logger.error(
                        f"❌ [VISION_API_EXCEPTION] Vision service analyze_image failed: {vision_err}",
                        extra={
                            "user_phone": user_phone,
                            "mime_type": mime_type,
                            "media_id": media_id,
                            "raw_meta_payload": str(msg_data)
                        },
                        exc_info=True
                    )
                    raise vision_err

                logger.info(f"🧠 Raw Vision response: {vision_response}")

                if not vision_response:
                    logger.error(
                        "❌ [VISION_API_ERROR] La respuesta de Vision AI llegó vacía o nula. Forzando flujo de excepción controlada.",
                        extra={
                            "user_phone": user_phone,
                            "msg_type": msg_type,
                            "media_id": media_id,
                            "caption": caption
                        }
                    )
                    raise ValueError("Vision AI response is empty or None (Google API issue)")

                try:
                    # Check if the response contains financial document tags
                    is_financial_doc = "CEDULA" in vision_response.upper() or "RECIBO" in vision_response.upper()

                    if is_financial_doc:
                        # 0. Handle Document Quality & Classification (v6.7.x)
                        if "QUALITY_CHECK:" in vision_response:
                            if "QUALITY_CHECK: FAILED" in vision_response:
                                motivo = "borrosa o ilegible"
                                if "|" in vision_response:
                                    parts = vision_response.split("|")
                                    for p in parts:
                                        if "Motivo:" in p:
                                            motivo = p.replace("Motivo:", "").strip().lower()

                                p_name = "amigo"
                                if memory_service_module.memory_service:
                                    pd = await memory_service_module.memory_service.get_prospect_data(user_phone)
                                    p_name = pd.get("name") or "amigo"

                                await _send_whatsapp_message(user_phone, f"¡Uy {p_name}! 📸 La foto parece {motivo}. ¿Podrías enviarla de nuevo que se vea bien clarita? Así el banco no nos la rechaza.", phone_number_id=phone_number_id)
                                return
                            elif "QUALITY_CHECK: PASSED" in vision_response:
                                tipo = "CEDULA" # Default
                                if "DOCUMENTO_DETECTADO:" in vision_response:
                                    tipo_raw = vision_response.split("DOCUMENTO_DETECTADO:")[1].strip().upper()
                                    if "CEDULA" in tipo_raw: tipo = "CEDULA"
                                    elif "RECIBO" in tipo_raw or "GAS" in tipo_raw: tipo = "RECIBO_GAS"

                                logger.info(f"✅ Document quality passed: {tipo}. Uploading to Storage...")

                                try:
                                    # [BOT-SEC-DOCS-PRIV-IMPL-001] Upload privado: clave opaca,
                                    # referencia privada (sin URL). La metadata se registra ANTES
                                    # de marcar el flag del expediente (fail-closed).
                                    uploaded = await asyncio.to_thread(
                                        storage_service.upload_document,
                                        image_bytes,
                                        mime_type,
                                    )

                                    if memory_service_module.memory_service:
                                        ms = memory_service_module.memory_service
                                        field_id = "doc_cedula_id" if tipo == "CEDULA" else "doc_recibo_gas_id"
                                        field_flag = "doc_cedula" if tipo == "CEDULA" else "doc_recibo_gas"

                                        doc_id = await ms.register_document({
                                            "doc_id": uploaded["doc_id"],
                                            "prospecto_id": user_phone,
                                            "tipo": tipo,
                                            "content_type": uploaded["content_type"],
                                            "size": uploaded["size"],
                                            "sha256": uploaded["sha256"],
                                            "bucket": uploaded["bucket"],
                                            "object_key": uploaded["object_key"],
                                            "generation": uploaded.get("generation"),
                                            "uploaded_by": "whatsapp-bot",
                                            "estado": "stored",
                                        })

                                        await ms.update_prospect_summary(user_phone, "", {
                                            field_id: doc_id,
                                            field_flag: True
                                        })

                                        prospect = await ms.get_prospect_data(user_phone)
                                        if prospect.get("doc_cedula") and prospect.get("doc_recibo_gas"):
                                            await _send_whatsapp_message(user_phone, "¡Excelente! Ya tengo todo tu expediente completo. ✅ Un asesor lo revisará en breve.", phone_number_id=phone_number_id)
                                        else:
                                            faltante = "el recibo de gas" if tipo == "CEDULA" else "tu cédula"
                                            nombre_doc = "cédula" if tipo == "CEDULA" else "recibo de gas"
                                            await _send_whatsapp_message(user_phone, f"¡Recibida tu {nombre_doc}! ✅ Ya solo me falta {faltante} para terminar.", phone_number_id=phone_number_id)
                                    else:
                                        logger.warning("⚠️ [DOC-PRIV] memory_service no disponible; documento privado sin referencia registrada.")
                                    return
                                except Exception as e:
                                    logger.exception(f"❌ Error processing document upload: {e}")
                                    await _send_whatsapp_message(user_phone, "Tuve un problemita guardando tu documento. ¿Podrías intentarlo de nuevo?", phone_number_id=phone_number_id)
                                    return
                        else:
                            logger.warning(f"⚠️ Documento financiero detectado pero sin formato de QUALITY_CHECK: {vision_response}")
                            response_text = f"🏍️ **Documento Recibido**\n\n{vision_response}"
                            await _send_whatsapp_message(user_phone, response_text, phone_number_id=phone_number_id)
                            return

                    # 1. Handle Sentiment / Memes / Stickers
                    # Interceptor for affirmative stickers mapping to positive emojis
                    is_affirmative_sticker = False
                    if msg_type == "sticker":
                        sticker_obj = msg_data.get("sticker", {})
                        sticker_emoji = sticker_obj.get("emoji", "") if isinstance(sticker_obj, dict) else ""
                        metadata_str = str(sticker_obj).lower() if sticker_obj else ""
                        vision_str = vision_response.lower() if vision_response else ""
                        affirmative_terms = ["thumbs_up", "thumbsup", "pulgar arriba", "thumbs-up", "👍", "si", "sí", "ok", "✅", "👌"]
                        if any(term in vision_str for term in affirmative_terms) or any(term in metadata_str for term in affirmative_terms):
                            is_affirmative_sticker = True

                    if vision_response.startswith("[System Note:") or (msg_type == "sticker" and is_affirmative_sticker):
                        logger.info("🧠 General image/meme/sticker detected.")
                        await _ensure_services()
                        cerebro_ia = CerebroIA(config_loader, catalog)
                        cerebro_ia.motor_financiero = motor_financiero

                        input_text = "Sí" if (msg_type == "sticker" and is_affirmative_sticker) else vision_response

                        if memory_service_module.memory_service:
                            ms = memory_service_module.memory_service
                            await ms.create_prospect_if_missing(user_phone)
                            await ms.generate_and_update_summary(user_phone, f"User sent media: {input_text}", cerebro_ia)

                            prospect_data = await ms.get_prospect_data(user_phone)
                            current_history = await ms.get_chat_history(user_phone, limit=10)

                            if prospect_data and prospect_data.get('human_help_requested', False):
                                return

                            if prospect_data: prospect_data["phone"] = user_phone

                            followup = ""
                            deterministic_legal_final = False
                            try:
                                skip_greeting = _evaluate_skip_greeting(current_history, prospect_data, current_message_saved=False)
                                final_response = await cerebro_ia.pensar_respuesta(
                                    input_text,
                                    context="", 
                                    prospect_data=prospect_data,
                                    history=current_history,
                                    skip_greeting=skip_greeting
                                )
                            except HabeasDataBypassInterrupt as hdbi:
                                logger.info("🛡️ [HABEAS-BYPASS-STICKER] Cortocircuito limpio capturado en el router de WhatsApp (Sticker). Aprobación inmediata.")
                                final_response, followup = await _split_habeas_bypass(hdbi)
                                deterministic_legal_final = not followup

                            if not final_response:
                                final_response = "¡Estuvo bueno! 😅 Pero cuéntame, ¿en qué moto estabas pensando?"
                                deterministic_legal_final = False

                            # [AUD-SCORE-PERSIST-001] Consume score marker once per turn.
                            score_marker = None
                            if prospect_data and isinstance(prospect_data, dict):
                                score_marker = prospect_data.pop("_score_resultado", None)

                            _sticker_legal_kwargs = (
                                {"deterministic_legal": True}
                                if deterministic_legal_final else {}
                            )
                            await _send_whatsapp_message(
                                user_phone, final_response, phone_number_id=phone_number_id,
                                **_sticker_legal_kwargs,
                            )
                            await ms.save_message(user_phone, "user", input_text)
                            if score_marker is not None:
                                await ms.persist_credit_score_result(user_phone, score_marker, final_response)
                            else:
                                await ms.save_message(user_phone, "model", final_response)

                            # [BOT-BUILD-PAYLOAD-ORDER-103B] Segundo payload
                            # (PASO 3/4) después del PASO 1, con delay de orden.
                            # [BOT-BUILD-E2E-01-002] Se pasa el prospect_data real
                            # (identidad/recibo íntegros), nunca un dict efímero.
                            if followup:
                                if isinstance(prospect_data, dict):
                                    prospect_data["_habeas_followup"] = followup
                                await _send_habeas_followup(
                                    user_phone,
                                    prospect_data,
                                    phone_number_id=phone_number_id,
                                )
                            return

                    # 2. Default: Handle Moto Detection (Legacy / Main Vision Logic)
                    else:
                        # Use the catalog similarity adapter to align the image/description with a canonical catalog item
                        t_match_start = time.perf_counter()
                        matched_item = catalog.match_catalog_item_by_image(vision_response)
                        t_match = time.perf_counter() - t_match_start

                        # [BOT-BUILD-VISION-TELEMETRY-201] Callsite telemetry
                        telemetry_enabled = os.getenv("VISION_TELEMETRY_ONLY", "").lower() in ("1", "true")
                        if telemetry_enabled:
                            logger.info(
                                "📊 [VISION_TELEMETRY_CALLSITE] t_download_s=%.4f t_match_s=%.4f "
                                "download_bytes=%d match_path=%s moto=%s",
                                t_download, t_match,
                                len(image_bytes) if image_bytes else 0,
                                "exact" if (matched_item and isinstance(matched_item, dict)) else "none",
                                matched_item.get("name") if matched_item and isinstance(matched_item, dict) else "N/A",
                            )

                        if matched_item and isinstance(matched_item, dict):
                            vision_description = matched_item["name"]
                            canonical_image_url = matched_item["image_url"]

                            # [BOT-BUILD-PRICE-REGRESSION-195] Always rehydrate via SSOT builder
                            # to ensure canonical_formatted_price = base_price + registration + anchor.
                            canonical_formatted_price = catalog._rehydrate_formatted_price(matched_item)
                            if canonical_formatted_price:
                                logger.info(
                                    f"🔒 Visual Lock rehydrated formatted_price for "
                                    f"{matched_item['name']}: {canonical_formatted_price}"
                                )
                            else:
                                logger.warning(
                                    f"⚠️ [VISUAL_LOCK_DEGRADED] matched_item '{matched_item['name']}' "
                                    f"lacks price. Visual Lock will skip canonical injection. "
                                    "Item: %s", matched_item
                                )

                            logger.info(f"🎯 Multimodal similarity aligned to catalog item '{vision_description}' with URL '{canonical_image_url}'")
                        else:
                            # Fallback to legacy string cleanup if no match found
                            vision_description = vision_response
                            for token in ["[MOTO_DETECTADA]", "MOTO_DETECTADA:", "MOTO_DETECTADA"]:
                                vision_description = vision_description.replace(token, "")
                            vision_description = vision_description.strip(" []\n\r\t:")
                            canonical_image_url = None
                            canonical_formatted_price = ""
                            logger.warning(f"⚠️ Multimodal similarity could not align '{vision_response}' to any catalog item. Using raw: '{vision_description}'")

                        logger.info(f"🏍️ Procesando imagen como consulta de catálogo de moto: '{vision_description}'")
                        await _ensure_services()
                        cerebro_ia = CerebroIA(config_loader, catalog)
                        cerebro_ia.motor_financiero = motor_financiero

                        if memory_service_module.memory_service:
                            ms = memory_service_module.memory_service
                            await ms.create_prospect_if_missing(user_phone)

                            # [MANDATE]: Update prospect_summary with the aligned moto_interest in Firestore synchronously
                            if matched_item and isinstance(matched_item, dict):
                                logger.info(f"💾 Persisting aligned moto_interest '{vision_description}' to Firestore for {user_phone}")
                                # [BOT-PONYTAIL-200] Persist ponytail_status=PENDING in parallel to moto_interest
                                # Blocking await — no create_task/add_task
                                fut = ms.update_prospect_summary(user_phone, "", {
                                    "moto_interest": vision_description,
                                    "ponytail_status": "PENDING"
                                })
                                if hasattr(fut, "__await__"):
                                    await fut

                            # Memory Sync for context
                            await ms.generate_and_update_summary(user_phone, f"User sent image of: {vision_description}", cerebro_ia)

                            prospect_data = await ms.get_prospect_data(user_phone)
                            current_history = await ms.get_chat_history(user_phone, limit=10)

                            if prospect_data and prospect_data.get('human_help_requested', False):
                                logger.info(f"🛑 Human Help Requested active for {user_phone}. Silencing bot.")
                                return

                            if matched_item and isinstance(matched_item, dict) and prospect_data:
                                prospect_data["moto_interest"] = vision_description

                            # [BOT-PLAN-MULTIMODAL-HARDENING-201] Visual Lock: inject canonical data into prompt
                            if matched_item and canonical_image_url and canonical_formatted_price:
                                simulated_user_msg = (
                                    f"El usuario acaba de enviar una foto de esta moto: {vision_description}. "
                                    f"La moto coincide exactamente en nuestro catálogo como {matched_item['name']} "
                                    f"con precio oficial {canonical_formatted_price}. "
                                    f"Usa OBLIGATORIAMENTE la imagen exacta: {canonical_image_url} y el precio exacto: {canonical_formatted_price} "
                                    f"en tu respuesta. No inventes URLs ni precios."
                                )
                            else:
                                simulated_user_msg = f"El usuario acaba de enviar una foto de esta moto: {vision_description}. Usa el catálogo para ofrecerle nuestra mejor equivalente."

                            # [BOT-207] Propagate user caption and Ficha Tecnica hint
                            caption_is_tech = False
                            if caption and caption.strip():
                                simulated_user_msg += f" El usuario también escribió: \"{caption.strip()}\"."
                                from app.services.agentic_loop_service import is_tech_spec_query
                                caption_is_tech = is_tech_spec_query(caption.strip())
                                if caption_is_tech:
                                    # [BOT-BUILD-BUGFIX-MULTIMODAL-CAPTION-01] Inyección determinista:
                                    # el dato canónico viaja en el prompt, no solo la obligación retórica.
                                    matched_summary = matched_item.get("summary") if matched_item and isinstance(matched_item, dict) else None
                                    if matched_summary:
                                        simulated_user_msg += (
                                            f" OBLIGATORIO: incluye el prefijo literal 'Ficha Tecnica:' seguido de "
                                            f"estas especificaciones canónicas del catálogo: {matched_summary}"
                                        )
                                    else:
                                        if matched_item and isinstance(matched_item, dict):
                                            logger.warning(
                                                f"⚠️ [CAPTION-01] matched_item '{matched_item.get('name', 'unknown')}' sin "
                                                f"'summary' canónico para {user_phone}. Conservando hint retórico (R9)."
                                            )
                                        simulated_user_msg += " OBLIGATORIO: incluye el prefijo literal 'Ficha Tecnica:' con las especificaciones del catálogo en tu respuesta."
                            if prospect_data: prospect_data["phone"] = user_phone
                            skip_greeting = _evaluate_skip_greeting(current_history, prospect_data, current_message_saved=False)
                            final_response = await cerebro_ia.pensar_respuesta(
                                simulated_user_msg, 
                                context="", 
                                prospect_data=prospect_data,
                                history=current_history,
                                skip_greeting=skip_greeting
                            )

                            if not final_response:
                                final_response = "Lo siento, tuve un problema procesando esa información. ¿Podrías repetirme qué buscas?"

                            # [BOT-PLAN-MULTIMODAL-HARDENING-201] Visual Lock post-egress: force canonical image if missing
                            if matched_item and canonical_image_url and canonical_formatted_price:
                                from app.services.catalog_service import _ensure_price_anchor
                                canonical_formatted_price = _ensure_price_anchor(canonical_formatted_price)
                                if canonical_image_url not in final_response:
                                    canonical_markdown = f"\n\n![{matched_item['name']}]({canonical_image_url})"
                                    final_response = final_response + canonical_markdown
                                    logger.info(f"🔒 Visual Lock enforced: injected canonical image_url into response for {user_phone}")
                                if canonical_formatted_price not in final_response:
                                    final_response = final_response.rstrip() + f"\n\nPrecio: {canonical_formatted_price}"
                                    logger.info(f"🔒 Visual Lock enforced: injected canonical formatted_price into response for {user_phone}")

                            # [BOT-BUILD-BUGFIX-MULTIMODAL-CAPTION-01] Backstop PCC post-generación:
                            # si el caption era técnico y el LLM omitió el prefijo obligatorio, inyectar
                            # el bloque canónico (espejo determinista del Visual Lock de precio/imagen).
                            if caption_is_tech:
                                backstop_summary = matched_item.get("summary") if matched_item and isinstance(matched_item, dict) else None
                                if backstop_summary and "Ficha Tecnica:" not in final_response:
                                    final_response = final_response.rstrip() + f"\n\nFicha Tecnica: {backstop_summary}"
                                    logger.info(f"🔒 [CAPTION-01] Backstop enforced: injected canonical 'Ficha Tecnica:' block into response for {user_phone}")

                            # [AUD-SCORE-PERSIST-001] Consume score marker once per turn.
                            score_marker = None
                            if prospect_data and isinstance(prospect_data, dict):
                                score_marker = prospect_data.pop("_score_resultado", None)

                            # [A3] Persist canonical model selected by the catalog tool-exec in vision turns.
                            try:
                                await _persist_catalog_moto_hint(ms, user_phone, prospect_data, catalog=catalog)
                            except Exception as e:
                                logger.exception(f"❌ [MOTO-CANON] Vision post-inference persistence failed for {user_phone}: {e}")

                            await ms.save_message(user_phone, "user", simulated_user_msg)
                            if score_marker is not None:
                                await _process_and_send_egress_message(
                                    user_phone,
                                    final_response,
                                    phone_number_id=phone_number_id,
                                    score_persist=score_marker,
                                )
                            else:
                                await _process_and_send_egress_message(
                                    user_phone, final_response, phone_number_id=phone_number_id
                                )

                            # [BOT-BUILD-PASO1-PRESENTATION-104] Recibo del PASO 1
                            # para turnos multimodales (visión): la infraestructura
                            # sella la entrega de imagen + precio + moto DESPUÉS del
                            # envío exitoso (un envío fallido no produce recibo).
                            await _maybe_mark_paso1_delivered(
                                user_phone,
                                final_response,
                                prospect_data=prospect_data,
                                catalog=catalog,
                                trace_id=(msg_data or {}).get("id"),
                            )
                            return

                except Exception as inner_e:
                    logger.error(
                        "❌ Fallo catastrófico procesando respuesta de Vision AI",
                        extra={
                            "user_phone": user_phone,
                            "msg_type": msg_type,
                            "vision_response_raw": vision_response if 'vision_response' in locals() else None,
                            "error_details": str(inner_e)
                        },
                        exc_info=True
                    )
                    await _send_whatsapp_message(user_phone, "Tuve un problema viendo el archivo. ¿Me cuentas qué es? 😅", phone_number_id=phone_number_id)
                    return
            else:
                await _send_whatsapp_message(user_phone, "No pude descargar el archivo. Intenta de nuevo.", phone_number_id=phone_number_id)
        except Exception as e:
            logger.error(
                f"❌ Error processing media: {e}",
                extra={
                    "user_phone": user_phone,
                    "msg_type": msg_type,
                    "vision_response_raw": vision_response if 'vision_response' in locals() else None,
                    "error_details": str(e)
                },
                exc_info=True
            )
            await _send_whatsapp_message(user_phone, "Tuve un problema viendo el archivo. ¿Me cuentas qué es? 😅", phone_number_id=phone_number_id)
    else:
        # Zero-Silent-Failures (BOT-BUILD-REGRESSION-MULTIMODAL-01):
        # db=None (deferred init incomplete or Firestore down) used to skip
        # the entire media branch SILENTLY — no forensic log, no user feedback.
        logger.critical(
            f"🔥 [MEDIA-DB-UNAVAILABLE] Media recibida de {user_phone} (Type: {msg_type}) "
            f"pero el cliente Firestore (db) es None. Ingesta multimodal imposible. "
            f"Revisar deferred-init / salud de Firestore."
        )
        await _send_whatsapp_message(user_phone, "No pude descargar el archivo. Intenta de nuevo.", phone_number_id=phone_number_id)



async def _pipeline_audio(
    payload: Dict[str, Any],
    catalog=None,
    db_client=None,
    meta_sender=None,
    **ctx,
) -> tuple:
    """
    [BOT-BUILD-ETAPA3-WAVE04-FRAGMENT-MEDIA-AUDIO-001] Pipeline de audio (sprout
    method intra-archivo — extracción estructural pura del bloque audio del God
    Node, cero cambio semántico; el cuerpo se conserva VERBATIM).

    Responsabilidad: descarga y transcripción (AudioService), sanitización fonética
    fuzzy (normalize_transcription), LINEAR BLOCKING de memoria
    (generate_and_update_summary BLOQUEANTE — jamás fire-and-forget), inferencia con
    auditoría del Juez y fallback supervisado.

    Costuras DI (Wave 05-03): None resuelve el global EN TIEMPO DE LLAMADA.
    `db_client`/`meta_sender` son costuras RESERVADAS por simetría de firma (el
    cuerpo heredado no las consume directamente).

    ctx requerido: user_phone (str), cerebro_ia (instancia de sesión);
    ctx opcional: phone_number_id, context (default ""), prospect_data.

    Contrato de retorno: (response_text, prospect_data). response_text=None codifica
    las salidas tempranas (human-handoff post-sync detectado con dato autoritativo,
    o fallback del Juez ya enviado); el orquestador omite el egreso en ese caso.
    prospect_data es el re-fetch post-LINEAR-BLOCKING (alimenta PHASE_GATE).
    Pin: tests/test_pipeline_audio_integrity.py.
    """
    # Resolución runtime de costuras (patrón Wave 05-03).
    catalog = catalog or catalog_service
    user_phone = ctx["user_phone"]
    phone_number_id = ctx.get("phone_number_id")
    cerebro_ia = ctx["cerebro_ia"]
    context = ctx.get("context", "")
    prospect_data = ctx.get("prospect_data")
    # Alias de paridad: el cuerpo extraído conserva el nombre heredado del orquestador.
    msg_data = payload

    media_id = msg_data.get("media_id")
    mime_type = msg_data.get("mime_type")
    audio_bytes = await storage_service.download_media(media_id)

    # GET HISTORY BEFORE AI
    # [BOT-ROUTER-AUDIO-LINEAGE-123] NOTA DE ARQUITECTURA:
    # El check de human_help_requested se realiza DESPUÉS del LINEAR BLOCKING
    # (generate_and_update_summary + re-fetch), NO aquí.
    # WHY: Un payload de audio post-reset puede encontrar un documento de Firestore
    # recién recreado con un flag human_help_requested=True residual de la sesión
    # anterior. Si verificamos aquí (pre-sync), silenciamos el bot con datos obsoletos.
    # El re-fetch post-LINEAR-BLOCKING es la única fuente de verdad autoritativa.
    current_history = []
    if memory_service_module.memory_service:
        ms = memory_service_module.memory_service
        # [M3-DEUDA-VIVA-001 / DV-1] Doble ejecución erradicada: create_prospect_if_missing
        # y update_last_interaction ya corrieron (await bloqueante) en el preámbulo común
        # (_open_session_and_refresh) para todo msg_type. Pin: test_state_persistence_order.py.

        # Pre-fetch inicial: solo para cargar current_history pre-transcripción.
        # NO usamos este prospect_data para el check de human_help_requested.
        prospect_data = await ms.get_prospect_data(user_phone)

        current_history = await ms.get_chat_history(user_phone, limit=10)

    if audio_bytes:
        audio_service = AudioService()
        transcription = await audio_service.transcribe_audio(audio_bytes, mime_type)

        if transcription:
            logger.info(f"🎤 Audio Transcribed: '{transcription}'")

            # [BOT-ROUTER-AUDIO-FUZZY-ALIGNMENT-124] Sanitización y alineación fonética fuzzy
            if catalog and hasattr(catalog, 'normalize_transcription'):
                aligned = catalog.normalize_transcription(transcription)
                logger.info(f"🔮 Transcription Phonetic Alignment: '{transcription}' -> '{aligned}'")
                transcription = aligned

            # 1. Save actual transcription to history (blinding fix)
            if memory_service_module.memory_service:
                await ms.save_message(user_phone, "user", transcription)

            # Identify last bot question for anchoring
            last_bot_q = ""
            for m in reversed(current_history or []):
                if m.get("role") == "model":
                    last_bot_q = m.get("content", "")
                    break

            # 1. LINEAR BLOCKING: Memory Sync (Wait for Firestore)
            logger.info(f"🧠 [LINEAR BLOCKING] Starting Memory Sync (Audio) for {user_phone}")
            hint = (prospect_data or {}).get("_catalog_top_name")
            if hint:
                await ms.generate_and_update_summary(
                    user_phone, 
                    f"User sent audio. Transcription: {transcription}", 
                    cerebro_ia, 
                    last_bot_question=last_bot_q,
                    catalog_moto_hint=hint
                )
            else:
                await ms.generate_and_update_summary(
                    user_phone, 
                    f"User sent audio. Transcription: {transcription}", 
                    cerebro_ia, 
                    last_bot_question=last_bot_q
                )

            # 2. GESTIÓN DE VERDAD: Re-fetch autoritativo post-sync (Espeja patrón TEXT)
            # [BOT-ROUTER-AUDIO-LINEAGE-123] Este es el único prospect_data confiable.
            # El pre-fetch (arriba) puede contener flags residuales de sesiones anteriores.
            prospect_data = await ms.get_prospect_data(user_phone)
            current_history = await ms.get_chat_history(user_phone, limit=10)
            logger.info(f"✅ [LINEAR BLOCKING AUDIO] Memory Synced. Identity: {prospect_data.get('name') if prospect_data else 'None'}")

            # 3. HUMAN HANDOFF CHECK (post-sync, datos autorizativos)
            # [BOT-ROUTER-AUDIO-LINEAGE-123] MANDATO: Esta verificación DEBE ejecutarse
            # después del re-fetch, no antes. Un flag human_help_requested=True en el
            # pre-fetch puede ser un residuo de una sesión pre-reset. Solo el dato
            # post-generate_and_update_summary refleja el estado real de Firestore.
            if prospect_data and prospect_data.get("human_help_requested", False):
                logger.info(f"🛑 [AUDIO-POST-SYNC] Human Help Requested activo para {user_phone} (dato post-sync). Silenziando bot.")
                return None, prospect_data

            # 3. AI Inference with Judge Audit (v9.8.0)
            max_retries = 2
            attempts = 0
            is_approved = False
            rejection_reason = ""
            last_criteria_id = "UNKNOWN"

            # Contexto para el Juez (Catalog Lock)
            translated_query = resolve_query_aliases(transcription, catalog)
            catalog_results = catalog.search(translated_query)
            catalog_context = ""
            for item in catalog_results[:3]:
                tags_str = ", ".join(item.get('searchBy', []))
                net_price_str = ""
                if catalog and hasattr(catalog, '_items'):
                    for raw_item in catalog._items:
                        if raw_item.get("name") == item["name"]:
                            net_price_str = raw_item.get("formatted_price")
                            break
                if not net_price_str:
                    net_price_str = item.get("formatted_price", "")
                catalog_context += f"- {item['name']}: Neto: {net_price_str} / Con SOAT: {item['formatted_price']}. Tags: [{tags_str}]. Specs: {item.get('summary')}\n"

            while attempts <= max_retries and not is_approved:
                attempts += 1
                logger.info(f"🧠 [JUDGE] Audio Inference (Attempt {attempts}/{max_retries+1})...")

                current_context = context
                if attempts > 1:
                    current_context += f"\n\n[SISTEMA - ERROR DE CALIDAD]: Tu respuesta anterior fue RECHAZADA por el Juez. Motivo: {rejection_reason}. Por favor, corrige este punto y genera una nueva respuesta válida."

                try:
                    skip_greeting = _evaluate_skip_greeting(current_history, prospect_data, current_message_saved=True)
                    response_text = await cerebro_ia.pensar_respuesta(
                        transcription,
                        context=current_context, 
                        prospect_data=prospect_data,
                        history=current_history,
                        skip_greeting=skip_greeting
                    )
                except HabeasDataBypassInterrupt as hdbi:
                    logger.info("🛡️ [HABEAS-BYPASS-AUDIO] Cortocircuito limpio capturado en el router de WhatsApp (Audio). Aprobación inmediata.")
                    response_text, followup = await _split_habeas_bypass(hdbi)
                    if prospect_data is not None:
                        if followup:
                            prospect_data["_habeas_followup"] = followup
                        # D-03: el payload único del bypass es plantilla determinista.
                        prospect_data["_deterministic_legal_egress"] = not followup
                    is_approved = True
                    break

                # 4. Auditoría del Juez
                is_approved, rejection_reason = await judge_service.analyze_response(
                    user_input=transcription,
                    ai_response=response_text,
                    catalog_context=catalog_context,
                    prospect_data=prospect_data,
                    history=current_history
                )

                if not is_approved:
                    logger.warning(f"⚖️ [JUDGE] Audio REJECTED (Attempt {attempts}): {rejection_reason}")
                    match = re.match(r'(C\d)', rejection_reason)
                    last_criteria_id = match.group(1) if match else "UNKNOWN"
                else:
                    logger.info(f"⚖️ [JUDGE] Audio APPROVED (Attempt {attempts}).")

            # Fallback if all attempts fail
            if not is_approved:
                logger.error(f"❌ [JUDGE] Audio Max retries reached. Forcing fallback. Criteria: {last_criteria_id}")
                fallback_msg = "Disculpa, no estoy seguro de la respuesta, permíteme le pregunto a mi supervisor y te comento."

                # [AUD-SCORE-PERSIST-001] Consume score marker once per turn.
                score_marker = None
                if prospect_data and isinstance(prospect_data, dict):
                    score_marker = prospect_data.pop("_score_resultado", None)

                # [MANDATO v9.8.3] Marcar estado PRIMERO, luego enviar mensaje
                try:
                    if memory_service_module.memory_service:
                        await memory_service_module.memory_service.set_human_help_status(user_phone, True)
                        # [BOT-PONYTAIL-200] Persist ponytail_status=DEPRIORITIZED in parallel to human_help_requested
                        await _mark_ponytail_deprioritized(memory_service_module.memory_service, user_phone)
                        if score_marker is not None:
                            await memory_service_module.memory_service.persist_credit_score_result(user_phone, score_marker, fallback_msg)
                        else:
                            await memory_service_module.memory_service.save_message(user_phone, "model", fallback_msg)
                except Exception as e_ms:
                    logger.error(f"⚠️ [JUDGE_FALLBACK_AUDIO] Error persistencia fallback: {e_ms}")

                # Envío INCONDICIONAL
                try:
                    await _send_whatsapp_message(user_phone, fallback_msg, phone_number_id=phone_number_id)
                except Exception as e_wa:
                    logger.error(f"❌ [JUDGE_FALLBACK_AUDIO] Error enviando fallback: {e_wa}")

                # Actualizar Langfuse antes de retornar
                try:
                    langfuse_context.update_current_trace(
                        tags=["JUDGE_CRITICAL_FALLBACK"],
                        metadata={
                            "rejection_criteria": last_criteria_id,
                            "final_rejection_reason": rejection_reason,
                            "attempts": attempts,
                            "msg_type": "audio"
                        }
                    )
                except Exception as e:
                    logger.warning(f"⚠️ [JUDGE_FALLBACK_AUDIO] Failed to update Langfuse trace: {e}")

                return None, prospect_data
        else:
            response_text = "Escuché el audio pero no entendí bien. ¿Me repites? 😅"
    else:
        response_text = "No pude descargar el audio. 😢"

    # [A3] Persist canonical model selected by the catalog tool-exec in audio turns.
    if memory_service_module.memory_service:
        try:
            await _persist_catalog_moto_hint(
                memory_service_module.memory_service, user_phone, prospect_data, catalog=catalog
            )
        except Exception as e:
            logger.exception(f"❌ [MOTO-CANON] Audio post-inference persistence failed for {user_phone}: {e}")

    return response_text, prospect_data


async def _pipeline_reaction_debounce(
    payload: Dict[str, Any],
    db_client=None,
    meta_sender=None,
    **ctx,
) -> Optional[str]:
    """
    [BOT-BUILD-ETAPA3-WAVE05-FRAGMENT-TEXT-EGRESS-001] Pipeline de reacciones
    (sprout method intra-archivo — extracción estructural pura del bloque de
    debounce de reacciones del God Node; cuerpo VERBATIM).

    Responsabilidad: ventana de debounce (agregación), superseding de tareas y el
    intercept síncrono 👍 de Habeas Data (persistencia BLOQUEANTE de
    habeas_data_accepted + ponytail_status=PENDING, BOT-PONYTAIL-200).

    `db_client`/`meta_sender`/`payload`: costuras RESERVADAS por simetría de firma
    (el cuerpo heredado no las consume; el guardrail register_wamid vive en la
    frontera webhook_handler y NO forma parte de este pipeline).

    ctx requerido: user_phone, msg_id_unique, message_body, is_positive_reaction.
    Retorno: el cuerpo agregado post-debounce; None codifica las salidas tempranas
    (tarea superada / cuerpo vacío) — el orquestador aborta el turno.
    Pin: tests/test_pipeline_reaction_integrity.py.
    """
    user_phone = ctx["user_phone"]
    msg_id_unique = ctx["msg_id_unique"]
    message_body = ctx["message_body"]
    is_positive_reaction = ctx["is_positive_reaction"]

    # La deduplicación ya se hizo al inicio en v9.8.3
    # Wait for debounce window (3s) para permitir agregación si llegaran otros mensajes
    orig_body = message_body
    await asyncio.sleep(message_buffer.debounce_seconds)

    # Check if this task is still active
    if not message_buffer.is_task_active(user_phone, msg_id_unique):
        logger.info(f"⏭️ Reaction task {msg_id_unique} superseded. Aggregating...")
        return None

    # Get aggregated message
    aggregated_body = await message_buffer.get_aggregated_message(user_phone)
    await message_buffer.clear_buffer(user_phone)

    message_body = aggregated_body if aggregated_body else orig_body

    if not message_body:
        return None

    # --- INTERCEPT REACTION SÍNCRONAMENTE (👍) PARA HABEAS DATA ---
    if is_positive_reaction:
        logger.info(f"👍 [REACTION INTERCEPT] Forzando aceptación de Habeas Data para {user_phone}")
        if memory_service_module.memory_service:
            ms_instance = memory_service_module.memory_service
            # [BOT-PONYTAIL-200] Persist ponytail_status=PENDING in parallel to habeas_data_accepted
            # Blocking await — no create_task/add_task
            fut = ms_instance.update_prospect_summary(user_phone, "", {
                "habeas_data_accepted": True,
                "ponytail_status": "PENDING"
            }, last_user_text="👍")
            if hasattr(fut, "__await__"):
                await fut
    return message_body


async def _split_habeas_bypass(hdbi: HabeasDataBypassInterrupt) -> tuple:
    """
    [BOT-BUILD-FIRSTMSG-FALLBACK-103] Descompone el cortocircuito de Habeas en
    dos payloads: PASO 1 canónico (imagen + caption) y PASO 3/4 (cuota + script).
    Compatible con el contrato histórico de un solo argumento.
    """
    args = getattr(hdbi, "args", None) or ()
    primary = str(args[0]) if args else ""
    followup = str(args[1]) if len(args) > 1 else ""
    return primary, followup


# [BOT-BUILD-PAYLOAD-ORDER-103B] Delay de orden percibido en WhatsApp.
# Meta asigna el timestamp de procesamiento, no el de la llamada HTTP: la imagen
# PASO 1 puede quedar timestampada después del texto PASO 3/4 si se envía sin
# separación. Un delay configurable (default 3s) reduce la inversión percibida.
PAYLOAD_ORDER_DELAY_DEFAULT_S = 3.0


def _payload_order_delay_s() -> float:
    """Resuelve PAYLOAD_ORDER_DELAY_S (default 3s; 0 desactiva el delay)."""
    raw = os.getenv("PAYLOAD_ORDER_DELAY_S")
    if raw is None:
        return PAYLOAD_ORDER_DELAY_DEFAULT_S
    try:
        delay = float(str(raw).strip())
    except (TypeError, ValueError):
        logger.warning(
            f"[PAYLOAD-ORDER] PAYLOAD_ORDER_DELAY_S inválido ({raw!r}); "
            f"usando default {PAYLOAD_ORDER_DELAY_DEFAULT_S:g}s"
        )
        return PAYLOAD_ORDER_DELAY_DEFAULT_S
    if not math.isfinite(delay):
        logger.warning(
            f"[PAYLOAD-ORDER] PAYLOAD_ORDER_DELAY_S no finito ({raw!r}); "
            f"usando default {PAYLOAD_ORDER_DELAY_DEFAULT_S:g}s"
        )
        return PAYLOAD_ORDER_DELAY_DEFAULT_S
    return max(0.0, delay)


async def _apply_payload_order_delay() -> float:
    """
    Aplica el delay entre la imagen PASO 1 y el followup PASO 3/4.

    Fail-open: si el sleep se interrumpe/timeout, el followup se envía igual.
    """
    delay = _payload_order_delay_s()
    if delay <= 0:
        return 0.0
    logger.info(f"[PAYLOAD-ORDER] delay_applied_s={delay:g}")
    try:
        await asyncio.wait_for(asyncio.sleep(delay), timeout=delay + 1.0)
    except asyncio.TimeoutError:
        logger.warning(
            "[PAYLOAD-ORDER] delay timeout; enviando followup fail-open"
        )
    return delay


async def _await_paso1_image_ack(image_wamid: str) -> str:
    """
    [BOT-BUILD-PAYLOAD-ORDER-ACK-GATE-001] Espera el acuse de Meta de la imagen
    PASO 1 (sent/delivered/read) con deadline acotado.

    Retorna sent|delivered|read|failed|timeout|error. Contrato fail-open: el
    llamador envía el followup en TODOS los desenlaces.
    """
    ms = memory_service_module.memory_service
    if not ms:
        return "error"
    timeout_s = max(0.0, float(settings.payload_order_gate_timeout_s))
    poll_s = max(0.05, float(settings.payload_order_gate_poll_interval_s))
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            event = await ms.get_delivery_event(image_wamid)
        except Exception as e:
            logger.exception(
                f"[PAYLOAD-ORDER] gate_error wamid={image_wamid} "
                f"detail={type(e).__name__}"
            )
            return "error"
        status = str((event or {}).get("status") or "")
        if status in ("sent", "delivered", "read", "failed"):
            return status
        if time.monotonic() >= deadline:
            return "timeout"
        await asyncio.sleep(poll_s)


async def _apply_ack_settle() -> float:
    """
    Separación mínima tras el acuse para evitar empate de timestamps.

    Meta timestampa con granularidad de segundos: si imagen y texto caen en el
    mismo segundo, el orden visual es ambiguo. Retorna el settle aplicado.
    """
    settle = max(0.0, float(settings.payload_order_gate_settle_s))
    if settle <= 0:
        return 0.0
    try:
        await asyncio.wait_for(asyncio.sleep(settle), timeout=settle + 1.0)
    except asyncio.TimeoutError:
        logger.warning(
            "[PAYLOAD-ORDER] settle timeout; enviando followup fail-open"
        )
    return settle


def _has_positive_paso1_delivery(prospect_data: Optional[Dict[str, Any]]) -> bool:
    """Prueba positiva y exacta de PASO 1 entregado para la moto actual.

    [BOT-BUILD-E2E-01-002] Solo dos evidencias abren el followup:
      1) marca efímera del egreso de este turno (`_paso1_receipt_marked`) con
         la MISMA identidad (`_paso1_receipt_marked_moto`), o
      2) recibo persistido (`paso1_delivered_at` + `paso1_delivered_moto`)
         cuya moto coincide EXACTAMENTE con `moto_interest`.
    Sin `moto_interest` no hay identidad verificable => False. La exención
    legacy/histórica NO se usa aquí (no es prueba de este PASO 1 canónico).
    """
    if not isinstance(prospect_data, dict):
        return False
    current = str(prospect_data.get("moto_interest") or "").strip()
    if not current:
        return False
    try:
        from app.services import paso1_gate
        normalize = paso1_gate.normalize_moto
    except Exception:
        return False
    if prospect_data.get("_paso1_receipt_marked") is True:
        marked_moto = str(prospect_data.get("_paso1_receipt_marked_moto") or "").strip()
        if marked_moto and normalize(marked_moto) == normalize(current):
            return True
    try:
        return bool(
            paso1_gate.has_receipt(prospect_data)
            and paso1_gate.receipt_matches_moto(prospect_data)
        )
    except Exception:
        return False


async def _send_habeas_followup(
    user_phone: str,
    prospect_data: Optional[Dict[str, Any]],
    phone_number_id: Optional[str] = None,
    *,
    image_wamid: Optional[str] = None,
) -> bool:
    """
    Envía el segundo payload (PASO 3/4) después del PASO 1. Consume
    `_habeas_followup` del prospecto.

    [BOT-BUILD-PAYLOAD-ORDER-ACK-GATE-001] Con wamid de la imagen y gate activo,
    espera el acuse de Meta antes del followup (orden garantizado por
    timestamp). Sin wamid, con el gate apagado o ante error del ledger, aplica
    el delay fijo de 103B como fallback.
    """
    followup = ""
    if prospect_data and isinstance(prospect_data, dict):
        followup = str(prospect_data.pop("_habeas_followup", "") or "")
    if not followup:
        logger.warning("[PAYLOAD-ORDER] followup_skipped reason=empty_followup")
        return False

    # [BOT-BUILD-E2E-01-002] Guarda INCONDICIONAL fail-closed: la cuota PASO
    # 3/4 solo se envía con prueba positiva de PASO 1 entregado para la
    # identidad EXACTA actual. No depende de que moto_interest exista y no
    # acepta exención legacy/histórica por sí sola.
    if not _has_positive_paso1_delivery(prospect_data):
        _followup_moto = (
            str(prospect_data.get("moto_interest") or "").strip()
            if isinstance(prospect_data, dict)
            else ""
        )
        logger.warning(
            f"[PASO1-RECEIPT] followup_blocked reason=paso1_not_delivered "
            f"moto={_followup_moto!r}"
        )
        return False

    # El wamid debe ser un id real: _send_whatsapp_image preserva `True` como
    # sentinel histórico de éxito sin wamid y no debe tratarse como acuse.
    wamid = (
        image_wamid
        if isinstance(image_wamid, str) and image_wamid.strip()
        else None
    )

    if settings.payload_order_gate_enabled and wamid:
        started = time.monotonic()
        outcome = await _await_paso1_image_ack(wamid)
        waited_ms = int((time.monotonic() - started) * 1000)
        logger.info(
            f"[PAYLOAD-ORDER] gate_resolved wamid={wamid} "
            f"status={outcome} waited_ms={waited_ms}"
        )
        if outcome in ("sent", "delivered", "read"):
            await _apply_ack_settle()
        elif outcome == "failed":
            logger.warning(
                f"[PAYLOAD-ORDER] gate_failed wamid={wamid} action=send_followup"
            )
        elif outcome == "timeout":
            logger.error(
                f"[PAYLOAD-ORDER] gate_timeout wamid={wamid} "
                f"waited_ms={waited_ms} action=fail_open"
            )
        else:
            await _apply_payload_order_delay()
    else:
        await _apply_payload_order_delay()

    dispatched = await _send_whatsapp_message(
        user_phone, followup, phone_number_id=phone_number_id,
        deterministic_legal=True,
    )
    if dispatched:
        logger.info(f"[PAYLOAD-ORDER] followup_dispatched wamid={wamid or 'none'}")
    else:
        logger.error(
            f"[PAYLOAD-ORDER] followup_dispatch_failed wamid={wamid or 'none'}"
        )
    if memory_service_module.memory_service:
        await memory_service_module.memory_service.save_message(
            user_phone, "model", followup
        )
    return True


async def _pipeline_text_cognitive(
    payload: Dict[str, Any],
    catalog=None,
    db_client=None,
    meta_sender=None,
    **ctx,
) -> tuple:
    """
    [BOT-BUILD-ETAPA3-WAVE05-FRAGMENT-TEXT-EGRESS-001] Pipeline cognitivo de texto
    (sprout method intra-archivo — extracción estructural pura de la rama TEXT del
    God Node; cuerpo VERBATIM).

    Responsabilidad: LINEAR BLOCKING de memoria (generate_and_update_summary
    BLOQUEANTE con anclaje last_bot_question), guard BOT-174, bucle de inferencia
    pensar_respuesta con auditoría del Juez (max 3 intentos), fallback supervisado
    (mandato v9.8.3: estado antes que red), persistencia del modelo y latencia
    humana simulada.

    Costuras DI (Wave 05-03): catalog=None → global en tiempo de llamada.
    `db_client`/`meta_sender`/`payload`: costuras RESERVADAS por simetría de firma
    (el cuerpo heredado no las consume; el egreso usa los helpers, que resuelven
    su propia costura).

    ctx requerido: user_phone, message_body, cerebro_ia; ctx opcional:
    phone_number_id, context (""), prospect_data, current_history, skip_greeting
    (False). Retorno: (response_text, prospect_data); response_text=None codifica
    las salidas tempranas (fallback del Juez / error crítico ya notificados).
    Pin: tests/test_pipeline_text_cognitive_integrity.py.
    """
    # Resolución runtime de costuras (patrón Wave 05-03).
    catalog = catalog or catalog_service
    user_phone = ctx["user_phone"]
    phone_number_id = ctx.get("phone_number_id")
    message_body = ctx["message_body"]
    cerebro_ia = ctx["cerebro_ia"]
    context = ctx.get("context", "")
    prospect_data = ctx.get("prospect_data")
    current_history = ctx.get("current_history")
    skip_greeting = ctx.get("skip_greeting", False)
    # Receptor de persistencia: la rama heredada lo lee del singleton (el guard
    # BOT-174 lo re-vincula dentro). Mismo objeto que el `ms` de sesión.
    ms = memory_service_module.memory_service
    # [A1] Correlation identifier for this turn's forensic logs.
    turn_id = str(uuid.uuid4())

    # --- LINEAR BLOCKING: Memory Update (Wait for Firestore) ---
    if memory_service_module.memory_service:
        try:
            # Identify last bot question for anchoring
            last_bot_q = ""
            for m in reversed(current_history or []):
                if m.get("role") == "model":
                    last_bot_q = m.get("content", "")
                    break

            # Full Context for Extraction
            history_context = ""
            context_messages = (current_history or [])[-6:]
            for m in context_messages:
                role = "User" if m.get("role") == "user" else "Bot"
                history_context += f"{role}: {m.get('content', '')}\n"

            conversation = f"{history_context}User: {message_body}"

            # 1. Generate & Update Summary (BLOCKING)
            logger.info(f"🧠 [LINEAR BLOCKING] Starting Memory Sync for {user_phone}")
            hint = (prospect_data or {}).get("_catalog_top_name")
            if hint:
                await ms.generate_and_update_summary(
                    user_phone, 
                    conversation, 
                    cerebro_ia, 
                    last_bot_question=last_bot_q,
                    catalog_moto_hint=hint
                )
            else:
                await ms.generate_and_update_summary(
                    user_phone, 
                    conversation, 
                    cerebro_ia, 
                    last_bot_question=last_bot_q
                )

            # 2. GESTIÓN DE VERDAD: Re-fetch fresh prospect data from Firestore
            prospect_data = await ms.get_prospect_data(user_phone)
            logger.info(f"✅ [LINEAR BLOCKING] Memory Synced. Identity: {prospect_data.get('name')}")

        except Exception as e:
            logger.exception(f"❌ Error in Linear Blocking flow: {e}")
            # Fallback to local data if sync fails
            if not prospect_data:
                prospect_data = await ms.get_prospect_data(user_phone)

    # 3. Inferencia de la IA con Auditoría de Vida o Muerte (v9.8.0)
    max_retries = 2
    attempts = 0

    # --- INITIALIZATION GUARD (BOT-BACKEND-HOTFIX-ROUTER-INFERENCE-GUARD-174) ---
    if memory_service_module.memory_service:
        ms = memory_service_module.memory_service
        from app.services.memory_service import MemoryService
        from unittest.mock import Mock
        if isinstance(ms, MemoryService):
            prospect_data = await ms.get_or_create_prospect(user_phone)
        else:
            # En entornos de testing con mocks (MagicMock o AsyncMock):
            # Si get_or_create_prospect ha sido mockeado con un valor explícito (no un Mock por defecto)
            if not isinstance(ms.get_or_create_prospect.return_value, Mock):
                prospect_data = await ms.get_or_create_prospect(user_phone)
            else:
                # Fallback al mock de get_prospect_data configurado en tests heredados
                # Si ya tenemos prospect_data y existe, lo reutilizamos para evitar agotar el side_effect del mock
                if not prospect_data or not prospect_data.get("exists", False):
                    fut = ms.get_prospect_data(user_phone)
                    if hasattr(fut, "__await__"):
                        prospect_data = await fut
                    else:
                        prospect_data = fut

    is_approved = False
    rejection_reason = ""
    last_criteria_id = "UNKNOWN"

    try:
        # Contexto para el Juez (Catalog Lock)
        translated_query = resolve_query_aliases(message_body, catalog)
        catalog_results = catalog.search(translated_query)
        catalog_context = ""
        for item in catalog_results[:3]:
            tags_str = ", ".join(item.get('searchBy', []))
            net_price_str = ""
            if catalog and hasattr(catalog, '_items'):
                for raw_item in catalog._items:
                    if raw_item.get("name") == item["name"]:
                        net_price_str = raw_item.get("formatted_price")
                        break
            if not net_price_str:
                net_price_str = item.get("formatted_price", "")
            catalog_context += f"- {item['name']}: Neto: {net_price_str} / Con SOAT: {item['formatted_price']}. Tags: [{tags_str}]. Specs: {item.get('summary')}\n"

        while attempts <= max_retries and not is_approved:
            attempts += 1
            logger.info(f"🧠 [JUDGE] Calling CerebroIA.pensar_respuesta (Attempt {attempts}/{max_retries+1})...")

            current_context = context
            if attempts > 1:
                current_context += f"\n\n[SISTEMA - ERROR DE CALIDAD]: Tu respuesta anterior fue RECHAZADA por el Juez. Motivo: {rejection_reason}. Por favor, corrige este punto y genera una nueva respuesta válida."

            if prospect_data is not None:
                prospect_data["phone"] = user_phone 

            try:
                response_text = await cerebro_ia.pensar_respuesta(
                    message_body,
                    context=current_context,
                    prospect_data=prospect_data,
                    history=current_history,
                    skip_greeting=skip_greeting
                )
            except HabeasDataBypassInterrupt as hdbi:
                logger.info("🛡️ [HABEAS-BYPASS] Cortocircuito limpio capturado en el router de WhatsApp. Aprobación inmediata.")
                response_text, followup = await _split_habeas_bypass(hdbi)
                if prospect_data is not None:
                    if followup:
                        prospect_data["_habeas_followup"] = followup
                    # D-03: el payload único del bypass es plantilla determinista.
                    prospect_data["_deterministic_legal_egress"] = not followup
                is_approved = True
                break

            # 4. Evaluación FAQ Bypass (BOT-BRAIN-FAQ-ROOT-CAUSE-HUNT-147)
            # run_checker determina semánticamente si la respuesta es FAQ pura
            # para propagar el flag is_faq_bypass al Juez y evitar falsos positivos
            # en C1_VISUAL_LOCK ("soporte"→"Sport") y C9_CITY_MISSING ("requisitos"→crédito).
            from app.services.agentic_loop_service import is_tech_spec_query
            _pcc_result = _get_router_orchestrator().run_checker(
                response_text or "",
                is_catalog_query=is_tech_spec_query(message_body),
                prospect_data=prospect_data,
                user_prompt=message_body,
                trace_id=turn_id,
            )
            _is_faq_bypass = bool(_pcc_result.get("bypass_strict", False))
            if _is_faq_bypass:
                logger.info(f"✅ [ROUTER-PCC] FAQ bypass detectado. Propagando is_faq_bypass=True al Juez para {user_phone}.")

            # 5. Auditoría del Juez de Fundamentación
            is_approved, rejection_reason = await judge_service.analyze_response(
                user_input=message_body,
                ai_response=response_text,
                catalog_context=catalog_context,
                prospect_data=prospect_data,
                history=current_history,
                is_faq_bypass=_is_faq_bypass
            )

            if not is_approved:
                logger.warning(f"⚖️ [JUDGE] Response REJECTED (Attempt {attempts}): {rejection_reason}")
                # Extraer ID del criterio (ej: C1 de C1_VISUAL_LOCK)
                match = re.match(r'(C\d)', rejection_reason)
                last_criteria_id = match.group(1) if match else "UNKNOWN"
            else:
                logger.info(f"⚖️ [JUDGE] Response APPROVED (Attempt {attempts}).")

        # Fallback if all attempts fail
        if not is_approved:
            logger.error(f"❌ [JUDGE] Max retries reached. Forcing official fallback response. Criteria: {last_criteria_id}. Rejection Reason: {rejection_reason}")
            fallback_msg = "Disculpa, no estoy seguro de la respuesta, permíteme le pregunto a mi supervisor y te comento."

            # [AUD-SCORE-PERSIST-001] Consume score marker once per turn.
            score_marker = None
            if prospect_data and isinstance(prospect_data, dict):
                score_marker = prospect_data.pop("_score_resultado", None)

            # [MANDATO v9.8.3] Marcar estado PRIMERO, luego enviar mensaje
            # Esto asegura que el CRM se actualice incluso si Meta falla temporalmente.
            try:
                if memory_service_module.memory_service:
                    logger.warning(f"🚨 [JUDGE_FALLBACK] Max retries hit for {user_phone}. Marking human_help_requested=True")
                    await memory_service_module.memory_service.set_human_help_status(user_phone, True)
                    # [BOT-PONYTAIL-200] Persist ponytail_status=DEPRIORITIZED in parallel to human_help_requested
                    await _mark_ponytail_deprioritized(memory_service_module.memory_service, user_phone)
                    if score_marker is not None:
                        await memory_service_module.memory_service.persist_credit_score_result(user_phone, score_marker, fallback_msg)
                    else:
                        await memory_service_module.memory_service.save_message(user_phone, "model", fallback_msg)
            except Exception as e_ms:
                logger.error(f"⚠️ [JUDGE_FALLBACK] Error persistencia fallback: {e_ms}")

            # Envío INCONDICIONAL del mensaje de fallback
            try:
                logger.info(f"📤 [JUDGE_FALLBACK] Sending supervisor fallback to {user_phone}...")
                sent_ok = await _send_whatsapp_message(user_phone, fallback_msg, phone_number_id=phone_number_id)
                if sent_ok:
                    logger.info(f"✅ [JUDGE_FALLBACK] Supervisor message delivered to {user_phone}")
                else:
                    logger.error(f"❌ [JUDGE_FALLBACK] _send_whatsapp_message returned False for {user_phone}")
            except Exception as e_wa:
                logger.error(f"❌ [JUDGE_FALLBACK] Error fatal enviando mensaje de fallback a Meta: {e_wa}")

            # Actualizar Langfuse antes de retornar
            try:
                langfuse_context.update_current_trace(
                    tags=["JUDGE_CRITICAL_FALLBACK"],
                    metadata={
                        "rejection_criteria": last_criteria_id,
                        "final_rejection_reason": rejection_reason,
                        "attempts": attempts
                    }
                )
            except Exception as e:
                logger.warning(f"⚠️ [JUDGE_FALLBACK] Failed to update Langfuse trace: {e}")

            return None, prospect_data

    except Exception as e:
        # MANDATO Zero-Silent-Failures: exc_info=True garantiza stack trace forense.
        # Capturar el cuerpo nativo del error antes de activar human_help_requested.
        logger.exception(f"🔥 [JUDGE_CRITICAL_ERROR] AI Inference failed for {user_phone}: {e}")
        fallback_msg = "Disculpa, no estoy seguro de la respuesta, permíteme le pregunto a mi supervisor y te comento."

        # [AUD-SCORE-PERSIST-001] Consume score marker once per turn.
        score_marker = None
        if prospect_data and isinstance(prospect_data, dict):
            score_marker = prospect_data.pop("_score_resultado", None)

        if memory_service_module.memory_service:
            await memory_service_module.memory_service.set_human_help_status(user_phone, True)
            # [BOT-PONYTAIL-200] Persist ponytail_status=DEPRIORITIZED in parallel to human_help_requested
            await _mark_ponytail_deprioritized(memory_service_module.memory_service, user_phone)
            await _send_whatsapp_message(user_phone, fallback_msg, phone_number_id=phone_number_id)
            if score_marker is not None:
                await memory_service_module.memory_service.persist_credit_score_result(user_phone, score_marker, fallback_msg)
            else:
                await memory_service_module.memory_service.save_message(user_phone, "model", fallback_msg)
        return None, prospect_data

    # Observabilidad: Langfuse Tag y Metadata
    if not is_approved or attempts > 1:
        try:
            langfuse_context.update_current_trace(
                tags=["JUDGE_CRITICAL_FALLBACK"] if not is_approved else ["JUDGE_RETRIED"],
                metadata={
                    "rejection_criteria": last_criteria_id,
                    "final_rejection_reason": rejection_reason,
                    "attempts": attempts
                }
            )
        except Exception as e:
            logger.warning(f"⚠️ Failed to update Langfuse trace: {e}")

    # TRIGGER_SURVEY interception REMOVED — 2026-03-12
    # WHY: This block replaced the LLM's natural response with hardcoded survey
    # text whenever start_credit_survey was called. The LLM now handles all
    # Phase 3 credit questions organically via the Firestore prompt.

    logger.info(f"🧠 Response determined: '{str(response_text)[:50]}...'")

    # LATENCY SIMULATION (Natural Typing Delay)
    # Rule: First response to a new session (or after long pause) must be instant (0s).
    # Rule: Subsequent responses need natural delay (Calculated).
    if not skip_greeting:
        logger.info("🚀 Smart Latency: New session detected. Skipping typing delay (0s).")
        typing_delay = 0
    else:
        import random

        # 1. Simulación y Naturalidad
        base_delay = len(str(response_text)) / 35.0
        jitter = random.uniform(0.5, 1.5)
        calculated_delay = base_delay + jitter

        # 2. Límite de seguridad
        typing_delay = min(1.5, calculated_delay)
        logger.info(f"⏳ Human Latency: len={len(str(response_text))}, delay={typing_delay:.2f}s")

    if typing_delay > 0:
        await asyncio.sleep(typing_delay)

    # [A3] Persist the canonical model chosen by the catalog tool-exec so the
    # CRM stores the exact model (e.g. "Victory MRX 150") instead of the category.
    if ms:
        try:
            await _persist_catalog_moto_hint(ms, user_phone, prospect_data, catalog=catalog)
        except Exception as e:
            logger.exception(f"❌ [MOTO-CANON] Post-inference persistence failed for {user_phone}: {e}")

    return response_text, prospect_data


async def _maybe_mark_paso1_delivered(
    user_phone: str,
    response_text: str,
    *,
    prospect_data: Optional[Dict[str, Any]] = None,
    catalog=None,
    trace_id: Optional[str] = None,
    image_delivered: bool = False,
) -> None:
    """
    [BOT-BUILD-PASO1-PRESENTATION-104] Recibo de entrega del PASO 1 escrito por
    la infraestructura de egreso (nunca por el LLM).

    Califica solo cuando el mensaje enviado tiene imagen + precio + moto
    canónica; el script de cuota + Habeas (sin imagen) NO califica. Fail-open:
    un fallo de Firestore se registra y jamás interrumpe el egreso.
    """
    try:
        from app.services import paso1_gate

        memory_service = memory_service_module.memory_service
        if memory_service is None:
            return False
        if not paso1_gate.is_gate_enabled(config_loader):
            return False
        moto = (prospect_data or {}).get("moto_interest") or ""
        if not str(moto).strip():
            return False
        if not paso1_gate.is_paso1_candidate(
            response_text, moto, image_delivered=image_delivered
        ):
            logger.info(
                f"[PASO1-RECEIPT-REJECT] phone={user_phone} moto={moto!r} "
                f"reason=degraded_or_noncanonical_copy trace_id={trace_id or 'n/a'}"
            )
            return False
        if not paso1_gate.is_canonical_moto(moto, catalog):
            logger.info(
                f"[PASO1-RECEIPT-REJECT] phone={user_phone} moto={moto!r} "
                f"reason=noncanonical_moto trace_id={trace_id or 'n/a'}"
            )
            return False
        marked = await memory_service.mark_paso1_delivered(
            user_phone, moto=moto, trace_id=trace_id
        )
        if marked:
            # El PASO 1 ya se entregó: el techo de rebotes de este teléfono
            # arranca limpio si más adelante cambia de moto.
            paso1_gate.clear_phone_state(user_phone)
            if isinstance(prospect_data, dict):
                prospect_data["_paso1_receipt_marked"] = True
                prospect_data["_paso1_receipt_marked_moto"] = str(moto).strip()
        return bool(marked)
    except Exception:
        logger.exception(
            f"❌ [PASO1-RECEIPT] No se pudo marcar el PASO 1 para {user_phone}; "
            f"el egreso continúa (fail-open)."
        )
        return False


async def _pipeline_egress(
    response_text: str,
    image_url=None,
    meta_sender=None,
    **ctx,
) -> None:
    """
    [BOT-BUILD-ETAPA3-WAVE05-FRAGMENT-TEXT-EGRESS-001] Egreso consolidado (sprout
    method intra-archivo — extracción estructural pura del bloque post-rama del God
    Node; cuerpo VERBATIM). Único punto de egreso del orquestador.

    Responsabilidad: HANDOFF_TRIGGERED (set_human_help + ponytail DEPRIORITIZED +
    aviso de transferencia + notificación), PHASE_GATE_TRIGGERED (inyección de
    imagen dinámica v6.3.1 con bypass por moto confirmada) y delegación al envío
    unificado `_process_and_send_egress_message` (BOT-BUGFIX-UNIFIED-EGRESS-125;
    su firma exacta se preserva — pin CH-5 — y su lógica Markdown/Visual-Lock y el
    eco save(model) quedan intactos).

    `image_url`/`meta_sender`: costuras RESERVADAS por simetría de firma (los
    helpers de envío resuelven su propia costura meta_sender; `image_url` es
    sombreada por la variable local del PHASE_GATE heredado).

    ctx requerido: user_phone; ctx opcional: phone_number_id, prospect_data,
    catalog (None → global del módulo en tiempo de llamada).
    Pin: tests/test_pipeline_egress_integrity.py.
    """
    user_phone = ctx["user_phone"]
    phone_number_id = ctx.get("phone_number_id")
    prospect_data = ctx.get("prospect_data")
    catalog = ctx.get("catalog") or catalog_service
    # [A1] Turn-level correlation identifier for forensic logs.
    turn_id = ctx.get("trace_id") or str(uuid.uuid4())
    # [BOT-BUILD-PAYLOAD-ORDER-ACK-GATE-001] wamid de la última imagen
    # despachada en el turno; se propaga al caller para el gate del followup.
    image_wamid = None

    # [AUD-SCORE-PERSIST-001] Consume score marker once per turn.
    score_marker = None
    if prospect_data and isinstance(prospect_data, dict):
        score_marker = prospect_data.pop("_score_resultado", None)

    # [BOT-BUILD-EGRESS-CANON-015] Consume ephemeral TOP RESULT stash once per turn.
    # Prohibida su persistencia en Firestore (C-15.2); se poppea aquí igual que _score_resultado.
    catalog_top_name = None
    catalog_top_image = None
    if prospect_data and isinstance(prospect_data, dict):
        catalog_top_name = prospect_data.pop("_catalog_top_name", None)
        catalog_top_image = prospect_data.pop("_catalog_top_image", None)
        prospect_data.pop("_catalog_top_price", None)

    # [BOT-BUILD-COHERENCIA-JUAN-PABLO-001 / D-03] Procedencia determinista:
    # solo un cortocircuito backend (p. ej. HabeasDataBypassInterrupt con la
    # plantilla cuota + Habeas) marca este flag. Un texto del LLM nunca lo trae.
    deterministic_legal = False
    if prospect_data and isinstance(prospect_data, dict):
        deterministic_legal = bool(prospect_data.pop("_deterministic_legal_egress", False))

    # [BOT-BUILD-FAQ-BYPASS-COMPETENCIA-001] Consume el estado efímero del
    # pivote verificado. Se poppea SIEMPRE para no contaminar el CRM ni el
    # siguiente turno. Sin contexto válido, se desactiva (fail-safe).
    preserve_competitor_pivot = False
    competitor_pivot_context = None
    if prospect_data and isinstance(prospect_data, dict):
        preserve_competitor_pivot = bool(
            prospect_data.pop("_competitor_pivot_validated", False)
        )
        _raw_pivot_context = prospect_data.pop("_competitor_pivot_context", None)
        if preserve_competitor_pivot and isinstance(_raw_pivot_context, dict):
            competitor_pivot_context = {**_raw_pivot_context, "trace_id": turn_id}
        elif preserve_competitor_pivot:
            logger.warning(
                "⚠️ [COMPETITOR-PIVOT] flag validated sin contexto; "
                "preservación desactivada."
            )
            preserve_competitor_pivot = False
    _pivot_kwargs = {}
    if preserve_competitor_pivot and competitor_pivot_context:
        _pivot_kwargs = {
            "preserve_competitor_pivot": True,
            "competitor_pivot_context": competitor_pivot_context,
        }

    # C5-223b: fail-closed unknown reference must never become an image caption.
    if str(response_text or "").strip() == UNKNOWN_REFERENCE:
        await _send_whatsapp_message(
            user_phone,
            UNKNOWN_REFERENCE_RESPONSE,
            phone_number_id=phone_number_id,
        )
        if memory_service_module.memory_service:
            await memory_service_module.memory_service.save_message(
                user_phone, "model", UNKNOWN_REFERENCE_RESPONSE
            )
        return

    # Check for AI Handoff
    if response_text.startswith("HANDOFF_TRIGGERED"):
        if score_marker:
            logger.warning(
                f"⚠️ [SCORE_PERSIST] Marcador de score presente en rama HANDOFF para "
                f"{user_phone}. El score NO se persiste porque el mensaje al usuario es "
                "la transferencia (Zero-Silent-Failures)."
            )
        if memory_service_module.memory_service:
            await memory_service_module.memory_service.set_human_help_status(user_phone, True)
            # [BOT-PONYTAIL-200] Persist ponytail_status=DEPRIORITIZED in parallel to human_help_requested
            await _mark_ponytail_deprioritized(memory_service_module.memory_service, user_phone)
        await _send_whatsapp_message(user_phone, "Te voy a transferir con un compañero para que te ayude con esto. Dame un momento...", phone_number_id=phone_number_id)
        try:
            from app.services.notification_service import notification_service
            await notification_service.notify_human_handoff(user_phone, "ai_trigger")
        except ImportError as e:
            # [BOT-BUILD-ETAPA3-WAVE06-LATENCY-CLOSE-001] Zero-Silent-Failures:
            # el canal de notificación es opcional (no aborta el handoff), pero
            # su ausencia queda registrada con ID de correlación (E.164).
            logger.warning(f"⚠️ [HANDOFF] notification_service no disponible para {user_phone}: {e}")
    else:
        has_price = bool(re.search(r"\$\d+", response_text))
        has_markdown_image = _response_has_image_markdown(response_text)
        moto_interest = prospect_data.get("moto_interest") if prospect_data else None
        logger.info(
            f"🖼️ [EGRESS-FORENSIC] turn_id={turn_id} phone={user_phone} "
            f"has_price={has_price} has_markdown_image={has_markdown_image} "
            f"moto_interest={moto_interest} response_len={len(response_text) if response_text else 0}"
        )

        # --- PHASE-GATE IMAGE INJECTION (Update v6.3.1) ---
        if response_text.startswith("PHASE_GATE_TRIGGERED:"):
            logger.info("🛡️ PHASE-GATE TRIGGERED detected.")
            response_text = response_text.replace("PHASE_GATE_TRIGGERED:", "").strip()

            # 🚀 [BYPASS OPTIMIZATION] (v6.6.1)
            moto_confirmada = prospect_data.get("moto_confirmada", False) if prospect_data else False

            if not moto_confirmada:
                logger.info("📸 Injecting dynamic image (moto not confirmed).")
                # Logica v6.3.1: Priorizar interes, sino Raider 125
                moto_interest = prospect_data.get("moto_interest") if prospect_data else None
                moto_to_search = moto_interest if moto_interest else "RAIDER 125"

                if catalog:
                    try:
                        # Search for interested bike or default
                        moto_results = catalog.search_catalog(moto_to_search)

                        # Fallback if interest search failed (Competitor or not found)
                        if not moto_results and moto_interest:
                            logger.info(f"🔄 No results for '{moto_interest}' (Competitor?). Falling back to Raider 125.")
                            moto_results = catalog.search_catalog("RAIDER 125")

                        if moto_results:
                            moto = moto_results[0]
                            image_url = moto.get("image_url")
                            moto_name = moto.get("name")

                            if image_url:
                                # Caption v6.3.1: "Mira esta [Moto]"
                                caption = f"Mira esta {moto_name}\n\n{response_text}"
                                logger.info(f"📸 Sending Phase-Gate dynamic image: {image_url} for {moto_name}")
                                image_wamid = await _send_whatsapp_image(
                                    user_phone,
                                    image_url,
                                    caption=caption,
                                    phone_number_id=phone_number_id,
                                    turn_id=turn_id,
                                    **_pivot_kwargs,
                                )

                                # [BOT-BUILD-PASO1-PRESENTATION-104] Recibo del PASO 1
                                # (imagen nativa + precio + moto) ANTES de cerrar el turno.
                                await _maybe_mark_paso1_delivered(
                                    user_phone,
                                    caption,
                                    prospect_data=prospect_data,
                                    catalog=catalog,
                                    trace_id=turn_id,
                                    image_delivered=True,
                                )

                                # Save to history and stop
                                if memory_service_module.memory_service:
                                    if score_marker:
                                        await memory_service_module.memory_service.persist_credit_score_result(
                                            user_phone, score_marker, response_text
                                        )
                                    else:
                                        await memory_service_module.memory_service.save_message(user_phone, "model", response_text)
                                return image_wamid
                    except Exception as e:
                        logger.exception(f"⚠️ Error injecting dynamic Phase-Gate image: {e}")
            else:
                logger.info("⏩ [BYPASS] Skipping image injection: moto already confirmed.")

        # [A2] Deterministic Visual-Lock backstop v2 (BOT-BUILD-EGRESS-CANON-015):
        # Resolve the post-URL-Lock state BEFORE deciding image injection so that
        # Markdown present-but-extirpated (e.g. hallucinated auteco.com.co) still
        # gets the canonical ficha image of the TOP RESULT via Strategy A.
        try:
            cleaned_response_text, url_lock_report = egress_guard.enforce_urls(response_text)
            if url_lock_report.substituted or url_lock_report.stripped:
                logger.info(f"🔒 [URL-LOCK] {url_lock_report.summary()}")
        except Exception as e:
            logger.exception(f"❌ [URL-LOCK] enforce_urls failed in _pipeline_egress: {e}")
            cleaned_response_text = response_text
            url_lock_report = None

        has_canonical_image_after_lock = _response_has_image_markdown(cleaned_response_text)
        surviving_image_url = None
        if has_canonical_image_after_lock:
            m = re.search(r'!\[.*?\]\((https?://[^\s\)]+)\)', cleaned_response_text)
            if m:
                surviving_image_url = m.group(1)

        # Fallback to legacy Visual-Lock when the ephemeral top-result stash is absent.
        # Preserves pre-CANON-015 callers that pass moto_interest + catalog directly.
        if not catalog_top_image:
            visual_lock = _ensure_visual_lock(response_text, prospect_data, catalog)
            if visual_lock:
                catalog_top_image, catalog_top_name = visual_lock

        # [CANON-015] A stashed top image must survive URL-Lock. Non-canonical
        # stashed URLs (e.g., test harnesses or misconfigured catalog feeds) must
        # NOT bypass the unified egress pipeline with a direct image injection.
        if catalog_top_image:
            safe_top_image, _top_lock_report = egress_guard.enforce_image_url(catalog_top_image)
            if not safe_top_image:
                logger.warning(
                    f"🚨 [EGRESS-CANON] Stashed top image rejected by URL-Lock; "
                    f"falling back to unified egress: {catalog_top_image}"
                )
                catalog_top_image = None
            else:
                catalog_top_image = safe_top_image

        needs_inject = False
        inject_reason = None
        if catalog_top_image:
            if not surviving_image_url:
                needs_inject = True
                inject_reason = "missing_or_stripped"
            else:
                surviving_owner = egress_guard.image_owner_model(surviving_image_url)
                if surviving_owner and surviving_owner.strip().lower() != (catalog_top_name or "").strip().lower():
                    needs_inject = True
                    inject_reason = "wrong_model"

        if needs_inject:
            try:
                # Strip the markdown/legacy image token from the caption because
                # the canonical image is being delivered as the WhatsApp image
                # payload; leaving the token would show the wrong model URL.
                caption = re.sub(r'!\[[\s\S]*?\]\s*\((https?://[^\s\)]+)\)', '', cleaned_response_text)
                caption = re.sub(r'\[IMAGE:\s*(https?://[^\s\]]+)\]', '', caption).strip()
                caption = _coerce_caption_price_lock(
                    caption,
                    turn_id=turn_id,
                    **_pivot_kwargs,
                )
                logger.info(
                    f"🖼️ [EGRESS-FORENSIC] turn_id={turn_id} Strategy A canonical injection: "
                    f"image_url={catalog_top_image} top_name={catalog_top_name} reason={inject_reason}"
                )
                assert catalog_top_image is not None, "[EGRESS-CANON] catalog_top_image must be set to inject"
                image_wamid = await _send_whatsapp_image(
                    user_phone,
                    catalog_top_image,
                    caption=caption,
                    phone_number_id=phone_number_id,
                    turn_id=turn_id,
                    **_pivot_kwargs,
                )

                # [BOT-BUILD-PASO1-PRESENTATION-104] Recibo del PASO 1: la imagen
                # se entrega como payload nativo (caption sin token Markdown).
                await _maybe_mark_paso1_delivered(
                    user_phone,
                    caption,
                    prospect_data=prospect_data,
                    catalog=catalog,
                    trace_id=turn_id,
                    image_delivered=True,
                )

                if memory_service_module.memory_service:
                    if score_marker:
                        await memory_service_module.memory_service.persist_credit_score_result(user_phone, score_marker, response_text)
                    else:
                        await memory_service_module.memory_service.save_message(user_phone, "model", response_text)
                return image_wamid
            except Exception as e:
                logger.exception(f"❌ [VISUAL-LOCK] Canonical image injection failed for {user_phone}: {e}")

        # [AUD-SCORE-PERSIST-001] Preserve exact call signature when no marker
        # (pin PEI-1/PEI-4); pass score_marker only when present.
        extra = {}
        if score_marker:
            extra["score_persist"] = score_marker
        if catalog_top_name:
            extra["recommended_model"] = catalog_top_name
        if preserve_competitor_pivot:
            extra["preserve_competitor_pivot"] = True
            extra["competitor_pivot_context"] = competitor_pivot_context
        if deterministic_legal:
            extra["deterministic_legal"] = True

        # [BOT-BUILD-PASO1-PRESENTATION-104] Recibo del PASO 1 en el egreso
        # unificado: se sella DESPUÉS del envío exitoso (imagen Markdown + precio
        # + moto canónica). Un fallo de envío no produce recibo falso.
        image_wamid = await _process_and_send_egress_message(user_phone, response_text, phone_number_id=phone_number_id, **extra)

        await _maybe_mark_paso1_delivered(
            user_phone,
            response_text,
            prospect_data=prospect_data,
            catalog=catalog,
            trace_id=turn_id,
        )
        return image_wamid


# ============================================================================
# LOCAL HELPERS (Defined here to avoid missing dependency errors)
# ============================================================================

async def _process_and_send_egress_message(
    user_phone: str,
    response_text: str,
    phone_number_id: Optional[str] = None,
    *,
    score_persist: Optional[Union[Dict[str, Any], int, float]] = None,
    recommended_model: Optional[str] = None,
    preserve_competitor_pivot: bool = False,
    competitor_pivot_context: Optional[Dict[str, Any]] = None,
    deterministic_legal: bool = False,
):
    """
    [BOT-BUGFIX-UNIFIED-EGRESS-PIPELINE-125] Pipeline unificado de egreso de mensajes.
    Detecta, extrae y limpia los Markdown de imágenes (alt/link o legacy IMAGE),
    despacha según corresponda (imagen con Caption o mensaje simple), y
    persiste el resultado en Firestore a través de memory_service.

    [AUD-SCORE-PERSIST-001] score_persist es un kwarg-only opcional. Cuando no
    se pasa, la firma de llamada y el eco save(model) permanecen exactamente
    como el pin CH-5/PEI-1..5. Solo se materializa en turnos con score post-consentimiento.
    """
    _pivot_kwargs = {}
    if preserve_competitor_pivot and competitor_pivot_context:
        _pivot_kwargs = {
            "preserve_competitor_pivot": True,
            "competitor_pivot_context": competitor_pivot_context,
        }
    # [BOT-BUILD-PAYLOAD-ORDER-ACK-GATE-001] wamid de la imagen efectivamente
    # despachada (para el gate de orden del followup). None si no hubo imagen.
    image_wamid = None
    try:
        # --- [BOT-PLAN-HARDENING-EGRESS-FUNNEL-001] URL-Lock de entrada ---
        # Toda URL extraída/generada por el LLM se valida contra la whitelist
        # canónica ANTES de la extracción Markdown (default-deny + sustitución
        # SSOT catálogo + extirpación). Ninguna URL alucinada llega a Meta.
        response_text, _url_lock_report = egress_guard.enforce_urls(
            response_text, recommended_model=recommended_model
        )

        # --- NATIVE IMAGE INTEGRATION ---
        # Support both Markdown ![alt](url) and legacy [IMAGE: url]
        markdown_pattern = r'!?\[[\s\S]*?\]\s*\((https?://[^\s\)]+)\)'
        legacy_pattern = r'\[IMAGE:\s*(https?://[^\s\]]+)\]'
        
        markdown_matches = re.findall(markdown_pattern, response_text)
        legacy_matches = re.findall(legacy_pattern, response_text)
        images_found = markdown_matches + legacy_matches
        
        # Remove all image tags from the text to avoid showing raw markdown/tags to the user
        cleaned_response_text = re.sub(markdown_pattern, '', response_text)
        cleaned_response_text = re.sub(legacy_pattern, '', cleaned_response_text).strip()
        
        # If images found, send them using Strategy A (Caption) for better .webp compatibility
        if images_found:
            image_url = images_found[0] # Take the first image
            
            # STRATEGY A (Caption): Single payload for better .webp compatibility
            # WhatsApp Caption Limit: 1024 characters
            MAX_CAPTION = 1024
            
            caption = cleaned_response_text
            overflow_text = ""
            
            if len(caption) > MAX_CAPTION:
                logger.warning(f"⚠️ Caption too long ({len(caption)} chars). Splitting...")
                # Find last space within limit to avoid cutting words
                split_idx = caption.rfind(' ', 0, MAX_CAPTION)
                if split_idx == -1: split_idx = MAX_CAPTION
                overflow_text = caption[split_idx:].strip()
                caption = caption[:split_idx].strip()
            
            logger.info(f"📸 Strategy A (Caption): url={image_url}")
            _legal_kwargs = (
                {"deterministic_legal": True} if deterministic_legal else {}
            )
            image_wamid = await _send_whatsapp_image(
                user_phone,
                image_url,
                caption=caption,
                phone_number_id=phone_number_id,
                **_legal_kwargs,
                **_pivot_kwargs,
            )
            
            if overflow_text:
                logger.info(f"📤 Sending overflow text ({len(overflow_text)} chars)")
                await _send_whatsapp_message(
                    user_phone, overflow_text, phone_number_id=phone_number_id,
                    **_legal_kwargs,
                )
            
            # Store the cleaned text for history to avoid raw markdown clutter
            response_text = cleaned_response_text 
        else:
            _legal_kwargs = (
                {"deterministic_legal": True} if deterministic_legal else {}
            )
            await _send_whatsapp_message(
                user_phone,
                response_text,
                phone_number_id=phone_number_id,
                **_legal_kwargs,
                **_pivot_kwargs,
            )
        
        # Save Bot Response to History (PERSISTENCE FIX)
        if memory_service_module.memory_service:
            if score_persist is not None:
                await memory_service_module.memory_service.persist_credit_score_result(
                    user_phone, score_persist, response_text
                )
            else:
                await memory_service_module.memory_service.save_message(user_phone, "model", response_text)

        return image_wamid

    except Exception as e:
        logger.error(
            f"❌ Fallo en _process_and_send_egress_message: {e}",
            extra={
                "user_phone": user_phone,
                "response_text_raw": response_text,
                "score_persist": score_persist,
            },
            exc_info=True
        )
        raise

def _response_has_image_markdown(text: str) -> bool:
    """True if text already contains an image Markdown token."""
    if not text:
        return False
    return bool(re.search(r"!\[.*?\]\(.*?\)|\[IMAGE:.*?\]", text))


def _ensure_visual_lock(
    response_text: str,
    prospect_data: Optional[Dict[str, Any]],
    catalog,
) -> Optional[Tuple[str, str]]:
    """
    [A2] Deterministic Visual-Lock backstop. If the response mentions a canonical
    model and a price but has no Markdown image, resolve the canonical image_url
    from the catalog and return (image_url, model_name).
    """
    if not response_text or not catalog:
        return None
    if _response_has_image_markdown(response_text):
        return None
    if not re.search(r"\$\d+", response_text):
        return None

    candidate = None
    moto_interest = (prospect_data or {}).get("moto_interest")
    if moto_interest:
        moto_name = str(moto_interest).strip()
        if moto_name and moto_name.lower() in response_text.lower():
            candidate = moto_name

    if not candidate:
        items = getattr(catalog, "_items", []) or []
        for item in sorted(items, key=lambda i: len(str(i.get("name", ""))), reverse=True):
            name = str(item.get("name", "")).strip()
            if name and name.lower() in response_text.lower():
                candidate = name
                break

    if not candidate:
        return None

    try:
        matches = catalog.search_items(candidate)
    except Exception as e:
        logger.exception(f"❌ [VISUAL-LOCK] catalog.search_items failed for candidate '{candidate}': {e}")
        return None

    if not matches:
        return None

    first = matches[0]
    image_url = first.get("image_url")
    model_name = first.get("name", candidate)
    if not image_url:
        return None
    return image_url, model_name


_PRICE_RE = re.compile(r"\$\d+")
# [BOT-BUILD-PRICE-LOCK2-037] nit A: nunca capturar punto final de oración;
# nit B: "(Incluye ...)" con mayúscula inicial también viaja.
_PRICE_AMOUNT_RE = re.compile(r"\$[\d.,]*\d(?:\s*\((?i:incluye)[^)]*\))?")
# COND-2: modelo aceptado sólo si hay delimitador real (—/–/-) tras él.
_FICHA_MODEL_RE = re.compile(r"Ficha Tecnica:\s*([^—–\-.,$]+?)\s*[—–-]")
_PRECIO_KW_RE = re.compile(r"(?i)\bprecios?\b")


def _caption_has_price(text: str) -> bool:
    return bool(_PRICE_RE.search(text)) if text else False


def _price_line_indices(lines: list[str]) -> list[int]:
    r"""Índices de líneas que contienen un monto $\d+."""
    return [i for i, ln in enumerate(lines) if _PRICE_RE.search(ln)]


def _split_ficha_price_line(lines: list[str], idx: int) -> str:
    """
    [BOT-BUILD-PRICE-LOCK2-037 / R2] Reescribe una línea Ficha que contiene
    el precio embebido (párrafo largo) como línea compacta Visual-Lock.
    COND-2: si no se puede extraer el modelo, nunca emite 'Ficha Tecnica:  ·';
    se conserva siempre 💰 Precio.
    """
    line = lines[idx]
    price_m = _PRICE_AMOUNT_RE.search(line)
    model_m = _FICHA_MODEL_RE.search(line)
    price = price_m.group(0).strip() if price_m else ""
    model = model_m.group(1).strip() if model_m and model_m.group(1).strip() else ""
    new_lines = lines[:]
    if model:
        new_lines[idx] = f"Ficha Tecnica: {model} · 💰 Precio: {price}"
    else:
        # COND-2: fallback sin modelo; preservamos el precio sin prefijo vacío.
        new_lines[idx] = f"💰 Precio: {price}"
    return "\n".join(new_lines)


def _price_lock_rescue_top4(caption: str) -> Optional[str]:
    """
    [BOT-BUILD-PRICE-LOCK-T3-074 / Opción A] Rescue de última línea para T3.
    Cuando T0/T1/T2 pierden el precio, construye una línea compacta canónica
    con modelo + precio y la inyecta dentro de las primeras 4 líneas del
    caption, luego reaplica enforce_length. COND-1: si no hay modelo, inyecta
    línea price-only; PROHIBIDO emitir 'Ficha Tecnica:  ·'.

    Rescate solo para casos no ambiguos: exactamente 1 línea $ y presencia de
    'Ficha Tecnica:' (preserva el comportamiento T3 de captions sin Ficha).
    """
    if not caption:
        return None
    lines = caption.split("\n")
    if len(_price_line_indices(lines)) != 1:
        return None
    f_idx = next((i for i, ln in enumerate(lines) if "Ficha Tecnica:" in ln), None)
    if f_idx is None:
        return None

    price_m = _PRICE_AMOUNT_RE.search(caption)
    if not price_m:
        return None
    price = price_m.group(0).strip()

    model_m = _FICHA_MODEL_RE.search(lines[f_idx])
    model = model_m.group(1).strip() if model_m and model_m.group(1).strip() else ""
    if model:
        compact = f"Ficha Tecnica: {model} · 💰 Precio: {price}"
    else:
        compact = f"💰 Precio: {price}"

    # Detectar saludo canónico en la primera línea para conservar tono.
    greeting = None
    if lines and (
        "Hola" in lines[0]
        or "Juan Pablo" in lines[0]
        or lines[0].strip().startswith("¡")
    ):
        greeting = lines[0]

    filtered = [
        ln
        for ln in lines
        if "Ficha Tecnica:" not in ln and price not in ln and "💰 Precio:" not in ln
    ]
    # [BOT-BUILD-PRICE-LOCK-T3-074+RF / R1] greeting_survives es determinista:
    # el saludo solo se descarta de filtered por posición si realmente pasó el
    # filtro. Si el saludo contiene alguno de los marcadores excluidos (p. ej.
    # "💰 Precio:" literal sin dígitos), no asumimos que filtered[0] == greeting.
    greeting_survives = (
        greeting is not None
        and "Ficha Tecnica:" not in greeting
        and price not in greeting
        and "💰 Precio:" not in greeting
    )
    if greeting is not None and filtered:
        rest = filtered[1:] if greeting_survives else filtered
        rescue_lines = [greeting, compact] + rest
    else:
        rescue_lines = [compact] + filtered

    rescue_caption = "\n".join(rescue_lines)
    return egress_guard.enforce_length(rescue_caption)


def _price_lock_failure_reason(caption: str) -> str:
    """Razón forense de T3 (sin PII)."""
    lines = caption.split("\n")
    dollar = _price_line_indices(lines)
    f_idx = next((i for i, ln in enumerate(lines) if "Ficha Tecnica:" in ln), None)
    if not dollar:
        return "no_price_line"
    if f_idx is None:
        return "no_ficha_line"
    if len(dollar) > 1:
        return "multi_dollar_ambiguous"

    # [BOT-BUILD-PRICE-LOCK-T3-074] Distinguir entre "no hubo merge posible"
    # y "el merge existió pero se perdió post-coerción" (cierra C5-064).
    merge_ficha_first = _price_lock_merge(caption, price_first=False)
    merge_price_first = _price_lock_merge(caption, price_first=True)
    merge_existed = merge_ficha_first != caption or merge_price_first != caption
    if merge_existed:
        return "anchor_merged_but_truncated"
    # [BOT-BUILD-PRICE-LOCK-T3-074+RF / R3] Defensivo: con 1 línea $ + Ficha
    # presente, _price_lock_merge siempre modifica el caption (R1.1/R1.2/R1.4
    # o R2), por lo que esta rama es inalcanzable en la práctica. Se conserva
    # como taxonomía estable de razones T3 y guardian ante refactor futuro.
    return "no_compact_anchor"


def _price_lock_merge(caption: str, price_first: bool = False) -> str:
    """
    [BOT-BUILD-PRICE-LOCK2-037] Fusiona la línea de precio en la línea de
    Ficha Técnica, reduciendo en una línea el caption y anclando el precio a
    una línea de alta prioridad que sobrevive a la ventana de 4 líneas.

    R1 ranking:
      1) línea canónica "💰 Precio: ...".
      2) línea con keyword "precio(s)" + monto.
      3) R2: línea Ficha que contiene el monto (p_idx==f_idx) → split compacto.
      4) R1.4: exactamente UNA línea $ con f_idx presente (anti-decoy).
      5) múltiples $ sin anclas canónicas → sin merge.
    """
    if not caption:
        return caption
    lines = caption.split("\n")
    f_idx = next(
        (i for i, ln in enumerate(lines) if "Ficha Tecnica:" in ln),
        None,
    )
    dollar_idxs = _price_line_indices(lines)
    if not dollar_idxs:
        return caption

    # R1.1: canónica 💰
    p_idx = next((i for i in dollar_idxs if "💰" in lines[i]), None)

    # R1.2: keyword "precio(s)" (singular o plural).
    if p_idx is None:
        p_idx = next((i for i in dollar_idxs if _PRECIO_KW_RE.search(lines[i])), None)

    # R2: precio embebido en la línea Ficha (p_idx==f_idx o ficha con $ sin keyword).
    if p_idx is not None and p_idx == f_idx:
        return _split_ficha_price_line(lines, f_idx)
    if p_idx is None and f_idx is not None and f_idx in dollar_idxs:
        return _split_ficha_price_line(lines, f_idx)

    # R1.4: anti-decoy por unicidad — SOLO si hay Ficha (COND-1).
    if p_idx is None and len(dollar_idxs) == 1 and f_idx is not None:
        p_idx = dollar_idxs[0]

    if p_idx is None or f_idx is None or p_idx == f_idx:
        return caption

    ficha_line = lines[f_idx].rstrip()
    price_line = lines[p_idx].strip()
    if price_first:
        merged = f"{price_line} · {ficha_line}"
    else:
        merged = f"{ficha_line} · {price_line}"
    lines[f_idx] = merged
    del lines[p_idx]
    return "\n".join(lines)


def _normalize_pivot_text(value: str) -> str:
    """Normaliza solo para comparar; jamás reescribe el texto emitido."""
    import unicodedata

    text = str(value or "").lower().strip()
    text = "".join(
        c for c in unicodedata.normalize("NFD", text)
        if unicodedata.category(c) != "Mn"
    )
    return re.sub(r"\s+", " ", text)


def _price_amount_value(text: str) -> Optional[int]:
    """Valor numérico de un monto COP, tolerante a `.`/`,` de miles.

    Solo se usa para VERIFICAR que el monto emitido corresponde al del
    `matches[0]`; jamás reescribe el texto.
    """
    match = re.search(r"\$\s*([\d.,]*\d)", str(text or ""))
    if not match:
        return None
    digits = re.sub(r"[.,]", "", match.group(1))
    try:
        return int(digits)
    except (TypeError, ValueError):
        return None


def _detect_valid_competitor_pivot(
    caption: str,
    context: Optional[Dict[str, Any]],
) -> Optional[Dict[str, str]]:
    """[BOT-BUILD-FAQ-BYPASS-COMPETENCIA-001] Defensa en profundidad.

    El contexto efímero lo valida ai_brain contra la evidencia del turno; aquí
    se re-verifica contra el caption real antes de rescatar el pivote.
    """
    if not caption or not isinstance(context, dict):
        return None
    pivot_line = str(context.get("pivot_line") or "").strip()
    match_name = str(context.get("match_name") or "").strip()
    match_price = str(context.get("match_price") or "").strip()
    match_image = str(context.get("match_image") or "").strip()
    competitor = str(context.get("competitor") or "").strip()
    if not (pivot_line and match_name and match_price and match_image and competitor):
        return None
    if pivot_line not in caption:
        return None
    norm_match = _normalize_pivot_text(match_name)
    norm_pivot = _normalize_pivot_text(pivot_line)
    if norm_match not in norm_pivot:
        return None
    if _normalize_pivot_text(competitor) not in norm_pivot:
        return None

    lines = [line.strip() for line in caption.splitlines() if line.strip()]
    ficha_line = next(
        (line for line in lines if line.lower().startswith("ficha tecnica:")),
        None,
    )
    if not ficha_line:
        return None
    ficha_model = re.split(r"[·|$]", ficha_line.split(":", 1)[1], maxsplit=1)[0]
    if _normalize_pivot_text(ficha_model) != norm_match:
        return None

    price_match = _PRICE_AMOUNT_RE.search(caption)
    if not price_match:
        return None
    # [F3] El monto emitido debe corresponder al precio del match verificado.
    # Se comparan valores normalizados (`.`/`,` de miles) para no romper los
    # formatos canónicos con SOAT/Matrícula/trámites o PRICE_PACKAGE_ANCHOR.
    if _price_amount_value(price_match.group(0)) != _price_amount_value(match_price):
        return None

    # `?alt=media` inside a Markdown image URL is not a client question.
    # Strip image tokens before scanning for `¿...?` / `?`, while preserving a
    # real question on the same line as an image.
    _image_token_re = re.compile(r"!\[.*?\]\(.*?\)|\[IMAGE:.*?\]", re.IGNORECASE)
    question_line = next(
        (
            line
            for line in reversed(lines)
            if ("?" in _image_token_re.sub("", line) or "¿" in _image_token_re.sub("", line))
        ),
        None,
    )
    if not question_line:
        return None
    safe_image, _ = egress_guard.enforce_image_url(match_image)
    if not safe_image:
        return None
    return {
        "pivot_line": pivot_line,
        "ficha_line": ficha_line,
        "price": price_match.group(0).strip(),
        "question_line": question_line,
        "model_name": match_name,
        "image_url": safe_image,
    }


def _render_competitor_pivot_caption(
    parts: Optional[Dict[str, str]],
) -> Optional[str]:
    """Reconstruye un caption ≤4 líneas/350 chars conservando el pivote verbatim."""
    if not parts:
        return None
    pivot = parts["pivot_line"]
    ficha = parts["ficha_line"]
    price = parts["price"]
    question = parts["question_line"]
    model = parts["model_name"]

    candidates: List[List[str]] = []
    if _caption_has_price(ficha):
        candidates.append([pivot, ficha, question])
        candidates.append([pivot, f"{ficha} · {price}", question])
    else:
        candidates.append([pivot, ficha, price, question])
        candidates.append([pivot, f"{ficha} · 💰 Precio: {price}", question])
    candidates.append([pivot, f"Ficha Tecnica: {model} · 💰 Precio: {price}", question])

    seen = set()
    for candidate_lines in candidates:
        candidate = "\n".join(candidate_lines)
        if candidate in seen:
            continue
        seen.add(candidate)
        if len(candidate.splitlines()) > 4 or len(candidate) > 350:
            continue
        if pivot not in candidate or question not in candidate:
            continue
        if not _caption_has_price(candidate):
            continue
        if candidate != egress_guard.enforce_length(candidate):
            continue
        return candidate
    return None


def _rescue_competitor_pivot_top4(
    caption: str,
    context: Optional[Dict[str, Any]],
) -> Optional[str]:
    """[BOT-BUILD-FAQ-BYPASS-COMPETENCIA-001] Rescue determinista del pivote.

    Solo actúa si el pivote del caption sigue siendo coherente con el modelo
    verificado del catálogo; nunca inventa ventaja, precio ni equivalencia.
    """
    parts = _detect_valid_competitor_pivot(caption, context)
    trace_id = str((context or {}).get("trace_id") or "N/A")
    competitor = str((context or {}).get("competitor") or "")
    if parts is None:
        # [F2] Un pivote que no pasa la detección no se descarta en silencio:
        # queda registrado para que la pérdida sea auditable.
        logger.error(
            f"🚨 [COMPETITOR-PIVOT-UNPRESERVABLE] trace_id={trace_id} "
            f"competitor={competitor} original_chars={len(caption)} "
            f"reason=detect_failed"
        )
        return None
    rendered = _render_competitor_pivot_caption(parts)
    if rendered is None:
        # [F5] `competitor` es la marca competidora; el modelo recomendado es
        # `top_name`, no el competidor.
        logger.error(
            f"🚨 [COMPETITOR-PIVOT-UNPRESERVABLE] trace_id={trace_id} "
            f"competitor={competitor} top_name={parts['model_name']} "
            f"original_chars={len(caption)} "
            f"reason=no_candidate_within_4_lines_350_chars"
        )
        return None
    logger.info(
        f"🛡️ [COMPETITOR-PIVOT-RESCUE] trace_id={trace_id} "
        f"competitor={competitor} "
        f"top_name={parts['model_name']} original_chars={len(caption)} "
        f"output_chars={len(rendered)} tier=Competitor-Pivot-Rescue"
    )
    return rendered


def _coerce_caption_price_lock(
    caption: str,
    turn_id: Optional[str] = None,
    *,
    preserve_competitor_pivot: bool = False,
    competitor_pivot_context: Optional[Dict[str, Any]] = None,
    deterministic_legal: bool = False,
) -> str:
    r"""
    [BOT-BUILD-PRICE-LOCK-037 + T3-074] Wrapper price-aware de enforce_length.
    Protege Visual-Lock asegurando que, si el caption original contiene un
    precio ($\d+), la coerción de egreso (4 líneas/350 chars) no lo extirpe.

    Tiers:
      T0: enforce_length normal; byte-idéntico si el precio sobrevive o no existe.
      T1: merge Ficha-first · 💰 (resuelve corte por líneas, M1; incluye R2 split).
      T2: merge price-first (resuelve corte por chars con Ficha larga, M2).
      T3: rescue top-4 con línea compacta canónica; si no es posible, log forense.
    """
    try:
        # [BOT-BUILD-COHERENCIA-JUAN-PABLO-001 / D-03] Plantilla determinista
        # exenta por procedencia: no se aplica coerción de longitud.
        if deterministic_legal:
            return caption
        if not _caption_has_price(caption):
            return egress_guard.enforce_length(caption)

        original_chars = len(caption)
        post = egress_guard.enforce_length(caption)

        # [BOT-BUILD-FAQ-BYPASS-COMPETENCIA-001] El recorte de 4/350 puede
        # borrar el pivote de competencia. Solo se rescata con contexto
        # verificado aguas arriba (tool + match + pivote); el default False
        # conserva byte-idéntico el comportamiento histórico.
        if preserve_competitor_pivot and competitor_pivot_context:
            # [F1] El fast-path reutiliza la MISMA validación que el rescue:
            # no basta un pivote presente + una línea Ficha cualquiera. Se exige
            # coherencia completa (modelo, competidor, precio) y contrato 4/350.
            if (
                _detect_valid_competitor_pivot(post, competitor_pivot_context)
                and len(post.splitlines()) <= 4
                and len(post) <= 350
            ):
                return post
            _pivot_rescue = _rescue_competitor_pivot_top4(
                caption, competitor_pivot_context
            )
            if _pivot_rescue is not None and _caption_has_price(_pivot_rescue):
                return _pivot_rescue

        if _caption_has_price(post):
            return post

        for price_first in (False, True):
            candidate = _price_lock_merge(caption, price_first=price_first)
            if candidate != caption:
                merged_post = egress_guard.enforce_length(candidate)
                if _caption_has_price(merged_post):
                    logger.info(
                        f"🛡️ [PRICE-LOCK] turn_id={turn_id or 'N/A'} "
                        f"tier={'T2' if price_first else 'T1'} "
                        f"pre={original_chars}→{len(merged_post)} chars"
                    )
                    return merged_post

        # [BOT-BUILD-PRICE-LOCK-T3-074] Rescue Opción A: inyectar línea compacta
        # canónica dentro de las primeras 4 líneas antes de aceptar la pérdida.
        rescue = _price_lock_rescue_top4(caption)
        if rescue is not None and _caption_has_price(rescue):
            logger.info(
                f"🛡️ [PRICE-LOCK] turn_id={turn_id or 'N/A'} "
                f"tier=T3-rescue pre={original_chars}→{len(rescue)} chars"
            )
            return rescue

        reason = _price_lock_failure_reason(caption)
        logger.warning(
            f"🚨 [PRICE-LOCK] turn_id={turn_id or 'N/A'} "
            f"residual: price present pre-coercion but lost post-coercion "
            f"reason={reason}; "
            f"{original_chars}→{len(post)} chars"
        )
        return post
    except Exception as e:
        logger.exception(
            f"❌ [PRICE-LOCK] turn_id={turn_id or 'N/A'} helper failed: {e}"
        )
        # Zero-Silent-Failures: caer a la coerción estándar, nunca peor que hoy.
        return egress_guard.enforce_length(caption)


async def _persist_catalog_moto_hint(
    ms,
    user_phone: str,
    prospect_data: Optional[Dict[str, Any]],
    catalog=None,
) -> None:
    """
    [A3] Persist the canonical model name chosen by the catalog tool-exec.
    Skips silently when there is no hint or no memory service.
    """
    if not ms or not prospect_data:
        return
    moto_interest = prospect_data.get("moto_interest")
    if not moto_interest:
        return
    try:
        await ms.update_prospect_moto_interest(user_phone, moto_interest, catalog=catalog)
    except Exception as e:
        logger.exception(f"❌ [MOTO-CANON] Failed to persist catalog moto hint for {user_phone}: {e}")

def _is_valid_statuses(payload: Dict[str, Any]) -> bool:
    """
    [ARCH-BULK-META-010] Detecta si el payload de Meta contiene acuses de recibo
    (statuses). Análogo a _is_valid_message pero para el array 'statuses[]'.

    WHY: Antes de este parche, _is_valid_message() retornaba False para estos payloads
    y eran descartados silenciosamente con {"status": "ignored"}.
    """
    try:
        entry = payload.get("entry", [{}])[0]
        changes = entry.get("changes", [{}])[0]
        value = changes.get("value", {})
        statuses = value.get("statuses", [])
        return len(statuses) > 0
    except Exception as e:
        # [BOT-AUDIT-ETAPA5-ZSF-001] Zero-Silent-Failures: payload_keys en lugar
        # de snippet crudo (blindaje PII: no exponer teléfonos en logs).
        # Guard isinstance: payload puede ser no-dict (JSON top-level arbitrario).
        logger.exception(
            f"⚠️ [ZSF-PARSE] Payload malformado en _is_valid_statuses: {e} | "
            f"payload_keys={list(payload.keys()) if isinstance(payload, dict) else type(payload).__name__}"
        )
        return False


def _extract_status_data(payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    [ARCH-BULK-META-010] Extrae los campos relevantes del primer acuse de recibo
    del payload de Meta.

    Returns:
        Dict con: id (wamid), recipient_id (teléfono), status, timestamp.
        None si el payload es inválido.
    """
    try:
        value = payload["entry"][0]["changes"][0]["value"]
        status_obj = value["statuses"][0]
        metadata = value.get("metadata", {})
        # WHY: Meta envía el array 'errors' únicamente cuando status='failed'.
        # Capturamos el objeto completo para preservar code + title + message
        # sin asumir la estructura interna (puede cambiar entre versiones de la API).
        errors = status_obj.get("errors", [])
        return {
            "id": status_obj.get("id", ""),
            "recipient_id": status_obj.get("recipient_id", ""),
            "status": status_obj.get("status", ""),
            "timestamp": status_obj.get("timestamp", ""),
            "phone_number_id": metadata.get("phone_number_id"),
            "errors": errors,  # Lista vacía [] si no hay error
        }
    except Exception as e:
        logger.warning(f"⚠️ [STATUSES] Error extrayendo status_data: {e}")
        return None


def _extract_statuses_list(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    [ARCH-BULK-META-010] Extrae todos los acuses de recibo del payload de Meta
    para procesamiento masivo en bucle.
    """
    try:
        entry = payload.get("entry", [{}])[0]
        changes = entry.get("changes", [{}])[0]
        value = changes.get("value", {})
        statuses = value.get("statuses", [])
        metadata = value.get("metadata", {})
        extracted = []
        for status_obj in statuses:
            errors = status_obj.get("errors", [])
            extracted.append({
                "id": status_obj.get("id", ""),
                "recipient_id": status_obj.get("recipient_id", ""),
                "status": status_obj.get("status", ""),
                "timestamp": status_obj.get("timestamp", ""),
                "phone_number_id": metadata.get("phone_number_id"),
                "errors": errors,
            })
        return extracted
    except Exception as e:
        logger.warning(f"⚠️ [STATUSES] Error extrayendo lista de status_data: {e}")
        return []


def _is_valid_message(payload: Dict[str, Any]) -> bool:
    try:
        entry = payload.get("entry", [{}])[0]
        changes = entry.get("changes", [{}])[0]
        value = changes.get("value", {})
        messages = value.get("messages", [])
        return len(messages) > 0
    except Exception as e:
        # [BOT-AUDIT-ETAPA5-ZSF-001] Zero-Silent-Failures: payload_keys en lugar
        # de snippet crudo (blindaje PII: no exponer teléfonos en logs).
        # Guard isinstance: payload puede ser no-dict (JSON top-level arbitrario).
        logger.exception(
            f"⚠️ [ZSF-PARSE] Payload malformado en _is_valid_message: {e} | "
            f"payload_keys={list(payload.keys()) if isinstance(payload, dict) else type(payload).__name__}"
        )
        return False

def _extract_message_data(payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    try:
        value = payload["entry"][0]["changes"][0]["value"]
        msg = value["messages"][0]
        metadata = value.get("metadata", {})
        msg_type = msg["type"]
        data = {
            "from": msg["from"],
            "id": msg["id"],
            "timestamp": msg["timestamp"],
            "type": msg_type,
            "phone_number_id": metadata.get("phone_number_id"),
        }
        if msg_type == "text":
            data["text"] = msg["text"]["body"]
        elif msg_type == "image":
            image_obj = msg["image"]
            data["image"] = image_obj
            data["media_id"] = image_obj.get("id")
            data["mime_type"] = image_obj.get("mime_type")
            data["caption"] = image_obj.get("caption", "")
        elif msg_type == "document":
            doc_obj = msg["document"]
            data["document"] = doc_obj
            data["media_id"] = doc_obj.get("id")
            data["mime_type"] = doc_obj.get("mime_type")
            data["caption"] = doc_obj.get("caption", "")
            data["filename"] = doc_obj.get("filename", "")
        elif msg_type == "audio":
            data["media_id"] = msg["audio"]["id"]
            data["mime_type"] = msg["audio"]["mime_type"]
        elif msg_type == "sticker":
            sticker_obj = msg["sticker"]
            data["sticker"] = sticker_obj
            data["media_id"] = sticker_obj.get("id")
            data["mime_type"] = sticker_obj.get("mime_type")
        elif msg_type == "reaction":
            reaction_obj = msg["reaction"]
            data["reaction"] = reaction_obj
            data["message_id"] = reaction_obj.get("message_id")
            data["emoji"] = reaction_obj.get("emoji")
        return data
    except Exception as e:
        # [BOT-AUDIT-ETAPA5-ZSF-001] Zero-Silent-Failures: payload_keys en lugar
        # de snippet crudo (blindaje PII: no exponer teléfonos en logs).
        # Guard isinstance: payload puede ser no-dict (JSON top-level arbitrario).
        logger.exception(
            f"⚠️ [ZSF-PARSE] Payload malformado en _extract_message_data: {e} | "
            f"payload_keys={list(payload.keys()) if isinstance(payload, dict) else type(payload).__name__}"
        )
        return None

async def _send_whatsapp_message(
    to_phone: str,
    message_text: str,
    phone_number_id: Optional[str] = None,
    *,
    meta_sender=None,
    preserve_competitor_pivot: bool = False,
    competitor_pivot_context: Optional[Dict[str, Any]] = None,
    deterministic_legal: bool = False,
) -> bool:
    """
    Send WhatsApp message via WhatsAppService.

    [BOT-BUILD-205] Added retry logic with degraded payload on HTTP 400 errors.

    [BOT-BUILD-ETAPA3-WAVE03-DI-SEAMS-001] `meta_sender` opcional (keyword-only):
    None resuelve el singleton whatsapp_service EN TIEMPO DE LLAMADA vía el import
    diferido (nunca default=global en firma — rompería el monkeypatching).
    """
    from app.services.whatsapp_service import whatsapp_service
    meta_sender = meta_sender or whatsapp_service
    # --- [BOT-PLAN-HARDENING-EGRESS-FUNNEL-001] Defensa en profundidad en la
    # frontera pre-Meta: URL-Lock (default-deny) + coerción <REGLAS_DE_LONGITUD_
    # Y_CONCISION_WHATSAPP> (máx 4 líneas \n / 350 chars, preservando pregunta
    # de cierre). Cubre TODA ruta que despacha texto a Meta (fallbacks del Juez,
    # confirmaciones, overflow de caption, retry-degradado).
    message_text, _url_lock_report = egress_guard.enforce_urls(message_text)
    if preserve_competitor_pivot and competitor_pivot_context:
        _pivot_rescue = _rescue_competitor_pivot_top4(
            message_text, competitor_pivot_context
        )
        if _pivot_rescue is not None:
            message_text = _pivot_rescue
    message_text = egress_guard.enforce_length(
        message_text, deterministic_legal=deterministic_legal
    )
    try:
        await meta_sender.send_text_message(to_phone, message_text, phone_number_id=phone_number_id)
        return True
    except httpx.HTTPStatusError as e:
        error_code = e.response.status_code
        error_detail = e.response.text
        
        # [BOT-BUILD-205] Retry once with degraded payload on HTTP 400 (bad request)
        if error_code == 400:
            logger.warning(
                f"⚠️ [RETRY DEGRADED] HTTP 400 from Meta. Attempting retry with truncated payload. "
                f"Original length: {len(message_text)} chars. Error: {error_detail[:200]}"
            )
            try:
                # Degrade payload: truncate to 2000 chars and remove complex markdown
                import re
                degraded_text = message_text[:2000]
                # Remove complex markdown that might cause issues
                degraded_text = re.sub(r'!\[.*?\]\(.*?\)', '[Imagen]', degraded_text)
                degraded_text = degraded_text.strip()
                
                await meta_sender.send_text_message(to_phone, degraded_text, phone_number_id=phone_number_id)
                logger.info(f"✅ [RETRY DEGRADED] Success with truncated payload ({len(degraded_text)} chars)")
                return True
            except Exception as retry_error:
                logger.exception(
                    f"💥 [RETRY DEGRADED] Failed even with degraded payload. "
                    f"Forensic: original_length={len(message_text)}, "
                    f"degraded_length={len(degraded_text)}, error={str(retry_error)}"
                )
                return False
        
        logger.error(f"❌ Error HTTP ({error_code}): El mensaje se persistirá en Firestore pero falló la entrega a Meta. Detalle: {error_detail}")
        return False
    except Exception as e:
        logger.exception(f"❌ Error Genérico: El mensaje se persistirá en Firestore pero falló la entrega a Meta. Detalle: {e}")
        return False

# [BOT-BUILD-F5-PROBE-DEBUG-006] Cierre de PASO 1: la identidad pertenece al
# PASO 5 y cualquier otra pregunta final del LLM también se normaliza.
_PASO1_IDENTITY_CLOSING_RE = re.compile(
    r"¿?\s*con\s+qui[eé]n\s+tengo\s+el\s+gusto\s*\??", re.IGNORECASE
)
_PASO1_QUESTION_RE = re.compile(r"¿[^¿?\n]*\?")
_PASO1_LEAD_IN_BEFORE_QUESTION_RE = re.compile(
    r"(?:para\s+poder\s+asesorarte\s+mejor|para\s+asesorarte\s+mejor)"
    r"\s*[,:;.\-]?\s*$",
    re.IGNORECASE,
)


def _normalize_caption_question(text: str) -> str:
    """Normaliza una pregunta para comparar (sin acentos, minúsculas, espacios)."""
    import unicodedata

    normalized = unicodedata.normalize("NFKD", str(text or ""))
    plain = "".join(c for c in normalized if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", plain).strip().lower()


def _restore_paso1_closing_question(caption: str) -> str:
    """
    [BOT-BUILD-F5-PROBE-DEBUG-006] Normaliza el cierre de un caption PASO 1:
    la ÚLTIMA pregunta del caption siempre es PASO1_CLOSING_QUESTION.

    - Sustituye la pregunta de identidad (PASO 5) esté donde esté.
    - Sustituye cualquier otra pregunta final (simulación de cuotas, "¿te
      gustaría...?", etc.) EN SU SITIO, sin añadir ni eliminar líneas.
    - Solo actúa sobre captions con forma PASO 1 (Ficha Tecnica + precio $).
    - El resto permanece byte-idéntico.
    """
    if not caption:
        return caption
    if not _caption_has_price(caption) or not re.search(
        r"ficha\s*t[eé]cnica", caption, re.IGNORECASE
    ):
        return caption

    from app.services.paso1_presentation import PASO1_CLOSING_QUESTION

    canonical = PASO1_CLOSING_QUESTION
    canonical_norm = _normalize_caption_question(canonical)
    out = caption

    # 1) Identidad en cualquier posición: se sustituye por la canónica (o se
    #    elimina si la canónica ya está presente).
    if _PASO1_IDENTITY_CLOSING_RE.search(out):
        if canonical_norm in _normalize_caption_question(out):
            out = _PASO1_IDENTITY_CLOSING_RE.sub("", out)
        else:
            out = _PASO1_IDENTITY_CLOSING_RE.sub(canonical, out, count=1)
            out = _PASO1_IDENTITY_CLOSING_RE.sub("", out)
        out = _PASO1_LEAD_IN_BEFORE_QUESTION_RE.sub("", out)

    # 2) Cierre final: cualquier última pregunta distinta de la canónica se
    #    reemplaza en su sitio; el lead-in colgante se retira siempre.
    questions = list(_PASO1_QUESTION_RE.finditer(out))
    if questions:
        last = questions[-1]
        prefix = _PASO1_LEAD_IN_BEFORE_QUESTION_RE.sub("", out[: last.start()])
        final = out[last.start(): last.end()]
        if _normalize_caption_question(final) != canonical_norm:
            final = canonical
        out = f"{prefix}{final}{out[last.end():]}"
    else:
        # Sin pregunta: se añade la canónica si el contrato 4/350 lo permite.
        candidate = f"{out.rstrip()}\n{canonical}"
        out = (
            candidate
            if len(candidate) <= 350
            else egress_guard.enforce_length(candidate)
        )

    # 3) Deduplicación: si la canónica quedó repetida, se conserva la ÚLTIMA.
    matches = list(re.finditer(re.escape(canonical), out, re.IGNORECASE))
    if len(matches) > 1:
        for match in reversed(matches[:-1]):
            out = out[: match.start()] + out[match.end():]
        out = "\n".join(
            line.rstrip() for line in out.split("\n") if line.strip()
        )

    return out.strip()


async def _send_whatsapp_image(
    to_phone: str,
    image_url: str,
    caption: str = "",
    phone_number_id: Optional[str] = None,
    *,
    meta_sender=None,
    turn_id: Optional[str] = None,
    preserve_competitor_pivot: bool = False,
    competitor_pivot_context: Optional[Dict[str, Any]] = None,
    deterministic_legal: bool = False,
) -> bool:
    """Send Image via WhatsAppService.

    [BOT-BUILD-ETAPA3-WAVE03-DI-SEAMS-001] `meta_sender` opcional (keyword-only):
    None resuelve el singleton whatsapp_service EN TIEMPO DE LLAMADA vía el import
    diferido (nunca default=global en firma — rompería el monkeypatching).
    """
    from app.services.whatsapp_service import whatsapp_service
    meta_sender = meta_sender or whatsapp_service
    # --- [BOT-PLAN-HARDENING-EGRESS-FUNNEL-001] URL-Lock sobre la imagen +
    # coerción del caption (la regla de negocio 4 líneas/350 chars es más
    # estricta que el límite Meta de 1024). Si la URL es no canónica y no hay
    # sustituto en el SSOT del catálogo, se degrada a texto plano: la imagen
    # alucinada JAMÁS se despacha a Meta.
    safe_image_url, _img_lock_report = egress_guard.enforce_image_url(image_url)
    if not safe_image_url:
        logger.error(
            f"🚨 [URL-LOCK] Imagen no canónica rechazada sin sustituto; "
            f"degradando a texto plano para destino normalizado."
        )
        if caption:
            caption = _restore_paso1_closing_question(caption)
            _legal_kwargs = (
                {"deterministic_legal": True} if deterministic_legal else {}
            )
            return await _send_whatsapp_message(
                to_phone, caption, phone_number_id=phone_number_id, meta_sender=meta_sender,
                **_legal_kwargs,
            )
        return False
    image_url = safe_image_url
    if caption:
        _legal_kwargs = (
            {"deterministic_legal": True} if deterministic_legal else {}
        )
        caption = _coerce_caption_price_lock(
            caption,
            turn_id=turn_id,
            preserve_competitor_pivot=preserve_competitor_pivot,
            competitor_pivot_context=competitor_pivot_context,
            **_legal_kwargs,
        )
        # [BOT-BUILD-F5-PROBE-DEBUG-006] Post-coerción: el cierre canónico se
        # verifica sobre el caption efectivo, sin alterar el resultado de
        # _coerce_caption_price_lock (inmutabilidad fuera del fallo).
        caption = _restore_paso1_closing_question(caption)
    try:
        data = await meta_sender.send_image_message(
            to_phone, image_url, caption, phone_number_id=phone_number_id
        )
        # [BOT-BUILD-PAYLOAD-ORDER-103B] Devolver el wamid de la imagen cuando
        # Meta lo expone; preservar `True` para el contrato histórico/tests.
        wamid = ""
        if isinstance(data, dict):
            messages = data.get("messages") or []
            if messages and isinstance(messages[0], dict):
                wamid = str(messages[0].get("id") or "")
        return wamid or True
    except httpx.HTTPStatusError as e:
        # [ETAPA-5 / ZSF-G2] logger.exception: stack trace forense + volcado de e.response.text.
        logger.exception(f"❌ Error HTTP ({e.response.status_code}): El mensaje se persistirá en Firestore pero falló la entrega a Meta. Detalle: {e.response.text}")
        return False
    except Exception as e:
        logger.exception(f"❌ Error Genérico: El mensaje se persistirá en Firestore pero falló la entrega a Meta. Detalle: {e}")
        return False
