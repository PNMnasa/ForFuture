"""Minimal X (Twitter) API v2 integration using Python stdlib only.

Configured entirely through environment variables so nothing runs unless set:
- Reading mentions/search into #lounge:
    X_BEARER_TOKEN    App-only or user Bearer token with tweet.read / users.read
    X_USER_ID         Numeric X user ID to poll mentions for (preferred)
    X_QUERY           Fallback recent-search query if X_USER_ID is unset
    X_POLL_INTERVAL_SEC  Poll interval in seconds (default 30, minimum 15)
- Posting sprint updates when a project is pushed to main:
    X_USER_ACCESS_TOKEN  OAuth 2.0 user-context token with tweet.write scope
"""
from __future__ import annotations

import json
import logging
import os
import queue
import threading
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .stream_chat import ChatMessage

logger = logging.getLogger(__name__)

_X_API_BASE = "https://api.x.com/2"
_USER_AGENT = "AI-Coding-ASMR-Studio/1.0"
_MAX_TWEET_LEN = 280


def _parse_tweets_response(data: dict[str, Any]) -> tuple[list[ChatMessage], str]:
    """Extract normalized ChatMessage items and the newest tweet ID from an X v2 response."""
    tweets = data.get("data") or []
    users_by_id = {
        str(u.get("id", "")): str(u.get("username", "")).strip()
        for u in (data.get("includes") or {}).get("users") or []
    }
    messages: list[ChatMessage] = []
    for tweet in reversed(tweets):
        author_id = str(tweet.get("author_id", ""))
        username = users_by_id.get(author_id) or author_id or "x_user"
        text = str(tweet.get("text", "")).strip()[:240]
        if text:
            messages.append(ChatMessage(platform="x", author=f"@{username}", text=text))

    newest_id = str((data.get("meta") or {}).get("newest_id", "")).strip()
    return messages, newest_id


class XBridge:
    """Reads X mentions/search results and posts sprint announcements via X API v2."""

    def __init__(self, max_queue_size: int = 100):
        self.bearer_token = os.getenv("X_BEARER_TOKEN", "").strip()
        self.user_access_token = os.getenv("X_USER_ACCESS_TOKEN", "").strip()
        self.user_id = os.getenv("X_USER_ID", "").strip()
        self.query = os.getenv("X_QUERY", "").strip()

        raw_interval = os.getenv("X_POLL_INTERVAL_SEC", "30").strip()
        try:
            self.poll_interval_sec = max(15.0, float(raw_interval))
        except ValueError:
            self.poll_interval_sec = 30.0

        self._queue: queue.Queue[ChatMessage] = queue.Queue(maxsize=max_queue_size)
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._since_id = ""

    @property
    def can_read(self) -> bool:
        return bool(self.bearer_token and (self.user_id or self.query))

    @property
    def can_post(self) -> bool:
        return bool(self.user_access_token)

    def start(self) -> None:
        """Start the background mention/search polling thread if configured."""
        if not self.can_read or self._thread is not None:
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._poll_loop, daemon=True, name="x-mentions")
        self._thread.start()

    def stop(self) -> None:
        """Signal the polling thread to stop."""
        self._stop_event.set()
        self._thread = None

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
        if not self.can_post:
            return None
        payload = json.dumps({"text": text.strip()[:_MAX_TWEET_LEN]}).encode("utf-8")
        req = urllib.request.Request(
            f"{_X_API_BASE}/tweets",
            data=payload,
            method="POST",
            headers={
                "Authorization": f"Bearer {self.user_access_token}",
                "Content-Type": "application/json",
                "User-Agent": _USER_AGENT,
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=10.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            return str((data.get("data") or {}).get("id", "")) or None
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as e:
            logger.debug("[x_bridge] post_tweet failed: %s", e)
            return None

    def post_tweet_async(self, text: str) -> None:
        """Fire-and-forget post so sprint flow never blocks on network latency."""
        if not self.can_post:
            return
        threading.Thread(target=self.post_tweet, args=(text,), daemon=True, name="x-post").start()

    def _enqueue(self, msg: ChatMessage) -> None:
        try:
            self._queue.put_nowait(msg)
        except queue.Full:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                pass
            try:
                self._queue.put_nowait(msg)
            except queue.Full:
                pass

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

    def _poll_loop(self) -> None:
        first_poll = True
        while not self._stop_event.is_set():
            try:
                req = urllib.request.Request(
                    self._build_read_url(),
                    headers={
                        "Authorization": f"Bearer {self.bearer_token}",
                        "User-Agent": _USER_AGENT,
                    },
                )
                with urllib.request.urlopen(req, timeout=10.0) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                messages, newest_id = _parse_tweets_response(data)
                if newest_id:
                    self._since_id = newest_id
                # Skip historical backlog on the very first poll so #lounge stays fresh.
                if not first_poll:
                    for msg in messages:
                        self._enqueue(msg)
                first_poll = False
            except Exception as e:  # noqa: BLE001 - polling loop must survive transient API/network errors
                logger.debug("[x_bridge] mention poll failed: %s", e)

            if self._stop_event.wait(self.poll_interval_sec):
                return
