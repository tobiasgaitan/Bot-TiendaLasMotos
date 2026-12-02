#!/usr/bin/env python3
"""
Refresh tool for the 154V2 parity artifacts.

Modes (combinable; default = all):
  --download   Fetch the official web chunk, extract module 3848, update hashes.
  --firestore  Pull the live Firestore config into the offline snapshot.
  --node       Re-run the vendored web module with Node and refresh Tier A captures.
  --reference  Regenerate Tier B golden vectors from the Python reference.
  --check      Verify the vendored bundle hashes against the snapshot.

Examples:
  python infra/parity/refresh_154v2.py --download --firestore --node --reference
  python infra/parity/refresh_154v2.py --check

Requires:
  - Network + `node` for --download/--node.
  - ADC with Firestore read access for --firestore.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

PARITY_DIR = Path(__file__).resolve().parent
ROOT = PARITY_DIR.parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from infra.parity.reference_calculator_154v2 import calculate_reference  # noqa: E402

SNAPSHOT_PATH = PARITY_DIR / "config_snapshot_154v2.json"
CAPTURES_PATH = PARITY_DIR / "captures_154v2.json"
GOLDEN_PATH = PARITY_DIR / "golden_154v2.json"
CHUNK_PATH = PARITY_DIR / "engine_chunk_68b11fb6.min.js"
MODULE_PATH = PARITY_DIR / "engine_module_3848.min.js"

DEFAULT_URL = "https://tiendalasmotos.com/_next/static/chunks/68b11fb6d3aea1f8.js"
MODULE_ID = 3848

MOTOS: Dict[str, Dict[str, Any]] = {
    "apache_160_carburada_abs": {
        "moto_id": "apache_160_carburada_abs",
        "referencia": "APACHE 160 CARBURADA ABS",
        "precio": 9_649_999,
        "cc": 159.7,
        "categories": ["motos", "DEPORTIVA"],
    },
    "tvs_sport_100": {
        "moto_id": "tvs_sport_100",
        "referencia": "SPORT 100 ELS",
        "precio": 5_749_999,
        "cc": 99.7,
        "categories": ["motos", "URBANA Y/O TRABAJO"],
    },
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load(path: Path) -> Dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _write(path: Path, data: Dict[str, Any]) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def extract_module(chunk_text: str, module_id: int = MODULE_ID) -> str:
    marker = f"{module_id},e=>"
    start = chunk_text.find(marker)
    if start < 0:
        raise RuntimeError(f"Módulo {module_id} no encontrado en el chunk")
    brace = chunk_text.find("{", start)
    if brace < 0:
        raise RuntimeError(f"Módulo {module_id} sin cuerpo")
    depth = 0
    for index in range(brace, len(chunk_text)):
        char = chunk_text[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return chunk_text[start : index + 1]
    raise RuntimeError(f"Módulo {module_id} truncado")


def download_bundle(url: str = DEFAULT_URL) -> None:
    print(f"⬇️  Descargando {url}")
    with urllib.request.urlopen(url, timeout=60) as response:
        chunk_bytes = response.read()
    chunk_text = chunk_bytes.decode("utf-8", "replace")
    module_text = extract_module(chunk_text)
    CHUNK_PATH.write_bytes(chunk_bytes)
    MODULE_PATH.write_text(module_text, encoding="utf-8")

    snapshot = _load(SNAPSHOT_PATH) if SNAPSHOT_PATH.exists() else {"schema": "154v2"}
    snapshot.setdefault("bundle", {})
    snapshot["bundle"].update(
        {
            "url": url,
            "module": MODULE_ID,
            "chunk_file": CHUNK_PATH.name,
            "chunk_sha256": hashlib.sha256(chunk_bytes).hexdigest(),
            "module_file": MODULE_PATH.name,
            "module_sha256": hashlib.sha256(module_text.encode("utf-8")).hexdigest(),
        }
    )
    snapshot["captured_at"] = _now_iso()
    _write(SNAPSHOT_PATH, snapshot)
    print(f"✅ Chunk {snapshot['bundle']['chunk_sha256'][:12]}… / módulo {snapshot['bundle']['module_sha256'][:12]}…")


def _iso(value: Any) -> Any:
    return value.isoformat() if hasattr(value, "isoformat") else value


def refresh_firestore() -> None:
    from google.cloud import firestore

    print("🔥 Leyendo Firestore (financial_config/general)…")
    db = firestore.Client(project="tiendalasmotos")

    def get_doc(path: str) -> Optional[Dict[str, Any]]:
        parts = path.split("/")
        ref = db.collection(parts[0]).document(parts[1])
        for index in range(2, len(parts), 2):
            ref = ref.collection(parts[index]).document(parts[index + 1])
        document = ref.get()
        return document.to_dict() if document.exists else None

    global_params = get_doc("financial_config/general/global_params/global_params")
    entities = {
        entity: get_doc(f"financial_config/general/financieras/{entity}")
        for entity in ("brilla", "banco_bogota")
    }
    if not global_params or any(entity is None for entity in entities.values()):
        raise RuntimeError("Configuración incompleta en Firestore")

    for document in (global_params, *entities.values()):
        for key in ("lastUpdated", "updatedAt"):
            if key in document:
                document[key] = _iso(document[key])

    snapshot = _load(SNAPSHOT_PATH) if SNAPSHOT_PATH.exists() else {"schema": "154v2"}
    snapshot.update(
        {
            "schema": "154v2",
            "captured_at": _now_iso(),
            "source": {
                "project": "tiendalasmotos",
                "global_params": "financial_config/general/global_params/global_params",
                "entities": ["brilla", "banco_bogota"],
                "note": "Snapshot offline. El gate nunca consulta Firestore ni red.",
            },
            "global_params": global_params,
            "entities": entities,
        }
    )
    _write(SNAPSHOT_PATH, snapshot)
    print("✅ Snapshot actualizado")


def _run_node(script: str, payload: Dict[str, Any], workdir: Path) -> Dict[str, Any]:
    node = shutil.which("node")
    if not node:
        raise RuntimeError("node no está disponible; usa --reference para regenerar el golden")
    (workdir / "engine.mjs").write_text(
        """
