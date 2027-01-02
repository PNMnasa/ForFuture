"""Shared synchronous HTTP client helpers backed by ``httpx``.

All outbound bridge and OAuth requests validate URL schemes (``http``/``https``
only) and reuse a pooled ``httpx.Client`` instead of ad-hoc ``urllib.request``
openers.
"""

import atexit
import urllib.parse
from typing import Protocol, Self

import httpx

__all__ = ["HTTPResponse", "HttpxResponseAdapter", "safe_request", "validate_http_url"]


class HTTPResponse(Protocol):
    """Minimal response interface shared by HTTP bridges."""

    def read(self) -> bytes:
        """Return the raw response body bytes."""
        ...

    def __enter__(self) -> Self:
        """Enter the response context manager."""
        ...

    def __exit__(self, *args: object) -> None:
        """Exit the response context manager."""
        ...

    @property
    def status(self) -> int:
        """Return the HTTP status code."""
        ...

    @property
    def headers(self) -> dict[str, str]:
        """Return the response headers as a plain mapping."""
        ...


class _HasRequestFields(Protocol):
    """Duck-typed view of a request object (e.g. ``urllib.request.Request``)."""

    @property
    def full_url(self) -> str: ...
    def get_full_url(self) -> str: ...
    def get_method(self) -> str: ...
    @property
    def data(self) -> object: ...
    def header_items(self) -> list[tuple[str, str]]: ...


class HttpxResponseAdapter:
    """Adapt an ``httpx.Response`` to the minimal ``HTTPResponse`` protocol."""

    def __init__(self, response: httpx.Response) -> None:
        """Wrap an ``httpx.Response`` instance."""
        self._response = response

    def read(self) -> bytes:
        """Return the raw response body bytes."""
        return self._response.content

    def __enter__(self) -> Self:
        """Enter the response context manager."""
        return self

    def __exit__(self, *args: object) -> None:
        """Close the underlying ``httpx.Response``."""
        self._response.close()

    @property
    def status(self) -> int:
        """Return the HTTP status code."""
        return self._response.status_code

    @property
    def headers(self) -> dict[str, str]:
        """Return the response headers as a plain mapping."""
        return dict(self._response.headers)


_client: httpx.Client | None = None


def _get_client() -> httpx.Client:
    global _client  # noqa: PLW0603 - module-level connection pool shared across bridges
    if _client is None or _client.is_closed:
        _client = httpx.Client(follow_redirects=True)
        atexit.register(_client.close)
    return _client


def validate_http_url(url: str) -> str:
    """Validate that ``url`` uses an ``http`` or ``https`` scheme (mitigates B310/S310)."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        msg = f"Unsafe URL scheme: {parsed.scheme}"
        raise ValueError(msg)
    return url


def safe_request(req: _HasRequestFields, timeout: float) -> HttpxResponseAdapter:
    """Send a validated HTTP/HTTPS request through the shared ``httpx.Client``."""
    full_url = req.full_url if hasattr(req, "full_url") else req.get_full_url()
    validate_http_url(full_url)
    method = req.get_method() if hasattr(req, "get_method") else "GET"
    raw_data = getattr(req, "data", None)
    data: bytes | None = raw_data if isinstance(raw_data, bytes) else None
    headers = dict(req.header_items()) if hasattr(req, "header_items") else {}
    response = _get_client().request(
        method,
        full_url,
        content=data,
        headers=headers,
        timeout=timeout,
    )
    response.raise_for_status()
    return HttpxResponseAdapter(response)
