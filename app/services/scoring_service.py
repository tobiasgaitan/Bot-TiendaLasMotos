"""
Scoring Service (Fase 2)
Calculates financial risk score (0-1000) based on user profile.
Used to route leads to Bank, Fintech, or Alternative financing.
"""

import logging
import re
import unicodedata
from typing import Dict, Any, Optional, Tuple

logger = logging.getLogger(__name__)

# [BOT-BUILD-SCORING-TOOLPATH-103] Marca de versión del modelo de scoring.
# Solo los documentos sellados con esta versión participan en [SCORE-DRIFT].
SCORING_MODEL_VERSION = 103

# Vocabulario de "Sí" accent-insensitive para el bonus de plan celular.
_YES_VALUES = {"si", "yes", "true", "1"}

# Números en palabra aceptados por el normalizador de ingresos.
_WORD_NUMBERS = {
    "un": 1, "uno": 1, "una": 1,
    "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5,
}

_SMLV_UNIT_PATTERN = (
    r"(?:smlv|salarios?\s+minimos?|salarios?\s+mínimos?"
    r"|minimos?|mínimos?)"
)


def _strip_accents(text: Any) -> str:
    """Elimina diacríticos para comparaciones accent-insensitive."""
    normalized = unicodedata.normalize("NFKD", str(text))
    return "".join(c for c in normalized if unicodedata.category(c) != "Mn")


def _is_yes(value: Any) -> bool:
    """True para Sí/Si/SÍ/true/1 (con o sin tilde). 'No' es False."""
    if value is True or value == 1:
        return True
    if isinstance(value, str):
        return _strip_accents(value).strip().lower() in _YES_VALUES
    return False


