"""Test de contrato BOT-BUILD-ORCHESTRATOR-ROLE-FIX-001: 14 pines exactos.

Stdlib + re, sin PyYAML, sin skip/xfail. Congela frases invariantes y matriz.
"""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / ".dsh/skills/backend-orchestrator/SKILL.md"
DOCTRINE = ROOT / ".opencode/ORCHESTRATOR.DOCTRINE.md"
AUDITOR = ROOT / ".opencode/AUDITOR_INSTRUCTIONS.md"
CORDIS = ROOT / ".dsh/presets/tienda-agent-presets/cordis.patch.yml"
PACKAGE = ROOT / ".dsh/presets/tienda-agent-presets/package.json"
README = ROOT / ".dsh/presets/tienda-agent-presets/README.md"
F55 = ROOT / ".dsh/skills/backend-orchestrator/references/f55-package.md"

PRECONDITION = (
    "Precondición delegate_reviewer (fail-closed): F3 liberado · diff + informe "
    "+ autopsia · pytest ×2 + eval ≥ 0.9 · SHA del diff"
)

EXPECTED_MATRIX = {
    "delegate_planner": ("backend-planner", "opencode", "deepseek-v4.1-flash", "32000"),
    "delegate_builder": ("backend-builder", "opencode", "muse-ember-1.0", "65536"),
    "delegate_reviewer": ("backend-reviewer", "opencode", "qwen3.8-omni-flash", "32768"),
    "delegate_tester": ("backend-tester", "opencode", "muse-ember-1.0", "32768"),
}


def _read(path):
    return path.read_text(encoding="utf-8")


def _norm(text):
    return re.sub(r"\s+", " ", text)


def _section(text, start_pat, end_pat):
    m = re.search(start_pat, text)
    assert m, f"section start not found: {start_pat}"
    rest = text[m.start():]
    m2 = re.search(end_pat, rest[len(m.group(0)):])
    if m2 is None:
        return rest
    return rest[: len(m.group(0)) + m2.start()]


def _table_rows(section):
    rows = []
    for line in section.splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if cells[0] in ("Decisión", "Gate", "Fuente", "Rol", "Archivo", "Preset"):
            continue
        if set(cells[0]) <= set("-: "):
            continue
        rows.append(cells)
    return rows


def _preset_block(cordis, preset_id):
    idx = cordis.find(preset_id)
    assert idx != -1, f"preset not found: {preset_id}"
    nxt = cordis.find("- id: preset-", idx + 1)
    block = cordis[idx:] if nxt == -1 else cordis[idx:nxt]
    return _norm(block)


def test_pin01_exactly_one_f3_row_owner_orquestador():
    skill = _read(SKILL)
    sec = _section(skill, r"### 2\.1", r"### 2\.2")
    rows = _table_rows(sec)
    f3 = [r for r in rows if "(F3)" in r[0]]
    assert len(f3) == 1, f"F3 rows={f3}"
    assert f3[0][1] == "Orquestador"


def test_pin02_zero_f35_active_in_skill_and_doctrine():
    assert "F3.5" not in _read(SKILL)
    assert "F3.5" not in _read(DOCTRINE)


def test_pin03_delegate_reviewer_precondition_present_everywhere():
    assert PRECONDITION in _norm(_read(SKILL))
    assert PRECONDITION in _norm(_read(DOCTRINE))
    cordis = _read(CORDIS)
    assert PRECONDITION in _preset_block(cordis, "preset-backend-orchestrator")


def test_pin04_exact_set_of_four_f3_tokens():
    skill = _read(SKILL)
    tokens = re.findall(r"\[PLAN[^\]]+\]", skill)
    expected = [
        "[PLAN LIBERADO]",
        "[PLAN LIBERADO CON CONDICIONES]",
        "[PLAN RETENIDO: ACLARACIÓN]",
        "[PLAN RETENIDO: RECHAZO]",
    ]
    assert sorted(tokens) == sorted(expected)
    assert len(tokens) == 4


def test_pin05_section_23_dinero_politica_and_24_prohibido_escalar():
    skill = _read(SKILL)
    s23 = _section(skill, r"### 2\.3", r"### 2\.4")
    s24 = _section(skill, r"### 2\.4", r"## 3\.")
    assert "DINERO" in s23
    assert "POLÍTICA" in s23
    assert "Prohibido escalar" in s24
    assert "DECISIÓN INTERNA: <qué> — <por qué> — <evidencia>" in s24


