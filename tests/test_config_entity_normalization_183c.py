"""
[BOT-BUILD-BLINDSTUDY-ARGS-FAQ-183-C] Normalización de entidad financiera.

El incidente emitió "Configuration not found for banco_de_bogotá" porque la
normalización anterior reemplazaba espacios ANTES de quitar la tilde.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from app.services.config_service import config_service


@pytest.mark.parametrize(
    "raw",
    [
        "Banco de Bogotá",
        "banco_de_bogotá",
        "BANCO DE BOGOTA",
        "Banco Bogotá",
        "banco bogota",
        "Banco  de   Bogotá",
        "Banco-de-Bogotá",
    ],
)
def test_banco_de_bogota_normalizes_to_banco_bogota(raw: str) -> None:
    assert config_service._normalize_entity_id(raw) == "banco_bogota"


@pytest.mark.parametrize(
    "raw",
    ["Brilla de Gases", "brilla_de_gases", "Brilla", "brilla", "BRILLA DE GASES"],
)
def test_brilla_normalizes_to_brilla(raw: str) -> None:
    assert config_service._normalize_entity_id(raw) == "brilla"


def test_empty_defaults_to_brilla() -> None:
    assert config_service._normalize_entity_id(None) == "brilla"
    assert config_service._normalize_entity_id("") == "brilla"


def test_get_financial_entity_config_resolves_banco_de_bogota() -> None:
    doc = MagicMock()
    doc.exists = True
    doc.to_dict.return_value = {
        "interestRate": 1.91,
        "lifeInsuranceType": "fixed",
        "lifeInsuranceValue": 15000.0,
    }

    inner_collection = MagicMock()
    inner_collection.document.return_value.get.return_value = doc

    outer_document = MagicMock()
    outer_document.collection.return_value = inner_collection

    db = MagicMock()
    db.collection.return_value.document.return_value = outer_document

    with patch.object(config_service, "_db", db):
        result = config_service.get_financial_entity_config("Banco de Bogotá")

    assert result["interestRate"] == 1.91
    inner_collection.document.assert_called_once_with("banco_bogota")
