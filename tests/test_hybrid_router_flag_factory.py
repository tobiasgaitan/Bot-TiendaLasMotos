"""Certificación de flag, fail-closed e inmutabilidad C4 — BOT-BUILD-HYBRID-SYNTH-094.

COND-1: socket guard autouse.
COND-2: registro NB C5-129 (caché de facades) documentado.
"""
from __future__ import annotations

import hashlib
import os
import socket
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch

import pytest

from app.services.hybrid_llm_router import HybridLLMRouter
from app.services.llm_client_service import (
    DualProviderClient,
    _invalidate_hybrid_flag_cache,
    get_shared_llm_client,
    get_shared_llm_client_async,
    reset_shared_llm_clients,
)


# ---------------------------------------------------------------------------
# COND-1: socket guard autouse
# ---------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def _block_sockets():
    """Bloquea cualquier intento de socket real durante los tests."""
    original = socket.socket

    def _guard(*args, **kwargs):
        # COND-1: bloquear solo sockets de red reales; AF_UNIX lo usa asyncio.
        if args and args[0] in (socket.AF_INET, socket.AF_INET6):
            raise RuntimeError("SOCKET_BLOCKED: la suite sintética no debe usar red")
        return original(*args, **kwargs)

    socket.socket = _guard
    yield
    socket.socket = original


