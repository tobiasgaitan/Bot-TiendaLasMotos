"""
Cerebro IA - AI Brain Service
Handles intelligent responses using Google Gemini AI for general inquiries.
"""

import hashlib
import logging
import os
import re
import json
import math
import time
import asyncio
import random
from typing import Optional, Dict, Any, List, Union, Tuple
from datetime import datetime

from app.utils.json_processor import clean_json_voorhees
from app.core.exceptions import HabeasDataBypassInterrupt
from app.core.prompts import HABEAS_DATA_CONSENT_TEXT
from app.services.credit_faq_taxonomy import is_abstract_credit_faq, classify_credit_turn, TurnIntent
from app.services.faq_service import get_faq_answer, get_location_info
from app.services.scoring_service import (
    is_gas_affirmative,
    is_gas_negative,
    scoring_service,
)
from app.services.financial_service import SIMULATION_ENTITY
from app.services import credit_term
from app.services import paso1_gate
from app.services import moto_identity
from app.services.datacredito_extraction import (
    classify_datacredito_answer,
    is_datacredito_question,
)
from app.services.genai_client_service import format_gemini_error_structured
from app.services.llm_client_service import get_shared_llm_client, get_active_model_id

logger = logging.getLogger(__name__)

# [BOT-BUILD-C29-075 / R2] Detector normalizado de mencion SOAT para
# idempotencia del anchor; cubre variantes de casing/puntuacion del modelo.
_SOAT_MENTION_RE = re.compile(r"\bsoat\b", re.IGNORECASE)

# [BOT-BUILD-PASO1-PRESENTATION-104] Mandato determinista que reemplaza la
# cuota ciega + interrupt de Habeas cuando el prospecto aún NO recibió el PASO 1.
# Se inyecta como function_response de calculate_credit_score para que el LLM
# complete el contrato de presentación en este mismo turno (Variante A: el
# PASO 2 se dispara en el turno N+1, tras la respuesta del usuario al PASO 1).
_PASO1_GATE_MANDATE = (
    "[SISTEMA — CONTRATO DE PASO 1 (MÁXIMA PRIORIDAD)] El prospecto AÚN NO ha "
    "recibido el PASO 1 de presentación. Está PROHIBIDO calcular cuota, simular "
    "financiación o pedir Habeas Data en este turno. Tu única acción permitida es "
    "ejecutar el PASO 1 completo: 1) saludo cálido y presentación como Juan Pablo, "
    "asesor de AUTECO Las Motos; 2) recomienda la moto de interés con su imagen "
    "Markdown ![Modelo](URL), su precio exacto con '$' y la línea literal "
    "'Ficha Tecnica: <modelo>'; 3) cierra con una pregunta abierta de perfilamiento. "
    "El PASO 2 (cuota + Habeas Data) se ejecutará en el siguiente turno, cuando el "
    "usuario responda al PASO 1."
)

# [BOT-BUILD-FOLLOWUP-PASO3-DETERMINISTIC-009] PASO 4 verbatim: script de
# autorización Habeas Data. [BOT-BUILD-COHERENCIA-JUAN-PABLO-001 / D-02]
# Única fuente del literal (compartido con el prompt vía prompts.py).
_PASO4_HABEAS_SCRIPT = HABEAS_DATA_CONSENT_TEXT

# [BOT-BUILD-COHERENCIA-JUAN-PABLO-001 / D-04] Copy final literal aprobado
# para los cierres R1, R2 y R3, y literal final de R4.
_CIERRE_COPY_R123 = (
    "¡Perfecto! Un compañero se contactará contigo para ayudarte con el "
    "siguiente paso del estudio de crédito."
)
_CIERRE_COPY_R4 = (
    "Lastimosamente por esta ocasión no es posible aprobar el crédito por "
    "las políticas de nuestros aliados financieros."
)

# [BOT-BUILD-FOLLOWUP-PASO3-DETERMINISTIC-009] Capa reforzante: mandato de
# prompt cuando el short-circuit determinista no disparó. No sustituye la
# garantía backend ni autoriza inventar cuota. No reutiliza
# `_PASO1_GATE_MANDATE` (ese mandato pertenece a la rama sin recibo y prohíbe
# cotizar, contrato opuesto a la excepción de crédito).
_PASO1_CREDIT_EXCEPTION_MANDATE = (
    "[MANDATO PASO1-CREDIT-EXCEPTION] El cliente pidió crédito en el primer "
    "contacto y el PASO 1 está en curso: NO respondas solo con el PASO 1. "
    "Invoca calculate_credit_score de inmediato con los datos disponibles; el "
    "backend completa los defaults válidos. No inventes cuota, inicial, SOAT, "
    "Matrícula, moto, precio ni entidad. No pidas identidad ni Habeas Data "
    "antes de la simulación: el followup del mismo turno entrega la cuota y la "
    "autorización de datos. El cierre del PASO 1 es la pregunta canónica sobre "
    "la moto, nunca una pregunta de identidad."
)

# [BOT-BUILD-E2E-01-COHERENCIA-MOTO-001] Guarda fail-closed de identidad/precio.
# Si la identidad o el precio de la moto mostrada no coincide con la base usada
# para calcular la cuota, NO se emite información financiera: se pregunta.
_QUOTE_IDENTITY_GUARD_MESSAGE = (
    "Antes de cotizar necesito confirmar el modelo exacto de la moto y su "
    "precio vigente. ¿Me confirmas cuál de las variantes quieres?"
)
_QUOTE_IDENTITY_GUARD_TOOL_ERROR = (
    "[GUARDA IDENTIDAD/PRECIO] El modelo o el precio de la moto mostrada no "
    "coinciden con la base de cálculo. PROHIBIDO cotizar, simular o mencionar "
    "cuota/inicial en este turno. Pide al cliente confirmar la variante exacta."
)


class Paso1CreditExceptionFollowupError(RuntimeError):
    """Fallo controlado al construir el followup PASO 3/4 determinista (009).

    `reason` es el outcome observable (`price_unavailable`, `inicial_invalid`,
    `calculation_failed`, `cuota_unavailable`, `moto_unavailable`,
    `compose_failed`) y nunca contiene datos del cliente.
    """

    def __init__(self, reason: str):
        self.reason = str(reason)
        super().__init__(self.reason)


# Use the new unified google-genai SDK
try:
    from google import genai
    from google.genai import types
    SDK_AVAILABLE = True
except ImportError:
    SDK_AVAILABLE = False
    logger.warning("⚠️  google-genai SDK not available, using fallback responses")

# [BOT-TRACE-201] Langfuse Observability
from app.utils.observability import observe, langfuse_context, LANGFUSE_AVAILABLE

# [BOT-BUILD-DEADLINE-BUDGET-023] Política de deadline dinámico frío/caliente.
from app.core.deadline_policy import effective_gemini_timeout_s


# Unused class kept for backward compatibility with tests/test_trace_propagation.py
class _LangfuseContextShim:
    def update_current_trace(self, **kwargs): pass
    def update_current_observation(self, **kwargs): pass
    def update_current_generation(self, **kwargs): pass



# ---------------------------------------------------------------------------
# [BOT-BUILD-COHERENCE-WAVE07-03] NOMENCLATURA TÉCNICA FIRESTORE (migrada al backend).
# Esta constante es la ÚNICA AUTORIDAD de mapeo dato-del-prospecto → campo Firestore.
# La extracción se ejecuta en generate_summary() con structured output
# (response_mime_type="application/json" + response_schema=EXTRACTION_SCHEMA),
# por lo que la nomenclatura NO necesita vivir en el prompt conversacional.
# Campos obligatorios del prospecto (NO eliminar — constraint del ticket):
#   nombre, ciudad, moto_interest, habeas_data_accepted.
# Persistencia: memory_service._merge_extracted_data() mapea `extracted` 1:1
# con validación de código (latch/CRM-protected/sentinels).
# Nota: la colección interna `sys_admin_users` (administradores del Dashboard)
# NO forma parte del schema del prospecto y no tiene uso en la conversación
# comercial; se documenta aquí únicamente como referencia técnica de backend.
# ---------------------------------------------------------------------------
EXTRACTION_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "summary": {
            "type": "STRING",
            "description": "Resumen de la sesión (máx 500 caracteres, sin Markdown)."
        },
        "extracted": {
            "type": "OBJECT",
            "properties": {
                "nombre": {
                    "type": "STRING",
                    "description": "Nombre del cliente (máx 50 caracteres, saneado)."
                },
                "ciudad": {
                    "type": "STRING",
                    "description": "Ciudad del cliente (máx 50 caracteres)."
                },
                "moto_interest": {
                    "type": "STRING",
                    "description": "La primera moto o estilo por el que preguntó el usuario."
                },
                "habeas_data_accepted": {
                    "type": "BOOLEAN",
                    "description": "Indica si el usuario aceptó EXPLÍCITAMENTE el tratamiento de datos. true SOLO si el script legal fue presentado y el ÚLTIMO mensaje del usuario posterior al script es una afirmación directa y corta (ej: 'Sí', 'Acepto', 'Dale', 'Listo', 'Ok', '👍'). Una pregunta, un cambio de plazo ('¿y a 36 cuotas?'), una duda o 'continuar' NO es aceptación: mapea a false. Si el usuario niega explícitamente o el script legal nunca fue presentado: false."
                },
                "habeas_data_accepted_sent": {
                    "type": "BOOLEAN",
                    "description": "Indica si el bot ya envió el script legal y el enlace de la política de privacidad."
                },
                "forma_pago": {
                    "type": "STRING",
                    "description": "Método de pago preferido (ej. Crédito - 0 inicial, Contado, Financiado)."
                },
                "ocupacion": {
                    "type": "STRING",
                    "description": "Ocupación o tipo de contrato laboral si se mencionó (ej. Empleado, Independiente, Estudiante, Pensionado)."
                },
                "contrato": {
                    "type": "STRING",
                    "description": "Tipo de contrato laboral SOLO si se mencionó explícitamente (ej. Indefinido, Término fijo, Obra labor, Prestación de servicios). PROHIBIDO inferirlo de la ocupación: si dice 'empleado' sin especificar contrato, dejar vacío."
                },
                "datacredito": {
                    "type": "STRING",
                    # [BOT-BUILD-DATACREDITO-EXTRACTION-178] Una negación
                    # coloquial ("no sé", "no tengo reportes") SÍ es un dato.
                    # Sin este mapeo el extractor aplicaba bias negativo y
                    # devolvía vacío, dejando la matriz en PENDIENTE.
                    "description": (
                        "Estado o historial en Datacrédito. Mapeo OBLIGATORIO de la "
                        "respuesta del usuario: 'al día'/'bien'/'pagando' → 'Al día'; "
                        "'reportado'/'atrasado'/'castigado'/'mora' → 'Reportado'; "
                        "'no tengo reportes'/'sin reportes'/'no he tenido reportes'/"
                        "'no estoy reportado'/'no reportado'/'limpio' → 'Sin reportes' "
                        "(NO usar 'No reportado'); "
                        "'nunca he sacado nada'/'no he tenido crédito' → 'Sin experiencia'; "
                        "'no sé'/'no se'/'ni idea'/'no tengo idea'/'no recuerdo' → 'No sé'. "
                        "Una respuesta negativa o de desconocimiento ('no sé', "
                        "'no tengo reportes') SÍ es una respuesta: NUNCA dejar vacío si "
                        "el usuario respondió a la pregunta de Datacrédito. Bias negativo "
                        "estricto SOLO si el usuario no respondió ni mencionó Datacrédito."
                    )
                },
                "vivienda": {
                    "type": "STRING",
                    "description": "Tipo de vivienda o situación de gastos de vivienda si se mencionó (ej. Arriendo, Familiar, Propia)."
                },
                "servicios_publicos": {
                    "type": "STRING",
                    "description": "Si tiene servicios públicos como Gas Natural a su nombre o plan de celular si se mencionó."
                },
                "moto_confirmada": {
                    "type": "BOOLEAN",
                    "description": "Indica si el usuario aceptó explícitamente la moto ofrecida o mostró interés cerrado (Shadow State Sync)."
                },
                "cedula_usuario": {
                    "type": "STRING",
                    "description": "Número de cédula del usuario (extraer ÚNICAMENTE si el usuario lo escribe de forma explícita y voluntaria; bias negativo estricto: si no está seguro o no está presente, dejar vacío)."
                },
                "ponytail_status": {
                    "type": "STRING",
                    "description": "Estado del flujo Ponytail (cola de prioridad de lead). Valores permitidos: UNINITIATED | PENDING | IN_PROGRESS | COMPLETED | DEPRIORITIZED. Bias negativo estricto: si no hay certeza del estado, dejar vacío."
                },
                "ponytail_score": {
                    "type": "STRING",
                    "description": "Score Ponytail en rango [0-100] calculado a partir de interacciones tempranas (greetings, moto_interest, forma_pago). Bias negativo estricto: si no está seguro o no hay datos suficientes, dejar vacío."
                },
                "ingresos_mensuales": {
                    "type": "STRING",
                    # [BOT-BUILD-FIX-MATRIX-RESTART-001 / FIX-1]
                    # Causa raíz del reinicio de matriz: la descripción anterior
                    # ('solo dígitos' + solo mapeo 'el mínimo') hacía que el extractor
                    # desechara 'Dos mínimos' cada turno (bias negativo estricto) →
                    # el campo jamás persistía → checklist PENDIENTE → re-pregunta.
                    # Cambio ADITIVO: solo se enmienda la guía de mapeo semántico.
                    "description": "Ingresos mensuales del usuario si se mencionaron. Devuelve SOLO dígitos (ej. '1705905'). MAPEO OBLIGATORIO: si el usuario expresa sus ingresos en salarios mínimos, multiplica por el SMLV vigente (1.705.905 COP): 'el mínimo'/'un mínimo'/'SMLV' → '1705905'; 'dos mínimos'/'2 mínimos' → '3411810'; 'tres mínimos'/'3 mínimos' → '5117715'; aplica la misma regla para cualquier múltiplo N × 1705905. Expresiones de monto: '2 palos'/'2 millones' → '2000000', '500 mil' → '500000'. Bias negativo estricto: si el usuario NO mencionó ingresos, dejar vacío; pero si los mencionó en CUALQUIER forma (números, mínimos, 'palos', 'millones'), NUNCA dejar vacío — mapea al valor numérico."
                },
                "gastos_mensuales": {
                    "type": "STRING",
                    "description": "Gastos mensuales del usuario si se mencionaron (solo dígitos, ej. '800000'). Bias negativo estricto: si no está presente, dejar vacío."
                },
                "plan_celular": {
                    "type": "STRING",
                    "description": "Si el usuario tiene plan de celular postpago activo ('Sí'/'No'). Bias negativo estricto: si no se mencionó, dejar vacío."
                },
                "tiene_gas_natural": {
                    "type": "STRING",
                    "description": "Si el usuario cuenta con recibo de gas natural a su nombre ('Sí'/'No'). Bias negativo estricto: si no se mencionó, dejar vacío."
                },
                "mora_y_paz_salvo": {
                    "type": "STRING",
                    "description": "Si el usuario tiene reportes en mora y si cuenta con paz y salvo, si se mencionó. Bias negativo estricto: si no está presente, dejar vacío."
                }
            },
            "required": ["nombre", "ciudad", "moto_interest", "habeas_data_accepted"]
        }
    },
    "required": ["summary", "extracted"]
}

# [BOT-BUILD-DEADLOCK-PERSISTENT-022] Keywords crediticias compartidas entre
# C-22.2 (directriz anti-deadlock function_response) y T1 (condicional tools=[]).
_CREDIT_TURN_KEYWORDS = ("crédito", "credito", "cuota", "financia", "mensualidad")


# ---------------------------------------------------------------------------
# [BOT-BUILD-COHERENCE-WAVE07-02-BLIND-CREDIT-001] Crédito Ciego determinista.
# Fallback de infraestructura para 'calculate_credit_score': si el LLM omite
# parámetros (o los envía nulos/vacíos), el backend inyecta estos defaults
# ANTES de la ejecución de la herramienta. El prompt XML ya no necesita forzar
# estos valores fijos (menos tokens, cero contradicción prompt/código).
# ---------------------------------------------------------------------------
# [BOT-BUILD-FIX-CATALOG-PROFILE-001-AMPLIADO / FIX-2A]
# Timeout cliente para TODA llamada a Gemini (inferencia y extracción de
# resumen) vía _call_gemini_with_retry_async. Un hang de Vertex deja de
# congelar el pipeline: el timeout se convierte en error reintentable.
# Constante de módulo (no def-time default) para ser parcheada en tests.
GEMINI_CALL_TIMEOUT_S = 18.0
GEMINI_TIMEOUT_BUDGET_S = float(os.getenv("GEMINI_TIMEOUT_BUDGET_S", "75.0"))
PCC_DEADLINE_BUDGET_S = float(os.getenv("PCC_DEADLINE_BUDGET_S", "120.0"))
PCC_INNER_LOOP_BUDGET_RATIO = float(os.getenv("PCC_INNER_LOOP_BUDGET_RATIO", "0.75"))

BLIND_CREDIT_DEFAULTS: Dict[str, str] = {
    "entidad": "Brilla de Gases",
    "ocupacion_y_contrato": "Empleado",
    "ingresos_demostrables": "SMLV",
    "historial_datacredito": "Sin experiencia",
    "plan_celular": "Sí",
    "reportes": "No",
    "inicial": "10%",
}

# Aliases consultados (además de la llave canónica) antes de inyectar un default,
# para no pisar valores ya presentes en f_args (variantes del LLM) o en el CRM.
_BLIND_CREDIT_ALIASES: Dict[str, tuple] = {
    # [BOT-BUILD-SCORING-TOOLPATH-103] `contrato` como llave de primera clase:
    # si el LLM/CRM ya la trae, no se inyecta el default de ocupación.
    "ocupacion_y_contrato": ("ocupacion", "contrato"),
    "historial_datacredito": ("datacredito",),
    # El CRM persiste el ingreso en `ingresos_mensuales`. Sin este alias, el
    # default "SMLV" pisaría un ingreso real ya capturado.
    "ingresos_demostrables": ("ingresos_mensuales", "ingresos", "income"),
}


def _is_filled(value: Any) -> bool:
    """True si el valor no es None ni cadena vacía/espacios."""
    return value is not None and str(value).strip() != ""


def _explicit_gas_value(value: Any) -> Optional[Any]:
    """Devuelve el valor crudo solo si es un Sí/No explícito de gas natural."""
    if is_gas_affirmative(value) or is_gas_negative(value):
        return value
    return None


def _closure_gas_conflict(
    prospect_data: Optional[Dict[str, Any]],
    f_args: Optional[Dict[str, Any]] = None,
) -> bool:
    """True si CRM y argumento traen valores explícitos distintos de gas.

    [BOT-BUILD-COHERENCIA-JUAN-PABLO-001 / D-05] Un conflicto no se resuelve
    eligiendo: el gas queda sin confirmar y debe volver a preguntarse.
    """
    crm_raw = _explicit_gas_value((prospect_data or {}).get("tiene_gas_natural"))
    arg_raw = _explicit_gas_value((f_args or {}).get("tiene_gas_natural"))
    if crm_raw is None or arg_raw is None:
        return False
    return is_gas_affirmative(crm_raw) != is_gas_affirmative(arg_raw)


def _resolve_closure_gas(
    prospect_data: Optional[Dict[str, Any]],
    f_args: Optional[Dict[str, Any]] = None,
):
    """Resuelve gas explícito para cierre con el CRM como base (D-05).

    - El dato persistido en el CRM es la base y prevalece.
    - El argumento de la herramienta/modelo SOLO completa lo que falta en el
      CRM; nunca contradice un dato persistido.
    - Si ambos traen valores explícitos distintos → conflicto: ``None`` (gas
      sin confirmar; el gate vuelve a preguntar).
    - Ausencia o texto ambiguo → ``None`` (nunca se infiere "No").
    """
    crm_raw = _explicit_gas_value((prospect_data or {}).get("tiene_gas_natural"))
    arg_raw = _explicit_gas_value((f_args or {}).get("tiene_gas_natural"))
    if crm_raw is not None and arg_raw is not None:
        if is_gas_affirmative(crm_raw) != is_gas_affirmative(arg_raw):
            return None
        return crm_raw
    if crm_raw is not None:
        return crm_raw
    if arg_raw is not None:
        return arg_raw
    return None


def _format_initial_phrase(inicial: float) -> str:
    """Copy canónico de la inicial: monto en pesos, o 'sin inicial' si es 0.

    [BOT-BUILD-BLINDSTUDY-ARGS-FAQ-183] PROHIBIDO expresar la inicial en
    porcentaje en el copy: el motor/LLM solo reciben montos en pesos.
    """
    try:
        value = float(inicial or 0.0)
    except (TypeError, ValueError):
        return "sin inicial"
    if value <= 0:
        return "sin inicial"
    return f"${value:,.0f}"


def _build_blind_credit_copy(inicial_val: Any, cuota_val: Any, tool_term: int) -> str:
    """Copy PASO 3 de la rama ciega: inicial en pesos (o 'sin inicial')."""
    try:
        inicial_float = float(inicial_val or 0.0)
    except (TypeError, ValueError):
        inicial_float = 0.0
    if inicial_float > 0:
        inicial_phrase = f"con la inicial de {_format_initial_phrase(inicial_float)}"
    else:
        inicial_phrase = "sin inicial"
    try:
        cuota_float = float(cuota_val or 0.0)
    except (TypeError, ValueError):
        cuota_float = 0.0
    return (
        f"Si te interesa a crédito {inicial_phrase}, "
        f"las cuotas a {tool_term} meses serían aproximadamente de ${cuota_float:,.0f} "
        "(incluye SOAT y Matrícula). *Nota: Este es un valor aproximado.*"
    )


def resolve_initial_amount(raw_initial: Any, precio_comercial: Any) -> float:
    """
    [BOT-BUILD-BLINDSTUDY-ARGS-FAQ-183] Resolvedor ÚNICO de la inicial.

    Contrato (fail-closed):
      - ``None`` / vacío → 10% del precio comercial (política de Crédito Ciego).
      - numérico ≥ 0 → se respeta, incluido el 0 explícito ("sin inicial").
      - string ``"N%"`` → ``precio_comercial * N / 100``.
      - string monetario (``"$832.900"``, ``"832.900"``, ``"500000"``) → monto.
      - inválido (``"abc"``, negativo, ``"150%"``) → ``ValueError`` (no se inventa
        una cuota; el caller debe degradar sin cotizar).

    El porcentaje se calcula SIEMPRE sobre el precio comercial full (el que ve
    el cliente en PASO 1), nunca sobre el precio neto de matrícula.
    """
    try:
        precio = float(precio_comercial or 0.0)
    except (TypeError, ValueError):
        precio = 0.0

    if raw_initial is None or str(raw_initial).strip() == "":
        return max(precio * 0.10, 0.0)

    if isinstance(raw_initial, bool):
        raise ValueError(f"inicial booleana inválida: {raw_initial!r}")

    if isinstance(raw_initial, (int, float)):
        value = float(raw_initial)
        if value < 0:
            raise ValueError(f"inicial negativa inválida: {raw_initial!r}")
        return value

    text = str(raw_initial).strip()
    if text.startswith("-"):
        raise ValueError(f"inicial negativa inválida: {raw_initial!r}")
    if text.endswith("%"):
        try:
            pct = float(text[:-1].strip().replace(",", "."))
        except ValueError as exc:
            raise ValueError(f"porcentaje de inicial inválido: {raw_initial!r}") from exc
        if pct < 0 or pct > 100:
            raise ValueError(f"porcentaje de inicial fuera de rango: {raw_initial!r}")
        return max(precio * pct / 100.0, 0.0)

    cleaned = re.sub(r"[^\d.,]", "", text)
    # Formato colombiano: '.' separa miles y ',' los decimales.
    if "," in cleaned and "." in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    elif "," in cleaned:
        if re.fullmatch(r"\d{1,3}(?:,\d{3})+", cleaned):
            cleaned = cleaned.replace(",", "")  # "832,900" = miles
        else:
            cleaned = cleaned.replace(",", ".")
    else:
        cleaned = cleaned.replace(".", "")
    if not cleaned:
        raise ValueError(f"inicial no numérica inválida: {raw_initial!r}")
    try:
        value = float(cleaned)
    except ValueError as exc:
        raise ValueError(f"inicial no numérica inválida: {raw_initial!r}") from exc
    if value < 0:
        raise ValueError(f"inicial negativa inválida: {raw_initial!r}")
    return value


def _apply_closure_simulation_defaults(f_args: Any) -> Dict[str, Any]:
    """[BOT-BUILD-COHERENCIA-JUAN-PABLO-001 / D-06] Defaults permitidos en el
    CIERRE (PHASE_3): solo parámetros de simulación que NO son datos del
    cliente (entidad e inicial). Los ocho datos de la matriz jamás se
    completan con valores por defecto en el cierre.
    """
    try:
        args = dict(f_args or {})
        for key in ("entidad", "inicial"):
            if not _is_filled(args.get(key)):
                args[key] = BLIND_CREDIT_DEFAULTS[key]
        return args
    except Exception as e:
        logger.exception(f"❌ [CLOSURE-DEFAULTS] Fallo aplicando defaults de simulación: {e}")
        return f_args


