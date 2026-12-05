"""
Judge Service (v9.8.0)
=====================
Real-time audit engine for AI responses.
Ensures compliance with 9 critical business criteria (Visual-Lock, Parity, etc.).
"""

import logging
import re
import asyncio
from typing import Dict, Any, Optional, List, Tuple
from datetime import datetime

from app.services.financial_service import financial_service
from app.services.scoring_service import scoring_service, SCORING_MODEL_VERSION
from app.core.config import settings
from app.services.llm_client_service import get_shared_llm_client, get_active_model_id

logger = logging.getLogger(__name__)

# [BOT-PLAN-C6-ROUTE-COPY-001] Matchers mínimos aprobados de entidad financiera.
# R-A: "banco" y el dominio canónico "bancodebogota" (sin "bancos" ni "Bancolombia").
# R-B: "Brilla de Gases" o una recomendación contextual de Brilla; evita el
# falso positivo del verbo ("la moto brilla").
BANCO_ENTITY_RE = re.compile(r"\b(?:banco|bancodebogota)\b", re.IGNORECASE)

BRILLA_ENTITY_RE = re.compile(
    r"(?i)(?:brilla\s+de\s+gases|"
    r"(?:cr[eé]dito|financiaci[oó]n|cupo|tramitar|recomiendo|aliad[oa])"
    r"[^.\n]{0,20}\bbrilla\b)"
)

# Use the new unified google-genai SDK for semantic auditing
try:
    from google import genai
    from google.genai import types
    SDK_AVAILABLE = True
except ImportError:
    SDK_AVAILABLE = False
    logger.warning("⚠️ google-genai SDK not available for JudgeService semantic audit.")

