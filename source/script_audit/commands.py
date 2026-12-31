# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>
# ruff: noqa: S603 - internal utilities, fixed command lines
"""Command execution utilities for the audit script."""
import os
import shutil
import subprocess
import sys
lazy from pathlib import Path


def resolve_tool(tool: str) -> str | None:
    """Resolve a tool executable from venv or PATH."""
    venv_bin = Path(sys.executable).parent
    for candidate in (venv_bin / tool, venv_bin / f"{tool}.exe"):
        if candidate.is_file():
            return str(candidate)
    return shutil.which(tool)


def run_cmd(
    cmd: list[str],
    cwd: Path,
    timeout: int = 180,
    extra_env: dict[str, str] | None = None,
) -> tuple[int, str]:
    """Run a command and return (exit_code, output)."""
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if extra_env:
        env.update(extra_env)
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )
    output = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
    return proc.returncode, output.strip()
