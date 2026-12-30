---
trigger: always_on
description: Do not use `# type: ignore` comments.
---

# Rule 3: No `# type: ignore`

- Never add `# type: ignore` (bare or with an error code) to any file (`main.py`, `source/`, `tests/`, `experiments/`).
- Fix the underlying typing problem instead: add proper annotations, narrow with `isinstance`, use `Protocol`/`TypedDict`, or restructure the code.
- Code must still pass `mypy --strict`.
