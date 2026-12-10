"""
[BOT-BUILD-FIRSTMSG-FALLBACK-103] Canonical PASO 1 presentation builder.

Pure, dependency-free helper shared by the cognitive brain (`ai_brain`) and the
WhatsApp egress router. Keeping it here avoids importing `app.services.ai_brain`
from the router (circular import) and guarantees the exact same caption on every
deterministic path.

Contract (juan_pablo_personality, PASO 1):
  - warm greeting + presentation as Juan Pablo
  - literal `Ficha Tecnica: <modelo>` line
  - price with `$`
  - Markdown image
  - one closing question

The builder never invents data: callers pass the Top Result values resolved from
the catalog. Empty values are omitted, except the greeting and closing question,
which are always present.
"""

from __future__ import annotations

from typing import List

# [BOT-BUILD-PASO1-CLOSING-FIX-001] Cierre canónico del PASO 1: pregunta
# genérica sobre la moto, NUNCA de identidad (la identidad pertenece al PASO 5).
# Única fuente del literal; el choke point de egreso sanea captions del LLM
# contra esta constante.
PASO1_CLOSING_QUESTION = "¿Te interesa esta moto?"


def build_canonical_paso1_caption(
    top_name: str = "",
    top_price: str = "",
    top_image: str = "",
    user_name: str = "",
) -> str:
    """Build the canonical PASO 1 caption from canonical catalog values."""
    parts: List[str] = []
    if user_name and user_name != "desconocido":
        parts.append(f"¡Hola {user_name}! Soy Juan Pablo, asesor de Tienda Las Motos.")
    else:
        parts.append("¡Hola! Soy Juan Pablo, asesor de Tienda Las Motos.")
    if top_name:
        parts.append(f"Ficha Tecnica: {top_name}")
    if top_price:
        parts.append(f"💰 Precio: {top_price}")
    if top_image:
        parts.append(f"![{top_name}]({top_image})")
    parts.append(PASO1_CLOSING_QUESTION)
    return "\n".join(parts)
