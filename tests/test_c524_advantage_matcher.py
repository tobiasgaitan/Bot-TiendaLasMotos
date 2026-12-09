"""C5-224: conservative clause-level containment for verified `[Ventaja]`.

No semantic expansion, fuzzy matching, LLM, synonyms, stemming, or invented
content. Every emitted clause must already occur in verified source.
"""
from __future__ import annotations

from typing import Any

from app.services.ai_brain import (
    _advantage_supported_by_match,
    _render_verified_competitor_pivot,
    _verified_competitor_pivot_match,
)


REAL_SUMMARY = "Moto estilo retro, con motor de 124CC, tiene sistema de..."
REAL_ADVANTAGE = "su estilo retro y motor de 124CC"
REAL_MATCH_NAME = "VICTORY BOMBER 125 TK"
REAL_PRICE = "$6.579.000 (incluye SOAT, Matrícula, y tramites)"
REAL_IMAGE = (
    "https://firebasestorage.googleapis.com/v0/b/tiendalasmotos.appspot.com/o/"
    "products%2F1772860093180_Bomber-125.png?alt=media&token=3c3c0a4d-e632-43ec-a0de-ecfc71ab7e0f"
)
REAL_MATCH: dict[str, Any] = {
    "name": REAL_MATCH_NAME,
    "price": REAL_PRICE,
    "formatted_price": REAL_PRICE,
    "image_url": REAL_IMAGE,
    "searchBy": ["nkd"],
    "summary": REAL_SUMMARY,
    "features": [],
}


def _match(
    *,
    summary: str = REAL_SUMMARY,
    features: list[Any] | None = None,
    name: str = REAL_MATCH_NAME,
    search_by: list[str] | None = None,
    image_url: str = REAL_IMAGE,
    price: str = REAL_PRICE,
) -> dict[str, Any]:
    return {
        "name": name,
        "price": price,
        "formatted_price": price,
        "image_url": image_url,
        "searchBy": search_by if search_by is not None else ["nkd"],
        "summary": summary,
        "features": features if features is not None else [],
    }


def _canonical(
    advantage: str,
    *,
    name: str = REAL_MATCH_NAME,
    price: str = REAL_PRICE,
    competitor: str = "NKD 150",
) -> str:
    return "\n".join(
        [
            f"No manejo la {competitor} directamente, pero tengo la "
            f"{name} que es su equivalente ideal y superior por {advantage}.",
            f"Ficha Tecnica: {name}",
            price,
            "¿Quieres avanzar con esta moto?",
        ]
    )


def _render(advantage: str, match: dict[str, Any], *, require_advantage_source: bool = True, query: str = "NKD 150"):
    return _render_verified_competitor_pivot(
        _canonical(
            advantage,
            name=match["name"],
            price=match["formatted_price"],
            competitor=query,
        ),
        query=query,
        is_competitor_query=True,
        search_catalog_called=True,
        catalog_returned_results=True,
        matches=[match],
        top_name=match["name"],
        moto_interest=match["name"],
        require_advantage_source=require_advantage_source,
    )


def test_real_production_advantage_su_estilo_retro_y_motor_124cc() -> None:
    assert _advantage_supported_by_match(REAL_ADVANTAGE, REAL_MATCH) is True


def test_verified_compound_requires_every_clause() -> None:
    assert _advantage_supported_by_match("su estilo retro y motor de 124CC", _match()) is True
    assert _advantage_supported_by_match("su estilo retro y potencia", _match()) is False
    assert _advantage_supported_by_match("motor de 124CC y mejor", _match()) is False


def test_verified_compound_can_use_y() -> None:
    assert _advantage_supported_by_match("estilo retro y motor de 124CC", _match()) is True


def test_verified_compound_can_use_con() -> None:
    assert _advantage_supported_by_match("estilo retro con motor de 124CC", _match()) is True


def test_leading_su_is_removed_per_clause() -> None:
    assert _advantage_supported_by_match("su estilo retro y su motor de 124CC", _match()) is True


def test_su_is_only_removed_at_start_of_compound_clause() -> None:
    assert _advantage_supported_by_match("moto su estilo retro y motor de 124CC", _match()) is False
    assert _advantage_supported_by_match("su estilo retro y motor de 124CC", _match()) is True


def test_existing_literal_match_still_wins() -> None:
    assert _advantage_supported_by_match("estilo retro, con motor de 124CC", _match()) is True
    assert _advantage_supported_by_match("Moto estilo retro", _match()) is True


def test_order_inside_a_clause_remains_literal() -> None:
    assert _advantage_supported_by_match("motor de 124CC", _match()) is True
    assert _advantage_supported_by_match("124CC de motor", _match()) is False
    assert _advantage_supported_by_match("motor 124CC de", _match()) is False


def test_de_is_not_dropped() -> None:
    assert _advantage_supported_by_match("motor de 124CC", _match()) is True
    assert _advantage_supported_by_match("motor 124CC", _match()) is False


def test_case_accents_and_whitespace_normalization_preserved() -> None:
    assert _advantage_supported_by_match("MOTOR   DE   124CC", _match()) is True
    assert _advantage_supported_by_match("motor de 124cc", _match()) is True
    assert _advantage_supported_by_match("moto estilo retro", _match(summary="Moto estilo retro")) is True


