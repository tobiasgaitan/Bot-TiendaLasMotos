"""Contratos de las decisiones D-01..D-07 (BOT-BUILD-COHERENCIA-JUAN-PABLO-001).

Evidencia local, determinista y sin red. Cada decisión tiene al menos un caso
positivo y uno negativo. Complementa (no sustituye) los pines del carril
técnico revisado en tests/test_bot_aud_coherencia_juan_pablo_001.py.
"""

import json
import pathlib
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import app.services.ai_brain as brain
from app.core.prompts import (
    HABEAS_DATA_CONSENT_TEXT,
    JUAN_PABLO_SYSTEM_INSTRUCTION,
)
from app.services import egress_guard_service as egress
from app.services.ai_brain import (
    BLIND_CREDIT_DEFAULTS,
    CerebroIA,
    _PASO4_HABEAS_SCRIPT,
    _apply_blind_credit_defaults,
    _closure_gas_conflict,
    _resolve_closure_gas,
)
from app.services.financial_service import FinancialService
from app.services.paso1_presentation import build_canonical_paso1_caption
from app.services.scoring_service import ScoringService

ROOT = pathlib.Path(__file__).resolve().parents[1]

BRAND = "AUTECO Las Motos"
COPY_R123 = (
    "¡Perfecto! Un compañero se contactará contigo para ayudarte con el "
    "siguiente paso del estudio de crédito."
)
COPY_R4 = (
    "Lastimosamente por esta ocasión no es posible aprobar el crédito por "
    "las políticas de nuestros aliados financieros."
)
PRIVACY_URL = "https://tiendalasmotos.com/politica-de-privacidad"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

class _FakeChat:
    def __init__(self, sink):
        self._sink = sink

    async def send_message(self, prompt, config=None, routing_hint=None):
        self._sink.append(prompt)
        return SimpleNamespace(
            candidates=[
                SimpleNamespace(
                    content=SimpleNamespace(
                        parts=[SimpleNamespace(text="Respuesta sintética.", function_call=None)]
                    )
                )
            ]
        )


class _FakeClient:
    def __init__(self, sink):
        self.aio = SimpleNamespace(
            chats=SimpleNamespace(create=lambda model: _FakeChat(sink))
        )


async def _capture_prompt(*, texto, prospect, skip_greeting, forced_phase):
    capture = []
    cerebro = CerebroIA()
    cerebro._catalog_service = None
    cerebro._get_current_instruction = lambda: JUAN_PABLO_SYSTEM_INSTRUCTION
    cerebro.client = _FakeClient(capture)
    cerebro._model_id = "test-model"
    await cerebro._generate_with_retry_async(
        texto, "", prospect, [], skip_greeting, forced_phase=forced_phase
    )
    assert capture, "El turno debe llegar a la inferencia."
    return capture[0]


class _FC:
    def __init__(self, name, args):
        self.name = name
        self.args = args


class _Part:
    def __init__(self, function_call=None, text=None):
        self.function_call = function_call
        self.text = text


class _Content:
    def __init__(self, parts):
        self.parts = parts


class _Candidate:
    def __init__(self, content):
        self.content = content


class _Response:
    def __init__(self, candidates):
        self.candidates = candidates


class _FakeMotor(ScoringService):
    """ScoringService real con score controlado; la ruta se resuelve por el SSOT."""

    def __init__(self, score):
        self._fixed_score = score

    def calculate_score(self, **kwargs):
        return self._fixed_score

    def determine_strategy(self, **kwargs):
        return {
            "strategy": "BANCO",
            "entity": "Banco de Bogotá",
            "rate_key": "tasa_nmv_banco",
            "link_key": "link_banco_bogota",
            "requires_aval": False,
            "is_fallback": False,
        }


def _full_prospect(**overrides):
    prospect = {
        "exists": True,
        "nombre": "Prospecto Sintético",
        "ciudad": "Ciudad Demo",
        "forma_pago": "Crédito",
        "moto_interest": "",
        "habeas_data_accepted": True,
        "habeas_data_accepted_sent": True,
        "ocupacion": "Empleado",
        "contrato": "Indefinido",
        "ingresos_mensuales": "1705905",
        "datacredito": "Al día",
        "gastos_mensuales": "800000",
        "tiene_gas_natural": "No",
        "vivienda": "Propia",
        "plan_celular": "Sí",
    }
    prospect.update(overrides)
    return prospect


