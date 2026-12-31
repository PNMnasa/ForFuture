# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>
# ruff: noqa: E501 - long prompt strings are intentional
# ruff: noqa: D103 - pydocstyle is not enforced
# ruff: noqa: PLR2004 - model prompt constants are readable here
# ruff: noqa: TC002 - local experiment module is resolved via package or script path
# pyright: reportMissingImports=false, reportMissingModuleSource=false, reportImplicitRelativeImport=false
"""Ollama-backed move selection for the chess gauntlet."""
import re
import time

import requests

if __package__:
    from .chess_gauntlet_game import ChessGameWrapper
else:
    from chess_gauntlet_game import ChessGameWrapper

OLLAMA_URL = "http://localhost:11434/api/generate"
MODEL_NAME = "qwen2.5:0.5b"
SESSION = requests.Session()


UCI_PATTERN = re.compile(r"\b([a-h][1-8][a-h][1-8][qrbn]?)\b")


def ask_ai_move(game: ChessGameWrapper) -> tuple[str, float, str]:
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

        payload: dict[str, object] = {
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
                "stop": ["\n", " ", ",", ".", "]", ")"],
            },
            "stream": False,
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

        except (requests.RequestException, ValueError, AttributeError):
            time.sleep(0.2)

    # Hết số lần thử: chọn nước hợp lệ đầu tiên thay vì treo vô hạn.
    fallback = legal[0] if legal else "0000"
    return fallback, time.time() - t0, "AI-FALLBACK"
