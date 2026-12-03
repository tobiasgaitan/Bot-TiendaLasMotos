"""
[BOT-BUILD-CREDIT-TERM-CONTEXT-182AB] Gate de fase del intercepto de plazo.

182-B: el intercepto determinista de plazo solo puede secuestrar el turno
cuando el número es una solicitud real de crédito. En PHASE_3, mientras la
matriz de perfilamiento tenga un campo pendiente (Contrato, Ocupación,
Ingresos...), la respuesta del usuario gana y el bot debe pedir el siguiente
dato, no ejecutar `calculate_credit_score`.

Estos pines usan `forced_phase` para aislar el gate de la máquina de fases.
"""

from __future__ import annotations

import logging
from unittest.mock import MagicMock, patch

import pytest

from app.services.ai_brain import CerebroIA


class _MockFunctionCall:
    def __init__(self, name, args):
        self.name = name
        self.args = args


class _MockPart:
    def __init__(self, function_call=None, text=""):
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


def _build_brain() -> CerebroIA:
    cerebro = CerebroIA()
    cerebro.client = MagicMock()
    cerebro._catalog_service = None
    return cerebro


def _prospect(**overrides):
    data = {
        "exists": True,
        "nombre": "Juan Palo",
        "ciudad": "Bogotá",
        "moto_interest": "Victory New Life",
        "moto_confirmada": True,
        "forma_pago": "Crédito",
        "habeas_data_accepted": True,
        "habeas_data_accepted_source": "explicit_user_affirmative",
        "habeas_data_accepted_sent": True,
    }
    data.update(overrides)
    return data


async def _capture_prompts(texto: str, prospect: dict) -> list[str]:
    cerebro = _build_brain()
    captured: list[str] = []

    async def fake_gemini(func, *args, **kwargs):
        captured.append(str(args[0] if args else kwargs.get("contents")))
        return _MockResponse(
            candidates=[
                _MockCandidate(
                    content=_MockContent(
                        parts=[_MockPart(text="¿Cuáles son tus ingresos mensuales?")]
                    )
                )
            ]
        )

    with patch.object(cerebro, "_call_gemini_with_retry_async", new=fake_gemini):
        await cerebro._generate_with_retry_async(
            texto,
            context="",
            prospect_data=prospect,
            history=[],
            forced_phase="PHASE_3_CREDIT_PROFILING",
        )
    return captured


@pytest.mark.asyncio
async def test_no_intercept_while_answering_contract(caplog):
    """Contrato pendiente + frase laboral: sin intercepto, pide Contrato."""
    caplog.set_level(logging.INFO, logger="app.services.ai_brain")

    captured = await _capture_prompts(
        "término fijo a 3 meses",
        _prospect(ocupacion="Celador"),
    )

    assert len(captured) == 1
    assert "[CAMBIO DE PLAZO DETECTADO" not in captured[0]
    assert "<siguiente_pendiente>Contrato</siguiente_pendiente>" in captured[0]
    assert "[TERM] ignored_raw_term reason=not_credit_request" in caplog.text
    assert "[TERM] intercept" not in caplog.text


@pytest.mark.asyncio
async def test_intercept_fires_in_simulation_phase(caplog):
    """Matriz COMPLETA + corrección de plazo real: intercepto y turno forzado."""
    caplog.set_level(logging.INFO, logger="app.services.ai_brain")

    complete_prospect = _prospect(
        ocupacion="Celador",
        contrato="Término fijo",
        ingresos_mensuales="$1.500.000",
        datacredito="Sin reportes",
        gastos_mensuales="$500.000",
        tiene_gas_natural="Sí",
        vivienda="Arrendada",
        plan_celular="Sí",
    )
    captured = await _capture_prompts("¿y a 36 cuotas?", complete_prospect)

    assert len(captured) == 2  # turno original + turno forzado determinista
    assert "[CAMBIO DE PLAZO DETECTADO" in captured[0]
    assert "plazo_meses=36" in captured[0]
    assert "plazo_meses=36" in captured[1]
    assert "[TERM] intercept" in caplog.text
    assert "[TERM] LLM omitted calculate_credit_score" in caplog.text


@pytest.mark.asyncio
async def test_no_intercept_without_credit_context(caplog):
    """'a 3 meses' aislado no es contexto de crédito: no hay intercepto."""
    caplog.set_level(logging.INFO, logger="app.services.ai_brain")

    captured = await _capture_prompts(
        "a 3 meses",
        _prospect(
            ocupacion="Celador",
            contrato="Término fijo",
            ingresos_mensuales="$1.500.000",
            datacredito="Sin reportes",
            gastos_mensuales="$500.000",
            tiene_gas_natural="Sí",
            vivienda="Arrendada",
            plan_celular="Sí",
        ),
    )

    assert len(captured) == 1
    assert "[CAMBIO DE PLAZO DETECTADO" not in captured[0]
    assert "[TERM] ignored_raw_term reason=not_credit_request" in caplog.text


@pytest.mark.asyncio
async def test_pending_field_suppresses_credit_correction(caplog):
    """Con un campo pendiente el intercepto se suprime, aunque diga 'cuotas'.

    La matriz manda: sin ingresos no se puede simular. El turno sigue siendo
    de perfilamiento (Ingresos), no de cálculo.
    """
    caplog.set_level(logging.INFO, logger="app.services.ai_brain")

    captured = await _capture_prompts(
        "¿y a 36 cuotas?",
        _prospect(ocupacion="Celador", contrato="Término fijo"),
    )

    assert len(captured) == 1
    assert "[CAMBIO DE PLAZO DETECTADO" not in captured[0]
    assert "<siguiente_pendiente>Ingresos</siguiente_pendiente>" in captured[0]
    assert "[TERM] intercept_suppressed" in caplog.text
    assert "siguiente_pendiente=Ingresos" in caplog.text
