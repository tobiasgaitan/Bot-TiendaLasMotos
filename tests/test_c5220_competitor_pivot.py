"""C5-220 regression: verified competitor pivot must not be eaten by PCC."""
from __future__ import annotations

import pytest

from app.services.ai_brain import _validated_competitor_pivot_context
from app.routers.whatsapp import _detect_valid_competitor_pivot, _render_competitor_pivot_caption


MATCH_NAME = "VICTORY BOMBER 125 TK"
MATCH_PRICE = "$6.579.000 (incluye SOAT, Matrícula, y tramites)"
MATCH_IMAGE = (
    "https://firebasestorage.googleapis.com/v0/b/tiendalasmotos.appspot.com/o/"
    "products%2F1772860093180_Bomber-125.png?alt=media&token=3c3c0a4d-e632-43ec-a0de-ecfc71ab7e0f"
)

CANONICAL_RESPONSE = "\n".join(
    [
        "No manejo la NKD 150 directamente, pero tengo la VICTORY BOMBER 125 TK "
        "que es su equivalente ideal y superior por potencia y confort.",
        f"Ficha Tecnica: {MATCH_NAME}",
        MATCH_PRICE,
        "¿Quieres avanzar con esta moto?",
        f"![{MATCH_NAME}]({MATCH_IMAGE})",
    ]
)

MATCH = {
    "name": MATCH_NAME,
    "price": MATCH_PRICE,
    "formatted_price": MATCH_PRICE,
    "image_url": MATCH_IMAGE,
}


def _context(ai_response: str = CANONICAL_RESPONSE) -> dict | None:
    return _validated_competitor_pivot_context(
        ai_response,
        query="NKD 150",
        is_competitor_query=True,
        search_catalog_called=True,
        catalog_returned_results=True,
        matches=[MATCH],
        top_name=MATCH_NAME,
        moto_interest=MATCH_NAME,
    )


def test_competitor_name_in_required_pivot_is_not_hallucinated_catalog():
    """C5-220 test 2: `[Moto_Competencia]` is valid, not a catalog hallucination."""
    from app.services.ai_brain import _render_verified_competitor_pivot

    rendered = _render_verified_competitor_pivot(
        CANONICAL_RESPONSE,
        query="NKD 150",
        is_competitor_query=True,
        search_catalog_called=True,
        catalog_returned_results=True,
        matches=[MATCH],
        top_name=MATCH_NAME,
        moto_interest=MATCH_NAME,
    )
    assert rendered is not None
    ctx = rendered["context"]
    assert ctx["competitor"].lower() == "nkd 150"
    assert ctx["model_name"] == MATCH_NAME
    assert ctx["match_name"] == MATCH_NAME
    assert ctx["match_price"] == MATCH_PRICE
    assert ctx["match_image"] == MATCH_IMAGE
    assert rendered["advantage"] == "potencia y confort"
    assert rendered["rendered"]

    # The raw PCC scan would flag `[Moto_Competencia]`; the verified renderer is
    # explicitly checked first and clears only that false positive.


def test_image_with_alt_media_query_does_not_hijack_question():
    """C5-220 test 18: `?alt=media` inside image cannot become `question_line`."""
    ctx = _context()
    assert ctx is not None
    parts = _detect_valid_competitor_pivot(CANONICAL_RESPONSE, ctx)
    assert parts is not None, parts
    assert parts["question_line"] == "¿Quieres avanzar con esta moto?", parts
    rendered = _render_competitor_pivot_caption(parts)
    assert rendered is not None, parts


@pytest.mark.asyncio
async def test_1_verified_competitor_pivot_bypasses_hallucinated_model_and_pcc_fallback():
    """C5-220 test 1: NKD 150 + match + canonical pivote cannot hit PCC-LOOP-017."""
    from unittest.mock import MagicMock, patch

    from app.services.ai_brain import CerebroIA

    class Part:
        def __init__(self, *, function_call=None, text=None):
            self.function_call = function_call
            self.text = text

    class Content:
        def __init__(self, parts):
            self.parts = parts

    class Candidate:
        def __init__(self, parts):
            self.content = Content(parts)

    class Response:
        def __init__(self, parts):
            self.candidates = [Candidate(parts)]

    function_call = MagicMock()
    function_call.name = "search_catalog"
    function_call.args = {"query": "NKD 150"}

    calls = []

    async def mock_gemini(*args, **kwargs):
        calls.append((args, kwargs))
        if len(calls) == 1:
            return Response([Part(function_call=function_call)])
        return Response([Part(text=CANONICAL_RESPONSE)])

    catalog = MagicMock()
    catalog.search_items.return_value = [MATCH]
    catalog.get_catalog_aliases.return_value = {"nkd": ["nkd"], "trabajo": ["nkd"]}

    cerebro = CerebroIA(catalog_service=catalog)
    cerebro.client = MagicMock()
    prospect_data = {"exists": True, "nombre": "Mario", "habeas_data_accepted": True}

    with patch.object(cerebro, "_call_gemini_with_retry_async", side_effect=mock_gemini), \
         patch("app.services.ai_brain.LANGFUSE_AVAILABLE", False), \
         patch("app.services.ai_brain.SDK_AVAILABLE", True):
        result = await cerebro._generate_with_retry_async(
            "Hola, ¿me das información de la NKD 150?",
            context="",
            prospect_data=prospect_data,
            history=[],
        )

    assert len(calls) == 2, calls  # no 3 retries / PCC-LOOP-017
    assert result == CANONICAL_RESPONSE
    assert "No manejo la NKD 150 directamente" in result
    assert "que es su equivalente ideal y superior por" in result
    assert MATCH_NAME in result
    assert MATCH_PRICE in result
    assert "¡Qué pena! Tuve un inconveniente procesando esa búsqueda" not in result
    assert "⭐ Recomendación TOP" not in result
    assert prospect_data.get("_competitor_pivot_validated") is True
    pivot_ctx = prospect_data.get("_competitor_pivot_context")
    assert isinstance(pivot_ctx, dict)
    assert pivot_ctx["competitor"].lower() == "nkd 150"
    assert pivot_ctx["match_name"] == MATCH_NAME
