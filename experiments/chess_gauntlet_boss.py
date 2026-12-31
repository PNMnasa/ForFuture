# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>
# ruff: noqa: E501 - long expressions are intentional
# ruff: noqa: D101, D102, D107 - pydocstyle is not enforced
# ruff: noqa: PLR2004 - chess geometry constants are readable here
# ruff: noqa: FBT001, FBT003 - established boolean APIs/call sites
# ruff: noqa: S311 - non-cryptographic randomness for simulation
# ruff: noqa: C901, PLR0911, PLR0912 - game search logic is inherently branchy
# ruff: noqa: PLR0913, PLR0917 - minimax helper keeps its explicit search signature
# ruff: noqa: SLF001 - reuses MiniChessBoard helpers
# ruff: noqa: ANN401 - Any at optional python-chess boundary
# ruff: noqa: TC002 - local experiment modules are resolved via package or script path
# pyright: reportMissingImports=false, reportMissingModuleSource=false, reportImplicitRelativeImport=false
# pyright: reportPrivateUsage=false
"""Built-in Cá Kho opponent for the chess gauntlet."""
import logging
import random
import time
from typing import Any, ClassVar

if __package__:
    from .chess_gauntlet_backend import (
        ENGINE_ERRORS,
        HAS_PYTHON_CHESS,
        STOCKFISH_PATH,
        chess,
        chess_engine,
    )
    from .chess_gauntlet_board import MiniChessBoard
    from .chess_gauntlet_game import ChessGameWrapper
else:
    from chess_gauntlet_backend import (
        ENGINE_ERRORS,
        HAS_PYTHON_CHESS,
        STOCKFISH_PATH,
        chess,
        chess_engine,
    )
    from chess_gauntlet_board import MiniChessBoard
    from chess_gauntlet_game import ChessGameWrapper

logger = logging.getLogger(__name__)


