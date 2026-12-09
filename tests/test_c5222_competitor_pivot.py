"""C5-222: verified competitor pivote wins over greeting/funnel instructions."""
from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from app.services.ai_brain import (
    CerebroIA,
    _render_verified_competitor_pivot,
    _verified_competitor_pivot_match,
)


MATCH_NAME = "VICTORY BOMBER 125 TK"
MATCH_PRICE = "$6.579.000 (incluye SOAT, Matrícula, y tramites)"
MATCH_IMAGE = (
    "https://firebasestorage.googleapis.com/v0/b/tiendalasmotos.appspot.com/o/"
    "products%2F1772860093180_Bomber-125.png?alt=media&token=3c3c0a4d-e632-43ec-a0de-ecfc71ab7e0f"
)

MATCH: dict[str, Any] = {
    "name": MATCH_NAME,
    "price": MATCH_PRICE,
    "formatted_price": MATCH_PRICE,
    "image_url": MATCH_IMAGE,
    "searchBy": ["nkd"],
    "summary": "potencia",
    "features": ["potencia"],
}

CANONICAL_RESPONSE = "\n".join(
    [
        "No manejo la NKD 150 directamente, pero tengo la VICTORY BOMBER 125 TK "
        "que es su equivalente ideal y superior por potencia.",
        f"Ficha Tecnica: {MATCH_NAME}",
        MATCH_PRICE,
        "¿Quieres avanzar con esta moto?",
    ]
)


def _verified(**overrides: Any) -> bool:
    match = {**MATCH, **overrides.pop("match", {})}
    match_name = match.get("name", "")
    kwargs: dict[str, Any] = {
        "query": "NKD 150",
        "is_competitor_query": True,
        "matches": [match],
        "moto_interest": match_name,
        "top_name": match_name,
    }
    kwargs.update(overrides)
    return _verified_competitor_pivot_match(**kwargs) is not None


def test_verified_competitor_pivot_match_nkd_150_searchBy_and_advantage() -> None:
    assert _verified(query="NKD 150")
    assert _verified(query="nkd 150")
    assert _verified(query="Hola, ¿me das información de la nkd 150?")
    assert _verified(query="Es la nkd 150")
    assert _verified(moto_interest=MATCH_NAME, top_name=MATCH_NAME)


def test_verified_competitor_pivot_match_fail_closed() -> None:
    assert not _verified(query="BOXER 150")
    assert not _verified(is_competitor_query=False)
    assert not _verified(matches=[])
    assert not _verified(matches=[{**MATCH, "name": ""}])
    assert not _verified(matches=[{**MATCH, "price": "", "formatted_price": ""}])
    assert not _verified(matches=[{**MATCH, "image_url": "", "imagen_url": ""}])
    assert not _verified(matches=[{**MATCH, "searchBy": []}])
    assert not _verified(matches=[{**MATCH, "summary": "", "features": []}])
    assert not _verified(matches=[{**MATCH, "summary": "Sin descripción", "features": []}])
    assert not _verified(moto_interest="")
    assert not _verified(moto_interest="OTRO MODELO", top_name="OTRO MODELO")
    assert not _verified(top_name="OTRO MODELO")


def test_render_verified_competitor_pivot_rechecks_output_and_advantage_source() -> None:
    rendered = _render_verified_competitor_pivot(
        CANONICAL_RESPONSE,
        query="NKD 150",
        is_competitor_query=True,
        search_catalog_called=True,
        catalog_returned_results=True,
        matches=[MATCH],
        top_name=MATCH_NAME,
        moto_interest=MATCH_NAME,
        require_advantage_source=True,
    )
    assert rendered is not None
    assert rendered["rendered"]
    assert rendered["match_name"] == MATCH_NAME
    assert rendered["match_image"] == MATCH_IMAGE
    assert rendered["advantage"] == "potencia"

    invented = CANONICAL_RESPONSE.replace("por potencia.", "por confort.")
    assert _render_verified_competitor_pivot(
        invented,
        query="NKD 150",
        is_competitor_query=True,
        search_catalog_called=True,
        catalog_returned_results=True,
        matches=[MATCH],
        top_name=MATCH_NAME,
        moto_interest=MATCH_NAME,
        require_advantage_source=True,
    ) is None

    assert _render_verified_competitor_pivot(
        CANONICAL_RESPONSE.replace("por potencia.", "por [Ventaja]."),
        query="NKD 150",
        is_competitor_query=True,
        search_catalog_called=True,
        catalog_returned_results=True,
        matches=[MATCH],
        top_name=MATCH_NAME,
        moto_interest=MATCH_NAME,
        require_advantage_source=True,
    ) is None


