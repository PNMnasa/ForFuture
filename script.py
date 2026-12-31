#!/usr/bin/env python3
"""Entry point for the ForFuture audit script.

Delegates to source.script_audit.cli.main() after ensuring the package
is importable from the repository root.
"""
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from source.script_audit.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
