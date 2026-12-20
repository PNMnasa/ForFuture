import logging
import random
import re
import shutil
import time
from typing import ClassVar

import requests

logger = logging.getLogger(__name__)

OLLAMA_URL = "http://localhost:11434/api/generate"
# MODEL_NAME = "nanbeige4.3:3b"
MODEL_NAME = "qwen2.5:0.5b"

MAX_MOVES = 120
MAX_MATCHES = 10          # Số ván leo tháp tối đa
START_CA_KHO_LEVEL = 1    # Level khởi điểm của Cá Kho
STOCKFISH_PATH = shutil.which("stockfish")  # Tự dò stockfish trên hệ thống (hoặc điền đường dẫn cụ thể)

SESSION = requests.Session()

try:
    import chess
    import chess.engine
    HAS_PYTHON_CHESS = True
    _ENGINE_ERRORS = (OSError, ValueError, chess.engine.EngineError)
except ImportError:
    HAS_PYTHON_CHESS = False
    chess = None  # type: ignore[assignment]
    _ENGINE_ERRORS = (OSError, ValueError)


# ==============================================================================
# BỘ LUẬT CỜ VUA DỰ PHÒNG CHUẨN CHIẾU BÍ (KHÔNG BAO GIỜ ĂN VUA)
# ==============================================================================
class MiniChessBoard:
    UNICODE_MAP: ClassVar[dict[str, str]] = {
        "P": "♙", "N": "♘", "B": "♗", "R": "♖", "Q": "♕", "K": "♔",
        "p": "♟", "n": "♞", "b": "♝", "r": "♜", "q": "♛", "k": "♚", ".": "·"
    }

    def __init__(self):
        self.board = [
            list("rnbqkbnr"),
            list("pppppppp"),
            list("........"),
            list("........"),
            list("........"),
            list("........"),
            list("PPPPPPPP"),
            list("RNBQKBNR"),
        ]
        self.turn = "white"
        self.history = []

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

    def _pseudo_moves_for_side(self, board_grid: list, side: str) -> list:
        moves = []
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
                        if 0 <= nr < 8 and 0 <= nc < 8 and self.is_side_piece(board_grid[nr][nc], enemy):
                            moves.append((r, c, nr, nc))
                elif pt == "N":
                    for dr, dc in ((-2, -1), (-2, 1), (-1, -2), (-1, 2), (1, -2), (1, 2), (2, -1), (2, 1)):
                        nr, nc = r + dr, c + dc
                        if 0 <= nr < 8 and 0 <= nc < 8 and not self.is_side_piece(board_grid[nr][nc], side):
                            moves.append((r, c, nr, nc))
                elif pt in ("B", "R", "Q"):
                    dirs = []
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
                            if 0 <= nr < 8 and 0 <= nc < 8 and not self.is_side_piece(board_grid[nr][nc], side):
                                moves.append((r, c, nr, nc))
        return moves

    def _is_in_check_grid(self, board_grid: list, side: str) -> bool:
        king_char = "K" if side == "white" else "k"
        king_pos = None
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

    def _apply_on_copy(self, move_tuple: tuple, grid_src: list | None = None) -> list:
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

    def _legal_moves_on_grid(self, board_grid: list, side: str) -> list:
        valid = []
        for mv in self._pseudo_moves_for_side(board_grid, side):
            next_grid = self._apply_on_copy(mv, board_grid)
            if not self._is_in_check_grid(next_grid, side):
                valid.append(self.coords_to_uci(*mv))
        return valid

    def legal_moves_uci(self) -> list:
        return self._legal_moves_on_grid(self.board, self.turn)

    def is_checkmate_after_uci(self, uci: str) -> bool:
        c1, r1 = ord(uci[0]) - ord("a"), 8 - int(uci[1])
        c2, r2 = ord(uci[2]) - ord("a"), 8 - int(uci[3])
        next_grid = self._apply_on_copy((r1, c1, r2, c2))
        enemy = "black" if self.turn == "white" else "white"
        if not self._is_in_check_grid(next_grid, enemy):
            return False
        return len(self._legal_moves_on_grid(next_grid, enemy)) == 0

    def push_uci(self, uci: str):
        c1, r1 = ord(uci[0]) - ord("a"), 8 - int(uci[1])
        c2, r2 = ord(uci[2]) - ord("a"), 8 - int(uci[3])
        self.board = self._apply_on_copy((r1, c1, r2, c2))
        self.history.append(uci)
        self.turn = "black" if self.turn == "white" else "white"

    def is_game_over(self) -> tuple:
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


