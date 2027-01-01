# pyright: reportMissingImports=false, reportMissingModuleSource=false
"""Read-only live chat readers for Twitch, YouTube Live, and Kick.

Configured through environment variables or the in-app Connect Account flow,
and only connects when a channel or video is explicitly provided:
- Twitch:  TWITCH_CHANNEL (uses a connected Twitch OAuth session when available)
- YouTube: YOUTUBE_VIDEO_ID (with optional pytchat, or YOUTUBE_API_KEY /
           connected YouTube OAuth session + optional YOUTUBE_LIVE_CHAT_ID)
- Kick:    KICK_CHANNEL (or KICK_CHATROOM_ID; uses connected Kick OAuth when available)
"""

import asyncio
import contextlib
import importlib
import importlib.util
import json
import logging
import os
import queue
import random
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from types import ModuleType  # noqa: TC003 - annotation is evaluated at runtime; lazy import would break it
from typing import Protocol, Self, cast
lazy from collections.abc import Callable

from dova.manager import AccountManager, load_oauth_app_config, resolve_access_token
from dova.shared.json_utils import as_dict, as_list, as_str, loads_object

_websockets_module = (
    importlib.import_module("websockets") if importlib.util.find_spec("websockets") else None
)
websockets: ModuleType | None = _websockets_module

try:
    import pytchat as _pytchat_module
except ImportError:
    _pytchat_module = None
pytchat: ModuleType | None = _pytchat_module

logger = logging.getLogger(__name__)


class _HTTPResponse(Protocol):
    """Protocol for http.client.HTTPResponse-like objects."""

    def read(self) -> bytes: ...
    def decode(self, encoding: str = "utf-8", errors: str = "strict") -> str: ...
    def __enter__(self) -> Self: ...
    def __exit__(self, *args: object) -> None: ...


class _PytchatItem(Protocol):
    """Structural view of a pytchat chat item (the library ships no type stubs)."""

    @property
    def author(self) -> object: ...
    @property
    def message(self) -> object: ...


class _PytchatItems(Protocol):
    """Structural view of pytchat's paginated live-chat item collection."""

    def sync_items(self) -> list[_PytchatItem]: ...


class _PytchatChat(Protocol):
    """Structural view of a pytchat live chat reader."""

    def is_alive(self) -> bool: ...
    def get(self) -> _PytchatItems: ...


def _pytchat_create(module: ModuleType, video_id: str) -> _PytchatChat:
    """Create a pytchat live chat reader for ``video_id``.

    ``pytchat`` ships no type stubs, so its factory is resolved via ``getattr``
    and structurally typed; a missing ``create`` attribute raises the same
    ``AttributeError`` a direct attribute access would.
    """
    create = getattr(module, "create", None)
    if create is None:
        msg = "pytchat.create is unavailable"
        raise AttributeError(msg)
    return cast("_PytchatChat", create(video_id=video_id))


def _safe_urlopen(req: urllib.request.Request, timeout: float) -> _HTTPResponse:
    """Open URL only for http/https schemes (mitigates B310)."""
    full_url = req.full_url if hasattr(req, "full_url") else req.get_full_url()
    parsed = urllib.parse.urlparse(full_url)
    if parsed.scheme not in ("http", "https"):
        msg = f"Unsafe URL scheme: {parsed.scheme}"
        raise ValueError(msg)
    return urllib.request.urlopen(req, timeout=timeout)  # nosec: B310 - validated http/https scheme above  # type: ignore[no-any-return]  # noqa: S310 - URL schemes are validated upstream; only vetted schemes reach the opener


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


def _fetch_json(
    url: str,
    timeout: float = 10.0,
    headers: dict[str, str] | None = None,
) -> dict[str, object]:
    request_headers = {"User-Agent": _USER_AGENT}
    if headers:
        request_headers.update(headers)
    req = urllib.request.Request(url, headers=request_headers)  # noqa: S310 - URL schemes are validated upstream; only vetted schemes reach the opener
    with _safe_urlopen(req, timeout) as resp:
        return loads_object(resp.read().decode("utf-8"))


