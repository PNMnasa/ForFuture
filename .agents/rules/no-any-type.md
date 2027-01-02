---
trigger: always_on
description: Avoid the `Any` type unless absolutely necessary.
---

# Rule 2: Avoid `Any`

- Do not use `typing.Any` (or `Any` in annotations, casts, or generics) unless absolutely necessary.
- Prefer concrete types, `TypedDict`, `Protocol`, generics (`TypeVar`), `object`, or unions (`X | Y`).
- If `Any` is unavoidable (e.g., untyped third-party data such as JSON payloads or `llama_cpp` responses), keep it as narrow as possible, narrow it immediately (`isinstance`, `TypedDict`, validation), and add a brief comment explaining why.
- Code must still pass `mypy --strict`.
