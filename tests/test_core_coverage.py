# pyright: reportPrivateUsage=false
"""Coverage-focused unit tests for ai_engine and ai_typing_sound."""

import importlib
import json
import logging
import queue
from types import ModuleType, SimpleNamespace
from typing import cast
lazy import threading
lazy from collections.abc import Callable
lazy from pathlib import Path

import numpy as np
import pytest
lazy from numpy.typing import NDArray

pytest.importorskip("llama_cpp")

from dova.core import ai_engine, llm_engine
from dova.core import ai_typing_sound as ts
from dova.core.ai_typing_sound import AITypingSound
from dova.integrations.browser_lookup import BrowserLookupResult
lazy from dova.client.ui.studio_ui import AICodingASMRStudio
lazy from dova.context import WorkerContext
lazy from dova.integrations.vtuber_bridge import VTubeStudioBridge
lazy from dova.shared.virtual_clock import VirtualClock


def _noop_init(_studio: object) -> None:
    pass


class FakeStudio:
    def __init__(self) -> None:
        self.term_lines: list[tuple[str, str]] = []
        self.chat_msgs: list[tuple[str, str, str, str, bool]] = []
        self.typing: list[str] = []
        self.badges: list[tuple[str, str]] = []
        self.projects: list[tuple[str, list[str]]] = []
        self.tasks: list[list[tuple[str, str]]] = []
        self.task_statuses: list[tuple[str, str, str | None]] = []
        self.files: list[str] = []
        self.branches: list[tuple[str, str]] = []
        self.browser_searches: list[tuple[str, str]] = []
        self.browser_results: list[tuple[str, list[BrowserLookupResult], str]] = []
        self.browser_clears = 0
        self.pair_clears = 0

    def push_term_line(self, text: str, tag: str = "out") -> None:
        self.term_lines.append((text, tag))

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
        self.pair_clears += 1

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

    def push_browser_results(
        self,
        query: str,
        results: list[BrowserLookupResult],
        preview: str,
    ) -> None:
        self.browser_results.append((query, results, preview))

    def push_browser_clear(self) -> None:
        self.browser_clears += 1


class FakeSfx:
    def __init__(self) -> None:
        self.played: list[str] = []

    def play_char(self, ch: str) -> None:
        self.played.append(ch)


class FakeVtuber:
    def __init__(self) -> None:
        self.states: list[str] = []

    def trigger_state(self, state: str) -> None:
        self.states.append(state)


class FakeBrowser:
    def __init__(self, *, enabled: bool = True) -> None:
        self.is_enabled = enabled
        self.open_in_browser = False
        self.max_chars = 1000
        self.results_by_site: dict[str, list[BrowserLookupResult]] = {}
        self.preview_text = ""
        self.search_calls: list[tuple[str, int, bool]] = []
        self.fetch_calls: list[tuple[str, int]] = []

    def search_dev_sources(
        self,
        query: str,
        *,
        max_results_per_site: int = 2,
        open_firefox: bool = False,
    ) -> dict[str, list[BrowserLookupResult]]:
        self.search_calls.append((query, max_results_per_site, open_firefox))
        return {
            site: list(self.results_by_site.get(site, []))
            for site in ("stackoverflow", "python_docs", "github")
        }

    def fetch_page(self, url: str, *, max_chars: int = 700) -> str:
        self.fetch_calls.append((url, max_chars))
        return self.preview_text


class FakeBridge:
    def __init__(self, *, can_post: bool = True) -> None:
        self.can_post = can_post
        self.tweets: list[str] = []
        self.issues: list[tuple[str, str, list[str] | None]] = []
        self.messages: list[str] = []
        self.states: list[str] = []

    def post_tweet_async(self, text: str) -> None:
        self.tweets.append(text)

    def create_issue_async(
        self,
        title: str,
        body: str,
        labels: list[str] | None = None,
    ) -> None:
        self.issues.append((title, body, labels))

    def send_message_async(self, text: str) -> None:
        self.messages.append(text)

    def trigger_state(self, state: str) -> None:
        self.states.append(state)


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
        self.memory: FakeMemory | None = FakeMemory()
        self.browser_lookup: FakeBrowser | None = FakeBrowser()
        self.weather = None


class FakeBridges:
    def __init__(self) -> None:
        self.x_bridge: FakeBridge | None = FakeBridge()
        self.github_bridge: FakeBridge | None = FakeBridge()
        self.discord_bridge: FakeBridge | None = FakeBridge()
        self.obs_bridge: FakeBridge | None = FakeBridge()
        self.stream_chat = None
        self.voice_bridge = None
        self.vision_bridge = None


class FakeClock:
    def __init__(self, hour: int = 12) -> None:
        self.hour = hour

    def now_hhmm(self) -> str:
        return "12:34"

    def current_time(self) -> tuple[int, int]:
        return (self.hour, 0)


class FakeStopEvent:
    def __init__(
        self,
        *,
        fail_on_wait: int | None = None,
        set_on_wait: int | None = None,
    ) -> None:
        self._is_set = False
        self.fail_on_wait = fail_on_wait
        self.set_on_wait = set_on_wait
        self.wait_calls: list[float | None] = []

    def is_set(self) -> bool:
        return self._is_set

    def set(self) -> None:
        self._is_set = True

    def wait(self, timeout: float | None = None) -> bool:
        self.wait_calls.append(timeout)
        call = len(self.wait_calls)
        if call == self.set_on_wait:
            self._is_set = True
            return False
        if call == self.fail_on_wait:
            self._is_set = True
            return True
        return self._is_set


class FakeContext:
    def __init__(self, stop_event: FakeStopEvent | None = None) -> None:
        self.studio = FakeStudio()
        self.stop_event = stop_event if stop_event is not None else FakeStopEvent()
        self.fake_clock = FakeClock()
        self.services = FakeServices()
        self.bridges = FakeBridges()


class FakeRepo:
    def __init__(self) -> None:
        self.commits: list[dict[str, object]] = []
        self.branch = "main"
        self._counter = 0

    def reset(self) -> None:
        self.commits.clear()
        self.branch = "main"

    def checkout_branch(self, branch: str) -> None:
        self.branch = branch

    def commit(
        self,
        filepath: str,
        message: str,
        fake_time: str,
        *,
        is_merge: bool = False,
    ) -> dict[str, object]:
        self._counter += 1
        entry: dict[str, object] = {
            "hash": f"hash{self._counter:04d}",
            "file": filepath,
            "message": message,
            "time": fake_time,
            "branch": self.branch,
            "is_merge": is_merge,
        }
        self.commits.append(entry)
        return entry

    def recent_logs(self, limit: int = 5) -> list[dict[str, object]]:
        if not self.commits:
            return [
                {
                    "hash": "root0001",
                    "file": "project-root",
                    "message": "chore: initial project scaffold",
                    "time": "12:34",
                    "branch": "main",
                    "is_merge": False,
                },
            ]
        return list(reversed(self.commits[-limit:]))


class FakeGhCli:
    def __init__(self) -> None:
        self.commands: list[str] = []

    def execute(self, command: str) -> tuple[int, str]:
        self.commands.append(command)
        return 0, f"simulated output for {command}"


