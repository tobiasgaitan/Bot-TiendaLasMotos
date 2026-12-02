"""Pins de SSOT y guardrail de destino — BOT-INFRA-SERVICE-REGISTRY-149.

Pins obligatorios:
1. `deploy.sh` sin argumentos apunta a `bot-tiendalasmotos-beta`.
2. `DEPLOY_SERVICE=bot-tiendalasmotos` apunta a prod.
3. Aborta con mensaje explícito si el target tiene
   `goog-managed-by=cloudfunctions`.
4. Aborta si el target no está en `products.bot.environments.*.name`.
5. `infra/services.yaml` parsea y contiene los 4 servicios canónicos 2+2.

Los tests 1-4 usan stubs de `gcloud` y `uvx` en PATH: nunca tocan GCP.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEPLOY_SH = REPO_ROOT / "deploy.sh"
REGISTRY = REPO_ROOT / "infra" / "services.yaml"
HELPER = REPO_ROOT / "scripts" / "service_registry.py"

BOT_PROD = "bot-tiendalasmotos"
BOT_BETA = "bot-tiendalasmotos-beta"
WEB_PROD = "ssrtiendalasmotos"
WEB_BETA = "ssrtiendalasmotosbeta"

GUARD_MSG = (
    "🚫 [DEPLOY-GUARD] El servicio {service} no es un destino bot válido. "
    "Consulta infra/services.yaml."
)


def _write_executable(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)


def _run_deploy(
    tmp_path: Path,
    extra_env: dict[str, str] | None = None,
) -> tuple[subprocess.CompletedProcess[str], str]:
    """Ejecuta deploy.sh con `gcloud` y `uvx` falsos; devuelve salida y captura."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    capture = tmp_path / "capture.log"
    capture.write_text("", encoding="utf-8")

    _write_executable(
        bin_dir / "gcloud",
        f"""#!/usr/bin/env bash
echo "GCLOUD $*" >> "{capture}"
if [[ "$1" == "run" && "$2" == "services" && "$3" == "describe" ]]; then
  printf '%s\\n' "${{FAKE_MANAGED_BY:-}}"
  exit "${{FAKE_DESCRIBE_EXIT:-0}}"
fi
exit 0
""",
    )
    _write_executable(
        bin_dir / "uvx",
        f"""#!/usr/bin/env bash
echo "UVX $*" >> "{capture}"
exit 0
""",
    )

    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    env.update(extra_env or {})

    result = subprocess.run(
        ["bash", str(DEPLOY_SH)],
        cwd=REPO_ROOT,
        env=env,
        text=True,
        capture_output=True,
        timeout=30,
    )
    return result, capture.read_text(encoding="utf-8")


def _combined_output(result: subprocess.CompletedProcess[str]) -> str:
    return f"{result.stdout}\n{result.stderr}"


def _load_registry() -> dict:
    """Carga el SSOT con PyYAML si está disponible; si no, con `yq`.

    El `pytest` del sistema (Homebrew) no trae PyYAML. `yq` es la herramienta
    de aceptación del ticket, por lo que el test no depende del venv.
    """
    text = REGISTRY.read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore
    except ImportError:
        result = subprocess.run(
            ["yq", "eval", "-o=json", ".", str(REGISTRY)],
            cwd=REPO_ROOT,
            text=True,
            capture_output=True,
            timeout=30,
        )
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)

    return yaml.safe_load(text)


def _deployed_targets(calls: str) -> list[str]:
    targets: list[str] = []
    for line in calls.splitlines():
        if line.startswith("UVX ") and " run deploy " in line:
            targets.append(line.split(" run deploy ", 1)[1].split()[0])
    return targets


# ---------------------------------------------------------------------------
# Pin 1: default beta
# ---------------------------------------------------------------------------
def test_deploy_without_override_targets_beta(tmp_path: Path) -> None:
    result, calls = _run_deploy(tmp_path)

    assert result.returncode == 0, _combined_output(result)
    assert _deployed_targets(calls) == [BOT_BETA]
    assert f"🎯 Target service: {BOT_BETA}" in result.stdout


