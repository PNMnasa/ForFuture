# pyright: reportPrivateUsage=false
import json
from typing import TYPE_CHECKING, cast
lazy from pathlib import Path

import pytest
from sqlalchemy.exc import SQLAlchemyError

from dova.core.fake_gh_cli import FakeGHCLI
from dova.core.fake_gh_parsing import (
    ISSUE_HELP,
    REPO_HELP,
    ROOT_HELP,
    IssueCreateArgs,
    IssueListArgs,
    IssueLookupArgs,
    RepoCreateArgs,
    parse_issue_create_args,
    parse_issue_list_args,
    parse_issue_lookup_args,
    parse_repo_create_args,
)
from dova.core.memory import Fact, StudioMemory

if TYPE_CHECKING:
    from sqlalchemy.orm import Session


class _BrokenScalars:
    def all(self) -> list[object]:
        msg = "read failed"
        raise SQLAlchemyError(msg)


class _BrokenSession:
    def __init__(self, fail_on: str) -> None:
        self.fail_on = fail_on
        self.rolled_back = False

    def get(self, _model: object, _key: object) -> object:
        if self.fail_on == "delete":
            return Fact(key="k", value="v", category="general", updated_at=0.0)
        return None

    def add(self, _item: object) -> None:
        pass

    def delete(self, _item: object) -> None:
        pass

    def commit(self) -> None:
        msg = "commit failed"
        raise SQLAlchemyError(msg)

    def rollback(self) -> None:
        self.rolled_back = True

    def scalars(self, _stmt: object) -> _BrokenScalars:
        return _BrokenScalars()


def test_parse_repo_create_args_variants_and_errors() -> None:
    assert parse_repo_create_args(["-d", "desc", "demo", "--private"]) == RepoCreateArgs(
        name="demo",
        description="desc",
        private=True,
    )
    assert parse_repo_create_args(["demo", "--public"]) == RepoCreateArgs(
        name="demo",
        description="",
        private=False,
    )
    with pytest.raises(ValueError, match="missing value"):
        parse_repo_create_args(["-d"])
    with pytest.raises(ValueError, match="unknown flag"):
        parse_repo_create_args(["--wat"])
    with pytest.raises(ValueError, match="unexpected argument"):
        parse_repo_create_args(["demo", "extra"])
    with pytest.raises(ValueError, match="repository name is required"):
        parse_repo_create_args(["--private"])


def test_parse_issue_create_args_variants_and_errors() -> None:
    parsed = parse_issue_create_args(
        ["-t", "Title", "-b", "Body", "-l", "bug, ui,", "-R", "o/r"],
    )
    assert parsed == IssueCreateArgs(
        title="Title",
        body="Body",
        labels=("bug", "ui"),
        repo="o/r",
    )
    assert parse_issue_create_args(["-h"]) is None
    with pytest.raises(ValueError, match="issue title is required"):
        parse_issue_create_args(["-b", "Body"])
    with pytest.raises(ValueError, match="unknown argument"):
        parse_issue_create_args(["--bogus"])
    with pytest.raises(ValueError, match="missing value"):
        parse_issue_create_args(["-t"])


def test_parse_issue_list_and_lookup_variants() -> None:
    assert parse_issue_list_args(["--state", " CLOSED ", "-R", "o/r"]) == IssueListArgs(
        state_filter="closed",
        repo="o/r",
    )
    assert parse_issue_list_args(["--help"]) is None
    with pytest.raises(ValueError, match="unknown argument"):
        parse_issue_list_args(["--bad"])
    assert parse_issue_lookup_args(["#12", "--repo", "o/r"]) == IssueLookupArgs(
        number=12,
        repo="o/r",
    )
    with pytest.raises(ValueError, match="unknown flag"):
        parse_issue_lookup_args(["--bad"])
    with pytest.raises(ValueError, match="unexpected argument"):
        parse_issue_lookup_args(["1", "2"])
    with pytest.raises(ValueError, match="valid issue number"):
        parse_issue_lookup_args(["abc"])
    with pytest.raises(ValueError, match="missing value"):
        parse_issue_lookup_args(["-R"])


def test_fake_gh_cli_help_and_error_commands(tmp_path: Path) -> None:
    cli = FakeGHCLI(state_path=tmp_path / "state.json", owner="owner")
    assert cli.execute("gh") == (0, ROOT_HELP)
    assert cli.execute("gh help repo") == (0, REPO_HELP)
    assert cli.execute("gh help issue") == (0, ISSUE_HELP)
    assert cli.execute("gh help else") == (0, ROOT_HELP)
    assert cli.execute("gh repo") == (0, REPO_HELP)
    assert cli.execute("gh repo --help") == (0, REPO_HELP)
    assert cli.execute("gh repo nope")[0] == 1
    assert cli.execute("gh repo create") == (1, "error: repository name is required\n")
    assert cli.execute("gh repo create -h") == (0, REPO_HELP)
    assert cli.execute("gh issue") == (0, ISSUE_HELP)
    assert cli.execute("gh issue bogus")[0] == 1
    assert cli.execute("gh nope")[0] == 1
    assert cli.execute('gh repo create "unterminated')[0] == 2


