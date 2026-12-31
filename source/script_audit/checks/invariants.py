# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>

"""Repo invariants check."""

import re
lazy from pathlib import Path

from source.script_audit.discovery import iter_py_files
from source.script_audit.types import CheckResult


def _check_settings_env_file(repo: Path) -> str | None:
    """Check if settings.py uses env_file."""
    settings_py = repo / "source" / "settings.py"
    if not settings_py.is_file():
        return "source/settings.py missing (no centralized .env loader)"
    txt = settings_py.read_text(encoding="utf-8", errors="ignore")
    if "env_file" not in txt:
        return "source/settings.py uses pydantic-settings without env_file='.env'"
    return None


def _check_mcp_bridge_usage(repo: Path) -> str | None:
    """Check if mcp_bridge.py is used."""
    mcp_bridge = repo / "source" / "integrations" / "mcp_bridge.py"
    if not mcp_bridge.is_file():
        return None
    all_other = [p for p in iter_py_files(repo) if p != mcp_bridge]
    used = any(
        "mcp_bridge" in p.read_text(encoding="utf-8", errors="ignore")
        for p in all_other
    )
    if not used:
        return "source/integrations/mcp_bridge.py is unused dead code"
    return None


def _check_memory_close(repo: Path) -> str | None:
    """Check if memory.close()/stop() is called."""
    shutdown_files = [repo / "main.py", repo / "source" / "runtime.py"]
    has_mem_close = any(
        p.is_file()
        and re.search(
            r"memory\.(close|stop)\(",
            p.read_text(encoding="utf-8", errors="ignore"),
        )
        for p in shutdown_files
    )
    if not has_mem_close:
        return "memory.close()/stop() is never called in main.py or source/runtime.py"
    return None


def _check_ci_yml_deps(repo: Path) -> str | None:
    """Check if CI installs SQLAlchemy deps."""
    ci_yml = repo / ".github" / "workflows" / "ci.yml"
    mem_py = repo / "source" / "core" / "memory.py"
    if not (ci_yml.is_file() and mem_py.is_file()):
        return None
    ci_txt = ci_yml.read_text(encoding="utf-8", errors="ignore")
    mem_txt = mem_py.read_text(encoding="utf-8", errors="ignore")
    has_sqlalchemy = "import sqlalchemy" in mem_txt or "from sqlalchemy" in mem_txt
    ci_has_deps = "sqlalchemy" in ci_txt.lower() or "requirements.txt" in ci_txt
    if has_sqlalchemy and not ci_has_deps:
        return (
            ".github/workflows/ci.yml does not install SQLAlchemy/requirements.txt "
            "for tests"
        )
    return None


def _check_account_manager_tokens(repo: Path) -> str | None:
    """Check for base64 token storage."""
    acct_py = repo / "source" / "integrations" / "account_manager.py"
    if not acct_py.is_file():
        return None
    acct_txt = acct_py.read_text(encoding="utf-8", errors="ignore")
    if "b64encode(payload)" in acct_txt:
        return (
            "source/integrations/account_manager.py stores fallback OAuth tokens "
            "in Base64 plaintext"
        )
    return None


def check_repo_invariants(repo: Path) -> CheckResult:
    """Check high-signal functional/architectural invariants for ForFuture."""
    checks = [
        _check_settings_env_file,
        _check_mcp_bridge_usage,
        _check_memory_close,
        _check_ci_yml_deps,
        _check_account_manager_tokens,
    ]
    findings: list[str] = []
    for check_fn in checks:
        result = check_fn(repo)
        if result is not None:
            findings.append(result)

    status = "FAIL" if findings else "PASS"
    summary = f"{len(findings)} issue(s)" if findings else "All invariants OK"
    return CheckResult("Repo Invariants", status, summary, tuple(findings))
