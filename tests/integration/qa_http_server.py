#!/usr/bin/env python3
"""Arnés HTTP de QA para Playwright/k6 (BOT-QA-HTTP-HARNESS-001).

Motivación: el bypass de modo pruebas fue erradicado (Incidente H-A · HA-2) y
el guard de catálogo es estricto. El job QA no tiene credenciales GCP (pool
dummy), por lo que un `uvicorn app.main:app` desnudo falla la hidratación
(stage=credentials_clients) y responde 503 a Playwright/k6. Este arnés arranca
la app REAL con dobles de borde equivalentes a `real_lifespan_client`:
catálogo dinámico de 60 ítems, message_buffer en memoria y commit-barrier
satisfecho. NO modifica código de producción ni debilita aserciones.

No es un test recolectable (nombre no `test_*.py`): no altera el denominador.
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> int:
    import uvicorn

    import app.main as main_module
    import app.routers.whatsapp as wa
    from app.main import app
    from app.services.message_buffer import MessageBuffer
    from tests.factories import install_dynamic_catalog

    # Catálogo dinámico de 60 ítems (umbral de producción) en el singleton real.
    install_dynamic_catalog(60)
    wa.settings.min_catalog_items = 60

    # Frontera de servicios: el handler usa el singleton real de catálogo y un
    # buffer en memoria; no se toca Firestore/Gemini/Meta.
    wa.message_buffer = MessageBuffer(debounce_seconds=5.0)
    wa.db = MagicMock(name="qa_db")
    wa.config_loader = MagicMock(name="qa_config_loader")

    async def _noop_ensure_services() -> None:
        return None

    async def _noop_message_background(msg_data, background_tasks) -> None:
        # El contrato HTTP (firma, guard de catálogo, WAMID dedup) se ejerce en
        # webhook_handler; el procesamiento downstream de IA/Firestore queda
        # fuera del alcance de estas pruebas de integración de red.
        return None

    wa._ensure_services = _noop_ensure_services
    wa._handle_message_background = _noop_message_background

    async def _ready_initialization(_app) -> None:
        _app.state.catalog_ready = False
        _app.state.genai_client_ready = True
        _app.state.genai_client_failed = False
        _app.state.readiness_phase = "ready"
        _app.state.hydration_failed = False
        _app.state.hydration_stage = "done"
        _app.state.hydration_attempts = 1
        _app.state.hydration_last_error_class = None
        _app.state.hydration_elapsed_s = 0.0
        _app.state.startup_terminal = False
        _app.state.memory_service_ready = True
        _app.state.catalog_ready = True

    main_module._run_deferred_initialization = _ready_initialization

    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
