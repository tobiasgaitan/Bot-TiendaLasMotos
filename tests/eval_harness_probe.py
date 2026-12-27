"""Helpers no recolectados para probar el arnés eval con `uv` sintético.

Se importan desde tests existentes para no alterar el denominador 1942.
"""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin" / "agent-cli.js"

FAKE_UV = """#!/usr/bin/env python3
import os
import pathlib
import sys

MODE = os.environ.get("FAKE_UV_MODE", "ok")
args = sys.argv[1:]
collect = "--collect-only" in args
junit_path = None
for a in args:
    if a.startswith("--junitxml="):
        junit_path = a.split("=", 1)[1]

def emit_collect(items, declared=None, rc=0):
    out = ["tests/test_fake.py::test_%d" % i for i in range(items)]
    if declared is None:
        declared = items
    if declared:
        out.append("%d tests collected in 0.01s" % declared)
    else:
        out.append("no tests collected in 0.01s")
    sys.stdout.write("\\n".join(out) + "\\n")
    sys.exit(rc)

def emit_run(summary, junit_attrs, rc, skip_line=None):
    if skip_line:
        sys.stdout.write(skip_line + "\\n")
    sys.stdout.write(summary + "\\n")
    if junit_path:
        tests, failures, errors, skipped, testcases = junit_attrs
        cases = "".join(
            '<testcase classname="tests.test_fake" name="t%d" time="0.001" />' % i
            for i in range(testcases)
        )
        xml = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<testsuites name="pytest tests">'
            '<testsuite name="pytest" errors="%d" failures="%d" skipped="%d" tests="%d" time="0.01">'
            "%s"
            "</testsuite></testsuites>"
        ) % (errors, failures, skipped, tests, cases)
        pathlib.Path(junit_path).write_text(xml, encoding="utf-8")
    sys.exit(rc)

if collect:
    if MODE == "empty":
        emit_collect(0, declared=0, rc=5)
    elif MODE == "mismatch_declared":
        emit_collect(3, declared=4, rc=0)
    elif MODE == "excess_skips":
        emit_collect(10, declared=10, rc=0)
    elif MODE == "skips_only":
        emit_collect(20, declared=20, rc=0)
    elif MODE == "conservation":
        emit_collect(3, declared=3, rc=0)
    else:
        emit_collect(10, declared=10, rc=0)

if MODE == "ok":
    emit_run("9 passed, 1 skipped, 2 subtests passed in 0.01s", (12, 0, 0, 1, 10), 0,
             "SKIPPED [1] tests/test_fake.py:1: integration-sin-credenciales: sin ADC")
elif MODE == "failure":
    emit_run("2 passed, 1 failed, 1 subtests passed in 0.01s", (4, 1, 0, 0, 3), 1)
elif MODE == "errors":
    emit_run("2 passed, 1 error in 0.01s", (3, 0, 1, 0, 2), 1)
elif MODE == "skips_only":
    emit_run("19 passed, 1 skipped, 2 subtests passed in 0.01s", (22, 0, 0, 1, 20), 0,
             "SKIPPED [1] tests/test_fake.py:1: integration-sin-credenciales: sin ADC")
elif MODE == "excess_skips":
    emit_run("5 passed, 5 skipped in 0.01s", (10, 0, 0, 5, 10), 0)
elif MODE == "conservation":
    emit_run("2 passed, 0 skipped in 0.01s", (2, 0, 0, 0, 2), 0)
elif MODE == "empty":
    emit_run("no tests ran in 0.01s", (0, 0, 0, 0, 0), 5)
elif MODE == "mismatch_declared":
    emit_run("3 passed in 0.01s", (3, 0, 0, 0, 3), 0)
else:
    sys.stderr.write("unknown mode\\n")
    sys.exit(99)
"""


def run_synthetic_eval(tmp_path: Path, mode: str) -> subprocess.CompletedProcess[str]:
    repo = tmp_path / "repo"
    (repo / ".planning").mkdir(parents=True)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_uv = bin_dir / "uv"
    fake_uv.write_text(FAKE_UV, encoding="utf-8")
    fake_uv.chmod(fake_uv.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com",
         "commit", "-q", "--allow-empty", "-m", "init"],
        cwd=repo,
        check=True,
    )
    env = dict(os.environ)
    env["PATH"] = f"{bin_dir}{os.pathsep}{env.get('PATH', '')}"
    env["FAKE_UV_MODE"] = mode
    return subprocess.run(
        ["node", str(CLI), "eval"],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
