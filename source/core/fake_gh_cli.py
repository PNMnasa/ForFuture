# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>
# ruff: noqa: E501 - long UI strings/comments are intentional
# ruff: noqa: D101, D107 - pydocstyle is not enforced
# ruff: noqa: C901 - complexity limits are not enforced for these flows
# ruff: noqa: TRY300 - existing error-handling structure is intentional
"""Stateful local simulation of gh-cli commands for # AI.

Strictly isolated from real GitHub: never invokes the real ``gh`` binary and
never makes HTTP or API calls. State lives in memory and persists to a local
JSON file (configured via ``FAKE_GH_STATE_PATH`` in ``source.config``).
"""
import json
import shlex
from datetime import UTC, datetime
from pathlib import Path
from typing import TypedDict

from source.config import FAKE_GH_STATE_PATH


class FakeRepo(TypedDict):
    name: str
    full_name: str
    description: str
    private: bool
    created_at: str
    url: str


class FakeIssue(TypedDict):
    number: int
    repo: str
    title: str
    body: str
    state: str
    labels: list[str]
    created_at: str
    closed_at: str | None


class FakeGHState(TypedDict):
    owner: str
    active_repo: str
    repos: list[FakeRepo]
    issues: list[FakeIssue]
    next_issue_number: int


_ROOT_HELP = """Work seamlessly with GitHub (simulated locally for # AI).

USAGE
  gh <command> <subcommand> [flags]

AVAILABLE COMMANDS
  repo:   Create simulated local repositories
  issue:  Manage simulated local issues (create, list, view, close)
  help:   Show help for a command

NOTE
  This is a strictly local simulation; no real gh binary or GitHub API is called.
"""

_REPO_HELP = """Manage simulated local repositories.

USAGE
  gh repo <command> [flags]

AVAILABLE COMMANDS
  create <name>  Create a new simulated repository
                 Flags: -d/--description <text>, --private, --public
"""

_ISSUE_HELP = """Manage simulated local issues.

USAGE
  gh issue <command> [flags]

AVAILABLE COMMANDS
  create         Create a new issue (-t/--title, -b/--body, -l/--label, -R/--repo)
  list           List issues (--state open|closed|all, -R/--repo)
  view <number>  View details of an issue (-R/--repo)
  close <number> Close an open issue (-R/--repo)
"""


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _default_state(owner: str) -> FakeGHState:
    return {
        "owner": owner,
        "active_repo": "",
        "repos": [],
        "issues": [],
        "next_issue_number": 1,
    }


def _read_flag_value(args: list[str], index: int, flag: str) -> tuple[str, int]:
    if index + 1 >= len(args):
        msg = f"missing value for flag {flag}"
        raise ValueError(msg)
    return args[index + 1], index + 2


