"""Contratos de conducta de la auditoría BOT-AUD-COHERENCIA-JUAN-PABLO-001.

Casos sintéticos, sin red, sin PII. Los tests sólo fijan conductas que
sobreviven al ensamblaje real del prompt o al gate de herramientas.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.core.prompts import JUAN_PABLO_SYSTEM_INSTRUCTION
from app.services.ai_brain import CerebroIA, _resolve_closure_gas


class _FakeChat:
    def __init__(self, sink):
        self._sink = sink

    async def send_message(self, prompt, config=None, routing_hint=None):
        self._sink.append(prompt)
        return SimpleNamespace(
            candidates=[
                SimpleNamespace(
                    content=SimpleNamespace(
                        parts=[
                            SimpleNamespace(
                                text="Respuesta sintética de prueba.",
                                function_call=None,
                            )
                        ]
                    )
                )
            ]
        )


class _FakeClient:
    def __init__(self, sink):
        self.aio = SimpleNamespace(
            chats=SimpleNamespace(create=lambda model: _FakeChat(sink))
        )


async def _capture_prompt(
    *, texto, prospect_data, history, skip_greeting, forced_phase
):
    capture = []
    cerebro = CerebroIA()
    cerebro._catalog_service = None
    cerebro._get_current_instruction = lambda: JUAN_PABLO_SYSTEM_INSTRUCTION
    cerebro.client = _FakeClient(capture)
    cerebro._model_id = "test-model"
    await cerebro._generate_with_retry_async(
        texto,
        "",
        prospect_data,
        history,
        skip_greeting,
        forced_phase=forced_phase,
    )
    assert capture, "El turno debe llegar a la inferencia."
    return capture[0]


@pytest.mark.asyncio
async def test_warm_faq_no_recibe_reescritura_destructiva_ni_error_de_referencia():
    prompt = await _capture_prompt(
        texto="¿Cuáles son los requisitos de crédito?",
        prospect_data={
            "exists": True,
            "nombre": "Prospecto Sintético",
            "ciudad": "Ciudad Demo",
            "forma_pago": "Crédito",
        },
        history=[
            {"role": "user", "content": "Hola"},
            {"role": "model", "content": "¿En qué moto te ayudo?"},
        ],
        skip_greeting=True,
        forced_phase="PHASE_1_PROFILING",
    )

    assert "<saludo_permitido>NO</saludo_permitido>" in prompt
    assert "REGLA SUPRIMIDA POR skip_greeting" not in prompt
    assert "ERROR DE REFERENCIA" not in prompt
    assert "CRITICAL IDENTITY RULE" not in prompt
    # La regla autorizada de PASO 1 y la prohibición de repetir saludos no se
    # convierten en comentarios por una heurística de texto.
    assert (
        "PASO 1 (Enganche de Valor): Si el cliente pregunta por una moto, usa search_catalog."
        in prompt
    )
    assert (
        "- PROHIBIDO REPETIR SALUDOS: Durante la Matriz de Perfilamiento"
        in prompt
    )


def test_closure_gas_distingue_ausente_de_negativo_explicito():
    assert _resolve_closure_gas({}, {}) is None
    assert _resolve_closure_gas({"tiene_gas_natural": ""}, {}) is None
    assert _resolve_closure_gas({}, {"tiene_gas_natural": "tal vez"}) is None
    assert _resolve_closure_gas({"tiene_gas_natural": "Sí"}, {}) == "Sí"
    assert _resolve_closure_gas({"tiene_gas_natural": "No"}, {}) == "No"
    assert _resolve_closure_gas({}, {"tiene_gas_natural": "No"}) == "No"
    # [D-05] El CRM es la base: el argumento no lo pisa ni lo contradice.
    assert _resolve_closure_gas(
        {"tiene_gas_natural": "No"}, {"tiene_gas_natural": "Sí"}
    ) is None
    assert _resolve_closure_gas(
        {"tiene_gas_natural": "Sí"}, {"tiene_gas_natural": "No"}
    ) is None
    assert _resolve_closure_gas(
        {"tiene_gas_natural": "No"}, {"tiene_gas_natural": "No"}
    ) == "No"


class _MockFunctionCall:
    def __init__(self, name, args):
        self.name = name
        self.args = args


class _MockPart:
    def __init__(self, function_call=None, text=None):
        self.function_call = function_call
        self.text = text


class _MockContent:
    def __init__(self, parts):
        self.parts = parts


class _MockCandidate:
    def __init__(self, content):
        self.content = content


class _MockResponse:
    def __init__(self, candidates):
        self.candidates = candidates


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "prospect_gas, tool_gas, services",
    [
        (None, None, None),
        ("", None, None),
        ("tal vez", None, None),
        # servicios_publicos capturó la fila legacy, pero no hay Sí/No explícito.
        (None, None, "Gas natural a su nombre"),
    ],
)
async def test_cierre_con_gas_ausente_o_ambiguo_no_llega_a_r4(
    prospect_gas, tool_gas, services
):
    prospect = {
        "exists": True,
        "nombre": "Prospecto Sintético",
        "ciudad": "Ciudad Demo",
        "forma_pago": "Crédito",
        "moto_interest": "TVS Sport 100",
        "habeas_data_accepted": True,
        "habeas_data_accepted_sent": True,
        # [D-06] Perfil completo 7/8: solo falta el gas natural (objeto del gate).
        "ocupacion": "Empleado",
        "contrato": "Indefinido",
        "ingresos_mensuales": "1705905",
        "datacredito": "Al día",
        "gastos_mensuales": "800000",
        "vivienda": "Propia",
        "plan_celular": "Sí",
    }
    if prospect_gas is not None:
        prospect["tiene_gas_natural"] = prospect_gas
    if services is not None:
        prospect["servicios_publicos"] = services

    args = {
        "ocupacion_y_contrato": "Empleado",
        "ingresos_demostrables": "SMLV",
        "historial_datacredito": "Sin experiencia",
    }
    if tool_gas is not None:
        args["tiene_gas_natural"] = tool_gas

    cerebro = CerebroIA()
    cerebro._catalog_service = None
    cerebro._model_id = "test-model"
    cerebro.client = MagicMock()

    first = _MockResponse(
        [
            _MockCandidate(
                _MockContent(
                    [
                        _MockPart(
                            function_call=_MockFunctionCall(
                                "calculate_credit_score", args
                            )
                        )
                    ]
                )
            )
        ]
    )
    second = _MockResponse(
        [_MockCandidate(_MockContent([_MockPart(text="Respuesta sintética.")]))]
    )
    sent: list = []

    async def fake_call(*call_args, **call_kwargs):
        sent.append(call_args[1] if len(call_args) > 1 else call_args[0])
        return first if len(sent) == 1 else second

    with patch.object(
        cerebro, "_call_gemini_with_retry_async", new=fake_call
    ), patch("app.services.ai_brain.SDK_AVAILABLE", True):
        await cerebro._generate_with_retry_async(
            "Continuar con el estudio",
            "",
            prospect,
            [],
            skip_greeting=True,
            forced_phase="PHASE_3_CREDIT_PROFILING",
        )

    assert len(sent) >= 2
    fn_responses = []
    for part in sent[1]:
        response = getattr(getattr(part, "function_response", None), "response", None)
        if isinstance(response, dict):
            fn_responses.append(response)
    assert fn_responses, "Debe volver al modelo con el function_response del gate."
    error_text = " ".join(str(r.get("error", "")) for r in fn_responses)
    assert "gas natural" in error_text.lower()
    assert "¿Cuentas con servicio de gas natural" in error_text
    assert not prospect.get("_score_resultado"), "Un gas ambiguo no debe fijar score/cierre."


@pytest.mark.asyncio
async def test_faq_only_no_reenvia_tabla_de_credito_obsoleta_ni_bloque_muerto():
    """La negativa del tool de crédito debe remitir a query_faq, no a una copia
    incrustada que ya diverge del SSOT ni a <credit_matrix_rules> (eliminado)."""
    texto = "¿Necesito codeudor?"
    prospect = {
        "exists": True,
        "nombre": "Prospecto Sintético",
        "ciudad": "Ciudad Demo",
        "forma_pago": "Crédito",
        "moto_interest": "TVS Sport 100",
        "habeas_data_accepted": True,
        "habeas_data_accepted_sent": True,
        "tiene_gas_natural": "No",
    }
    cerebro = CerebroIA()
    cerebro._catalog_service = None
    cerebro._model_id = "test-model"
    cerebro.client = MagicMock()
    first = _MockResponse(
        [
            _MockCandidate(
                _MockContent(
                    [
                        _MockPart(
                            function_call=_MockFunctionCall(
                                "calculate_credit_score", {}
                            )
                        )
                    ]
                )
            )
        ]
    )
    second = _MockResponse(
        [_MockCandidate(_MockContent([_MockPart(text="Respuesta sintética.")]))]
    )
    sent: list = []

    async def fake_call(*call_args, **call_kwargs):
        sent.append(call_args[1] if len(call_args) > 1 else call_args[0])
        return first if len(sent) == 1 else second

    with patch.object(
        cerebro, "_call_gemini_with_retry_async", new=fake_call
    ), patch("app.services.ai_brain.SDK_AVAILABLE", True):
        await cerebro._generate_with_retry_async(
            texto,
            "",
            prospect,
            [{"role": "user", "content": texto}],
            skip_greeting=True,
            forced_phase="PHASE_3_CREDIT_PROFILING",
        )

    errors = []
    for part in sent[1]:
        response = getattr(getattr(part, "function_response", None), "response", None)
        if isinstance(response, dict):
            errors.append(str(response.get("error", "")))
    error_text = " ".join(errors)
    assert "query_faq" in error_text
    assert "credit_matrix_rules" not in error_text
    assert "Requieren Cedula, email, celular" not in error_text
