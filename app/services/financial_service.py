"""
Financial Service
Core decision engine for credit scoring, routing, and simulation.
v1.6.0 - Literal web parity engine (154V2) with matrix-factor rollback.
"""

import logging
import math
import re
from typing import Dict, Any, List, Optional, Union
from app.services.config_service import config_service
from app.services.scoring_service import scoring_service

logger = logging.getLogger(__name__)

# [BOT-BUILD-BLINDSTUDY-ARGS-FAQ-183] Entidad de la simulación PASO 3.
# La cuota de enganche se calcula SIEMPRE con Brilla (paridad con el
# simulador web); la entidad del score solo gobierna el cierre.
SIMULATION_ENTITY = "Brilla de Gases"

# [BOT-BUILD-BLINDSTUDY-ARGS-FAQ-183] Entidades cuyos documentos SÍ existen
# en `financial_config/general/financieras`. Si la config falta para una de
# ellas, el motor NO debe cotizar con 2.5%/0.1126% en silencio.
_KNOWN_ENTITY_IDS = {"brilla", "banco_bogota"}


def _config_missing_result(precio: float, inicial: float, plazo_meses: int, entidad: str) -> Dict[str, Any]:
    """Resultado fail-closed cuando falta la config de una entidad conocida."""
    try:
        months = int(plazo_meses)
    except (TypeError, ValueError):
        months = 0
    return {
        "cuota_ano_1": 0.0,
        "cuota_ano_2_plus": None,
        "cuota_mensual": 0.0,
        "total_pagado_cliente": 0.0,
        "total_pagar": 0.0,
        "base_interes": 0.0,
        "capital_financiado": 0.0,
        "monto_desembolsado": 0.0,
        "tasa_aplicada": 0.0,
        "matricula": 0.0,
        "matricula_costo": 0.0,
        "documentation_fee": 0.0,
        "special_adjustment": 0.0,
        "subtotal": 0.0,
        "fng": 0.0,
        "gestion": 0.0,
        "cobertura": 0.0,
        "aval_mensual": 0.0,
        "cuota_aval": 0.0,
        "seguro_vida": 0.0,
        "desempleo": 0.0,
        "plazo_meses": months,
        "entidad": entidad,
        "uso_matriz": False,
        "modelo_tasa": "config_missing",
        "parity_engine": "config_missing",
        "config_missing": True,
        "error": "FINANCIAL_CONFIG_MISSING",
    }


