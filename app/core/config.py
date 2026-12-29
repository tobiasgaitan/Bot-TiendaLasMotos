"""
Application configuration using direct os.getenv for Cloud Run compatibility.
Includes both WhatsApp and Google Cloud Platform configuration.
"""

import math
import os
from typing import Optional
from dotenv import load_dotenv

# Note: load_dotenv() is now called inside Settings.__init__ to preserve GCP environment precedence


def _env_float(
    name: str,
    default: float,
    *,
    min_value: float = 0.0,
    max_value: float = 60.0,
) -> float:
    """
    [BOT-BUILD-PASO1-CLOSING-FIX-001] Lee un float de entorno con fail-closed
    a default: rechaza vacío, no numérico, inf/nan y valores fuera de rango
    (un `inf` en un timeout/settle anularía el fail-open del gate).
    """
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError):
        print(f"⚠️ [CONFIG] {name} inválido ({raw!r}); usando default {default:g}")
        return default
    if not math.isfinite(value) or value < min_value or value > max_value:
        print(
            f"⚠️ [CONFIG] {name} no finito o fuera de rango ({raw!r}); "
            f"usando default {default:g}"
        )
        return default
    return value


def _env_int(
    name: str,
    default: int,
    *,
    min_value: int = 1,
    max_value: int = 10_000,
) -> int:
    """[BOT-BUILD-PASO1-CLOSING-FIX-001] Int de entorno acotado con default seguro."""
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        print(f"⚠️ [CONFIG] {name} inválido ({raw!r}); usando default {default}")
        return default
    if value < min_value or value > max_value:
        print(
            f"⚠️ [CONFIG] {name} fuera de rango ({raw!r}); usando default {default}"
        )
        return default
    return value


_ENV_TRUE_VALUES = frozenset({"1", "true", "yes", "si", "sí", "on", "enabled", "activo"})
_ENV_FALSE_VALUES = frozenset({"0", "false", "no", "off", "disabled", "inactivo"})


def _env_bool_fail_safe(name: str, default: bool) -> bool:
    """[BOT-BUILD-FRONTERA-WEB-CONSENT-001] Bool de entorno fail-safe.

    Ausente, vacío o no reconocido => `default` (nunca apaga un gate activo
    por accidente). Solo valores explícitamente reconocidos cambian el default.
    """
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    normalized = str(raw).strip().lower()
    if normalized in _ENV_TRUE_VALUES:
        return True
    if normalized in _ENV_FALSE_VALUES:
        return False
    print(
        f"⚠️ [CONFIG] {name} inválido ({raw!r}); usando default fail-safe {default}"
    )
    return default


