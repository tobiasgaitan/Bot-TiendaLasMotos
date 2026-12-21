"""Pins aditivos para el gate ledger C5 (BOT-BUILD-DOC-LEDGER-SYNC-GATE-001).

Deterministas, sin red, sin sleeps. Reusa contenidos literales estilo
``_write_fixture`` de ``tests/test_f5_doc_sync.py``.
"""

from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path

import pytest

MODULE_PATH = (
    Path(__file__).resolve().parents[1] / ".opencode" / "scripts" / "f5_doc_sync.py"
)
spec = importlib.util.spec_from_file_location("f5_doc_sync", MODULE_PATH)
assert spec and spec.loader
f5 = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = f5
spec.loader.exec_module(f5)

DENOMINATOR = "978 (973 tests/ + 5 scripts/)"
DOC = """# Doc (v10.1.0)   Versión:  v10.1.0 (OLD-B)   Estado:  PRODUCTION READY / GCP LIVE (Beta) — v10.1.0 PUSH 2026-01-01 · Coherence Score:  1.000 (978/978)

🚀   Últimos Hitos Consolidados (Línea de Producción)
2. **OLD-B (v10.1.0): Viejo B** [Evidencia B. Certificación: 978/978 PASSED; Score 1.000.]
1. **OLD-A (v10.0.0): Viejo A** [Evidencia A. Certificación: 978/978 PASSED; Score 1.000.]

📊   Matriz Histórica de Cambios y Estabilidad (v10.47.5 a v10.72.0)
| Versión / Ticket | Componente Afectado | Descripción |
|---|---|---|
| OLD-B (v10.1.0) | `b.py` | Viejo B |
| OLD-A (v10.0.0) | `a.py` | Viejo A |

📐   Gobernanza de Métricas de Coherencia (M4-003)
Cifras canónicas (M4-003, vigente post-v10.1.0): **978 recolectados = 973 tests/ + 5 scripts/**.
"""

STATE = """# Estado del Proyecto - Bot-TiendaLasMotos

Versión: v10.1.0 | Hito: OLD-B — viejo B | Coherence Score: 1.000 (978/978 PASSED)

### Current Position
**Phase:** OLD-B (v10.1.0) — viejo B.
- **Evidencia:** evidencia vieja.
**Status:** CERTIFICADO.
**Previous:** OLD-A (v10.0.0) — viejo A.
**Current:** OLD-B (v10.1.0) — viejo B.
**Next:** nada.

### Tooling local
- `graphify` intacto.

*Last updated: 2026-01-01*
"""

ROADMAP = """# Roadmap - Bot-TiendaLasMotos

## Tasks Completadas (v10.47.5+)
- [x] **OLD-B (v10.1.0): Viejo B** [evidencia vieja.]
- [x] **OLD-A (v10.0.0): Viejo A** [evidencia vieja.]

*Last updated: 2026-01-01*
"""


def _write_fixture(tmp_path: Path, doc: str = DOC, state: str = STATE, roadmap: str = ROADMAP):
    (tmp_path / "docs").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".planning").mkdir(parents=True, exist_ok=True)
    (tmp_path / "docs" / "DOCUMENTO_MAESTRO.md").write_text(doc, encoding="utf-8")
    (tmp_path / ".planning" / "STATE.md").write_text(state, encoding="utf-8")
    (tmp_path / ".planning" / "ROADMAP.md").write_text(roadmap, encoding="utf-8")
    return f5.RepoPaths.from_root(tmp_path)


def _commit(ticket: str = "NEW-TICKET") -> f5.CommitInfo:
    return f5.CommitInfo(
        sha="a" * 40,
        ticket=ticket,
        title="Nuevo hito certificado",
        evidence="evidencia nueva.",
        components="`app/services/x.py`, `tests/test_x.py`",
    )


def _metrics(passed: int = 978, failed: int = 0, skipped: int = 0, score: str = "1.000"):
    return f5.EvalMetrics(passed=passed, failed=failed, skipped=skipped, score=score)


