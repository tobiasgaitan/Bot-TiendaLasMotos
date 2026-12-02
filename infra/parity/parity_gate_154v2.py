#!/usr/bin/env python3
"""
Offline parity gate for BOT-BUILD-FINANCIAL-PARITY-154V2.

Compares three layers:

  Tier A  reference calculator  vs  certified captures (official web engine)
  Tier B  bot calculate_payment  vs  reference calculator (12-72 months)
  Meta    invariants, factors ignored, fail-closed conditions

Exit codes:
  0  parity OK
  1  divergence (the bot or the reference drifted)
  2  fail-closed (missing/invalid snapshot, stale bundle, unknown field)

The gate NEVER touches the network or Firestore. It runs from the vendored
snapshot + golden vectors, so it is safe inside the Cloud Run build stage.

Usage:
  python infra/parity/parity_gate_154v2.py --fail-on-divergence
  python infra/parity/parity_gate_154v2.py --report-only
  python infra/parity/parity_gate_154v2.py --json
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PARITY_DIR = Path(__file__).resolve().parent
ROOT = PARITY_DIR.parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from infra.parity.reference_calculator_154v2 import (  # noqa: E402
    calculate_reference,
    normalize_entity_id,
)

DEFAULT_SNAPSHOT = PARITY_DIR / "config_snapshot_154v2.json"
DEFAULT_CAPTURES = PARITY_DIR / "captures_154v2.json"
DEFAULT_GOLDEN = PARITY_DIR / "golden_154v2.json"

TOLERANCE_COP = 1.0
REQUIRED_PLAZOS = (12, 24, 36, 48, 60, 72)

# bot field  ->  reference field
PARITY_FIELDS: Dict[str, str] = {
    "cuota_ano_1": "monthlyPayment",
    "cuota_ano_2_plus": "year2Payment",
    "total_pagado_cliente": "total",
    "base_interes": "baseInterest",
    "monto_desembolsado": "loanAmount",
    "tasa_aplicada": "interestRate",
    "matricula": "registrationPrice",
    "fng": "fngCost",
    "gestion": "vGestion",
    "cobertura": "vCobertura",
    "aval_mensual": "coverageMonthlyComponent",
    "seguro_vida": "lifeInsuranceValue",
    "desempleo": "unemploymentInsuranceCost",
    "subtotal": "subtotal",
}

MONEY_FIELDS = {
    "cuota_ano_1",
    "cuota_ano_2_plus",
    "total_pagado_cliente",
    "base_interes",
    "monto_desembolsado",
    "matricula",
    "fng",
    "gestion",
    "cobertura",
    "aval_mensual",
    "seguro_vida",
    "desempleo",
    "subtotal",
}


class GateFailClosed(Exception):
    """Invalid input or stale artifact: the gate cannot certify parity."""


def _load_json(path: Path) -> Dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError as exc:
        raise GateFailClosed(f"Artefacto ausente: {path}") from exc
    except json.JSONDecodeError as exc:
        raise GateFailClosed(f"JSON inválido en {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise GateFailClosed(f"{path} debe contener un objeto JSON")
    return data


def _sha256(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except FileNotFoundError as exc:
        raise GateFailClosed(f"Bundle ausente: {path}") from exc


def validate_snapshot(snapshot: Dict[str, Any], parity_dir: Path = PARITY_DIR) -> None:
    if snapshot.get("schema") != "154v2":
        raise GateFailClosed("Snapshot sin schema 154v2")
    for key in ("global_params", "entities", "bundle"):
        if key not in snapshot:
            raise GateFailClosed(f"Snapshot sin clave '{key}'")
    if not isinstance(snapshot["global_params"].get("rows"), list):
        raise GateFailClosed("Snapshot sin global_params.rows")
    for entity in ("brilla", "banco_bogota"):
        if entity not in snapshot["entities"]:
            raise GateFailClosed(f"Snapshot sin entidad '{entity}'")

    bundle = snapshot["bundle"]
    chunk_file = parity_dir / str(bundle.get("chunk_file", ""))
    module_file = parity_dir / str(bundle.get("module_file", ""))
    if _sha256(chunk_file) != bundle.get("chunk_sha256"):
        raise GateFailClosed(
            "Chunk del motor web desactualizado (hash distinto). "
            "Ejecuta: python infra/parity/refresh_154v2.py --download"
        )
    if _sha256(module_file) != bundle.get("module_sha256"):
        raise GateFailClosed(
            "Módulo 3848 desactualizado (hash distinto). "
            "Ejecuta: python infra/parity/refresh_154v2.py --download"
        )


def _registration_cost(snapshot: Dict[str, Any], cc: float, category: Optional[str]) -> int:
    """Mirror ConfigService.get_registration_cost over the snapshot global rows."""
    rows = snapshot["global_params"].get("rows") or []
    normalized_category = str(category or "").upper().strip()

    for row in rows:
        row_category = str(row.get("category") or "").upper().strip()
        if not row_category or normalized_category != row_category:
            continue
        if row.get("minCC") is not None and row.get("maxCC") is not None:
            if int(row.get("maxCC", 0)) < 9999:
                continue
        cost = int(row.get("registrationCredit") or row.get("registrationCreditGeneral") or 0)
        if cost:
            return cost

    cc_value = int(float(cc or 0))
    for row in rows:
        if int(row.get("minCC", 0)) <= cc_value <= int(row.get("maxCC", 99999)):
            cost = int(row.get("registrationCredit") or row.get("registrationCreditGeneral") or 0)
            if cost:
                return cost
    return 0


class SnapshotConfigService:
    """Deterministic config service backed by the vendored snapshot."""

    def __init__(self, snapshot: Dict[str, Any]):
        self.snapshot = snapshot

    def get_financial_config(self) -> Dict[str, Any]:
        return self.snapshot["global_params"]

    def get_financial_entity_config(self, entity_id: str) -> Dict[str, Any]:
        normalized = normalize_entity_id(entity_id)
        if normalized not in self.snapshot["entities"]:
            raise KeyError(f"Entidad fuera del snapshot 154V2: {entity_id}")
        return self.snapshot["entities"][normalized]

    def get_financial_matrix(self, entity_id: str) -> List[Dict[str, Any]]:
        return self.get_financial_entity_config(entity_id).get("rows", [])

    def get_registration_cost(self, cc: Optional[float] = None, category: Optional[str] = None) -> int:
        return _registration_cost(self.snapshot, cc or 0, category)

    def get_partners_config(self) -> Dict[str, Any]:
        return {}


def _build_bot(snapshot: Dict[str, Any]):
    try:
        from app.services.financial_service import FinancialService
    except Exception as exc:  # pragma: no cover - depends on runtime image
        raise GateFailClosed(f"No se pudo importar FinancialService: {exc}") from exc

    bot = FinancialService()
    bot._config_service = SnapshotConfigService(snapshot)
    return bot


def _bot_case(bot, case: Dict[str, Any]) -> Dict[str, Any]:
    return bot.calculate_payment(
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


def _compare(
    label: str,
    actual: Dict[str, Any],
    expected: Dict[str, Any],
    failures: List[str],
) -> None:
    for bot_field in PARITY_FIELDS:
        if bot_field not in actual:
            raise GateFailClosed(f"{label}: falta '{bot_field}' en la salida calculada")
        if bot_field not in expected:
            raise GateFailClosed(f"{label}: falta '{bot_field}' en el vector esperado")
        actual_value = actual[bot_field]
        expected_value = expected[bot_field]
        if expected_value is None or actual_value is None:
            if actual_value != expected_value:
                failures.append(
                    f"{label}.{bot_field}: esperado {expected_value!r}, obtenido {actual_value!r}"
                )
            continue
        try:
            delta = abs(float(actual_value) - float(expected_value))
        except (TypeError, ValueError):
            failures.append(
                f"{label}.{bot_field}: no numérico ({actual_value!r} vs {expected_value!r})"
            )
            continue
        tolerance = TOLERANCE_COP if bot_field in MONEY_FIELDS else 0.0
        if delta > tolerance:
            failures.append(
                f"{label}.{bot_field}: esperado {expected_value}, obtenido {actual_value} "
                f"(Δ={delta:.4f}, tol={tolerance})"
            )


def _expected_from_reference(reference: Dict[str, Any]) -> Dict[str, Any]:
    return {field: reference.get(source) for field, source in PARITY_FIELDS.items()}


def check_captures(
    snapshot: Dict[str, Any],
    captures: Dict[str, Any],
    failures: List[str],
) -> int:
    cases = captures.get("cases")
    if not isinstance(cases, list) or not cases:
        raise GateFailClosed("captures_154v2.json sin casos")
    if captures.get("tier") != "A":
        raise GateFailClosed("captures_154v2.json debe ser Tier A")

    checked = 0
    for capture in cases:
        label = f"TierA[{capture.get('id')}]"
        if capture.get("bundle_sha256") != snapshot["bundle"].get("module_sha256"):
            raise GateFailClosed(f"{label}: captura de otro bundle (hash distinto)")
        reference = calculate_reference(snapshot, capture)
        expected = capture.get("expected")
        if not isinstance(expected, dict):
            raise GateFailClosed(f"{label}: sin bloque expected")
        _compare(label, _expected_from_reference(reference), expected, failures)
        checked += 1
    return checked


def check_golden(
    snapshot: Dict[str, Any],
    golden: Dict[str, Any],
    failures: List[str],
) -> Tuple[int, int]:
    cases = golden.get("cases")
    if not isinstance(cases, list) or not cases:
        raise GateFailClosed("golden_154v2.json sin casos")
    if golden.get("tier") != "B":
        raise GateFailClosed("golden_154v2.json debe ser Tier B")

    bot = _build_bot(snapshot)
    checked = 0
    for case in cases:
        label = f"TierB[{case.get('id')}]"
        months = int(case.get("months") or 0)
        if months < 12 or months > 72:
            raise GateFailClosed(f"{label}: plazo {months} fuera de 12-72")
        reference = calculate_reference(snapshot, case)
        reference_expected = _expected_from_reference(reference)

        # The certified golden vector must still match the reference. If the
        # stored expectation drifted (e.g. someone edited the JSON), that is a
        # divergence (exit 1), not a fail-closed condition.
        _compare(f"{label}.golden", reference_expected, case.get("expected") or {}, failures)

        actual = _bot_case(bot, case)
        _compare(label, actual, reference_expected, failures)

        if actual.get("modelo_tasa") != "anualidad":
            failures.append(f"{label}: modelo_tasa={actual.get('modelo_tasa')!r}, esperado 'anualidad'")
        if actual.get("parity_engine") != "literal":
            failures.append(f"{label}: parity_engine={actual.get('parity_engine')!r}, esperado 'literal'")
        if actual.get("uso_matriz") is not False:
            failures.append(f"{label}: uso_matriz debe ser False (anualidad plana)")
        if actual.get("cuota_mensual") != actual.get("cuota_ano_1"):
            failures.append(f"{label}: cuota_mensual no es alias de cuota_ano_1")
        checked += 1

    # The golden must cover the whole 12-72 contract, not only 24m.
    covered = {int(case.get("months") or 0) for case in cases}
    missing = [month for month in REQUIRED_PLAZOS if month not in covered]
    if missing:
        failures.append(f"Golden no cubre los plazos obligatorios: {missing}")
    return checked, len(covered)


def check_invariants(
    snapshot: Dict[str, Any],
    golden: Dict[str, Any],
    failures: List[str],
) -> int:
    checked = 0
    for case in golden.get("cases", []):
        label = f"Inv[{case.get('id')}]"
        expected = case.get("expected") or {}
        coverage = float(expected.get("cobertura") or 0)
        aval = float(expected.get("aval_mensual") or 0)
        cuota_1 = float(expected.get("cuota_ano_1") or 0)
        cuota_2 = expected.get("cuota_ano_2_plus")
        base = float(expected.get("base_interes") or 0)
        loan = float(expected.get("monto_desembolsado") or 0)

        if abs(loan - (base + coverage)) > TOLERANCE_COP:
            failures.append(f"{label}: monto_desembolsado != base_interes + cobertura")
        if coverage > 0 and int(case.get("months") or 0) > 12:
            if cuota_2 is None:
                failures.append(f"{label}: falta cuota_ano_2_plus con cobertura y plazo>12")
            else:
                if abs((cuota_1 - float(cuota_2)) - aval) > TOLERANCE_COP:
                    failures.append(
                        f"{label}: cuota_ano_1 - cuota_ano_2_plus != aval_mensual "
                        f"({cuota_1} - {cuota_2} vs {aval})"
                    )
                if float(cuota_2) >= cuota_1:
                    failures.append(f"{label}: la cuota del año 2 no baja respecto al año 1")
        checked += 1
    return checked


def check_factors_ignored(
    snapshot: Dict[str, Any],
    golden: Dict[str, Any],
    failures: List[str],
) -> int:
    """The engine must ignore the legacy 24/36/48 `factors` map."""
    mutated = copy.deepcopy(snapshot)
    for entity in mutated["entities"].values():
        for row in entity.get("rows", []):
            if isinstance(row, dict) and "factors" in row:
                row["factors"] = {"24": 0.999, "36": 0.888, "48": 0.777}

    baseline_bot = _build_bot(snapshot)
    mutated_bot = _build_bot(mutated)
    sample = golden["cases"][0]
    baseline = _bot_case(baseline_bot, sample)
    changed = _bot_case(mutated_bot, sample)
    for field in MONEY_FIELDS:
        if field not in baseline:
            continue
        if baseline[field] != changed[field]:
            failures.append(
                f"FactorsIgnored: el motor leyó factors de matriz en '{field}' "
                f"({baseline[field]} -> {changed[field]})"
            )
    return 1


def run_gate(
    snapshot: Dict[str, Any],
    captures: Dict[str, Any],
    golden: Dict[str, Any],
    parity_dir: Path = PARITY_DIR,
) -> Dict[str, Any]:
    failures: List[str] = []
    checks: List[Dict[str, Any]] = []

    try:
        validate_snapshot(snapshot, parity_dir)
        checks.append({"name": "snapshot", "status": "ok"})

        captures_checked = check_captures(snapshot, captures, failures)
        checks.append({"name": "captures", "status": "ok", "cases": captures_checked})

        golden_checked, plazos = check_golden(snapshot, golden, failures)
        checks.append(
            {"name": "golden", "status": "ok", "cases": golden_checked, "plazos": plazos}
        )

        invariants = check_invariants(snapshot, golden, failures)
        checks.append({"name": "invariants", "status": "ok", "cases": invariants})

        check_factors_ignored(snapshot, golden, failures)
        checks.append({"name": "factors_ignored", "status": "ok"})

        if failures:
            return {"ok": False, "exit_code": 1, "checks": checks, "failures": failures}
        return {"ok": True, "exit_code": 0, "checks": checks, "failures": []}
    except GateFailClosed as exc:
        return {
            "ok": False,
            "exit_code": 2,
            "checks": checks,
            "failures": [f"FAIL-CLOSED: {exc}"],
        }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Parity gate 154V2 (offline)")
    parser.add_argument("--snapshot", type=Path, default=DEFAULT_SNAPSHOT)
    parser.add_argument("--captures", type=Path, default=DEFAULT_CAPTURES)
    parser.add_argument("--golden", type=Path, default=DEFAULT_GOLDEN)
    parser.add_argument("--report-only", action="store_true")
    parser.add_argument("--fail-on-divergence", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    report: Dict[str, Any]
    try:
        snapshot = _load_json(args.snapshot)
        captures = _load_json(args.captures)
        golden = _load_json(args.golden)
        # Bundle files always live next to the gate, regardless of where the
        # snapshot override points (tests use temporary snapshots).
        report = run_gate(snapshot, captures, golden, parity_dir=PARITY_DIR)
    except GateFailClosed as exc:
        report = {
            "ok": False,
            "exit_code": 2,
            "checks": [],
            "failures": [f"FAIL-CLOSED: {exc}"],
        }

    if args.report_only and report["exit_code"] == 1:
        report["exit_code"] = 0
        report["report_only"] = True

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for check in report["checks"]:
            print(f"✅ {check['name']}: {check.get('status')}")
        for failure in report["failures"]:
            print(f"❌ {failure}", file=sys.stderr)
        if report["ok"]:
            print("✅ PARITY 154V2 OK (Tier A + Tier B + invariantes)")
        elif report["exit_code"] == 2:
            print("🚫 PARITY 154V2 FAIL-CLOSED", file=sys.stderr)
        elif report.get("report_only"):
            print("⚠️  PARITY 154V2 con divergencias (report-only)", file=sys.stderr)
        else:
            print("🚫 PARITY 154V2: divergencia bot↔web", file=sys.stderr)

    return int(report["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())
