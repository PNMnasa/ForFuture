# pyright: reportPrivateUsage=false
"""Unit tests for dova.core.ai_engine.

Tests cover the main stream_ai_coding function, micro-break helper,
and related functionality without requiring LLMs or GUI.
"""

import json
import threading
from typing import cast
from unittest.mock import MagicMock

import pytest

pytest.importorskip("llama_cpp")

from dova.core import llm_engine
from dova.core.ai_engine import (
    MICRO_BREAK_CHANCE,
    MICRO_BREAK_DAWN_HOUR,
    MICRO_BREAK_YAWN_CHANCE,
    MICRO_BREAKS,
    REVIEW_MAX_REVISIONS,
    REVIEW_MIN_FILE_INDEX,
    _maybe_take_micro_break,
)
from dova.core.sprint_agents import generate_project_blueprint

# Import lazy-typed classes for casting
lazy from dova.client.ui.studio_ui import AICodingASMRStudio
lazy from dova.context import WorkerContext
lazy from dova.integrations.vtuber_bridge import VTubeStudioBridge
lazy from dova.shared.virtual_clock import VirtualClock


class FakeStudio:
    def __init__(self) -> None:
        self.chars: list[str] = []
        self.backspaces: list[str] = []
        self.term_lines: list[str] = []
        self.chat_msgs: list[
            tuple[str, str, str, str, bool]
        ] = []  # channel, role, name, text, auto_focus
        self.typing: list[str] = []
        self.badges: list[tuple[str, str]] = []  # text, color
        self.projects: list[tuple[str, list[str]]] = []
        self.tasks: list[list[tuple[str, str]]] = []
        self.task_statuses: list[tuple[str, str, str | None]] = []  # task_id, status, detail
        self.files: list[str] = []
        self.branches: list[tuple[str, str]] = []  # proj_name, branch
        self.browser_searches: list[tuple[str, str]] = []  # query, url
        self.browser_results: list[tuple[str, list[object], str]] = []  # query, results, preview

    def push_char(self, ch: str, _key: str = "") -> None:
        self.chars.append(ch)

    def push_backspace(self, _count: int = 1) -> None:
        self.backspaces.append("x")

    def push_term_line(self, text: str, _tag: str = "out") -> None:
        self.term_lines.append(text)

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

    def push_chat_clear_pair(self) -> None:
        pass

    def push_chat_typing(self, text: str) -> None:
        self.typing.append(text)

    def push_role_badge(self, text: str, color: str) -> None:
        self.badges.append((text, color))

    def push_new_project(self, name: str, files: list[str]) -> None:
        self.projects.append((name, files))

    def push_set_tasks(self, tasks: list[tuple[str, str]]) -> None:
        self.tasks.append(tasks)

    def push_task_status(self, task_id: str, status: str, detail: str | None = None) -> None:
        self.task_statuses.append((task_id, status, detail))

    def push_switch_file(self, filepath: str) -> None:
        self.files.append(filepath)

    def push_branch_update(self, proj_name: str, branch: str) -> None:
        self.branches.append((proj_name, branch))

    def push_browser_searching(self, query: str, url: str) -> None:
        self.browser_searches.append((query, url))

    def push_browser_results(self, query: str, results: list[object], preview: str) -> None:
        self.browser_results.append((query, results, preview))

    def push_browser_clear(self) -> None:
        pass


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


class FakeBrowserLookup:
    def __init__(self) -> None:
        self.is_enabled = True
        self.open_in_browser = False
        self.max_chars = 1000

    def search_dev_sources(
        self,
        _query: str,
        _max_results_per_site: int = 2,
        _open_firefox: bool = False,
    ) -> dict[str, list[str]]:
        return {"stackoverflow": [], "python_docs": [], "github": []}

    def fetch_page(self, _url: str, _max_chars: int = 700) -> str:
        return ""


