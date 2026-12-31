# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>
"""Argument parsing and help text for the local fake ``gh`` CLI simulator."""

from dataclasses import dataclass

ROOT_HELP = """Work seamlessly with GitHub (simulated locally for # AI).

USAGE
  gh <command> <subcommand> [flags]

AVAILABLE COMMANDS
  repo:   Create simulated local repositories
  issue:  Manage simulated local issues (create, list, view, close)
  help:   Show help for a command

NOTE
  This is a strictly local simulation; no real gh binary or GitHub API is called.
"""

REPO_HELP = """Manage simulated local repositories.

USAGE
  gh repo <command> [flags]

AVAILABLE COMMANDS
  create <name>  Create a new simulated repository
                 Flags: -d/--description <text>, --private, --public
"""

ISSUE_HELP = """Manage simulated local issues.

USAGE
  gh issue <command> [flags]

AVAILABLE COMMANDS
  create         Create a new issue (-t/--title, -b/--body, -l/--label, -R/--repo)
  list           List issues (--state open|closed|all, -R/--repo)
  view <number>  View details of an issue (-R/--repo)
  close <number> Close an open issue (-R/--repo)
"""


@dataclass(frozen=True)
class RepoCreateArgs:
    """Parsed arguments for ``gh repo create``."""

    name: str
    description: str
    private: bool


@dataclass(frozen=True)
class IssueCreateArgs:
    """Parsed arguments for ``gh issue create``."""

    title: str
    body: str
    labels: tuple[str, ...]
    repo: str


@dataclass(frozen=True)
class IssueListArgs:
    """Parsed arguments for ``gh issue list``."""

    state_filter: str
    repo: str


@dataclass(frozen=True)
class IssueLookupArgs:
    """Parsed arguments for ``gh issue view`` and ``gh issue close``."""

    number: int
    repo: str


def _read_flag_value(args: list[str], index: int, flag: str) -> tuple[str, int]:
    """Return the value following ``flag`` and the next unread index."""
    if index + 1 >= len(args):
        msg = f"missing value for flag {flag}"
        raise ValueError(msg)
    return args[index + 1], index + 2


def parse_repo_create_args(args: list[str]) -> RepoCreateArgs:
    """Parse name, description, and visibility for ``gh repo create``."""
    name = ""
    description = ""
    private = False
    idx = 0
    while idx < len(args):
        tok = args[idx]
        if tok in ("-d", "--description"):
            description, idx = _read_flag_value(args, idx, tok)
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
    return RepoCreateArgs(name=name, description=description, private=private)


def parse_issue_create_args(args: list[str]) -> IssueCreateArgs | None:
    """Parse ``gh issue create`` flags; return ``None`` when help was requested."""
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
            return None
        else:
            msg = f"unknown argument: {tok}"
            raise ValueError(msg)

    if not title.strip():
        msg = "issue title is required (--title)"
        raise ValueError(msg)
    return IssueCreateArgs(
        title=title.strip(),
        body=body.strip(),
        labels=tuple(labels),
        repo=repo_arg,
    )


def parse_issue_list_args(args: list[str]) -> IssueListArgs | None:
    """Parse ``gh issue list`` flags; return ``None`` when help was requested."""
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
            return None
        else:
            msg = f"unknown argument: {tok}"
            raise ValueError(msg)
    return IssueListArgs(state_filter=state_filter, repo=repo_arg)


def parse_issue_lookup_args(args: list[str]) -> IssueLookupArgs:
    """Parse an issue number and optional repo flag for view/close commands."""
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
    return IssueLookupArgs(number=int(number_str), repo=repo_arg)
