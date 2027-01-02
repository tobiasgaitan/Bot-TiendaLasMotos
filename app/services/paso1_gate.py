"""
[BOT-BUILD-PASO1-PRESENTATION-104] Contrato determinista del PASO 1.
=====================================================================

WHY: El incidente de presentación mostraba que un prospecto podía saltar
directo al PASO 2 (cuota ciega + script de Habeas Data) cuando mencionaba
"crédito" en el primer mensaje, sin haber recibido nunca el PASO 1
(saludo cálido + presentación como Juan Pablo + imagen + precio + pregunta
de cierre). El contrato de Variante A exige que el PASO 2 ocurra en el turno
N+1, después de que el usuario responda al PASO 1.

Este módulo es la SSOT pura (sin I/O) de:
  - El predicado del recibo: imagen + precio + moto canónica.
  - La evidencia histórica pre-deploy: mensaje model con precio +
    "Ficha Tecnica" + moto (prospectos que ya vieron el PASO 1 antes del
    deploy y no tienen recibo).
  - La exención legacy: `habeas_data_accepted(_sent)` o nombre+ciudad
    (atestiguan que la conversación ya pasó el PASO 1).
  - El techo de rebotes por teléfono (no perder el lead si el gate insiste).

El recibo (`paso1_delivered_at` + `paso1_delivered_moto`) lo escribe la
infraestructura vía `MemoryService.mark_paso1_delivered`, NUNCA el LLM.
"""

from __future__ import annotations

import logging
import os
import re
import unicodedata
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# Flag de despliegue: activo por defecto (el plan lo valida en staging).
PASO1_GATE_ENABLED_DEFAULT = True
# [BOT-BUILD-FIRSTMSG-FALLBACK-103] Excepción de crédito en primer contacto:
# permite PASO 2 en el mismo turno que el PASO 1 cuando el usuario pide crédito
# explícitamente. Rollback sin redeploy vía Firestore/env.
PASO1_CREDIT_EXCEPTION_ENABLED_DEFAULT = True
# Techo de rebotes: tras N bloqueos del mismo teléfono se degrada a la ruta
# actual (legacy) para no perder el lead.
PASO1_GATE_MAX_BLOCKS_DEFAULT = 3

RECEIPT_AT_FIELD = "paso1_delivered_at"
RECEIPT_MOTO_FIELD = "paso1_delivered_moto"

# Centinela del fallback degradado: nunca califica como PASO 1 canónico.
FALLBACK_SENTINEL = "tuve un inconveniente procesando esa busqueda"
# Marca canónica del PASO 1 (juan_pablo_personality).
CANONICAL_PASO1_MARKER = "juan pablo"
# Keywords de la excepción de crédito del prompt (PASO 1/PASO 2).
CREDIT_EXCEPTION_KEYWORDS = ("financ", "credito", "cuota")

# Imagen: Markdown canónico ![Modelo](URL) o token legacy [IMAGE: URL].
IMAGE_PATTERN = re.compile(r"!\[[^\]]*\]\([^)]+\)|\[IMAGE:\s*https?://[^\]]+\]")
# Precio: cualquier monto con símbolo $ y dígito (incluye $9.969.000).
PRICE_PATTERN = re.compile(r"\$\s*\d")
# Prefijo canónico que el bot SIEMPRE emite en el PASO 1.
FICHA_PATTERN = re.compile(r"ficha\s*t[eé]cnica")
# El link de privacidad del guion legal NO califica como imagen ni como PASO 1.
PRIVACY_TOKEN = "politica-de-privacidad"

_TRUTHY = {"1", "true", "yes", "si", "on", "enabled", "activo"}

# Estado de rebotes en proceso: phone -> {"count": int, "moto": str|None}.
_block_state: Dict[str, Dict[str, Any]] = {}


# ──────────────────────────────────────────────────────────────────────
# Normalización
# ──────────────────────────────────────────────────────────────────────

def strip_accents(text: Any) -> str:
    """Elimina diacríticos para comparaciones accent-insensitive."""
    normalized = unicodedata.normalize("NFKD", str(text))
    return "".join(c for c in normalized if unicodedata.category(c) != "Mn")


def normalize_text(value: Any) -> str:
    """Normaliza texto para comparaciones: sin acentos, minúsculas, espacios."""
    if value is None:
        return ""
    return strip_accents(value).strip().lower()


