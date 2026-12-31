# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>

"""Basedpyright check."""

import sys
lazy from pathlib import Path

from source.script_audit.commands import resolve_tool, run_cmd
from source.script_audit.types import CheckResult


def check_basedpyright(repo: Path) -> CheckResult:
    """Run basedpyright type checking."""
    bp = resolve_tool("basedpyright")
    name = "Basedpyright"
    if not bp:
        return CheckResult(name, "SKIP", "basedpyright not installed", ())
    cmd = [bp, "--pythonpath", sys.executable, "main.py", "source/", "tests/"]
    code, out = run_cmd(cmd, repo)
    lines = [ln for ln in out.splitlines() if ln.strip()]
    summary = lines[-1] if lines else f"exit={code}"
    if code == 0:
        return CheckResult(name, "PASS", summary, ())
    err_lines = [ln for ln in lines if " - error:" in ln][:10]
    return CheckResult(name, "FAIL", summary, tuple(err_lines))
