---
trigger: always_on
description: Do not use `from __future__ import annotations` in this repository.
---

# Rule 1: No `from __future__ import annotations`

- Never add `from __future__ import annotations` to any file (`main.py`, `source/`, `tests/`, `experiments/`).
- The project targets Python 3.15, where annotations are evaluated lazily by default, so the import is unnecessary.
- Use `X | None` union syntax and quote forward references only if a tool requires it.
- This rule overrides the "Prefer `from __future__ import annotations`" line in `AGENTS.md`.
