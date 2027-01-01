"""Minimal X (Twitter) API v2 integration using Python stdlib only.

Configured through environment variables or the in-app Connect Account flow:
- Reading mentions/search into #lounge:
    X_BEARER_TOKEN    App-only or user Bearer token with tweet.read / users.read
                      (falls back to a connected X OAuth session when blank)
    X_USER_ID         Numeric X user ID to poll mentions for (preferred)
    X_QUERY           Fallback recent-search query if X_USER_ID is unset
    X_POLL_INTERVAL_SEC  Poll interval in seconds (default 30, minimum 15)
- Posting sprint updates when a project is pushed to main:
    X_USER_ACCESS_TOKEN  OAuth 2.0 user-context token with tweet.write scope
                         (falls back to a connected X OAuth session when blank)
"""

import contextlib
import json
import logging
import os
import queue
import threading
import urllib.error
import urllib.parse
import urllib.request
from typing import Protocol, Self

from .account_manager import AccountManager, resolve_access_token
from .stream_chat import ChatMessage

logger = logging.getLogger(__name__)


class _HTTPResponse(Protocol):
    """Protocol for http.client.HTTPResponse-like objects."""

    def read(self) -> bytes: ...
    def decode(self, encoding: str = "utf-8", errors: str = "strict") -> str: ...
    def __enter__(self) -> Self: ...
    def __exit__(self, *args: object) -> None: ...


def _safe_urlopen(req: urllib.request.Request, timeout: float) -> _HTTPResponse:
    """Open URL only for http/https schemes (mitigates B310)."""
    full_url = req.full_url if hasattr(req, "full_url") else req.get_full_url()
    parsed = urllib.parse.urlparse(full_url)
    if parsed.scheme not in ("http", "https"):
        msg = f"Unsafe URL scheme: {parsed.scheme}"
        raise ValueError(msg)
    return urllib.request.urlopen(req, timeout=timeout)  # nosec: B310 - validated http/https scheme above  # type: ignore[no-any-return]  # noqa: S310 - URL schemes are validated upstream; only vetted schemes reach the opener


_X_API_BASE = "https://api.x.com/2"
_USER_AGENT = "AI-Coding-ASMR-Studio/1.0"
_MAX_TWEET_LEN = 280


def _parse_tweets_response(data: dict[str, object]) -> tuple[list[ChatMessage], str]:
    """Extract normalized ChatMessage items and the newest tweet ID from an X v2 response."""
    tweets_obj = data.get("data")
    tweets = tweets_obj if isinstance(tweets_obj, list) else []
    includes_obj = data.get("includes")
    users_list = (includes_obj if isinstance(includes_obj, dict) else {}).get("users")
    users_by_id = {
        str(u.get("id", "")): str(u.get("username", "")).strip()
        for u in (users_list if isinstance(users_list, list) else [])
        if isinstance(u, dict)
    }
    messages: list[ChatMessage] = []
    for tweet in reversed(tweets):
        if not isinstance(tweet, dict):
            continue
        author_id = str(tweet.get("author_id", ""))
        username = users_by_id.get(author_id) or author_id or "x_user"
        text = str(tweet.get("text", "")).strip()[:240]
        if text:
            messages.append(ChatMessage(platform="x", author=f"@{username}", text=text))

    meta_obj = data.get("meta")
    newest_id = str((meta_obj if isinstance(meta_obj, dict) else {}).get("newest_id", "")).strip()
    return messages, newest_id


