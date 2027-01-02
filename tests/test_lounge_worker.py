# pyright: reportPrivateUsage=false
"""Unit tests for dova.core.lounge_worker.

Tests cover banter generation, viewer reply handling, chat commands,
and the main lounge chatter loop without requiring LLMs or external services.
"""

import json
import threading
import time
from typing import cast
from unittest.mock import MagicMock

import pytest

pytest.importorskip("llama_cpp")

from dova.core import llm_engine
from dova.core.lounge_worker import (
    COMMAND_COOLDOWN_SEC,
    IDLE_ACTIONS,
    VIEWER_REPLY_MIN_GAP_SEC,
    _drain_stream_chat,
    _generate_viewer_reply,
    _handle_chat_command,
    generate_lounge_banter_05b,
    independent_lounge_chatter,
)
from dova.environment.fake_env import VirtualWeather
from dova.integrations.stream_chat import ChatMessage

# Import lazy-typed classes for casting
lazy from dova.client.ui.studio_ui import AICodingASMRStudio
lazy from dova.integrations.vtuber_bridge import VTubeStudioBridge
lazy from dova.shared.virtual_clock import VirtualClock


def make_chat_message(author: str, text: str, platform: str = "twitch") -> ChatMessage:
    """Create a proper ChatMessage dataclass instance."""
    return ChatMessage(platform=platform, author=author, text=text)


class FakeStudio:
    def __init__(self) -> None:
        self.chat_msgs: list[tuple[str, str, str, str, bool]] = []
        self.typing: list[str] = []
        self.badges: list[tuple[str, str]] = []

    def push_chat_msg(
        self,
        channel: str,
        role: str,
        name: str,
        text: str,
        *,
        auto_focus: bool = False,
    ) -> None:
        self.chat_msgs.append((channel, role, name, text, auto_focus))

    def push_chat_typing(self, text: str) -> None:
        self.typing.append(text)

    def push_role_badge(self, text: str, color: str) -> None:
        self.badges.append((text, color))

    def push_term_line(self, text: str, _tag: str = "out") -> None:
        pass


class FakeVtuber:
    def __init__(self) -> None:
        self.states: list[str] = []

    def trigger_state(self, state: str) -> None:
        self.states.append(state)


class FakeChatMessageSource:
    """Implements the _MessageSource protocol for testing."""

    def __init__(self, messages: list[ChatMessage] | None = None) -> None:
        self._messages = messages or []
        self._index = 0

    def poll_messages(self, max_items: int = 5) -> list[ChatMessage]:
        result = self._messages[self._index : self._index + max_items]
        self._index += len(result)
        return result


def _fixed_uniform(_a: float, _b: float) -> float:
    return 0.1


def _handle_command(  # noqa: PLR0913, PLR0917 - mirrors tested helper signature
    msg: ChatMessage,
    studio: FakeStudio,
    weather: VirtualWeather,
    vtuber: FakeVtuber | None,
    fake_clock: MagicMock,
    cooldowns: dict[str, float],
) -> bool:
    return _handle_chat_command(
        msg,
        cast("AICodingASMRStudio", studio),
        weather,
        cast("VTubeStudioBridge | None", vtuber),
        cast("VirtualClock", fake_clock),
        cooldowns,
    )


def _drain_stream(  # noqa: PLR0913, PLR0917 - mirrors tested helper signature
    studio: FakeStudio,
    source: FakeChatMessageSource | None,
    stop_event: threading.Event,
    last_reply_time: float,
    weather: VirtualWeather,
    vtuber: FakeVtuber | None,
    fake_clock: MagicMock,
    cooldowns: dict[str, float],
) -> float:
    return _drain_stream_chat(
        cast("AICodingASMRStudio", studio),
        source,
        stop_event,
        last_reply_time,
        weather,
        cast("VTubeStudioBridge | None", vtuber),
        cast("VirtualClock", fake_clock),
        cooldowns,
    )


# Tests for generate_lounge_banter_05b


