"""
[BOT-BUILD-DATACREDITO-EXTRACTION-178] Clasificador puro de respuestas de
Datacrédito.

WHY: el extractor LLM recibe `EXTRACTION_SCHEMA.datacredito` como contrato
estructurado. Una negación coloquial ("no se", "no tengo reportes") no es un
valor ausente: es una respuesta válida que debe persistirse para que la matriz
de perfilamiento avance. Este módulo resuelve el caso canónico sin LLM y sin
dependencias de `ai_brain`, de modo que sea testeable de forma aislada.

Alcance deliberadamente acotado: solo negaciones/desconocimientos. Los estados
positivos ("Al día", "Reportado") los sigue extrayendo el LLM vía schema; así
se minimiza el riesgo de falsos positivos deterministas.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Optional

# Valores canónicos. "No reportado" NUNCA se emite: `determine_strategy` usa
# `"reportado" in h_key` y lo trataría como un reporte real.
DATACREDITO_NO_SE = "No sé"
DATACREDITO_SIN_REPORTES = "Sin reportes"
DATACREDITO_SIN_EXPERIENCIA = "Sin experiencia"

_LEADING_FILLERS = (
    "la verdad es que ",
    "la verdad ",
    "es que ",
    "pues ",
    "bueno ",
    "creo que ",
    "de pronto ",
    "mmm ",
)

_TRAILING_FILLERS = (" la verdad", " pues")

_CONTEXT_SUFFIXES = (
    " en datacredito",
    " en data credito",
    " de datacredito",
    " de data credito",
)

_IGNORANCE = frozenset(
    {
        "no se",
        "no se nada",
        "no se decir",
        "no se que decir",
        "ni idea",
        "no tengo idea",
        "no tengo ni idea",
        "no recuerdo",
        "no me acuerdo",
        "no estoy seguro",
        "no estoy segura",
        "no estoy seguro de eso",
        "no estoy segura de eso",
        "no sabria",
        "no sabria decir",
    }
)

_NO_REPORTS = frozenset(
    {
        "no",
        "no tengo reportes",
        "no tengo reporte",
        "no tengo ningun reporte",
        "no tengo ningun reportes",
        "sin reportes",
        "sin reporte",
        "sin ningun reporte",
        "no he tenido reportes",
        "no he tenido reporte",
        "nunca he tenido reportes",
        "nunca he tenido reporte",
        "no estoy reportado",
        "no estoy reportada",
        "no reportado",
        "no reportada",
        "limpio",
        "limpia",
        "estoy limpio",
        "estoy limpia",
        "sin nada",
        "nada",
        "ninguno",
        "ninguna",
        "no debo nada",
        "no tengo deudas",
        "sin deudas",
    }
)

_SIN_EXPERIENCIA = frozenset(
    {
        "nunca he sacado nada",
        "nunca he sacado credito",
        "no he tenido credito",
        "no he sacado credito",
        "sin experiencia",
        "nunca he tenido credito",
        "no tengo experiencia",
        "no tengo historial",
        "sin historial",
    }
)


def _normalize(text: str) -> str:
    """Minúsculas, sin diacríticos, sin puntuación y con espacios colapsados."""
    decomposed = unicodedata.normalize("NFKD", str(text or ""))
    without_accents = "".join(
        char for char in decomposed if unicodedata.category(char) != "Mn"
    )
    cleaned = re.sub(r"[^a-z0-9\s]", " ", without_accents.lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def is_datacredito_question(question: str) -> bool:
    """True si la última pregunta del bot es de Datacrédito/reportes.

    Se acepta la pregunta canónica ("¿Has tenido reportes en Datacrédito?") y
    paráfrasis cortas que mencionen reportes e historial. No se aceptan
    preguntas de otros campos de la matriz.
    """
    normalized = _normalize(question)
    if "datacredito" in normalized or "data credito" in normalized:
        return True
    return "reportes" in normalized and any(
        token in normalized for token in ("tenido", "tienes", "has", "historial")
    )


def classify_datacredito_answer(text: str) -> Optional[str]:
    """Mapea una respuesta negativa/desconocimiento a un valor canónico.

    Devuelve None si el texto no es una respuesta corta e inequívoca. Es
    deliberadamente conservador: ante duda, el LLM/checklist sigue su curso y
    no se inventa un estado de Datacrédito.
    """
    if not isinstance(text, str):
        return None
    raw = text.strip()
    if not raw or len(raw) > 60:
        return None
    if "?" in raw or "¿" in raw:
        return None

    normalized = _normalize(raw)

    for filler in _LEADING_FILLERS:
        if normalized.startswith(filler):
            normalized = normalized[len(filler):].strip()
            break

    for filler in _TRAILING_FILLERS:
        if normalized.endswith(filler):
            normalized = normalized[: -len(filler)].strip()
            break

    for suffix in _CONTEXT_SUFFIXES:
        if normalized.endswith(suffix):
            normalized = normalized[: -len(suffix)].strip()
            break

    if normalized in _IGNORANCE:
        return DATACREDITO_NO_SE
    if normalized in _SIN_EXPERIENCIA:
        return DATACREDITO_SIN_EXPERIENCIA
    if normalized in _NO_REPORTS:
        return DATACREDITO_SIN_REPORTES
    return None