# ---------------------------------------------------------------------------
# Hashes C4 (SHA-256) de los archivos SSOT protegidos. Actualizar solo bajo
# orden literal futura que modifique C4.
# ---------------------------------------------------------------------------
_C4_PINNED_HASHES: dict[str, str] = {
    # [BOT-BUILD-SCORING-TOOLPATH-103] Hash actualizado bajo el waiver C4 que
    # autoriza las 7 ediciones aditivas de contrato/ingresos en ai_brain.py.
    # [BOT-BUILD-PASO1-PRESENTATION-104] Hash re-pineado bajo el waiver C4 que
    # autoriza el gate de PASO 1 (import de `paso1_gate`, mandato determinista,
    # gate en `_determine_funnel_phase`, doble gate de la rama ciega y metadata
    # de traza `funnel_phase`/`paso1_delivered`). Sin cambios en prompts.py ni
    # personality.json.
    # [BOT-INFRA-TAG-DYNAMIC-151] Re-pin bajo la orden literal acotada: el tag
    # de Langfuse pasa de 'hotfix-v2.5' a `os.getenv("APP_VERSION", "unknown")`
    # (1 línea, sin cambios en lógica comercial).
    # [BOT-BUILD-FIRSTMSG-FALLBACK-103] Re-pin bajo la orden literal del ticket:
    # la excepción de crédito en primer contacto exige editar `ai_brain.py`
    # (predicado de fase, permiso del tool, composición PASO 1 + PASO 3/4 y
    # fallback canónico). `prompts.py` y `personality.json` permanecen intactos.
    # [BOT-BUILD-HABEAS-CONSENT-168] Re-pin bajo la orden literal C4 del ticket:
    # consentimiento explícito (schema, prompt extractor, guard y fase).
    # [BOT-BUILD-BLINDSTUDY-TERM-177] Re-pin bajo la orden literal C4 del ticket:
    # plazo solicitado (12–72) en la tool, ramas ciegas e intercepto determinista.
    # [BOT-BUILD-DATACREDITO-EXTRACTION-178] Re-pin bajo la orden literal C4 del
    # ticket: schema de datacredito, regla 5 del prompt extractor y guard
    # determinista de negaciones/desconocimientos.
    # [BOT-BUILD-CREDIT-TERM-CONTEXT-182AB] Re-pin bajo la orden literal C4 del
    # ticket: gate de contexto de crédito en `term_intercept` y herencia en el
    # turno forzado. `prompts.py` y `personality.json` permanecen intactos.
    # [BOT-BUILD-BLINDSTUDY-ARGS-FAQ-183] Re-pin bajo la orden literal C4 del
    # ticket: resolvedor único de inicial, simulación PASO 3 con Brilla + monto
    # (no 0), copy con Inicial/Plazo, plantilla PASO 3 sin "24 meses" estático
    # ni inicial porcentual, y routing_hint post-tool.
    # [BOT-BUILD-HYBRID-ROUTER-CREDIT-EXCEPTION-184] Re-pin bajo la orden
    # literal C4 del ticket: propagación de `credit_exception` al RoutingHint,
    # limpieza L2 del flag al inicio de `pensar_respuesta`, exclusión de claves
    # internas `_` en el prompt y exención de la directiva anti-crédito cuando
    # el gate autoriza el PASO 2 same-turn.
    # [BOT-BUILD-CIERRE-RUTA-LEGACY-H1] Re-pin bajo la orden literal C4 del
    # ticket: la rama legacy de `calculate_credit_score` pasa gas con fallback
    # al CRM, alinea ingresos y resuelve/valida `cierre_ruta` con el SSOT
    # (fail-closed a R2, incluida la re-validación del retorno del SSOT).
    # Sin cambios en prompts.py ni personality.json.
    # [BOT-BUILD-FAQ-BYPASS-COMPETENCIA-001 / -FIX] Re-pin bajo la orden
    # literal C4 del ticket: propagación de `_competitor_pivot_validated`,
    # helpers puros de validación del pivote y bounded retry 1× (F4). Sin
    # cambios en prompts.py ni personality.json.
    # [BOT-BUILD-C5-220-PCC-COMPETITOR-PIVOT-FIX] Re-pin bajo la orden literal
    # C4 del ticket: `_render_verified_competitor_pivot`, bypass acotado del
    # falso positivo `hallucinated_model` solo para pivote canónico verificado.
    # Sin cambios en prompts.py, personality.json, egress, F4.5 ni shrink-guard.
    # [BOT-BUILD-C5-222-FORCE-COMPETITOR-PIVOT] Re-pin bajo la orden literal C4:
    # `force_competitor_pivot` verificado + override `COMPETITOR PIVOTE`, sin
    # tocar prompts.py / personality.json / juan_pablo_personality ni F4.5.
    # C5-224: conservative clause-level `[Ventaja]` containment after literal
    # matching, with fail-closed clause checks. No semantic/fuzzy expansion.
    # [BOT-BUILD-FOLLOWUP-PASO3-DETERMINISTIC-009] Re-pin bajo la orden
    # literal del ticket: short-circuit determinista de PASO 1 + PASO 3/4 para
    # `_paso1_credit_exception`, helper reutilizable de la rama ciega y capa
    # reforzante de prompt. Sin cambios en `prompts.py`, `personality.json`,
    # `_pipeline_egress` ni Firestore `configuracion/juan_pablo_personality`.
    # [BOT-AUD-COHERENCIA-JUAN-PABLO-001] Re-pin local del cambio candidato:
    # elimina la reescritura destructiva del prompt en warm, condiciona la
    # regla CRITICAL IDENTITY a saludo permitido, bloquea el cierre con gas
    # ausente/ambiguo y retira la tabla FAQ incrustada/bloque muerto de la
    # negativa de tool. Sin tocar prompts.py, personality.json ni Firestore.
    # [BOT-BUILD-COHERENCIA-JUAN-PABLO-001] Re-pin bajo decisiones aprobadas
    # D-01..D-07: marca "AUTECO Las Motos", literal único de Habeas Data,
    # excepción de longitud por procedencia determinista, copy R1-R4, precedencia
    # de gas, gate de matriz completa en PHASE_3 y frase de competencia sin
    # superlativo automático. Sin tocar Firestore.
    # [BOT-BUILD-E2E-01-COHERENCIA-MOTO-001] Re-pin bajo la orden literal del
    # ticket: identidad canónica única de moto (stash+CRM+precio), resolución
    # determinista de consultas ambiguas, guarda fail-closed identidad/precio
    # antes de cotizar y propagación de cambio de modelo en el mismo turno.
    # Sin cambios en prompts.py, personality.json ni Firestore.
    "app/services/ai_brain.py": "d35871e0f109d546d5ce69df6aeacfe2f3422c83be22ac7b04c7c6e2b92a8356",
    "app/core/prompts.py": "0f7b0e40595b0c4f4f2c856f4bb77e34de2f4d4a0ecb2d82e797a2791de1dfe5",
    "app/core/personality.json": "9b748a17bb2af218faa590e820661170e7e43aa0196612634bb52ae83c8f8dfe",
}