class TestGenerateLoungeBanter:
    def test_returns_fallback_pool_when_no_llm(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(llm_engine, "chat_llm", None)
        result = generate_lounge_banter_05b()
        assert isinstance(result, list)
        assert len(result) == 2
        valid_roles = {"pm", "intern", "reviewer"}
        assert result[0][0] in valid_roles
        assert result[1][0] in valid_roles

    def test_returns_fallback_on_llm_exception(self, monkeypatch: pytest.MonkeyPatch) -> None:
        mock_llm = MagicMock()
        mock_llm.create_chat_completion.side_effect = RuntimeError("LLM failed")
        monkeypatch.setattr(llm_engine, "chat_llm", mock_llm)

        result = generate_lounge_banter_05b()
        assert isinstance(result, list)
        assert len(result) == 2

    def test_returns_fallback_on_invalid_json(self, monkeypatch: pytest.MonkeyPatch) -> None:
        mock_llm = MagicMock()
        mock_llm.create_chat_completion.return_value = {
            "choices": [{"message": {"content": "not valid json"}}]
        }
        monkeypatch.setattr(llm_engine, "chat_llm", mock_llm)

        result = generate_lounge_banter_05b()
        assert isinstance(result, list)
        assert len(result) == 2

    def test_returns_fallback_on_missing_keys(self, monkeypatch: pytest.MonkeyPatch) -> None:
        mock_llm = MagicMock()
        mock_llm.create_chat_completion.return_value = {
            "choices": [{"message": {"content": json.dumps({"pm": "hello"})}}]
        }
        monkeypatch.setattr(llm_engine, "chat_llm", mock_llm)

        result = generate_lounge_banter_05b()
        assert isinstance(result, list)
        assert len(result) == 2

    def test_successful_llm_response(self, monkeypatch: pytest.MonkeyPatch) -> None:
        mock_llm = MagicMock()
        mock_llm.create_chat_completion.return_value = {
            "choices": [
                {
                    "message": {
                        "content": json.dumps({"pm": "PM message", "intern": "Intern message"})
                    }
                }
            ]
        }
        monkeypatch.setattr(llm_engine, "chat_llm", mock_llm)
        monkeypatch.setattr("dova.core.lounge_worker.random.random", lambda: 0.1)

        result = generate_lounge_banter_05b()
        assert isinstance(result, list)
        assert len(result) == 2
        assert result[0][0] == "pm"
        assert result[0][1] == "@PM"
        assert result[0][2] == "PM message"
        assert result[1][0] == "intern"
        assert result[1][1] == "@Intern"
        assert result[1][2] == "Intern message"


# Tests for _generate_viewer_reply


class TestGenerateViewerReply:
    def test_returns_fallback_when_no_llm(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(llm_engine, "chat_llm", None)
        original_choice = __import__("random").choice
        call_count = {"count": 0}

        def mock_choice(_seq: list[tuple[str, str]]) -> tuple[str, str]:
            call_count["count"] += 1
            if call_count["count"] == 1:
                return ("pm", "@PM")
            return cast("tuple[str, str]", original_choice(_seq))

        monkeypatch.setattr("dova.core.lounge_worker.random.choice", mock_choice)

        role, sender, reply = _generate_viewer_reply("viewer123", "Hello!")
        assert role == "pm"
        assert sender == "@PM"
        fallback_phrases = ("viewer123", "Thanks", "Appreciate", "Good eye")
        assert any(phrase in reply for phrase in fallback_phrases)

    def test_returns_fallback_on_llm_exception(self, monkeypatch: pytest.MonkeyPatch) -> None:
        mock_llm = MagicMock()
        mock_llm.create_chat_completion.side_effect = RuntimeError("LLM failed")
        monkeypatch.setattr(llm_engine, "chat_llm", mock_llm)

        original_choice = __import__("random").choice
        call_count = {"count": 0}

        def mock_choice(_seq: list[tuple[str, str]]) -> tuple[str, str]:
            call_count["count"] += 1
            if call_count["count"] == 1:
                return ("intern", "@Intern")
            return cast("tuple[str, str]", original_choice(_seq))

        monkeypatch.setattr("dova.core.lounge_worker.random.choice", mock_choice)

        role, sender, reply = _generate_viewer_reply("viewer123", "Hello!")
        assert role == "intern"
        assert sender == "@Intern"
        assert (
            "viewer123" in reply
            or "Thanks" in reply
            or "Appreciate" in reply
            or "Good eye" in reply
        )

    def test_successful_llm_response(self, monkeypatch: pytest.MonkeyPatch) -> None:
        mock_llm = MagicMock()
        mock_llm.create_chat_completion.return_value = {
            "choices": [{"message": {"content": "Thanks for watching!"}}]
        }
        monkeypatch.setattr(llm_engine, "chat_llm", mock_llm)

        original_choice = __import__("random").choice
        call_count = {"count": 0}

        def mock_choice(_seq: list[tuple[str, str]]) -> tuple[str, str]:
            call_count["count"] += 1
            if call_count["count"] == 1:
                return ("pm", "@PM")
            return cast("tuple[str, str]", original_choice(_seq))

        monkeypatch.setattr("dova.core.lounge_worker.random.choice", mock_choice)

        role, sender, reply = _generate_viewer_reply("viewer123", "Hello!")
        assert role == "pm"
        assert sender == "@PM"
        assert reply == "Thanks for watching!"


# Tests for _handle_chat_command


class TestHandleChatCommand:
    def setup_method(self) -> None:
        self.studio = FakeStudio()
        self.weather = VirtualWeather("dummy.wav", volume_percent=50, change_interval_sec=600.0)
        self.vtuber = FakeVtuber()
        self.fake_clock = MagicMock(spec=VirtualClock)
        self.fake_clock.now_hhmm.return_value = "12:34"
        self.cooldowns: dict[str, float] = {}

    def test_non_command_returns_false(self) -> None:
        msg = make_chat_message("user", "hello")
        result = _handle_command(
            msg, self.studio, self.weather, self.vtuber, self.fake_clock, self.cooldowns
        )
        assert result is False

    def test_unknown_command_returns_false(self) -> None:
        msg = make_chat_message("user", "!unknown")
        result = _handle_command(
            msg, self.studio, self.weather, self.vtuber, self.fake_clock, self.cooldowns
        )
        assert result is False

    def test_help_command(self) -> None:
        msg = make_chat_message("user", "!help")
        result = _handle_command(
            msg, self.studio, self.weather, self.vtuber, self.fake_clock, self.cooldowns
        )
        assert result is True
        assert len(self.studio.chat_msgs) == 1
        assert (
            self.studio.chat_msgs[0][3]
            == "Commands: !help · !status · !weather · !rain on|off|0-100 · !coffee · !stretch"
        )

    def test_status_command(self) -> None:
        msg = make_chat_message("user", "!status")
        result = _handle_command(
            msg, self.studio, self.weather, self.vtuber, self.fake_clock, self.cooldowns
        )
        assert result is True
        assert len(self.studio.chat_msgs) == 1
        assert "Studio 12:34" in self.studio.chat_msgs[0][3]
        assert "Keep coding" in self.studio.chat_msgs[0][3]

    def test_weather_command(self) -> None:
        msg = make_chat_message("user", "!weather")
        result = _handle_command(
            msg, self.studio, self.weather, self.vtuber, self.fake_clock, self.cooldowns
        )
        assert result is True
        assert len(self.studio.chat_msgs) == 1
        assert "switched weather" in self.studio.chat_msgs[0][3]

    def test_rain_on_command(self) -> None:
        msg = make_chat_message("user", "!rain on")
        result = _handle_command(
            msg, self.studio, self.weather, self.vtuber, self.fake_clock, self.cooldowns
        )
        assert result is True
        assert len(self.studio.chat_msgs) == 1
        assert "turned ambient rain ON" in self.studio.chat_msgs[0][3]

    def test_rain_off_command(self) -> None:
        msg = make_chat_message("user", "!rain off")
        result = _handle_command(
            msg, self.studio, self.weather, self.vtuber, self.fake_clock, self.cooldowns
        )
        assert result is True
        assert "paused ambient rain" in self.studio.chat_msgs[0][3]

    def test_rain_volume_command(self) -> None:
        msg = make_chat_message("user", "!rain 50")
        result = _handle_command(
            msg, self.studio, self.weather, self.vtuber, self.fake_clock, self.cooldowns
        )
        assert result is True
        assert "set rain volume to 50" in self.studio.chat_msgs[0][3]

    def test_rain_invalid_arg_returns_true_but_no_message(self) -> None:
        msg = make_chat_message("user", "!rain invalid")
        result = _handle_command(
            msg, self.studio, self.weather, self.vtuber, self.fake_clock, self.cooldowns
        )
        assert result is True
        assert len(self.studio.chat_msgs) == 0

    def test_coffee_command(self) -> None:
        msg = make_chat_message("user", "!coffee")
        result = _handle_command(
            msg, self.studio, self.weather, self.vtuber, self.fake_clock, self.cooldowns
        )
        assert result is True
        assert len(self.studio.chat_msgs) == 1
        assert "sips coffee" in self.studio.chat_msgs[0][3]
        assert self.vtuber.states == ["COFFEE_BREAK"]

    def test_stretch_command(self) -> None:
        msg = make_chat_message("user", "!stretch")
        result = _handle_command(
            msg, self.studio, self.weather, self.vtuber, self.fake_clock, self.cooldowns
        )
        assert result is True
        assert len(self.studio.chat_msgs) == 1
        assert "stretch" in self.studio.chat_msgs[0][3].lower()
        assert self.vtuber.states == ["STRETCH"]

    def test_coffee_command_no_vtuber(self) -> None:
        msg = make_chat_message("user", "!coffee")
        result = _handle_command(
            msg, self.studio, self.weather, None, self.fake_clock, self.cooldowns
        )
        assert result is False
        assert len(self.studio.chat_msgs) == 0

    def test_cooldown_prevents_duplicate_execution(self) -> None:
        msg = make_chat_message("user", "!help")
        _handle_command(
            msg, self.studio, self.weather, self.vtuber, self.fake_clock, self.cooldowns
        )
        initial_msg_count = len(self.studio.chat_msgs)

        result = _handle_command(
            msg, self.studio, self.weather, self.vtuber, self.fake_clock, self.cooldowns
        )
        assert result is True
        assert len(self.studio.chat_msgs) == initial_msg_count

    def test_cooldown_expired_allows_execution(self, monkeypatch: pytest.MonkeyPatch) -> None:
        msg = make_chat_message("user", "!help")
        _handle_command(
            msg, self.studio, self.weather, self.vtuber, self.fake_clock, self.cooldowns
        )
        initial_msg_count = len(self.studio.chat_msgs)

        original_monotonic = time.monotonic
        monkeypatch.setattr(
            time,
            "monotonic",
            lambda: original_monotonic() + COMMAND_COOLDOWN_SEC + 1,
        )

        result = _handle_command(
            msg, self.studio, self.weather, self.vtuber, self.fake_clock, self.cooldowns
        )
        assert result is True
        assert len(self.studio.chat_msgs) == initial_msg_count + 1


# Tests for _drain_stream_chat


class TestDrainStreamChat:
    def setup_method(self) -> None:
        self.studio = FakeStudio()
        self.weather = VirtualWeather("dummy.wav", volume_percent=50, change_interval_sec=600.0)
        self.vtuber = FakeVtuber()
        self.fake_clock = MagicMock(spec=VirtualClock)
        self.fake_clock.now_hhmm.return_value = "12:34"
        self.stop_event = threading.Event()
        self.cooldowns: dict[str, float] = {}

    def test_none_source_returns_last_reply_time_unchanged(self) -> None:
        result = _drain_stream(
            self.studio,
            None,
            self.stop_event,
            100.0,
            self.weather,
            self.vtuber,
            self.fake_clock,
            self.cooldowns,
        )
        assert result == 100.0

    def test_processes_messages_from_source(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("dova.core.lounge_worker.random.random", lambda: 0.99)

        source = FakeChatMessageSource(
            [
                make_chat_message("user1", "hello"),
                make_chat_message("user2", "world"),
            ]
        )

        _drain_stream(
            self.studio,
            source,
            self.stop_event,
            0.0,
            self.weather,
            self.vtuber,
            self.fake_clock,
            self.cooldowns,
        )
        assert len(self.studio.chat_msgs) == 2
        assert self.studio.chat_msgs[0][3] == "hello"
        assert self.studio.chat_msgs[1][3] == "world"

    def test_executes_commands_from_messages(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("dova.core.lounge_worker.random.random", lambda: 0.99)

        source = FakeChatMessageSource(
            [
                make_chat_message("user1", "!help"),
            ]
        )

        _drain_stream(
            self.studio,
            source,
            self.stop_event,
            0.0,
            self.weather,
            self.vtuber,
            self.fake_clock,
            self.cooldowns,
        )
        assert len(self.studio.chat_msgs) == 2
        assert self.studio.chat_msgs[0][3] == "!help"
        assert "Commands:" in self.studio.chat_msgs[1][3]

    def test_respects_stop_event(self) -> None:
        self.stop_event.set()
        source = FakeChatMessageSource(
            [
                make_chat_message("user1", "hello"),
            ]
        )

        result = _drain_stream(
            self.studio,
            source,
            self.stop_event,
            0.0,
            self.weather,
            self.vtuber,
            self.fake_clock,
            self.cooldowns,
        )
        assert result == 0.0
        assert len(self.studio.chat_msgs) == 0

    def test_reply_chance_and_timing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("dova.core.lounge_worker.random.random", lambda: 0.1)
        start_time = time.monotonic()
        monkeypatch.setattr(time, "monotonic", lambda: start_time + VIEWER_REPLY_MIN_GAP_SEC + 1)

        source = FakeChatMessageSource(
            [
                make_chat_message("viewer1", "hello"),
            ]
        )

        mock_llm = MagicMock()
        mock_llm.create_chat_completion.return_value = {
            "choices": [{"message": {"content": "Thanks for watching!"}}]
        }
        monkeypatch.setattr(llm_engine, "chat_llm", mock_llm)

        original_choice = __import__("random").choice
        call_count = {"count": 0}

        def mock_choice(_seq: list[tuple[str, str]]) -> tuple[str, str]:
            call_count["count"] += 1
            if call_count["count"] == 1:
                return ("pm", "@PM")
            return cast("tuple[str, str]", original_choice(_seq))

        monkeypatch.setattr("dova.core.lounge_worker.random.choice", mock_choice)

        result = _drain_stream(
            self.studio,
            source,
            self.stop_event,
            0.0,
            self.weather,
            self.vtuber,
            self.fake_clock,
            self.cooldowns,
        )
        assert len(self.studio.chat_msgs) >= 2
        assert any("Thanks for watching" in msg[3] for msg in self.studio.chat_msgs)
        assert result > 0.0


# Tests for independent_lounge_chatter


class TestIndependentLoungeChatter:
    def setup_method(self) -> None:
        self.ctx = MagicMock()
        self.ctx.studio = FakeStudio()
        self.ctx.stop_event = threading.Event()
        self.ctx.fake_clock = MagicMock(spec=VirtualClock)
        self.ctx.fake_clock.now_hhmm.return_value = "12:34"
        self.ctx.services = MagicMock()
        self.ctx.services.weather = VirtualWeather(
            "dummy.wav", volume_percent=50, change_interval_sec=600.0
        )
        self.ctx.services.vtuber = FakeVtuber()
        self.ctx.services.memory = MagicMock()
        self.ctx.bridges = MagicMock()
        self.ctx.bridges.stream_chat = None
        self.ctx.bridges.x_bridge = None
        self.ctx.bridges.github_bridge = None
        self.ctx.bridges.discord_bridge = None
        self.ctx.bridges.voice_bridge = None
        self.ctx.bridges.vision_bridge = None

    def test_initial_messages_posted(self) -> None:
        self.ctx.stop_event.set()
        independent_lounge_chatter(self.ctx)

        studio = cast("FakeStudio", self.ctx.studio)
        assert len(studio.chat_msgs) >= 2
        assert any("Night crew assembled" in msg[3] for msg in studio.chat_msgs)
        assert any("Coffee ready" in msg[3] for msg in studio.chat_msgs)

    def test_no_bridges_shows_nothing(self) -> None:
        self.ctx.stop_event.set()
        independent_lounge_chatter(self.ctx)

        studio = cast("FakeStudio", self.ctx.studio)
        connected_msgs = [msg for msg in studio.chat_msgs if "Live chat connected" in msg[3]]
        assert len(connected_msgs) == 0

    def test_with_active_bridges_shows_connected_message(self) -> None:
        mock_stream = MagicMock()
        mock_stream.active_platforms.return_value = ["twitch"]
        self.ctx.bridges.stream_chat = mock_stream

        self.ctx.stop_event.set()
        independent_lounge_chatter(self.ctx)

        studio = cast("FakeStudio", self.ctx.studio)
        connected_msgs = [msg for msg in studio.chat_msgs if "Live chat connected" in msg[3]]
        assert len(connected_msgs) == 1
        assert "Twitch" in connected_msgs[0][3]

    def test_banter_generation_called(self, monkeypatch: pytest.MonkeyPatch) -> None:
        call_count = {"count": 0}
        original_wait = threading.Event.wait

        def mock_wait(self_obj: threading.Event, timeout: float | None = None) -> bool:
            call_count["count"] += 1
            if call_count["count"] > 8:
                self_obj.set()
            return original_wait(self_obj, timeout)

        monkeypatch.setattr(threading.Event, "wait", mock_wait)
        monkeypatch.setattr("dova.core.lounge_worker.random.uniform", _fixed_uniform)
        monkeypatch.setattr("dova.core.lounge_worker.random.random", lambda: 0.1)
        monkeypatch.setattr(llm_engine, "chat_llm", None)

        independent_lounge_chatter(self.ctx)

        studio = cast("FakeStudio", self.ctx.studio)
        assert len(studio.chat_msgs) >= 4

    def test_idle_actions_occasionally_fire(self, monkeypatch: pytest.MonkeyPatch) -> None:
        call_count = {"count": 0}
        original_wait = threading.Event.wait

        def mock_wait(self_obj: threading.Event, timeout: float | None = None) -> bool:
            call_count["count"] += 1
            if call_count["count"] > 10:
                self_obj.set()
            return original_wait(self_obj, timeout)

        monkeypatch.setattr(threading.Event, "wait", mock_wait)
        monkeypatch.setattr("dova.core.lounge_worker.random.uniform", _fixed_uniform)
        monkeypatch.setattr("dova.core.lounge_worker.random.random", lambda: 0.1)
        monkeypatch.setattr(llm_engine, "chat_llm", None)

        independent_lounge_chatter(self.ctx)

        studio = cast("FakeStudio", self.ctx.studio)
        typing_msgs = [
            msg for msg in studio.typing if any(action in msg for action in IDLE_ACTIONS)
        ]
        assert len(typing_msgs) >= 1

    def test_memory_logging_when_available(self, monkeypatch: pytest.MonkeyPatch) -> None:
        call_count = {"count": 0}
        original_wait = threading.Event.wait

        def mock_wait(self_obj: threading.Event, timeout: float | None = None) -> bool:
            call_count["count"] += 1
            if call_count["count"] > 8:
                self_obj.set()
            return original_wait(self_obj, timeout)

        monkeypatch.setattr(threading.Event, "wait", mock_wait)
        monkeypatch.setattr("dova.core.lounge_worker.random.uniform", _fixed_uniform)
        monkeypatch.setattr("dova.core.lounge_worker.random.random", lambda: 0.1)
        monkeypatch.setattr(llm_engine, "chat_llm", None)

        independent_lounge_chatter(self.ctx)

        memory = self.ctx.services.memory
        assert memory.log_message.call_count >= 2

    def test_voice_bridge_speaks_when_available(self, monkeypatch: pytest.MonkeyPatch) -> None:
        mock_voice = MagicMock()
        mock_voice.can_speak = True
        self.ctx.bridges.voice_bridge = mock_voice

        call_count = {"count": 0}
        original_wait = threading.Event.wait

        def mock_wait(self_obj: threading.Event, timeout: float | None = None) -> bool:
            call_count["count"] += 1
            if call_count["count"] > 8:
                self_obj.set()
            return original_wait(self_obj, timeout)

        monkeypatch.setattr(threading.Event, "wait", mock_wait)
        monkeypatch.setattr("dova.core.lounge_worker.random.uniform", _fixed_uniform)
        monkeypatch.setattr("dova.core.lounge_worker.random.random", lambda: 0.1)
        monkeypatch.setattr(llm_engine, "chat_llm", None)

        independent_lounge_chatter(self.ctx)

        assert mock_voice.speak_async.call_count >= 2