class CaKhoBoss:
    PIECE_SCORES: ClassVar[dict[str, int]] = {"P": 100, "N": 320, "B": 330, "R": 500, "Q": 900, "K": 20000}

    def __init__(self, level: int = 1) -> None:
        self.level: int = level
        self.sf_engine: Any = None
        if HAS_PYTHON_CHESS and STOCKFISH_PATH:
            try:
                self.sf_engine = chess_engine.SimpleEngine.popen_uci(STOCKFISH_PATH)
            except ENGINE_ERRORS:
                self.sf_engine = None

    @property
    def engine_label(self) -> str:
        if self.sf_engine:
            elo = min(3190, 700 + self.level * 150)
            return f"Stockfish Lv.{self.level} (~{elo} Elo)"
        depth = min(4, 1 + (self.level - 1) // 2)
        blunder_pct = max(0, 45 - (self.level - 1) * 12)
        return f"Cá Kho AlphaBeta Lv.{self.level} (depth={depth}, sai sót={blunder_pct}%)"

    def level_up(self) -> None:
        self.level += 1

    def close(self) -> None:
        if self.sf_engine:
            try:
                self.sf_engine.quit()
            except ENGINE_ERRORS as e:
                logger.debug("Stockfish quit failed: %s", e)

    def _eval_grid(self, grid: list[list[str]]) -> int:
        """Đánh giá điểm bàn cờ (dương = lợi cho Đen / Cá Kho, âm = lợi cho Trắng)."""
        score = 0
        for r in range(8):
            for c in range(8):
                p = grid[r][c]
                if p == ".":
                    continue
                val = self.PIECE_SCORES[p.upper()]
                # Thưởng nhẹ kiểm soát trung tâm (hàng 3..4, cột 2..5)
                center_bonus = 12 if (2 <= r <= 5 and 2 <= c <= 5) else 0
                if p.islower():
                    score += val + center_bonus
                else:
                    score -= val + center_bonus
        return score

    def _minimax_mini(
        self,
        mini_board: MiniChessBoard,
        grid: list[list[str]],
        depth: int,
        alpha: int,
        beta: int,
        maximizing_black: bool,
    ) -> int:
        side = "black" if maximizing_black else "white"
        legal = mini_board._legal_moves_on_grid(grid, side)
        if not legal:
            if mini_board._is_in_check_grid(grid, side):
                return -99999 if maximizing_black else 99999
            return 0
        if depth == 0:
            return self._eval_grid(grid)

        if maximizing_black:
            best = -100000
            for uci in legal:
                c1, r1 = ord(uci[0]) - ord("a"), 8 - int(uci[1])
                c2, r2 = ord(uci[2]) - ord("a"), 8 - int(uci[3])
                ng = mini_board._apply_on_copy((r1, c1, r2, c2), grid)
                val = self._minimax_mini(mini_board, ng, depth - 1, alpha, beta, False)
                best = max(best, val)
                alpha = max(alpha, best)
                if beta <= alpha:
                    break
            return best
        best = 100000
        for uci in legal:
            c1, r1 = ord(uci[0]) - ord("a"), 8 - int(uci[1])
            c2, r2 = ord(uci[2]) - ord("a"), 8 - int(uci[3])
            ng = mini_board._apply_on_copy((r1, c1, r2, c2), grid)
            val = self._minimax_mini(mini_board, ng, depth - 1, alpha, beta, True)
            best = min(best, val)
            beta = min(beta, best)
            if beta <= alpha:
                break
        return best

    def choose_move(self, game: ChessGameWrapper) -> tuple[str, float, str]:
        t0 = time.time()
        legal = game.legal_moves()

        if len(legal) == 1:
            return legal[0], time.time() - t0, "FORCED"

        mate_mv = game.find_mate_in_one()
        if mate_mv:
            return mate_mv, time.time() - t0, "MATE-IN-1"

        # 1. Nếu có Stockfish thật
        if self.sf_engine and HAS_PYTHON_CHESS:
            elo = min(3190, 700 + self.level * 150)
            try:
                self.sf_engine.configure({"UCI_LimitStrength": True, "UCI_Elo": elo})
            except ENGINE_ERRORS as e:
                logger.debug("Stockfish configure failed; playing at current strength: %s", e)
            depth = min(12, 1 + self.level)
            res = self.sf_engine.play(game.board, chess_engine.Limit(depth=depth, time=0.05))
            return res.move.uci(), time.time() - t0, f"Stockfish-Lv.{self.level}"

        # 2. Nếu chạy bộ tích hợp sẵn (python-chess không có binary stockfish hoặc MiniChessBoard)
        blunder_chance = max(0.0, 0.45 - (self.level - 1) * 0.12)
        if random.random() < blunder_chance:
            return random.choice(legal), time.time() - t0, f"CáKho-Lv.{self.level}(sơ hở)"

        depth = min(3, 1 + (self.level - 1) // 2)
        best_moves = []
        best_score = -100000

        if HAS_PYTHON_CHESS:
            for m in game.board.legal_moves:
                game.board.push(m)
                if game.board.is_checkmate():
                    game.board.pop()
                    return m.uci(), time.time() - t0, "MATE-IN-1"
                sc = self._eval_python_chess_board(game.board)
                game.board.pop()
                if sc > best_score:
                    best_score = sc
                    best_moves = [m.uci()]
                elif sc == best_score:
                    best_moves.append(m.uci())
            return random.choice(best_moves), time.time() - t0, f"CáKho-Lv.{self.level}"

        for uci in legal:
            c1, r1 = ord(uci[0]) - ord("a"), 8 - int(uci[1])
            c2, r2 = ord(uci[2]) - ord("a"), 8 - int(uci[3])
            ng = game.board._apply_on_copy((r1, c1, r2, c2))
            sc = self._minimax_mini(game.board, ng, depth - 1, -100000, 100000, False)
            if sc > best_score:
                best_score = sc
                best_moves = [uci]
            elif sc == best_score:
                best_moves.append(uci)

        return random.choice(best_moves), time.time() - t0, f"CáKho-Lv.{self.level}"

    def _eval_python_chess_board(self, board: Any) -> int:
        score = 0
        for sq, piece in board.piece_map().items():
            val = self.PIECE_SCORES[piece.symbol().upper()]
            file_idx = chess.square_file(sq)
            rank_idx = chess.square_rank(sq)
            center = 12 if (2 <= file_idx <= 5 and 2 <= rank_idx <= 5) else 0
            if piece.color == chess.BLACK:
                score += val + center
            else:
                score -= val + center
        return score