async def _run_credit_tool(prospect, tool_args, *, score=530):
    cerebro = CerebroIA()
    cerebro._catalog_service = None
    cerebro._model_id = "test-model"
    cerebro.client = MagicMock()
    cerebro.motor_financiero = _FakeMotor(score=score)
    cerebro._config_loader = MagicMock()
    cerebro._config_loader.get_partners_config.return_value = {
        "link_banco_bogota": "https://slm.bancodebogota.com/mctn45s5",
        "link_brilla": "https://brilladegasesdeoccidente.com/",
    }

    first = _Response([
        _Candidate(_Content([_Part(function_call=_FC("calculate_credit_score", tool_args))]))
    ])
    second = _Response([_Candidate(_Content([_Part(text="Respuesta sintética.")]))])
    sent = []

    async def fake_call(*call_args, **call_kwargs):
        sent.append(call_args[1] if len(call_args) > 1 else call_args[0])
        return first if len(sent) == 1 else second

    with patch.object(cerebro, "_call_gemini_with_retry_async", new=fake_call), \
         patch("app.services.ai_brain.SDK_AVAILABLE", True):
        await cerebro._generate_with_retry_async(
            "Continuar con el estudio",
            "",
            prospect,
            [],
            skip_greeting=True,
            forced_phase="PHASE_3_CREDIT_PROFILING",
        )

    responses = []
    for part in sent[1]:
        fr = getattr(part, "function_response", None)
        payload = getattr(fr, "response", None)
        if isinstance(payload, dict):
            responses.append(payload)
    assert responses, "Debe volver al modelo con el function_response de la herramienta."
    return responses


# ===========================================================================
# D-01 — MARCA ("AUTECO Las Motos")
# ===========================================================================

def test_d01_prompt_y_personality_usan_marca_aprobada():
    pj = json.loads((ROOT / "app/core/personality.json").read_text(encoding="utf-8"))[
        "system_instruction"
    ]
    assert pj == JUAN_PABLO_SYSTEM_INSTRUCTION
    for src in (JUAN_PABLO_SYSTEM_INSTRUCTION, pj):
        assert f"**{BRAND}**" in src
        assert "Auteco Las Motos" not in src
        assert "Tienda Las Motos" not in src
        # D-01: URLs/dominios/legal no se tocan.
        assert PRIVACY_URL in src
        assert "tiendalasmotos.com" in src


def test_d01_caption_determinista_y_mandatos_usados():
    caption = build_canonical_paso1_caption(
        top_name="TVS Sport 100",
        top_price="$6.199.000",
        top_image="https://firebasestorage.googleapis.com/x.png",
        user_name="Mario",
    )
    assert f"Soy Juan Pablo, asesor de {BRAND}." in caption
    assert "Tienda Las Motos" not in caption
    assert "Auteco Las Motos" not in caption

    # Instrucciones dinámicas visibles/mandatos de backend.
    assert f"asesor de {BRAND}" in brain._PASO1_GATE_MANDATE
    assert "Tienda Las Motos" not in brain._PASO1_GATE_MANDATE
    assert f"Asesor Comercial de **{BRAND}**" in JUAN_PABLO_SYSTEM_INSTRUCTION


# ===========================================================================
# D-02 — LITERAL ÚNICO DE HABEAS DATA
# ===========================================================================

def test_d02_literal_unico_en_prompt_y_backend():
    assert _PASO4_HABEAS_SCRIPT == HABEAS_DATA_CONSENT_TEXT
    assert HABEAS_DATA_CONSENT_TEXT in JUAN_PABLO_SYSTEM_INSTRUCTION
    assert JUAN_PABLO_SYSTEM_INSTRUCTION.count(HABEAS_DATA_CONSENT_TEXT) == 1

    cerebro = CerebroIA()
    assert cerebro._get_pending_funnel_question("PHASE_2_HABEAS_DATA", {}) == HABEAS_DATA_CONSENT_TEXT
    # El literal aprobado conserva URL/gesto y no introduce variantes.
    assert PRIVACY_URL in HABEAS_DATA_CONSENT_TEXT
    assert "👍" in HABEAS_DATA_CONSENT_TEXT