class _Part:
    def __init__(self, *, text: str | None = None, function_call: Any = None):
        self.text = text
        self.function_call = function_call


class _Content:
    def __init__(self, parts: list[_Part]):
        self.parts = parts


class _Candidate:
    def __init__(self, parts: list[_Part]):
        self.content = _Content(parts)


class _Response:
    def __init__(self, text: str):
        self.candidates = [_Candidate([_Part(text=text)])]


@pytest.mark.asyncio
@pytest.mark.parametrize("query", ["NKD 150", "nkd 150", "Es la nkd 150"])
@pytest.mark.parametrize("skip_greeting", [False, True])
async def test_force_competitor_pivot_highest_priority_and_no_greeting(
    query: str, skip_greeting: bool
) -> None:
    catalog = MagicMock()
    catalog.search_items.return_value = [MATCH]
    catalog.get_catalog_aliases.return_value = {"nkd": ["nkd"]}

    calls: list[tuple[Any, ...]] = []

    async def mock_gemini(*args: Any, **kwargs: Any) -> _Response:
        calls.append(args)
        return _Response(CANONICAL_RESPONSE)

    cerebro = CerebroIA(catalog_service=catalog)
    cerebro.client = MagicMock()
    prospect_data: dict[str, Any] = {
        "exists": True,
        "nombre": "Mario",
        "habeas_data_accepted": True,
        # First contact pivote must not mutate `skip_greeting`.
        "moto_interest": "",
    }

    with patch.object(cerebro, "_call_gemini_with_retry_async", side_effect=mock_gemini), \
         patch("app.services.ai_brain.LANGFUSE_AVAILABLE", False), \
         patch("app.services.ai_brain.SDK_AVAILABLE", True):
        result = await cerebro._generate_with_retry_async(
            query,
            context="",
            prospect_data=prospect_data,
            history=[],
            skip_greeting=skip_greeting,
        )

    prompts = [str(args[1]) for args in calls if len(args) > 1]
    pivot_prompts = [p for p in prompts if "[SYSTEM: COMPETITOR PIVOTE" in p]
    assert pivot_prompts, prompts
    prompt = pivot_prompts[0]

    assert result == CANONICAL_RESPONSE
    assert result.startswith("No manejo la NKD 150 directamente")
    assert "Hola" not in result
    assert "Juan Pablo" not in result
    assert prospect_data["moto_interest"] == MATCH_NAME
    assert prospect_data["_competitor_pivot_validated"] is True

    # Verified pivote is appended last before `Juan Pablo`, with no conflicting
    # greeting, funnel, CRM anchor, FAQ, PASO1, or `MANDATORY WARMTH` injection.
    pivot_idx = prompt.index("[SYSTEM: COMPETITOR PIVOTE")
    assert prompt.index("Usuario:") < pivot_idx
    assert prompt.rstrip().endswith("Juan Pablo:")
    assert pivot_idx < prompt.rfind("Juan Pablo:")
    assert "MANDATORY WARMTH" not in prompt
    assert "[SYSTEM: STRICT RULE: DO NOT" not in prompt
    assert "CRITICAL IDENTITY" not in prompt
    assert "CRM ANCHOR" not in prompt
    assert "faq_brake" not in prompt
    assert "PASO1" not in prompt
    assert "PASO 1" not in prompt
    assert "<instruccion_de_cierre></instruccion_de_cierre>" in prompt or (
        "<instruccion_de_cierre>\n    </instruccion_de_cierre>" in prompt
        or "<instruccion_de_cierre></instruccion_de_cierre>" in prompt
    ) or "<instruccion_de_cierre>" in prompt
    # `funnel_instruction` was cleared; no `[SYSTEM: ALERT]` or funnel payload.
    assert "[SYSTEM: ALERT" not in prompt
    assert "Falta el método de pago" not in prompt
    assert "¿con quién tengo el gusto?" not in prompt

    # `[Ventaja]` evidence comes only from match.summary / match.features.
    assert "matches[0].summary" in prompt
    assert "matches[0].features" in prompt
    assert MATCH_NAME in prompt
    assert MATCH_PRICE in prompt
    assert MATCH_IMAGE in prompt
    assert "`[Moto_Competencia]` = `NKD 150`" in prompt
    assert "`[Moto_Nuestra]` = `VICTORY BOMBER 125 TK`" in prompt or MATCH_NAME in prompt