def _state_min(ledger_lines: str) -> str:
    return (
        "# S\n\n### Colaterales abiertos\n"
        + ledger_lines
        + "\n### Hallazgos descartados\n- nada.\n"
    )


def test_ledger_gate_noop_sin_seccion_ledger() -> None:
    state = "# Estado\n\n### Current Position\n**Phase:** X (v1.0.0).\n"
    doc = "# D\n\nSin ventana.\n"
    roadmap = "# R\n\nSin ventana.\n"
    report = f5.validate_ledger_sync(doc, state, roadmap)
    assert report.active is False
    assert report.failed is False
    assert report.lines == ["Ledger C5: no detectado (gate inactivo)"]


def test_ledger_gate_dominio_por_ventana_declarada() -> None:
    state = _state_min(
        "- **C5-228 (MEDIUM, ABIERTO):** a.\n"
        "- **C5-229 (MEDIUM, ABIERTO):** b.\n"
        "- **C5-230 (MEDIUM, ABIERTO):** c.\n"
        "- **C5-231 (MEDIUM, ABIERTO):** d."
    )
    doc = (
        "# D\n\n### C5 nuevos (230–240)\n"
        "- **C5-230 (MEDIUM, ABIERTO):** c.\n"
        "- **C5-231 (MEDIUM, ABIERTO):** d.\n"
    )
    roadmap = (
        "# R\n\n### C5 nuevos (230–240)\n"
        "- **C5-230:** c.\n"
        "- **C5-231:** d.\n"
    )
    report = f5.validate_ledger_sync(doc, state, roadmap)
    assert report.threshold == 230
    assert report.governed == [230, 231]
    assert report.failed is False


def test_ledger_gate_bloquea_id_fuera_de_ventana_sobre_frontier() -> None:
    state = _state_min("- **C5-250 (MEDIUM, ABIERTO):** fuera.\n")
    doc = "# D\n\n### C5 nuevos (230–240)\n- **C5-230 (MEDIUM, ABIERTO):** a.\n"
    roadmap = "# R\n\n### C5 nuevos (230–240)\n- **C5-230:** a.\n"
    report = f5.validate_ledger_sync(doc, state, roadmap)
    assert report.threshold == 230
    assert report.governed == [250]
    assert report.failed is True
    assert report.missing_ids == [250]


def test_ledger_gate_bloquea_hueco_dentro_de_frontier() -> None:
    state = _state_min(
        "- **C5-249 (MEDIUM, ABIERTO):** a.\n"
        "- **C5-250 (LOW, ABIERTO):** b.\n"
        "- **C5-251 (LOW, ABIERTO):** c.\n"
        "- **C5-252 (MEDIUM, ABIERTO):** d."
    )
    doc = (
        "# D\n\n### C5 nuevos (228–248)\n"
        "- **C5-228 (HIGH, CERRADO):** x.\n"
        "\n### C5 nuevos (253–264)\n"
        "- **C5-253 (LOW):** y.\n"
    )
    roadmap = (
        "# R\n\n### C5 nuevos (253–264)\n"
        "- **C5-253:** y.\n"
    )
    report = f5.validate_ledger_sync(doc, state, roadmap)
    assert report.threshold == 228
    assert report.governed == [249, 250, 251, 252]
    assert report.failed is True
    assert report.missing_ids == [249, 250, 251, 252]
    text = "\n".join(report.lines)
    assert "LEDGER-C5 DESYNC: 4 colateral(es)" in text


