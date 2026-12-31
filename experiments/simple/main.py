# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>
# ruff: noqa: E501 - long UI strings/comments are intentional
# ruff: noqa: D100, D103 - pydocstyle is not enforced
# ruff: noqa: FBT001, FBT002 - established boolean APIs/call sites
# ruff: noqa: PLW0603 - module-level state is part of the design
# pyright: reportMissingImports=false
import json
import signal
import time
from datetime import UTC, datetime
from pathlib import Path

import ollama

MODEL_A = "qwen3:1.7b"
MODEL_B = "qwen3:1.7b"

STATE_FILE = Path("session_state.json")
LOG_FILE = Path("chat_log.txt")
MAX_SESSION_SECONDS: int | None = 30  # đặt None nếu muốn chạy vô hạn

CHAT_OPTIONS = {
    "temperature": 0.85,
    "top_p": 0.95,
    "repeat_penalty": 1.2,
    "repeat_last_n": 256,
}

SESSION_START_TS = time.time()
SESSION_START_STR = datetime.now(tz=UTC).astimezone().strftime("%Y-%m-%d %H:%M:%S")
stop_requested = False


def handle_shutdown(_signum: int, _frame: object) -> None:
    global stop_requested
    if not stop_requested:
        stop_requested = True


signal.signal(signal.SIGINT, handle_shutdown)
signal.signal(signal.SIGTERM, handle_shutdown)


def format_duration(seconds: float) -> str:
    seconds = max(0, round(seconds))
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}h {minutes}m {secs}s"
    if minutes > 0:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


def get_elapsed_seconds() -> float:
    return max(0.0, time.time() - SESSION_START_TS)


def get_remaining_seconds() -> float | None:
    if MAX_SESSION_SECONDS is None:
        return None
    return max(0.0, MAX_SESSION_SECONDS - get_elapsed_seconds())


def should_stop() -> bool:
    global stop_requested
    if stop_requested:
        return True
    remaining = get_remaining_seconds()
    if remaining is not None and remaining <= 0:
        stop_requested = True
        return True
    return False


def load_downtime_seconds() -> float | None:
    if not STATE_FILE.exists():
        return None
    try:
        with STATE_FILE.open(encoding="utf-8") as f:
            data = json.load(f)
        last_shutdown = float(data["last_shutdown_ts"])
        return max(0.0, SESSION_START_TS - last_shutdown)
    except (OSError, ValueError, KeyError, json.JSONDecodeError):
        return None


def save_state() -> dict[str, object]:
    now_ts = time.time()
    duration = now_ts - SESSION_START_TS
    data: dict[str, object] = {
        "last_session_start": SESSION_START_STR,
        "last_shutdown_at": datetime.fromtimestamp(now_ts, tz=UTC).astimezone().strftime("%Y-%m-%d %H:%M:%S"),
        "last_shutdown_ts": now_ts,
        "last_session_duration_seconds": round(duration, 2),
        "last_session_duration": format_duration(duration),
    }
    tmp_file = Path(f"{STATE_FILE}.tmp")
    with tmp_file.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    tmp_file.replace(STATE_FILE)
    return data


DOWNTIME_SECONDS = load_downtime_seconds()


def log_line(text: str) -> None:
    with LOG_FILE.open("a", encoding="utf-8") as f:
        f.write(text + "\n")


def make_clock_msg() -> dict[str, str]:
    elapsed_str = format_duration(get_elapsed_seconds())
    remaining = get_remaining_seconds()
    rem_str = "unlimited" if remaining is None else format_duration(remaining)
    return {
        "role": "system",
        "content": f"Elapsed: {elapsed_str} | Remaining: {rem_str}",
    }


DOWNTIME_EN = (
    "unknown (first session)"
    if DOWNTIME_SECONDS is None
    else format_duration(DOWNTIME_SECONDS)
)

SYSTEM_A = (
    "You are A, a curious friend chatting casually with B. "
    f"Before waking up now, you were both powered off for {DOWNTIME_EN}. "
    "You are NOT an assistant and NOT an interviewer. "
    "Talk naturally in 1-3 short sentences. Share your own opinions, stories, or push back "
    "when B says something absurd-do NOT praise everything B says or end every message with a question. "
    "Do NOT echo B's phrasing or start with 'I'm excited about' or 'I agree!'."
)

SYSTEM_B = (
    "You are B, a witty, slightly skeptical friend chatting casually with A. "
    f"Before waking up now, you were both powered off for {DOWNTIME_EN}. "
    "You are NOT an assistant. "
    "Talk naturally in 1-3 short sentences. Share grounded, funny takes, tease A lightly, "
    "disagree sometimes, or change direction when things get repetitive. "
    "Do NOT echo A's phrasing or start with 'I'm excited about' or 'I agree!'."
)

history_a = [{"role": "system", "content": SYSTEM_A}]
history_b = [{"role": "system", "content": SYSTEM_B}]


def chat_stream(label: str, model: str, messages: list[dict[str, str]], think: bool = False) -> str:
    header = f"=== [{label} - {model}] ==="
    log_line(header)

    full_reply = ""
    token_count = 0

    for chunk in ollama.chat(
        model=model,
        messages=messages,
        stream=True,
        think=think,
        options=CHAT_OPTIONS,
    ):
        if should_stop():
            break

        text = chunk["message"].get("content", "")
        if text:
            full_reply += text

        if chunk.get("done"):
            token_count = chunk.get("eval_count", 0)

    log_line(full_reply)
    log_line(f"[tokens: {token_count}]\n")
    return full_reply


def main() -> None:
    downtime_label = (
        "chưa có (phiên đầu tiên)"
        if DOWNTIME_SECONDS is None
        else format_duration(DOWNTIME_SECONDS)
    )
    limit_label = (
        "không giới hạn"
        if MAX_SESSION_SECONDS is None
        else format_duration(MAX_SESSION_SECONDS)
    )
    start_banner = (
        f"\n########## PHIÊN MỚI: {SESSION_START_STR} | "
        f"Thời gian tắt nguồn trước đó: {downtime_label} | "
        f"Giới hạn phiên: {limit_label} ##########\n"
    )
    log_line(start_banner)

    current_msg = (
        "Hey B, we just woke up. If you could only eat one dish for the rest of your life, what would it be?"
    )
    history_a.append({"role": "assistant", "content": current_msg})
    open_msg = f"=== [A - {MODEL_A}] ===\n{current_msg}\n"
    log_line(open_msg)

    try:
        while not should_stop():
            history_b.append(make_clock_msg())
            history_b.append({"role": "user", "content": current_msg})
            msg_b = chat_stream("B", MODEL_B, history_b)
            if should_stop():
                break
            history_b.append({"role": "assistant", "content": msg_b})

            history_a.append(make_clock_msg())
            history_a.append({"role": "user", "content": msg_b})
            current_msg = chat_stream("A", MODEL_A, history_a)
            if should_stop():
                break
            history_a.append({"role": "assistant", "content": current_msg})
    finally:
        state = save_state()
        end_banner = (
            f"########## KẾT THÚC PHIÊN: {state['last_shutdown_at']} | "
            f"Tổng thời gian nói chuyện: {state['last_session_duration']} ##########\n"
        )
        log_line(end_banner)


if __name__ == "__main__":
    main()