# ==============================================================================
# WRAPPER THỐNG NHẤT GIỮA python-chess VÀ MiniChessBoard
# ==============================================================================
class ChessGameWrapper:
    UNICODE_MAP: ClassVar[dict[str, str]] = MiniChessBoard.UNICODE_MAP
    PIECE_VALUES: ClassVar[dict[str, int]] = {"P": 1, "N": 3, "B": 3, "R": 5, "Q": 9}

    def __init__(self):
        self.board = chess.Board() if HAS_PYTHON_CHESS else MiniChessBoard()
        self.move_history = []

    @property
    def turn_name(self) -> str:
        if HAS_PYTHON_CHESS:
            return "W" if self.board.turn == chess.WHITE else "B"
        return "W" if self.board.turn == "white" else "B"

    def legal_moves(self) -> list:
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

    def push_move(self, uci: str):
        if HAS_PYTHON_CHESS:
            self.board.push(chess.Move.from_uci(uci))
        else:
            self.board.push_uci(uci)
        self.move_history.append(uci)

    def is_over(self) -> tuple:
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


# ==============================================================================
# ĐỐI THỦ CÁ KHO (DÙNG STOCKFISH THẬT NẾU CÓ, HOẶC ALPHA-BETA TÍCH HỢP SẴN)
# ==============================================================================
class CaKhoBoss:
    PIECE_SCORES: ClassVar[dict[str, int]] = {"P": 100, "N": 320, "B": 330, "R": 500, "Q": 900, "K": 20000}

    def __init__(self, level: int = 1):
        self.level = level
        self.sf_engine = None
        if HAS_PYTHON_CHESS and STOCKFISH_PATH:
            try:
                self.sf_engine = chess.engine.SimpleEngine.popen_uci(STOCKFISH_PATH)
            except _ENGINE_ERRORS as e:
                print(f"⚠️  Stockfish không khởi động được ({e}); dùng Cá Kho AlphaBeta dự phòng.")
                self.sf_engine = None

    @property
    def engine_label(self) -> str:
        if self.sf_engine:
            elo = min(3190, 700 + self.level * 150)
            return f"Stockfish Lv.{self.level} (~{elo} Elo)"
        depth = min(4, 1 + (self.level - 1) // 2)
        blunder_pct = max(0, 45 - (self.level - 1) * 12)
        return f"Cá Kho AlphaBeta Lv.{self.level} (depth={depth}, sai sót={blunder_pct}%)"

    def level_up(self):
        self.level += 1

    def close(self):
        if self.sf_engine:
            try:
                self.sf_engine.quit()
            except _ENGINE_ERRORS as e:
                logger.debug("Stockfish quit failed: %s", e)

    def _eval_grid(self, grid: list) -> int:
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

    def _minimax_mini(self, mini_board: MiniChessBoard, grid: list, depth: int, alpha: int, beta: int, maximizing_black: bool) -> int:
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
        else:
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

    def choose_move(self, game: ChessGameWrapper) -> tuple:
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
            except _ENGINE_ERRORS as e:
                logger.debug("Stockfish configure failed; playing at current strength: %s", e)
            depth = min(12, 1 + self.level)
            res = self.sf_engine.play(game.board, chess.engine.Limit(depth=depth, time=0.05))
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

    def _eval_python_chess_board(self, board) -> int:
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


# ==============================================================================
# QUYẾT ĐỊNH NƯỚC ĐI CỦA AI (CHIẾU BÍ / BẮT BUỘC ĐI LUÔN + CHỈ DẪN THẾ CỤC)
# ==============================================================================
UCI_PATTERN = re.compile(r"\b([a-h][1-8][a-h][1-8][qrbn]?)\b")


def ask_ai_move(game: ChessGameWrapper) -> tuple:
    t0 = time.time()
    legal = game.legal_moves()

    if len(legal) == 1:
        return legal[0], time.time() - t0, "FORCED"

    mate_move = game.find_mate_in_one()
    if mate_move:
        return mate_move, time.time() - t0, "MATE-IN-1"

    legal_set = set(legal)
    situation = game.situation_summary()
    hints = game.tactical_hints()
    hint_line = f"Tactical:{hints}\n" if hints else ""

    base_prompt = (
        f"Side:{game.turn_name} Pos:{game.compact_fen()}\n"
        f"{situation}\n"
        f"{hint_line}"
        f"Legal:{' '.join(legal)}\n"
        f"Best UCI move:"
    )

    attempt = 0
    prompt = base_prompt
    max_attempts = 8  # tránh vòng lặp vô hạn khi Ollama liên tục trả nước không hợp lệ

    while attempt < max_attempts:
        attempt += 1
        use_strict_fallback = (attempt >= 2)

        payload = {
            "model": MODEL_NAME,
            "system": (
                "Chess engine. Pick ONE best UCI move from Legal based on Phase, Status, Mat, and Tactical (+ check, x capture). "
                "Output ONLY the UCI move (e.g. e2e4)."
            ),
            "prompt": prompt,
            "keep_alive": "15m",
            "options": {
                "temperature": 0.55 if attempt == 1 else 0.2,
                "num_predict": 5,
                "num_ctx": 384,
                "num_thread": 4,
                "stop": ["\n", " ", ",", ".", "]", ")"]
            },
            "stream": False
        }

        if use_strict_fallback:
            payload["format"] = {"type": "string", "enum": legal}

        try:
            res = SESSION.post(OLLAMA_URL, json=payload, timeout=15)
            res.raise_for_status()
            raw = res.json().get("response", "").strip().strip('"').lower()

            if raw in legal_set:
                tag = "AI" if attempt == 1 else f"AI-retry:{attempt - 1}"
                return raw, time.time() - t0, tag

            match = UCI_PATTERN.search(raw)
            if match and match.group(1) in legal_set:
                tag = "AI" if attempt == 1 else f"AI-retry:{attempt - 1}"
                return match.group(1), time.time() - t0, tag

            prompt = f"{base_prompt} (Invalid '{raw}', pick strictly from Legal):"

        except (requests.RequestException, ValueError, AttributeError) as e:
            print(f"⚠️  Lỗi kết nối Ollama (lần {attempt}): {e}")
            time.sleep(0.2)

    # Hết số lần thử: chọn nước hợp lệ đầu tiên thay vì treo vô hạn.
    fallback = legal[0] if legal else "0000"
    return fallback, time.time() - t0, "AI-FALLBACK"


# ==============================================================================
# VÒNG LẶP LEO THÁP: AI (TRẮNG) VS CÁ KHO (ĐEN) — AI THẮNG THÌ TĂNG LEVEL
# ==============================================================================
def run_gauntlet():
    boss = CaKhoBoss(level=START_CA_KHO_LEVEL)
    ai_wins, boss_wins, draws = 0, 0, 0

    print("=" * 68)
    print(f"🔥 AI ({MODEL_NAME}) VS CÁ KHO — LEO THÁP TĂNG CẤP")
    print(f"🐟 Boss khởi điểm: {boss.engine_label}")
    print("=" * 68)

    try:
        for match_idx in range(1, MAX_MATCHES + 1):
            game = ChessGameWrapper()
            print(f"\n{'#' * 68}")
            print(f"⚔️  VÁN {match_idx}/{MAX_MATCHES} | Trắng: {MODEL_NAME}  vs  Đen: {boss.engine_label}")
            print(f"📈 Tỷ số hiện tại: AI {ai_wins} - {boss_wins} Cá Kho (Hòa: {draws})")
            print(f"{'#' * 68}")
            print(game.board_ascii())

            winner_side = None
            end_reason = ""

            for turn_idx in range(1, MAX_MOVES + 1):
                over, winner, reason = game.is_over()
                if over:
                    winner_side = winner
                    end_reason = reason
                    break

                if game.turn_name == "W":
                    sit = game.situation_summary()
                    uci_move, elapsed, tag = ask_ai_move(game)
                    game.push_move(uci_move)
                    print(f"\nLượt {turn_idx} [AI - Trắng]: \033[1;32m{uci_move}\033[0m ({tag} | {elapsed:.3f}s)")
                    print(f"📊 {sit}")
                else:
                    uci_move, elapsed, tag = boss.choose_move(game)
                    game.push_move(uci_move)
                    print(f"\nLượt {turn_idx} [Cá Kho - Đen]: \033[1;33m{uci_move}\033[0m ({tag} | {elapsed:.3f}s)")

                print(game.board_ascii())

            if winner_side is None:
                winner_side = "Draw"
                end_reason = f"Hòa do chạm giới hạn {MAX_MOVES} lượt!"

            print(f"\n🏁 KẾT QUẢ VÁN {match_idx}: {end_reason}")

            if winner_side == "White":
                ai_wins += 1
                old_lv = boss.level
                boss.level_up()
                print(f"🎉 \033[1;36mAI CHIẾN THẮNG! Cá Kho thăng cấp: Lv.{old_lv} -> Lv.{boss.level} ({boss.engine_label})\033[0m")
            elif winner_side == "Black":
                boss_wins += 1
                print(f"🐟 Cá Kho giữ vững ngôi vương ở Lv.{boss.level}! AI sẽ tái đấu ở cùng cấp độ.")
            else:
                draws += 1
                print(f"🤝 Hòa cờ! Cá Kho giữ nguyên Lv.{boss.level}.")

            time.sleep(1.0)

        print("\n" + "=" * 68)
        print(f"🏆 TỔNG KẾT SAU {MAX_MATCHES} VÁN: AI {ai_wins} - {boss_wins} Cá Kho (Hòa: {draws}) | Đỉnh đạt được: Lv.{boss.level}")
        print("=" * 68)
    finally:
        boss.close()


if __name__ == "__main__":
    run_gauntlet()
