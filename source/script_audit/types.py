# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>

"""Type definitions for the audit script."""

from dataclasses import dataclass


@dataclass(frozen=True)
class CheckResult:
    """Result of a single audit check."""

    name: str
    status: str  # PASS | FAIL | WARN | SKIP
    summary: str
    details: tuple[str, ...]
