# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>

"""Mypy check."""

import os
lazy from pathlib import Path

from source.script_audit.commands import resolve_tool, run_cmd
from source.script_audit.types import CheckResult


def check_mypy(repo: Path, *, ultra_strict: bool = False) -> CheckResult:
    """Run mypy type checking."""
    mypy = resolve_tool("mypy")
    name = "Mypy (ultra-strict + no-Any)" if ultra_strict else "Mypy (--strict CI)"
    if not mypy:
        return CheckResult(name, "SKIP", "mypy not installed", ())
    cmd = [mypy, "--strict", f"--cache-dir={os.devnull}"]
    if ultra_strict:
        cmd += [
            "--disallow-any-explicit",
            "--warn-unreachable",
            "--warn-unused-ignores",
        ]
    cmd += ["main.py", "source/", "tests/"]
    code, out = run_cmd(cmd, repo)
    lines = [ln for ln in out.splitlines() if ln.strip()]
    if code == 0:
        return CheckResult(name, "PASS", lines[-1] if lines else "0 errors", ())
    summary = lines[-1] if lines else f"exit={code}"
    return CheckResult(name, "FAIL", summary, tuple(lines[:10]))
