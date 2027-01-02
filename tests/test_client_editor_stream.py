# pyright: reportPrivateUsage=false
import threading
from types import SimpleNamespace
from typing import cast

import pytest

# editor_stream imports llm_engine, which imports llama_cpp at module level.
pytest.importorskip("llama_cpp")

from dova.core import llm_engine
from dova.core.editor_stream import (
    THINK_CLOSE_TOKEN,
    THINK_OPEN_TOKEN,
    write_file_stream,
)
lazy from dova.client.ui.studio_ui import AICodingASMRStudio
lazy from dova.core.ai_typing_sound import AITypingSound
lazy from dova.integrations.vtuber_bridge import VTubeStudioBridge


class FakeStudio:
    def __init__(self) -> None:
        self.chars: list[str] = []
        self.backspaces: list[str] = []
        self.term_lines: list[str] = []
        self.chat_msgs: list[str] = []
        self.typing: list[str] = []
        self.badges: list[str] = []

    def push_char(self, ch: str, _key: str = "") -> None:
        self.chars.append(ch)

    def push_backspace(self, _count: int = 1) -> None:
        self.backspaces.append("x")

    def push_term_line(self, text: str, _tag: str = "out") -> None:
        self.term_lines.append(text)

    def push_chat_msg(
        self,
        _channel: str,
        _role: str,
        _name: str,
        text: str,
        *,
        auto_focus: bool = False,
    ) -> None:
        assert auto_focus in (True, False)
        self.chat_msgs.append(text)

    def push_chat_typing(self, text: str) -> None:
        self.typing.append(text)

    def push_role_badge(self, text: str, _color: str) -> None:
        self.badges.append(text)


class FakeSfx:
    def __init__(self) -> None:
        self.played = 0

    def play_char(self, _ch: str) -> None:
        self.played += 1


class FakeVtuber:
    def __init__(self) -> None:
        self.states: list[str] = []

    def trigger_state(self, state: str) -> None:
        self.states.append(state)


class FakeStreamLlm:
    """Streaming stand-in for llama_cpp.Llama that emits one chunk per piece."""

    def __init__(self, pieces: list[str | None]) -> None:
        self._pieces = pieces
        self.calls: list[dict[str, object]] = []

    def create_chat_completion(self, **kwargs: object) -> list[dict[str, object]]:
        self.calls.append(kwargs)
        chunks: list[dict[str, object]] = [
            {"choices": [{"delta": {"content": piece}, "finish_reason": None}]}
            for piece in self._pieces
        ]
        chunks.append({"choices": [{"delta": {"content": ""}, "finish_reason": "stop"}]})
        return chunks


def _no_sleep(_seconds: float) -> None:
    pass


def _always_one() -> float:
    return 1.0


def _zero_uniform(_a: float, _b: float) -> float:
    return 0.0


@pytest.fixture
def fast_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "dova.core.editor_stream.time",
        SimpleNamespace(sleep=_no_sleep),
    )
    monkeypatch.setattr(
        "dova.core.editor_stream.random",
        SimpleNamespace(
            random=_always_one,  # never below TYPO_CHANCE: no typos
            uniform=_zero_uniform,
        ),
    )


@pytest.mark.usefixtures("fast_stream")
def test_write_file_stream_codes_until_closing_fence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    llm = FakeStreamLlm(
        [
            THINK_OPEN_TOKEN + "ponder" + THINK_CLOSE_TOKEN + "```py\n",
            "def main():\n",
            "    return 1\n",
            "```\n",
        ]
    )
    monkeypatch.setattr(llm_engine, "code_llm", llm)
    studio = FakeStudio()
    sfx = FakeSfx()
    vtuber = FakeVtuber()
    written = write_file_stream(
        cast("AICodingASMRStudio", studio),
        "src/app.py",
        "system prompt",
        "user prompt",
        is_markdown=False,
        mid_file_ping=None,
        sfx=cast("AITypingSound", sfx),
        vtuber=cast("VTubeStudioBridge", vtuber),
        stop_event=threading.Event(),
    )
    assert written == ["def main():", "    return 1"]
    assert "".join(studio.chars) == "def main():\n    return 1\n"
    assert sfx.played == len(studio.chars)
    assert any("THINKING" in badge for badge in studio.badges)
    assert any("WRITING" in badge for badge in studio.badges)
    assert vtuber.states[-1] == "WRITING"