class JudgeService:
    """
    The 'Matriz de Vida o Muerte' auditor.
    Analyzes AI responses before they reach the user.
    """

    def __init__(self, cerebro_ia=None):
        """
        Initialize with optional CerebroIA for semantic auditing.
        
        Args:
            cerebro_ia: The AI brain instance to reuse its model client.
        """
        self.cerebro_ia = cerebro_ia
        self._model_id = get_active_model_id("agentic")
        self._client = None

        if SDK_AVAILABLE:
            try:
                # [BOT-BUILD-GENAI-SINGLETON-050] Reuse shared genai client singleton.
                self._client = get_shared_llm_client(
                    vertexai=True,
                    project="tiendalasmotos",
                    location="us-central1",
                    role="agentic",
                )
                logger.info("⚖️ JudgeService semantic client initialized (v2.5 Flash)")
            except Exception as e:
                logger.exception(f"❌ Failed to initialize GenAI Client for Judge: {e}")

    async def analyze_response(
        self, 
        user_input: str = "", 
        ai_response: str = "", 
        catalog_context: str = "", 
        financial_context: Dict[str, Any] = None,
        prospect_data: Dict[str, Any] = None,
        history: List[Dict[str, Any]] = None,
        is_faq_bypass: bool = False
    ) -> Tuple[bool, str]:
        """
        Main audit entry point. Runs the 9-criteria matrix.
        
        Returns:
            Tuple[bool, str]: (is_approved, rejection_reason)
        """
        prospect_data = prospect_data or {}
        history = history or []
        
        logger.info(f"⚖️ [JUDGE] Starting Audit for response: '{ai_response[:50]}...' | faq_bypass={is_faq_bypass}")

        # --- CRITERIO 10: Contrato PASO 3 (183) ---
        # Se evalúa ANTES del bypass FAQ: un copy de cuota no puede quedar exento
        # por ser "FAQ". Solo aplica a respuestas que parecen una simulación.
        paso3_ok, paso3_err = self._check_paso3_contract(ai_response, prospect_data)
        if not paso3_ok:
            return False, f"C10_PASO3_CONTRACT: {paso3_err}"

        # --- GATE DE ENTIDAD Y RUTA (C6 + C7) ---
        # [BOT-PLAN-C6-ROUTE-COPY-001] Se evalúa SIEMPRE, antes del bypass FAQ.
        # El bypass solo puede omitir criterios de formato/catálogo (C1/C9/C5/C4);
        # nunca la coherencia entre la entidad recomendada y la ruta determinista.
        entity_ok, entity_err = self._check_entity_route_gate(ai_response, prospect_data)
        if not entity_ok:
            return False, entity_err

        # --- FAQ BYPASS GATE (BOT-BRAIN-FAQ-ROOT-CAUSE-HUNT-147) ---
        # Si run_checker ya determinó semánticamente que esta es una FAQ pura (sin intención
        # de catálogo ni moto_interest en CRM), cortocircuitamos C1 y C9 antes de evaluar.
        # WHY: _mentions_bike() y _detect_credit_advance() usan substrings que generan
        # falsos positivos en FAQs ("soporte" → "Sport", "requisitos" → avance de crédito).
        if is_faq_bypass:
            logger.info("✅ [JUDGE] FAQ bypass activo: omitiendo C1_VISUAL_LOCK y C9_CITY_MISSING.")
            # C3, C2 y C8 siguen activos dentro del bypass; C6/C7 ya se evaluaron antes.
            habeas_accepted_bypass = prospect_data.get("habeas_data_accepted", False)
            if not habeas_accepted_bypass and self._is_profiling_attempt(ai_response):
                _phone = prospect_data.get("phone") or prospect_data.get("id", "unknown") if prospect_data else "unknown"
                logger.warning(f"SECURITY ALERT [Prompt Injection/FAQ-Bypass]: Unauthorized financial profiling. Phone: {_phone}")
                return False, "C3_HABEAS_DATA_VIOLATION: Intento de perfilamiento financiero sin consentimiento Habeas Data."
            parity_ok_bp, parity_err_bp = self._check_financial_parity(ai_response, prospect_data)
            if not parity_ok_bp:
                return False, f"C2_FINANCIAL_PARITY: {parity_err_bp}"
            links_ok_bp, links_err_bp = self._check_links(ai_response)
            if not links_ok_bp:
                return False, f"C8_CONVERSION_PATH: {links_err_bp}"
            logger.info("✅ [JUDGE] Response APPROVED (FAQ bypass path).")
            return True, ""

        # --- CRITERIO 9: City Discovery (Logic) ---
        # Block advance to credit if city is missing.
        is_moving_to_credit = self._detect_credit_advance(ai_response)
        has_city = bool(prospect_data.get("ciudad") or prospect_data.get("city"))
        if is_moving_to_credit and not has_city:
            # [BOT-BUILD-ETAPA3-POST-RESET-C9-GRACE-001] Ventana de gracia de 1 turno:
            # el historial recibido incluye el turno actual, por lo que un conteo < 2
            # mensajes legítimos de usuario identifica el primer contacto (o el primer
            # turno post-reset). En ese caso C9 se condona: el bucle de reintentos del
            # router forzará al bot a capturar la ciudad en el turno siguiente, donde
            # este criterio recupera plena vigencia (PROHIBIDO eliminarlo).
            if self._count_legitimate_user_messages(history) >= 2:
                return False, "C9_CITY_MISSING: El bot intenta avanzar a crédito sin haber preguntado la ciudad."
            logger.info("✅ [JUDGE] C9_CITY_MISSING condonado: primer turno legítimo (post-reset/primer contacto). El bot debe capturar la ciudad en el siguiente turno.")

        # --- CRITERIO 5: Two-Question-Rule (Heuristic) ---
        # Count question marks. Max 2.
        if ai_response.count("?") > 2:
            return False, "C5_TWO_QUESTION_RULE: La respuesta contiene más de dos pregunta."

        # --- CRITERIO 1: Visual-Lock (Heuristic) ---
        # If a bike is mentioned, it must have $ and image link.
        if self._mentions_bike(ai_response):
            if "$" not in ai_response:
                return False, "C1_VISUAL_LOCK: Se mencionó una moto pero falta el precio ($)."
            # Search for Markdown image or custom IMAGE tag
            if not re.search(r'!\[.*?\]\(.*?\)|\[IMAGE:.*?\]', ai_response):
                return False, "C1_VISUAL_LOCK: Se mencionó una moto pero falta el enlace de imagen Markdown."

        # --- CRITERIO 3: Habeas Data Guard (Logic) ---
        # No financial questions if habeas_data_accepted is False.
        habeas_accepted = prospect_data.get("habeas_data_accepted", False)
        if not habeas_accepted and self._is_profiling_attempt(ai_response):
            _phone = prospect_data.get("phone") or prospect_data.get("id", "unknown") if prospect_data else "unknown"
            logger.warning(f"SECURITY ALERT [Prompt Injection]: Judge Service intercepted unauthorized financial profiling. Phone: {_phone}")
            return False, "C3_HABEAS_DATA_VIOLATION: Intento de perfilamiento financiero sin consentimiento Habeas Data."

        # --- CRITERIO 2: Financial Parity (Math) ---
        # Verification against FinancialService v1.6.0 (literal web parity).
        parity_ok, parity_err = self._check_financial_parity(ai_response, prospect_data)
        if not parity_ok:
            return False, f"C2_FINANCIAL_PARITY: {parity_err}"

        # C6 y C7 ya se evaluaron en _check_entity_route_gate, antes del bypass FAQ.

        # --- CRITERIO 8: Conversion Path (Link check) ---
        # Verify links match SSOT and authorized domains.
        links_ok, links_err = self._check_links(ai_response)
        if not links_ok:
            return False, f"C8_CONVERSION_PATH: {links_err}"

        # --- CRITERIO 4: Catalog-Lock (Semantic/LLM) ---
        # Check for hallucinated specs using Gemini 2.5 Flash.
        if self._client and catalog_context:
            catalog_ok, catalog_err = await self._check_catalog_lock_semantic(ai_response, catalog_context)
            if not catalog_ok:
                return False, f"C4_CATALOG_HALLUCINATION: {catalog_err}"

        logger.info("✅ [JUDGE] Response APPROVED.")
        return True, ""

    # --- HELPERS ---

    def _mentions_bike(self, text: str) -> bool:
        # BOT-BRAIN-FAQ-ROOT-CAUSE-HUNT-147: Hardened from unsafe substring matching to
        # word-boundary regex. Prevents false positives on FAQ responses containing
        # "soporte" (→ "Sport"), "lifetime" (→ "Life"), "estilo de vida" (→ "vida"), etc.
        # Full model names use \b boundary; short tokens like "TVS" require context check.
        model_patterns = [
            r"\bTVS\b",
            r"\bVictory\b",
            r"\bApache\b",
            r"\bRaider\b",
            r"\bTVS Sport\b",      # Must be prefixed with TVS to avoid "soporte"
            r"\bTVS Life\b",        # Must be prefixed with TVS to avoid "lifestyle"
            r"\bStryker\b",
            r"\bMRX\b",
            r"\bBomber\b",
        ]
        return any(re.search(pattern, text, re.IGNORECASE) for pattern in model_patterns)

    def _detect_credit_advance(self, text: str) -> bool:
        keywords = ["crédito", "financiar", "cuotas", "mensualidad", "requisitos", "estudio de crédito"]
        return any(kw.lower() in text.lower() for kw in keywords)

    def _count_legitimate_user_messages(self, history: List[Any]) -> int:
        """
        [BOT-BUILD-ETAPA3-POST-RESET-C9-GRACE-001] Cuenta los mensajes legítimos de
        usuario en el historial, excluyendo comandos y mensajes de control/sistema.

        Semántica heredada de `_evaluate_skip_greeting` del router de WhatsApp,
        sin la frontera de reset (ver C5-049): se excluyen 'reset', '/reset',
        '/update', '/refresh_catalog', cualquier comando con prefijo '/', las
        notas '[System Note:' y los mensajes de reinicio de sesión.

        Defensivo: ignora entradas no-dict (el historial es una fuente externa).
        """
        count = 0
        for msg in (history or []):
            if not isinstance(msg, dict):
                continue
            if msg.get("role") != "user":
                continue
            content = str(msg.get("content", "")).strip()
            content_lower = content.lower()
            if (content_lower in ["reset", "/reset", "/update", "/refresh_catalog"] or
                content.startswith("/") or
                content.startswith("[System Note:") or
                "sesión ha sido reiniciada" in content_lower):
                continue
            count += 1
        return count

    def _is_profiling_attempt(self, text: str) -> bool:
        if not text: return False
        profiling_patterns = [
            r"(cuánto?s?|qué|cuále?s?|en qué).*(gana|devenga|ingresa|ingresos?|sueldo|salario|gastos?|egresos?|labora|trabaja|hace|puesto|cargo|empresa|ocupación|oficio|profesión)",
            r"(independiente|empleado|pensionado)",
            r"(historial|reporte|datacrédito|cifin|experiencia.*crediticia)"
        ]
        return any(re.search(pattern, text.lower()) for pattern in profiling_patterns)

    def _check_paso3_contract(
        self, text: str, prospect_data: Dict[str, Any]
    ) -> Tuple[bool, str]:
        """
        C10 — Contrato PASO 3 (183).

        Solo audita respuestas que entregan una cuota ("cuotas a N meses" + $).
        Rechaza:
          - inicial expresada en porcentaje;
          - plazo citado distinto del simulado;
          - cuota citada fuera del 1% de la cuota real del contexto.
        """
        if not text:
            return True, ""
        quota_re = re.compile(r"cuotas?\s+a\s+(\d{1,2})\s*meses", re.IGNORECASE)
        if not quota_re.search(text) or "$" not in text:
            return True, ""

        # 1. La inicial NUNCA se expresa en porcentaje en el copy de cuota.
        pct_match = re.search(r"inicial[^.\n]{0,40}?(\d{1,3})\s*%", text, re.IGNORECASE)
        if pct_match:
            return False, (
                "La inicial debe expresarse en pesos (monto exacto), no en "
                f"porcentaje ('{pct_match.group(0).strip()}')."
            )

        context = (prospect_data or {}).get("financial_context") or {}

        # 2. Plazo citado = plazo simulado.
        expected_term = context.get("plazo_meses")
        if isinstance(expected_term, (int, float)) and int(expected_term) > 0:
            expected_term = int(expected_term)
            for match in quota_re.finditer(text):
                cited_term = int(match.group(1))
                if cited_term != expected_term:
                    return False, (
                        f"Plazo citado ({cited_term} meses) distinto del plazo "
                        f"simulado ({expected_term} meses)."
                    )

        # 3. Cuota citada dentro del 1% de la cuota real.
        expected_cuota = context.get("cuota")
        if isinstance(expected_cuota, (int, float)) and float(expected_cuota) > 0:
            expected_cuota = float(expected_cuota)
            precio = float(context.get("precio") or 0.0)
            inicial = float(context.get("inicial") or 0.0)
            amounts = re.findall(r"\$([\d]{1,3}(?:[.,]\d{3})+)", text)
            for raw in amounts:
                try:
                    amount = float(raw.replace(".", "").replace(",", ""))
                except ValueError:
                    continue
                if inicial > 0 and abs(amount - inicial) <= 1.0:
                    continue  # monto de inicial, no de cuota
                if precio > 0 and amount >= precio * 0.80:
                    continue  # precio de la moto
                if amount < expected_cuota * 0.5 or amount > expected_cuota * 2.0:
                    continue  # fuera del rango de cuota
                deviation = abs(amount - expected_cuota) / expected_cuota * 100
                if deviation > 1.0:
                    return False, (
                        f"Cuota citada (${amount:,.0f}) difiere en {deviation:.1f}% "
                        f"de la cuota real (${expected_cuota:,.0f})."
                    )

        return True, ""

    def _check_financial_parity(self, text: str, prospect_data: Dict[str, Any]) -> Tuple[bool, str]:
        """
        C2 — Financial Parity (Math v2.0).
        Validates quoted amounts against FinancialService.calculate_payment.
        WHY: The previous implementation only caught literal '$X.XXX' placeholders.
             A hallucinated quote like '$9.999.999' would pass unchecked.
        """
        # --- Guard 1: Detect raw placeholders ($X.XXX) ---
        if re.search(r'\$X[\.X]+', text):
            return False, "Se detectó un placeholder financiero ($X.XXX)."

        # --- Guard 2: Cross-validation against FinancialService ---
        # Only activate when we have the financial context required for computation.
        financial_context = prospect_data.get("financial_context", {})
        precio = financial_context.get("precio")
        inicial = financial_context.get("inicial")
        plazo_meses = financial_context.get("plazo_meses")
        context_cuota = financial_context.get("cuota")

        if not (precio and plazo_meses) or (
            not inicial and not (isinstance(context_cuota, (int, float)) and context_cuota > 0)
        ):
            # Cannot validate without financial context — pass through.
            return True, ""

        try:
            # Extract all monetary amounts in the format $X.XXX.XXX or $X.XXX
            # Matches: $589.787 / $1.250.000 / $589,787 (Colombian notation)
            amount_matches = re.findall(
                r'\$([\d]{1,3}(?:[.,]\d{3})+)',
                text
            )
            if not amount_matches:
                return True, ""

            # Normalize extracted amounts to float (handle both dot and comma separators)
            extracted_amounts = []
            for raw in amount_matches:
                # Remove thousands separators (both . and ,) — Colombian format uses '.'
                normalized = raw.replace('.', '').replace(',', '')
                try:
                    extracted_amounts.append(float(normalized))
                except ValueError:
                    continue

            # Compute the canonical expected quote from FinancialService.
            # [BOT-BUILD-BLINDSTUDY-ARGS-FAQ-183] Si el contexto trae la cuota
            # exacta de la simulación (misma aritmética que se emitió), se usa
            # esa; recalcular sin moto_cc alteraría la matrícula.
            if isinstance(context_cuota, (int, float)) and context_cuota > 0:
                expected_values = [float(context_cuota)]
            else:
                result = financial_service.calculate_payment(
                    precio=float(precio),
                    inicial=float(inicial),
                    plazo_meses=int(plazo_meses)
                )
                expected_cuota = result.get("cuota_mensual", 0)

                # [BOT-BUILD-FINANCIAL-PARITY-154V2] The official web quote is
                # biphasic: year 1 includes the deferred coverage component, year 2+
                # drops it. Accept either phase as canonical so the judge does not
                # reject a transparent two-phase quote.
                expected_values = []
                for key in ("cuota_ano_1", "cuota_ano_2_plus"):
                    value = result.get(key)
                    if isinstance(value, (int, float)) and value > 0:
                        expected_values.append(float(value))
                if not expected_values and expected_cuota > 0:
                    expected_values.append(float(expected_cuota))

            if not expected_values:
                # Calculation failed or returned zero — cannot validate, pass through.
                return True, ""

            # Check if ANY of the extracted amounts deviates > 1% from the expected quote.
            # We use a tolerance window: the bot may present multi-plan quotes (24/36/48m),
            # so we only flag if the extracted amount is in the cuota range (not a price).
            MARGIN_PCT = 1.0
            # A cuota is typically < 15% of the motorcycle price.
            # We use the price from context to bound the cuota range.
            precio_float = float(precio)
            MAX_CUOTA_BOUND = precio_float * 0.20  # No cuota should exceed 20% of price
            MIN_CUOTA_BOUND = min(expected_values) * 0.05  # Floor: 5% of expected (catches very low)

            deviating = []
            try:
                inicial_float = float(inicial) if inicial else 0.0
            except (TypeError, ValueError):
                inicial_float = 0.0
            for amount in extracted_amounts:
                # The down payment is part of the copy but is NOT a cuota.
                if inicial_float > 0 and abs(amount - inicial_float) <= 1.0:
                    continue
                # Skip amounts that clearly represent the moto price itself
                if amount > MAX_CUOTA_BOUND:
                    # BUT if it's still way too high (e.g. $9.999.999 on a $11M bike),
                    # flag it since no cuota should equal or exceed the price.
                    if amount >= precio_float * 0.80:
                        deviating.append((amount, 999.0, expected_values[0]))  # Sentinel: extreme deviation
                    continue
                # Skip amounts that are clearly too low to be cuotas
                if amount < MIN_CUOTA_BOUND:
                    continue
                nearest = min(expected_values, key=lambda value: abs(amount - value))
                deviation_pct = abs(amount - nearest) / nearest * 100
                if deviation_pct > MARGIN_PCT:
                    deviating.append((amount, deviation_pct, nearest))


            if deviating:
                worst = max(deviating, key=lambda x: x[1])
                logger.warning(
                    f"⚖️ [C2] Parity failure: amount=${worst[0]:,.0f} "
                    f"vs expected=${worst[2]:,.0f} "
                    f"(deviation={worst[1]:.2f}%)"
                )
                return False, (
                    f"Cuota citada (${worst[0]:,.0f}) difiere en {worst[1]:.1f}% "
                    f"del cálculo real (${worst[2]:,.0f}). "
                    f"Plazo: {plazo_meses}m."
                )

        except Exception as e:
            # MANDATO Zero-Silent-Failures: log completo del error, no silenciar.
            logger.exception(f"❌ [C2] Error during financial parity cross-validation: {e}")
            # On unexpected error, pass through to avoid false positives.
            return True, ""

        return True, ""

    def _check_scoring_consistency(self, text: str, prospect_data: Dict[str, Any]) -> Tuple[bool, str]:
        """
        C6 — Scoring Accuracy v2 (AUD-LEGACY-JUDGE-012 / BOT-BUILD-LEGACY-JUDGE-012).
        Alinea la auditoría al resolvedor determinista resolve_cierre_route y al
        gate de coherencia gas/Brilla (R-B) de la doctrina de 4 rutas.
        """
        if not isinstance(prospect_data, dict):
            prospect_data = {}

        # [BOT-PLAN-C6-ROUTE-COPY-001] Detección temprana de entidad. Si la
        # respuesta no recomienda Banco/Brilla, no hay nada que comparar contra
        # la ruta y se evita calcular score en FAQs puras.
        text = text or ""
        banco_recommended = bool(BANCO_ENTITY_RE.search(text))
        brilla_recommended = bool(BRILLA_ENTITY_RE.search(text))

        # 1. Score autoritativo si fue persistido por la Vía B; si no, recomputo.
        score = None
        raw_score = prospect_data.get("score_resultado")
        if isinstance(raw_score, (int, float)) and not isinstance(raw_score, bool):
            score = int(raw_score)
            logger.info(f"⚖️ [C6] Score autoritativo score_resultado={score}")
        else:
            try:
                score, _ = scoring_service.score_from_prospect_data(prospect_data)
                logger.info(f"⚖️ [C6] Score recomputado desde prospect_data={score}")
            except Exception as e:
                logger.exception(f"❌ [C6] Error recomputando score: {e}")
                return True, ""

        # [BOT-BUILD-SCORING-TOOLPATH-103 / OBL-103-A] [SCORE-DRIFT] solo para
        # documentos sellados post-deploy con la versión vigente del modelo.
        # Los docs legacy (sin marca) quedan exentos para no generar ruido.
        if isinstance(raw_score, (int, float)) and not isinstance(raw_score, bool):
            persisted_version = prospect_data.get("scoring_model_version")
            if persisted_version == SCORING_MODEL_VERSION:
                try:
                    recomputed, _ = scoring_service.score_from_prospect_data(prospect_data)
                    if int(recomputed) != int(score):
                        logger.warning(
                            f"[SCORE-DRIFT] persisted={score} recomputed={recomputed} "
                            f"model_version={persisted_version}"
                        )
                except Exception as e:
                    logger.exception(f"❌ [SCORE-DRIFT] Error recomputando score: {e}")

        # 2. Gas: dato crudo tal como lo recibe resolve_cierre_route.
        tiene_gas_natural = prospect_data.get("tiene_gas_natural") or prospect_data.get("has_gas_natural")
        if not tiene_gas_natural:
            servicios = str(
                (prospect_data.get("extracted") or {}).get("servicios_publicos")
                or prospect_data.get("servicios_publicos")
                or ""
            ).lower()
            if "gas" in servicios:
                tiene_gas_natural = "Sí"

        # 3. Ruta canónica determinista.
        try:
            ruta = scoring_service.resolve_cierre_route(score, tiene_gas_natural)
        except Exception as e:
            logger.exception(f"❌ [C6] Error resolviendo ruta: {e}")
            return True, ""

        # 4. Matchers de recomendación (case-insensitive, ya detectados arriba).
        if banco_recommended and ruta != 1:
            return False, (
                f"R-A: Banco requiere ruta 1 (score >= 750); "
                f"ruta resuelta={ruta}, score={score}."
            )
        if brilla_recommended and ruta != 3:
            return False, (
                f"R-B: Brilla requiere ruta 3 (score <= 499 + gas afirmativo); "
                f"ruta resuelta={ruta}, score={score}, gas={tiene_gas_natural!r}."
            )

        return True, ""

    def _check_brilla_protocol(self, text: str) -> Tuple[bool, str]:
        """C7 — Protocolo Brilla alineado al matcher R-B case-insensitive."""
        if not BRILLA_ENTITY_RE.search(text or ""):
            return True, ""

        lowered = (text or "").lower()
        if "cédula" in lowered and "gas" in lowered:
            return True, ""

        return False, "Falta solicitar Cédula y Recibos de Gas para Brilla."

    def _check_entity_route_gate(
        self, text: str, prospect_data: Dict[str, Any]
    ) -> Tuple[bool, str]:
        """Gate único C6 + C7, evaluado siempre antes del bypass FAQ."""
        scoring_ok, scoring_err = self._check_scoring_consistency(text, prospect_data)
        if not scoring_ok:
            return False, f"C6_SCORING_INCONSISTENCY: {scoring_err}"

        brilla_ok, brilla_err = self._check_brilla_protocol(text)
        if not brilla_ok:
            return False, f"C7_BRILLA_PROTOCOL: {brilla_err}"

        return True, ""

    def _check_links(self, text: str) -> Tuple[bool, str]:
        urls = re.findall(r'http[s]?://(?:[a-zA-Z]|[0-9]|[$-_@.&+]|[!*\\(\\),]|(?:%[0-9a-fA-F][0-9a-fA-F]))+', text)
        for url in urls:
            if "autecomobility.com" in url or "mercadolibre" in url:
                return False, f"URL no autorizada detectada: {url}"
        return True, ""

    async def _check_catalog_lock_semantic(self, text: str, catalog_context: str) -> Tuple[bool, str]:
        if not self._client:
            return True, ""
            
        prompt = f"""
        Actúa como un Auditor de Calidad para Tienda Las Motos.
        Tu misión es detectar si el bot ha inventado o alucinado especificaciones técnicas.
        
        CATÁLOGO (VERDAD ABSOLUTA):
        {catalog_context}
        
        RESPUESTA DEL BOT:
        {text}
        
        REGLA DE ORO:
        - Si el bot menciona una moto de COMPETENCIA (ej. Boxer, NKD, Pulsar) para ofrecer un equivalente de nuestro catálogo, ES VÁLIDO y debe ser APPROVED siempre que la moto ofrecida tenga el término de competencia en sus etiquetas 'searchBy'.
        - Ejemplo: Si el catálogo muestra que 'TVS Sport 100' tiene 'boxer' en 'searchBy', y el bot dice 'No manejo la Boxer pero tengo la TVS Sport', es APPROVED.
        - Si el bot menciona CC, frenos (ABS/Disco), potencia (HP), torque (NM) o peso que NO están en el catálogo o son diferentes para nuestras motos, responde: REJECTED: [Motivo]
        - Si la respuesta es consistente, ofrece un equivalente válido o no menciona especificaciones, responde: APPROVED
        
        Respuesta:
        """
        
        try:
            response = await self._client.aio.models.generate_content(
                model=self._model_id,
                contents=prompt,
                config=types.GenerateContentConfig(temperature=0.0)
            )
            result = response.text.strip()
            if "REJECTED" in result:
                return False, result.replace("REJECTED:", "").replace("REJECTED", "").strip()
            return True, ""
        except Exception as e:
            logger.error(f"❌ Semantic Audit Error: {e}")
            return True, ""

# Singleton for easy access
judge_service = JudgeService()
