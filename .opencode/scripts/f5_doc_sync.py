#!/usr/bin/env python3
"""F5 documentation sync for Bot-TiendaLasMotos.

This module replaces the historical F5 flow that only bumped the version with a
global ``sed``.  The old flow had three defects:

* it never appended the certified milestone to the Master Document;
* it never wrote STATE.md / ROADMAP.md (the ``git add`` was a no-op);
* ``sed s/CURRENT/NEXT/g`` rewrote historical version tokens.

The new flow is deterministic and fail-closed:

* ``check``       validates numbering, versions, and the backfill manifest;
* ``reconcile``   mirrors the Master Document version into STATE/ROADMAP;
* ``certify``     appends one milestone + matrix row, bumps the header only, and
                  syncs STATE/ROADMAP;
* ``backfill``    inserts a historical manifest without bumping the version and
                  can collect denominators in detached worktrees.

Only stdlib is used.  Nothing is written unless every validation passes.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import difflib
import hashlib
import json
import math
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

import logging

logger = logging.getLogger(__name__)

VERSION_RE = re.compile(r"v(\d+)\.(\d+)\.(\d+)")
MILESTONE_LINE_RE = re.compile(r"^(\d+)\.\s")
DENOMINATOR_RE = re.compile(
    r"^(\d+)\s*\(\s*(\d+)\s+tests/\s*\+\s*(\d+)\s+scripts/\s*\)$"
)
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
HEADER_HITO_RE = re.compile(r"(Hito:\s*).*?(\s*\|\s*Coherence Score:)")
HEADER_VERSION_RE = re.compile(r"(Versión:\s*)v\d+\.\d+\.\d+")
STATE_VERSION_RE = re.compile(r"(Versión:\s*)(v\d+\.\d+\.\d+)")
MATRIX_RANGE_RE = re.compile(
    r"(Matriz Histórica de Cambios y Estabilidad\s+)\(v[\d.]+\s+a\s+v[\d.]+\)"
)
M4_CANONICAL_RE = re.compile(
    r"Cifras canónicas \(M4-003[^)]*\): \*\*\d+ recolectados = \d+ tests/ \+ \d+ scripts/\*\*\."
)

DOC_REL = Path("docs/DOCUMENTO_MAESTRO.md")
STATE_REL = Path(".planning/STATE.md")
ROADMAP_REL = Path(".planning/ROADMAP.md")
DEFAULT_MANIFEST_REL = Path(".planning/f5_backfill_172.json")
DEFAULT_EVAL_LOG_REL = Path(".planning/.f5_eval.log")
DEFAULT_RESULT_ENV_REL = Path(".planning/.f5_result.env")
# [BOT-BUILD-C5-196-F5-EVAL-LOG-DEPENDENCY] Opción C híbrida:
#   - default seguro: ejecutar `npx agent-cli eval` internamente;
#   - inyección explícita: log en ruta canónica con frescura < 5 min.
DEFAULT_EVAL_MAX_AGE_S = 300
DEFAULT_EVAL_TIMEOUT_S = 900
EVAL_COMMAND = ("npx", "agent-cli", "eval")
# [BOT-BUILD-F5-DOC-SYNC-SKIP-MARK-001] Marca explícita de skip por falta de
# credenciales (doctrina M4-003). Solo cuenta como PREFIJO de la razón emitida
# por pytest con `-rs`; nunca como subcadena.
SKIP_MARKER = "integration-sin-credenciales"
SKIPPED_SUMMARY_RE = re.compile(
    r"^SKIPPED\s+(?:\[(\d+)\]\s+)?(.+?):\d+:\s?(.*)$"
)


class F5Error(RuntimeError):
    """Base error for the F5 flow."""


class AlreadyDocumented(F5Error):
    """The ticket already exists in the Master Document."""


class DesyncError(F5Error):
    """STATE/ROADMAP do not match the Master Document version."""


class DirtyWorktreeError(F5Error):
    """The working tree contains changes outside the allowlist."""


class DenominatorError(F5Error):
    """The M4-003 denominator is malformed or inconsistent."""


class LedgerDesyncError(F5Error):
    """El ledger C5 de STATE no está propagado a Maestro/ROADMAP."""


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


def parse_version(text: str) -> tuple[int, int, int]:
    match = VERSION_RE.search(text)
    if not match:
        raise F5Error(f"No se encontró una versión vX.Y.Z en: {text!r}")
    return tuple(int(part) for part in match.groups())  # type: ignore[return-value]


def format_version(version: tuple[int, int, int]) -> str:
    return f"v{version[0]}.{version[1]}.{version[2]}"


def next_patch(version: str) -> str:
    major, minor, patch = parse_version(version)
    return format_version((major, minor, patch + 1))


@dataclass
class Milestone:
    number: int
    line: str
    version: str | None
    ticket: str | None


@dataclass
class DocModel:
    lines: list[str]
    header_version: str
    milestone_heading: int
    milestone_insert: int
    milestones: list[Milestone]
    matrix_heading: int
    matrix_insert: int
    matrix_title: str
    missing_numbers: list[int] = field(default_factory=list)
    duplicated_numbers: list[int] = field(default_factory=list)

    @property
    def last_hito(self) -> int:
        if not self.milestones:
            raise F5Error("La lista de hitos está vacía.")
        return max(m.number for m in self.milestones)

    @property
    def tickets(self) -> set[str]:
        return {m.ticket for m in self.milestones if m.ticket}


@dataclass
class StateModel:
    lines: list[str]
    version: str
    version_index: int
    current_position_index: int
    phase_index: int | None
    status_index: int | None
    previous_index: int | None
    current_index: int | None
    next_index: int | None
    footer_index: int | None


@dataclass
class RoadmapModel:
    lines: list[str]
    version: str | None
    tasks_heading: int
    first_task_index: int
    footer_index: int | None


@dataclass
class RepoPaths:
    root: Path
    doc: Path
    state: Path
    roadmap: Path
    manifest: Path
    eval_log: Path
    result_env: Path

    @classmethod
    def from_root(
        cls,
        root: Path,
        manifest: Path | None = None,
        eval_log: Path | None = None,
        result_env: Path | None = None,
    ) -> "RepoPaths":
        root = root.resolve()
        return cls(
            root=root,
            doc=root / DOC_REL,
            state=root / STATE_REL,
            roadmap=root / ROADMAP_REL,
            manifest=manifest or root / DEFAULT_MANIFEST_REL,
            eval_log=eval_log or root / DEFAULT_EVAL_LOG_REL,
            result_env=result_env or root / DEFAULT_RESULT_ENV_REL,
        )


@dataclass
class CommitInfo:
    sha: str
    ticket: str
    title: str
    evidence: str
    components: str
    files: list[str] = field(default_factory=list)
    c4_status: str = "C4 intacto."


@dataclass
class EvalMetrics:
    passed: int
    failed: int
    skipped: int
    score: str
    # [BOT-CERTIFICACION-VIGENTE-001 F5] Contabilidad cruda del eval:
    # errores de colección/ejecución, xfail/xpass, subtests (aparte) y SHA del
    # árbol que produjo el log. El Score incluye skips en el denominador.
    errors: int = 0
    xfailed: int = 0
    xpassed: int = 0
    subtests_passed: int = 0
    subtests_failed: int = 0
    collected: int | None = None
    sha: str = ""
    # [BOT-BUILD-F5-DOC-SYNC-SKIP-MARK-001] Evidencia de la razón de cada skip.
    # Default 0: un skip sin evidencia nunca se acepta (fail-closed).
    skipped_marked: int = 0
    skipped_unmarked: int = 0


@dataclass
class CertifyResult:
    previous_version: str
    version: str
    hito: int
    ticket: str
    changed_files: list[Path]
    diff: str


@dataclass
class BackfillResult:
    version: str
    hito_start: int
    hito_end: int
    changed_files: list[Path]
    diff: str


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise F5Error(f"No existe el archivo requerido: {path}") from exc


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _join_lines(lines: Sequence[str]) -> str:
    return "\n".join(lines) + "\n"


def _find_heading(lines: Sequence[str], needle: str) -> int:
    for index, line in enumerate(lines):
        if needle in line:
            return index
    raise F5Error(f"No se encontró la sección que contiene {needle!r}.")


def _find_first(lines: Sequence[str], prefix: str, start: int = 0) -> int | None:
    for index in range(start, len(lines)):
        if lines[index].strip().startswith(prefix):
            return index
    return None


def _extract_ticket(line: str) -> str | None:
    match = re.search(r"\*\*(.+?)\s+\((v\d+\.\d+\.\d+)\)", line)
    if match:
        return match.group(1).strip()
    match = re.match(r"^\d+\.\s+\*\*(.+?)\*\*", line)
    if match:
        return match.group(1).strip()
    index = line.find(" (v")
    if index > 0:
        candidate = line[:index]
        candidate = re.sub(r"^\d+\.\s*", "", candidate)
        return candidate.strip("* ").strip() or None
    return None


def parse_doc(text: str) -> DocModel:
    lines = text.splitlines()
    if not lines:
        raise F5Error("El Documento Maestro está vacío.")
    header_version = format_version(parse_version(lines[0]))

    milestone_heading = _find_heading(lines, "Últimos Hitos Consolidados")
    milestone_end = len(lines)
    for index in range(milestone_heading + 1, len(lines)):
        stripped = lines[index].lstrip()
        if stripped.startswith("📐") or stripped.startswith("📊") or stripped.startswith("#"):
            milestone_end = index
            break

    milestones: list[Milestone] = []
    for index in range(milestone_heading + 1, milestone_end):
        match = MILESTONE_LINE_RE.match(lines[index])
        if not match:
            continue
        line = lines[index]
        version_match = VERSION_RE.search(line)
        milestones.append(
            Milestone(
                number=int(match.group(1)),
                line=line,
                version=version_match.group(0) if version_match else None,
                ticket=_extract_ticket(line),
            )
        )

    if not milestones:
        raise F5Error("No se encontraron hitos numerados en el Documento Maestro.")

    numbers = sorted(m.number for m in milestones)
    missing = sorted(set(range(1, numbers[-1] + 1)) - set(numbers))
    duplicated = sorted({n for n in numbers if numbers.count(n) > 1})

    matrix_heading = _find_heading(lines, "Matriz Histórica de Cambios y Estabilidad")
    matrix_insert = None
    for index in range(matrix_heading + 1, len(lines)):
        stripped = lines[index].strip()
        if stripped.startswith("|") and "---" in stripped:
            matrix_insert = index + 1
            break
    if matrix_insert is None:
        raise F5Error("No se encontró el separador de la Matriz Histórica.")

    return DocModel(
        lines=lines,
        header_version=header_version,
        milestone_heading=milestone_heading,
        milestone_insert=milestone_heading + 1,
        milestones=milestones,
        matrix_heading=matrix_heading,
        matrix_insert=matrix_insert,
        matrix_title=lines[matrix_heading],
        missing_numbers=missing,
        duplicated_numbers=duplicated,
    )


def parse_state(text: str) -> StateModel:
    lines = text.splitlines()
    version_index = None
    version = None
    for index, line in enumerate(lines):
        match = STATE_VERSION_RE.search(line)
        if match:
            version_index = index
            version = match.group(2)
            break
    if version_index is None or version is None:
        raise F5Error("STATE.md no tiene una línea 'Versión: vX.Y.Z'.")

    current_position_index = None
    for index, line in enumerate(lines):
        if line.strip() == "### Current Position":
            current_position_index = index
            break
    if current_position_index is None:
        raise F5Error("STATE.md no tiene una sección '### Current Position'.")

    return StateModel(
        lines=lines,
        version=version,
        version_index=version_index,
        current_position_index=current_position_index,
        phase_index=_find_first(lines, "**Phase:**", current_position_index),
        status_index=_find_first(lines, "**Status:**", current_position_index),
        previous_index=_find_first(lines, "**Previous:**", current_position_index),
        current_index=_find_first(lines, "**Current:**", current_position_index),
        next_index=_find_first(lines, "**Next:**", current_position_index),
        footer_index=_find_first(lines, "*Last updated:", 0),
    )


def parse_roadmap(text: str) -> RoadmapModel:
    lines = text.splitlines()
    tasks_heading = _find_heading(lines, "## Tasks Completadas")
    first_task_index = None
    for index in range(tasks_heading + 1, len(lines)):
        if lines[index].lstrip().startswith("- [x]"):
            first_task_index = index
            break
    if first_task_index is None:
        raise F5Error("ROADMAP.md no tiene tareas completadas.")
    version_match = VERSION_RE.search(lines[first_task_index])
    return RoadmapModel(
        lines=lines,
        version=version_match.group(0) if version_match else None,
        tasks_heading=tasks_heading,
        first_task_index=first_task_index,
        footer_index=_find_first(lines, "*Last updated:", 0),
    )


def validate_versions(doc: DocModel, state: StateModel, roadmap: RoadmapModel) -> None:
    problems = []
    if state.version != doc.header_version:
        problems.append(f"STATE.md={state.version}")
    if roadmap.version != doc.header_version:
        problems.append(f"ROADMAP.md={roadmap.version}")
    if problems:
        raise DesyncError(
            "Desync documental: el Documento Maestro está en "
            f"{doc.header_version}, pero {' y '.join(problems)}. "
            "Ejecuta `reconcile` antes de certificar."
        )


@dataclass
class LedgerSyncReport:
    active: bool
    failed: bool
    governed: list[int]
    threshold: int | None
    windows: list[tuple[str, int, int]]
    warnings: list[str]
    missing_ids: list[int]
    exempt: list[int]
    lines: list[str]


# H-5: exención exige solo razón no vacía; calidad de razón se controla en F4.5, no en código.
_LEDGER_NUM_RE = re.compile(r"C5-(\d{2,4})(?![0-9A-Za-z])")
_LEDGER_NONNUM_RE = re.compile(
    r"C5-(?!\d{2,4}(?![0-9A-Za-z]))([0-9A-Za-z][0-9A-Za-z-]*)"
)
_LEDGER_HEADER_RE = re.compile(r"^###\s+Colaterales\b")
_LEDGER_END_RE = re.compile(r"^#{3,6}\s")
_LEDGER_WINDOW_RE = re.compile(
    r"^###\s+C5\s+nuevos\s*\(\s*(\d+)\s*[-–—]\s*(\d+)\s*\)"
)
_C5NUEVOS_HEADING_RE = re.compile(r"^###\s+C5\s+nuevos\b")
_LEDGER_EXEMPT_RE = re.compile(r"\[SIN-PROPAGACION:\s*([^\]]*)\]")


def _ledger_header_segment(line: str, tok_start: int) -> str:
    colon_idx = line.find(":", tok_start)
    if colon_idx != -1:
        return line[tok_start:colon_idx]
    bold_idx = line.find("**", tok_start)
    if bold_idx != -1:
        return line[tok_start:bold_idx]
    return line[tok_start:]


def _classify_ledger_status(segment: str) -> str:
    h = segment.upper()
    # H-7: alias conservados: RESUELTO→CERRADO, PENDIENTE/PARKED→DIFERIDO, REFUTADA→DESCARTADO (ver precedencia).
    if "PARCIAL" in h:
        return "PARCIAL"
    if "CLOSED" in h or "CERRADO" in h or "RESUELTO" in h:
        return "CERRADO"
    if "DESCARTADO" in h or "REFUTADO" in h or "REFUTADA" in h:
        return "DESCARTADO"
    if "DIFERIDO" in h or "PENDIENTE" in h or "PARKED" in h:
        return "DIFERIDO"
    if "ABIERTO" in h:
        return "ABIERTO"
    return "DESCONOCIDO"


def _resolve_ledger_status(statuses: Sequence[str]) -> str:
    for status in statuses:
        if status != "DESCONOCIDO":
            return status
    return "DESCONOCIDO"


def _struck_intervals(line: str) -> list[tuple[int, int]]:
    marks = [match.start() for match in re.finditer(r"~~", line)]
    return [(marks[i] + 2, marks[i + 1]) for i in range(0, len(marks) - 1, 2)]


def _token_is_struck(line: str, start: int, end: int) -> bool:
    for low, high in _struck_intervals(line):
        if start >= low and end <= high:
            return True
    return False


def _parse_ledger_windows(text: str, doc_label: str) -> list[tuple[str, int, int]]:
    found: list[tuple[str, int, int]] = []
    for line in text.splitlines():
        match = _LEDGER_WINDOW_RE.match(line.strip())
        if match:
            found.append((doc_label, int(match.group(1)), int(match.group(2))))
    return found


def _maestro_bullet_statuses(
    doc_text: str,
) -> tuple[dict[int, list[str]], dict[int, list[str]]]:
    c5_result: dict[int, list[str]] = {}
    proximos_result: dict[int, list[str]] = {}
    section: str | None = None
    for line in doc_text.splitlines():
        stripped = line.strip()
        if _C5NUEVOS_HEADING_RE.match(stripped):
            section = "c5"
            continue
        if "Próximos Pasos" in stripped and stripped.startswith("🎯"):
            section = "proximos"
            continue
        if stripped.startswith("#"):
            section = None
            continue
        if section in ("c5", "proximos") and stripped[:1] in ("-", "•"):
            target = c5_result if section == "c5" else proximos_result
            # Política tachado docs: id tachado en un doc no cuenta como presencia; tachar ambos equivale a borrar (visible en diff); un lado ⇒ faltante.
            for match in _LEDGER_NUM_RE.finditer(line):
                if _token_is_struck(line, match.start(), match.end()):
                    continue
                nid = int(match.group(1))
                segment = _ledger_header_segment(line, match.start())
                target.setdefault(nid, []).append(
                    _classify_ledger_status(segment)
                )
    return c5_result, proximos_result


def _roadmap_bullet_statuses(
    roadmap_text: str,
) -> tuple[dict[int, list[str]], dict[int, list[str]]]:
    c5_result: dict[int, list[str]] = {}
    proximos_result: dict[int, list[str]] = {}
    section: str | None = None
    for line in roadmap_text.splitlines():
        stripped = line.strip()
        if _C5NUEVOS_HEADING_RE.match(stripped):
            section = "c5"
            continue
        if stripped.startswith("## Próximos Pasos"):
            section = "proximos"
            continue
        if stripped.startswith("#"):
            section = None
            continue
        if section in ("c5", "proximos") and stripped[:1] in ("-", "•"):
            target = c5_result if section == "c5" else proximos_result
            for match in _LEDGER_NUM_RE.finditer(line):
                if _token_is_struck(line, match.start(), match.end()):
                    continue
                nid = int(match.group(1))
                segment = _ledger_header_segment(line, match.start())
                target.setdefault(nid, []).append(
                    _classify_ledger_status(segment)
                )
    return c5_result, proximos_result


def validate_ledger_sync(
    doc_text: str, state_text: str, roadmap_text: str
) -> LedgerSyncReport:
    warnings: list[str] = []
    state_lines = state_text.splitlines()
    windows = _parse_ledger_windows(
        doc_text, "DOCUMENTO_MAESTRO.md"
    ) + _parse_ledger_windows(roadmap_text, "ROADMAP.md")
    windows_sorted = sorted(windows, key=lambda item: (item[0], item[1], item[2]))
    header_idx: int | None = None
    for index, line in enumerate(state_lines):
        if _LEDGER_HEADER_RE.match(line.strip()):
            header_idx = index
            break
    if header_idx is None:
        if not windows_sorted:
            return LedgerSyncReport(
                active=False,
                failed=False,
                governed=[],
                threshold=None,
                windows=[],
                warnings=[],
                missing_ids=[],
                exempt=[],
                lines=["Ledger C5: no detectado (gate inactivo)"],
            )
        threshold = min(item[1] for item in windows_sorted)
        domain_line = (
            f"Dominio: C5-NNN >= {threshold} (ventanas declaradas: "
            + ", ".join(
                f"{doc} {win_a}–{win_b}" for doc, win_a, win_b in windows_sorted
            )
            + ")"
        )
        summary = (
            "Ledger C5: 0 gobernados, 0 sincronizados, "
            "0 faltantes, 0 exentos, 0 avisos."
        )
        lines = [
            "LEDGER-C5 DESYNC: ventanas declaradas pero no se encontró la "
            "sección de ledger en STATE.md (¿encabezado renombrado?)",
            domain_line,
            summary,
        ]
        return LedgerSyncReport(
            active=True,
            failed=True,
            governed=[],
            threshold=threshold,
            windows=windows_sorted,
            warnings=[],
            missing_ids=[],
            exempt=[],
            lines=lines,
        )
    end_idx = len(state_lines)
    for index in range(header_idx + 1, len(state_lines)):
        if _LEDGER_END_RE.match(state_lines[index].lstrip()):
            end_idx = index
            break
    per_id_statuses: dict[int, list[str]] = {}
    per_id_exempt: dict[int, list[bool]] = {}
    per_id_literal: dict[int, str] = {}
    has_numeric = False
    has_textual_numeric = False
    for index in range(header_idx + 1, end_idx):
        lineno = index + 1
        raw = state_lines[index]
        if "C5-" not in raw:
            continue
        if _LEDGER_NUM_RE.search(raw):
            has_textual_numeric = True
        numeric = [
            match
            for match in _LEDGER_NUM_RE.finditer(raw)
            if not _token_is_struck(raw, match.start(), match.end())
        ]
        nonnum = [
            match
            for match in _LEDGER_NONNUM_RE.finditer(raw)
            if not _token_is_struck(raw, match.start(), match.end())
        ]
        any_token = bool(list(_LEDGER_NUM_RE.finditer(raw)) or list(_LEDGER_NONNUM_RE.finditer(raw)))
        exempt_valid = False
        if "[SIN-PROPAGACION" in raw:
            exempt_match = _LEDGER_EXEMPT_RE.search(raw)
            if exempt_match and exempt_match.group(1).strip():
                exempt_valid = True
            else:
                warnings.append(
                    f"AVISO: línea {lineno} marcador [SIN-PROPAGACION] "
                    "malformado o sin razón; id vuelve al dominio."
                )
        if numeric:
            has_numeric = True
            for match in numeric:
                nid = int(match.group(1))
                if nid not in per_id_literal:
                    per_id_literal[nid] = match.group(0)
                segment = _ledger_header_segment(raw, match.start())
                per_id_statuses.setdefault(nid, []).append(
                    _classify_ledger_status(segment)
                )
                per_id_exempt.setdefault(nid, []).append(exempt_valid)
            if nonnum:
                tokens = ", ".join(match.group(0) for match in nonnum)
                warnings.append(
                    f"AVISO: línea {lineno} familia no numérica {tokens} "
                    "fuera del dominio."
                )
        else:
            if nonnum:
                tokens = ", ".join(match.group(0) for match in nonnum)
                warnings.append(
                    f"AVISO: línea {lineno} familia no numérica {tokens} "
                    "fuera del dominio."
                )
            elif any_token:
                # Todos los tokens C5- de la línea estaban tachados: exclusión silenciosa.
                continue
            else:
                warnings.append(
                    f"AVISO: línea {lineno} contiene 'C5-' sin id parseable."
                )
    if not has_numeric:
        if windows_sorted and not has_textual_numeric:
            threshold_empty = min(item[1] for item in windows_sorted)
            domain_empty = (
                f"Dominio: C5-NNN >= {threshold_empty} (ventanas declaradas: "
                + ", ".join(
                    f"{doc} {win_a}–{win_b}"
                    for doc, win_a, win_b in windows_sorted
                )
                + ")"
            )
            summary_empty = (
                "Ledger C5: 0 gobernados, 0 sincronizados, "
                f"0 faltantes, 0 exentos, {len(warnings)} avisos."
            )
            lines_empty = [
                "LEDGER-C5 DESYNC: sección de ledger presente pero sin ids "
                "numéricos en STATE.md (¿bullets borrados o movidos?)",
                domain_empty,
            ] + list(warnings) + [summary_empty]
            return LedgerSyncReport(
                active=True,
                failed=True,
                governed=[],
                threshold=threshold_empty,
                windows=windows_sorted,
                warnings=list(warnings),
                missing_ids=[],
                exempt=[],
                lines=lines_empty,
            )
        lines = list(warnings) + ["Ledger C5: no detectado (gate inactivo)"]
        return LedgerSyncReport(
            active=False,
            failed=False,
            governed=[],
            threshold=None,
            windows=[],
            warnings=list(warnings),
            missing_ids=[],
            exempt=[],
            lines=lines,
        )
    windows = _parse_ledger_windows(
        doc_text, "DOCUMENTO_MAESTRO.md"
    ) + _parse_ledger_windows(roadmap_text, "ROADMAP.md")
    windows_sorted = sorted(windows, key=lambda item: (item[0], item[1], item[2]))
    if not windows_sorted:
        exempt_ids = sorted(
            nid for nid, flags in per_id_exempt.items() if all(flags)
        )
        candidates = sorted(
            nid
            for nid in per_id_statuses
            if nid not in set(exempt_ids)
            and _resolve_ledger_status(per_id_statuses[nid]) != "DESCARTADO"
        )
        summary = (
            f"Ledger C5: {len(candidates)} gobernados, 0 sincronizados, "
            f"{len(candidates)} faltantes, {len(exempt_ids)} exentos, "
            f"{len(warnings)} avisos."
        )
        lines = [
            "LEDGER-C5 WINDOW-SUSPECT: no hay ventana declarada en "
            "DOCUMENTO_MAESTRO.md ni ROADMAP.md; corrige el encabezado."
        ] + list(warnings) + [summary]
        return LedgerSyncReport(
            active=True,
            failed=True,
            governed=candidates,
            threshold=None,
            windows=[],
            warnings=list(warnings),
            missing_ids=candidates,
            exempt=exempt_ids,
            lines=lines,
        )
    # H-2: umbral = menor A; con R7 ya no es vía de evasión (presencia exige sección c5).
    threshold = min(item[1] for item in windows_sorted)
    governed: list[int] = []
    exempt: list[int] = []
    for nid in sorted(per_id_statuses):
        if all(per_id_exempt[nid]):
            exempt.append(nid)
            continue
        status = _resolve_ledger_status(per_id_statuses[nid])
        if status == "DESCARTADO":
            continue
        if nid < threshold:
            continue
        governed.append(nid)
    suspect_windows: list[tuple[str, int, int]] = []
    for doc_label, win_a, win_b in windows_sorted:
        if win_a > win_b or win_a < 200:
            suspect_windows.append((doc_label, win_a, win_b))
    domain_too_large = len(governed) > 80
    if suspect_windows or domain_too_large:
        if suspect_windows:
            details = []
            for doc_label, win_a, win_b in suspect_windows:
                if win_a > win_b:
                    details.append(
                        f"ventana {doc_label} {win_a}–{win_b} con A > B"
                    )
                else:
                    details.append(
                        f"ventana {doc_label} {win_a}–{win_b} con A < 200"
                    )
            suspect_line = (
                f"LEDGER-C5 WINDOW-SUSPECT: {'; '.join(details)}; "
                "corrige el encabezado."
            )
        else:
            responsible = next(
                (item for item in windows_sorted if item[1] == threshold),
                windows_sorted[0],
            )
            suspect_line = (
                f"LEDGER-C5 WINDOW-SUSPECT: dominio con {len(governed)} ids "
                f"supera 80 desde ventana {responsible[0]} "
                f"{responsible[1]}–{responsible[2]}; corrige el encabezado."
            )
        domain_line = (
            f"Dominio: C5-NNN >= {threshold} (ventanas declaradas: "
            + ", ".join(
                f"{doc} {win_a}–{win_b}" for doc, win_a, win_b in windows_sorted
            )
            + ")"
        )
        summary = (
            f"Ledger C5: {len(governed)} gobernados, 0 sincronizados, "
            f"{len(governed)} faltantes, {len(exempt)} exentos, "
            f"{len(warnings)} avisos."
        )
        lines = [suspect_line, domain_line] + list(warnings) + [summary]
        return LedgerSyncReport(
            active=True,
            failed=True,
            governed=governed,
            threshold=threshold,
            windows=windows_sorted,
            warnings=list(warnings),
            missing_ids=list(governed),
            exempt=exempt,
            lines=lines,
        )
    maestro_c5, maestro_proximos = _maestro_bullet_statuses(doc_text)
    roadmap_c5, roadmap_proximos = _roadmap_bullet_statuses(roadmap_text)
    failing: list[tuple[int, str]] = []
    for nid in governed:
        cid = per_id_literal.get(nid, f"C5-{nid}")
        state_status = _resolve_ledger_status(per_id_statuses[nid])
        if state_status == "CERRADO":
            maestro_list = list(maestro_c5.get(nid, [])) + list(
                maestro_proximos.get(nid, [])
            )
        else:
            maestro_list = list(maestro_c5.get(nid, []))
        maestro_status = (
            _resolve_ledger_status(maestro_list) if maestro_list else "DESCONOCIDO"
        )
        if state_status == "CERRADO":
            maestro_present = nid in maestro_c5 or nid in maestro_proximos
        else:
            maestro_present = nid in maestro_c5
        roadmap_present = nid in roadmap_c5
        # Asimetría deliberada CERRADO: D1 tolera c5/Próximos; D2 exento pero su presencia exige c5 (se fijará en rúbrica v2).
        missing: list[str] = []
        if not maestro_present:
            missing.append("DOCUMENTO_MAESTRO.md")
        if state_status not in ("CERRADO", "DESCARTADO") and not roadmap_present:
            missing.append("ROADMAP.md")
        conflict = (
            state_status != "DESCONOCIDO"
            and maestro_status != "DESCONOCIDO"
            and state_status != maestro_status
        )
        if maestro_present and (
            (state_status != "DESCONOCIDO") != (maestro_status != "DESCONOCIDO")
        ):
            if state_status != "DESCONOCIDO":
                warnings.append(
                    f"AVISO: {cid} solo STATE declara estado ({state_status}); "
                    "DOCUMENTO_MAESTRO.md DESCONOCIDO."
                )
            else:
                warnings.append(
                    f"AVISO: {cid} solo DOCUMENTO_MAESTRO.md declara estado "
                    f"({maestro_status}); STATE DESCONOCIDO."
                )
        if missing or conflict:
            if missing and conflict:
                docs_str = " y ".join(missing)
                line = (
                    f"  {cid}: falta en {docs_str}; estado "
                    f"STATE={state_status} difiere de "
                    f"DOCUMENTO_MAESTRO.md={maestro_status} (estado {state_status})"
                )
            elif missing:
                docs_str = " y ".join(missing)
                line = f"  {cid}: falta en {docs_str} (estado {state_status})"
            else:
                line = (
                    f"  {cid}: estado STATE={state_status} difiere de "
                    f"DOCUMENTO_MAESTRO.md={maestro_status} (estado {state_status})"
                )
            failing.append((nid, line))
    domain_line = (
        f"Dominio: C5-NNN >= {threshold} (ventanas declaradas: "
        + ", ".join(
            f"{doc} {win_a}–{win_b}" for doc, win_a, win_b in windows_sorted
        )
        + ")"
    )
    if failing:
        header = (
            f"LEDGER-C5 DESYNC: {len(failing)} colateral(es) del ledger de "
            "STATE.md sin propagar."
        )
        remediation = (
            "Remediación: añade el bullet en la sección de colaterales del "
            "Maestro y del ROADMAP (sección ### C5 nuevos). No renumera hitos "
            "ni reescribas el ledger."
        )
        summary = (
            f"Ledger C5: {len(governed)} gobernados, "
            f"{len(governed) - len(failing)} sincronizados, {len(failing)} "
            f"faltantes, {len(exempt)} exentos, {len(warnings)} avisos."
        )
        lines = (
            [header]
            + [line for _, line in sorted(failing)]
            + [domain_line, remediation]
            + list(warnings)
            + [summary]
        )
        return LedgerSyncReport(
            active=True,
            failed=True,
            governed=governed,
            threshold=threshold,
            windows=windows_sorted,
            warnings=list(warnings),
            missing_ids=sorted(nid for nid, _ in failing),
            exempt=exempt,
            lines=lines,
        )
    summary = (
        f"Ledger C5: {len(governed)} gobernados, {len(governed)} sincronizados, "
        f"0 faltantes, {len(exempt)} exentos, {len(warnings)} avisos."
    )
    lines = [domain_line] + list(warnings) + [summary]
    return LedgerSyncReport(
        active=True,
        failed=False,
        governed=governed,
        threshold=threshold,
        windows=windows_sorted,
        warnings=list(warnings),
        missing_ids=[],
        exempt=exempt,
        lines=lines,
    )


def parse_denominator(text: str) -> tuple[int, int, int]:
    match = DENOMINATOR_RE.match(text.strip())
    if not match:
        raise DenominatorError(
            "Denominador inválido. Formato esperado: "
            "'N (X tests/ + Y scripts/)'."
        )
    total, tests, scripts = (int(part) for part in match.groups())
    if total != tests + scripts:
        raise DenominatorError(
            f"El denominador {total} no coincide con {tests} tests + {scripts} scripts."
        )
    return total, tests, scripts


def format_denominator(total: int, tests: int, scripts: int) -> str:
    return f"{total} ({tests} tests/ + {scripts} scripts/)"


def validate_denominator_text(text: str) -> str:
    parse_denominator(text)
    return text.strip()


def _denominator_parts(text: str | None) -> tuple[int, int, int] | None:
    if not text:
        return None
    return parse_denominator(text)


def _eval_counts_text(total: int, passed: int | None, skipped: int) -> str:
    """Fragmento de conteo para certificaciones.

    Con ``skipped == 0`` devuelve exactamente el texto histórico
    ``N/N PASSED``. Con skip marcado nunca afirma ``N/N PASSED`` ni
    ``0 skipped``; exige ``passed`` explícito (Zero-Silent-Failures).
    """
    if not skipped:
        return f"{total}/{total} PASSED"
    if passed is None:
        raise F5Error("Renderizado con skipped > 0 exige passed explícito.")
    return (
        f"{passed}/{total} PASSED, 0 failed, {skipped} skipped ({SKIP_MARKER})"
    )


def _metrics_render_kwargs(metrics: EvalMetrics | None) -> dict[str, Any]:
    """Campos de conteo crudo para los renderizadores (vacío si no hay metrics)."""
    if metrics is None:
        return {}
    return {
        "passed": metrics.passed,
        "skipped": metrics.skipped,
        "sha": metrics.sha,
        "failed": metrics.failed,
        "errors": metrics.errors,
        "subtests_passed": metrics.subtests_passed,
        "subtests_failed": metrics.subtests_failed,
    }


def _certification_text(
    denominator: str | None,
    score: str,
    c5: str | None = None,
    *,
    passed: int | None = None,
    skipped: int = 0,
    sha: str = "",
    failed: int = 0,
    errors: int = 0,
    subtests_passed: int = 0,
    subtests_failed: int = 0,
) -> str:
    if denominator:
        total, _, _ = parse_denominator(denominator)
        if sha:
            if passed is None:
                raise F5Error("Renderizado con SHA exige passed explícito.")
            return (
                f"Certificación: SHA {sha}; pytest {passed} passed / {failed} failed / "
                f"{errors} errors / {skipped} skipped; subtests {subtests_passed} passed / "
                f"{subtests_failed} failed; denominador M4-003: {denominator}; "
                f"Score {score} (skips incluidos)"
            )
        return (
            f"Certificación: {_eval_counts_text(total, passed, skipped)} "
            f"(denominador M4-003: {denominator}); Score {score}"
        )
    marker = c5 or "C5 pendiente"
    return f"Certificación: denominador M4-003 no registrado ({marker}); Score {score}"


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def render_milestone(
    *,
    number: int,
    ticket: str,
    version: str,
    title: str,
    components: str,
    evidence: str,
    denominator: str | None,
    score: str,
    c4_status: str,
    c5: str | None = None,
    passed: int | None = None,
    skipped: int = 0,
    sha: str = "",
    failed: int = 0,
    errors: int = 0,
    subtests_passed: int = 0,
    subtests_failed: int = 0,
) -> str:
    parts = []
    if components:
        parts.append(f"Implementación: {components}")
    if evidence:
        parts.append(f"Evidencia: {evidence}")
    parts.append(
        _certification_text(
            denominator,
            score,
            c5,
            passed=passed,
            skipped=skipped,
            sha=sha,
            failed=failed,
            errors=errors,
            subtests_passed=subtests_passed,
            subtests_failed=subtests_failed,
        )
    )
    parts.append(c4_status)
    return (
        f"{number}. **{ticket} ({version}): {title}** ["
        + ". ".join(part.rstrip(".") for part in parts)
        + "]"
    )


def render_matrix_row(
    *,
    ticket: str,
    version: str,
    components: str,
    description: str,
    denominator: str | None,
    score: str,
    c5: str | None = None,
    passed: int | None = None,
    skipped: int = 0,
    sha: str = "",
    failed: int = 0,
    errors: int = 0,
    subtests_passed: int = 0,
    subtests_failed: int = 0,
) -> str:
    if denominator:
        total, _, _ = parse_denominator(denominator)
        if sha:
            if passed is None:
                raise F5Error("Renderizado con SHA exige passed explícito.")
            certification = (
                f"**Denominador REAL: {denominator}; SHA {sha}; "
                f"pytest {passed} passed / {failed} failed / {errors} errors / "
                f"{skipped} skipped; subtests {subtests_passed} passed / "
                f"{subtests_failed} failed; Score {score} (skips incluidos).**"
            )
        else:
            certification = (
                f"**Denominador REAL: {denominator}; "
                f"{_eval_counts_text(total, passed, skipped)}; "
                f"Score {score}.**"
            )
    else:
        marker = c5 or "C5 pendiente"
        certification = (
            f"**Denominador REAL: no registrado ({marker}); "
            f"certificación histórica sin Score reconstruible.**"
        )
    return (
        f"| {ticket} ({version}) | {components} | "
        f"{description.rstrip('.')}. {certification} |"
    )


def _replace_coherence(
    line: str,
    denominator: str,
    score: str,
    *,
    passed: int | None = None,
    skipped: int = 0,
    sha: str = "",
    failed: int = 0,
    errors: int = 0,
    subtests_passed: int = 0,
    subtests_failed: int = 0,
) -> str:
    total, tests, scripts = parse_denominator(denominator)
    if sha:
        if passed is None:
            raise F5Error("Renderizado con SHA exige passed explícito.")
        if skipped:
            counts = (
                f"{passed}/{total} items puntuables PASSED, {failed} failed, "
                f"{errors} errors, {skipped} skipped ({SKIP_MARKER})"
            )
        else:
            counts = (
                f"{passed}/{total} items puntuables PASSED, {failed} failed, "
                f"{errors} errors, 0 skipped"
            )
        replacement = (
            f"Coherence Score:  {score} (Certificado vía GSD Framework — "
            f"SHA {sha}; {counts}; "
            f"subtests {subtests_passed} passed / {subtests_failed} failed; "
            f"perímetro canónico: repo completo = {total} items recolectados = "
            f"{tests} tests/ + {scripts} scripts/; skips incluidos en el Score)"
        )
    else:
        if skipped:
            if passed is None:
                raise F5Error("Renderizado con skipped > 0 exige passed explícito.")
            counts = (
                f"{passed}/{total} items puntuables PASSED, 0 failed, "
                f"{skipped} skipped ({SKIP_MARKER})"
            )
        else:
            counts = f"{total}/{total} items puntuables PASSED, 0 failed, 0 skipped"
        replacement = (
            f"Coherence Score:  {score} (Certificado vía GSD Framework — "
            f"{counts}; "
            f"perímetro canónico: repo completo = {total} items recolectados = "
            f"{tests} tests/ + {scripts} scripts/)"
        )
    new_line, count = re.subn(r"Coherence Score:\s+.*$", replacement, line)
    if count == 0:
        raise F5Error("No se encontró el campo 'Coherence Score' en el header.")
    return new_line


def _update_m4_canonical(
    lines: list[str], version: str, denominator: str, *, skipped: int = 0
) -> None:
    """Keep the M4-003 canonical figures aligned with the certified eval."""
    total, tests, scripts = parse_denominator(denominator)
    canonical = (
        "Cifras canónicas (M4-003, vigente post-"
        + version
        + "): **"
        + f"{total} recolectados = {tests} tests/ + {scripts} scripts/"
        + "**."
    )
    for index, original_line in enumerate(lines):
        if original_line.startswith("Cifras canónicas (M4-003"):
            line, replacement_count = M4_CANONICAL_RE.subn(
                canonical, original_line, count=1
            )
            if replacement_count == 0:
                raise F5Error(
                    "La línea 'Cifras canónicas (M4-003' no tiene la forma "
                    "esperada; no se puede actualizar."
                )
            line = re.sub(
                r"\b\d+ items puntuables\b", f"{total} items puntuables", line
            )
            if skipped:
                # La cifra canónica no puede seguir afirmando "0 skipped".
                line = line.replace(
                    "0 skipped", f"{skipped} skipped ({SKIP_MARKER})", 1
                )
            lines[index] = line
            return
    raise F5Error(
        "No se encontró la línea 'Cifras canónicas (M4-003'; no se puede actualizar."
    )


def _phase_ticket(line: str) -> str:
    match = re.search(r"\*\*Phase:\*\*\s+([A-Za-z0-9_.-]+)", line)
    if match:
        return match.group(1)
    return "BOT-BUILD-ANTERIOR"


def _state_current_block(
    *,
    ticket: str,
    title: str,
    version: str,
    hito: int,
    components: str,
    evidence: str,
    denominator: str,
    score: str,
    c4_status: str,
    passed: int | None = None,
    skipped: int = 0,
    sha: str = "",
    failed: int = 0,
    errors: int = 0,
    subtests_passed: int = 0,
    subtests_failed: int = 0,
) -> list[str]:
    total, _, _ = parse_denominator(denominator)
    if sha:
        verification = (
            f"SHA {sha}; {passed}/{total} PASSED, {failed} failed, {errors} errors, "
            f"{skipped} skipped, subtests {subtests_passed} passed / "
            f"{subtests_failed} failed; Score {score} (skips incluidos)"
        )
        verification_suffix = ""
    else:
        verification = (
            f"{total}/{total}"
            if not skipped
            else f"{passed}/{total} PASSED, {skipped} skipped ({SKIP_MARKER})"
        )
        verification_suffix = f", Score {score}"
    return [
        "### Current Position",
        f"**Phase:** {ticket} ({version}) — {title}.",
        f"- **Evidencia:** {evidence}",
        f"- **Componentes:** {components}",
        (
            f"- **{_certification_text(denominator, score, passed=passed, skipped=skipped, sha=sha, failed=failed, errors=errors, subtests_passed=subtests_passed, subtests_failed=subtests_failed)}; "
            f"{c4_status}"
        ),
        f"**Status:** CERTIFICADO — F5 COMPLETADO ({version}):",
        (
            f"  - **Documento Maestro:** hito {hito} agregado a "
            "“Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica."
        ),
        f"  - **STATE.md / ROADMAP.md:** sincronizados a {version}.",
        (
            "  - **Verificación:** `npx agent-cli eval` → "
            f"{verification}{verification_suffix}."
        ),
    ]


def _update_state_header(
    lines: list[str],
    *,
    version: str,
    hito_text: str,
    denominator: str,
    score: str,
    version_index: int,
    passed: int | None = None,
    skipped: int = 0,
    sha: str = "",
    failed: int = 0,
    errors: int = 0,
    subtests_passed: int = 0,
    subtests_failed: int = 0,
) -> None:
    line = lines[version_index]
    line, count = STATE_VERSION_RE.subn(rf"\g<1>{version}", line, count=1)
    if count == 0:
        raise F5Error("No se pudo actualizar la versión en STATE.md.")
    line, count = HEADER_HITO_RE.subn(
        rf"\g<1>{hito_text}\g<2>", line, count=1
    )
    if count == 0:
        raise F5Error("No se pudo actualizar el campo 'Hito:' en STATE.md.")
    lines[version_index] = _replace_coherence(
        line,
        denominator,
        score,
        passed=passed,
        skipped=skipped,
        sha=sha,
        failed=failed,
        errors=errors,
        subtests_passed=subtests_passed,
        subtests_failed=subtests_failed,
    )


def _update_footer(lines: list[str], text: str) -> None:
    """Replace the last ``*Last updated:`` line.

    The index must be recomputed because callers insert blocks above the footer
    before updating it; a stale index would overwrite an unrelated line.
    """
    for index in range(len(lines) - 1, -1, -1):
        if lines[index].strip().startswith("*Last updated:"):
            lines[index] = f"*Last updated: {text}*"
            return


def _replace_or_insert_reconcile_block(
    lines: list[str], current_position_index: int, version: str, note: str
) -> int:
    heading = f"### Reconciliación documental ({version})"
    existing = None
    for index, line in enumerate(lines):
        if line.strip() == heading:
            existing = index
            break
    if existing is not None:
        # Replace the heading and the immediately following body line.
        lines[existing] = heading
        if existing + 1 < len(lines):
            lines[existing + 1] = note
        return existing
    block = [heading, note, ""]
    lines[current_position_index:current_position_index] = block
    return current_position_index


# ---------------------------------------------------------------------------
# Mutations (pure in-memory, then atomic write)
# ---------------------------------------------------------------------------


def apply_reconcile(
    paths: RepoPaths,
    *,
    target_version: str,
    note: str,
    metrics: EvalMetrics | None,
    denominator: str | None,
    date_str: str,
    dry_run: bool = False,
) -> str:
    doc_text = _read(paths.doc)
    state_text = _read(paths.state)
    roadmap_text = _read(paths.roadmap)

    doc = parse_doc(doc_text)
    state = parse_state(state_text)
    roadmap = parse_roadmap(roadmap_text)

    if doc.header_version != target_version:
        raise DesyncError(
            f"El Documento Maestro está en {doc.header_version}, no en {target_version}. "
            "`reconcile` no cambia la versión del SSOT documental."
        )

    state_lines = list(state.lines)
    doc_lines = list(doc.lines)
    if metrics and denominator:
        doc_lines[0] = _replace_coherence(
            doc_lines[0],
            denominator,
            metrics.score,
            **_metrics_render_kwargs(metrics),
        )
        _update_m4_canonical(
            doc_lines, target_version, denominator, skipped=metrics.skipped
        )
        _update_state_header(
            state_lines,
            version=target_version,
            hito_text=f"Reconciliación documental {target_version}",
            denominator=denominator,
            score=metrics.score,
            version_index=state.version_index,
            **_metrics_render_kwargs(metrics),
        )
    else:
        line = state_lines[state.version_index]
        state_lines[state.version_index] = STATE_VERSION_RE.sub(
            rf"\g<1>{target_version}", line, count=1
        )
    _replace_or_insert_reconcile_block(
        state_lines,
        state.current_position_index,
        target_version,
        note,
    )
    _update_footer(
        state_lines,
        f"{date_str} (reconciliación documental a {target_version}; {note})",
    )

    roadmap_lines = list(roadmap.lines)
    bullet = (
        f"- [x] **BOT-INFRA-WARP-SYNC ({target_version}): "
        f"Reconciliación documental — {note}** "
        f"[Sincronización de versión post-backfill; C4 intacto.]"
    )
    if not any(
        line.startswith(f"- [x] **BOT-INFRA-WARP-SYNC ({target_version}):")
        and "Reconciliación documental" in line
        for line in roadmap_lines
    ):
        roadmap_lines.insert(roadmap.tasks_heading + 1, bullet)
    _update_footer(
        roadmap_lines,
        f"{date_str} (reconciliación documental a {target_version}; {note})",
    )

    changes = {
        paths.doc: _join_lines(doc_lines),
        paths.state: _join_lines(state_lines),
        paths.roadmap: _join_lines(roadmap_lines),
    }
    diff = _render_diff(changes, paths.root)
    if not dry_run:
        _transactional_write(changes, paths.root / TRANSACTION_JOURNAL_REL)
    return diff


def _replace_header_version_spans(
    header: str, old_version: str, new_version: str
) -> str:
    """Replace exactly the title + ``Versión:`` version spans on line 1.

    Rebuilds the header from immutable segments; never rewrites any other
    occurrence (e.g. ``Estado: ... PUSH`` evidence or historical references).
    Fail-closed: any span_count != 2 or field mismatch raises ``F5Error``
    and callers must write nothing.
    """
    title_match = re.search(r"\((v\d+\.\d+\.\d+)\)", header)
    version_match = HEADER_VERSION_RE.search(header)

    spans: list[tuple[int, int]] = []
    title_value: str | None = None
    version_value: str | None = None

    if title_match is not None:
        title_value = title_match.group(1)
        spans.append((title_match.start(1), title_match.end(1)))

    if version_match is not None:
        version_value_match = VERSION_RE.search(version_match.group(0))
        if version_value_match is not None:
            version_value = version_value_match.group(0)
            version_start = version_match.start() + version_value_match.start()
            version_end = version_match.start() + version_value_match.end()
            spans.append((version_start, version_end))

    span_count = len(spans)
    if span_count != 2:
        raise F5Error(
            "Se esperaban exactamente 2 spans de versión en el header "
            f"(título + Versión); span_count={span_count}."
        )

    if title_value != version_value:
        raise F5Error(
            f"Versión del título ({title_value!r}) no coincide con el campo "
            f"'Versión:' ({version_value!r}); no se puede bumpear."
        )
    if title_value != old_version or version_value != old_version:
        raise F5Error(
            f"La versión {old_version} no aparece en el header; no se puede bumpear. "
            f"título={title_value!r} Versión={version_value!r}."
        )

    ordered_spans = sorted(spans, key=lambda span: span[0])
    if ordered_spans[0][1] > ordered_spans[1][0]:
        raise F5Error("Los spans de versión en el header se solapan; no se puede bumpear.")

    segments: list[str] = []
    cursor = 0
    for start, end in ordered_spans:
        segments.append(header[cursor:start])
        segments.append(new_version)
        cursor = end
    segments.append(header[cursor:])

    replacement_count = len(ordered_spans)
    if replacement_count != 2:
        raise F5Error(
            f"Reemplazos de versión esperados=2, encontrados={replacement_count}."
        )

    return "".join(segments)


def apply_certify(
    paths: RepoPaths,
    *,
    commit: CommitInfo,
    denominator: str,
    metrics: EvalMetrics,
    next_text: str,
    date_str: str,
    c4_status: str | None = None,
    dry_run: bool = False,
) -> CertifyResult:
    doc_text = _read(paths.doc)
    state_text = _read(paths.state)
    roadmap_text = _read(paths.roadmap)

    doc = parse_doc(doc_text)
    state = parse_state(state_text)
    roadmap = parse_roadmap(roadmap_text)
    validate_versions(doc, state, roadmap)
    ledger_report = validate_ledger_sync(doc_text, state_text, roadmap_text)
    if ledger_report.failed:
        raise LedgerDesyncError("\n".join(ledger_report.lines))

    if commit.ticket in doc.tickets:
        raise AlreadyDocumented(
            f"El ticket {commit.ticket} ya está documentado en el hito "
            f"{next((m.number for m in doc.milestones if m.ticket == commit.ticket), '?')}."
        )

    _check_eval_policy(metrics, denominator, DenominatorError)
    if metrics.sha != commit.sha:
        raise DenominatorError(
            f"SHA del eval {metrics.sha!r} != commit certificado {commit.sha!r}; "
            "el log no corresponde al árbol que se pretende certificar."
        )

    previous_version = doc.header_version
    version = next_patch(previous_version)
    hito = doc.last_hito + 1
    if hito in {m.number for m in doc.milestones}:
        raise F5Error(f"El número de hito calculado ({hito}) ya existe en el documento.")
    c4 = c4_status or commit.c4_status

    doc_lines = list(doc.lines)
    milestone_line = render_milestone(
        number=hito,
        ticket=commit.ticket,
        version=version,
        title=commit.title,
        components=commit.components,
        evidence=commit.evidence,
        denominator=denominator,
        score=metrics.score,
        c4_status=c4,
        **_metrics_render_kwargs(metrics),
    )
    matrix_row = render_matrix_row(
        ticket=commit.ticket,
        version=version,
        components=commit.components,
        description=commit.title,
        denominator=denominator,
        score=metrics.score,
        **_metrics_render_kwargs(metrics),
    )

    # Matrix first: inserting the milestone above the table would shift its anchors.
    doc_lines[doc.matrix_heading] = MATRIX_RANGE_RE.sub(
        rf"\g<1>(v10.47.5 a {version})", doc_lines[doc.matrix_heading]
    )
    doc_lines[doc.matrix_insert:doc.matrix_insert] = [matrix_row]
    doc_lines[doc.milestone_insert:doc.milestone_insert] = [milestone_line]

    # Header-only version bump: exactly two spans (título + Versión); never
    # touch historical milestones, PUSH evidence, or any other line.
    header = doc_lines[0]
    doc_lines[0] = _replace_header_version_spans(header, previous_version, version)
    doc_lines[0] = _replace_coherence(
        doc_lines[0],
        denominator,
        metrics.score,
        **_metrics_render_kwargs(metrics),
    )
    _update_m4_canonical(doc_lines, version, denominator, skipped=metrics.skipped)

    state_lines = list(state.lines)
    previous_phase = (
        state_lines[state.phase_index]
        if state.phase_index is not None
        else "**Phase:** BOT-BUILD-ANTERIOR"
    )
    previous_ticket = _phase_ticket(previous_phase)
    _update_state_header(
        state_lines,
        version=version,
        hito_text=f"{commit.ticket} — {commit.title}",
        denominator=denominator,
        score=metrics.score,
        version_index=state.version_index,
        **_metrics_render_kwargs(metrics),
    )

    old_current = ""
    if state.current_index is not None:
        old_current = state_lines[state.current_index].split("**Current:**", 1)[-1].strip()
    if state.previous_index is not None:
        state_lines[state.previous_index] = f"**Previous:** {old_current}"
    if state.current_index is not None:
        state_lines[state.current_index] = (
            f"**Current:** {commit.ticket} ({version}) — {commit.title}."
        )
    if state.next_index is not None:
        state_lines[state.next_index] = f"**Next:** {next_text}"

    block = _state_current_block(
        ticket=commit.ticket,
        title=commit.title,
        version=version,
        hito=hito,
        components=commit.components,
        evidence=commit.evidence,
        denominator=denominator,
        score=metrics.score,
        c4_status=c4,
        **_metrics_render_kwargs(metrics),
    )
    cp = state.current_position_index
    state_lines[cp] = f"### Posición anterior ({previous_ticket})"
    state_lines[cp:cp] = block
    _update_footer(
        state_lines,
        f"{date_str} ({commit.ticket} completado; hito {hito}; {version})",
    )

    roadmap_lines = list(roadmap.lines)
    roadmap_bullet = (
        f"- [x] **{commit.ticket} ({version}): {commit.title}** "
        f"[{commit.evidence}; componentes: {commit.components}. "
        f"{_certification_text(denominator, metrics.score, **_metrics_render_kwargs(metrics))}; "
        f"{c4}]"
    )
    roadmap_lines.insert(roadmap.tasks_heading + 1, roadmap_bullet)
    _update_footer(
        roadmap_lines,
        f"{date_str} ({commit.ticket} completado; denominador {denominator})",
    )

    changes = {
        paths.doc: _join_lines(doc_lines),
        paths.state: _join_lines(state_lines),
        paths.roadmap: _join_lines(roadmap_lines),
    }
    diff = _render_diff(changes, paths.root)
    if not dry_run:
        _transactional_write(changes, paths.root / TRANSACTION_JOURNAL_REL)
    return CertifyResult(
        previous_version=previous_version,
        version=version,
        hito=hito,
        ticket=commit.ticket,
        changed_files=list(changes),
        diff=diff,
    )


# ---------------------------------------------------------------------------
# Backfill
# ---------------------------------------------------------------------------


@dataclass
class BackfillEntry:
    number: int
    version: str
    ticket: str
    title: str
    commit: str
    components: str
    evidence: str
    denominator: str | None = None
    denominator_source: str | None = None
    score: str = "1.000"
    c4: str = "C4 intacto."
    c5: str | None = None
    notes: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "BackfillEntry":
        required = ("number", "version", "ticket", "title", "commit", "components", "evidence")
        missing = [key for key in required if not data.get(key)]
        if missing:
            raise F5Error(f"Entrada de backfill incompleta: faltan {missing}.")
        return cls(
            number=int(data["number"]),
            version=str(data["version"]),
            ticket=str(data["ticket"]),
            title=str(data["title"]),
            commit=str(data["commit"]),
            components=str(data["components"]),
            evidence=str(data["evidence"]),
            denominator=data.get("denominator"),
            denominator_source=data.get("denominator_source"),
            score=str(data.get("score", "1.000")),
            c4=str(data.get("c4", "C4 intacto.")),
            c5=data.get("c5"),
            notes=str(data.get("notes", "")),
        )

    def validate(self) -> None:
        parse_version(self.version)
        if self.denominator:
            parse_denominator(self.denominator)
        if self.c5 and self.denominator:
            raise F5Error(
                f"La entrada {self.number} tiene denominador y C5 a la vez."
            )


def validate_backfill_sequence(entries: Sequence[BackfillEntry]) -> None:
    if not entries:
        raise F5Error("El manifest de backfill no tiene entradas.")
    numbers = [entry.number for entry in entries]
    expected = list(range(numbers[0], numbers[0] + len(entries)))
    if numbers != expected:
        raise F5Error(
            f"Los números de backfill deben ser contiguos desde {numbers[0]}: "
            f"esperado={expected}, recibido={numbers}."
        )
    versions = [parse_version(entry.version) for entry in entries]
    if versions != sorted(versions):
        raise F5Error("Las versiones del backfill deben estar en orden ascendente.")
    for entry in entries:
        entry.validate()


def validate_backfill(entries: Sequence[BackfillEntry], last_hito: int) -> None:
    if not entries:
        raise F5Error("El manifest de backfill no tiene entradas.")
    if entries[0].number != last_hito + 1:
        raise F5Error(
            f"El backfill debe empezar en el hito {last_hito + 1}, "
            f"pero empieza en {entries[0].number}."
        )
    validate_backfill_sequence(entries)


def apply_backfill(
    paths: RepoPaths,
    *,
    manifest: dict[str, Any],
    metrics: EvalMetrics | None,
    denominator: str | None,
    date_str: str,
    dry_run: bool = False,
) -> BackfillResult:
    doc_text = _read(paths.doc)
    state_text = _read(paths.state)
    roadmap_text = _read(paths.roadmap)

    doc = parse_doc(doc_text)
    state = parse_state(state_text)
    roadmap = parse_roadmap(roadmap_text)

    entries = [BackfillEntry.from_dict(item) for item in manifest.get("entries", [])]
    validate_backfill(entries, doc.last_hito)

    target_version = manifest.get("target_version", entries[-1].version)
    parse_version(target_version)
    hito_start = entries[0].number
    hito_end = entries[-1].number

    # Matrix first: inserting milestones above the table would shift its anchors.
    doc_lines = list(doc.lines)
    milestone_lines = [
        render_milestone(
            number=entry.number,
            ticket=entry.ticket,
            version=entry.version,
            title=entry.title,
            components=entry.components,
            evidence=entry.evidence,
            denominator=entry.denominator,
            score=entry.score,
            c4_status=entry.c4,
            c5=entry.c5,
        )
        for entry in entries
    ]
    matrix_rows = [
        render_matrix_row(
            ticket=entry.ticket,
            version=entry.version,
            components=entry.components,
            description=entry.title,
            denominator=entry.denominator,
            score=entry.score,
            c5=entry.c5,
        )
        for entry in entries
    ]
    matrix_title_to = manifest.get("matrix_title_to", target_version)
    doc_lines[doc.matrix_heading] = MATRIX_RANGE_RE.sub(
        rf"\g<1>(v10.47.5 a {matrix_title_to})", doc_lines[doc.matrix_heading]
    )
    doc_lines[doc.matrix_insert:doc.matrix_insert] = list(reversed(matrix_rows))
    doc_lines[doc.milestone_insert:doc.milestone_insert] = list(reversed(milestone_lines))

    repair = manifest.get("repair")
    if repair:
        repair_number = int(repair["milestone"])
        repair_from = str(repair["from"])
        repair_to = str(repair["to"])
        repaired = False
        for index in range(doc.milestone_heading + 1, len(doc_lines)):
            if MILESTONE_LINE_RE.match(doc_lines[index]) and doc_lines[index].startswith(
                f"{repair_number}."
            ):
                if repair_from in doc_lines[index]:
                    doc_lines[index] = doc_lines[index].replace(repair_from, repair_to)
                    repaired = True
                break
        if not repaired:
            raise F5Error(
                f"No se pudo reparar el hito {repair_number}: "
                f"no se encontró {repair_from}."
            )

    if metrics and denominator:
        # Header version and metrics are current-state values, not historical ones.
        current_header = format_version(parse_version(doc_lines[0]))
        if current_header != target_version:
            doc_lines[0] = doc_lines[0].replace(current_header, target_version)
        doc_lines[0] = _replace_coherence(
            doc_lines[0],
            denominator,
            metrics.score,
            **_metrics_render_kwargs(metrics),
        )
        _update_m4_canonical(
            doc_lines, target_version, denominator, skipped=metrics.skipped
        )

    state_lines = list(state.lines)
    if metrics and denominator:
        _update_state_header(
            state_lines,
            version=target_version,
            hito_text=f"Backfill documental v10.78.1–v10.78.10",
            denominator=denominator,
            score=metrics.score,
            version_index=state.version_index,
            **_metrics_render_kwargs(metrics),
        )
    else:
        state_lines[state.version_index] = STATE_VERSION_RE.sub(
            rf"\g<1>{target_version}", state_lines[state.version_index], count=1
        )
    _replace_or_insert_reconcile_block(
        state_lines,
        state.current_position_index,
        target_version,
        manifest.get(
            "reconcile_note",
            "Backfill v10.78.1–v10.78.10; hito 43 reparado; hitos 44–54 agregados.",
        ),
    )
    _update_footer(
        state_lines,
        f"{date_str} (backfill documental a {target_version}; hitos {hito_start}–{hito_end})",
    )

    roadmap_lines = list(roadmap.lines)
    bullet = (
        f"- [x] **BOT-INFRA-WARP-SYNC ({target_version}): "
        "Reconciliación documental — backfill v10.78.1–v10.78.10** "
        f"[Hitos {hito_start}–{hito_end}; reparación hito 43; "
        "C4 intacto; sin cambios de código.]"
    )
    if not any(
        line.startswith(f"- [x] **BOT-INFRA-WARP-SYNC ({target_version}):")
        and "Reconciliación documental" in line
        for line in roadmap_lines
    ):
        roadmap_lines.insert(roadmap.tasks_heading + 1, bullet)
    _update_footer(
        roadmap_lines,
        f"{date_str} (backfill documental a {target_version}; hitos {hito_start}–{hito_end})",
    )

    changes = {
        paths.doc: _join_lines(doc_lines),
        paths.state: _join_lines(state_lines),
        paths.roadmap: _join_lines(roadmap_lines),
    }
    diff = _render_diff(changes, paths.root)
    if not dry_run:
        _transactional_write(changes, paths.root / TRANSACTION_JOURNAL_REL)
    return BackfillResult(
        version=target_version,
        hito_start=hito_start,
        hito_end=hito_end,
        changed_files=list(changes),
        diff=diff,
    )


# ---------------------------------------------------------------------------
# [C5-214] Append-only milestone / reconcile-hito
# ---------------------------------------------------------------------------


class PartialMilestoneError(F5Error):
    """Algunos artefactos del hito existen y otros faltan."""


class MilestoneConflict(F5Error):
    """El hito existe con contenido distinto al esperado."""


@dataclass
class AppendMilestoneResult:
    status: str
    number: int
    version: str
    ticket: str
    changed_files: list[Path] = field(default_factory=list)
    diff: str = ""


@dataclass(frozen=True)
class VersionTokenRepair:
    """[C5-214] Reparación EXACTA de un token de versión accidental."""

    number: int
    ticket: str
    occurrence: str  # "milestone" | "matrix"
    from_version: str
    to_version: str
    proof_ref: str


_POINTER_RE = re.compile(
    r"(?P<ticket>[A-Za-z0-9_.\-]+)\s*\((?P<version>v\d+\.\d+\.\d+)\)[:\-–—]?\s*(?P<title>.*)"
)


def _canonical_pointer(text: str) -> tuple[str, str, str] | None:
    match = _POINTER_RE.search(str(text or ""))
    if not match:
        return None
    title = match.group("title").split("**", 1)[0].strip().rstrip(".")
    return (match.group("ticket"), match.group("version"), title)


def _validate_next_text(next_text: str, ticket: str, version: str) -> None:
    """[C5-214] State.Next debe apuntar al PRÓXIMO hito pendiente."""
    text = str(next_text or "").strip()
    if not text:
        raise F5Error(
            "--next es obligatorio: State.Next debe apuntar al próximo hito pendiente."
        )
    pointer = _canonical_pointer(text)
    if pointer is None:
        return
    if pointer[0] == ticket and pointer[1] == version:
        raise F5Error(
            "State.Next no puede apuntar al hito recién añadido; "
            "debe apuntar al próximo hito pendiente."
        )
    if parse_version(pointer[1]) < parse_version(version):
        raise F5Error(
            f"State.Next ({pointer[1]}) no puede apuntar a una versión anterior "
            f"al hito añadido ({version})."
        )


def _render_roadmap_bullet(
    *,
    ticket: str,
    version: str,
    title: str,
    evidence: str,
    components: str,
    denominator: str,
    score: str,
    c4_status: str,
    passed: int | None = None,
    skipped: int = 0,
    sha: str = "",
    failed: int = 0,
    errors: int = 0,
    subtests_passed: int = 0,
    subtests_failed: int = 0,
) -> str:
    return (
        f"- [x] **{ticket} ({version}): {title}** "
        f"[{evidence}; componentes: {components}. "
        f"{_certification_text(denominator, score, passed=passed, skipped=skipped, sha=sha, failed=failed, errors=errors, subtests_passed=subtests_passed, subtests_failed=subtests_failed)}; "
        f"{c4_status}]"
    )


def _matrix_rows(doc: DocModel) -> list[str]:
    rows = []
    for line in doc.lines[doc.matrix_insert:]:
        if not line.strip().startswith("|"):
            break
        rows.append(line)
    return rows


def _matrix_row_ticket(line: str) -> str | None:
    match = re.match(r"\|\s*\[?([^\]|(]+?)\]?\s*\((v\d+\.\d+\.\d+)\)", line)
    return match.group(1).strip() if match else None


def _roadmap_task_ticket(line: str) -> str | None:
    match = re.match(
        r"^\s*- \[[ x]\] \*\*\[?([^\](\*]+?)\]?\s*\((v\d+\.\d+\.\d+)\)", line
    )
    return match.group(1).strip() if match else None


def _is_subsequence(old: Sequence[str], new: Sequence[str]) -> bool:
    iterator = iter(new)
    for line in old:
        for candidate in iterator:
            if candidate == line:
                break
        else:
            return False
    return True


def _subsequence_excluding(
    old: Sequence[str], new: Sequence[str], allowed: set[int]
) -> bool:
    iterator = iter(new)
    for index, line in enumerate(old):
        if index in allowed:
            continue
        for candidate in iterator:
            if candidate == line:
                break
        else:
            return False
    return True


def _header_title_version(line: str) -> str | None:
    match = re.search(r"\((v\d+\.\d+\.\d+)\)", line)
    return match.group(1) if match else None


def _header_version_field(line: str) -> str | None:
    match = HEADER_VERSION_RE.search(line)
    if not match:
        return None
    version = VERSION_RE.search(match.group(0))
    return version.group(0) if version else None


def _header_estado(line: str) -> str:
    match = re.search(r"Estado:.*?(?=·\s*Coherence Score:|\Z)", line)
    return match.group(0) if match else ""


def _expected_state_lines(
    *,
    ticket: str,
    title: str,
    version: str,
    components: str,
    evidence: str,
    denominator: str,
    score: str,
    c4_status: str,
    passed: int | None = None,
    skipped: int = 0,
    sha: str = "",
    failed: int = 0,
    errors: int = 0,
    subtests_passed: int = 0,
    subtests_failed: int = 0,
) -> list[str]:
    return [
        f"**Phase:** {ticket} ({version}) — {title}.",
        f"- **Evidencia:** {evidence}",
        f"- **Componentes:** {components}",
        (
            f"- **{_certification_text(denominator, score, passed=passed, skipped=skipped, sha=sha, failed=failed, errors=errors, subtests_passed=subtests_passed, subtests_failed=subtests_failed)}; "
            f"{c4_status}"
        ),
    ]


_CERT_TEXT_RE = re.compile(r"Certificación: .*?(?=\. C4|; C4|\])")
_MATRIX_CERT_RE = re.compile(r"(\*\*Denominador REAL: ).*?(\*\*)")


def _normalize_certification(line: str) -> str:
    """Compara identidad de artefactos ignorando el bloque de métricas.

    Se usa SOLO cuando no hay metrics (detección de noop sin eval): el SHA y los
    conteos crudos no son conocidos por la línea de comandos, pero ticket,
    versión, evidencia, componentes, denominador y C4 siguen comparándose.
    """
    line = _CERT_TEXT_RE.sub("Certificación: <CERT>", line)
    return _MATRIX_CERT_RE.sub(r"\1<CERT>\2", line)


def _classify_milestone_artifacts(
    paths: RepoPaths,
    *,
    ticket: str,
    title: str,
    version: str,
    components: str,
    evidence: str,
    denominator: str,
    score: str,
    c4_status: str,
    next_text: str = "",
    passed: int | None = None,
    skipped: int = 0,
    sha: str = "",
    failed: int = 0,
    errors: int = 0,
    subtests_passed: int = 0,
    subtests_failed: int = 0,
) -> dict[str, bool]:
    """Detecta qué artefactos del hito existen. No ejecuta eval."""
    doc = parse_doc(_read(paths.doc))
    state = parse_state(_read(paths.state))
    roadmap = parse_roadmap(_read(paths.roadmap))

    render_kwargs = dict(
        passed=passed,
        skipped=skipped,
        sha=sha,
        failed=failed,
        errors=errors,
        subtests_passed=subtests_passed,
        subtests_failed=subtests_failed,
    )
    expected_milestone = render_milestone(
        number=doc.last_hito + 1,
        ticket=ticket,
        version=version,
        title=title,
        components=components,
        evidence=evidence,
        denominator=denominator,
        score=score,
        c4_status=c4_status,
        **render_kwargs,
    )
    # El número puede diferir si el hito ya existe; se compara por contenido
    # salvo el prefijo numérico.
    expected_milestone_body = expected_milestone.split(". ", 1)[1]
    expected_matrix = render_matrix_row(
        ticket=ticket,
        version=version,
        components=components,
        description=title,
        denominator=denominator,
        score=score,
        **render_kwargs,
    )
    expected_roadmap = _render_roadmap_bullet(
        ticket=ticket,
        version=version,
        title=title,
        evidence=evidence,
        components=components,
        denominator=denominator,
        score=score,
        c4_status=c4_status,
        **render_kwargs,
    )
    expected_state = _expected_state_lines(
        ticket=ticket,
        title=title,
        version=version,
        components=components,
        evidence=evidence,
        denominator=denominator,
        score=score,
        c4_status=c4_status,
        **render_kwargs,
    )
    # Sin metrics (noop sin eval) no se conoce SHA/conteos crudos: comparar
    # identidad ignorando solo el bloque de certificación.
    cmp = _normalize_certification if not sha else (lambda line: line)

    milestone_lines = [m.line for m in doc.milestones if m.ticket == ticket]
    matrix_lines = [line for line in _matrix_rows(doc) if _matrix_row_ticket(line) == ticket]
    roadmap_lines = [line for line in roadmap.lines if _roadmap_task_ticket(line) == ticket]

    current_index = state.current_position_index
    current_end = len(state.lines)
    for index in range(current_index + 1, len(state.lines)):
        if state.lines[index].startswith("### "):
            current_end = index
            break
    current_block = state.lines[current_index:current_end]
    ticket_pattern = re.compile(rf"^\*\*Phase:\*\*\s+{re.escape(ticket)}\b")
    state_ticket_locations = [
        index for index, line in enumerate(state.lines) if ticket_pattern.match(line)
    ]
    if len(state_ticket_locations) > 1:
        raise MilestoneConflict(f"El ticket {ticket} aparece duplicado en STATE.")
    state_ticket_anywhere = bool(state_ticket_locations)
    state_ticket_present = any(ticket_pattern.match(line) for line in current_block)
    current_expected = f"**Current:** {ticket} ({version}) — {title}."
    current_ok = current_expected in state.lines
    next_ok = (not next_text) or (f"**Next:** {next_text}" in state.lines)
    previous_ok = any(line.startswith("**Previous:**") for line in state.lines)
    status_ok = (
        f"**Status:** CERTIFICADO — F5 COMPLETADO ({version}):" in current_block
    )
    current_block_cmp = {cmp(line) for line in current_block}
    state_complete = (
        all(cmp(line) in current_block_cmp for line in expected_state)
        and current_ok
        and next_ok
        and previous_ok
        and status_ok
    )
    if state_ticket_present:
        if expected_state[0] not in current_block:
            raise MilestoneConflict(
                f"El bloque STATE de {ticket} tiene Phase con contenido distinto."
            )
        for expected_line in expected_state[1:]:
            key = expected_line.split(":", 1)[0] + ":"
            matching_key = [line for line in current_block if line.startswith(key)]
            if matching_key and cmp(matching_key[0]) != cmp(expected_line):
                raise MilestoneConflict(
                    f"El bloque STATE de {ticket} tiene {key} con contenido distinto."
                )
        state_status = [line for line in current_block if line.startswith("**Status:**")]
        if state_status and not status_ok:
            raise MilestoneConflict(
                f"El bloque STATE de {ticket} tiene Status con contenido distinto."
            )
    current_for_ticket = [
        line for line in state.lines if line.startswith(f"**Current:** {ticket}")
    ]
    if current_for_ticket and not current_ok:
        raise MilestoneConflict(
            f"State.Current de {ticket} existe con contenido distinto."
        )
    next_for_ticket = [
        line for line in state.lines if line.startswith(f"**Next:** {ticket}")
    ]
    if next_for_ticket and not next_ok:
        raise MilestoneConflict(
            f"State.Next de {ticket} existe con contenido distinto."
        )
    if next_text:
        _validate_next_text(next_text, ticket, version)

    present = {
        "milestone": bool(milestone_lines),
        "matrix": bool(matrix_lines),
        "roadmap": bool(roadmap_lines),
        "state": bool(state_ticket_present and state_complete),
        "state_artifact": state_ticket_anywhere,
    }

    if present["milestone"]:
        if len(milestone_lines) != 1 or cmp(
            milestone_lines[0].split(". ", 1)[1]
        ) != cmp(expected_milestone_body):
            raise MilestoneConflict(
                f"El hito {ticket} existe con contenido distinto al esperado."
            )
    if present["matrix"]:
        if len(matrix_lines) != 1 or cmp(matrix_lines[0]) != cmp(expected_matrix):
            raise MilestoneConflict(
                f"La fila de matriz de {ticket} existe con contenido distinto."
            )
    if present["roadmap"]:
        if len(roadmap_lines) != 1 or cmp(roadmap_lines[0]) != cmp(expected_roadmap):
            raise MilestoneConflict(
                f"La entrada de ROADMAP de {ticket} existe con contenido distinto."
            )
    if present["state"]:
        state_cmp = {cmp(line) for line in state.lines}
        missing = [line for line in expected_state if cmp(line) not in state_cmp]
        if missing:
            raise MilestoneConflict(
                f"El bloque STATE de {ticket} está incompleto: {len(missing)} línea(s) faltan."
            )
    return present


_REQUIRED_ARTIFACT_KEYS = ("milestone", "matrix", "roadmap", "state")


def _all_artifacts_present(present: dict[str, bool]) -> bool:
    return all(present.get(key, False) for key in _REQUIRED_ARTIFACT_KEYS)


def _no_artifacts_present(present: dict[str, bool]) -> bool:
    return not any(present.get(key, False) for key in _REQUIRED_ARTIFACT_KEYS) and not present.get(
        "state_artifact", False
    )


def _read_proof_doc(root: Path, proof_ref: str) -> str:
    """Lee la fuente de prueba de un repair: archivo o `git show REF:doc`."""
    candidate = Path(proof_ref)
    if not candidate.is_absolute():
        candidate = root / candidate
    if candidate.exists() and candidate.is_file():
        return candidate.read_text(encoding="utf-8")
    result = subprocess.run(
        ["git", "show", f"{proof_ref}:{DOC_REL.as_posix()}"],
        cwd=root,
        text=True,
        capture_output=True,
    )
    if result.returncode != 0:
        raise F5Error(
            f"No se pudo leer proof_ref {proof_ref!r}: {(result.stderr or result.stdout).strip()}"
        )
    return result.stdout


def _apply_version_token_repairs(
    lines: list[str], repairs: Sequence[VersionTokenRepair], root: Path
) -> tuple[list[str], set[int]]:
    """Repara SOLO tokens de versión accidentales con proof_ref exacto."""
    result = list(lines)
    changed: set[int] = set()
    for repair in repairs:
        if repair.occurrence not in {"milestone", "matrix"}:
            raise F5Error(
                f"occurrence inválida {repair.occurrence!r}; usa 'milestone' o 'matrix'."
            )
        proof = _read_proof_doc(root, repair.proof_ref)
        if repair.occurrence == "milestone":
            prefix = f"{repair.number}. **{repair.ticket} ({repair.from_version})"
        else:
            prefix = f"| {repair.ticket} ({repair.from_version})"
        matches = [index for index, line in enumerate(result) if line.startswith(prefix)]
        if len(matches) != 1:
            raise F5Error(
                f"Repair esperaba exactamente 1 línea {prefix!r}; encontradas {len(matches)}."
            )
        index = matches[0]
        original = result[index]
        token = f"({repair.from_version})"
        if original.count(token) != 1:
            raise F5Error(
                f"El token {token} no es único en la línea; se rechaza el repair."
            )
        repaired = original.replace(token, f"({repair.to_version})", 1)
        # proof_ref certifica el ESTADO VERDADERO (post-repair), no el
        # accidental; sin esa prueba el repair se rechaza.
        if repaired not in proof.splitlines():
            raise F5Error(
                f"proof_ref {repair.proof_ref!r} no contiene la línea reparada exacta; "
                "se rechaza el repair."
            )
        result[index] = repaired
        changed.add(index)
    return result, changed


def _verify_append_only(
    *,
    old_doc: list[str],
    new_doc: list[str],
    old_state: list[str],
    new_state: list[str],
    old_roadmap: list[str],
    new_roadmap: list[str],
    number: int,
    ticket: str,
    title: str,
    version: str,
    next_text: str,
    denominator: str,
    allowed_doc_indices: set[int] | None = None,
    allowed_state_indices: set[int] | None = None,
    expected_new_roadmap: str,
    passed: int | None = None,
    skipped: int = 0,
    sha: str = "",
    failed: int = 0,
    errors: int = 0,
    subtests_passed: int = 0,
    subtests_failed: int = 0,
) -> None:
    """Fail-closed: solo se permite lo append-only declarado."""
    old_doc_model = parse_doc(_join_lines(old_doc))
    new_doc_model = parse_doc(_join_lines(new_doc))
    old_state_model = parse_state(_join_lines(old_state))
    new_state_model = parse_state(_join_lines(new_state))
    old_roadmap_model = parse_roadmap(_join_lines(old_roadmap))
    new_roadmap_model = parse_roadmap(_join_lines(new_roadmap))

    validate_versions(new_doc_model, new_state_model, new_roadmap_model)
    total, tests, scripts = parse_denominator(denominator)

    if new_doc_model.last_hito != number:
        raise F5Error(
            f"Postcheck: último hito {new_doc_model.last_hito} != esperado {number}."
        )
    milestone_matches = [
        m.line for m in new_doc_model.milestones if m.ticket == ticket
    ]
    if len(milestone_matches) != 1:
        raise F5Error(
            f"Postcheck: {ticket} debe tener exactamente 1 hito; tiene {len(milestone_matches)}."
        )
    matrix_matches = [
        line for line in _matrix_rows(new_doc_model) if _matrix_row_ticket(line) == ticket
    ]
    if len(matrix_matches) != 1:
        raise F5Error(
            f"Postcheck: {ticket} debe tener exactamente 1 fila de matriz; tiene {len(matrix_matches)}."
        )

    if set(new_doc_model.missing_numbers) - set(old_doc_model.missing_numbers):
        raise F5Error("Postcheck: el append introdujo un número de hito faltante nuevo.")
    if set(new_doc_model.duplicated_numbers) - set(old_doc_model.duplicated_numbers):
        raise F5Error("Postcheck: el append introdujo un hito duplicado nuevo.")

    # Maestro: historia intacta salvo header/M4/matriz-range declarados.
    default_doc_allowed = {0, new_doc_model.matrix_heading}
    m4_index = next(
        (i for i, line in enumerate(old_doc) if line.startswith("Cifras canónicas (M4-003")),
        None,
    )
    if m4_index is not None:
        default_doc_allowed.add(m4_index)
    doc_allowed = default_doc_allowed | set(allowed_doc_indices or set())
    if not _subsequence_excluding(old_doc, new_doc, doc_allowed):
        raise F5Error("Postcheck: se reescribió contenido histórico del Documento Maestro.")
    old_milestone_lines = [m.line for m in old_doc_model.milestones]
    new_milestone_lines = [m.line for m in new_doc_model.milestones]
    if len(new_milestone_lines) == len(old_milestone_lines) + 1:
        if new_milestone_lines[1:] != old_milestone_lines:
            raise F5Error("Postcheck: hitos históricos no son byte-idénticos.")
    elif len(new_milestone_lines) == len(old_milestone_lines):
        if new_milestone_lines != old_milestone_lines:
            raise F5Error("Postcheck: hitos históricos no son byte-idénticos.")
    else:
        raise F5Error("Postcheck: número inesperado de hitos.")

    old_matrix_lines = _matrix_rows(old_doc_model)
    new_matrix_lines = _matrix_rows(new_doc_model)
    if len(new_matrix_lines) == len(old_matrix_lines) + 1:
        if new_matrix_lines[1:] != old_matrix_lines:
            raise F5Error("Postcheck: matriz histórica no es byte-idéntica.")
    elif len(new_matrix_lines) == len(old_matrix_lines):
        if new_matrix_lines != old_matrix_lines:
            raise F5Error("Postcheck: matriz histórica no es byte-idéntica.")
    else:
        raise F5Error("Postcheck: número inesperado de filas de matriz.")

    old_header = old_doc[0]
    new_header = new_doc[0]
    if _header_title_version(old_header) != _header_title_version(new_header):
        raise F5Error("Postcheck: cambió el span de versión del título del header.")
    if _header_version_field(old_header) != _header_version_field(new_header):
        raise F5Error("Postcheck: cambió el span 'Versión:' del header.")
    if _header_estado(old_header) != _header_estado(new_header):
        raise F5Error("Postcheck: cambió la evidencia 'Estado: ... PUSH'.")
    if sha:
        expected_coherence = (
            f"SHA {sha}; {passed}/{total} items puntuables PASSED, "
            f"{failed} failed, {errors} errors, {skipped} skipped"
        )
    elif skipped:
        expected_coherence = (
            f"{passed}/{total} items puntuables PASSED, 0 failed, "
            f"{skipped} skipped ({SKIP_MARKER})"
        )
    else:
        expected_coherence = f"{total}/{total} items puntuables"
    if expected_coherence not in new_header:
        raise F5Error("Postcheck: Coherence no refleja el denominador.")
    if not any(
        line.startswith("Cifras canónicas (M4-003")
        and f"**{total} recolectados = {tests} tests/ + {scripts} scripts/**" in line
        for line in new_doc
    ):
        raise F5Error("Postcheck: M4-003 no refleja el denominador.")

    # STATE: solo header, Previous/Current/Next, footer y el heading de posición.
    state_allowed = {
        old_state_model.version_index,
        old_state_model.current_position_index,
        old_state_model.footer_index,
    }
    for optional in (
        old_state_model.previous_index,
        old_state_model.current_index,
        old_state_model.next_index,
    ):
        if optional is not None:
            state_allowed.add(optional)
    state_allowed |= set(allowed_state_indices or set())
    if not _subsequence_excluding(old_state, new_state, state_allowed):
        raise F5Error("Postcheck: se reescribió contenido histórico de STATE.md.")
    if new_state_model.version != version:
        raise F5Error(f"Postcheck: STATE.md quedó en {new_state_model.version}.")
    if f"**Next:** {next_text}" not in new_state:
        raise F5Error("Postcheck: State.Next no apunta al próximo hito pendiente.")
    if f"**Current:** {ticket} ({version}) — {title}." not in new_state:
        raise F5Error("Postcheck: State.Current no apunta al hito añadido.")

    # ROADMAP: solo footer + exactamente un bullet nuevo.
    roadmap_allowed = {old_roadmap_model.footer_index}
    roadmap_allowed |= set()
    if not _subsequence_excluding(old_roadmap, new_roadmap, roadmap_allowed):
        raise F5Error("Postcheck: se reescribió contenido histórico de ROADMAP.md.")
    old_tasks = [l for l in old_roadmap if re.match(r"^\s*- \[[ x]\]", l)]
    new_tasks = [l for l in new_roadmap if re.match(r"^\s*- \[[ x]\]", l)]
    if len(new_tasks) == len(old_tasks):
        # Reconcile de artifacts parciales: la tarea ya existía.
        if expected_new_roadmap not in old_tasks:
            raise F5Error("Postcheck: ROADMAP no contiene el bullet esperado.")
    elif len(new_tasks) == len(old_tasks) + 1:
        if expected_new_roadmap not in new_tasks:
            raise F5Error("Postcheck: el bullet nuevo de ROADMAP no coincide con el render.")
        if any(
            line.startswith("- [x] **BOT-INFRA-WARP-SYNC")
            for line in new_tasks
            if line not in old_tasks
        ):
            raise F5Error("Postcheck: se insertó un WARP-SYNC no solicitado.")
    else:
        raise F5Error("Postcheck: ROADMAP ganó más de una tarea.")
    if new_roadmap_model.version != version:
        raise F5Error(f"Postcheck: ROADMAP.md quedó en {new_roadmap_model.version}.")


def apply_append_milestone(
    paths: RepoPaths,
    *,
    ticket: str,
    title: str,
    components: str,
    evidence: str,
    denominator: str,
    score: str,
    c4_status: str,
    next_text: str,
    date_str: str,
    version: str | None = None,
    number: int | None = None,
    metrics: EvalMetrics | None = None,
    dry_run: bool = False,
) -> AppendMilestoneResult:
    """[C5-214] Añade un hito a la versión actual SIN bump y sin reescribir.

    Sin eval si el hito ya está completo (``noop_already_documented``).
    """
    doc_text = _read(paths.doc)
    state_text = _read(paths.state)
    roadmap_text = _read(paths.roadmap)
    doc = parse_doc(doc_text)
    state = parse_state(state_text)
    roadmap = parse_roadmap(roadmap_text)

    present = _classify_milestone_artifacts(
        paths,
        ticket=ticket,
        title=title,
        version=version or doc.header_version,
        components=components,
        evidence=evidence,
        denominator=denominator,
        score=score,
        c4_status=c4_status,
        next_text=next_text,
        **_metrics_render_kwargs(metrics),
    )
    if _all_artifacts_present(present):
        return AppendMilestoneResult(
            status="noop_already_documented",
            number=doc.last_hito,
            version=version or doc.header_version,
            ticket=ticket,
        )
    if not _no_artifacts_present(present):
        raise PartialMilestoneError(
            "El hito existe parcialmente; usa reconcile-hito con proof_ref explícito."
        )

    validate_versions(doc, state, roadmap)
    version = version or doc.header_version
    if version != doc.header_version:
        raise F5Error(
            f"--version {version} != header {doc.header_version}; "
            "version_policy=next está excluido de este ticket."
        )
    number = number if number is not None else doc.last_hito + 1
    if number != doc.last_hito + 1:
        raise F5Error(
            f"--number {number} != last_hito+1 ({doc.last_hito + 1}); no se renumera."
        )
    if ticket in doc.tickets:
        raise MilestoneConflict(f"{ticket} ya existe en el Maestro.")
    parse_denominator(denominator)
    if metrics is None:
        raise F5Error("metrics es obligatorio para append-milestone.")
    validate_eval(metrics, denominator)
    if score != metrics.score:
        raise DenominatorError(
            f"--score {score} != Score del eval {metrics.score}; no se certifica."
        )
    _validate_next_text(next_text, ticket, version)

    milestone = render_milestone(
        number=number,
        ticket=ticket,
        version=version,
        title=title,
        components=components,
        evidence=evidence,
        denominator=denominator,
        score=score,
        c4_status=c4_status,
        **_metrics_render_kwargs(metrics),
    )
    matrix_row = render_matrix_row(
        ticket=ticket,
        version=version,
        components=components,
        description=title,
        denominator=denominator,
        score=score,
        **_metrics_render_kwargs(metrics),
    )
    roadmap_bullet = _render_roadmap_bullet(
        ticket=ticket,
        version=version,
        title=title,
        evidence=evidence,
        components=components,
        denominator=denominator,
        score=score,
        c4_status=c4_status,
        **_metrics_render_kwargs(metrics),
    )

    doc_lines = list(doc.lines)
    doc_lines[doc.matrix_heading], count = MATRIX_RANGE_RE.subn(
        rf"\g<1>(v10.47.5 a {version})", doc_lines[doc.matrix_heading], count=1
    )
    if count != 1:
        raise F5Error("No se pudo actualizar el rango de la Matriz Histórica.")
    doc_lines[doc.matrix_insert:doc.matrix_insert] = [matrix_row]
    doc_lines[doc.milestone_insert:doc.milestone_insert] = [milestone]
    doc_lines[0] = _replace_coherence(
        doc_lines[0],
        denominator,
        score,
        **_metrics_render_kwargs(metrics),
    )
    _update_m4_canonical(doc_lines, version, denominator, skipped=metrics.skipped)

    state_lines = list(state.lines)
    _update_state_header(
        state_lines,
        version=version,
        hito_text=f"{ticket} — {title}",
        denominator=denominator,
        score=score,
        version_index=state.version_index,
        **_metrics_render_kwargs(metrics),
    )
    old_current = ""
    if state.current_index is not None:
        old_current = state_lines[state.current_index].split("**Current:**", 1)[-1].strip()
    if state.previous_index is not None:
        state_lines[state.previous_index] = f"**Previous:** {old_current}"
    if state.current_index is not None:
        state_lines[state.current_index] = f"**Current:** {ticket} ({version}) — {title}."
    if state.next_index is not None:
        state_lines[state.next_index] = f"**Next:** {next_text}"
    block = _state_current_block(
        ticket=ticket,
        title=title,
        version=version,
        hito=number,
        components=components,
        evidence=evidence,
        denominator=denominator,
        score=score,
        c4_status=c4_status,
        **_metrics_render_kwargs(metrics),
    )
    cp = state.current_position_index
    previous_phase = state_lines[state.phase_index] if state.phase_index is not None else "**Phase:** BOT-BUILD-ANTERIOR"
    state_lines[cp] = f"### Posición anterior ({_phase_ticket(previous_phase)})"
    state_lines[cp:cp] = block
    _update_footer(
        state_lines, f"{date_str} ({ticket} completado; hito {number}; {version})"
    )

    roadmap_lines = list(roadmap.lines)
    roadmap_lines.insert(roadmap.tasks_heading + 1, roadmap_bullet)
    _update_footer(
        roadmap_lines,
        f"{date_str} ({ticket} completado; denominador {denominator})",
    )

    _verify_append_only(
        old_doc=doc.lines,
        new_doc=doc_lines,
        old_state=state.lines,
        new_state=state_lines,
        old_roadmap=roadmap.lines,
        new_roadmap=roadmap_lines,
        number=number,
        ticket=ticket,
        title=title,
        version=version,
        next_text=next_text,
        denominator=denominator,
        expected_new_roadmap=roadmap_bullet,
        **_metrics_render_kwargs(metrics),
    )

    changes = {
        paths.doc: _join_lines(doc_lines),
        paths.state: _join_lines(state_lines),
        paths.roadmap: _join_lines(roadmap_lines),
    }
    diff = _render_diff(changes, paths.root)
    if not dry_run:
        def _postcheck() -> None:
            # Postcheck sobre disco DENTRO de la transacción: si falla, la
            # escritura se revierte desde los backups.
            _verify_append_only(
                old_doc=doc.lines,
                new_doc=_read(paths.doc).splitlines(),
                old_state=state.lines,
                new_state=_read(paths.state).splitlines(),
                old_roadmap=roadmap.lines,
                new_roadmap=_read(paths.roadmap).splitlines(),
                number=number,
                ticket=ticket,
                title=title,
                version=version,
                next_text=next_text,
                denominator=denominator,
                expected_new_roadmap=roadmap_bullet,
                **_metrics_render_kwargs(metrics),
            )

        _transactional_write(
            changes, paths.root / TRANSACTION_JOURNAL_REL, postcheck=_postcheck
        )
    return AppendMilestoneResult(
        status="appended",
        number=number,
        version=version,
        ticket=ticket,
        changed_files=list(changes),
        diff=diff,
    )


def apply_reconcile_hito(
    paths: RepoPaths,
    *,
    ticket: str,
    title: str,
    components: str,
    evidence: str,
    denominator: str,
    score: str,
    c4_status: str,
    next_text: str,
    date_str: str,
    number: int,
    version: str,
    repairs: Sequence[VersionTokenRepair] = (),
    allow_partial_artifacts: bool = False,
    proof_ref: str = "",
    sync_version: bool = False,
    metrics: EvalMetrics | None = None,
    dry_run: bool = False,
) -> AppendMilestoneResult:
    """[C5-214] Reconcilia un hito parcial/same-version con repairs explícitos.

    Nunca reescribe hitos anteriores: completa artifacts ausentes del hito
    `number` y, opcionalmente, repara tokens de versión accidentales con
    `proof_ref` exacto.
    """
    doc_text = _read(paths.doc)
    state_text = _read(paths.state)
    roadmap_text = _read(paths.roadmap)
    doc = parse_doc(doc_text)
    state = parse_state(state_text)
    roadmap = parse_roadmap(roadmap_text)

    if version != doc.header_version:
        raise F5Error(
            f"--version {version} != header {doc.header_version}; "
            "version_policy=next está excluido de este ticket."
        )
    if number > doc.last_hito + 1:
        raise F5Error(
            f"No se pueden inventar huecos: number={number}, last_hito={doc.last_hito}."
        )

    repaired_doc_lines, repaired_indices = _apply_version_token_repairs(
        doc.lines, repairs, paths.root
    )

    present = _classify_milestone_artifacts(
        paths,
        ticket=ticket,
        title=title,
        version=version,
        components=components,
        evidence=evidence,
        denominator=denominator,
        score=score,
        c4_status=c4_status,
        next_text=next_text,
        **_metrics_render_kwargs(metrics),
    )
    if _all_artifacts_present(present) and not repaired_indices:
        return AppendMilestoneResult(
            status="noop_already_documented",
            number=number,
            version=version,
            ticket=ticket,
        )
    if not _no_artifacts_present(present):
        if not allow_partial_artifacts or not proof_ref:
            raise PartialMilestoneError(
                "Hito parcial: exige allow_partial_artifacts + proof_ref explícito."
            )
        if number != doc.last_hito:
            raise F5Error(
                "La reconciliación parcial solo se permite sobre el último hito; "
                "nunca reescribe hitos anteriores."
            )
    else:
        if number != doc.last_hito + 1:
            raise F5Error(
                f"--number {number} != last_hito+1 ({doc.last_hito + 1})."
            )

    if (state.version != version or roadmap.version != version) and not sync_version:
        raise DesyncError(
            f"STATE={state.version}, ROADMAP={roadmap.version}, Maestro={version}. "
            "Usa --sync-version explícito."
        )

    parse_denominator(denominator)
    if metrics is None:
        raise F5Error("metrics es obligatorio para reconcile-hito.")
    validate_eval(metrics, denominator)
    if score != metrics.score:
        raise DenominatorError(
            f"--score {score} != Score del eval {metrics.score}; no se certifica."
        )
    _validate_next_text(next_text, ticket, version)

    milestone = render_milestone(
        number=number,
        ticket=ticket,
        version=version,
        title=title,
        components=components,
        evidence=evidence,
        denominator=denominator,
        score=score,
        c4_status=c4_status,
        **_metrics_render_kwargs(metrics),
    )
    matrix_row = render_matrix_row(
        ticket=ticket,
        version=version,
        components=components,
        description=title,
        denominator=denominator,
        score=score,
        **_metrics_render_kwargs(metrics),
    )
    roadmap_bullet = _render_roadmap_bullet(
        ticket=ticket,
        version=version,
        title=title,
        evidence=evidence,
        components=components,
        denominator=denominator,
        score=score,
        c4_status=c4_status,
        **_metrics_render_kwargs(metrics),
    )

    doc_lines = list(repaired_doc_lines)
    # Insertar SOLO lo ausente (append-only; nunca duplicar).
    if not present["matrix"]:
        doc_lines[doc.matrix_heading], count = MATRIX_RANGE_RE.subn(
            rf"\g<1>(v10.47.5 a {version})", doc_lines[doc.matrix_heading], count=1
        )
        if count != 1:
            raise F5Error("No se pudo actualizar el rango de la Matriz Histórica.")
        doc_lines[doc.matrix_insert:doc.matrix_insert] = [matrix_row]
    if not present["milestone"]:
        doc_lines[doc.milestone_insert:doc.milestone_insert] = [milestone]
    doc_lines[0] = _replace_coherence(
        doc_lines[0],
        denominator,
        score,
        **_metrics_render_kwargs(metrics),
    )
    _update_m4_canonical(doc_lines, version, denominator, skipped=metrics.skipped)

    state_lines = list(state.lines)
    _update_state_header(
        state_lines,
        version=version,
        hito_text=f"{ticket} — {title}",
        denominator=denominator,
        score=score,
        version_index=state.version_index,
        **_metrics_render_kwargs(metrics),
    )
    if not present["state"]:
        old_current = ""
        if state.current_index is not None:
            old_current = state_lines[state.current_index].split("**Current:**", 1)[-1].strip()
        if state.previous_index is not None:
            state_lines[state.previous_index] = f"**Previous:** {old_current}"
        if state.current_index is not None:
            state_lines[state.current_index] = f"**Current:** {ticket} ({version}) — {title}."
        if state.next_index is not None:
            state_lines[state.next_index] = f"**Next:** {next_text}"
        block = _state_current_block(
            ticket=ticket,
            title=title,
            version=version,
            hito=number,
            components=components,
            evidence=evidence,
            denominator=denominator,
            score=score,
            c4_status=c4_status,
            **_metrics_render_kwargs(metrics),
        )
        cp = state.current_position_index
        previous_phase = (
            state_lines[state.phase_index]
            if state.phase_index is not None
            else "**Phase:** BOT-BUILD-ANTERIOR"
        )
        state_lines[cp] = f"### Posición anterior ({_phase_ticket(previous_phase)})"
        state_lines[cp:cp] = block
    _update_footer(
        state_lines, f"{date_str} ({ticket} reconciliado; hito {number}; {version})"
    )

    roadmap_lines = list(roadmap.lines)
    if not present["roadmap"]:
        roadmap_lines.insert(roadmap.tasks_heading + 1, roadmap_bullet)
    _update_footer(
        roadmap_lines,
        f"{date_str} ({ticket} reconciliado; denominador {denominator})",
    )

    # El snapshot esperado post-repair se usa como referencia: los repairs ya
    # validaron proof_ref + token exacto + unicidad.
    _verify_append_only(
        old_doc=repaired_doc_lines,
        new_doc=doc_lines,
        old_state=state.lines,
        new_state=state_lines,
        old_roadmap=roadmap.lines,
        new_roadmap=roadmap_lines,
        number=number,
        ticket=ticket,
        title=title,
        version=version,
        next_text=next_text,
        denominator=denominator,
        expected_new_roadmap=roadmap_bullet,
        **_metrics_render_kwargs(metrics),
    )

    changes = {
        paths.doc: _join_lines(doc_lines),
        paths.state: _join_lines(state_lines),
        paths.roadmap: _join_lines(roadmap_lines),
    }
    diff = _render_diff(changes, paths.root)
    if not dry_run:
        def _postcheck() -> None:
            _verify_append_only(
                old_doc=repaired_doc_lines,
                new_doc=_read(paths.doc).splitlines(),
                old_state=state.lines,
                new_state=_read(paths.state).splitlines(),
                old_roadmap=roadmap.lines,
                new_roadmap=_read(paths.roadmap).splitlines(),
                number=number,
                ticket=ticket,
                title=title,
                version=version,
                next_text=next_text,
                denominator=denominator,
                expected_new_roadmap=roadmap_bullet,
                **_metrics_render_kwargs(metrics),
            )

        _transactional_write(
            changes, paths.root / TRANSACTION_JOURNAL_REL, postcheck=_postcheck
        )
    return AppendMilestoneResult(
        status="reconciled",
        number=number,
        version=version,
        ticket=ticket,
        changed_files=list(changes),
        diff=diff,
    )


# ---------------------------------------------------------------------------
# Files and git helpers
# ---------------------------------------------------------------------------


def _atomic_write(changes: dict[Path, str]) -> None:
    backups: dict[Path, str | None] = {}
    temps: dict[Path, Path] = {}
    try:
        for path, text in changes.items():
            backups[path] = path.read_text(encoding="utf-8") if path.exists() else None
            tmp = path.with_name(path.name + ".f5tmp")
            tmp.write_text(text, encoding="utf-8")
            temps[path] = tmp
        for path, tmp in temps.items():
            os.replace(tmp, path)
    except Exception:
        for path, previous in backups.items():
            if previous is None:
                if path.exists():
                    path.unlink()
            else:
                path.write_text(previous, encoding="utf-8")
        for tmp in temps.values():
            if tmp.exists():
                tmp.unlink()
        raise
    finally:
        for tmp in temps.values():
            if tmp.exists():
                tmp.unlink()


TRANSACTION_JOURNAL_REL = Path(".planning/.f5_transaction.json")


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _fsync_write(path: Path, text: str) -> None:
    """Escribe texto y fuerza su persistencia antes de continuar."""
    path.write_text(text, encoding="utf-8")
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _remove_if_exists(path: Path) -> None:
    try:
        if path.exists():
            path.unlink()
    except FileNotFoundError:
        pass


def _cleanup_orphan_transaction_files(journal_path: Path) -> None:
    """Limpia `.f5tmp` reservados si kill -9 ocurrió antes del journal."""
    _remove_if_exists(journal_path.with_name(journal_path.name + ".f5tmp"))
    repo_root = journal_path.parent.parent if journal_path.parent.name == ".planning" else journal_path.parent
    scan_dirs = {
        journal_path.parent,
        repo_root,
        repo_root / "docs",
        repo_root / ".planning",
    }
    for directory in scan_dirs:
        if not directory.exists() or not directory.is_dir():
            continue
        for pattern in ("*.f5tmp", "*.f5bak"):
            for pending in directory.glob(pattern):
                _remove_if_exists(pending)


def _write_journal_atomic(journal_path: Path, journal: dict[str, Any]) -> None:
    tmp = journal_path.with_name(journal_path.name + ".f5tmp")
    _fsync_write(tmp, json.dumps(journal, ensure_ascii=False, indent=2) + "\n")
    os.replace(tmp, journal_path)


def recover_pending_transaction(journal_path: Path) -> None:
    """[C5-214] Recovery fail-closed de una transacción F5 interrumpida.

    Rollback determinista: si el archivo ya tiene el contenido nuevo y existe
    backup, se restaura; si conserva el contenido original, no se toca;
    cualquier otro estado aborta SIN escribir (intervención manual).
    """
    if not journal_path.exists():
        _cleanup_orphan_transaction_files(journal_path)
        return
    try:
        journal = json.loads(journal_path.read_text(encoding="utf-8"))
        entries = journal["entries"]
        state = journal.get("state")
    except Exception as exc:
        raise F5Error(f"Journal F5 ilegible ({journal_path}): {exc}") from exc

    if state == "committed":
        for entry in entries:
            for key in ("tmp", "backup"):
                pending = Path(entry[key])
                if pending.exists():
                    pending.unlink()
        journal_path.unlink()
        _remove_if_exists(journal_path.with_name(journal_path.name + ".f5tmp"))
        return

    for entry in entries:
        path = Path(entry["path"])
        backup = Path(entry["backup"])
        original_exists = bool(entry.get("original_exists", True))
        if not path.exists():
            if not original_exists:
                _remove_if_exists(backup)
                _remove_if_exists(Path(entry["tmp"]))
                continue
            raise F5Error(
                f"Recovery F5: falta {path}; se requiere intervención manual."
            )
        current = _sha256_file(path)
        if current == entry["new_sha256"]:
            if original_exists and backup.exists():
                os.replace(backup, path)
            else:
                _remove_if_exists(path)
                _remove_if_exists(backup)
            _remove_if_exists(Path(entry["tmp"]))
            continue
        if current == entry["original_sha256"]:
            _remove_if_exists(Path(entry["tmp"]))
            continue
        raise F5Error(
            f"Recovery F5: estado ambiguo en {path} (sha256={current}); no se escribe."
        )

    for entry in entries:
        for key in ("tmp", "backup"):
            pending = Path(entry[key])
            if pending.exists():
                pending.unlink()
    journal_path.unlink()
    logger.warning("⚠️ [F5-TXN] Transacción interrumpida recuperada por rollback.")


def _transactional_write(
    changes: dict[Path, str],
    journal_path: Path,
    postcheck: Any = None,
) -> None:
    """[C5-214] Escritura multi-archivo con journal y recovery.

    A diferencia de ``_atomic_write`` (rollback solo dentro del proceso), el
    journal permite recuperar un crash entre ``os.replace`` de archivos
    distintos: el siguiente comando hace rollback desde los backups.
    ``postcheck`` corre ANTES de marcar el journal como committed: si falla,
    se restauran los backups.
    """
    recover_pending_transaction(journal_path)

    entries: list[dict[str, Any]] = []
    try:
        for path, text in changes.items():
            original_exists = path.exists()
            original = path.read_text(encoding="utf-8") if original_exists else ""
            tmp = path.with_name(path.name + ".f5tmp")
            backup = path.with_name(path.name + ".f5bak")
            _fsync_write(tmp, text)
            if original_exists:
                _fsync_write(backup, original)
            entries.append(
                {
                    "path": str(path),
                    "tmp": str(tmp),
                    "backup": str(backup),
                    "original_exists": original_exists,
                    "original_sha256": _sha256_text(original),
                    "new_sha256": _sha256_text(text),
                }
            )

        journal = {"state": "prepared", "entries": entries}
        journal_path.parent.mkdir(parents=True, exist_ok=True)
        _write_journal_atomic(journal_path, journal)

        for entry in entries:
            os.replace(entry["tmp"], entry["path"])

        def _verify_written_changes() -> None:
            for path, expected_text in changes.items():
                if path.read_text(encoding="utf-8") != expected_text:
                    raise F5Error(f"Postcheck sobre disco: {path} no contiene el contenido esperado.")

        _verify_written_changes()
        if postcheck is not None:
            postcheck()

        journal["state"] = "committed"
        _write_journal_atomic(journal_path, journal)
        for entry in entries:
            _remove_if_exists(Path(entry["backup"]))
        _remove_if_exists(journal_path)
        _remove_if_exists(journal_path.with_name(journal_path.name + ".f5tmp"))
    except Exception:
        # Rollback inmediato si el proceso sigue vivo. Si kill -9 ocurrió,
        # `recover_pending_transaction` hace el mismo proceso en el siguiente
        # comando; si `committed` ya persistió, conserva outputs y limpia.
        recover_pending_transaction(journal_path)
        raise


def _render_diff(changes: dict[Path, str], root: Path) -> str:
    chunks = []
    for path, new_text in changes.items():
        old_text = path.read_text(encoding="utf-8") if path.exists() else ""
        try:
            relative = path.relative_to(root)
        except ValueError:
            relative = path
        chunks.extend(
            difflib.unified_diff(
                old_text.splitlines(),
                new_text.splitlines(),
                fromfile=f"a/{relative}",
                tofile=f"b/{relative}",
                lineterm="",
            )
        )
    return "\n".join(chunks)


def _run_git(root: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        ["git", *args],
        cwd=root,
        text=True,
        capture_output=True,
    )
    if check and result.returncode != 0:
        raise F5Error(
            f"git {' '.join(args)} falló ({result.returncode}): "
            f"{(result.stderr or result.stdout).strip()}"
        )
    return result


def _flatten_evidence(text: str) -> str:
    """Collapse a commit body into one line so the milestone list stays intact."""
    return re.sub(r"\s+", " ", text).strip()


def head_sha(root: Path) -> str:
    """SHA exacto de HEAD del checkout actual (fail-closed)."""
    result = _run_git(root, "rev-parse", "HEAD", check=False)
    sha = result.stdout.strip()
    if result.returncode != 0 or not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise F5Error(
            f"No se pudo resolver HEAD en {root}: {(result.stderr or result.stdout).strip()}"
        )
    return sha


def commit_info(root: Path, ref: str, c4_status: str | None = None) -> CommitInfo:
    sha = _run_git(root, "rev-parse", ref).stdout.strip()
    subject = _run_git(root, "show", "-s", "--format=%s", sha).stdout.strip()
    body = _run_git(root, "show", "-s", "--format=%b", sha).stdout.strip()
    files = [
        line.strip()
        for line in _run_git(root, "show", "--name-only", "--format=", sha).stdout.splitlines()
        if line.strip()
    ]
    if subject.startswith("[BOT-INFRA-WARP-SYNC]"):
        raise F5Error(
            "El commit es de sincronización documental, no de un ticket certificable. "
            "Pasa el SHA del ticket."
        )
    match = re.match(r"^\[([^\]]+)\]\s*(.*)$", subject)
    if not match:
        raise F5Error(f"No se pudo extraer el ticket del subject: {subject!r}")
    ticket = match.group(1).strip()
    title = match.group(2).strip() or ticket
    evidence = _flatten_evidence(body) or subject
    if c4_status is None:
        c4_line = next((line.strip("- ") for line in body.splitlines() if "C4" in line), None)
        if c4_line:
            c4_status = c4_line
        elif any(
            path in files
            for path in ("app/core/prompts.py", "app/core/personality.json")
        ):
            c4_status = "C4 modificado: prompts.py/personality.json (re-pin histórico)."
        elif "app/services/ai_brain.py" in files:
            c4_status = "C4: ai_brain.py re-pin; prompts.py/personality.json intactos."
        else:
            c4_status = "C4 intacto."
    components = ", ".join(f"`{path}`" for path in files)
    return CommitInfo(
        sha=sha,
        ticket=ticket,
        title=title,
        evidence=evidence,
        components=components,
        files=files,
        c4_status=c4_status,
    )


def assert_worktree_clean(status_text: str, allowed_paths: Iterable[str]) -> None:
    allowed = {path.strip() for path in allowed_paths if path.strip()}
    dirty = []
    for line in status_text.splitlines():
        if not line.strip():
            continue
        path = line[3:].strip()
        if " -> " in path:
            path = path.split(" -> ")[-1].strip()
        if path not in allowed:
            dirty.append(path)
    if dirty:
        raise DirtyWorktreeError(
            "Working tree sucio fuera del allowlist: "
            + ", ".join(sorted(dirty))
            + ". Commitea o stashea esos cambios antes de F5."
        )


def check_worktree(root: Path, allowed_paths: Iterable[str]) -> None:
    result = _run_git(root, "status", "--porcelain=v1")
    assert_worktree_clean(result.stdout, allowed_paths)


def collect_denominator(root: Path) -> str:
    result = subprocess.run(
        ["uv", "run", "pytest", "--collect-only", "-q"],
        cwd=root,
        text=True,
        capture_output=True,
        timeout=900,
    )
    if result.returncode != 0:
        raise F5Error(
            "`uv run pytest --collect-only -q` falló: "
            + (result.stderr or result.stdout).strip()[-800:]
        )
    tests = sum(1 for line in result.stdout.splitlines() if line.startswith("tests/"))
    scripts = sum(1 for line in result.stdout.splitlines() if line.startswith("scripts/"))
    total = tests + scripts
    if total == 0:
        raise F5Error("`pytest --collect-only` no recolectó ítems.")
    return format_denominator(total, tests, scripts)


def collect_denominator_for_commit(
    root: Path, commit: str, timeout: int = 900
) -> tuple[str | None, str | None]:
    tmp = Path(tempfile.mkdtemp(prefix="f5-backfill-"))
    worktree = tmp / "wt"
    try:
        result = subprocess.run(
            ["git", "worktree", "add", "--detach", str(worktree), commit],
            cwd=root,
            text=True,
            capture_output=True,
        )
        if result.returncode != 0:
            return None, f"worktree add falló: {(result.stderr or result.stdout).strip()[:400]}"
        env_file = root / ".env"
        if env_file.exists() and not (worktree / ".env").exists():
            shutil.copy2(env_file, worktree / ".env")
        result = subprocess.run(
            ["uv", "run", "pytest", "--collect-only", "-q"],
            cwd=worktree,
            text=True,
            capture_output=True,
            timeout=timeout,
        )
        if result.returncode != 0:
            return None, (
                f"pytest collect falló (exit {result.returncode}): "
                + (result.stderr or result.stdout).strip()[-500:]
            )
        tests = sum(1 for line in result.stdout.splitlines() if line.startswith("tests/"))
        scripts = sum(1 for line in result.stdout.splitlines() if line.startswith("scripts/"))
        total = tests + scripts
        if total == 0:
            return None, "pytest collect no recolectó ítems"
        return format_denominator(total, tests, scripts), None
    except Exception as exc:  # noqa: BLE001 - the caller records the reason
        return None, f"{type(exc).__name__}: {exc}"
    finally:
        subprocess.run(
            ["git", "worktree", "remove", "--force", str(worktree)],
            cwd=root,
            text=True,
            capture_output=True,
        )
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------
# Eval log
# ---------------------------------------------------------------------------


def _is_marked_skip_reason(reason: str) -> bool:
    """Marca explícita SOLO como prefijo exacto de la razón del skip.

    Case-sensitive. `integration-sin-credenciales-extra`, `no-integration-...`
    o la marca al final de la razón NO cuentan.
    """
    reason = reason.strip()
    if not reason.startswith(SKIP_MARKER):
        return False
    rest = reason[len(SKIP_MARKER):]
    return rest == "" or rest[0] in {" ", ":"}


def parse_eval_metrics(text: str) -> EvalMetrics:
    """Extrae métricas de eval de un texto crudo (puro, sin I/O).

    Acepta el reporte de `npx agent-cli eval` (`Commit SHA`, `Tests passed`,
    `Tests failed`, `Tests errors`, `Tests skipped`, `Subtests passed`,
    `Tests collected`, `Score :`) y la salida cruda de pytest (`N passed`,
    `M failed`, `E error`, `K skipped`, `x.yyy`, resumen `SKIPPED [N] ...: razón`).
    Quita códigos ANSI. Fail-closed: si no hay `passed` ni `score`, `F5Error`.
    """
    text = ANSI_RE.sub("", text)

    def _first(patterns: Sequence[str], default: int | None = None) -> int | None:
        for pattern in patterns:
            match = re.search(pattern, text)
            if match:
                return int(match.group(1))
        return default

    sha_match = re.search(r"(?:Commit\s+)?SHA\s*:\s*([0-9a-f]{40})\b", text)
    sha = sha_match.group(1) if sha_match else ""
    passed = _first([r"Tests passed\s*:\s*(\d+)", r"(\d+)\s+passed\b"])
    failed = _first([r"Tests failed\s*:\s*(\d+)", r"(\d+)\s+failed\b"], 0)
    errors = _first([r"Tests errors?\s*:\s*(\d+)", r"(\d+)\s+errors?\b"], 0)
    skipped = _first([r"Tests skipped\s*:\s*(\d+)", r"(\d+)\s+skipped\b"], 0)
    xfailed = _first([r"Tests xfailed\s*:\s*(\d+)", r"(\d+)\s+xfailed\b"], 0)
    xpassed = _first([r"Tests xpassed\s*:\s*(\d+)", r"(\d+)\s+xpassed\b"], 0)
    subtests_passed = _first(
        [r"Subtests passed\s*:\s*(\d+)", r"(\d+)\s+subtests?\s+passed\b"], 0
    )
    subtests_failed = _first(
        [r"Subtests failed\s*:\s*(\d+)", r"(\d+)\s+subtests?\s+failed\b"], 0
    )
    collected = _first(
        [r"Tests collected\s*:\s*(\d+)", r"(\d+)\s+tests?\s+collected\b"], None
    )
    # [BOT-BUILD-F5-DOC-SYNC-SKIP-MARK-001] Evidencia de la razón de cada skip
    # desde el resumen `SKIPPED [N] path:line: razón` (pytest -rs). El conteo
    # agregado `skipped` sigue siendo el del resumen de pytest.
    skipped_marked = 0
    skipped_unmarked = 0
    for line in text.splitlines():
        summary = SKIPPED_SUMMARY_RE.match(line.strip())
        if summary is None:
            continue
        count = int(summary.group(1) or 1)
        if _is_marked_skip_reason(summary.group(3)):
            skipped_marked += count
        else:
            skipped_unmarked += count
    # [BOT-BUILD-C5-196-HARDENING H1] exigir etiqueta `Score` (`Score\s*:?`) y,
    # si no hay etiqueta, anclar el fallback a una línea propia con solo `x.yyy`.
    # No aceptar un `1.000s`/`0.999` suelto dentro de otro texto (e.g. duración).
    score_match = re.search(r"Score\s*:?\s*([\d.]+)", text)
    if score_match is None:
        score_match = re.search(r"(?m)^\s*([01]\.\d{3})\s*$", text)
    if passed is None or score_match is None:
        raise F5Error("No se pudo parsear el log de eval (passed/score).")
    return EvalMetrics(
        passed=passed,
        failed=int(failed or 0),
        skipped=int(skipped or 0),
        score=score_match.group(1),
        errors=int(errors or 0),
        xfailed=int(xfailed or 0),
        xpassed=int(xpassed or 0),
        subtests_passed=int(subtests_passed or 0),
        subtests_failed=int(subtests_failed or 0),
        collected=int(collected) if collected is not None else None,
        sha=sha,
        skipped_marked=skipped_marked,
        skipped_unmarked=skipped_unmarked,
    )


def _validate_eval_freshness(
    path: Path,
    *,
    max_age_s: float | None,
    now: float | None,
) -> None:
    """Fail-closed si el log de eval es stale o tiene mtime futuro.

    [BOT-BUILD-C5-196-HARDENING H2] `max_age_s` no finito (`nan`, `-inf`) o
    negativo → `F5Error`. `+inf` explícito se mapea a `None` (desactivar
    frescura); `max_age_s=None` también desactiva. `math.isfinite` se usa.
    """
    if max_age_s is None:
        return
    # `+inf` explícito → desactivar; cualquier otro no-finito → rechazar.
    if isinstance(max_age_s, float) and math.isinf(max_age_s):
        if max_age_s == math.inf:
            return
        raise F5Error(
            f"`max_age_s` no finito ({max_age_s!r}); rechazado. Usa None o inf para desactivar."
        )
    try:
        finite = math.isfinite(max_age_s)
    except (TypeError, ValueError) as exc:
        raise F5Error(f"`max_age_s` no numérico/finito: {max_age_s!r}.") from exc
    if not finite:
        raise F5Error(
            f"`max_age_s` no finito ({max_age_s!r}); rechazado. Usa None o inf para desactivar."
        )
    if max_age_s < 0:
        raise F5Error(f"`max_age_s` negativo ({max_age_s!r}); rechazado.")
    mtime = path.stat().st_mtime
    current = time.time() if now is None else now
    if not math.isfinite(current):
        raise F5Error(f"`now` no finito ({current!r}); no se valida frescura stale.")
    age = current - mtime
    if age < 0:
        raise F5Error(
            f"Log de eval {path} con mtime futuro; no se certifica con evidencia stale."
        )
    if age > max_age_s:
        raise F5Error(
            f"Log de eval {path} stale: edad {age:.0f}s > {max_age_s:.0f}s. "
            "Re-ejecuta `npx agent-cli eval` o usa el eval interno (sin --no-eval-rerun)."
        )


def read_eval_log(
    path: Path,
    *,
    max_age_s: float | None = DEFAULT_EVAL_MAX_AGE_S,
    now: float | None = None,
) -> EvalMetrics:
    """Lee métricas de eval desde un archivo, con validación de frescura.

    Fail-closed si no existe, no parsea, es stale o tiene mtime futuro.
    `max_age_s=None` desactiva la comprobación de frescura. `now` es
    inyectable para tests deterministas.
    """
    if not path.exists():
        raise F5Error(
            f"No existe el log de eval {path}. Ejecuta `npx agent-cli eval | tee {path}`."
        )
    _validate_eval_freshness(path, max_age_s=max_age_s, now=now)
    text = path.read_text(encoding="utf-8", errors="replace")
    return parse_eval_metrics(text)


def run_eval_and_capture(root: Path, timeout: int = DEFAULT_EVAL_TIMEOUT_S) -> EvalMetrics:
    """Ejecuta `npx agent-cli eval` internamente y parsea su salida.

    No lee `.f5_eval.log`. Fail-closed ante `npx` ausente, timeout,
    `returncode != 0` (incl. score < 0.9 de `cmdEval`) o salida no parseable.
    `cwd=root`. Reusa `parse_eval_metrics`; no duplica regex.
    """
    root = Path(root)
    try:
        result = subprocess.run(
            list(EVAL_COMMAND),
            cwd=root,
            text=True,
            capture_output=True,
            timeout=timeout,
        )
    except FileNotFoundError as exc:
        raise F5Error(
            f"`{EVAL_COMMAND[0]}` no encontrado en PATH; no se puede ejecutar `npx agent-cli eval`."
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise F5Error(
            f"`npx agent-cli eval` excedió timeout={timeout}s; no se certifica."
        ) from exc
    except OSError as exc:
        raise F5Error(f"No se pudo ejecutar `npx agent-cli eval`: {exc}") from exc

    combined = (result.stdout or "") + "\n" + (result.stderr or "")
    if result.returncode != 0:
        # `cmdEval` exit 1 si score<0.9; también cualquier fallo del runner.
        raise F5Error(
            f"`npx agent-cli eval` exit {result.returncode}; no se certifica. "
            f"cola={ANSI_RE.sub('', combined).strip()[-400:]!r}"
        )
    return parse_eval_metrics(combined)


def _resolve_eval_log_path(paths: RepoPaths, override: Path | str | None) -> Path:
    """Ruta canónica de inyección; rechaza escapes fuera de `root`, no-archivo."""
    root = paths.root.resolve()
    if override is None:
        candidate = paths.eval_log
    else:
        raw = Path(override)
        candidate = raw if raw.is_absolute() else (root / raw)
    candidate = candidate.resolve()
    if candidate != root and root not in candidate.parents:
        raise F5Error(
            f"Log de eval fuera de la raíz del repo: {candidate}; se exige ruta canónica dentro de {root}."
        )
    if not candidate.exists():
        raise F5Error(f"No existe el log de eval inyectado {candidate}.")
    if not candidate.is_file():
        raise F5Error(f"El log de eval inyectado no es un archivo: {candidate}.")
    return candidate


def obtain_eval_metrics(
    paths: RepoPaths,
    eval_log_override: Path | str | None = None,
    no_rerun: bool = False,
    denominator: str | None = None,
    *,
    max_age_s: float | None = DEFAULT_EVAL_MAX_AGE_S,
    now: float | None = None,
    timeout: int = DEFAULT_EVAL_TIMEOUT_S,
) -> EvalMetrics:
    """Obtiene métricas de eval — Opción C híbrida — sin bajar invariantes.

    - Default seguro (A): `no_rerun=False` y sin override → `run_eval_and_capture`.
    - Inyección explícita (B): `no_rerun=True` o `eval_log_override` → `read_eval_log`
      con ruta canónica + frescura < `max_age_s`. Nunca silencioso.
    - Si `denominator` se proporciona, aplica `validate_eval` (fail-closed).
      `certify` además re-valida y `apply_certify` re-verifica; `validate_eval`
      permanece intacto.
    """
    if no_rerun or eval_log_override is not None:
        log_path = _resolve_eval_log_path(paths, eval_log_override)
        metrics = read_eval_log(log_path, max_age_s=max_age_s, now=now)
    else:
        metrics = run_eval_and_capture(paths.root, timeout=timeout)

    if denominator is not None:
        validate_eval(metrics, denominator)
    return metrics


def _check_eval_policy(
    metrics: EvalMetrics,
    denominator: str,
    error_cls: type[F5Error] = F5Error,
) -> None:
    """Política única de certificación (fail-closed), compartida por F5.

    Invariantes (BOT-CERTIFICACION-VIGENTE-001 F5):
    1. `failed > 0` o `errors > 0` → rechazo siempre.
    2. SHA del commit que produjo el log obligatorio (40 hex).
    3. Conservación exacta: passed + failed + errors + skipped + xfailed +
       xpassed == denominador (collect-only). Subtests quedan aparte.
    4. `skipped > 0` → todo skip con marca explícita y evidencia presente.
    5. Score = passed / denominador (skips incluidos); debe coincidir con el
       calculado y ser >= 0.900 (guard contra exceso de skips).
    """
    total, _, _ = parse_denominator(denominator)
    if total <= 0:
        raise error_cls("Denominador vacío; no se certifica.")
    if metrics.failed:
        raise error_cls(f"Certificación no limpia: failed={metrics.failed}.")
    if metrics.errors:
        raise error_cls(f"Certificación no limpia: errors={metrics.errors}.")
    if not re.fullmatch(r"[0-9a-f]{40}", metrics.sha or ""):
        raise error_cls(
            "Evaluación sin SHA de commit (40 hex); no se certifica el árbol."
        )
    if metrics.collected is not None and metrics.collected != total:
        raise error_cls(
            f"El eval reporta {metrics.collected} collected, pero el denominador es {total}."
        )
    outcomes = (
        metrics.passed
        + metrics.failed
        + metrics.errors
        + metrics.skipped
        + metrics.xfailed
        + metrics.xpassed
    )
    if outcomes != total:
        raise error_cls(
            "Conservación de conteos rota: "
            f"{metrics.passed} passed + {metrics.failed} failed + {metrics.errors} errors + "
            f"{metrics.skipped} skipped + {metrics.xfailed} xfailed + {metrics.xpassed} xpassed "
            f"= {outcomes}, denominador {total}."
        )
    if metrics.skipped == 0:
        if metrics.skipped_marked or metrics.skipped_unmarked:
            raise error_cls(
                "Certificación inconsistente: el log reporta 0 skipped, pero hay "
                f"líneas SKIPPED (marcadas={metrics.skipped_marked}, "
                f"no marcadas={metrics.skipped_unmarked})."
            )
    else:
        if metrics.skipped_unmarked:
            raise error_cls(
                f"Skip sin marca explícita: {metrics.skipped_unmarked} de "
                f"{metrics.skipped} omitidos no llevan '{SKIP_MARKER}' al inicio de la razón."
            )
        if metrics.skipped_marked + metrics.skipped_unmarked == 0:
            raise error_cls(
                f"{metrics.skipped} skipped sin evidencia de razón en el log: no se "
                "puede certificar. Ejecuta el eval con '-rs' "
                "(`npx agent-cli eval`) para emitir las razones."
            )
        if metrics.skipped_marked != metrics.skipped:
            raise error_cls(
                "Conteo de skips inconsistente: "
                f"resumen={metrics.skipped}, marcados={metrics.skipped_marked}, "
                f"no marcados={metrics.skipped_unmarked}."
            )
    expected_score = f"{metrics.passed / total:.3f}"
    if not re.fullmatch(r"\d\.\d{3}", metrics.score or ""):
        raise error_cls(
            f"Score inválido {metrics.score!r}; formato esperado x.xxx."
        )
    if metrics.score != expected_score:
        raise error_cls(
            f"Score {metrics.score} != calculado {expected_score} "
            f"(passed={metrics.passed}/{total}, skips incluidos); no se certifica."
        )
    if float(metrics.score) < 0.9:
        raise error_cls(
            f"Score {metrics.score} < 0.900 (guard contra exceso de skips); no se certifica."
        )


def validate_eval(metrics: EvalMetrics, denominator: str) -> None:
    _check_eval_policy(metrics, denominator, F5Error)


# ---------------------------------------------------------------------------
# Backfill manifest helpers
# ---------------------------------------------------------------------------


def load_manifest(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise F5Error(f"No existe el manifest de backfill: {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise F5Error(f"Manifest JSON inválido: {exc}") from exc


def save_manifest(path: Path, manifest: dict[str, Any]) -> None:
    _write_text(path, json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")


def collect_backfill_denominators(root: Path, manifest_path: Path) -> dict[str, Any]:
    manifest = load_manifest(manifest_path)
    entries = manifest.get("entries", [])
    if not entries:
        raise F5Error("El manifest no tiene entradas.")
    for index, entry in enumerate(entries, start=1):
        if entry.get("denominator"):
            print(
                f"[{index}/{len(entries)}] {entry['version']} {entry['commit']}: "
                f"denominador ya registrado ({entry['denominator']})",
                flush=True,
            )
            continue
        print(
            f"[{index}/{len(entries)}] {entry['version']} {entry['commit']}: "
            "recolectando denominator...",
            flush=True,
        )
        denominator, error = collect_denominator_for_commit(root, entry["commit"])
        if denominator:
            entry["denominator"] = denominator
            entry["denominator_source"] = (
                f"uv run pytest --collect-only -q @ {entry['commit']}"
            )
            entry.pop("c5", None)
            print(f"    OK {denominator}", flush=True)
        else:
            entry["denominator"] = None
            entry["denominator_source"] = "no reproducible"
            entry["c5"] = entry.get("c5") or f"C5-172-B{entry['number']}"
            entry["notes"] = (entry.get("notes", "") + f" [{error}]").strip()
            print(f"    NO REPRODUCIBLE: {error}", flush=True)
        save_manifest(manifest_path, manifest)
    return manifest


# ---------------------------------------------------------------------------
# CLI commands
# ---------------------------------------------------------------------------


def cmd_check(args: argparse.Namespace) -> int:
    paths = RepoPaths.from_root(Path(args.root), manifest=Path(args.manifest))
    recover_pending_transaction(paths.root / TRANSACTION_JOURNAL_REL)
    doc_text = _read(paths.doc)
    state_text = _read(paths.state)
    roadmap_text = _read(paths.roadmap)
    doc = parse_doc(doc_text)
    state = parse_state(state_text)
    roadmap = parse_roadmap(roadmap_text)
    print(f"Documento Maestro: {doc.header_version}, último hito {doc.last_hito}")
    if doc.missing_numbers or doc.duplicated_numbers:
        print(
            "AVISO histórico (no bloqueante): "
            f"faltan={doc.missing_numbers}; duplicados={doc.duplicated_numbers}"
        )
    print(f"STATE.md: {state.version}")
    print(f"ROADMAP.md: {roadmap.version}")
    try:
        validate_versions(doc, state, roadmap)
        print("Versiones sincronizadas: OK")
    except DesyncError as exc:
        print(f"DESYNC: {exc}")
        return 2
    ledger_report = validate_ledger_sync(doc_text, state_text, roadmap_text)
    for line in ledger_report.lines:
        print(line)
    if ledger_report.failed:
        return 2
    if paths.manifest.exists():
        manifest = load_manifest(paths.manifest)
        entries = [BackfillEntry.from_dict(item) for item in manifest.get("entries", [])]
        if entries and entries[-1].number <= doc.last_hito:
            validate_backfill_sequence(entries)
            print(
                f"Manifest: ya aplicado ({len(entries)} entradas, "
                f"hitos {entries[0].number}–{entries[-1].number})"
            )
        else:
            validate_backfill(entries, doc.last_hito)
            print(
                f"Manifest: {len(entries)} entradas pendientes, "
                f"hitos {entries[0].number}–{entries[-1].number}"
            )
    return 0


def cmd_reconcile(args: argparse.Namespace) -> int:
    paths = RepoPaths.from_root(
        Path(args.root), manifest=Path(args.manifest), eval_log=None
    )
    recover_pending_transaction(paths.root / TRANSACTION_JOURNAL_REL)
    metrics = None
    denominator = None
    # [BOT-BUILD-C5-196-F5-EVAL-LOG-DEPENDENCY] bug `if args.eval_log` arreglado:
    # `--eval-log` default None; modo métricas SOLO si el caller lo pide
    # explícitamente (--eval-log PATH o --no-eval-rerun). Reconciliar sin eval
    # funciona documental. Nunca silencioso; `validate_eval` intacto.
    if args.eval_log is not None or args.no_eval_rerun:
        metrics = obtain_eval_metrics(
            paths,
            eval_log_override=args.eval_log,
            no_rerun=args.no_eval_rerun,
            max_age_s=args.eval_max_age,
        )
        denominator = collect_denominator(paths.root)
        validate_eval(metrics, denominator)
    diff = apply_reconcile(
        paths,
        target_version=args.to,
        note=args.note,
        metrics=metrics,
        denominator=denominator,
        date_str=args.date or _dt.date.today().isoformat(),
        dry_run=args.dry_run,
    )
    print(diff or "Sin cambios.")
    if args.stage and not args.dry_run:
        _stage(paths, [], [])
    return 0


def cmd_certify(args: argparse.Namespace) -> int:
    paths = RepoPaths.from_root(
        Path(args.root), manifest=Path(args.manifest), eval_log=None
    )
    recover_pending_transaction(paths.root / TRANSACTION_JOURNAL_REL)
    check_worktree(paths.root, args.allow_dirty_path)
    head_before = head_sha(paths.root)
    commit = commit_info(paths.root, args.commit, c4_status=args.c4_status)
    if commit.sha != head_before:
        raise DenominatorError(
            f"--commit {commit.sha} != HEAD {head_before}; certify solo certifica "
            "el árbol recolectado actual."
        )
    actual_denominator = collect_denominator(paths.root)
    if args.denominator is not None:
        declared_denominator = validate_denominator_text(args.denominator)
        if declared_denominator != actual_denominator:
            raise DenominatorError(
                f"--denominator {declared_denominator} != collect-only en HEAD "
                f"{head_before} ({actual_denominator})."
            )
    denominator = actual_denominator
    # [BOT-BUILD-C5-196-F5-EVAL-LOG-DEPENDENCY] Opción C:
    # default eval interno; inyección explícita con ruta + frescura; nunca se
    # lee un `.f5_eval.log` stale por accidente. `validate_eval` + `apply_certify`
    # + `_atomic_write` sin cambios.
    metrics = obtain_eval_metrics(
        paths,
        eval_log_override=args.eval_log,
        no_rerun=args.no_eval_rerun,
        denominator=denominator,
        max_age_s=args.eval_max_age,
    )
    validate_eval(metrics, denominator)
    if metrics.sha != head_before:
        raise DenominatorError(
            f"El log de eval es del SHA {metrics.sha!r}, no de HEAD {head_before!r}; "
            "no se certifica otro árbol."
        )
    if head_sha(paths.root) != head_before:
        raise F5Error(
            "HEAD cambió entre la recolección y la escritura; certify rechazado."
        )
    result = apply_certify(
        paths,
        commit=commit,
        denominator=denominator,
        metrics=metrics,
        next_text=args.next,
        date_str=args.date or _dt.date.today().isoformat(),
        c4_status=args.c4_status,
        dry_run=args.dry_run,
    )
    print(result.diff or "Sin cambios.")
    print(
        f"F5_TICKET={shlex.quote(result.ticket)}\n"
        f"F5_VERSION={shlex.quote(result.version)}\n"
        f"F5_HITO={result.hito}"
    )
    if args.stage and not args.dry_run:
        _stage(paths, args.include_path, [result.ticket, result.version])
    return 0


def cmd_backfill(args: argparse.Namespace) -> int:
    paths = RepoPaths.from_root(
        Path(args.root), manifest=Path(args.manifest), eval_log=None
    )
    recover_pending_transaction(paths.root / TRANSACTION_JOURNAL_REL)
    if args.collect_denominators:
        collect_backfill_denominators(paths.root, paths.manifest)
        if args.collect_only:
            return 0
    manifest = load_manifest(paths.manifest)
    # [BOT-BUILD-C5-196-F5-EVAL-LOG-DEPENDENCY] backfill histórico NO auto-activa
    # métricas por el mero hecho de que `.f5_eval.log` exista. Métricas opcionales
    # y EXPLÍCITAS (--eval-log PATH o --no-eval-rerun); `validate_eval` intacto.
    metrics = None
    denominator = None
    if args.eval_log is not None or args.no_eval_rerun:
        metrics = obtain_eval_metrics(
            paths,
            eval_log_override=args.eval_log,
            no_rerun=args.no_eval_rerun,
            max_age_s=args.eval_max_age,
        )
        denominator = collect_denominator(paths.root)
        validate_eval(metrics, denominator)
    result = apply_backfill(
        paths,
        manifest=manifest,
        metrics=metrics,
        denominator=denominator,
        date_str=args.date or _dt.date.today().isoformat(),
        dry_run=args.dry_run,
    )
    print(result.diff or "Sin cambios.")
    print(f"Backfill {result.version}: hitos {result.hito_start}–{result.hito_end}")
    if args.stage and not args.dry_run:
        _stage(paths, [], [], extra=[paths.manifest])
    return 0


def cmd_append_milestone(args: argparse.Namespace) -> int:
    paths = RepoPaths.from_root(
        Path(args.root), manifest=Path(args.manifest), eval_log=None
    )
    # Recovery ANTES de check_worktree: un journal/.f5tmp residual no debe
    # tratarse como cambio del usuario.
    recover_pending_transaction(paths.root / TRANSACTION_JOURNAL_REL)
    check_worktree(paths.root, args.allow_dirty_path)
    denominator = args.denominator or collect_denominator(paths.root)
    doc = parse_doc(_read(paths.doc))
    version = args.version or doc.header_version
    c4_status = args.c4_status or "C4 intacto."

    present = _classify_milestone_artifacts(
        paths,
        ticket=args.ticket,
        title=args.title,
        version=version,
        components=args.components,
        evidence=args.evidence,
        denominator=denominator,
        score=args.score,
        c4_status=c4_status,
        next_text=args.next,
    )
    if _all_artifacts_present(present):
        # [C5-214] Cero eval en noop_already_documented.
        print("Sin cambios (noop_already_documented).")
        return 0

    metrics = obtain_eval_metrics(
        paths,
        eval_log_override=args.eval_log,
        no_rerun=args.no_eval_rerun,
        denominator=denominator,
        max_age_s=args.eval_max_age,
    )
    result = apply_append_milestone(
        paths,
        ticket=args.ticket,
        title=args.title,
        components=args.components,
        evidence=args.evidence,
        denominator=denominator,
        score=args.score,
        c4_status=c4_status,
        next_text=args.next,
        date_str=args.date or _dt.date.today().isoformat(),
        version=args.version,
        number=args.number,
        metrics=metrics,
        dry_run=args.dry_run,
    )
    print(result.diff or "Sin cambios.")
    print(
        f"F5_APPEND status={result.status} hito={result.number} "
        f"version={result.version} ticket={result.ticket}"
    )
    if args.stage and not args.dry_run:
        _stage(paths, [], [])
    return 0


def _parse_repair_specs(specs: Sequence[str]) -> list[VersionTokenRepair]:
    repairs = []
    for spec in specs:
        parts = str(spec).split(":", 5)
        if len(parts) != 6:
            raise F5Error(
                "--repair espera NUMBER:TICKET:MILESTONE|MATRIX:FROM:TO:PROOF_REF "
                f"(recibido {spec!r})."
            )
        number, ticket, occurrence, from_version, to_version, proof_ref = parts
        try:
            parsed_number = int(number)
        except ValueError as exc:
            raise F5Error(f"NUMBER inválido en --repair {spec!r}.") from exc
        repairs.append(
            VersionTokenRepair(
                number=parsed_number,
                ticket=ticket,
                occurrence=occurrence.lower(),
                from_version=from_version,
                to_version=to_version,
                proof_ref=proof_ref,
            )
        )
    return repairs


def cmd_reconcile_hito(args: argparse.Namespace) -> int:
    paths = RepoPaths.from_root(
        Path(args.root), manifest=Path(args.manifest), eval_log=None
    )
    recover_pending_transaction(paths.root / TRANSACTION_JOURNAL_REL)
    check_worktree(paths.root, args.allow_dirty_path)
    denominator = args.denominator or collect_denominator(paths.root)
    doc = parse_doc(_read(paths.doc))
    version = args.version or doc.header_version
    c4_status = args.c4_status or "C4 intacto."
    repairs = _parse_repair_specs(args.repair)

    present = _classify_milestone_artifacts(
        paths,
        ticket=args.ticket,
        title=args.title,
        version=version,
        components=args.components,
        evidence=args.evidence,
        denominator=denominator,
        score=args.score,
        c4_status=c4_status,
        next_text=args.next,
    )
    if _all_artifacts_present(present) and not repairs:
        print("Sin cambios (noop_already_documented).")
        return 0

    metrics = obtain_eval_metrics(
        paths,
        eval_log_override=args.eval_log,
        no_rerun=args.no_eval_rerun,
        denominator=denominator,
        max_age_s=args.eval_max_age,
    )
    result = apply_reconcile_hito(
        paths,
        ticket=args.ticket,
        title=args.title,
        components=args.components,
        evidence=args.evidence,
        denominator=denominator,
        score=args.score,
        c4_status=c4_status,
        next_text=args.next,
        date_str=args.date or _dt.date.today().isoformat(),
        number=args.number,
        version=version,
        repairs=repairs,
        allow_partial_artifacts=args.allow_partial_artifacts,
        proof_ref=args.proof_ref,
        sync_version=args.sync_version,
        metrics=metrics,
        dry_run=args.dry_run,
    )
    print(result.diff or "Sin cambios.")
    print(
        f"F5_RECONCILE status={result.status} hito={result.number} "
        f"version={result.version} ticket={result.ticket}"
    )
    if args.stage and not args.dry_run:
        _stage(paths, [], [])
    return 0


def _stage(
    paths: RepoPaths,
    include_paths: Sequence[str],
    result: Sequence[str],
    extra: Sequence[Path] = (),
) -> None:
    files = [paths.doc, paths.state, paths.roadmap, *extra]
    files.extend(Path(item) for item in include_paths)
    _run_git(paths.root, "add", *[str(path) for path in files])
    check = _run_git(paths.root, "diff", "--cached", "--check", check=False)
    if check.returncode != 0:
        raise F5Error(
            "`git diff --cached --check` encontró problemas:\n" + check.stdout + check.stderr
        )
    print("Staged: " + ", ".join(str(path) for path in files))
    if result:
        env_lines = [
            f"F5_TICKET={shlex.quote(result[0])}",
            f"F5_VERSION={shlex.quote(result[1])}",
        ]
        _write_text(paths.result_env, "\n".join(env_lines) + "\n")
        print(f"Resultado F5 en {paths.result_env}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Sincronización documental determinista de F5."
    )
    parser.add_argument("--root", default=".", help="Raíz del repositorio (default: .)")
    parser.add_argument(
        "--manifest", default=str(DEFAULT_MANIFEST_REL), help="Ruta del manifest de backfill"
    )
    # [BOT-BUILD-C5-196-F5-EVAL-LOG-DEPENDENCY] default seguro: eval interno.
    # `--eval-log` es override de inyección explícita (no truthy por defecto).
    parser.add_argument(
        "--eval-log",
        default=None,
        help=(
            "Ruta a un log de `npx agent-cli eval` para inyectar (ruta canónica, "
            f"frescura < {DEFAULT_EVAL_MAX_AGE_S}s). Default None → eval interno."
        ),
    )
    parser.add_argument(
        "--no-eval-rerun",
        action="store_true",
        help=(
            "Opt-in inyección: NO re-ejecutar eval; exige log fresco "
            f"(default `{DEFAULT_EVAL_LOG_REL}`, frescura < eval-max-age)."
        ),
    )
    parser.add_argument(
        "--eval-max-age",
        type=float,
        default=float(DEFAULT_EVAL_MAX_AGE_S),
        help=f"Frescura máxima del log inyectado en segundos (default {DEFAULT_EVAL_MAX_AGE_S}).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    check = sub.add_parser("check", help="Valida numeración, versiones y manifest")
    check.set_defaults(func=cmd_check)

    reconcile = sub.add_parser("reconcile", help="Sincroniza STATE/ROADMAP con el doc")
    reconcile.add_argument("--to", required=True, help="Versión objetivo, p.ej. v10.78.10")
    reconcile.add_argument(
        "--note",
        default="backfill v10.78.1–v10.78.10",
        help="Texto de Reconciliación documental y *Last updated*; no crea hitos.",
    )
    reconcile.add_argument(
        "--date",
        default=None,
        help="Fecha ISO para *Last updated*; default: hoy.",
    )
    reconcile.add_argument(
        "--dry-run",
        action="store_true",
        help="Imprime diff; no escribe ni stagea.",
    )
    reconcile.add_argument(
        "--stage",
        action="store_true",
        help="Stagea DOCUMENTO_MAESTRO, STATE y ROADMAP; no con --dry-run.",
    )
    reconcile.set_defaults(func=cmd_reconcile)

    certify = sub.add_parser("certify", help="Certifica un commit y escribe el hito")
    certify.add_argument("--commit", required=True, help="SHA del commit certificado")
    certify.add_argument("--next", default="Pendiente de definición.", help="Texto para **Next:**")
    certify.add_argument("--date", default=None)
    certify.add_argument("--denominator", default=None)
    certify.add_argument("--c4-status", default=None)
    certify.add_argument(
        "--allow-dirty-path",
        action="append",
        default=[],
        help="Ruta preexistente que F5 debe ignorar (repetible)",
    )
    certify.add_argument(
        "--include-path",
        action="append",
        default=[],
        help="Ruta de código a stagear (repetible; nunca `git add app/`)",
    )
    certify.add_argument("--dry-run", action="store_true")
    certify.add_argument("--stage", action="store_true")
    certify.set_defaults(func=cmd_certify)

    backfill = sub.add_parser("backfill", help="Inserta hitos históricos sin bump")
    backfill.add_argument(
        "--date",
        default=None,
        help="Fecha ISO para *Last updated*; default: hoy.",
    )
    backfill.add_argument(
        "--collect-denominators",
        action="store_true",
        help="Recalcula denominador por commit y lo guarda en el manifest.",
    )
    backfill.add_argument(
        "--collect-only",
        action="store_true",
        help="Junto a --collect-denominators: actualiza manifest y sale; solo, no protege.",
    )
    backfill.add_argument(
        "--dry-run",
        action="store_true",
        help="Imprime diff; no escribe ni stagea.",
    )
    backfill.add_argument(
        "--stage",
        action="store_true",
        help="Stagea los 3 .md + manifest; no con --dry-run.",
    )
    backfill.set_defaults(func=cmd_backfill)

    append = sub.add_parser(
        "append-milestone",
        help="Añade un hito a la versión actual sin bump (append-only)",
    )
    append.add_argument("--ticket", required=True)
    append.add_argument("--title", required=True)
    append.add_argument("--components", default="")
    append.add_argument("--evidence", default="")
    append.add_argument("--denominator", default=None)
    append.add_argument("--score", default="1.000")
    append.add_argument("--c4-status", default=None)
    append.add_argument(
        "--next",
        required=True,
        help="State.Next: DEBE apuntar al próximo hito pendiente, no al añadido.",
    )
    append.add_argument("--version", default=None, help="Default: versión del header.")
    append.add_argument("--number", type=int, default=None, help="Default: last_hito+1.")
    append.add_argument("--date", default=None)
    append.add_argument(
        "--allow-dirty-path",
        action="append",
        default=[],
        help="Ruta preexistente que F5 debe ignorar (repetible).",
    )
    append.add_argument("--dry-run", action="store_true")
    append.add_argument("--stage", action="store_true")
    append.set_defaults(func=cmd_append_milestone)

    reconcile = sub.add_parser(
        "reconcile-hito",
        help="Reconcilia un hito parcial/same-version con repairs explícitos",
    )
    reconcile.add_argument("--ticket", required=True)
    reconcile.add_argument("--title", required=True)
    reconcile.add_argument("--components", default="")
    reconcile.add_argument("--evidence", default="")
    reconcile.add_argument("--denominator", default=None)
    reconcile.add_argument("--score", default="1.000")
    reconcile.add_argument("--c4-status", default=None)
    reconcile.add_argument(
        "--next",
        required=True,
        help="State.Next: DEBE apuntar al próximo hito pendiente, no al añadido.",
    )
    reconcile.add_argument("--number", type=int, required=True)
    reconcile.add_argument("--version", default=None)
    reconcile.add_argument(
        "--repair",
        action="append",
        default=[],
        help=(
            "NUMBER:TICKET:MILESTONE|MATRIX:FROM:TO:PROOF_REF (repetible). "
            "Solo tokens de versión accidentales con proof_ref exacto."
        ),
    )
    reconcile.add_argument(
        "--allow-partial-artifacts",
        action="store_true",
        help="Completa artifacts ausentes del último hito (exige --proof-ref).",
    )
    reconcile.add_argument(
        "--proof-ref",
        default="",
        help="Tag/commit/archivo que prueba los artifacts parciales.",
    )
    reconcile.add_argument(
        "--sync-version",
        action="store_true",
        help="Sincroniza STATE/ROADMAP a la versión del Maestro (explícito).",
    )
    reconcile.add_argument("--date", default=None)
    reconcile.add_argument(
        "--allow-dirty-path",
        action="append",
        default=[],
        help="Ruta preexistente que F5 debe ignorar (repetible).",
    )
    reconcile.add_argument("--dry-run", action="store_true")
    reconcile.add_argument("--stage", action="store_true")
    reconcile.set_defaults(func=cmd_reconcile_hito)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)  # type: ignore[no-any-return]
    except F5Error as exc:
        print(f"F5 ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
