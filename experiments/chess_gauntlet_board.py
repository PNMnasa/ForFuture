# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>


"""Fallback chess board rules used when python-chess is unavailable."""

from typing import ClassVar


class MiniChessBoard:
    UNICODE_MAP: ClassVar[dict[str, str]] = {
        "P": "♙",
        "N": "♘",
        "B": "♗",
        "R": "♖",
        "Q": "♕",
        "K": "♔",
        "p": "♟",
        "n": "♞",
        "b": "♝",
        "r": "♜",
        "q": "♛",
        "k": "♚",
        ".": "·",
    }

    def __init__(self) -> None:
        self.board: list[list[str]] = [
            list("rnbqkbnr"),
            list("pppppppp"),
            list("........"),
            list("........"),
            list("........"),
            list("........"),
            list("PPPPPPPP"),
            list("RNBQKBNR"),
        ]
        self.turn: str = "white"
        self.history: list[str] = []

    def is_white(self, p: str) -> bool:
        return p.isupper()

    def is_black(self, p: str) -> bool:
        return p.islower()

    def is_side_piece(self, p: str, side: str) -> bool:
        if p == ".":
            return False
        return self.is_white(p) if side == "white" else self.is_black(p)

    def coords_to_uci(self, r1: int, c1: int, r2: int, c2: int) -> str:
        return f"{chr(ord('a') + c1)}{8 - r1}{chr(ord('a') + c2)}{8 - r2}"

    def _pseudo_moves_for_side(
        self, board_grid: list[list[str]], side: str
    ) -> list[tuple[int, int, int, int]]:
        moves: list[tuple[int, int, int, int]] = []
        enemy = "black" if side == "white" else "white"

        for r in range(8):
            for c in range(8):
                p = board_grid[r][c]
                if not self.is_side_piece(p, side):
                    continue
                pt = p.upper()
                if pt == "P":
                    step = -1 if side == "white" else 1
                    start_row = 6 if side == "white" else 1
                    if 0 <= r + step < 8 and board_grid[r + step][c] == ".":
                        moves.append((r, c, r + step, c))
                        if r == start_row and board_grid[r + 2 * step][c] == ".":
                            moves.append((r, c, r + 2 * step, c))
                    for dc in (-1, 1):
                        nr, nc = r + step, c + dc
                        if (
                            0 <= nr < 8
                            and 0 <= nc < 8
                            and self.is_side_piece(board_grid[nr][nc], enemy)
                        ):
                            moves.append((r, c, nr, nc))
                elif pt == "N":
                    for dr, dc in (
                        (-2, -1),
                        (-2, 1),
                        (-1, -2),
                        (-1, 2),
                        (1, -2),
                        (1, 2),
                        (2, -1),
                        (2, 1),
                    ):
                        nr, nc = r + dr, c + dc
                        if (
                            0 <= nr < 8
                            and 0 <= nc < 8
                            and not self.is_side_piece(board_grid[nr][nc], side)
                        ):
                            moves.append((r, c, nr, nc))
                elif pt in ("B", "R", "Q"):
                    dirs: list[tuple[int, int]] = []
                    if pt in ("B", "Q"):
                        dirs += [(-1, -1), (-1, 1), (1, -1), (1, 1)]
                    if pt in ("R", "Q"):
                        dirs += [(-1, 0), (1, 0), (0, -1), (0, 1)]
                    for dr, dc in dirs:
                        nr, nc = r + dr, c + dc
                        while 0 <= nr < 8 and 0 <= nc < 8:
                            target = board_grid[nr][nc]
                            if self.is_side_piece(target, side):
                                break
                            moves.append((r, c, nr, nc))
                            if self.is_side_piece(target, enemy):
                                break
                            nr += dr
                            nc += dc
                elif pt == "K":
                    for dr in (-1, 0, 1):
                        for dc in (-1, 0, 1):
                            if dr == 0 and dc == 0:
                                continue
                            nr, nc = r + dr, c + dc
                            if (
                                0 <= nr < 8
                                and 0 <= nc < 8
                                and not self.is_side_piece(board_grid[nr][nc], side)
                            ):
                                moves.append((r, c, nr, nc))
        return moves

    def _is_in_check_grid(self, board_grid: list[list[str]], side: str) -> bool:
        king_char = "K" if side == "white" else "k"
        king_pos: tuple[int, int] | None = None
        for r in range(8):
            for c in range(8):
                if board_grid[r][c] == king_char:
                    king_pos = (r, c)
                    break
            if king_pos:
                break
        if not king_pos:
            return True

        enemy = "black" if side == "white" else "white"
        for _, _, tr, tc in self._pseudo_moves_for_side(board_grid, enemy):
            if (tr, tc) == king_pos:
                return True
        return False

    def is_in_check(self, side: str | None = None) -> bool:
        return self._is_in_check_grid(self.board, side or self.turn)

    def _apply_on_copy(
        self,
        move_tuple: tuple[int, int, int, int],
        grid_src: list[list[str]] | None = None,
    ) -> list[list[str]]:
        r1, c1, r2, c2 = move_tuple
        grid = [row[:] for row in (grid_src or self.board)]
        piece = grid[r1][c1]
        grid[r1][c1] = "."
        if piece == "P" and r2 == 0:
            piece = "Q"
        elif piece == "p" and r2 == 7:
            piece = "q"
        grid[r2][c2] = piece
        return grid

    def _legal_moves_on_grid(self, board_grid: list[list[str]], side: str) -> list[str]:
        valid: list[str] = []
        for mv in self._pseudo_moves_for_side(board_grid, side):
            next_grid = self._apply_on_copy(mv, board_grid)
            if not self._is_in_check_grid(next_grid, side):
                valid.append(self.coords_to_uci(*mv))
        return valid

    def legal_moves_uci(self) -> list[str]:
        return self._legal_moves_on_grid(self.board, self.turn)

    def is_checkmate_after_uci(self, uci: str) -> bool:
        c1, r1 = ord(uci[0]) - ord("a"), 8 - int(uci[1])
        c2, r2 = ord(uci[2]) - ord("a"), 8 - int(uci[3])
        next_grid = self._apply_on_copy((r1, c1, r2, c2))
        enemy = "black" if self.turn == "white" else "white"
        if not self._is_in_check_grid(next_grid, enemy):
            return False
        return len(self._legal_moves_on_grid(next_grid, enemy)) == 0

    def push_uci(self, uci: str) -> None:
        c1, r1 = ord(uci[0]) - ord("a"), 8 - int(uci[1])
        c2, r2 = ord(uci[2]) - ord("a"), 8 - int(uci[3])
        self.board = self._apply_on_copy((r1, c1, r2, c2))
        self.history.append(uci)
        self.turn = "black" if self.turn == "white" else "white"

    def is_game_over(self) -> tuple[bool, str | None, str]:
        if not self.legal_moves_uci():
            if self.is_in_check(self.turn):
                winner = "Black" if self.turn == "white" else "White"
                return True, winner, f"Chiếu bí (Checkmate)! {winner} thắng!"
            return True, "Draw", "Hòa Pat (Stalemate)!"
        return False, None, ""

    def render(self) -> str:
        lines = ["  +------------------------+"]
        for r in range(8):
            row_str = " ".join(self.UNICODE_MAP[self.board[r][c]] for c in range(8))
            lines.append(f"{8 - r} | {row_str} |")
        lines.append("  +------------------------+")
        lines.append("    a b c d e f g h")
        return "\n".join(lines)

    def compact_state(self) -> str:
        rows = []
        for r in self.board:
            out, empty = "", 0
            for ch in r:
                if ch == ".":
                    empty += 1
                else:
                    if empty:
                        out += str(empty)
                        empty = 0
                    out += ch
            if empty:
                out += str(empty)
            rows.append(out)
        return "/".join(rows)