def test_d02_no_quedan_dos_versiones():
    old_a = "validar tu cupo exacto con nuestro sistema"
    assert old_a not in JUAN_PABLO_SYSTEM_INSTRUCTION
    assert old_a not in _PASO4_HABEAS_SCRIPT
    cerebro = CerebroIA()
    assert old_a not in cerebro._get_pending_funnel_question("PHASE_2_HABEAS_DATA", {})
    # La fuente del prompt es el mismo literal del backend.
    assert HABEAS_DATA_CONSENT_TEXT in JUAN_PABLO_SYSTEM_INSTRUCTION


# ===========================================================================
# D-03 — EXCEPCIÓN ESTRECHA 4/350 POR PROCEDENCIA DETERMINISTA
# ===========================================================================

def _long_legal_script():
    return (
        "Si te interesa a crédito con la inicial de $650,000, las cuotas a 24 meses "
        "serían aproximadamente de $356,934 (incluye SOAT y Matrícula). "
        "*Nota: Este es un valor aproximado.*\n\n" + HABEAS_DATA_CONSENT_TEXT
    )


def test_d03_plantilla_determinista_exenta_por_procedencia():
    script = _long_legal_script()
    assert len(script) > 350
    assert egress.enforce_length(script, deterministic_legal=True) == script
    assert JUAN_PABLO_SYSTEM_INSTRUCTION.count("EXCEPCIÓN_MENSAJE_LEGAL_FINANCIERO_DETERMINISTA") == 1


def test_d03_texto_llm_que_imita_ancla_o_literal_no_exento():
    script = _long_legal_script()
    out = egress.enforce_length(script)  # default: texto LLM
    assert out != script
    assert len(out) <= 350
    assert len(out.splitlines()) <= 4
    # Incluso copiando solo el ancla no hay exención.
    anchor_only = "*Nota: Este es un valor aproximado.*\n" + ("texto " * 100)
    out2 = egress.enforce_length(anchor_only)
    assert len(out2) <= 350


@pytest.mark.asyncio
async def test_d03_pipeline_egress_propaga_procedencia_determinista():
    from app.routers import whatsapp as wa

    captured = {}

    async def fake_process(user_phone, response_text, phone_number_id=None, **kwargs):
        captured.update(kwargs)
        return None

    prospect = {"exists": True, "_deterministic_legal_egress": True}
    with patch.object(wa, "_process_and_send_egress_message", new=fake_process), \
         patch.object(wa, "_maybe_mark_paso1_delivered", new=AsyncMock()):
        await wa._pipeline_egress(
            "Plantilla legal determinista",
            meta_sender=MagicMock(),
            user_phone="+573000000000",
            phone_number_id="pn",
            prospect_data=prospect,
            catalog=MagicMock(_items=[]),
        )
    assert captured.get("deterministic_legal") is True
    assert "_deterministic_legal_egress" not in prospect

    captured.clear()
    with patch.object(wa, "_process_and_send_egress_message", new=fake_process), \
         patch.object(wa, "_maybe_mark_paso1_delivered", new=AsyncMock()):
        await wa._pipeline_egress(
            "Texto libre del LLM",
            meta_sender=MagicMock(),
            user_phone="+573000000000",
            phone_number_id="pn",
            prospect_data={"exists": True},
            catalog=MagicMock(_items=[]),
        )
    assert "deterministic_legal" not in captured


@pytest.mark.asyncio
async def test_d03_send_whatsapp_message_exenta_solo_con_flag():
    from app.routers.whatsapp import _send_whatsapp_message

    script = _long_legal_script()
    sender = MagicMock()
    sent = []

    async def send_text(to_phone, text, phone_number_id=None):
        sent.append(text)
        return {"ok": True}

    sender.send_text_message = send_text

    await _send_whatsapp_message(
        "+573000000000", script, meta_sender=sender, deterministic_legal=True
    )
    assert sent[-1] == script

    # Mismo texto sin procedencia determinista (simula salida LLM): truncado.
    await _send_whatsapp_message("+573000000000", script, meta_sender=sender)
    assert sent[-1] != script
    assert len(sent[-1]) <= 350


# ===========================================================================
# D-04 — COPY DE CIERRE R1-R4 Y PRECEDENCIA
# ===========================================================================