def test_fake_gh_cli_repo_issue_lifecycle(tmp_path: Path) -> None:
    state_path = tmp_path / "nested" / "state.json"
    cli = FakeGHCLI(state_path=state_path, owner="owner")

    code, out = cli.execute(["gh", "repo", "create", "full/repo", "-d", "desc", "--private"])
    assert code == 0
    assert "private repository full/repo" in out
    assert cli.execute("gh repo create full/repo") == (
        1,
        "error: repository already exists: full/repo\n",
    )
    assert cli.execute("gh repo create fresh --public")[0] == 0
    assert cli.execute("gh repo create fresh")[0] == 1
    assert cli.execute("gh repo create x --bad")[0] == 1

    assert cli.execute("gh issue create -h") == (0, ISSUE_HELP)
    assert cli.execute("gh issue create -t T -b B -l bug -R full/repo")[0] == 0
    assert cli.execute("gh issue create -t T2 -R full/repo")[0] == 0
    assert cli.execute("gh issue list -h") == (0, ISSUE_HELP)
    assert cli.execute("gh issue list --state nope -R full/repo")[0] == 1
    assert cli.execute("gh issue list -R full/repo")[0] == 0
    assert cli.execute("gh issue list --state all -R full/repo")[0] == 0
    assert cli.execute("gh issue view")[0] == 1
    assert cli.execute("gh issue view -h") == (0, ISSUE_HELP)
    assert cli.execute("gh issue view 1 -R full/repo")[0] == 0
    assert cli.execute("gh issue view 99 -R full/repo")[0] == 1
    assert cli.execute("gh issue close")[0] == 1
    assert cli.execute("gh issue close -h") == (0, ISSUE_HELP)
    assert cli.execute("gh issue close 1 -R full/repo")[0] == 0
    assert cli.execute("gh issue close 1 -R full/repo")[0] == 0
    assert cli.execute("gh issue view 1 -R full/repo")[0] == 0
    assert cli.execute("gh issue list --state closed -R full/repo")[0] == 0

    loaded = FakeGHCLI(state_path=state_path, owner="ignored")
    assert loaded._state["owner"] == "owner"
    assert loaded.execute("gh issue list --state all -R full/repo")[0] == 0
    assert loaded.execute("gh repo create missing")[1].startswith("Created simulated public")


def test_fake_gh_cli_state_loading_edge_cases(tmp_path: Path) -> None:
    no_file = FakeGHCLI(state_path=tmp_path / "absent.json")
    no_file.save()
    assert (tmp_path / "absent.json").is_file()
    no_file.reset()
    assert no_file.execute("gh issue list")[0] == 1

    memory_cli = FakeGHCLI(state_path=None)
    memory_cli.save()
    assert memory_cli._state["repos"] == []

    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not json", encoding="utf-8")
    assert FakeGHCLI(state_path=bad_json)._state["repos"] == []

    odd_state = tmp_path / "odd.json"
    odd_state.write_text(
        json.dumps(
            {
                "owner": "loaded",
                "active_repo": "loaded/repo",
                "repos": [{"name": "repo", "full_name": "loaded/repo"}, "bad"],
                "issues": [{"number": 1, "repo": "loaded/repo"}, 7],
                "next_issue_number": "not-a-number",
            },
        ),
        encoding="utf-8",
    )
    odd = FakeGHCLI(state_path=odd_state)
    assert odd._state["next_issue_number"] == 1
    assert len(odd._state["repos"]) == 1
    assert len(odd._state["issues"]) == 1

    numeric_state = tmp_path / "numeric.json"
    numeric_state.write_text(json.dumps({"next_issue_number": 4.9}), encoding="utf-8")
    assert FakeGHCLI(state_path=numeric_state)._state["next_issue_number"] == 4

    numeric_string = tmp_path / "numeric_string.json"
    numeric_string.write_text(json.dumps({"next_issue_number": "6"}), encoding="utf-8")
    assert FakeGHCLI(state_path=numeric_string)._state["next_issue_number"] == 6

    empty_state = tmp_path / "empty.json"
    empty_state.write_text(json.dumps({"owner": "", "repos": "bad"}), encoding="utf-8")
    assert FakeGHCLI(state_path=empty_state, owner="fallback")._state["owner"] == "fallback"
    assert FakeGHCLI(state_path=empty_state)._state["repos"] == []


def test_memory_additional_paths_and_errors(tmp_path: Path) -> None:
    with StudioMemory(db_path=tmp_path / "nested" / "mem.db", enabled=True) as mem:
        assert not mem.remember_fact(" ", "v")
        assert not mem.remember_fact("k", " ")
        assert mem.remember_fact("k", "one", category=" ")
        assert mem.remember_fact("k", "two", category="cat")
        assert mem.recall_facts(limit=0) == []
        assert not mem.delete_fact("missing")
        assert not mem.log_message("lounge", "@PM", "   ")
        assert mem.log_message(" ", " ", "hello")
        assert mem.recent_messages(limit=0) == []
        assert mem.recent_messages(channel="missing") == []
        assert mem.build_context_snippet(fact_limit=0) == ""
        mem.stop()
        mem.close()
        assert [fact["key"] for fact in mem.recall_facts()] == ["k"]

    class _BadEngineFactory:
        def __call__(self, *_args: object, **_kwargs: object) -> object:
            msg = "boom"
            raise SQLAlchemyError(msg)

    original = StudioMemory(db_path=":memory:", enabled=True)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("dova.core.memory.create_engine", _BadEngineFactory())
        assert not original.remember_fact("k", "v")
        assert original.recall_facts() == []
        assert not original.delete_fact("k")
        assert not original.log_message("lounge", "@PM", "hi")
        assert original.recent_messages() == []

    broken_commit = StudioMemory(db_path=":memory:", enabled=True)
    broken_commit._session = cast("Session", _BrokenSession("add"))
    assert not broken_commit.remember_fact("k", "v")
    assert not broken_commit.log_message("lounge", "@PM", "hi")

    broken_delete = StudioMemory(db_path=":memory:", enabled=True)
    broken_delete._session = cast("Session", _BrokenSession("delete"))
    assert not broken_delete.delete_fact("k")
    assert broken_delete.recall_facts() == []
    assert broken_delete.recent_messages() == []
