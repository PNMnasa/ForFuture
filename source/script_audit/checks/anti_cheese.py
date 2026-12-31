# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>

"""Anti-cheese & suppressions check."""

import re
lazy from pathlib import Path

from source.script_audit.discovery import iter_py_files
from source.script_audit.types import CheckResult


def _count_suppressions(
    repo: Path,
) -> tuple[dict[str, int], list[str]]:
    """Count suppression patterns in Python files."""
    py_files = iter_py_files(repo)
    patterns = {
        "file_ruff_noqa": re.compile(r"#\s*ruff:\s*noqa\b"),
        "inline_noqa": re.compile(r"(?<!ruff:\s)#\s*noqa\b"),
        "type_ignore": re.compile(r"#\s*type:\s*ignore\b"),
        "pyright_ignore": re.compile(r"#\s*pyright:\s*ignore\b"),
        "nosec": re.compile(r"#\s*nosec\b"),
        "pragma_no_cover": re.compile(r"#\s*pragma:\s*no cover\b"),
        "explicit_any": re.compile(r"\bAny\b"),
    }
    counts = dict.fromkeys(patterns, 0)
    for path in py_files:
        text = path.read_text(encoding="utf-8", errors="ignore")
        for key, pat in patterns.items():
            counts[key] += len(pat.findall(text))
    return counts, list(patterns.keys())


def _check_pyproject_weakness(repo: Path) -> list[str]:
    """Check pyproject.toml for weak basedpyright config."""
    pyproject = repo / "pyproject.toml"
    weak_pyright: list[str] = []
    if not pyproject.is_file():
        return weak_pyright
    cfg = pyproject.read_text(encoding="utf-8", errors="ignore")
    if re.search(r'typeCheckingMode\s*=\s*"(?!strict")', cfg):
        weak_pyright.append("basedpyright typeCheckingMode != 'strict'")
    disabled = re.findall(r'(report\w+)\s*=\s*"none"', cfg)
    if disabled:
        weak_pyright.append(
            f"basedpyright disabled rules ({len(disabled)}): {', '.join(disabled)}",
        )
    return weak_pyright


def _build_anti_cheese_details(
    counts: dict[str, int],
    max_file_noqa: int,
    max_inline_noqa: int,
    max_any: int,
    weak_pyright: list[str],
) -> list[str]:
    """Build details list for anti-cheese check."""
    details: list[str] = [
        f"file `# ruff: noqa`: {counts['file_ruff_noqa']} (limit <= {max_file_noqa})",
        f"inline `# noqa`: {counts['inline_noqa']} (limit <= {max_inline_noqa})",
        (
            f"`# type: ignore`: {counts['type_ignore']}, "
            f"`# pyright: ignore`: {counts['pyright_ignore']}, "
            f"`# nosec`: {counts['nosec']}, "
            f"`# pragma: no cover`: {counts['pragma_no_cover']}"
        ),
        f"`Any` occurrences: {counts['explicit_any']} (limit <= {max_any})",
    ]
    if weak_pyright:
        details.extend(weak_pyright)
    return details


def _evaluate_anti_cheese(
    counts: dict[str, int],
    max_file_noqa: int,
    max_inline_noqa: int,
    max_any: int,
    weak_pyright: list[str],
) -> tuple[bool, str]:
    """Evaluate if anti-cheese check passes."""
    failed = (
        counts["file_ruff_noqa"] > max_file_noqa
        or counts["inline_noqa"] > max_inline_noqa
        or counts["explicit_any"] > max_any
        or counts["type_ignore"] > 0
        or counts["pyright_ignore"] > 0
        or counts["nosec"] > 0
        or counts["pragma_no_cover"] > 0
        or bool(weak_pyright)
    )
    summary = (
        f"file-noqa={counts['file_ruff_noqa']}, "
        f"inline-noqa={counts['inline_noqa']}, "
        f"Any={counts['explicit_any']}, "
        f"weak-pyright={len(weak_pyright)}"
    )
    return failed, summary


def check_anti_cheese(
    repo: Path,
    max_file_noqa: int,
    max_inline_noqa: int,
    max_any: int,
) -> CheckResult:
    """Detect lint/typecheck suppressions, config weakening, and common shortcuts."""
    counts, _ = _count_suppressions(repo)
    weak_pyright = _check_pyproject_weakness(repo)
    details = _build_anti_cheese_details(
        counts,
        max_file_noqa,
        max_inline_noqa,
        max_any,
        weak_pyright,
    )
    failed, summary = _evaluate_anti_cheese(
        counts,
        max_file_noqa,
        max_inline_noqa,
        max_any,
        weak_pyright,
    )
    status = "FAIL" if failed else "PASS"
    return CheckResult("Anti-cheese & Suppressions", status, summary, tuple(details))
