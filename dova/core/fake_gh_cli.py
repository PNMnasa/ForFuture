"""Stateful local simulation of gh-cli commands for # AI.

Strictly isolated from real GitHub: never invokes the real ``gh`` binary and
never makes HTTP or API calls. State lives in memory and persists to a local
JSON file (configured via ``FAKE_GH_STATE_PATH`` in ``dova.config``).
"""

import contextlib
import json
import shlex
from datetime import UTC, datetime
from pathlib import Path
from typing import TypedDict

from dova.config import FAKE_GH_STATE_PATH

from .fake_gh_parsing import (
    ISSUE_HELP,
    REPO_HELP,
    ROOT_HELP,
    parse_issue_create_args,
    parse_issue_list_args,
    parse_issue_lookup_args,
    parse_repo_create_args,
)


class FakeRepo(TypedDict):
    """Fake repo."""

    name: str
    full_name: str
    description: str
    private: bool
    created_at: str
    url: str


class FakeIssue(TypedDict):
    """Fake issue."""

    number: int
    repo: str
    title: str
    body: str
    state: str
    labels: list[str]
    created_at: str
    closed_at: str | None


class FakeGHState(TypedDict):
    """Fake gh state."""

    owner: str
    active_repo: str
    repos: list[FakeRepo]
    issues: list[FakeIssue]
    next_issue_number: int


