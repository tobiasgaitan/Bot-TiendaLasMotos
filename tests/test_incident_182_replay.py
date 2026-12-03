"""
[BOT-BUILD-CREDIT-TERM-CONTEXT-182AB] Replay del incidente 182.

Secuencia real (2026-12-03, wa_id +573192564288):
  turno 2: "Celador"                      → ocupacion capturada
  turno 3: "termino fijo a 3 meses"       → contrato capturado por el summary
  el bot debía preguntar Ingresos, pero el intercepto de plazo ejecutó
  calculate_credit_score(24) y entregó una simulación que nadie pidió.

Este pin congela el contrato: con el summary ya extraído, la frase laboral
NO activa `[TERM]`, el prompt pide Ingresos y no hay turno forzado.
"""

from __future__ import annotations

import logging
from unittest.mock import MagicMock, patch

import pytest

from app.services.ai_brain import CerebroIA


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


async def _replay(texto: str) -> tuple[str, list[str], str]:
    cerebro = CerebroIA()
    cerebro.client = MagicMock()
    cerebro._catalog_service = None

    # Estado del prospecto en el turno 3, después de que el summary extrajo
    # ocupacion="Celador" y contrato="Término fijo".
    prospect = {
        "exists": True,
        "nombre": "Juan Palo",
        "ciudad": "Bogotá",
        "moto_interest": "Victory New Life",
        "moto_confirmada": True,
        "forma_pago": "Crédito",
        "habeas_data_accepted": True,
        "habeas_data_accepted_source": "explicit_user_affirmative",
        "habeas_data_accepted_sent": True,
        "ocupacion": "Celador",
        "contrato": "Término fijo",
    }

    captured: list[str] = []
    response_copy = "¿Cuáles son tus ingresos mensuales?"

    async def fake_gemini(func, *args, **kwargs):
        captured.append(str(args[0] if args else kwargs.get("contents")))
        return _MockResponse(
            candidates=[
                _MockCandidate(
                    content=_MockContent(parts=[_MockPart(text=response_copy)])
                )
            ]
        )

    with patch.object(cerebro, "_call_gemini_with_retry_async", new=fake_gemini):
        response = await cerebro._generate_with_retry_async(
            texto,
            context="",
            prospect_data=prospect,
            history=[],
            forced_phase="PHASE_3_CREDIT_PROFILING",
        )
    return response, captured, response_copy


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "texto",
    [
        "termino fijo a 3 meses",
        "término fijo a 3 meses",
        "fijo a 3 meses",
    ],
)
async def test_replay_termino_fijo_a_3_meses(texto, caplog):
    caplog.set_level(logging.INFO, logger="app.services.ai_brain")

    response, captured, expected_copy = await _replay(texto)

    # Sin secuestro del turno: una sola llamada al LLM (sin turno forzado).
    assert len(captured) == 1
    assert "[CAMBIO DE PLAZO DETECTADO" not in captured[0]
    assert "Tu ÚNICA acción permitida es invocar" not in captured[0]

    # El estado del embudo manda: el siguiente dato es Ingresos.
    assert "<siguiente_pendiente>Ingresos</siguiente_pendiente>" in captured[0]
    assert "calculate_credit_score" in captured[0]  # la tool sigue disponible

    # La respuesta del modelo es la pregunta de perfilamiento.
    assert response == expected_copy

    # Evidencia de que el número se ignoró por contexto laboral.
    assert "[TERM] ignored_raw_term reason=not_credit_request" in caplog.text
    assert "[TERM] intercept" not in caplog.text