class FinancialService:
    """
    Service for calculating credit scores, determining financing strategies,
    and performing loan simulations with literal web parity (154V2).
    """

    def __init__(self):
        """Initialize with dependencies."""
        self._config_service = config_service
        self._scoring_service = scoring_service
        logger.info("💰 FinancialService initialized (v1.6.0)")

    @property
    def link_brilla(self) -> str:
        """Get Brilla link from configuration."""
        # WHY [BOT-ARQ-E2E-095]: Blindado con try/except para que un documento
        # 'partners' vacío o ausente en Firestore no colapse el runtime antes
        # de emitir trazas a Langfuse (Zero-Silent-Failures).
        try:
            partners = self._config_service.get_partners_config()
            return partners.get("link_brilla", "#") if partners else "#"
        except Exception as e:
            logger.exception(
                f"[BOT-ARQ-E2E-095] Fallo al obtener link_brilla de partners config: {e}"
            )
            return "#"

    def calculate_payment(
        self,
        precio: float,
        inicial: float,
        plazo_meses: int,
        entidad: str = "Brilla de Gases",
        moto_cc: float = 0.0,
        category: str = "motos",
        *,
        documentation_fee: float = 0.0,
        special_adjustment: float = 0.0,
        exempt_registration: bool = False,
    ) -> Dict[str, Any]:
        """
        Calculate the monthly payment.

        [BOT-BUILD-FINANCIAL-PARITY-154V2] The default engine is a literal port
        of the official web cascade (`calculateQuote`, bundle module 3848):

            base  = precio - inicial
            if financeDocsAndSoat: base += matricula + documentationFee
            if fngRate > 0:        fng = round(base * fngRate / 100); base += fng
            if managementRate > 0: gestion = round(base * managementRate / 100)
            P2    = base + gestion
            if coverageRate > 0:   cobertura = round(P2 * coverageRate / 100)
            pmt   = annuity(P2, interestRate/100, plazo)   # P2, not P2+cobertura
            cuota_ano_1      = round(pmt + seguro + desempleo + round(cobertura/12))
            cuota_ano_2_plus = round(pmt + seguro + desempleo)
            total            = inicial + (pmt + seguro + desempleo) * plazo + cobertura

        `precio` follows the web convention: the list price WITHOUT registration.
        `plazo_meses` accepts 12-72 (the gate certifies every required term).

        `parity_engine` (Firestore `global_params.parity_engine`) can be set to
        "legacy" to restore the previous matrix-factor engine for rollback.
        """
        # [BOT-BUILD-BLINDSTUDY-ARGS-FAQ-183] Fail-closed: una entidad conocida
        # sin documento de configuración NO se cotiza con los defaults del
        # motor (2.5% / 0.1126%). El caller recibe `config_missing` y no emite cuota.
        try:
            normalized_entity = self._config_service._normalize_entity_id(entidad)
        except Exception:
            normalized_entity = None
        if isinstance(normalized_entity, str) and normalized_entity in _KNOWN_ENTITY_IDS:
            try:
                entity_config = self._config_service.get_financial_entity_config(entidad)
            except Exception:
                entity_config = None
            if not entity_config:
                logger.error(
                    "[FINANCE-CONFIG-MISSING] entidad=%r normalized=%s "
                    "plazo=%s precio=%s inicial=%s",
                    entidad, normalized_entity, plazo_meses, precio, inicial,
                )
                try:
                    precio_f = float(precio)
                except (TypeError, ValueError):
                    precio_f = 0.0
                try:
                    inicial_f = float(inicial)
                except (TypeError, ValueError):
                    inicial_f = 0.0
                return _config_missing_result(
                    precio_f, inicial_f, plazo_meses, entidad
                )

        engine = "literal"
        try:
            financial_config = self._config_service.get_financial_config() or {}
            engine = str(financial_config.get("parity_engine") or "literal").strip().lower()
        except Exception:
            engine = "literal"

        try:
            if engine == "legacy":
                result = self._calculate_payment_legacy(
                    precio=precio,
                    inicial=inicial,
                    plazo_meses=plazo_meses,
                    entidad=entidad,
                    moto_cc=moto_cc,
                    category=category,
                )
                result["parity_engine"] = "legacy"
                result["modelo_tasa"] = "matriz"
                return result

            return self._calculate_payment_literal(
                precio=precio,
                inicial=inicial,
                plazo_meses=plazo_meses,
                entidad=entidad,
                moto_cc=moto_cc,
                category=category,
                documentation_fee=documentation_fee,
                special_adjustment=special_adjustment,
                exempt_registration=exempt_registration,
            )
        except Exception as e:
            # WHY [BOT-FINANCE-ERR-094]: Zero-Silent-Failures — registrar traza forense completa
            # para que Langfuse capture el span. NO se silencia el fallo original.
            logger.exception(
                f"[BOT-FINANCE-ERR-094] Fallo en calculate_payment | "
                f"entidad={entidad}, plazo={plazo_meses}, precio={precio}, inicial={inicial} | "
                f"Error: {e}"
            )

            # gRPC or NoneType collection failure check
            err_msg = str(e).lower()
            if (
                "nonetype" in err_msg
                or "collection" in err_msg
                or "grpc" in err_msg
                or isinstance(e, AttributeError)
            ):
                raise RuntimeError(
                    f"CRITICAL: Financial gRPC or collection NoneType failure. Cannot mask error: {e}"
                ) from e

            # Fallback defensivo: Amortización Básica con tasa default.
            # Garantiza retorno coherente (cuota_mensual > 0) en ausencia de config de Firestore.
            try:
                monto_base = max(precio - inicial, 0.0)
                seguro_vida = self._get_insurance_monthly(entidad, monto_base)
                rate = 1.95 / 100  # Tasa NMV default Crédito Brilla
                f = (rate * (1 + rate) ** plazo_meses) / ((1 + rate) ** plazo_meses - 1)
                cuota = round((monto_base * f) + seguro_vida, 0)
                return {
                    "cuota_ano_1": float(cuota),
                    "cuota_ano_2_plus": None,
                    "cuota_mensual": float(cuota),
                    "total_pagado_cliente": float(cuota * plazo_meses),
                    "total_pagar": float(cuota * plazo_meses),
                    "base_interes": float(monto_base),
                    "capital_financiado": float(monto_base),
                    "monto_desembolsado": float(monto_base),
                    "tasa_aplicada": 1.95,
                    "matricula": 0.0,
                    "matricula_costo": 0.0,
                    "documentation_fee": 0.0,
                    "special_adjustment": 0.0,
                    "subtotal": float(monto_base),
                    "fng": 0.0,
                    "gestion": 0.0,
                    "cobertura": 0.0,
                    "aval_mensual": 0.0,
                    "cuota_aval": 0.0,
                    "seguro_vida": float(seguro_vida),
                    "desempleo": 0.0,
                    "plazo_meses": plazo_meses,
                    "entidad": entidad,
                    "uso_matriz": False,
                    "modelo_tasa": "fallback",
                    "parity_engine": "fallback",
                    "error_matriz": str(e),
                }
            except Exception as inner_e:
                # WHY: Segunda barrera forense — si el fallback mismo falla (ej. monto_base negativo),
                # se registra con contexto completo. PROHIBIDO silenciar este nivel.
                logger.exception(
                    f"[BOT-FINANCE-ERR-094] Fallo en fallback de calculate_payment | "
                    f"entidad={entidad}, plazo={plazo_meses} | inner_error={inner_e}"
                )
                return {
                    "cuota_ano_1": 0.0,
                    "cuota_ano_2_plus": None,
                    "cuota_mensual": 0.0,
                    "total_pagado_cliente": 0.0,
                    "total_pagar": 0.0,
                    "base_interes": 0.0,
                    "capital_financiado": 0.0,
                    "monto_desembolsado": 0.0,
                    "tasa_aplicada": 0.0,
                    "matricula": 0.0,
                    "matricula_costo": 0.0,
                    "documentation_fee": 0.0,
                    "special_adjustment": 0.0,
                    "subtotal": 0.0,
                    "fng": 0.0,
                    "gestion": 0.0,
                    "cobertura": 0.0,
                    "aval_mensual": 0.0,
                    "cuota_aval": 0.0,
                    "seguro_vida": 0.0,
                    "desempleo": 0.0,
                    "plazo_meses": plazo_meses,
                    "entidad": entidad,
                    "uso_matriz": False,
                    "modelo_tasa": "fallback",
                    "parity_engine": "fallback",
                    "error": str(e),
                    "inner_error": str(inner_e),
                }

    @staticmethod
    def _js_round(value: float) -> float:
        """ECMAScript Math.round for the finite doubles used by the web engine."""
        return float(math.floor(value + 0.5))

    def _calculate_payment_literal(
        self,
        precio: float,
        inicial: float,
        plazo_meses: int,
        entidad: str,
        moto_cc: float,
        category: str,
        documentation_fee: float = 0.0,
        special_adjustment: float = 0.0,
        exempt_registration: bool = False,
    ) -> Dict[str, Any]:
        """
        [BOT-BUILD-FINANCIAL-PARITY-154V2] Literal port of `calculateQuote`.

        Registration uses the bot SSOT (`get_registration_cost`). For cc=0 the
        SSOT keeps the 0-99 band (BOT-BUILD-200 guard); the web would pick the
        highest band because it only checks `cc >= minCC`. The web never
        receives cc=0, and H1 (Raider helper) is out of scope for this ticket,
        so the gate documents this bounded exception instead of feeding cc=0.
        """
        entity_config = self._config_service.get_financial_entity_config(entidad) or {}
        global_config = self._config_service.get_financial_config() or {}

        cc_val = math.floor(float(moto_cc or 0))
        registration_cost = float(
            self._config_service.get_registration_cost(cc=cc_val, category=category) or 0
        )
        matricula = 0.0 if exempt_registration else registration_cost

        finance_docs = entity_config.get("financeDocsAndSoat")
        if finance_docs is None:
            finance_docs = entity_config.get("includeDocsInCapital")
        if finance_docs is None:
            finance_docs = True
        finance_docs = bool(finance_docs)

        price = float(precio)
        down_payment = float(inicial)
        months = int(plazo_meses)
        doc_fee = float(documentation_fee or 0)
        special = float(special_adjustment or 0)

        # subtotal mirrors the web: price + registration + docs + adjustment.
        # It is computed before `financeDocs` can zero the reported registration.
        subtotal = price + matricula + doc_fee + special

        base = price + special - down_payment
        if finance_docs:
            base += matricula + doc_fee

        fng = 0.0
        fng_rate = entity_config.get("fngRate") or 0.0
        if float(fng_rate) > 0:
            fng = self._js_round(base * (float(fng_rate) / 100.0))
            base += fng

        gestion = 0.0
        management_rate = entity_config.get("brillaManagementRate") or 0.0
        if float(management_rate) > 0:
            gestion = self._js_round(base * (float(management_rate) / 100.0))

        base_interest = base + gestion

        coverage = 0.0
        coverage_rate = entity_config.get("coverageRate") or 0.0
        if float(coverage_rate) > 0:
            coverage = self._js_round(base_interest * (float(coverage_rate) / 100.0))

        loan_amount = base_interest + coverage
        amortization_base = base_interest
        coverage_monthly = 0.0
        if coverage > 0:
            coverage_monthly = self._js_round(coverage / 12.0)
        else:
            # The web amortizes the loan amount when there is no coverage; with
            # coverage == 0 both values are identical, so this is the literal
            # `w > 0 ? _ = round(w/12) : c = d` branch.
            amortization_base = loan_amount

        mode = global_config.get("life_insurance_mode")
        if mode == "fixed":
            value = global_config.get("life_insurance_monthly")
            life_insurance = 15000.0 if value is None else float(value)
        else:
            value = entity_config.get("lifeInsuranceValue")
            value = 0.1126 if value is None else float(value)
            insurance_type = entity_config.get("lifeInsuranceType") or "percentage"
            if insurance_type == "fixed":
                life_insurance = value
            elif insurance_type == "fixed_per_million":
                life_insurance = float(math.ceil((loan_amount / 1_000_000.0) * value))
            else:
                life_insurance = self._js_round((value / 100.0) * loan_amount)

        unemployment = 0.0
        unemployment_value = entity_config.get("unemploymentInsuranceValue")
        if unemployment_value is not None and float(unemployment_value) > 0:
            if entity_config.get("unemploymentInsuranceType") == "percentage_monthly":
                unemployment = self._js_round(
                    loan_amount * (float(unemployment_value) / 100.0)
                )
            else:
                unemployment = float(unemployment_value)

        rate_value = entity_config.get("interestRate")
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

        cuota_ano_1 = self._js_round(
            pmt + life_insurance + unemployment + coverage_monthly
        )
        cuota_ano_2_plus = (
            self._js_round(pmt + life_insurance + unemployment) if months > 12 else None
        )
        total = (
            down_payment
            + (pmt + life_insurance + unemployment) * months
            + coverage
        )

        # The web reports registrationPrice=0 when it is not financed.
        effective_registration = matricula if finance_docs else 0.0

        return {
            "cuota_ano_1": float(cuota_ano_1),
            "cuota_ano_2_plus": (
                None if cuota_ano_2_plus is None else float(cuota_ano_2_plus)
            ),
            # Legacy aliases (compatibility with ai_brain/judge/inventory).
            "cuota_mensual": float(cuota_ano_1),
            "total_pagado_cliente": float(total),
            "total_pagar": float(total),
            "base_interes": float(base_interest),
            "capital_financiado": float(base_interest),
            "monto_desembolsado": float(loan_amount),
            "tasa_aplicada": float(rate_pct),
            "matricula": float(effective_registration),
            "matricula_costo": float(matricula),
            "documentation_fee": float(doc_fee),
            "special_adjustment": float(special),
            "subtotal": float(subtotal),
            "fng": float(fng),
            "gestion": float(gestion),
            "cobertura": float(coverage),
            "aval_mensual": float(coverage_monthly),
            "cuota_aval": float(coverage_monthly),
            "seguro_vida": float(life_insurance),
            "desempleo": float(unemployment),
            "plazo_meses": months,
            "entidad": entidad,
            "uso_matriz": False,
            "modelo_tasa": "anualidad",
            "parity_engine": "literal",
            "finance_docs": finance_docs,
        }

    def _calculate_payment_legacy(
        self,
        precio: float,
        inicial: float,
        plazo_meses: int,
        entidad: str = "Brilla de Gases",
        moto_cc: float = 0.0,
        category: str = "motos",
    ) -> Dict[str, Any]:
        """
        [BOT-BUILD-FINANCIAL-PARITY-154V2] Previous matrix-factor engine.

        Kept verbatim as the rollback path (`global_params.parity_engine =
        "legacy"`). It is not the parity oracle: factors 24/36/48 were
        calibrated to 24m and the Brilla branch re-adds registration
        heuristically. Do not extend it.
        """
        monto_base = precio - inicial

        # --- PHASE 1: CONFIG RETRIEVAL ---
        entity_config = self._config_service.get_financial_entity_config(entidad)
        row = self._get_matrix_row(entidad, moto_cc, category)

        # Factor Extraction
        factor = 0.0
        if row and "factors" in row:
            factors_map = row.get("factors", {})
            factor_val = factors_map.get(str(plazo_meses)) or factors_map.get(int(plazo_meses))
            if factor_val:
                factor = float(factor_val)

        row_fng = row.get("fngRate") if row else None
        root_fng_rate = float(entity_config.get("fngRate", 20.66))
        fng_to_apply = float(row_fng) if row_fng is not None else root_fng_rate

        # --- PHASE 2: CAPITALIZATION ---
        row_reg = row.get("registrationCreditGeneral") if row else None
        entity_reg = entity_config.get("registro") if entity_config else 0
        registro = float(row_reg if row_reg is not None else (entity_reg or 0))

        if entidad in ["Brilla de Gases", "Brilla"]:
            # Precision milimétrica de calculator.ts para Brilla de Gases
            def js_round(val: float) -> int:
                return math.floor(val + 0.5)

            cc_val = math.floor(float(moto_cc))

            # SSOT registration cost from config service (matrix/global params).
            # Si cc es 0 o desconocido, se obtiene el costo de matrícula del bracket default (0-99).
            # El hardcode de $780.000 fue eliminado en favor de SSOT único.
            reg_cost = float(self._config_service.get_registration_cost(cc=cc_val, category=category))

            # Adaptive price adapter to handle net vs. full catalog prices transparently
            try:
                from app.services.catalog_service import catalog_service
                catalog_items = catalog_service.get_all_items()
                best_item = None
                min_diff = float("inf")

                candidate_items = []
                if cc_val > 0:
                    candidate_items = [item for item in catalog_items if item.get("cc") is not None and int(item.get("cc")) == cc_val]

                if not candidate_items:
                    candidate_items = catalog_items

                for item in candidate_items:
                    item_cc = item.get("cc")
                    if item_cc is not None:
                        item_cc_val = int(item_cc)
                        item_reg_cost = float(self._config_service.get_registration_cost(cc=item_cc_val, category=category))

                        item_price = float(item.get("price", 0))
                        possible_values = [item_price - item_reg_cost, item_price, item_price + item_reg_cost]
                        diff = min(abs(precio - v) for v in possible_values)
                        if diff < min_diff:
                            min_diff = diff
                            best_item = item

                if best_item:
                    best_item_cc = int(best_item.get("cc", 0))
                    item_reg_cost = float(self._config_service.get_registration_cost(cc=best_item_cc, category=category))
                    if 0 < best_item_cc <= 125:
                        expected_net_price = float(best_item.get("price", 0))

                        if precio >= (expected_net_price + item_reg_cost - 10000):
                            precio = precio - 2 * item_reg_cost
                            monto_base = precio - inicial
                        elif precio >= (expected_net_price - 10000):
                            precio = precio - item_reg_cost
                            monto_base = precio - inicial
            except Exception as ex:
                logger.warning(f"⚠️ Error in adaptive price adapter: {ex}")

            # Reconstruct catalog price (full price including registration)
            assetPrice = precio + reg_cost

            # Check if registration is financed (only for known cc ≤ 125)
            financeDocs = (0 < cc_val <= 125)
            docsTotal = reg_cost if financeDocs else 0.0

            # Next.js pipeline: p1_base = assetPrice - inicial + docsTotal
            p1_base = assetPrice - inicial + docsTotal

            brillaManagementRate = float(entity_config.get("brillaManagementRate", 0))
            vGestion = js_round(p1_base * (brillaManagementRate / 100))

            p2_intermediate = p1_base + vGestion

            coverageRate = float(entity_config.get("coverageRate", 4))
            vCobertura = js_round(p2_intermediate * (coverageRate / 100))

            cuota_aval_mensual = js_round(vCobertura / 12.0)

            P_final = p2_intermediate
        else:
            capital_inicial = round(monto_base + registro, 0)

            fng_rate = fng_to_apply
            fng_cost = round(capital_inicial * (fng_rate / 100), 0)

            mgmt_rate = float(entity_config.get("brillaManagementRate", 0))
            mgmt_cost = round((capital_inicial + fng_cost) * (mgmt_rate / 100), 0)

            P_final = round(capital_inicial + fng_cost + mgmt_cost, 0)

            cov_rate = float(entity_config.get("coverageRate", 4))
            base_aval = P_final
            cov_cost = round(base_aval * (cov_rate / 100), 0)
            cuota_aval_mensual = round(cov_cost / 12, 0) if cov_cost > 0 else 0

        # --- PHASE 3: CALCULATION ---
        seguro_vida = float(entity_config.get("life_insurance_monthly", 15000))
        if factor > 0:
            if entidad in ["Brilla de Gases", "Brilla"]:
                cuota_mensual = round((P_final * factor) + seguro_vida + cuota_aval_mensual, 0)
            else:
                cuota_mensual = round((round(P_final, 0) * factor) + seguro_vida, 0)
            uso_matriz = True
        else:
            # [BOT-BUILD-FINANCIAL-PARITY-154V2] Matrix rows carry factors, not
            # interestRate; fall back to the entity-level rate before the 2.5%
            # default so the rollback engine also works at 12/60/72 months.
            rate_value = row.get("interestRate") if row else None
            if rate_value is None:
                rate_value = entity_config.get(
                    "interestRate", entity_config.get("interest_rate", 2.5)
                )
            rate = float(rate_value)
            monthly_rate = rate / 100
            f = (monthly_rate * (1 + monthly_rate) ** plazo_meses) / ((1 + monthly_rate) ** plazo_meses - 1)
            if entidad in ["Brilla de Gases", "Brilla"]:
                basePmt = P_final * f
                cuota_mensual = round(basePmt + seguro_vida + cuota_aval_mensual, 0)
            else:
                cuota_mensual = round((P_final * f) + seguro_vida + cuota_aval_mensual, 0)
            uso_matriz = False

        return {
            "cuota_mensual": float(cuota_mensual),
            "total_pagar": float(cuota_mensual * plazo_meses),
            "capital_financiado": float(P_final),
            "seguro_vida": float(seguro_vida),
            "cuota_aval": float(cuota_aval_mensual),
            "plazo_meses": plazo_meses,
            "entidad": entidad,
            "uso_matriz": uso_matriz,
        }

    def _get_matrix_row(self, entity_id: str, moto_cc: float, category: str = "motos") -> Optional[Dict[str, Any]]:
        """Lookup the matching row in the financial matrix."""
        matrix = self._config_service.get_financial_matrix(entity_id)
        if not matrix: return None
        matching_rows = []
        import math
        cc_val = math.floor(float(moto_cc))
        for row in matrix:
            min_cc = math.floor(float(row.get("minCC", 0)))
            max_cc = math.floor(float(row.get("maxCC", 9999)))
            if min_cc <= cc_val <= max_cc:
                matching_rows.append(row)
        if not matching_rows: return None
        matching_rows.sort(key=lambda x: float(x.get("minCC", 0)), reverse=True)
        return matching_rows[0]

    def _get_insurance_monthly(self, entity_id: str, financed_amount: float) -> float:
        """Calculate monthly life insurance based on entity configuration."""
        try:
            entity_config = self._config_service.get_financial_entity_config(entity_id)
            if "lifeInsuranceValue" in entity_config:
                return float(entity_config.get("lifeInsuranceValue", 0))
            
            fin_config = self._config_service.get_financial_config()
            mode = fin_config.get("life_insurance_mode", "fixed")
            if mode == "rate":
                rate = float(fin_config.get("life_insurance_rate", 0.000806))
                return financed_amount * rate
            else:
                return float(fin_config.get("life_insurance_monthly", 15000))
        except Exception as e:
            logger.warning(f"⚠️ [FINANCIAL_SERVICE] Error calculating life insurance for {entity_id}, falling back to 15000.0: {e}", exc_info=True)
            return 15000.0 # Baseline fallback

    # Alias for legacy compatibility
    calcular_cuota = calculate_payment

    def evaluate_profile(self, profile_data: Optional[Dict[str, Any]] = None, entidad: Optional[str] = None, reportes: Optional[str] = None, **kwargs) -> Dict[str, Any]:
        """
        Evaluate financial profile and determine best strategy (SSOT).
        Supports both dict input and direct keyword arguments.

        WHY [BOT-ARQ-E2E-095]: El bloque de acceso a 'partners' está blindado con
        try/except + logger.exception para garantizar que un documento ausente o
        vacío en Firestore no colapse el agentic loop antes de emitir trazas a
        Langfuse. Si la configuración falla, se usa '#' como fallback de link_url.
        """
        data = profile_data or kwargs
        # Capture from parameters if not present in profile_data/kwargs
        entidad = entidad or data.get("entidad")
        reportes = reportes or data.get("reportes")
        
        logger.info(f"Evaluating profile with explicit entidad: {entidad}, reportes: {reportes}")

        # [BOT-QA-REVISION-099] Align parameters to EXTRACTION_SCHEMA strict keys: 'ocupacion' and 'datacredito'
        ocupacion = data.get("ocupacion", data.get("ocupacion_y_contrato", data.get("labor_type", "")))
        datacredito = data.get("datacredito", data.get("historial_datacredito", data.get("credit_history", "")))
        # [BOT-BUILD-SCORING-TOOLPATH-103] Contrato como campo de primera clase.
        contrato = data.get("contrato", data.get("tipo_contrato", data.get("tipo_de_contrato", "")))

        ingresos = data.get(
            "ingresos_demostrables",
            data.get("ingresos_mensuales", data.get("income", "")),
        )
        score = self._scoring_service.calculate_score(
            ocupacion_y_contrato=ocupacion,
            historial_datacredito=datacredito,
            ingresos_demostrables=str(ingresos),
            plan_celular=data.get("plan_celular", data.get("phone_plan", "")),
            contrato=contrato or None,
        )
        
        strategy_info = self._scoring_service.determine_strategy(
            score=score,
            tiene_gas_natural=data.get("tiene_gas_natural", data.get("has_gas_natural", False)),
            historial_datacredito=datacredito,
            mora_y_paz_salvo=data.get("mora_y_paz_salvo", "")
        )

        # [BOT-BUILD-CIERRE-RUTA-LEGACY-H1] Capa A: el motor legacy debe exponer
        # la ruta canónica de cierre (4 rutas), no solo la estrategia histórica.
        # `determine_strategy` devuelve BANCO para score >= 700, pero la doctrina
        # de cierre manda R2 para 500-749. La ruta se resuelve con el SSOT y se
        # agrega al contrato sin alterar strategy/entity/link_url.
        gas_raw = data.get("tiene_gas_natural", data.get("has_gas_natural", False))
        try:
            cierre_ruta = self._scoring_service.resolve_cierre_route(score, gas_raw)
            if cierre_ruta not in (1, 2, 3, 4):
                cierre_ruta = None
        except Exception:
            logger.exception(
                "[CIERRE-RUTA-LEGACY-H1] Fallo resolviendo cierre_ruta en "
                "evaluate_profile; se devuelve None (la rama legacy de ai_brain "
                "hará fail-closed a R2)."
            )
            cierre_ruta = None

        # [BOT-ARQ-E2E-095] Blindaje de partners: si Firestore devuelve {} o falla,
        # se registra traza forense y se usa fallback '#' para no colapsar el runtime.
        link_url = "#"
        try:
            partners = self._config_service.get_partners_config()
            if partners and strategy_info.get("link_key"):
                link_url = partners.get(strategy_info["link_key"], "#")
        except Exception as e:
            logger.exception(
                f"[BOT-ARQ-E2E-095] Fallo al obtener partners config en evaluate_profile. "
                f"Usando link_url='#' como fallback. entity={strategy_info.get('entity')}, "
                f"link_key={strategy_info.get('link_key')} | Error: {e}"
            )
        
        requires_documents = False
        if strategy_info.get("entity") in ["Brilla de Gases", "Brilla"]:
            link_url = None
            requires_documents = True

        # [BOT-PONYTAIL-200] Compute ponytail_score from credit score
        # Clamped to [0-100] and returned as STRING for schema consistency
        # This runs in parallel to the existing credit flow — no mutation of historical fields
        ponytail_score_val = ""
        try:
            if isinstance(score, (int, float)):
                ponytail_score_val = str(max(0, min(100, int(round(float(score))))))
                logger.info(f"🐴 [PONYTAIL] evaluate_profile computed ponytail_score: {ponytail_score_val}")
        except Exception as e:
            logger.warning(f"⚠️ [PONYTAIL] Failed to compute ponytail_score in evaluate_profile: {e}")

        return {
            "score": score,
            "strategy": strategy_info["strategy"],
            "entity": strategy_info["entity"],
            "rate_key": strategy_info["rate_key"],
            "link_url": link_url,
            "requires_aval": strategy_info["requires_aval"],
            "is_fallback": strategy_info.get("is_fallback", False),
            "requires_documents": requires_documents,
            "explanation": f"Basado en tu perfil (Score: {score}), la mejor opción es {strategy_info.get('entity', 'N/A')}.",
            "entidad": entidad,
            "reportes": reportes,
            "cierre_ruta": cierre_ruta,
            "ponytail_score": ponytail_score_val
        }

    def resolve_cierre_route(self, score: int, tiene_gas_natural: Any = False) -> int:
        """
        [BOT-BUILD-CIERRE-RUTA-LEGACY-H1] Delegación al SSOT de rutas de cierre.

        La rama legacy de ai_brain usa este método para resolver la ruta cuando
        el motor no la expone (mocks o contratos antiguos). La fuente de verdad
        sigue siendo ScoringService.resolve_cierre_route.
        """
        return self._scoring_service.resolve_cierre_route(score, tiene_gas_natural)

    # Alias for legacy compatibility
    evaluar_perfil = evaluate_profile

    def simulate_credit(self, text: str, catalog: List[Dict]) -> str:
        """
        Simulate a credit based on user input text (Robust extraction).
        """
        try:
            # Extract entities
            moto_obj = self._extract_moto(text, catalog)
            inicial = self._extract_money(text)
            
            # Logic flow based on extracted data
            if moto_obj and inicial > 0:
                return self._generate_full_simulation_response(moto_obj, inicial)
            
            elif moto_obj:
                return f"""
🏍️ **Simulación para {moto_obj.get('name', 'tu moto')}**

El precio de referencia es ${moto_obj.get('price', 0):,.0f}.

💰 **¿Cuánto te gustaría dar de inicial?**
Por ejemplo: "Doy 1 millón" o "Tengo 500mil".
                """.strip()
                
            elif inicial > 0:
                formatted_inicial = f"${inicial:,.0f}"
                return f"""
💰 Entendido, tienes una inicial de **{formatted_inicial}**.

🏍️ **¿Para qué moto te gustaría hacer la simulación?**
(Ej: NKD 125, Sport 100, Victory Black, MRX 150)
                """.strip()
                
            else:
                return self._generate_generic_response()
            
        except Exception as e:
            logger.error(f"❌ Error in credit simulation: {str(e)}")
            return "Lo siento, hubo un error al procesar tu solicitud de crédito. Por favor intenta nuevamente indicando la moto y la inicial."

    def _generate_generic_response(self) -> str:
        """Return generic response when no entities are detected."""
        try:
            financial_config = self._config_service.get_financial_config()
        except Exception as e:
            logger.exception(f"[BOT-ARQ-E2E-095] Fallo al obtener financial_config en _generate_generic_response: {e}")
            financial_config = {}
        tasa_banco = financial_config.get("tasa_nmv_banco", 1.87)
        tasa_brilla = 1.95  # Crédito Brilla rate
        
        # [BOT-ARQ-E2E-095] Blindaje de partners: fallback seguro si Firestore vacío.
        link_brilla = "#"
        try:
            partners_config = self._config_service.get_partners_config()
            link_brilla = partners_config.get("link_brilla", "#") if partners_config else "#"
        except Exception as e:
            logger.exception(f"[BOT-ARQ-E2E-095] Fallo al obtener partners_config en _generate_generic_response: {e}")
            
        return f"""
🏍️ **Simulación de Crédito - Tienda Las Motos**

Para ofrecerte la mejor opción de financiación, necesito algunos datos:

📋 **Información Requerida**:
1. ¿Qué moto te interesa? (Ej: NKD 125, Sport 100)
2. ¿Cuánto puedes dar de inicial?

💳 **Nuestras Tasas**:
- Banco de Bogotá: {tasa_banco}% mensual (perfil bancario)
- Crédito Brilla: {tasa_brilla}% mensual (con servicio de gas) [Más info]({link_brilla})

📱 **Ejemplo**: "Quiero la NKD 125 y tengo 1 millón de inicial"
        """.strip()

    def _extract_moto(self, text: str, catalog: List[Dict]) -> Optional[Dict]:
        """Extract motorcycle object from text using catalog matching."""
        if not catalog: return None
        text_lower = text.lower()
        best_match = None
        max_len = 0
        
        for moto in catalog:
            moto_id = moto.get('id', '').lower()
            moto_name = moto.get('name', '').lower()
            
            if moto_name and moto_name in text_lower:
                if len(moto_name) > max_len:
                    max_len = len(moto_name)
                    best_match = moto
            elif moto_id and moto_id in text_lower:
                if len(moto_id) > max_len:
                    max_len = len(moto_id)
                    best_match = moto
        return best_match

    def _extract_money(self, text: str) -> float:
        """Extract monetary value from text (v1.4.0 robust)."""
        text_lower = text.lower()
        try:
            clean_text = text_lower.replace('$', '').replace('.', '').replace(',', '')
            
            millones_match = re.search(r'(\d+)\s*(?:millones|millon|millón)', clean_text)
            if millones_match: return float(millones_match.group(1)) * 1_000_000
            
            if "un millón" in text_lower or "un millon" in text_lower: return 1_000_000.0

            mil_match = re.search(r'(\d+)\s*(?:mil|k)', clean_text)
            if mil_match: return float(mil_match.group(1)) * 1_000
                
            context_match = re.search(r'(?:inicial|cuota|pie|tengo|doy)\s*(?:de)?\s*\$?\s*([\d\.,]+)', text_lower)
            if context_match:
                val_str = context_match.group(1).replace('.', '').replace(',', '')
                if val_str.isdigit(): return float(val_str)

            numbers = re.findall(r'\d+', clean_text)
            for num in numbers:
                val = float(num)
                if val >= 100_000: return val
            return 0.0
        except Exception as e:
            logger.warning(f"⚠️ [FINANCIAL_SERVICE] Error parsing inicial text '{text_lower}': {e}", exc_info=True)
            return 0.0

    def _generate_full_simulation_response(self, moto: Dict, inicial: float) -> str:
        """Generate full simulation response with parity v1.4.0."""
        precio_moto = float(moto.get('price', 0))
        nombre_moto = moto.get('name', 'Moto')
        
        try:
            cc_raw = moto.get('cc') or moto.get('displacement') or moto.get('cilindraje') or 0
            moto_cc = float(re.sub(r'[^\d.]', '', str(cc_raw))) if cc_raw else 0.0
        except: moto_cc = 0.0
            
        category = moto.get('category', 'motos')
        if precio_moto <= 0: return f"Lo siento, no tengo el precio para la {nombre_moto}."
            
        loan_amount = precio_moto - inicial
        if loan_amount <= 0: return f"¡Genial! Con esa inicial cubres el valor total de la {nombre_moto}."
            
        entidad_default = "Brilla de Gases"
        
        reg_cost = float(self._config_service.get_registration_cost(cc=moto_cc, category=category))
        base_price = max(precio_moto - reg_cost, 0.0)
        
        plan_24 = self.calculate_payment(base_price, inicial, 24, entidad=entidad_default, moto_cc=moto_cc, category=category)
        plan_36 = self.calculate_payment(base_price, inicial, 36, entidad=entidad_default, moto_cc=moto_cc, category=category)
        plan_48 = self.calculate_payment(base_price, inicial, 48, entidad=entidad_default, moto_cc=moto_cc, category=category)

        tasa_mensual = plan_24.get("tasa_aplicada", 1.91)

        def _format_plan(plan: Dict[str, Any]) -> str:
            """[BOT-BUILD-FINANCIAL-PARITY-154V2] Copy bifásico (opción B):
            cuota del año 1 como titular + nota explícita del año 2+."""
            first = plan.get("cuota_mensual", 0)
            second = plan.get("cuota_ano_2_plus")
            if second is not None and abs(float(second) - float(first)) >= 1:
                return f"${first:,.0f} / mes (desde el mes 13: ${second:,.0f})"
            return f"${first:,.0f} / mes"

        return f"""
🏍️ **Simulación para {nombre_moto}**

💰 **Valor Moto:** ${precio_moto:,.0f}
💵 **Inicial:** ${inicial:,.0f}
📉 **Saldo a financiar:** ${loan_amount:,.0f}

**Opciones de Cuota Mensual** (Aprox.*):
🗓️ **24 meses:** {_format_plan(plan_24)}
🗓️ **36 meses:** {_format_plan(plan_36)}
🗓️ **48 meses:** {_format_plan(plan_48)}

_*La cuota de los meses 1–12 incluye la cobertura del crédito; desde el mes 13 se reduce. Cálculo basado en tasa de {tasa_mensual}% MV. Incluye SOAT y Matrícula._

📱 ¿Te gustaría iniciar el estudio de crédito? Responde **SÍ** para continuar.
        """.strip()

    # Alias for legacy compatibility
    simular_credito = simulate_credit

# Global singleton instance
financial_service = FinancialService()