def test_d04_prompt_conserva_instrucciones_y_copy_aprobado():
    prompt = JUAN_PABLO_SYSTEM_INSTRUCTION
    assert "https://slm.bancodebogota.com/mctn45s5" in prompt
    assert "abrir el enlace y diligenciar las preguntas" in prompt
    assert "Cédula, PPT (Permiso de Protección Temporal) o Cédula de Extranjería" in prompt
    assert "copia de la cédula del titular y los 2 últimos recibos de pago del gas domiciliario" in prompt
    assert prompt.count(COPY_R123) == 3  # R1, R2 y R3
    assert prompt.count(COPY_R4) == 1
    assert "tienen prioridad" not in prompt
    assert "Los cierres R1, R2, R3 y R4 son terminales y están exentos de la regla general de terminar cada respuesta con una pregunta." in prompt


def test_d04_negativo_copy_viejo_ausente_y_literal_exacto():
    prompt = JUAN_PABLO_SYSTEM_INSTRUCTION
    # El copy viejo de R2 y la prosa no-literal de R4 fueron sustituidos.
    assert "Un compañero revisará estos datos" not in prompt
    assert "Indica que lastimosamente" not in prompt
    # El literal aprobado no se altera (ni se le añade coletilla/pregunta).
    assert 'envía este copy final literal: "¡Perfecto! Un compañero se contactará contigo para ayudarte con el siguiente paso del estudio de crédito."' in prompt
    assert 'Envía este copy final literal: "Lastimosamente por esta ocasión no es posible aprobar el crédito por las políticas de nuestros aliados financieros."' in prompt


@pytest.mark.asyncio
async def test_d04_refuerzo_dinamico_no_contradice_cierre_terminal():
    prompt = await _capture_prompt(
        texto="¿Cuál es la cuota?",
        prospect=_full_prospect(),
        skip_greeting=True,
        forced_phase="PHASE_3_CREDIT_PROFILING",
    )
    assert "EXCEPTO en los cierres terminales R1, R2, R3 y R4" in prompt


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "score,gas,expected_end,expected_fragment",
    [
        (750, "No", COPY_R123, "Link de Pre-aprobación: https://slm.bancodebogota.com/mctn45s5"),
        (530, "No", COPY_R123, "Cédula, PPT o Cédula de Extranjería"),
        (499, "Sí", COPY_R123, "recibos del gas natural"),
        (499, "No", COPY_R4, COPY_R4),
    ],
)
async def test_d04_resultado_determinista_termina_en_copy_aprobado(
    score, gas, expected_end, expected_fragment
):
    prospect = _full_prospect(tiene_gas_natural=gas)
    responses = await _run_credit_tool(prospect, {}, score=score)
    result = responses[-1]["result"]
    assert expected_fragment in result
    assert result.rstrip().endswith(expected_end)
    assert responses[-1].get("error") is None


# ===========================================================================
# D-05 — PRECEDENCIA DEL GAS NATURAL
# ===========================================================================

def test_d05_crm_es_base_y_conflicto_no_se_resuelve_adivinando():
    assert _resolve_closure_gas({"tiene_gas_natural": "No"}, {"tiene_gas_natural": "Sí"}) is None
    assert _closure_gas_conflict({"tiene_gas_natural": "No"}, {"tiene_gas_natural": "Sí"}) is True
    assert _resolve_closure_gas({"tiene_gas_natural": "No"}, {}) == "No"
    assert _resolve_closure_gas({}, {"tiene_gas_natural": "No"}) == "No"
    assert _resolve_closure_gas({"tiene_gas_natural": "Sí"}, {"tiene_gas_natural": "Sí"}) == "Sí"


@pytest.mark.asyncio
async def test_d05_conflicto_crm_vs_argumento_no_produce_cierre():
    prospect = _full_prospect(tiene_gas_natural="No")
    responses = await _run_credit_tool(
        prospect, {"tiene_gas_natural": "Sí"}, score=499
    )
    payload = responses[-1]
    assert "error" in payload and "result" not in payload
    assert "SIN CONFIRMAR" in payload["error"]
    assert "¿Cuentas con servicio de gas natural domiciliario?" in payload["error"]
    assert not prospect.get("_score_resultado")


