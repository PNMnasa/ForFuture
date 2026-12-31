# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>

"""File discovery utilities for the audit script."""

lazy from pathlib import Path


def iter_py_files(
    repo: Path,
    roots: tuple[str, ...] = ("main.py", "source", "tests"),
) -> list[Path]:
    """Collect Python files from the given roots."""
    files: list[Path] = []
    for root in roots:
        target = repo / root
        if target.is_file() and target.suffix == ".py":
            files.append(target)
        elif target.is_dir():
            files.extend(
                p for p in sorted(target.rglob("*.py")) if "__pycache__" not in p.parts
            )
    return files


def iter_watched_files(repo: Path) -> list[Path]:
    """Files whose content affects audit outcomes."""
    extras = [
        repo / "pyproject.toml",
        repo / "requirements.txt",
        repo / "requirements-dev.txt",
        repo / ".github" / "workflows" / "ci.yml",
    ]
    watched = [p for p in extras if p.is_file()]
    watched.extend(iter_py_files(repo))
    return sorted(set(watched))
