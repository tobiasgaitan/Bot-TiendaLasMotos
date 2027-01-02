"""Identidad canónica única de moto para catálogo, CRM, cotización y recibo.

[BOT-BUILD-E2E-01-COHERENCIA-MOTO-001]

Helpers puros (sin I/O) que resuelven una consulta o un nombre de moto a *un*
item del catálogo. La misma resolución se usa en todas las capas para evitar
que una segunda búsqueda en el mismo turno deje `_catalog_top_name` apuntando a
una variante y `moto_interest`/la cotización apuntando a otra.

Reglas:
  - Nombre exacto (normalizado): siempre gana su propia ficha.
  - Consulta ambigua con varias variantes: selección determinista estable por
    cobertura de tokens y mínima variante adicional (desempate por el orden de
    resultados del catálogo, que a su vez es estable en `CatalogService`).
  - Sin coincidencia exacta ni candidatos: None (el caller decide fail-closed).
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, Iterable, List, Optional


def normalize_moto(value: Any) -> str:
    """Normaliza un nombre/consulta de moto a una clave comparable."""
    if value is None:
        return ""
    text = unicodedata.normalize("NFKD", str(value))
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    text = text.lower()
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _tokens(value: Any) -> List[str]:
    key = normalize_moto(value)
    return key.split() if key else []


def iter_catalog_items(catalog: Any) -> List[Dict[str, Any]]:
    """Devuelve todos los items del catálogo si están disponibles en memoria."""
    if catalog is None:
        return []
    items = getattr(catalog, "_items", None)
    if isinstance(items, list) and items:
        return [i for i in items if isinstance(i, dict)]
    getter = getattr(catalog, "get_all_items", None)
    if callable(getter):
        try:
            all_items = getter()
        except Exception:
            all_items = []
        if isinstance(all_items, list) and all_items:
            return [i for i in all_items if isinstance(i, dict)]
    return []


def _exact_from(candidates: Iterable[Any], target: str) -> Optional[Dict[str, Any]]:
    for item in candidates:
        if isinstance(item, dict) and normalize_moto(item.get("name")) == target:
            return item
    return None


def _search_candidates(catalog: Any, query: str) -> List[Dict[str, Any]]:
    search = getattr(catalog, "search_items", None)
    if not callable(search):
        return []
    try:
        raw = search(query)
    except Exception:
        return []
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, dict)]


def resolve_exact_item(
    catalog: Any,
    name: Any,
    *,
    matches: Optional[Iterable[Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Resuelve un nombre EXACTO (normalizado) a su item de catálogo.

    No acepta fuzzy matching: si el nombre no coincide exactamente con un item,
    devuelve None. Eso impide cotizar una variante distinta de la mostrada.
    Prefiere el item enriquecido devuelto por `search_items` (precio comercial
    formateado/raw_price) y solo cae a `_items` si hace falta.
    """
    target = normalize_moto(name)
    if not target:
        return None
    if matches is not None:
        candidates = [m for m in matches if isinstance(m, dict)]
    else:
        candidates = _search_candidates(catalog, str(name))
    hit = _exact_from(candidates, target)
    if hit is not None:
        return hit
    items = iter_catalog_items(catalog)
    if items:
        hit = _exact_from(items, target)
        if hit is not None:
            return hit
    return None


def _rank_key(item: Dict[str, Any], query_norm: str, index: int) -> tuple:
    name_norm = normalize_moto(item.get("name"))
    query_tokens = set(query_norm.split())
    name_tokens = name_norm.split()
    name_token_set = set(name_tokens)
    extra_tokens = abs(len(name_tokens) - len(query_norm.split()))
    covered = len(query_tokens & name_token_set)
    missing = len(query_tokens) - covered
    return (
        0 if name_norm == query_norm else 1,
        0 if (query_norm and query_norm in name_norm) else 1,
        missing,
        extra_tokens,
        index,
    )


def resolve_canonical_item(
    catalog: Any,
    query: Any,
    *,
    matches: Optional[Iterable[Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Resuelve una consulta/nombre a UN item canónico de forma determinista.

    - Si `query` coincide exactamente con un item, ese item gana.
    - Si hay varias variantes candidatas (p. ej. "Raider 125" → "TVS RAIDER 125"
      y "TVS RAIDER 125 RACING"), se elige deterministamente la de menor
      variante adicional (tokens) y, en empate, el orden estable de resultados.
    """
    query_norm = normalize_moto(query)
    if not query_norm:
        return None

    if matches is not None:
        candidates = [m for m in matches if isinstance(m, dict)]
    else:
        candidates = _search_candidates(catalog, str(query))

    hit = _exact_from(candidates, query_norm)
    if hit is not None:
        return hit

    items = iter_catalog_items(catalog)
    if items:
        hit = _exact_from(items, query_norm)
        if hit is not None:
            return hit

    if not candidates and items:
        query_tokens = set(query_norm.split())
        candidates = [
            item
            for item in items
            if query_tokens & set(normalize_moto(item.get("name")).split())
        ]

    if not candidates:
        return None

    ranked = sorted(
        enumerate(candidates),
        key=lambda pair: _rank_key(pair[1], query_norm, pair[0]),
    )
    return ranked[0][1]


def item_display_price(item: Optional[Dict[str, Any]]) -> str:
    """Precio mostrable estable para un item de catálogo (sin config)."""
    if not isinstance(item, dict):
        return ""
    for key in ("formatted_price", "price", "precio"):
        value = item.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def price_amount(value: Any) -> Optional[int]:
    """Extrae el monto entero de un precio formateado ('$8.579.999 ...') o número."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(round(float(value)))
    digits = re.sub(r"[^\d]", "", str(value))
    if not digits:
        return None
    try:
        return int(digits)
    except ValueError:
        return None