def _parse_twitch_privmsg(line: str, _channel: str) -> ChatMessage | None:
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
        envelope = loads_object(raw)
    except json.JSONDecodeError:
        return None
    if envelope.get("event") != "App\\Events\\ChatMessageEvent":
        return None
    try:
        payload = loads_object(as_str(envelope.get("data", "{}")))
    except json.JSONDecodeError, TypeError:
        return None
    sender = as_dict(payload.get("sender"))
    author = as_str(sender.get("username", "")).strip()
    text = as_str(payload.get("content", "")).strip()[:240]
    if not author or not text:
        return None
    return ChatMessage(platform="kick", author=author, text=text)


class StreamChatReader:
    """Aggregates live chat messages from configured streaming platforms."""

    def __init__(
        self,
        max_queue_size: int = 200,
        account_manager: AccountManager | None = None,
    ) -> None:
        """Initialize the stream chat reader."""
        self.twitch_channel = os.getenv("TWITCH_CHANNEL", "").strip().lstrip("#").lower()
        self.youtube_video_id = os.getenv("YOUTUBE_VIDEO_ID", "").strip()
        self.youtube_api_key = os.getenv("YOUTUBE_API_KEY", "").strip()
        self.youtube_live_chat_id = os.getenv("YOUTUBE_LIVE_CHAT_ID", "").strip()
        self.kick_channel = os.getenv("KICK_CHANNEL", "").strip().lower()
        self.kick_chatroom_id = os.getenv("KICK_CHATROOM_ID", "").strip()
        self.account_manager = account_manager

        self._queue: queue.Queue[ChatMessage] = queue.Queue(maxsize=max_queue_size)
        self._stop_event = threading.Event()
        self._threads: list[threading.Thread] = []

    def _oauth_token(self, platform: str) -> str:
        return resolve_access_token(self.account_manager, platform)

    def _youtube_api_token(self) -> str:
        if self.youtube_api_key:
            return ""
        return self._oauth_token("youtube")

    def _youtube_headers(self) -> dict[str, str] | None:
        token = self._youtube_api_token()
        return {"Authorization": f"Bearer {token}"} if token else None

    def active_platforms(self) -> list[str]:
        """Return names of platforms configured via environment variables or OAuth."""
        platforms: list[str] = []
        if self.twitch_channel and websockets is not None:
            platforms.append("twitch")
        youtube_auth = bool(self.youtube_api_key or self._youtube_api_token())
        if self.youtube_video_id or (youtube_auth and self.youtube_live_chat_id):
            platforms.append("youtube")
        if (self.kick_channel or self.kick_chatroom_id) and websockets is not None:
            platforms.append("kick")
        return platforms

    def start(self) -> None:
        """Start background reader threads for each configured platform."""
        if self._threads:
            return
        stop_event = threading.Event()
        self._stop_event = stop_event

        if self.twitch_channel:
            if websockets is None:
                logger.warning("[stream_chat] Twitch requires 'websockets'; skipping.")
            else:
                self._spawn("chat-twitch", self._run_twitch, stop_event)

        youtube_auth = bool(self.youtube_api_key or self._youtube_api_token())
        if self.youtube_video_id or (youtube_auth and self.youtube_live_chat_id):
            self._spawn("chat-youtube", self._run_youtube, stop_event)

        if self.kick_channel or self.kick_chatroom_id:
            if websockets is None:
                logger.warning("[stream_chat] Kick requires 'websockets'; skipping.")
            else:
                self._spawn("chat-kick", self._run_kick, stop_event)

    def stop(self) -> None:
        """Signal all platform reader threads to exit and wait briefly for them."""
        self._stop_event.set()
        threads = self._threads
        self._threads = []
        for thread in threads:
            if thread is not threading.current_thread():
                thread.join(timeout=2.0)

    def poll_messages(self, max_items: int = 5) -> list[ChatMessage]:
        """Drain up to max_items queued viewer messages without blocking."""
        items: list[ChatMessage] = []
        for _ in range(max_items):
            try:
                items.append(self._queue.get_nowait())
            except queue.Empty:
                break
        return items

    def _spawn(
        self,
        name: str,
        target: Callable[[threading.Event], None],
        stop_event: threading.Event,
    ) -> None:
        thread = threading.Thread(
            target=target,
            args=(stop_event,),
            daemon=True,
            name=name,
        )
        self._threads.append(thread)
        thread.start()

    def _enqueue(self, msg: ChatMessage) -> None:
        try:
            self._queue.put_nowait(msg)
        except queue.Full:
            with contextlib.suppress(queue.Empty):
                self._queue.get_nowait()
            with contextlib.suppress(queue.Full):
                self._queue.put_nowait(msg)

    # --- Twitch (IRC over WebSocket, anonymous unless OAuth session is connected) ---
    def _resolve_twitch_login(self, token: str) -> str:
        if self.account_manager is None:
            return ""
        config_path = getattr(self.account_manager, "config_path", None)
        app = load_oauth_app_config("twitch", config_path)
        if not app["client_id"]:
            return ""
        try:
            data = _fetch_json(
                "https://api.twitch.tv/helix/users",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Client-Id": app["client_id"],
                },
            )
        except urllib.error.URLError, TimeoutError, OSError, ValueError:
            return ""
        users = as_list(data.get("data"))
        if not users:
            return ""
        return as_str(as_dict(users[0]).get("login", "")).strip()

    @staticmethod
    async def _wait_or_stop(stop_event: threading.Event, seconds: float) -> bool:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if stop_event.is_set():
                return True
            await asyncio.sleep(0.1)
        return stop_event.is_set()

    def _run_twitch(self, stop_event: threading.Event) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._twitch_worker(stop_event))
        finally:
            loop.close()

    async def _twitch_worker(self, stop_event: threading.Event) -> None:
        assert websockets is not None  # guarded by start() check  # noqa: S101 - runtime invariant check, not a test assertion
        nick = f"justinfan{random.randint(10000, 99999)}"  # noqa: S311 - non-crypto randomness is intentional for simulated jitter/weather
        while not stop_event.is_set():
            try:
                oauth_token = self._oauth_token("twitch")
                login = self._resolve_twitch_login(oauth_token) if oauth_token else ""
                async with websockets.connect(
                    _TWITCH_WS_URL,
                    ping_interval=30,
                    open_timeout=3,
                ) as ws:
                    if oauth_token and login:
                        await ws.send(f"PASS oauth:{oauth_token}")
                        await ws.send(f"NICK {login}")
                    else:
                        await ws.send("PASS SCHMOOPIIE")
                        await ws.send(f"NICK {nick}")
                    await ws.send(f"JOIN #{self.twitch_channel}")
                    logger.info(
                        "[stream_chat] Connected to Twitch #%s",
                        self.twitch_channel,
                    )

                    while not stop_event.is_set():
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=1.0)
                        except TimeoutError:
                            continue
                        raw = (
                            raw.decode("utf-8", errors="ignore") if isinstance(raw, bytes) else raw
                        )
                        for line in raw.splitlines():
                            if line.startswith("PING"):
                                await ws.send("PONG :tmi.twitch.tv")
                                continue
                            msg = _parse_twitch_privmsg(line, self.twitch_channel)
                            if msg is not None:
                                self._enqueue(msg)
            except Exception as e:  # noqa: BLE001 - bridges must not crash; broad catch keeps the app degraded but alive
                logger.debug(
                    "[stream_chat] Twitch disconnected (%s), retrying in 5s",
                    e,
                )
                if await self._wait_or_stop(stop_event, 5.0):
                    return

    # --- YouTube Live (pytchat if installed, else Data API v3 polling) ---
    def _run_youtube(self, stop_event: threading.Event) -> None:
        if pytchat is not None and self.youtube_video_id:
            self._youtube_pytchat_worker(stop_event)
            return
        if self.youtube_api_key or self._youtube_api_token():
            self._youtube_api_worker(stop_event)
            return
        logger.warning(
            "[stream_chat] YouTube chat needs 'pytchat' installed or "
            "YouTube OAuth/API key configured; skipping.",
        )

    def _youtube_pytchat_worker(self, stop_event: threading.Event) -> None:
        if pytchat is None:
            return
        while not stop_event.is_set():
            try:
                chat = _pytchat_create(pytchat, self.youtube_video_id)
                logger.info(
                    "[stream_chat] Connected to YouTube (%s) via pytchat",
                    self.youtube_video_id,
                )
                while chat.is_alive() and not stop_event.is_set():
                    for item in chat.get().sync_items():
                        author = str(getattr(item.author, "name", "")).strip()
                        text = str(getattr(item, "message", "")).strip()[:240]
                        if author and text:
                            self._enqueue(
                                ChatMessage(
                                    platform="youtube",
                                    author=author,
                                    text=text,
                                ),
                            )
                    if stop_event.wait(1.0):
                        return
            except Exception as e:  # noqa: BLE001 - bridges must not crash; broad catch keeps the app degraded but alive
                logger.debug(
                    "[stream_chat] YouTube pytchat error (%s), retrying in 10s",
                    e,
                )
                if stop_event.wait(10.0):
                    return

    def _resolve_youtube_chat_id(self) -> str:
        if self.youtube_live_chat_id:
            return self.youtube_live_chat_id
        params_dict = {
            "part": "liveStreamingDetails",
            "id": self.youtube_video_id,
        }
        if self.youtube_api_key:
            params_dict["key"] = self.youtube_api_key
        params = urllib.parse.urlencode(params_dict)
        data = _fetch_json(
            f"https://www.googleapis.com/youtube/v3/videos?{params}",
            headers=self._youtube_headers(),
        )
        items = as_list(data.get("items"))
        if not items:
            return ""
        first_item = as_dict(items[0])
        live_details = as_dict(first_item.get("liveStreamingDetails"))
        return as_str(live_details.get("activeLiveChatId", "")).strip()

    def _youtube_api_worker(self, stop_event: threading.Event) -> None:  # noqa: C901, PLR0912 - complexity kept to avoid a risky refactor of streaming logic; branch structure kept to avoid a risky refactor
        page_token = ""
        chat_id = ""
        while not stop_event.is_set():
            try:
                if not chat_id:
                    chat_id = self._resolve_youtube_chat_id()
                    if not chat_id:
                        logger.debug(
                            "[stream_chat] YouTube activeLiveChatId not found; retrying in 15s",
                        )
                        if stop_event.wait(15.0):
                            return
                        continue

                params_dict = {
                    "liveChatId": chat_id,
                    "part": "snippet,authorDetails",
                }
                if self.youtube_api_key:
                    params_dict["key"] = self.youtube_api_key
                if page_token:
                    params_dict["pageToken"] = page_token
                params = urllib.parse.urlencode(params_dict)
                data = _fetch_json(
                    f"https://www.googleapis.com/youtube/v3/liveChat/messages?{params}",
                    headers=self._youtube_headers(),
                )
                raw_next_page = data.get("nextPageToken")
                page_token = str(raw_next_page) if raw_next_page else ""

                for item in as_list(data.get("items")):
                    item_map = as_dict(item)
                    author_details = as_dict(item_map.get("authorDetails"))
                    author = as_str(author_details.get("displayName", "")).strip()

                    snippet = as_dict(item_map.get("snippet"))
                    text = as_str(snippet.get("displayMessage", "")).strip()[:240]

                    if author and text:
                        self._enqueue(
                            ChatMessage(platform="youtube", author=author, text=text),
                        )

                raw_polling = data.get("pollingIntervalMillis")
                polling_ms = 5000
                if isinstance(raw_polling, (int, float)):
                    polling_ms = int(raw_polling)
                elif isinstance(raw_polling, str):
                    with contextlib.suppress(ValueError):
                        polling_ms = int(raw_polling)
                wait_sec = max(2.0, polling_ms / 1000.0)
                if stop_event.wait(wait_sec):
                    return
            except Exception as e:  # noqa: BLE001 - bridges must not crash; broad catch keeps the app degraded but alive
                logger.debug("[stream_chat] YouTube API error (%s), retrying in 10s", e)
                chat_id = ""
                if stop_event.wait(10.0):
                    return

    # --- Kick (Pusher WebSocket) ---
    def _resolve_kick_chatroom_id(self) -> str:
        if self.kick_chatroom_id:
            return self.kick_chatroom_id
        url = f"https://kick.com/api/v2/channels/{urllib.parse.quote(self.kick_channel)}"
        token = self._oauth_token("kick")
        if token:
            try:
                data = _fetch_json(url, headers={"Authorization": f"Bearer {token}"})
                chatroom_raw = data.get("chatroom")
                chatroom = as_dict(chatroom_raw)
                if isinstance(chatroom_raw, dict):
                    return as_str(chatroom.get("id", "")).strip()
            except urllib.error.HTTPError:
                logger.debug(
                    "[stream_chat] Kick OAuth request rejected; retrying without auth",
                )
        data = _fetch_json(url)
        chatroom_raw = data.get("chatroom")
        chatroom = as_dict(chatroom_raw)
        if isinstance(chatroom_raw, dict):
            return as_str(chatroom.get("id", "")).strip()
        return ""

    def _run_kick(self, stop_event: threading.Event) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._kick_worker(stop_event))
        finally:
            loop.close()

    async def _kick_worker(self, stop_event: threading.Event) -> None:  # noqa: C901 - complexity kept to avoid a risky refactor of streaming logic
        chatroom_id = ""
        while not stop_event.is_set():
            try:
                if not chatroom_id:
                    chatroom_id = self._resolve_kick_chatroom_id()
                    if not chatroom_id:
                        logger.debug(
                            "[stream_chat] Kick chatroom ID not found; retrying in 10s",
                        )
                        if await self._wait_or_stop(stop_event, 10.0):
                            return
                        continue

                assert websockets is not None  # guarded by start() check  # noqa: S101 - runtime invariant check, not a test assertion
                async with websockets.connect(
                    _KICK_PUSHER_URL,
                    ping_interval=30,
                    open_timeout=3,
                ) as ws:
                    await ws.send(
                        json.dumps(
                            {
                                "event": "pusher:subscribe",
                                "data": {
                                    "auth": "",
                                    "channel": f"chatrooms.{chatroom_id}.v2",
                                },
                            },
                        ),
                    )
                    logger.info(
                        "[stream_chat] Connected to Kick chatroom %s",
                        chatroom_id,
                    )

                    last_activity = time.monotonic()
                    while not stop_event.is_set():
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=1.0)
                            last_activity = time.monotonic()
                        except TimeoutError:
                            if time.monotonic() - last_activity > 120:  # noqa: PLR2004 - tuned simulation threshold/limit, not a magic constant
                                await ws.send(
                                    json.dumps({"event": "pusher:ping", "data": {}}),
                                )
                                last_activity = time.monotonic()
                            continue

                        raw_text = (
                            raw.decode("utf-8", errors="ignore") if isinstance(raw, bytes) else raw
                        )
                        if '"pusher:ping"' in raw_text:
                            await ws.send(
                                json.dumps({"event": "pusher:pong", "data": {}}),
                            )
                            continue

                        msg = _parse_kick_event(raw_text)
                        if msg is not None:
                            self._enqueue(msg)
            except Exception as e:  # noqa: BLE001 - bridges must not crash; broad catch keeps the app degraded but alive
                logger.debug("[stream_chat] Kick disconnected (%s), retrying in 5s", e)
                if await self._wait_or_stop(stop_event, 5.0):
                    return
