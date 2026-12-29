"""
[BOT-BUILD-FRONTERA-WEB-BONO-001] TTL de 5 minutos en SemanticCacheService.

Cobertura:
- Constante de TTL = 300s.
- Hit dentro del TTL, miss y purga al cumplir el TTL (reloj inyectable).
- Entradas reinsertadas tras expirar obtienen timestamp fresco.
- clear() limpia timestamps.
- Integración: search_catalog no sirve precio bonificado vencido tras el TTL.
"""

import os
import sys
from datetime import datetime
from unittest.mock import patch

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.services.catalog_service import CONTRACT_TZ, CatalogService, PRICE_PACKAGE_ANCHOR
from app.services.semantic_cache_service import (
    DEFAULT_CACHE_TTL_SECONDS,
    SemanticCacheService,
)


class FakeClock:
    def __init__(self, start: float = 0.0):
        self.value = start

    def __call__(self) -> float:
        return self.value


def test_default_ttl_es_5_minutos():
    assert DEFAULT_CACHE_TTL_SECONDS == 300.0


def test_cache_hit_dentro_del_ttl_y_miss_al_expirar():
    clock = FakeClock(1000.0)
    cache = SemanticCacheService(now_fn=clock)
    cache.set("tvs sport 100", "respuesta bonificada")

    assert cache.get("tvs sport 100") == ("respuesta bonificada", 1.0)

    clock.value += 299.0
    assert cache.get("tvs sport 100")[0] == "respuesta bonificada"

    clock.value += 1.0  # 300s exactos -> expirada
    assert cache.get("tvs sport 100") == (None, 0.0)
    assert cache._cache == {}
    assert cache._timestamps == {}


def test_cache_fuzzy_tambien_expira():
    clock = FakeClock(0.0)
    cache = SemanticCacheService(now_fn=clock)
    cache.set("tvs sport 100", "respuesta")

    clock.value = 301.0
    assert cache.get("Tvs Sport 100") == (None, 0.0)


def test_cache_reinsertar_tras_expirar_renueva_timestamp():
    clock = FakeClock(0.0)
    cache = SemanticCacheService(now_fn=clock)
    cache.set("tvs sport", "v1")

    clock.value = 400.0
    assert cache.get("tvs sport") == (None, 0.0)

    cache.set("tvs sport", "v2")
    assert cache.get("tvs sport") == ("v2", 1.0)
    assert cache._timestamps["tvs sport"] == 400.0

    clock.value = 700.0
    assert cache.get("tvs sport") == (None, 0.0)


def test_cache_clear_limpia_timestamps():
    clock = FakeClock(0.0)
    cache = SemanticCacheService(now_fn=clock)
    cache.set("tvs sport", "respuesta")
    cache.clear()
    assert cache._cache == {}
    assert cache._timestamps == {}


def test_search_catalog_reevalua_bono_vencido_tras_ttl():
    cache_clock = FakeClock(0.0)
    now_state = {"value": datetime(2026, 12, 29, 12, 0, 0, tzinfo=CONTRACT_TZ)}

    svc = CatalogService()
    svc._cache_service = SemanticCacheService(now_fn=cache_clock)
    item = {
        "id": "tvs_sport",
        "name": "TVS Sport",
        "price": 5_000_000,
        "category": "trabajo",
        "image_url": "https://example.com/sport.jpg",
        "search_tokens": ["tvs", "sport"],
        "search_text": "tvs sport",
        "cc": 125,
        "bonusAmount": 250_000,
        "bonusEndDate": "2026-12-29",
    }
    svc._items = [item]
    svc._items_by_id = {item["id"]: item}

    with patch("app.services.config_service.config_service") as mock_cfg, \
         patch.object(CatalogService, "_clock", staticmethod(lambda: now_state["value"])):
        mock_cfg.get_registration_cost.return_value = 0

        first = svc.search_catalog("tvs sport")
        assert "$4.750.000" in first
        assert "[BONO EXCLUSIVO DE CONTADO" in first

        # Dentro del TTL: se sirve la respuesta cacheada.
        cache_clock.value += 299.0
        cached = svc.search_catalog("tvs sport")
        assert cached == first

        # Pasado el TTL y ya en el día siguiente: el bono venció y se recalcula.
        cache_clock.value += 2.0
        now_state["value"] = datetime(2026, 12, 30, 0, 0, 0, tzinfo=CONTRACT_TZ)
        fresh = svc.search_catalog("tvs sport")

    assert fresh != first
    assert f"$5.000.000 {PRICE_PACKAGE_ANCHOR}" in fresh
    assert "[BONO EXCLUSIVO DE CONTADO" not in fresh