@pytest.mark.asyncio
async def test_d05_solo_un_explicito_se_usa_y_correccion_en_crm_decide():
    # Solo CRM explícito: R4 determinista (score 499 + No).
    prospect = _full_prospect(tiene_gas_natural="No")
    responses = await _run_credit_tool(prospect, {}, score=499)
    assert responses[-1]["result"].rstrip().endswith(COPY_R4)
    assert prospect["_score_resultado"]["cierre_ruta"] == 4

    # Solo argumento explícito (CRM sin gas): completa el dato faltante.
    prospect2 = _full_prospect()
    prospect2.pop("tiene_gas_natural")
    responses2 = await _run_credit_tool(
        prospect2, {"tiene_gas_natural": "No"}, score=499
    )
    assert responses2[-1]["result"].rstrip().endswith(COPY_R4)
    assert prospect2["_score_resultado"]["cierre_ruta"] == 4

    # Cliente corrige: primero se actualiza el CRM (memoria lineal) y después
    # se decide. El valor persistido corregido manda.
    prospect3 = _full_prospect(tiene_gas_natural="Sí")
    prospect3["tiene_gas_natural"] = "No"  # corrección ya persistida en CRM
    responses3 = await _run_credit_tool(prospect3, {}, score=499)
    assert responses3[-1]["result"].rstrip().endswith(COPY_R4)
    assert prospect3["_score_resultado"]["cierre_ruta"] == 4


def test_d05_resolvedor_puro_no_devuelve_r4_sin_gas_explicito():
    svc = ScoringService()
    assert svc.resolve_cierre_route(499, None) is None
    assert svc.resolve_cierre_route(499, "tal vez") is None
    assert svc.resolve_cierre_route(499, "No") == 4

    # Llamador directo FinancialService.evaluate_profile no crea R4 silencioso.
    financial = FinancialService()
    financial._config_service = MagicMock()
    financial._config_service.get_partners_config.return_value = {}
    financial._scoring_service = _FakeMotor(score=499)
    result = financial.evaluate_profile({"tiene_gas_natural": ""})
    assert result["cierre_ruta"] is None


# ===========================================================================
# D-06 — DEFAULTS DE SIMULACIÓN Y MATRIZ COMPLETA EN PHASE_3
# ===========================================================================

