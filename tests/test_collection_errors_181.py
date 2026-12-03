"""
[BOT-BUILD-COLLECTION-ERRORS-181] Pines de colección en checkout limpio.

Síntoma reportado: `pytest -q` no podía recolectar
`tests/test_run_matriz_hybrid_probe.py` ni
`tests/test_audio_vision_hardening_018.py`.

Causa raíz verificada: ambos módulos importan `app.*` en cabecera, lo que
instancia `app.core.config.Settings()` durante la COLECCIÓN. `Settings` valida
4 credenciales y lanza `RuntimeError` si faltan. Los fixtures autouse de
`tests/conftest.py` (`mock_env_vars`) corren después del import, así que en un
checkout sin `.env` la colección abortaba antes de recolectar un solo test.

El `SyntaxError` por `from __future__ import annotations` no se reproduce en
HEAD: el import ya vive en la primera posición legal (después del docstring).
Se deja un pin estructural para que no se reintroduzca.

Estos pines NO tocan `app/`: fijan la semilla de entorno del arnés y el orden
del `__future__` en el archivo señalado.
"""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent

REPORTED_FILES = (
    "tests/test_run_matriz_hybrid_probe.py",
    "tests/test_audio_vision_hardening_018.py",
)

PROBE_FILE = REPO_ROOT / "tests" / "test_run_matriz_hybrid_probe.py"

CRITICAL_ENV_KEYS = (
    "WHATSAPP_TOKEN",
    "PHONE_NUMBER_ID",
    "ADMIN_API_KEY",
    "WEBHOOK_VERIFY_TOKEN",
    "WHATSAPP_APP_SECRET",
    "GOOGLE_APPLICATION_CREDENTIALS",
)


def _clean_env() -> dict:
    """Entorno mínimo sin credenciales: simula un checkout sin `.env`."""
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", ""),
        "PYTHONPATH": str(REPO_ROOT),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    tmpdir = os.environ.get("TMPDIR")
    if tmpdir:
        env["TMPDIR"] = tmpdir
    return env


def _run(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        args,
        cwd=str(cwd),
        env=_clean_env(),
        capture_output=True,
        text=True,
        timeout=180,
    )


def test_run_matriz_hybrid_probe_future_import_precedes_other_imports():
    """`from __future__` debe ser el primer import (después del docstring)."""
    tree = ast.parse(PROBE_FILE.read_text(encoding="utf-8"))

    imports = [
        node
        for node in tree.body
        if isinstance(node, (ast.Import, ast.ImportFrom))
    ]
    assert imports, f"{PROBE_FILE} no tiene imports"

    first = imports[0]
    assert isinstance(first, ast.ImportFrom), (
        f"El primer import de {PROBE_FILE.name} es {type(first).__name__}; "
        "`from __future__ import annotations` debe ir primero."
    )
    assert first.module == "__future__", (
        f"El primer import de {PROBE_FILE.name} es {first.module!r}; "
        "debe ser `__future__`."
    )
    assert {alias.name for alias in first.names} >= {"annotations"}


def test_conftest_seeds_critical_env_without_dotenv(tmp_path):
    """Importar `tests.conftest` sin `.env` debe dejar las credenciales listas.

    Corre desde `tmp_path` para que `load_dotenv()` no encuentre el `.env` del
    repo: ese es exactamente el escenario del checkout limpio.
    """
    script = (
        "import os, json, tests.conftest\n"
        f"keys = {list(CRITICAL_ENV_KEYS)!r}\n"
        "print(json.dumps({k: bool(os.environ.get(k)) for k in keys}))\n"
    )

    proc = _run([sys.executable, "-c", script], cwd=tmp_path)

    assert proc.returncode == 0, (
        f"Importar tests.conftest falló en entorno limpio:\n"
        f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )

    import json

    seeded = json.loads(proc.stdout.strip().splitlines()[-1])
    missing = [key for key, present in seeded.items() if not present]
    assert not missing, f"Credenciales sin semilla en colección limpia: {missing}"


def test_reported_files_collect_in_clean_env(tmp_path):
    """Los 2 archivos del ticket deben recolectar sin `.env` ni credenciales."""
    args = [
        sys.executable,
        "-m",
        "pytest",
        "--collect-only",
        "-q",
        "-p",
        "no:cacheprovider",
        *[str(REPO_ROOT / rel) for rel in REPORTED_FILES],
    ]

    proc = _run(args, cwd=tmp_path)

    assert proc.returncode == 0, (
        "La colección en entorno limpio falló "
        f"(rc={proc.returncode}):\n"
        f"STDOUT:\n{proc.stdout[-4000:]}\nSTDERR:\n{proc.stderr[-4000:]}"
    )
    # rc=0 descarta errores de colección; el conteo confirma que sí recolectó.
    assert "tests collected" in proc.stdout, (
        f"pytest no reportó tests recolectados:\n{proc.stdout[-4000:]}"
    )


@pytest.mark.parametrize("rel_path", REPORTED_FILES)
def test_reported_files_are_tracked(rel_path):
    """Un checkout limpio solo ve archivos versionados: ambos deben estarlo."""
    proc = _run(["git", "ls-files", "--error-unmatch", rel_path], cwd=REPO_ROOT)

    assert proc.returncode == 0, f"{rel_path} no está versionado en git"
