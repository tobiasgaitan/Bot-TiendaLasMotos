"""
[BOT-BUILD-BLINDSTUDY-ARGS-FAQ-183-A] Paridad con el simulador web.

La simulación PASO 3 usa Brilla de Gases + inicial en pesos sobre el precio
comercial full. Estos pines congelan la aritmética exacta del simulador:
  Brilla + $832.900 → $345.588
  Brilla + $754.900 → $349.028
"""

from __future__ import annotations

from unittest.mock import patch

from app.services.config_service import config_service
from app.services.financial_service import FinancialService

PRECIO_NETO = 7_549_000.0
MATRICULA = 780_000.0

_BRILLA_CONFIG = {
    "fngRate": 0.0,
    "coverageRate": 4.0,
    "lifeInsuranceValue": 15000.0,
    "lifeInsuranceType": "fixed",
    "brillaManagementRate": 5.0,
    "interestRate": 1.91,
}


def _quote(inicial: float, plazo: int = 36) -> dict:
    service = FinancialService()
    with patch.object(config_service, "get_financial_entity_config", return_value=_BRILLA_CONFIG), \
         patch.object(config_service, "get_financial_config", return_value={}), \
         patch.object(config_service, "get_registration_cost", return_value=MATRICULA):
        return service.calculate_payment(
            precio=PRECIO_NETO,
            inicial=inicial,
            plazo_meses=plazo,
            entidad="Brilla de Gases",
            moto_cc=110,
            category="motos",
        )


class TestWebParity183:
    def test_brilla_with_full_price_10_percent(self) -> None:
        result = _quote(832_900.0)
        assert result["cuota_mensual"] == 345_588.0
        assert result.get("config_missing") is not True

    def test_brilla_with_net_price_10_percent(self) -> None:
        result = _quote(754_900.0)
        assert result["cuota_mensual"] == 349_028.0

    def test_bot_incident_zero_initial_is_different(self) -> None:
        """El $362.957 del incidente NO es la cuota correcta de Brilla con inicial."""
        result = _quote(0.0)
        assert result["cuota_mensual"] != 362_957.0
        assert result["cuota_mensual"] == 382_321.0

    def test_known_entity_without_config_is_fail_closed(self) -> None:
        """183-C: una entidad conocida sin config NO cotiza con 2.5%/0.1126%."""
        service = FinancialService()
        with patch.object(config_service, "get_financial_entity_config", return_value={}), \
             patch.object(config_service, "get_financial_config", return_value={}), \
             patch.object(config_service, "get_registration_cost", return_value=MATRICULA):
            result = service.calculate_payment(
                precio=PRECIO_NETO,
                inicial=832_900.0,
                plazo_meses=36,
                entidad="Banco de Bogotá",
            )
        assert result["config_missing"] is True
        assert result["cuota_mensual"] == 0.0