@pytest.mark.asyncio
async def test_no_match_canonical_pivot_returns_unknown_reference_not_invented_pivot() -> None:
    catalog = MagicMock()
    catalog.search_items.return_value = []
    catalog.get_catalog_aliases.return_value = {"nkd": ["nkd"]}

    async def mock_gemini(*args: Any, **kwargs: Any) -> _Response:
        return _Response(CANONICAL_RESPONSE)

    cerebro = CerebroIA(catalog_service=catalog)
    cerebro.client = MagicMock()
    with patch.object(cerebro, "_call_gemini_with_retry_async", side_effect=mock_gemini), \
         patch("app.services.ai_brain.LANGFUSE_AVAILABLE", False), \
         patch("app.services.ai_brain.SDK_AVAILABLE", True):
        result = await cerebro._generate_with_retry_async(
            "NKD 150",
            context="",
            prospect_data={},
            history=[],
            skip_greeting=False,
        )

    assert result == "UNKNOWN_REFERENCE"
    assert "VICTORY BOMBER 125 TK" not in result
    assert "potencia" not in result


@pytest.mark.asyncio
async def test_force_competitor_pivot_invalid_advantage_returns_unknown_reference() -> None:
    catalog = MagicMock()
    catalog.search_items.return_value = [MATCH]
    catalog.get_catalog_aliases.return_value = {"nkd": ["nkd"]}

    async def mock_gemini(*args: Any, **kwargs: Any) -> _Response:
        return _Response(CANONICAL_RESPONSE.replace("por potencia.", "por confort."))

    cerebro = CerebroIA(catalog_service=catalog)
    cerebro.client = MagicMock()
    prospect_data: dict[str, Any] = {}
    with patch.object(cerebro, "_call_gemini_with_retry_async", side_effect=mock_gemini), \
         patch("app.services.ai_brain.LANGFUSE_AVAILABLE", False), \
         patch("app.services.ai_brain.SDK_AVAILABLE", True):
        result = await cerebro._generate_with_retry_async(
            "NKD 150",
            context="",
            prospect_data=prospect_data,
            history=[],
            skip_greeting=False,
        )

    assert result == "UNKNOWN_REFERENCE"
    assert prospect_data.get("_competitor_pivot_validated") is not True


@pytest.mark.asyncio
async def test_no_force_competitor_pivot_without_verified_match_or_advantage() -> None:
    for matches in (
        [],
        [{**MATCH, "searchBy": []}],
        [{**MATCH, "summary": "", "features": []}],
        [{**MATCH, "price": "", "formatted_price": ""}],
        [{**MATCH, "image_url": ""}],
    ):
        catalog = MagicMock()
        catalog.search_items.return_value = matches
        catalog.get_catalog_aliases.return_value = {"nkd": ["nkd"]}
        calls: list[str] = []

        async def mock_gemini(*args: Any, **kwargs: Any) -> _Response:
            if len(args) > 1 and isinstance(args[1], str):
                calls.append(args[1])
            return _Response("UNKNOWN_REFERENCE")

        cerebro = CerebroIA(catalog_service=catalog)
        cerebro.client = MagicMock()
        with patch.object(cerebro, "_call_gemini_with_retry_async", side_effect=mock_gemini), \
             patch("app.services.ai_brain.LANGFUSE_AVAILABLE", False), \
             patch("app.services.ai_brain.SDK_AVAILABLE", True):
            await cerebro._generate_with_retry_async(
                "NKD 150",
                context="",
                prospect_data={},
                history=[],
                skip_greeting=False,
            )

        assert calls
        assert not any("[SYSTEM: COMPETITOR PIVOTE" in p for p in calls)


@pytest.mark.asyncio
async def test_no_force_competitor_pivot_when_moto_interest_conflicts() -> None:
    catalog = MagicMock()
    catalog.search_items.return_value = [MATCH]
    catalog.get_catalog_aliases.return_value = {"nkd": ["nkd"]}
    calls: list[str] = []

    async def mock_gemini(*args: Any, **kwargs: Any) -> _Response:
        if len(args) > 1 and isinstance(args[1], str):
            calls.append(args[1])
        return _Response("UNKNOWN_REFERENCE")

    cerebro = CerebroIA(catalog_service=catalog)
    cerebro.client = MagicMock()
    with patch.object(cerebro, "_call_gemini_with_retry_async", side_effect=mock_gemini), \
         patch("app.services.ai_brain.LANGFUSE_AVAILABLE", False), \
         patch("app.services.ai_brain.SDK_AVAILABLE", True):
        await cerebro._generate_with_retry_async(
            "NKD 150",
            context="",
            prospect_data={"moto_interest": "OTRO MODELO", "_catalog_top_name": "OTRO MODELO"},
            history=[],
            skip_greeting=False,
        )

    assert calls
    assert not any("[SYSTEM: COMPETITOR PIVOTE" in p for p in calls)
