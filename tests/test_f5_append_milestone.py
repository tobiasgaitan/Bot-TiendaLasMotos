"""[C5-214] Pins de `append-milestone` / `reconcile-hito`.

Contratos verificados:
- append-only: hitos 1..N, matriz y STATE/ROADMAP históricos intactos;
- sin bump: la versión es la del header (`version_policy=current`);
- `State.Next` apunta al próximo hito pendiente, no al añadido;
- idempotencia: repetir la misma llamada es no-op SIN eval;
- fail-closed ante conflicto/parcial/desync/denominador;
- journal transaccional con recovery;
- repairs solo de token de versión accidental, con proof_ref exacto.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

MODULE_PATH = (
    Path(__file__).resolve().parents[1] / ".opencode" / "scripts" / "f5_doc_sync.py"
)
spec = importlib.util.spec_from_file_location("f5_doc_sync_append", MODULE_PATH)
assert spec and spec.loader
f5 = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = f5
spec.loader.exec_module(f5)

DENOMINATOR = "978 (973 tests/ + 5 scripts/)"
NEXT_TEXT = "PROXIMO-TICKET (v10.2.0): Próximo hito pendiente"

DOC = """# Doc (v10.1.0)   Versión:  v10.1.0 (OLD-B)   Estado:  PRODUCTION READY / GCP LIVE (Beta) — v10.0.0 PUSH 2026-01-01 · Coherence Score:  1.000 (978/978 items puntuables PASSED, 0 failed, 0 skipped; perímetro canónico: repo completo = 978 items recolectados = 973 tests/ + 5 scripts/)

🚀   Últimos Hitos Consolidados (Línea de Producción)
2. **VIEJO-B (v10.1.0): hito viejo dos** [Implementación: `app/viejo_b.py`. Evidencia: [VIEJO-B] evidencia. Certificación: 978/978 PASSED (denominador M4-003: 978 (973 tests/ + 5 scripts/)); Score 1.000. C4 intacto]
1. **VIEJO-A (v10.0.0): hito viejo uno** [Implementación: `app/viejo_a.py`. Evidencia: [VIEJO-A] evidencia. Certificación: 978/978 PASSED (denominador M4-003: 978 (973 tests/ + 5 scripts/)); Score 1.000. C4 intacto]