class XBridge:
    """Reads X mentions/search results and posts sprint announcements via X API v2."""

    def __init__(
        self,
        max_queue_size: int = 100,
        account_manager: AccountManager | None = None,
    ) -> None:
        """Initialize the X bridge."""
        self.bearer_token = os.getenv("X_BEARER_TOKEN", "").strip()
        self.user_access_token = os.getenv("X_USER_ACCESS_TOKEN", "").strip()
        self.user_id = os.getenv("X_USER_ID", "").strip()
        self.query = os.getenv("X_QUERY", "").strip()
        self.account_manager = account_manager

        raw_interval = os.getenv("X_POLL_INTERVAL_SEC", "30").strip()
        try:
            self.poll_interval_sec = max(15.0, float(raw_interval))
        except ValueError:
            self.poll_interval_sec = 30.0

        self._queue: queue.Queue[ChatMessage] = queue.Queue(maxsize=max_queue_size)
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._since_id = ""

    def _read_token(self) -> str:
        return self.bearer_token or resolve_access_token(self.account_manager, "x")

    def _post_token(self) -> str:
        return self.user_access_token or resolve_access_token(self.account_manager, "x")

    @property
    def can_read(self) -> bool:
        """Can read."""
        return bool(self._read_token() and (self.user_id or self.query))

    @property
    def can_post(self) -> bool:
        """Can post."""
        return bool(self._post_token())

    def start(self) -> None:
        """Start the background mention/search polling thread if configured."""
        if not self.can_read or self._thread is not None:
            return
        stop_event = threading.Event()
        self._stop_event = stop_event
        self._thread = threading.Thread(
            target=self._poll_loop,
            args=(stop_event,),
            daemon=True,
            name="x-mentions",
        )
        self._thread.start()

    def stop(self) -> None:
        """Signal the polling thread to stop and wait briefly for it to exit."""
        self._stop_event.set()
        thread = self._thread
        self._thread = None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)

    def poll_messages(self, max_items: int = 5) -> list[ChatMessage]:
        """Drain up to max_items queued X mentions without blocking."""
        items: list[ChatMessage] = []
        for _ in range(max_items):
            try:
                items.append(self._queue.get_nowait())
            except queue.Empty:
                break
        return items

    def post_tweet(self, text: str) -> str | None:
        """Post a tweet via X API v2; returns the tweet ID on success or None."""
        token = self._post_token()
        if not token:
            return None
        payload = json.dumps({"text": text.strip()[:_MAX_TWEET_LEN]}).encode("utf-8")
        req = urllib.request.Request(  # noqa: S310 - URL schemes are validated upstream; only vetted schemes reach the opener
            f"{_X_API_BASE}/tweets",
            data=payload,
            method="POST",
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "User-Agent": _USER_AGENT,
            },
        )
        try:
            with _safe_urlopen(req, 10.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            return str((data.get("data") or {}).get("id", "")) or None
        except (
            urllib.error.URLError,
            TimeoutError,
            json.JSONDecodeError,
            OSError,
        ) as e:
            logger.debug("[x_bridge] post_tweet failed: %s", e)
            return None

    def post_tweet_async(self, text: str) -> None:
        """Fire-and-forget post so sprint flow never blocks on network latency."""
        if not self.can_post:
            return
        threading.Thread(
            target=self.post_tweet,
            args=(text,),
            daemon=True,
            name="x-post",
        ).start()

    def _enqueue(self, msg: ChatMessage) -> None:
        try:
            self._queue.put_nowait(msg)
        except queue.Full:
            with contextlib.suppress(queue.Empty):
                self._queue.get_nowait()
            with contextlib.suppress(queue.Full):
                self._queue.put_nowait(msg)

    def _build_read_url(self) -> str:
        params: dict[str, str] = {
            "max_results": "10",
            "expansions": "author_id",
            "user.fields": "username",
        }
        if self._since_id:
            params["since_id"] = self._since_id
        if self.user_id:
            endpoint = f"{_X_API_BASE}/users/{urllib.parse.quote(self.user_id)}/mentions"
        else:
            params["query"] = self.query
            endpoint = f"{_X_API_BASE}/tweets/search/recent"
        return f"{endpoint}?{urllib.parse.urlencode(params)}"

    def _poll_loop(self, stop_event: threading.Event) -> None:
        first_poll = True
        while not stop_event.is_set():
            token = self._read_token()
            if not token:
                return
            try:
                req = urllib.request.Request(  # noqa: S310 - URL schemes are validated upstream; only vetted schemes reach the opener
                    self._build_read_url(),
                    headers={
                        "Authorization": f"Bearer {token}",
                        "User-Agent": _USER_AGENT,
                    },
                )
                with _safe_urlopen(req, 10.0) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                messages, newest_id = _parse_tweets_response(data)
                if newest_id:
                    self._since_id = newest_id
                # Skip historical backlog on the very first poll so #lounge stays fresh.
                if not first_poll:
                    for msg in messages:
                        self._enqueue(msg)
                first_poll = False
            except Exception as e:  # noqa: BLE001 - bridges must not crash; broad catch keeps the app degraded but alive
                logger.debug("[x_bridge] mention poll failed: %s", e)

            if stop_event.wait(self.poll_interval_sec):
                return
