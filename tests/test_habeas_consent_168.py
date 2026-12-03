"""
[BOT-BUILD-HABEAS-CONSENT-168] Consentimiento explícito de Habeas Data.

Causa raíz del incidente 2026-12-02 19:15 UTC: el extractor marcó
`habeas_data_accepted=true` cuando el summary decía "no ha confirmado
explícitamente", y el turno avanzó a identidad en PHASE_2. Este ticket exige
afirmación explícita y corta tras el script legal; una pregunta o cambio de
plazo NO es aceptación.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

from app.services.ai_brain import CerebroIA, EXTRACTION_SCHEMA
from app.services.memory_service import MemoryService
from app.services import paso1_gate

PHONE = "+573192564288"
_SCRIPT_LINE = (
    "Bot: Para hacer el estudio formal y validar tu cupo exacto con nuestro "
    "sistema, ¿me autorizas el tratamiento de tus datos? (Política: "
    "https://tiendalasmotos.com/politica-de-privacidad). Solo confírmame con "
    "un 'Sí' o con un emoji de pulgar arriba (👍)."
)
_BOT_QUESTION = (
    "¿me autorizas el tratamiento de tus datos? (Política: "
    "https://tiendalasmotos.com/politica-de-privacidad)."
)
_TERM_QUESTION = "y a 36 cuotas en cuanto quedaria la cuota?"


def _make_json_response(payload: dict):
    response = MagicMock()
    response.text = json.dumps(payload, ensure_ascii=False)
    response.usage_metadata = MagicMock(
        total_token_count=10, prompt_token_count=8, candidates_token_count=2
    )
    return response


def _build_cerebro(response):
    cerebro = CerebroIA()
    cerebro.client = MagicMock()

    async def _fake_call(func, **kwargs):
        return response

    cerebro._call_gemini_with_retry_async = _fake_call
    return cerebro


# ── Helper puro ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Sí", True),
        ("si", True),
        ("Sí, acepto", True),
        ("Acepto", True),
        ("Dale", True),
        ("Listo", True),
        ("Ok", True),
        ("Claro", True),
        ("Bueno, sí", True),
        ("ajá", True),
        ("👍", True),
        ("👍👍", True),
        (_TERM_QUESTION, False),
        ("Sí, pero ¿y la cuota?", False),
        ("Sí, quiero la moto", False),
        ("No, todavía no", False),
        ("Nel", False),
        ("👎", False),
        ("", False),
        (
            "Sí, pero primero quiero saber todos los requisitos del crédito y los plazos",
            False,
        ),
    ],
)
def test_helper_explicit_habeas_acceptance(text, expected):
    assert paso1_gate.has_explicit_habeas_acceptance(text) is expected


# ── Extracción: corrección del falso positivo ────────────────────────────────


@pytest.mark.asyncio
async def test_extraction_overrides_true_on_term_question():
    """El LLM dice true, pero el último mensaje es una pregunta de plazo → false."""
    cerebro = _build_cerebro(
        _make_json_response(
            {"summary": "s", "extracted": {"habeas_data_accepted": True}}
        )
    )
    conversation = f"Bot: ...\n{_SCRIPT_LINE}\nUser: {_TERM_QUESTION}"

    result = await cerebro.generate_summary(
        conversation,
        last_bot_question=_BOT_QUESTION,
        session_id="test-168-term",
    )

    assert result["extracted"]["habeas_data_accepted"] is False
    assert result["extracted"]["habeas_data_accepted_source"] == ""


@pytest.mark.asyncio
async def test_extraction_forces_true_on_explicit_affirmative():
    """El LLM dice false, pero el usuario respondió 'Sí' → true + source."""
    cerebro = _build_cerebro(
        _make_json_response(
            {"summary": "s", "extracted": {"habeas_data_accepted": False}}
        )
    )
    conversation = f"{_SCRIPT_LINE}\nUser: Sí"

    result = await cerebro.generate_summary(
        conversation,
        last_bot_question=_BOT_QUESTION,
        session_id="test-168-affirmative",
    )

    assert result["extracted"]["habeas_data_accepted"] is True
    assert (
        result["extracted"]["habeas_data_accepted_source"]
        == paso1_gate.HABEAS_CONSENT_SOURCE
    )


# ── Fase: solo consentimiento verificado avanza a identidad ──────────────────


def test_phase_requires_verified_consent():
    cerebro = CerebroIA()

    unverified = {"habeas_data_accepted": True}
    assert cerebro._is_habeas_consent_verified(
        unverified, _TERM_QUESTION, []
    ) is False

    verified = {
        "habeas_data_accepted": True,
        "habeas_data_accepted_source": paso1_gate.HABEAS_CONSENT_SOURCE,
    }
    assert cerebro._is_habeas_consent_verified(verified, _TERM_QUESTION, []) is True

    current_affirmative = {"habeas_data_accepted": True}
    assert cerebro._is_habeas_consent_verified(
        current_affirmative, "Sí", []
    ) is True


# ── Merge: no latchea true sin evidencia ─────────────────────────────────────


def test_merge_does_not_latch_true_without_evidence():
    ms = MemoryService(db=MagicMock())
    current = {"habeas_data_accepted": True}

    merged = ms._merge_extracted_data(
        current,
        {"habeas_data_accepted": True},
        last_user_text=_TERM_QUESTION,
    )

    assert merged["habeas_data_accepted"] is False
    assert merged["habeas_data_accepted_source"] == ""


def test_merge_accepts_explicit_affirmative():
    ms = MemoryService(db=MagicMock())
    merged = ms._merge_extracted_data(
        {},
        {"habeas_data_accepted": True},
        last_user_text="Sí",
    )

    assert merged["habeas_data_accepted"] is True
    assert (
        merged["habeas_data_accepted_source"]
        == paso1_gate.HABEAS_CONSENT_SOURCE
    )
    assert merged["habeas_data_accepted_at"]


# ── Schema ───────────────────────────────────────────────────────────────────


def test_schema_requires_explicit_affirmative():
    field = EXTRACTION_SCHEMA["properties"]["extracted"]["properties"][
        "habeas_data_accepted"
    ]
    description = field["description"]
    assert "EXPLÍCITAMENTE" in description
    assert "pregunta" in description
    assert "plazo" in description
    assert "STRICT POSITIVE BIAS" not in description
