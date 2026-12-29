"""Read-only live chat readers for Twitch, YouTube Live, and Kick.

Configured entirely through environment variables so nothing connects unless
a channel is explicitly provided:
- Twitch:  TWITCH_CHANNEL
- YouTube: YOUTUBE_VIDEO_ID (with optional pytchat, or YOUTUBE_API_KEY +
           optional YOUTUBE_LIVE_CHAT_ID)
- Kick:    KICK_CHANNEL (or KICK_CHATROOM_ID)
"""
import asyncio
import json
import logging
import os
import queue
import random
import re
import threading
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

try:
    import websockets
except ImportError:
    import types as _types
    from typing import cast as _cast

    websockets = _cast(_types.ModuleType, None)
    del _cast, _types

try:
    import pytchat
except ImportError:
    pytchat = None

logger = logging.getLogger(__name__)

_TWITCH_WS_URL = "wss://irc-ws.chat.twitch.tv:443"
_TWITCH_PRIVMSG_RE = re.compile(r"^:(?P<user>[^!]+)![^ ]+ PRIVMSG #[^ ]+ :(?P<msg>.+)$")
_KICK_PUSHER_URL = (
    "wss://ws-us2.pusher.com/app/32cbd69e4b950bf97679"
    "?protocol=7&client=js&version=8.4.0-rc2&flash=false"
)
_USER_AGENT = "AI-Coding-ASMR-Studio/1.0"


@dataclass(frozen=True)
class ChatMessage:
    """Normalized incoming viewer message from any supported platform."""

    platform: str  # "twitch", "youtube", or "kick"
    author: str
    text: str


def _fetch_json(url: str, timeout: float = 10.0) -> dict[str, Any]:
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data: dict[str, Any] = json.loads(resp.read().decode("utf-8"))
        return data


def _parse_twitch_privmsg(line: str, channel: str) -> ChatMessage | None:
    """Parse a raw Twitch IRC PRIVMSG line into a ChatMessage, if applicable."""
    match = _TWITCH_PRIVMSG_RE.match(line.strip())
    if not match:
        return None
    author = match.group("user").strip()
    text = match.group("msg").strip()[:240]
    if not author or not text:
        return None
    return ChatMessage(platform="twitch", author=author, text=text)


def _parse_kick_event(raw: str) -> ChatMessage | None:
    """Parse a Kick Pusher ChatMessageEvent payload into a ChatMessage."""
    try:
        envelope = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if envelope.get("event") != "App\\Events\\ChatMessageEvent":
        return None
    try:
        payload = json.loads(envelope.get("data", "{}"))
    except (json.JSONDecodeError, TypeError):
        return None
    sender = payload.get("sender") or {}
    author = str(sender.get("username", "")).strip()
    text = str(payload.get("content", "")).strip()[:240]
    if not author or not text:
        return None
    return ChatMessage(platform="kick", author=author, text=text)