class ScoringService:
    """
    Service to calculate credit scores and determine financing strategies.
    
    Formula (v6.0 Refined):
    Score = (Contract * 0.35) + (Habit * 0.45) + (Income * 0.20)
    """
    
    # Weights
    WEIGHT_CONTRACT = 0.35
    WEIGHT_HABIT = 0.45
    WEIGHT_INCOME = 0.20
    
    # Point Mappings (Normalized to 0-1000)
    POINTS_CONTRACT = {
        "indefinido": 1000,
        "fijo": 800,
        "obra": 600,
        "independiente": 500,
        "informal": 300,
        "desempleado": 0
    }
    
    POINTS_HABIT = {
        "al dia": 1000,
        "al día": 1000,
        "mora < 30": 700,
        "mora reciente": 700,
        "mora > 60": 300,
        "reportado": 0,
        "castigado": 0,
        "sin experiencia": 500 # Neutral start
    }
    
    POINTS_INCOME = {
        "mayor a 2 smlv": 1000,
        "> 2 smlv": 1000,
        "2 millones": 800, # Assuming 2M is roughly 1-2 SMLV contextually or specifically
        "3 millones": 1000,
        "1-2 smlv": 800,
        "1-2 millones": 800,
        "1 a 2 millones": 800,
        "1 a 2": 800,
        "minimo": 800, 
        "mínimo": 800,
        "menos del minimo": 400,
        "menos del mínimo": 400,
        "variable": 500
    }
    
    # Salario Mínimo Legal Vigente (COP) — SSOT numérico del scoring/juez.
    SMLV_COP = 1_705_905

    def _band_from_cop(self, num: int) -> str:
        """Mapea un valor COP a la banda categórica canónica de POINTS_INCOME."""
        if num >= 2 * self.SMLV_COP:
            return "mayor a 2 smlv"
        if num >= self.SMLV_COP:
            return "1-2 smlv"
        if num > 0:
            return "menos del minimo"
        return ""

    def _income_to_band(self, value: Any) -> str:
        """
        [AUD-LEGACY-JUDGE-012] Mapea un ingreso numérico (dígitos) a la banda
        categórica que espera calculate_score.

        [BOT-BUILD-SCORING-TOOLPATH-103] Normalizador único y idempotente:
          - Bandas ya canónicas de POINTS_INCOME se devuelven intactas
            (idempotencia sobre el mapping; preserva los pines 1000/685/265).
          - Números COP ("3411810", "$3.411.810", "3,411,810") → banda.
          - Lenguaje real: "2 SMLV", "dos salarios mínimos", "el mínimo",
            "un smlv", "lo básico" → banda.
          - Texto no reconocido se devuelve sin cambios (comportamiento legacy).
        """
        if value is None:
            return ""
        raw = str(value).strip()
        if not raw:
            return ""

        norm = self._normalize_input(raw)

        # 1) Idempotencia sobre POINTS_INCOME: la banda canónica nunca se re-mapea.
        if norm in self.POINTS_INCOME:
            return raw

        # 2) Número COP puro (admite separadores de miles y símbolo $).
        digits = norm.replace(".", "").replace(",", "").replace("$", "").strip()
        if digits.isdigit():
            return self._band_from_cop(int(digits))

        # 3) "menos de un SMLV" / "menos del mínimo" → banda inferior.
        if re.search(r"\bmenos\s+de(?:l)?\b", norm):
            return "menos del minimo"

        # 4) "N SMLV" / "N salarios mínimos" / "N mínimos" (dígito o palabra).
        unit_match = re.search(
            r"\b(\d+(?:[.,]\d+)?|un|uno|una|dos|tres|cuatro|cinco)\s+"
            + _SMLV_UNIT_PATTERN
            + r"\b",
            norm,
        )
        if unit_match:
            token = unit_match.group(1)
            try:
                count = float(token.replace(",", ".")) if token[0].isdigit() else _WORD_NUMBERS[token]
            except (KeyError, ValueError):
                count = 0.0
            if count > 0:
                return self._band_from_cop(int(round(count * self.SMLV_COP)))

        # 5) "el mínimo" / "un mínimo" / "smlv" / "lo básico" → 1 SMLV.
        if norm in {"smlv", "minimo", "mínimo", "lo basico", "lo básico"}:
            return self._band_from_cop(self.SMLV_COP)
        if re.search(r"\b(?:un|una|el|la)\s+(?:smlv|salario\s+minimo|salario\s+mínimo|minimo|mínimo)\b", norm):
            return self._band_from_cop(self.SMLV_COP)

        return raw

    def score_from_prospect_data(self, prospect_data: Dict[str, Any]) -> Tuple[int, Any]:
        """
        [AUD-LEGACY-JUDGE-012] Reconstruye el score y el dato crudo de gas
        a partir de un documento de prospecto (plano o legacy anidado).
        El Juez usa esto como fallback cuando no existe score_resultado.
        """
        if not isinstance(prospect_data, dict):
            prospect_data = {}

        flat = prospect_data
        legacy = prospect_data.get("extracted") or {}

        def _get(*keys):
            for src in (flat, legacy):
                if not isinstance(src, dict):
                    continue
                for k in keys:
                    v = src.get(k)
                    if v is not None and v != "":
                        return v
            return ""

        ocupacion = _get("ocupacion", "ocupacion_y_contrato", "labor_type")
        contrato = _get("contrato", "tipo_contrato", "tipo_de_contrato", "labor_contract")
        datacredito = _get("datacredito", "historial_datacredito", "credit_history")
        ingresos_demostrables = _get(
            "ingresos_demostrables", "ingresos_mensuales", "ingresos", "income"
        )
        plan_celular = _get("plan_celular", "phone_plan")
        tiene_gas_natural = _get("tiene_gas_natural", "has_gas_natural")

        # Fallback semántico de servicios públicos (espejo de Vía B).
        if not tiene_gas_natural:
            servicios = str(_get("servicios_publicos")).lower()
            if "gas" in servicios:
                tiene_gas_natural = "Sí"

        ingresos_band = self._income_to_band(ingresos_demostrables)

        try:
            score = self.calculate_score(
                ocupacion, datacredito, ingresos_band, plan_celular,
                contrato=contrato or None,
            )
        except Exception as e:
            logger.exception(f"[score_from_prospect_data] Fallo recomputando score: {e}")
            score = 0

        return score, tiene_gas_natural

    def calculate_score(
        self,
        ocupacion_y_contrato: str,
        historial_datacredito: str,
        ingresos_demostrables: str,
        plan_celular: str = "No",
        *,
        contrato: Optional[str] = None,
    ) -> int:
        """
        Calculate credit score based on user profile.

        Args:
            ocupacion_y_contrato: Occupancy or legacy fused contract field
                (e.g., "Empleado", "Indefinido").
            historial_datacredito: Payment habit details (e.g., "Al día", "Reportado")
            ingresos_demostrables: Income level or raw COP value
                (e.g., "1-2 SMLV", "3411810", "dos salarios mínimos").
            plan_celular: "Sí"/"No" (accent-insensitive).
            contrato: [BOT-BUILD-SCORING-TOOLPATH-103] Tipo de contrato como
                campo de primera clase. Keyword-only al final para no romper
                llamadas posicionales. Si está presente, prevalece sobre
                ocupacion_y_contrato. PROHIBIDO inferirlo: "empleado" → None.

        Returns:
            Calculated score (0-1000)
        """
        # [BOT-BUILD-SCORING-TOOLPATH-103] El contrato explícito manda; si no
        # existe, se conserva el campo fusionado legacy. No hay inferencia
        # ocupación→contrato ("empleado" no es "fijo").
        contract_source = (
            contrato
            if contrato is not None and str(contrato).strip()
            else ocupacion_y_contrato
        )

        # Normalize inputs
        c_key = self._normalize_input(contract_source)
        h_key = self._normalize_input(historial_datacredito)
        # La banda se aplica SIEMPRE (idempotente) para que el path herramienta
        # y el path Juez calculen con el mismo insumo.
        i_key = self._normalize_input(self._income_to_band(ingresos_demostrables))

        # Get points (Default to lowest safe value if unknown)
        p_contract = self._get_points(self.POINTS_CONTRACT, c_key, default=300)
        p_habit = self._get_points(self.POINTS_HABIT, h_key, default=500)
        p_income = self._get_points(self.POINTS_INCOME, i_key, default=400)

        # Calculate Weighted Score
        raw_score = (p_contract * self.WEIGHT_CONTRACT) + \
                    (p_habit * self.WEIGHT_HABIT) + \
                    (p_income * self.WEIGHT_INCOME)

        # Add Cellular Plan Bonus (+50 pts)
        bonus = 50 if _is_yes(plan_celular) else 0

        final_score = int(round(raw_score + bonus))

        # Truncate at 1000
        if final_score > 1000:
            final_score = 1000

        logger.info(f"📊 Score Config: C={p_contract} * {self.WEIGHT_CONTRACT} + H={p_habit} * {self.WEIGHT_HABIT} + I={p_income} * {self.WEIGHT_INCOME} | Bonus={bonus}")
        logger.info(f"✅ Final Score: {final_score}")
        # [BOT-BUILD-SCORING-TOOLPATH-103] Telemetría sin PII: solo puntos y
        # versión del modelo. Nunca ingresos crudos, teléfono ni nombre.
        logger.info(
            f"[SCORE-TRACE] model_version={SCORING_MODEL_VERSION} "
            f"contract_points={p_contract} habit_points={p_habit} "
            f"income_points={p_income} bonus={bonus} score={final_score}"
        )

        return final_score

    def _normalize_input(self, text: str) -> str:
        """
        Normalize text for matching keys.

        [BOT-BUILD-SCORING-TOOLPATH-103] Accent-insensitive: "Sí"/"Si",
        "Al día"/"Al dia" y "mínimo"/"minimo" convergen a la misma llave.
        """
        if not text:
            return ""
        return _strip_accents(text).lower().strip()

    def _get_points(self, mapping: Dict[str, int], key: str, default: int) -> int:
        """Find best matching key in mapping. Prevents substring false-positives.
        WHY: A plain `if k in key` causes 'reportado' to fire on 'no reportado' (0 pts).
             We use word-boundary match + negation-prefix guard to fix this.
        """
        import re as _re
        key = self._normalize_input(key)

        # Las llaves del mapping también se normalizan para que la comparación
        # sea accent-insensitive en ambos lados.
        normalized_mapping = {
            self._normalize_input(k): v for k, v in mapping.items()
        }

        # 1. Exact match (Highest priority — fastest path)
        if key in normalized_mapping:
            return normalized_mapping[key]

        # 2. Word-boundary match with negation-prefix guard.
        # Sort by key length (longest first) to prefer more-specific matches.
        # e.g. "mora < 30" should win over "mora" if both match.
        NEGATION_PREFIX = r'(?<!\b(?:no|sin|nunca|jamás|jamas)\s)'
        for k, v in sorted(normalized_mapping.items(), key=lambda x: len(x[0]), reverse=True):
            try:
                # Build pattern: word-boundary match, preceded by optional negation guard.
                # We use a negative lookbehind that ensures the key is NOT preceded by a
                # negation word at the same word boundary.
                pattern = r'(?<!\b(?:no|sin|nunca)\s)' + r'\b' + _re.escape(k) + r'\b'
                # Simpler and more reliable: check word boundary and then verify
                # that the character before the match is not a negation word.
                if _re.search(r'\b' + _re.escape(k) + r'\b', key):
                    # Secondary check: if the key is immediately preceded by a negation, skip.
                    neg_pattern = r'\b(?:no|sin|nunca|jamas|jamás)\s+' + _re.escape(k) + r'\b'
                    if _re.search(neg_pattern, key):
                        # This is a negated form — do NOT match this mapping key.
                        continue
                    return v
            except _re.error:
                continue

        return default

    def determine_strategy(self, score: int, tiene_gas_natural: bool = False, historial_datacredito: str = "", mora_y_paz_salvo: str = "") -> Dict[str, Any]:
        """
        Determine financing strategy based on score.
        
        Returns dictionary with strategy details.
        """
        h_key = self._normalize_input(historial_datacredito)
        m_key = self._normalize_input(mora_y_paz_salvo)
        # [BOT-BUILD-SCORING-TOOLPATH-103] Paridad gas_bool: el string "No" es
        # truthy en Python. Normalizar aquí garantiza que la Vía A (tool) y la
        # Vía B (Juez) traten el mismo dato crudo de forma idéntica.
        gas_ok = is_gas_affirmative(tiene_gas_natural)

        is_reported = "reportado" in h_key or "mora > 60" in h_key or "castigado" in h_key or "mora sin paz" in m_key
        has_paz_y_salvo = "paz y salvo" in m_key

        # Priority Logic: If user has gas receipt, is reported, and does NOT have a "paz y salvo".
        if gas_ok and is_reported and not has_paz_y_salvo:
            logger.info("⚡ Brilla priority path triggered: Gas receipt + Reported without Paz y Salvo.")
            return {
                "strategy": "BRILLA",
                "entity": "Brilla de Gases",
                "rate_key": None,
                "link_key": "link_brilla",
                "requires_aval": False,
                "is_fallback": False
            }

        if score >= 700:
            return {
                "strategy": "BANCO",
                "entity": "Banco de Bogotá",
                "rate_key": "tasa_nmv_banco",
                "link_key": "link_banco_bogota",
                "requires_aval": False
            }
        # [FIX-E] Rama FINTECH de la entidad obsoleta purgada:
        # score 400-699 converge al fallback BRILLA (unificación doctrinal).
        else:
            return {
                "strategy": "BRILLA",
                "entity": "Brilla de Gases",
                "rate_key": None, # Brilla has fixed rate usually or handled differently
                "link_key": "link_brilla",
                "requires_aval": False,
                "is_fallback": True
            }

    def resolve_cierre_route(self, score: int, tiene_gas_natural: Any = False) -> Optional[int]:
        """
        [AUD-CIERRE-RUTAS-010] Resolvedor determinista de ruta de cierre de fase.
        Prioridad absoluta de bandas de score sobre strategy del motor (R-A).
        Gate de coherencia gas/Brilla (R-B) con normalización estricta (R-C).

        [BOT-BUILD-COHERENCIA-JUAN-PABLO-001 / D-05] Un gas ausente, ambiguo o
        sin confirmar NO es un "No": no produce R4 silencioso. En ese caso el
        resolvedor retorna ``None`` (cierre no determinable → el llamador debe
        pedir confirmación del gas antes de cerrar).

        Banda canónica (aprobada v1.0):
          - R1 score >= 750     -> Banco
          - R2 500 <= score <= 749 -> Revisión humana
          - R3 score <= 499 + gas afirmativo -> Brilla
          - R4 score <= 499 + gas negativo   -> Rechazo
          - None score <= 499 + gas ausente/ambiguo -> sin ruta de cierre

        Returns:
            Optional[int]: 1 (Banco), 2 (Revisión humana), 3 (Brilla),
            4 (Rechazo) o None si el gas no está confirmado explícitamente.
        """
        if score >= 750:
            return 1
        if score >= 500:
            return 2
        if is_gas_affirmative(tiene_gas_natural):
            return 3
        if is_gas_negative(tiene_gas_natural):
            return 4
        return None


