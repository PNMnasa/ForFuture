# pyright: reportPrivateUsage=false
import threading
from types import SimpleNamespace
from typing import cast

import pytest

from dova.core.terminal_simulator import (
    run_fake_terminal_scaffold,
    show_fake_git_diff_in_terminal,
    show_fake_git_history_in_terminal,
    type_terminal_command,
)
from dova.environment.fake_env import FakeGitRepo
from dova.shared.virtual_clock import VirtualClock
lazy from dova.client.ui.studio_ui import AICodingASMRStudio
lazy from dova.core.ai_typing_sound import AITypingSound


class _FakeStudio:
    """Records every terminal/tree push without touching Tk."""

    def __init__(self) -> None:
        self.term_lines: list[tuple[str, str]] = []
        self.term_chars: list[str] = []
        self.clears = 0
        self.tree_files: list[str] = []
        self.branch_updates: list[tuple[str, str]] = []

    def push_term_line(self, text: str, tag: str = "out") -> None:
        self.term_lines.append((text, tag))

    def push_term_char(self, ch: str, tag: str = "cmd", *, show_key: bool = False) -> None:
        assert tag == "cmd"
        assert show_key
        self.term_chars.append(ch)

    def push_term_clear(self) -> None:
        self.clears += 1

    def push_add_file_to_tree(self, filepath: str) -> None:
        self.tree_files.append(filepath)

    def push_branch_update(self, proj_name: str, branch: str) -> None:
        self.branch_updates.append((proj_name, branch))


class _FakeSfx:
    def __init__(self) -> None:
        self.played: list[str] = []

    def play_char(self, ch: str) -> None:
        self.played.append(ch)


def _no_sleep(_seconds: float) -> None:
    pass


@pytest.fixture
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "dova.core.terminal_simulator.time",
        SimpleNamespace(sleep=_no_sleep),
    )


def _as_studio(fake: _FakeStudio) -> AICodingASMRStudio:
    return cast("AICodingASMRStudio", fake)


def _as_sfx(fake: _FakeSfx) -> AITypingSound:
    return cast("AITypingSound", fake)


@pytest.mark.usefixtures("no_sleep")
def test_type_terminal_command_streams_chars() -> None:
    studio = _FakeStudio()
    sfx = _FakeSfx()
    type_terminal_command(_as_studio(studio), "demo", "ls", _as_sfx(sfx), threading.Event())
    assert "".join(studio.term_chars) == "ls\n"
    assert sfx.played == ["l", "s", "\n"]
    assert studio.term_lines == [("dev@asmr:~/projects/demo$ ", "prompt")]


@pytest.mark.usefixtures("no_sleep")
def test_type_terminal_command_stops_on_event() -> None:
    studio = _FakeStudio()
    sfx = _FakeSfx()
    stop = threading.Event()
    stop.set()
    type_terminal_command(_as_studio(studio), "demo", "ls", _as_sfx(sfx), stop)
    assert studio.term_chars == []
    assert sfx.played == []


@pytest.mark.usefixtures("no_sleep")
def test_run_fake_terminal_scaffold() -> None:
    studio = _FakeStudio()
    sfx = _FakeSfx()
    git_repo = FakeGitRepo()
    clock = VirtualClock(start_hour=1, start_minute=15)
    filepaths = ["src/app/main.py", "src/app/util.py", "README.md"]
    run_fake_terminal_scaffold(
        _as_studio(studio),
        "demo",
        filepaths,
        git_repo,
        clock,
        _as_sfx(sfx),
        threading.Event(),
    )
    assert studio.clears == 1
    assert studio.tree_files == filepaths
    assert studio.branch_updates == [("demo", "main")]
    chars = "".join(studio.term_chars)
    assert "mkdir -p demo" in chars
    assert "mkdir -p src/app && " in chars
    assert "touch src/app/main.py src/app/util.py README.md" in chars
    assert "git init -b main" in chars
    assert 'git add . && git commit -m "chore: initial project scaffold"' in chars
    joined = "\n".join(text for text, _tag in studio.term_lines)
    assert "Initialized empty Git repository" in joined
    assert "3 files changed" in joined
    assert "[main (root-commit)" in joined
    assert len(git_repo.recent_logs(5)) == 1


@pytest.mark.usefixtures("no_sleep")
def test_run_fake_terminal_scaffold_without_dirs() -> None:
    studio = _FakeStudio()
    run_fake_terminal_scaffold(
        _as_studio(studio),
        "demo",
        ["main.py"],
        FakeGitRepo(),
        VirtualClock(start_hour=1, start_minute=15),
        _as_sfx(_FakeSfx()),
        threading.Event(),
    )
    chars = "".join(studio.term_chars)
    assert "mkdir -p demo && cd demo && touch main.py" in chars
    assert studio.tree_files == ["main.py"]


@pytest.mark.usefixtures("no_sleep")
def test_show_fake_git_diff_in_terminal() -> None:
    studio = _FakeStudio()
    show_fake_git_diff_in_terminal(
        _as_studio(studio),
        "demo",
        "src/app/main.py",
        10,
        20,
        _as_sfx(_FakeSfx()),
        threading.Event(),
    )
    joined = "\n".join(text for text, _tag in studio.term_lines)
    # added = max(3, 20 - 10 + 4) = 14, removed = 2 -> 16 changed lines.
    assert "src/app/main.py | 16" in joined
    assert "++++++++++++" in joined  # 12 pluses: min(14, 12)
    assert "14 insertions(+), 2 deletions(-)" in joined


@pytest.mark.usefixtures("no_sleep")
def test_show_fake_git_history_in_terminal() -> None:
    studio = _FakeStudio()
    git_repo = FakeGitRepo()
    git_repo.commit("main.py", "feat: first", "01:20")
    show_fake_git_history_in_terminal(
        _as_studio(studio),
        "demo",
        git_repo,
        _as_sfx(_FakeSfx()),
        threading.Event(),
    )
    assert "git log --graph --oneline -n 5" in "".join(studio.term_chars)
    hashes = [text for text, tag in studio.term_lines if tag == "git_hash"]
    assert len(hashes) >= 1
    graph_prefixes = [text for text, tag in studio.term_lines if tag == "graph"]
    assert all(prefix in ("| * ", "*   ") for prefix in graph_prefixes)
