"""Minimal Discord REST API integration using Python stdlib only.

Configured entirely through environment variables so nothing runs unless set:
- Reading channel messages into #lounge:
    DISCORD_BOT_TOKEN          Bot token with VIEW_CHANNEL / READ_MESSAGE_HISTORY
    DISCORD_CHANNEL_ID         Numeric Discord channel ID to poll messages from
    DISCORD_POLL_INTERVAL_SEC  Poll interval in seconds (default 15, minimum 5)
- Posting sprint updates when a project is pushed to main:
    DISCORD_WEBHOOK_URL        Incoming Webhook URL (preferred; no bot token needed)
                               Falls back to DISCORD_BOT_TOKEN + DISCORD_CHANNEL_ID
                               when DISCORD_WEBHOOK_URL is unset.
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

from .stream_chat import ChatMessage

logger = logging.getLogger(__name__)


class _HTTPResponse(Protocol):
    """Protocol for http.client.HTTPResponse-like objects."""

    def read(self) -> bytes: ...
    def decode(self, encoding: str = "utf-8", errors: str = "strict") -> str: ...
    def __enter__(self) -> Self: ...
    def __exit__(self, *args: object) -> None: ...
    @property
    def status(self) -> int: ...
    @property
    def headers(self) -> object: ...


def _safe_urlopen(req: urllib.request.Request, timeout: float) -> _HTTPResponse:
    """Open URL only for http/https schemes (mitigates B310)."""
    full_url = req.full_url if hasattr(req, "full_url") else req.get_full_url()
    parsed = urllib.parse.urlparse(full_url)
    if parsed.scheme not in ("http", "https"):
        msg = f"Unsafe URL scheme: {parsed.scheme}"
        raise ValueError(msg)
    return urllib.request.urlopen(req, timeout=timeout)  # nosec: B310 - validated http/https scheme above  # type: ignore[no-any-return]  # noqa: S310 - URL schemes are validated upstream; only vetted schemes reach the opener


_DISCORD_API_BASE = "https://discord.com/api/v10"
_USER_AGENT = "AI-Coding-ASMR-Studio/1.0"
_MAX_MESSAGE_LEN = 2000


def _parse_messages(
    messages: list[dict[str, object]],
    seen_ids: set[str],
) -> tuple[list[ChatMessage], str]:
    """Return unseen non-bot messages oldest-first and the newest message ID."""
    parsed: list[ChatMessage] = []
    newest_id = ""

    for item in reversed(messages):
        msg_id_obj = item.get("id", "")
        msg_id = str(msg_id_obj).strip()
        if not msg_id:
            continue
        if msg_id.isdigit() and (not newest_id or int(msg_id) > int(newest_id)):
            newest_id = msg_id
        if msg_id in seen_ids:
            continue
        seen_ids.add(msg_id)

        author_obj = item.get("author")
        if not isinstance(author_obj, dict):
            continue
        if author_obj.get("bot"):
            continue
        global_name = author_obj.get("global_name")
        username = author_obj.get("username")
        author = (
            str(
                (global_name if isinstance(global_name, str) else "")
                or (username if isinstance(username, str) else "")
                or "",
            ).strip()
            or "discord"
        )
        content_obj = item.get("content", "")
        content = str(content_obj).strip()[:240]
        if not content:
            continue
        parsed.append(ChatMessage(platform="discord", author=author, text=content))

    return parsed, newest_id


class DiscordBridge:
    """Polls Discord channel messages into #lounge and posts sprint updates."""

    def __init__(self, max_queue_size: int = 100) -> None:
        """Initialize the discord bridge."""
        self.bot_token = os.getenv("DISCORD_BOT_TOKEN", "").strip()
        self.channel_id = os.getenv("DISCORD_CHANNEL_ID", "").strip()
        self.webhook_url = os.getenv("DISCORD_WEBHOOK_URL", "").strip()

        raw_interval = os.getenv("DISCORD_POLL_INTERVAL_SEC", "15").strip()
        try:
            self.poll_interval_sec = max(5.0, float(raw_interval))
        except ValueError:
            self.poll_interval_sec = 15.0

        self._queue: queue.Queue[ChatMessage] = queue.Queue(maxsize=max_queue_size)
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._seen_ids: set[str] = set()
        self._last_message_id = ""

    @property
    def can_read(self) -> bool:
        """Can read."""
        return bool(self.bot_token and self.channel_id)

    @property
    def can_post(self) -> bool:
        """Can post."""
        return bool(self.webhook_url or self.can_read)

    def start(self) -> None:
        """Start the background message-polling thread if reading is configured."""
        if not self.can_read or self._thread is not None:
            return
        stop_event = threading.Event()
        self._stop_event = stop_event
        self._thread = threading.Thread(
            target=self._poll_loop,
            args=(stop_event,),
            daemon=True,
            name="discord-chat",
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
        """Drain up to max_items queued Discord messages without blocking."""
        items: list[ChatMessage] = []
        for _ in range(max_items):
            try:
                items.append(self._queue.get_nowait())
            except queue.Empty:
                break
        return items

    def _bot_headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {
            "Authorization": f"Bot {self.bot_token}",
            "User-Agent": _USER_AGENT,
        }
        if extra:
            headers.update(extra)
        return headers

    def send_message(self, content: str) -> bool:
        """Post a message via webhook (preferred) or bot token; returns True on success."""
        if not self.can_post:
            return False
        text = content.strip()[:_MAX_MESSAGE_LEN]
        if not text:
            return False

        payload = json.dumps({"content": text}).encode()
        if self.webhook_url:
            url = self.webhook_url
            headers = {
                "Content-Type": "application/json",
                "User-Agent": _USER_AGENT,
            }
        else:
            url = f"{_DISCORD_API_BASE}/channels/{urllib.parse.quote(self.channel_id)}/messages"
            headers = self._bot_headers({"Content-Type": "application/json"})

        req = urllib.request.Request(url, data=payload, method="POST", headers=headers)  # noqa: S310 - URL schemes are validated upstream; only vetted schemes reach the opener
        try:
            with _safe_urlopen(req, 10.0) as resp:
                return bool(200 <= resp.status < 300)  # noqa: PLR2004 - tuned simulation threshold/limit, not a magic constant
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            logger.debug("[discord_bridge] send_message failed: %s", e)
            return False

    def send_message_async(self, content: str) -> None:
        """Fire-and-forget post so sprint flow never blocks on network latency."""
        if not self.can_post:
            return
        threading.Thread(
            target=self.send_message,
            args=(content,),
            daemon=True,
            name="discord-post",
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
        params: dict[str, str] = {"limit": "20"}
        if self._last_message_id:
            params["after"] = self._last_message_id
        channel = urllib.parse.quote(self.channel_id)
        return f"{_DISCORD_API_BASE}/channels/{channel}/messages?{urllib.parse.urlencode(params)}"

    def _poll_loop(self, stop_event: threading.Event) -> None:
        first_poll = True
        while not stop_event.is_set():
            try:
                req = urllib.request.Request(  # noqa: S310 - URL schemes are validated upstream; only vetted schemes reach the opener
                    self._build_read_url(),
                    headers=self._bot_headers(),
                )
                with _safe_urlopen(req, 10.0) as resp:
                    data = json.loads(resp.read().decode("utf-8"))

                messages, newest_id = _parse_messages(
                    data if isinstance(data, list) else [],
                    self._seen_ids,
                )
                if newest_id:
                    self._last_message_id = newest_id
                if len(self._seen_ids) > 500:  # noqa: PLR2004 - tuned simulation threshold/limit, not a magic constant
                    self._seen_ids = set(list(self._seen_ids)[-200:])

                # Skip historical backlog on the first poll so #lounge stays fresh.
                if not first_poll:
                    for msg in messages:
                        self._enqueue(msg)
                first_poll = False
            except Exception as e:  # noqa: BLE001 - bridges must not crash; broad catch keeps the app degraded but alive
                logger.debug("[discord_bridge] message poll failed: %s", e)

            if stop_event.wait(self.poll_interval_sec):
                return
