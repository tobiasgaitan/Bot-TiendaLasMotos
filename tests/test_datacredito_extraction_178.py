"""
[BOT-BUILD-DATACREDITO-EXTRACTION-178] Pines de extracción de Datacrédito.

Causa raíz: `EXTRACTION_SCHEMA.datacredito` solo describía estados positivos.
Una respuesta negativa/desconocimiento ("no se", "no tengo reportes") no
parecía un dato válido, el extractor devolvía vacío y la matriz quedaba
PENDIENTE. La doctrina de mapeo existía en la tool de crédito, no en el
contrato de extracción.

Estos tests fijan:
1. Schema y prompt del extractor con mapeo negativo explícito.
2. Clasificador puro conservador (solo negaciones/desconocimientos).
3. Guard determinista dentro de `_apply_matrix_field_guards`.
4. Persistencia en `_merge_extracted_data` y avance de la matriz.
5. Neutralidad del scoring y no-regresión de los guards existentes.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

from app.services.ai_brain import CerebroIA, EXTRACTION_SCHEMA
from app.services.datacredito_extraction import (
    classify_datacredito_answer,
    is_datacredito_question,
)
from app.services.memory_service import MemoryService
from app.services.scoring_service import ScoringService

CANONICAL_QUESTION = "¿Has tenido reportes en Datacrédito?"


def _datacredito_field() -> dict:
    return EXTRACTION_SCHEMA["properties"]["extracted"]["properties"]["datacredito"]


def _make_json_response(payload: dict):
    response = MagicMock()
    response.text = json.dumps(payload, ensure_ascii=False)
    response.usage_metadata = MagicMock(
        total_token_count=10, prompt_token_count=8, candidates_token_count=2
    )
    return response


def _build_cerebro(response, captured: dict | None = None):
    cerebro = CerebroIA()
    cerebro.client = MagicMock()

    async def _fake_call(func, **kwargs):
        if captured is not None:
            captured.update(kwargs)
        return response

    cerebro._call_gemini_with_retry_async = _fake_call
    return cerebro


# ===========================================================================
# 1. Schema y prompt — contrato de extracción
# ===========================================================================


def test_schema_datacredito_declares_negative_mapping():
    """La descripción debe declarar que una negación/desconocimiento es dato."""
    description = _datacredito_field()["description"]

    for token in (
        "no sé",
        "no se",
        "ni idea",
        "no tengo reportes",
        "sin reportes",
        "sin experiencia",
        "NUNCA dejar vacío",
        "Bias negativo estricto SOLO",
    ):
        assert token.lower() in description.lower(), f"Falta {token!r} en el schema"

    # Trampa de substring: 'No reportado' haría que determine_strategy lo
    # tratara como reportado real.
    assert "no reportado" in description.lower()
    assert "sin reportes" in description.lower()


def test_schema_datacredito_type_and_required_unchanged():
    """El fix es aditivo: STRING y fuera de required."""
    field = _datacredito_field()
    assert field["type"] == "STRING"
    assert "datacredito" not in EXTRACTION_SCHEMA["properties"]["extracted"]["required"]


@pytest.mark.asyncio
async def test_extraction_prompt_contains_datacredito_rule():
    """El prompt del extractor debe portar la regla 5 (NEGATIVE ANSWERS ARE DATA)."""
    captured: dict = {}
    cerebro = _build_cerebro(
        _make_json_response({"summary": "s", "extracted": {}}), captured
    )

    await cerebro.generate_summary(
        "User: no se",
        last_bot_question=CANONICAL_QUESTION,
        session_id="test-178-prompt",
    )

    prompt = str(captured.get("contents", ""))
    assert prompt, "No se capturó el prompt del extractor"
    assert "datacredito (NEGATIVE ANSWERS ARE DATA)" in prompt
    assert "NUNCA lo dejes vacío" in prompt
    assert "Bias negativo estricto SOLO" in prompt


# ===========================================================================
# 2. Clasificador puro — negaciones/desconocimientos
# ===========================================================================


@pytest.mark.parametrize(
    "text,expected",
    [
        ("no se", "No sé"),
        ("no sé", "No sé"),
        ("No sé", "No sé"),
        ("pues no sé", "No sé"),
        ("la verdad no sé", "No sé"),
        ("no sé, la verdad", "No sé"),
        ("ni idea", "No sé"),
        ("no tengo idea", "No sé"),
        ("no recuerdo", "No sé"),
        ("no tengo reportes", "Sin reportes"),
        ("sin reportes", "Sin reportes"),
        ("no he tenido reportes", "Sin reportes"),
        ("no estoy reportado", "Sin reportes"),
        ("no reportado", "Sin reportes"),
        ("estoy limpio", "Sin reportes"),
        ("no", "Sin reportes"),
        ("no tengo reportes en Datacrédito", "Sin reportes"),
        ("nunca he sacado nada", "Sin experiencia"),
        ("no he tenido crédito", "Sin experiencia"),
        ("sin experiencia", "Sin experiencia"),
    ],
)
def test_classify_negative_answers(text, expected):
    assert classify_datacredito_answer(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        "no se preocupe",
        "no sé si me explico",
        "no estoy seguro de que quiero crédito",
        "¿no sé?",
        "quiero una moto",
        "no sé, ¿y la cuota?",
        "no tengo reportes pero quiero una moto",
    ],
)
def test_classify_non_answers_are_conservative(text):
    """Ante duda no se inventa un estado de Datacrédito."""
    assert classify_datacredito_answer(text) is None


@pytest.mark.parametrize("text", ["no reportado", "no estoy reportado", "sin reportes"])
def test_negative_canonical_never_contains_reportado(text):
    """'No reportado' dispararía la ruta Brilla por substring en determine_strategy."""
    result = classify_datacredito_answer(text)
    assert result == "Sin reportes"
    assert "reportado" not in result.lower()


@pytest.mark.parametrize(
    "question,expected",
    [
        (CANONICAL_QUESTION, True),
        ("¿Has tenido reportes?", True),
        ("¿Tienes reportes en Datacrédito?", True),
        ("¿Cuál es tu tipo de vivienda?", False),
        ("¿Tienes plan celular a tu nombre?", False),
        ("", False),
    ],
)
def test_is_datacredito_question(question, expected):
    assert is_datacredito_question(question) is expected


# ===========================================================================
# 3. Guard determinista en generate_summary
# ===========================================================================


@pytest.mark.asyncio
async def test_guard_fills_datacredito_on_no_se_when_llm_returns_empty():
    """Incidente 178: el LLM devuelve vacío y el guard rescata 'no se'."""
    cerebro = _build_cerebro(
        _make_json_response({"summary": "s", "extracted": {"datacredito": ""}})
    )

    result = await cerebro.generate_summary(
        "User: no se",
        last_bot_question=CANONICAL_QUESTION,
        session_id="test-178-guard",
    )

    assert result["extracted"]["datacredito"] == "No sé"


@pytest.mark.asyncio
async def test_guard_survives_llm_timeout():
    """El guard corre fuera del try: un timeout no impide capturar el dato."""
    cerebro = CerebroIA()
    cerebro.client = MagicMock()

    async def _explode(func, **kwargs):
        raise TimeoutError("gemini-timeout")

    cerebro._call_gemini_with_retry_async = _explode

    result = await cerebro.generate_summary(
        "User: no se",
        last_bot_question=CANONICAL_QUESTION,
        session_id="test-178-timeout",
    )

    assert result["extraction_failed"] is True
    assert result["extracted"]["datacredito"] == "No sé"


@pytest.mark.asyncio
async def test_guard_does_not_override_llm_value():
    """Si el extractor ya devolvió un estado positivo, el guard no lo pisa."""
    cerebro = _build_cerebro(
        _make_json_response({"summary": "s", "extracted": {"datacredito": "Al día"}})
    )

    result = await cerebro.generate_summary(
        "User: no se",
        last_bot_question=CANONICAL_QUESTION,
        session_id="test-178-no-override",
    )

    assert result["extracted"]["datacredito"] == "Al día"


@pytest.mark.asyncio
async def test_guard_normalizes_llm_no_reportado_variant():
    """Una variante peligrosa del LLM se canonicaliza a 'Sin reportes'."""
    cerebro = _build_cerebro(
        _make_json_response(
            {"summary": "s", "extracted": {"datacredito": "No reportado"}}
        )
    )

    result = await cerebro.generate_summary(
        "User: no estoy reportado",
        last_bot_question=CANONICAL_QUESTION,
        session_id="test-178-normalize",
    )

    assert result["extracted"]["datacredito"] == "Sin reportes"


@pytest.mark.asyncio
async def test_guard_requires_datacredito_question():
    """Un 'no' a otra pregunta de la matriz no llena Datacrédito."""
    cerebro = _build_cerebro(
        _make_json_response({"summary": "s", "extracted": {}})
    )

    result = await cerebro.generate_summary(
        "User: no",
        last_bot_question="¿Tienes plan celular a tu nombre?",
        session_id="test-178-wrong-question",
    )

    assert not result["extracted"].get("datacredito")


@pytest.mark.asyncio
async def test_guard_ignores_question():
    """Una pregunta del usuario no es una respuesta de Datacrédito."""
    cerebro = _build_cerebro(
        _make_json_response({"summary": "s", "extracted": {}})
    )

    result = await cerebro.generate_summary(
        "User: ¿no sé?",
        last_bot_question=CANONICAL_QUESTION,
        session_id="test-178-question",
    )

    assert not result["extracted"].get("datacredito")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "question,answer,field,expected",
    [
        ("¿Tienes plan celular a tu nombre?", "sí", "plan_celular", "Sí"),
        (
            "¿Cuentas con servicio de gas natural domiciliario?",
            "sí",
            "tiene_gas_natural",
            "Sí",
        ),
        ("¿Cuál es tu tipo de vivienda?", "arriendo", "vivienda", "Arriendo"),
    ],
)
async def test_existing_matrix_guards_still_work(question, answer, field, expected):
    """La rama nueva no debilita los guards sí/no existentes."""
    cerebro = _build_cerebro(
        _make_json_response({"summary": "s", "extracted": {}})
    )

    result = await cerebro.generate_summary(
        f"User: {answer}",
        last_bot_question=question,
        session_id="test-178-regression",
    )

    assert result["extracted"][field] == expected


# ===========================================================================
# 4. Persistencia y matriz
# ===========================================================================


@pytest.mark.parametrize(
    "value", ["No sé", "Sin reportes", "Sin experiencia"]
)
def test_merge_persists_negative_datacredito(value):
    """El merge no descarta negaciones: no son sentinelas de 'sin dato'."""
    merged = MemoryService(db=None)._merge_extracted_data(
        {}, {"datacredito": value}
    )
    assert merged["datacredito"] == value


def test_merge_empty_does_not_overwrite_existing_datacredito():
    """PRESERVE_IF_HISTORIC_VALID sigue intacto."""
    merged = MemoryService(db=None)._merge_extracted_data(
        {"datacredito": "No sé"}, {"datacredito": ""}
    )
    assert "datacredito" not in merged


def test_matrix_advances_with_negative_datacredito():
    """Con los 8 datos, 'No sé' captura la fila y cierra la matriz."""
    current = {
        "ocupacion": "Independiente",
        "gastos_mensuales": "500000",
        "tiene_gas_natural": "No",
        "vivienda": "Familiar",
        "plan_celular": "No",
        "habeas_data_accepted": True,
        "habeas_data_accepted_source": "explicit_user_affirmative",
    }
    merged = MemoryService(db=None)._merge_extracted_data(
        current, {"datacredito": "No sé", "ingresos_mensuales": "3411810"}
    )
    prospect = {**current, **merged}

    checklist = CerebroIA()._build_profiling_checklist(prospect)

    assert 'nombre="Reportes Datacrédito" estado="CAPTURADO"' in checklist
    assert "<siguiente_pendiente>COMPLETO</siguiente_pendiente>" in checklist
    assert 'estado="PENDIENTE"' not in checklist


# ===========================================================================
# 5. Scoring — neutralidad y no-falso-positivo de reportado
# ===========================================================================


def test_no_se_score_is_neutral():
    """'No sé' y 'Sin reportes' valen lo mismo que 'Sin experiencia' (500)."""
    service = ScoringService()
    base = service.calculate_score("Empleado", "Sin experiencia", "3411810", "Sí")

    assert service.calculate_score("Empleado", "No sé", "3411810", "Sí") == base
    assert service.calculate_score("Empleado", "Sin reportes", "3411810", "Sí") == base
    assert service._get_points(service.POINTS_HABIT, "No sé", 500) == 500
    assert service._get_points(service.POINTS_HABIT, "Sin reportes", 500) == 500


def test_no_se_does_not_trigger_reported_strategy():
    """'No sé' no debe activar la ruta Brilla de reportado con gas."""
    service = ScoringService()

    strategy = service.determine_strategy(
        score=800, tiene_gas_natural=True, historial_datacredito="No sé"
    )

    assert strategy["strategy"] == "BANCO"