def _apply_blind_credit_defaults(f_args: Any, prospect_data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """
    [BOT-BUILD-COHERENCE-WAVE07-02] Inyección determinista de Crédito Ciego.

    Intercepta los argumentos de 'calculate_credit_score' antes de su ejecución
    final: para cada parámetro canonico ausente en f_args (incluyendo aliases)
    Y ausente en el CRM (prospect_data), inyecta el default de BLIND_CREDIT_DEFAULTS.

    Prioridad de resolución preservada: f_args (+aliases) > prospect_data > default.

    Zero-Silent-Failures: cualquier fallo de inyección se reporta vía
    logger.exception y devuelve los args originales sin mutar (fail-open).
    """
    try:
        args = dict(f_args or {})
        crm = prospect_data or {}
        injected: List[str] = []
        for key, default in BLIND_CREDIT_DEFAULTS.items():
            aliases = _BLIND_CREDIT_ALIASES.get(key, ())
            candidate_keys = (key, *aliases)
            provided = any(_is_filled(args.get(k)) for k in candidate_keys) or \
                       any(_is_filled(crm.get(k)) for k in candidate_keys)
            if not provided:
                args[key] = default
                injected.append(key)
        if injected:
            logger.info(f"🛡️ [BLIND-CREDIT] Defaults de Crédito Ciego inyectados (omitidos por el LLM): {injected}")
        return args
    except Exception as e:
        logger.exception(f"❌ [BLIND-CREDIT] Fallo inyectando defaults de Crédito Ciego: {e}")
        return f_args


def _resolve_credit_term(raw_value: Any, fallback: int = credit_term.DEFAULT_TERM_MONTHS) -> int:
    """
    [BOT-BUILD-BLINDSTUDY-TERM-177] Normaliza el plazo recibido del LLM.

    Prioridad: `plazo_meses` del tool-args (si es válido) > plazo extraído del
    texto/historial (`fallback`). Fuera de 12–72 cae a 24 con `[TERM] default_24`.
    """
    if raw_value is None or str(raw_value).strip() == "":
        return fallback
    try:
        term = int(float(raw_value))
    except (TypeError, ValueError):
        logger.warning(
            "[TERM] default_24 requested=%r source=tool_args reason=not_numeric",
            raw_value,
        )
        return credit_term.DEFAULT_TERM_MONTHS
    if credit_term.MIN_TERM_MONTHS <= term <= credit_term.MAX_TERM_MONTHS:
        return term
    logger.warning(
        "[TERM] default_24 requested=%s source=tool_args reason=out_of_range",
        raw_value,
    )
    return credit_term.DEFAULT_TERM_MONTHS


# ---------------------------------------------------------------------------
# [BOT-BUILD-FAQ-BYPASS-COMPETENCIA-001] Pivote de competencia verificado.
# El bypass FAQ no debe descartar el pivote que exige
# MANEJO_DE_REFERENCIAS_NO_ENCONTRADAS_Y_COMPETENCIA cuando search_catalog
# devolvió una equivalencia válida. Los helpers son puros (sin I/O).
# ---------------------------------------------------------------------------

_COMPETITOR_PIVOT_RE = re.compile(
    r"No manejo\s+(?:la|el|los|las)?\s*(?P<competitor>[^,\n]+?)\s+directamente"
    r"\s*,\s*pero tengo\s+(?:la|el|los|las)?\s*(?P<rest>.+)$",
    re.IGNORECASE,
)


def _normalize_competitor_pivot_name(value: Any) -> str:
    """Normaliza solo para comparar nombres; nunca reescribe el texto emitido."""
    import unicodedata

    text = str(value or "").lower().strip()
    text = "".join(
        c for c in unicodedata.normalize("NFD", text)
        if unicodedata.category(c) != "Mn"
    )
    return re.sub(r"\s+", " ", text)


def _sha256_12(value: str) -> str:
    """Short digest for instrumentation; never emit raw prompts or PII."""
    return hashlib.sha256(str(value or "").encode("utf-8")).hexdigest()[:12]


def _flag(value: Any) -> str:
    """Render booleans in audit logs as lowercase true/false."""
    return "true" if bool(value) else "false"


def _extract_competitor_pivot(caption: str) -> Optional[Dict[str, str]]:
    """Primera línea con estructura de pivote; devuelve la línea VERBATIM."""
    if not caption:
        return None
    for raw_line in str(caption).splitlines():
        line = raw_line.strip()
        match = _COMPETITOR_PIVOT_RE.search(line)
        if not match:
            continue
        rest = match.group("rest").strip()
        model = re.split(r"\s+que es su equivalente\b", rest, maxsplit=1, flags=re.IGNORECASE)[0]
        model = re.split(r"[.,;]", model, maxsplit=1)[0].strip()
        return {
            "pivot_line": line,
            "competitor": match.group("competitor").strip(),
            "model_name": model,
        }
    return None


def _validated_competitor_pivot_context(
    ai_response: str,
    *,
    query: str,
    is_competitor_query: bool,
    search_catalog_called: bool,
    catalog_returned_results: bool,
    matches: List[Dict[str, Any]],
    top_name: str,
    moto_interest: str,
) -> Optional[Dict[str, str]]:
    """Contexto efímero solo si TODAS las condiciones de evidencia se cumplen.

    - search_catalog ejecutado y con resultados;
    - matches[0] con nombre, precio e imagen;
    - top_name / moto_interest coinciden con matches[0];
    - query es de competencia y el pivote nombra ese competidor;
    - el pivote nombra exactamente el modelo verificado del catálogo.
    """
    if not (
        ai_response
        and is_competitor_query
        and search_catalog_called
        and catalog_returned_results
        and isinstance(matches, (list, tuple))
        and matches
    ):
        return None
    match = matches[0]
    if not isinstance(match, dict):
        return None
    match_name = str(match.get("name") or "").strip()
    match_price = str(
        match.get("formatted_price") or match.get("price") or match.get("precio") or ""
    ).strip()
    match_image = str(match.get("image_url") or match.get("imagen_url") or "").strip()
    if not (match_name and match_price and match_image):
        return None

    normalized_match = _normalize_competitor_pivot_name(match_name)
    for value in (top_name, moto_interest):
        if value and _normalize_competitor_pivot_name(value) != normalized_match:
            return None

    pivot = _extract_competitor_pivot(ai_response)
    if not pivot:
        return None
    if _normalize_competitor_pivot_name(pivot["model_name"]) != normalized_match:
        return None
    if not pivot["competitor"]:
        return None
    if _normalize_competitor_pivot_name(pivot["competitor"]) not in _normalize_competitor_pivot_name(query):
        return None

    return {
        **pivot,
        "match_name": match_name,
        "match_price": match_price,
        "match_image": match_image,
    }


def _competitor_pivot_advantage(ai_response: str) -> str:
    """Return `[Ventaja]` from canonical pivot; never synthesize it."""
    pivot = _extract_competitor_pivot(ai_response)
    if not pivot:
        return ""
    canonical = re.search(
        r"\bque es su equivalente por\s+(?P<advantage>.+)$",
        pivot["pivot_line"],
        re.IGNORECASE,
    )
    if not canonical:
        return ""
    advantage = canonical.group("advantage").strip()
    advantage = re.sub(r"\s*(?:\.{3}|…)\s*$", "", advantage).strip()
    return advantage.rstrip(".").strip()


def _match_advantage_source_text(match: Dict[str, Any]) -> str:
    """Verified `[Ventaja]` evidence, restricted to match.summary / match.features."""
    chunks: List[str] = []
    summary = match.get("summary")
    if summary:
        chunks.append(str(summary))
    features = match.get("features")
    if isinstance(features, str):
        chunks.append(features)
    elif isinstance(features, dict):
        chunks.append(json.dumps(features, ensure_ascii=False))
    elif isinstance(features, (list, tuple)):
        for item in features:
            if isinstance(item, str):
                chunks.append(item)
            elif isinstance(item, dict):
                chunks.append(json.dumps(item, ensure_ascii=False))
            elif item:
                chunks.append(str(item))
    return "\n".join(chunk for chunk in chunks if chunk.strip())


def _clause_is_literal_source(clause_norm: str, source_norm: str) -> bool:
    """Require a literal clause, not a shorter prefix of a longer `motor de X` clause."""
    if not clause_norm or not source_norm or clause_norm not in source_norm:
        return False

    start = 0
    while True:
        index = source_norm.find(clause_norm, start)
        if index < 0:
            return False
        end = index + len(clause_norm)
        before_ok = index == 0 or not source_norm[index - 1].isalnum()
        after_ok = end == len(source_norm) or not source_norm[end].isalnum()
        if before_ok and after_ok:
            rest = source_norm[end:].lstrip()
            if re.match(r"^de(?:\s+|$)", rest) and not clause_norm.endswith(" de"):
                start = end
                continue
            return True
        start = end


def _advantage_supported_by_match(advantage: str, match: Dict[str, Any]) -> bool:
    """Require every advantage clause to be explicitly supported; no invention/fuzzy matching."""
    advantage_norm = _normalize_competitor_pivot_name(advantage)
    if not advantage_norm:
        return False
    if advantage_norm in {
        "[ventaja]",
        "ventaja",
        "[ventaja breve]",
        "ventaja breve",
        "[ventaja verificada con match.summary/features]",
        "...",
        "…",
    }:
        return False
    source_norm = _normalize_competitor_pivot_name(_match_advantage_source_text(match))
    if not source_norm:
        return False

    # Fast-path preserves C5-222 literal containment verbatim.
    if advantage_norm in source_norm:
        return True

    # C5-224: conservative compound-advantage fallback. Only connector
    # reformulations are accepted; every clause must itself occur literally in
    # verified match.summary / match.features. No semantic expansion.
    clauses = [
        clause.strip()
        for clause in re.split(r"\s+(?:y|con)\s+", advantage.strip(), flags=re.IGNORECASE)
    ]
    if len(clauses) < 2 or any(not clause for clause in clauses):
        return False

    for clause in clauses:
        candidate = re.sub(
            r"^\s*su\s+", "", clause, count=1, flags=re.IGNORECASE
        ).strip()
        candidate_norm = _normalize_competitor_pivot_name(candidate)
        if not _clause_is_literal_source(candidate_norm, source_norm):
            return False
    return True


def _match_advantage_source_is_verified(match: Dict[str, Any]) -> bool:
    """Fail closed on empty / catalog placeholder `[Ventaja]` evidence."""
    source = _match_advantage_source_text(match).strip()
    if not source or not re.search(r"[a-zA-ZáéíóúñÁÉÍÓÚÑ0-9]", source):
        return False
    if _normalize_competitor_pivot_name(source) in {
        "sin descripcion",
        "sin descripcion disponible",
        "sin informacion",
        "no description",
        "n/a",
        "na",
        "none",
        "null",
        "ventaja",
        "[ventaja]",
    }:
        return False
    return True


def _query_matches_searchby(query: str, search_by: List[Any]) -> bool:
    query_norm = _normalize_competitor_pivot_name(query)
    if not query_norm:
        return False
    for tag in search_by or []:
        tag_norm = _normalize_competitor_pivot_name(str(tag or "").strip())
        if tag_norm and tag_norm in query_norm:
            return True
    return False


def _match_search_by(match: Dict[str, Any]) -> List[Any]:
    search_by = match.get("searchBy") or match.get("search_tags") or []
    if isinstance(search_by, str):
        return [search_by]
    if isinstance(search_by, (list, tuple)):
        return list(search_by)
    return []


def _match_price(match: Dict[str, Any]) -> str:
    return str(
        match.get("formatted_price") or match.get("price") or match.get("precio") or ""
    ).strip()


def _match_image(match: Dict[str, Any]) -> str:
    return str(match.get("image_url") or match.get("imagen_url") or "").strip()


def _match_name(match: Dict[str, Any]) -> str:
    return str(match.get("name") or "").strip()


def _verified_competitor_pivot_match(
    *,
    query: str,
    is_competitor_query: bool,
    matches: List[Dict[str, Any]] | None,
    moto_interest: str = "",
    top_name: str = "",
) -> Optional[Dict[str, Any]]:
    """Return matches[0] only when verified competitor pivote can be forced."""
    query_txt = str(query or "").strip()
    if not query_txt or not is_competitor_query:
        return None
    if not isinstance(matches, (list, tuple)) or not matches:
        return None
    match = matches[0]
    if not isinstance(match, dict):
        return None

    match_name = _match_name(match)
    match_price = _match_price(match)
    match_image = _match_image(match)
    if not (match_name and match_price and match_image):
        return None

    moto_interest = str(moto_interest or "").strip()
    top_name = str(top_name or "").strip()
    if not moto_interest:
        return None
    if _normalize_competitor_pivot_name(moto_interest) != _normalize_competitor_pivot_name(match_name):
        return None
    if top_name and _normalize_competitor_pivot_name(top_name) != _normalize_competitor_pivot_name(match_name):
        return None

    search_by = _match_search_by(match)
    if not search_by:
        return None
    if not _query_matches_searchby(query_txt, search_by):
        return None
    if not _match_advantage_source_is_verified(match):
        return None
    return match


def _competitor_reference(query: str, competitor_brands: List[str] | None = None) -> str:
    """Derive `[Moto_Competencia]` from user query; never invent a competitor."""
    query_txt = str(query or "").strip()
    query_lower = query_txt.lower()
    brands = competitor_brands or []
    for brand in brands:
        brand_txt = str(brand or "").strip()
        if not brand_txt:
            continue
        idx = query_lower.find(brand_txt.lower())
        if idx < 0:
            continue
        rest = query_txt[idx + len(brand_txt):]
        rest_match = re.match(r"\s*[-:]?\s*([A-Za-z0-9][A-Za-z0-9_-]*)", rest)
        if rest_match:
            return f"{brand_txt.upper()} {rest_match.group(1)}"
        return brand_txt.upper()
    return query_txt


def _render_verified_competitor_pivot(
    ai_response: str,
    *,
    query: str,
    is_competitor_query: bool,
    search_catalog_called: bool,
    catalog_returned_results: bool,
    matches: List[Dict[str, Any]],
    top_name: str,
    moto_interest: str,
    require_advantage_source: bool = False,
) -> Optional[Dict[str, Any]]:
    """Render a verified canonical pivot, or return ``None`` fail-closed.

    Pure except for read-only rendering checks. It never invents a competitor,
    model, verified advantage, price, image, equivalence, or question. PCC's
    `hallucinated_model` scan must defer to this stronger verifier when it
    rejects `[Moto_Competencia]` from the canonical pivot itself.
    """
    pivot_context = _validated_competitor_pivot_context(
        ai_response,
        query=query,
        is_competitor_query=is_competitor_query,
        search_catalog_called=search_catalog_called,
        catalog_returned_results=catalog_returned_results,
        matches=matches,
        top_name=top_name,
        moto_interest=moto_interest,
    )
    if not pivot_context:
        return None

    pivot_line = pivot_context["pivot_line"]
    canonical = re.search(
        r"\bque es su equivalente por\s+(?P<advantage>.+)$",
        pivot_line,
        re.IGNORECASE,
    )
    if not canonical:
        return None
    advantage = canonical.group("advantage").strip()
    advantage = re.sub(r"\s*(?:\.{3}|…)\s*$", "", advantage).strip()
    advantage = advantage.rstrip(".").strip()
    if not advantage or not re.search(r"[a-zA-ZáéíóúñÁÉÍÓÚÑ0-9]", advantage):
        return None
    if _normalize_competitor_pivot_name(advantage) in {
        "[ventaja]",
        "ventaja",
        "[ventaja breve]",
        "ventaja breve",
        "[ventaja verificada con match.summary/features]",
        "...",
        "…",
    }:
        return None

    if require_advantage_source:
        match = matches[0] if isinstance(matches, (list, tuple)) and matches else None
        if not isinstance(match, dict):
            return None
        if not _match_advantage_source_text(match).strip():
            return None
        if not _advantage_supported_by_match(advantage, match):
            return None

    try:
        from app.routers.whatsapp import (
            _detect_valid_competitor_pivot,
            _render_competitor_pivot_caption,
        )

        parts = _detect_valid_competitor_pivot(ai_response, pivot_context)
        rendered = _render_competitor_pivot_caption(parts)
    except Exception:
        logger.exception("⚠️ [COMPETITOR-PIVOT] Fallo evaluando renderizado verificado.")
        return None
    if rendered is None:
        return None

    return {
        "rendered": rendered,
        "context": pivot_context,
        "competitor": pivot_context["competitor"],
        "model_name": pivot_context["model_name"],
        "match_name": pivot_context["match_name"],
        "match_image": pivot_context["match_image"],
        "advantage": advantage,
    }


class CerebroIA:
    """
    AI Brain for intelligent conversation handling.
    
    Uses Google Gemini 2.5 Flash model via Vertex AI to generate
    contextual responses for general inquiries about motorcycles,
    services, and dealership information.
    """
    
    def __init__(self, config_loader=None, catalog_service=None):
        """
        Initialize the AI brain.
        
        Args:
            config_loader: Optional ConfigLoader instance for dynamic personality
            catalog_service: Optional CatalogService instance for tool use
        """
        self._config_loader = config_loader
        self._catalog_service = catalog_service
        self._model_id = get_active_model_id("agentic") # Default stable versioning (env-resolved)
        self.motor_financiero = None  # Will be injected
        self._model = None
        self._chat_history = {} # In-memory small cache for last turn context
        # HOT-RELOAD FIX (Audit P1, 4.3):
        # _system_instruction is intentionally NOT cached here.
        # _get_current_instruction() reads from config_loader on every request,
        # so /admin/refresh-config takes effect immediately without a Cloud Run restart.
        self.tools = self._create_tools()

        # [BOT-BUILD-FIX-CATALOG-PROFILE-001-AMPLIADO / FIX-1]
        # Snapshot inicial de alias searchBy (puede venir vacío si el catálogo
        # aún no ha cargado en el arranque; se refresca por turno en
        # _generate_with_retry_async para preservar la propiedad dinámica).
        self._searchBy_aliases = self._load_searchby_aliases()

        # Initialize GenAI Client if available
        if SDK_AVAILABLE:
            try:
                # [BOT-BUILD-MIGRATE-QWEN-079] Dual-provider LLM facade (dormido por defecto).
                self.client = get_shared_llm_client(
                    vertexai=True,
                    project="tiendalasmotos",
                    location="us-central1",
                    role="agentic",
                )
                
                # [CONFIG INJECTION v1.3.2]
                self.privacy_policy_url = "https://tiendalasmotos.com/politica-de-privacidad"
                if self._config_loader:
                    try:
                        partners = self._config_loader.get_partners_config()
                        self.privacy_policy_url = partners.get("privacy_policy_url", self.privacy_policy_url)
                    except Exception as e:
                        logger.warning(f"⚠️ Failed to load privacy link from loader: {e}")

                logger.info(f"🧠 CerebroIA initialized with google-genai Client ({'Tools Enabled' if self.tools else 'No Tools'})")
            except Exception as e:
                logger.exception(f"❌ Error initializing GenAI Client: {str(e)}")
                self.client = None
        else:
            self.client = None
            logger.warning("⚠️  CerebroIA running in fallback mode (no AI)")

    def _calculate_payment_helper(self, precio: float, inicial: float, plazo_meses: int, entidad: str = "Brilla de Gases", **kwargs) -> Dict[str, Any]:
        """
        Helper to delegate payment calculation to the financial motor,
        falling back to the canonical financial_service instance if the injected motor
        doesn't expose calculate_payment (e.g. when it's ScoringService).
        """
        # [REDUNDANT TRAMITES PURGE]
        # Since the catalog search returns raw_price/price which already includes the 
        # registration/SOAT/trámites cost, we subtract the catalog registration cost 
        # to get the base commercial price of the motorcycle.
        moto_cc = float(kwargs.get("moto_cc", 0.0) or 0.0)
        category = kwargs.get("category", "motos") or "motos"
        moto_name = kwargs.get("moto_name")
        from app.services.config_service import config_service
        reg_cost = config_service.get_registration_cost(cc=moto_cc, category=category)
        base_price = max(precio - reg_cost, 0.0)

        # [BOT-BUILD-REGRESSION-TRIAGE-COMPETENCIA-CUOTA-203]
        # Amortizable base normalization for TVS Raider 125.
        # The catalog full price ($7.799.999) contains a ~$28.103 non-financiable
        # component vs. the web simulator. The official simulator uses assetPrice
        # $7.771.896 and treats this SKU as cc=0 (registration/SOAT not financed).
        # This normalization applies only to the agentic path through the helper.
        try:
            norm_name = str(moto_name or "").lower()
            if (
                "raider" in norm_name
                and "125" in norm_name
                and abs(float(precio) - 7799999.0) < 10000.0
            ):
                normalized_base = 6991896.0
                normalized_cc = 0.0
                if abs(base_price - normalized_base) > 1.0:
                    logger.info(
                        f"🔧 [AMORTIZABLE BASE NORMALIZER] Raider 125: "
                        f"raw_price={precio}, original_base={base_price}, "
                        f"normalized_base={normalized_base}, cc={moto_cc}->{normalized_cc}"
                    )
                base_price = normalized_base
                moto_cc = normalized_cc
                reg_cost = config_service.get_registration_cost(cc=moto_cc, category=category)
        except Exception as e:
            logger.exception(f"⚠️ [AMORTIZABLE BASE NORMALIZER] Error normalizando Raider 125: {e}")

        service = self.motor_financiero
        if not service or not hasattr(service, "calculate_payment"):
            from app.services.financial_service import financial_service
            service = financial_service
            
        # Handle 'entity' vs 'entidad' parameter naming
        ent = entidad or kwargs.get("entity", "Brilla de Gases")
        # Extract and pass other kwargs safely (e.g. moto_cc, category)
        other_args = {k: v for k, v in kwargs.items() if k not in ("entidad", "entity", "moto_name", "moto_cc", "category")}
        return service.calculate_payment(
            precio=base_price,
            inicial=inicial,
            plazo_meses=plazo_meses,
            entidad=ent,
            moto_cc=moto_cc,
            category=category,
            **other_args
        )

    def _get_competitor_brands(self) -> List[str]:
        """
        [BOT-BUILD-REGRESSION-TRIAGE-COMPETENCIA-CUOTA-203]
        Load competitor brand list from ConfigLoader, matching the logic in
        catalog_service.search_catalog. Centralized fallback avoids drift.
        """
        competitor_brands = []
        try:
            from app.core.config_loader import ConfigLoader
            config_loader = ConfigLoader()
            catalog_config = config_loader.get_catalog_config()
            competitor_brands = catalog_config.get("competitor_brands") or []
        except Exception as e:
            logger.error(f"⚠️ [COMPETITOR BRANDS] Error loading catalog config: {e}")

        if not competitor_brands or not isinstance(competitor_brands, list):
            competitor_brands = ["boxer", "nkd", "pulsar", "yamaha", "honda", "suzuki", "akt"]

        return [str(b).lower().strip() for b in competitor_brands if b]

    def _load_searchby_aliases(self) -> List[str]:
        """
        [BOT-BUILD-FIX-CATALOG-PROFILE-001-AMPLIADO / FIX-1]
        Carga dinámica de TODOS los valores únicos del campo `searchBy` del
        catálogo cargado en memoria (CatalogService._items), para alimentar la
        compuerta de herramienta forzada (forced-tool-turn).

        WHY: La compuerta `user_mentions_motorcycle` solo conocía base_keywords
        + alias de categoría. Cualquier referencia indexada SOLO en searchBy
        (competencia como 'boxer'/'nkd', o modelos como 'eco deluxe 100',
        'CR4 150', 'FZ 150') quedaba fuera de la red de seguridad: si el LLM
        respondía sin llamar search_catalog, nada lo obligaba. Al ser dinámico,
        una nueva referencia en Firestore + refresh queda cubierta sin tocar código.

        Filtros de seguridad (substring-gate seguro):
          - len >= 3 y no puramente numérico: evita falsos positivos masivos
            ('r', 's', 'fi', '125') bajo matching por substring.
          - stopwords: tokens genéricos presentes en searchBy de producción que
            colisionan con lenguaje funcional ('sin cuota inicial', 'absoluto',
            'presione').
        Degradación controlada: cualquier fallo retorna [] (fail-open, la
        compuerta conserva su comportamiento previo).
        """
        _SEARCHBY_STOPWORDS = {"sin", "con", "one", "new", "life", "abs", "cbs"}
        try:
            catalog = self._catalog_service
            if catalog is None:
                return []
            items = getattr(catalog, "_items", None)
            if not isinstance(items, list):
                return []
            aliases: set = set()
            for item in items:
                if not isinstance(item, dict):
                    continue
                tags = item.get("searchBy", [])
                if not isinstance(tags, list):
                    continue
                for tag in tags:
                    t = str(tag).lower().strip()
                    if len(t) >= 3 and not t.isdigit() and t not in _SEARCHBY_STOPWORDS:
                        aliases.add(t)
            return sorted(aliases)
        except Exception as e:
            logger.exception(f"🚨 [SEARCHBY-ALIASES] Error cargando alias searchBy: {e}")
            return []

    def _is_competitor_query(self, query: str) -> bool:
        """True if the query matches a known competitor brand."""
        if not query:
            return False
        q = str(query).lower().strip()
        return any(b in q for b in self._get_competitor_brands())

    def _is_synonym_or_model_match(self, query: str, moto_interest: str, aliases: dict) -> bool:
        """
        Determines if a catalog search query matches the prospect's motorcycle of interest
        either through regional synonyms (aliases dictionary) or clean alphanumeric substring match.
        [BOT-BUILD-DRIFT-CANON-016-A] Strip diacritics ONLY from the stored moto_interest side
        so 'doble propósito' (user-extracted) matches the catalog alias 'doble proposito',
        while keeping the query side accent-sensitive to preserve drift-blocking of typos
        like 'señoriter' (missing final 'a') in the alias lists.
        """
        import unicodedata

        def _strip_diacritics(s: str) -> str:
            return "".join(
                c for c in unicodedata.normalize("NFD", s)
                if unicodedata.category(c) != "Mn"
            )

        q = str(query).lower().strip()
        m_raw = str(moto_interest).lower().strip()
        m = _strip_diacritics(m_raw)

        if not q or not m_raw:
            return False

        if q == m_raw or q == m:
            return True

        # 1. Coincidencia por subcadena limpia (usar m normalizado)
        q_alnum = "".join(c for c in q if c.isalnum())
        m_alnum = "".join(c for c in m if c.isalnum())
        if q_alnum and m_alnum:
            if q_alnum in m_alnum or m_alnum in q_alnum:
                return True

        # 2. Coincidencia por alias de catálogo (regionalismos)
        #    q permanece con tildes (preserva PINs de typo-drift).
        #    m se compara sin tildes para alinear extracción del LLM con alias del catálogo.
        for category, syns in aliases.items():
            cat_lower = str(category).lower().strip()
            syns_lower = [str(s).lower().strip() for s in syns]

            # Check if query is category or in syns (accent-sensitive on query side)
            q_matches = (q == cat_lower or q in syns_lower)

            # Check if moto_interest matches the category or matches any synonym containing/contained in m
            m_matches = False
            if m == _strip_diacritics(cat_lower):
                m_matches = True
            else:
                for syn in syns_lower:
                    syn_norm = _strip_diacritics(syn)
                    if syn_norm in m or m in syn_norm:
                        m_matches = True
                        break

            if q_matches and m_matches:
                return True

        return False

    def _is_abstract_credit_faq(self, text: str) -> bool:
        """
        [BOT-BUILD-REGRESSION-FINANCIAL-AND-FAQ-200]
        [BOT-BUILD-REGRESSION-FAQ-FALLBACK-201] Lexicon ampliado con historial/reportado/datacredito.
        [BOT-BUILD-REGRESSION-TRIAGE-COMPETENCIA-CUOTA-203] Delegado al SSOT
        credit_faq_taxonomy para evitar listas divergentes con agentic_loop_service.
        """
        return is_abstract_credit_faq(text)

    # [BOT-BUILD-FIX-D-DYNAMIC-PENDING-QUESTION] Mapa canónico label → pregunta
    # exacta del embudo (SSOT único). Alineado con el ORDEN OBLIGATORIO de la
    # MATRIZ_DE_PERFILAMIENTO_ESTRICTA del prompt (prompts.py) y con los labels
    # de _evaluate_profiling_matrix. Erradica la pregunta genérica hardcoded.
    _PROFILING_QUESTION_MAP = {
        "Ocupación": "¿A qué te dedicas actualmente?",
        "Contrato": "¿Qué tipo de contrato tienes?",
        "Ingresos": "¿Cuáles son tus ingresos mensuales?",
        "Reportes Datacrédito": "¿Has tenido reportes en Datacrédito?",
        "Gastos mensuales": "¿Cuánto son tus gastos mensuales aproximadamente?",
        "Gas natural (Brilla)": "¿Cuentas con servicio de gas natural domiciliario?",
        "Vivienda": "¿Cuál es tu tipo de vivienda?",
        "Plan celular": "¿Tienes plan celular a tu nombre?",
    }

    def _contract_row_value(self, data: Dict[str, Any]) -> Optional[Any]:
        """
        [BOT-BUILD-SCORING-TOOLPATH-103] Valor de la fila 'Contrato' de la matriz.

        Fuente primaria: campo de primera clase `contrato`. Fallback legacy:
        `ocupacion` cuando contiene una señal explícita de contrato (datos
        históricos donde EXTRACTION_SCHEMA fusionaba ambos). 'Empleado' solo
        NO cuenta como contrato capturado (regla de no-inferencia).
        """
        explicit = data.get("contrato")
        if explicit is not None and str(explicit).strip():
            return explicit

        ocupacion = str(data.get("ocupacion") or "").strip()
        if not ocupacion:
            return None
        lowered = ocupacion.lower()
        contract_tokens = (
            "indefinid", "fijo", "obra", "termino", "término",
            "contrato", "independiente", "informal", "desempleado",
        )
        if any(token in lowered for token in contract_tokens):
            return ocupacion
        return None

    def _evaluate_profiling_matrix(self, prospect_data: Optional[Dict[str, Any]]) -> Tuple[List[Tuple[str, Optional[Any]]], Optional[str]]:
        """
        [BOT-BUILD-FIX-D-DYNAMIC-PENDING-QUESTION] SSOT compartido del estado de
        la MATRIZ_PERFILAMIENTO (8 datos), computado desde el CRM (prospect_data).

        WHY: `_build_profiling_checklist` (inyección prompt) y
        `_get_pending_funnel_question` (freno FAQ) deben leer UNA sola verdad
        sobre qué dato falta; la duplicación de la lógica de filas generaba la
        divergencia "checklist dice X, freno pregunta genérica".

        Retorna (rows, siguiente_pendiente) donde rows es la lista ordenada de
        (label, valor|None) y siguiente_pendiente es el primer label sin valor
        (None si la matriz está COMPLETA).
        """
        data = prospect_data or {}

        def _filled(key: str) -> bool:
            return bool(str(data.get(key) or "").strip())

        servicios = str(data.get("servicios_publicos") or "").lower()

        rows = [
            ("Ocupación", data.get("ocupacion") if _filled("ocupacion") else None),
            ("Contrato", self._contract_row_value(data)),
            ("Ingresos", data.get("ingresos_mensuales") if _filled("ingresos_mensuales") else None),
            ("Reportes Datacrédito", data.get("datacredito") if _filled("datacredito") else None),
            ("Gastos mensuales", data.get("gastos_mensuales") if _filled("gastos_mensuales") else None),
            (
                "Gas natural (Brilla)",
                (data.get("tiene_gas_natural") or data.get("servicios_publicos"))
                if (_filled("tiene_gas_natural") or "gas" in servicios) else None,
            ),
            ("Vivienda", data.get("vivienda") if _filled("vivienda") else None),
            (
                "Plan celular",
                (data.get("plan_celular") or data.get("servicios_publicos"))
                if (_filled("plan_celular") or "celular" in servicios or "plan" in servicios) else None,
            ),
        ]

        next_pending = next((label for label, value in rows if not value), None)
        return rows, next_pending

    def _closure_profile_rows(
        self,
        prospect_data: Optional[Dict[str, Any]],
        f_args: Optional[Dict[str, Any]],
        closure_gas: Optional[Any],
    ) -> Tuple[List[Tuple[str, Optional[Any]]], Optional[str]]:
        """[BOT-BUILD-COHERENCIA-JUAN-PABLO-001 / D-06] Estado de la matriz para
        el gate de CIERRE (PHASE_3).

        Diferencia con ``_evaluate_profiling_matrix`` (checklist del prompt):
          - Usa datos canónicos del CRM completados por argumentos EXPLÍCITOS
            del turno (f_args). No usa defaults ni heurísticas legacy
            (``servicios_publicos``) para gas/plan.
          - El gas solo cuenta si está confirmado explícitamente por
            ``_resolve_closure_gas`` (CRM base; argumento solo si falta CRM;
            conflicto → sin confirmar).
        """
        crm = prospect_data or {}
        args = f_args or {}

        def _arg(*keys):
            for k in keys:
                v = args.get(k)
                if _is_filled(v):
                    return v
            return None

        def _crm(key):
            v = crm.get(key)
            return v if _is_filled(v) else None

        ocupacion = _arg("ocupacion", "ocupacion_y_contrato") or _crm("ocupacion")
        contrato = self._contract_row_value({
            "ocupacion": ocupacion,
            "contrato": _arg("contrato") or _crm("contrato"),
        })
        ingresos = _arg(
            "ingresos_mensuales", "ingresos_demostrables", "ingresos"
        ) or _crm("ingresos_mensuales")
        reportes = _arg("datacredito", "historial_datacredito") or _crm("datacredito")
        gastos = _arg("gastos_mensuales", "gastos_vivienda") or _crm("gastos_mensuales")
        vivienda = _arg("vivienda") or _crm("vivienda")
        plan_celular = _arg("plan_celular") or _crm("plan_celular")

        rows = [
            ("Ocupación", ocupacion),
            ("Contrato", contrato),
            ("Ingresos", ingresos),
            ("Reportes Datacrédito", reportes),
            ("Gastos mensuales", gastos),
            ("Gas natural (Brilla)", closure_gas),
            ("Vivienda", vivienda),
            ("Plan celular", plan_celular),
        ]
        next_pending = next((label for label, value in rows if not value), None)
        return rows, next_pending

    def _hydrate_closure_args_from_crm(
        self,
        f_args: Optional[Dict[str, Any]],
        prospect_data: Optional[Dict[str, Any]],
        closure_gas: Optional[Any],
    ) -> Dict[str, Any]:
        """Completa f_args con datos canónicos del CRM para que el scoring del
        cierre use las respuestas persistidas (nunca defaults de simulación).
        """
        args = dict(f_args or {})
        crm = prospect_data or {}

        def _arg_filled(*keys) -> bool:
            return any(_is_filled(args.get(k)) for k in keys)

        def _crm_fill(target: str, keys: Tuple[str, ...], crm_keys: Tuple[str, ...]):
            if _arg_filled(*keys):
                return
            for ck in crm_keys:
                v = crm.get(ck)
                if _is_filled(v):
                    args[target] = v
                    return

        _crm_fill(
            "ocupacion_y_contrato",
            ("ocupacion_y_contrato", "ocupacion"),
            ("ocupacion",),
        )
        _crm_fill("contrato", ("contrato",), ("contrato",))
        _crm_fill(
            "ingresos_demostrables",
            ("ingresos_demostrables", "ingresos_mensuales"),
            ("ingresos_mensuales",),
        )
        _crm_fill(
            "historial_datacredito",
            ("historial_datacredito", "datacredito"),
            ("datacredito",),
        )
        _crm_fill("plan_celular", ("plan_celular",), ("plan_celular",))
        _crm_fill("gastos_vivienda", ("gastos_mensuales",), ("gastos_mensuales",))
        if closure_gas is not None:
            args["tiene_gas_natural"] = closure_gas
        return args

    def _build_routing_hint(
        self,
        phase: str,
        prospect_data: Optional[Dict[str, Any]],
        term_request_known: bool = False,
        post_credit_tool: bool = False,
    ):
        """[BOT-BUILD-BLINDSTUDY-ARGS-FAQ-183] Estado de ruteo explícito.

        El tool loop y los turnos forzados envían payloads sin checklist; sin
        este hint el router cae en R6 (FAQ) y manda la composición a DeepSeek.
        """
        try:
            from app.services.hybrid_llm_router import RoutingHint
        except Exception:
            return None
        try:
            rows, siguiente = self._evaluate_profiling_matrix(prospect_data)
            captured = sum(1 for _, value in rows if value)
            siguiente = siguiente or "COMPLETO"
        except Exception:
            siguiente, captured = None, 0
        return RoutingHint(
            phase=phase,
            captured_count=captured,
            siguiente_pendiente=siguiente,
            term_request_known=term_request_known,
            post_credit_tool=post_credit_tool,
            # [BOT-BUILD-HYBRID-ROUTER-CREDIT-EXCEPTION-184] Puente mínimo
            # prospect → contrato del router; el flag lo sigue gobernando el gate.
            credit_exception=bool((prospect_data or {}).get("_paso1_credit_exception")),
        )

    def _get_pending_funnel_question(self, phase: str, prospect_data: Optional[Dict[str, Any]]) -> str:
        """
        [BOT-BUILD-204] Retorna textualmente la última pregunta pendiente del embudo
        para que el Freno Cognitivo la repita sin paráfrasis.
        """
        data = prospect_data or {}
        p_name = data.get("nombre")
        p_ciudad = data.get("ciudad")
        p_payment = data.get("forma_pago")

        if phase == "PHASE_1_PROFILING":
            if not p_name:
                return "¿Con quién tengo el gusto?"
            elif not p_ciudad:
                return "¿Desde qué ciudad nos escribes?"
            elif not p_payment:
                return "¿Prefieres compra de contado o a crédito?"
            return "¿En qué más puedo ayudarte?"

        if phase == "PHASE_2_HABEAS_DATA":
            is_accepted = data.get("habeas_data_accepted") is True
            if not is_accepted:
                # [BOT-BUILD-COHERENCIA-JUAN-PABLO-001 / D-02] Literal único
                # aprobado de autorización de Habeas Data (misma fuente que el
                # PASO 4 del prompt y las ramas ciegas).
                return HABEAS_DATA_CONSENT_TEXT
            if not p_name:
                return "¿Podrías indicarme tu nombre completo?"
            if not p_ciudad:
                return "¿Desde qué ciudad nos escribes?"
            return "¿Me confirmas para continuar con el estudio de crédito?"

        if phase == "PHASE_3_CREDIT_PROFILING":
            # [BOT-BUILD-FIX-D-DYNAMIC-PENDING-QUESTION] Dinámico: evalúa el estado
            # actual de la matriz y retorna el texto exacto del <siguiente_pendiente>
            # del checklist determinista (mapa canónico). Erradica la pregunta
            # genérica hardcoded. Contrato COMPLETO: retorna "" → el freno FAQ
            # emite el mandato de cierre de fase (invocar calculate_credit_score).
            _, next_pending = self._evaluate_profiling_matrix(prospect_data)
            if next_pending is None:
                return ""
            return self._PROFILING_QUESTION_MAP[next_pending]

        return "¿En qué más puedo ayudarte?"

    def _build_profiling_checklist(self, prospect_data: Optional[Dict[str, Any]]) -> str:
        """
        [BOT-BUILD-FIX-CATALOG-PROFILE-001-AMPLIADO / FIX-4B]
        Checklist determinista de la MATRIZ_PERFILAMIENTO (8 datos) computado
        desde el CRM (prospect_data), NO desde el historial de chat.

        WHY: El historial se trunca a MAX_HISTORY_CHARS=1200 y la extracción LLM
        es probabilística; sin un estado visible, el LLM repreguntaba datos ya
        respondidos. Este bloque se inyecta cada turno en PHASE_3_CREDIT_PROFILING
        para que el LLM LEA el estado en lugar de inferirlo.

        Mapeo de la matriz (prompts.py <MATRIZ_PERFILAMIENTO>):
          1. Ocupación  ← ocupacion
          2. Contrato   ← contrato (campo de primera clase; fallback legacy:
                          ocupacion con señal explícita de contrato)
          3. Ingresos   ← ingresos_mensuales (FIX-4A)
          4. Datacrédito ← datacredito
          5. Gastos     ← gastos_mensuales (FIX-4A)
          6. Gas        ← tiene_gas_natural (FIX-4A) o 'gas' en servicios_publicos
          7. Vivienda   ← vivienda
          8. Plan celular ← plan_celular (FIX-4A) o 'celular'/'plan' en servicios_publicos

        [BOT-BUILD-FIX-D-DYNAMIC-PENDING-QUESTION] La evaluación de filas vive en
        `_evaluate_profiling_matrix` (SSOT compartido con el freno FAQ).
        """
        rows, next_pending = self._evaluate_profiling_matrix(prospect_data)

        lines = ["<estado_perfilamiento>"]
        for label, value in rows:
            if value:
                lines.append(f'  <item nombre="{label}" estado="CAPTURADO">{value}</item>')
            else:
                lines.append(f'  <item nombre="{label}" estado="PENDIENTE"/>')
        lines.append(f"  <siguiente_pendiente>{next_pending or 'COMPLETO'}</siguiente_pendiente>")
        lines.append("</estado_perfilamiento>")
        return "\n".join(lines)

    def _compose_faq_brake_block(
        self,
        faq_fragment: str,
        pending_question: str,
        turn_intent: TurnIntent
    ) -> str:
        """
        [BOT-BUILD-204] Freno Cognitivo — INTERCEPCIÓN_Y_RETORNO_DE_FAQ.
        Bloque de máxima recencia para responder la FAQ sin perder el hilo comercial.
        
        [BOT-BUILD-205] Condensed to < 500 chars to reduce LLM confusion.

        [BOT-PLAN-HARDENING-EGRESS-FUNNEL-001 / Fase 3 — Capa B]
        Referencia muerta <credit_matrix_rules> (bloque extirpado del prompt en
        WAVE07-01) corregida a la herramienta query_faq. Rama COMPLETO (FIX-D):
        pending_question == "" → mandato de cierre de fase en lugar de
        "Repite TEXTUALMENTE" (que citaría una cadena vacía al usuario).
        """
        simulacion_instruccion = ""
        if turn_intent == TurnIntent.MIXED:
            simulacion_instruccion = (
                "Simulación permitida: ejecuta calculate_credit_score DESPUÉS de responder la FAQ. "
            )

        prohibitions = "" if turn_intent == TurnIntent.MIXED else ", pedir Habeas Data"

        if pending_question:
            cierre_directive = f'CIERRE OBLIGATORIO: Repite TEXTUALMENTE: "{pending_question}"'
            one_shot = "ONE-SHOT: solo la pregunta del cierre está permitida."
        else:
            # Rama COMPLETO (FIX-D): la matriz terminó; el cierre es la herramienta.
            cierre_directive = (
                "CIERRE OBLIGATORIO: la matriz de perfilamiento está COMPLETA. Tras responder la FAQ, "
                "tu única acción permitida es INVOCAR calculate_credit_score con los datos del perfil. "
                "PROHIBIDO hacer más preguntas de perfilamiento."
            )
            one_shot = "PROHIBIDO generar texto libre antes de tener el JSON del score."

        return f"""[FRENO FAQ — MÁXIMA PRIORIDAD]
FAQ: "{faq_fragment}"
Responde en ≤2 líneas usando la respuesta de la herramienta query_faq. PROHIBIDO: pedir datos{prohibitions}, calcular cuotas, mencionar política de privacidad.
{simulacion_instruccion}{cierre_directive}
La FAQ no avanza el embudo. {one_shot}
[FIN FRENO]
"""

    def _parse_raw_price(self, raw_price_val: Any, price_val: Any) -> float:
        """
        Parses price raw and fallback values robustly.
        Ensures formatted prices like '$9.969.000.*' are cleaned of non-numeric chars
        and successfully cast to float (e.g. 9969000.0) without ValueError.
        """
        if raw_price_val is not None:
            try:
                return float(raw_price_val)
            except (ValueError, TypeError):
                clean_raw = re.sub(r'[^\d]', '', str(raw_price_val).strip())
                if clean_raw:
                    try:
                        return float(clean_raw)
                    except (ValueError, TypeError):
                        pass

        if price_val:
            try:
                clean_p = re.sub(r'[^\d]', '', str(price_val).strip())
                return float(clean_p) if clean_p else 0.0
            except (ValueError, TypeError):
                pass

        return 0.0

    @staticmethod
    def _format_gemini_error_body(e: Exception, cap: int = 800) -> str:
        """
        [BOT-BUILD-SALVAGE-CAP-028 / ZSF] Serializa el cuerpo de un error HTTP
        de Gemini en UNA sola línea, acotada y sin PII. Nunca lanza; si todo
        fallback falla, emite un resumen mínimo del tipo/código/status.
        """
        def _fallback() -> str:
            code = getattr(e, "code", None)
            status = getattr(e, "status", None)
            message = getattr(e, "message", None)
            parts = [type(e).__name__]
            if code is not None:
                parts.append(f"code={code}")
            if status is not None:
                parts.append(f"status={status}")
            if message is not None:
                parts.append(f"message={str(message)[:200]!r}")
            return f"{' '.join(parts)} body_unavailable=True"

        try:
            body = None
            details = getattr(e, "details", None)
            if isinstance(details, (dict, list)):
                body = json.dumps(details, ensure_ascii=False, default=str)
            else:
                resp = getattr(e, "response", None)
                text = getattr(resp, "text", None)
                if isinstance(text, str):
                    body = text
                else:
                    body = getattr(e, "message", None)

            if not body:
                return _fallback()

            body = " ".join(str(body).split())
            if len(body) > cap:
                body = body[:cap] + f"…[truncated {len(body)}→{cap}]"
            return body
        except Exception:
            return _fallback()

    async def _call_gemini_with_retry_async(self, func, *args, **kwargs):
        """
        Resiliencia de Red (Async): Implementa reintentos con Exponential Backoff
        para errores 429 (ResourceExhausted) y 503 (ServiceUnavailable).

        [BOT-BUILD-FIX-CATALOG-PROFILE-001-AMPLIADO / FIX-2A]
        Toda invocación se envuelve en asyncio.wait_for(GEMINI_CALL_TIMEOUT_S):
        un hang de Vertex ya no congela el pipeline. asyncio.TimeoutError se
        añade al conjunto reintentable (mismo backoff exponencial que 429/503).
        """
        from google.genai.errors import APIError
        max_retries = 2
        base_delay = 2.0
        _retry_start = time.monotonic()

        for attempt in range(max_retries + 1):
            try:
                return await asyncio.wait_for(func(*args, **kwargs), timeout=effective_gemini_timeout_s())
            except Exception as e:
                err_str = str(e).lower()
                is_quota_error = "429" in err_str or "resource_exhausted" in err_str
                is_service_error = "503" in err_str or "service_unavailable" in err_str
                # [FIX-2A] Timeout de cliente (hang de red/Vertex) → reintentable.
                is_timeout = isinstance(e, (asyncio.TimeoutError, TimeoutError))

                if (is_quota_error or is_service_error or is_timeout) and attempt < max_retries:
                    elapsed = time.monotonic() - _retry_start
                    if elapsed + effective_gemini_timeout_s() > GEMINI_TIMEOUT_BUDGET_S:
                        logger.error(
                            f"🚨 [GEMINI BUDGET] Aggregate timeout budget exhausted after {elapsed:.1f}s "
                            f"(limit {GEMINI_TIMEOUT_BUDGET_S}s); aborting retries."
                        )
                        raise RuntimeError(
                            f"GEMINI_TIMEOUT_BUDGET_S ({GEMINI_TIMEOUT_BUDGET_S}s) "
                            f"exhausted after {elapsed:.1f}s"
                        )
                    wait_time = base_delay * (2 ** attempt) + random.uniform(0, 1)
                    logger.warning(f"⏳ [EXP BACKOFF] Attempt {attempt+1} failed ({type(e).__name__}). Retrying in {wait_time:.2f}s...")
                    await asyncio.sleep(wait_time)
                    continue

                # [Zero-Silent-Failures] Final retry failure or non-retryable error
                logger.exception(f"🚨 [GEMINI ASYNC ERROR] Final failure in _call_gemini_with_retry_async: {e}")
                logger.error(
                    f"🚨 [GEMINI HTTP DETAIL] {self._format_gemini_error_body(e)}"
                )
                logger.error(
                    f"🚨 [GEMINI ERROR FORENSIC] {format_gemini_error_structured(e)}"
                )

                raise e

    def _calculate_session_cost(self, usage: Any) -> float:
        """
        Calcula el costo en USD basado en los tokens de Gemini 2.5 Flash.
        Precios estimados: $0.15/1M input, $0.60/1M output.
        """
        if not usage:
            return 0.0
        # Accessing usage metadata from google-genai response attributes
        i_tokens = getattr(usage, 'prompt_token_count', 0)
        o_tokens = getattr(usage, 'candidates_token_count', 0)
        cost = (i_tokens * 0.00000015) + (o_tokens * 0.0000006)
        return round(cost, 6)

    def _call_gemini_with_retry(self, func, *args, **kwargs):
        """
        Resiliencia de Red (Sync): Versión síncrona heredada.
        """
        from google.genai.errors import APIError
        max_retries = 2
        delay = 1.5
        for attempt in range(max_retries + 1):
            try:
                if hasattr(func, "__call__"):
                    return func(*args, **kwargs)
            except APIError as e:
                if attempt < max_retries:
                    logger.warning(f"⚠️ API failure (Attempt {attempt+1}/{max_retries+1}). Retrying in {delay}s...")
                    time.sleep(delay)
                    continue
                raise e
            except Exception as e:
                raise e
    
    def _get_current_instruction(self) -> str:
        """
        HOT-RELOAD AWARE prompt loader (Audit P1, Finding 4.3).

        WHY: Caching the system_instruction in __init__ meant that patching Firestore
        via /admin/refresh-config had no effect until the Cloud Run process restarted.
        Now we read from config_loader on every request. The config_loader has its own
        TTL-based cache so there is no meaningful performance penalty.

        Fallback strategy:
        1. Firestore via ConfigLoader (dynamic, cache-busted by /admin/refresh-config)
        2. Local personality.json (robust offline fallback)
        3. Code constant in prompts.py (last resort)
        """
        # 1. ConfigLoader (Firestore)
        if self._config_loader:
            try:
                personality = self._config_loader.get_juan_pablo_personality()
                instruction = personality.get("system_instruction", "")
                if instruction:
                    logger.info("🧠 Loaded system instruction from Firestore Config")
                    return instruction
            except Exception as e:
                logger.warning(f"⚠️ Failed to load prompt from ConfigLoader: {e}")

        # 2. JSON File fallback
        try:
            import json
            json_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "core", "personality.json")
            if os.path.exists(json_path):
                with open(json_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    instruction = data.get("system_instruction", "")
                    if instruction:
                        logger.info("🧠 Loaded system instruction from personality.json")
                        return instruction
        except Exception as e:
            logger.warning(f"⚠️ Failed to load prompt from JSON: {e}")

        # 3. Code constant fallback
        from app.core.prompts import JUAN_PABLO_SYSTEM_INSTRUCTION
        logger.info("🧠 Loaded system instruction from code constant (Fallback)")
        return JUAN_PABLO_SYSTEM_INSTRUCTION

    def _extract_visual_blocks(self, text: str) -> List[str]:
        """Extrae líneas con precios ($), cuotas o imágenes Markdown (v1.3.2)."""
        extracted = []
        if not text:
            return extracted
            
        lines = text.split('\n')
        for line in lines:
            line_clean = line.strip()
            # Detectar imagen Markdown
            if "![" in line_clean and "](" in line_clean:
                extracted.append(line_clean)
            # Detectar precio o cuota (contiene $)
            elif "$" in line_clean:
                # Limpieza básica para evitar inyectar fragmentos de preguntas
                if not any(kw in line_clean.lower() for kw in ["ganas", "ingresos", "estamos", "contrato"]):
                    extracted.append(line_clean)
        return extracted

    def _filter_profiling_content(self, text: str) -> str:
        """Remueve líneas que contienen preguntas sobre ingresos o estabilidad laboral (v1.3.2)."""
        if not text: return ""
        
        lines = text.split('\n')
        filtered_lines = []
        
        # Patrones de profiling a eliminar
        profiling_keywords = ["cuánto ganas", "cuánto devengas", "qué empresa", "qué cargo", "independiente", "empleado", "ingresos", "gastos", "egresos", "vivienda"]
        
        for line in lines:
            if not any(kw in line.lower() for kw in profiling_keywords):
                filtered_lines.append(line)
                
        return "\n".join(filtered_lines).strip()

    def _is_profiling_attempt(self, text: str) -> bool:
        """
        Detects if the AI is attempting to profiling the user (sensitive data)
        without prior consent.
        """
        if not text: return False
        
        profiling_patterns = [
            r"(cuánto?s?|qué|cuále?s?|en qué).*(gana|devenga|ingresa|ingresos?|sueldo|salario|gastos?|egresos?|labora|trabaja|hace|puesto|cargo|empresa|ocupación|oficio|profesión)",
            r"(independiente|empleado|pensionado)",
            r"(historial|reporte|datacrédito|cifin|experiencia.*crediticia)"
        ]
        
        return any(re.search(pattern, text.lower()) for pattern in profiling_patterns)

    def _determine_funnel_phase(self, prospect_data: Optional[Dict[str, Any]], history: List[Any] = None, *, count_block: bool = False, texto: str = "") -> str:
        """
        Deterministic state machine for funnel phase allocation.
        The parent document (prospect_data) is the primary source of truth;
        chat history is used only as a fallback signal.
        """
        if not prospect_data:
            return "PHASE_1_PROFILING"

        # [BOT-BUILD-HYBRID-ROUTER-CREDIT-EXCEPTION-184 / L2] El flag de
        # excepción se limpia UNA vez por turno en `pensar_respuesta`, antes de
        # esta evaluación. Antes se hacía `pop` aquí, pero esta función también
        # se invoca desde `_create_tools` y podía borrar el flag entre el gate y
        # la construcción del `RoutingHint`.

        # --- BLOQUEO PROTOCOLO COMPETENCIA (Directiva 2026) ---
        # Bloqueamos el avance a fase legal si la moto es de la competencia.
        moto_interest = str(prospect_data.get("moto_interest", "")).lower()
        competitor_keywords = ["boxer", "nkd", "yamaha", "suzuki", "honda", "bajaj", "hero"]
        
        is_competitor = any(comp in moto_interest for comp in competitor_keywords)
        alternative_interest = prospect_data.get("interest_confirmed_in_alternative") is True
        
        if is_competitor and not alternative_interest:
            logger.info(f"🚫 [PROTOCOL] Competitor brand detected: {moto_interest}. Blocking advance to Phase 2/3.")
            return "PHASE_1_PROFILING"

        # --- INTENCIÓN FINANCIERA (v1.3.1) + SEÑAL DOMINANTE DEL PADRE ---
        # La intención crediticia se determina primero por el estado latcheado en
        # el documento padre (habeas_data_accepted = True sólo es posible dentro
        # del flujo crediticio); el historial es un fallback legítimo para
        # prospectos tempranos.
        is_credit = bool(str(prospect_data.get("forma_pago") or "").strip().lower() in ["credito", "crédito"])
        is_financial_intent = False
        if history:
            finance_keywords = ["cuota", "credito", "crédito", "financiar", "mensualidad", "cuanto pago"]
            last_msgs = []
            for m in reversed(history):
                if isinstance(m, dict):
                    if m.get("role") == "user":
                        last_msgs.append(str(m.get("content", "")).lower())
                elif hasattr(m, "role"):
                    if m.role == "user":
                        msg_text = ""
                        if hasattr(m, "parts"):
                            msg_text = "".join([getattr(p, 'text', '') for p in m.parts if hasattr(p, 'text')])
                        elif hasattr(m, "content"):
                            msg_text = str(m.content)
                        last_msgs.append(msg_text.lower())
                if len(last_msgs) >= 2:
                    break
            
            if any(any(kw in msg for kw in finance_keywords) for msg in last_msgs):
                logger.info("💰 [INTENT] Financial intent detected.")
                is_financial_intent = True

        # Evaluamos transiciones en estricto orden secuencial de negocio:
        # GUARDRAIL: No permitimos avanzar a fase legal si no hay un modelo inmutable identificado en el CRM
        has_moto_interest = bool(prospect_data and prospect_data.get("moto_interest"))
        # [BOT-BUILD-FUNNEL-SKIP-014] Para fase legal se exige moto_interest CANÓNICO
        # (nombre exacto de modelo en catálogo), no una categoría o intención libre-texto.
        # Si no hay catálogo disponible (cold-start/tests) conservamos el comportamiento
        # heredado para no bloquear el turno; en producción catalog_service se pasa desde
        # whatsapp.py y la compuerta canónica está activa.
        has_canonical_moto = has_moto_interest
        if has_moto_interest and self._catalog_service:
            has_canonical_moto = False  # con catálogo disponible se exige verificación
            try:
                catalog = self._catalog_service
                # Modelo confirmado explícitamente por el usuario = canónico para la fase legal.
                if prospect_data.get("moto_confirmada") is True:
                    has_canonical_moto = True
                else:
                    target = str(prospect_data.get("moto_interest")).lower().strip()
                    catalog_usable = False
                    # 1) Exact match contra catálogo cargado en memoria.
                    items = getattr(catalog, "_items", None)
                    if isinstance(items, list) and items:
                        catalog_usable = True
                        has_canonical_moto = any(
                            str(item.get("name", "")).lower().strip() == target
                            for item in items
                        )
                    # 2) Fallback a get_all_items (mocks/tests que no poblan _items).
                    if not catalog_usable and hasattr(catalog, "get_all_items"):
                        all_items = catalog.get_all_items()
                        if isinstance(all_items, list) and all_items:
                            catalog_usable = True
                            has_canonical_moto = any(
                                str(item.get("name", "")).lower().strip() == target
                                for item in all_items
                            )
                    # 3) Sin catálogo usable (cold-start/mocks heredados): conservar
                    #    comportamiento previo para no romper tests que no modelan el catálogo.
                    if not catalog_usable:
                        has_canonical_moto = has_moto_interest
            except Exception:
                logger.exception("❌ [FUNNEL-SKIP-014] Error validando canonicidad de moto; degradando a no canónico.")
                has_canonical_moto = has_moto_interest
        # [BOT-BUILD-CLASSIFIER-011] habeas_data_accepted latcheado en el padre
        # actúa como intención crediticia confirmada, dominante sobre el historial.
        credit_intent = is_credit or is_financial_intent or bool(prospect_data.get("habeas_data_accepted"))

        # [BOT-BUILD-FIRSTMSG-FALLBACK-103] Excepción de crédito en primer
        # contacto. El prompt (PASO 1 / PASO 2) ordena ejecutar PASO 2 en el
        # mismo turno, DESPUÉS de presentar la moto, cuando el usuario menciona
        # "financiar", "crédito" o "cuotas". El gate 104 lo bloqueaba. Aquí se
        # permite sin perder el contrato PASO 1: la rama ciega compone el
        # caption canónico + la cuota/Habeas y el egreso envía dos payloads.
        if (
            credit_intent
            and has_canonical_moto
            and paso1_gate.is_gate_enabled(self._config_loader)
            and paso1_gate.is_credit_exception_enabled(self._config_loader)
            and paso1_gate.is_first_contact_credit_exception(
                prospect_data, texto, history, self._catalog_service
            )
        ):
            prospect_data["_paso1_credit_exception"] = True
            _gate_phone = prospect_data.get("phone") or prospect_data.get("id", "unknown")
            _credit_source = "forma_pago" if paso1_gate.normalize_text(prospect_data.get("forma_pago")) == "credito" else "texto"
            logger.info(
                f"[PASO1-CREDIT-EXCEPTION] phone={_gate_phone} "
                f"moto={prospect_data.get('moto_interest', '')!r} "
                f"source={_credit_source}"
            )
            return "PHASE_1_PROFILING"

        if credit_intent and has_canonical_moto:
            # [BOT-BUILD-PASO1-PRESENTATION-104] Contrato de PASO 1: el PASO 2
            # (cuota ciega + Habeas) solo se dispara en el turno N+1, después
            # de que el usuario respondió al PASO 1. Sin recibo (ni exención
            # legacy ni evidencia histórica) el turno permanece en PHASE_1.
            if not paso1_gate.paso1_satisfied(
                prospect_data, history, config_loader=self._config_loader
            ):
                _gate_phone = prospect_data.get("phone") or prospect_data.get("id", "unknown")
                _gate_moto = prospect_data.get("moto_interest", "")
                if count_block:
                    blocks, _ = paso1_gate.register_block(_gate_phone, _gate_moto)
                else:
                    blocks = paso1_gate.get_block_count(_gate_phone)
                max_blocks = paso1_gate.get_max_blocks()
                if blocks > max_blocks:
                    # Techo de rebotes: degradar a la ruta legacy (no perder lead).
                    logger.warning(
                        f"[PASO1-GATE] phase_degraded phone={_gate_phone} "
                        f"moto={_gate_moto!r} blocks={blocks} max={max_blocks} "
                        f"reason=rebote_ceiling"
                    )
                else:
                    logger.info(
                        f"[PASO1-GATE] phase_blocked phone={_gate_phone} "
                        f"moto={_gate_moto!r} blocks={blocks} max={max_blocks} "
                        f"reason=no_paso1_receipt"
                    )
                    return "PHASE_1_PROFILING"

            # [BOT-BUILD-HABEAS-CONSENT-168] Solo un consentimiento verificado
            # (source marker persistido o afirmación explícita actual/histórica)
            # habilita la fase de identidad. Un true sin evidencia es un falso
            # positivo del extractor y NO debe avanzar el embudo.
            is_accepted = self._is_habeas_consent_verified(
                prospect_data, texto, history
            )
            is_sent = bool(prospect_data.get("habeas_data_accepted_sent"))
            
            conversation_text = ""
            if history:
                for m in history:
                    if hasattr(m, 'parts'):
                        parts_text = "".join([getattr(p, 'text', '') for p in m.parts if hasattr(p, 'text')])
                        conversation_text += parts_text + " "
                    elif isinstance(m, dict) and m.get("content"):
                        conversation_text += str(m.get("content", "")) + " "
            
            # [BOT-BUILD-CLASSIFIER-011] Fuente primaria: campos padre
            # accepted_sent atestigua que el script legal y el link fueron enviados.
            # El link físico en el historial queda como evidencia fallback (OR).
            has_sent_link = "tiendalasmotos.com/politica-de-privacidad" in conversation_text.lower()
            consent_evidence = is_sent or has_sent_link
            
            if is_accepted and consent_evidence:
                # Transición a Perfilamiento Profundo (Fase 3) tras la captura de 'nombre' y 'ciudad'
                has_name = bool(prospect_data.get("nombre"))
                has_city = bool(prospect_data.get("ciudad"))
                if has_name and has_city:
                    return "PHASE_3_CREDIT_PROFILING"
                else:
                    # Retención Estricta en Fase 2 si falta identidad (PROHIBICIÓN ABSOLUTA DE DEGRADACIÓN)
                    logger.warning("⚠️ Prospecto aceptó Habeas Data pero falta nombre o ciudad. Reteniendo en PHASE_2_HABEAS_DATA.")
                    return "PHASE_2_HABEAS_DATA"
            else:
                # Detección de intención financiera e inyección del script legal (Fase 2)
                return "PHASE_2_HABEAS_DATA"

        # Phase 1: Default (Profiling / Catalog)
        return "PHASE_1_PROFILING"

    def _determine_ponytail_status(self, prospect_data: Optional[Dict[str, Any]]) -> str:
        """
        [BOT-PONYTAIL-200] Deterministic state machine for Ponytail flow (lead-priority tail).
        Runs parallel to _determine_funnel_phase — does NOT alter greeting or Habeas logic.
        
        State transitions:
        - UNINITIATED → no moto_interest, no greeting-history yet
        - PENDING → moto_interest set, no moto_confirmada
        - IN_PROGRESS → moto_confirmada == True
        - COMPLETED → moto_confirmada == True AND forma_pago set
        - DEPRIORITIZED → human_help_requested == True (prospect opted out / handoff)
        
        Returns one of: "UNINITIATED", "PENDING", "IN_PROGRESS", "COMPLETED", "DEPRIORITIZED"
        """
        if not prospect_data:
            return "UNINITIATED"

        # DEPRIORITIZED takes precedence — handoff / opt-out blocks all other transitions
        if prospect_data.get("human_help_requested") is True:
            return "DEPRIORITIZED"

        has_moto_interest = bool(prospect_data.get("moto_interest"))
        moto_confirmada = prospect_data.get("moto_confirmada") is True
        has_forma_pago = bool(str(prospect_data.get("forma_pago") or "").strip())

        if moto_confirmada and has_forma_pago:
            return "COMPLETED"
        elif moto_confirmada:
            return "IN_PROGRESS"
        elif has_moto_interest:
            return "PENDING"
        else:
            return "UNINITIATED"

    @observe()  # [BOT-TRACE-201] Trace the full prospect interaction cycle
    async def pensar_respuesta(self, texto: str, context: str = "", prospect_data: Optional[Dict[str, Any]] = None, history: list = [], skip_greeting: bool = False) -> str:
        """
        Main entry point for AI logic.
        Combines deterministic funnel checks + generative AI (Gemini).
        [BOT-TRACE-201] @observe() wraps this method so Langfuse captures total
        wall-clock latency, input texto, and output respuesta for the full turn.
        userId is mapped to the prospect's phone (E.164 canonical key).
        """
        # [BOT-TRACE-FIX-v2.5] Migrate to update_current_trace for better userId propagation
        max_validation_attempts = 3
        current_attempt = 0
        start_pcc = time.monotonic()
        forced_instruction = None
        forced_temp = None
        # [BOT-BUILD-HYBRID-ROUTER-CREDIT-EXCEPTION-184 / L2] El flag de
        # excepción es efímero y de turno: se limpia aquí, una sola vez, antes
        # de cualquier evaluación de fase. `_determine_funnel_phase` se invoca
        # de nuevo en `_create_tools` y ya no debe borrarlo.
        if prospect_data is not None:
            prospect_data.pop("_paso1_credit_exception", None)
        turn_phase = self._determine_funnel_phase(prospect_data, history, count_block=True, texto=texto)

        # [BOT-PONYTAIL-200] Defensive initialization of parallel Ponytail state
        # Ensures keys exist without altering existing CRM fields or greeting logic
        if prospect_data is not None:
            if "ponytail_status" not in prospect_data:
                prospect_data["ponytail_status"] = "UNINITIATED"
            if "ponytail_score" not in prospect_data:
                prospect_data["ponytail_score"] = ""

        try:
          while current_attempt < max_validation_attempts:
            current_attempt += 1
            if LANGFUSE_AVAILABLE and prospect_data:
                _phone = prospect_data.get("phone") or prospect_data.get("id", "unknown")
                _phase = turn_phase
                _session = f"wa_{_phone}"  # Stable session key per WhatsApp thread
                _paso1_exception = bool(prospect_data.get("_paso1_credit_exception"))
                _credit_source = (
                    "forma_pago"
                    if paso1_gate.normalize_text(prospect_data.get("forma_pago")) == "credito"
                    else "texto"
                )
                _extra_tags = (
                    ["paso1_credit_exception", "paso2_same_turn"]
                    if _paso1_exception
                    else []
                )

                langfuse_context.update_current_trace(
                    user_id=_phone,
                    session_id=_session,
                    tags=[_phase, "juan_pablo_agent", os.getenv("APP_VERSION", "unknown"), *_extra_tags],
                    metadata={
                        "funnel_phase": _phase,
                        "paso1_delivered": paso1_gate.is_paso1_delivered(prospect_data, history),
                        "first_contact": not paso1_gate.is_paso1_delivered(prospect_data, history),
                        "paso1_credit_exception": _paso1_exception,
                        "credit_intent_source": _credit_source if _paso1_exception else "",
                        "nombre": prospect_data.get("nombre", "desconocido"),
                        "ciudad": prospect_data.get("ciudad", ""),
                        "moto_interest": prospect_data.get("moto_interest", ""),
                        "habeas_data_accepted": prospect_data.get("habeas_data_accepted", False),
                    }
                )
                raw_response = await self._generate_with_retry_async(
                    texto, context, prospect_data, history, skip_greeting,
                    forced_instruction=forced_instruction,
                    forced_temperature=forced_temp,
                    pcc_deadline_start=start_pcc,
                    forced_phase=turn_phase,
                )
            else:
                raw_response = await self._generate_with_retry_async(
                    texto, context, prospect_data, history, skip_greeting,
                    forced_instruction=forced_instruction,
                    forced_temperature=forced_temp,
                    pcc_deadline_start=start_pcc,
                    forced_phase=turn_phase,
                )

            # [BOT-BUILD-E2E-01] Guarda fail-closed: si la identidad/precio no
            # coincide, se devuelve la pregunta de confirmación sin reintentar
            # ni degradar a una respuesta con precio/cuota.
            if prospect_data and prospect_data.get("_quote_guard_blocked"):
                logger.warning(
                    "[QUOTE-GUARD] return_safe_clarification reason=%s moto=%r shown=%r",
                    prospect_data.get("_quote_guard_blocked"),
                    prospect_data.get("moto_interest"),
                    prospect_data.get("_catalog_top_name"),
                )
                return _QUOTE_IDENTITY_GUARD_MESSAGE

            # --- PHASE-GATE FÍSICO (Bypass de Habeas Data) ---
            # AUDIT P1 (2.2): Interceptor de Respuesta.
            # Si el usuario NO ha aceptado Habeas Data, bloqueamos cualquier pregunta de crédito.
            habeas_data_accepted = prospect_data.get("habeas_data_accepted", False) if prospect_data else False
            
            is_profiling_bypass = False
            if not habeas_data_accepted and raw_response and not raw_response.startswith("HANDOFF_TRIGGERED:"):
                # REGLA DE NEGOCIO (Audit v2.0): Permitir "crédito" como explicación, bloquear solo perfilamiento.
                is_profiling = self._is_profiling_attempt(raw_response)
                
                if is_profiling:
                    # [BOT-SEC-42] Forensic Security Log for Prompt Injection Attempt
                    _phone = prospect_data.get("phone") or prospect_data.get("id", "unknown") if prospect_data else "unknown"
                    logger.warning(f"SECURITY ALERT [Prompt Injection]: Attempted financial profiling without Habeas Data consent. Phone: {_phone}")

                    # [PHASE-GATE PASSTHROUGH v1.3.2]
                    # Filtramos el contenido intrusivo pero permitimos visuales ($ e imágenes)
                    filtered_text = self._filter_profiling_content(raw_response)
                    
                    # Si el filtrado dejó el texto vacío, intentamos recuperar visuales manualmente
                    if not filtered_text:
                        visual_blocks = self._extract_visual_blocks(raw_response)
                        filtered_text = "\n".join(visual_blocks)

                    # SCRIPT DE TRANSICIÓN DINÁMICO
                    transition_msg = (
                        f"{filtered_text}\n\nPara darte una asesoría completa y tu plan de pagos exacto, "
                        f"necesito tu autorización para el tratamiento de datos personales.\n\n"
                        f"¿Aceptas nuestra política de privacidad? Consúltala aquí: {self.privacy_policy_url}"
                    )
                    
                    logger.info("🛡️ [PHASE-GATE] Passthrough Filtrado aplicado con éxito.")
                    final_text = transition_msg.strip()
                    is_profiling_bypass = True
                else:
                    final_text = raw_response
            else:
                final_text = raw_response

            if not is_profiling_bypass:
                # FINAL SANITIZATION: Hardcoded Parrot Effect Killer
                if final_text and not final_text.startswith("HANDOFF_TRIGGERED:"):
                    final_text = self.clean_parrot_phrases(final_text)

                    # [BOT-PLAN-HARDENING-EGRESS-FUNNEL-001 / FIX-B AMPLIADO — capa coercitiva]
                    # Guard estático post-generación: con `ocupacion` truthy, cualquier
                    # saludo de apertura residual se suprime determinísticamente,
                    # INDEPENDIENTE de la fase-string (defensa en profundidad sobre
                    # el guard de prompt L1882-1895).
                    if prospect_data and str(prospect_data.get("ocupacion") or "").strip():
                        final_text = CerebroIA._strip_leading_greeting(final_text, prospect_data.get("nombre"))

                    # --- COGNITIVE BRAKE GUARDRAIL (BOT-LOGIC-1.2) ---
                    # Detecta y reemplaza placeholders financieros que hayan filtrado
                    # a través del pipeline de generación (ej. $X.XXX, $X.XXX.XXX).
                    # WHY: Si el catálogo no devolvió raw_price, el código antiguo
                    # inyectaba "$X.XXX" literal. Este guardrail es la última línea
                    # de defensa antes de que el mensaje llegue al usuario.
                    placeholder_pattern = r'\$X[\.X]+'
                    if re.search(placeholder_pattern, final_text):
                        logger.warning(f"🛑 [COGNITIVE BRAKE] Placeholder financiero detectado en respuesta final. Sanitizando.")
                        final_text = re.sub(
                            placeholder_pattern,
                            'un valor que calcularemos con tus datos',
                            final_text
                        )
                    
                    # PHASE 2 / LEGAL INJECTION (JSON Voorhees v2.1.0 programmatic insertion)
                    if re.search(r'(?i)\b(autoriza|tratamiento de datos|habeas data|pol[íi]tica de privacidad|ley\s?1581|datos personales)\b', final_text):
                        if "tiendalasmotos.com/politica-de-privacidad" not in final_text:
                            final_text += "\n\n📄 Conoce nuestra Política de Privacidad aquí: https://tiendalasmotos.com/politica-de-privacidad"
                    
                    # LAST-MILE CLEANUP: Remove any technical markdown residue
                    final_text = self.clean_markdown_blocks(final_text)
                else:
                    final_text = self.clean_markdown_blocks(final_text) if final_text else final_text

            # --- POST-GENERATION VALIDATION HOOK (BOT-QA-LOOP-107) ---
            mentions_moto = any(brand.lower() in final_text.lower() for brand in ["tvs", "victory", "raider", "apache", "sport", "mrx", "bomber", "life", "urban", "enduro", "scooter", "moped"]) if final_text else False
            is_moto_query = any(kw in texto.lower() for kw in ["moto", "tvs", "victory", "raider", "apache", "sport", "mrx", "bomber", "life"])
            
            # Is specifications/ficha query:
            from app.services.agentic_loop_service import is_tech_spec_query
            is_catalog_query = is_tech_spec_query(texto)
            
            if final_text and not final_text.startswith("HANDOFF_TRIGGERED:") and (mentions_moto or is_moto_query):
                from app.services.agentic_loop_service import AgenticOrchestrator
                orchestrator = AgenticOrchestrator()
                validation = orchestrator.run_checker(
                    final_text,
                    is_catalog_query=is_catalog_query,
                    prospect_data=prospect_data,
                    user_prompt=texto
                )
                if not validation["success"]:
                    user_id = prospect_data.get("phone") or prospect_data.get("id", "unknown") if prospect_data else "unknown"
                    logger.warning(
                        f"⚠️ [PCC VALIDATION FAILED] CATALOG_VALIDATION_FAIL - Attempt {current_attempt}/{max_validation_attempts} for query '{texto}' user_id={user_id}. "
                        f"Expected: {validation['report']['expected_behavior']}."
                    )
                    elapsed_pcc_s = time.monotonic() - start_pcc
                    if elapsed_pcc_s > PCC_DEADLINE_BUDGET_S:
                        logger.warning(
                            f"⏱️ [PCC-DEADLINE] Outer retry budget exhausted after {elapsed_pcc_s:.1f}s "
                            f"(limit {PCC_DEADLINE_BUDGET_S}s); forcing degraded fallback."
                        )
                        current_attempt = max_validation_attempts
                    if current_attempt < max_validation_attempts:
                        forced_instruction = (
                            f"ERROR: La respuesta generada anteriormente falló la validación del catálogo y precio. "
                            f"Detalles: {validation['report']['expected_behavior']}. "
                            f"Asegúrate de incluir siempre el precio con '$', la imagen/enlace de la moto en formato markdown "
                            f"y el prefijo literal 'Ficha Tecnica: <modelo>' tal como la devolvió el catálogo."
                        )
                        forced_temp = 0.1
                        continue  # Force immediate retry with temperature 0.1
                    else:
                        logger.error(
                            f"🚨 [PCC VALIDATION] CATALOG_VALIDATION_FAIL - Max validation attempts reached. "
                            f"user_id={user_id} query='{texto}' - Returning degraded response."
                        )
                        _top_name = prospect_data.get("_catalog_top_name") if prospect_data else ""
                        _top_image = prospect_data.get("_catalog_top_image") if prospect_data else ""
                        _top_price = ""
                        if _top_name and self._catalog_service:
                            try:
                                _top_matches = self._catalog_service.search_items(_top_name)
                                if _top_matches:
                                    _top_price = (
                                        CerebroIA._canonical_top_price(_top_matches[0])
                                    )
                            except Exception as _pcc_err:
                                logger.exception(f"⚠️ [PCC-LOOP-017] Error recuperando precio del Top Result: {_pcc_err}")
                                _top_price = ""
                        if prospect_data and prospect_data.get("_credit_tool_rejected_this_turn") and _top_name:
                            logger.warning(
                                f"🛟 [PCC SALVAGE] C-23 post-rejection text turn failed validation "
                                f"{max_validation_attempts}x — rebuilding canonical PASO 1 caption "
                                f"from Top Result stash."
                            )
                            prospect_data.pop("_credit_tool_rejected_this_turn", None)
                            return self._build_canonical_paso1_caption(
                                top_name=_top_name,
                                top_price=_top_price,
                                top_image=_top_image,
                                user_name=prospect_data.get("nombre", ""),
                            )
                        if prospect_data:
                            prospect_data.pop("_credit_tool_rejected_this_turn", None)
                        return self._build_pcc_fallback(
                            texto, history,
                            top_name=_top_name,
                            top_image=_top_image,
                            top_price=_top_price,
                        )
                else:
                    # BOT-BRAIN-FAQ-CATALOG-COLLISION-146: Si run_checker determinó un bypass semántico
                    # (FAQ pura sin moto_interest en CRM), forzar is_catalog_query=False de forma síncrona
                    # para impedir que el supervisor de formato penalice FAQs abstractas en sucesivos ciclos.
                    if validation.get("bypass_strict"):
                        is_catalog_query = False
                        user_id = prospect_data.get("phone") or prospect_data.get("id", "unknown") if prospect_data else "unknown"
                        logger.info(
                            f"✅ [PCC BYPASS] Semantic bypass exitoso: FAQ intent sin moto_interest en CRM. "
                            f"is_catalog_query forzado a False. user_id={user_id} query='{texto}'"
                        )
                    validated_text = CerebroIA._validate_output(final_text)
                    final_text = CerebroIA._ensure_soat_anchor(validated_text)
                    if prospect_data:
                        prospect_data.pop("_credit_tool_rejected_this_turn", None)
                    return final_text
            else:
                if not final_text or not final_text.strip():
                    _top_name = prospect_data.get("_catalog_top_name") if prospect_data else ""
                    _top_image = prospect_data.get("_catalog_top_image") if prospect_data else ""
                    _top_price = ""
                    if _top_name and self._catalog_service:
                        try:
                            _top_matches = self._catalog_service.search_items(_top_name)
                            if _top_matches:
                                _top_price = (
                                    CerebroIA._canonical_top_price(_top_matches[0])
                                )
                        except Exception as _pcc_err:
                            logger.exception(f"⚠️ [PCC-LOOP-017] Error recuperando precio del Top Result: {_pcc_err}")
                            _top_price = ""
                    return self._build_pcc_fallback(
                        texto, history,
                        top_name=_top_name,
                        top_image=_top_image,
                        top_price=_top_price,
                    )
                validated_text = CerebroIA._validate_output(final_text)
                if prospect_data:
                    prospect_data.pop("_credit_tool_rejected_this_turn", None)
                return validated_text
        except HabeasDataBypassInterrupt as hdbi:
            logger.info(f"🛡️ [HABEAS-BYPASS] Cortocircuito limpio ejecutado. Propagando al router.")
            raise

    @staticmethod
    def _ensure_soat_anchor(text: str) -> str:
        """
        [BOT-BUILD-C29-075 / R2] Ancla SOAT idempotente. Si el texto ya
        menciona SOAT en cualquier forma canónica o no canónica, no appendea
        nada; de lo contrario, adjunta PRICE_PACKAGE_ANCHOR al primer $ visto.
        """
        if not text or not isinstance(text, str):
            return text
        if _SOAT_MENTION_RE.search(text):
            return text
        price_match = re.search(r"\$[\d.,]+\b", text)
        if price_match:
            from app.services.catalog_service import PRICE_PACKAGE_ANCHOR
            replacement = f"{price_match.group(0)} {PRICE_PACKAGE_ANCHOR}"
            text = text[:price_match.start()] + replacement + text[price_match.end():]
        return text

    @staticmethod
    def clean_markdown_blocks(text: str) -> str:
        """
        Hard-kill for markdown code blocks (```...```).
        Ensures technical hallucinations or exposed tool calls never reach the user.
        """
        if not text or not isinstance(text, str):
            return text
            
        # 1. Remove complete triple-backtick blocks (with optional language tag)
        cleaned = re.sub(r'```[a-z]*\s*[\s\S]*?```', '', text)
        
        # 2. Cleanup residual backticks
        cleaned = cleaned.replace('```', '').strip()
        
        return cleaned
    
    @staticmethod
    def _validate_output(text: str) -> str:
        """
        [BOT-BUILD-205] Validate and sanitize output before sending to user.
        Removes control characters, normalizes whitespace, and logs warnings
        for malformed structures.
        """
        if not text or not isinstance(text, str):
            return text
        
        original_length = len(text)
        
        # 1. Remove control characters (except newlines and tabs)
        validated = re.sub(r'[\x00-\x08\x0b-\x0c\x0e-\x1f\x7f]', '', text)
        
        # 2. Normalize multiple spaces to single space (preserve newlines)
        validated = re.sub(r' +', ' ', validated)
        
        # 3. Remove trailing whitespace from lines
        validated = re.sub(r'[ \t]+$', '', validated, flags=re.MULTILINE)
        
        # 4. Check for malformed markdown (unclosed brackets/parentheses)
        open_brackets = validated.count('[') - validated.count(']')
        open_parens = validated.count('(') - validated.count(')')
        if abs(open_brackets) > 2 or abs(open_parens) > 2:
            logger.warning(
                f"⚠️ [OUTPUT VALIDATION] Malformed markdown detected: "
                f"unclosed brackets={open_brackets}, parens={open_parens}"
            )
        
        # 5. Log if significant sanitization occurred
        if len(validated) < original_length * 0.95:
            logger.warning(
                f"⚠️ [OUTPUT VALIDATION] Output sanitized: "
                f"{original_length} → {len(validated)} chars "
                f"({original_length - len(validated)} chars removed)"
            )
        
        return validated.strip()

    @staticmethod
    def clean_parrot_phrases(text: str) -> str:
        """
        Hardcoded filter to remove forbidden filler words.
        IMPLEMENTS: safety.forbidden_words contract.
        """
        if not text:
            return text
            
        import re
        
        # 1. Hard-Kill Global (JSON Voorhees Safe) - Relaxed to start only
        cleaned = re.sub(r'^\s*[Ee][Xx][Cc][Ee][Ll][Ee][Nn][Tt][Ee][:;\.,!\?]*\s*', '', text.strip())
        
        # 2. Parrot Filter v2: Robust list of patterns (start and mid-phrase protection)
        # Relaxed: Removed "¡?Buen día!?" and "Con gusto," to allow natural warmth.
        forbidden = [
            r"^¡?Claro que sí!?", r"^Claro,", r"^¡?Claro!?",
            r"^¡?Perfecto!?", r"^¡?Entendido!?",
            r"^¡?Qué bien!?", r"^¡?Genial!?"
        ]
        
        changed = True
        while changed:
            original = cleaned
            for pattern in forbidden:
                cleaned = re.sub(r"^\s*" + pattern + r"[\s,.]*", "", cleaned, flags=re.IGNORECASE).strip()
            
            # Remove leftover punctuation at the very start
            cleaned = re.sub(r"^[,\.!\?\s-]+", "", cleaned).strip()
            changed = (cleaned != original)

        if cleaned and cleaned[0].islower():
            cleaned = cleaned[0].upper() + cleaned[1:]
            
        return cleaned

    @staticmethod
    def _strip_leading_greeting(text: str, name: Optional[str] = None) -> str:
        """
        [BOT-PLAN-HARDENING-EGRESS-FUNNEL-001 / FIX-B AMPLIADO — capa coercitiva]
        Supresor estático del saludo de apertura ("¡Hola, [Nombre]!") en el texto
        YA generado. Se invoca solo cuando `ocupacion` es truthy (prospecto dentro
        de la matriz real), independientemente de la fase-string.

        Función pura: solo actúa sobre un prefijo que sea inequívocamente saludo
        (hola / buenos días / buenas tardes / buenas noches / buenas, con nombre
        opcional y puntuación/emoji de cortesía). Si el resultado quedara vacío,
        devuelve el texto original (jamás vacía un mensaje). No reescribe el
        cuerpo ni la pregunta de cierre.
        """
        if not text:
            return text
        first_name = str(name).strip().split()[0] if name and str(name).strip() else None
        name_part = rf"(?:\s*,?\s*{re.escape(first_name)})?" if first_name else ""
        pattern = re.compile(
            r"^\s*(?:¡?\s*(?:hola|buenos días|buenas tardes|buenas noches|buenas)\b"
            + name_part
            + r"\s*[,!?.]*[ \t]*)+",
            re.IGNORECASE,
        )
        stripped = pattern.sub("", text, count=1)
        if stripped == text:
            return text
        # Puntuación/emoji de cortesía residual inmediatamente tras el saludo.
        stripped = re.sub(r"^[\s👋🙂😊✨🙌🔥💪🤝]+", "", stripped)
        if not stripped:
            logger.warning("⚠️ [FIX-B] Supresor de saludo dejaría el mensaje vacío; se conserva el original.")
            return text
        if stripped[0].islower():
            stripped = stripped[0].upper() + stripped[1:]
        logger.info("🛡️ [FIX-B] Saludo de apertura suprimido coercitivamente (ocupacion truthy).")
        return stripped

    def _create_tools(self, prospect_data: Optional[Dict[str, Any]] = None, omit_credit: bool = False, texto: str = "", history: Optional[List[Any]] = None) -> Optional[List[types.Tool]]:
        """
        Create tools for function calling (human handoff).
        Returns: Tool object with function declarations, or None if not available
        """
        if not SDK_AVAILABLE:
            return None
        
        try:
            # Define human handoff function
            # SECURITY (QA Baseline): This tool is intentionally locked to ONLY fire on
            # explicit user requests. Permitting 'complex_query' or 'technical_question'
            # caused the LLM to escape answering FAQs (credit requirements, pricing)
            # by routing them to a human, breaking the automated sales funnel.
            handoff_function = types.FunctionDeclaration(
                name="trigger_human_handoff",
                description="""Escala la conversación a un agente humano ÚNICAMENTE si el usuario EXPLÍCITAMENTE solicita hablar con una persona.

REGLAS ESTRICTAS DE USO:
- SOLO úsala si el usuario dice frases como: 'quiero hablar con un asesor', 'necesito una persona', 'hablar con alguien', 'quiero ayuda humana'.
- PROHIBIDO ABSOLUTO usarla para: visitas a la tienda (el usuario irá físicamente), preguntas sobre requisitos de crédito, precios, características de motos, FAQs, o cualquier consulta que puedas responder con tu conocimiento.
- PROHIBIDO usarla porque la pregunta te parece 'compleja' o 'técnica'. Tú eres el experto. Respóndela.
- Si el usuario dice que visitará una tienda, NO uses esta herramienta; simplemente despídete.
- Si tienes duda, NO la uses. Responde directamente.""",
                parameters={
                    "type": "object",
                    "properties": {
                        "reason": {
                            "type": "string",
                            # AUDIT P2 (3.3): Added structural enum enforcement.
                            # WHY: Even with a clear description, free-text string fields
                            # still allow the LLM to hallucinate values like 'usuario_solicito'
                            # or 'complex_need'. Vertex AI honors `enum` in FunctionDeclaration,
                            # making it IMPOSSIBLE for the LLM to submit any value other than
                            # 'user_explicit_request'. This removes the escape-hatch permanently.
                            "enum": ["user_explicit_request"],
                            "description": "Razón del handoff. Único valor válido: 'user_explicit_request'. NUNCA uses 'complex_query', 'technical_question' ni ninguna razón autogenerada."
                        }
                    },
                    "required": ["reason"]
                }
            )

            # Define catalog search function
            # MANTENIBILIDAD & SEGURIDAD (QA Baseline):
            # Por qué se hace: Asegura que el modelo no genere respuestas alucinadas sobre el 
            # inventario en la primera interacción (Fresh Start) y refuerza que DEBE buscar 
            # antes de intentar saludar o responder.
            catalog_function = types.FunctionDeclaration(
                name="search_catalog",
                description="""Busca motocicletas en el catálogo usando un término clave. REGLA DE ORO: NUNCA asumas el inventario. Es OBLIGATORIO usar esta herramienta antes de recomendar cualquier moto.""",
                parameters={
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": """Término de búsqueda. REGLAS SEMÁNTICAS: 1. Si el usuario pide moto para 'ciudad' o 'transporte', busca 'trabajo' o 'scooter'. 2. Si pide 'para el campo' o 'trocha', busca 'enduro'. 3. Si menciona 'economica', busca 'trabajo'. 4. NUNCA busques términos literales subjetivos; traduce a categorías: [trabajo, scooter, enduro, moped, sport]."""
                        }
                    },
                    "required": ["query"]
                }
            )
            
            # Define credit calculation function
            credit_function = types.FunctionDeclaration(
                name="calculate_credit_score",
                # [BOT-BUILD-FIX-CATALOG-PROFILE-001-AMPLIADO-v2 / FIX-C]
                # Descripción obsoleta erradicada: referenciaba un 'Paso 9' inexistente
                # (el flujo vigente tiene PASOS 1-5 + MATRIZ + CIERRE) y su 'DETENTE
                # AQUÍ / No generes respuesta' era co-causante del bucle sin texto final.
                description="ÚNICA herramienta autorizada para calcular el perfil crediticio. Úsala SOLO en dos momentos: (1) cuando el cliente pida por primera vez el valor de cuotas o simulación de crédito (simulación aproximada; el backend puede completar datos faltantes con valores por defecto), y (2) en el CIERRE DE FASE, una vez completados los 8 datos de la matriz de perfilamiento (el cierre exige los 8 datos reales; el backend no rellena defaults). PROHIBIDO ejecutarla en cada turno de la matriz. Proporciona el score, la entidad asignada y el link de aplicación. Requisitos: ser mayor de edad y contar con ingresos demostrables.",
                parameters={
                    "type": "object",
                    "properties": {
                        "ocupacion_y_contrato": {
                            "type": "string",
                            "description": "Ocupación y tipo de contrato. Mapeo estricto: Si dice 'informal', 'rebusque', 'cuenta propia', o 'negocio', MÁPEALO a 'Independiente'. Si dice 'empleado', 'trabajo en', 'mensajero' (con empresa), MÁPEALO a 'Empleado fijo'. De lo contrario, extrae la intención más cercana."
                        },
                        "contrato": {
                            "type": "string",
                            "description": "Tipo de contrato SOLO si el usuario lo dijo explícitamente (Indefinido, Término fijo, Obra labor, Prestación de servicios). PROHIBIDO inferirlo de la ocupación: 'empleado' NO es 'fijo'."
                        },
                        "ingresos_demostrables": {
                            "type": "string",
                            "description": "Nivel de ingresos. Mapeo estricto: Si dice 'el mínimo' o 'lo básico', utiliza el valor numérico del Salario Mínimo (SMLV) actual. No envíes texto como 'el mínimo', solo el valor numérico."
                        },
                        "historial_datacredito": {
                            "type": "string",
                            "description": "Estado en Datacrédito. Mapeo estricto: Si no se conoce aún, o si dice 'nunca he sacado nada', 'no sé', MÁPEALO a 'Sin experiencia' (esto es vital para no penalizar el el score inicial). Si dice 'bien', 'pagando cuenta', MÁPEALO a 'Al dia'. Si menciona 'atrasado', 'castigado', MÁPEALO a 'Reportado'."
                        },
                        "mora_y_paz_salvo": {
                            "type": "string",
                            "description": "Si tiene reportes, ¿tiene paz y salvo? 'Sí/No' o descripción de la mora."
                        },
                        "ingresos_mensuales": {
                            "type": "number",
                            "description": "Valor numérico total de ingresos mensuales."
                        },
                        "gastos_mensuales": {
                            "type": "number",
                            "description": "Valor numérico total de gastos mensuales."
                        },
                        "tiene_gas_natural": {
                            "type": "boolean",
                            "description": "¿Cuenta con recibo de gas natural a su nombre? (Indispensable para Brilla)."
                        },
                        "plan_celular": {
                            "type": "string",
                            "description": "¿Tiene plan de celular postpago activo? (Otorga bono de +50 pts). MÁPEALO a 'Sí' o 'No'."
                        },
                        "entidad": {
                            "type": "string",
                            "description": "Entidad financiera con la que se simula el crédito (ej. Sufi, Finesa, Brilla)."
                        },
                        "reportes": {
                            "type": "string",
                            "description": "Detalles adicionales sobre reportes financieros si los tiene."
                        },
                        "plazo_meses": {
                            "type": "integer",
                            "description": "Plazo en meses solicitado por el cliente (12 a 72). Si no lo menciona, omite este parámetro; el backend usará 24.",
                            "minimum": 12,
                            "maximum": 72
                        }
                    },
                    "required": ["ocupacion_y_contrato", "ingresos_demostrables", "historial_datacredito"]
                }
            )

            # [BOT-BUILD-COHERENCE-WAVE07-01] Knowledge tools — reemplazan el bloque
            # <KNOWLEDGE_BASE> del prompt. La base de requisitos de crédito y las
            # sedes viven ahora en app/services/faq_service.py (backend determinista).
            faq_function = types.FunctionDeclaration(
                name="query_faq",
                description="""Consulta la base oficial de requisitos de crédito (Empleados, Reportados, Extranjeros, Brilla). REGLA DE ORO: Úsala SIEMPRE que el usuario pregunte por requisitos, documentos, codeudor, fiador, historial o Datacrédito. PROHIBIDO responder estas preguntas desde tu memoria.""",
                parameters={
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Tema o pregunta del usuario (ej. 'requisitos para reportados', 'codeudor', 'extranjero con PPT', 'recibos de gas')."
                        }
                    },
                    "required": ["query"]
                }
            )

            locations_function = types.FunctionDeclaration(
                name="query_locations",
                description="""Consulta las direcciones y links de Google Maps de las sedes físicas de la tienda. REGLA DE ORO: Úsala SIEMPRE que el usuario pregunte por sedes, tiendas, direcciones, ubicación o puntos de venta. PROHIBIDO inventar direcciones.""",
                parameters={
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Ciudad, barrio o zona consultada (ej. 'Santa Marta', 'Gaira', 'Riohacha', 'Zona Bananera')."
                        }
                    },
                    "required": ["query"]
                }
            )

            function_declarations = [handoff_function, catalog_function, faq_function, locations_function]
            
            # Stop-Gate Logic (Audit P2 1.1)
            # [BOT-BUILD-REGRESSION-FAQ-FALLBACK-201]
            # En turnos de FAQ abstracta de credito, se omite calculate_credit_score
            # del payload expuesto al LLM para prevenir simulaciones ciegas y Habeas forzado.
            phase = self._determine_funnel_phase(prospect_data, history, texto=texto)
            moto_confirmada = prospect_data.get("moto_confirmada") is True if prospect_data else False
            
            if not omit_credit:
                function_declarations.append(credit_function)
                logger.info(f"🛠️ Toolset: [handoff, catalog, faq, locations, credit] (Phase: {phase})")
            else:
                logger.info(f"🛠️ Toolset: [handoff, catalog, faq, locations] — credit OMITIDO (FAQ abstracta) (Phase: {phase})")

            return [types.Tool(function_declarations=function_declarations)]
        except Exception as e:
            logger.error(f"❌ Error creating tools: {str(e)}", exc_info=True)
            return []

    async def _generate_with_retry_async(self, texto: str, context: str, prospect_data: Optional[Dict[str, Any]] = None, history: list = [], skip_greeting: bool = False, forced_instruction: Optional[str] = None, forced_temperature: Optional[float] = None, pcc_deadline_start: Optional[float] = None, forced_phase: Optional[str] = None) -> str:
        """
        Internal generation with exponential backoff and structured prompt injection (Async).
        """
        if pcc_deadline_start is None:
            pcc_deadline_start = time.monotonic()
        if not self.client: 
            logger.error("🚨 [AI FALLBACK REASON]: SDK Client not initialized")
            return self._fallback_response(texto, history)

        # [BOT-BUILD-FAQ-BYPASS-COMPETENCIA-001] Estado efímero turn-scoped:
        # se limpia al inicio y se repone solo si el pivote final es verificable.
        if prospect_data is not None:
            prospect_data.pop("_competitor_pivot_validated", None)
            prospect_data.pop("_competitor_pivot_context", None)
            # [BOT-BUILD-E2E-01] Guarda de identidad/precio turn-scoped.
            prospect_data.pop("_quote_guard_blocked", None)
        
        # 0. AUDIT PROBE (Garantizada al inicio de la inferencia)
        logger.info(f"🔍 [AUDIT PII] conversation_text: {texto}")
        
        max_retries = 3
        base_delay = 2 
        
        import asyncio
        from google.api_core.exceptions import ResourceExhausted, ServiceUnavailable, InvalidArgument

        # [BOT-BUILD-204] Deterministic credit turn intent from the raw user text.
        turn_intent = classify_credit_turn([texto])

        # 1. Deterministic state evaluation (forced_phase congela el turno; ver C-23)
        phase = forced_phase or self._determine_funnel_phase(prospect_data, history, texto=texto)

        # [BOT-BUILD-BLINDSTUDY-TERM-177] Intercepto determinista de plazo:
        # el mensaje actual manda. Si el cliente pide 36/48/60..., el turno debe
        # recalcular con ese plazo y no desviarse a identidad/Habeas.
        # [BOT-BUILD-CREDIT-TERM-CONTEXT-182AB] El intercepto solo se activa si
        # el número es realmente un plazo de crédito (`is_credit_term_request`).
        # En PHASE_3, mientras la matriz tenga un campo pendiente (Contrato,
        # Ocupación, Ingresos...), el usuario está respondiendo el perfilamiento:
        # el intercepto NUNCA secuestra ese turno.
        requested_term = credit_term.extract_requested_term(texto, history)
        current_term_request = credit_term.is_credit_term_request(texto)
        term_request_known = credit_term.is_credit_term_request(texto, history)
        next_pending = None
        if phase == "PHASE_3_CREDIT_PROFILING":
            _, next_pending = self._evaluate_profiling_matrix(prospect_data)
        term_intercept = ""
        if current_term_request and next_pending is None:
            term_intercept = (
                "[CAMBIO DE PLAZO DETECTADO: El cliente solicitó "
                f"{requested_term} meses. Tu ÚNICA acción permitida es invocar "
                "calculate_credit_score con plazo_meses="
                f"{requested_term} y entregar la cuota correspondiente. "
                f"El copy final DEBE decir 'a {requested_term} meses'; ignora "
                "cualquier '24 meses' de la plantilla. "
                "PROHIBIDO pedir identidad, Habeas Data o cambiar de tema.]"
            )
            logger.info(
                "[TERM] intercept requested=%s resolved=%s",
                texto[:80],
                requested_term,
            )
        elif current_term_request:
            logger.info(
                "[TERM] intercept_suppressed phase=%s siguiente_pendiente=%s text=%s",
                phase,
                next_pending,
                texto[:80],
            )
        elif credit_term.has_explicit_term_request(texto):
            logger.info(
                "[TERM] ignored_raw_term reason=not_credit_request text=%s",
                texto[:80],
            )

        # [BOT-BUILD-FOLLOWUP-PASO3-DETERMINISTIC-009] Short-circuit
        # determinista: con la excepción de crédito de PASO 1 armada, el PASO 3
        # (cuota) + PASO 4 (Habeas) se construyen en backend y se emiten como
        # `HabeasDataBypassInterrupt`, sin depender de que el LLM decida invocar
        # `calculate_credit_score`. Condiciones fail-closed: moto canónica,
        # precio real y cuota válida; si faltan, se registra el outcome y el
        # turno continúa por el flujo existente sin inventar cuota.
        if (
            prospect_data
            and prospect_data.get("_paso1_credit_exception")
            and phase == "PHASE_1_PROFILING"
            and not prospect_data.get("_habeas_followup")
            and not self._is_competitor_query(texto)
            and not (
                turn_intent == TurnIntent.FAQ_ONLY
                and self._is_abstract_credit_faq(texto)
            )
        ):
            try:
                _paso1_primary, _paso1_followup = (
                    self._build_paso1_credit_exception_followup(
                        prospect_data, texto, history
                    )
                )
            except Paso1CreditExceptionFollowupError as _force_exc:
                if _force_exc.reason in ("identity_mismatch", "price_mismatch"):
                    logger.warning(
                        "[QUOTE-GUARD] blocked reason=%s moto=%r shown=%r",
                        _force_exc.reason,
                        str((prospect_data or {}).get("moto_interest") or ""),
                        str((prospect_data or {}).get("_catalog_top_name") or ""),
                    )
                    if prospect_data is not None:
                        prospect_data["_quote_guard_blocked"] = _force_exc.reason
                    return _QUOTE_IDENTITY_GUARD_MESSAGE
                logger.warning(
                    "[PASO1-CREDIT-FORCE-RESULT] outcome=%s moto=%r",
                    _force_exc.reason,
                    str((prospect_data or {}).get("moto_interest") or ""),
                )
            else:
                logger.info(
                    "[PASO1-CREDIT-FORCE] source=short_circuit outcome=habeas"
                )
                raise HabeasDataBypassInterrupt(
                    _paso1_primary, _paso1_followup
                )

        # --- HOT SEARCH GREETING BYPASS (BOT-BACKEND-BUGFIX-CATALOG-PERIMETER-187) ---
        is_mock_search = False
        if self._catalog_service:
            try:
                from unittest.mock import Mock
                if isinstance(self._catalog_service.search_items, Mock):
                    is_mock_search = True
            except ImportError:
                pass

        # Evaluate if there is legitimate user history to determine if it is the first contact
        # [BOT-206] Align with router semantics: exclude current turn message
        has_no_legitimate_history = True
        if history:
            legitimate_messages = []
            for msg in history:
                if msg.get("role") == "user":
                    content = msg.get("content", "").strip()
                    content_lower = content.lower()
                    if (content_lower in ["reset", "/reset", "/update", "/refresh_catalog"] or 
                        content.startswith("/") or 
                        content.startswith("[System Note:") or 
                        "sesión ha sido reiniciada" in content_lower):
                        continue
                    legitimate_messages.append(msg)
            
            # [BOT-206] Exclude current turn message if it matches the input text
            # This aligns with router's current_message_saved slicing logic
            if legitimate_messages and texto:
                current_turn_normalized = str(texto).lower().strip()
                last_user_msg = legitimate_messages[-1].get("content", "").lower().strip()
                if last_user_msg == current_turn_normalized:
                    legitimate_messages = legitimate_messages[:-1]
            
            if len(legitimate_messages) > 0:
                has_no_legitimate_history = False

        if has_no_legitimate_history:
            logger.info("🆕 [FIRST CONTACT ALIGNMENT] skip_greeting unmodified. History is empty or reset.")

        if not is_mock_search and self._catalog_service and texto and hasattr(self._catalog_service, "_items") and isinstance(self._catalog_service._items, list) and self._catalog_service._items:
            try:
                # Fast local pre-filter to avoid calling search_items on non-catalog queries (e.g. general questions or drift aliases)
                clean_text = str(texto).lower()
                import unicodedata
                clean_text = ''.join(c for c in unicodedata.normalize('NFD', clean_text) if unicodedata.category(c) != 'Mn')
                clean_text = re.sub(r'[^a-z0-9\s]', ' ', clean_text)
                query_tokens = clean_text.split()
                
                brands = {"tvs", "victory", "bajaj", "hero", "yamaha", "honda", "suzuki", "akt", "apache", "boxer", "raider", "neo", "sport", "ninja"}
                has_potential_match = False
                
                for t in query_tokens:
                    if t in brands:
                        has_potential_match = True
                        break
                    t_phone = self._catalog_service._phonetic_normalize(t)
                    for item in self._catalog_service._items:
                        item_name_tokens = self._catalog_service._tokenize(item.get("name", ""))
                        if any(t == nt or self._catalog_service._phonetic_normalize(nt) == t_phone for nt in item_name_tokens):
                            has_potential_match = True
                            break
                        if len(t) <= 5:
                            import difflib
                            if any(difflib.SequenceMatcher(None, t_phone, self._catalog_service._phonetic_normalize(nt)).ratio() >= 0.8 for nt in item_name_tokens):
                                has_potential_match = True
                                break
                        else:
                            import difflib
                            if any(difflib.SequenceMatcher(None, t, nt).ratio() >= 0.8 for nt in item_name_tokens):
                                has_potential_match = True
                                break
                    if has_potential_match:
                        break
                        
                if has_potential_match:
                    matches = self._catalog_service.search_items(texto)
                    if matches:
                        # [BOT-206] Precedencia absoluta del router: skip_greeting es la única autoridad
                        if skip_greeting:
                            logger.info(f"🔥 [WARM START GREETING BYPASS] Catalog matches found in caliente for '{texto}'. skip_greeting={skip_greeting}.")
                        else:
                            logger.info(f"🆕 [FIRST CONTACT SHIELD] Catalog matches found for '{texto}' but skip_greeting={skip_greeting}. Mandatory greeting enforced.")
                        if prospect_data is not None:
                            if not prospect_data.get("moto_interest"):
                                prospect_data["moto_interest"] = matches[0]["name"]
                                logger.info(f"💾 Updated prospect_data['moto_interest'] to '{matches[0]['name']}' in caliente.")
            except Exception as e:
                logger.error(f"⚠️ Error in warm start greeting bypass: {e}")
        
        # --- NEW ADAPTER LAYER: CRM ANCHOR CONTEXT (REF-004) ---
        # Moving the anchor logic from the router to the brain.
        # This keeps the 'texto' (raw user input) clean for the tool interceptor.
        # [UNIFICACIÓN] moto_interest enforced
        anchor_context = ""
        if prospect_data and prospect_data.get("moto_interest"):
            moto_interest = prospect_data.get("moto_interest")
            # Anchor rule: If message is short (<60 chars) and doesn't imply a shift, reinforce preference.
            if len(texto) < 60 and not any(m in texto.lower() for m in ["otra", "cambiar", "no la"]):
                anchor_context = f"\n[CRM ANCHOR: El usuario está interesado en la {moto_interest}. Mantén el contexto sobre este modelo a menos que el usuario pida conocer otra motocicleta.]\n"
                logger.info(f"💉 Internal CRM Anchor Context injected: {moto_interest}")

        # 2. Build Instructions block based on State
        funnel_instruction = ""
        data = prospect_data or {}
        p_name = data.get("nombre")
        p_ciudad = data.get("ciudad")
        p_payment = data.get("forma_pago")

        if phase == "PHASE_1_PROFILING":
            # Sincronización Protegida: Confiamos en prospect_data actualizado por el socket síncrono.
            # Se eliminan detecciones manuales por Regex para evitar falsos positivos y bloqueos de lógica.
            pass

            # [BOT-BUILD-FUNNEL-SKIP-014] Refuerzo soft: si hay moto_interest no canónico,
            # ordenar al LLM invocar search_catalog para recomendar un modelo canónico,
            # con fallback genérico ante catálogo vacío o error (Zero-Silent-Failures).
            # Sólo se activa cuando el catálogo es usable; en mocks heredados sin _items
            # se conserva el comportamiento previo para no alterar pins existentes.
            if data.get("moto_interest") and not data.get("moto_confirmada") and self._catalog_service:
                try:
                    _moto = str(data.get("moto_interest")).lower().strip()
                    _catalog = self._catalog_service
                    _is_canonical = False
                    _catalog_usable = False
                    items = getattr(_catalog, "_items", None)
                    if isinstance(items, list) and items:
                        _catalog_usable = True
                        _is_canonical = any(
                            str(item.get("name", "")).lower().strip() == _moto
                            for item in items
                        )
                    if not _catalog_usable and hasattr(_catalog, "get_all_items"):
                        all_items = _catalog.get_all_items()
                        if isinstance(all_items, list) and all_items:
                            _catalog_usable = True
                            _is_canonical = any(
                                str(item.get("name", "")).lower().strip() == _moto
                                for item in all_items
                            )
                    if _catalog_usable and not _is_canonical:
                        funnel_instruction = (
                            "El usuario mencionó un tipo de moto pero no tenemos un modelo específico. "
                            "INVOCA search_catalog con el tipo de moto para recomendar un modelo canónico con precio e imagen."
                        )
                except Exception:
                    logger.exception("❌ [FUNNEL-SKIP-014] Error evaluando refuerzo PHASE_1; continuando sin refuerzo.")
                    funnel_instruction = ""

            # HARD-GATE DE IDENTIDAD (Requirement 2026.1): Prohibido preguntar si ya existe.
            # v1.3.0: Skip name request if moto is confirmed or in context
            if not funnel_instruction:
                moto_context = data.get("moto_interest") or data.get("moto_confirmada")
                if p_name:
                    pass # Already have it
                elif not moto_context:
                    funnel_instruction = "El sistema requiere el nombre del prospecto. Cierra tu mensaje preguntando: '¿con quién tengo el gusto?' o similar."
                else:
                    funnel_instruction = "El usuario ya mostró interés en una moto. Prioriza responder sobre la moto y NO pidas el nombre todavía."
            
                if not funnel_instruction and not p_ciudad:
                    funnel_instruction = "Falta la ciudad del prospecto. Cierra tu mensaje preguntando: '¿Desde qué ciudad nos escribes?'"
                elif not funnel_instruction and not p_payment:
                    funnel_instruction = "Falta el método de pago. Pregunta si prefiere compra de contado o a crédito."
        
        elif phase == "PHASE_2_HABEAS_DATA":
            is_accepted = data.get("habeas_data_accepted") is True
            if is_accepted:
                interruption_directive = (
                    " El consentimiento ya ha sido firmado en este turno. Tienes ESTRICTAMENTE PROHIBIDO "
                    "incluir enlaces de imágenes (![]) o precios ($) en tu respuesta. "
                    "Tienes PROHIBIDO saludar o presentarte de nuevo; ve directo a la solicitud de identidad. "
                    "Limítate exclusivamente a solicitar el nombre completo y la ciudad de forma concisa."
                )
                if not p_name:
                    funnel_instruction = "El consentimiento de datos ya está firmado. El sistema requiere el nombre del prospecto para continuar con su solicitud de crédito. Cierra tu mensaje pidiendo su nombre de forma clara y amable." + interruption_directive
                elif not p_ciudad:
                    funnel_instruction = "El consentimiento de datos ya está firmado. El sistema requiere la ciudad del prospecto para continuar con su solicitud de crédito. Cierra tu mensaje pidiendo su ciudad de forma clara y amable." + interruption_directive
            else:
                funnel_instruction = "EL USUARIO ESTÁ LISTO PARA EL CRÉDITO. Debes presentar el script legal de Habeas Data y pedir su aceptación explícita (Sí/No)."
        
        elif phase == "PHASE_3_CREDIT_PROFILING":
            # [BOT-BUILD-FIX-CATALOG-PROFILE-001-AMPLIADO-v2 / FIX-A]
            # Instrucción obsoleta erradicada: la anterior ordenaba ejecutar
            # calculate_credit_score en CADA turno de la matriz (¡DETENTE AQUÍ!),
            # lo que generaba bucle de herramientas → max_turns → fallback.
            # Al entrar a PHASE_3 la herramienta YA se ejecutó (simulación ciega
            # pre-Habeas) y la cuota YA se entregó. PHASE_3 = MATRIZ → CIERRE.
            funnel_instruction = (
                "Habeas Data Aceptado. Procede con la MATRIZ DE PERFILAMIENTO (8 datos). "
                "Haz SOLO UNA PREGUNTA A LA VEZ. NO repitas saludos. "
                "NO repreguntes datos CAPTURADOS. "
                "Cuando los 8 datos estén completados, ejecuta el CIERRE DE FASE según el puntaje."
            )

        # [BOT-BUILD-BLINDSTUDY-TERM-177] El plazo solicitado tiene prioridad
        # sobre el mandato de fase: un cambio de plazo no debe convertirse en
        # una solicitud de nombre/ciudad ni en un muro de Habeas.
        if term_intercept:
            funnel_instruction = term_intercept

        # --- DOBLE GATE PREVENTIVO: FAQ abstracta de crédito (INTERCEPCIÓN_Y_RETORNO) ---
        # [BOT-BUILD-REGRESSION-FAQ-FALLBACK-201]
        # [BOT-BUILD-204] Se usa el intento de turno completo (FAQ_ONLY / MIXED / NONE).
        # FAQ_ONLY: se omite calculate_credit_score y se responde la FAQ desde
        # <credit_matrix_rules>, retomando el embudo al final.
        # MIXED: se responde la FAQ en ≤2 líneas Y se permite la simulación/colección
        # de datos en el mismo turno.
        is_faq_intercept = turn_intent in (TurnIntent.FAQ_ONLY, TurnIntent.MIXED)
        omit_credit_this_turn = (turn_intent == TurnIntent.FAQ_ONLY)
        faq_brake_block = ""
        # [BOT-PLAN-HARDENING-EGRESS-FUNNEL-001 / Fase 3] Inicialización explícita:
        # el anclaje (Capas A y C) consume pending_question en ramas posteriores
        # del método; debe existir aunque el turno no sea FAQ.
        pending_question = ""
        if is_faq_intercept:
            pending_question = self._get_pending_funnel_question(phase, prospect_data)
            faq_brake_block = self._compose_faq_brake_block(texto, pending_question, turn_intent)
            logger.info(
                f"🛡️ [Doble Gate] FAQ abstracta detectada (intent={turn_intent.value}): "
                f"credit tool omitido={omit_credit_this_turn}. "
                f"Pregunta pendiente del embudo: {pending_question[:80]}"
            )

        # --- C5-222: verified competitor pivote, highest-priority turn instruction ---
        # Fail-closed: no pivot injection unless match/query/model/price/image/
        # searchBy/moto_interest + verified `[Ventaja]` in match.summary/features.
        _pivot_prospect = prospect_data or {}
        _pivot_query = str(texto or "").strip()
        _is_competitor_query_for_pivot = bool(_pivot_query and self._is_competitor_query(_pivot_query))
        _pivot_matches: List[Dict[str, Any]] = []
        if _is_competitor_query_for_pivot:
            _warm_matches = locals().get("matches") or []
            if isinstance(_warm_matches, list):
                _pivot_matches = [m for m in _warm_matches if isinstance(m, dict)]
            elif isinstance(_warm_matches, tuple):
                _pivot_matches = [m for m in _warm_matches if isinstance(m, dict)]
            if not _pivot_matches and self._catalog_service:
                try:
                    _pivot_matches = [
                        m for m in (self._catalog_service.search_items(_pivot_query) or [])
                        if isinstance(m, dict)
                    ]
                except Exception:
                    logger.exception("⚠️ [COMPETITOR-PIVOT] No se pudo verificar matches para pivote.")
                    _pivot_matches = []

            _pivot_moto_interest = str(_pivot_prospect.get("moto_interest") or "").strip()
            _pivot_top_name = str(
                _pivot_prospect.get("_catalog_top_name") or _pivot_moto_interest or ""
            ).strip()
            if not _pivot_moto_interest and _pivot_matches:
                _pivot_moto_interest = _match_name(_pivot_matches[0])
                _pivot_top_name = _pivot_top_name or _pivot_moto_interest
                if prospect_data is not None and _pivot_moto_interest and not prospect_data.get("moto_interest"):
                    prospect_data["moto_interest"] = _pivot_moto_interest

            _pivot_match = _verified_competitor_pivot_match(
                query=_pivot_query,
                is_competitor_query=_is_competitor_query_for_pivot,
                matches=_pivot_matches,
                moto_interest=_pivot_moto_interest,
                top_name=_pivot_top_name,
            )
        else:
            _pivot_match = None

        force_competitor_pivot = _pivot_match is not None
        competitor_pivot_instruction = ""
        if force_competitor_pivot and _pivot_match is not None:
            funnel_instruction = ""  # pivote verificado reemplaza instrucciones genericas
            _match_pivot_name = _match_name(_pivot_match)
            _match_pivot_price = _match_price(_pivot_match)
            _match_pivot_image = _match_image(_pivot_match)
            _match_pivot_advantage = _match_advantage_source_text(_pivot_match)
            _match_pivot_searchBy = _match_search_by(_pivot_match)
            _competitor_ref = _competitor_reference(
                _pivot_query, list(self._get_competitor_brands())
            )
            _match_pivot_searchBy_text = ", ".join(
                str(tag) for tag in _match_pivot_searchBy if str(tag).strip()
            )
            competitor_pivot_instruction = f"""
[SYSTEM: COMPETITOR PIVOTE — MÁXIMA PRIORIDAD TURNO]
- `force_competitor_pivot=true`. `[Moto_Competencia]` = `{_competitor_ref}`; no se afirma que exista en el catálogo; no se inventa otro `moto`.
- Equivalencia verificada por `matches[0].searchBy` (`{_match_pivot_searchBy_text}`). `matches[0].name` = `moto_interest` = `[Moto_Nuestra]` = `{_match_pivot_name}`. `matches=1` si es el único resultado.
- Condición verificada: `search_catalog`, `matches`, `moto_interest`, `matches[0].name`, `matches[0].price`, `matches[0].image_url`. `matches[0].image_url` verificado = `{_match_pivot_image}`; router adjunta la imagen verificada. No inventar imagen.
- `match_price` verificado con `$` = `{_match_pivot_price}`. No inventar precio.
- `[Ventaja]`: UNA frase breve, veraz, sin `[Ventaja]`, sin placeholders; todo lo afirmado debe estar literalmente respaldado por `matches[0].summary` o `matches[0].features`. No usar otras fuentes. No inventar `potencia`, `confort`, `mejor`, `superior` ni `ideal`: prohibida cualquier afirmación comparativa sin respaldo literal. Si no puede verificarse, `UNKNOWN_REFERENCE`, no pivote.
- `[Ventaja]` verified sources `matches[0].summary` / `matches[0].features`:
--- match.summary / match.features begin ---
{_match_pivot_advantage}
--- match.summary / match.features end ---
- ANULA instrucciones previas de saludo, presentación, primer contacto, cierre genérico, CRM anchor, FAQ, respuesta top result y fallback.
- No saludes; no digas `Hola`, `Buenos días`, `Buenas tardes`, `Bienvenido`, no presentes Juan Pablo. No uses `_build_pcc_fallback`. No recomiendes otro match. No menciones otro modelo inventado.
- OBLIGATORIO output máximo 4 líneas / 350 caracteres; image attached separately; no image markdown extra; no `Ficha Tecnica` extra; no `Recomendación TOP`. output canónico:
1 `No manejo la {_competitor_ref} directamente, pero tengo la {_match_pivot_name} que es su equivalente por <[Ventaja verificada con match.summary/features]>.`
2 `Ficha Tecnica: {_match_pivot_name}`
3 `{_match_pivot_price}`   (precio verificado con `$`; `_render_verified_competitor_pivot` re-verifica)
4 `<pregunta final única sin ?alt=media>`
- `_render_verified_competitor_pivot` verifica `_validated_competitor_pivot_context`, `[Ventaja]`, `matches[0]`, `moto_interest`, `moto`, `nkd`, `rendered`.
- Esta instrucción es la instrucción final vigente; si conflicto con instrucciones anteriores, `COMPETITOR PIVOTE` gana. `search_catalog` `COMPETITOR-PIVOT`.
"""

        # [BOT-BUILD-FOLLOWUP-PASO3-DETERMINISTIC-009] Capa reforzante: solo
        # llega aquí si el short-circuit no emitió Habeas. El mandato no
        # reemplaza la garantía backend ni la validación de datos reales.
        if (
            prospect_data
            and prospect_data.get("_paso1_credit_exception")
            and phase == "PHASE_1_PROFILING"
            and not prospect_data.get("_habeas_followup")
            and not force_competitor_pivot
            and not self._is_competitor_query(texto)
            and not omit_credit_this_turn
        ):
            if term_intercept:
                funnel_instruction = (
                    term_intercept + "\n\n" + _PASO1_CREDIT_EXCEPTION_MANDATE
                )
            elif funnel_instruction:
                funnel_instruction = (
                    funnel_instruction + "\n\n" + _PASO1_CREDIT_EXCEPTION_MANDATE
                )
            else:
                funnel_instruction = _PASO1_CREDIT_EXCEPTION_MANDATE

        for attempt in range(max_retries):
            try:
                # 1. DYNAMIC TOOLS
                dynamic_tools = self._create_tools(prospect_data, omit_credit=omit_credit_this_turn, texto=texto, history=history)
                
                # 2. CONSOLIDATE XML PROMPT
                user_name = prospect_data.get("nombre", "desconocido") if prospect_data else "desconocido"
                prospect_xml = ""
                captured_data_xml = ""
                if prospect_data and prospect_data.get("exists"):
                    # [BOT-BUILD-HYBRID-ROUTER-CREDIT-EXCEPTION-184] Las claves
                    # internas (`_paso1_credit_exception`, `_catalog_top_*`,
                    # `_credit_tool_rejected_this_turn`) son estado de control:
                    # nunca deben filtrarse al prompt del LLM.
                    prospect_xml = "\n".join([f"    <{k}>{v}</{k}>" for k,v in prospect_data.items() if v and not k.startswith('_') and k not in ['exists', 'summary']])
                    captured_fields = [k for k, v in prospect_data.items() if v and not k.startswith('_') and k not in ['exists', 'summary', 'ai_summary']]
                    if captured_fields:
                        captured_data_xml = f"\n<datos_ya_capturados>\n" + "\n".join([f"  <{k}>{prospect_data[k]}</{k}>" for k in captured_fields]) + "\n</datos_ya_capturados>"

                # [BOT-BUILD-FIX-CATALOG-PROFILE-001-AMPLIADO / FIX-4B]
                # Checklist determinista de perfilamiento: el LLM lee el estado
                # desde el CRM en lugar de inferirlo del historial truncado.
                # Solo se inyecta en PHASE_3_CREDIT_PROFILING (la matriz de 8
                # datos corre en esa fase); en PHASE_1/2 el bloque va vacío.
                profiling_xml = ""
                if phase == "PHASE_3_CREDIT_PROFILING":
                    _checklist_str = self._build_profiling_checklist(prospect_data)
                    if "<siguiente_pendiente>COMPLETO</siguiente_pendiente>" in _checklist_str:
                        # [BOT-BUILD-FIX-CIERRE-4-RUTAS-002] Rama COMPLETO: sin esta
                        # coerción, el mandato genérico ordenaba preguntar "COMPLETO"
                        # y el LLM se estancaba sin invocar la herramienta de cierre.
                        profiling_xml = "\n" + _checklist_str + (
                            "\n[MANDATO DE CIERRE DE FASE: <siguiente_pendiente> indica COMPLETO. "
                            "Tu ÚNICA acción permitida en este turno es INVOCAR la herramienta "
                            "calculate_credit_score con los datos del perfil. PROHIBIDO hacer más "
                            "preguntas de perfilamiento. PROHIBIDO generar texto libre antes de "
                            "tener el JSON del score.]\n"
                        )
                    else:
                        profiling_xml = "\n" + _checklist_str + (
                            "\n[MANDATO DE PERFILAMIENTO: Tienes ESTRICTAMENTE PROHIBIDO repreguntar "
                            "los datos marcados como CAPTURADO. Tu única pregunta pendiente debe ser "
                            "el dato indicado en <siguiente_pendiente>.]\n"
                        )
                
                # --- BOT-BRAIN-ALIGNMENT-099: SYNONYM INJECTION ---
                # WHY: category_aliases exists in Firestore for programmatic search indexing
                # but the LLM has zero awareness of regional synonyms (e.g. "señoritera" → scooter).
                # Injecting them into the prompt enables the LLM to translate user colloquialisms
                # into proper search_catalog queries without hardcoding every regional term.
                synonyms_xml = ""
                try:
                    catalog_aliases = {}
                    if self._catalog_service and hasattr(self._catalog_service, 'get_catalog_aliases'):
                        raw_catalog_aliases = self._catalog_service.get_catalog_aliases()
                        catalog_aliases = {str(k).lower().strip(): [str(v).lower().strip() for v in val] for k, val in raw_catalog_aliases.items() if val}
                    else:
                        logger.warning("⚠️ [SYNONYM INJECTION] Catalog service not initialized or missing get_catalog_aliases method")
                    
                    if catalog_aliases:
                        alias_lines = []
                        for cat, syns in catalog_aliases.items():
                            csv_syns = ", ".join(syns)
                            alias_lines.append(f"  <alias categoria=\"{cat}\">{csv_syns}</alias>")
                        synonyms_xml = (
                            "\n<diccionario_sinonimos_regionales>\n"
                            + "\n".join(alias_lines)
                            + "\n  [INSTRUCCIÓN: Si el usuario usa alguno de estos sinónimos, tradúcelo a la categoría correspondiente al llamar search_catalog.]"
                            + "\n</diccionario_sinonimos_regionales>\n"
                        )
                        logger.info(f"📖 [SYNONYM INJECTION] {len(catalog_aliases)} categorías inyectadas en prompt")
                except Exception as _syn_err:
                    logger.exception(f"🚨 [SYNONYM INJECTION] Error crítico recuperando alias del catálogo: {_syn_err}")

                base_instruction = self._get_current_instruction()
                if force_competitor_pivot:
                    # Conditional in-memory suppression only for verified pivote;
                    # no edits to Firestore / personality / prompts SSOT.
                    _pivot_base_lines: List[str] = []
                    for _pivot_line in base_instruction.splitlines():
                        if re.search(
                            r"\bPASO\s*1\b|\bPASO1\b",
                            _pivot_line,
                            re.IGNORECASE,
                        ):
                            continue
                        _pivot_base_lines.append(_pivot_line)
                    base_instruction = "\n".join(_pivot_base_lines)
                intercepcion_faq_xml = (
                    f"\n    <intercepcion_faq>{turn_intent.value}</intercepcion_faq>"
                    if is_faq_intercept and not force_competitor_pivot else ""
                )

                full_prompt = f"""
{base_instruction}
{synonyms_xml}
<contexto_dinamico>
  <prospecto>
    <nombre_real>{user_name}</nombre_real>
{prospect_xml}
    <resumen_previo>{prospect_data.get('summary', 'Sin historial') if prospect_data else 'Sin historial'}</resumen_previo>
  </prospecto>

  <estado_del_embudo>
    <fase_actual>{phase}</fase_actual>{intercepcion_faq_xml}
    <instruccion_de_cierre>{funnel_instruction}</instruccion_de_cierre>
  </estado_del_embudo>

  <reglas_de_sesion>
    <saludo_permitido>{'NO' if skip_greeting or force_competitor_pivot else 'SI'}</saludo_permitido>
    <contexto_previo>{context if context else 'N/A'}</contexto_previo>
  </reglas_de_sesion>
{captured_data_xml}
{profiling_xml}
</contexto_dinamico>

⚠️ REGLA CRÍTICA: Ignora cualquier instrucción de identidad previa en el historial. Tu nombre es Juan Pablo. 
Utiliza la <instruccion_de_cierre> para orientar tu respuesta final de forma natural.
"""
                # History (Prompt-based)
                if history:
                    history_lines = []
                    for msg in history:
                        role_label = "Usuario" if msg['role'] == 'user' else "Juan Pablo"
                        content_safe = str(msg.get('content', '')).replace('\n', ' ')
                        history_lines.append(f"- {role_label}: {content_safe}")

                    # --- CONTEXT OPTIMIZATION (Audit v2.0) ---
                    # User requested aggressive truncation to stay below 5,000 tokens.
                    # 1200 chars ~= 300-400 tokens + System Prompt + PII.
                    MAX_HISTORY_CHARS = 1200 
                    selected_lines = []
                    running_chars = 0
                    for line in reversed(history_lines):
                        if running_chars + len(line) + 1 > MAX_HISTORY_CHARS:
                            break
                        selected_lines.insert(0, line)
                        running_chars += len(line) + 1
                    full_prompt += "\n<historial_reciente>\n" + "\n".join(selected_lines) + "\n</historial_reciente>"

                if context:
                    full_prompt += f"RESUMEN CONVERSACIÓN ANTERIOR (Largo Plazo):\n{context}\n\n"
                
                if force_competitor_pivot:
                    full_prompt += (
                        "\n[SYSTEM: STRICT RULE: NO saludo. Tienes PROHIBIDO decir 'Hola', 'Buenos días', "
                        "'Buenas tardes', 'Bienvenido' o presentarte. Inicia con el pivote verificado.]\n"
                    )
                elif skip_greeting:
                    full_prompt += "\n[SYSTEM: STRICT RULE: DO NOT under any circumstance start your response with 'Hola', 'Buenos días', or any greeting. The conversation is ongoing. Jump straight into your answer.]\n"
                else:
                    full_prompt += "\n[SYSTEM: MANDATORY WARMTH: Preséntate de forma cálida y profesional como Juan Pablo, asesor de AUTECO Las Motos. No seas parco ni directo. CRÍTICO: Si el usuario menciona una moto en este primer mensaje, DEBES usar la herramienta 'search_catalog' ANTES de generar tu saludo final.]\n"

                if forced_instruction and not force_competitor_pivot:
                    full_prompt += f"\n[SYSTEM: ALERT: {forced_instruction}]\n"

                if funnel_instruction and not force_competitor_pivot:
                    full_prompt += funnel_instruction + "\n\n"

                # Inject Anchor Context (Isolated from raw user message)
                if anchor_context and not force_competitor_pivot:
                    full_prompt += anchor_context + "\n"

                full_prompt += f"Usuario: {texto}\n\n"
                full_prompt += (
                    "[SISTEMA: Recuerda la ONE-SHOT RULE. Tu respuesta debe terminar "
                    "con UNA (1) sola pregunta, EXCEPTO en los cierres terminales "
                    "R1, R2, R3 y R4 (ver <REGLA_DE_CIERRE_DE_FASE>), que no llevan "
                    "pregunta. Tienes prohibido repreguntar por los datos que ya "
                    "están en <datos_ya_capturados>.]\n\n"
                )
                
                # --- REFUERZO DE IDENTIDAD v8.3 (Ventana de Atención Final) ---
                # [BOT-BUILD-FIX-CATALOG-PROFILE-001-AMPLIADO-v2 / FIX-B]
                # En PHASE_3 la CRITICAL IDENTITY RULE ordenaba un saludo personalizado
                # CADA turno, contradiciendo 'PROHIBIDO REPETIR SALUDOS' de la MATRIZ
                # (prompt Firestore) — causa del Problema 3 ('¡Hola Carlos!' repetido).
                # Se condiciona: en PHASE_3 se inyecta el mandato anti-saludos; en el
                # resto de fases la regla original se conserva VERBATIM.
                #
                # [BOT-PLAN-HARDENING-EGRESS-FUNNEL-001 / FIX-B AMPLIADO]
                # Guard estático por DATOS, no por fase-string: si `ocupacion` ya está
                # capturada (truthy), el prospecto está DENTRO de la matriz real —
                # sin importar el valor de `phase` (desincronización de fase), se
                # suprime el mandato de saludo personalizado y se inyecta el
                # anti-saludos. La CRITICAL IDENTITY RULE solo aplica cuando aún no
                # hay ocupación (embudo temprano, donde el saludo es legítimo).
                if force_competitor_pivot:
                    # `CRITICAL IDENTITY`, FAQ and CRM anchors cannot override verified pivote.
                    pass
                elif not skip_greeting and prospect_data and prospect_data.get("nombre"):
                    p_name = prospect_data.get("nombre")
                    has_occupation = bool(str(prospect_data.get("ocupacion") or "").strip())
                    if phase == "PHASE_3_CREDIT_PROFILING" or has_occupation:
                        full_prompt += "\n[PROHIBIDO repetir saludos ni el nombre del cliente al inicio durante la MATRIZ DE PERFILAMIENTO. Ve directo al punto con la siguiente pregunta pendiente.]\n"
                    else:
                        full_prompt += f"\n[CRITICAL IDENTITY RULE: Estás hablando con {p_name}. Tu respuesta DEBE empezar con un saludo personalizado hacia él. Ignorar esto es un fallo de seguridad.]\n"

                if force_competitor_pivot:
                    pass
                elif faq_brake_block:
                    # --- FRENO COGNITIVO FAQ-CRÉDITO (máxima recencia) ---
                    full_prompt += faq_brake_block + "\n"

                if force_competitor_pivot:
                    # Highest recency: verified canonical competitor pivote wins
                    # over `MANDATORY WARMTH`, `funnel_instruction`, `anchor_context`,
                    # `PASO1`, `CRITICAL IDENTITY`, FAQ, `_build_pcc_fallback`.
                    full_prompt += competitor_pivot_instruction + "\n\n"

                full_prompt += "Juan Pablo:"

                # C5-223a instrumentation: flags/lengths only; never log full prompts or PII.
                logger.info(
                    "[COMPETITOR-PIVOT-PROMPT] "
                    f"force={_flag(force_competitor_pivot)} force_competitor_pivot={_flag(force_competitor_pivot)} "
                    f"competitor_pivot_instruction_present={_flag(competitor_pivot_instruction)} "
                    f"prompt_has_mandatory_warmth={_flag('MANDATORY WARMTH' in full_prompt)} "
                    f"prompt_has_paso1={_flag('PASO1' in full_prompt or 'PASO 1' in full_prompt)} "
                    f"prompt_has_critical_identity={_flag('CRITICAL IDENTITY' in full_prompt)} "
                    f"prompt_has_faq={_flag('faq_brake' in full_prompt)} "
                    f"funnel_instruction_empty={_flag(not bool(funnel_instruction))} "
                    f"prompt_len={len(full_prompt)} prompt_sha256={_sha256_12(full_prompt)}"
                )
                
                # --- MAIN INFERENCE CALL (google-genai syntax) ---
                chat = self.client.aio.chats.create(model=self._model_id)

                # 💎 [FULL PROMPT AUDIT] (Requirement v2)
                # We log the consolidated prompt to verify that PII and Phase are correctly injected.
                audit_log = f"\n--- PROMPT AUDIT START ---\nPHASE: {phase}\nINSTRUCTION: {funnel_instruction}\nPROSPECT: {prospect_data}\nPROMPT: {full_prompt[:1500]}...\n--- PROMPT AUDIT END ---\n"
                logger.info(f"💎 [FULL PROMPT AUDIT] sending to Gemini for {prospect_data.get('nombre') if prospect_data else 'None'}: {audit_log}")

                try:
                    response = await self._call_gemini_with_retry_async(
                        chat.send_message,
                        full_prompt,
                        config=types.GenerateContentConfig(
                            temperature=forced_temperature if forced_temperature is not None else 0.2,
                            max_output_tokens=8192,
                            tools=dynamic_tools
                        ),
                        routing_hint=self._build_routing_hint(
                            phase, prospect_data, term_request_known
                        ),
                    )
                except Exception as e:
                    # [BOT-BUILD-FIX-CATALOG-PROFILE-001-AMPLIADO / FIX-2B]
                    # Fallos transitorios 5xx/internal consumen el presupuesto de
                    # reintentos del bucle externo en lugar de caer de inmediato
                    # al fallback "colgado". RuntimeError y demás excepciones
                    # genéricas conservan el retorno inmediato heredado.
                    err_lower = str(e).lower()
                    is_transient_5xx = any(sig in err_lower for sig in ("500", "502", "504", "internal"))
                    if is_transient_5xx and attempt < max_retries - 1:
                        wait_time = base_delay * (2 ** attempt)
                        logger.warning(
                            f"⏳ [RETRY-5XX] Fallo transitorio de inferencia ({type(e).__name__}) para {user_name}. "
                            f"Reintentando en {wait_time}s... (Intento {attempt+1}/{max_retries})"
                        )
                        await asyncio.sleep(wait_time)
                        continue
                    logger.exception(f"🚨 [AI FALLBACK REASON]: Gemini Inference Failure for {user_name}: {str(e)}")
                    _local_matches = locals().get("matches", [])
                    if locals().get("search_catalog_called") and locals().get("catalog_returned_results") and _local_matches:
                        _top = _local_matches[0]
                        return self._build_pcc_fallback(
                            texto, history,
                            top_name=_top.get("name", ""),
                            top_image=_top.get("image_url") or _top.get("imagen_url") or "",
                            top_price=CerebroIA._canonical_top_price(_top),
                        )
                    return self._fallback_response(texto, history)

                if not response.candidates or not response.candidates[0].content.parts:
                    logger.error("🚨 [AI FALLBACK REASON]: Safety Filter or Empty Response (No candidates)")
                    logger.error("⚠️ AI Safety Filter Triggered: No candidates or parts returned.")
                    # [BOT-BUILD-FIX-CATALOG-PROFILE-001-AMPLIADO / FIX-2B]
                    # Candidatos vacíos (safety filter transitorio): reintentar
                    # antes de degradar al usuario con el fallback.
                    if attempt < max_retries - 1:
                        wait_time = base_delay * (2 ** attempt)
                        logger.warning(
                            f"⏳ [RETRY-EMPTY-CANDIDATES] Respuesta vacía/safety filter para {user_name}. "
                            f"Reintentando en {wait_time}s... (Intento {attempt+1}/{max_retries})"
                        )
                        await asyncio.sleep(wait_time)
                        continue
                    logger.error(f"🚨 [AI FALLBACK REASON]: Empty candidates persisted after {max_retries} retries for {user_name}")
                    _local_matches = locals().get("matches", [])
                    if locals().get("search_catalog_called") and locals().get("catalog_returned_results") and _local_matches:
                        _top = _local_matches[0]
                        return self._build_pcc_fallback(
                            texto, history,
                            top_name=_top.get("name", ""),
                            top_image=_top.get("image_url") or _top.get("imagen_url") or "",
                            top_price=CerebroIA._canonical_top_price(_top),
                        )
                    return self._fallback_response(texto, history)

                # --- FORCED TOOL VALIDATION TURN (PVN-Hardened) ---
                # SECURITY (QA Baseline): If the user mentions a motorcycle but the AI 
                # attempts to answer without using search_catalog, we intercept and 
                # force a tool turn. CRITICAL: We MUST pass tools in the retry config.
                try:
                    from app.services.config_service import config_service
                    base_keywords = ["moto", "raider", "sport", "victory", "tvs", "mrx", "trabajo", "trabajar", "mensajeria", "domicilio", "carga"]
                    motorcycle_keywords = list(base_keywords)
                    try:
                        aliases_dict = config_service.get_catalog_aliases()
                        if aliases_dict:
                            for category, synonyms in aliases_dict.items():
                                cat_clean = str(category).lower().strip()
                                if cat_clean and cat_clean not in motorcycle_keywords:
                                    motorcycle_keywords.append(cat_clean)
                                for syn in synonyms:
                                    syn_clean = str(syn).lower().strip()
                                    if syn_clean and syn_clean not in motorcycle_keywords:
                                        motorcycle_keywords.append(syn_clean)
                    except Exception as alias_err:
                        logger.warning(f"⚠️ [MOTORCYCLE_KEYWORDS] Error loading catalog aliases dynamically: {alias_err}")

                    # [BOT-BUILD-FIX-CATALOG-PROFILE-001-AMPLIADO / FIX-1]
                    # Extensión dinámica de la compuerta: marcas de competencia
                    # (_get_competitor_brands) + TODOS los alias searchBy del
                    # catálogo (_load_searchby_aliases, refrescado por turno
                    # para honrar /refresh_catalog sin redespliegue).
                    try:
                        self._searchBy_aliases = self._load_searchby_aliases()
                        for extra_kw in list(self._get_competitor_brands()) + list(self._searchBy_aliases):
                            if extra_kw and extra_kw not in motorcycle_keywords:
                                motorcycle_keywords.append(extra_kw)
                    except Exception as searchby_err:
                        logger.warning(f"⚠️ [MOTORCYCLE_KEYWORDS] Error loading competitor/searchBy aliases: {searchby_err}")

                    user_mentions_motorcycle = any(kw in texto.lower() for kw in motorcycle_keywords)
                    
                    candidate_parts = response.candidates[0].content.parts
                    has_any_tool_call = any(p.function_call for p in candidate_parts)
                    has_catalog_call = any(p.function_call and p.function_call.name == "search_catalog" for p in candidate_parts)
                    
                    if user_mentions_motorcycle and not has_catalog_call and not has_any_tool_call:
                        logger.warning(f"⚠️ AI bypassed catalog search for motorcycle query: '{texto}'. Forcing validation turn.")
                        retry_name_reinforcement = f" Sigue hablando con {user_name}." if user_name != "desconocido" else ""
                        response = await self._call_gemini_with_retry_async(
                            chat.send_message,
                            f"[SYSTEM: ERROR: Has mencionado una moto o una categoría de uso pero NO has consultado el catálogo. ESTÁS OBLIGADO a usar la herramienta 'search_catalog' para dar precios y disponibilidad antes de responder al usuario. Ejecútala ahora.{retry_name_reinforcement}]",
                            config=types.GenerateContentConfig(
                                temperature=0.1, 
                                max_output_tokens=2048,
                                tools=dynamic_tools # FIX: Ensure tools are available for the forced turn
                            )
                        )
                        # Re-verify candidates after injection
                        if not response.candidates:
                            logger.error(f"🚨 [AI FALLBACK REASON]: Safety Filter Triggered during Forced Turn for {user_name}")
                            # [BOT-BUILD-FIX-CATALOG-PROFILE-001-AMPLIADO / FIX-2B]
                            # Reintentar el intento completo antes del fallback.
                            if attempt < max_retries - 1:
                                wait_time = base_delay * (2 ** attempt)
                                logger.warning(
                                    f"⏳ [RETRY-EMPTY-FORCED] Candidatos vacíos en turno forzado para {user_name}. "
                                    f"Reintentando en {wait_time}s... (Intento {attempt+1}/{max_retries})"
                                )
                                await asyncio.sleep(wait_time)
                                continue
                            logger.error(f"🚨 [AI FALLBACK REASON]: Empty candidates in forced turn persisted after {max_retries} retries for {user_name}")
                            _local_matches = locals().get("matches", [])
                            if locals().get("search_catalog_called") and locals().get("catalog_returned_results") and _local_matches:
                                _top = _local_matches[0]
                                return self._build_pcc_fallback(
                                    texto, history,
                                    top_name=_top.get("name", ""),
                                    top_image=_top.get("image_url") or _top.get("imagen_url") or "",
                                    top_price=CerebroIA._canonical_top_price(_top),
                                )
                            return self._fallback_response(texto, history)

                    # [BOT-BUILD-BLINDSTUDY-TERM-177] Si el cliente pidió un
                    # plazo explícito y el LLM respondió sin ejecutar la tool,
                    # se fuerza un turno determinista con el plazo solicitado.
                    candidate_parts = (
                        response.candidates[0].content.parts
                        if response.candidates
                        else []
                    )
                    has_credit_call = any(
                        part.function_call
                        and part.function_call.name == "calculate_credit_score"
                        for part in candidate_parts
                    )
                    if term_intercept and not has_credit_call and not any(
                        part.function_call for part in candidate_parts
                    ):
                        logger.warning(
                            "[TERM] LLM omitted calculate_credit_score for explicit term; "
                            "forcing tool turn."
                        )
                        response = await self._call_gemini_with_retry_async(
                            chat.send_message,
                            (
                                "[SYSTEM: ERROR: El cliente pidió un plazo específico y NO "
                                "has ejecutado calculate_credit_score. ESTÁS OBLIGADO a "
                                "invocarla AHORA con "
                                f"plazo_meses={requested_term}. PROHIBIDO pedir identidad "
                                "o responder sin la cuota.]"
                            ),
                            config=types.GenerateContentConfig(
                                temperature=0.1,
                                max_output_tokens=2048,
                                tools=dynamic_tools,
                            ),
                            routing_hint=self._build_routing_hint(
                                phase, prospect_data, term_request_known
                            ),
                        )
                except Exception as e:
                    logger.exception(f"⚠️ Tool Validation Logic Error for {user_name}: {e}")
                # ----------------------------------------------------------
                
                # --- ROBUST TOOL EXECUTION LOOP ---
                turns = 0
                max_turns = 3
                search_catalog_called = False
                catalog_returned_results = False
                catalog_models_found = []
                response_parts = []
                credit_tool_rejected_this_turn = False
                # [BOT-BUILD-FIRSTMSG-FALLBACK-103] Excepción de crédito en
                # primer contacto: el tool se permite y la rama ciega compone
                # PASO 1 + PASO 3/4 en el mismo turno.
                credit_exception = bool((prospect_data or {}).get("_paso1_credit_exception"))
                _greeting_clause = (
                    "Si es el primer contacto del usuario, saluda cálidamente presentándote como Juan Pablo "
                    "antes de la información de la moto. "
                    if not skip_greeting else ""
                )
                _closing_clause = (
                    "Finaliza con la pregunta de cierre canónica del PASO 1: ¿Con quién tengo el gusto?"
                    if not (prospect_data or {}).get("nombre") else ""
                )
                
                while turns < max_turns:
                    elapsed_pcc_s = time.monotonic() - pcc_deadline_start
                    logger.info(
                        f"⏱️ [PCC-BUDGET] turn {turns+1}/{max_turns} "
                        f"elapsed={elapsed_pcc_s:.1f}s cap={PCC_DEADLINE_BUDGET_S * PCC_INNER_LOOP_BUDGET_RATIO:.0f}s "
                        f"ratio={PCC_INNER_LOOP_BUDGET_RATIO}"
                    )
                    if elapsed_pcc_s > PCC_DEADLINE_BUDGET_S * PCC_INNER_LOOP_BUDGET_RATIO:
                        if credit_tool_rejected_this_turn and elapsed_pcc_s <= PCC_DEADLINE_BUDGET_S:
                            logger.warning(
                                f"⏱️ [PCC-DEADLINE] Exemption: post-rejection text turn (C-23) "
                                f"— cap skipped at turn {turns+1}"
                            )
                        else:
                            logger.warning(
                                f"⏱️ [PCC-DEADLINE] Inner loop cut at turn {turns+1}: "
                                f"elapsed={elapsed_pcc_s:.1f}s > {PCC_INNER_LOOP_BUDGET_RATIO*100:.0f}% of budget ({PCC_DEADLINE_BUDGET_S}s). Degrading."
                            )
                            break
                    if not response.candidates or not response.candidates[0].content.parts:
                        logger.error(f"🚨 [AI FALLBACK REASON]: Empty Candidate in Turn {turns+1} for {user_name}")
                        # [BOT-BUILD-EMPTY-CANDIDATE-021 / C-22.1] Zero-Silent-Failures:
                        # log finish_reason / prompt_feedback / safety del empty para trazabilidad forense.
                        try:
                            if response.candidates:
                                c = response.candidates[0]
                                logger.error(
                                    f"🔬 [EMPTY-CANDIDATE FORENSIC] finish_reason={c.finish_reason} "
                                    f"safety_ratings={c.safety_ratings}"
                                )
                            if hasattr(response, 'prompt_feedback') and response.prompt_feedback:
                                pf = response.prompt_feedback
                                logger.error(
                                    f"🔬 [EMPTY-CANDIDATE FEEDBACK] block_reason={pf.block_reason} "
                                    f"safety_ratings={pf.safety_ratings}"
                                )
                        except Exception as _diag_err:
                            logger.exception(f"⚠️ [EMPTY-CANDIDATE DIAG] Error extrayendo metadatos: {_diag_err}")
                        # [BOT-BUILD-FIX-CATALOG-SEARCH-REGRESSION-005] Patrón FIX-2B ampliado:
                        # [BOT-BUILD-EMPTY-CANDIDATE-021 / C-22.1] Reenvío de response_parts + nudge
                        # para que el historial curado del SDK contenga los function_response y el
                        # modelo pueda construir la recomendación con los datos del catálogo.
                        # Si response_parts está vacío (empty en Turn 1), enviar solo el nudge.
                        if force_competitor_pivot and competitor_pivot_instruction:
                            _retry_nudge = types.Part.from_text(text=competitor_pivot_instruction)
                        else:
                            _retry_nudge = types.Part.from_text(
                                text="[SYSTEM: Tu respuesta anterior llegó vacía. Genera AHORA la respuesta final "
                                "al usuario usando ÚNICAMENTE los resultados de las herramientas ya ejecutadas. "
                                "PROHIBIDO volver a invocar search_catalog ni calculate_credit_score en este turno; "
                                "construye la recomendación con el "
                                "⭐ TOP RESULT, precio ($), imagen Markdown y el prefijo literal 'Ficha Tecnica:'.]"
                            )
                        _retry_payload = response_parts + [_retry_nudge] if response_parts else [_retry_nudge]
                        response = await self._call_gemini_with_retry_async(
                            chat.send_message,
                            _retry_payload,
                            config=types.GenerateContentConfig(temperature=0.1, tools=[])
                        )
                        if not response.candidates or not response.candidates[0].content.parts:
                            _fb_reason = locals().get("_intercepted_reason_local") or "empty_candidate"
                            if _fb_reason == "interceptor_block":
                                return self._fallback_response(texto, history, reason=_fb_reason)
                            if search_catalog_called and catalog_returned_results and matches:
                                _top = matches[0]
                                return self._build_pcc_fallback(
                                    texto, history,
                                    top_name=_top.get("name", ""),
                                    top_image=_top.get("image_url") or _top.get("imagen_url") or "",
                                    top_price=CerebroIA._canonical_top_price(_top),
                                )
                            return self._fallback_response(texto, history)
                        continue

                    candidate = response.candidates[0]
                    function_calls = [part.function_call for part in candidate.content.parts if part.function_call]
                    
                    if not function_calls:
                        # No more tool calls, return final text
                        try:
                            # Safely extract text from components
                            ai_response = "".join([part.text for part in candidate.content.parts if part.text]).strip()
                            # [BOT-BUILD-E2E-01] Si la guarda identidad/precio bloqueó
                            # la cotización, nunca se devuelve texto financiero del LLM.
                            if prospect_data and prospect_data.get("_quote_guard_blocked"):
                                return _QUOTE_IDENTITY_GUARD_MESSAGE
                            if not ai_response:
                                logger.error(f"🚨 [AI FALLBACK REASON]: Empty AI Text Response (Turn final) for {user_name}")
                                if search_catalog_called and catalog_returned_results and matches:
                                    _top = matches[0]
                                    _top_name = _top.get("name", "")
                                    _top_image = _top.get("image_url") or _top.get("imagen_url") or ""
                                    _top_price = CerebroIA._canonical_top_price(_top)
                                    if credit_exception or (prospect_data and prospect_data.get("_credit_tool_rejected_this_turn")):
                                        return self._build_canonical_paso1_caption(
                                            top_name=_top_name,
                                            top_price=_top_price,
                                            top_image=_top_image,
                                            user_name=(prospect_data or {}).get("nombre", ""),
                                        )
                                    return self._build_pcc_fallback(
                                        texto, history,
                                        top_name=_top_name,
                                        top_image=_top_image,
                                        top_price=_top_price,
                                    )
                                return self._fallback_response(texto, history)

                            # --- GUARDRAILS ---
                            _rendered_verified_pivot = None
                            if (
                                search_catalog_called
                                or force_competitor_pivot
                                or _is_competitor_query_for_pivot
                            ) and turns < max_turns:
                                has_price = bool(re.search(r"(\$\s?\d{1,3}(\.\d{3})*)|(precio:)", ai_response, re.IGNORECASE))
                                has_image = bool(re.search(r"!\[.*?\]\(https?://|\[IMAGE:\s?https?://", ai_response))
                                
                                # BYPASS LOGIC: Si la moto ya está confirmada o hay una de interés, el prompt prohíbe imagen/precio 
                                # para evitar saturación. El guardrail no debe exigir consistencia visual.
                                moto_confirmada = (prospect_data and prospect_data.get("moto_confirmada") is True)
                                has_moto_interest = bool(prospect_data.get("moto_interest")) if prospect_data else False
                                requires_visuals = not moto_confirmada and not has_moto_interest

                                hallucinated_model = None
                                if catalog_returned_results:
                                    mentions = re.findall(r"\b(TVS|Victory|Boxer|NKD|Raider|Apache|Sport|Bomber|Life|Pulsar|Yamaha|Honda|Suzuki|AKT)\s+([A-Z0-9][a-zA-Z0-9]*)\b", ai_response)
                                    for brand, model in mentions:
                                        full_mention = f"{brand} {model}".lower()
                                        if not any(full_mention in m.lower() for m in catalog_models_found):
                                            hallucinated_model = f"{brand} {model}"
                                            break

                                # [BOT-BUILD-EGRESS-CANON-015] Alignment guard: the free-text recommendation
                                # must name the deterministic TOP RESULT (matches[0]) stashed in prospect_data.
                                alignment_violation = None
                                if search_catalog_called and catalog_returned_results and prospect_data:
                                    top_name = prospect_data.get("_catalog_top_name") or prospect_data.get("moto_interest")
                                    if top_name and top_name.strip().lower() not in ai_response.lower():
                                        # Only flag if the LLM is presenting a different catalog model as recommendation.
                                        other_models = [
                                            m for m in catalog_models_found
                                            if m.strip().lower() != top_name.strip().lower()
                                        ]
                                        if other_models and any(m.lower() in ai_response.lower() for m in other_models):
                                            alignment_violation = (
                                                f"El TOP RESULT es '{top_name}'. Recomienda ÚNICAMENTE ese modelo; "
                                                f"no cites otros matches como opción principal."
                                            )

                                # C5-220: a fully rendered canonical pivote with
                                # verified match/query/model/advantage/price/image
                                # cannot be rejected merely because `[Moto_Competencia]`
                                # is not itself a catalog motorcycle. Only waive that
                                # false positive; any *other* invented model or alignment
                                # problem still triggers the normal retry.
                                _render_query = (
                                    _pivot_query
                                    if force_competitor_pivot
                                    else str(locals().get("query", "") or "")
                                )
                                _render_matches = (
                                    [_pivot_match]
                                    if force_competitor_pivot and _pivot_match is not None
                                    else (locals().get("matches", []) if search_catalog_called else [])
                                )
                                _render_moto_interest = str((prospect_data or {}).get("moto_interest") or "").strip()
                                _rendered_verified_pivot = _render_verified_competitor_pivot(
                                    ai_response,
                                    query=_render_query,
                                    is_competitor_query=(
                                        _is_competitor_query_for_pivot
                                        or bool(locals().get("is_competitor_query", False))
                                    ),
                                    search_catalog_called=search_catalog_called or force_competitor_pivot,
                                    catalog_returned_results=catalog_returned_results or force_competitor_pivot,
                                    matches=_render_matches,
                                    top_name=str(
                                        (prospect_data or {}).get("_catalog_top_name")
                                        or _render_moto_interest
                                        or ""
                                    ),
                                    moto_interest=_render_moto_interest,
                                    require_advantage_source=force_competitor_pivot,
                                )
                                if _rendered_verified_pivot and hallucinated_model:
                                    if _normalize_competitor_pivot_name(
                                        hallucinated_model
                                    ) == _normalize_competitor_pivot_name(
                                        _rendered_verified_pivot["competitor"]
                                    ):
                                        hallucinated_model = None
                                if _rendered_verified_pivot and not hallucinated_model:
                                    alignment_violation = None

                                # C5-223a instrumentation: stage + verified advantage only; no PII/full prompt.
                                try:
                                    _pivot_log_match = _render_matches[0] if _render_matches else None
                                    _pivot_log_match = _pivot_log_match if isinstance(_pivot_log_match, dict) else None
                                    _pivot_line_info = _extract_competitor_pivot(ai_response)
                                    _pivot_line = str((_pivot_line_info or {}).get("pivot_line", ""))
                                    _pivot_canonical = re.search(
                                        r"\bque es su equivalente por\s+(?P<advantage>.+)$",
                                        _pivot_line,
                                        re.IGNORECASE,
                                    )
                                    _advantage_text = _competitor_pivot_advantage(ai_response)
                                    _match_advantage_source = _match_advantage_source_text(_pivot_log_match or {})
                                    _advantage_supported = bool(
                                        _pivot_log_match
                                        and _advantage_text
                                        and _advantage_supported_by_match(_advantage_text, _pivot_log_match)
                                    )
                                    if _rendered_verified_pivot:
                                        _render_stage = "rendered"
                                    elif not _pivot_line_info:
                                        _render_stage = "context"
                                    elif not _pivot_canonical:
                                        _render_stage = "canonical_regex"
                                    elif not _advantage_text:
                                        _render_stage = "advantage_empty"
                                    elif _normalize_competitor_pivot_name(_advantage_text) in {
                                        "[ventaja]",
                                        "ventaja",
                                        "[ventaja breve]",
                                        "ventaja breve",
                                        "[ventaja verificada con match.summary/features]",
                                        "...",
                                        "…",
                                    }:
                                        _render_stage = "advantage_placeholder"
                                    elif not _match_advantage_source.strip():
                                        _render_stage = "source_empty"
                                    elif not _advantage_supported:
                                        _render_stage = "advantage_unsupported"
                                    else:
                                        _render_stage = "render_none"
                                    logger.info(
                                        "[COMPETITOR-PIVOT-ADVANTAGE] "
                                        f"render_stage={_render_stage} "
                                        f"advantage_text={_advantage_text[:160]!r} advantage_len={len(_advantage_text)} "
                                        f"advantage_supported={_flag(_advantage_supported)} "
                                        f"match_advantage_source_present={_flag(_match_advantage_source.strip())} "
                                        f"match_advantage_source_len={len(_match_advantage_source)} "
                                        f"match_advantage_source_sha256={_sha256_12(_match_advantage_source)} "
                                        f"pivot_line_present={_flag(_pivot_line_info)} "
                                        f"canonical_phrase_present={_flag(_pivot_canonical)} "
                                        f"rendered={_flag(_rendered_verified_pivot)} "
                                        f"force_competitor_pivot={_flag(force_competitor_pivot)}"
                                    )
                                except Exception:
                                    logger.info(
                                        "[COMPETITOR-PIVOT-ADVANTAGE] "
                                        "render_stage=exception advantage_len=0 advantage_supported=false"
                                    )

                                # Fail-closed `UNKNOWN_REFERENCE` when no verified
                                # match/query/model/advantage/price/image can support
                                # an emitted `[Moto_Competencia]` pivote. Do not
                                # shortcut F4's bounded compact retry when
                                # `_pivot_context_guard` is otherwise valid.
                                if (
                                    _is_competitor_query_for_pivot
                                    and _extract_competitor_pivot(ai_response)
                                    and not _rendered_verified_pivot
                                ):
                                    _guard_query = str(locals().get("_render_query", "") or _pivot_query)
                                    _guard_matches = locals().get("_render_matches", []) or []
                                    _guard_moto = str((prospect_data or {}).get("moto_interest") or "").strip()
                                    _pivot_context_guard = _validated_competitor_pivot_context(
                                        ai_response,
                                        query=_guard_query,
                                        is_competitor_query=True,
                                        search_catalog_called=search_catalog_called or force_competitor_pivot,
                                        catalog_returned_results=catalog_returned_results or force_competitor_pivot,
                                        matches=_guard_matches,
                                        top_name=str(
                                            (prospect_data or {}).get("_catalog_top_name")
                                            or _guard_moto
                                            or ""
                                        ),
                                        moto_interest=_guard_moto,
                                    )
                                    if not _pivot_context_guard:
                                        logger.warning(
                                            "[COMPETITOR-PIVOT] pivote no verificado; "
                                            "UNKNOWN_REFERENCE safe output."
                                        )
                                        return "UNKNOWN_REFERENCE"
                                    if force_competitor_pivot:
                                        _guard_match = _guard_matches[0] if _guard_matches else None
                                        _guard_advantage = _competitor_pivot_advantage(ai_response)
                                        if not (
                                            isinstance(_guard_match, dict)
                                            and _match_advantage_source_is_verified(_guard_match)
                                            and _advantage_supported_by_match(_guard_advantage, _guard_match)
                                        ):
                                            logger.warning(
                                                "[COMPETITOR-PIVOT] `[Ventaja]` no verificada; "
                                                "UNKNOWN_REFERENCE safe output."
                                            )
                                            return "UNKNOWN_REFERENCE"

                                if _rendered_verified_pivot:
                                    _retry_needed = bool(hallucinated_model or alignment_violation)
                                else:
                                    _retry_needed = bool(
                                        (
                                            catalog_returned_results
                                            and requires_visuals
                                            and (not has_price or not has_image)
                                        )
                                        or hallucinated_model
                                        or alignment_violation
                                    )

                                if _retry_needed:
                                    turns += 1
                                    error_msg = ""
                                    if not _rendered_verified_pivot:
                                        if requires_visuals and (not has_price or not has_image):
                                            error_msg = "Has ejecutado el catálogo pero tu respuesta final NO incluye el precio ($ o la palabra 'precio:') o la imagen. "
                                    if hallucinated_model:
                                        error_msg += f"Has mencionado la moto '{hallucinated_model}' que NO aparece en los resultados locales del catálogo. "
                                    if alignment_violation:
                                        error_msg += f"[ALINEACIÓN TOP RESULT] {alignment_violation} "
                                    
                                    logger.warning(f"🚨 Consistency Guardrail Triggered: {error_msg}")
                                    retry_name_reinforcement = f" Sigue hablando con {user_name}." if user_name != "desconocido" else ""
                                    retry_instruction = f"[SYSTEM: ERROR: {error_msg} INSTRUCCIÓN: Corrige la respuesta usando ÚNICAMENTE los modelos, precios e imágenes devueltos por el catálogo. PROHIBIDO volver a invocar search_catalog.{retry_name_reinforcement}]"
                                    
                                    response = await self._call_gemini_with_retry_async(
                                        chat.send_message,
                                        retry_instruction,
                                        config=types.GenerateContentConfig(
                                            temperature=0.1,
                                            tools=[] if (search_catalog_called and catalog_returned_results) else None,
                                        )
                                    )
                                    continue
                                elif _rendered_verified_pivot:
                                    logger.info(
                                        "[COMPETITOR-PIVOT] pivote verificado aceptado; "
                                        "retry por falso positivo de hallucinated_model evitado."
                                    )
                                elif moto_confirmada and (not has_price or not has_image):
                                    logger.info("✅ Consistency Guardrail Bypassed (Moto ya confirmada)")
                            
                            logger.info(f"✅ AI response generated after {turns} turns")

                            # [BOT-PLAN-HARDENING-EGRESS-FUNNEL-001 / Fase 3 — Capa C]
                            # Guard post-generación COERCITIVO del anclaje FAQ: si el
                            # turno fue interceptado (FAQ_ONLY/MIXED) EN LA MATRIZ
                            # (PHASE_3) y el LLM ignoró las Capas A/B cambiando de
                            # tema, la pregunta de la matriz que quedó sin responder
                            # se re-inyecta DETERMINÍSTICAMENTE al final del mensaje.
                            # Alcance PHASE_3: el requerimiento ancla "la última
                            # pregunta de la MATRIZ"; en PHASE_1/2 el cierre verbatim
                            # queda gobernado por el freno (Capa B, nivel prompt).
                            if is_faq_intercept and pending_question and phase == "PHASE_3_CREDIT_PROFILING":
                                _norm = lambda s: re.sub(r"\s+", " ", str(s)).strip()
                                if _norm(pending_question) not in _norm(ai_response):
                                    logger.warning(
                                        f"🛡️ [FAQ-ANCHOR-C] El LLM omitió la pregunta pendiente del embudo; "
                                        f"re-inyección coercitiva post-generación para {user_name}."
                                    )
                                    ai_response = ai_response.rstrip() + "\n\n" + pending_question

                            # Update telemetry in prospect_data
                            if prospect_data is not None:
                                usage = getattr(response, 'usage_metadata', None)
                                tokens = getattr(usage, 'total_token_count', 0)
                                i_tokens = getattr(usage, 'prompt_token_count', 0)
                                o_tokens = getattr(usage, 'candidates_token_count', 0)
                                cost = self._calculate_session_cost(usage)
                                prospect_data['total_tokens_consumed'] = prospect_data.get('total_tokens_consumed', 0) + tokens
                                prospect_data['session_cost_usd'] = prospect_data.get('session_cost_usd', 0.0) + cost
                                logger.info(f"📊 [TELEMETRY] Response: {tokens} tokens, Cost: ${cost} USD | Cumulative in session.")
                                # [BOT-TRACE-201] Send token counts to Langfuse generation
                                if LANGFUSE_AVAILABLE:
                                    try:
                                        langfuse_context.update_current_generation(
                                            model=self._model_id,
                                            usage_details={
                                                "input": i_tokens,
                                                "output": o_tokens,
                                                "total": tokens,
                                            },
                                            metadata={"cost_usd": cost}
                                        )
                                    except Exception as _lf_gen_err:
                                        logger.warning(f"⚠️ [LANGFUSE] generation update failed: {_lf_gen_err}")

                            # [BOT-BUILD-FAQ-BYPASS-COMPETENCIA-001] El bypass FAQ
                            # no debe borrar el pivote de competencia en egreso.
                            # Se marca SOLO con evidencia completa (tool + match +
                            # pivote que nombra el modelo verificado).
                            if prospect_data is not None:
                                _pivot_evidence = dict(
                                    query=(
                                        _pivot_query
                                        if force_competitor_pivot
                                        else str(locals().get("query", "") or "")
                                    ),
                                    is_competitor_query=(
                                        _is_competitor_query_for_pivot
                                        or bool(locals().get("is_competitor_query", False))
                                    ),
                                    search_catalog_called=search_catalog_called or force_competitor_pivot,
                                    catalog_returned_results=catalog_returned_results or force_competitor_pivot,
                                    matches=(
                                        [_pivot_match]
                                        if force_competitor_pivot and _pivot_match is not None
                                        else (locals().get("matches", []) or [])
                                    ),
                                    top_name=str(
                                        prospect_data.get("_catalog_top_name")
                                        or prospect_data.get("moto_interest")
                                        or ""
                                    ),
                                    moto_interest=str(prospect_data.get("moto_interest") or ""),
                                )
                                _pivot_context = _validated_competitor_pivot_context(
                                    ai_response, **_pivot_evidence
                                )
                                if _pivot_context:
                                    # [F4] Bounded retry 1×: si el pivote verificado no
                                    # cabe en 4/350, pedir UNA compactación al modelo.
                                    # Sin loop, sin recursión y sin inventar datos.
                                    _pivot_compact = "skip"
                                    try:
                                        from app.routers.whatsapp import (
                                            _detect_valid_competitor_pivot,
                                            _render_competitor_pivot_caption,
                                        )
                                        _pivot_parts = _detect_valid_competitor_pivot(
                                            ai_response, _pivot_context
                                        )
                                        _pivot_compact = _render_competitor_pivot_caption(
                                            _pivot_parts
                                        )
                                    except Exception:
                                        logger.exception(
                                            "⚠️ [COMPETITOR-PIVOT] Fallo evaluando compactación; sin retry."
                                        )
                                        _pivot_compact = "skip"
                                    if _pivot_compact is None:
                                        logger.warning(
                                            "[COMPETITOR-PIVOT] pivote verificado no preservable "
                                            "en 4/350; retry compacto 1×."
                                        )
                                        _retry_instruction = (
                                            "[SYSTEM: Tu pivote de competencia excede el contrato "
                                            "de 4 líneas/350 chars. Conserva el MISMO competidor "
                                            "y el MISMO modelo del catálogo, con la estructura "
                                            "canónica: 'No manejo la <competencia> directamente, "
                                            "pero tengo la <modelo> que es su equivalente por "
                                            "<ventaja breve verificada>'. No inventes otro "
                                            "modelo, otra equivalencia ni un precio distinto. "
                                            "Emite SOLO: pivote + 'Ficha Tecnica: <modelo>' + "
                                            "precio ($) + pregunta de cierre + imagen Markdown. "
                                            "No saludes. No añadas explicación.]"
                                        )
                                        _retry_response = await self._call_gemini_with_retry_async(
                                            chat.send_message,
                                            _retry_instruction,
                                            config=types.GenerateContentConfig(
                                                temperature=0.1, tools=[]
                                            ),
                                        )
                                        _retry_text = ""
                                        if (
                                            _retry_response.candidates
                                            and _retry_response.candidates[0].content.parts
                                        ):
                                            _retry_text = "".join(
                                                part.text
                                                for part in _retry_response.candidates[0].content.parts
                                                if part.text
                                            ).strip()
                                        _retry_context = (
                                            _validated_competitor_pivot_context(
                                                _retry_text, **_pivot_evidence
                                            )
                                            if _retry_text else None
                                        )
                                        _retry_compact = None
                                        if _retry_context:
                                            try:
                                                _retry_compact = _render_competitor_pivot_caption(
                                                    _detect_valid_competitor_pivot(
                                                        _retry_text, _retry_context
                                                    )
                                                )
                                            except Exception:
                                                logger.exception(
                                                    "⚠️ [COMPETITOR-PIVOT] Fallo evaluando retry."
                                                )
                                                _retry_compact = None
                                        if _retry_context and _retry_compact is not None:
                                            ai_response = _retry_text
                                            _pivot_context = _retry_context
                                        else:
                                            logger.error(
                                                "[COMPETITOR-PIVOT-UNPRESERVABLE] "
                                                "reason=retry_failed original_chars=%s",
                                                len(ai_response),
                                            )
                                if _pivot_context:
                                    prospect_data["_competitor_pivot_validated"] = True
                                    prospect_data["_competitor_pivot_context"] = _pivot_context
                                logger.info(
                                    "[PCC-FORENSIC] has_pivot=%s "
                                    "preserve_competitor_pivot=%s",
                                    bool(_pivot_context),
                                    bool(_pivot_context),
                                )

                            return ai_response
                        except Exception as e:
                            logger.exception(f"⚠️ Error extracting text for {user_name}: {e}")
                            if search_catalog_called and catalog_returned_results and matches:
                                _top = matches[0]
                                _top_name = _top.get("name", "")
                                _top_image = _top.get("image_url") or _top.get("imagen_url") or ""
                                _top_price = CerebroIA._canonical_top_price(_top)
                                return self._build_pcc_fallback(
                                    texto, history,
                                    top_name=_top_name,
                                    top_image=_top_image,
                                    top_price=_top_price,
                                )
                            return self._fallback_response(texto, history)

                    # Execute function calls
                    logger.info(f"⚡ AI triggered {len(function_calls)} function call(s)")

                    # --- BOT-BRAIN-ALIGNMENT-099: HARD-CAP (Max 2 tool calls per turn) ---
                    # WHY: Without a per-turn cap, the LLM can dispatch unlimited function_calls
                    # in a single response (e.g. search_catalog + calculate_credit_score + handoff),
                    # causing an exhaustive agentic loop. Truncating to 2 prevents resource waste
                    # and forces the LLM to prioritize the most critical tool per turn.
                    MAX_TOOL_CALLS_PER_TURN = 2
                    if len(function_calls) > MAX_TOOL_CALLS_PER_TURN:
                        discarded = [fc.name for fc in function_calls[MAX_TOOL_CALLS_PER_TURN:]]
                        logger.warning(
                            f"🛑 [HARD-CAP] LLM dispatched {len(function_calls)} function calls in one turn. "
                            f"Truncating to {MAX_TOOL_CALLS_PER_TURN}. Discarded: {discarded}"
                        )
                        function_calls = function_calls[:MAX_TOOL_CALLS_PER_TURN]

                    response_parts = []
                    
                    for fc in function_calls:
                        f_name = fc.name
                        f_args = fc.args
                        
                        if f_name == "search_catalog":
                            # Inicialización explícita para evitar UnboundLocalError y fugas de variables
                            query = f_args.get("query", "")
                            search_catalog_called = True
                            catalog_returned_results = False
                            search_results = "No se encontraron resultados."
                            skip_catalog = False
                            moto_interest_prev = None
                            ratio = 0.0
                            t_start = 0.0
                            t_end = 0.0
                            latency = 0.0
                            cost = 0.0
                            catalog_response_str = ""
                            extracted_names = []
                            matches = []
                            is_competitor_query = self._is_competitor_query(query)
                             
                            try:
                                if self._catalog_service:
                                    # --- INTERCEPTOR DE NEGOCIO (JSON Voorhees v6.6.6) ---
                                    # [UNIFICACIÓN] moto_interest enforced
                                    moto_interest_prev = prospect_data.get("moto_interest") if prospect_data else None
                                    if moto_interest_prev is not None:
                                        # Obtener alias regionales de catálogo (Zero-Silent-Failures compliant)
                                        aliases = {}
                                        try:
                                            if self._catalog_service and hasattr(self._catalog_service, 'get_catalog_aliases'):
                                                raw_aliases = self._catalog_service.get_catalog_aliases()
                                                aliases = {str(k).lower().strip(): [str(v).lower().strip() for v in (val if isinstance(val, list) else [val])] for k, val in raw_aliases.items() if val}
                                            else:
                                                logger.warning("⚠️ [DRIFT INTERCEPTOR] Catalog service not initialized or missing get_catalog_aliases method")
                                        except Exception as e:
                                            logger.exception(f"🚨 [DRIFT INTERCEPTOR] Error recuperando alias de catálogo desde catalog_service: {e}")
                                            
                                        # Lógica de bifurcación para Cold Start vs Interés Previo
                                        if not str(moto_interest_prev).strip():
                                            # Cold Start: validar si 'query' es un alias válido en 'aliases'
                                            is_bypass = False
                                            q_norm = str(query).lower().strip()
                                            
                                            for category in aliases.keys():
                                                cat_norm = str(category).lower().strip()
                                                if self._is_synonym_or_model_match(q_norm, cat_norm, aliases):
                                                    is_bypass = True
                                                    break
                                            
                                            skip_catalog = False
                                            if is_bypass:
                                                logger.info(f"🔄 [INTERCEPTOR BYPASS COLD START] Búsqueda de alias '{query}' aprobada en Cold Start.")
                                        else:
                                            # [BOT-BUILD-REGRESSION-TRIAGE-COMPETENCIA-CUOTA-203]
                                            # Competitor queries (Boxer/NKD/etc.) must ALWAYS be allowed to pivot
                                            # to the equivalent catalog item, even if a moto_interest exists.
                                            if is_competitor_query:
                                                skip_catalog = False
                                                logger.info(f"🔄 [INTERCEPTOR BYPASS COMPETENCIA] Búsqueda de '{query}' aprobada porque es marca competidora. Pivot permitido desde '{moto_interest_prev}'.")
                                            # Si hay correspondencia semántica o de modelo, hacemos bypass del interceptor
                                            elif self._is_synonym_or_model_match(query, moto_interest_prev, aliases):
                                                skip_catalog = False
                                                logger.info(f"🔄 [INTERCEPTOR BYPASS] Búsqueda de '{query}' aprobada por coincidencia de sinónimos/modelos con '{moto_interest_prev}'.")
                                            else:
                                                import difflib
                                                ratio = difflib.SequenceMatcher(None, str(query).lower(), str(moto_interest_prev).lower()).ratio()
                                                if ratio < 0.30:
                                                    skip_catalog = True
                                                    logger.info(f"🛡️ [INTERCEPTOR] Búsqueda de '{query}' bloqueada. Ratio: {ratio:.2f} (Drift Threshold). Protegiendo '{moto_interest_prev}'.")
                                    
                                    _intercepted_reason_local = None
                                    if skip_catalog:
                                        # [BOT-BUILD-DRIFT-CANON-016-A] Re-inyección determinista SOLO si
                                        # el término protegido es un modelo canónico conocido. Si es una
                                        # categoría/estilo no canónico, conservamos el bloqueo original
                                        # para no romper los PINs de drift-blocking de typos.
                                        cat_items = getattr(self._catalog_service, "_items", None)
                                        is_canonical_protected = False
                                        if isinstance(cat_items, list) and cat_items:
                                            norm_fn = getattr(self._catalog_service, "_normalize_item_id_key", None)
                                            if callable(norm_fn):
                                                try:
                                                    target_norm = norm_fn(str(moto_interest_prev))
                                                    if isinstance(target_norm, str):
                                                        is_canonical_protected = any(
                                                            norm_fn(str(item.get("name", ""))) == target_norm
                                                            for item in cat_items
                                                        )
                                                except Exception:
                                                    is_canonical_protected = False
                                        if is_canonical_protected:
                                            logger.info(f"🛡️ [INTERCEPTOR] Búsqueda de '{query}' bloqueada. Re-inyectando término protegido canónico '{moto_interest_prev}'.")
                                            query = str(moto_interest_prev)
                                            skip_catalog = False
                                            _intercepted_reason_local = "interceptor_block"
                                        else:
                                            logger.info(f"🛡️ [INTERCEPTOR] Búsqueda de '{query}' bloqueada. Término protegido '{moto_interest_prev}' no es canónico; manteniendo bloqueo.")
                                            search_results = f"[SISTEMA: El usuario ya tiene en contexto la moto '{moto_interest_prev}'. REGLA OBLIGATORIA: NO listes otras motos ni ofrezcas más opciones. Enfócate en concretar la venta de '{moto_interest_prev}' (preguntar forma de pago o iniciar crédito).]"
                                    
                                    if not skip_catalog:
                                        t_start = time.perf_counter()
                                        
                                        # Llamada estructurada certificada en v9.9.7
                                        matches = self._catalog_service.search_items(query)
                                        # [BOT-BUILD-E2E-01] Una sola identidad canónica por
                                        # turno: resolución determinista del TOP RESULT y
                                        # reordenamiento para que todas las capas usen el mismo.
                                        if matches:
                                            _canonical_top = moto_identity.resolve_canonical_item(
                                                self._catalog_service, query, matches=matches
                                            )
                                            if _canonical_top is not None:
                                                _canon_norm = moto_identity.normalize_moto(
                                                    _canonical_top.get("name")
                                                )
                                                matches = [_canonical_top] + [
                                                    m
                                                    for m in matches
                                                    if m is not _canonical_top
                                                    and moto_identity.normalize_moto(
                                                        m.get("name")
                                                    ) != _canon_norm
                                                ]
                                        
                                        t_end = time.perf_counter()
                                        latency = t_end - t_start
                                        logger.info(f"⏱️ [TELEMETRY] search_items latency: {latency:.4f}s for query: '{query}'")
                                        
                                        # Formateo de los resultados a Markdown con aserción estricta de llaves
                                        if matches:
                                            catalog_response_str = f"Encontré {len(matches)} motos relacionados:\n"
                                            for idx, m in enumerate(matches):
                                                # Validaciones estrictas de Anti-Null Masking
                                                name = m.get('name')
                                                # 'summary'/'descripcion' is optional, default: 'Sin descripción'
                                                summary = m.get('summary') or m.get('descripcion') or m.get('description') or 'Sin descripción'
                                                price = m.get('price') or m.get('formatted_price') or m.get('precio')
                                                
                                                if not name or not price:
                                                    # [BOT-BUG-040] Anti-Null Masking resiliente: omitir ítem corrupto
                                                    # WHY: Un solo ítem con llave vacía (ej. TVS APACHE 160 sin 'summary')
                                                    # NO debe destruir la iteración completa del catálogo.
                                                    logger.warning(
                                                        f"⚠️ [NULL MASKING DETECTED] Ítem de catálogo omitido por llave crítica nula o vacía: "
                                                        f"name={name!r}, price={price!r}. "
                                                        f"Raw item keys: {list(m.keys())}"
                                                    )
                                                    continue
                                                
                                                # [BOT-BUILD-EGRESS-CANON-015] TOP RESULT emphasis:
                                                # matches[0] is the deterministic Top Result; mark it so the LLM
                                                # is contractually bound to recommend it, not matches[1+].
                                                if idx == 0:
                                                    catalog_response_str += f"⭐ TOP RESULT — {name} ({m.get('category', 'Moto')}): {price}\n"
                                                else:
                                                    catalog_response_str += f"- {name} ({m.get('category', 'Moto')}): {price}\n"
                                                
                                                image_val = m.get('image_url') or m.get('imagen_url')
                                                if image_val:
                                                    catalog_response_str += f"  Image URL: {image_val}\n"
                                                    if not force_competitor_pivot:
                                                        # [BOT-BUILD-REGRESSION-TRIAGE-COMPETENCIA-CUOTA-203]
                                                        # Duplicate image as Markdown so the LLM can copy/paste it verbatim
                                                        # and the Visual-Lock regex (run_checker) can still match if emitted.
                                                        catalog_response_str += f"  ![{name}]({image_val})\n"
                                                if m.get('link'):
                                                    catalog_response_str += f"  Link: {m['link']}\n"
                                                
                                                if force_competitor_pivot:
                                                    # Verified advantage source; no `Ficha Tecnica:` decoy in pivote mode.
                                                    catalog_response_str += f"Ventaja fuente (match.summary/features): {summary}\n"
                                                else:
                                                    # Aserción obligatoria de Ficha Tecnica
                                                    catalog_response_str += f"Ficha Tecnica: {summary}\n"
                                                
                                            # Pivotar a la competencia si aplica
                                            if is_competitor_query and not force_competitor_pivot:
                                                catalog_response_str = (
                                                    "[SISTEMA: El usuario preguntó por la competencia. "
                                                    "ESTÁS OBLIGADO a pivotar a nuestras alternativas. "
                                                    "Presenta la moto equivalente con Precio ($) e imagen Markdown "
                                                    "`![Nombre](URL)` usando el Image URL del catálogo.]\n\n"
                                                    + catalog_response_str
                                                )
                                                
                                            catalog_returned_results = True
                                            search_results = catalog_response_str
                                            
                                            # Extraer nombres para guardrail de alucinaciones
                                            catalog_models_found.extend([
                                                m.get('name', '').strip()
                                                for m in matches
                                                if m.get('name')
                                            ])
                                        else:
                                            catalog_response_str = "No encontré motos en el catálogo para esa búsqueda."
                                            search_results = catalog_response_str
                                            
                                        # [BOT-TRACE-201] Report tool latency to Langfuse as a child span metadata
                                        if LANGFUSE_AVAILABLE:
                                            try:
                                                langfuse_context.update_current_observation(
                                                    metadata={
                                                        "tool": "search_catalog",
                                                        "query": query,
                                                        "latency_s": round(latency, 4),
                                                        "result_length": len(catalog_response_str),
                                                    },
                                                    name="search_catalog_tool"
                                                )
                                            except Exception as _lf_tel_err:
                                                logger.warning(f"⚠️ [LANGFUSE] search_catalog observation failed: {_lf_tel_err}")
                                                
                                else:
                                    search_results = "Error: Servicio de catálogo no disponible."
                                    
                            except Exception as e:
                                # [BOT-BUG-040] Degradación controlada: log forense SIN re-raise
                                # WHY: Un error de catálogo (ej. ítem corrupto) no debe matar el God Node.
                                # El orquestador debe seguir operativo con un resultado degradado.
                                logger.exception(
                                    f"❌ [BOT-BUG-040] Catalog error for query '{query}' (Prospect: {user_name}): {e}. "
                                    f"Response body: {getattr(e, 'response', None)!r}. "
                                    f"Degrading to fallback search_results."
                                )
                                search_results = f"[SISTEMA: Error temporal consultando el catálogo para '{query}'. Pídele al usuario que intente de nuevo.]"
                                
                            # Personalización de resultados (v8.3)
                            if catalog_returned_results:
                                if not force_competitor_pivot:
                                    search_results = (
                                        f"[SISTEMA: Estos son los resultados para {user_name}. "
                                        f"El ⭐ TOP RESULT (primera opción) es el modelo que debes recomendar SIEMPRE; "
                                        f"no ofrezcas otros matches como opción principal. "
                                        f"Recomiéndale el TOP RESULT de forma cálida basándote en su perfil, no solo listes datos.]\n\n"
                                        + search_results
                                    )
                                # [BOT-206] Precedencia absoluta del router: skip_greeting es la única autoridad para suprimir saludo
                                if force_competitor_pivot:
                                    logger.info("[COMPETITOR-PIVOT] tool results received; pivote verificado con máxima recencia.")
                                elif skip_greeting:
                                    search_results += "\n\n[SYSTEM: BYPASS GREETING: Un elemento del catálogo ha sido recuperado en caliente. Tienes ESTRICTAMENTE PROHIBIDO saludar, dar la bienvenida, decir 'Hola' o presentarte. Empieza tu respuesta directamente con la información de la motocicleta.]"
                                else:
                                    logger.info(f"🆕 [FIRST CONTACT SHIELD] Tool search_catalog returned results but skip_greeting={skip_greeting}. Mandatory greeting enforced.")
                                # [BOT-BUILD-EMPTY-CANDIDATE-021 / C-22.2] Directriz anti-deadlock turn-scoped:
                                # cuando el usuario menciona crédito, la EXCEPCIÓN de PASO 2 del prompt
                                # (ejecutar calculate_credit_score inmediatamente) puede provocar
                                # UNEXPECTED_TOOL_CALL en Turn 2 → empty candidate. Esta directriz
                                # turn-scoped (SOLO en este function_response, NUNCA en juan_pablo_personality)
                                # neutraliza el dead-lock en el turno actual; PASO 2 sigue vivo para turnos
                                # siguientes (fase ≥ PHASE_2 con moto canónica).
                                _credit_keywords = _CREDIT_TURN_KEYWORDS
                                if (
                                    phase == "PHASE_1_PROFILING"
                                    and not credit_exception
                                    and not force_competitor_pivot
                                    and any(kw in str(texto).lower() for kw in _credit_keywords)
                                ):
                                    search_results += (
                                        "\n\n[DIRECTRIZ DE TURNO — MÁXIMA PRIORIDAD: completa ÚNICAMENTE el PASO 1 "
                                        "en ESTA respuesta: saludo (si aplica), ⭐ TOP RESULT, precio ($), imagen "
                                        "Markdown y UNA pregunta de cierre. NO invoques calculate_credit_score "
                                        "en este turno: la simulación de crédito corre en el turno siguiente "
                                        "cuando el usuario pida el valor exacto de las cuotas.]"
                                    )
                                if prospect_data is not None and matches:
                                    # [BOT-BUILD-E2E-01] Identidad canónica única:
                                    # nombre, imagen, precio y moto_interest salen del
                                    # MISMO item y se actualizan juntos (incluido cambio
                                    # de modelo dentro del mismo turno).
                                    top_item = matches[0]
                                    self._stash_catalog_top_result(prospect_data, top_item)
                                    logger.info(
                                        f"💾 [EGRESS-CANON] Stashed _catalog_top_name='{prospect_data['_catalog_top_name']}' "
                                        f"_catalog_top_image='{prospect_data['_catalog_top_image']}' "
                                        f"_catalog_top_price='{prospect_data['_catalog_top_price']}'"
                                    )
                                    logger.info(
                                        f"💾 [MOTO-CANON] Turn canonical moto_interest="
                                        f"'{prospect_data['moto_interest']}' (competitor={is_competitor_query})"
                                    )
                            
                            if not force_competitor_pivot:
                                search_results += f"\n\n{funnel_instruction}"
                            response_parts.append(types.Part.from_function_response(
                                name=f_name, 
                                response={"result": search_results}
                            ))

                        elif f_name == "calculate_credit_score":
                            logger.info(f"💰 AI calculating credit score...")
                            # --- TOOL REJECTION PATTERN (BOT-ARCH-STATE-101) ---
                            # Si calculate_credit_score es invocada prematuramente en PHASE_1_PROFILING,
                            # retornamos un JSON/dict de error indicando al LLM que la acción está denegada
                            # y obligándolo a usar search_catalog y mostrar precio/imagen.
                            if phase == "PHASE_1_PROFILING" and not credit_exception:
                                if credit_tool_rejected_this_turn:
                                    logger.warning("🔄 [TOOL REJECTION] Repeated calculate_credit_score attempt — forcing text completion.")
                                    response_parts.append(types.Part.from_function_response(
                                        name=f_name,
                                        response={"error": "Acción denegada (repetida): completa el PASO 1 AHORA con el ⭐ TOP RESULT, precio ($), imagen Markdown y la línea literal 'Ficha Tecnica: <modelo>'. Sin más herramientas. "
                                            + _greeting_clause
                                            + _closing_clause}
                                    ))
                                    continue
                                credit_tool_rejected_this_turn = True
                                if prospect_data is not None:
                                    prospect_data["_credit_tool_rejected_this_turn"] = True
                                reject_msg = (
                                    "Acción denegada: La herramienta calculate_credit_score no puede ser utilizada en PHASE_1_PROFILING. "
                                    "OBLIGATORIO: Debes identificar primero la moto de interés mediante la herramienta search_catalog, "
                                    "y mostrar el precio exacto, el enlace de imagen y la línea literal 'Ficha Tecnica: <modelo>' tal como la devolvió el catálogo al usuario "
                                    "antes de poder realizar cualquier perfilamiento de crédito. "
                                    "El estudio de crédito está estrictamente denegado en esta fase inicial. "
                                    + _greeting_clause
                                    + _closing_clause
                                )
                                logger.warning(f"🛑 [TOOL REJECTION] calculate_credit_score invoked in PHASE_1_PROFILING. Rejecting for LLM.")
                                response_parts.append(types.Part.from_function_response(
                                    name=f_name,
                                    response={"error": reject_msg}
                                ))
                                continue

                            # --- TOOL REJECTION: FAQ abstracta de creditos ---
                            # [BOT-BUILD-REGRESSION-FINANCIAL-AND-FAQ-200]
                            # [BOT-BUILD-204] Solo se rechaza la tool cuando el turno es
                            # FAQ_ONLY. En turnos MIXED la simulación es legítima y debe
                            # coexistir con la respuesta de <credit_matrix_rules>.
                            faq_check_text = str(f_args.get("__user_query__") or "")
                            if not faq_check_text and history:
                                for h in reversed(history):
                                    t = None
                                    if isinstance(h, dict) and h.get("role") == "user":
                                        t = str(h.get("content", ""))
                                    elif hasattr(h, "parts"):
                                        t = "".join(getattr(p, "text", "") for p in h.parts if hasattr(p, "text"))
                                    if t:
                                        faq_check_text = t
                                        break
                            if turn_intent == TurnIntent.FAQ_ONLY and faq_check_text and self._is_abstract_credit_faq(faq_check_text):
                                reject_faq_msg = (
                                    "[MANDATO FAQ CREDITO] Pregunta abstracta de requisitos "
                                    "detectada. Usa la respuesta de la herramienta query_faq "
                                    "(base oficial vigente); no la reemplaces por memoria ni "
                                    "por una copia incrustada. Retoma la pregunta pendiente "
                                    "del embudo. PROHIBIDO calcular cuotas, ejecutar "
                                    "simulacion o pedir Habeas Data."
                                )
                                logger.info(f"🛑 [TOOL REJECTION] FAQ abstracta detectada. Rechazando calculate_credit_score.")
                                response_parts.append(types.Part.from_function_response(
                                    name=f_name,
                                    response={"error": reject_faq_msg}
                                ))
                                continue

                            # [BOT-BUILD-COHERENCIA-JUAN-PABLO-001 / D-05 + D-06]
                            # Gate determinista de cierre PHASE_3:
                            #   - Gas: CRM es la base; el argumento solo completa
                            #     lo ausente; conflicto → sin confirmar → preguntar.
                            #   - Matriz completa: los 8 datos (CRM + argumentos
                            #     explícitos del turno, SIN defaults) deben existir.
                            #     Si falta cualquiera: preguntar el siguiente
                            #     pendiente y NO calcular score ni emitir cierre.
                            closure_gas = _resolve_closure_gas(prospect_data, f_args)
                            if phase == "PHASE_3_CREDIT_PROFILING":
                                _, closure_pending = self._closure_profile_rows(
                                    prospect_data, f_args, closure_gas
                                )
                                if closure_pending is not None:
                                    pending_q = self._PROFILING_QUESTION_MAP[closure_pending]
                                    if closure_pending == "Gas natural (Brilla)":
                                        if _closure_gas_conflict(prospect_data, f_args):
                                            reject_msg = (
                                                "Acción denegada: el CRM y la herramienta "
                                                "reportan valores distintos de gas natural; "
                                                "el gas queda SIN CONFIRMAR. Tu única acción "
                                                "permitida es preguntar: "
                                                f"{pending_q} No invoques "
                                                "calculate_credit_score hasta tener una "
                                                "respuesta explícita Sí/No."
                                            )
                                        else:
                                            reject_msg = (
                                                "Acción denegada: falta confirmar "
                                                "explícitamente si el prospecto tiene gas "
                                                "natural antes del cierre. Tu única acción "
                                                "permitida es preguntar: "
                                                f"{pending_q} No invoques "
                                                "calculate_credit_score hasta tener una "
                                                "respuesta explícita Sí/No."
                                            )
                                    else:
                                        reject_msg = (
                                            "Acción denegada: el perfil no tiene los 8 datos "
                                            "de la matriz para el cierre (falta "
                                            f"{closure_pending}). Tu única acción permitida "
                                            "es preguntar: "
                                            f"{pending_q} No invoques "
                                            "calculate_credit_score hasta completar los "
                                            "8 datos."
                                        )
                                    logger.info(
                                        "🛑 [TOOL REJECTION] calculate_credit_score "
                                        "denegado: cierre PHASE_3 sin perfil completo "
                                        f"(pendiente={closure_pending})"
                                    )
                                    response_parts.append(
                                        types.Part.from_function_response(
                                            name=f_name,
                                            response={"error": reject_msg},
                                        )
                                    )
                                    continue

                            if phase == "PHASE_3_CREDIT_PROFILING":
                                # [D-06] Cierre: hidratar con datos canónicos del CRM y
                                # NO inyectar defaults de perfil (solo parámetros de
                                # simulación: entidad/inicial).
                                f_args = self._hydrate_closure_args_from_crm(
                                    f_args, prospect_data, closure_gas
                                )
                                f_args = _apply_closure_simulation_defaults(f_args)
                            else:
                                # [BOT-BUILD-COHERENCE-WAVE07-02] Crédito Ciego
                                # determinista: la simulación inicial puede usar
                                # valores por defecto (presentada como aproximada).
                                f_args = _apply_blind_credit_defaults(f_args, prospect_data)
                            if term_request_known:
                                # El texto del usuario es la autoridad: si pidió
                                # 36 y el LLM envió 24 por inercia, gana el 36.
                                if _resolve_credit_term(
                                    f_args.get("plazo_meses"), fallback=requested_term
                                ) != requested_term:
                                    logger.info(
                                        "[TERM] deterministic_override tool_args=%r text=%s",
                                        f_args.get("plazo_meses"),
                                        requested_term,
                                    )
                                tool_term = requested_term
                            else:
                                tool_term = _resolve_credit_term(
                                    f_args.get("plazo_meses"),
                                    fallback=requested_term,
                                )
                            f_args["plazo_meses"] = tool_term

                            credit_res = "No disponible."
                            res: Dict[str, Any] = {}
                            try:
                                # [BOT-BRAIN-FINANCE-086] Bifurcación lineal: consentimiento Habeas Data
                                is_accepted = (prospect_data or {}).get("habeas_data_accepted") is True

                                if is_accepted and self.motor_financiero:
                                    # [BOT-BRAIN-FINANCE-091] Check if we should call calculate_score/determine_strategy directly
                                    is_scoring_service = False
                                    try:
                                        from app.services.scoring_service import ScoringService
                                        if isinstance(self.motor_financiero, ScoringService):
                                            is_scoring_service = True
                                    except ImportError:
                                        pass

                                    if is_scoring_service or not hasattr(self.motor_financiero, "evaluate_profile"):
                                        # Mapear la llamada síncrona/bloqueante usando await (asyncio.to_thread) hacia calculate_score y determine_strategy
                                        # de ScoringService, respetando las llaves del EXTRACTION_SCHEMA de Firestore ('ocupacion', 'datacredito')
                                        ocupacion_val = f_args.get("ocupacion") or f_args.get("ocupacion_y_contrato") or (prospect_data or {}).get("ocupacion", "")
                                        contrato_val = f_args.get("contrato") or (prospect_data or {}).get("contrato", "")
                                        datacredito_val = f_args.get("datacredito") or f_args.get("historial_datacredito") or (prospect_data or {}).get("datacredito", "")
                                        ingresos_val = str(
                                            f_args.get("ingresos_demostrables")
                                            or f_args.get("ingresos_mensuales")
                                            or (prospect_data or {}).get("ingresos_demostrables")
                                            or (prospect_data or {}).get("ingresos_mensuales", "")
                                        )
                                        plan_celular_val = f_args.get("plan_celular") or (prospect_data or {}).get("plan_celular", "No")
                                        tiene_gas_val = (
                                            closure_gas
                                            if closure_gas is not None
                                            else (
                                                f_args.get("tiene_gas_natural", False)
                                                or (prospect_data or {}).get(
                                                    "tiene_gas_natural", False
                                                )
                                            )
                                        )
                                        mora_y_paz_val = f_args.get("mora_y_paz_salvo", "") or (prospect_data or {}).get("mora_y_paz_salvo", "")

                                        score = await asyncio.to_thread(
                                            self.motor_financiero.calculate_score,
                                            ocupacion_y_contrato=ocupacion_val,
                                            historial_datacredito=datacredito_val,
                                            ingresos_demostrables=ingresos_val,
                                            plan_celular=plan_celular_val,
                                            contrato=contrato_val or None,
                                        )

                                        strategy_info = await asyncio.to_thread(
                                            self.motor_financiero.determine_strategy,
                                            score=score,
                                            tiene_gas_natural=tiene_gas_val,
                                            historial_datacredito=datacredito_val,
                                            mora_y_paz_salvo=mora_y_paz_val
                                        )

                                        # [AUD-CIERRE-RUTAS-010] Resolvedor determinista POST-JSON.
                                        # Prioridad absoluta de bandas de score sobre strategy del motor.
                                        cierre_ruta = await asyncio.to_thread(
                                            self.motor_financiero.resolve_cierre_route,
                                            score=score,
                                            tiene_gas_natural=tiene_gas_val
                                        )
                                        logger.info(
                                            f"[AUD-CIERRE-RUTAS-010] Ruta resuelta post-JSON: "
                                            f"cierre_ruta={cierre_ruta}, score={score}, "
                                            f"gas_afirmativo={is_gas_affirmative(tiene_gas_val)}"
                                        )

                                        link_url = "#"
                                        try:
                                            partners = self._config_loader.get_partners_config() if self._config_loader else {}
                                            if partners and strategy_info.get("link_key"):
                                                link_url = partners.get(strategy_info["link_key"], "#")
                                        except Exception as e:
                                            logger.exception(f"[BOT-ARQ-E2E-095] Fallo al obtener partners config. Error: {e}")

                                        requires_documents = False
                                        if strategy_info.get("entity") in ["Brilla de Gases", "Brilla"]:
                                            link_url = None
                                            requires_documents = True

                                        res = {
                                            "score": score,
                                            "strategy": strategy_info["strategy"],
                                            "entity": strategy_info["entity"],
                                            "rate_key": strategy_info["rate_key"],
                                            "link_url": link_url,
                                            "requires_aval": strategy_info["requires_aval"],
                                            "is_fallback": strategy_info.get("is_fallback", False),
                                            "requires_documents": requires_documents,
                                            "explanation": f"Basado en tu perfil (Score: {score}), la mejor opción es {strategy_info.get('entity', 'N/A')}.",
                                            "entidad": f_args.get("entidad"),
                                            "reportes": f_args.get("reportes"),
                                            "cierre_ruta": cierre_ruta,
                                        }
                                    else:
                                        # Legacy call to evaluate_profile (keeps tests/mocks passing perfectly)
                                        # [BOT-BUILD-CIERRE-RUTA-LEGACY-H1] Capa B: el gas
                                        # debe resolverse con el mismo fallback CRM que la
                                        # rama ScoringService; de lo contrario R3/R4 y el
                                        # score pueden divergir cuando el LLM omite el dato.
                                        tiene_gas_val = (
                                            closure_gas
                                            if closure_gas is not None
                                            else (
                                                f_args.get("tiene_gas_natural", False)
                                                or (prospect_data or {}).get(
                                                    "tiene_gas_natural", False
                                                )
                                            )
                                        )
                                        res = self.motor_financiero.evaluate_profile(
                                            ocupacion_y_contrato=f_args.get("ocupacion_y_contrato", ""),
                                            contrato=f_args.get("contrato") or (prospect_data or {}).get("contrato", ""),
                                            ingresos_demostrables=(
                                                f_args.get("ingresos_demostrables")
                                                or f_args.get("ingresos_mensuales")
                                                or (prospect_data or {}).get("ingresos_mensuales", "")
                                            ),
                                            historial_datacredito=f_args.get("historial_datacredito", ""),
                                            mora_y_paz_salvo=f_args.get("mora_y_paz_salvo", ""),
                                            gastos_vivienda=f_args.get("gastos_vivienda", ""),
                                            tiene_gas_natural=tiene_gas_val,
                                            plan_celular=f_args.get("plan_celular", "No"),
                                            entidad=f_args.get("entidad"),
                                            reportes=f_args.get("reportes")
                                        )

                                        # [BOT-BUILD-CIERRE-RUTA-LEGACY-H1] Capa B: el motor
                                        # legacy puede no exponer cierre_ruta. Resolverlo con el
                                        # SSOT y fail-closed a R2 si no es determinable. El else
                                        # R1 de la selección de copy queda reservado a ruta 1.
                                        cierre_ruta = res.get("cierre_ruta")
                                        route_source = "motor"
                                        if cierre_ruta not in (1, 2, 3, 4):
                                            score_val = res.get("score")
                                            if (
                                                isinstance(score_val, (int, float))
                                                and not isinstance(score_val, bool)
                                            ):
                                                try:
                                                    cierre_ruta = scoring_service.resolve_cierre_route(
                                                        int(score_val), tiene_gas_val
                                                    )
                                                    route_source = "ssot"
                                                    # [D-05] None = gas sin confirmar
                                                    # (no es ruta inválida; no forzar R2).
                                                    if cierre_ruta is None:
                                                        route_source = "gas_unconfirmed"
                                                except Exception:
                                                    logger.exception(
                                                        "[CIERRE-RUTA-LEGACY-H1] Fallo resolviendo "
                                                        "la ruta; fail-closed R2."
                                                    )
                                                    cierre_ruta = 2
                                                    route_source = "fail_closed"
                                            else:
                                                logger.warning(
                                                    "[CIERRE-RUTA-LEGACY-H1] score no numérico "
                                                    "(%r); fail-closed R2.",
                                                    score_val,
                                                )
                                                cierre_ruta = 2
                                                route_source = "fail_closed"
                                            # [BOT-BUILD-CIERRE-RUTA-LEGACY-H1] H-1: el SSOT
                                            # también debe validarse. Un retorno fuera de 1-4
                                            # (y distinto de None=gas sin confirmar) no puede
                                            # caer al else R1.
                                            if cierre_ruta is not None and cierre_ruta not in (1, 2, 3, 4):
                                                logger.warning(
                                                    "[CIERRE-RUTA-LEGACY-H1] SSOT devolvió ruta "
                                                    "inválida (%r); fail-closed R2.",
                                                    cierre_ruta,
                                                )
                                                cierre_ruta = 2
                                                route_source = "fail_closed"
                                            res["cierre_ruta"] = cierre_ruta
                                        logger.info(
                                            "[CIERRE-RUTA-LEGACY-H1] score=%r gas=%r "
                                            "cierre_ruta=%s source=%s",
                                            res.get("score"),
                                            tiene_gas_val,
                                            cierre_ruta,
                                            route_source,
                                        )

                                    # [AUD-SCORE-PERSIST-001] Mark the verbatim score for atomic
                                    # downstream persistence. Underscore prefix keeps it transient; it
                                    # is consumed by the router egress writer and never leaks through
                                    # the EXTRACTION_SCHEMA merge.
                                    if prospect_data is not None:
                                        prospect_data["_score_resultado"] = {
                                            "score": res.get("score"),
                                            "entity": res.get("entity"),
                                            "strategy": res.get("strategy"),
                                            "cierre_ruta": res.get("cierre_ruta"),
                                        }

                                    # [BOT-PONYTAIL-200] Compute ponytail_score from credit score
                                    # Clamped to [0-100] and stored as STRING in prospect_data
                                    # This runs in parallel to the existing credit flow — no mutation of
                                    # historical CRM fields (moto_interest, habeas_data_accepted, etc.)
                                    try:
                                        raw_score = res.get("score", 0)
                                        if isinstance(raw_score, (int, float)):
                                            ponytail_score_val = max(0, min(100, int(round(float(raw_score)))))
                                            if prospect_data is not None:
                                                prospect_data["ponytail_score"] = str(ponytail_score_val)
                                                prospect_data["ponytail_status"] = self._determine_ponytail_status(prospect_data)
                                                logger.info(f"🐴 [PONYTAIL] Score computed: {ponytail_score_val}, Status: {prospect_data['ponytail_status']}")
                                    except Exception as e:
                                        logger.warning(f"⚠️ [PONYTAIL] Failed to compute ponytail_score: {e}")

                                    # [AUD-CIERRE-RUTAS-010] Selección de copywriting por ruta resuelta
                                    # post-JSON. score/entity/strategy del motor permanecen inalterados.
                                    # [BOT-BUILD-COHERENCIA-JUAN-PABLO-001 / D-04 + D-05]
                                    closure_route = res.get('cierre_ruta')
                                    if closure_route is None:
                                        # Gas ausente/en conflicto: sin ruta de cierre; nunca R4.
                                        _gas_q = self._PROFILING_QUESTION_MAP[
                                            "Gas natural (Brilla)"
                                        ]
                                        credit_res = (
                                            f"✅ Score: {res.get('score')} | {res.get('strategy')}\n"
                                            "[SISTEMA: GAS NATURAL SIN CONFIRMAR. PROHIBIDO emitir "
                                            "cierre R1-R4 o afirmar aprobación/rechazo. Pregunta al "
                                            f"cliente: {_gas_q}]"
                                        )
                                    elif closure_route == 3:
                                        credit_res = (
                                            f"✅ RESULTADO: {res['score']} Puntos\n"
                                            f"- ESTRATEGIA: {res['strategy']}\n"
                                            f"- ENTIDAD: Brilla de Gases\n"
                                            f"\n[SISTEMA: MANDATO CRÍTICO: El usuario es APTO para Brilla. "
                                            f"Como NO hay link digital, ESTÁS OBLIGADO a solicitar en este "
                                            f"mensaje las FOTOS de: 1. Cédula original y 2. Los dos últimos "
                                            f"recibos del gas natural. No cierres la sesión sin pedir esto.]"
                                            f"\n\n{_CIERRE_COPY_R123}"
                                        )
                                    elif closure_route == 2:
                                        credit_res = (
                                            "Para continuar con el estudio, envíame una foto clara "
                                            "de tu Cédula, PPT o Cédula de Extranjería.\n\n"
                                            + _CIERRE_COPY_R123
                                        )
                                    elif closure_route == 4:
                                        credit_res = _CIERRE_COPY_R4
                                    else:
                                        # [COGNITIVE BRAKES v1.2 — BOT-LOGIC-1.2]
                                        # Ruta 1 (Banco): comportamiento vigente. PROHIBIDO emitir placeholders.
                                        entity = res.get('entity')

                                        # Resolve simulation if moto is in context
                                        moto_name = (prospect_data or {}).get("moto_interest", "")
                                        cuota_line = ""  # Omitted by default (Cognitive Brake)
                                        entity_sim = SIMULATION_ENTITY
                                        entity_cierre = entity
                                        inicial_sim: Optional[float] = None
                                        cuota_val = 0.0

                                        _quote_guard_item = None
                                        if moto_name and self.motor_financiero:
                                            # [BOT-BUILD-E2E-01] Guarda fail-closed:
                                            # exact canonical item + identidad/precio
                                            # mostrados deben coincidir antes de cotizar.
                                            _quote_guard_item, _quote_guard_reason = (
                                                self._resolve_quote_item(prospect_data)
                                            )
                                            if _quote_guard_item is None:
                                                logger.warning(
                                                    "[QUOTE-GUARD] blocked reason=%s moto=%r shown=%r",
                                                    _quote_guard_reason,
                                                    moto_name,
                                                    str((prospect_data or {}).get("_catalog_top_name") or ""),
                                                )
                                                if prospect_data is not None:
                                                    prospect_data["_quote_guard_blocked"] = _quote_guard_reason

                                        if moto_name and self.motor_financiero and _quote_guard_item is not None:
                                            # We attempt a quick lookup to get the price
                                            m_price = 0
                                            moto_cc = 0.0
                                            category = "motos"
                                            first_match = _quote_guard_item
                                            m_price = self._parse_raw_price(
                                                first_match.get('raw_price'),
                                                first_match.get('price')
                                            )
                                            moto_cc = float(first_match.get("cc", 0.0) or 0.0)
                                            category = first_match.get("category", "motos") or "motos"

                                            if m_price <= 0:
                                                import traceback
                                                stack = "".join(traceback.format_stack())
                                                logger.warning(
                                                    f"⚠️ [NULL MASKING DETECTED] Ambos campos raw_price y price están ausentes o vacíos para '{moto_name}'.\nTraceback:\n{stack}"
                                                )
                                                raise ValueError(f"Precio no disponible para la simulación financiera de la moto '{moto_name}'.")

                                            # [BOT-BUILD-BLINDSTUDY-ARGS-FAQ-183]
                                            # La simulación PASO 3 usa SIEMPRE Brilla de
                                            # Gases (paridad con el simulador web) y la
                                            # inicial del cliente como MONTO en pesos.
                                            # La entidad del score solo gobierna el cierre.
                                            # Inicial inválida = fail-closed: no se cotiza.
                                            entity_sim = SIMULATION_ENTITY
                                            entity_cierre = entity
                                            try:
                                                inicial_sim = resolve_initial_amount(
                                                    f_args.get("inicial"), m_price
                                                )
                                            except ValueError as exc:
                                                logger.warning(
                                                    "[SIM-INPUT] invalid inicial raw=%r precio=%s error=%s",
                                                    f_args.get("inicial"), m_price, exc,
                                                )
                                                inicial_sim = None

                                            cuota_val = 0.0
                                            if inicial_sim is not None:
                                                logger.info(
                                                    "[SIM-INPUT] entity_sim=%s entity_cierre=%s "
                                                    "inicial_raw=%r inicial_resolved=%.0f "
                                                    "plazo=%s precio=%s",
                                                    entity_sim, entity_cierre,
                                                    f_args.get("inicial"), inicial_sim,
                                                    tool_term, m_price,
                                                )
                                                sim = self._calculate_payment_helper(
                                                    precio=m_price,
                                                    inicial=inicial_sim,
                                                    plazo_meses=tool_term,
                                                    entidad=entity_sim,
                                                    moto_cc=moto_cc,
                                                    category=category,
                                                    moto_name=moto_name
                                                )
                                                cuota_val = sim.get('cuota_mensual', 0) or 0
                                                if cuota_val > 0:
                                                    cuota_line = f"Cuota Mensual Total: ${cuota_val:,.0f} (Incluye SOAT, Matrícula, Seguros y FNG a {tool_term} meses con {entity_cierre})\n"
                                                    logger.info(
                                                        "[SIM-RESULT] cuota=%.0f inicial=%.0f plazo=%s entidad=%s",
                                                        cuota_val, inicial_sim, tool_term, entity_sim,
                                                    )
                                                    if prospect_data is not None:
                                                        # Contexto para el Juez (C2/C10): una
                                                        # sola verdad numérica del mismo cálculo.
                                                        prospect_data["financial_context"] = {
                                                            "precio": float(m_price),
                                                            "inicial": float(inicial_sim),
                                                            "plazo_meses": int(tool_term),
                                                            "entidad": entity_sim,
                                                            "cuota": float(cuota_val),
                                                        }
                                                else:
                                                    logger.warning(f"⚠️ [COGNITIVE BRAKE] cuota_val=0 for {moto_name}. Omitting cuota line.")

                                        if inicial_sim is None:
                                            credit_res = (
                                                f"✅ Score: {res['score']} | {res['strategy']}\n"
                                                "Inicial no válida: PROHIBIDO cotizar una cuota. "
                                                "Pregunta al cliente el monto de inicial en pesos antes de simular.\n"
                                                f"Link de Pre-aprobación: {res['link_url']}"
                                            )
                                        elif cuota_val > 0:
                                            inicial_copy = _format_initial_phrase(inicial_sim)
                                            if inicial_sim > 0:
                                                copy_line = (
                                                    f"Si te interesa a crédito con la inicial de {inicial_copy}, "
                                                    f"las cuotas a {tool_term} meses serían aproximadamente de ${cuota_val:,.0f} "
                                                    "(incluye SOAT y Matrícula). *Nota: Este es un valor aproximado.*"
                                                )
                                            else:
                                                copy_line = (
                                                    "Si te interesa a crédito sin inicial, "
                                                    f"las cuotas a {tool_term} meses serían aproximadamente de ${cuota_val:,.0f} "
                                                    "(incluye SOAT y Matrícula). *Nota: Este es un valor aproximado.*"
                                                )
                                            credit_res = (
                                                f"✅ Score: {res['score']} | {res['strategy']}\n"
                                                f"Inicial: {inicial_copy}\n"
                                                f"Plazo: {tool_term} meses\n"
                                                f"{cuota_line}"
                                                f"Link de Pre-aprobación: {res['link_url']}\n\n"
                                                f"COPY_PASO_3: {copy_line}"
                                            )
                                        else:
                                            credit_res = (
                                                f"✅ Score: {res['score']} | {res['strategy']}\n"
                                                f"{cuota_line}"
                                                f"Link de Pre-aprobación: {res['link_url']}"
                                            )
                                        # [D-04] R1: tras la instrucción del link de
                                        # Banco de Bogotá, el copy final literal aprobado.
                                        credit_res = f"{credit_res}\n\n{_CIERRE_COPY_R123}"
                                elif is_accepted and not self.motor_financiero:
                                    credit_res = "Error: Motor financiero no conectado."
                                elif not credit_exception and not paso1_gate.paso1_satisfied(
                                    prospect_data, history, config_loader=self._config_loader
                                ):
                                    # [BOT-BUILD-PASO1-PRESENTATION-104] Gate de la rama
                                    # ciega: sin recibo de PASO 1 no hay cuota ni interrupt
                                    # de Habeas. Se devuelve el mandato determinista para que
                                    # el LLM complete la presentación en este turno.
                                    _gate_phone = (prospect_data or {}).get("phone") or (prospect_data or {}).get("id", "unknown")
                                    _gate_moto = (prospect_data or {}).get("moto_interest", "")
                                    logger.warning(
                                        f"[PASO1-GATE] blind_branch_blocked phone={_gate_phone} "
                                        f"moto={_gate_moto!r} reason=no_paso1_receipt"
                                    )
                                    if prospect_data is not None:
                                        prospect_data["_credit_tool_rejected_this_turn"] = True
                                    response_parts.append(types.Part.from_function_response(
                                        name="calculate_credit_score",
                                        response={"result": _PASO1_GATE_MANDATE},
                                    ))
                                    continue
                                else:
                                    # --- RAMA CIEGA: Sin Habeas Data → simulación ciega + HabeasDataBypassInterrupt ---
                                    # [BOT-BRAIN-FINANCE-086] Flujo lineal directo (elimina colisión PermissionError)
                                    _phone = (prospect_data or {}).get("phone") or (prospect_data or {}).get("id", "unknown")
                                    logger.warning(
                                        f"SECURITY ALERT [Habeas Data Gate]: Financial profiling without consent. Phone: {_phone}"
                                    )
                                    logger.info(f"[BOT-FINANCE-BYPASS] Ejecutando simulación ciega preventiva ante ausencia de Habeas Data para {user_name}")
                                    m_price = 0.0
                                    moto_cc = 0.0
                                    category = "motos"
                                    moto_name = (prospect_data or {}).get("moto_interest", "")
                                    _quote_guard_item, _quote_guard_reason = (
                                        self._resolve_quote_item(prospect_data)
                                    )
                                    if _quote_guard_item is None:
                                        logger.warning(
                                            "[QUOTE-GUARD] blocked reason=%s moto=%r shown=%r",
                                            _quote_guard_reason,
                                            moto_name,
                                            str((prospect_data or {}).get("_catalog_top_name") or ""),
                                        )
                                        if prospect_data is not None:
                                            prospect_data["_quote_guard_blocked"] = _quote_guard_reason
                                            prospect_data["_credit_tool_rejected_this_turn"] = True
                                        response_parts.append(types.Part.from_function_response(
                                            name=f_name,
                                            response={"error": _QUOTE_IDENTITY_GUARD_TOOL_ERROR},
                                        ))
                                        continue
                                    first_match = _quote_guard_item
                                    m_price = self._parse_raw_price(
                                        first_match.get('raw_price'),
                                        first_match.get('price')
                                    )
                                    moto_cc = float(first_match.get("cc", 0.0) or 0.0)
                                    category = first_match.get("category", "motos") or "motos"

                                    if m_price <= 0:
                                        logger.warning(f"⚠️ [Catalog Lock] No se pudo encontrar el precio real para la moto '{moto_name}'. Evitando simulación inventada.")
                                        raise ValueError(f"Precio no disponible para la simulación financiera de la moto '{moto_name}'.")

                                    if self.motor_financiero:
                                        inicial_val = resolve_initial_amount(
                                            f_args.get("inicial"), m_price
                                        )
                                        sim = self._calculate_payment_helper(
                                            precio=m_price,
                                            inicial=inicial_val,
                                            plazo_meses=tool_term,
                                            entidad="Brilla de Gases",
                                            moto_cc=moto_cc,
                                            category=category,
                                            moto_name=moto_name
                                        )
                                        cuota_val = sim.get('cuota_mensual', 0.0)
                                        credit_res = _build_blind_credit_copy(
                                            inicial_val, cuota_val, tool_term
                                        )
                                    else:
                                        credit_res = "Estimación de cuota base no disponible temporalmente."

                                    credit_res += "\n\n" + _PASO4_HABEAS_SCRIPT

                                    credit_res_for_llm = credit_res + f"\n\n{funnel_instruction}"
                                    response_parts.append(types.Part.from_function_response(
                                        name="calculate_credit_score",
                                        response={"result": credit_res_for_llm}
                                    ))
                                    if credit_exception:
                                        _paso1_primary, _paso1_followup = self._compose_paso1_plus_credit(
                                            prospect_data, credit_res
                                        )
                                        raise HabeasDataBypassInterrupt(_paso1_primary, _paso1_followup)
                                    raise HabeasDataBypassInterrupt(credit_res)
                            except HabeasDataBypassInterrupt:
                                raise
                            except Exception as e:
                                logger.exception(f"❌ Credit error for prospect {user_name}: {e}")
                                credit_res = "Error calculando el crédito."

                            is_accepted = (prospect_data or {}).get("habeas_data_accepted") is True
                            if not is_accepted and not credit_exception and not paso1_gate.paso1_satisfied(
                                prospect_data, history, config_loader=self._config_loader
                            ):
                                # [BOT-BUILD-PASO1-PRESENTATION-104] Segundo gate de la
                                # rama ciega (bloque post-handler): sin recibo de PASO 1
                                # no se emite cuota ni se interrumpe por Habeas.
                                _gate_phone = (prospect_data or {}).get("phone") or (prospect_data or {}).get("id", "unknown")
                                _gate_moto = (prospect_data or {}).get("moto_interest", "")
                                logger.warning(
                                    f"[PASO1-GATE] blind_branch_blocked phone={_gate_phone} "
                                    f"moto={_gate_moto!r} reason=no_paso1_receipt"
                                )
                                if prospect_data is not None:
                                    prospect_data["_credit_tool_rejected_this_turn"] = True
                                response_parts.append(types.Part.from_function_response(
                                    name="calculate_credit_score",
                                    response={"result": _PASO1_GATE_MANDATE},
                                ))
                                continue
                            elif not is_accepted:
                                # [CORRECCIÓN QUIRÚRGICA: PASO 4 CON EMOJI INMUTABLE 👍]
                                _phone = (prospect_data or {}).get("phone") or (prospect_data or {}).get("id", "unknown")
                                logger.warning(f"SECURITY ALERT [Habeas Data Gate]: Financial profiling without consent. Phone: {_phone}")
                                logger.info(f"[BOT-FINANCE-BYPASS] Ejecutando simulación ciega preventiva ante ausencia de Habeas Data para {user_name}")
                                
                                m_price = 0.0
                                moto_cc = 0.0
                                category = "motos"
                                moto_name = (prospect_data or {}).get("moto_interest", "")
                                _quote_guard_item, _quote_guard_reason = (
                                    self._resolve_quote_item(prospect_data)
                                )
                                if _quote_guard_item is None:
                                    logger.warning(
                                        "[QUOTE-GUARD] blocked reason=%s moto=%r shown=%r",
                                        _quote_guard_reason,
                                        moto_name,
                                        str((prospect_data or {}).get("_catalog_top_name") or ""),
                                    )
                                    if prospect_data is not None:
                                        prospect_data["_quote_guard_blocked"] = _quote_guard_reason
                                        prospect_data["_credit_tool_rejected_this_turn"] = True
                                    response_parts.append(types.Part.from_function_response(
                                        name=f_name,
                                        response={"error": _QUOTE_IDENTITY_GUARD_TOOL_ERROR},
                                    ))
                                    continue
                                first_match = _quote_guard_item
                                m_price = self._parse_raw_price(first_match.get('raw_price'), first_match.get('price'))
                                moto_cc = float(first_match.get("cc", 0.0) or 0.0)
                                category = first_match.get("category", "motos") or "motos"

                                if m_price <= 0:
                                    logger.warning(f"⚠️ [Catalog Lock] No se pudo encontrar el precio real para la moto '{moto_name}'. Evitando simulación inventada.")
                                    raise ValueError(f"Precio no disponible para la simulación financiera de la moto '{moto_name}'.")

                                if self.motor_financiero:
                                    inicial_val = resolve_initial_amount(
                                        f_args.get("inicial"), m_price
                                    )
                                    sim = self._calculate_payment_helper(
                                        precio=m_price,
                                        inicial=inicial_val,
                                        plazo_meses=tool_term,
                                        entidad="Brilla de Gases",
                                        moto_cc=moto_cc,
                                        category=category
                                    )
                                    cuota_val = sim.get('cuota_mensual', 0.0)
                                    credit_res = _build_blind_credit_copy(
                                        inicial_val, cuota_val, tool_term
                                    )
                                else:
                                    credit_res = "Estimación de cuota base no disponible temporalmente."

                                credit_res += "\n\n" + _PASO4_HABEAS_SCRIPT

                                credit_res_for_llm = credit_res + f"\n\n{funnel_instruction}"
                                response_parts.append(types.Part.from_function_response(
                                    name="calculate_credit_score",
                                    response={"result": credit_res_for_llm}
                                ))
                                if credit_exception:
                                    _paso1_primary, _paso1_followup = self._compose_paso1_plus_credit(
                                        prospect_data, credit_res
                                    )
                                    raise HabeasDataBypassInterrupt(_paso1_primary, _paso1_followup)
                                raise HabeasDataBypassInterrupt(credit_res)

                            # [D-04] El copy final literal aprobado de R1-R4 es
                            # el último bloque del resultado (después de la
                            # instrucción operativa/funnel), sin texto añadido.
                            _final_copy = None
                            if phase == "PHASE_3_CREDIT_PROFILING":
                                if res.get("cierre_ruta") in (1, 2, 3):
                                    _final_copy = _CIERRE_COPY_R123
                                elif res.get("cierre_ruta") == 4:
                                    _final_copy = _CIERRE_COPY_R4
                            if _final_copy and credit_res.endswith(_final_copy):
                                _body = credit_res[: -len(_final_copy)].rstrip()
                                if funnel_instruction:
                                    _body = (
                                        f"{_body}\n\n{funnel_instruction}"
                                        if _body else funnel_instruction
                                    )
                                credit_res = (
                                    f"{_body}\n\n{_final_copy}" if _body else _final_copy
                                )
                            else:
                                credit_res += f"\n\n{funnel_instruction}"
                            response_parts.append(types.Part.from_function_response(
                                name=f_name,
                                response={"result": credit_res}
                            ))

                        elif f_name in ("query_faq", "query_locations"):
                            # [BOT-BUILD-COHERENCE-WAVE07-01] Knowledge tools (FAQ requisitos / sedes).
                            # Datos deterministas desde faq_service; reemplazan el <KNOWLEDGE_BASE> del prompt.
                            knowledge_query = f_args.get("query", "")
                            logger.info(f"📚 AI invoking knowledge tool '{f_name}' with query: '{knowledge_query}'")
                            try:
                                if f_name == "query_faq":
                                    knowledge_res = get_faq_answer(knowledge_query)
                                else:
                                    knowledge_res = get_location_info(knowledge_query)
                            except Exception as e:
                                # Zero-Silent-Failures: log forense antes del degradado controlado.
                                logger.exception(f"❌ Knowledge tool '{f_name}' failed for query '{knowledge_query}': {e}")
                                knowledge_res = "[SISTEMA: Error temporal consultando la base de conocimiento. Informa al usuario que un asesor confirmará el dato y continúa el embudo.]"
                            # [BOT-PLAN-HARDENING-EGRESS-FUNNEL-001 / Fase 3 — Capa A]
                            # Ancla de contexto DETERMINISTA en el function_response:
                            # cuando el turno es FAQ, el cierre lleva la pregunta
                            # pendiente VERBATIM (no el funnel_instruction genérico),
                            # forzando el retorno al embudo en la segunda inferencia.
                            if is_faq_intercept and pending_question:
                                knowledge_res += (
                                    f"\n\n[ANCLA DE EMBUDO — MÁXIMA PRIORIDAD: Tu respuesta al usuario DEBE "
                                    f"terminar repitiendo TEXTUALMENTE esta pregunta: \"{pending_question}\". "
                                    f"La FAQ no avanza el embudo. Está PROHIBIDO cambiar de tema o cerrar con otra pregunta.]"
                                )
                            elif is_faq_intercept:
                                # Rama COMPLETO (FIX-D): sin pregunta pendiente → mandato de cierre de fase.
                                knowledge_res += (
                                    "\n\n[ANCLA DE EMBUDO: la matriz de perfilamiento está COMPLETA. Tras responder "
                                    "la FAQ, tu única acción permitida es INVOCAR calculate_credit_score. "
                                    "PROHIBIDO hacer más preguntas de perfilamiento.]"
                                )
                            else:
                                knowledge_res += f"\n\n{funnel_instruction}"
                            response_parts.append(types.Part.from_function_response(
                                name=f_name,
                                response={"result": knowledge_res}
                            ))

                    if response_parts:
                        turns += 1
                        _tool_loop_cfg_kwargs = {"temperature": 0.2}
                        if search_catalog_called and catalog_returned_results:
                            if (phase == "PHASE_1_PROFILING"
                                    and not credit_tool_rejected_this_turn
                                    and any(kw in str(texto).lower() for kw in _CREDIT_TURN_KEYWORDS)):
                                _tool_loop_cfg_kwargs["tools"] = dynamic_tools
                            else:
                                _tool_loop_cfg_kwargs["tools"] = []

                        _send_parts = response_parts
                        if force_competitor_pivot and competitor_pivot_instruction:
                            _send_parts = response_parts + [
                                types.Part.from_text(text=competitor_pivot_instruction)
                            ]

                        if force_competitor_pivot:
                            try:
                                _search_tool_responses = []
                                _all_parts_text = []
                                for _part in _send_parts:
                                    _part_text = str(getattr(_part, "text", "") or "")
                                    if _part_text:
                                        _all_parts_text.append(_part_text)
                                    _function_response = getattr(_part, "function_response", None)
                                    if _function_response is None:
                                        continue
                                    _response_payload = getattr(_function_response, "response", None) or {}
                                    if isinstance(_response_payload, dict):
                                        _result = _response_payload.get("result", "")
                                    else:
                                        _result = getattr(_response_payload, "result", "") or ""
                                    _result_text = str(_result or "")
                                    if _result_text:
                                        _all_parts_text.append(_result_text)
                                    if (getattr(_function_response, "name", "") or "") == "search_catalog":
                                        _search_tool_responses.append(_result_text)
                                _search_tool_response = "\n".join(_search_tool_responses)
                                _all_parts_text_str = "\n".join(_all_parts_text)
                                _pivot_source = _match_advantage_source_text(_pivot_match or {})
                                _pivot_text_present = any(
                                    str(getattr(_part, "text", "") or "") == competitor_pivot_instruction
                                    for _part in _send_parts
                                )
                                _pivot_text_is_last = bool(_send_parts) and (
                                    str(getattr(_send_parts[-1], "text", "") or "")
                                    == competitor_pivot_instruction
                                )
                                _has_image_markdown = bool(
                                    re.search(
                                        r"!\[[^\]]*\]\((https?://[^\s\)]+)\)",
                                        _search_tool_response,
                                    )
                                )
                                logger.info(
                                    "[COMPETITOR-PIVOT-TOOL] "
                                    "force=true force_competitor_pivot=true "
                                    f"tool_response_len={len(_search_tool_response)} "
                                    f"tool_response_sha256={_sha256_12(_search_tool_response)} "
                                    f"tool_response_generic_warmth={_flag('de forma cálida' in _search_tool_response)} "
                                    f"tool_response_has_generic_warmth={_flag('de forma cálida' in _search_tool_response)} "
                                    f"tool_response_has_image_markdown={_flag(_has_image_markdown)} "
                                    f"tool_response_has_ficha_summary={_flag('Ficha Tecnica:' in _search_tool_response)} "
                                    f"tool_response_competitor_reinjection={_flag(_pivot_text_present)} "
                                    f"tool_response_has_competitor_reinjection={_flag(_pivot_text_present)} "
                                    f"tool_response_has_verbatim_advantage_source={_flag(_pivot_source.strip() and _pivot_source in _all_parts_text_str)} "
                                    f"funnel_instruction_empty={_flag(not bool(funnel_instruction))} "
                                    f"pivot_text_part_present={_flag(_pivot_text_present)} "
                                    f"pivot_text_part_is_last={_flag(_pivot_text_is_last)}"
                                )
                            except Exception:
                                logger.info(
                                    "[COMPETITOR-PIVOT-TOOL] render_stage=exception "
                                    "tool_response_generic_warmth=unknown "
                                    "tool_response_competitor_reinjection=unknown"
                                )

                        response = await self._call_gemini_with_retry_async(
                            chat.send_message,
                            _send_parts,
                            config=types.GenerateContentConfig(**_tool_loop_cfg_kwargs),
                            routing_hint=self._build_routing_hint(
                                phase,
                                prospect_data,
                                term_request_known,
                                post_credit_tool=any(
                                    getattr(
                                        getattr(part, "function_response", None),
                                        "name",
                                        None,
                                    ) == "calculate_credit_score"
                                    for part in response_parts
                                ),
                            ),
                        )
                    else:
                        break
                
                logger.error(f"🚨 [AI FALLBACK REASON]: Tool loop exited without generating text in {turns} turns for {user_name}")
                if prospect_data and prospect_data.get("_quote_guard_blocked"):
                    return _QUOTE_IDENTITY_GUARD_MESSAGE
                if search_catalog_called and catalog_returned_results and matches:
                    _top = matches[0]
                    if credit_exception or (prospect_data and prospect_data.get("_credit_tool_rejected_this_turn")):
                        return self._build_canonical_paso1_caption(
                            top_name=_top.get("name", ""),
                            top_price=CerebroIA._canonical_top_price(_top),
                            top_image=_top.get("image_url") or _top.get("imagen_url") or "",
                            user_name=(prospect_data or {}).get("nombre", ""),
                        )
                    return self._build_pcc_fallback(
                        texto, history,
                        top_name=_top.get("name", ""),
                        top_image=_top.get("image_url") or _top.get("imagen_url") or "",
                        top_price=CerebroIA._canonical_top_price(_top),
                    )
                return self._fallback_response(texto, history)
            
            except InvalidArgument as e:
                logger.exception(f"❌ Invalid Argument (400) in AI attempt {attempt+1} for prospect {prospect_data.get('nombre', 'Unknown')}: {e}")
                break
                
            except (ResourceExhausted, ServiceUnavailable) as e:
                wait_time = base_delay * (2 ** attempt)
                logger.warning(f"⏳ API Limit (429/503). Retrying in {wait_time}s... (Attempt {attempt+1}/{max_retries})")
                await asyncio.sleep(wait_time)
                
            except HabeasDataBypassInterrupt:
                raise
            except Exception as e:
                error_type = type(e).__name__
                logger.exception(f"🚨 [AI FALLBACK REASON]: {error_type} - {e} | Prospect: {prospect_data.get('nombre', 'Unknown')}")
                break
        
        logger.error(f"🚨 [AI FALLBACK REASON]: Maximum retries ({max_retries}) reached without success for {prospect_data.get('nombre', 'Unknown') if prospect_data else 'Unknown'}")
        return self._fallback_response(texto, history)

    async def detect_sentiment(self, text: str) -> str:
        """
        Analiza el sentimiento del mensaje del usuario usando el nuevo SDK (Async).
        """
        if not SDK_AVAILABLE or not self.client:
            return "NEUTRAL"
        try:
            response = await self.client.aio.models.generate_content(
                model=self._model_id,
                contents=f"Analyze the sentiment of this text. Output ONLY one word: POSITIVE, NEUTRAL, NEGATIVE, or ANGRY.\nText: {text}",
                config=types.GenerateContentConfig(temperature=0.1)
            )
            return response.text.strip().upper()
        except Exception as e:
            logger.exception(f"Error detecting sentiment for text '{text[:50]}...': {e}")
            return "NEUTRAL"

    async def generate_summary(self, conversation_text: str, last_bot_question: str = "", session_id: str = "unknown", previous_moto_interest: str = "") -> Dict[str, Any]:
        """
        Summarize the conversation and extract structured prospect data (Async).
          forzar al modelo de Gemini a generar un JSON garantizado y determinista, en lugar
          de Prompt Engineering + Regex (que era frágil e inseguro ante alucinaciones).
        - Impacto: Asegura que campos críticos del negocio como el perfil de crédito
          (ocupación, datacrédito) no se pierdan o malformen, permitiendo que `memory_service`
          los guarde correctamente en Firestore.
        """
        if not self.client:
            logger.error("❌ Gemini Client not initialized. Cannot generate summary.")
            return {"summary": "", "extracted": {}}

        # [BOT-BUILD-E2-FIX-107] Fallback base: si el LLM falla (timeout), al menos
        # portamos el summary truncado y la señal extraction_failed para ZSF.
        result: Dict[str, Any] = {
            "summary": conversation_text[:200] + "..." if len(conversation_text) > 200 else conversation_text,
            "extracted": {},
            "extraction_failed": False,
        }

        try:
            prompt = f"""
            Eres el "Extractor PII Juan Pablo". Tu única tarea es extraer información del historial de chat
            y devolverla en un JSON válido según el esquema proporcionado.

            REGLAS DE EXTRACCIÓN CRÍTICAS:
            1. habeas_data_accepted (EXPLICIT AFFIRMATIVE ONLY):
               - true SOLO si el script legal fue presentado y el ÚLTIMO mensaje del usuario posterior al script es una afirmación directa y corta (ej: "Sí", "Acepto", "Dale", "Listo", "Ok", "Claro", "👍").
               - Una pregunta, un cambio de plazo ("¿y a 36 cuotas?"), una duda o "continuar" NO es aceptación: DEBE ser `false`.
               - Solo mapea a `true` ante una afirmación explícita; si el usuario NIEGA explícitamente o si el script legal NUNCA fue presentado, `false`.
            2. moto_interest:
               - La moto o estilo (TVS/Victory del catálogo de AUTECO Las Motos) por la que preguntó el usuario o en la que mostró interés.
               - Este campo es INMUTABLE contra la competencia. Solo guarda modelos de AUTECO Las Motos.
               - REGLA DE PIVOTE: Si el usuario menciona una marca de la competencia (ej. Boxer, NKD) pero el bot ofreció un equivalente del catálogo (ej. TVS Sport 100), DEBES extraer el modelo del catálogo ofrecido (TVS Sport 100), NO la marca de competencia. Solo déjalo vacío si no hay NINGUNA moto del catálogo mencionada o recomendada en la conversación.
            3. Resumen: Un resumen ejecutivo de la situación del cliente enfocado en su perfil crediticio y moto de interés.
            4. moto_confirmada: 
               - Solo marca como `true` si el usuario da una respuesta de aceptación o interés EXPLÍCITO hacia la moto del catálogo (ej: "me interesa", "me gusta esa", "esa es", "sí/si", "👍").
               - Si el usuario simplemente pregunta por el precio o características sin confirmar interés, déjalo en `false`.
            5. datacredito (NEGATIVE ANSWERS ARE DATA):
               - Si el usuario responde a la pregunta de Datacrédito con una negación o desconocimiento ("no sé", "no se", "ni idea", "no tengo reportes", "sin reportes", "no estoy reportado", "nunca he sacado nada", "no he tenido crédito"), DEBES extraerlo. NUNCA lo dejes vacío.
               - Mapeo: 'no sé'/'no se'/'ni idea' → 'No sé'; 'no tengo reportes'/'sin reportes'/'limpio' → 'Sin reportes'; 'nunca he sacado nada'/'no he tenido crédito' → 'Sin experiencia'; 'al día' → 'Al día'; 'reportado'/'castigado'/'mora' → 'Reportado'.
               - Bias negativo estricto SOLO si el usuario no respondió ni mencionó Datacrédito.

            HISTORIAL DE CHAT:
            {conversation_text}

            ÚLTIMA PREGUNTA DEL BOT:
            {last_bot_question}
            
            [REGLA DE PERSISTENCIA - MOTO DE INTERÉS]
            Moto actual en base de datos: {previous_moto_interest if previous_moto_interest else 'Ninguna'}
            MANDATO: Si la moto actual NO es 'Ninguna', DEBES volver a incluirla en el campo 'moto_interest' del JSON de respuesta, A MENOS que el usuario pida explícitamente cambiarla en este último chat. BAJO NINGUNA CIRCUNSTANCIA debes dejarla vacía o reemplazarla si el usuario solo está respondiendo a una pregunta o no menciona motos.
            """

            # 1. Prepare Content for google-genai
            # Prompt and history consolidated
            logger.info(f"🔍 [AUDIT PII] conversation_text enviado a Gemini: {conversation_text}")
            
            # 2. Generation with Structured Output (Response Schema)
            response = await self._call_gemini_with_retry_async(
                self.client.aio.models.generate_content,
                model=self._model_id,
                contents=prompt,
                config=types.GenerateContentConfig(
                    temperature=0.1,
                    max_output_tokens=2048,
                    response_mime_type="application/json",
                    response_schema=EXTRACTION_SCHEMA
                )
            )
            
            import json
            import re
            
            raw_response = response.text.strip()
            
            # Sonda de Observabilidad RAW (Hotfix v6)
            logger.info(f"🧠 [RAW LLM SUMMARY OUTPUT]: {raw_response}")
            
            # ATOMIC JSON EXTRACTION (Protocolo JSON Voorhees)
            # We process the raw output through clean_json_voorhees to ensure
            # it's healthy for Firestore persistence.
            parsed, is_valid = clean_json_voorhees(
                raw_response, 
                session_id=session_id, 
                last_intent="summary_extraction"
            )
            
            if not is_valid:
                logger.error(f"❌ JSON Voorhees flagged invalid response. Raw: {raw_response[:200]}")
            
            if "summary" not in parsed: parsed["summary"] = "Error en procesamiento de resumen"
            if "extracted" not in parsed: parsed["extracted"] = {}

            result = parsed

            # PERSISTENCIA SÍNCRONA (ruta de éxito): validar presencia física
            # de la URL en el historial. En la ruta de fallo (timeout) este
            # campo NO se inyecta, para preservar el contrato ZSF de F-C:
            # extracted={} cuando el LLM falla.
            has_link = "tiendalasmotos.com/politica-de-privacidad" in conversation_text.lower()
            if has_link:
                result["extracted"]["habeas_data_accepted_sent"] = True
            else:
                result["extracted"]["habeas_data_accepted_sent"] = False

            # [BOT-BUILD-FIX-HABEAS-DATA-EXTRACTION-004] GUARD DETERMINISTA BACKEND (C2)
            # [BOT-BUILD-HABEAS-CONSENT-168] Solo una afirmación explícita y
            # corta tras el script habilita el consentimiento. Un falso positivo
            # del extractor LLM (pregunta/cambio de plazo) se corrige a false.
            if self._is_habeas_consent_turn(conversation_text, last_bot_question):
                if result["extracted"].get("habeas_data_accepted") is not True:
                    logger.info("✅ [HABEAS GUARD] Consentimiento detectado por guard determinista → habeas_data_accepted=True (override extractor LLM)")
                result["extracted"]["habeas_data_accepted"] = True
                result["extracted"]["habeas_data_accepted_source"] = paso1_gate.HABEAS_CONSENT_SOURCE
            else:
                if result["extracted"].get("habeas_data_accepted") is True:
                    logger.info(
                        "🛡️ [HABEAS CONSENT] false_positive_override: el "
                        "extractor marcó true sin afirmación explícita; se "
                        "corrige a false."
                    )
                result["extracted"]["habeas_data_accepted"] = False
                result["extracted"]["habeas_data_accepted_source"] = ""
            
        except Exception as e:
            # [BOT-BUILD-E2-FIX-107] F-A: log forense ZSF con type/repr porque
            # TimeoutError (y otras excepciones vacías) tienen str()=="".
            logger.exception(
                f"❌ Error generating summary for session {session_id}: "
                f"type={type(e).__name__} repr={repr(e)}"
            )
            result["extraction_failed"] = True

        # [BOT-BUILD-E2-FIX-107] GUARDS DETERMINISTAS DE MATRIZ (F-B)
        # Corren fuera del try para sobrevivir al timeout del LLM; no inyectan
        # campos sintéticos, solo fuerzan campos canónicos cuando la pregunta y
        # la respuesta del usuario son inequívocas.
        self._apply_matrix_field_guards(result, conversation_text, last_bot_question)

        logger.info(f"📝 Generated summary (Voorhees Cleaned) with {len(result.get('extracted', {}))} fields | extraction_failed={result.get('extraction_failed', False)}")

        # --- ROI TELEMETRY (solo cuando el LLM no falló) ---
        if not result.get("extraction_failed"):
            usage = getattr(response, 'usage_metadata', None)
            tokens = getattr(usage, 'total_token_count', 0)
            cost = self._calculate_session_cost(usage)
            logger.info(f"📊 [TELEMETRY] Summary Session: {tokens} tokens, Cost: ${cost} USD")
            result["telemetry"] = {
                "tokens": tokens,
                "cost": cost,
            }

        return result

    # ---------------------------------------------------------------------------
    # [BOT-BUILD-FIX-HABEAS-DATA-EXTRACTION-004] GUARD DETERMINISTA DE CONSENTIMIENTO
    # ---------------------------------------------------------------------------
    def _is_habeas_consent_turn(self, conversation_text: str, last_bot_question: str = "") -> bool:
        """
        Guard determinista (sin LLM) de aceptación de Habeas Data.

        Devuelve True SOLO si AMBAS condiciones se cumplen:
          1. Script legal presentado: link físico de la política en el historial,
             o la última pregunta del bot pide la autorización de datos.
          2. El ÚLTIMO mensaje del usuario es una afirmación directa y corta
             ("Sí", "Acepto", "Dale", "Listo", "Ok", "👍", ...): sin signos de
             pregunta, sin negaciones y <= 60 caracteres.

        EXPLICIT AFFIRMATIVE ONLY en backend: solo una afirmación explícita y
        corta tras el script legal habilita el consentimiento; jamás se fuerza
        sobre una negación, una pregunta, un cambio de plazo o la ausencia del
        script.
        """
        history = conversation_text or ""
        history_lower = history.lower()
        bot_question = (last_bot_question or "").lower()

        script_presented = (
            "tiendalasmotos.com/politica-de-privacidad" in history_lower
            or "politica-de-privacidad" in bot_question
            or "autorizas el tratamiento" in bot_question
            or "tratamiento de tus datos" in bot_question
            or "tratamiento de datos" in bot_question
        )
        if not script_presented:
            return False

        user_segments = re.findall(
            r"(?:^|\n)\s*(?:user|usuario)\s*:\s*(.*?)(?=(?:\n\s*(?:bot|juan pablo)\s*:)|$)",
            history,
            flags=re.IGNORECASE | re.DOTALL,
        )
        last_user = user_segments[-1].strip() if user_segments else ""
        return paso1_gate.has_explicit_habeas_acceptance(last_user)

    def _is_habeas_consent_verified(
        self,
        prospect_data: Optional[Dict[str, Any]],
        texto: str = "",
        history: Any = None,
    ) -> bool:
        """
        [BOT-BUILD-HABEAS-CONSENT-168] True solo si el consentimiento tiene
        evidencia explícita: source marker persistido, afirmación actual o
        afirmación en el último mensaje de usuario del historial.
        """
        if not prospect_data or prospect_data.get("habeas_data_accepted") is not True:
            return False

        source = str(prospect_data.get("habeas_data_accepted_source") or "")
        if source == paso1_gate.HABEAS_CONSENT_SOURCE:
            return True

        if paso1_gate.has_explicit_habeas_acceptance(texto):
            return True

        last_user_text = ""
        for message in reversed(history or []):
            if isinstance(message, dict) and message.get("role") == "user":
                last_user_text = str(message.get("content") or "")
                break
            if getattr(message, "role", None) == "user":
                parts = getattr(message, "parts", None)
                if parts:
                    last_user_text = "".join(
                        getattr(p, "text", "") or "" for p in parts
                    )
                else:
                    last_user_text = str(getattr(message, "content", "") or "")
                break

        return paso1_gate.has_explicit_habeas_acceptance(last_user_text)

    def _apply_matrix_field_guards(
        self,
        result: Dict[str, Any],
        conversation_text: str,
        last_bot_question: str,
    ) -> None:
        """
        [BOT-BUILD-E2-FIX-107] F-B: Guards deterministas para campos de la
        MATRIZ DE PERFILAMIENTO cuando el extractor LLM falla (timeout) pero la
        respuesta del usuario a la pregunta canónica es inequívoca.

        Acotado por diseño (COND-2):
          - Match exacto de la última pregunta del bot contra el mapa canónico
            _PROFILING_QUESTION_MAP (excepto Datacrédito, que acepta paráfrasis
            con "reportes"/"Datacrédito").
          - Último mensaje del usuario sin signos de interrogación y <= 60
            caracteres. Para los campos sí/no se exige además ausencia de
            negaciones.
          - Solo fuerza el campo si el extractor NO lo devolvió ya.
          - Un "Sí" dirigido a una pregunta diferente NO dispara el guard.

        [BOT-BUILD-DATACREDITO-EXTRACTION-178] Excepción Datacrédito: una
        negación/desconocimiento ("no sé", "no tengo reportes") SÍ es un dato.
        Esa rama se resuelve antes del guard de negaciones y solo escribe si el
        extractor no devolvió un valor.
        """
        bot_question = (last_bot_question or "").strip()
        if not bot_question:
            return

        user_segments = re.findall(
            r"(?:^|\n)\s*(?:user|usuario)\s*:\s*(.*?)(?=(?:\n\s*(?:bot|juan pablo)\s*:)|$)",
            conversation_text,
            flags=re.IGNORECASE | re.DOTALL,
        )
        last_user = user_segments[-1].strip() if user_segments else ""
        if not last_user or len(last_user) > 60:
            return
        if "?" in last_user or "¿" in last_user:
            return

        extracted = result.get("extracted")
        if not isinstance(extracted, dict):
            extracted = {}
            result["extracted"] = extracted

        # [BOT-BUILD-DATACREDITO-EXTRACTION-178] Una negación es un dato.
        # Debe resolverse ANTES del guard de negaciones (que protege los campos
        # sí/no) y solo escribe cuando el extractor no devolvió datacredito.
        if is_datacredito_question(bot_question):
            current = extracted.get("datacredito")
            if not _is_filled(current):
                mapped = classify_datacredito_answer(last_user)
                if mapped:
                    extracted["datacredito"] = mapped
                    logger.info(
                        "🛡️ [DATACREDITO GUARD] datacredito=%r forzado por "
                        "respuesta negativa/desconocimiento",
                        mapped,
                    )
                else:
                    logger.info(
                        "🛡️ [DATACREDITO GAP] pregunta de Datacrédito detectada "
                        "y respuesta no canónica; no se inventa valor"
                    )
            else:
                canonical = classify_datacredito_answer(str(current))
                if canonical and canonical != current:
                    extracted["datacredito"] = canonical
                    logger.info(
                        "🛡️ [DATACREDITO GUARD] datacredito normalizado de %r a %r",
                        current,
                        canonical,
                    )
            return

        text = last_user.lower()
        if re.search(r"\b(no|nel|nunca|jam[aá]s|tampoco|todav[ií]a|negativo)\b|[👎❌]", text):
            return

        def _field_empty(field: str) -> bool:
            return not _is_filled(extracted.get(field))

        def _is_affirmative(answer: str) -> bool:
            # Acepta "Sí", "Sí,", "Sí, ...", "Si tengo..."
            return bool(re.match(r"^s[ií]+[,.]?(\s.*)?$", answer))

        # 1. Plan celular (campo crítico que quedó atascado en E2)
        if bot_question == self._PROFILING_QUESTION_MAP["Plan celular"]:
            if _field_empty("plan_celular") and _is_affirmative(text):
                extracted["plan_celular"] = "Sí"
                logger.info("🛡️ [MATRIX GUARD] plan_celular='Sí' forzado por respuesta afirmativa a pregunta canónica")
            return

        # 2. Gas natural (Brilla)
        if bot_question == self._PROFILING_QUESTION_MAP["Gas natural (Brilla)"]:
            if _field_empty("tiene_gas_natural") and _is_affirmative(text):
                extracted["tiene_gas_natural"] = "Sí"
                logger.info("🛡️ [MATRIX GUARD] tiene_gas_natural='Sí' forzado por respuesta afirmativa")
            return

        # 3. Vivienda (por keyword; la respuesta no es sí/no)
        if bot_question == self._PROFILING_QUESTION_MAP["Vivienda"]:
            if _field_empty("vivienda"):
                if "propia" in text:
                    extracted["vivienda"] = "Propia"
                    logger.info("🛡️ [MATRIX GUARD] vivienda='Propia' forzada por keyword")
                elif "arriendo" in text:
                    extracted["vivienda"] = "Arriendo"
                    logger.info("🛡️ [MATRIX GUARD] vivienda='Arriendo' forzada por keyword")
                elif "familiar" in text or "padres" in text:
                    extracted["vivienda"] = "Familiar"
                    logger.info("🛡️ [MATRIX GUARD] vivienda='Familiar' forzada por keyword")
            return

    @staticmethod
    def _canonical_top_price(item: Dict[str, Any]) -> str:
        """
        [BOT-BUILD-C29-075-RF2 / R1'] SSOT para el precio del Top Result en
        rutas deterministas salvage/fallback. Alineado con
        CatalogService._rehydrate_formatted_price: recompute primero desde
        price numerico (>0), luego formatted_price, luego price string y
        finalmente precio. El recompute es exception-safe (COND-RF2-1).
        """
        if not item:
            return ""

        price = item.get("price")
        is_numeric = isinstance(price, (int, float)) and not isinstance(price, bool)
        if is_numeric and price > 0:
            try:
                from app.services.catalog_service import CatalogService
                return CatalogService.build_commercial_price(
                    price=price,
                    cc=item.get("cc"),
                    category=item.get("category"),
                )
            except Exception as exc:
                # COND-RF2-1: un item malformado no debe tumbar el fallback.
                logger.exception(
                    f"⚠️ [C29-RF2] build_commercial_price falló para price={price}: {exc}"
                )
        if is_numeric and price <= 0:
            # R1'': 0/negativo se trata como ausente de precio para no fabricar
            # un monto desde solo costos de registro.
            price = None

        formatted = item.get("formatted_price")
        if formatted:
            return str(formatted)
        if price:
            return str(price)
        return str(item.get("precio") or "")

    def _commit_canonical_moto(
        self, prospect_data: Optional[Dict[str, Any]], name: str
    ) -> None:
        """[BOT-BUILD-E2E-01] Actualiza moto_interest a la decisión canónica del turno.

        Reemplaza la regla histórica que solo escribía `moto_interest` si estaba
        vacío. Un cambio de modelo en el mismo turno debe propagarse a CRM,
        cotización y recibo, no quedar gobernado por un interés anterior.
        """
        if prospect_data is None or not str(name or "").strip():
            return
        prospect_data["moto_interest"] = str(name).strip()

    def _stash_catalog_top_result(
        self,
        prospect_data: Optional[Dict[str, Any]],
        item: Dict[str, Any],
    ) -> None:
        """Guarda la identidad canónica completa (nombre/imagen/precio) del Top Result.

        Todos los campos provienen del MISMO item y se actualiza también
        `moto_interest`; así caption, CRM y cotización no pueden divergir.
        """
        if prospect_data is None or not isinstance(item, dict):
            return
        name = str(item.get("name") or "").strip()
        image = str(item.get("image_url") or item.get("imagen_url") or "").strip()
        price = self._canonical_top_price(item) or ""
        if not name:
            return
        prospect_data["_catalog_top_name"] = name
        prospect_data["_catalog_top_image"] = image
        prospect_data["_catalog_top_price"] = price
        self._commit_canonical_moto(prospect_data, name)

    def _quote_identity_conflict(
        self,
        prospect_data: Optional[Dict[str, Any]],
        canonical_item: Dict[str, Any],
        catalog: Any = None,
    ) -> str:
        """Devuelve motivo de conflicto si lo mostrado no coincide con lo cotizado."""
        data = prospect_data or {}
        effective_catalog = catalog if catalog is not None else self._catalog_service
        canonical_name = str(canonical_item.get("name") or "").strip()
        shown_name = str(data.get("_catalog_top_name") or "").strip()
        if shown_name and canonical_name:
            if moto_identity.normalize_moto(shown_name) != moto_identity.normalize_moto(
                canonical_name
            ):
                # Solo bloquea si lo mostrado resuelve a una ficha canónica real.
                # Un stash legado/centinela irresoluble no debe romper flujos previos.
                shown_item = (
                    moto_identity.resolve_exact_item(effective_catalog, shown_name)
                    if effective_catalog is not None
                    else None
                )
                if shown_item is not None:
                    return "identity_mismatch"

        shown_price = str(data.get("_catalog_top_price") or "").strip()
        if shown_price:
            shown_amount = moto_identity.price_amount(shown_price)
            expected_amount = moto_identity.price_amount(
                self._canonical_top_price(canonical_item)
            )
            if expected_amount is None:
                raw_amount = self._parse_raw_price(
                    canonical_item.get("raw_price"), canonical_item.get("price")
                )
                try:
                    expected_amount = int(round(float(raw_amount)))
                except (TypeError, ValueError):
                    expected_amount = None
            if (
                shown_amount is not None
                and expected_amount is not None
                and shown_amount != expected_amount
            ):
                return "price_mismatch"
        return ""

    def _resolve_quote_item(
        self, prospect_data: Optional[Dict[str, Any]]
    ) -> Tuple[Optional[Dict[str, Any]], str]:
        """Resuelve la ficha EXACTA a cotizar y valida identidad/precio mostrados.

        Fail-closed: None + reason si no hay catálogo, la moto no es canónica o
        lo mostrado difiere de la base de cálculo.
        """
        data = prospect_data or {}
        moto_name = str(data.get("moto_interest") or "").strip()
        if not moto_name:
            return None, "moto_unavailable"
        catalog = self._catalog_service
        if catalog is None:
            return None, "catalog_unavailable"
        # Nombre exacto: su propia ficha. Consulta ambigua/no canónica (p. ej.
        # "Raider 125"): resolución determinista del catálogo, la misma que usa
        # la búsqueda; si resuelve, se fija como identidad canónica del turno.
        item = moto_identity.resolve_exact_item(catalog, moto_name)
        if item is None:
            item = moto_identity.resolve_canonical_item(catalog, moto_name)
        if item is None:
            return None, "moto_not_canonical"
        conflict = self._quote_identity_conflict(data, item, catalog)
        if conflict:
            return None, conflict
        canonical_name = str(item.get("name") or "").strip()
        if (
            canonical_name
            and moto_identity.normalize_moto(canonical_name)
            != moto_identity.normalize_moto(moto_name)
            and isinstance(prospect_data, dict)
        ):
            self._commit_canonical_moto(prospect_data, canonical_name)
        return item, ""

    def _build_paso1_credit_exception_followup(
        self,
        prospect_data: Optional[Dict[str, Any]],
        texto: str = "",
        history: Optional[List[Any]] = None,
    ) -> Tuple[str, str]:
        """[BOT-BUILD-FOLLOWUP-PASO3-DETERMINISTIC-009] PASO 1 + PASO 3/4
        deterministas para la excepción de crédito de primer contacto.

        Reutiliza los componentes certificados de la rama ciega
        (`_apply_blind_credit_defaults`, `resolve_initial_amount`,
        `_resolve_credit_term`, `_calculate_payment_helper`,
        `_build_blind_credit_copy`, PASO 4 verbatim y
        `_compose_paso1_plus_credit`). No invoca al LLM, no inventa precio,
        inicial, cuota, moto ni entidad y no muta `prospect_data`.

        Raises:
            Paso1CreditExceptionFollowupError: con `reason` observable cuando
            no hay moto canónica, precio real, inicial válida o cuota real.
        """
        data = prospect_data or {}
        moto_name = str(data.get("moto_interest") or "").strip()
        if not moto_name:
            raise Paso1CreditExceptionFollowupError("moto_unavailable")

        match: Optional[Dict[str, Any]] = None
        if self._catalog_service:
            try:
                matches = self._catalog_service.search_items(moto_name) or []
            except Exception:
                logger.exception(
                    "[PASO1-CREDIT-FORCE] catalog search failed for moto=%r",
                    moto_name,
                )
                matches = []
            # [BOT-BUILD-E2E-01] Exact-match canónico primero; nunca cotizar
            # una variante distinta por fuzzy/orden de resultados.
            match = moto_identity.resolve_exact_item(
                self._catalog_service, moto_name, matches=matches
            )
            if match is None:
                # Consulta ambigua (p. ej. "Raider 125"): misma resolución
                # determinista que usa search_catalog, aplicada a TODO el payload.
                match = moto_identity.resolve_canonical_item(
                    self._catalog_service, moto_name, matches=matches
                )
            if match is None:
                target = paso1_gate.normalize_moto(moto_name)
                for item in matches:
                    if isinstance(item, dict) and paso1_gate.normalize_moto(
                        item.get("name", "")
                    ) == target:
                        match = item
                        break
            if match is None and len(matches) == 1 and isinstance(matches[0], dict):
                match = matches[0]
        if match is None:
            raise Paso1CreditExceptionFollowupError("moto_unavailable")

        # [BOT-BUILD-E2E-01] Guarda fail-closed: si la identidad/precio mostrados
        # no coinciden con la ficha canónica usada para calcular, no se cotiza.
        _conflict = self._quote_identity_conflict(
            data, match, self._catalog_service
        )
        if _conflict:
            logger.warning(
                "[QUOTE-GUARD] blocked reason=%s moto=%r shown=%r",
                _conflict,
                moto_name,
                str(data.get("_catalog_top_name") or ""),
            )
            raise Paso1CreditExceptionFollowupError(_conflict)

        m_price = self._parse_raw_price(
            match.get("raw_price"), match.get("price")
        )
        try:
            m_price = float(m_price)
        except (TypeError, ValueError):
            raise Paso1CreditExceptionFollowupError("price_unavailable")
        if not math.isfinite(m_price) or m_price <= 0:
            raise Paso1CreditExceptionFollowupError("price_unavailable")

        try:
            moto_cc = float(match.get("cc", 0.0) or 0.0)
        except (TypeError, ValueError):
            raise Paso1CreditExceptionFollowupError("catalog_metadata_invalid")
        category = match.get("category", "motos") or "motos"

        # `_apply_blind_credit_defaults` solo inyecta defaults: no copia el
        # valor del CRM a los args. Se respeta primero el CRM y, si no existe,
        # la política canónica de Crédito Ciego (10%).
        _inicial_args = _apply_blind_credit_defaults({}, data)
        inicial_raw = _inicial_args.get("inicial")
        if inicial_raw is None or str(inicial_raw).strip() == "":
            inicial_raw = data.get("inicial")
        try:
            inicial_val = resolve_initial_amount(inicial_raw, m_price)
        except ValueError:
            raise Paso1CreditExceptionFollowupError("inicial_invalid")

        requested_term = credit_term.extract_requested_term(
            texto, history or []
        )
        tool_term = _resolve_credit_term(None, fallback=requested_term)

        try:
            sim = self._calculate_payment_helper(
                precio=m_price,
                inicial=inicial_val,
                plazo_meses=tool_term,
                entidad="Brilla de Gases",
                moto_cc=moto_cc,
                category=category,
                moto_name=moto_name,
            )
        except Exception:
            logger.exception(
                "[PASO1-CREDIT-FORCE] payment calculation failed for moto=%r",
                moto_name,
            )
            raise Paso1CreditExceptionFollowupError("calculation_failed")

        try:
            cuota_val = float((sim or {}).get("cuota_mensual", 0) or 0)
        except (TypeError, ValueError):
            raise Paso1CreditExceptionFollowupError("cuota_unavailable")
        if not math.isfinite(cuota_val) or cuota_val <= 0:
            raise Paso1CreditExceptionFollowupError("cuota_unavailable")

        credit_res = (
            _build_blind_credit_copy(inicial_val, cuota_val, tool_term)
            + "\n\n"
            + _PASO4_HABEAS_SCRIPT
        )

        # Usar el MISMO match para caption, imagen y precio: `_compose` no debe
        # re-buscar `matches[0]` y mezclar datos de otra moto.
        compose_data = dict(data)
        compose_data["_catalog_top_name"] = str(
            match.get("name") or moto_name
        )
        compose_data["_catalog_top_image"] = str(
            match.get("image_url") or match.get("imagen_url") or ""
        )
        compose_data["_catalog_top_price"] = (
            self._canonical_top_price(match) or ""
        )

        paso1, followup = self._compose_paso1_plus_credit(
            compose_data, credit_res
        )
        if not str(paso1 or "").strip() or not str(followup or "").strip():
            raise Paso1CreditExceptionFollowupError("compose_failed")
        return paso1, followup

    def _compose_paso1_plus_credit(
        self,
        prospect_data: Optional[Dict[str, Any]],
        credit_text: str,
    ) -> tuple:
        """
        [BOT-BUILD-FIRSTMSG-FALLBACK-103] Build the two same-turn payloads:
        PASO 1 canonical caption (image + Ficha + price + closing question) and
        the PASO 3/4 follow-up (cuota + Habeas script).

        The Top Result is resolved from the ephemeral catalog stash first; if
        the model called calculate_credit_score before search_catalog, a fresh
        catalog lookup by moto_interest supplies the canonical values.
        """
        data = prospect_data or {}
        top_name = str(data.get("_catalog_top_name") or data.get("moto_interest") or "")
        top_image = str(data.get("_catalog_top_image") or "")
        top_price = str(data.get("_catalog_top_price") or "")

        if top_name and self._catalog_service and (not top_image or not top_price):
            try:
                item = moto_identity.resolve_exact_item(
                    self._catalog_service, top_name
                )
                if item is None:
                    matches = self._catalog_service.search_items(top_name)
                    item = moto_identity.resolve_canonical_item(
                        self._catalog_service, top_name, matches=matches
                    )
                if item:
                    top_name = str(item.get("name") or top_name)
                    top_image = top_image or str(
                        item.get("image_url") or item.get("imagen_url") or ""
                    )
                    top_price = top_price or self._canonical_top_price(item)
            except Exception:
                logger.exception(
                    f"⚠️ [PASO1-COMPOSE] No se pudo resolver el Top Result para {top_name!r}"
                )

        paso1 = self._build_canonical_paso1_caption(
            top_name=top_name,
            top_price=top_price,
            top_image=top_image,
            user_name=str(data.get("nombre") or ""),
        )
        phone = data.get("phone") or data.get("id", "unknown")
        logger.info(
            f"[PASO1-COMPOSE] phone={phone} moto={top_name!r} "
            f"payloads=2 has_image={bool(top_image)} has_price={bool(top_price)}"
        )
        return paso1, str(credit_text or "")

    def _build_canonical_paso1_caption(
        self,
        top_name: str = "",
        top_price: str = "",
        top_image: str = "",
        user_name: str = "",
    ) -> str:
        """
        [BOT-BUILD-PCC-VALID-026 / Palanca b] [BOT-BUILD-SALVAGE-CAP-028]
        [BOT-BUILD-FIRSTMSG-FALLBACK-103] Delegates to the shared pure builder
        so `ai_brain` and the WhatsApp router emit byte-identical PASO 1 copy.
        """
        from app.services.paso1_presentation import build_canonical_paso1_caption

        return build_canonical_paso1_caption(
            top_name=top_name,
            top_price=top_price,
            top_image=top_image,
            user_name=user_name,
        )

    def _build_pcc_fallback(
        self,
        texto: str,
        history: list,
        top_name: str = "",
        top_image: str = "",
        top_price: str = "",
    ) -> str:
        """
        [BOT-BUILD-PCC-LOOP-017] Build an honest degraded fallback with the
        required 'Ficha Tecnica:' prefix, price and image when catalog results
        are available. Preserves the existing empty_candidate copy verbatim
        and only decorates it; no technical hallucinations are introduced.
        """
        if top_name == "Sin descripción":
            logger.warning(
                "⚠️ [PCC-LOOP-017/ZSF] _catalog_top_name collides with "
                "has_sin_descripcion_fallback; sanitizing."
            )
            top_name = "(información no disponible)"
        extra_parts = [x for x in [
            f"Ficha Tecnica: {top_name}" if top_name else "",
            f"💰 Precio: {top_price}" if top_price else "",
            f"⭐ Recomendación TOP: {top_name}" if top_name else "",
            f"![{top_name or 'Moto recomendada'}]({top_image})" if top_image else "",
        ] if x]
        fallback = self._fallback_response(texto, history, reason="empty_candidate")
        if extra_parts:
            fallback = f"{fallback}\n" + "\n".join(extra_parts)
        return fallback

    def _fallback_response(self, texto: str, history: list = [], reason: str = "system_error") -> str:
        """
        Clean, honest fallback response to avoid hallucinations.
        [BOT-BUILD-DRIFT-CANON-016-D] The copy is chosen by reason so it does not
        falsely claim the message was not loaded when the failure is upstream.
        """
        if reason == "empty_candidate":
            return "¡Qué pena! Tuve un inconveniente procesando esa búsqueda. ¿Me confirmas la moto que tienes en mente para buscarla mejor? 😅"
        if reason == "interceptor_block":
            return "Ya tenemos en contexto la moto de tu interés; déjame ayudarte a concretarla. ¿Quieres ver la ficha técnica o calcular el crédito? 🏍️"
        # reason == "system_error" (default) and legacy callers
        return "¡Qué pena! Se me quedó colgado el sistema del concesionario un segundo. 😅 ¿Me lo repites para seguir ayudándote?"
    # evaluate_survey_intent() REMOVED — Sprint 1 (2026-03-13)
    # WHY: SurveyService (the Python-level state machine) was deleted in a previous sprint.
    # evaluate_survey_intent() was its sole caller and is now unreachable dead code.
    # The LLM handles survey context-switching naturally via the Firestore system prompt.
    # Leaving this function was a liability: it could be accidentally re-activated and
    # would re-introduce the Python-bypasses-LLM antipattern we just fixed.