def test_ledger_gate_acepta_formatos_heterogeneos() -> None:
    state = _state_min(
        "- **C5-230 (MEDIUM, ABIERTO):** id en bold con parentesis dentro del bold.\n"
        "- **C5-231** (MEDIUM, ABIERTO): id antes del parentesis.\n"
        "- **C5-232 / C5-233 (MEDIUM, ABIERTO):** doble id en una linea.\n"
        "- ~~**C5-234 (MEDIUM, ABIERTO):** tachado excluido.~~\n"
        "- **H-99 (LOW):** bullet sin C5 en encabezado; prosa sin token.\n"
        "- **C5-235 (LOW, parked):** parked variant."
    )
    doc = (
        "# D\n\n### C5 nuevos (230–240)\n"
        "- **C5-230 (MEDIUM, ABIERTO):** x.\n"
        "- **C5-231** (MEDIUM, ABIERTO): y.\n"
        "- **C5-232 / C5-233 (MEDIUM, ABIERTO):** z.\n"
        "- **C5-235 (LOW, DIFERIDO):** p.\n"
    )
    roadmap = (
        "# R\n\n### C5 nuevos (230–240)\n"
        "- **C5-230:** a.\n"
        "- **C5-231:** b.\n"
        "- **C5-232:** c.\n"
        "- **C5-233:** d.\n"
        "- **C5-235:** e.\n"
    )
    report = f5.validate_ledger_sync(doc, state, roadmap)
    assert report.governed == [230, 231, 232, 233, 235]
    assert report.failed is False
    assert 234 not in report.governed


def test_ledger_gate_tachado_excluido_del_dominio() -> None:
    state = _state_min("- ~~**C5-230 (MEDIUM, ABIERTO):** tachado.~~\n")
    doc = "# D\n\n### C5 nuevos (230–240)\n"
    roadmap = "# R\n\n### C5 nuevos (230–240)\n"
    report = f5.validate_ledger_sync(doc, state, roadmap)
    # Sin ids numericos no tachados: gate inactivo, sin bloqueo.
    assert report.active is False
    assert report.failed is False
    assert report.governed == []


def test_ledger_gate_bloquea_conflicto_de_estado() -> None:
    state = _state_min("- **C5-230 (MEDIUM, ABIERTO):** a.")
    doc = (
        "# D\n\n### C5 nuevos (230–240)\n"
        "- **C5-230 (MEDIUM, CERRADO):** a.\n"
    )
    roadmap = "# R\n\n### C5 nuevos (230–240)\n- **C5-230:** a.\n"
    report = f5.validate_ledger_sync(doc, state, roadmap)
    assert report.failed is True
    text = "\n".join(report.lines)
    assert "LEDGER-C5 DESYNC" in text
    assert "difiere" in text


def test_ledger_gate_aviso_si_solo_un_doc_declara_estado() -> None:
    state = _state_min("- **C5-230 (MEDIUM, ABIERTO):** a.")
    doc = "# D\n\n### C5 nuevos (230–240)\n- **C5-230 (LOW):** a.\n"
    roadmap = "# R\n\n### C5 nuevos (230–240)\n- **C5-230:** a.\n"
    report = f5.validate_ledger_sync(doc, state, roadmap)
    assert report.failed is False
    assert any("solo STATE" in w for w in report.warnings)
    text = "\n".join(report.lines)
    assert "Ledger C5:" in text


def test_ledger_gate_roadmap_solo_exigido_no_cerrados() -> None:
    state = _state_min(
        "- **C5-230 (MEDIUM, CERRADO):** a.\n"
        "- **C5-231 (MEDIUM, ABIERTO):** b."
    )
    doc = (
        "# D\n\n### C5 nuevos (230–240)\n"
        "- **C5-230 (MEDIUM, CERRADO):** a.\n"
        "- **C5-231 (MEDIUM, ABIERTO):** b.\n"
    )
    roadmap = "# R\n\n### C5 nuevos (230–240)\n- **C5-231:** b.\n"
    report = f5.validate_ledger_sync(doc, state, roadmap)
    assert report.governed == [230, 231]
    assert report.failed is False