def test_pin06_authority_table_seven_decisions():
    skill = _read(SKILL)
    sec = _section(skill, r"### 2\.1", r"### 2\.2")
    rows = _table_rows(sec)
    assert len(rows) == 7
    assert [r[0] for r in rows] == [
        "Validar el plan (F3)",
        "Implementar (F4)",
        "Auditar obra terminada (F4.5)",
        "Dictaminar F4.5 y liberar F5",
        "Ejecutar la verificación (F5)",
        "Promover beta→main (F5.5)",
        "Gasto monetario",
    ]
    assert [r[1] for r in rows] == [
        "Orquestador",
        "Builder",
        "Reviewer",
        "Orquestador",
        "Builder (+ Tester)",
        "Tobias; ejecuta Builder",
        "Tobias",
    ]


def test_pin07_config_ids_six_and_delegate_tools_four():
    cordis = _read(CORDIS)
    ids = re.findall(r"(?m)^\s+id:\s+(backend-\S+|automation-sensor)\s*$", cordis)
    assert len(ids) == 6
    assert sorted(ids) == sorted(
        [
            "backend-orchestrator",
            "backend-planner",
            "backend-builder",
            "backend-reviewer",
            "backend-tester",
            "automation-sensor",
        ]
    )
    tools = re.findall(r"toolName:\s*(delegate_\w+)", cordis)
    assert len(tools) == 4
    assert sorted(tools) == sorted(EXPECTED_MATRIX.keys())


def test_pin08_provider_model_maxtokens_matrix_intact_per_role():
    cordis = _read(CORDIS)
    chunks = re.split(r"(?=toolName:\s*delegate_)", cordis)
    by_tool = {}
    for ch in chunks:
        m = re.search(r"toolName:\s*(delegate_\w+)", ch)
        if m:
            by_tool[m.group(1)] = ch
    assert set(by_tool.keys()) == set(EXPECTED_MATRIX.keys())
    for tool, (preset, provider, model, maxtokens) in EXPECTED_MATRIX.items():
        chunk = by_tool[tool]
        assert f"agentPreset: {preset}" in chunk
        assert re.search(rf"provider:\s*{re.escape(provider)}\s*\n\s*model:\s*{re.escape(model)}\s*\n\s*maxTokens:\s*{maxtokens}", chunk), chunk[:500]
    readme = _read(README)
    for preset, provider, model, maxtokens in EXPECTED_MATRIX.values():
        row = [ln for ln in readme.splitlines() if preset in ln and "|" in ln]
        assert row, preset
        line = row[0]
        assert provider in line and model in line and maxtokens in line


def test_pin09_reviewer_persona_obra_terminada_no_diseno():
    cordis = _read(CORDIS)
    block = _preset_block(cordis, "preset-backend-reviewer")
    assert "obra terminada" in block
    assert "No evalúas el diseño" in block


def test_pin10_orquestador_persona_unico_gatekeeper():
    cordis = _read(CORDIS)
    block = _preset_block(cordis, "preset-backend-orchestrator")
    assert "único gatekeeper" in block


def test_pin11_package_readme_version_024():
    pkg = json.loads(_read(PACKAGE))
    assert pkg["version"] == "0.2.4"
    readme = _read(README)
    assert "Versión **0.2.4**" in readme
    assert 'version: "0.2.4"' in readme
    assert "rollback a 0.2.3" in readme


def test_pin12_skill_does_not_cite_agents_md_as_canon():
    skill = _read(SKILL)
    assert "AGENTS.md" not in skill
    assert ".opencode/ORCHESTRATOR.DOCTRINE.md" in skill


def test_pin13_f55_package_says_f3_plus_f45():
    f55 = _read(F55)
    assert "F3 + F4.5" in f55
    assert "F3.5" not in f55


def test_pin14_auditor_vigente_tokens_and_f35_section():
    auditor = _read(AUDITOR)
    assert (
        "VIGENTE PARA EL AUDITOR OPENCODE. La cadena DSH se rige por "
        "ORCHESTRATOR.DOCTRINE.md + SKILL.md" in auditor
    )
    assert "legacy" not in auditor.lower()
    for tok in ("[APROBADO]", "[APROBADO CON CONDICIONES]", "[RECHAZADO]"):
        assert tok in auditor
    assert "### F3.5" in auditor
