#!/usr/bin/env python3
"""Entry point for the ForFuture audit script.

Delegates to dova.script_audit.cli.main() after ensuring the repository root
is importable from any working directory.
"""

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from dova.script_audit.cli import main  # noqa: E402 - repo root added to sys.path above

if __name__ == "__main__":
    raise SystemExit(main())