class EngineHarness:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, ctx: FakeContext) -> None:
        self.ctx = ctx
        self.project: dict[str, object] = {
            "project_name": "sample-app",
            "idea": "sample idea",
            "files": [
                ("README.md", "Draft readme", "Write readme"),
                ("src/one.py", "Build one", "Write one"),
                ("src/two.py", "Build two", "Write two"),
            ],
        }
        self.default_write = ["class Service:", "    def run(self):", "        return 1"]
        self.writes: dict[str, list[list[str]]] = {}
        self._writes_for: dict[str, int] = {}
        self.write_calls: list[dict[str, object]] = []
        self.on_write: Callable[[int, str], None] | None = None
        self.default_review: dict[str, object] = {
            "approved": True,
            "feedback": "LGTM",
            "coder_reply": "Thanks!",
        }
        self.reviews: dict[str, list[dict[str, object]]] = {}
        self._reviews_for: dict[str, int] = {}
        self.review_calls: list[dict[str, object]] = []
        self.fetch_docs = ""
        self.fetch_calls: list[tuple[str, str]] = []
        self.terminal_commands: list[str] = []
        self.history_calls = 0
        self.diff_calls: list[tuple[str, int, int]] = []
        self.scaffold_calls = 0
        self.on_scaffold: Callable[[], None] | None = None
        self.micro_break_calls = 0
        self.browser_built = 0
        self.fallback_browser = FakeBrowser(enabled=False)
        self.repo = FakeRepo()
        self.gh = FakeGhCli()
        self._apply(monkeypatch)

    def _apply(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(ai_engine, "init_models_auto", _noop_init)
        monkeypatch.setattr(ai_engine, "generate_project_blueprint", lambda: self.project)
        monkeypatch.setattr(ai_engine, "write_file_stream", self._write_file_stream)
        monkeypatch.setattr(ai_engine, "review_code_with_reviewer_role", self._review)
        monkeypatch.setattr(ai_engine, "run_fake_terminal_scaffold", self._scaffold)
        monkeypatch.setattr(ai_engine, "show_fake_git_history_in_terminal", self._history)
        monkeypatch.setattr(ai_engine, "show_fake_git_diff_in_terminal", self._diff)
        monkeypatch.setattr(ai_engine, "type_terminal_command", self._type_terminal)
        monkeypatch.setattr(ai_engine, "fetch_context7_docs", self._fetch)
        monkeypatch.setattr(ai_engine, "FakeGitRepo", lambda: self.repo)
        monkeypatch.setattr(ai_engine, "FakeGHCLI", lambda: self.gh)
        monkeypatch.setattr(ai_engine, "BrowserLookup", self._make_browser)
        monkeypatch.setattr(ai_engine, "_maybe_take_micro_break", self._micro_break)

    def _write_file_stream(  # noqa: PLR0913 - mirrors the write_file_stream signature
        self,
        _studio: object,
        filepath: str,
        sys_prompt: str,
        full_prompt: str,
        *,
        is_markdown: bool,
        mid_file_ping: object,
        sfx: object,
        vtuber: object,
        stop_event: object,
    ) -> list[str]:
        _ = (sfx, vtuber, stop_event)
        self.write_calls.append(
            {
                "filepath": filepath,
                "sys_prompt": sys_prompt,
                "full_prompt": full_prompt,
                "is_markdown": is_markdown,
                "mid_file_ping": mid_file_ping,
            },
        )
        number = len(self.write_calls)
        if self.on_write is not None:
            self.on_write(number, filepath)
        idx = self._writes_for.get(filepath, 0)
        self._writes_for[filepath] = idx + 1
        outputs = self.writes.get(filepath)
        if outputs is not None and idx < len(outputs):
            return list(outputs[idx])
        if filepath.endswith(".py"):
            return list(self.default_write)
        return ["# Sample Project", "Body"]

    def _review(
        self,
        filepath: str,
        code_text: str,
        _git_repo: object,
        *,
        allow_revision: bool,
    ) -> dict[str, object]:
        idx = self._reviews_for.get(filepath, 0)
        self._reviews_for[filepath] = idx + 1
        responses = self.reviews.get(filepath)
        if responses is not None and idx < len(responses):
            result = dict(responses[idx])
        else:
            result = dict(self.default_review)
        self.review_calls.append(
            {
                "filepath": filepath,
                "code_text": code_text,
                "allow_revision": allow_revision,
                "result": result,
            },
        )
        return result

    def _scaffold(self, *_args: object) -> None:
        self.scaffold_calls += 1
        if self.on_scaffold is not None:
            self.on_scaffold()

    def _history(self, *_args: object) -> None:
        self.history_calls += 1

    def _diff(
        self,
        _studio: object,
        _proj_name: str,
        filepath: str,
        old_count: int,
        new_count: int,
        _sfx: object,
        _stop_event: object,
    ) -> None:
        self.diff_calls.append((filepath, old_count, new_count))

    def _type_terminal(
        self,
        _studio: object,
        _proj_name: str,
        cmd: str,
        _sfx: object,
        _stop_event: object,
    ) -> None:
        self.terminal_commands.append(cmd)

    def _fetch(self, target_lib: str, idea: str) -> str:
        self.fetch_calls.append((target_lib, idea))
        return self.fetch_docs

    def _make_browser(self) -> FakeBrowser:
        self.browser_built += 1
        return self.fallback_browser

    def _micro_break(self, *_args: object) -> None:
        self.micro_break_calls += 1


def _run_stream(harness: EngineHarness) -> None:
    ai_engine.stream_ai_coding(cast("WorkerContext", harness.ctx))


def _make_harness(
    monkeypatch: pytest.MonkeyPatch,
    stop_event: FakeStopEvent | None = None,
) -> EngineHarness:
    return EngineHarness(monkeypatch, FakeContext(stop_event))


def _standard_harness(
    monkeypatch: pytest.MonkeyPatch,
    stop_event: FakeStopEvent | None = None,
) -> EngineHarness:
    harness = _make_harness(monkeypatch, stop_event)
    harness.reviews["src/two.py"] = [
        {
            "approved": False,
            "feedback": "Add validation",
            "coder_reply": "Patching now",
        },
    ]
    harness.writes["src/two.py"] = [
        ["def two():", "    return 1"],
        ["def two():", "    try:", "        pass"],
    ]
    return harness


def _run_micro_break(
    studio: FakeStudio,
    clock: FakeClock,
    vtuber: FakeVtuber,
    stop_event: FakeStopEvent,
) -> None:
    ai_engine._maybe_take_micro_break(
        cast("AICodingASMRStudio", studio),
        cast("VirtualClock", clock),
        cast("VTubeStudioBridge", vtuber),
        cast("threading.Event", stop_event),
    )


@pytest.mark.parametrize(
    ("hour", "randoms", "expected_state", "expected_wait"),
    [
        (12, [0.9], None, None),
        (12, [0.5], "COFFEE_BREAK", 2.2),
        (3, [0.5, 0.1], "SLEEPY", 2.4),
        (3, [0.5, 0.5], "COFFEE_BREAK", 2.2),
    ],
)
def test_maybe_take_micro_break_branches(
    monkeypatch: pytest.MonkeyPatch,
    hour: int,
    randoms: list[float],
    expected_state: str | None,
    expected_wait: float | None,
) -> None:
    studio = FakeStudio()
    clock = FakeClock(hour=hour)
    vtuber = FakeVtuber()
    stop_event = FakeStopEvent()
    values = iter(randoms)
    random_calls: list[float] = []
    choice_options: list[tuple[str, str, str, str, float]] = []

    def fake_random() -> float:
        value = next(values)
        random_calls.append(value)
        return value

    def fake_choice(
        options: tuple[tuple[str, str, str, str, float], ...],
    ) -> tuple[str, str, str, str, float]:
        choice_options.append(options[0])
        return options[0]

    monkeypatch.setattr(
        "dova.core.ai_engine.random",
        SimpleNamespace(random=fake_random, choice=fake_choice),
    )
    _run_micro_break(studio, clock, vtuber, stop_event)

    assert len(random_calls) == len(randoms)
    if expected_state is None:
        assert vtuber.states == []
        assert studio.badges == []
        assert studio.chat_msgs == []
        assert stop_event.wait_calls == []
        assert choice_options == []
    else:
        assert vtuber.states == [expected_state]
        assert len(studio.badges) == 1
        assert len(studio.chat_msgs) == 1
        assert studio.chat_msgs[0][3].strip()
        assert stop_event.wait_calls == [expected_wait]
        if expected_state == "SLEEPY":
            assert choice_options == []
        else:
            assert len(choice_options) == 1


def test_stream_happy_path_full_flow_with_bridges_and_memory(  # noqa: PLR0915 - end-to-end flow
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stop = FakeStopEvent(fail_on_wait=16)
    harness = _standard_harness(monkeypatch, stop)
    browser = cast("FakeBrowser", harness.ctx.services.browser_lookup)
    result = BrowserLookupResult(
        title="FastAPI docs",
        url="https://example.com/docs",
        snippet="Useful snippet",
    )
    browser.results_by_site = {"stackoverflow": [result]}
    browser.preview_text = "Preview excerpt"
    harness.fetch_docs = "context7 docs"

    _run_stream(harness)

    assert len(stop.wait_calls) == 16
    assert stop.wait_calls[-1] == 3.5
    assert stop.is_set()
    assert harness.scaffold_calls == 1
    assert harness.micro_break_calls == 0
    assert harness.fetch_calls == [("pydantic", "sample idea")]
    assert browser.search_calls == [("python pydantic sample idea", 2, False)]
    studio = harness.ctx.studio
    assert studio.browser_searches
    assert studio.browser_results == [
        ("python pydantic sample idea", [result], "Preview excerpt"),
    ]
    assert any("[browser:lookup] loaded 1 result(s)" in text for text, _ in studio.term_lines)
    assert any("[mcp:context7] supplemental docs ready" in text for text, _ in studio.term_lines)

    assert [call["filepath"] for call in harness.write_calls] == [
        "README.md",
        "src/one.py",
        "src/two.py",
        "src/two.py",
    ]
    readme_call = harness.write_calls[0]
    assert readme_call["mid_file_ping"] is None
    readme_prompt = str(readme_call["full_prompt"])
    assert "Primary browser reference" in readme_prompt
    assert "Excerpt:" in readme_prompt
    assert "Preview excerpt" in readme_prompt
    assert "Supplemental Context7 docs" not in readme_prompt
    one_call = harness.write_calls[1]
    one_prompt = str(one_call["full_prompt"])
    assert "Project context so far" in one_prompt
    assert "# Sample Project" in one_prompt
    assert "Supplemental Context7 docs" in one_prompt
    assert "context7 docs" in one_prompt
    assert "Primary browser reference" in one_prompt
    assert one_call["mid_file_ping"] is not None
    two_initial = harness.write_calls[2]
    assert "Project context so far" in str(two_initial["full_prompt"])
    assert "src/one.py" in str(two_initial["full_prompt"])
    revision_call = harness.write_calls[3]
    revision_prompt = str(revision_call["full_prompt"])
    assert "Your previous draft" in revision_prompt
    assert "Add validation" in revision_prompt
    assert revision_call["is_markdown"] is False

    assert [call["filepath"] for call in harness.review_calls] == [
        "src/one.py",
        "src/two.py",
    ]
    assert [call["allow_revision"] for call in harness.review_calls] == [False, True]
    assert harness.review_calls[1]["code_text"] == "def two():\n    return 1"
    assert harness.diff_calls == [("src/two.py", 2, 3)]
    assert harness.history_calls == 3
    assert harness.gh.commands
    assert any("repo create" in c for c in harness.gh.commands)
    assert any("issue create" in c for c in harness.gh.commands)
    assert any(cmd == "git push -u origin main" for cmd in harness.terminal_commands)
    assert studio.branches == [
        ("sample-app", "docs/README"),
        ("sample-app", "main"),
        ("sample-app", "feat/one"),
        ("sample-app", "main"),
        ("sample-app", "feat/two"),
        ("sample-app", "main"),
    ]
    assert len(harness.repo.commits) == 6
    assert [c["message"] for c in harness.repo.commits][:2] == [
        "docs(README): draft readme",
        "Merge branch 'docs/README' into main",
    ]

    chat_texts = [msg[3] for msg in studio.chat_msgs]
    joined_chat = "\n".join(chat_texts)
    assert "LGTM! LGTM ✓" in joined_chat
    assert "Add validation" in joined_chat
    assert "Patching now" in joined_chat
    assert "Diff looks clean! Approved to merge `feat/two` ✓" in joined_chat
    badge_texts = [badge[0] for badge in studio.badges]
    assert any("REVISING two.py" in text for text in badge_texts)
    assert any("VERIFYING two.py" in text for text in badge_texts)
    assert "● PROJECT PUSHED TO MAIN" in badge_texts
    assert "REVISING" in harness.ctx.services.vtuber.states
    assert "REVIEW_FAIL" in harness.ctx.services.vtuber.states
    assert "PUSHING" in harness.ctx.services.vtuber.states

    x_bridge = cast("FakeBridge", harness.ctx.bridges.x_bridge)
    github_bridge = cast("FakeBridge", harness.ctx.bridges.github_bridge)
    discord_bridge = cast("FakeBridge", harness.ctx.bridges.discord_bridge)
    obs_bridge = cast("FakeBridge", harness.ctx.bridges.obs_bridge)
    assert len(x_bridge.tweets) == 1
    assert "sample-app" in x_bridge.tweets[0]
    assert "sample idea" in x_bridge.tweets[0]
    assert len(github_bridge.issues) == 1
    issue_title, issue_body, labels = github_bridge.issues[0]
    assert "sample-app" in issue_title
    assert "README.md" in issue_body
    assert labels == ["sprint-log"]
    assert len(discord_bridge.messages) == 1
    assert "sample-app" in discord_bridge.messages[0]
    assert obs_bridge.states == ["THINKING", "SUCCESS"]

    latest_hash = str(harness.repo.commits[-1]["hash"])
    memory = cast("FakeMemory", harness.ctx.services.memory)
    assert memory.facts == {
        "sprint:sample-app": (f"{latest_hash} - sample idea", "sprint"),
    }
    assert memory.messages == [
        ("pair", "@Coder", f"Shipped sample-app ({latest_hash})"),
    ]


def test_stream_single_python_file_without_prior_commits_or_browser(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stop = FakeStopEvent(fail_on_wait=6)
    harness = _make_harness(monkeypatch, stop)
    harness.project = {
        "project_name": "sample-app",
        "idea": "solo idea",
        "files": [("src/solo.py", "Solo module", "Write solo")],
    }
    harness.ctx.services.browser_lookup = FakeBrowser(enabled=False)
    harness.fetch_docs = ""

    _run_stream(harness)

    assert len(stop.wait_calls) == 6
    assert stop.wait_calls[-1] == 3.5
    assert harness.ctx.studio.browser_clears == 1
    assert harness.write_calls[0]["mid_file_ping"] is None
    assert "Project context so far" not in str(harness.write_calls[0]["full_prompt"])
    assert harness.review_calls[0]["allow_revision"] is False
    terms = [text for text, _ in harness.ctx.studio.term_lines]
    assert any("disabled via BROWSER_LOOKUP_ENABLED=0" in text for text in terms)
    assert any("unavailable (offline or MCP error)" in text for text in terms)
    assert any("LGTM! LGTM ✓" in msg[3] for msg in harness.ctx.studio.chat_msgs)


@pytest.mark.parametrize("mode", ["preview_empty", "no_results"])
def test_stream_browser_enabled_variants(
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    stop = FakeStopEvent(fail_on_wait=6)
    harness = _make_harness(monkeypatch, stop)
    harness.project = {
        "project_name": "sample-app",
        "idea": "browser idea",
        "files": [("README.md", "Readme", "Write readme")],
    }
    browser = cast("FakeBrowser", harness.ctx.services.browser_lookup)
    if mode == "preview_empty":
        browser.results_by_site = {
            "python_docs": [
                BrowserLookupResult(
                    title="Docs",
                    url="https://docs.python.org/3/",
                    snippet="Snippet",
                ),
            ],
        }
        browser.preview_text = ""
    _run_stream(harness)

    assert len(stop.wait_calls) == 6
    assert len(browser.search_calls) == 1
    prompt = str(harness.write_calls[0]["full_prompt"])
    if mode == "preview_empty":
        assert len(browser.fetch_calls) == 1
        assert "Primary browser reference" in prompt
        assert "Excerpt:" not in prompt
        assert len(harness.ctx.studio.browser_results[0][1]) == 1
        assert any("loaded 1 result(s)" in text for text, _ in harness.ctx.studio.term_lines)
    else:
        assert browser.fetch_calls == []
        assert "Primary browser reference" not in prompt
        assert harness.ctx.studio.browser_results[0][1] == []
        assert any(
            "no results (offline or blocked)" in text for text, _ in harness.ctx.studio.term_lines
        )


def test_stream_browser_none_fallback_and_all_bridges_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stop = FakeStopEvent(fail_on_wait=5)
    harness = _make_harness(monkeypatch, stop)
    harness.project = {
        "project_name": "sample-app",
        "idea": "fallback idea",
        "files": [("README.md", "Readme", "Write readme")],
    }
    harness.ctx.services.browser_lookup = None
    harness.fallback_browser = FakeBrowser(enabled=False)
    harness.ctx.bridges.x_bridge = None
    harness.ctx.bridges.github_bridge = None
    harness.ctx.bridges.discord_bridge = None
    harness.ctx.bridges.obs_bridge = None
    harness.ctx.services.memory = None

    _run_stream(harness)

    assert harness.browser_built == 1
    assert len(stop.wait_calls) == 5
    assert harness.ctx.studio.browser_clears == 1
    assert any("PROJECT PUSHED TO MAIN" in badge[0] for badge in harness.ctx.studio.badges)


def test_stream_bridges_present_but_not_postable_and_memory_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stop = FakeStopEvent(fail_on_wait=5)
    harness = _make_harness(monkeypatch, stop)
    harness.project = {
        "project_name": "sample-app",
        "idea": "quiet idea",
        "files": [("README.md", "Readme", "Write readme")],
    }
    harness.ctx.services.browser_lookup = FakeBrowser(enabled=False)
    x_bridge = FakeBridge(can_post=False)
    github_bridge = FakeBridge(can_post=False)
    discord_bridge = FakeBridge(can_post=False)
    obs_bridge = FakeBridge(can_post=False)
    harness.ctx.bridges.x_bridge = x_bridge
    harness.ctx.bridges.github_bridge = github_bridge
    harness.ctx.bridges.discord_bridge = discord_bridge
    harness.ctx.bridges.obs_bridge = obs_bridge
    harness.ctx.services.memory = None

    _run_stream(harness)

    assert len(stop.wait_calls) == 5
    assert x_bridge.tweets == []
    assert github_bridge.issues == []
    assert discord_bridge.messages == []
    assert obs_bridge.states == ["THINKING", "SUCCESS"]


@pytest.mark.parametrize(
    ("project_name", "expected_lib"),
    [
        ("my-api", "fastapi"),
        ("my-sqlite", "aiosqlite"),
        ("sample-app", "pydantic"),
    ],
)
def test_stream_picks_target_library_for_mcp(
    monkeypatch: pytest.MonkeyPatch,
    project_name: str,
    expected_lib: str,
) -> None:
    stop = FakeStopEvent(fail_on_wait=5)
    harness = _make_harness(monkeypatch, stop)
    harness.project = {
        "project_name": project_name,
        "idea": "library idea",
        "files": [("README.md", "Readme", "Write readme")],
    }
    harness.ctx.services.browser_lookup = FakeBrowser(enabled=False)
    harness.fetch_docs = "library docs"

    _run_stream(harness)

    assert harness.fetch_calls == [(expected_lib, "library idea")]
    assert any("supplemental docs ready" in text for text, _ in harness.ctx.studio.term_lines)


def test_stream_mcp_unavailable_branch(monkeypatch: pytest.MonkeyPatch) -> None:
    stop = FakeStopEvent(fail_on_wait=5)
    harness = _make_harness(monkeypatch, stop)
    harness.project = {
        "project_name": "sample-app",
        "idea": "offline idea",
        "files": [("README.md", "Readme", "Write readme")],
    }
    harness.ctx.services.browser_lookup = FakeBrowser(enabled=False)
    harness.fetch_docs = ""

    _run_stream(harness)

    assert any("using browser knowledge only" in text for text, _ in harness.ctx.studio.term_lines)
    assert "Supplemental Context7 docs" not in str(
        harness.write_calls[0]["full_prompt"],
    )


def test_stream_empty_written_lines_and_empty_summaries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stop = FakeStopEvent(fail_on_wait=10)
    harness = _make_harness(monkeypatch, stop)
    harness.project = {
        "project_name": "sample-app",
        "idea": "empty idea",
        "files": [
            ("README.md", "Readme", "Write readme"),
            ("src/empty.py", "Empty", "Write empty"),
            ("src/plain.py", "Plain", "Write plain"),
        ],
    }
    harness.ctx.services.browser_lookup = FakeBrowser(enabled=False)
    harness.writes = {
        "README.md": [["plain text without headings"]],
        "src/empty.py": [[]],
        "src/plain.py": [["x = 1"]],
    }

    _run_stream(harness)

    assert len(stop.wait_calls) == 10
    assert [call["filepath"] for call in harness.review_calls] == ["src/plain.py"]
    assert harness.review_calls[0]["allow_revision"] is True
    assert harness.history_calls == 2
    all_prompts = "\n".join(str(call["full_prompt"]) for call in harness.write_calls)
    assert "Project context so far" not in all_prompts
    assert "src/plain.py" in harness.ctx.studio.files


@pytest.mark.parametrize(
    ("wait_number", "expected_timeout"),
    [
        (1, 0.8),
        (2, 0.8),
        (3, 0.5),
        (4, 0.4),
        (5, 1.2),
        (6, 0.4),
        (7, 0.6),
        (8, 1.2),
        (9, 0.4),
        (10, 0.6),
        (11, 1.3),
        (12, 0.4),
        (13, 0.4),
        (14, 0.7),
        (15, 1.2),
        (16, 3.5),
    ],
)
def test_stream_returns_when_wait_interrupted(
    monkeypatch: pytest.MonkeyPatch,
    wait_number: int,
    expected_timeout: float,
) -> None:
    stop = FakeStopEvent(fail_on_wait=wait_number)
    harness = _standard_harness(monkeypatch, stop)

    _run_stream(harness)

    assert len(stop.wait_calls) == wait_number
    assert stop.wait_calls[-1] == expected_timeout
    assert stop.is_set()
    assert harness.micro_break_calls == 0


def test_stream_skips_loop_when_already_stopped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stop = FakeStopEvent()
    stop.set()
    harness = _make_harness(monkeypatch, stop)

    _run_stream(harness)

    assert stop.wait_calls == []
    assert harness.scaffold_calls == 0
    assert harness.write_calls == []
    assert harness.gh.commands == []


def test_stream_returns_when_stopped_after_scaffold(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stop = FakeStopEvent()
    harness = _standard_harness(monkeypatch, stop)
    harness.on_scaffold = stop.set

    _run_stream(harness)

    assert harness.scaffold_calls == 1
    assert stop.wait_calls == []
    assert harness.write_calls == []
    assert harness.gh.commands == []


def test_stream_returns_at_top_of_file_loop_when_stopped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stop = FakeStopEvent(set_on_wait=5)
    harness = _standard_harness(monkeypatch, stop)

    _run_stream(harness)

    assert len(stop.wait_calls) == 5
    assert stop.wait_calls[-1] == 1.2
    assert [call["filepath"] for call in harness.write_calls] == ["README.md"]
    assert harness.review_calls == []


def test_stream_returns_after_write_when_stopped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stop = FakeStopEvent()
    harness = _standard_harness(monkeypatch, stop)

    def stop_on_write(_number: int, _filepath: str) -> None:
        stop.set()

    harness.on_write = stop_on_write

    _run_stream(harness)

    assert len(stop.wait_calls) == 4
    assert stop.wait_calls[-1] == 0.4
    assert [call["filepath"] for call in harness.write_calls] == ["README.md"]
    assert harness.review_calls == []


def test_stream_returns_after_revision_write_when_stopped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stop = FakeStopEvent()
    harness = _standard_harness(monkeypatch, stop)

    def stop_on_revision_write(number: int, _filepath: str) -> None:
        if number == 4:
            stop.set()

    harness.on_write = stop_on_revision_write

    _run_stream(harness)

    assert len(stop.wait_calls) == 13
    assert stop.wait_calls[-1] == 0.4
    assert len(harness.write_calls) == 4
    assert harness.diff_calls == []
    assert harness.history_calls == 2


def test_stream_exception_with_stop_event_set_breaks_immediately(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stop = FakeStopEvent()
    harness = _make_harness(monkeypatch, stop)

    def failing_blueprint() -> dict[str, object]:
        stop.set()
        msg = "boom"
        raise RuntimeError(msg)

    monkeypatch.setattr(ai_engine, "generate_project_blueprint", failing_blueprint)
    monkeypatch.setattr(llm_engine, "code_llm", object())

    _run_stream(harness)

    assert stop.wait_calls == []
    terms = [text for text, _ in harness.ctx.studio.term_lines]
    assert not any("code_llm unavailable" in text for text in terms)
    assert not any("llama_cpp hiccup" in text for text in terms)


def test_stream_exception_without_llm_logs_and_breaks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stop = FakeStopEvent()
    harness = _make_harness(monkeypatch, stop)

    def failing_blueprint() -> dict[str, object]:
        msg = "llm missing"
        raise RuntimeError(msg)

    monkeypatch.setattr(ai_engine, "generate_project_blueprint", failing_blueprint)
    monkeypatch.setattr(llm_engine, "code_llm", None)

    _run_stream(harness)

    assert stop.wait_calls == []
    terms = [text for text, _ in harness.ctx.studio.term_lines]
    assert any("code_llm unavailable (llm missing)" in text for text in terms)


def test_stream_exception_with_llm_warns_and_waits_then_breaks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stop = FakeStopEvent(fail_on_wait=1)
    harness = _make_harness(monkeypatch, stop)

    def failing_blueprint() -> dict[str, object]:
        msg = "hiccup"
        raise RuntimeError(msg)

    monkeypatch.setattr(ai_engine, "generate_project_blueprint", failing_blueprint)
    monkeypatch.setattr(llm_engine, "code_llm", object())

    _run_stream(harness)

    assert stop.wait_calls == [3.0]
    assert harness.ctx.services.vtuber.states[-1] == "IDLE"
    terms = [text for text, _ in harness.ctx.studio.term_lines]
    assert any("llama_cpp hiccup (hiccup)" in text for text in terms)


def test_stream_exception_recovers_on_next_sprint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stop = FakeStopEvent(fail_on_wait=6)
    harness = _make_harness(monkeypatch, stop)
    harness.project = {
        "project_name": "sample-app",
        "idea": "recovery idea",
        "files": [("README.md", "Readme", "Write readme")],
    }
    harness.ctx.services.browser_lookup = FakeBrowser(enabled=False)
    attempts: list[int] = []

    def flaky_blueprint() -> dict[str, object]:
        attempts.append(1)
        if len(attempts) == 1:
            msg = "first sprint boom"
            raise RuntimeError(msg)
        return harness.project

    monkeypatch.setattr(ai_engine, "generate_project_blueprint", flaky_blueprint)
    monkeypatch.setattr(llm_engine, "code_llm", object())

    _run_stream(harness)

    assert len(attempts) == 2
    assert stop.wait_calls == [3.0, 0.8, 0.5, 0.4, 1.2, 3.5]
    assert harness.ctx.services.vtuber.states[:2] == ["THINKING", "IDLE"]
    assert len(harness.write_calls) == 1


def test_stream_continues_multiple_sprints_and_takes_micro_break(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stop = FakeStopEvent(fail_on_wait=10)
    harness = _make_harness(monkeypatch, stop)
    harness.project = {
        "project_name": "sample-app",
        "idea": "multi sprint idea",
        "files": [("README.md", "Readme", "Write readme")],
    }
    harness.ctx.services.browser_lookup = FakeBrowser(enabled=False)

    _run_stream(harness)

    assert len(stop.wait_calls) == 10
    assert stop.wait_calls[4] == 3.5
    assert stop.wait_calls[9] == 3.5
    assert harness.micro_break_calls == 1
    assert harness.scaffold_calls == 2
    assert harness.fetch_calls == [("pydantic", "multi sprint idea")] * 2
    assert harness.history_calls == 2
    assert harness.ctx.studio.pair_clears == 2
    assert len(harness.ctx.studio.projects) == 4
    assert len(harness.repo.commits) == 2


class FakePortAudioError(Exception):
    pass


class FakeOutputStream:
    def __init__(self, **kwargs: object) -> None:
        self.kwargs = kwargs
        self.started = False
        self.stopped = False
        self.closed = False
        self.fail_stop = False
        self.fail_close = False
        self.start_error: Exception | None = None

    def start(self) -> None:
        if self.start_error is not None:
            raise self.start_error
        self.started = True

    def stop(self) -> None:
        if self.fail_stop:
            msg = "stop failed"
            raise RuntimeError(msg)
        self.stopped = True

    def close(self) -> None:
        if self.fail_close:
            msg = "close failed"
            raise RuntimeError(msg)
        self.closed = True


class FakeSoundDevice:
    PortAudioError = FakePortAudioError

    def __init__(self) -> None:
        self.check_calls: list[dict[str, object]] = []
        self.check_error: Exception | None = None
        self.device_info: dict[str, object] = {
            "default_samplerate": 44100,
            "max_output_channels": 2,
        }
        self.query_calls: list[str | None] = []
        self.streams: list[FakeOutputStream] = []

    def check_output_settings(self, **kwargs: object) -> None:
        self.check_calls.append(kwargs)
        if self.check_error is not None:
            raise self.check_error

    def query_devices(
        self,
        device: int | str | None = None,
        *,
        kind: str | None = None,
    ) -> dict[str, object]:
        assert device is None
        self.query_calls.append(kind)
        return self.device_info

    def OutputStream(self, **kwargs: object) -> FakeOutputStream:  # noqa: N802 - mirrors sounddevice API
        stream = FakeOutputStream(**kwargs)
        self.streams.append(stream)
        return stream


class FakeSoundFile:
    def __init__(
        self,
        data: NDArray[np.float32] | None = None,
        sr: int = 1000,
    ) -> None:
        self.data: NDArray[np.float32] = (
            np.ones((40, 1), dtype=np.float32) if data is None else data
        )
        self.sr = sr
        self.read_error: Exception | None = None
        self.read_calls: list[dict[str, object]] = []

    def read(
        self,
        file: object,
        *,
        dtype: str | None = None,
        always_2d: bool = False,
    ) -> tuple[NDArray[np.float32], int]:
        self.read_calls.append(
            {"file": file, "dtype": dtype, "always_2d": always_2d},
        )
        if self.read_error is not None:
            raise self.read_error
        return self.data, self.sr


@pytest.fixture
def fake_audio(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[FakeSoundDevice, FakeSoundFile]:
    sd = FakeSoundDevice()
    sf = FakeSoundFile()
    monkeypatch.setattr(ts, "np", np)
    monkeypatch.setattr(ts, "_sd", sd)
    monkeypatch.setattr(ts, "_sf", sf)
    return sd, sf


def _write_sound_config(
    tmp_path: Path,
    config: dict[str, object],
    name: str = "keys.json",
) -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(config), encoding="utf-8")
    return path


def _loaded_sound(
    tmp_path: Path,
    fake_audio: tuple[FakeSoundDevice, FakeSoundFile],
    *,
    definitions: dict[str, object] | None = None,
    data: NDArray[np.float32] | None = None,
    sr: int = 1000,
) -> AITypingSound:
    _sd, sf = fake_audio
    if data is not None:
        sf.data = data
    sf.sr = sr
    config: dict[str, object] = {"definitions": definitions or {}}
    path = _write_sound_config(tmp_path, config)
    return AITypingSound(str(path))


def _callback_frames(
    sound: AITypingSound,
    frames: int,
    *,
    fill: float = 0.0,
) -> NDArray[np.float32]:
    outdata = np.full(frames, fill, dtype=np.float32)
    sound._callback(outdata, frames, None, None)
    return outdata


def _play_sound(
    tmp_path: Path,
    fake_audio: tuple[FakeSoundDevice, FakeSoundFile],
) -> AITypingSound:
    data = np.arange(40, dtype=np.float32).reshape(40, 1)
    return _loaded_sound(
        tmp_path,
        fake_audio,
        definitions={
            "KeyA": {"timing": [[0, 10], [10, 20]]},
            "KeyB": {"timing": [[20, 30]]},
            "ShiftLeft": {"timing": [[30, 40]]},
        },
        data=data,
        sr=1000,
    )


def _drain_queue(sound: AITypingSound) -> list[tuple[NDArray[np.float32], int]]:
    items: list[tuple[NDArray[np.float32], int]] = []
    while not sound.cmd_queue.empty():
        items.append(sound.cmd_queue.get_nowait())
    return items


def test_optional_module_returns_imported_module(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = ModuleType("present_module")

    def fake_import(name: str) -> ModuleType:
        assert name == "present_module"
        return module

    monkeypatch.setattr(importlib, "import_module", fake_import)
    assert ts._optional_module("present_module") is module


@pytest.mark.parametrize("error_cls", [ImportError, OSError])
def test_optional_module_returns_none_and_warns_on_import_error(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    error_cls: type[Exception],
) -> None:
    def fake_import(name: str) -> ModuleType:
        msg = f"cannot load {name}"
        raise error_cls(msg)

    monkeypatch.setattr(importlib, "import_module", fake_import)
    caplog.set_level(logging.WARNING, logger="dova.core.ai_typing_sound")
    assert ts._optional_module("missing_module") is None
    assert "optional dependency missing_module unavailable" in caplog.text


@pytest.mark.parametrize("missing", ["np", "_sd", "_sf"])
def test_load_missing_dependency_warns_and_disables(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    fake_audio: tuple[FakeSoundDevice, FakeSoundFile],
    missing: str,
) -> None:
    _ = fake_audio
    monkeypatch.setattr(ts, missing, None)
    caplog.set_level(logging.WARNING, logger="dova.core.ai_typing_sound")
    sound = AITypingSound(str(tmp_path / "missing.json"))
    assert sound.stream is None
    assert sound.key_slices == {}
    assert sound.fallback_list == ()
    assert "missing audio dependency" in caplog.text


def test_load_explicit_wav_path_and_definitions(
    tmp_path: Path,
    fake_audio: tuple[FakeSoundDevice, FakeSoundFile],
) -> None:
    sd, sf = fake_audio
    data = np.arange(120, dtype=np.float32).reshape(60, 2)
    sf.data = data
    sf.sr = 1000
    path = _write_sound_config(
        tmp_path,
        {
            "audio_file": "ignored.wav",
            "definitions": {
                "KeyA": {"timing": [[0, 10], [10, 20]]},
                "KeyB": {"timing": [[20, 30]]},
                "Empty": {"timing": []},
                "Zero": {"timing": [[0, 0]]},
                "OutOfRange": {"timing": [[500, 600]]},
            },
        },
    )
    sound = AITypingSound(str(path), wav_path="custom_sound.wav")

    assert sf.read_calls[0] == {
        "file": "custom_sound.wav",
        "dtype": "float32",
        "always_2d": True,
    }
    assert sd.check_calls == [
        {"samplerate": 1000, "channels": 2, "dtype": "float32"},
    ]
    assert sound.sample_rate == 1000
    assert set(sound.key_slices) == {"KeyA", "KeyB"}
    assert len(sound.key_slices["KeyA"]) == 2
    assert sound.key_slices["KeyA"][0].shape == (10, 2)
    assert sound.key_slices["KeyA"][1].shape == (10, 2)
    assert sound.key_slices["KeyB"][0].shape == (10, 2)
    assert sound.fallback_list is sound.key_slices["KeyA"]
    assert len(sd.streams) == 1
    stream = sd.streams[0]
    assert stream.started is True
    assert stream.kwargs["samplerate"] == 1000
    assert stream.kwargs["channels"] == 2
    assert stream.kwargs["dtype"] == "float32"
    assert callable(stream.kwargs["callback"])


@pytest.mark.parametrize(
    ("config_extra", "expected_name"),
    [
        ({"audio_file": "from_audio_file.wav"}, "from_audio_file.wav"),
        ({"sound": "from_sound.wav"}, "from_sound.wav"),
        ({"audio_file": "", "sound": "from_blank_sound.wav"}, "from_blank_sound.wav"),
        ({}, "concatenated_audio.wav"),
    ],
)
def test_load_implicit_wav_path_variants(
    tmp_path: Path,
    fake_audio: tuple[FakeSoundDevice, FakeSoundFile],
    config_extra: dict[str, object],
    expected_name: str,
) -> None:
    _, sf = fake_audio
    config: dict[str, object] = {"definitions": {}, **config_extra}
    path = _write_sound_config(tmp_path, config)
    AITypingSound(str(path))
    expected = str(path.absolute().parent / expected_name)
    assert sf.read_calls[0]["file"] == expected


def test_load_fallback_without_keya_uses_all_clips(
    tmp_path: Path,
    fake_audio: tuple[FakeSoundDevice, FakeSoundFile],
) -> None:
    data = np.arange(60, dtype=np.float32).reshape(60, 1)
    sound = _loaded_sound(
        tmp_path,
        fake_audio,
        definitions={
            "KeyB": {"timing": [[0, 10], [10, 20]]},
            "KeyC": {"timing": [[20, 30]]},
        },
        data=data,
    )
    assert set(sound.key_slices) == {"KeyB", "KeyC"}
    assert len(sound.fallback_list) == 3
    assert sound.fallback_list[0] is sound.key_slices["KeyB"][0]
    assert sound.fallback_list[1] is sound.key_slices["KeyB"][1]
    assert sound.fallback_list[2] is sound.key_slices["KeyC"][0]


@pytest.mark.parametrize("error_cls", [FakePortAudioError, ValueError])
@pytest.mark.parametrize(
    ("max_output_channels", "expected_channels"),
    [(2, 2), (0, 1)],
)
def test_load_resamples_and_truncates_channels_when_settings_fail(
    tmp_path: Path,
    fake_audio: tuple[FakeSoundDevice, FakeSoundFile],
    error_cls: type[Exception],
    max_output_channels: int,
    expected_channels: int,
) -> None:
    sd, _ = fake_audio
    sd.check_error = error_cls("unsupported settings")
    sd.device_info = {
        "default_samplerate": 500,
        "max_output_channels": max_output_channels,
    }
    data = np.arange(400, dtype=np.float32).reshape(100, 4)
    sound = _loaded_sound(
        tmp_path,
        fake_audio,
        definitions={"KeyA": {"timing": [[0, 100]]}},
        data=data,
        sr=1000,
    )

    assert sd.query_calls == ["output"]
    assert sound.sample_rate == 500
    clip = sound.key_slices["KeyA"][0]
    assert clip.shape == (50, expected_channels)
    stream = sd.streams[0]
    assert stream.started is True
    assert stream.kwargs["samplerate"] == 500
    assert stream.kwargs["channels"] == expected_channels


def test_load_generic_exception_clears_previous_state(
    tmp_path: Path,
    fake_audio: tuple[FakeSoundDevice, FakeSoundFile],
    caplog: pytest.LogCaptureFixture,
) -> None:
    _, sf = fake_audio
    data = np.arange(60, dtype=np.float32).reshape(60, 1)
    sound = _loaded_sound(
        tmp_path,
        fake_audio,
        definitions={"KeyA": {"timing": [[0, 10]]}},
        data=data,
    )
    assert sound.stream is not None
    sf.read_error = RuntimeError("boom")
    caplog.set_level(logging.WARNING, logger="dova.core.ai_typing_sound")
    sound._load(str(tmp_path / "keys.json"))

    assert sound.stream is None
    assert sound.key_slices == {}
    assert sound.fallback_list == ()
    assert "keyboard ASMR disabled (RuntimeError: boom)" in caplog.text


@pytest.mark.parametrize("kind", ["bad_json", "missing_file"])
def test_init_with_bad_config_file_disables_audio(
    tmp_path: Path,
    fake_audio: tuple[FakeSoundDevice, FakeSoundFile],
    caplog: pytest.LogCaptureFixture,
    kind: str,
) -> None:
    _ = fake_audio
    path = tmp_path / "bad.json"
    if kind == "bad_json":
        path.write_text("{not valid json", encoding="utf-8")
    caplog.set_level(logging.WARNING, logger="dova.core.ai_typing_sound")
    sound = AITypingSound(str(path))
    assert sound.stream is None
    assert sound.key_slices == {}
    assert sound.fallback_list == ()
    assert "keyboard ASMR disabled" in caplog.text


def test_callback_queues_clips_wraps_slots_and_clips_output(
    tmp_path: Path,
    fake_audio: tuple[FakeSoundDevice, FakeSoundFile],
) -> None:
    sound = _loaded_sound(tmp_path, fake_audio)
    sound.volume = 1.0
    sound.next_slot = 15
    clip_a = np.array([0.5, 0.5], dtype=np.float32)
    clip_b = np.array([2.0, -3.0], dtype=np.float32)
    sound.cmd_queue.put_nowait((clip_a, 0))
    sound.cmd_queue.put_nowait((clip_b, 1))
    outdata = np.ones(4, dtype=np.float32)

    sound._callback(outdata, 4, None, None)

    assert sound.next_slot == 1
    assert all(voice is None for voice in sound.voices)
    assert sound.cmd_queue.empty()
    np.testing.assert_allclose(
        outdata,
        np.array([0.5, 1.0, -1.0, 0.0], dtype=np.float32),
    )


def test_callback_delays_larger_than_frames_and_expired_voices(
    tmp_path: Path,
    fake_audio: tuple[FakeSoundDevice, FakeSoundFile],
) -> None:
    sound = _loaded_sound(tmp_path, fake_audio)
    sound.volume = 1.0
    delayed = np.full(2, 0.5, dtype=np.float32)
    sound.voices[0] = delayed
    sound.positions[0] = -10
    expired = np.full(2, 0.7, dtype=np.float32)
    sound.voices[1] = expired
    sound.positions[1] = 2

    outdata = _callback_frames(sound, 4, fill=1.0)

    np.testing.assert_array_equal(outdata, np.zeros(4, dtype=np.float32))
    assert sound.positions[0] == -6
    assert sound.voices[0] is delayed
    assert sound.voices[1] is None

    outdata2 = _callback_frames(sound, 6, fill=1.0)
    np.testing.assert_array_equal(outdata2, np.zeros(6, dtype=np.float32))
    assert sound.positions[0] == 0
    assert sound.voices[0] is delayed

    outdata3 = _callback_frames(sound, 2)
    np.testing.assert_allclose(
        outdata3,
        np.array([0.5, 0.5], dtype=np.float32),
    )
    assert sound.voices[0] is None


def test_callback_partial_clip_advances_then_completes(
    tmp_path: Path,
    fake_audio: tuple[FakeSoundDevice, FakeSoundFile],
) -> None:
    sound = _loaded_sound(tmp_path, fake_audio)
    sound.volume = 1.0
    clip = np.array([0.1, 0.2, 0.3, 0.4, 0.5], dtype=np.float32)
    sound.voices[3] = clip
    sound.positions[3] = 2

    outdata = _callback_frames(sound, 2)

    np.testing.assert_allclose(
        outdata,
        np.array([0.3, 0.4], dtype=np.float32),
    )
    assert sound.voices[3] is clip
    assert sound.positions[3] == 4

    outdata2 = _callback_frames(sound, 2)
    np.testing.assert_allclose(
        outdata2,
        np.array([0.5, 0.0], dtype=np.float32),
    )
    assert sound.voices[3] is None


def test_callback_empty_queue_and_queue_empty_exception(
    tmp_path: Path,
    fake_audio: tuple[FakeSoundDevice, FakeSoundFile],
) -> None:
    sound = _loaded_sound(tmp_path, fake_audio)
    outdata = _callback_frames(sound, 3, fill=1.0)
    np.testing.assert_array_equal(outdata, np.zeros(3, dtype=np.float32))

    class EmptyThenRaiseQueue:
        def empty(self) -> bool:
            return False

        def get_nowait(self) -> tuple[NDArray[np.float32], int]:
            raise queue.Empty

    sound.cmd_queue = cast(
        "queue.SimpleQueue[tuple[NDArray[np.float32], int]]",
        EmptyThenRaiseQueue(),
    )
    outdata2 = _callback_frames(sound, 3, fill=1.0)
    np.testing.assert_array_equal(outdata2, np.zeros(3, dtype=np.float32))


@pytest.mark.parametrize("case", ["empty", "volume", "fallback", "stream"])
def test_play_char_early_returns(
    tmp_path: Path,
    fake_audio: tuple[FakeSoundDevice, FakeSoundFile],
    case: str,
) -> None:
    sound = _play_sound(tmp_path, fake_audio)
    char = "a"
    if case == "empty":
        char = ""
    elif case == "volume":
        sound.volume = AITypingSound.MIN_AUDIBLE_VOLUME
    elif case == "fallback":
        sound.fallback_list = ()
    else:
        sound.stream = None
    sound.play_char(char)
    assert sound.cmd_queue.empty()


def test_play_char_single_clip_does_not_random_choose(
    tmp_path: Path,
    fake_audio: tuple[FakeSoundDevice, FakeSoundFile],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sound = _play_sound(tmp_path, fake_audio)

    def fail_choice(options: tuple[NDArray[np.float32], ...]) -> NDArray[np.float32]:
        msg = f"choice should not be called: {len(options)}"
        raise AssertionError(msg)

    monkeypatch.setattr(
        "dova.core.ai_typing_sound.random",
        SimpleNamespace(choice=fail_choice),
    )
    sound.play_char("b")
    items = _drain_queue(sound)
    assert len(items) == 1
    clip, delay = items[0]
    assert delay == 0
    assert clip is sound.key_slices["KeyB"][0]


def test_play_char_multiple_and_fallback_clip_choices(
    tmp_path: Path,
    fake_audio: tuple[FakeSoundDevice, FakeSoundFile],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sound = _play_sound(tmp_path, fake_audio)
    choice_calls: list[int] = []

    def pick_last(options: tuple[NDArray[np.float32], ...]) -> NDArray[np.float32]:
        choice_calls.append(len(options))
        return options[-1]

    monkeypatch.setattr(
        "dova.core.ai_typing_sound.random",
        SimpleNamespace(choice=pick_last),
    )
    sound.play_char("a")
    items = _drain_queue(sound)
    assert len(items) == 1
    clip, delay = items[0]
    assert delay == 0
    assert clip is sound.key_slices["KeyA"][-1]
    assert choice_calls == [2]

    sound.play_char("z")
    items = _drain_queue(sound)
    assert len(items) == 1
    clip, delay = items[0]
    assert delay == 0
    assert clip is sound.key_slices["KeyA"][-1]
    assert choice_calls == [2, 2]

    unknown = chr(0x2603)
    sound.play_char(unknown)
    items = _drain_queue(sound)
    assert len(items) == 1
    clip, delay = items[0]
    assert delay == 0
    assert clip is sound.key_slices["KeyA"][-1]
    assert choice_calls == [2, 2, 2]


def test_play_char_shift_delays_and_optional_shift_clips(
    tmp_path: Path,
    fake_audio: tuple[FakeSoundDevice, FakeSoundFile],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sound = _play_sound(tmp_path, fake_audio)
    expected_delay = int(0.025 * 1000)

    def pick_first(options: tuple[NDArray[np.float32], ...]) -> NDArray[np.float32]:
        return options[0]

    monkeypatch.setattr(
        "dova.core.ai_typing_sound.random",
        SimpleNamespace(choice=pick_first),
    )
    sound.play_char("A")
    items = _drain_queue(sound)
    assert len(items) == 2
    assert items[0][1] == 0
    assert items[0][0] is sound.key_slices["ShiftLeft"][0]
    assert items[1][1] == expected_delay
    assert items[1][0] is sound.key_slices["KeyA"][0]

    sound.play_char("!")
    items = _drain_queue(sound)
    assert len(items) == 2
    assert items[0][1] == 0
    assert items[0][0] is sound.key_slices["ShiftLeft"][0]
    assert items[1][1] == expected_delay
    assert items[1][0] is sound.key_slices["KeyA"][0]

    sound.key_slices.pop("ShiftLeft")
    sound.play_char("A")
    items = _drain_queue(sound)
    assert len(items) == 1
    assert items[0][1] == expected_delay
    assert items[0][0] is sound.key_slices["KeyA"][0]

    sound.play_char("!")
    items = _drain_queue(sound)
    assert len(items) == 1
    assert items[0][1] == expected_delay
    assert items[0][0] is sound.key_slices["KeyA"][0]


def test_close_when_stream_is_none(
    tmp_path: Path,
    fake_audio: tuple[FakeSoundDevice, FakeSoundFile],
) -> None:
    sound = _loaded_sound(tmp_path, fake_audio)
    sound.stream = None
    sound.close()
    assert sound.stream is None


def test_close_stops_and_closes_stream(
    tmp_path: Path,
    fake_audio: tuple[FakeSoundDevice, FakeSoundFile],
) -> None:
    sd, _ = fake_audio
    sound = _loaded_sound(tmp_path, fake_audio)
    stream = sd.streams[0]
    sound.close()
    assert sound.stream is None
    assert stream.stopped is True
    assert stream.closed is True


@pytest.mark.parametrize("failure", ["stop", "close"])
def test_close_suppresses_and_logs_exceptions(
    tmp_path: Path,
    fake_audio: tuple[FakeSoundDevice, FakeSoundFile],
    caplog: pytest.LogCaptureFixture,
    failure: str,
) -> None:
    sd, _ = fake_audio
    sound = _loaded_sound(tmp_path, fake_audio)
    stream = sd.streams[0]
    if failure == "stop":
        stream.fail_stop = True
    else:
        stream.fail_close = True
    caplog.set_level(logging.DEBUG, logger="dova.core.ai_typing_sound")
    sound.close()
    assert sound.stream is None
    assert "close failed" in caplog.text
    if failure == "stop":
        assert stream.stopped is False
        assert stream.closed is False
    else:
        assert stream.stopped is True
        assert stream.closed is False
