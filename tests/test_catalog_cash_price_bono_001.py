"""
[BOT-BUILD-FRONTERA-WEB-BONO-001] Pines de regresión del precio contado bonificado.

Cobertura:
- Vigencia inclusiva en fecha local canónica (América/Bogotá) con reloj inyectable.
- SSOT build_cash_price: contado = (price - bonus vigente) + matrícula + ancla.
- Guarda precio <= 0: rechazo del bono + precio de lista + motivo logueado.
- Idempotencia de _rehydrate_formatted_price / _ensure_formatted_price (no doble descuento).
- raw_price SIN bono (base de crédito) = price + reg_cost.
- price inválido -> build_cash_price retorna None.
- Bonus <= 0 o vencido no descuenta ni se anuncia.
"""

import logging
import os
import sys
from datetime import datetime, timezone
from unittest.mock import patch

import pytest

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.services.catalog_service import (
    CONTRACT_TZ,
    PRICE_PACKAGE_ANCHOR,
    CatalogService,
)

FIXED_DAY = datetime(2026, 12, 29, 12, 0, 0, tzinfo=CONTRACT_TZ)
FUTURE_END = "2027-01-15"


def _item(bonus_amount=250_000, bonus_end=FUTURE_END, price=5_000_000, token="sport"):
    return {
        "id": f"tvs_{token}",
        "name": f"TVS {token.title()}",
        "price": price,
        "category": "trabajo",
        "image_url": f"https://example.com/{token}.jpg",
        "search_tokens": ["tvs", token],
        "search_text": f"tvs {token}",
        "cc": 125,
        "bonusAmount": bonus_amount,
        "bonusEndDate": bonus_end,
    }


def _service_with(items):
    svc = CatalogService()
    svc._items = items
    svc._items_by_id = {i["id"]: i for i in items}
    return svc


@pytest.fixture
def mock_config():
    with patch("app.services.config_service.config_service") as mock_cfg:
        mock_cfg.get_registration_cost.return_value = 0
        yield mock_cfg


# ── Vigencia inclusiva en frontera local ─────────────────────────────────────

def test_vigencia_inclusiva_235959_hora_bogota_activa():
    svc = CatalogService()
    now = datetime(2026, 12, 29, 23, 59, 59, tzinfo=CONTRACT_TZ)
    info = svc._get_active_bonus_info(100_000, "2026-12-29", now=now)
    assert info is not None
    assert info["amount"] == 100_000
    assert info["end_date"] == "2026-12-29"


def test_vigencia_000000_dia_siguiente_bogota_inactiva():
    svc = CatalogService()
    now = datetime(2026, 12, 30, 0, 0, 0, tzinfo=CONTRACT_TZ)
    assert svc._get_active_bonus_info(100_000, "2026-12-29", now=now) is None


def test_vigencia_string_solo_fecha_activa_hasta_fin_del_dia_local():
    svc = CatalogService()
    # 23:59:59.999999 hora Bogotá del día de fin → vigente.
    end_of_day = datetime(2026, 12, 29, 23, 59, 59, 999_999, tzinfo=CONTRACT_TZ)
    assert svc._get_active_bonus_info(100_000, "2026-12-29", now=end_of_day) is not None
    # Mismo instante expresado en UTC (2026-12-30 04:59:59Z) → sigue vigente.
    utc_equiv = datetime(2026, 12, 30, 4, 59, 59, tzinfo=timezone.utc)
    assert svc._get_active_bonus_info(100_000, "2026-12-29", now=utc_equiv) is not None
    # 00:00:00 hora Bogotá del día siguiente = 05:00:00Z → inactivo.
    next_day_utc = datetime(2026, 12, 30, 5, 0, 0, tzinfo=timezone.utc)
    assert svc._get_active_bonus_info(100_000, "2026-12-29", now=next_day_utc) is None


def test_vigencia_datetime_string_inclusiva_por_fecha_local():
    svc = CatalogService()
    now = datetime(2026, 12, 29, 23, 59, 59, tzinfo=CONTRACT_TZ)
    assert svc._get_active_bonus_info(100_000, "2026-12-29T10:00:00", now=now) is not None
    next_day = datetime(2026, 12, 30, 0, 0, 0, tzinfo=CONTRACT_TZ)
    assert svc._get_active_bonus_info(100_000, "2026-12-29T10:00:00", now=next_day) is None