def is_gas_affirmative(value: Any) -> bool:
    """
    [AUD-CIERRE-RUTAS-010] Normalización estricta del dato de gas natural.
    Acepta únicamente True/1 o strings 'Sí'/'Si'/'sí'/'si'.
    Cualquier otro valor (incluido el string 'No') se trata como False.

    WHY: prospect_data persiste STRING 'Sí'/'No' (EXTRACTION_SCHEMA) y el
         string 'No' es truthy en Python; un OR simple conduce a falsos
         positivos en el gate de coherencia gas/Brilla.
    """
    if value is True or value == 1:
        return True
    if isinstance(value, str):
        return value.strip().lower() in {"sí", "si"}
    return False


def is_gas_negative(value: Any) -> bool:
    """True only for an explicit negative gas answer (never for missing data).

    [BOT-BUILD-COHERENCIA-JUAN-PABLO-001 / D-05] El gas persistido en el CRM
    manda y un ausente/ambiguo no se interpreta como negativo. Solo un "No"
    explícito (False/0/"No"/"Nunca") autoriza la ruta adversa R4.
    """
    if value is False or value == 0:
        return True
    if isinstance(value, str):
        return value.strip().lower() in {"no", "nunca"}
    return False


def is_gas_explicit(value: Any) -> bool:
    """True si el valor es una respuesta explícita Sí/No de gas natural."""
    return is_gas_affirmative(value) or is_gas_negative(value)


# Global instance
scoring_service = ScoringService()