def normalize_moto(value: Any) -> str:
    """Normaliza un nombre de moto a una clave comparable."""
    normalized = normalize_text(value)
    normalized = re.sub(r"[^a-z0-9]+", " ", normalized)
    return re.sub(r"\s+", " ", normalized).strip()


# ──────────────────────────────────────────────────────────────────────
# [BOT-BUILD-HABEAS-CONSENT-168] Consentimiento explícito
# ──────────────────────────────────────────────────────────────────────

HABEAS_CONSENT_SOURCE = "explicit_user_affirmative"
_HABEAS_NON_CONSENT_TOKENS = (
    "moto",
    "cuota",
    "cuotas",
    "mes",
    "meses",
    "plazo",
    "precio",
    "financ",
    "credito",
    "quiero",
    "necesito",
    "requisito",
    "informacion",
)
_HABEAS_AFFIRMATIVE_RE = re.compile(
    r"^(s[ií]+p?o?|sim[oó]n|aj[aá]+|acepto|autorizo|dale|listos?|o+k+a*y*|okey|"
    r"claro|bueno|va(le)?|venga|perfecto|de una|por supuesto|correcto|seguro|"
    r"de acuerdo|est[aá] bien|[👍✅👌🆗✔☑💯])"
)
_HABEAS_NEGATION_RE = re.compile(
    r"\b(no|nel|nunca|jamas|tampoco|todavia|negativo)\b|[👎❌]"
)


def has_explicit_habeas_acceptance(text: Any) -> bool:
    """
    [BOT-BUILD-HABEAS-CONSENT-168] Aceptación EXPLÍCITA de Habeas Data.

    True solo si el mensaje es una afirmación directa y corta:
      - "Sí", "Acepto", "Dale", "Listo", "Ok", "Claro", "👍", "Bueno, sí".
    False ante:
      - preguntas o cambios de tema/plazo ("¿y a 36 cuotas?"),
      - negaciones ("No", "Nel", "👎"),
      - muros de texto (>60 chars),
      - frases condicionales/ambiguas ("sí, quiero la moto").
    """
    raw = str(text or "").strip()
    if not raw or len(raw) > 60:
        return False
    if "?" in raw or "¿" in raw:
        return False

    normalized = normalize_text(raw)
    if _HABEAS_NEGATION_RE.search(normalized):
        return False
    if any(token in normalized for token in _HABEAS_NON_CONSENT_TOKENS):
        return False

    return bool(_HABEAS_AFFIRMATIVE_RE.match(raw.lower()))


