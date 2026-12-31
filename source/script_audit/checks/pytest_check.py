# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>

"""Pytest with coverage check."""

import os
import re
import tempfile
lazy from pathlib import Path

from source.script_audit.commands import resolve_tool, run_cmd
from source.script_audit.types import CheckResult


def check_pytest_cov(repo: Path, min_cov: float) -> CheckResult:
    """Run pytest with branch coverage."""
    pytest = resolve_tool("pytest")
    name = f"Pytest + Branch Coverage (>= {min_cov:.0f}%)"
    if not pytest:
        return CheckResult(name, "SKIP", "pytest not installed", ())
    cov_file = Path(tempfile.gettempdir()) / f"forfuture_cov_{os.getpid()}.sqlite"
    cmd = [
        pytest,
        "-p",
        "no:cacheprovider",
        "--cov=source",
        "--cov=main",
        "--cov-branch",
        "--cov-report=term",
        "-q",
    ]
    try:
        code, out = run_cmd(cmd, repo, extra_env={"COVERAGE_FILE": str(cov_file)})
    finally:
        cov_file.unlink(missing_ok=True)
    lines = [ln for ln in out.splitlines() if ln.strip()]
    cov_pct: float | None = None
    zero_files: list[str] = []
    for ln in lines:
        if ln.startswith("TOTAL"):
            m = re.search(r"(\d+)%", ln)
            if m:
                cov_pct = float(m.group(1))
        elif re.search(r"\s0%\s*$", ln):
            zero_files.append(ln.split()[0])
    details: list[str] = []
    if code != 0:
        details.extend(lines[-8:])
    if zero_files:
        details.append(
            f"0% coverage ({len(zero_files)} files): {', '.join(zero_files)}",
        )
    if cov_pct is None:
        return CheckResult(
            name,
            "FAIL",
            f"pytest exit={code}, coverage unavailable",
            tuple(details),
        )
    passed = code == 0 and cov_pct >= min_cov
    summary = (
        f"pytest={'OK' if code == 0 else f'FAIL({code})'}, "
        f"branch_cov={cov_pct:.0f}% (min {min_cov:.0f}%)"
    )
    return CheckResult(name, "PASS" if passed else "FAIL", summary, tuple(details))