class FakeBridge:
    def __init__(self) -> None:
        self.can_post = False
        self.can_read = False
        self.poll_interval_sec = 15.0
        self.posted: list[tuple[object, ...]] = []

    def post_tweet_async(self, text: str) -> None:
        self.posted.append(("tweet", text))

    def create_issue_async(self, title: str, body: str, labels: list[str] | None = None) -> None:
        self.posted.append(("issue", title, body, labels))

    def send_message_async(self, text: str) -> None:
        self.posted.append(("discord", text))

    def poll_messages(self, _max_items: int = 5) -> list[object]:
        return []

    def active_platforms(self) -> list[str]:
        return []


class FakeMemory:
    def __init__(self) -> None:
        self.facts: dict[str, tuple[str, str]] = {}
        self.messages: list[tuple[str, str, str]] = []

    def remember_fact(self, key: str, value: str, category: str = "general") -> None:
        self.facts[key] = (value, category)

    def log_message(self, channel: str, author: str, text: str) -> None:
        self.messages.append((channel, author, text))


class FakeServices:
    def __init__(self) -> None:
        self.sfx = FakeSfx()
        self.vtuber = FakeVtuber()
        self.memory = FakeMemory()
        self.browser_lookup = FakeBrowserLookup()
        self.weather = None


class FakeBridges:
    def __init__(self) -> None:
        self.x_bridge = FakeBridge()
        self.github_bridge = FakeBridge()
        self.discord_bridge = FakeBridge()
        self.obs_bridge = FakeBridge()
        self.stream_chat = None
        self.voice_bridge = None
        self.vision_bridge = None


class FakeContext:
    def __init__(self) -> None:
        self.studio = FakeStudio()
        self.stop_event = threading.Event()
        self.fake_clock = MagicMock(spec=VirtualClock)
        self.fake_clock.now_hhmm.return_value = "12:34"
        self.fake_clock.current_time.return_value = (12, 0)
        self.services = FakeServices()
        self.bridges = FakeBridges()


def _pick_first_break(_options: object) -> tuple[str, str, str, str, float]:
    return MICRO_BREAKS[0]


def _empty_string(*_args: object, **_kwargs: object) -> str:
    return ""


def _fake_write_file_stream(*_args: object, **_kwargs: object) -> list[str]:
    return ["def main():", "    pass"]


def _fake_review(*_args: object, **_kwargs: object) -> dict[str, object]:
    return {"approved": True, "feedback": "LGTM"}


def _noop(*_args: object, **_kwargs: object) -> None:
    pass


def _run_micro_break(
    studio: FakeStudio,
    fake_clock: MagicMock,
    vtuber: FakeVtuber,
    stop_event: threading.Event,
) -> None:
    _maybe_take_micro_break(
        cast("AICodingASMRStudio", studio),
        cast("VirtualClock", fake_clock),
        cast("VTubeStudioBridge", vtuber),
        stop_event,
    )


# Tests for _maybe_take_micro_break


