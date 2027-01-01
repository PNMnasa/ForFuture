"""Repo invariants check."""

import re
lazy from pathlib import Path

from script_audit.discovery import iter_py_files
from script_audit.types import CheckResult


def _check_settings_env_file(repo: Path) -> str | None:
    """Check if settings.py uses env_file."""
    settings_py = repo / "dova" / "settings.py"
    if not settings_py.is_file():
        return "dova/settings.py missing (no centralized .env loader)"
    txt = settings_py.read_text(encoding="utf-8", errors="ignore")
    if "env_file" not in txt:
        return "dova/settings.py uses pydantic-settings without env_file='.env'"
    return None


def _check_mcp_bridge_usage(repo: Path) -> str | None:
    """Check if mcp_bridge.py is used."""
    mcp_bridge = repo / "dova" / "integrations" / "mcp_bridge.py"
    if not mcp_bridge.is_file():
        return None
    all_other = [p for p in iter_py_files(repo) if p != mcp_bridge]
    used = any("mcp_bridge" in p.read_text(encoding="utf-8", errors="ignore") for p in all_other)
    if not used:
        return "dova/integrations/mcp_bridge.py is unused dead code"
    return None


def _check_memory_close(repo: Path) -> str | None:
    """Check if memory.close()/stop() is called."""
    shutdown_files = [repo / "dova" / "client" / "main.py", repo / "dova" / "runtime.py"]
    has_mem_close = any(
        p.is_file()
        and re.search(
            r"memory\.(close|stop)\(",
            p.read_text(encoding="utf-8", errors="ignore"),
        )
        for p in shutdown_files
    )
    if not has_mem_close:
        return "memory.close()/stop() is never called in dova/client/main.py or dova/runtime.py"
    return None


def _check_ci_yml_deps(repo: Path) -> str | None:
    """Check if CI installs SQLAlchemy deps."""
    ci_yml = repo / ".github" / "workflows" / "ci.yml"
    mem_py = repo / "dova" / "core" / "memory.py"
    if not (ci_yml.is_file() and mem_py.is_file()):
        return None
    ci_txt = ci_yml.read_text(encoding="utf-8", errors="ignore")
    mem_txt = mem_py.read_text(encoding="utf-8", errors="ignore")
    has_sqlalchemy = "import sqlalchemy" in mem_txt or "from sqlalchemy" in mem_txt
    ci_has_deps = "sqlalchemy" in ci_txt.lower() or "requirements.txt" in ci_txt
    if has_sqlalchemy and not ci_has_deps:
        return ".github/workflows/ci.yml does not install SQLAlchemy/requirements.txt for tests"
    return None


def _check_account_manager_tokens(repo: Path) -> str | None:
    """Check for base64 token storage."""
    acct_py = repo / "dova" / "manager" / "keys.py"
    if not acct_py.is_file():
        return None
    acct_txt = acct_py.read_text(encoding="utf-8", errors="ignore")
    if "b64encode(payload)" in acct_txt:
        return "dova/manager/keys.py stores fallback OAuth tokens in Base64 plaintext"
    return None


# tkinter is slated for removal from Python: product code may import it only in
# the two UI layers and the two thin entry modules. Tests are exempt (they fake
# tkinter objects for type casts without launching a GUI).
_TKINTER_IMPORT_RE = re.compile(
    r"^\s*(?:lazy\s+)?(?:import\s+tkinter\b|from\s+tkinter\b)",
    re.MULTILINE,
)
_TKINTER_ALLOWED_DIRS = (("dova", "client", "ui"), ("dova", "manager", "ui"))
_TKINTER_ALLOWED_FILES = (
    ("dova", "client", "main.py"),
    ("dova", "manager", "main.py"),
)


def _check_tkinter_confined(repo: Path) -> str | None:
    """Fail when tkinter is imported outside dova/*/ui/ and the dova/*/main.py entries."""
    offenders: list[str] = []
    for path in iter_py_files(repo, roots=("dova", "scripts")):
        relative = path.relative_to(repo)
        parts = relative.parts
        if parts[:3] in _TKINTER_ALLOWED_DIRS or parts in _TKINTER_ALLOWED_FILES:
            continue
        if _TKINTER_IMPORT_RE.search(path.read_text(encoding="utf-8", errors="ignore")):
            offenders.append(relative.as_posix())
    if offenders:
        return "tkinter imported outside dova/*/ui/ and dova/*/main.py: " + ", ".join(
            sorted(offenders)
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
        _check_tkinter_confined,
    ]
    findings: list[str] = []
    for check_fn in checks:
        result = check_fn(repo)
        if result is not None:
            findings.append(result)

    status = "FAIL" if findings else "PASS"
    summary = f"{len(findings)} issue(s)" if findings else "All invariants OK"
    return CheckResult("Repo Invariants", status, summary, tuple(findings))