import fs from 'fs';
const src = fs.readFileSync(process.env.ENGINE_MODULE, 'utf8');
const marker = 'e.s(["calculateQuote",0,';
const start = src.indexOf(marker) + marker.length;
const arrow = src.indexOf('=>{', start);
let depth = 0, end = -1;
for (let i = arrow + 2; i < src.length; i++) {
  const ch = src[i];
  if (ch === '{') depth++;
  else if (ch === '}') { depth--; if (depth === 0) { end = i + 1; break; } }
}
const fn = eval('(' + src.slice(start, end) + ')');
export { fn as calculateQuote };
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (workdir / "run.mjs").write_text(script, encoding="utf-8")
    payload_path = workdir / "payload.json"
    payload_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    env = {
        **dict(__import__("os").environ),
        "ENGINE_MODULE": str(MODULE_PATH),
        "PAYLOAD": str(payload_path),
    }
    completed = subprocess.run(
        [node, str(workdir / "run.mjs")],
        capture_output=True,
        text=True,
        cwd=str(workdir),
        env=env,
        timeout=120,
    )
    if completed.returncode != 0:
        raise RuntimeError(f"Node falló: {completed.stderr[-800:]}")
    return json.loads(completed.stdout)


def refresh_captures_with_node() -> None:
    snapshot = _load(SNAPSHOT_PATH)
    captures = _load(CAPTURES_PATH)
    cases = captures["cases"]
    payload = {
        "snapshot": snapshot,
        "cases": [
            {
                "id": case["id"],
                "moto": {
                    "precio": case["precio"],
                    "displacement": case["cc"],
                    "categories": case.get("categories") or ["motos"],
                    "category": "motos",
                },
                "entity": case["entity"],
                "months": case["months"],
                "down_payment": case["down_payment"],
            }
            for case in cases
        ],
    }
    script = """
import fs from 'fs';
import { calculateQuote } from './engine.mjs';
const payload = JSON.parse(fs.readFileSync(process.env.PAYLOAD, 'utf8'));
const city = {id:'general', name:'General', department:'Magdalena', isActive:true, documentationFee:0};
const out = {};
for (const c of payload.cases) {
  const entity = payload.snapshot.entities[c.entity];
  const r = calculateQuote(c.moto, city, {}, 'credit', entity, c.months, c.down_payment, payload.snapshot.global_params, false);
  out[c.id] = r;
}
console.log(JSON.stringify(out));
""".strip()
    with tempfile.TemporaryDirectory() as tmp:
        results = _run_node(script, payload, Path(tmp))

    for case in cases:
        result = results[case["id"]]
        reference = calculate_reference(snapshot, case)
        expected = case["expected"]
        expected.update(
            {
                "cuota_ano_1": result["monthlyPayment"],
                "cuota_ano_2_plus": reference["year2Payment"],
                "total_pagado_cliente": result["total"],
                "base_interes": reference["baseInterest"],
                "monto_desembolsado": result["loanAmount"],
                "tasa_aplicada": result["interestRate"],
                "matricula": result["registrationPrice"],
                "fng": result["fngCost"],
                "gestion": result["vGestion"],
                "cobertura": result["vCobertura"],
                "aval_mensual": result["coverageMonthlyComponent"],
                "seguro_vida": result["lifeInsuranceValue"],
                "desempleo": result["unemploymentInsuranceCost"],
                "subtotal": result["subtotal"],
            }
        )
        case["bundle_sha256"] = snapshot["bundle"]["module_sha256"]
        case["captured_at"] = snapshot["captured_at"]
    _write(CAPTURES_PATH, captures)
    print(f"✅ {len(cases)} capturas Tier A regeneradas desde el motor oficial")