def test_vigencia_bono_vencido_retorna_none():
    svc = CatalogService()
    assert svc._get_active_bonus_info(100_000, "2026-12-28", now=FIXED_DAY) is None


def test_reloj_inyectable_de_clase_controla_la_vigencia():
    active_clock = datetime(2026, 12, 29, 23, 59, 59, tzinfo=CONTRACT_TZ)
    with patch.object(CatalogService, "_clock", staticmethod(lambda: active_clock)):
        svc = CatalogService()
        assert svc._get_active_bonus_info(100_000, "2026-12-29") is not None
    expired_clock = datetime(2026, 12, 30, 0, 0, 0, tzinfo=CONTRACT_TZ)
    with patch.object(CatalogService, "_clock", staticmethod(lambda: expired_clock)):
        svc = CatalogService()
        assert svc._get_active_bonus_info(100_000, "2026-12-29") is None


# ── SSOT build_cash_price ────────────────────────────────────────────────────

def test_build_cash_price_bono_vigente_resta_y_suma_matricula(mock_config):
    mock_config.get_registration_cost.return_value = 780_000
    result = CatalogService.build_cash_price(
        price=5_000_000,
        bonus_amount=250_000,
        bonus_end_date="2026-12-29",
        cc=125,
        category="trabajo",
        now=FIXED_DAY,
    )
    assert result is not None
    assert result["bonus_applied"] is True
    assert result["bonus_amount"] == 250_000
    # (5.000.000 - 250.000) + 780.000 = 5.530.000
    assert result["formatted"] == f"$5.530.000 {PRICE_PACKAGE_ANCHOR}"
    assert result["raw_cash"] == 5_530_000


def test_build_cash_price_sin_bono_delega_en_precio_de_lista(mock_config):
    mock_config.get_registration_cost.return_value = 780_000
    result = CatalogService.build_cash_price(
        price=5_000_000,
        bonus_amount=0,
        bonus_end_date="2026-12-29",
        cc=125,
        category="trabajo",
        now=FIXED_DAY,
    )
    assert result["bonus_applied"] is False
    assert result["bonus_amount"] == 0
    assert result["formatted"] == f"$5.780.000 {PRICE_PACKAGE_ANCHOR}"
    assert result["raw_cash"] == 5_780_000


@pytest.mark.parametrize("price", [None, "5000000", 0, -1, True])
def test_build_cash_price_price_invalido_retorna_none(price, mock_config):
    assert CatalogService.build_cash_price(
        price=price,
        bonus_amount=250_000,
        bonus_end_date="2026-12-29",
        now=FIXED_DAY,
    ) is None


# ── Guarda precio <= 0 ───────────────────────────────────────────────────────

@pytest.mark.parametrize("bonus", [5_000_000, 6_000_000])
def test_bono_rechazado_si_contado_menor_o_igual_cero(bonus, mock_config, caplog):
    caplog.set_level(logging.WARNING)
    result = CatalogService.build_cash_price(
        price=5_000_000,
        bonus_amount=bonus,
        bonus_end_date="2026-12-29",
        cc=125,
        category="trabajo",
        now=FIXED_DAY,
    )
    assert result["bonus_applied"] is False
    assert result["bonus_amount"] == 0
    assert result["formatted"] == f"$5.000.000 {PRICE_PACKAGE_ANCHOR}"
    assert result["raw_cash"] == 5_000_000
    assert "CASH-PRICE-BONUS-REJECTED" in caplog.text
    assert "non_positive_cash_price" in caplog.text


def test_search_items_bono_rechazado_no_anuncia_bono(mock_config, caplog):
    caplog.set_level(logging.WARNING)
    svc = _service_with([_item(bonus_amount=5_000_000, bonus_end="2026-12-29")])
    with patch.object(CatalogService, "_clock", staticmethod(lambda: FIXED_DAY)):
        results = svc.search_items("sport")
    assert len(results) == 1
    item = results[0]
    assert item["price"] == f"$5.000.000 {PRICE_PACKAGE_ANCHOR}"
    assert item["bonusAmount"] == 0
    assert item["bonusEndDate"] is None
    assert "CASH-PRICE-BONUS-REJECTED" in caplog.text


# ── search_items / search_catalog con bono vigente ──────────────────────────

