#!/usr/bin/env python3
# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>
"""Entry point for the ForFuture audit script.

Delegates to source.script_audit.cli.main() after ensuring the package
is importable from the repository root.
"""

import sys
from pathlib import Path

from source.script_audit.cli import main

REPO_ROOT = Path(__file__).resolve().parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

if __name__ == "__main__":
    raise SystemExit(main())