class TestMaybeTakeMicroBreak:
    def test_no_break_when_chance_not_met(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """When random.random() > MICRO_BREAK_CHANCE, no break occurs."""
        studio = FakeStudio()
        fake_clock = MagicMock(spec=VirtualClock)
        fake_clock.current_time.return_value = (12, 0)
        vtuber = FakeVtuber()
        stop_event = threading.Event()

        # Force random to return 1.0 (above 0.6 threshold)
        monkeypatch.setattr("dova.core.ai_engine.random.random", lambda: 1.0)

        _run_micro_break(studio, fake_clock, vtuber, stop_event)

        assert len(vtuber.states) == 0
        assert len(studio.badges) == 0
        assert len(studio.chat_msgs) == 0

    def test_break_triggers_when_chance_met(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """When random.random() <= MICRO_BREAK_CHANCE, a break occurs."""
        studio = FakeStudio()
        fake_clock = MagicMock(spec=VirtualClock)
        fake_clock.current_time.return_value = (12, 0)
        vtuber = FakeVtuber()
        stop_event = threading.Event()

        # Force random to return 0.5 (below 0.6 threshold)
        monkeypatch.setattr("dova.core.ai_engine.random.random", lambda: 0.5)
        # Force choice to return first break
        monkeypatch.setattr("dova.core.ai_engine.random.choice", _pick_first_break)

        _run_micro_break(studio, fake_clock, vtuber, stop_event)

        assert len(vtuber.states) == 1
        assert vtuber.states[0] == "COFFEE_BREAK"
        assert len(studio.badges) == 1
        assert "COFFEE" in studio.badges[0][0]
        assert len(studio.chat_msgs) == 1
        assert "coffee" in studio.chat_msgs[0][3].lower()

    def test_yawn_variant_at_dawn_hours(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """At dawn hours (< 5), yawn variant may trigger."""
        studio = FakeStudio()
        fake_clock = MagicMock(spec=VirtualClock)
        fake_clock.current_time.return_value = (3, 0)  # 3 AM
        vtuber = FakeVtuber()
        stop_event = threading.Event()

        # Force break to trigger
        monkeypatch.setattr("dova.core.ai_engine.random.random", lambda: 0.5)
        # Force yawn variant
        monkeypatch.setattr("dova.core.ai_engine.random.random", lambda: 0.1)  # For yawn chance

        _run_micro_break(studio, fake_clock, vtuber, stop_event)

        # Should have triggered SLEEPY state for yawn
        assert len(vtuber.states) == 1
        assert vtuber.states[0] == "SLEEPY"

    def test_respects_stop_event_during_wait(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """If stop_event is set during wait, break should exit early."""
        studio = FakeStudio()
        fake_clock = MagicMock(spec=VirtualClock)
        fake_clock.current_time.return_value = (12, 0)
        vtuber = FakeVtuber()
        stop_event = threading.Event()

        # Force break to trigger
        monkeypatch.setattr("dova.core.ai_engine.random.random", lambda: 0.5)
        monkeypatch.setattr("dova.core.ai_engine.random.choice", _pick_first_break)

        # Mock stop_event.wait to set the event when called
        original_wait = stop_event.wait

        def mock_wait(timeout: float | None = None) -> bool:
            stop_event.set()
            return original_wait(timeout)

        monkeypatch.setattr(stop_event, "wait", mock_wait)

        _run_micro_break(studio, fake_clock, vtuber, stop_event)

        # Should have triggered the break but then stopped
        assert len(vtuber.states) == 1


# Tests for generate_project_blueprint (from sprint_agents)


class TestGenerateProjectBlueprint:
    def test_returns_valid_structure(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test that generate_project_blueprint returns expected structure."""
        # Mock the LLM to return a valid project blueprint
        mock_llm = MagicMock()
        mock_llm.create_chat_completion.return_value = {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "project_name": "TestProject",
                                "idea": "A test project for unit testing",
                                "files": [
                                    ["src/main.py", "Main entry point", "Write main.py"],
                                    ["src/utils.py", "Utility functions", "Write utils.py"],
                                    ["README.md", "Documentation", "Write README"],
                                ],
                            }
                        )
                    }
                }
            ]
        }
        monkeypatch.setattr(llm_engine, "chat_llm", mock_llm)

        project = generate_project_blueprint()

        assert "project_name" in project
        assert "idea" in project
        assert "files" in project
        assert isinstance(project["files"], list)
        assert len(project["files"]) >= 1
        for f in project["files"]:
            assert len(f) == 3
            assert isinstance(f[0], str)  # filepath
            assert isinstance(f[1], str)  # title
            assert isinstance(f[2], str)  # task_prompt

    def test_fallback_when_no_llm(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test fallback when chat_llm is None."""
        monkeypatch.setattr(llm_engine, "chat_llm", None)

        project = generate_project_blueprint()

        assert "project_name" in project
        assert "idea" in project
        assert "files" in project
        assert isinstance(project["files"], list)
        assert len(project["files"]) >= 1


# Tests for stream_ai_coding (main function) - focused on early exit paths


class TestStreamAiCoding:
    def test_handles_llm_unavailable_gracefully(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """When code_llm is None, should log error and exit loop."""
        ctx = FakeContext()

        # Mock init_models_auto to not set code_llm
        def mock_init(_studio: object) -> None:
            pass

        monkeypatch.setattr("dova.core.ai_engine.init_models_auto", mock_init)
        monkeypatch.setattr(llm_engine, "code_llm", None)

        from dova.core.ai_engine import stream_ai_coding

        # Run with a stop event that triggers after first iteration
        call_count = {"count": 0}
        original_wait = threading.Event.wait

        def mock_wait(self_obj: threading.Event, timeout: float | None = None) -> bool:
            call_count["count"] += 1
            if call_count["count"] > 1:
                self_obj.set()
            return original_wait(self_obj, timeout)

        monkeypatch.setattr(threading.Event, "wait", mock_wait)

        stream_ai_coding(cast("WorkerContext", ctx))

        studio = ctx.studio
        # Should have logged error about code_llm unavailable
        error_msgs = [msg for msg in studio.term_lines if "code_llm unavailable" in msg]
        assert len(error_msgs) >= 1

    def test_initializes_models_and_sets_up_project(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test that models are initialized and project is set up."""
        ctx = FakeContext()

        init_called = {"value": False}

        def mock_init(_studio: object) -> None:
            init_called["value"] = True

        monkeypatch.setattr("dova.core.ai_engine.init_models_auto", mock_init)
        # Mock generate_project_blueprint to return a simple project
        monkeypatch.setattr(
            "dova.core.ai_engine.generate_project_blueprint",
            lambda: {
                "project_name": "TestProj",
                "idea": "Test idea",
                "files": [
                    ["src/main.py", "Main", "Write main"],
                    ["README.md", "Readme", "Write readme"],
                ],
            },
        )
        # Mock browser lookup to return empty
        monkeypatch.setattr("dova.core.ai_engine.BrowserLookup", FakeBrowserLookup)
        # Mock fetch_context7_docs
        monkeypatch.setattr("dova.core.ai_engine.fetch_context7_docs", _empty_string)
        # Mock write_file_stream to return simple content
        monkeypatch.setattr("dova.core.ai_engine.write_file_stream", _fake_write_file_stream)
        # Mock review_code_with_reviewer_role
        monkeypatch.setattr("dova.core.ai_engine.review_code_with_reviewer_role", _fake_review)
        # Mock terminal simulators
        monkeypatch.setattr("dova.core.ai_engine.run_fake_terminal_scaffold", _noop)
        monkeypatch.setattr("dova.core.ai_engine.show_fake_git_history_in_terminal", _noop)
        monkeypatch.setattr("dova.core.ai_engine.show_fake_git_diff_in_terminal", _noop)
        monkeypatch.setattr("dova.core.ai_engine.type_terminal_command", _noop)

        # Stop after init_models_auto is called (which happens before the loop)
        from dova.core.ai_engine import stream_ai_coding

        stream_ai_coding(cast("WorkerContext", ctx))

        assert init_called["value"] is True


# Tests for constants


class TestConstants:
    def test_micro_break_chance_range(self) -> None:
        assert 0.0 <= MICRO_BREAK_CHANCE <= 1.0

    def test_micro_break_dawn_hour(self) -> None:
        assert 0 <= MICRO_BREAK_DAWN_HOUR <= 23

    def test_micro_break_yawn_chance_range(self) -> None:
        assert 0.0 <= MICRO_BREAK_YAWN_CHANCE <= 1.0

    def test_review_min_file_index(self) -> None:
        assert REVIEW_MIN_FILE_INDEX >= 0

    def test_review_max_revisions(self) -> None:
        assert REVIEW_MAX_REVISIONS >= 0

    def test_micro_breaks_structure(self) -> None:
        assert len(MICRO_BREAKS) >= 1
        for brk in MICRO_BREAKS:
            assert len(brk) == 5
            assert isinstance(brk[0], str)  # state
            assert isinstance(brk[1], str)  # badge
            assert isinstance(brk[2], str)  # color
            assert isinstance(brk[3], str)  # msg
            assert isinstance(brk[4], (int, float))  # duration