def test_punctuation_variants_are_not_invented() -> None:
    assert _advantage_supported_by_match("motor de 124 CC", _match()) is False
    assert _advantage_supported_by_match("motor, de 124CC", _match()) is False
    assert _advantage_supported_by_match("motor de 124CC.", _match()) is False
    assert _advantage_supported_by_match("motor de 124CC;", _match()) is False


def test_unverified_potencia_confort_mejor_superior_ideal_rejected() -> None:
    for word in ("potencia", "confort", "mejor", "superior", "ideal", "equivalente"):
        assert _advantage_supported_by_match(word, _match()) is False
        assert _advantage_supported_by_match(f"motor de 124CC y {word}", _match()) is False


def test_unverified_placeholder_advantage_rejected() -> None:
    for placeholder in ("[Ventaja]", "Ventaja", "[Ventaja breve]", "Ventaja breve", "...", "…"):
        assert _advantage_supported_by_match(placeholder, _match()) is False


def test_motor_potencia_cannot_recombine_unrelated_source_tokens() -> None:
    match = _match(summary="motor de 124CC y potencia")
    assert _advantage_supported_by_match("motor potencia", match) is False
    assert _advantage_supported_by_match("motor de 124CC y potencia", match) is True


def test_motor_124cc_cannot_drop_de() -> None:
    assert _advantage_supported_by_match("motor 124CC", _match()) is False


def test_compound_cannot_add_sistema_arranque_without_source() -> None:
    assert _advantage_supported_by_match("motor de 124CC y sistema de arranque", _match()) is False


def test_compound_cannot_add_motor_5_velocidades_without_features() -> None:
    assert _advantage_supported_by_match("motor de 124CC y motor de 5 velocidades", _match()) is False
    match_with_features = _match(features=["otra característica verificada"])
    assert _advantage_supported_by_match("motor de 124CC y motor de 5 velocidades", match_with_features) is False
    match_with_exact_feature = _match(features=["motor de 5 velocidades"])
    assert _advantage_supported_by_match("motor de 124CC y motor de 5 velocidades", match_with_exact_feature) is True


def test_summary_truncated_source_does_not_create_advantage() -> None:
    truncated = _match(summary="Moto estilo retro, con motor de 124CC, tiene sistema de...")
    assert _advantage_supported_by_match("sistema de arranque eléctrico", truncated) is False
    assert _advantage_supported_by_match("motor de 5 velocidades", truncated) is False


def test_other_conjunctions_are_not_treated_as_connectors() -> None:
    for connector in ("más", "o", "y/o", "también", "además"):
        emitted = f"estilo retro {connector} motor de 124CC"
        assert _advantage_supported_by_match(emitted, _match()) is False


def test_render_verified_pivot_real_production_advantage() -> None:
    rendered = _render(REAL_ADVANTAGE, REAL_MATCH)
    assert rendered is not None
    assert rendered["advantage"] == REAL_ADVANTAGE
    assert rendered["match_name"] == REAL_MATCH_NAME
    assert rendered["context"]["match_price"] == REAL_PRICE


def test_render_verified_pivot_rejects_extra_unverified_clause() -> None:
    assert _render("su estilo retro y motor de 124CC y potencia", REAL_MATCH) is None
    assert _render("su estilo retro y potencia", REAL_MATCH) is None
    assert _render("motor de 124CC y mejor", REAL_MATCH) is None


def test_boxer_non_force_path_unaffected() -> None:
    boxer = _match(
        name="TVS SPORT 100 ELS",
        price="$6.649.999 (incluye SOAT, Matrícula, y tramites)",
        summary="La nueva TVS SPORT 100 ELS, es la moto hecha...",
        search_by=["boxer"],
    )
    rendered = _render("eficiencia", boxer, require_advantage_source=False, query="Boxer")
    assert rendered is not None
    assert rendered["match_name"] == "TVS SPORT 100 ELS"


def test_boxer_force_requires_moto_interest_match() -> None:
    boxer = _match(
        name="TVS SPORT 100 ELS",
        summary="La nueva TVS SPORT 100 ELS, es la moto hecha para disfrutar de trabajar.",
        search_by=["boxer"],
    )
    assert _verified_competitor_pivot_match(
        query="Boxer",
        is_competitor_query=True,
        matches=[boxer],
        moto_interest="VICTORY BOMBER 125 TK",
        top_name="VICTORY BOMBER 125 TK",
    ) is None
    assert _verified_competitor_pivot_match(
        query="Boxer",
        is_competitor_query=True,
        matches=[boxer],
        moto_interest="TVS SPORT 100 ELS",
        top_name="TVS SPORT 100 ELS",
    ) == boxer


def test_boxer_force_with_moto_interest_match_still_requires_verified_advantage() -> None:
    source = "La nueva TVS SPORT 100 ELS, es la moto hecha para disfrutar de trabajar."
    boxer = _match(name="TVS SPORT 100 ELS", summary=source, search_by=["boxer"])
    assert _render("eficiencia", boxer, query="Boxer") is None
    assert _render("trabajar", boxer, query="Boxer") is not None