class Settings:
    """
    Application settings loaded directly from environment variables using os.getenv.
    
    This approach ensures maximum compatibility with Cloud Run and other deployment environments.
    Includes both WhatsApp API configuration and Google Cloud Platform settings.
    """
    
    def __init__(self):
        """Initialize settings by reading environment variables."""
        # Read the environment variable MIN_CATALOG_ITEMS first, before load_dotenv() runs.
        # This guarantees GCP environment variables take precedence over local .env.
        gcp_min_catalog_items = os.getenv("MIN_CATALOG_ITEMS")
        
        # Load local environment variables from .env if present
        load_dotenv()
        
        # Google Cloud Platform Configuration
        self.gcp_project_id: str = os.getenv("GOOGLE_CLOUD_PROJECT", "tiendalasmotos")
        self.secret_name: str = os.getenv("FIREBASE_SECRET_NAME", "FIREBASE_CREDENTIALS")
        self.storage_bucket: str = os.getenv("STORAGE_BUCKET", "tiendalasmotos-documents")
        self.firestore_collection: str = os.getenv("FIRESTORE_COLLECTION", "prospectos")
        
        # Admin API Key from Secret Manager
        self.admin_api_key: str = os.getenv("ADMIN_API_KEY")
        if self.admin_api_key:
            self.admin_api_key = self.admin_api_key.strip()
        
        # WhatsApp Configuration - CRITICAL for message sending
        self.whatsapp_token: str = os.getenv("WHATSAPP_TOKEN")
        if self.whatsapp_token:
            self.whatsapp_token = self.whatsapp_token.strip()
            
        self.phone_number_id: str = os.getenv("PHONE_NUMBER_ID")
        if self.phone_number_id:
            self.phone_number_id = self.phone_number_id.strip()
            
        self.webhook_verify_token: str = os.getenv("WEBHOOK_VERIFY_TOKEN")
        if self.webhook_verify_token:
            self.webhook_verify_token = self.webhook_verify_token.strip()
            
        self.whatsapp_app_secret: str = os.getenv("WHATSAPP_APP_SECRET", "***REMOVED***")
        if self.whatsapp_app_secret:
            self.whatsapp_app_secret = self.whatsapp_app_secret.strip()
        
        # Cloud Tasks Configuration (BOT-ARCH-CLOUDTASKS-098)
        # Fallback to local synchronous background tasks if not set (for local dev)
        self.cloud_tasks_queue_path: Optional[str] = os.getenv("CLOUD_TASKS_QUEUE_PATH")
        self.task_processor_url: Optional[str] = os.getenv("TASK_PROCESSOR_URL")
        
        # Durable Webhook Idempotency (RF-1 / BOT-BUILD-REFACTOR-ETAPA1-WAVE2-200)
        # WHY: Kill-switch de rollback para la barrera durable 'processed_webhooks'
        # (Piso 2). Activa por defecto; desactivar SOLO ante regresión certificada.
        self.webhook_idempotency_enabled: bool = os.getenv("WEBHOOK_IDEMPOTENCY_ENABLED", "true").strip().lower() == "true"
        
        # Validate critical settings
        self._validate_config()

        # Server Configuration
        self.port: int = int(os.getenv("PORT", "8080"))

        # Firestore I/O Timeout (BOT-INFRA-33)
        # WHY: Previene el congelamiento del orquestador de webhooks ante degradación de red GCP.
        # El valor de 5s es el umbral de detección: p99 normal de Firestore es <1s.
        # Configurable vía Cloud Run: --set-env-vars='DB_TIMEOUT=10'
        self.db_timeout: int = int(os.getenv("DB_TIMEOUT", "5"))
        if gcp_min_catalog_items is not None:
            self.min_catalog_items = int(gcp_min_catalog_items)
        else:
            # [Incidente H-A · HA-2] Default uniforme "40" en todo contexto: la
            # detección de pytest para degradar el mínimo a 0 fue erradicada.
            # Los tests controlan el valor explícitamente vía monkeypatch/env.
            self.min_catalog_items = int(os.getenv("MIN_CATALOG_ITEMS", "40"))
        
        # WhatsApp API Version Override
        self.whatsapp_api_version: str = os.getenv("WHATSAPP_API_VERSION", "v21.0")

        # [BOT-BUILD-MEDIA-PREUPLOAD-001] Pre-subida de imágenes a la Media API
        # de Meta (payload image.id) con caché L1 en proceso. Default OFF:
        # dark launch que preserva los pines certificados de image.link; se
        # activa por env var en Beta para medir p99 y se voltea el default
        # solo tras certificación. Apagarlo restaura image.link.
        self.media_preupload_enabled: bool = os.getenv("MEDIA_PREUPLOAD_ENABLED", "false").strip().lower() == "true"
        self.media_preupload_budget_s: float = _env_float(
            "MEDIA_PREUPLOAD_BUDGET_S", 6.0, min_value=0.1, max_value=60.0
        )
        self.media_cache_max_entries: int = _env_int(
            "MEDIA_CACHE_MAX_ENTRIES", 512, min_value=1, max_value=10_000
        )
        # Meta expira los media IDs a los 30 días: el TTL de caché nunca los excede.
        self.media_cache_ttl_days: int = _env_int(
            "MEDIA_CACHE_TTL_DAYS", 25, min_value=0, max_value=30
        )

        # [BOT-BUILD-PAYLOAD-ORDER-ACK-GATE-001] Gate por acuse del wamid de la
        # imagen PASO 1 antes del followup PASO 3/4. Kill switch: false restaura
        # el delay fijo de 103B. Timeout conservador (12s) para el primer
        # rollout: F3-1 lo ajusta a 6s tras medir el p99 real en Beta.
        self.payload_order_gate_enabled: bool = os.getenv("PAYLOAD_ORDER_GATE_ENABLED", "true").strip().lower() == "true"
        self.payload_order_gate_timeout_s: float = _env_float(
            "PAYLOAD_ORDER_GATE_TIMEOUT_S", 12.0, min_value=0.0, max_value=60.0
        )
        self.payload_order_gate_poll_interval_s: float = _env_float(
            "PAYLOAD_ORDER_GATE_POLL_INTERVAL_S", 0.5, min_value=0.05, max_value=10.0
        )
        self.payload_order_gate_settle_s: float = _env_float(
            "PAYLOAD_ORDER_GATE_SETTLE_S", 1.0, min_value=0.0, max_value=10.0
        )

        # [BOT-BUILD-FRONTERA-WEB-CONSENT-001] Gate determinista de elegibilidad
        # de campaña saliente (consentimiento Habeas Data verificable).
        # Default SEGURO: True apaga la brecha de envío sin consentimiento.
        # Parseo fail-safe: vacío/inválido resuelve al default (no apaga el gate).
        # ROLLBACK AUTORIZADO Y DOCUMENTADO: solo ante regresión certificada,
        # setear CAMPAIGN_CONSENT_GATE_ENABLED=false (o 0/off) en Cloud Run y
        # redeploy; restaurar a true al cerrar el incidente. Prohibido usar
        # consent_required=False en el flujo normal.
        self.campaign_consent_gate_enabled: bool = _env_bool_fail_safe(
            "CAMPAIGN_CONSENT_GATE_ENABLED", True
        )
        # Hook de edad (D2): APAGADO en v1. El campo `edad` no existe en ningún
        # prospecto; activarlo exige ticket de producto que defina la fuente.
        self.campaign_age_gate_enabled: bool = _env_bool_fail_safe(
            "CAMPAIGN_AGE_GATE_ENABLED", False
        )
        
        # Langfuse Observability Configuration
        # WHY: Optional variables — app boots normally without them.
        # Langfuse client in ai_brain.py checks LANGFUSE_AVAILABLE before activating.
        self.langfuse_public_key: Optional[str] = os.getenv("LANGFUSE_PUBLIC_KEY")
        self.langfuse_secret_key: Optional[str] = os.getenv("LANGFUSE_SECRET_KEY")
        self.langfuse_host: str = os.getenv("LANGFUSE_HOST", "https://cloud.langfuse.com")
        
        # Log configuration status (DO NOT log actual tokens)
        self._log_config_status()
    
    def _validate_config(self) -> None:
        """Ensure critical configuration variables are present and secure."""
        critical_vars = {
            "WHATSAPP_TOKEN": self.whatsapp_token,
            "PHONE_NUMBER_ID": self.phone_number_id,
            "ADMIN_API_KEY": self.admin_api_key,
            "WEBHOOK_VERIFY_TOKEN": self.webhook_verify_token
        }
        
        for name, value in critical_vars.items():
            if not value or value in ["moto_master_2026", "motos2026"]:
                raise RuntimeError(f"❌ CRITICAL CONFIGURATION ERROR: {name} is missing or insecure.")

    def _log_config_status(self) -> None:
        """Log configuration status without exposing sensitive values."""
        print("=" * 60)
        print("🔧 CONFIGURATION LOADED")
        print("=" * 60)
        
        # Google Cloud Platform
        print(f"GCP Project ID: {self.gcp_project_id}")
        print(f"Secret Name: {self.secret_name}")
        print(f"Storage Bucket: {self.storage_bucket}")
        
        # WhatsApp Configuration
        print(f"Webhook Verify Token: {'✅ SET' if self.webhook_verify_token else '❌ MISSING'}")
        print(f"WhatsApp Token: {'✅ FOUND' if self.whatsapp_token else '❌ MISSING'}")
        print(f"Phone Number ID: {'✅ FOUND' if self.phone_number_id else '❌ MISSING'}")
        print(f"WhatsApp App Secret: {'✅ SET' if self.whatsapp_app_secret else '❌ MISSING'}")
        print(f"WhatsApp API Version: {self.whatsapp_api_version}")
        
        # Server
        print(f"Port: {self.port}")
        print(f"Admin API Key: {'✅ SECURE' if self.admin_api_key != 'moto_master_2026' else '⚠️ DEFAULT/INSECURE'}")
        
        # Cloud Tasks
        print(f"Cloud Tasks Queue: {'✅ ' + self.cloud_tasks_queue_path if self.cloud_tasks_queue_path else '⚠️ NOT SET (Using local fallback)'}")
        print(f"Task Processor URL: {'✅ ' + self.task_processor_url if self.task_processor_url else '⚠️ NOT SET (Using local fallback)'}")
        print("=" * 60)
        
        # Critical warnings for WhatsApp
        if not self.whatsapp_token:
            print("⚠️  WARNING: WHATSAPP_TOKEN is not set!")
            print("   Set it with: gcloud run services update ... --set-env-vars='WHATSAPP_TOKEN=xxx'")
        
        if not self.phone_number_id:
            print("⚠️  WARNING: PHONE_NUMBER_ID is not set!")
            print("   Set it with: gcloud run services update ... --set-env-vars='PHONE_NUMBER_ID=xxx'")
        
        print()


# Global settings instance
settings = Settings()

VERSION = "9.8.7"