def test_ledger_gate_falla_cerrado_sin_ventana_declarada() -> None:
    state = _state_min("- **C5-230 (MEDIUM, ABIERTO):** a.")
    doc = "# D\n\nSin ventana.\n"
    roadmap = "# R\n\nSin ventana.\n"
    report = f5.validate_ledger_sync(doc, state, roadmap)
    assert report.failed is True
    text = "\n".join(report.lines)
    assert "no hay ventana declarada" in text


def test_ledger_gate_ventana_sospechosa_falla_cerrado() -> None:
    # A < 200
    state_a = _state_min("- **C5-230 (MEDIUM, ABIERTO):** a.")
    doc_a = "# D\n\n### C5 nuevos (100–240)\n- **C5-230 (MEDIUM, ABIERTO):** a.\n"
    roadmap_a = "# R\n\n### C5 nuevos (100–240)\n- **C5-230:** a.\n"
    report_a = f5.validate_ledger_sync(doc_a, state_a, roadmap_a)
    assert report_a.failed is True
    assert "LEDGER-C5 WINDOW-SUSPECT" in "\n".join(report_a.lines)
    # A > B
    state_b = _state_min("- **C5-230 (MEDIUM, ABIERTO):** a.")
    doc_b = "# D\n\n### C5 nuevos (240–230)\n- **C5-230 (MEDIUM, ABIERTO):** a.\n"
    roadmap_b = "# R\n\n### C5 nuevos (240–230)\n- **C5-230:** a.\n"
    report_b = f5.validate_ledger_sync(doc_b, state_b, roadmap_b)
    assert report_b.failed is True
    assert "LEDGER-C5 WINDOW-SUSPECT" in "\n".join(report_b.lines)
    # Dominio > 80
    many = "\n".join(
        f"- **C5-{nid} (MEDIUM, ABIERTO):** x." for nid in range(230, 311)
    )
    state_c = _state_min(many)
    doc_c = "# D\n\n### C5 nuevos (230–999)\n"
    roadmap_c = "# R\n\n### C5 nuevos (230–999)\n"
    report_c = f5.validate_ledger_sync(doc_c, state_c, roadmap_c)
    assert report_c.failed is True
    text_c = "\n".join(report_c.lines)
    assert "LEDGER-C5 WINDOW-SUSPECT" in text_c
    assert "Dominio:" in text_c
    assert "Ledger C5:" in text_c


def test_check_devuelve_2_en_ledger_desync(tmp_path: Path, capsys) -> None:
    doc_extra = "\n### C5 nuevos (230–240)\n"
    state_extra = "\n### Colaterales abiertos\n- **C5-230 (MEDIUM, ABIERTO):** falta.\n"
    roadmap_extra = "\n### C5 nuevos (230–240)\n"
    _write_fixture(
        tmp_path,
        doc=DOC + doc_extra,
        state=STATE + state_extra,
        roadmap=ROADMAP + roadmap_extra,
    )
    args = argparse.Namespace(
        root=str(tmp_path), manifest=str(tmp_path / ".planning" / "m.json")
    )
    rc = f5.cmd_check(args)
    assert rc == 2
    out = capsys.readouterr().out
    assert "LEDGER-C5 DESYNC" in out


def test_certify_no_escribe_si_ledger_desync(tmp_path: Path) -> None:
    doc_extra = "\n### C5 nuevos (230–240)\n"
    state_extra = "\n### Colaterales abiertos\n- **C5-230 (MEDIUM, ABIERTO):** falta.\n"
    roadmap_extra = "\n### C5 nuevos (230–240)\n"
    paths = _write_fixture(
        tmp_path,
        doc=DOC + doc_extra,
        state=STATE + state_extra,
        roadmap=ROADMAP + roadmap_extra,
    )
    before = {
        p: p.read_bytes() for p in (paths.doc, paths.state, paths.roadmap)
    }
    with pytest.raises(f5.LedgerDesyncError):
        f5.apply_certify(
            paths,
            commit=_commit(),
            denominator=DENOMINATOR,
            metrics=_metrics(),
            next_text="siguiente.",
            date_str="2026-01-02",
        )
    after = {
        p: p.read_bytes() for p in (paths.doc, paths.state, paths.roadmap)
    }
    assert after == before
    assert not (tmp_path / ".planning" / ".f5_transaction.json").exists()
    assert list(tmp_path.rglob("*.f5tmp")) == []
    assert list(tmp_path.rglob("*.f5bak")) == []


