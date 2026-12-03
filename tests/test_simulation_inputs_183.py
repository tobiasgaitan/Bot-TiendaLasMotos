"""
[BOT-BUILD-BLINDSTUDY-ARGS-FAQ-183-A] Resolvedor ÚNICO de la inicial.

Contrato:
  - None/vacío → 10% del precio comercial full.
  - numérico ≥ 0 → se respeta (incluido 0 = "sin inicial").
  - "N%" → porcentaje SOLO sobre el precio comercial.
  - "$832.900" / "832.900" → monto.
  - inválido/negativo/fuera de rango → ValueError (fail-closed).
"""

from __future__ import annotations

import pytest

from app.services.ai_brain import (
    _build_blind_credit_copy,
    _format_initial_phrase,
    resolve_initial_amount,
)

PRECIO_FULL = 8_329_000.0


class TestResolveInitialAmount:
    def test_none_defaults_to_ten_percent_of_full_price(self) -> None:
        assert resolve_initial_amount(None, PRECIO_FULL) == 832_900.0
        assert resolve_initial_amount("", PRECIO_FULL) == 832_900.0
        assert resolve_initial_amount("   ", PRECIO_FULL) == 832_900.0

    def test_explicit_percentage(self) -> None:
        assert resolve_initial_amount("10%", PRECIO_FULL) == 832_900.0
        assert resolve_initial_amount("0%", PRECIO_FULL) == 0.0
        assert resolve_initial_amount("15%", PRECIO_FULL) == 1_249_350.0

    def test_explicit_zero_is_respected(self) -> None:
        assert resolve_initial_amount(0, PRECIO_FULL) == 0.0
        assert resolve_initial_amount("0", PRECIO_FULL) == 0.0

    def test_numeric_amount(self) -> None:
        assert resolve_initial_amount(500_000, PRECIO_FULL) == 500_000.0
        assert resolve_initial_amount(832_900.0, PRECIO_FULL) == 832_900.0

    def test_money_string(self) -> None:
        assert resolve_initial_amount("$832.900", PRECIO_FULL) == 832_900.0
        assert resolve_initial_amount("832.900", PRECIO_FULL) == 832_900.0
        assert resolve_initial_amount("832,900", PRECIO_FULL) == 832_900.0
        assert resolve_initial_amount("$ 832.900", PRECIO_FULL) == 832_900.0
        assert resolve_initial_amount("500000", PRECIO_FULL) == 500_000.0

    @pytest.mark.parametrize("invalid", ["abc", "inicial", "10%%", True])
    def test_invalid_raises(self, invalid) -> None:
        with pytest.raises(ValueError):
            resolve_initial_amount(invalid, PRECIO_FULL)

    @pytest.mark.parametrize("invalid", [-1, "-500000", "150%"])
    def test_negative_or_out_of_range_raises(self, invalid) -> None:
        with pytest.raises(ValueError):
            resolve_initial_amount(invalid, PRECIO_FULL)

    def test_never_returns_percentage_string_for_engine(self) -> None:
        value = resolve_initial_amount("10%", PRECIO_FULL)
        assert isinstance(value, float)
        assert value == 832_900.0


class TestInitialCopy:
    def test_amount_phrase(self) -> None:
        assert _format_initial_phrase(832_900.0) == "$832,900"

    def test_zero_is_sin_inicial(self) -> None:
        assert _format_initial_phrase(0) == "sin inicial"

    def test_blind_copy_uses_amount_not_percentage(self) -> None:
        copy = _build_blind_credit_copy(832_900.0, 345_588.0, 36)
        assert "inicial de $832,900" in copy
        assert "a 36 meses" in copy
        assert "10%" not in copy
        assert "24 meses" not in copy

    def test_blind_copy_zero(self) -> None:
        copy = _build_blind_credit_copy(0, 382_321.0, 36)
        assert "sin inicial" in copy
        assert "$0" not in copy
