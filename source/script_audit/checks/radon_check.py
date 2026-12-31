# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>

"""Radon complexity and maintainability check."""

lazy from pathlib import Path

from source.script_audit.commands import resolve_tool, run_cmd
from source.script_audit.types import CheckResult


def check_radon(repo: Path, max_cc_grade: str = "C") -> CheckResult:
    """Run radon cyclomatic complexity and maintainability index checks."""
    radon = resolve_tool("radon")
    name = f"Radon CC (fail >= {max_cc_grade}) & MI"
    if not radon:
        return CheckResult(name, "SKIP", "radon not installed", ())
    _, cc_out = run_cmd([radon, "cc", "-s", "-n", "C", "main.py", "source/"], repo)
    _, mi_out = run_cmd([radon, "mi", "-s", "-n", "B", "main.py", "source/"], repo)
    cc_lines = [ln for ln in cc_out.splitlines() if ln.strip()]
    mi_lines = [ln for ln in mi_out.splitlines() if ln.strip()]
    details = tuple(cc_lines[:10] + [f"MI < A: {ln}" for ln in mi_lines[:5]])
    failed = bool(cc_lines or mi_lines)
    summary = (
        f"CC>={max_cc_grade} entries={sum(1 for ln in cc_lines if ' - ' in ln)}, "
        f"MI<A={len(mi_lines)}"
    )
    return CheckResult(name, "FAIL" if failed else "PASS", summary, details)