class StreamChatReader:
    """Aggregates live chat messages from configured streaming platforms."""

    def __init__(self, max_queue_size: int = 200):
        self.twitch_channel = os.getenv("TWITCH_CHANNEL", "").strip().lstrip("#").lower()
        self.youtube_video_id = os.getenv("YOUTUBE_VIDEO_ID", "").strip()
        self.youtube_api_key = os.getenv("YOUTUBE_API_KEY", "").strip()
        self.youtube_live_chat_id = os.getenv("YOUTUBE_LIVE_CHAT_ID", "").strip()
        self.kick_channel = os.getenv("KICK_CHANNEL", "").strip().lower()
        self.kick_chatroom_id = os.getenv("KICK_CHATROOM_ID", "").strip()

        self._queue: queue.Queue[ChatMessage] = queue.Queue(maxsize=max_queue_size)
        self._stop_event = threading.Event()
        self._threads: list[threading.Thread] = []

    def active_platforms(self) -> list[str]:
        """Return names of platforms configured via environment variables."""
        platforms: list[str] = []
        if self.twitch_channel and websockets is not None:
            platforms.append("twitch")
        if self.youtube_video_id or (self.youtube_api_key and self.youtube_live_chat_id):
            platforms.append("youtube")
        if (self.kick_channel or self.kick_chatroom_id) and websockets is not None:
            platforms.append("kick")
        return platforms

    def start(self) -> None:
        """Start background reader threads for each configured platform."""
        if self._threads:
            return
        self._stop_event.clear()

        if self.twitch_channel:
            if websockets is None:
                logger.warning("[stream_chat] Twitch requires 'websockets'; skipping.")
            else:
                self._spawn("chat-twitch", self._run_twitch)

        if self.youtube_video_id or (self.youtube_api_key and self.youtube_live_chat_id):
            self._spawn("chat-youtube", self._run_youtube)

        if self.kick_channel or self.kick_chatroom_id:
            if websockets is None:
                logger.warning("[stream_chat] Kick requires 'websockets'; skipping.")
            else:
                self._spawn("chat-kick", self._run_kick)

    def stop(self) -> None:
        """Signal all platform reader threads to exit."""
        self._stop_event.set()
        self._threads.clear()

    def poll_messages(self, max_items: int = 5) -> list[ChatMessage]:
        """Drain up to max_items queued viewer messages without blocking."""
        items: list[ChatMessage] = []
        for _ in range(max_items):
            try:
                items.append(self._queue.get_nowait())
            except queue.Empty:
                break
        return items

    def _spawn(self, name: str, target: Callable[[], None]) -> None:
        thread = threading.Thread(target=target, daemon=True, name=name)
        self._threads.append(thread)
        thread.start()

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

    # --- Twitch (anonymous IRC over WebSocket) ---
    def _run_twitch(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._twitch_worker())
        finally:
            loop.close()

    async def _twitch_worker(self) -> None:
        nick = f"justinfan{random.randint(10000, 99999)}"
        while not self._stop_event.is_set():
            try:
                async with websockets.connect(_TWITCH_WS_URL, ping_interval=30) as ws:
                    await ws.send("PASS SCHMOOPIIE")
                    await ws.send(f"NICK {nick}")
                    await ws.send(f"JOIN #{self.twitch_channel}")
                    logger.info("[stream_chat] Connected to Twitch #%s", self.twitch_channel)

                    while not self._stop_event.is_set():
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=1.0)
                        except TimeoutError:
                            continue
                        raw = raw.decode("utf-8", errors="ignore") if isinstance(raw, bytes) else raw
                        for line in raw.splitlines():
                            if line.startswith("PING"):
                                await ws.send("PONG :tmi.twitch.tv")
                                continue
                            msg = _parse_twitch_privmsg(line, self.twitch_channel)
                            if msg is not None:
                                self._enqueue(msg)
            except Exception as e:  # noqa: BLE001 - reconnect loop must survive transient network errors
                logger.debug("[stream_chat] Twitch disconnected (%s), retrying in 5s", e)
                if self._stop_event.wait(5.0):
                    return

    # --- YouTube Live (pytchat if installed, else Data API v3 polling) ---
    def _run_youtube(self) -> None:
        if pytchat is not None and self.youtube_video_id:
            self._youtube_pytchat_worker()
            return
        if self.youtube_api_key:
            self._youtube_api_worker()
            return
        logger.warning(
            "[stream_chat] YouTube chat needs 'pytchat' installed or YOUTUBE_API_KEY set; skipping."
        )

    def _youtube_pytchat_worker(self) -> None:
        while not self._stop_event.is_set():
            try:
                chat = pytchat.create(video_id=self.youtube_video_id)
                logger.info("[stream_chat] Connected to YouTube (%s) via pytchat", self.youtube_video_id)
                while chat.is_alive() and not self._stop_event.is_set():
                    for item in chat.get().sync_items():
                        author = str(getattr(item.author, "name", "")).strip()
                        text = str(getattr(item, "message", "")).strip()[:240]
                        if author and text:
                            self._enqueue(ChatMessage(platform="youtube", author=author, text=text))
                    if self._stop_event.wait(1.0):
                        return
            except Exception as e:  # noqa: BLE001 - reconnect loop must survive transient errors
                logger.debug("[stream_chat] YouTube pytchat error (%s), retrying in 10s", e)
                if self._stop_event.wait(10.0):
                    return

    def _resolve_youtube_chat_id(self) -> str:
        if self.youtube_live_chat_id:
            return self.youtube_live_chat_id
        params = urllib.parse.urlencode({
            "part": "liveStreamingDetails",
            "id": self.youtube_video_id,
            "key": self.youtube_api_key,
        })
        data = _fetch_json(f"https://www.googleapis.com/youtube/v3/videos?{params}")
        items = data.get("items") or []
        if not items:
            return ""
        return str(items[0].get("liveStreamingDetails", {}).get("activeLiveChatId", "")).strip()

    def _youtube_api_worker(self) -> None:
        page_token = ""
        chat_id = ""
        while not self._stop_event.is_set():
            try:
                if not chat_id:
                    chat_id = self._resolve_youtube_chat_id()
                    if not chat_id:
                        logger.debug("[stream_chat] YouTube activeLiveChatId not found; retrying in 15s")
                        if self._stop_event.wait(15.0):
                            return
                        continue

                params_dict = {
                    "liveChatId": chat_id,
                    "part": "snippet,authorDetails",
                    "key": self.youtube_api_key,
                }
                if page_token:
                    params_dict["pageToken"] = page_token
                params = urllib.parse.urlencode(params_dict)
                data = _fetch_json(f"https://www.googleapis.com/youtube/v3/liveChat/messages?{params}")
                page_token = data.get("nextPageToken", "")

                for item in data.get("items") or []:
                    author = str(item.get("authorDetails", {}).get("displayName", "")).strip()
                    text = str(item.get("snippet", {}).get("displayMessage", "")).strip()[:240]
                    if author and text:
                        self._enqueue(ChatMessage(platform="youtube", author=author, text=text))

                wait_sec = max(2.0, float(data.get("pollingIntervalMillis", 5000)) / 1000.0)
                if self._stop_event.wait(wait_sec):
                    return
            except Exception as e:  # noqa: BLE001 - reconnect loop must survive transient errors
                logger.debug("[stream_chat] YouTube API error (%s), retrying in 10s", e)
                chat_id = ""
                if self._stop_event.wait(10.0):
                    return

    # --- Kick (Pusher WebSocket) ---
    def _resolve_kick_chatroom_id(self) -> str:
        if self.kick_chatroom_id:
            return self.kick_chatroom_id
        data = _fetch_json(f"https://kick.com/api/v2/channels/{urllib.parse.quote(self.kick_channel)}")
        return str((data.get("chatroom") or {}).get("id", "")).strip()

    def _run_kick(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._kick_worker())
        finally:
            loop.close()

    async def _kick_worker(self) -> None:
        chatroom_id = ""
        while not self._stop_event.is_set():
            try:
                if not chatroom_id:
                    chatroom_id = self._resolve_kick_chatroom_id()
                    if not chatroom_id:
                        logger.debug("[stream_chat] Kick chatroom ID not found; retrying in 10s")
                        if self._stop_event.wait(10.0):
                            return
                        continue

                async with websockets.connect(_KICK_PUSHER_URL, ping_interval=30) as ws:
                    await ws.send(json.dumps({
                        "event": "pusher:subscribe",
                        "data": {"auth": "", "channel": f"chatrooms.{chatroom_id}.v2"},
                    }))
                    logger.info("[stream_chat] Connected to Kick chatroom %s", chatroom_id)

                    last_activity = time.monotonic()
                    while not self._stop_event.is_set():
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=1.0)
                            last_activity = time.monotonic()
                        except TimeoutError:
                            if time.monotonic() - last_activity > 120:
                                await ws.send(json.dumps({"event": "pusher:ping", "data": {}}))
                                last_activity = time.monotonic()
                            continue

                        raw_text = raw.decode("utf-8", errors="ignore") if isinstance(raw, bytes) else raw
                        if '"pusher:ping"' in raw_text:
                            await ws.send(json.dumps({"event": "pusher:pong", "data": {}}))
                            continue

                        msg = _parse_kick_event(raw_text)
                        if msg is not None:
                            self._enqueue(msg)
            except Exception as e:  # noqa: BLE001 - reconnect loop must survive transient errors
                logger.debug("[stream_chat] Kick disconnected (%s), retrying in 5s", e)
                if self._stop_event.wait(5.0):
                    return
