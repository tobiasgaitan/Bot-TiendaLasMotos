"""
[BOT-BUILD-CREDIT-TERM-CONTEXT-182AB] Contexto de crédito del plazo.

Causa raíz del incidente 182: "término fijo a 3 meses" es una respuesta de
perfilamiento (contrato laboral), pero `credit_term` la leía como una solicitud
de plazo de crédito. Estos pines certifican:
  - las frases laborales NO son solicitudes de plazo;
  - las solicitudes reales de crédito siguen detectándose;
  - `extract_requested_term` conserva su contrato de 177 (default 24).
"""

from __future__ import annotations

import pytest

from app.services import credit_term


@pytest.mark.parametrize(
    "text",
    [
        "termino fijo a 3 meses",
        "término fijo a 3 meses",
        "fijo a 3 meses",
        "contrato a 3 meses",
        "a 3 meses de contrato",
        "tengo contrato indefinido de 6 meses",
        "prestación de servicios a 6 meses",
        "prestacion de servicios a 6 meses",
        "obra labor a 3 meses",
        "contrato a plazo fijo de 3 meses",
    ],
)
def test_labor_contract_phrase_is_not_a_credit_term(text):
    # El número existe (177 lo detecta), pero no es un plazo de crédito.
    assert credit_term.has_explicit_term_request(text) is True
    assert credit_term.is_credit_term_request(text) is False


@pytest.mark.parametrize(
    "text,expected",
    [
        ("¿y a 36 cuotas en cuánto queda?", 36),
        ("mejor a 48 meses", 48),
        ("¿y a 36?", 36),
        ("a 72 cuotas", 72),
        ("cuota a 24 meses", 24),
        ("plazo de 60 meses", 60),
        ("quiero financiar a 36 meses", 36),
        ("hazme una simulación a 48 meses", 48),
    ],
)
def test_credit_term_still_detects_real_requests(text, expected):
    assert credit_term.is_credit_term_request(text) is True
    assert credit_term.extract_requested_term(text, []) == expected


def test_extract_177_pins_unchanged():
    """El extractor de 177 conserva sus valores, aunque el intercepto no aplique."""
    assert credit_term.extract_requested_term("en 12 meses", []) == 12
    assert credit_term.extract_requested_term("a 36 millones", []) == 24
    assert credit_term.extract_requested_term("48", []) == 24


def test_term_default_24_unchanged():
    """`extract_requested_term` conserva los pines de 177."""
    assert credit_term.extract_requested_term("término fijo a 3 meses", []) == 24
    assert credit_term.extract_requested_term("a 3 meses", []) == 24
    assert credit_term.extract_requested_term("a 6 meses", []) == 24
    assert credit_term.extract_requested_term("a 84 cuotas", []) == 24


def test_history_term_request_requires_credit_context():
    labor_history = [
        {"role": "user", "content": "mi contrato es a término fijo de 3 meses"}
    ]
    credit_history = [{"role": "user", "content": "mejor a 48 meses"}]

    assert credit_term.is_credit_term_request("sí", labor_history) is False
    assert credit_term.is_credit_term_request("sí", credit_history) is True


def test_current_message_overrides_credit_history():
    """El mensaje actual manda: una frase laboral no hereda el plazo viejo."""
    credit_history = [{"role": "user", "content": "¿y a 36 cuotas?"}]

    assert (
        credit_term.is_credit_term_request("término fijo a 3 meses", credit_history)
        is False
    )