_MISSING_CASES = [
    ("Ocupación", "ocupacion"),
    ("Contrato", "contrato"),
    ("Ingresos", "ingresos_mensuales"),
    ("Reportes Datacrédito", "datacredito"),
    ("Gastos mensuales", "gastos_mensuales"),
    ("Gas natural (Brilla)", "tiene_gas_natural"),
    ("Vivienda", "vivienda"),
    ("Plan celular", "plan_celular"),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("label,field", _MISSING_CASES)
async def test_d06_perfil_7_de_8_no_calcula_score_y_pregunta_faltante(label, field):
    prospect = _full_prospect()
    prospect.pop(field)
    if field == "contrato":
        # ocupacion='Empleado' NO infiere contrato (regla de no-inferencia).
        prospect["ocupacion"] = "Empleado"
    responses = await _run_credit_tool(prospect, {}, score=530)
    payload = responses[-1]
    assert "error" in payload and "result" not in payload
    assert CerebroIA._PROFILING_QUESTION_MAP[label] in payload["error"]
    assert not prospect.get("_score_resultado")


@pytest.mark.asyncio
async def test_d06_perfil_completo_cierra_y_argumento_del_turno_puede_completar():
    # 8/8 en CRM.
    prospect = _full_prospect()
    with patch(
        "app.services.ai_brain._apply_blind_credit_defaults",
        side_effect=AssertionError("defaults de simulación prohibidos en cierre PHASE_3"),
    ):
        responses = await _run_credit_tool(prospect, {}, score=530)
    assert "result" in responses[-1]
    assert prospect["_score_resultado"]["cierre_ruta"] == 2

    # 7/8 en CRM + argumento explícito del turno aporta el dato faltante.
    prospect2 = _full_prospect()
    prospect2.pop("plan_celular")
    responses2 = await _run_credit_tool(prospect2, {"plan_celular": "Sí"}, score=530)
    assert "result" in responses2[-1]
    assert prospect2["_score_resultado"]["cierre_ruta"] == 2


@pytest.mark.asyncio
async def test_d06_defaults_de_simulacion_inicial_no_contaminan_cierre():
    prospect = _full_prospect()
    for k in ("ocupacion", "contrato", "ingresos_mensuales", "datacredito",
              "gastos_mensuales", "tiene_gas_natural", "vivienda", "plan_celular"):
        prospect.pop(k)

    # La simulación inicial SÍ puede usar defaults (y no muta el CRM).
    simulated_args = _apply_blind_credit_defaults({}, prospect)
    assert simulated_args["ocupacion_y_contrato"] == BLIND_CREDIT_DEFAULTS["ocupacion_y_contrato"]
    assert simulated_args["plan_celular"] == BLIND_CREDIT_DEFAULTS["plan_celular"]
    for k in ("ocupacion", "contrato", "ingresos_mensuales", "plan_celular"):
        assert k not in prospect

    # El cierre con ese mismo perfil incompleto NO reutiliza defaults.
    responses = await _run_credit_tool(prospect, {}, score=530)
    payload = responses[-1]
    assert "error" in payload and "result" not in payload
    assert not prospect.get("_score_resultado")
    # La simulación inicial se presenta como aproximada.
    assert "aproximadamente" in brain._build_blind_credit_copy(650000, 356934, 24)


# ===========================================================================
# D-07 — VENTAJA DE COMPETENCIA VERIFICABLE
# ===========================================================================

def test_d07_prompt_y_dinamica_sin_superlativo_automatico():
    assert "que es su equivalente por [Ventaja]" in JUAN_PABLO_SYSTEM_INSTRUCTION
    assert "equivalente ideal y superior" not in JUAN_PABLO_SYSTEM_INSTRUCTION
    assert "superior por" not in JUAN_PABLO_SYSTEM_INSTRUCTION
    assert "Si no existe respaldo verificado en el catálogo, NO hagas la afirmación comparativa." in JUAN_PABLO_SYSTEM_INSTRUCTION

    match = {
        "name": "TVS SPORT 100 ELS",
        "price": "$6.649.999",
        "image_url": "https://img/x.png",
        "summary": "Moto de trabajo económica.",
        "features": "Frenado combinado",
        "searchBy": ["boxer"],
    }
    assert brain._verified_competitor_pivot_match(
        query="boxer 150",
        is_competitor_query=True,
        matches=[match],
        moto_interest=match["name"],
        top_name=match["name"],
    ) == match

    pivot_line = (
        "No manejo la Boxer directamente, pero tengo la TVS SPORT 100 ELS "
        "que es su equivalente por su eficiencia y diseño."
    )
    assert brain._competitor_pivot_advantage(pivot_line) == "su eficiencia y diseño"


def test_d07_sin_respaldo_no_hay_afirmacion_comparativa():
    match_without_source = {
        "name": "TVS SPORT 100 ELS",
        "price": "$6.649.999",
        "image_url": "https://img/x.png",
        "searchBy": ["boxer"],
    }
    assert not brain._match_advantage_source_is_verified(match_without_source)
    assert brain._verified_competitor_pivot_match(
        query="boxer 150",
        is_competitor_query=True,
        matches=[match_without_source],
        moto_interest="TVS SPORT 100 ELS",
        top_name="TVS SPORT 100 ELS",
    ) is None

    # La frase vieja con superlativo ya no se parsea como ventaja canónica.
    old_phrase = (
        "No manejo la Boxer directamente, pero tengo la TVS SPORT 100 ELS "
        "que es su equivalente ideal y superior por potencia."
    )
    assert brain._competitor_pivot_advantage(old_phrase) == ""


# ===========================================================================
# N-3 — RIESGO CONOCIDO: RUTA CÁLIDA (skip_greeting=True) SIN REFUERZO DINÁMICO
# ===========================================================================

@pytest.mark.asyncio
async def test_n3_warm_phase3_risk_dynamic_antigreeting_absent_base_rule_present():
    prospect = _full_prospect(ocupacion="Empleado")
    prompt = await _capture_prompt(
        texto="¿Cuáles son los requisitos?",
        prospect=prospect,
        skip_greeting=True,
        forced_phase="PHASE_3_CREDIT_PROFILING",
    )
    # Riesgo conocido N-3: el refuerzo dinámico de PHASE_3 no se inyecta en cálido.
    assert "[PROHIBIDO repetir saludos ni el nombre del cliente al inicio durante la MATRIZ DE PERFILAMIENTO" not in prompt
    # La protección autorizada de la base sigue presente y no hay CRITICAL IDENTITY.
    assert "PROHIBIDO REPETIR SALUDOS: Durante la Matriz de Perfilamiento" in prompt
    assert "CRITICAL IDENTITY RULE" not in prompt
    assert "<saludo_permitido>NO</saludo_permitido>" in prompt