def _coerce_bool(value: Any, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return normalize_text(value) in _TRUTHY
    # Loaders mockeados / valores no escalares: degradar al default (True).
    return default


# ──────────────────────────────────────────────────────────────────────
# Flag de despliegue (config_loader → env → default)
# ──────────────────────────────────────────────────────────────────────

def is_gate_enabled(config_loader: Any = None) -> bool:
    """
    Resuelve PASO1_GATE_ENABLED sin acoplar el gate a un loader concreto.

    Orden: método dedicado del loader → get_config(key, default) → routing
    rules → variable de entorno → default True (plan 104).
    """
    try:
        if config_loader is not None:
            dedicated = getattr(config_loader, "get_paso1_gate_enabled", None)
            if callable(dedicated):
                return _coerce_bool(dedicated(), PASO1_GATE_ENABLED_DEFAULT)
            generic = getattr(config_loader, "get_config", None)
            if callable(generic):
                try:
                    return _coerce_bool(
                        generic("PASO1_GATE_ENABLED", PASO1_GATE_ENABLED_DEFAULT),
                        PASO1_GATE_ENABLED_DEFAULT,
                    )
                except TypeError:
                    return _coerce_bool(
                        generic("PASO1_GATE_ENABLED"), PASO1_GATE_ENABLED_DEFAULT
                    )
            rules_getter = getattr(config_loader, "get_routing_rules", None)
            if callable(rules_getter):
                rules = rules_getter() or {}
                if isinstance(rules, dict) and "paso1_gate_enabled" in rules:
                    return _coerce_bool(
                        rules.get("paso1_gate_enabled"), PASO1_GATE_ENABLED_DEFAULT
                    )
    except Exception:
        logger.exception(
            "❌ [PASO1-GATE] Error resolviendo PASO1_GATE_ENABLED; degradando al default."
        )
    return _coerce_bool(
        os.getenv("PASO1_GATE_ENABLED"), PASO1_GATE_ENABLED_DEFAULT
    )


def get_max_blocks() -> int:
    """Techo de rebotes configurable (default 3)."""
    raw = os.getenv("PASO1_GATE_MAX_BLOCKS")
    if raw is None:
        return PASO1_GATE_MAX_BLOCKS_DEFAULT
    try:
        return max(0, int(str(raw).strip()))
    except (TypeError, ValueError):
        logger.warning(
            f"⚠️ [PASO1-GATE] PASO1_GATE_MAX_BLOCKS inválido ({raw!r}); usando default."
        )
        return PASO1_GATE_MAX_BLOCKS_DEFAULT


def is_credit_exception_enabled(config_loader: Any = None) -> bool:
    """
    [BOT-BUILD-FIRSTMSG-FALLBACK-103] Rollback flag de la excepción de crédito.

    Orden: método dedicado del loader → get_config → routing_rules → env →
    default True. Mantiene el mismo patrón fail-open que `is_gate_enabled`.
    """
    try:
        if config_loader is not None:
            dedicated = getattr(config_loader, "get_paso1_credit_exception_enabled", None)
            if callable(dedicated):
                return _coerce_bool(
                    dedicated(), PASO1_CREDIT_EXCEPTION_ENABLED_DEFAULT
                )
            generic = getattr(config_loader, "get_config", None)
            if callable(generic):
                try:
                    return _coerce_bool(
                        generic(
                            "PASO1_CREDIT_EXCEPTION_ENABLED",
                            PASO1_CREDIT_EXCEPTION_ENABLED_DEFAULT,
                        ),
                        PASO1_CREDIT_EXCEPTION_ENABLED_DEFAULT,
                    )
                except TypeError:
                    return _coerce_bool(
                        generic("PASO1_CREDIT_EXCEPTION_ENABLED"),
                        PASO1_CREDIT_EXCEPTION_ENABLED_DEFAULT,
                    )
            rules_getter = getattr(config_loader, "get_routing_rules", None)
            if callable(rules_getter):
                rules = rules_getter() or {}
                if isinstance(rules, dict) and "paso1_credit_exception_enabled" in rules:
                    return _coerce_bool(
                        rules.get("paso1_credit_exception_enabled"),
                        PASO1_CREDIT_EXCEPTION_ENABLED_DEFAULT,
                    )
    except Exception:
        logger.exception(
            "❌ [PASO1-GATE] Error resolviendo PASO1_CREDIT_EXCEPTION_ENABLED; "
            "degradando al default."
        )
    return _coerce_bool(
        os.getenv("PASO1_CREDIT_EXCEPTION_ENABLED"),
        PASO1_CREDIT_EXCEPTION_ENABLED_DEFAULT,
    )


# ──────────────────────────────────────────────────────────────────────
# Predicados del PASO 1
# ──────────────────────────────────────────────────────────────────────

def has_image(content: Any, image_delivered: bool = False) -> bool:
    """True si el egreso incluyó una imagen real (Markdown/token o envío nativo)."""
    if image_delivered:
        return True
    return bool(IMAGE_PATTERN.search(str(content or "")))


def has_price(content: Any) -> bool:
    """True si el mensaje incluye un precio/cuota con '$' y dígitos."""
    return bool(PRICE_PATTERN.search(str(content or "")))


def mentions_moto(content: Any, moto_interest: Any) -> bool:
    """True si el nombre de la moto aparece en el contenido (normalizado)."""
    moto_key = normalize_moto(moto_interest)
    if not moto_key:
        return False
    return moto_key in normalize_moto(content)


def is_paso1_candidate(
    content: Any,
    moto_interest: Any = "",
    image_delivered: bool = False,
) -> bool:
    """
    Predicado de calificación del PASO 1 (plan 104 + 103):
    imagen + precio + moto canónica + marca 'Juan Pablo', excluyendo el link de
    privacidad y el centinela del fallback degradado.

    El link de privacidad NUNCA cuenta como imagen: un egreso de cuota ciega
    con script de Habeas (`... $450.000 ... politica-de-privacidad`) no
    califica porque no trae imagen de la moto.

    [BOT-BUILD-FIRSTMSG-FALLBACK-103] El fallback "¡Qué pena! ..." + Ficha +
    precio + imagen NO es un PASO 1 canónico: el recibo debe rechazarse.
    """
    text = str(content or "")
    if not text.strip():
        return False
    normalized = normalize_text(text)
    if FALLBACK_SENTINEL in normalized:
        return False
    if CANONICAL_PASO1_MARKER not in normalized:
        return False
    if not has_image(text, image_delivered=image_delivered):
        return False
    if not has_price(text):
        return False
    if PRIVACY_TOKEN in text.lower() and not IMAGE_PATTERN.search(text):
        # Coyuntura defensiva: sin imagen real, el guion legal no es PASO 1.
        return False
    if moto_interest and not mentions_moto(text, moto_interest):
        return False
    return True


def is_canonical_moto(moto_interest: Any, catalog: Any = None) -> bool:
    """
    True si la moto es canónica según el catálogo disponible.

    Réplica tolerante de `_determine_funnel_phase`: si no hay catálogo usable
    (cold-start/mocks) se conserva el comportamiento heredado (no bloquear).
    """
    if not moto_interest or not str(moto_interest).strip():
        return False
    if catalog is None:
        return True
    target = normalize_moto(moto_interest)
    try:
        items = getattr(catalog, "_items", None)
        if isinstance(items, list) and items:
            return any(normalize_moto(item.get("name", "")) == target for item in items)
        getter = getattr(catalog, "get_all_items", None)
        if callable(getter):
            all_items = getter()
            if isinstance(all_items, list) and all_items:
                return any(
                    normalize_moto(item.get("name", "")) == target for item in all_items
                )
        search = getattr(catalog, "search_items", None)
        if callable(search):
            matches = search(moto_interest)
            if isinstance(matches, list) and matches:
                return any(
                    normalize_moto(item.get("name", "")) == target for item in matches
                )
    except Exception:
        logger.exception(
            "❌ [PASO1-GATE] Error validando canonicidad de moto; degradando a no bloqueante."
        )
    return True


def has_receipt(prospect_data: Optional[Dict[str, Any]]) -> bool:
    """True si el documento padre tiene el recibo de entrega del PASO 1."""
    if not prospect_data:
        return False
    return bool(prospect_data.get(RECEIPT_AT_FIELD))


def receipt_matches_moto(prospect_data: Optional[Dict[str, Any]]) -> bool:
    """True solo si el recibo corresponde EXACTAMENTE a la moto_interest actual.

    [BOT-BUILD-E2E-01-002] Comparación normalizada exacta, sin prefijo ni
    subcadena: un recibo de "TVS RAIDER 125" NO satisface a
    "TVS RAIDER 125 RACING" ni viceversa. Sin identidad actual no hay prueba
    positiva de entrega para esa identidad.
    """
    if not prospect_data:
        return False
    receipt = normalize_moto(prospect_data.get(RECEIPT_MOTO_FIELD))
    current = normalize_moto(prospect_data.get("moto_interest"))
    if not receipt:
        # Recibo sin moto: solo es válido si el CRM tampoco tiene moto aún.
        return not current
    if not current:
        return False
    return receipt == current


def has_legacy_exemption(prospect_data: Optional[Dict[str, Any]]) -> bool:
    """
    Exención legacy del plan 104: un prospecto con Habeas Data aceptado/enviado
    o con nombre+ciudad ya pasó el PASO 1 antes del deploy.
    """
    if not prospect_data:
        return False
    if prospect_data.get("habeas_data_accepted") or prospect_data.get(
        "habeas_data_accepted_sent"
    ):
        return True
    return bool(prospect_data.get("nombre")) and bool(prospect_data.get("ciudad"))


def _iter_model_messages(history: Any) -> List[str]:
    """Extrae el contenido de los mensajes 'model'/'assistant' del historial."""
    messages: List[str] = []
    for message in history or []:
        role = None
        content = ""
        if isinstance(message, dict):
            role = message.get("role")
            content = message.get("content") or ""
        else:
            role = getattr(message, "role", None)
            parts = getattr(message, "parts", None)
            if parts:
                content = "".join(getattr(p, "text", "") or "" for p in parts)
            else:
                content = getattr(message, "content", "") or ""
        if role in ("model", "assistant") and str(content).strip():
            messages.append(str(content))
    return messages


def is_paso1_evidence(
    content: Any, moto_interest: Any = ""
) -> bool:
    """
    Evidencia histórica pre-deploy: mensaje model con precio + 'Ficha Tecnica'
    + moto. No exige imagen (el plan 104 solo pide esos tres anclajes).
    """
    text = str(content or "")
    if not text.strip():
        return False
    if not has_price(text):
        return False
    if not FICHA_PATTERN.search(normalize_text(text)):
        return False
    if moto_interest and not mentions_moto(text, moto_interest):
        return False
    return True


def has_historical_evidence(
    prospect_data: Optional[Dict[str, Any]], history: Any
) -> bool:
    """True si el historial contiene un PASO 1 entregado para la moto actual."""
    if not history:
        return False
    moto_interest = (prospect_data or {}).get("moto_interest", "")
    return any(is_paso1_evidence(content, moto_interest) for content in _iter_model_messages(history))


def is_paso1_delivered(
    prospect_data: Optional[Dict[str, Any]],
    history: Any = None,
) -> bool:
    """
    SSOT de "el prospecto ya recibió el PASO 1": recibo vigente, exención
    legacy o evidencia histórica. No evalúa el flag de despliegue.
    """
    if has_legacy_exemption(prospect_data):
        return True
    if has_receipt(prospect_data) and receipt_matches_moto(prospect_data):
        return True
    return has_historical_evidence(prospect_data, history)


def paso1_satisfied(
    prospect_data: Optional[Dict[str, Any]],
    history: Any = None,
    config_loader: Any = None,
) -> bool:
    """True si el contrato de PASO 1 permite avanzar al PASO 2."""
    if not is_gate_enabled(config_loader):
        return True
    return is_paso1_delivered(prospect_data, history)


def is_first_contact_credit_exception(
    prospect_data: Optional[Dict[str, Any]],
    texto: Any = "",
    history: Any = None,
    catalog: Any = None,
) -> bool:
    """
    [BOT-BUILD-FIRSTMSG-FALLBACK-103] Excepción de crédito en primer contacto.

    True cuando:
      - el prospecto aún NO recibió el PASO 1 (sin recibo/evidencia/exención),
      - hay una moto de interés canónica,
      - y la intención crediticia es explícita por `forma_pago` o por el texto
        actual/historial reciente ("financiar", "crédito", "cuotas").

    Es un predicado puro: el flag de despliegue se evalúa en el caller con
    `is_credit_exception_enabled`. No muta estado ni escribe el recibo.
    """
    if not prospect_data:
        return False
    if is_paso1_delivered(prospect_data, history):
        return False

    moto_interest = prospect_data.get("moto_interest")
    if not moto_interest or not is_canonical_moto(moto_interest, catalog):
        return False

    forma_pago = normalize_text(prospect_data.get("forma_pago"))
    if forma_pago == "credito":
        return True

    candidates: List[str] = [str(texto or "")]
    for message in history or []:
        if isinstance(message, dict) and message.get("role") == "user":
            candidates.append(str(message.get("content") or ""))
        elif getattr(message, "role", None) == "user":
            content = getattr(message, "content", "") or ""
            parts = getattr(message, "parts", None)
            if parts:
                content = "".join(getattr(p, "text", "") or "" for p in parts)
            candidates.append(str(content))

    for candidate in candidates:
        normalized = normalize_text(candidate)
        if any(keyword in normalized for keyword in CREDIT_EXCEPTION_KEYWORDS):
            return True
    return False


# ──────────────────────────────────────────────────────────────────────
# Techo de rebotes
# ──────────────────────────────────────────────────────────────────────

def register_block(phone: Any, moto_interest: Any = "") -> tuple:
    """
    Registra un bloqueo del gate para el teléfono y devuelve
    (conteo, degradado). `degradado=True` cuando se superó el techo y el
    gate debe permitir la ruta legacy para no perder el lead.

    Sin teléfono real no se acumula estado: el techo es por lead, no global.
    """
    key = normalize_text(phone)
    if not key or key == "unknown":
        return 0, False
    state = _block_state.setdefault(key, {"count": 0, "moto": None})
    moto_key = normalize_moto(moto_interest) or None
    if state.get("moto") != moto_key:
        # Cambio de moto = nueva oportunidad de presentación.
        state["count"] = 0
        state["moto"] = moto_key
    state["count"] += 1
    count = int(state["count"])
    max_blocks = get_max_blocks()
    return count, count > max_blocks


def get_block_count(phone: Any) -> int:
    """Conteo actual de bloqueos (observabilidad/tests)."""
    return int(_block_state.get(normalize_text(phone) or "unknown", {}).get("count", 0))


def reset_paso1_gate_state() -> None:
    """Limpia el estado en proceso (aislamiento de tests / reinicio)."""
    _block_state.clear()


def clear_phone_state(phone: Any) -> None:
    """Limpia el estado de un teléfono (p. ej. tras marcar el recibo)."""
    _block_state.pop(normalize_text(phone) or "unknown", None)
