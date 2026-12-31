# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>

"""Bandit security check."""

import json
lazy from pathlib import Path

from source.script_audit.commands import resolve_tool, run_cmd
from source.script_audit.types import CheckResult


def check_bandit(repo: Path) -> CheckResult:
    """Run bandit security linting."""
    bandit = resolve_tool("bandit")
    name = "Bandit (Medium/High)"
    if not bandit:
        return CheckResult(name, "SKIP", "bandit not installed", ())
    cmd = [bandit, "-r", "main.py", "source/", "-ll", "-f", "json", "-q"]
    _, out = run_cmd(cmd, repo)
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        return CheckResult(
            name,
            "WARN",
            "Could not parse bandit JSON output",
            tuple(out.splitlines()[:5]),
        )
    results = data.get("results", [])
    skipped = data.get("errors", [])
    high = sum(1 for r in results if r.get("issue_severity") == "HIGH")
    med = sum(1 for r in results if r.get("issue_severity") == "MEDIUM")
    details = [
        f"[{r['issue_severity']}] {r['test_id']} {r['filename']}:{r['line_number']} - "
        f"{r['issue_text']}"
        for r in results[:10]
    ]
    if skipped:
        details.append(f"Skipped files (syntax/parse errors): {len(skipped)}")
    status = "FAIL" if (high > 0 or med > 0 or skipped) else "PASS"
    return CheckResult(
        name,
        status,
        f"High={high}, Medium={med}, Skipped={len(skipped)}",
        tuple(details),
    )
