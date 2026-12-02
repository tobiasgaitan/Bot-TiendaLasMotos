#!/usr/bin/env python3
"""Helper del SSOT `infra/services.yaml` — BOT-INFRA-SERVICE-REGISTRY-149.

Uso:
    python3 scripts/service_registry.py bot-names
    python3 scripts/service_registry.py is-bot <service>

No requiere dependencias externas: usa PyYAML si está disponible y, si no,
un parser mínimo del subconjunto YAML que usa el registry. El guardrail de
`deploy.sh` depende de este script, por lo que debe funcionar con el `python3`
del operador (sin venv).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent
REGISTRY_PATH = REPO_ROOT / "infra" / "services.yaml"


def _read_registry() -> str:
    try:
        return REGISTRY_PATH.read_text(encoding="utf-8")
    except OSError as exc:
        print(
            f"🚫 [DEPLOY-GUARD] No se pudo leer {REGISTRY_PATH}: {exc}",
            file=sys.stderr,
        )
        raise SystemExit(2) from exc


def _bot_names_without_yaml(text: str) -> list[str]:
    """Parser mínimo para `products.bot.environments.*.name`.

    Solo entiende el subconjunto YAML del registry (claves anidadas por
    indentación y valores escalares). Si el registry cambia de forma, el test
    de pins lo detecta antes de llegar a producción.
    """
    names: list[str] = []
    in_products = False
    in_bot = False
    in_environments = False

    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].rstrip()
        if not line.strip():
            continue

        indent = len(line) - len(line.lstrip(" "))
        token = line.strip()

        if indent == 0:
            in_products = token == "products:"
            in_bot = False
            in_environments = False
            continue

        if in_products and indent == 2:
            in_bot = token == "bot:"
            in_environments = False
            continue

        if in_bot and indent == 4 and token == "environments:":
            in_environments = True
            continue

        if not in_environments:
            continue

        if indent <= 4:
            in_environments = False
            continue

        if token.startswith("name:"):
            value = token.split(":", 1)[1].strip().strip("'\"")
            if value:
                names.append(value)

    return names


def bot_names() -> list[str]:
    text = _read_registry()
    try:
        import yaml  # type: ignore
    except ImportError:
        return _bot_names_without_yaml(text)

    data = yaml.safe_load(text) or {}
    environments = (
        data.get("products", {}).get("bot", {}).get("environments", {}) or {}
    )
    return [
        str(env["name"])
        for env in environments.values()
        if isinstance(env, dict) and env.get("name")
    ]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("bot-names", help="Imprime los nombres bot canónicos")
    is_bot = subparsers.add_parser("is-bot", help="Valida un nombre contra products.bot")
    is_bot.add_argument("name")

    args = parser.parse_args(argv)
    names = bot_names()

    if args.command == "bot-names":
        for name in names:
            print(name)
        return 0

    return 0 if args.name in names else 1


if __name__ == "__main__":
    raise SystemExit(main())
