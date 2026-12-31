# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>
# ruff: noqa: E501 - long expressions are intentional
# ruff: noqa: D101, D102, D107 - pydocstyle is not enforced
# ruff: noqa: PLR2004 - chess geometry constants are readable here
# ruff: noqa: SLF001 - wrapper shares MiniChessBoard internals
# pyright: reportMissingImports=false, reportMissingModuleSource=false, reportImplicitRelativeImport=false
# pyright: reportPrivateUsage=false
"""Unified wrapper over python-chess and the fallback board."""
from typing import Any, ClassVar

if __package__:
    from .chess_gauntlet_backend import HAS_PYTHON_CHESS, chess
    from .chess_gauntlet_board import MiniChessBoard
else:
    from chess_gauntlet_backend import HAS_PYTHON_CHESS, chess
    from chess_gauntlet_board import MiniChessBoard


class ChessGameWrapper:
    UNICODE_MAP: ClassVar[dict[str, str]] = MiniChessBoard.UNICODE_MAP
    PIECE_VALUES: ClassVar[dict[str, int]] = {"P": 1, "N": 3, "B": 3, "R": 5, "Q": 9}

    def __init__(self) -> None:
        self.board: Any = chess.Board() if HAS_PYTHON_CHESS else MiniChessBoard()
        self.move_history: list[str] = []

    @property
    def turn_name(self) -> str:
        if HAS_PYTHON_CHESS:
            return "W" if self.board.turn == chess.WHITE else "B"
        return "W" if self.board.turn == "white" else "B"

    def legal_moves(self) -> list[str]:
        if HAS_PYTHON_CHESS:
            return [m.uci() for m in self.board.legal_moves]
        return self.board.legal_moves_uci()

    def find_mate_in_one(self) -> str | None:
        if HAS_PYTHON_CHESS:
            for m in self.board.legal_moves:
                self.board.push(m)
                is_mate = self.board.is_checkmate()
                self.board.pop()
                if is_mate:
                    return m.uci()
            return None

        for uci in self.board.legal_moves_uci():
            if self.board.is_checkmate_after_uci(uci):
                return uci
        return None

    def situation_summary(self) -> str:
        ply = len(self.move_history)
        if HAS_PYTHON_CHESS:
            fen_pieces = self.board.fen().split(" ")[0]
            in_chk = self.board.is_check()
        else:
            fen_pieces = self.board.compact_state()
            in_chk = self.board.is_in_check()

        w_score, b_score, non_pawn_pieces = 0, 0, 0
        for ch in fen_pieces:
            up = ch.upper()
            if up in self.PIECE_VALUES:
                val = self.PIECE_VALUES[up]
                if ch.isupper():
                    w_score += val
                else:
                    b_score += val
                if up != "P":
                    non_pawn_pieces += 1

        diff = (w_score - b_score) if self.turn_name == "W" else (b_score - w_score)
        mat_str = f"+{diff}" if diff > 0 else str(diff)

        if ply < 10:
            phase = "Opening(develop pieces/center)"
        elif non_pawn_pieces <= 6:
            phase = "Endgame(push pawns/activate king)"
        else:
            phase = "Middlegame(attack/coordinate)"

        status = "IN_CHECK(must defend/evade)" if in_chk else "Normal"
        recent = " ".join(self.move_history[-4:]) if self.move_history else "none"

        avoid = ""
        if len(self.move_history) >= 2:
            prev_own = self.move_history[-2]
            rev_move = prev_own[2:4] + prev_own[0:2]
            avoid = f" Avoid:{rev_move}"

        return f"Phase:{phase} | Status:{status} | Mat:{mat_str} | Last:{recent}{avoid}"

    def tactical_hints(self) -> str:
        if HAS_PYTHON_CHESS:
            hints = []
            for m in self.board.legal_moves:
                if self.board.gives_check(m):
                    hints.append(f"{m.uci()}+")
                elif self.board.is_capture(m):
                    hints.append(f"{m.uci()}x")
            return " ".join(hints)

        hints = []
        enemy = "black" if self.board.turn == "white" else "white"
        for uci in self.board.legal_moves_uci():
            c1, r1 = ord(uci[0]) - ord("a"), 8 - int(uci[1])
            c2, r2 = ord(uci[2]) - ord("a"), 8 - int(uci[3])
            is_cap = self.board.board[r2][c2] != "."
            next_grid = self.board._apply_on_copy((r1, c1, r2, c2))
            gives_chk = self.board._is_in_check_grid(next_grid, enemy)
            if gives_chk:
                hints.append(f"{uci}+")
            elif is_cap:
                hints.append(f"{uci}x")
        return " ".join(hints)

    def push_move(self, uci: str) -> None:
        if HAS_PYTHON_CHESS:
            self.board.push(chess.Move.from_uci(uci))
        else:
            self.board.push_uci(uci)
        self.move_history.append(uci)

    def is_over(self) -> tuple[bool, str | None, str]:
        """Trả về (is_over, winner_side ['White'|'Black'|'Draw'|None], message)."""
        if HAS_PYTHON_CHESS:
            if self.board.is_game_over():
                outcome = self.board.outcome()
                if outcome and outcome.winner is not None:
                    winner = "White" if outcome.winner == chess.WHITE else "Black"
                    return True, winner, f"Chiếu bí! {winner} thắng ({outcome.termination.name})!"
                return True, "Draw", f"Hòa ({outcome.termination.name if outcome else 'Draw'})!"
            return False, None, ""
        return self.board.is_game_over()

    def board_ascii(self) -> str:
        if HAS_PYTHON_CHESS:
            lines = ["  +------------------------+"]
            for rank in range(7, -1, -1):
                cells = [
                    self.UNICODE_MAP[p.symbol()] if (p := self.board.piece_at(chess.square(file, rank))) else "·"
                    for file in range(8)
                ]
                lines.append(f"{rank + 1} | {' '.join(cells)} |")
            lines.append("  +------------------------+")
            lines.append("    a b c d e f g h")
            return "\n".join(lines)
        return self.board.render()

    def compact_fen(self) -> str:
        if HAS_PYTHON_CHESS:
            return self.board.fen().split(" ")[0]
        return self.board.compact_state()
