"""Streaming editor buffer that renders token-by-token code output."""

import logging
import random
import time
from typing import TypedDict
lazy import threading

lazy from dova.client.ui.studio_ui import AICodingASMRStudio
lazy from dova.integrations.vtuber_bridge import VTubeStudioBridge

from . import llm_engine
from .delay import calc_typing_delay
lazy from .ai_typing_sound import AITypingSound

logger = logging.getLogger(__name__)

# Tuned simulation thresholds for the streaming editor (not magic constants).
THINK_OPEN_TOKEN = "<think>"  # noqa: S105 - LLM output token marker, not a credential
THINK_CLOSE_TOKEN = "</think>"  # noqa: S105 - LLM output token marker, not a credential
MID_FILE_PING_LINE = 12  # written-line count that triggers the mid-file chat ping
MAX_TYPOS_PER_FILE = 2  # realistic typos typed per streamed file
TYPO_CHANCE = 0.02  # per-character probability of a typo + backspace fix
MAX_SAME_FENCE_LINES = 3  # repeated identical fence lines before the block is cut


class _ChatCompletionStreamResponseDelta(TypedDict):
    content: str | None
    role: str | None
    tool_calls: object | None
    function_call: object | None


class _ChatCompletionStreamResponseChoice(TypedDict):
    index: int
    delta: _ChatCompletionStreamResponseDelta
    finish_reason: str | None
    logprobs: object | None


class _CreateChatCompletionStreamResponse(TypedDict):
    id: str
    object: str
    created: int
    model: str
    choices: list[_ChatCompletionStreamResponseChoice]


ADJACENT_KEYS = {
    "a": "s",
    "b": "n",
    "c": "v",
    "d": "f",
    "e": "r",
    "f": "g",
    "g": "h",
    "h": "j",
    "i": "o",
    "j": "k",
    "k": "l",
    "l": "k",
    "m": "n",
    "n": "m",
    "o": "p",
    "p": "o",
    "q": "w",
    "r": "t",
    "s": "d",
    "t": "y",
    "u": "i",
    "v": "b",
    "w": "e",
    "x": "c",
    "y": "u",
    "z": "x",
}


