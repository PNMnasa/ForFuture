"""Typed accessors for untrusted JSON payloads.

``json.loads`` returns ``Any`` and ``isinstance(x, dict)`` narrows to
``dict[Unknown, Unknown]``, both of which cascade through strict type
checkers. These helpers convert loose JSON values into precise types at the
boundary so call sites stay fully typed without casts or ignores.

Semantics are degradation-friendly (bridges must never crash on malformed
payloads): unexpected shapes fall back to empty containers or defaults
instead of raising.
"""

import json
from typing import Protocol, cast

__all__ = [
    "as_bool",
    "as_dict",
    "as_int",
    "as_list",
    "as_str",
    "load_object",
    "loads_list",
    "loads_object",
]


class _SupportsRead(Protocol):
    """Structural match for typeshed's ``json.load`` file argument."""

    def read(self, *args: object, **kwargs: object) -> str | bytes: ...


def as_dict(value: object) -> dict[str, object]:
    """Return ``value`` as a JSON object mapping, or ``{}`` for any other type."""
    return cast("dict[str, object]", value) if isinstance(value, dict) else {}


def as_list(value: object) -> list[object]:
    """Return ``value`` as a JSON array, or ``[]`` for any other type."""
    return cast("list[object]", value) if isinstance(value, list) else []


def as_str(value: object, default: str = "") -> str:
    """Return ``value`` coerced to ``str``; ``None`` falls back to ``default``."""
    if value is None:
        return default
    return value if isinstance(value, str) else str(value)


def as_int(value: object, default: int = 0) -> int:
    """Return ``value`` coerced to ``int``; non-numeric values fall back to ``default``."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return int(value)


def as_bool(value: object, *, default: bool = False) -> bool:
    """Return ``value`` as ``bool``; ``None`` falls back to ``default``."""
    if value is None:
        return default
    return value if isinstance(value, bool) else bool(value)


def loads_object(text: str | bytes) -> dict[str, object]:
    """Parse a JSON document expected to be an object; non-objects yield ``{}``."""
    return as_dict(json.loads(text))


def loads_list(text: str | bytes) -> list[object]:
    """Parse a JSON document expected to be an array; non-arrays yield ``[]``."""
    return as_list(json.loads(text))


def load_object(fp: _SupportsRead) -> dict[str, object]:
    """Read a JSON file object expected to contain an object; others yield ``{}``."""
    return as_dict(json.load(fp))
