"""
[BOT-BUILD-FINANCIAL-PARITY-154V2] Parity golden tests.

Layers:
  Tier A: reference calculator vs certified captures (official web engine).
  Tier B: bot `calculate_payment` vs reference calculator (12-72 months).
  Meta:   gate fail modes, invariants, Math.round, insurance modes, FNG inert.

The suite is fully offline: it uses the vendored snapshot + golden vectors and
never touches Firestore or the network.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from app.services.financial_service import FinancialService
from infra.parity import parity_gate_154v2 as gate
from infra.parity.reference_calculator_154v2 import (
    calculate_reference,
    js_round,
    normalize_entity_id,
)

PARITY_DIR = Path(__file__).resolve().parents[1] / "infra" / "parity"
SNAPSHOT = json.loads((PARITY_DIR / "config_snapshot_154v2.json").read_text(encoding="utf-8"))
CAPTURES = json.loads((PARITY_DIR / "captures_154v2.json").read_text(encoding="utf-8"))
GOLDEN = json.loads((PARITY_DIR / "golden_154v2.json").read_text(encoding="utf-8"))

TOLERANCE_COP = 1.0


def _bot(snapshot: dict | None = None) -> FinancialService:
    service = FinancialService()
    service._config_service = gate.SnapshotConfigService(snapshot or SNAPSHOT)
    return service


def _call(service: FinancialService, case: dict) -> dict:
    return service.calculate_payment(
        precio=float(case["precio"]),
        inicial=float(case.get("down_payment") or 0),
        plazo_meses=int(case["months"]),
        entidad=str(case.get("entity") or "brilla"),
        moto_cc=float(case.get("cc") or 0),
        category=str(case.get("category") or "motos"),
        documentation_fee=float(case.get("documentation_fee") or 0),
        special_adjustment=float(case.get("special_adjustment") or 0),
        exempt_registration=bool(case.get("exempt_registration") or False),
    )


def _assert_close(actual, expected, label: str, tolerance: float = TOLERANCE_COP) -> None:
    if expected is None or actual is None:
        assert actual == expected, f"{label}: esperado {expected!r}, obtenido {actual!r}"
        return
    assert abs(float(actual) - float(expected)) <= tolerance, (
        f"{label}: esperado {expected}, obtenido {actual} "
        f"(Δ={abs(float(actual) - float(expected))})"
    )


def _expected_from_reference(reference: dict) -> dict:
    return {field: reference.get(source) for field, source in gate.PARITY_FIELDS.items()}


def _assert_case_matches(actual: dict, expected: dict, label: str) -> None:
    for field in gate.PARITY_FIELDS:
        _assert_close(actual.get(field), expected.get(field), f"{label}.{field}")


# ── Tier A ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("capture", CAPTURES["cases"], ids=lambda case: case["id"])
def test_reference_matches_official_capture(capture):
    """Tier A: the Python reference reproduces the official engine within ±1 COP."""
    reference = calculate_reference(SNAPSHOT, capture)
    _assert_case_matches(
        _expected_from_reference(reference),
        capture["expected"],
        f"TierA[{capture['id']}]",
    )


@pytest.mark.parametrize("capture", CAPTURES["cases"], ids=lambda case: case["id"])
def test_bot_matches_official_capture(capture):
    """Tier A: the bot reproduces the official engine within ±1 COP."""
    result = _call(_bot(), capture)
    _assert_case_matches(result, capture["expected"], f"TierA-bot[{capture['id']}]")


def test_captures_cover_12_24_36_48():
    assert {case["months"] for case in CAPTURES["cases"]} == {12, 24, 36, 48}


# ── Tier B ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("case", GOLDEN["cases"], ids=lambda case: case["id"])
def test_bot_matches_reference_12_72(case):
    """Tier B: bot vs reference for 6 terms × 2 entities × 2 motorcycles."""
    result = _call(_bot(), case)
    _assert_case_matches(result, case["expected"], f"TierB[{case['id']}]")


def test_golden_matrix_is_complete():
    assert len(GOLDEN["cases"]) == 24
    assert {case["months"] for case in GOLDEN["cases"]} == {12, 24, 36, 48, 60, 72}
    assert {case["entity"] for case in GOLDEN["cases"]} == {"brilla", "banco_bogota"}
    assert {case["moto_id"] for case in GOLDEN["cases"]} == {
        "apache_160_carburada_abs",
        "tvs_sport_100",
    }


def test_bot_matches_reference_every_month_12_72():
    """Full term sweep, not only the six golden terms."""
    service = _bot()
    case = GOLDEN["cases"][0]
    for months in range(12, 73):
        probe = {**case, "months": months}
        reference = calculate_reference(SNAPSHOT, probe)
        result = _call(service, probe)
        _assert_case_matches(
            result, _expected_from_reference(reference), f"Sweep[{months}]"
        )


# ── Biphasic invariants ───────────────────────────────────────────────────────


def test_bot_matches_reference_with_docs_special_and_exempt_registration():
    """The literal cascade must carry docs/special through and zero registration."""
    case = copy.deepcopy(GOLDEN["cases"][0])
    case.update(
        {
            "documentation_fee": 125_000,
            "special_adjustment": -50_000,
            "exempt_registration": True,
        }
    )
    expected = calculate_reference(SNAPSHOT, case)
    actual = _call(_bot(), case)
    _assert_case_matches(actual, _expected_from_reference(expected), "docs-special-exempt")
    assert actual["matricula"] == 0.0


def test_bot_matches_reference_when_docs_are_not_financed():
    snapshot = copy.deepcopy(SNAPSHOT)
    snapshot["entities"]["brilla"]["financeDocsAndSoat"] = False
    case = copy.deepcopy(GOLDEN["cases"][0])
    expected = calculate_reference(snapshot, case)
    actual = _call(_bot(snapshot), case)
    _assert_case_matches(actual, _expected_from_reference(expected), "finance-docs-false")
    assert actual["matricula"] == 0.0
    assert actual["matricula_costo"] > 0


def test_biphasic_schedule_year1_minus_year2_equals_aval():
    for case in GOLDEN["cases"]:
        result = _call(_bot(), case)
        if result["cobertura"] > 0 and case["months"] > 12:
            assert result["cuota_ano_2_plus"] is not None
            assert result["cuota_ano_2_plus"] < result["cuota_ano_1"]
            _assert_close(
                result["cuota_ano_1"] - result["cuota_ano_2_plus"],
                result["aval_mensual"],
                f"Biphasic[{case['id']}]",
            )
        if case["months"] == 12:
            assert result["cuota_ano_2_plus"] is None


def test_total_counts_coverage_once():
    """The legacy `cuota × plazo` total inflates by (plazo/12 - 1) × cobertura."""
    service = _bot()
    case = next(c for c in GOLDEN["cases"] if c["months"] == 48 and c["entity"] == "brilla")
    result = _call(service, case)
    reference = calculate_reference(SNAPSHOT, case)
    _assert_close(result["total_pagado_cliente"], reference["total"], "Total[48]")
    flat_total = result["cuota_ano_1"] * 48
    # `total` includes the down payment; `cuota × plazo` does not. cuota_ano_1
    # carries the deferred coverage (aval_mensual), so the flat total repeats it
    # for all 48 months while the canonical total charges the coverage once.
    # Allow for the per-month Math.round of cuota_ano_1.
    expected_inflation = result["aval_mensual"] * 48 - result["cobertura"]
    _assert_close(
        flat_total + case["down_payment"] - result["total_pagado_cliente"],
        expected_inflation,
        "Total[48]-inflation",
        tolerance=48 * 0.5 + 1,
    )


def test_monto_desembolsado_equals_base_plus_coverage():
    for case in GOLDEN["cases"]:
        result = _call(_bot(), case)
        _assert_close(
            result["monto_desembolsado"],
            result["base_interes"] + result["cobertura"],
            f"Loan[{case['id']}]",
        )


# ── Engine contract ───────────────────────────────────────────────────────────


def test_flat_annuity_ignores_matrix_factors():
    mutated = copy.deepcopy(SNAPSHOT)
    for entity in mutated["entities"].values():
        for row in entity.get("rows", []):
            if isinstance(row, dict) and "factors" in row:
                row["factors"] = {"24": 0.999, "36": 0.888, "48": 0.777}
    baseline = _call(_bot(), GOLDEN["cases"][0])
    changed = _call(_bot(mutated), GOLDEN["cases"][0])
    for field in ("cuota_ano_1", "base_interes", "total_pagado_cliente", "gestion"):
        assert baseline[field] == changed[field], f"El motor leyó factors en {field}"


def test_engine_reports_annuity_model():
    for case in GOLDEN["cases"]:
        result = _call(_bot(), case)
        assert result["modelo_tasa"] == "anualidad"
        assert result["parity_engine"] == "literal"
        assert result["uso_matriz"] is False
        assert result["cuota_mensual"] == result["cuota_ano_1"]
        assert result["total_pagar"] == result["total_pagado_cliente"]


def test_legacy_rollback_flag_restores_matrix_engine():
    """`global_params.parity_engine="legacy"` is the emergency rollback path."""
    snapshot = copy.deepcopy(SNAPSHOT)
    snapshot["global_params"]["parity_engine"] = "legacy"
    result = _call(_bot(snapshot), GOLDEN["cases"][0])
    assert result["parity_engine"] == "legacy"
    assert result["modelo_tasa"] == "matriz"
    assert result["cuota_mensual"] > 0
    # The legacy contract must stay callable by the judge and the blind copy.
    assert "total_pagar" in result
    assert "capital_financiado" in result


def test_math_round_half_up():
    assert js_round(2.5) == 3
    assert js_round(1.5) == 2
    assert js_round(1.4999) == 1
    assert js_round(-2.5) == -2  # ECMAScript rounds toward +Infinity
    assert FinancialService._js_round(2.5) == 3
    assert FinancialService._js_round(-2.5) == -2

    # FNG boundary: 1.5 must round to 2, not to 1 (banker's rounding).
    synthetic = copy.deepcopy(SNAPSHOT)
    synthetic["global_params"]["rows"] = []
    synthetic["entities"]["test"] = {
        "name": "Test",
        "financeDocsAndSoat": True,
        "fngRate": 0.15,
        "brillaManagementRate": 0,
        "coverageRate": 0,
        "interestRate": 1.91,
        "lifeInsuranceValue": 0,
        "lifeInsuranceType": "fixed",
    }
    result = _call(
        _bot(synthetic),
        {"precio": 1000, "down_payment": 0, "months": 24, "entity": "test", "cc": 0},
    )
    assert result["fng"] == 2
    assert result["base_interes"] == 1002


# ── Life insurance branch ─────────────────────────────────────────────────────


def _insurance_snapshot(global_mode=None, entity_value=None, entity_type=None):
    snapshot = copy.deepcopy(SNAPSHOT)
    snapshot["global_params"]["rows"] = []
    snapshot["global_params"].pop("life_insurance_mode", None)
    snapshot["global_params"].pop("life_insurance_monthly", None)
    if global_mode is not None:
        snapshot["global_params"]["life_insurance_mode"] = global_mode
        snapshot["global_params"]["life_insurance_monthly"] = 15000
    entity = {
        "name": "Test",
        "financeDocsAndSoat": True,
        "fngRate": 0,
        "brillaManagementRate": 0,
        "coverageRate": 0,
        "interestRate": 1.91,
    }
    if entity_value is not None:
        entity["lifeInsuranceValue"] = entity_value
    if entity_type is not None:
        entity["lifeInsuranceType"] = entity_type
    snapshot["entities"]["test"] = entity
    return snapshot


def _insurance_case():
    return {"precio": 10_000_000, "down_payment": 0, "months": 24, "entity": "test", "cc": 0}


def test_life_insurance_global_fixed_wins():
    result = _call(
        _bot(_insurance_snapshot(global_mode="fixed", entity_value=999_999, entity_type="fixed")),
        _insurance_case(),
    )
    assert result["seguro_vida"] == 15_000


def test_life_insurance_entity_fixed():
    result = _call(
        _bot(_insurance_snapshot(entity_value=15_000, entity_type="fixed")),
        _insurance_case(),
    )
    assert result["seguro_vida"] == 15_000


def test_life_insurance_percentage():
    result = _call(
        _bot(_insurance_snapshot(entity_value=0.1126, entity_type="percentage")),
        _insurance_case(),
    )
    assert result["seguro_vida"] == js_round(0.001126 * result["monto_desembolsado"])


def test_life_insurance_fixed_per_million_uses_ceil():
    result = _call(
        _bot(_insurance_snapshot(entity_value=1_200_000, entity_type="fixed_per_million")),
        _insurance_case(),
    )
    expected = float(-(-(result["monto_desembolsado"] / 1_000_000.0 * 1_200_000) // 1))
    assert result["seguro_vida"] == expected


# ── FNG ───────────────────────────────────────────────────────────────────────


def test_fng_is_inert_without_rate():
    for case in GOLDEN["cases"]:
        result = _call(_bot(), case)
        assert result["fng"] == 0.0

    synthetic = copy.deepcopy(SNAPSHOT)
    synthetic["global_params"]["rows"] = []
    synthetic["entities"]["test"] = {
        "name": "Test",
        "financeDocsAndSoat": True,
        "brillaManagementRate": 0,
        "coverageRate": 0,
        "interestRate": 1.91,
        "lifeInsuranceValue": 15_000,
        "lifeInsuranceType": "fixed",
    }
    result = _call(
        _bot(synthetic),
        {"precio": 10_000_000, "down_payment": 0, "months": 24, "entity": "test", "cc": 0},
    )
    assert result["fng"] == 0.0


def test_fng_applies_only_when_explicitly_configured():
    synthetic = copy.deepcopy(SNAPSHOT)
    synthetic["global_params"]["rows"] = []
    synthetic["entities"]["test"] = {
        "name": "Test",
        "financeDocsAndSoat": True,
        "fngRate": 20.66,
        "brillaManagementRate": 0,
        "coverageRate": 0,
        "interestRate": 1.91,
        "lifeInsuranceValue": 15_000,
        "lifeInsuranceType": "fixed",
    }
    result = _call(
        _bot(synthetic),
        {"precio": 10_000_000, "down_payment": 0, "months": 24, "entity": "test", "cc": 0},
    )
    assert result["fng"] == js_round(10_000_000 * 0.2066)
    assert result["fng"] > 0


# ── Gate meta-tests ───────────────────────────────────────────────────────────


def _gate_files(tmp_path: Path, snapshot=None, captures=None, golden=None):
    snapshot_path = tmp_path / "snapshot.json"
    captures_path = tmp_path / "captures.json"
    golden_path = tmp_path / "golden.json"
    snapshot_path.write_text(json.dumps(snapshot or SNAPSHOT), encoding="utf-8")
    captures_path.write_text(json.dumps(captures or CAPTURES), encoding="utf-8")
    golden_path.write_text(json.dumps(golden or GOLDEN), encoding="utf-8")
    return snapshot_path, captures_path, golden_path


def test_gate_passes_on_certified_vectors():
    report = gate.run_gate(SNAPSHOT, CAPTURES, GOLDEN)
    assert report["exit_code"] == 0, report["failures"]
    assert report["ok"] is True


def test_gate_tolerates_one_cop_and_fails_beyond_it():
    """±1 COP is the certified tolerance; +2 COP must fail the gate."""
    golden = copy.deepcopy(GOLDEN)
    golden["cases"][0]["expected"]["cuota_ano_1"] += 1
    assert gate.run_gate(SNAPSHOT, CAPTURES, golden)["exit_code"] == 0
    golden["cases"][0]["expected"]["cuota_ano_1"] += 1
    report = gate.run_gate(SNAPSHOT, CAPTURES, golden)
    assert report["exit_code"] == 1
    assert any("cuota_ano_1" in failure for failure in report["failures"])


def test_gate_fails_on_injected_divergence(tmp_path):
    golden = copy.deepcopy(GOLDEN)
    golden["cases"][0]["expected"]["cuota_ano_1"] += 2  # beyond ±1 COP
    report = gate.run_gate(SNAPSHOT, CAPTURES, golden)
    assert report["exit_code"] == 1
    assert any("cuota_ano_1" in failure for failure in report["failures"])


def test_gate_fails_closed_on_missing_field():
    golden = copy.deepcopy(GOLDEN)
    del golden["cases"][0]["expected"]["cuota_ano_1"]
    report = gate.run_gate(SNAPSHOT, CAPTURES, golden)
    assert report["exit_code"] == 2
    assert any("FAIL-CLOSED" in failure for failure in report["failures"])


def test_gate_fails_closed_on_stale_bundle():
    snapshot = copy.deepcopy(SNAPSHOT)
    snapshot["bundle"]["module_sha256"] = "0" * 64
    report = gate.run_gate(snapshot, CAPTURES, GOLDEN)
    assert report["exit_code"] == 2
    assert any("desactualizado" in failure for failure in report["failures"])


def test_gate_cli_report_only_does_not_block(tmp_path):
    golden = copy.deepcopy(GOLDEN)
    golden["cases"][0]["expected"]["cuota_ano_1"] += 2
    snapshot_path, captures_path, golden_path = _gate_files(tmp_path, golden=golden)

    assert (
        gate.main(
            [
                "--snapshot",
                str(snapshot_path),
                "--captures",
                str(captures_path),
                "--golden",
                str(golden_path),
                "--fail-on-divergence",
            ]
        )
        == 1
    )
    assert (
        gate.main(
            [
                "--snapshot",
                str(snapshot_path),
                "--captures",
                str(captures_path),
                "--golden",
                str(golden_path),
                "--report-only",
            ]
        )
        == 0
    )


def test_gate_cli_passes_certified_vectors(tmp_path):
    snapshot_path, captures_path, golden_path = _gate_files(tmp_path)
    assert (
        gate.main(
            [
                "--snapshot",
                str(snapshot_path),
                "--captures",
                str(captures_path),
                "--golden",
                str(golden_path),
                "--fail-on-divergence",
            ]
        )
        == 0
    )


def test_crediorbe_is_rejected_by_the_reference():
    snapshot = copy.deepcopy(SNAPSHOT)
    snapshot["entities"]["crediorbe"] = {"name": "Crediorbe", "rows": []}
    with pytest.raises(ValueError, match="Crediorbe"):
        calculate_reference(
            snapshot,
            {"precio": 1_000_000, "down_payment": 0, "months": 24, "entity": "crediorbe", "cc": 100},
        )


def test_entity_normalization_matches_config_service():
    assert normalize_entity_id("Brilla de Gases") == "brilla"
    assert normalize_entity_id("banco_de_bogotá") == "banco_bogota"
    assert normalize_entity_id("Banco Bogota") == "banco_bogota"
    assert normalize_entity_id("banco_bogota") == "banco_bogota"


def test_city_is_not_an_input_and_quotes_are_deterministic():
    case = GOLDEN["cases"][0]
    first = _call(_bot(), case)
    second = _call(_bot(), case)
    assert first == second
    assert "ciudad" not in first
