# ruff: noqa: INP001 - standalone CLI hook script, not an importable package
"""Validate commit messages against Conventional Commits and reject junk subjects."""

import re
import sys
lazy from pathlib import Path

_PATTERN = re.compile(
    r"^(feat|fix|build|chore|docs|style|refactor|perf|test|ci|revert|update)"
    r"(\([a-z0-9_.-]+\))?!?: .+",
)
_JUNK_SUBJECTS = frozenset(
    {
        "wip",
        "fix",
        "fixes",
        "update",
        "updates",
        "temp",
        "tmp",
        "oops",
        "asdf",
        "test",
        "changes",
        "misc",
        "stuff",
        "save",
    },
)


def main(argv: list[str]) -> int:
    """Check the commit message file passed by git/pre-commit."""
    if len(argv) < 2:  # noqa: PLR2004 - CLI arg count
        return 0
    msg_path = Path(argv[1])
    lines = [
        line.strip()
        for line in msg_path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    if not lines:
        print("commit-msg: empty commit message", file=sys.stderr)  # noqa: T201
        return 1
    header = lines[0]
    if header.startswith(("Merge ", "Revert ")):
        return 0
    if not _PATTERN.match(header):
        print(  # noqa: T201
            f"commit-msg: expected '<type>(optional-scope): <subject>', got: {header!r}",
            file=sys.stderr,
        )
        return 1
    subject = header.split(": ", 1)[1].strip().rstrip(".").lower()
    if subject in _JUNK_SUBJECTS or len(subject) < 5:  # noqa: PLR2004 - min subject length
        print(  # noqa: T201
            f"commit-msg: subject is too vague ({subject!r}); describe the change specifically",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