class TestC4Immutability:
    def test_pinned_ssot_files_are_byte_identical(self) -> None:
        """Pin C4: los espejos SSOT no cambian sin acto consciente documentado."""
        for rel_path, expected_sha in _C4_PINNED_HASHES.items():
            path = Path(rel_path)
            assert path.exists(), f"Archivo C4 faltante: {rel_path}"
            actual_sha = hashlib.sha256(path.read_bytes()).hexdigest()
            assert actual_sha == expected_sha, (
                f"C4_PIN_FAIL {rel_path}: hash {actual_sha} != {expected_sha}. "
                "Si el cambio fue autorizado, actualiza el pin bajo orden literal."
            )

    def test_nonexistent_c4_paths_are_still_absent(self) -> None:
        """El ticket hereda referencias a rutas que no existen en el working tree.

        Se protege su ausencia para detectar cualquier intento de introducir
        esos archivos sin gobernanza.
        """
        assert not Path("app/core/ai_brain.py").exists()
        assert not Path("app/core/juan_pablo_personality.docx").exists()


# ---------------------------------------------------------------------------
# Helpers de fábrica
# ---------------------------------------------------------------------------
def _mock_gemini_backend():
    """Patch de los constructores de clientes Gemini para evitar credenciales reales."""
    return patch(
        "app.services.llm_client_service.get_shared_genai_client",
        return_value=Mock(name="gemini_sync"),
    ), patch(
        "app.services.llm_client_service.get_shared_genai_client_async",
        return_value=Mock(name="gemini_async"),
    )


def _patch_hybrid_flag(value: bool):
    return patch(
        "app.services.llm_client_service._read_hybrid_flag_from_firestore",
        return_value=value,
    )


# ---------------------------------------------------------------------------
# G — Flag y fail-closed
# ---------------------------------------------------------------------------
class TestFlagAndFailClosed:
    """NB C5-129: el facade se cachea por key en _SHARED_LLM_CLIENTS.

    El flip del flag solo afecta a nuevas construcciones de facade. En
    producción, el efecto operacional es post-TTL o post-redeploy de instancias
    Cloud Run. Los tests invalidan explícitamente el cache para simular el
    rollback caliente.
    """

    def test_secret_missing_falls_back_to_gemini(self) -> None:
        """G1: OPENROUTER_API_KEY ausente → DualProviderClient + log HYBRID BOOTSTRAP."""
        env = {k: v for k, v in os.environ.items() if k != "OPENROUTER_API_KEY"}
        sync_patch, async_patch = _mock_gemini_backend()
        with patch.dict(os.environ, env, clear=True):
            with sync_patch, async_patch, _patch_hybrid_flag(True):
                client = get_shared_llm_client(role="agentic")

        assert isinstance(client, DualProviderClient)
        assert not isinstance(client, HybridLLMRouter)

    def test_flag_false_returns_legacy_dual_provider(self) -> None:
        """G2: flag=false → facade legacy inerte (sin eventos HYBRID ROUTE)."""
        sync_patch, async_patch = _mock_gemini_backend()
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "test_openrouter_key_094"}):
            with sync_patch, async_patch, _patch_hybrid_flag(False):
                client = get_shared_llm_client(role="agentic")

        assert isinstance(client, DualProviderClient)
        assert not isinstance(client, HybridLLMRouter)

    def test_hot_rollback_true_to_false(self) -> None:
        """G3: invalidar caché + flag false retorna a legacy."""
        sync_patch, async_patch = _mock_gemini_backend()
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "test_openrouter_key_094"}):
            with sync_patch, async_patch, _patch_hybrid_flag(True):
                client_a = get_shared_llm_client(role="agentic")
        assert isinstance(client_a, HybridLLMRouter)

        # Simulación del rollback caliente: limpiar cache y flag.
        reset_shared_llm_clients()
        _invalidate_hybrid_flag_cache()

        sync_patch2, async_patch2 = _mock_gemini_backend()
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "test_openrouter_key_094"}):
            with sync_patch2, async_patch2, _patch_hybrid_flag(False):
                client_b = get_shared_llm_client(role="agentic")
        assert isinstance(client_b, DualProviderClient)
        assert not isinstance(client_b, HybridLLMRouter)

    @pytest.mark.asyncio
    async def test_async_factory_flag_true_returns_hybrid(self) -> None:
        """La fábrica async respeta el flag híbrido."""
        sync_patch, async_patch = _mock_gemini_backend()
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "test_openrouter_key_094"}):
            with sync_patch, async_patch, _patch_hybrid_flag(True):
                client = await get_shared_llm_client_async(role="agentic")
        assert isinstance(client, HybridLLMRouter)