def test_search_items_bono_vigente_descuenta_y_preserva_raw_price(mock_config):
    mock_config.get_registration_cost.return_value = 780_000
    svc = _service_with([_item(bonus_amount=250_000, bonus_end="2026-12-29")])
    with patch.object(CatalogService, "_clock", staticmethod(lambda: FIXED_DAY)):
        results = svc.search_items("sport")
    assert len(results) == 1
    item = results[0]
    # Contado bonificado: (5.000.000 - 250.000) + 780.000
    assert item["price"] == f"$5.530.000 {PRICE_PACKAGE_ANCHOR}"
    assert item["formatted_price"] == item["price"]
    assert item["raw_cash_price"] == 5_530_000
    # Crédito intacto: raw_price = price + reg_cost (SIN bono).
    assert item["raw_price"] == 5_780_000
    assert item["bonusAmount"] == 250_000
    assert item["bonusEndDate"] == "2026-12-29"


def test_search_items_bono_vencido_mantiene_precio_lista(mock_config):
    mock_config.get_registration_cost.return_value = 780_000
    svc = _service_with([_item(bonus_amount=250_000, bonus_end="2026-12-28")])
    with patch.object(CatalogService, "_clock", staticmethod(lambda: FIXED_DAY)):
        results = svc.search_items("sport")
    item = results[0]
    assert item["price"] == f"$5.780.000 {PRICE_PACKAGE_ANCHOR}"
    assert item["raw_price"] == 5_780_000
    assert item["bonusAmount"] == 0
    assert item["bonusEndDate"] is None


def test_search_items_bono_menor_o_igual_cero_no_descuenta(mock_config):
    svc = _service_with([
        _item(bonus_amount=0, bonus_end="2026-12-29", token="zero"),
        _item(bonus_amount=-100, bonus_end="2026-12-29", token="negative"),
    ])
    with patch.object(CatalogService, "_clock", staticmethod(lambda: FIXED_DAY)):
        for token in ("zero", "negative"):
            results = svc.search_items(token)
            assert len(results) == 1
            item = results[0]
            assert item["price"] == f"$5.000.000 {PRICE_PACKAGE_ANCHOR}"
            assert item["bonusAmount"] == 0
            assert item["bonusEndDate"] is None


def test_search_catalog_markdown_expone_contado_bonificado(mock_config):
    svc = _service_with([_item(bonus_amount=250_000, bonus_end="2026-12-29")])
    with patch.object(CatalogService, "_clock", staticmethod(lambda: FIXED_DAY)):
        markdown = svc.search_catalog("sport")
    assert "$4.750.000" in markdown
    assert "[BONO EXCLUSIVO DE CONTADO: $250.000 válido hasta 2026-12-29]" in markdown
    assert "$5.000.000 (incluye" not in markdown


# ── Idempotencia de rehidratación (no doble descuento) ──────────────────────

def test_rehidratacion_idempotente_no_resta_bono_dos_veces(mock_config):
    mock_config.get_registration_cost.return_value = 780_000
    item = {
        "id": "tvs_sport",
        "name": "TVS Sport",
        "price": 5_000_000,
        "cc": 125,
        "category": "trabajo",
        "bonusAmount": 250_000,
        "bonusEndDate": "2026-12-29",
    }
    with patch.object(CatalogService, "_clock", staticmethod(lambda: FIXED_DAY)):
        first = CatalogService._rehydrate_formatted_price(item)
        second = CatalogService._rehydrate_formatted_price(item)
        assert first == second == f"$5.530.000 {PRICE_PACKAGE_ANCHOR}"

        CatalogService._ensure_formatted_price(item)
        once = item["formatted_price"]
        CatalogService._ensure_formatted_price(item)
        twice = item["formatted_price"]
        assert once == twice == f"$5.530.000 {PRICE_PACKAGE_ANCHOR}"
        # El price base numérico permanece inmutable → sin doble descuento.
        assert item["price"] == 5_000_000


def test_rehidratacion_dos_veces_item_legacy_formatted_sin_bono_no_descuenta(mock_config):
    """Fallback legacy (solo formatted_price) no aplica bono aunque haya bonus activo."""
    item = {
        "id": "legacy",
        "name": "Legacy",
        "formatted_price": "$5.000.000",
        "bonusAmount": 250_000,
        "bonusEndDate": "2026-12-29",
    }
    with patch.object(CatalogService, "_clock", staticmethod(lambda: FIXED_DAY)):
        first = CatalogService._rehydrate_formatted_price(item)
        second = CatalogService._rehydrate_formatted_price(item)
    assert first == second == f"$5.000.000 {PRICE_PACKAGE_ANCHOR}"
