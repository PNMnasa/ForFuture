"""Audit script package for PNMnasa/ForFuture."""

from dova.script_audit.cache import (
    compute_repo_hash,
    default_cache_path,
    load_cache,
    save_cache,
)
from dova.script_audit.checks import (
    check_anti_cheese,
    check_bandit,
    check_basedpyright,
    check_mypy,
    check_pytest_cov,
    check_radon,
    check_repo_invariants,
    check_ruff,
)
from dova.script_audit.cli import main, print_results, run_audit
from dova.script_audit.commands import resolve_tool, run_cmd
from dova.script_audit.discovery import iter_py_files, iter_watched_files
from dova.script_audit.types import CheckResult

__all__ = [
    "CheckResult",
    "check_anti_cheese",
    "check_bandit",
    "check_basedpyright",
    "check_mypy",
    "check_pytest_cov",
    "check_radon",
    "check_repo_invariants",
    "check_ruff",
    "compute_repo_hash",
    "default_cache_path",
    "iter_py_files",
    "iter_watched_files",
    "load_cache",
    "main",
    "print_results",
    "resolve_tool",
    "run_audit",
    "run_cmd",
    "save_cache",
]