class FakeGHCLI:
    """In-process stateful simulator for a subset of ``gh`` CLI commands."""

    def __init__(
        self,
        state_path: Path | str | None = FAKE_GH_STATE_PATH,
        owner: str = "ai-coder",
    ) -> None:
        self.owner = owner
        self.state_path: Path | None = Path(state_path) if state_path is not None else None
        self._state: FakeGHState = _default_state(owner)
        self.load()

    def load(self) -> None:
        """Load persisted state from disk if a state file is configured and exists."""
        if self.state_path is None or not self.state_path.is_file():
            return
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(raw, dict):
            return
        repos = raw.get("repos")
        issues = raw.get("issues")
        self._state = {
            "owner": str(raw.get("owner") or self.owner),
            "active_repo": str(raw.get("active_repo") or ""),
            "repos": repos if isinstance(repos, list) else [],
            "issues": issues if isinstance(issues, list) else [],
            "next_issue_number": max(1, int(raw.get("next_issue_number") or 1)),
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
            return self._handle_help(tokens[1:] if tokens and tokens[0] == "help" else [])

        group = tokens[0]
        rest = tokens[1:]
        try:
            if group == "repo":
                return self._handle_repo(rest)
            if group == "issue":
                return self._handle_issue(rest)
            return 1, f'unknown command "{group}" for "gh"\n\n{_ROOT_HELP}'
        except ValueError as e:
            return 1, f"error: {e}\n"

    def _handle_help(self, args: list[str]) -> tuple[int, str]:
        if not args:
            return 0, _ROOT_HELP
        if args[0] == "repo":
            return 0, _REPO_HELP
        if args[0] == "issue":
            return 0, _ISSUE_HELP
        return 0, _ROOT_HELP

    def _handle_repo(self, args: list[str]) -> tuple[int, str]:
        if not args or args[0] in ("-h", "--help"):
            return 0, _REPO_HELP
        sub = args[0]
        rest = args[1:]
        if sub != "create":
            return 1, f'unknown repo command "{sub}"\n\n{_REPO_HELP}'

        if not rest or rest[0] in ("-h", "--help"):
            return (0, _REPO_HELP) if rest else (1, "error: repository name is required\n")

        name = ""
        description = ""
        private = False
        idx = 0
        while idx < len(rest):
            tok = rest[idx]
            if tok in ("-d", "--description"):
                description, idx = _read_flag_value(rest, idx, tok)
            elif tok == "--private":
                private = True
                idx += 1
            elif tok == "--public":
                private = False
                idx += 1
            elif tok.startswith("-"):
                msg = f"unknown flag: {tok}"
                raise ValueError(msg)
            elif not name:
                name = tok.strip()
                idx += 1
            else:
                msg = f"unexpected argument: {tok}"
                raise ValueError(msg)

        if not name:
            msg = "repository name is required"
            raise ValueError(msg)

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
        return 0, f"Created simulated {visibility} repository {full_name}\n{repo['url']}\n"

    def _handle_issue(self, args: list[str]) -> tuple[int, str]:
        if not args or args[0] in ("-h", "--help"):
            return 0, _ISSUE_HELP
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
        return 1, f'unknown issue command "{sub}"\n\n{_ISSUE_HELP}'

    def _issue_create(self, args: list[str]) -> tuple[int, str]:
        title = ""
        body = ""
        labels: list[str] = []
        repo_arg = ""
        idx = 0
        while idx < len(args):
            tok = args[idx]
            if tok in ("-t", "--title"):
                title, idx = _read_flag_value(args, idx, tok)
            elif tok in ("-b", "--body"):
                body, idx = _read_flag_value(args, idx, tok)
            elif tok in ("-l", "--label"):
                raw_label, idx = _read_flag_value(args, idx, tok)
                labels.extend(lbl.strip() for lbl in raw_label.split(",") if lbl.strip())
            elif tok in ("-R", "--repo"):
                repo_arg, idx = _read_flag_value(args, idx, tok)
            elif tok in ("-h", "--help"):
                return 0, _ISSUE_HELP
            else:
                msg = f"unknown argument: {tok}"
                raise ValueError(msg)

        if not title.strip():
            msg = "issue title is required (--title)"
            raise ValueError(msg)

        repo_full = self._resolve_repo_name(repo_arg)
        number = self._state["next_issue_number"]
        self._state["next_issue_number"] = number + 1
        issue: FakeIssue = {
            "number": number,
            "repo": repo_full,
            "title": title.strip(),
            "body": body.strip(),
            "state": "open",
            "labels": labels,
            "created_at": _utc_now_iso(),
            "closed_at": None,
        }
        self._state["issues"].append(issue)
        self.save()
        return 0, f"Created issue #{number} in {repo_full}: {issue['title']}\n"

    def _issue_list(self, args: list[str]) -> tuple[int, str]:
        state_filter = "open"
        repo_arg = ""
        idx = 0
        while idx < len(args):
            tok = args[idx]
            if tok == "--state":
                state_filter, idx = _read_flag_value(args, idx, tok)
                state_filter = state_filter.strip().lower()
            elif tok in ("-R", "--repo"):
                repo_arg, idx = _read_flag_value(args, idx, tok)
            elif tok in ("-h", "--help"):
                return 0, _ISSUE_HELP
            else:
                msg = f"unknown argument: {tok}"
                raise ValueError(msg)

        if state_filter not in ("open", "closed", "all"):
            msg = "invalid --state value (expected open, closed, or all)"
            raise ValueError(msg)

        repo_full = self._resolve_repo_name(repo_arg)
        matches = [
            issue for issue in self._state["issues"]
            if issue["repo"] == repo_full
            and (state_filter == "all" or issue["state"] == state_filter)
        ]
        if not matches:
            return 0, f"No {state_filter} issues in {repo_full}\n"

        lines = [
            f"#{issue['number']}\t{issue['state'].upper()}\t{issue['title']}"
            for issue in matches
        ]
        return 0, "\n".join(lines) + "\n"

    def _find_issue(self, args: list[str]) -> FakeIssue:
        number_str = ""
        repo_arg = ""
        idx = 0
        while idx < len(args):
            tok = args[idx]
            if tok in ("-R", "--repo"):
                repo_arg, idx = _read_flag_value(args, idx, tok)
            elif tok.startswith("-"):
                msg = f"unknown flag: {tok}"
                raise ValueError(msg)
            elif not number_str:
                number_str = tok.lstrip("#")
                idx += 1
            else:
                msg = f"unexpected argument: {tok}"
                raise ValueError(msg)

        if not number_str.isdigit():
            msg = "valid issue number is required"
            raise ValueError(msg)

        repo_full = self._resolve_repo_name(repo_arg)
        number = int(number_str)
        for issue in self._state["issues"]:
            if issue["repo"] == repo_full and issue["number"] == number:
                return issue
        msg = f"issue #{number} not found in {repo_full}"
        raise ValueError(msg)

    def _issue_view(self, args: list[str]) -> tuple[int, str]:
        if not args or args[0] in ("-h", "--help"):
            return (0, _ISSUE_HELP) if args else (1, "error: issue number is required\n")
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
        if not args or args[0] in ("-h", "--help"):
            return (0, _ISSUE_HELP) if args else (1, "error: issue number is required\n")
        issue = self._find_issue(args)
        if issue["state"] == "closed":
            return 0, f"Issue #{issue['number']} in {issue['repo']} is already closed\n"
        issue["state"] = "closed"
        issue["closed_at"] = _utc_now_iso()
        self.save()
        return 0, f"Closed issue #{issue['number']} ({issue['title']}) in {issue['repo']}\n"
