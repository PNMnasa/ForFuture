# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>
# ruff: noqa: D103 - pydocstyle is not enforced
# pyright: reportMissingImports=false, reportMissingModuleSource=false, reportImplicitRelativeImport=false
"""Run the AI-versus-Cá-Kho chess gauntlet experiment."""
import time

if __package__:
    from .chess_gauntlet_ai import (
        MODEL_NAME,
        OLLAMA_URL,
        SESSION,
        UCI_PATTERN,
        ask_ai_move,
    )
    from .chess_gauntlet_backend import (
        HAS_PYTHON_CHESS,
        STOCKFISH_PATH,
        chess,
        chess_engine,
    )
    from .chess_gauntlet_board import MiniChessBoard
    from .chess_gauntlet_boss import CaKhoBoss
    from .chess_gauntlet_game import ChessGameWrapper
else:
    from chess_gauntlet_ai import (
        MODEL_NAME,
        OLLAMA_URL,
        SESSION,
        UCI_PATTERN,
        ask_ai_move,
    )
    from chess_gauntlet_backend import (
        HAS_PYTHON_CHESS,
        STOCKFISH_PATH,
        chess,
        chess_engine,
    )
    from chess_gauntlet_board import MiniChessBoard
    from chess_gauntlet_boss import CaKhoBoss
    from chess_gauntlet_game import ChessGameWrapper

__all__ = [
    "HAS_PYTHON_CHESS",
    "MAX_MATCHES",
    "MAX_MOVES",
    "MODEL_NAME",
    "OLLAMA_URL",
    "SESSION",
    "START_CA_KHO_LEVEL",
    "STOCKFISH_PATH",
    "UCI_PATTERN",
    "CaKhoBoss",
    "ChessGameWrapper",
    "MiniChessBoard",
    "ask_ai_move",
    "chess",
    "chess_engine",
    "run_gauntlet",
]

MAX_MOVES = 120
MAX_MATCHES = 10
START_CA_KHO_LEVEL = 1


def run_gauntlet() -> None:
    boss = CaKhoBoss(level=START_CA_KHO_LEVEL)
    ai_wins, boss_wins, draws = 0, 0, 0


    try:
        for _match_idx in range(1, MAX_MATCHES + 1):
            game = ChessGameWrapper()

            winner_side = None

            for _turn_idx in range(1, MAX_MOVES + 1):
                over, winner, _reason = game.is_over()
                if over:
                    winner_side = winner
                    break

                if game.turn_name == "W":
                    game.situation_summary()
                    uci_move, _elapsed, _tag = ask_ai_move(game)
                    game.push_move(uci_move)
                else:
                    uci_move, _elapsed, _tag = boss.choose_move(game)
                    game.push_move(uci_move)


            if winner_side is None:
                winner_side = "Draw"


            if winner_side == "White":
                ai_wins += 1
                boss.level_up()
            elif winner_side == "Black":
                boss_wins += 1
            else:
                draws += 1

            time.sleep(1.0)

    finally:
        boss.close()


if __name__ == "__main__":
    run_gauntlet()
