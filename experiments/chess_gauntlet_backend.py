# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>
# pyright: reportMissingImports=false, reportMissingModuleSource=false
"""Optional python-chess backend shared by the chess gauntlet modules."""

import shutil
from typing import Any

STOCKFISH_PATH = shutil.which("stockfish")

try:
    import chess as _chess
    import chess.engine as _chess_engine
except ImportError:
    _chess = None
    _chess_engine = None

chess: Any = _chess
chess_engine: Any = _chess_engine
HAS_PYTHON_CHESS = _chess is not None and _chess_engine is not None
ENGINE_ERRORS: tuple[type[BaseException], ...] = (
    (OSError, ValueError, chess_engine.EngineError)
    if _chess_engine is not None
    else (OSError, ValueError)
)