📐   Perímetro canónico: el repositorio completo.
Cifras canónicas (M4-003, vigente post-v10.1.0): **978 recolectados = 973 tests/ + 5 scripts/**. 0 skipped. 978 items puntuables = denominador del Score.

📊   Matriz Histórica de Cambios y Estabilidad (v10.47.5 a v10.1.0)
| Versión / Ticket | Componente Afectado | Descripción del Ajuste Quirúrgico y Protección Core |
|------------------|---------------------|-----------------------------------------------------|
| VIEJO-B (v10.1.0) | `app/viejo_b.py` | hito viejo dos. **Denominador REAL: 978 (973 tests/ + 5 scripts/); 978/978 PASSED; Score 1.000.** |
| VIEJO-A (v10.0.0) | `app/viejo_a.py` | hito viejo uno. **Denominador REAL: 978 (973 tests/ + 5 scripts/); 978/978 PASSED; Score 1.000.** |
"""

STATE = """# Estado del Proyecto - Bot-TiendaLasMotos

Versión: v10.1.0 | Hito: VIEJO-B — hito viejo dos | Coherence Score:  1.000 (Certificado vía GSD Framework — 978/978 items puntuables PASSED, 0 failed, 0 skipped; perímetro canónico: repo completo = 978 items recolectados = 973 tests/ + 5 scripts/)

### Current Position
**Phase:** VIEJO-B (v10.1.0) — hito viejo dos.
- **Evidencia:** [VIEJO-B] evidencia
- **Componentes:** `app/viejo_b.py`
- **Certificación:** 978/978 PASSED (denominador M4-003: 978 (973 tests/ + 5 scripts/)); Score 1.000; C4 intacto.
**Status:** CERTIFICADO — F5 COMPLETADO (v10.1.0):
  - **Documento Maestro:** hito 2 agregado a “Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica.
  - **STATE.md / ROADMAP.md:** sincronizados a v10.1.0.
  - **Verificación:** `npx agent-cli eval` → 978/978, Score 1.000.
### Posición anterior (VIEJO-A)
**Phase:** VIEJO-A (v10.0.0) — hito viejo uno.
- **Evidencia:** [VIEJO-A] evidencia
- **Componentes:** `app/viejo_a.py`
- **Certificación:** 978/978 PASSED (denominador M4-003: 978 (973 tests/ + 5 scripts/)); Score 1.000; C4 intacto.
**Status:** CERTIFICADO — F5 COMPLETADO (v10.0.0):
  - **Documento Maestro:** hito 1 agregado a “Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica.
  - **STATE.md / ROADMAP.md:** sincronizados a v10.0.0.
  - **Verificación:** `npx agent-cli eval` → 978/978, Score 1.000.

**Previous:** VIEJO-A (v10.0.0) — hito viejo uno.
**Current:** VIEJO-B (v10.1.0) — hito viejo dos.
**Next:** Pendiente de definición.

---

*Last updated: 2026-01-02 (VIEJO-B completado; hito 2; v10.1.0)*
"""

ROADMAP = """# Roadmap - Bot-TiendaLasMotos

## Tasks Completadas (v10.47.5+)
- [x] **VIEJO-B (v10.1.0): hito viejo dos** [[VIEJO-B] evidencia; componentes: `app/viejo_b.py`. Certificación: 978/978 PASSED (denominador M4-003: 978 (973 tests/ + 5 scripts/)); Score 1.000; C4 intacto.]
- [x] **VIEJO-A (v10.0.0): hito viejo uno** [[VIEJO-A] evidencia; componentes: `app/viejo_a.py`. Certificación: 978/978 PASSED (denominador M4-003: 978 (973 tests/ + 5 scripts/)); Score 1.000; C4 intacto.]

---

*Last updated: 2026-01-02 (VIEJO-B completado; denominador 978 (973 tests/ + 5 scripts/))*
"""


def _write_fixture(tmp_path: Path, doc: str = DOC, state: str = STATE, roadmap: str = ROADMAP):
    (tmp_path / "docs").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".planning").mkdir(parents=True, exist_ok=True)
    (tmp_path / "docs" / "DOCUMENTO_MAESTRO.md").write_text(doc, encoding="utf-8")
    (tmp_path / ".planning" / "STATE.md").write_text(state, encoding="utf-8")
    (tmp_path / ".planning" / "ROADMAP.md").write_text(roadmap, encoding="utf-8")
    return f5.RepoPaths.from_root(tmp_path)


TEST_SHA = "b" * 40


def _metrics(passed: int = 978, failed: int = 0, skipped: int = 0, score: str = "1.000"):
    return f5.EvalMetrics(
        passed=passed, failed=failed, skipped=skipped, score=score, sha=TEST_SHA
    )


def _append(paths, **overrides):
    kwargs = dict(
        ticket="NUEVO-TICKET",
        title="Nuevo hito certificado",
        components="`app/services/x.py`, `tests/test_x.py`",
        evidence="[NUEVO-TICKET] evidencia nueva",
        denominator=DENOMINATOR,
        score="1.000",
        c4_status="C4 intacto.",
        next_text=NEXT_TEXT,
        date_str="2026-01-03",
        metrics=_metrics(),
    )
    kwargs.update(overrides)
    return f5.apply_append_milestone(paths, **kwargs)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


# ── append-milestone ────────────────────────────────────────────────────────
def test_append_happy_path_three_docs_no_bump(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    result = _append(paths)

    assert result.status == "appended"
    assert result.number == 3
    assert result.version == "v10.1.0"  # version_policy=current: NO bump

    doc = _read(paths.doc).splitlines()
    state = _read(paths.state).splitlines()
    roadmap = _read(paths.roadmap).splitlines()

    assert doc[0].startswith("# Doc (v10.1.0)   Versión:  v10.1.0")
    assert any(
        line.startswith("3. **NUEVO-TICKET (v10.1.0): Nuevo hito certificado**")
        for line in doc
    )
    assert any(line.startswith("| NUEVO-TICKET (v10.1.0) |") for line in doc)
    assert any(line.startswith("**Current:** NUEVO-TICKET (v10.1.0)") for line in state)
    assert f"**Next:** {NEXT_TEXT}" in state
    assert any(line.startswith("- [x] **NUEVO-TICKET (v10.1.0)") for line in roadmap)


def test_append_preserves_history_and_push_evidence(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    old_doc = _read(paths.doc).splitlines()
    _append(paths)
    new_doc = _read(paths.doc).splitlines()

    for historical in old_doc[1:]:
        if historical.strip():
            assert historical in new_doc
    assert "v10.0.0 PUSH 2026-01-01" in new_doc[0]
    assert any(line.startswith("2. **VIEJO-B (v10.1.0)") for line in new_doc)


def test_append_noop_is_idempotent_and_needs_no_eval(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    _append(paths)
    before = {p: _read(p) for p in (paths.doc, paths.state, paths.roadmap)}

    # metrics=None: el no-op retorna ANTES de exigir eval.
    second = _append(paths, metrics=None)

    assert second.status == "noop_already_documented"
    assert second.changed_files == []
    assert {p: _read(p) for p in before} == before


def test_cli_noop_does_not_call_eval(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C5-214] Restricción inquebrantable: cero eval en noop."""
    paths = _write_fixture(tmp_path)
    _append(paths)
    monkeypatch.setattr(f5, "check_worktree", lambda *args, **kwargs: None)

    def explode(*args, **kwargs):
        raise AssertionError("obtain_eval_metrics no debe ejecutarse en noop")

    monkeypatch.setattr(f5, "obtain_eval_metrics", explode)
    args = f5.build_parser().parse_args(
        [
            "--root", str(tmp_path),
            "--manifest", str(tmp_path / "manifest.json"),
            "append-milestone",
            "--ticket", "NUEVO-TICKET",
            "--title", "Nuevo hito certificado",
            "--components", "`app/services/x.py`, `tests/test_x.py`",
            "--evidence", "[NUEVO-TICKET] evidencia nueva",
            "--denominator", DENOMINATOR,
            "--next", NEXT_TEXT,
        ]
    )
    assert f5.cmd_append_milestone(args) == 0


def test_noop_requires_state_next_still_points_to_next_pending(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    _append(paths)
    state = _read(paths.state).replace(
        f"**Next:** {NEXT_TEXT}", "**Next:** PENDIENTE-OTRO", 1
    )
    paths.state.write_text(state, encoding="utf-8")

    with pytest.raises(f5.PartialMilestoneError):
        _append(paths, metrics=None)


def test_append_conflict_when_existing_content_differs(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    _append(paths)
    with pytest.raises(f5.MilestoneConflict):
        _append(paths, title="Otro título distinto")


def test_append_partial_artifacts_raise(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    _append(paths)
    lines = [
        line
        for line in _read(paths.doc).splitlines()
        if not line.startswith("| NUEVO-TICKET")
    ]
    paths.doc.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(f5.PartialMilestoneError):
        _append(paths)


def test_append_desync_raises(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    state = _read(paths.state).replace("Versión: v10.1.0", "Versión: v10.0.0", 1)
    paths.state.write_text(state, encoding="utf-8")
    with pytest.raises(f5.DesyncError):
        _append(paths)


def test_append_rejects_number_collision(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    with pytest.raises(f5.F5Error):
        _append(paths, number=2)


def test_append_rejects_next_same_hito(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    with pytest.raises(f5.F5Error):
        _append(
            paths,
            next_text="NUEVO-TICKET (v10.1.0): Nuevo hito certificado",
        )


def test_append_rejects_next_older_version(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    with pytest.raises(f5.F5Error):
        _append(paths, next_text="OTRO (v10.0.5): pendiente")


def test_append_rejects_denominator_mismatch(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    with pytest.raises(f5.F5Error):
        _append(paths, metrics=_metrics(passed=977))


def test_append_dry_run_writes_nothing(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    before = {p: _read(p) for p in (paths.doc, paths.state, paths.roadmap)}
    result = _append(paths, dry_run=True)
    assert result.status == "appended"
    assert {p: _read(p) for p in before} == before


def test_append_ignores_historical_missing_number(tmp_path: Path) -> None:
    doc = DOC.replace(
        "2. **VIEJO-B (v10.1.0): hito viejo dos**",
        "3. **VIEJO-C (v10.1.0): hito viejo tres**",
    )
    paths = _write_fixture(tmp_path, doc=doc)
    assert f5.parse_doc(_read(paths.doc)).missing_numbers == [2]
    _append(paths)
    assert f5.parse_doc(_read(paths.doc)).missing_numbers == [2]


def test_append_ignores_historical_duplicate_number(tmp_path: Path) -> None:
    lines = DOC.splitlines()
    duplicate = next(line for line in lines if line.startswith("2. **VIEJO-B"))
    heading = next(i for i, line in enumerate(lines) if "Últimos Hitos Consolidados" in line)
    lines.insert(heading + 1, duplicate)
    paths = _write_fixture(tmp_path, doc="\n".join(lines) + "\n")
    assert f5.parse_doc(_read(paths.doc)).duplicated_numbers == [2]
    _append(paths)
    assert f5.parse_doc(_read(paths.doc)).duplicated_numbers == [2]


# ── journal transaccional + recovery ───────────────────────────────────────
def test_transactional_write_postcheck_failure_restores_originals(tmp_path: Path) -> None:
    a = tmp_path / "a.txt"; b = tmp_path / "b.txt"
    a.write_text("A-old", encoding="utf-8")
    b.write_text("B-old", encoding="utf-8")
    journal = tmp_path / "journal.json"

    def failing_postcheck():
        raise RuntimeError("postcheck FAIL")

    with pytest.raises(RuntimeError, match="postcheck FAIL"):
        f5._transactional_write(
            {a: "A-new", b: "B-new"}, journal, postcheck=failing_postcheck
        )
    assert a.read_text(encoding="utf-8") == "A-old"
    assert b.read_text(encoding="utf-8") == "B-old"
    assert not journal.exists()
    assert not list(tmp_path.glob("*.f5tmp"))
    assert not list(tmp_path.glob("*.f5bak"))


def test_transactional_write_success_leaves_no_journal(tmp_path: Path) -> None:
    a = tmp_path / "a.txt"
    b = tmp_path / "b.txt"
    a.write_text("A-old", encoding="utf-8")
    b.write_text("B-old", encoding="utf-8")
    journal = tmp_path / "journal.json"

    f5._transactional_write({a: "A-new", b: "B-new"}, journal)

    assert a.read_text(encoding="utf-8") == "A-new"
    assert b.read_text(encoding="utf-8") == "B-new"
    assert not journal.exists()
    assert not list(tmp_path.glob("*.f5tmp"))
    assert not list(tmp_path.glob("*.f5bak"))


def test_transactional_write_rolls_back_on_replace_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    a = tmp_path / "a.txt"
    b = tmp_path / "b.txt"
    a.write_text("A-old", encoding="utf-8")
    b.write_text("B-old", encoding="utf-8")
    journal = tmp_path / "journal.json"
    real_replace = f5.os.replace
    calls = {"n": 0}

    def flaky_replace(src, dst):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("crash simulado entre reemplazos")
        return real_replace(src, dst)

    monkeypatch.setattr(f5.os, "replace", flaky_replace)
    with pytest.raises(OSError):
        f5._transactional_write({a: "A-new", b: "B-new"}, journal)

    assert a.read_text(encoding="utf-8") == "A-old"
    assert b.read_text(encoding="utf-8") == "B-old"
    assert not journal.exists()


def test_recovery_rolls_back_interrupted_transaction(tmp_path: Path) -> None:
    a = tmp_path / "a.txt"
    b = tmp_path / "b.txt"
    a.write_text("A-old", encoding="utf-8")
    b.write_text("B-old", encoding="utf-8")
    journal = tmp_path / "journal.json"
    entries = []
    for path, new_text in ((a, "A-new"), (b, "B-new")):
        original = path.read_text(encoding="utf-8")
        tmp = path.with_name(path.name + ".f5tmp")
        backup = path.with_name(path.name + ".f5bak")
        tmp.write_text(new_text, encoding="utf-8")
        backup.write_text(original, encoding="utf-8")
        entries.append(
            {
                "path": str(path),
                "tmp": str(tmp),
                "backup": str(backup),
                "original_exists": True,
                "original_sha256": f5._sha256_text(original),
                "new_sha256": f5._sha256_text(new_text),
            }
        )
    # Crash simulado: `a` ya fue reemplazado, `b` todavía no.
    a.write_text("A-new", encoding="utf-8")
    journal.write_text(
        json.dumps({"state": "prepared", "entries": entries}), encoding="utf-8"
    )

    f5.recover_pending_transaction(journal)

    assert a.read_text(encoding="utf-8") == "A-old"
    assert b.read_text(encoding="utf-8") == "B-old"
    assert not journal.exists()
    assert not list(tmp_path.glob("*.f5tmp"))
    assert not list(tmp_path.glob("*.f5bak"))


# ── reconcile-hito ─────────────────────────────────────────────────────────
def test_reconcile_completes_partial_artifacts_with_proof_ref(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    _append(paths)
    lines = [
        line
        for line in _read(paths.doc).splitlines()
        if not line.startswith("| NUEVO-TICKET")
    ]
    paths.doc.write_text("\n".join(lines) + "\n", encoding="utf-8")

    result = f5.apply_reconcile_hito(
        paths,
        ticket="NUEVO-TICKET",
        title="Nuevo hito certificado",
        components="`app/services/x.py`, `tests/test_x.py`",
        evidence="[NUEVO-TICKET] evidencia nueva",
        denominator=DENOMINATOR,
        score="1.000",
        c4_status="C4 intacto.",
        next_text=NEXT_TEXT,
        date_str="2026-01-04",
        number=3,
        version="v10.1.0",
        allow_partial_artifacts=True,
        proof_ref="commit:abc123",
        metrics=_metrics(),
    )

    assert result.status == "reconciled"
    assert any(
        line.startswith("| NUEVO-TICKET (v10.1.0) |")
        for line in _read(paths.doc).splitlines()
    )


def test_reconcile_completes_partial_state_artifacts_with_proof_ref(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    _append(paths)
    lines = _read(paths.state).splitlines()
    phase_i = next(i for i, line in enumerate(lines) if line.startswith("**Phase:** NUEVO-TICKET"))
    components_i = next(i for i in range(phase_i, len(lines)) if lines[i].startswith("- **Componentes:**"))
    del lines[components_i]
    paths.state.write_text("\n".join(lines) + "\n", encoding="utf-8")

    result = f5.apply_reconcile_hito(
        paths,
        ticket="NUEVO-TICKET",
        title="Nuevo hito certificado",
        components="`app/services/x.py`, `tests/test_x.py`",
        evidence="[NUEVO-TICKET] evidencia nueva",
        denominator=DENOMINATOR,
        score="1.000",
        c4_status="C4 intacto.",
        next_text=NEXT_TEXT,
        date_str="2026-01-04",
        number=3,
        version="v10.1.0",
        allow_partial_artifacts=True,
        proof_ref="commit:abc123",
        metrics=_metrics(),
    )
    assert result.status == "reconciled"
    assert (
        "- **Componentes:** `app/services/x.py`, `tests/test_x.py`"
        in _read(paths.state).splitlines()
    )


def test_reconcile_conflicting_existing_content_raises(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    _append(paths)
    state = _read(paths.state).replace(
        "- **Componentes:** `app/services/x.py`, `tests/test_x.py`",
        "- **Componentes:** contenido conflictivo",
        1,
    )
    paths.state.write_text(state, encoding="utf-8")

    with pytest.raises(f5.MilestoneConflict):
        f5.apply_reconcile_hito(
            paths,
            ticket="NUEVO-TICKET",
            title="Nuevo hito certificado",
            components="`app/services/x.py`, `tests/test_x.py`",
            evidence="[NUEVO-TICKET] evidencia nueva",
            denominator=DENOMINATOR,
            score="1.000",
            c4_status="C4 intacto.",
            next_text=NEXT_TEXT,
            date_str="2026-01-04",
            number=3,
            version="v10.1.0",
            allow_partial_artifacts=True,
            proof_ref="commit:abc123",
            metrics=_metrics(),
        )


def test_reconcile_partial_without_proof_ref_raises(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    _append(paths)
    lines = [
        line
        for line in _read(paths.doc).splitlines()
        if not line.startswith("| NUEVO-TICKET")
    ]
    paths.doc.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(f5.PartialMilestoneError):
        f5.apply_reconcile_hito(
            paths,
            ticket="NUEVO-TICKET",
            title="Nuevo hito certificado",
            components="`app/services/x.py`, `tests/test_x.py`",
            evidence="[NUEVO-TICKET] evidencia nueva",
            denominator=DENOMINATOR,
            score="1.000",
            c4_status="C4 intacto.",
            next_text=NEXT_TEXT,
            date_str="2026-01-04",
            number=3,
            version="v10.1.0",
            metrics=_metrics(),
        )


def test_reconcile_noop_needs_no_eval(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    _append(paths)
    result = f5.apply_reconcile_hito(
        paths,
        ticket="NUEVO-TICKET",
        title="Nuevo hito certificado",
        components="`app/services/x.py`, `tests/test_x.py`",
        evidence="[NUEVO-TICKET] evidencia nueva",
        denominator=DENOMINATOR,
        score="1.000",
        c4_status="C4 intacto.",
        next_text=NEXT_TEXT,
        date_str="2026-01-04",
        number=3,
        version="v10.1.0",
        metrics=None,
    )
    assert result.status == "noop_already_documented"


def test_reconcile_repair_version_token_with_proof_ref(tmp_path: Path) -> None:
    # Escenario análogo a 5bc8d65: Maestro en v10.2.0 con hito 2 accidental
    # v10.2.0; STATE/ROADMAP en v10.1.0; hito 3 ausente.
    doc = DOC.replace(
        "2. **VIEJO-B (v10.1.0): hito viejo dos**",
        "2. **VIEJO-B (v10.2.0): hito viejo dos**",
    ).replace(
        "| VIEJO-B (v10.1.0) |",
        "| VIEJO-B (v10.2.0) |",
    ).replace(
        "Doc (v10.1.0)   Versión:  v10.1.0",
        "Doc (v10.2.0)   Versión:  v10.2.0",
    ).replace(
        "post-v10.1.0",
        "post-v10.2.0",
    ).replace(
        "Estabilidad (v10.47.5 a v10.1.0)",
        "Estabilidad (v10.47.5 a v10.2.0)",
    )
    paths = _write_fixture(tmp_path, doc=doc)
    proof = tmp_path / "proof_maestro.md"
    proof.write_text(DOC, encoding="utf-8")

    result = f5.apply_reconcile_hito(
        paths,
        ticket="NUEVO-TICKET",
        title="Nuevo hito certificado",
        components="`app/services/x.py`, `tests/test_x.py`",
        evidence="[NUEVO-TICKET] evidencia nueva",
        denominator=DENOMINATOR,
        score="1.000",
        c4_status="C4 intacto.",
        next_text="PROXIMO-TICKET (v10.3.0): Próximo hito pendiente",
        date_str="2026-01-04",
        number=3,
        version="v10.2.0",
        sync_version=True,
        repairs=[
            f5.VersionTokenRepair(
                number=2,
                ticket="VIEJO-B",
                occurrence="milestone",
                from_version="v10.2.0",
                to_version="v10.1.0",
                proof_ref=str(proof),
            ),
            f5.VersionTokenRepair(
                number=2,
                ticket="VIEJO-B",
                occurrence="matrix",
                from_version="v10.2.0",
                to_version="v10.1.0",
                proof_ref=str(proof),
            ),
        ],
        metrics=_metrics(),
    )

    assert result.status == "reconciled"
    doc_lines = _read(paths.doc).splitlines()
    assert any(line.startswith("2. **VIEJO-B (v10.1.0)") for line in doc_lines)
    assert any(line.startswith("| VIEJO-B (v10.1.0) |") for line in doc_lines)
    assert any(line.startswith("3. **NUEVO-TICKET (v10.2.0)") for line in doc_lines)
    assert any(line.startswith("1. **VIEJO-A (v10.0.0)") for line in doc_lines)
    assert f5.parse_state(_read(paths.state)).version == "v10.2.0"
    assert f5.parse_roadmap(_read(paths.roadmap)).version == "v10.2.0"
    assert "**Next:** PROXIMO-TICKET (v10.3.0)" in _read(paths.state)


def test_reconcile_repair_rejects_wrong_proof(tmp_path: Path) -> None:
    doc = DOC.replace(
        "2. **VIEJO-B (v10.1.0): hito viejo dos**",
        "2. **VIEJO-B (v10.2.0): hito viejo dos**",
    )
    paths = _write_fixture(tmp_path, doc=doc)
    proof = tmp_path / "proof.md"
    proof.write_text("línea distinta\n", encoding="utf-8")
    with pytest.raises(f5.F5Error):
        f5.apply_reconcile_hito(
            paths,
            ticket="NUEVO-TICKET",
            title="Nuevo hito certificado",
            components="`app/services/x.py`, `tests/test_x.py`",
            evidence="[NUEVO-TICKET] evidencia nueva",
            denominator=DENOMINATOR,
            score="1.000",
            c4_status="C4 intacto.",
            next_text=NEXT_TEXT,
            date_str="2026-01-04",
            number=3,
            version="v10.1.0",
            repairs=[
                f5.VersionTokenRepair(
                    number=2,
                    ticket="VIEJO-B",
                    occurrence="milestone",
                    from_version="v10.2.0",
                    to_version="v10.1.0",
                    proof_ref=str(proof),
                )
            ],
            metrics=_metrics(),
        )


def test_reconcile_rejects_version_policy_next(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    with pytest.raises(f5.F5Error):
        f5.apply_reconcile_hito(
            paths,
            ticket="NUEVO-TICKET",
            title="Nuevo hito certificado",
            components="`app/services/x.py`, `tests/test_x.py`",
            evidence="[NUEVO-TICKET] evidencia nueva",
            denominator=DENOMINATOR,
            score="1.000",
            c4_status="C4 intacto.",
            next_text=NEXT_TEXT,
            date_str="2026-01-04",
            number=3,
            version="v10.2.0",  # != header v10.1.0 → excluido
            metrics=_metrics(),
        )
