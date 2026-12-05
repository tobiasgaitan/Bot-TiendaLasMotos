"""Regression pins for the deterministic F5 documentation sync.

These tests cover the defects that motivated BOT-BUILD-DOC-F5-HITO-172:

* the old ``sed s/CURRENT/NEXT/g`` rewrote historical version tokens;
* F5 never appended the certified milestone;
* F5 never wrote STATE.md / ROADMAP.md;
* F5 staged unrelated working-tree changes.
"""

from __future__ import annotations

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
DOC = """# Doc (v10.1.0)   Versión:  v10.1.0 (OLD-B)   Estado:  BETA · Coherence Score:  1.000 (978/978)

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


def test_certify_bumps_header_only_and_never_rewrites_history(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)

    result = f5.apply_certify(
        paths,
        commit=_commit(),
        denominator=DENOMINATOR,
        metrics=_metrics(),
        next_text="siguiente.",
        date_str="2026-01-02",
    )

    assert result.previous_version == "v10.1.0"
    assert result.version == "v10.1.1"
    assert result.hito == 3

    doc = paths.doc.read_text(encoding="utf-8").splitlines()
    header = doc[0]
    assert "Doc (v10.1.1)" in header
    assert "Versión:  v10.1.1" in header
    assert "Doc (v10.1.0)" not in header

    milestone_lines = {line.split(".", 1)[0]: line for line in doc if line[:1].isdigit()}
    assert "v10.0.0" in milestone_lines["1"], "el sed global corrompió el hito 1"
    assert "v10.1.0" in milestone_lines["2"], "el sed global corrompió el hito 2"
    assert milestone_lines["3"].startswith("3. **NEW-TICKET (v10.1.1)")

    assert "NEW-TICKET (v10.1.1)" in "\n".join(doc)
    assert "| NEW-TICKET (v10.1.1) |" in "\n".join(doc)
    assert "(v10.47.5 a v10.1.1)" in "\n".join(doc)
    table = [line for line in doc if line.startswith("|")]
    assert "---" in table[1], "el separador de la matriz debe seguir al encabezado"
    assert "NEW-TICKET" in table[2], "la fila nueva debe ir tras el separador"


def test_certify_syncs_state_and_roadmap(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)

    f5.apply_certify(
        paths,
        commit=_commit(),
        denominator=DENOMINATOR,
        metrics=_metrics(),
        next_text="siguiente.",
        date_str="2026-01-02",
    )

    state = paths.state.read_text(encoding="utf-8")
    roadmap = paths.roadmap.read_text(encoding="utf-8")
    assert "Versión: v10.1.1" in state
    assert "NEW-TICKET — Nuevo hito certificado" in state
    assert "NEW-TICKET (v10.1.1)" in roadmap
    assert "978 (973 tests/ + 5 scripts/)" in state
    assert roadmap.index("NEW-TICKET (v10.1.1)") < roadmap.index("OLD-B (v10.1.0)")
    assert "- `graphify` intacto." in state, "el footer no debe sobrescribir Tooling local"
    assert "*Last updated: 2026-01-02 (" in state
    assert "OLD-A (v10.0.0)" in roadmap
    assert "*Last updated: 2026-01-02 (" in roadmap
    assert "post-v10.1.1" in paths.doc.read_text(encoding="utf-8")
    assert "978 items puntuables" in paths.doc.read_text(encoding="utf-8")


def test_certify_is_idempotent_per_ticket(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    kwargs = dict(
        commit=_commit(),
        denominator=DENOMINATOR,
        metrics=_metrics(),
        next_text="siguiente.",
        date_str="2026-01-02",
    )
    f5.apply_certify(paths, **kwargs)
    before = paths.doc.read_text(encoding="utf-8")

    with pytest.raises(f5.AlreadyDocumented):
        f5.apply_certify(paths, **kwargs)

    assert paths.doc.read_text(encoding="utf-8") == before


def test_certify_aborts_when_state_or_roadmap_are_desynchronised(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    paths.state.write_text(STATE.replace("v10.1.0", "v10.0.9", 1), encoding="utf-8")

    with pytest.raises(f5.DesyncError):
        f5.apply_certify(
            paths,
            commit=_commit(),
            denominator=DENOMINATOR,
            metrics=_metrics(),
            next_text="siguiente.",
            date_str="2026-01-02",
        )


def test_certify_fails_closed_on_unclean_eval(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)

    with pytest.raises(f5.DenominatorError):
        f5.apply_certify(
            paths,
            commit=_commit(),
            denominator=DENOMINATOR,
            metrics=_metrics(failed=1, score="0.999"),
            next_text="siguiente.",
            date_str="2026-01-02",
        )


@pytest.mark.parametrize(
    "status",
    [
        " M app/services/llm_client_service.py\n",
        "?? .planning/F4.5_MONITORING.md\n",
        " M .gitignore\n",
    ],
)
def test_dirty_worktree_outside_allowlist_aborts(status: str) -> None:
    with pytest.raises(f5.DirtyWorktreeError):
        f5.assert_worktree_clean(status, allowed_paths=[".planning/STATE.md"])


def test_dirty_worktree_allows_known_noise() -> None:
    f5.assert_worktree_clean(
        " M .planning/STATE.md\n M .planning/ROADMAP.md\n",
        allowed_paths=[".planning/STATE.md", ".planning/ROADMAP.md"],
    )


def test_denominator_format_and_sum() -> None:
    assert f5.parse_denominator("1355 (1350 tests/ + 5 scripts/)") == (1355, 1350, 5)
    with pytest.raises(f5.DenominatorError):
        f5.parse_denominator("1355 (1351 tests/ + 5 scripts/)")
    with pytest.raises(f5.DenominatorError):
        f5.parse_denominator("1355 tests")


def test_parse_doc_reports_historical_gaps_without_blocking() -> None:
    doc = DOC.replace("2. **OLD-B", "3. **OLD-B").replace("1. **OLD-A", "3. **OLD-A")
    model = f5.parse_doc(doc)
    assert model.last_hito == 3
    assert model.missing_numbers == [1, 2]
    assert model.duplicated_numbers == [3]


def test_backfill_requires_contiguous_numbers() -> None:
    entry = {
        "number": 45,
        "version": "v10.2.0",
        "ticket": "T",
        "title": "t",
        "commit": "a" * 40,
        "components": "c",
        "evidence": "e",
    }
    with pytest.raises(f5.F5Error):
        f5.validate_backfill([f5.BackfillEntry.from_dict(entry)], last_hito=43)


def test_applied_manifest_is_validated_as_history_not_as_pending() -> None:
    def entry(number: int, version: str) -> f5.BackfillEntry:
        return f5.BackfillEntry.from_dict(
            {
                "number": number,
                "version": version,
                "ticket": f"T-{number}",
                "title": "t",
                "commit": "a" * 40,
                "components": "c",
                "evidence": "e",
            }
        )

    f5.validate_backfill_sequence([entry(44, "v10.78.1"), entry(45, "v10.78.2")])
    with pytest.raises(f5.F5Error):
        f5.validate_backfill_sequence([entry(44, "v10.78.1"), entry(46, "v10.78.3")])


def test_backfill_inserts_newest_first_and_repairs_corrupted_milestone(
    tmp_path: Path,
) -> None:
    doc = DOC.replace("2. **OLD-B (v10.1.0)", "43. **OLD-B (v10.78.10)")
    doc = doc.replace("1. **OLD-A (v10.0.0)", "42. **OLD-A (v10.0.0)")
    doc = doc.replace("| OLD-B (v10.1.0) |", "| OLD-B (v10.78.10) |")
    doc = doc.replace("| OLD-A (v10.0.0) |", "| OLD-A (v10.0.0) |")
    paths = _write_fixture(tmp_path, doc=doc, state=STATE.replace("v10.1.0", "v10.78.10"), roadmap=ROADMAP)

    def entry(number: int, version: str, ticket: str) -> dict[str, str]:
        return {
            "number": number,
            "version": version,
            "ticket": ticket,
            "title": f"hito {number}",
            "commit": "a" * 40,
            "components": f"`f{number}.py`",
            "evidence": f"evidencia {number}.",
            "denominator": "900 (895 tests/ + 5 scripts/)",
        }

    manifest = {
        "target_version": "v10.78.10",
        "entries": [entry(44, "v10.78.1", "A-44"), entry(45, "v10.78.2", "A-45")],
        "repair": {"milestone": 43, "from": "v10.78.10", "to": "v10.78.0"},
    }

    f5.apply_backfill(
        paths,
        manifest=manifest,
        metrics=None,
        denominator=None,
        date_str="2026-01-02",
    )

    lines = paths.doc.read_text(encoding="utf-8").splitlines()
    heading = next(i for i, line in enumerate(lines) if "Últimos Hitos" in line)
    assert lines[heading + 1].startswith("45. **A-45 (v10.78.2)")
    assert lines[heading + 2].startswith("44. **A-44 (v10.78.1)")
    repaired = next(line for line in lines if line.startswith("43. "))
    assert "v10.78.0" in repaired
    assert "v10.78.10" not in repaired
    assert "Versión: v10.78.10" in paths.state.read_text(encoding="utf-8")


def test_reconcile_refreshes_doc_metrics_without_touching_milestones(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)

    f5.apply_reconcile(
        paths,
        target_version="v10.1.0",
        note="reconciliación de prueba.",
        metrics=_metrics(),
        denominator=DENOMINATOR,
        date_str="2026-01-02",
    )

    doc = paths.doc.read_text(encoding="utf-8")
    assert "repo completo = 978 items recolectados" in doc
    assert "vigente post-v10.1.0" in doc
    assert "2. **OLD-B (v10.1.0)" in doc
    assert "1. **OLD-A (v10.0.0)" in doc
    state = paths.state.read_text(encoding="utf-8")
    assert "### Reconciliación documental (v10.1.0)" in state
    assert "Versión: v10.1.0" in state


def test_commit_evidence_is_flattened_to_a_single_line() -> None:
    body = "- Capa A: ruta SSOT.\n- Capa B: fallback CRM.\n\nVerificación: 1370/1370."
    assert f5._flatten_evidence(body) == (
        "- Capa A: ruta SSOT. - Capa B: fallback CRM. Verificación: 1370/1370."
    )
