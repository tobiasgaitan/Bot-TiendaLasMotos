"""
[BOT-BUILD-BLINDSTUDY-TERM-177] Plazo de crédito solicitado por el usuario.

El estudio ciego debe respetar el plazo pedido (12–72 meses) en lugar de
quemar 24 en el motor y en el copy. Este módulo es puro: no toca Firestore,
no ejecuta herramientas y no depende del LLM. Solo interpreta texto.

Reglas:
  - La autoridad es el último mensaje del usuario. Si el mensaje actual no
    trae plazo, se busca hacia atrás en los mensajes de usuario del historial.
  - "¿y a 36 cuotas?" / "mejor a 48 meses" / "en 12 meses" → 36 / 48 / 12.
  - Un número fuera de 12–72 cae a 24 y se registra `[TERM] default_24`.
  - Precios, montos y frases como "a 36 millones" no son plazos.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Iterable, Optional

logger = logging.getLogger(__name__)

DEFAULT_TERM_MONTHS = 24
MIN_TERM_MONTHS = 12
MAX_TERM_MONTHS = 72

# "a 36 meses", "en 48 cuotas", "plazo de 12 meses", "36 meses".
# El prefijo es opcional para cubrir tanto "a 36 cuotas" como "36 cuotas".
_UNIT_TERM_RE = re.compile(
    r"(?<![\d.,])(?:"
    r"(?:a|en|de|por|para|plazo\s+de|plazo)\s+(?:de\s+)?"
    r")?(\d{1,3})\s*(?:meses?|cuotas?)\b",
    re.IGNORECASE,
)

# "mejor a 36", "y a 48", "en 60". Solo se acepta en mensajes cortos o
# cuando el mensaje ya habla de cuota/plazo/crédito, para no confundir
# edades, cantidades o montos con un plazo.
_BARE_TERM_RE = re.compile(
    r"\b(?:a|en|plazo\s+de|plazo)\s+(?:de\s+)?(\d{1,3})\b"
    r"(?!\s*(?:mil|millones|pesos|cop|colombianos|km|cc)\b)",
    re.IGNORECASE,
)
_TERM_CONTEXT_RE = re.compile(
    r"\b(?:cuotas?|meses?|plazo|financi\w*|cr[eé]dito)\b",
    re.IGNORECASE,
)
_SHORT_BARE_RE = re.compile(
    r"^\s*(?:mejor|y|pero|entonces|ser[ií]a|seria)\s+"
    r"(?:a|en)?\s*(\d{1,3})\s*$",
    re.IGNORECASE,
)


def _message_user_text(message: Any) -> Optional[str]:
    """Extrae el texto solo de mensajes de usuario (dict o Content de Gemini)."""
    if isinstance(message, dict):
        role = message.get("role")
        if role not in (None, "user", "usuario"):
            return None
        return str(message.get("content") or "")

    role = getattr(message, "role", None)
    if role not in (None, "user", "usuario"):
        return None
    parts = getattr(message, "parts", None)
    if parts:
        return "".join(getattr(part, "text", "") or "" for part in parts)
    return str(getattr(message, "content", "") or "")


def _find_raw_term(text: str) -> Optional[int]:
    """Devuelve el último número de plazo explícito del texto, sin validar rango."""
    if not text:
        return None

    matches = [int(match.group(1)) for match in _UNIT_TERM_RE.finditer(text)]
    if matches:
        return matches[-1]

    has_context = bool(_TERM_CONTEXT_RE.search(text)) or len(text.strip()) <= 40
    if has_context:
        matches = [int(match.group(1)) for match in _BARE_TERM_RE.finditer(text)]
        if matches:
            return matches[-1]

        # "mejor 48" / "y 36" / "48" — mensaje dedicado a corregir el plazo.
        short_match = _SHORT_BARE_RE.match(text)
        if short_match:
            return int(short_match.group(1))

    return None


def _normalize(raw: Optional[int], source: str) -> Optional[int]:
    if raw is None:
        return None
    if MIN_TERM_MONTHS <= raw <= MAX_TERM_MONTHS:
        return raw
    logger.warning(
        "[TERM] default_24 requested=%s source=%s reason=out_of_range",
        raw,
        source,
    )
    return DEFAULT_TERM_MONTHS


def has_explicit_term_request(
    text: Any, history: Optional[Iterable[Any]] = None
) -> bool:
    """True si el mensaje actual o un mensaje de usuario previo menciona un plazo."""
    if _find_raw_term(str(text or "")) is not None:
        return True
    for message in reversed(list(history or [])):
        message_text = _message_user_text(message)
        if message_text and _find_raw_term(message_text) is not None:
            return True
    return False


def extract_requested_term(texto: Any, history: Optional[Iterable[Any]] = None) -> int:
    """
    Plazo solicitado por el usuario, siempre en 12–72 (default 24).

    Prioridad:
      1. mensaje actual (`texto`);
      2. mensajes de usuario del historial, del más reciente al más antiguo.
    Si el plazo explícito está fuera de rango, se devuelve 24 y se registra
    `[TERM] default_24`; no se sigue buscando un valor viejo.
    """
    current = _find_raw_term(str(texto or ""))
    normalized = _normalize(current, source="current_message")
    if normalized is not None:
        return normalized

    for message in reversed(list(history or [])):
        text = _message_user_text(message)
        if not text:
            continue
        candidate = _find_raw_term(text)
        normalized = _normalize(candidate, source="history")
        if normalized is not None:
            return normalized

    return DEFAULT_TERM_MONTHS