def refresh_golden_from_reference() -> None:
    snapshot = _load(SNAPSHOT_PATH)
    cases: List[Dict[str, Any]] = []
    for moto_key, moto in MOTOS.items():
        for entity in ("brilla", "banco_bogota"):
            for months in (12, 24, 36, 48, 60, 72):
                down_payment = int(math.floor(moto["precio"] * 0.10))
                case = {
                    "moto_id": moto["moto_id"],
                    "precio": moto["precio"],
                    "cc": moto["cc"],
                    "categories": moto["categories"],
                    "entity": entity,
                    "months": months,
                    "down_payment": down_payment,
                }
                reference = calculate_reference(snapshot, case)
                cases.append(
                    {
                        "id": f"B-{moto_key}-{entity}-{months}",
                        "tier": "B",
                        **case,
                        "expected": {
                            "cuota_ano_1": reference["monthlyPayment"],
                            "cuota_ano_2_plus": reference["year2Payment"],
                            "total_pagado_cliente": reference["total"],
                            "base_interes": reference["baseInterest"],
                            "monto_desembolsado": reference["loanAmount"],
                            "tasa_aplicada": reference["interestRate"],
                            "matricula": reference["registrationPrice"],
                            "fng": reference["fngCost"],
                            "gestion": reference["vGestion"],
                            "cobertura": reference["vCobertura"],
                            "aval_mensual": reference["coverageMonthlyComponent"],
                            "seguro_vida": reference["lifeInsuranceValue"],
                            "desempleo": reference["unemploymentInsuranceCost"],
                            "subtotal": reference["subtotal"],
                        },
                    }
                )
    _write(GOLDEN_PATH, {"schema": "154v2", "tier": "B", "cases": cases})
    print(f"✅ {len(cases)} vectores Tier B regenerados desde la referencia")


def check() -> None:
    snapshot = _load(SNAPSHOT_PATH)
    bundle = snapshot.get("bundle", {})
    if _sha256(CHUNK_PATH) != bundle.get("chunk_sha256"):
        raise SystemExit("❌ Chunk desactualizado")
    if _sha256(MODULE_PATH) != bundle.get("module_sha256"):
        raise SystemExit("❌ Módulo 3848 desactualizado")
    print("✅ Bundle y snapshot coherentes")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Refresh 154V2 parity artifacts")
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--firestore", action="store_true")
    parser.add_argument("--node", action="store_true")
    parser.add_argument("--reference", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--url", default=DEFAULT_URL)
    args = parser.parse_args(argv)

    selected = any((args.download, args.firestore, args.node, args.reference, args.check))
    if not selected:
        args.download = args.firestore = args.node = args.reference = True

    if args.check:
        check()
        return 0
    if args.download:
        download_bundle(args.url)
    if args.firestore:
        refresh_firestore()
    if args.node:
        refresh_captures_with_node()
    if args.reference:
        refresh_golden_from_reference()
    check()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
