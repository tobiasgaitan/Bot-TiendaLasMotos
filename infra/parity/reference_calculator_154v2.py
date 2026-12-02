"""
Reference calculator for BOT-BUILD-FINANCIAL-PARITY-154V2.

This module is a pure-Python, dependency-free port of the literal cascade of
`calculateQuote` (module 3848 of the official web bundle). It is the oracle
used by the parity gate and by the golden-vector generator. It deliberately
does NOT import `app.*`, so it can run inside the Cloud Run build stage without
Firestore credentials.

Source of truth:
  https://tiendalasmotos.com/_next/static/chunks/68b11fb6d3aea1f8.js
  module 3848, function `calculateQuote`

Contract (same as the web):
  - `precio` is the motorcycle list price WITHOUT registration (web `moto.precio`).
  - Registration is added to the financed base when `financeDocsAndSoat` is true.
  - The annuity amortizes P2 (precio + fees + gestion), NOT P2 + coverage.
  - Coverage is a one-time charge collected as `round(cobertura / 12)` during
    months 1-12 (year 1). From month 13 the instalment drops by that component.
  - `total` counts the coverage exactly once: inicial + (pmt + seguro + desempleo) * plazo + cobertura.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional


def js_round(value: float) -> float:
    """ECMAScript Math.round for the finite doubles used here (half-up)."""
    return float(math.floor(value + 0.5))


def js_ceil(value: float) -> float:
    """ECMAScript Math.ceil."""
    return float(math.ceil(value))


def normalize_entity_id(entity_id: Optional[str]) -> str:
    """Mirror ConfigService._normalize_entity_id for the two live entities."""
    if not entity_id:
        return "brilla"
    # Exact mirror of ConfigService._normalize_entity_id (including its accent
    # sensitivity): the replacement only matches the accented form.
    normalized = (
        str(entity_id)
        .lower()
        .replace("banco_de_bogotá", "banco_bogota")
        .replace("brilla_de_gases", "brilla")
        .replace(" ", "_")
    )
    if "brilla" in normalized:
        return "brilla"
    if "bogota" in normalized:
        return "banco_bogota"
    return normalized


def _registration_credit(row: Dict[str, Any]) -> Optional[float]:
    value = row.get("registrationCredit")
    if value is None:
        value = row.get("registrationCreditGeneral")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


def lookup_registration_web(
    rows: List[Dict[str, Any]],
    cc: float,
    categories: Optional[List[str]] = None,
) -> tuple[float, str]:
    """
    Literal port of the web registration lookup.

    The web searches `globalMatrix.rows` (global_params) by category first and
    then, if no category matched, by descending minCC with `cc >= minCC`.
    It never checks maxCC. This is intentionally literal: for cc=0 the web
    selects the highest band (gt-200). The bot keeps its own 0-99 guard for
    cc=0 (H1 known exception), so the gate never feeds cc=0.
    """
    cc_value = float(cc or 0)
    candidates = categories if categories else ["URBANA Y/O TRABAJO"]
    matched: Optional[Dict[str, Any]] = None

    for category in candidates:
        wanted = str(category or "").strip().upper()
        if not wanted:
            continue
        for row in rows:
            row_category = row.get("category")
            if row_category and str(row_category).strip().upper() == wanted:
                matched = row
                break
        if matched is not None:
            break

    if matched is None:
        eligible = [
            row
            for row in rows
            if not row.get("category")
            or str(row.get("category")).strip().upper() == "GENERAL"
        ]
        eligible = [
            row for row in eligible if cc_value >= float(row.get("minCC") or 0)
        ]
        eligible.sort(key=lambda row: float(row.get("minCC") or 0), reverse=True)
        if eligible:
            matched = eligible[0]

    if matched is None:
        return 0.0, "NO_MATRIX"

    return _registration_credit(matched) or 0.0, str(matched.get("id") or "NO_MATRIX")


def _finance_docs(entity: Dict[str, Any]) -> bool:
    value = entity.get("financeDocsAndSoat")
    if value is None:
        value = entity.get("includeDocsInCapital")
    if value is None:
        return True
    return bool(value)


def _life_insurance(
    global_params: Dict[str, Any],
    entity: Dict[str, Any],
    loan_amount: float,
) -> float:
    mode = global_params.get("life_insurance_mode")
    if mode == "fixed":
        value = global_params.get("life_insurance_monthly")
        return 15000.0 if value is None else float(value)

    value = entity.get("lifeInsuranceValue")
    value = 0.1126 if value is None else float(value)
    insurance_type = entity.get("lifeInsuranceType") or "percentage"
    if insurance_type == "fixed":
        return value
    if insurance_type == "fixed_per_million":
        return js_ceil((loan_amount / 1_000_000.0) * value)
    return js_round((value / 100.0) * loan_amount)


def _unemployment_insurance(entity: Dict[str, Any], loan_amount: float) -> float:
    value = entity.get("unemploymentInsuranceValue")
    if value is None or float(value) <= 0:
        return 0.0
    if entity.get("unemploymentInsuranceType") == "percentage_monthly":
        return js_round(loan_amount * (float(value) / 100.0))
    return float(value)


def calculate_reference(snapshot: Dict[str, Any], case: Dict[str, Any]) -> Dict[str, Any]:
    """
    Run the literal web cascade for one case.

    `case` keys:
      precio, cc, entity, months, down_payment,
      categories (optional), documentation_fee (optional),
      special_adjustment (optional), exempt_registration (optional)
    """
    global_params = snapshot["global_params"]
    entity_id = normalize_entity_id(case.get("entity"))
    entity = snapshot["entities"][entity_id]

    months = int(case["months"])
    price = float(case["precio"])
    down_payment = float(case.get("down_payment") or 0)
    special_adjustment = float(case.get("special_adjustment") or 0)
    documentation_fee = float(case.get("documentation_fee") or 0)
    exempt_registration = bool(case.get("exempt_registration") or False)

    registration, match_identifier = lookup_registration_web(
        global_params.get("rows") or [],
        float(case.get("cc") or 0),
        case.get("categories"),
    )
    if exempt_registration:
        registration = 0.0
        match_identifier = "Exento Manual (Check Activo)"

    subtotal = price + registration + documentation_fee + special_adjustment
    finance_docs = _finance_docs(entity)

    fng_cost = 0.0
    gestion = 0.0
    coverage = 0.0
    coverage_monthly = 0.0
    base_interest = 0.0
    loan_amount = 0.0
    life_insurance = 0.0
    unemployment = 0.0
    monthly_payment = 0.0
    year2_payment: Optional[float] = None
    total = subtotal
    rate_pct = 0.0

    if entity.get("name", "").lower().find("crediorbe") >= 0:
        # Out of scope for 154V2. The gate rejects this entity before calling
        # the reference; this branch exists only to fail loudly if it is ever
        # fed a Crediorbe document.
        raise ValueError("Crediorbe fuera de alcance (154V2)")

    base = price + special_adjustment - down_payment
    if finance_docs:
        base += registration + documentation_fee

    fng_rate = entity.get("fngRate") or 0.0
    if fng_rate > 0:
        fng_cost = js_round(base * (float(fng_rate) / 100.0))
        base += fng_cost

    management_rate = entity.get("brillaManagementRate") or 0.0
    if management_rate > 0:
        gestion = js_round(base * (float(management_rate) / 100.0))

    base_interest = base + gestion
    coverage_rate = entity.get("coverageRate") or 0.0
    if coverage_rate > 0:
        coverage = js_round(base_interest * (float(coverage_rate) / 100.0))

    loan_amount = base_interest + coverage
    amortization_base = base_interest
    if coverage > 0:
        coverage_monthly = js_round(coverage / 12.0)
    else:
        amortization_base = loan_amount

    life_insurance = _life_insurance(global_params, entity, loan_amount)
    unemployment = _unemployment_insurance(entity, loan_amount)

    rate_value = entity.get("interestRate")
    rate_pct = 2.5 if not rate_value else float(rate_value)
    monthly_rate = rate_pct / 100.0

    pmt = 0.0
    if months > 0:
        if monthly_rate > 0:
            pmt = (amortization_base * monthly_rate) / (
                1.0 - math.pow(1.0 + monthly_rate, -months)
            )
        else:
            pmt = amortization_base / months

    monthly_payment = js_round(pmt + life_insurance + unemployment + coverage_monthly)
    if months > 12:
        year2_payment = js_round(pmt + life_insurance + unemployment)
    total = down_payment + (pmt + life_insurance + unemployment) * months + coverage

    if not finance_docs:
        # The web reports registrationPrice=0 when it is not financed, while
        # `subtotal` (computed before this point) still contains the cost.
        registration = 0.0

    return {
        "vehiclePrice": price,
        "registrationPrice": registration,
        "documentationFee": documentation_fee,
        "specialAdjustment": special_adjustment,
        "subtotal": subtotal,
        "total": total,
        "downPayment": down_payment,
        "loanAmount": loan_amount,
        "fngCost": fng_cost,
        "lifeInsuranceValue": life_insurance,
        "unemploymentInsuranceCost": unemployment,
        "vGestion": gestion,
        "vCobertura": coverage,
        "coverageMonthlyComponent": coverage_monthly,
        "monthlyPayment": monthly_payment,
        "year2Payment": year2_payment,
        "months": months,
        "interestRate": rate_pct,
        "financialEntity": entity.get("name"),
        "isCredit": True,
        "matchIdentifier": match_identifier,
        "baseInterest": base_interest,
    }