def write_file_stream(  # noqa: C901, PLR0912, PLR0913, PLR0915 - complexity kept to avoid a risky refactor of streaming logic; branch structure kept to avoid a risky refactor; parameter list kept to avoid a risky refactor; statement count kept to avoid a risky refactor
    studio: AICodingASMRStudio,
    filepath: str,
    sys_prompt: str,
    full_prompt: str,
    *,
    is_markdown: bool,
    mid_file_ping: tuple[str, str] | None,
    sfx: AITypingSound,
    vtuber: VTubeStudioBridge,
    stop_event: threading.Event,
) -> list[str]:
    """Stream LLM output into the editor with typing sounds.

    Handles think-tag stripping and fence handling.
    """
    llm_engine.reset_abort_flag()

    written_lines: list[str] = []
    ping_done = mid_file_ping is None

    prev_char = ""
    raw_buffer: str = ""
    line_buffer: str = ""
    in_think_block = False
    in_code_block = False
    saw_fence = False
    line_counts: dict[str, int] = {}
    think_started_logged = False
    think_token_count = 0
    typos_made = 0

    def type_clean_line(content_line: str) -> None:  # noqa: C901, PLR0912, PLR0911, PLR0915 - complexity kept to avoid a risky refactor of streaming logic; branch structure kept to avoid a risky refactor; branch structure kept to avoid a risky refactor; statement count kept to avoid a risky refactor
        nonlocal prev_char, ping_done, typos_made
        written_lines.append(content_line.rstrip("\n"))

        if not ping_done and len(written_lines) == MID_FILE_PING_LINE and mid_file_ping is not None:
            ping_done = True
            rev_q, coder_a = mid_file_ping
            vtuber.trigger_state("CHATTING")
            studio.push_role_badge("● @Coder: PAUSED TO CHAT", "#8BE9FD")
            studio.push_chat_typing("@Reviewer is typing...")
            if stop_event.wait(0.7):
                return
            studio.push_chat_msg(
                "pair",
                "reviewer",
                "@Reviewer",
                rev_q,
                auto_focus=True,
            )

            studio.push_chat_typing("@Coder paused coding to reply...")
            if stop_event.wait(1.3):
                return
            studio.push_chat_msg("pair", "coder", "@Coder", coder_a, auto_focus=True)
            studio.push_chat_typing("All caught up")
            studio.push_role_badge(
                f"● @Coder: WRITING {filepath.rsplit('/', maxsplit=1)[-1]}",
                "#50FA7B",
            )
            vtuber.trigger_state("WRITING")

        stripped = content_line.lstrip(" ")
        leading_spaces = len(content_line) - len(stripped)
        tabs = leading_spaces // 4
        rem_spaces = leading_spaces % 4

        for _ in range(tabs):
            if stop_event.is_set():
                return
            sfx.play_char("\t")
            studio.push_char("    ", "\t")
            time.sleep(calc_typing_delay(prev_char, "\t"))
            prev_char = "\t"

        for _ in range(rem_spaces):
            if stop_event.is_set():
                return
            sfx.play_char(" ")
            studio.push_char(" ", " ")
            time.sleep(calc_typing_delay(prev_char, " "))
            prev_char = " "

        if stripped.startswith(("def ", "class ")) and written_lines and random.random() < 0.35:  # noqa: S311, PLR2004 - non-crypto randomness is intentional for simulated jitter/weather; tuned simulation threshold/limit, not a magic constant
            vtuber.trigger_state("THINKING")
            if stop_event.wait(random.uniform(0.35, 0.7)):  # noqa: S311 - non-crypto randomness is intentional for simulated jitter/weather
                return
            vtuber.trigger_state("WRITING")

        for ch in stripped:
            if stop_event.is_set():
                return
            # Occasional realistic typo followed by a quick backspace fix.
            if (
                typos_made < MAX_TYPOS_PER_FILE
                and ch.isascii()
                and ch.lower() in ADJACENT_KEYS
                and random.random() < TYPO_CHANCE  # noqa: S311 - non-crypto randomness is intentional for simulated jitter/weather
            ):
                typos_made += 1
                wrong = ADJACENT_KEYS[ch.lower()]
                if ch.isupper():
                    wrong = wrong.upper()
                sfx.play_char(wrong)
                studio.push_char(wrong, wrong)
                time.sleep(random.uniform(0.14, 0.28))  # noqa: S311 - non-crypto randomness is intentional for simulated jitter/weather
                if stop_event.is_set():
                    return
                vtuber.trigger_state("FIXING_TYPO")
                sfx.play_char("\b")
                studio.push_backspace(1)
                time.sleep(random.uniform(0.06, 0.14))  # noqa: S311 - non-crypto randomness is intentional for simulated jitter/weather
                vtuber.trigger_state("WRITING")
            sfx.play_char(ch)
            studio.push_char(ch, ch)
            time.sleep(calc_typing_delay(prev_char, ch))
            prev_char = ch

    if llm_engine.code_llm is None:
        msg = "code_llm chưa được khởi tạo"
        raise RuntimeError(msg)

    with llm_engine.code_llm_lock:
        stream = llm_engine.code_llm.create_chat_completion(
            messages=[
                {
                    "role": "system",
                    "content": sys_prompt + "\nStart directly with the output. /no_think",
                },
                {"role": "user", "content": full_prompt},
            ],
            max_tokens=2200 if is_markdown else 2800,
            temperature=0.5,
            repeat_penalty=1.2,
            stream=True,
        )

        for raw_chunk in stream:
            if stop_event.is_set() or llm_engine.abort_generation_flag:
                break

            chunk: _CreateChatCompletionStreamResponse = raw_chunk  # type: ignore[assignment]  # streaming path; iterator yields stream responses
            choice = chunk["choices"][0]
            delta = choice.get("delta", {})
            is_done = choice.get("finish_reason") is not None

            resp_piece = str(delta.get("content") or "")
            raw_buffer += resp_piece

            while True:
                if not in_think_block:
                    if THINK_OPEN_TOKEN not in raw_buffer:
                        if is_done:
                            line_buffer += raw_buffer
                            raw_buffer = ""
                        elif len(raw_buffer) > len(THINK_OPEN_TOKEN):
                            line_buffer += raw_buffer[: -len(THINK_OPEN_TOKEN)]
                            raw_buffer = raw_buffer[-len(THINK_OPEN_TOKEN) :]
                        break

                    before, _, after = raw_buffer.partition(THINK_OPEN_TOKEN)
                    line_buffer += before
                    raw_buffer = after
                    in_think_block = True
                    if not think_started_logged:
                        think_started_logged = True
                        vtuber.trigger_state("THINKING")
                        studio.push_role_badge(
                            f"● @Coder: THINKING ({filepath.rsplit('/', maxsplit=1)[-1]})",
                            "#BD93F9",
                        )
                        studio.push_term_line("[think] ", "out")
                    continue

                think_token_count += 1
                if think_token_count % 25 == 0:
                    studio.push_term_line(".", "out")
                if THINK_CLOSE_TOKEN not in raw_buffer:
                    if len(raw_buffer) > len(THINK_CLOSE_TOKEN):
                        raw_buffer = raw_buffer[-len(THINK_CLOSE_TOKEN) :]
                    break

                _, _, after = raw_buffer.partition(THINK_CLOSE_TOKEN)
                raw_buffer = after
                in_think_block = False
                if think_started_logged:
                    think_started_logged = False
                    studio.push_term_line(f" done ({think_token_count} toks)\n", "out")
                    studio.push_role_badge(
                        f"● @Coder: WRITING {filepath.rsplit('/', maxsplit=1)[-1]}",
                        "#50FA7B",
                    )
                    vtuber.trigger_state("WRITING")

            while "\n" in line_buffer:
                line, _, line_buffer = line_buffer.partition("\n")
                fence_check = line.strip()

                if fence_check.startswith("```"):
                    line_counts[fence_check] = line_counts.get(fence_check, 0) + 1
                    if line_counts[fence_check] > MAX_SAME_FENCE_LINES:
                        line_buffer = ""
                        saw_fence = True
                        in_code_block = False
                        break
                else:
                    line_counts.clear()

                if is_markdown:
                    if not fence_check.startswith("```"):
                        type_clean_line(line + "\n")
                    continue

                if fence_check.startswith("```"):
                    saw_fence = True
                    in_code_block = not in_code_block
                    if not in_code_block:
                        line_buffer = ""
                        break
                    continue

                if saw_fence:
                    if in_code_block:
                        type_clean_line(line + "\n")
                    continue

                is_code_start = line.startswith(
                    (
                        " ",
                        "\t",
                        "def ",
                        "class ",
                        "import ",
                        "from ",
                        "@",
                        "#",
                        '"""',
                        "'''",
                    ),
                ) or ("=" in line and not line.endswith(":"))
                if is_code_start or written_lines:
                    type_clean_line(line + "\n")

            if not is_markdown and saw_fence and not in_code_block:
                break

            if is_done:
                if think_started_logged:
                    studio.push_term_line(f" ended ({think_token_count} toks)\n", "out")
                tail = line_buffer.strip()
                if (
                    tail
                    and not tail.startswith("```")
                    and not tail.startswith("<think")
                    and (is_markdown or in_code_block or len(written_lines) > 0)
                ):
                    type_clean_line(line_buffer)
                break

    if not written_lines and not stop_event.is_set():
        fallback_line = (
            "# TODO: Implementation pending review\n" if not is_markdown else f"# {filepath}\n"
        )
        type_clean_line(fallback_line)

    return written_lines