def test_ledger_gate_mensaje_determinista_ordenado() -> None:
    state = _state_min(
        "- **C5-235 (MEDIUM, ABIERTO):** e.\n"
        "- **C5-230 (MEDIUM, ABIERTO):** a.\n"
        "- **C5-232 (MEDIUM, ABIERTO):** c."
    )
    doc = "# D\n\n### C5 nuevos (230–240)\n"
    roadmap = "# R\n\n### C5 nuevos (230–240)\n"
    first = f5.validate_ledger_sync(doc, state, roadmap)
    second = f5.validate_ledger_sync(doc, state, roadmap)
    assert first.lines == second.lines
    per_id = [line for line in first.lines if line.startswith("  C5-")]
    assert per_id == sorted(per_id)
    assert len(per_id) == len(set(per_id)) == 3


def test_ledger_gate_exencion_versionada_y_contada() -> None:
    state = _state_min(
        "- **C5-230 (MEDIUM, ABIERTO):** x. [SIN-PROPAGACION: razón válida]\n"
        "- **C5-231 (MEDIUM, ABIERTO):** y. [SIN-PROPAGACION:]"
    )
    doc = "# D\n\n### C5 nuevos (230–240)\n"
    roadmap = "# R\n\n### C5 nuevos (230–240)\n"
    report = f5.validate_ledger_sync(doc, state, roadmap)
    assert report.exempt == [230]
    assert report.governed == [231]
    assert any("SIN-PROPAGACION" in w for w in report.warnings)
    assert report.missing_ids == [231]
    text = "\n".join(report.lines)
    assert "1 exentos" in text


def test_ledger_gate_ignora_ids_no_numericos() -> None:
    state = _state_min(
        "- **C5-N1 (MEDIUM, ABIERTO):** familia N.\n"
        "- **C5-HARNESS-008 (HIGH, ABIERTO):** familia harness.\n"
        "- **C5-230 (MEDIUM, ABIERTO):** numerico."
    )
    doc = (
        "# D\n\n### C5 nuevos (230–240)\n"
        "- **C5-230 (MEDIUM, ABIERTO):** a.\n"
    )
    roadmap = "# R\n\n### C5 nuevos (230–240)\n- **C5-230:** a.\n"
    report = f5.validate_ledger_sync(doc, state, roadmap)
    assert report.governed == [230]
    assert any("no numérica" in w for w in report.warnings)
    assert report.failed is False


def test_repo_real_ledger_y_ventana_parseables() -> None:
    root = Path(__file__).resolve().parents[1]
    state_text = (root / ".planning" / "STATE.md").read_text(encoding="utf-8")
    doc_text = (root / "docs" / "DOCUMENTO_MAESTRO.md").read_text(encoding="utf-8")
    roadmap_text = (root / ".planning" / "ROADMAP.md").read_text(encoding="utf-8")
    report = f5.validate_ledger_sync(doc_text, state_text, roadmap_text)
    assert report.active is True
    assert len(report.governed) >= 1
    assert len(report.windows) >= 1
    assert report.failed is False
    assert len(report.governed) == 52
    assert report.missing_ids == []
    assert report.threshold == 228
    text = "\n".join(report.lines)
    assert "52 gobernados, 52 sincronizados" in text