def _utc_now_iso() -> str:
    """Return the current UTC timestamp in ISO-8601 form."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _default_state(owner: str) -> FakeGHState:
    """Build an empty persisted state for ``owner``."""
    return {
        "owner": owner,
        "active_repo": "",
        "repos": [],
        "issues": [],
        "next_issue_number": 1,
    }


class FakeGHCLI:
    """In-process stateful simulator for a subset of ``gh`` CLI commands."""

    def __init__(
        self,
        state_path: Path | str | None = FAKE_GH_STATE_PATH,
        owner: str = "ai-coder",
    ) -> None:
        """Initialize the fake gh CLI."""
        self.owner = owner
        self.state_path: Path | None = Path(state_path) if state_path is not None else None
        self._state: FakeGHState = _default_state(owner)
        self.load()

    def load(self) -> None:
        """Load persisted state from disk if a state file is configured and exists."""
        if self.state_path is None or not self.state_path.is_file():
            return
        try:
            raw: dict[str, object] = json.loads(
                self.state_path.read_text(encoding="utf-8"),
            )
        except OSError, json.JSONDecodeError:
            return
        # raw is already dict[str, object] from type annotation above
        # if not isinstance(raw, dict):  # redundant check

        def _as_repo_list(val: object) -> list[FakeRepo]:
            if not isinstance(val, list):
                return []
            return [v for v in val if isinstance(v, dict)]  # type: ignore[misc]

        def _as_issue_list(val: object) -> list[FakeIssue]:
            if not isinstance(val, list):
                return []
            return [v for v in val if isinstance(v, dict)]  # type: ignore[misc]

        next_issue_val = raw.get("next_issue_number")
        next_issue_number = 1
        if isinstance(next_issue_val, (int, float)):
            next_issue_number = max(1, int(next_issue_val))
        elif isinstance(next_issue_val, str):
            with contextlib.suppress(ValueError):
                next_issue_number = max(1, int(next_issue_val))

        self._state = {
            "owner": str(raw.get("owner") or self.owner),
            "active_repo": str(raw.get("active_repo") or ""),
            "repos": _as_repo_list(raw.get("repos")),
            "issues": _as_issue_list(raw.get("issues")),
            "next_issue_number": next_issue_number,
        }

    def save(self) -> None:
        """Persist current state to disk as UTF-8 JSON if configured."""
        if self.state_path is None:
            return
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(
            json.dumps(self._state, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def reset(self) -> None:
        """Clear all simulated repositories and issues."""
        self._state = _default_state(self.owner)
        self.save()

    def _find_repo(self, name: str) -> FakeRepo | None:
        """Resolve a repo by short/full name, falling back to the active repo."""
        target = name.strip()
        if not target:
            target = self._state["active_repo"]
        if not target:
            return None
        for repo in self._state["repos"]:
            if repo["name"] == target or repo["full_name"] == target:
                return repo
        return None

    def _resolve_repo_name(self, explicit: str) -> str:
        """Return the full name of an existing repo or raise ``ValueError``."""
        repo = self._find_repo(explicit)
        if repo is None:
            label = explicit or "(no active repository)"
            msg = f"repository not found: {label}"
            raise ValueError(msg)
        return repo["full_name"]

    def execute(self, command: str | list[str]) -> tuple[int, str]:
        """Run a simulated gh command and return ``(exit_code, output_text)``."""
        try:
            tokens = shlex.split(command) if isinstance(command, str) else list(command)
        except ValueError as e:
            return 2, f"error: {e}\n"

        if tokens and tokens[0] == "gh":
            tokens = tokens[1:]

        if not tokens or tokens[0] in ("-h", "--help", "help"):
            return self._handle_help(
                tokens[1:] if tokens and tokens[0] == "help" else [],
            )

        group = tokens[0]
        rest = tokens[1:]
        try:
            if group == "repo":
                return self._handle_repo(rest)
            if group == "issue":
                return self._handle_issue(rest)
            return 1, f'unknown command "{group}" for "gh"\n\n{ROOT_HELP}'  # noqa: TRY300 - return inside try is intentional; else-clause split would reduce clarity
        except ValueError as e:
            return 1, f"error: {e}\n"

    def _handle_help(self, args: list[str]) -> tuple[int, str]:
        """Return help text for the root or a command group."""
        if not args:
            return 0, ROOT_HELP
        if args[0] == "repo":
            return 0, REPO_HELP
        if args[0] == "issue":
            return 0, ISSUE_HELP
        return 0, ROOT_HELP

    def _handle_repo(self, args: list[str]) -> tuple[int, str]:
        """Dispatch ``gh repo`` subcommands."""
        if not args or args[0] in ("-h", "--help"):
            return 0, REPO_HELP
        sub = args[0]
        rest = args[1:]
        if sub != "create":
            return 1, f'unknown repo command "{sub}"\n\n{REPO_HELP}'

        if not rest or rest[0] in ("-h", "--help"):
            return (0, REPO_HELP) if rest else (1, "error: repository name is required\n")

        parsed = parse_repo_create_args(rest)
        name = parsed.name
        description = parsed.description
        private = parsed.private

        full_name = name if "/" in name else f"{self._state['owner']}/{name}"
        short_name = full_name.split("/", 1)[-1]
        if self._find_repo(full_name) is not None:
            msg = f"repository already exists: {full_name}"
            raise ValueError(msg)

        repo: FakeRepo = {
            "name": short_name,
            "full_name": full_name,
            "description": description,
            "private": private,
            "created_at": _utc_now_iso(),
            "url": f"local://fake-github/{full_name}",
        }
        self._state["repos"].append(repo)
        self._state["active_repo"] = full_name
        self.save()
        visibility = "private" if private else "public"
        return (
            0,
            f"Created simulated {visibility} repository {full_name}\n{repo['url']}\n",
        )

    def _handle_issue(self, args: list[str]) -> tuple[int, str]:
        """Dispatch ``gh issue`` subcommands."""
        if not args or args[0] in ("-h", "--help"):
            return 0, ISSUE_HELP
        sub = args[0]
        rest = args[1:]
        if sub == "create":
            return self._issue_create(rest)
        if sub == "list":
            return self._issue_list(rest)
        if sub == "view":
            return self._issue_view(rest)
        if sub == "close":
            return self._issue_close(rest)
        return 1, f'unknown issue command "{sub}"\n\n{ISSUE_HELP}'

    def _issue_create(self, args: list[str]) -> tuple[int, str]:
        """Parse create flags, append an open issue, and persist state."""
        parsed = parse_issue_create_args(args)
        if parsed is None:
            return 0, ISSUE_HELP

        repo_full = self._resolve_repo_name(parsed.repo)
        number = self._state["next_issue_number"]
        self._state["next_issue_number"] = number + 1
        issue: FakeIssue = {
            "number": number,
            "repo": repo_full,
            "title": parsed.title,
            "body": parsed.body,
            "state": "open",
            "labels": list(parsed.labels),
            "created_at": _utc_now_iso(),
            "closed_at": None,
        }
        self._state["issues"].append(issue)
        self.save()
        return 0, f"Created issue #{number} in {repo_full}: {issue['title']}\n"

    def _issue_list(self, args: list[str]) -> tuple[int, str]:
        """List issues for the selected repo and state filter."""
        parsed = parse_issue_list_args(args)
        if parsed is None:
            return 0, ISSUE_HELP

        state_filter = parsed.state_filter
        if state_filter not in ("open", "closed", "all"):
            msg = "invalid --state value (expected open, closed, or all)"
            raise ValueError(msg)

        repo_full = self._resolve_repo_name(parsed.repo)
        matches = [
            issue
            for issue in self._state["issues"]
            if issue["repo"] == repo_full
            and (state_filter == "all" or issue["state"] == state_filter)
        ]
        if not matches:
            return 0, f"No {state_filter} issues in {repo_full}\n"

        lines = [
            f"#{issue['number']}\t{issue['state'].upper()}\t{issue['title']}" for issue in matches
        ]
        return 0, "\n".join(lines) + "\n"

    def _find_issue(self, args: list[str]) -> FakeIssue:
        """Resolve an issue number and optional repo flag to a stored issue."""
        parsed = parse_issue_lookup_args(args)
        repo_full = self._resolve_repo_name(parsed.repo)
        for issue in self._state["issues"]:
            if issue["repo"] == repo_full and issue["number"] == parsed.number:
                return issue
        msg = f"issue #{parsed.number} not found in {repo_full}"
        raise ValueError(msg)

    def _issue_view(self, args: list[str]) -> tuple[int, str]:
        """Render details for a single stored issue."""
        if not args or args[0] in ("-h", "--help"):
            return (0, ISSUE_HELP) if args else (1, "error: issue number is required\n")
        issue = self._find_issue(args)
        labels_str = ", ".join(issue["labels"]) if issue["labels"] else "none"
        body_str = issue["body"] or "(no description)"
        lines = [
            f"title:\t{issue['title']}",
            f"state:\t{issue['state'].upper()}",
            f"number:\t#{issue['number']}",
            f"repo:\t{issue['repo']}",
            f"labels:\t{labels_str}",
            f"created:\t{issue['created_at']}",
        ]
        if issue["closed_at"]:
            lines.append(f"closed:\t{issue['closed_at']}")
        lines.extend(["--", body_str])
        return 0, "\n".join(lines) + "\n"

    def _issue_close(self, args: list[str]) -> tuple[int, str]:
        """Close an open issue and persist the updated state."""
        if not args or args[0] in ("-h", "--help"):
            return (0, ISSUE_HELP) if args else (1, "error: issue number is required\n")
        issue = self._find_issue(args)
        if issue["state"] == "closed":
            return 0, f"Issue #{issue['number']} in {issue['repo']} is already closed\n"
        issue["state"] = "closed"
        issue["closed_at"] = _utc_now_iso()
        self.save()
        return (
            0,
            f"Closed issue #{issue['number']} ({issue['title']}) in {issue['repo']}\n",
        )
