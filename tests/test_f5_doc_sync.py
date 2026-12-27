"""Regression pins for the deterministic F5 documentation sync.

These tests cover the defects that motivated BOT-BUILD-DOC-F5-HITO-172:

* the old ``sed s/CURRENT/NEXT/g`` rewrote historical version tokens;
* F5 never appended the certified milestone;
* F5 never wrote STATE.md / ROADMAP.md;
* F5 staged unrelated working-tree changes.
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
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


TEST_SHA = "a" * 40


def _metrics(
    passed: int = 978,
    failed: int = 0,
    skipped: int = 0,
    score: str = "1.000",
    **extra,
):
    return f5.EvalMetrics(
        passed=passed,
        failed=failed,
        skipped=skipped,
        score=score,
        sha=extra.pop("sha", TEST_SHA),
        **extra,
    )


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


def test_certify_production_header_rewrites_exactly_two_spans(tmp_path: Path) -> None:
    """Mutation test: production-shaped header has 3 version occurrences.

    With an unbounded ``replace``, the third occurrence inside the
    ``Estado: ... PUSH`` evidence field would also be rewritten. Only the
    title span (A) and ``Versión:`` span (B) may change.
    """
    production_header = (
        "# Doc (v10.1.0)   Versión:  v10.1.0 (OLD-B)   "
        "Estado:  PRODUCTION READY / GCP LIVE (Beta) — v10.1.0 PUSH 2026-01-01 · "
        "Coherence Score:  1.000 (978/978)"
    )
    assert production_header.count("v10.1.0") == 3, "fixture needs production shape"
    production_doc = production_header + DOC[DOC.index("\n") :]

    paths = _write_fixture(tmp_path, doc=production_doc)

    f5.apply_certify(
        paths,
        commit=_commit(),
        denominator=DENOMINATOR,
        metrics=_metrics(),
        next_text="siguiente.",
        date_str="2026-01-02",
    )

    doc = paths.doc.read_text(encoding="utf-8").splitlines()
    header = doc[0]

    assert header.startswith("# Doc (v10.1.1)"), header
    assert "Versión:  v10.1.1" in header, header
    assert header.count("v10.1.0") == 1, (
        "only the PUSH evidence span may retain the old version: " + header
    )
    assert header.count("v10.1.1") == 2, header
    assert "v10.1.0 PUSH 2026-01-01" in header, header
    assert (
        "Estado:  PRODUCTION READY / GCP LIVE (Beta) — v10.1.0 PUSH 2026-01-01 · "
        in header
    ), header


def test_replace_header_version_spans_reconstructs_only_title_and_versión() -> None:
    """Byte-preservation: immutable segments are concatenated verbatim."""
    old = (
        "🛡️  Documento Maestro: Estado de Desarrollo Core (v10.78.23)   "
        "Versión:  v10.78.23 (BOT-BUILD-X + BOT-BUILD-Y — nota)   "
        "Estado:  PRODUCTION READY / GCP LIVE (Beta) — v10.78.23 PUSH 2026-08-25 · "
        "Coherence Score:  1.000 (x)"
    )
    new = f5._replace_header_version_spans(old, "v10.78.23", "v10.78.24")
    expected = (
        "🛡️  Documento Maestro: Estado de Desarrollo Core (v10.78.24)   "
        "Versión:  v10.78.24 (BOT-BUILD-X + BOT-BUILD-Y — nota)   "
        "Estado:  PRODUCTION READY / GCP LIVE (Beta) — v10.78.23 PUSH 2026-08-25 · "
        "Coherence Score:  1.000 (x)"
    )
    assert new == expected
    # C1: conteo exacto, ni más ni menos de 2 reemplazos.
    assert new.count("v10.78.24") == 2
    # Campo PUSH (3ª ocurrencia) intacto; resto byte-idéntico.
    assert "v10.78.23 PUSH 2026-08-25" in new


@pytest.mark.parametrize(
    "header",
    [
        "sin versión alguna en el header",
        "# Doc (v10.1.0)   Estado: sin campo Versión",
        "# Doc (v10.1.0)   Versión:",
    ],
)
def test_replace_header_version_spans_span_count_fails_closed(header: str) -> None:
    old_version = "v10.1.0"
    with pytest.raises(f5.F5Error, match="span_count="):
        f5._replace_header_version_spans(header, old_version, "v10.1.1")


def test_certify_aborts_before_write_when_title_and_versión_diverge(
    tmp_path: Path,
) -> None:
    """C2: título y Versión: deben ser idénticos antes de modificar; cero escrituras."""
    divergent_doc = DOC.replace("Versión:  v10.1.0", "Versión:  v10.1.99", 1)
    paths = _write_fixture(tmp_path, doc=divergent_doc)

    doc_path = tmp_path / "docs" / "DOCUMENTO_MAESTRO.md"
    state_path = tmp_path / ".planning" / "STATE.md"
    roadmap_path = tmp_path / ".planning" / "ROADMAP.md"
    snapshots = {
        p: p.read_text(encoding="utf-8") for p in (doc_path, state_path, roadmap_path)
    }

    with pytest.raises(f5.F5Error, match="no coincide con el campo 'Versión:'"):
        f5.apply_certify(
            paths,
            commit=_commit(),
            denominator=DENOMINATOR,
            metrics=_metrics(),
            next_text="siguiente.",
            date_str="2026-01-02",
        )

    assert {p: p.read_text(encoding="utf-8") for p in snapshots} == snapshots


def test_update_m4_canonical_fails_closed_when_subn_matches_nothing() -> None:
    """C3: `subn` con count==0 sobre línea M4 existente debe lanzar F5Error."""
    lines = [
        "Cifras canónicas (M4-003, vigente post-v10.1.0): formato corrupto.",
    ]
    with pytest.raises(f5.F5Error, match="forma"):
        f5._update_m4_canonical(lines, "v10.1.1", DENOMINATOR)


def test_update_m4_canonical_fails_closed_when_line_missing() -> None:
    """C3: sin línea M4, no hay skip silencioso."""
    lines = ["Línea sin cifras canónicas."]
    with pytest.raises(f5.F5Error, match="No se encontró"):
        f5._update_m4_canonical(lines, "v10.1.1", DENOMINATOR)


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


# ===========================================================================
# BOT-BUILD-C5-196-F5-EVAL-LOG-DEPENDENCY — Opción C híbrida
# ===========================================================================
import argparse  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import subprocess  # noqa: E402

SAMPLE_EVAL = (
    "\x1b[1m━━━ EVAL REPORT ━━━\x1b[0m\n"
    f"  Commit SHA       : {TEST_SHA}\n"
    "  Tests collected  : 978 (973 tests/ + 5 scripts/)\n"
    "  Tests passed : \x1b[32m978\x1b[0m\n"
    "  Tests failed : \x1b[32m0\x1b[0m\n"
    "  Tests errors : 0\n"
    "  Tests skipped : 0\n"
    "  Subtests passed : 0\n"
    "  Score        : \x1b[32m1.000\x1b[0m (skips incluidos; guard >= 0.900)\n"
    "978 passed, 0 failed in 85s\n"
)

DENOM978 = "978 (973 tests/ + 5 scripts/)"


# ---- parse_eval_metrics (puro) --------------------------------------------
def test_parse_eval_metrics_report_format() -> None:
    m = f5.parse_eval_metrics(SAMPLE_EVAL)
    assert (m.passed, m.failed, m.skipped, m.score) == (978, 0, 0, "1.000")


def test_parse_eval_metrics_strips_ansi() -> None:
    raw = "\x1b[1mScore        : \x1b[32m1.000\x1b[0m\n\x1b[32m978 passed\x1b[0m"
    m = f5.parse_eval_metrics(raw)
    assert m.passed == 978 and m.score == "1.000"


def test_parse_eval_metrics_pytest_raw_with_score() -> None:
    raw = "978 passed, 0 failed, 0 skipped in 85s\nScore 1.000"
    m = f5.parse_eval_metrics(raw)
    assert (m.passed, m.failed, m.skipped, m.score) == (978, 0, 0, "1.000")


def test_parse_eval_metrics_missing_passed_raises() -> None:
    with pytest.raises(f5.F5Error):
        f5.parse_eval_metrics("Score : 1.000\nnada de passed")


def test_parse_eval_metrics_missing_score_raises() -> None:
    with pytest.raises(f5.F5Error):
        f5.parse_eval_metrics("978 passed\nsin score")


def test_parse_eval_metrics_non_clean_counts_parsed_but_validate_rejects() -> None:
    raw = "977 passed, 1 failed\nScore : 0.999"
    m = f5.parse_eval_metrics(raw)
    assert m.failed == 1 and m.score == "0.999"
    with pytest.raises(f5.F5Error):
        f5.validate_eval(m, DENOM978)


def test_parse_eval_metrics_skipped_parsed_but_validate_rejects() -> None:
    raw = "977 passed, 0 failed, 1 skipped\nScore : 1.000"
    m = f5.parse_eval_metrics(raw)
    assert m.skipped == 1
    with pytest.raises(f5.F5Error):
        f5.validate_eval(m, DENOM978)


# ---- read_eval_log frescura -----------------------------------------------
def _write_log(root: Path, name: str = ".f5_eval.log", content: str = SAMPLE_EVAL) -> Path:
    (root / ".planning").mkdir(parents=True, exist_ok=True)
    p = root / ".planning" / name
    p.write_text(content, encoding="utf-8")
    return p


def test_read_eval_log_not_exists_raises(tmp_path: Path) -> None:
    with pytest.raises(f5.F5Error):
        f5.read_eval_log(tmp_path / ".planning" / ".f5_eval.log")


def test_read_eval_log_stale_raises(tmp_path: Path) -> None:
    p = _write_log(tmp_path)
    old = 1000.0
    os.utime(p, (old, old))
    with pytest.raises(f5.F5Error, match="stale"):
        f5.read_eval_log(p, max_age_s=300, now=old + 301)


def test_read_eval_log_stale_but_perfect_content_still_rejected(tmp_path: Path) -> None:
    """Stale + passed==total + score 1.000 + failed=0 NO salva por timestamp."""
    p = _write_log(tmp_path)
    old = 1000.0
    os.utime(p, (old, old))
    with pytest.raises(f5.F5Error, match="stale"):
        f5.read_eval_log(p, max_age_s=300, now=old + 9999)


def test_read_eval_log_fresh_ok(tmp_path: Path) -> None:
    p = _write_log(tmp_path)
    now = p.stat().st_mtime
    m = f5.read_eval_log(p, max_age_s=300, now=now + 60)
    assert m.passed == 978 and m.score == "1.000"


def test_read_eval_log_future_mtime_raises(tmp_path: Path) -> None:
    p = _write_log(tmp_path)
    future = p.stat().st_mtime + 10_000
    os.utime(p, (future, future))
    with pytest.raises(f5.F5Error, match="futuro"):
        f5.read_eval_log(p, max_age_s=300, now=1000.0)


def test_read_eval_log_max_age_override(tmp_path: Path) -> None:
    p = _write_log(tmp_path)
    old = 1000.0
    os.utime(p, (old, old))
    # umbral amplio → ok
    assert f5.read_eval_log(p, max_age_s=100_000, now=old + 5000).passed == 978
    # umbral estrecho → stale
    with pytest.raises(f5.F5Error):
        f5.read_eval_log(p, max_age_s=10, now=old + 5000)
    # max_age_s=None desactiva frescura
    assert f5.read_eval_log(p, max_age_s=None, now=old + 10**9).passed == 978


def test_read_eval_log_default_max_age_300(tmp_path: Path) -> None:
    assert f5.DEFAULT_EVAL_MAX_AGE_S == 300


def test_read_eval_log_unparseable_raises(tmp_path: Path) -> None:
    p = _write_log(tmp_path, content="basura sin métricas\n")
    with pytest.raises(f5.F5Error):
        f5.read_eval_log(p, max_age_s=None)


def test_read_eval_log_now_injected_deterministic(tmp_path: Path) -> None:
    p = _write_log(tmp_path)
    base = p.stat().st_mtime
    # con `now` inyectado no se usa time.time real
    assert f5.read_eval_log(p, max_age_s=5, now=base + 4).passed == 978
    with pytest.raises(f5.F5Error):
        f5.read_eval_log(p, max_age_s=5, now=base + 6)


# ---- run_eval_and_capture -------------------------------------------------
class _FakeProc:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def _patch_run(monkeypatch, proc=None, exc=None):
    captured = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["kwargs"] = kwargs
        if exc is not None:
            raise exc
        return proc

    monkeypatch.setattr(f5.subprocess, "run", fake_run)
    return captured


def test_run_eval_and_capture_exit0(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    cap = _patch_run(monkeypatch, _FakeProc(0, SAMPLE_EVAL, ""))
    m = f5.run_eval_and_capture(tmp_path, timeout=123)
    assert m.passed == 978 and m.score == "1.000" and m.failed == 0
    assert cap["cmd"] == list(f5.EVAL_COMMAND) == ["npx", "agent-cli", "eval"]
    assert cap["kwargs"]["cwd"] == tmp_path
    assert cap["kwargs"]["capture_output"] is True
    assert cap["kwargs"]["timeout"] == 123
    # no depende de archivo
    assert not (tmp_path / ".planning" / ".f5_eval.log").exists()


def test_run_eval_and_capture_exit1_raises(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _patch_run(monkeypatch, _FakeProc(1, "977 passed, 1 failed", "Score 0.999"))
    with pytest.raises(f5.F5Error, match="exit 1"):
        f5.run_eval_and_capture(tmp_path)


def test_run_eval_and_capture_npx_missing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _patch_run(monkeypatch, exc=FileNotFoundError("npx"))
    with pytest.raises(f5.F5Error):
        f5.run_eval_and_capture(tmp_path)


def test_run_eval_and_capture_timeout(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _patch_run(monkeypatch, exc=subprocess.TimeoutExpired(cmd="npx", timeout=900))
    with pytest.raises(f5.F5Error, match="timeout"):
        f5.run_eval_and_capture(tmp_path)


def test_run_eval_and_capture_oserror(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _patch_run(monkeypatch, exc=OSError("boom"))
    with pytest.raises(f5.F5Error):
        f5.run_eval_and_capture(tmp_path)


def test_run_eval_and_capture_unparseable(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _patch_run(monkeypatch, _FakeProc(0, "ruido sin métricas", ""))
    with pytest.raises(f5.F5Error):
        f5.run_eval_and_capture(tmp_path)


# ---- obtain_eval_metrics (Opción C) ---------------------------------------
def test_obtain_default_uses_rerun_not_log(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    called = {"rerun": 0, "read": 0}

    def fake_rerun(root, timeout=900):
        called["rerun"] += 1
        return _metrics(passed=978)

    def fake_read(*a, **k):
        called["read"] += 1
        return _metrics(passed=978)

    monkeypatch.setattr(f5, "run_eval_and_capture", fake_rerun)
    monkeypatch.setattr(f5, "read_eval_log", fake_read)
    # .f5_eval.log stale presente NO contamina el default
    p = _write_log(tmp_path)
    os.utime(p, (1000.0, 1000.0))

    m = f5.obtain_eval_metrics(paths, eval_log_override=None, no_rerun=False, denominator=DENOM978)
    assert m.passed == 978
    assert called == {"rerun": 1, "read": 0}


def test_obtain_no_rerun_uses_read_eval_log(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    p = _write_log(tmp_path)  # canonical .planning/.f5_eval.log fresco
    called = {"rerun": 0, "read": 0}

    def fake_rerun(root, timeout=900):
        called["rerun"] += 1
        return _metrics(passed=978)

    orig_read = f5.read_eval_log

    def counting_read(*a, **k):
        called["read"] += 1
        return orig_read(*a, **k)

    monkeypatch.setattr(f5, "run_eval_and_capture", fake_rerun)
    monkeypatch.setattr(f5, "read_eval_log", counting_read)

    m = f5.obtain_eval_metrics(
        paths,
        eval_log_override=None,
        no_rerun=True,
        denominator=DENOM978,
        now=p.stat().st_mtime,
    )
    assert m.passed == 978
    assert called == {"rerun": 0, "read": 1}


def test_obtain_override_uses_injection(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    custom = _write_log(tmp_path, name="custom_eval.log")
    called = {"rerun": 0}

    def fake_rerun(root, timeout=900):
        called["rerun"] += 1
        return _metrics(passed=978)

    monkeypatch.setattr(f5, "run_eval_and_capture", fake_rerun)
    m = f5.obtain_eval_metrics(
        paths, eval_log_override=custom, no_rerun=False, denominator=DENOM978,
        max_age_s=None,
    )
    assert m.passed == 978 and called["rerun"] == 0


def test_obtain_no_rerun_missing_canonical_raises(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    with pytest.raises(f5.F5Error):
        f5.obtain_eval_metrics(paths, eval_log_override=None, no_rerun=True, denominator=DENOM978)


def test_obtain_rejects_path_outside_root(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    outside = tmp_path.parent / "evil_eval.log"
    outside.write_text(SAMPLE_EVAL, encoding="utf-8")
    with pytest.raises(f5.F5Error, match="fuera de la raíz"):
        f5.obtain_eval_metrics(paths, eval_log_override=outside, no_rerun=True, denominator=None, max_age_s=None)


def test_obtain_rejects_dotdot_escape(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    (tmp_path / ".planning").mkdir(exist_ok=True)
    with pytest.raises(f5.F5Error):
        f5.obtain_eval_metrics(
            paths, eval_log_override="../outside.log", no_rerun=True, denominator=None, max_age_s=None,
        )


def test_obtain_stale_injection_raises(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    p = _write_log(tmp_path)
    old = 1000.0
    os.utime(p, (old, old))
    with pytest.raises(f5.F5Error, match="stale"):
        f5.obtain_eval_metrics(
            paths, eval_log_override=None, no_rerun=True, denominator=DENOM978,
            max_age_s=300, now=old + 9999,
        )


def test_obtain_passed_not_total_raises(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    monkeypatch.setattr(f5, "run_eval_and_capture", lambda root, timeout=900: _metrics(passed=977))
    with pytest.raises(f5.F5Error):
        f5.obtain_eval_metrics(paths, eval_log_override=None, no_rerun=False, denominator=DENOM978)


def test_obtain_stale_denominator_arg_rejected(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    monkeypatch.setattr(f5, "run_eval_and_capture", lambda root, timeout=900: _metrics(passed=978))
    stale_denom = "9999 (9994 tests/ + 5 scripts/)"  # coherente pero passed != total
    with pytest.raises(f5.F5Error):
        f5.obtain_eval_metrics(paths, eval_log_override=None, no_rerun=False, denominator=stale_denom)


def test_obtain_score_not_1_rejected(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    monkeypatch.setattr(f5, "run_eval_and_capture", lambda root, timeout=900: _metrics(passed=978, score="0.999"))
    with pytest.raises(f5.F5Error):
        f5.obtain_eval_metrics(paths, eval_log_override=None, no_rerun=False, denominator=DENOM978)


def test_obtain_failed_or_skipped_rejected(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    monkeypatch.setattr(f5, "run_eval_and_capture", lambda root, timeout=900: _metrics(passed=978, failed=1))
    with pytest.raises(f5.F5Error):
        f5.obtain_eval_metrics(paths, eval_log_override=None, no_rerun=False, denominator=DENOM978)


def test_obtain_does_not_read_f5_result_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    (tmp_path / ".planning" / ".f5_result.env").write_text(
        "F5_TICKET=FAKE\nF5_VERSION=v99.99.99\n", encoding="utf-8"
    )
    read_paths = []
    orig_read = f5.read_eval_log
    monkeypatch.setattr(f5, "read_eval_log", lambda p, **k: read_paths.append(p) or orig_read(p, **k))
    monkeypatch.setattr(f5, "run_eval_and_capture", lambda root, timeout=900: _metrics(passed=978))
    f5.obtain_eval_metrics(paths, eval_log_override=None, no_rerun=False, denominator=DENOM978)
    assert not any(str(p).endswith(".f5_result.env") for p in read_paths)
    assert read_paths == []  # default no inyecta; no lee artefactos


# ---- cmd_certify con eval interno -----------------------------------------
def test_certify_uses_obtain_eval_metrics_not_f5_eval_log(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    paths = _write_fixture(tmp_path)  # no se crea .f5_eval.log
    seen = {}

    def fake_obtain(p, eval_log_override=None, no_rerun=False, denominator=None, **kw):
        seen["eval_log_override"] = eval_log_override
        seen["no_rerun"] = no_rerun
        seen["denominator"] = denominator
        # sanity: no leer archivo
        return _metrics(passed=978)

    monkeypatch.setattr(f5, "check_worktree", lambda *a, **k: None)
    monkeypatch.setattr(f5, "head_sha", lambda root: TEST_SHA)
    monkeypatch.setattr(f5, "commit_info", lambda *a, **k: _commit())
    monkeypatch.setattr(f5, "collect_denominator", lambda root: DENOM978)
    monkeypatch.setattr(f5, "obtain_eval_metrics", fake_obtain)
    monkeypatch.setattr(
        f5, "apply_certify",
        lambda *a, **k: f5.CertifyResult("v10.1.0", "v10.1.1", 3, "NEW-TICKET", [], ""),
    )

    args = argparse.Namespace(
        root=str(tmp_path), manifest=str(tmp_path / ".planning" / "m.json"),
        allow_dirty_path=[], commit="a" * 40, c4_status=None,
        denominator=None, eval_log=None, no_eval_rerun=False, eval_max_age=300.0,
        next="siguiente.", date="2026-01-02", dry_run=False, stage=False, include_path=[],
    )
    rc = f5.cmd_certify(args)
    assert rc == 0
    assert seen == {"eval_log_override": None, "no_rerun": False, "denominator": DENOM978}
    assert not (tmp_path / ".planning" / ".f5_eval.log").exists()


def test_certify_injection_passes_flags(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _write_fixture(tmp_path)
    seen = {}
    monkeypatch.setattr(f5, "check_worktree", lambda *a, **k: None)
    monkeypatch.setattr(f5, "head_sha", lambda root: TEST_SHA)
    monkeypatch.setattr(f5, "commit_info", lambda *a, **k: _commit())
    monkeypatch.setattr(f5, "collect_denominator", lambda root: DENOM978)
    monkeypatch.setattr(
        f5, "obtain_eval_metrics",
        lambda p, eval_log_override=None, no_rerun=False, denominator=None, **kw:
            seen.update(eval_log_override=eval_log_override, no_rerun=no_rerun, max_age_s=kw.get("max_age_s"))
            or _metrics(passed=978),
    )
    monkeypatch.setattr(
        f5, "apply_certify",
        lambda *a, **k: f5.CertifyResult("v10.1.0", "v10.1.1", 3, "NEW-TICKET", [], ""),
    )
    args = argparse.Namespace(
        root=str(tmp_path), manifest=str(tmp_path / ".planning" / "m.json"),
        allow_dirty_path=[], commit="a" * 40, c4_status=None, denominator=None,
        eval_log=".planning/.f5_eval.log", no_eval_rerun=True, eval_max_age=120.0,
        next="siguiente.", date="2026-01-02", dry_run=False, stage=False, include_path=[],
    )
    assert f5.cmd_certify(args) == 0
    assert seen == {"eval_log_override": ".planning/.f5_eval.log", "no_rerun": True, "max_age_s": 120.0}


def test_parse_eval_metrics_rejects_score_embedded_in_duration_without_label() -> None:
    """[C5-196-HARDENING H1] sin `Score` válido no se acepta `1.000s`."""
    with pytest.raises(f5.F5Error):
        f5.parse_eval_metrics("978 passed, 0 failed in 1.000s")


def test_parse_eval_metrics_bare_score_on_own_line_fallback() -> None:
    """[C5-196-HARDENING H1] fallback anclado a línea propia con solo `x.yyy`."""
    m = f5.parse_eval_metrics("978 passed, 0 failed\n1.000\n")
    assert (m.passed, m.failed, m.skipped, m.score) == (978, 0, 0, "1.000")


def test_read_eval_log_rejects_nan_max_age(tmp_path: Path) -> None:
    """[C5-196-HARDENING H2] `nan` no puede esquivar la frescura."""
    p = _write_log(tmp_path)
    old = 1000.0
    os.utime(p, (old, old))
    with pytest.raises(f5.F5Error):
        f5.read_eval_log(p, max_age_s=float("nan"), now=old + 9999)


def test_read_eval_log_rejects_negative_max_age(tmp_path: Path) -> None:
    """[C5-196-HARDENING H2] `max_age_s` negativo → F5Error."""
    p = _write_log(tmp_path)
    with pytest.raises(f5.F5Error):
        f5.read_eval_log(p, max_age_s=-1.0, now=p.stat().st_mtime)


def test_read_eval_log_inf_max_age_disables_stale(tmp_path: Path) -> None:
    """[C5-196-HARDENING H2] `inf` explícito mapea a `None` (desactivar)."""
    p = _write_log(tmp_path)
    old = 1000.0
    os.utime(p, (old, old))
    m = f5.read_eval_log(p, max_age_s=float("inf"), now=old + 10**9)
    assert m.passed == 978 and m.score == "1.000"


# ---- reconcile bug fix -----------------------------------------------------
def test_reconcile_without_eval_works_documental(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _write_fixture(tmp_path)
    seen = {}
    monkeypatch.setattr(
        f5, "apply_reconcile",
        lambda paths, **kw: seen.update(kw) or "",
    )
    # no se exige log; obtain no se llama
    monkeypatch.setattr(f5, "obtain_eval_metrics", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no debe")))
    args = argparse.Namespace(
        root=str(tmp_path), manifest=str(tmp_path / ".planning" / "m.json"),
        to="v10.1.0", note="n", date="2026-01-02", dry_run=True, stage=False,
        eval_log=None, no_eval_rerun=False, eval_max_age=300.0,
    )
    assert f5.cmd_reconcile(args) == 0
    assert seen["metrics"] is None and seen["denominator"] is None


def test_reconcile_eval_log_default_is_none() -> None:
    parser = f5.build_parser()
    args = parser.parse_args(["reconcile", "--to", "v10.1.0"])
    assert args.eval_log is None  # bug `if args.eval_log` siempre truthy arreglado
    assert args.no_eval_rerun is False
    assert args.eval_max_age == float(f5.DEFAULT_EVAL_MAX_AGE_S)


def test_reconcile_metrics_only_explicit(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _write_fixture(tmp_path)
    called = {"obtain": 0}
    monkeypatch.setattr(f5, "apply_reconcile", lambda paths, **kw: "")
    monkeypatch.setattr(f5, "collect_denominator", lambda root: DENOM978)
    def fake_obtain(*a, **k):
        called["obtain"] += 1
        return _metrics(passed=978)
    monkeypatch.setattr(f5, "obtain_eval_metrics", fake_obtain)
    args = argparse.Namespace(
        root=str(tmp_path), manifest=str(tmp_path / ".planning" / "m.json"),
        to="v10.1.0", note="n", date="2026-01-02", dry_run=True, stage=False,
        eval_log=None, no_eval_rerun=True, eval_max_age=300.0,
    )
    assert f5.cmd_reconcile(args) == 0
    assert called["obtain"] == 1


# ---- backfill no auto-activación -------------------------------------------
def test_backfill_stale_f5_eval_log_present_does_not_activate(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _write_fixture(tmp_path)
    p = _write_log(tmp_path)
    os.utime(p, (1000.0, 1000.0))  # stale canonical presente
    seen = {}
    monkeypatch.setattr(f5, "load_manifest", lambda path: {"entries": []})
    monkeypatch.setattr(f5, "obtain_eval_metrics", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no debe")))
    monkeypatch.setattr(
        f5, "apply_backfill",
        lambda paths, **kw: seen.update(kw) or f5.BackfillResult("v10.1.0", 1, 1, [], ""),
    )
    args = argparse.Namespace(
        root=str(tmp_path), manifest=str(p.parent / "m.json"),
        collect_denominators=False, collect_only=False, date="2026-01-02",
        dry_run=True, stage=False, eval_log=None, no_eval_rerun=False, eval_max_age=300.0,
    )
    assert f5.cmd_backfill(args) == 0
    assert seen["metrics"] is None and seen["denominator"] is None


# ---- 14 casos negativos obligatorios (resumen explícito) -------------------
def test_neg_01_certify_log_missing(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    with pytest.raises(f5.F5Error):
        f5.obtain_eval_metrics(paths, eval_log_override=None, no_rerun=True, denominator=DENOM978)


def test_neg_02_injection_stale(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path); p = _write_log(tmp_path)
    os.utime(p, (1000.0, 1000.0))
    with pytest.raises(f5.F5Error, match="stale"):
        f5.obtain_eval_metrics(paths, eval_log_override=None, no_rerun=True, denominator=DENOM978, now=99999.0, max_age_s=300)


def test_neg_03_stale_perfect_content_rejected(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path); p = _write_log(tmp_path)
    os.utime(p, (1000.0, 1000.0))
    with pytest.raises(f5.F5Error, match="stale"):
        f5.obtain_eval_metrics(paths, eval_log_override=None, no_rerun=True, denominator=DENOM978, now=99999.0, max_age_s=300)


def test_neg_04_fresh_but_passed_not_total(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    monkeypatch.setattr(f5, "run_eval_and_capture", lambda root, timeout=900: _metrics(passed=977))
    with pytest.raises(f5.F5Error):
        f5.obtain_eval_metrics(paths, eval_log_override=None, no_rerun=False, denominator=DENOM978)


def test_neg_05_non_canonical_path(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    outside = tmp_path.parent / "x.log"; outside.write_text(SAMPLE_EVAL, encoding="utf-8")
    with pytest.raises(f5.F5Error, match="fuera de la raíz"):
        f5.obtain_eval_metrics(paths, eval_log_override=outside, no_rerun=True, denominator=None, max_age_s=None)


def test_neg_06_unparseable(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path); _write_log(tmp_path, content="nada")
    with pytest.raises(f5.F5Error):
        f5.obtain_eval_metrics(paths, eval_log_override=None, no_rerun=True, denominator=DENOM978, max_age_s=None)


def test_neg_06b_missing_score(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path); _write_log(tmp_path, content="978 passed\nsin score")
    with pytest.raises(f5.F5Error):
        f5.obtain_eval_metrics(paths, eval_log_override=None, no_rerun=True, denominator=DENOM978, max_age_s=None)


def test_neg_06c_missing_passed(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path); _write_log(tmp_path, content="Score : 1.000\nsin passed")
    with pytest.raises(f5.F5Error):
        f5.obtain_eval_metrics(paths, eval_log_override=None, no_rerun=True, denominator=DENOM978, max_age_s=None)


def test_neg_07_eval_interno_exit_nonzero(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    _patch_run(monkeypatch, _FakeProc(1, "977 passed, 1 failed", "Score 0.999"))
    with pytest.raises(f5.F5Error):
        f5.obtain_eval_metrics(paths, eval_log_override=None, no_rerun=False, denominator=DENOM978)


def test_neg_08_npx_or_uv_missing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    _patch_run(monkeypatch, exc=FileNotFoundError("npx"))
    with pytest.raises(f5.F5Error):
        f5.obtain_eval_metrics(paths, eval_log_override=None, no_rerun=False, denominator=DENOM978)


def test_neg_09_failed_and_skipped(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    monkeypatch.setattr(f5, "run_eval_and_capture", lambda root, timeout=900: _metrics(passed=978, skipped=1))
    with pytest.raises(f5.F5Error):
        f5.obtain_eval_metrics(paths, eval_log_override=None, no_rerun=False, denominator=DENOM978)


def test_neg_10_score_not_1(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    monkeypatch.setattr(f5, "run_eval_and_capture", lambda root, timeout=900: _metrics(passed=978, score="1.0000"))
    # score "1.0000" != "1.000" → rechaza (estricto); usamos 0.999 para caso claro
    monkeypatch.setattr(f5, "run_eval_and_capture", lambda root, timeout=900: _metrics(passed=978, score="0.999"))
    with pytest.raises(f5.F5Error):
        f5.obtain_eval_metrics(paths, eval_log_override=None, no_rerun=False, denominator=DENOM978)


def test_neg_11_passed_not_total(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    monkeypatch.setattr(f5, "run_eval_and_capture", lambda root, timeout=900: _metrics(passed=1))
    with pytest.raises(f5.F5Error):
        f5.obtain_eval_metrics(paths, eval_log_override=None, no_rerun=False, denominator=DENOM978)


def test_neg_12_total_stale_denominator(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    monkeypatch.setattr(f5, "run_eval_and_capture", lambda root, timeout=900: _metrics(passed=978))
    # `--denominator` viejo → total != passed → fail-closed
    with pytest.raises(f5.F5Error):
        f5.obtain_eval_metrics(paths, eval_log_override=None, no_rerun=False, denominator="9999 (9994 tests/ + 5 scripts/)")
    # denominador incoherente (total != tests+scripts) → DenominatorError
    with pytest.raises(f5.DenominatorError):
        f5.parse_denominator("978 (900 tests/ + 5 scripts/)")


def test_neg_13_f5_result_env_not_source(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    (tmp_path / ".planning" / ".f5_result.env").write_text("F5_TICKET=X\nF5_VERSION=v9.9.9\n", encoding="utf-8")
    monkeypatch.setattr(f5, "run_eval_and_capture", lambda root, timeout=900: _metrics(passed=978))
    m = f5.obtain_eval_metrics(paths, eval_log_override=None, no_rerun=False, denominator=DENOM978)
    assert m.passed == 978 and m.score == "1.000"


def test_neg_14_reconcile_without_eval_no_log(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _write_fixture(tmp_path)
    monkeypatch.setattr(f5, "apply_reconcile", lambda paths, **kw: "")
    args = argparse.Namespace(
        root=str(tmp_path), manifest=str(tmp_path / ".planning" / "m.json"),
        to="v10.1.0", note="n", date=None, dry_run=True, stage=False,
        eval_log=None, no_eval_rerun=False, eval_max_age=300.0,
    )
    assert f5.cmd_reconcile(args) == 0


# ---- O1: --collect-only NO es guardia sin --collect-denominators -------------
def test_o1_m1_collect_only_alone_does_not_prevent_backfill(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """O1-M1 (mordida): `--collect-only` solo NO protege; apply_backfill corre.

    Congela el comportamiento real y engañoso. Si este pin falla porque
    apply_backfill ya no se ejecuta, NO lo borres: en el MISMO commit cambia
    el help de --collect-only (hoy advierte "solo, no protege") y este pin.
    """
    seen = {"apply": 0, "collect": 0}
    monkeypatch.setattr(
        f5, "collect_backfill_denominators",
        lambda *a, **k: seen.__setitem__("collect", seen["collect"] + 1),
    )
    monkeypatch.setattr(f5, "load_manifest", lambda path: {"entries": []})
    monkeypatch.setattr(
        f5, "apply_backfill",
        lambda paths, **kw: seen.__setitem__("apply", seen["apply"] + 1)
        or f5.BackfillResult("v10.1.0", 1, 1, [], ""),
    )
    args = argparse.Namespace(
        root=str(tmp_path), manifest=str(tmp_path / ".planning" / "m.json"),
        collect_denominators=False, collect_only=True, date="2026-01-02",
        dry_run=True, stage=False, eval_log=None, no_eval_rerun=False,
        eval_max_age=300.0,
    )
    assert f5.cmd_backfill(args) == 0
    assert seen == {"apply": 1, "collect": 0}   # ni protege ni recolecta


def test_o1_m2_collect_only_with_collect_denominators_stops_before_backfill(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """O1-M2: con ambas flags solo se actualiza el manifest; no hay sync."""
    seen = {"collect": 0}
    monkeypatch.setattr(
        f5, "collect_backfill_denominators",
        lambda *a, **k: seen.__setitem__("collect", seen["collect"] + 1),
    )
    monkeypatch.setattr(
        f5, "load_manifest",
        lambda path: pytest.fail("load_manifest no debe ejecutarse tras --collect-only"),
    )
    monkeypatch.setattr(
        f5, "apply_backfill",
        lambda paths, **kw: pytest.fail("apply_backfill no debe ejecutarse con --collect-only"),
    )
    args = argparse.Namespace(
        root=str(tmp_path), manifest=str(tmp_path / ".planning" / "m.json"),
        collect_denominators=True, collect_only=True, date="2026-01-02",
        dry_run=True, stage=False, eval_log=None, no_eval_rerun=False,
        eval_max_age=300.0,
    )
    assert f5.cmd_backfill(args) == 0
    assert seen["collect"] == 1


# ---- O2: `format_help()` no deja flags con nombre y sin descripción ---------
_OPTION_LINE = re.compile(
    r"^(?P<indent>\s+)(?P<flags>-\S.*?)(?:\s{2,}(?P<desc>\S.*))?$"
)
_HELP_HEADERS = {"options:", "optional arguments:"}  # 3.10+ / <3.10


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def _flags_without_description(help_text: str) -> list[str]:
    """Flags cuya entrada de help no tiene descripción (ni inline ni envuelta)."""
    lines = help_text.splitlines()
    start = next(
        (i for i, line in enumerate(lines) if line.strip() in _HELP_HEADERS), None
    )
    if start is None:
        return ["<falta sección 'options:'>"]
    missing: list[str] = []
    i = start + 1
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        match = _OPTION_LINE.match(line)
        if not match:
            i += 1
            continue
        if match.group("desc"):
            i += 1
            continue
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        if nxt.strip() and _indent(nxt) > _indent(line):
            i += 2  # descripción envuelta en la línea siguiente
            continue
        missing.append(match.group("flags").strip())
        i += 1
    return missing


def _subparser(parser: argparse.ArgumentParser, name: str):
    action = next(
        a for a in parser._actions if isinstance(a, argparse._SubParsersAction)
    )
    return action.choices[name]


@pytest.mark.parametrize("command", ["reconcile", "backfill"])
def test_o2_help_renders_every_flag_with_description(command: str, capsys) -> None:
    """O2: `format_help()` no deja flags con nombre y sin descripción."""
    with pytest.raises(SystemExit) as exc:
        f5.main([command, "--help"])
    assert exc.value.code == 0
    text = capsys.readouterr().out
    assert _flags_without_description(text) == [], (
        f"{command}: flags renderizados sin descripción: "
        f"{_flags_without_description(text)}"
    )


@pytest.mark.parametrize("command", ["reconcile", "backfill"])
def test_o2_every_action_has_non_empty_help(command: str) -> None:
    sub = _subparser(f5.build_parser(), command)
    undocumented = [
        action.option_strings
        for action in sub._actions
        if action.option_strings and not (action.help or "").strip()
    ]
    assert undocumented == []


RECONCILE_HELP = {
    "--note": "Texto de Reconciliación documental y *Last updated*; no crea hitos.",
    "--date": "Fecha ISO para *Last updated*; default: hoy.",
    "--dry-run": "Imprime diff; no escribe ni stagea.",
    "--stage": "Stagea DOCUMENTO_MAESTRO, STATE y ROADMAP; no con --dry-run.",
}
BACKFILL_HELP = {
    "--date": "Fecha ISO para *Last updated*; default: hoy.",
    "--collect-denominators": "Recalcula denominador por commit y lo guarda en el manifest.",
    "--collect-only": "Junto a --collect-denominators: actualiza manifest y sale; solo, no protege.",
    "--dry-run": "Imprime diff; no escribe ni stagea.",
    "--stage": "Stagea los 3 .md + manifest; no con --dry-run.",
}


@pytest.mark.parametrize(
    "command,expected",
    [("reconcile", RECONCILE_HELP), ("backfill", BACKFILL_HELP)],
)
def test_o2_help_texts_are_exact(command: str, expected: dict[str, str], capsys) -> None:
    with pytest.raises(SystemExit):
        f5.main([command, "--help"])
    flat = " ".join(capsys.readouterr().out.split())  # inmune al wrapping
    for flag, text in expected.items():
        # admite metavar opcional: "--note NOTE Texto..." / "--dry-run Texto..."
        pattern = rf"{re.escape(flag)}(\s+[A-Z][A-Z0-9_-]*)?\s+{re.escape(text)}"
        assert re.search(pattern, flat), f"{command}: help de {flag} no coincide"


# ---- C2: colateral registrado (fuera de C5-201), sin tocar certify ----------
CERTIFY_UNDOCUMENTED = frozenset(
    {"--date", "--denominator", "--c4-status", "--dry-run", "--stage"}
)


def test_c2_certify_undocumented_flags_are_registered() -> None:
    """Colateral C2 (fuera de C5-201): flags de certify sin help, congelados."""
    sub = _subparser(f5.build_parser(), "certify")
    undocumented = {
        option
        for action in sub._actions
        if action.option_strings and not (action.help or "").strip()
        for option in action.option_strings
    }
    assert undocumented == CERTIFY_UNDOCUMENTED, (
        "Si documentaste un flag de certify, actualiza este pin y el registro "
        "de colaterales. Si añadiste uno nuevo, regístralo antes de certificar."
    )


# ===========================================================================
# [BOT-BUILD-F5-DOC-SYNC-SKIP-MARK-001] Skip marcado:
# `integration-sin-credenciales` como ÚNICO skip certificable (doctrina M4-003).
# ===========================================================================
MARKED_SKIP = (
    "SKIPPED [1] tests/test_fix_e_firestore_parity_guard.py:53: "
    "integration-sin-credenciales: Sin credenciales/conectividad GCP"
)
MARKED_EVAL = (
    "977 passed, 0 failed, 1 skipped in 85s\n"
    + MARKED_SKIP
    + f"\nCommit SHA : {TEST_SHA}\nScore : 0.999"
)


def _skip_eval(reason: str, *, skipped: int = 1, passed: int = 977) -> str:
    return (
        f"{passed} passed, 0 failed, {skipped} skipped in 85s\n"
        f"SKIPPED [1] tests/a.py:1: {reason}\n"
        f"Commit SHA : {TEST_SHA}\n"
        "Score : 0.999"
    )


def test_parse_eval_metrics_marked_skip_evidence() -> None:
    m = f5.parse_eval_metrics(MARKED_EVAL)
    assert (m.passed, m.failed, m.skipped, m.score) == (977, 0, 1, "0.999")
    assert (m.skipped_marked, m.skipped_unmarked) == (1, 0)
    f5.validate_eval(m, DENOM978)


def test_parse_eval_metrics_aggregated_skip_count() -> None:
    raw = (
        "976 passed, 0 failed, 2 skipped in 85s\n"
        "SKIPPED [2] tests/x.py:10: integration-sin-credenciales: sin GCP\n"
        f"Commit SHA : {TEST_SHA}\n"
        "Score : 0.998"
    )
    m = f5.parse_eval_metrics(raw)
    assert (m.skipped, m.skipped_marked, m.skipped_unmarked) == (2, 2, 0)
    f5.validate_eval(m, DENOM978)


def test_validate_unmarked_skip_rejected() -> None:
    raw = (
        "977 passed, 0 failed, 1 skipped\n"
        "SKIPPED [1] tests/a.py:1: otro motivo\n"
        f"Commit SHA : {TEST_SHA}\nScore : 0.999"
    )
    m = f5.parse_eval_metrics(raw)
    assert m.skipped_unmarked == 1
    with pytest.raises(f5.F5Error, match="marca"):
        f5.validate_eval(m, DENOM978)


def test_validate_skip_without_reason_evidence_rejected() -> None:
    m = f5.parse_eval_metrics(
        "977 passed, 0 failed, 1 skipped\n"
        f"Commit SHA : {TEST_SHA}\nScore : 0.999"
    )
    assert (m.skipped, m.skipped_marked, m.skipped_unmarked) == (1, 0, 0)
    with pytest.raises(f5.F5Error, match="-rs"):
        f5.validate_eval(m, DENOM978)


@pytest.mark.parametrize(
    "reason",
    [
        "Integration-Sin-Credenciales: x",  # case-sensitive
        "motivo integration-sin-credenciales",  # no es prefijo
        "integration-sin-credenciales-extra: x",  # sufijo no admitido
        "integration-sin-credencialesGCP",  # sin separador
    ],
)
def test_validate_marker_must_be_exact_prefix(reason: str) -> None:
    m = f5.parse_eval_metrics(_skip_eval(reason))
    assert m.skipped_unmarked == 1
    with pytest.raises(f5.F5Error, match="marca"):
        f5.validate_eval(m, DENOM978)


def test_validate_mixed_marked_and_unmarked_rejected() -> None:
    raw = (
        "976 passed, 0 failed, 2 skipped\n"
        "SKIPPED [1] tests/a.py:1: integration-sin-credenciales: sin GCP\n"
        "SKIPPED [1] tests/b.py:2: otro motivo\n"
        f"Commit SHA : {TEST_SHA}\n"
        "Score : 0.998"
    )
    m = f5.parse_eval_metrics(raw)
    assert (m.skipped, m.skipped_marked, m.skipped_unmarked) == (2, 1, 1)
    with pytest.raises(f5.F5Error, match="marca"):
        f5.validate_eval(m, DENOM978)


@pytest.mark.parametrize(
    "raw",
    [
        "977 passed, 0 failed, 1 skipped\n"
        "SKIPPED [2] tests/a.py:1: integration-sin-credenciales: x\nScore : 1.000",
        "976 passed, 0 failed, 2 skipped\n"
        "SKIPPED [1] tests/a.py:1: integration-sin-credenciales: x\nScore : 1.000",
        "978 passed, 0 failed\n"
        "SKIPPED [1] tests/a.py:1: integration-sin-credenciales: x\nScore : 1.000",
    ],
)
def test_validate_inconsistent_skip_counts_rejected(raw: str) -> None:
    m = f5.parse_eval_metrics(raw + f"\nCommit SHA : {TEST_SHA}")
    with pytest.raises(f5.F5Error, match="Conteo|inconsistente"):
        f5.validate_eval(m, DENOM978)


def test_validate_failed_with_marked_skip_rejected() -> None:
    m = f5.EvalMetrics(
        passed=977, failed=1, skipped=1, score="1.000", sha=TEST_SHA,
        skipped_marked=1, skipped_unmarked=0,
    )
    with pytest.raises(f5.F5Error, match="failed"):
        f5.validate_eval(m, DENOM978)


def test_validate_score_below_one_with_marked_skip_rejected() -> None:
    # Nuevo contrato: 977/978 con 1 skipped marcado ⇒ Score 0.999 VÁLIDO
    # (skips incluidos en el denominador). El guard de 0.9 bloquea exceso de skips.
    valid = f5.EvalMetrics(
        passed=977, failed=0, skipped=1, score="0.999", sha=TEST_SHA,
        skipped_marked=1, skipped_unmarked=0,
    )
    f5.validate_eval(valid, DENOM978)
    excess = f5.EvalMetrics(
        passed=800, failed=0, skipped=178, score="0.818", sha=TEST_SHA,
        skipped_marked=178, skipped_unmarked=0,
    )
    with pytest.raises(f5.F5Error, match="guard|exceso de skips"):
        f5.validate_eval(excess, DENOM978)


def test_validate_denominator_mismatch_with_marked_skip_rejected() -> None:
    m = f5.EvalMetrics(
        passed=976, failed=0, skipped=1, score="1.000", sha=TEST_SHA,
        skipped_marked=1, skipped_unmarked=0,
    )
    with pytest.raises(f5.F5Error, match="denominador"):
        f5.validate_eval(m, DENOM978)


def test_obtain_marked_skip_log_accepted(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    log = _write_log(tmp_path, content=MARKED_EVAL)
    m = f5.obtain_eval_metrics(
        paths, eval_log_override=log, denominator=DENOM978, max_age_s=None
    )
    assert (m.skipped, m.skipped_marked, m.skipped_unmarked) == (1, 1, 0)


def test_certify_marked_skip_renders_honest_counts(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    metrics = f5.EvalMetrics(
        passed=977, failed=0, skipped=1, score="0.999", sha=TEST_SHA,
        skipped_marked=1, skipped_unmarked=0,
    )
    f5.apply_certify(
        paths,
        commit=_commit(),
        denominator=DENOM978,
        metrics=metrics,
        next_text="siguiente.",
        date_str="2026-01-02",
    )
    doc_text = paths.doc.read_text(encoding="utf-8")
    new_lines = [line for line in doc_text.splitlines() if "NEW-TICKET" in line]
    assert len(new_lines) == 2  # hito + fila de matriz
    for line in new_lines:
        assert "0 skipped" not in line
        assert "978/978 PASSED" not in line
        assert f"SHA {TEST_SHA}" in line
        assert "pytest 977 passed / 0 failed / 0 errors / 1 skipped" in line
        assert "Score 0.999 (skips incluidos)" in line
    header = doc_text.splitlines()[0]
    assert "0 skipped" not in header
    assert "977/978 items puntuables PASSED" in header
    assert "1 skipped (integration-sin-credenciales)" in header
    assert f"SHA {TEST_SHA}" in header
    roadmap = paths.roadmap.read_text(encoding="utf-8")
    bullet = next(line for line in roadmap.splitlines() if "NEW-TICKET" in line)
    assert "0 skipped" not in bullet
    assert "pytest 977 passed / 0 failed / 0 errors / 1 skipped" in bullet


M4_LINE = (
    "Cifras canónicas (M4-003, vigente post-v10.1.0): **978 recolectados = "
    "973 tests/ + 5 scripts/**. 0 skipped. 978 items puntuables = denominador del Score."
)


def test_update_m4_canonical_marks_skipped() -> None:
    lines = [M4_LINE]
    f5._update_m4_canonical(lines, "v10.1.1", DENOM978, skipped=1)
    assert "0 skipped" not in lines[0]
    assert "1 skipped (integration-sin-credenciales)" in lines[0]


def test_update_m4_canonical_without_skip_preserves_zero_skipped() -> None:
    lines = [M4_LINE]
    f5._update_m4_canonical(lines, "v10.1.1", DENOM978)
    assert "0 skipped" in lines[0]


def test_pin_agent_cli_eval_emits_skip_reasons(tmp_path: Path) -> None:
    text = (ROOT / "bin" / "agent-cli.js").read_text(encoding="utf-8")
    matches = re.findall(r'spawnSync\(\s*"uv",\s*\[([^\]]*)\]', text)
    run_args = next((m for m in matches if '"-rs"' in m), None)
    assert run_args is not None, "no se encontró la invocación de pytest de eval"
    assert '"-rs"' in run_args
    assert '"--tb=no"' in run_args and '"-q"' in run_args
    assert "--junitxml=" in run_args

    # Arnés sintético (helpers no recolectados; denominador 1942 intacto):
    # 9 passed, 1 skipped, 2 subtests → conservación 10 == collected y Score 0.900.
    from tests.eval_harness_probe import run_synthetic_eval

    ansi = re.compile(r"\x1b\[[0-9;]*m")
    ok = run_synthetic_eval(tmp_path / "ok", "ok")
    out = ansi.sub("", ok.stdout)
    assert ok.returncode == 0, out + ok.stderr
    assert "GATE PASSED" in out
    assert "Tests collected  : 10 (10 tests/ + 0 scripts/)" in out
    assert "Tests passed     : 9" in out
    assert "Subtests passed  : 2 (aparte; no suman al denominador)" in out
    assert "Conservation" in out and "OK" in out
    assert "Score            : 0.900 = 9/10 (skips incluidos" in out

    skips = run_synthetic_eval(tmp_path / "skips", "skips_only")
    out_skips = ansi.sub("", skips.stdout)
    assert skips.returncode == 0, out_skips + skips.stderr
    assert "Score            : 0.950 = 19/20 (skips incluidos" in out_skips
    assert "SKIPPED [1] tests/test_fake.py:1: integration-sin-credenciales" in out_skips

    failure = run_synthetic_eval(tmp_path / "failure", "failure")
    out_failure = ansi.sub("", failure.stdout)
    assert failure.returncode == 1
    assert "failed+errors=1 (gate duro exige 0)" in out_failure

    empty = run_synthetic_eval(tmp_path / "empty", "empty")
    assert empty.returncode == 1
    assert "colección vacía (collected == 0)" in ansi.sub("", empty.stdout)

    conservation = run_synthetic_eval(tmp_path / "conservation", "conservation")
    assert conservation.returncode == 1
    assert "conservación rota" in ansi.sub("", conservation.stdout)

    excess = run_synthetic_eval(tmp_path / "excess", "excess_skips")
    assert excess.returncode == 1
    assert "guard contra exceso de skips" in ansi.sub("", excess.stdout)

    mismatch = run_synthetic_eval(tmp_path / "mismatch", "mismatch_declared")
    assert mismatch.returncode == 1
    assert "--collect-only declaró 4 pero se contaron 3" in ansi.sub("", mismatch.stdout)


def test_pin_firestore_guard_skip_reason_is_marked() -> None:
    text = (ROOT / "tests" / "test_fix_e_firestore_parity_guard.py").read_text(
        encoding="utf-8"
    )
    match = re.search(r'pytest\.skip\(f"([^"]*)"', text)
    assert match is not None
    assert match.group(1).startswith(f"{f5.SKIP_MARKER}: ")