def test_ledger_gate_check_before_manifest(tmp_path: Path, capsys) -> None:
    import json

    doc_extra = "\n### C5 nuevos (230–240)\n"
    state_extra = "\n### Colaterales abiertos\n- **C5-230 (MEDIUM, ABIERTO):** falta.\n"
    roadmap_extra = "\n### C5 nuevos (230–240)\n"
    _write_fixture(
        tmp_path,
        doc=DOC + doc_extra,
        state=STATE + state_extra,
        roadmap=ROADMAP + roadmap_extra,
    )
    manifest_path = tmp_path / ".planning" / "m.json"
    entry = {
        "number": 3,
        "version": "v10.1.1",
        "ticket": "T-3",
        "title": "t",
        "commit": "a" * 40,
        "components": "c",
        "evidence": "e",
        "denominator": DENOMINATOR,
    }
    manifest_path.write_text(json.dumps({"entries": [entry]}), encoding="utf-8")
    args = argparse.Namespace(
        root=str(tmp_path), manifest=str(manifest_path)
    )
    rc = f5.cmd_check(args)
    assert rc == 2
    out = capsys.readouterr().out
    assert "LEDGER-C5 DESYNC" in out
    assert "Manifest:" not in out


def test_ledger_gate_no_invoke_en_otras_rutas(tmp_path: Path, monkeypatch) -> None:
    doc_extra = "\n### C5 nuevos (230–240)\n"
    state_extra = "\n### Colaterales abiertos\n- **C5-230 (MEDIUM, ABIERTO):** falta.\n"
    roadmap_extra = "\n### C5 nuevos (230–240)\n"
    paths = _write_fixture(
        tmp_path,
        doc=DOC + doc_extra,
        state=STATE + state_extra,
        roadmap=ROADMAP + roadmap_extra,
    )
    calls: list[int] = []
    original = f5.validate_ledger_sync

    def counting(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(f5, "validate_ledger_sync", counting)
    # reconcile
    calls.clear()
    f5.apply_reconcile(
        paths,
        target_version="v10.1.0",
        note="n",
        metrics=_metrics(),
        denominator=DENOMINATOR,
        date_str="2026-01-02",
        dry_run=True,
    )
    assert calls == []
    # backfill
    calls.clear()
    manifest = {
        "entries": [
            {
                "number": 3,
                "version": "v10.1.1",
                "ticket": "T-3",
                "title": "t",
                "commit": "a" * 40,
                "components": "c",
                "evidence": "e",
                "denominator": DENOMINATOR,
            }
        ],
        "target_version": "v10.1.1",
    }
    f5.apply_backfill(
        paths,
        manifest=manifest,
        metrics=None,
        denominator=None,
        date_str="2026-01-02",
        dry_run=True,
    )
    assert calls == []
    # append-milestone (fixture simple falla postcheck histórico ajeno al gate; solo se exige no-invocación)
    calls.clear()
    try:
        f5.apply_append_milestone(
            paths,
            ticket="NEW-APPEND",
            title="t",
            components="c",
            evidence="e",
            denominator=DENOMINATOR,
            score="1.000",
            c4_status="C4 intacto.",
            next_text="siguiente.",
            date_str="2026-01-02",
            metrics=_metrics(),
            dry_run=True,
        )
    except f5.LedgerDesyncError:
        pytest.fail("gate invocado en append-milestone")
    except f5.F5Error:
        pass
    assert calls == []
    # reconcile-hito
    calls.clear()
    try:
        f5.apply_reconcile_hito(
            paths,
            ticket="NEW-RECONCILE",
            title="t",
            components="c",
            evidence="e",
            denominator=DENOMINATOR,
            score="1.000",
            c4_status="C4 intacto.",
            next_text="siguiente.",
            date_str="2026-01-02",
            number=3,
            version="v10.1.0",
            dry_run=True,
        )
    except f5.LedgerDesyncError:
        pytest.fail("gate invocado en reconcile-hito")
    except f5.F5Error:
        pass
    assert calls == []


def test_main_reporta_f5_error_ledger_desync(monkeypatch, capsys) -> None:
    def fake_certify(args):
        raise f5.LedgerDesyncError(
            "LEDGER-C5 DESYNC: 1 colateral(es) del ledger de STATE.md sin propagar."
        )

    monkeypatch.setattr(f5, "cmd_certify", fake_certify)
    rc = f5.main(
        ["--root", ".", "--manifest", ".planning/m.json", "certify", "--commit", "a" * 40]
    )
    captured = capsys.readouterr()
    assert rc == 2
    assert "F5 ERROR:" in captured.err
    assert "LEDGER-C5 DESYNC" in captured.err


def test_ledger_gate_precedencia_parcial_sobre_cerrado() -> None:
    state = _state_min("- **C5-230 (MEDIUM, RESUELTO PARCIAL):** a.")
    doc = (
        "# D\n\n### C5 nuevos (230–240)\n"
        "- **C5-230 (MEDIUM, RESUELTO PARCIAL):** a.\n"
    )
    roadmap = "# R\n\n### C5 nuevos (230–240)\n- **C5-230:** a.\n"
    report = f5.validate_ledger_sync(doc, state, roadmap)
    assert report.failed is False
    doc_closed = (
        "# D\n\n### C5 nuevos (230–240)\n"
        "- **C5-230 (MEDIUM, CERRADO):** a.\n"
    )
    report2 = f5.validate_ledger_sync(doc_closed, state, roadmap)
    assert report2.failed is True
    assert "difiere" in "\n".join(report2.lines)


def test_ledger_gate_id_cuatro_digitos_y_no_numerico_12a() -> None:
    state = _state_min(
        "- **C5-1234 (MEDIUM, ABIERTO):** a.\n"
        "- **C5-12a (MEDIUM, ABIERTO):** b."
    )
    doc = "# D\n\n### C5 nuevos (230–2000)\n"
    roadmap = "# R\n\n### C5 nuevos (230–2000)\n"
    report = f5.validate_ledger_sync(doc, state, roadmap)
    assert report.governed == [1234]
    assert any("C5-12a" in w for w in report.warnings)
    text = "\n".join(report.lines)
    assert "C5-1234: falta" in text
    assert "C5-234:" not in text
    doc_ok = (
        "# D\n\n### C5 nuevos (230–2000)\n"
        "- **C5-1234 (MEDIUM, ABIERTO):** a.\n"
    )
    roadmap_ok = "# R\n\n### C5 nuevos (230–2000)\n- **C5-1234:** a.\n"
    report_ok = f5.validate_ledger_sync(doc_ok, state, roadmap_ok)
    assert report_ok.failed is False
    assert report_ok.governed == [1234]


def test_ledger_gate_encabezado_renombrado_falla() -> None:
    state = (
        "# S\n\n### Ledger C5\n"
        "- **C5-230 (MEDIUM, ABIERTO):** a.\n"
        "\n### Hallazgos descartados\n- nada.\n"
    )
    doc = (
        "# D\n\n### C5 nuevos (230–240)\n"
        "- **C5-230 (MEDIUM, ABIERTO):** a.\n"
    )
    roadmap = "# R\n\n### C5 nuevos (230–240)\n- **C5-230:** a.\n"
    report = f5.validate_ledger_sync(doc, state, roadmap)
    assert report.failed is True
    assert "ventanas declaradas pero no se encontró la sección de ledger" in "\n".join(
        report.lines
    )
    # Con sufijo tolerado, encabezado con sufijo sí se detecta.
    state_ok = (
        "# S\n\n### Colaterales abiertos (v2)\n"
        "- **C5-230 (MEDIUM, ABIERTO):** a.\n"
        "\n### Hallazgos descartados\n- nada.\n"
    )
    report_ok = f5.validate_ledger_sync(doc, state_ok, roadmap)
    assert report_ok.active is True
    assert report_ok.failed is False


def test_ledger_gate_proximos_no_satisface_presence() -> None:
    state = _state_min("- **C5-230 (MEDIUM, ABIERTO):** a.")
    doc = (
        "# D\n\n### C5 nuevos (230–240)\n"
        "- **C5-230 (MEDIUM, ABIERTO):** a.\n"
    )
    roadmap_prox = (
        "# R\n\n### C5 nuevos (230–240)\n"
        "- **C5-231:** otro.\n"
        "\n## Próximos Pasos\n"
        "•  C5-230: solo proximos.\n"
    )
    report = f5.validate_ledger_sync(doc, state, roadmap_prox)
    assert report.failed is True
    assert "falta en ROADMAP.md" in "\n".join(report.lines)
    doc_prox = (
        "# D\n\n### C5 nuevos (230–240)\n"
        "- **C5-231 (MEDIUM, ABIERTO):** otro.\n"
        "\n🎯   Próximos Pasos\n"
        "•  C5-230: solo proximos.\n"
    )
    roadmap_ok = "# R\n\n### C5 nuevos (230–240)\n- **C5-230:** a.\n"
    report2 = f5.validate_ledger_sync(doc_prox, state, roadmap_ok)
    assert report2.failed is True
    assert "falta en DOCUMENTO_MAESTRO.md" in "\n".join(report2.lines)
    # CERRADO mantiene tolerancia.
    state_closed = _state_min("- **C5-230 (MEDIUM, CERRADO):** a.")
    doc_closed = (
        "# D\n\n### C5 nuevos (230–240)\n"
        "- **C5-231 (MEDIUM, CERRADO):** otro.\n"
        "\n🎯   Próximos Pasos\n"
        "•  C5-230: cerrado en proximos.\n"
    )
    roadmap_closed = (
        "# R\n\n### C5 nuevos (230–240)\n"
        "- **C5-231:** otro.\n"
        "\n## Próximos Pasos\n"
        "•  C5-230: cerrado en proximos.\n"
    )
    report3 = f5.validate_ledger_sync(doc_closed, state_closed, roadmap_closed)
    assert report3.failed is False


def test_ledger_gate_region_vacia_con_ventanas_falla() -> None:
    state = (
        "# S\n\n### Colaterales abiertos\n"
        "- solo texto sin ids en la región.\n"
        "\n### Hallazgos descartados\n- nada.\n"
    )
    doc = "# D\n\n### C5 nuevos (230–240)\n"
    roadmap = "# R\n\n### C5 nuevos (230–240)\n"
    report = f5.validate_ledger_sync(doc, state, roadmap)
    assert report.failed is True
    assert "sección de ledger presente pero sin ids numéricos" in "\n".join(report.lines)
    # Region ausente + sin ventanas => NO-OP.
    report_noop = f5.validate_ledger_sync("# D\n", "# S\n", "# R\n")
    assert report_noop.active is False
    assert report_noop.failed is False
    # Region con ids => activo (ya pineado en otros tests, se re-afirma).
    state_ok = _state_min("- **C5-230 (MEDIUM, ABIERTO):** a.")
    doc_ok = (
        "# D\n\n### C5 nuevos (230–240)\n"
        "- **C5-230 (MEDIUM, ABIERTO):** a.\n"
    )
    roadmap_ok = "# R\n\n### C5 nuevos (230–240)\n- **C5-230:** a.\n"
    report_ok = f5.validate_ledger_sync(doc_ok, state_ok, roadmap_ok)
    assert report_ok.active is True
    # Remediación coherente con R7 (sin Próximos Pasos).
    doc_missing = "# D\n\n### C5 nuevos (230–240)\n"
    roadmap_missing = "# R\n\n### C5 nuevos (230–240)\n"
    report_missing = f5.validate_ledger_sync(doc_missing, state_ok, roadmap_missing)
    assert "sección ### C5 nuevos" in "\n".join(report_missing.lines)
    assert "o en Próximos Pasos" not in "\n".join(report_missing.lines)