@pytest.mark.usefixtures("fast_stream")
def test_write_file_stream_handles_tokens_split_across_chunks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    llm = FakeStreamLlm(
        [
            THINK_OPEN_TOKEN[:3],
            THINK_OPEN_TOKEN[3:] + "ponder",
            THINK_CLOSE_TOKEN[:4],
            THINK_CLOSE_TOKEN[4:] + "```py\ndef ma",
            "in():\n    return 1\n``",
            "`\n",
        ]
    )
    monkeypatch.setattr(llm_engine, "code_llm", llm)
    studio = FakeStudio()
    written = write_file_stream(
        cast("AICodingASMRStudio", studio),
        "src/app.py",
        "system prompt",
        "user prompt",
        is_markdown=False,
        mid_file_ping=None,
        sfx=cast("AITypingSound", FakeSfx()),
        vtuber=cast("VTubeStudioBridge", FakeVtuber()),
        stop_event=threading.Event(),
    )
    assert written == ["def main():", "    return 1"]
    assert "".join(studio.chars) == "def main():\n    return 1\n"


@pytest.mark.usefixtures("fast_stream")
def test_write_file_stream_ignores_none_content_delta(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    llm = FakeStreamLlm([None, "def main():\n", None])
    monkeypatch.setattr(llm_engine, "code_llm", llm)
    written = write_file_stream(
        cast("AICodingASMRStudio", FakeStudio()),
        "src/app.py",
        "system prompt",
        "user prompt",
        is_markdown=False,
        mid_file_ping=None,
        sfx=cast("AITypingSound", FakeSfx()),
        vtuber=cast("VTubeStudioBridge", FakeVtuber()),
        stop_event=threading.Event(),
    )
    assert written == ["def main():"]


@pytest.mark.usefixtures("fast_stream")
def test_write_file_stream_markdown_streams_every_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    llm = FakeStreamLlm(["# Title\n", "Some prose.\n", "More prose.\n"])
    monkeypatch.setattr(llm_engine, "code_llm", llm)
    studio = FakeStudio()
    written = write_file_stream(
        cast("AICodingASMRStudio", studio),
        "README.md",
        "sys",
        "user",
        is_markdown=True,
        mid_file_ping=None,
        sfx=cast("AITypingSound", FakeSfx()),
        vtuber=cast("VTubeStudioBridge", FakeVtuber()),
        stop_event=threading.Event(),
    )
    assert written == ["# Title", "Some prose.", "More prose."]


@pytest.mark.usefixtures("fast_stream")
def test_write_file_stream_falls_back_when_output_is_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(llm_engine, "code_llm", FakeStreamLlm([""] * 3))
    written = write_file_stream(
        cast("AICodingASMRStudio", FakeStudio()),
        "src/empty.py",
        "sys",
        "user",
        is_markdown=False,
        mid_file_ping=None,
        sfx=cast("AITypingSound", FakeSfx()),
        vtuber=cast("VTubeStudioBridge", FakeVtuber()),
        stop_event=threading.Event(),
    )
    assert written == ["# TODO: Implementation pending review"]


def test_write_file_stream_requires_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm_engine, "code_llm", None)
    with pytest.raises(RuntimeError):
        write_file_stream(
            cast("AICodingASMRStudio", FakeStudio()),
            "src/x.py",
            "sys",
            "user",
            is_markdown=False,
            mid_file_ping=None,
            sfx=cast("AITypingSound", FakeSfx()),
            vtuber=cast("VTubeStudioBridge", FakeVtuber()),
            stop_event=threading.Event(),
        )


def test_write_file_stream_stops_on_stop_event(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stop = threading.Event()
    stop.set()
    monkeypatch.setattr(llm_engine, "code_llm", FakeStreamLlm(["def main():\n"]))
    written = write_file_stream(
        cast("AICodingASMRStudio", FakeStudio()),
        "src/x.py",
        "sys",
        "user",
        is_markdown=False,
        mid_file_ping=None,
        sfx=cast("AITypingSound", FakeSfx()),
        vtuber=cast("VTubeStudioBridge", FakeVtuber()),
        stop_event=stop,
    )
    assert written == []


@pytest.mark.usefixtures("fast_stream")
def test_write_file_stream_cuts_repeated_fences(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    llm = FakeStreamLlm(["```\n"] * 5)
    monkeypatch.setattr(llm_engine, "code_llm", llm)
    written = write_file_stream(
        cast("AICodingASMRStudio", FakeStudio()),
        "src/x.py",
        "sys",
        "user",
        is_markdown=False,
        mid_file_ping=None,
        sfx=cast("AITypingSound", FakeSfx()),
        vtuber=cast("VTubeStudioBridge", FakeVtuber()),
        stop_event=threading.Event(),
    )
    # The fence block is cut before any line is typed, so nothing was written
    # and the pending-implementation placeholder takes its place.
    assert written == ["# TODO: Implementation pending review"]
