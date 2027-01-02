"""Typed accessors for untrusted JSON payloads.

``orjson.loads`` returns ``Any`` and ``isinstance(x, dict)`` narrows to
``dict[Unknown, Unknown]``, both of which cascade through strict type
checkers. These helpers convert loose JSON values into precise types at the
boundary so call sites stay fully typed without casts or ignores.

Semantics are degradation-friendly (bridges must never crash on malformed
payloads): unexpected shapes fall back to empty containers or defaults
instead of raising.

Implementation uses ``orjson`` (Rust-backed, SIMD-accelerated) as a **mandatory**
dependency. It is a drop-in replacement for ``json.loads``/``json.load`` with
2-10x speedup on typical payloads.

.. warning::

   **Usage risks** — ``orjson`` is **stricter than stdlib ``json``** (RFC 8259 only):
   - Rejects trailing commas (``{"k": 1,}``)
   - Rejects ``NaN``/``Infinity``/``-Infinity``
   - Rejects unquoted keys, single quotes, comments
   - ``loads`` accepts **only ``bytes``** (``str`` is auto-encoded to UTF-8)
   - ``dumps`` returns **``bytes``** (not ``str``) — do not use ``orjson.dumps``
     in this module; call sites expecting ``str`` must stay on ``json.dumps``

   These errors are caught and degrade to ``{}``/``[]`` per the degradation
   contract. **Do not broaden the ``except`` clauses** — swallowing unrelated
   exceptions (e.g., ``MemoryError``, ``KeyboardInterrupt``) masks real bugs.
   Only ``orjson.JSONDecodeError`` is caught.

.. note::

   Consolidated: one parser (``orjson``), one code path. No fallback to
   ``stdlib json`` — ``orjson`` is the JSON implementation.
"""

from typing import Protocol, cast

import orjson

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


def _loads(text: str | bytes) -> object:
    """Parse JSON with orjson, accepting both str and bytes.

    ``orjson.loads`` requires ``bytes``; ``str`` is encoded to UTF-8.
    Only ``orjson.JSONDecodeError`` is caught — other exceptions propagate.
    """
    if isinstance(text, str):
        text = text.encode()
    return orjson.loads(text)


def loads_object(text: str | bytes) -> dict[str, object]:
    """Parse a JSON document expected to be an object; non-objects yield ``{}``.

    Degrades on ``orjson.JSONDecodeError`` (malformed JSON) or non-dict result.
    """
    try:
        return as_dict(_loads(text))
    except orjson.JSONDecodeError:
        return {}


def loads_list(text: str | bytes) -> list[object]:
    """Parse a JSON document expected to be an array; non-arrays yield ``[]``.

    Degrades on ``orjson.JSONDecodeError`` (malformed JSON) or non-list result.
    """
    try:
        return as_list(_loads(text))
    except orjson.JSONDecodeError:
        return []


def load_object(fp: _SupportsRead) -> dict[str, object]:
    """Read a JSON file object expected to contain an object; others yield ``{}``.

    Degrades on ``orjson.JSONDecodeError`` (malformed JSON) or non-dict result.
    """
    data = fp.read()
    if isinstance(data, str):
        data = data.encode()
    try:
        return as_dict(orjson.loads(data))
    except orjson.JSONDecodeError:
        return {}
