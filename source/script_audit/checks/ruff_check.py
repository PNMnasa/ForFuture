# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>

"""Ruff check."""

lazy from pathlib import Path

from source.script_audit.commands import resolve_tool, run_cmd
from source.script_audit.types import CheckResult


def check_ruff(repo: Path, *, isolated: bool = False) -> CheckResult:
    """Run ruff check."""
    ruff = resolve_tool("ruff")
    name = "Ruff (--isolated --select ALL)" if isolated else "Ruff (repo config)"
    if not ruff:
        return CheckResult(name, "SKIP", "ruff not installed", ())
    if isolated:
        cmd = [
            ruff,
            "check",
            "--no-cache",
            "main.py",
            "source/",
            "--isolated",
            "--target-version",
            "py315",
            "--select",
            "ALL",
            "--ignore",
            "D,COM812,ISC001,E501,RUF001,RUF002,RUF003",
            "--statistics",
        ]
    else:
        cmd = [ruff, "check", "--no-cache", ".", "--statistics"]
    code, out = run_cmd(cmd, repo)
    lines = [
        ln for ln in out.splitlines() if ln.strip() and not ln.startswith("warning:")
    ]
    if code == 0:
        return CheckResult(name, "PASS", "0 errors", ())
    summary = lines[-1] if lines else f"exit={code}"
    return CheckResult(name, "FAIL", summary, tuple(lines[:12]))