# ---------------------------------------------------------------------------
# Pin 2: override explícito a prod
# ---------------------------------------------------------------------------
def test_deploy_override_targets_prod(tmp_path: Path) -> None:
    result, calls = _run_deploy(tmp_path, {"DEPLOY_SERVICE": BOT_PROD})

    assert result.returncode == 0, _combined_output(result)
    assert _deployed_targets(calls) == [BOT_PROD]
    assert f"🎯 Target service: {BOT_PROD}" in result.stdout


# ---------------------------------------------------------------------------
# Pin 3: label runtime cloudfunctions → abort
# ---------------------------------------------------------------------------
def test_deploy_aborts_when_target_is_managed_by_cloudfunctions(
    tmp_path: Path,
) -> None:
    result, calls = _run_deploy(
        tmp_path,
        {"DEPLOY_SERVICE": BOT_BETA, "FAKE_MANAGED_BY": "cloudfunctions"},
    )

    assert result.returncode != 0
    assert GUARD_MSG.format(service=BOT_BETA) in _combined_output(result)
    assert _deployed_targets(calls) == []
    # El chequeo runtime ocurre después de autenticar; lo importante es que
    # nunca se llega a uvx.
    assert "GCLOUD run services describe" in calls


# ---------------------------------------------------------------------------
# Pin 4: target web fuera del registry bot → abort (regresión del incidente)
# ---------------------------------------------------------------------------
def test_deploy_aborts_when_target_is_not_a_bot_service(tmp_path: Path) -> None:
    result, calls = _run_deploy(tmp_path, {"DEPLOY_SERVICE": WEB_PROD})

    assert result.returncode != 0
    assert GUARD_MSG.format(service=WEB_PROD) in _combined_output(result)
    assert _deployed_targets(calls) == []
    # El guard offline aborta antes de auth/deploy.
    assert "GCLOUD auth activate-service-account" not in calls


def test_deploy_aborts_when_runtime_label_check_fails(tmp_path: Path) -> None:
    result, calls = _run_deploy(
        tmp_path,
        {"DEPLOY_SERVICE": BOT_BETA, "FAKE_DESCRIBE_EXIT": "1"},
    )

    assert result.returncode != 0
    assert "🚫 [DEPLOY-GUARD] No se pudo verificar" in _combined_output(result)
    assert _deployed_targets(calls) == []


# ---------------------------------------------------------------------------
# Pin 5: registry 2+2 canónico
# ---------------------------------------------------------------------------
def test_registry_parses_and_contains_canonical_2plus2() -> None:
    data = _load_registry()

    assert data["version"] == 1
    assert data["project"] == "tiendalasmotos"
    assert data["region"] == "us-central1"

    bot_envs = data["products"]["bot"]["environments"]
    assert {env["name"] for env in bot_envs.values()} == {BOT_PROD, BOT_BETA}
    assert {env["resource"] for env in bot_envs.values()} == {"cloud-run"}

    web_envs = data["products"]["web"]["environments"]
    assert {env["name"] for env in web_envs.values()} == {WEB_PROD, WEB_BETA}
    assert {env["resource"] for env in web_envs.values()} == {
        "cloud-function-gen2"
    }
    assert data["products"]["web"]["managed_by"] == "firebase-frameworks"
    assert web_envs["prod"]["domain"] == "tiendalasmotos.com"


# ---------------------------------------------------------------------------
# Helper del guardrail: funciona sin PyYAML (python3 del operador)
# ---------------------------------------------------------------------------
def _load_helper_module():
    spec = importlib.util.spec_from_file_location(
        "service_registry_149", HELPER
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_helper_fallback_parser_matches_registry() -> None:
    module = _load_helper_module()
    names = module._bot_names_without_yaml(
        REGISTRY.read_text(encoding="utf-8")
    )

    assert names == [BOT_PROD, BOT_BETA]


def test_helper_cli_bot_names() -> None:
    result = subprocess.run(
        [sys.executable, str(HELPER), "bot-names"],
        cwd=REPO_ROOT,
        text=True,
        capture_output=True,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [BOT_PROD, BOT_BETA]
