# pyright: reportPrivateUsage=false
"""Deterministic coverage tests for stream_chat and mcp_context7."""

import asyncio
import importlib
import json
import logging
import queue
import threading
import urllib.error
import urllib.parse
import urllib.request
from email.message import Message
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Self, cast
lazy from collections.abc import Callable

import pytest

from dova.integrations import mcp_context7, stream_chat
from dova.integrations.stream_chat import (
    ChatMessage,
    StreamChatReader,
    _parse_kick_event,
    _parse_twitch_privmsg,
    _pytchat_create,
    _safe_urlopen,
)
lazy from dova.manager import AccountManager

_STREAM_CHAT_ENV_VARS = (
    "TWITCH_CHANNEL",
    "YOUTUBE_VIDEO_ID",
    "YOUTUBE_API_KEY",
    "YOUTUBE_LIVE_CHAT_ID",
    "KICK_CHANNEL",
    "KICK_CHATROOM_ID",
)

_YOUTUBE_MISSING_PAYLOAD_RESPONSES: list[dict[str, object]] = [
    {},
    {"items": []},
    {"items": "not-a-list"},
    {"items": ["not-a-dict"]},
    {"items": [{}]},
    {"items": [{"liveStreamingDetails": "not-a-dict"}]},
    {"items": [{"liveStreamingDetails": {"activeLiveChatId": ""}}]},
]


def _make_reader(
    monkeypatch: pytest.MonkeyPatch,
    env: dict[str, str] | None = None,
    *,
    max_queue_size: int = 200,
    account_manager: AccountManager | None = None,
) -> StreamChatReader:
    for key in _STREAM_CHAT_ENV_VARS:
        monkeypatch.delenv(key, raising=False)
    if env:
        for key, value in env.items():
            monkeypatch.setenv(key, value)
    return StreamChatReader(max_queue_size=max_queue_size, account_manager=account_manager)


def _fake_manager(config_path: Path | None = None) -> AccountManager:
    return cast("AccountManager", SimpleNamespace(config_path=config_path))


def _patch_resolve_token(monkeypatch: pytest.MonkeyPatch, token: str) -> None:
    def fake_resolve(_manager: AccountManager | None, _platform: str) -> str:
        return token

    monkeypatch.setattr(stream_chat, "resolve_access_token", fake_resolve)


def _query_params(url: str) -> dict[str, list[str]]:
    return urllib.parse.parse_qs(urllib.parse.urlparse(url).query)


class _FakeHTTPResponse:
    def __init__(self, payload: bytes) -> None:
        self._payload = payload
        self.entered = False
        self.exited = False

    def read(self) -> bytes:
        return self._payload

    def decode(self, encoding: str = "utf-8", errors: str = "strict") -> str:
        return self._payload.decode(encoding, errors)

    def __enter__(self) -> Self:
        self.entered = True
        return self

    def __exit__(self, *_args: object) -> None:
        self.exited = True


class _FakeTime:
    def __init__(self, values: list[float]) -> None:
        self._values = values
        self._index = 0

    def monotonic(self) -> float:
        if not self._values:
            return 0.0
        index = min(self._index, len(self._values) - 1)
        self._index += 1
        return self._values[index]


class _FakeAsyncio:
    def __init__(self, on_sleep: Callable[[], None] | None = None) -> None:
        self.sleeps: list[float] = []
        self._on_sleep = on_sleep

    async def sleep(self, delay: float) -> None:
        self.sleeps.append(delay)
        if self._on_sleep is not None:
            self._on_sleep()


class _ScriptedStopEvent(threading.Event):
    def __init__(self, wait_results: list[bool]) -> None:
        super().__init__()
        self._wait_results = list(wait_results)
        self.wait_calls: list[float | None] = []

    def wait(self, timeout: float | None = None) -> bool:
        self.wait_calls.append(timeout)
        result = self._wait_results.pop(0) if self._wait_results else True
        if result:
            self.set()
        return result


class _FakeWebSocket:
    def __init__(
        self,
        stop_event: threading.Event,
        incoming: list[str | bytes | BaseException],
    ) -> None:
        self.sent: list[str] = []
        self.exited = False
        self._stop_event = stop_event
        self._incoming = list(incoming)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        self.exited = True

    async def send(self, data: str) -> None:
        self.sent.append(data)

    async def recv(self) -> str | bytes:
        if self._incoming:
            item = self._incoming.pop(0)
            if isinstance(item, BaseException):
                raise item
            return item
        self._stop_event.set()
        raise TimeoutError


class _FakeWebsocketModule:
    def __init__(self, connect: object) -> None:
        self.connect = connect


class _FetchStub:
    def __init__(self, responses: list[dict[str, object] | BaseException]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[str, float, dict[str, str] | None]] = []

    def __call__(
        self,
        url: str,
        timeout: float = 10.0,
        headers: dict[str, str] | None = None,
    ) -> dict[str, object]:
        self.calls.append((url, timeout, headers))
        response = self._responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        return response


class _FakePytchatModule(ModuleType):
    create: object


class _FakePytchatItems:
    def __init__(self, items: list[object]) -> None:
        self._items = items

    def sync_items(self) -> list[object]:
        return list(self._items)


def _fake_connect_recorder(
    calls: list[tuple[str, float, float]],
    ws: _FakeWebSocket,
) -> object:
    def fake_connect(
        url: str,
        *,
        ping_interval: float,
        open_timeout: float,
    ) -> _FakeWebSocket:
        calls.append((url, ping_interval, open_timeout))
        return ws

    return fake_connect


class TestStreamChatModuleHelpers:
    def test_safe_urlopen_rejects_unsafe_scheme(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        requested: list[object] = []

        def fake_urlopen(req: object, timeout: float) -> _FakeHTTPResponse:
            requested.append((req, timeout))
            return _FakeHTTPResponse(b"{}")

        monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
        unsafe_req = urllib.request.Request(  # noqa: S310 - test unsafe scheme
            "ftp://example.com/file",
        )
        with pytest.raises(ValueError, match="Unsafe URL scheme: ftp"):
            _safe_urlopen(unsafe_req, 5.0)
        assert requested == []

    def test_safe_urlopen_allows_http_and_get_full_url_fallback(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import httpx

        calls: list[tuple[str, float]] = []

        class _FakeClient:
            def request(
                self,
                method: str,
                url: str,
                *,
                timeout: float = 1.0,
                **_kwargs: object,
            ) -> httpx.Response:
                calls.append((url, timeout))
                return httpx.Response(200, content=b"{}", request=httpx.Request(method, url))

        monkeypatch.setattr("dova.shared.http._get_client", _FakeClient)

        class _LegacyRequest:
            def get_full_url(self) -> str:
                return "http://example.com/legacy"

        https_req = urllib.request.Request("https://example.com/secure")
        legacy_req = cast("urllib.request.Request", _LegacyRequest())
        with _safe_urlopen(https_req, 2.5) as resp:
            assert resp.read() == b"{}"
        with _safe_urlopen(legacy_req, 3.0) as resp:
            assert resp.read() == b"{}"
        assert calls == [
            ("https://example.com/secure", 2.5),
            ("http://example.com/legacy", 3.0),
        ]

    def test_fetch_json_merges_headers_and_parses_objects(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import httpx

        captured: list[dict[str, str]] = []
        timeouts: list[float] = []

        class _FakeClient:
            def request(
                self,
                method: str,
                url: str,
                *,
                headers: dict[str, str] | None = None,
                timeout: float = 1.0,
                **_kwargs: object,
            ) -> httpx.Response:
                captured.append({key.lower(): value for key, value in (headers or {}).items()})
                timeouts.append(timeout)
                return httpx.Response(
                    200,
                    content=b'{"ok": true}',
                    request=httpx.Request(method, url),
                )

        monkeypatch.setattr("dova.shared.http._get_client", _FakeClient)
        data = stream_chat._fetch_json(
            "https://example.com/data",
            timeout=4.5,
            headers={"Authorization": "Bearer t"},
        )
        assert data == {"ok": True}
        assert timeouts == [4.5]
        assert captured[0]["user-agent"] == stream_chat._USER_AGENT
        assert captured[0]["authorization"] == "Bearer t"

        other = stream_chat._fetch_json("http://example.com/other")
        assert other == {"ok": True}
        assert timeouts == [4.5, 10.0]
        assert captured[1] == {"user-agent": stream_chat._USER_AGENT}

    def test_fetch_json_rejects_bad_json_and_unsafe_url(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import httpx

        class _FakeClient:
            def request(
                self,
                method: str,
                url: str,
                *,
                timeout: float = 1.0,
                **_kwargs: object,
            ) -> httpx.Response:
                assert timeout == 10.0
                return httpx.Response(
                    200,
                    content=b"not json",
                    request=httpx.Request(method, url),
                )

        monkeypatch.setattr("dova.shared.http._get_client", _FakeClient)
        # loads_object degrades to {} on invalid JSON
        assert stream_chat._fetch_json("https://example.com/bad") == {}
        with pytest.raises(ValueError, match="Unsafe URL scheme: file"):
            stream_chat._fetch_json("file:///tmp/data")

    def test_parse_twitch_privmsg_valid_and_truncates(self) -> None:
        long_text = "x" * 260
        parsed = _parse_twitch_privmsg(
            f"  :alice!alice@alice PRIVMSG #channel : {long_text}  ",
            "channel",
        )
        assert parsed == ChatMessage(
            platform="twitch",
            author="alice",
            text=(" " + long_text).strip()[:240],
        )
        short = _parse_twitch_privmsg(
            ":bob!bob@bob PRIVMSG #channel :hello world",
            "channel",
        )
        assert short == ChatMessage(platform="twitch", author="bob", text="hello world")

    @pytest.mark.parametrize(
        "line",
        [
            "not an irc message",
            ":alice!alice@alice PRIVMSG #channel",
            ":alice!alice@alice NOTICE #channel :hello",
            ":   !alice@alice PRIVMSG #channel :hi",
            ":alice!alice@alice PRIVMSG #channel :   ",
        ],
    )
    def test_parse_twitch_privmsg_invalid_returns_none(self, line: str) -> None:
        assert _parse_twitch_privmsg(line, "channel") is None

    def test_parse_kick_event_valid_and_truncated(self) -> None:
        raw = json.dumps(
            {
                "event": "App\\Events\\ChatMessageEvent",
                "data": json.dumps(
                    {
                        "sender": {"username": " alice "},
                        "content": f" {'k' * 260} ",
                    },
                ),
            },
        )
        parsed = _parse_kick_event(raw)
        assert parsed == ChatMessage(
            platform="kick",
            author="alice",
            text=(" " + "k" * 260).strip()[:240],
        )

    @pytest.mark.parametrize(
        "raw",
        [
            "{bad json",
            json.dumps({"event": "App\\Events\\OtherEvent", "data": "{}"}),
            json.dumps({"event": "App\\Events\\ChatMessageEvent", "data": "{bad"}),
            json.dumps(
                {
                    "event": "App\\Events\\ChatMessageEvent",
                    "data": json.dumps({"sender": "not-a-dict", "content": "hi"}),
                },
            ),
            json.dumps(
                {
                    "event": "App\\Events\\ChatMessageEvent",
                    "data": json.dumps({"sender": {"username": "a"}, "content": "  "}),
                },
            ),
            json.dumps({"event": "App\\Events\\ChatMessageEvent"}),
        ],
    )
    def test_parse_kick_event_invalid_returns_none(self, raw: str) -> None:
        assert _parse_kick_event(raw) is None

    def test_pytchat_create_success_and_missing_factory(self) -> None:
        module = _FakePytchatModule("fake_pytchat")
        seen: list[str] = []
        result_sentinel = object()

        def create(*, video_id: str) -> object:
            seen.append(video_id)
            return result_sentinel

        module.create = create
        assert _pytchat_create(module, "video-1") is result_sentinel
        assert seen == ["video-1"]

        empty_module = _FakePytchatModule("empty_pytchat")
        with pytest.raises(AttributeError, match=r"pytchat\.create is unavailable"):
            _pytchat_create(empty_module, "video-1")


class TestStreamChatConfigurationAndLifecycle:
    def test_init_strips_and_normalizes_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        reader = _make_reader(
            monkeypatch,
            {
                "TWITCH_CHANNEL": "  #MyChannel  ",
                "YOUTUBE_VIDEO_ID": " video-1 ",
                "YOUTUBE_API_KEY": " api-key ",
                "YOUTUBE_LIVE_CHAT_ID": " live-chat ",
                "KICK_CHANNEL": " KickUser ",
                "KICK_CHATROOM_ID": " room-1 ",
            },
        )
        assert reader.twitch_channel == "mychannel"
        assert reader.youtube_video_id == "video-1"
        assert reader.youtube_api_key == "api-key"
        assert reader.youtube_live_chat_id == "live-chat"
        assert reader.kick_channel == "kickuser"
        assert reader.kick_chatroom_id == "room-1"
        assert reader._queue.maxsize == 200

    def test_oauth_token_delegates_to_resolver(self, monkeypatch: pytest.MonkeyPatch) -> None:
        manager = _fake_manager()
        calls: list[tuple[AccountManager | None, str]] = []

        def fake_resolve(mgr: AccountManager | None, platform: str) -> str:
            calls.append((mgr, platform))
            return "token-1"

        monkeypatch.setattr(stream_chat, "resolve_access_token", fake_resolve)
        reader = _make_reader(monkeypatch, account_manager=manager)
        assert reader._oauth_token("twitch") == "token-1"
        assert calls == [(manager, "twitch")]

    def test_youtube_api_token_and_headers_with_api_key(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        def fail_resolve(_manager: AccountManager | None, _platform: str) -> str:
            msg = "resolve should not be called when API key is set"
            raise AssertionError(msg)

        monkeypatch.setattr(stream_chat, "resolve_access_token", fail_resolve)
        reader = _make_reader(monkeypatch, {"YOUTUBE_API_KEY": "api-key"})
        assert reader._youtube_api_token() == ""
        assert reader._youtube_headers() is None

    def test_youtube_api_token_and_headers_with_oauth(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _patch_resolve_token(monkeypatch, "oauth-token")
        reader = _make_reader(monkeypatch)
        assert reader._youtube_api_token() == "oauth-token"
        assert reader._youtube_headers() == {"Authorization": "Bearer oauth-token"}

        _patch_resolve_token(monkeypatch, "")
        assert reader._youtube_headers() is None

    def test_active_platforms_all_configured(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(stream_chat, "websockets", object())
        reader = _make_reader(
            monkeypatch,
            {
                "TWITCH_CHANNEL": "twitch-user",
                "YOUTUBE_VIDEO_ID": "video-1",
                "KICK_CHANNEL": "kick-user",
            },
        )
        assert reader.active_platforms() == ["twitch", "youtube", "kick"]

    def test_active_platforms_websockets_missing_hides_ws_platforms(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(stream_chat, "websockets", None)
        reader = _make_reader(
            monkeypatch,
            {
                "TWITCH_CHANNEL": "twitch-user",
                "KICK_CHATROOM_ID": "room-1",
                "YOUTUBE_VIDEO_ID": "video-1",
            },
        )
        assert reader.active_platforms() == ["youtube"]

    def test_active_platforms_youtube_auth_requires_live_chat_id(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        reader = _make_reader(monkeypatch, {"YOUTUBE_API_KEY": "api-key"})
        assert reader.active_platforms() == []
        reader = _make_reader(monkeypatch, {"YOUTUBE_LIVE_CHAT_ID": "live"})
        assert reader.active_platforms() == []

        _patch_resolve_token(monkeypatch, "oauth")
        reader = _make_reader(monkeypatch, {"YOUTUBE_LIVE_CHAT_ID": "live"})
        assert reader.active_platforms() == ["youtube"]

        reader = _make_reader(monkeypatch, {"YOUTUBE_VIDEO_ID": "video"})
        assert reader.active_platforms() == ["youtube"]

    def test_start_spawns_workers_and_stop_joins_them(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(stream_chat, "websockets", object())
        reader = _make_reader(
            monkeypatch,
            {
                "TWITCH_CHANNEL": "twitch-user",
                "YOUTUBE_VIDEO_ID": "video-1",
                "KICK_CHATROOM_ID": "room-1",
            },
        )
        calls: list[str] = []

        def make_worker(name: str) -> Callable[[threading.Event], None]:
            def worker(_event: threading.Event) -> None:
                calls.append(name)

            return worker

        monkeypatch.setattr(reader, "_run_twitch", make_worker("twitch"))
        monkeypatch.setattr(reader, "_run_youtube", make_worker("youtube"))
        monkeypatch.setattr(reader, "_run_kick", make_worker("kick"))

        reader.start()
        threads = list(reader._threads)
        assert len(threads) == 3
        assert {thread.name for thread in threads} == {
            "chat-twitch",
            "chat-youtube",
            "chat-kick",
        }
        assert all(thread.daemon for thread in threads)

        reader.start()
        assert reader._threads == threads
        reader.stop()
        assert reader._threads == []
        assert reader._stop_event.is_set()
        assert sorted(calls) == ["kick", "twitch", "youtube"]

    def test_start_skips_websocket_platforms_without_library(
        self,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        monkeypatch.setattr(stream_chat, "websockets", None)
        reader = _make_reader(
            monkeypatch,
            {
                "TWITCH_CHANNEL": "twitch-user",
                "YOUTUBE_LIVE_CHAT_ID": "live-chat",
                "YOUTUBE_API_KEY": "api-key",
                "KICK_CHATROOM_ID": "room-1",
            },
        )
        calls: list[str] = []

        def fake_youtube(_event: threading.Event) -> None:
            calls.append("youtube")

        monkeypatch.setattr(reader, "_run_youtube", fake_youtube)
        with caplog.at_level(logging.WARNING):
            reader.start()
            assert len(reader._threads) == 1
            reader.stop()
        assert calls == ["youtube"]
        messages = [record.getMessage() for record in caplog.records]
        assert any("Twitch requires 'websockets'" in message for message in messages)
        assert any("Kick requires 'websockets'" in message for message in messages)

    def test_start_without_config_spawns_nothing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        reader = _make_reader(monkeypatch)
        reader.start()
        assert reader._threads == []
        reader.stop()
        assert reader._stop_event.is_set()

    def test_stop_skips_current_thread(self, monkeypatch: pytest.MonkeyPatch) -> None:
        reader = _make_reader(monkeypatch)
        reader._threads = [threading.current_thread()]
        reader.stop()
        assert reader._stop_event.is_set()
        assert reader._threads == []

    def test_spawn_runs_named_daemon_thread(self, monkeypatch: pytest.MonkeyPatch) -> None:
        reader = _make_reader(monkeypatch)
        event = threading.Event()
        seen: list[tuple[threading.Event, bool, str]] = []

        def target(stop_event: threading.Event) -> None:
            thread = threading.current_thread()
            seen.append((stop_event, thread.daemon, thread.name))

        reader._spawn("custom-worker", target, event)
        assert len(reader._threads) == 1
        reader._threads[0].join(timeout=2.0)
        assert seen == [(event, True, "custom-worker")]

    def test_enqueue_drops_oldest_when_full(self, monkeypatch: pytest.MonkeyPatch) -> None:
        reader = _make_reader(monkeypatch, max_queue_size=2)
        first = ChatMessage(platform="twitch", author="a", text="1")
        second = ChatMessage(platform="twitch", author="b", text="2")
        third = ChatMessage(platform="twitch", author="c", text="3")
        reader._enqueue(first)
        reader._enqueue(second)
        reader._enqueue(third)
        assert reader.poll_messages() == [second, third]
        assert reader.poll_messages() == []

    def test_enqueue_suppresses_queue_empty_and_full_errors(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        class _FailingQueue(queue.Queue[ChatMessage]):
            def __init__(self) -> None:
                super().__init__()
                self.put_calls = 0
                self.get_calls = 0
                self.last_item: ChatMessage | None = None

            def put_nowait(self, item: ChatMessage) -> None:
                self.put_calls += 1
                self.last_item = item
                raise queue.Full

            def get_nowait(self) -> ChatMessage:
                self.get_calls += 1
                raise queue.Empty

        fake = _FailingQueue()
        reader = _make_reader(monkeypatch)
        monkeypatch.setattr(reader, "_queue", fake)
        message = ChatMessage(platform="twitch", author="a", text="text")
        reader._enqueue(message)
        assert fake.put_calls == 2
        assert fake.get_calls == 1
        assert fake.last_item == message

    def test_poll_messages_respects_max_items(self, monkeypatch: pytest.MonkeyPatch) -> None:
        reader = _make_reader(monkeypatch, max_queue_size=5)
        messages = [
            ChatMessage(platform="twitch", author=f"user{i}", text=str(i)) for i in range(3)
        ]
        for message in messages:
            reader._enqueue(message)
        assert reader.poll_messages(2) == messages[:2]
        assert reader.poll_messages(5) == messages[2:]
        assert reader.poll_messages() == []

    def test_wait_or_stop_returns_true_when_already_set(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        event = threading.Event()
        event.set()
        fake_asyncio = _FakeAsyncio()
        monkeypatch.setattr(stream_chat, "time", _FakeTime([0.0, 0.0]))
        monkeypatch.setattr(stream_chat, "asyncio", fake_asyncio)
        assert asyncio.run(StreamChatReader._wait_or_stop(event, 5.0)) is True
        assert fake_asyncio.sleeps == []

    def test_wait_or_stop_returns_false_after_timeout(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        event = threading.Event()
        fake_asyncio = _FakeAsyncio()
        monkeypatch.setattr(stream_chat, "time", _FakeTime([0.0, 0.0, 10.0]))
        monkeypatch.setattr(stream_chat, "asyncio", fake_asyncio)
        assert asyncio.run(StreamChatReader._wait_or_stop(event, 5.0)) is False
        assert fake_asyncio.sleeps == [0.1]

    def test_wait_or_stop_returns_true_when_event_set_during_sleep(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        event = threading.Event()
        fake_asyncio = _FakeAsyncio(on_sleep=event.set)
        monkeypatch.setattr(stream_chat, "time", _FakeTime([0.0]))
        monkeypatch.setattr(stream_chat, "asyncio", fake_asyncio)
        assert asyncio.run(StreamChatReader._wait_or_stop(event, 5.0)) is True
        assert fake_asyncio.sleeps == [0.1]


class TestStreamChatResolution:
    def test_resolve_twitch_login_without_manager(self, monkeypatch: pytest.MonkeyPatch) -> None:
        reader = _make_reader(monkeypatch)
        assert reader._resolve_twitch_login("token") == ""

    def test_resolve_twitch_login_without_client_id(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        config_calls: list[tuple[str, object]] = []
        fetch = _FetchStub([])

        def fake_config(platform: str, config_path: object = None) -> dict[str, str]:
            config_calls.append((platform, config_path))
            return {"client_id": "", "client_secret": ""}

        monkeypatch.setattr(stream_chat, "load_oauth_app_config", fake_config)
        monkeypatch.setattr(stream_chat, "_fetch_json", fetch)
        reader = _make_reader(monkeypatch, account_manager=_fake_manager(Path("cfg.json")))
        assert reader._resolve_twitch_login("token") == ""
        assert config_calls == [("twitch", Path("cfg.json"))]
        assert fetch.calls == []

    def test_resolve_twitch_login_success(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def fake_config(_platform: str, _config_path: object = None) -> dict[str, str]:
            return {"client_id": "client-id", "client_secret": "secret"}

        fetch = _FetchStub([{"data": [{"login": " Streamer "}]}])
        monkeypatch.setattr(stream_chat, "load_oauth_app_config", fake_config)
        monkeypatch.setattr(stream_chat, "_fetch_json", fetch)
        reader = _make_reader(monkeypatch, account_manager=_fake_manager())
        assert reader._resolve_twitch_login("token-1") == "Streamer"
        assert fetch.calls == [
            (
                "https://api.twitch.tv/helix/users",
                10.0,
                {"Authorization": "Bearer token-1", "Client-Id": "client-id"},
            ),
        ]

    @pytest.mark.parametrize(
        "error",
        [
            urllib.error.URLError("offline"),
            TimeoutError("timeout"),
            OSError("io failure"),
            ValueError("bad payload"),
        ],
    )
    def test_resolve_twitch_login_fetch_errors_return_empty(
        self,
        monkeypatch: pytest.MonkeyPatch,
        error: BaseException,
    ) -> None:
        def fake_config(_platform: str, _config_path: object = None) -> dict[str, str]:
            return {"client_id": "client-id", "client_secret": "secret"}

        fetch = _FetchStub([error])
        monkeypatch.setattr(stream_chat, "load_oauth_app_config", fake_config)
        monkeypatch.setattr(stream_chat, "_fetch_json", fetch)
        reader = _make_reader(monkeypatch, account_manager=_fake_manager())
        assert reader._resolve_twitch_login("token") == ""

    @pytest.mark.parametrize(
        "response",
        [
            {},
            {"data": []},
            {"data": "not-a-list"},
            {"data": [123]},
            {"data": [{"login": ""}]},
        ],
    )
    def test_resolve_twitch_login_unusable_payloads_return_empty(
        self,
        monkeypatch: pytest.MonkeyPatch,
        response: dict[str, object],
    ) -> None:
        def fake_config(_platform: str, _config_path: object = None) -> dict[str, str]:
            return {"client_id": "client-id", "client_secret": "secret"}

        fetch = _FetchStub([response])
        monkeypatch.setattr(stream_chat, "load_oauth_app_config", fake_config)
        monkeypatch.setattr(stream_chat, "_fetch_json", fetch)
        reader = _make_reader(monkeypatch, account_manager=_fake_manager())
        assert reader._resolve_twitch_login("token") == ""

    def test_resolve_youtube_chat_id_prefers_configured_id(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        fetch = _FetchStub([])
        monkeypatch.setattr(stream_chat, "_fetch_json", fetch)
        reader = _make_reader(
            monkeypatch,
            {"YOUTUBE_LIVE_CHAT_ID": "live-1", "YOUTUBE_VIDEO_ID": "video-1"},
        )
        assert reader._resolve_youtube_chat_id() == "live-1"
        assert fetch.calls == []

    def test_resolve_youtube_chat_id_uses_api_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fetch = _FetchStub(
            [{"items": [{"liveStreamingDetails": {"activeLiveChatId": " chat-1 "}}]}],
        )
        monkeypatch.setattr(stream_chat, "_fetch_json", fetch)
        reader = _make_reader(
            monkeypatch,
            {"YOUTUBE_VIDEO_ID": "video-1", "YOUTUBE_API_KEY": "api-key"},
        )
        assert reader._resolve_youtube_chat_id() == "chat-1"
        url, timeout, headers = fetch.calls[0]
        assert url.startswith("https://www.googleapis.com/youtube/v3/videos?")
        assert _query_params(url) == {
            "part": ["liveStreamingDetails"],
            "id": ["video-1"],
            "key": ["api-key"],
        }
        assert timeout == 10.0
        assert headers is None

    def test_resolve_youtube_chat_id_uses_oauth_headers(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _patch_resolve_token(monkeypatch, "oauth-token")
        fetch = _FetchStub(
            [{"items": [{"liveStreamingDetails": {"activeLiveChatId": "chat-2"}}]}],
        )
        monkeypatch.setattr(stream_chat, "_fetch_json", fetch)
        reader = _make_reader(monkeypatch, {"YOUTUBE_VIDEO_ID": "video-2"})
        assert reader._resolve_youtube_chat_id() == "chat-2"
        url, _timeout, headers = fetch.calls[0]
        params = _query_params(url)
        assert params["id"] == ["video-2"]
        assert "key" not in params
        assert headers == {"Authorization": "Bearer oauth-token"}

    @pytest.mark.parametrize("response", _YOUTUBE_MISSING_PAYLOAD_RESPONSES)
    def test_resolve_youtube_chat_id_missing_payload_returns_empty(
        self,
        monkeypatch: pytest.MonkeyPatch,
        response: dict[str, object],
    ) -> None:
        fetch = _FetchStub([response])
        monkeypatch.setattr(stream_chat, "_fetch_json", fetch)
        reader = _make_reader(monkeypatch, {"YOUTUBE_VIDEO_ID": "video-1"})
        assert reader._resolve_youtube_chat_id() == ""

    def test_resolve_kick_chatroom_id_prefers_configured_id(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        fetch = _FetchStub([])
        monkeypatch.setattr(stream_chat, "_fetch_json", fetch)
        reader = _make_reader(
            monkeypatch,
            {"KICK_CHATROOM_ID": "room-1", "KICK_CHANNEL": "chan"},
        )
        assert reader._resolve_kick_chatroom_id() == "room-1"
        assert fetch.calls == []

    def test_resolve_kick_chatroom_id_without_oauth(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _patch_resolve_token(monkeypatch, "")
        fetch = _FetchStub([{"chatroom": {"id": " room-1 "}}])
        monkeypatch.setattr(stream_chat, "_fetch_json", fetch)
        reader = _make_reader(monkeypatch, {"KICK_CHANNEL": "Streamer Name"})
        assert reader._resolve_kick_chatroom_id() == "room-1"
        url, timeout, headers = fetch.calls[0]
        assert url == "https://kick.com/api/v2/channels/streamer%20name"
        assert timeout == 10.0
        assert headers is None

    @pytest.mark.parametrize("response", [{}, {"chatroom": "not-a-dict"}, {"chatroom": []}])
    def test_resolve_kick_chatroom_id_without_oauth_bad_payload(
        self,
        monkeypatch: pytest.MonkeyPatch,
        response: dict[str, object],
    ) -> None:
        _patch_resolve_token(monkeypatch, "")
        fetch = _FetchStub([response])
        monkeypatch.setattr(stream_chat, "_fetch_json", fetch)
        reader = _make_reader(monkeypatch, {"KICK_CHANNEL": "chan"})
        assert reader._resolve_kick_chatroom_id() == ""

    def test_resolve_kick_chatroom_id_oauth_success(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _patch_resolve_token(monkeypatch, "kick-token")
        fetch = _FetchStub([{"chatroom": {"id": "42"}}])
        monkeypatch.setattr(stream_chat, "_fetch_json", fetch)
        reader = _make_reader(monkeypatch, {"KICK_CHANNEL": "chan"})
        assert reader._resolve_kick_chatroom_id() == "42"
        assert len(fetch.calls) == 1
        assert fetch.calls[0][2] == {"Authorization": "Bearer kick-token"}

    def test_resolve_kick_chatroom_id_oauth_non_dict_falls_back(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _patch_resolve_token(monkeypatch, "kick-token")
        fetch = _FetchStub(
            [{"chatroom": "invalid"}, {"chatroom": {"id": " 99 "}}],
        )
        monkeypatch.setattr(stream_chat, "_fetch_json", fetch)
        reader = _make_reader(monkeypatch, {"KICK_CHANNEL": "chan"})
        assert reader._resolve_kick_chatroom_id() == "99"
        assert len(fetch.calls) == 2
        assert fetch.calls[0][2] == {"Authorization": "Bearer kick-token"}
        assert fetch.calls[1][2] is None

    def test_resolve_kick_chatroom_id_oauth_http_error_falls_back(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _patch_resolve_token(monkeypatch, "kick-token")
        http_error = urllib.error.HTTPError(
            "https://kick.com/api/v2/channels/chan",
            401,
            "Unauthorized",
            Message(),
            None,
        )
        fetch = _FetchStub([http_error, {"chatroom": {"id": "77"}}])
        monkeypatch.setattr(stream_chat, "_fetch_json", fetch)
        reader = _make_reader(monkeypatch, {"KICK_CHANNEL": "chan"})
        assert reader._resolve_kick_chatroom_id() == "77"
        assert len(fetch.calls) == 2
        assert fetch.calls[1][2] is None

    def test_resolve_kick_chatroom_id_oauth_missing_id_returns_empty(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _patch_resolve_token(monkeypatch, "kick-token")
        fetch = _FetchStub([{"chatroom": {}}])
        monkeypatch.setattr(stream_chat, "_fetch_json", fetch)
        reader = _make_reader(monkeypatch, {"KICK_CHANNEL": "chan"})
        assert reader._resolve_kick_chatroom_id() == ""
        assert len(fetch.calls) == 1


class TestStreamChatYoutubeSelection:
    def test_run_youtube_prefers_pytchat_with_video_id(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(stream_chat, "pytchat", object())
        reader = _make_reader(monkeypatch, {"YOUTUBE_VIDEO_ID": "video-1"})
        calls: list[str] = []

        def fake_pytchat(_event: threading.Event) -> None:
            calls.append("pytchat")

        def fake_api(_event: threading.Event) -> None:
            calls.append("api")

        monkeypatch.setattr(reader, "_youtube_pytchat_worker", fake_pytchat)
        monkeypatch.setattr(reader, "_youtube_api_worker", fake_api)
        reader._run_youtube(threading.Event())
        assert calls == ["pytchat"]

    def test_run_youtube_uses_api_worker_with_api_key(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(stream_chat, "pytchat", None)
        reader = _make_reader(
            monkeypatch,
            {"YOUTUBE_VIDEO_ID": "video-1", "YOUTUBE_API_KEY": "api-key"},
        )
        calls: list[str] = []

        def fake_pytchat(_event: threading.Event) -> None:
            calls.append("pytchat")

        def fake_api(_event: threading.Event) -> None:
            calls.append("api")

        monkeypatch.setattr(reader, "_youtube_pytchat_worker", fake_pytchat)
        monkeypatch.setattr(reader, "_youtube_api_worker", fake_api)
        reader._run_youtube(threading.Event())
        assert calls == ["api"]

    def test_run_youtube_uses_api_worker_with_oauth(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(stream_chat, "pytchat", object())
        _patch_resolve_token(monkeypatch, "oauth-token")
        reader = _make_reader(monkeypatch, {"YOUTUBE_VIDEO_ID": ""})
        calls: list[str] = []

        def fake_pytchat(_event: threading.Event) -> None:
            calls.append("pytchat")

        def fake_api(_event: threading.Event) -> None:
            calls.append("api")

        monkeypatch.setattr(reader, "_youtube_pytchat_worker", fake_pytchat)
        monkeypatch.setattr(reader, "_youtube_api_worker", fake_api)
        reader._run_youtube(threading.Event())
        assert calls == ["api"]

    def test_run_youtube_skips_without_credentials(
        self,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        monkeypatch.setattr(stream_chat, "pytchat", None)
        reader = _make_reader(monkeypatch, {"YOUTUBE_VIDEO_ID": "video-1"})
        calls: list[str] = []

        def fake_pytchat(_event: threading.Event) -> None:
            calls.append("pytchat")

        def fake_api(_event: threading.Event) -> None:
            calls.append("api")

        monkeypatch.setattr(reader, "_youtube_pytchat_worker", fake_pytchat)
        monkeypatch.setattr(reader, "_youtube_api_worker", fake_api)
        with caplog.at_level(logging.WARNING):
            reader._run_youtube(threading.Event())
        assert calls == []
        assert any(
            "YouTube chat needs 'pytchat'" in record.getMessage() for record in caplog.records
        )


class TestStreamChatYoutubeWorkers:
    def test_pytchat_worker_enqueues_messages_and_returns_on_wait(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        stop = _ScriptedStopEvent([True])
        items: list[object] = [
            SimpleNamespace(author=SimpleNamespace(name=" Alice "), message=" hello "),
            SimpleNamespace(author=SimpleNamespace(), message="ignored"),
            SimpleNamespace(author=SimpleNamespace(name="Bob"), message="   "),
            SimpleNamespace(author=SimpleNamespace(name="Cara")),
        ]

        class _Chat:
            def is_alive(self) -> bool:
                return True

            def get(self) -> _FakePytchatItems:
                return _FakePytchatItems(items)

        module = _FakePytchatModule("fake_pytchat")
        create_calls: list[str] = []

        def create(*, video_id: str) -> object:
            create_calls.append(video_id)
            return _Chat()

        module.create = create
        monkeypatch.setattr(stream_chat, "pytchat", module)
        reader = _make_reader(monkeypatch, {"YOUTUBE_VIDEO_ID": "video-1"})
        reader._youtube_pytchat_worker(stop)
        assert create_calls == ["video-1"]
        assert stop.wait_calls == [1.0]
        assert reader.poll_messages() == [
            ChatMessage(platform="youtube", author="Alice", text="hello"),
        ]

    def test_pytchat_worker_loops_until_alive_false(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        stop = _ScriptedStopEvent([False])

        class _Chat:
            def __init__(self) -> None:
                self.alive_calls = 0

            def is_alive(self) -> bool:
                self.alive_calls += 1
                if self.alive_calls >= 2:
                    stop.set()
                    return False
                return True

            def get(self) -> _FakePytchatItems:
                return _FakePytchatItems([])

        chat = _Chat()
        module = _FakePytchatModule("fake_pytchat")
        create_calls: list[str] = []

        def create(*, video_id: str) -> object:
            create_calls.append(video_id)
            return chat

        module.create = create
        monkeypatch.setattr(stream_chat, "pytchat", module)
        reader = _make_reader(monkeypatch, {"YOUTUBE_VIDEO_ID": "video-2"})
        reader._youtube_pytchat_worker(stop)
        assert create_calls == ["video-2"]
        assert chat.alive_calls == 2
        assert stop.wait_calls == [1.0]
        assert reader.poll_messages() == []

    def test_pytchat_worker_retries_after_exception(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        stop = _ScriptedStopEvent([False, True])
        module = _FakePytchatModule("fake_pytchat")
        create_calls: list[str] = []

        def create(*, video_id: str) -> object:
            create_calls.append(video_id)
            msg = "pytchat failed"
            raise RuntimeError(msg)

        module.create = create
        monkeypatch.setattr(stream_chat, "pytchat", module)
        reader = _make_reader(monkeypatch, {"YOUTUBE_VIDEO_ID": "video-3"})
        reader._youtube_pytchat_worker(stop)
        assert create_calls == ["video-3", "video-3"]
        assert stop.wait_calls == [10.0, 10.0]

    def test_pytchat_worker_noops_without_pytchat(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        stop = threading.Event()
        monkeypatch.setattr(stream_chat, "pytchat", None)
        reader = _make_reader(monkeypatch, {"YOUTUBE_VIDEO_ID": "video-1"})
        reader._youtube_pytchat_worker(stop)
        assert reader.poll_messages() == []

    def test_youtube_api_worker_processes_pages_and_messages(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        reader = _make_reader(
            monkeypatch,
            {"YOUTUBE_LIVE_CHAT_ID": "chat-1", "YOUTUBE_API_KEY": "api-key"},
        )
        fetch = _FetchStub(
            [
                {
                    "nextPageToken": "tok-2",
                    "items": [
                        {
                            "authorDetails": {"displayName": " Alice "},
                            "snippet": {"displayMessage": " hello "},
                        },
                        {"authorDetails": {}, "snippet": {"displayMessage": "no author"}},
                        {"authorDetails": {"displayName": "Bob"}, "snippet": {}},
                        "bad-item",
                    ],
                    "pollingIntervalMillis": 100.5,
                },
                {
                    "nextPageToken": "",
                    "items": [
                        {
                            "authorDetails": {"displayName": "Cara"},
                            "snippet": {"displayMessage": "x" * 250},
                        },
                    ],
                    "pollingIntervalMillis": "7000",
                },
            ],
        )
        monkeypatch.setattr(stream_chat, "_fetch_json", fetch)
        stop = _ScriptedStopEvent([False, True])
        reader._youtube_api_worker(stop)
        assert len(fetch.calls) == 2
        url1, _timeout1, headers1 = fetch.calls[0]
        params1 = _query_params(url1)
        assert params1 == {
            "liveChatId": ["chat-1"],
            "part": ["snippet,authorDetails"],
            "key": ["api-key"],
        }
        assert headers1 is None
        url2, _timeout2, _headers2 = fetch.calls[1]
        params2 = _query_params(url2)
        assert params2["liveChatId"] == ["chat-1"]
        assert params2["key"] == ["api-key"]
        assert params2["pageToken"] == ["tok-2"]
        assert stop.wait_calls == [2.0, 7.0]
        assert reader.poll_messages() == [
            ChatMessage(platform="youtube", author="Alice", text="hello"),
            ChatMessage(platform="youtube", author="Cara", text="x" * 240),
        ]

    def test_youtube_api_worker_parses_polling_intervals(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        reader = _make_reader(
            monkeypatch,
            {"YOUTUBE_LIVE_CHAT_ID": "chat-1", "YOUTUBE_API_KEY": "key"},
        )
        fetch = _FetchStub(
            [
                {"items": [], "pollingIntervalMillis": 3000},
                {"items": [], "pollingIntervalMillis": "not-an-int"},
                {"items": [], "pollingIntervalMillis": None},
                {"items": [], "pollingIntervalMillis": 1500},
            ],
        )
        monkeypatch.setattr(stream_chat, "_fetch_json", fetch)
        stop = _ScriptedStopEvent([False, False, False, True])
        reader._youtube_api_worker(stop)
        assert len(fetch.calls) == 4
        assert stop.wait_calls == [3.0, 5.0, 5.0, 2.0]

    def test_youtube_api_worker_retries_chat_id_lookup(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        reader = _make_reader(
            monkeypatch,
            {"YOUTUBE_VIDEO_ID": "video-1", "YOUTUBE_API_KEY": "key"},
        )
        fetch = _FetchStub(
            [
                {"items": []},
                {"items": [{"liveStreamingDetails": {"activeLiveChatId": "chat-9"}}]},
                {"items": [], "pollingIntervalMillis": 2000},
            ],
        )
        monkeypatch.setattr(stream_chat, "_fetch_json", fetch)
        stop = _ScriptedStopEvent([False, True])
        reader._youtube_api_worker(stop)
        assert len(fetch.calls) == 3
        assert "/videos?" in fetch.calls[0][0]
        assert "/videos?" in fetch.calls[1][0]
        assert "/liveChat/messages?" in fetch.calls[2][0]
        assert _query_params(fetch.calls[2][0])["liveChatId"] == ["chat-9"]
        assert stop.wait_calls == [15.0, 2.0]

    def test_youtube_api_worker_returns_when_chat_id_wait_interrupted(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        reader = _make_reader(
            monkeypatch,
            {"YOUTUBE_VIDEO_ID": "video-1", "YOUTUBE_API_KEY": "key"},
        )
        fetch = _FetchStub([{"items": []}])
        monkeypatch.setattr(stream_chat, "_fetch_json", fetch)
        stop = _ScriptedStopEvent([True])
        reader._youtube_api_worker(stop)
        assert len(fetch.calls) == 1
        assert stop.wait_calls == [15.0]

    def test_youtube_api_worker_retries_after_fetch_exception(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        reader = _make_reader(
            monkeypatch,
            {"YOUTUBE_LIVE_CHAT_ID": "chat-1", "YOUTUBE_API_KEY": "key"},
        )
        fetch = _FetchStub(
            [
                RuntimeError("boom"),
                {"items": [], "pollingIntervalMillis": 2000},
            ],
        )
        monkeypatch.setattr(stream_chat, "_fetch_json", fetch)
        stop = _ScriptedStopEvent([False, True])
        reader._youtube_api_worker(stop)
        assert len(fetch.calls) == 2
        assert stop.wait_calls == [10.0, 2.0]

    def test_youtube_api_worker_returns_when_exception_wait_interrupted(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        reader = _make_reader(
            monkeypatch,
            {"YOUTUBE_LIVE_CHAT_ID": "chat-1", "YOUTUBE_API_KEY": "key"},
        )
        fetch = _FetchStub([RuntimeError("boom")])
        monkeypatch.setattr(stream_chat, "_fetch_json", fetch)
        stop = _ScriptedStopEvent([True])
        reader._youtube_api_worker(stop)
        assert len(fetch.calls) == 1
        assert stop.wait_calls == [10.0]

    def test_youtube_api_worker_uses_oauth_headers_without_api_key(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _patch_resolve_token(monkeypatch, "oauth-yt")
        reader = _make_reader(monkeypatch, {"YOUTUBE_LIVE_CHAT_ID": "chat-1"})
        fetch = _FetchStub([{"items": [], "pollingIntervalMillis": 2000}])
        monkeypatch.setattr(stream_chat, "_fetch_json", fetch)
        stop = _ScriptedStopEvent([True])
        reader._youtube_api_worker(stop)
        url, timeout, headers = fetch.calls[0]
        assert "key" not in _query_params(url)
        assert timeout == 10.0
        assert headers == {"Authorization": "Bearer oauth-yt"}
        assert stop.wait_calls == [2.0]

    def test_youtube_api_worker_noops_when_stopped(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        reader = _make_reader(
            monkeypatch,
            {"YOUTUBE_LIVE_CHAT_ID": "chat-1", "YOUTUBE_API_KEY": "key"},
        )
        fetch = _FetchStub([])
        monkeypatch.setattr(stream_chat, "_fetch_json", fetch)
        stop = threading.Event()
        stop.set()
        reader._youtube_api_worker(stop)
        assert fetch.calls == []


class TestStreamChatTwitchWorker:
    def test_run_twitch_runs_worker_on_new_event_loop(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        reader = _make_reader(monkeypatch)
        event = threading.Event()
        seen: list[threading.Event] = []

        async def fake_worker(stop_event: threading.Event) -> None:
            seen.append(stop_event)

        monkeypatch.setattr(reader, "_twitch_worker", fake_worker)
        reader._run_twitch(event)
        assert seen == [event]

    def test_twitch_worker_anonymous_chat_ping_and_bytes(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        stop = threading.Event()
        ws = _FakeWebSocket(
            stop,
            [
                TimeoutError("idle"),
                "PING :tmi.twitch.tv",
                ":alice!alice@alice PRIVMSG #mychan :hello world",
                b":bob!bob@bob PRIVMSG #mychan :raw bytes",
                "not a privmsg",
            ],
        )
        connect_calls: list[tuple[str, float, float]] = []
        monkeypatch.setattr(
            stream_chat,
            "websockets",
            _FakeWebsocketModule(_fake_connect_recorder(connect_calls, ws)),
        )
        reader = _make_reader(monkeypatch, {"TWITCH_CHANNEL": "mychan"})
        asyncio.run(reader._twitch_worker(stop))
        assert connect_calls == [(stream_chat._TWITCH_WS_URL, 30, 3)]
        assert ws.sent[0] == "PASS SCHMOOPIIE"
        assert ws.sent[1].startswith("NICK justinfan")
        assert ws.sent[2] == "JOIN #mychan"
        assert ws.sent[3] == "PONG :tmi.twitch.tv"
        assert reader.poll_messages() == [
            ChatMessage(platform="twitch", author="alice", text="hello world"),
            ChatMessage(platform="twitch", author="bob", text="raw bytes"),
        ]
        assert ws.exited is True

    def test_twitch_worker_authenticates_with_oauth(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _patch_resolve_token(monkeypatch, "oauth-token")
        stop = threading.Event()
        ws = _FakeWebSocket(stop, [])
        connect_calls: list[tuple[str, float, float]] = []
        monkeypatch.setattr(
            stream_chat,
            "websockets",
            _FakeWebsocketModule(_fake_connect_recorder(connect_calls, ws)),
        )
        reader = _make_reader(monkeypatch, {"TWITCH_CHANNEL": "mychan"})
        login_calls: list[str] = []

        def fake_login(token: str) -> str:
            login_calls.append(token)
            return "streamer"

        monkeypatch.setattr(reader, "_resolve_twitch_login", fake_login)
        asyncio.run(reader._twitch_worker(stop))
        assert login_calls == ["oauth-token"]
        assert ws.sent == ["PASS oauth:oauth-token", "NICK streamer", "JOIN #mychan"]

    def test_twitch_worker_falls_back_to_anonymous_when_login_missing(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _patch_resolve_token(monkeypatch, "oauth-token")
        stop = threading.Event()
        ws = _FakeWebSocket(stop, [])
        connect_calls: list[tuple[str, float, float]] = []
        monkeypatch.setattr(
            stream_chat,
            "websockets",
            _FakeWebsocketModule(_fake_connect_recorder(connect_calls, ws)),
        )
        reader = _make_reader(monkeypatch, {"TWITCH_CHANNEL": "mychan"})

        def fake_login(_token: str) -> str:
            return ""

        monkeypatch.setattr(reader, "_resolve_twitch_login", fake_login)
        asyncio.run(reader._twitch_worker(stop))
        assert ws.sent[0] == "PASS SCHMOOPIIE"
        assert ws.sent[1].startswith("NICK justinfan")
        assert ws.sent[2] == "JOIN #mychan"

    def test_twitch_worker_returns_when_reconnect_wait_interrupted(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        stop = threading.Event()
        connect_calls: list[str] = []

        def fake_connect(
            url: str,
            *,
            ping_interval: float,
            open_timeout: float,
        ) -> _FakeWebSocket:
            connect_calls.append(f"{url}:{ping_interval}:{open_timeout}")
            msg = "ws down"
            raise RuntimeError(msg)

        wait_calls: list[float] = []

        async def fake_wait(_stop_event: threading.Event, seconds: float) -> bool:
            wait_calls.append(seconds)
            return True

        monkeypatch.setattr(stream_chat, "websockets", _FakeWebsocketModule(fake_connect))
        reader = _make_reader(monkeypatch, {"TWITCH_CHANNEL": "mychan"})
        monkeypatch.setattr(reader, "_wait_or_stop", fake_wait)
        asyncio.run(reader._twitch_worker(stop))
        assert connect_calls == [f"{stream_chat._TWITCH_WS_URL}:30:3"]
        assert wait_calls == [5.0]

    def test_twitch_worker_reconnects_after_disconnect(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        stop = threading.Event()
        ws = _FakeWebSocket(stop, [])
        attempts = 0

        def fake_connect(
            _url: str,
            *,
            ping_interval: float,
            open_timeout: float,
        ) -> _FakeWebSocket:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                msg = "first connection failed"
                raise RuntimeError(msg)
            assert ping_interval == 30
            assert open_timeout == 3
            return ws

        wait_calls: list[float] = []

        async def fake_wait(_stop_event: threading.Event, seconds: float) -> bool:
            wait_calls.append(seconds)
            return False

        monkeypatch.setattr(stream_chat, "websockets", _FakeWebsocketModule(fake_connect))
        reader = _make_reader(monkeypatch, {"TWITCH_CHANNEL": "mychan"})
        monkeypatch.setattr(reader, "_wait_or_stop", fake_wait)
        asyncio.run(reader._twitch_worker(stop))
        assert attempts == 2
        assert wait_calls == [5.0]
        assert ws.sent[0] == "PASS SCHMOOPIIE"
        assert ws.exited is True

    def test_twitch_worker_reconnects_after_recv_error(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        stop = threading.Event()
        ws = _FakeWebSocket(stop, [RuntimeError("socket died")])
        connect_calls: list[tuple[str, float, float]] = []
        monkeypatch.setattr(
            stream_chat,
            "websockets",
            _FakeWebsocketModule(_fake_connect_recorder(connect_calls, ws)),
        )
        wait_calls: list[float] = []

        async def fake_wait(_stop_event: threading.Event, seconds: float) -> bool:
            wait_calls.append(seconds)
            return True

        reader = _make_reader(monkeypatch, {"TWITCH_CHANNEL": "mychan"})
        monkeypatch.setattr(reader, "_wait_or_stop", fake_wait)
        asyncio.run(reader._twitch_worker(stop))
        assert wait_calls == [5.0]
        assert ws.exited is True

    def test_twitch_worker_noops_when_stopped(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(stream_chat, "websockets", object())
        stop = threading.Event()
        stop.set()
        reader = _make_reader(monkeypatch, {"TWITCH_CHANNEL": "mychan"})
        asyncio.run(reader._twitch_worker(stop))
        assert reader.poll_messages() == []


class TestStreamChatKickWorker:
    def test_run_kick_runs_worker_on_new_event_loop(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        reader = _make_reader(monkeypatch)
        event = threading.Event()
        seen: list[threading.Event] = []

        async def fake_worker(stop_event: threading.Event) -> None:
            seen.append(stop_event)

        monkeypatch.setattr(reader, "_kick_worker", fake_worker)
        reader._run_kick(event)
        assert seen == [event]

    def test_kick_worker_subscribes_handles_events_and_heartbeats(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        stop = threading.Event()
        kick_event = json.dumps(
            {
                "event": "App\\Events\\ChatMessageEvent",
                "data": json.dumps({"sender": {"username": " alice "}, "content": " hello "}),
            },
        )
        incoming: list[str | bytes | BaseException] = [
            TimeoutError("idle-1"),
            TimeoutError("idle-2"),
            kick_event.encode(),
            json.dumps({"event": "pusher:ping", "data": {}}),
            json.dumps({"event": "other", "data": "{}"}),
        ]
        ws = _FakeWebSocket(stop, incoming)
        connect_calls: list[tuple[str, float, float]] = []
        monkeypatch.setattr(
            stream_chat,
            "websockets",
            _FakeWebsocketModule(_fake_connect_recorder(connect_calls, ws)),
        )
        monkeypatch.setattr(
            stream_chat,
            "time",
            _FakeTime([0.0, 10.0, 200.0, 200.0, 210.0, 220.0, 230.0, 240.0]),
        )
        reader = _make_reader(monkeypatch, {"KICK_CHATROOM_ID": "room-1"})
        asyncio.run(reader._kick_worker(stop))
        assert connect_calls == [(stream_chat._KICK_PUSHER_URL, 30, 3)]
        subscribe = json.loads(ws.sent[0])
        assert subscribe == {
            "event": "pusher:subscribe",
            "data": {"auth": "", "channel": "chatrooms.room-1.v2"},
        }
        sent_events = [json.loads(item) for item in ws.sent[1:]]
        assert {"event": "pusher:ping", "data": {}} in sent_events
        assert {"event": "pusher:pong", "data": {}} in sent_events
        assert reader.poll_messages() == [
            ChatMessage(platform="kick", author="alice", text="hello"),
        ]
        assert ws.exited is True

    def test_kick_worker_resolves_chatroom_after_retry(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        stop = threading.Event()
        ws = _FakeWebSocket(stop, [])
        connect_calls: list[tuple[str, float, float]] = []
        monkeypatch.setattr(
            stream_chat,
            "websockets",
            _FakeWebsocketModule(_fake_connect_recorder(connect_calls, ws)),
        )
        monkeypatch.setattr(stream_chat, "time", _FakeTime([0.0, 0.0]))
        reader = _make_reader(monkeypatch, {"KICK_CHANNEL": "chan"})
        resolve_results = ["", "room-7"]
        resolve_calls: list[str] = []

        def fake_resolve() -> str:
            result = resolve_results.pop(0) if resolve_results else ""
            resolve_calls.append(result)
            return result

        wait_calls: list[float] = []

        async def fake_wait(_stop_event: threading.Event, seconds: float) -> bool:
            wait_calls.append(seconds)
            return False

        monkeypatch.setattr(reader, "_resolve_kick_chatroom_id", fake_resolve)
        monkeypatch.setattr(reader, "_wait_or_stop", fake_wait)
        asyncio.run(reader._kick_worker(stop))
        assert resolve_calls == ["", "room-7"]
        assert wait_calls == [10.0]
        assert len(connect_calls) == 1
        subscribe = json.loads(ws.sent[0])
        assert subscribe["data"]["channel"] == "chatrooms.room-7.v2"

    def test_kick_worker_returns_when_chatroom_wait_interrupted(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        stop = threading.Event()
        connect_calls: list[tuple[str, float, float]] = []
        ws = _FakeWebSocket(stop, [])

        def fail_connect(
            url: str,
            *,
            ping_interval: float,
            open_timeout: float,
        ) -> _FakeWebSocket:
            connect_calls.append((url, ping_interval, open_timeout))
            msg = "should not connect"
            raise AssertionError(msg)

        monkeypatch.setattr(stream_chat, "websockets", _FakeWebsocketModule(fail_connect))
        reader = _make_reader(monkeypatch, {"KICK_CHANNEL": "chan"})
        resolve_calls: list[str] = []

        def fake_resolve() -> str:
            resolve_calls.append("called")
            return ""

        wait_calls: list[float] = []

        async def fake_wait(_stop_event: threading.Event, seconds: float) -> bool:
            wait_calls.append(seconds)
            return True

        monkeypatch.setattr(reader, "_resolve_kick_chatroom_id", fake_resolve)
        monkeypatch.setattr(reader, "_wait_or_stop", fake_wait)
        asyncio.run(reader._kick_worker(stop))
        assert resolve_calls == ["called"]
        assert wait_calls == [10.0]
        assert connect_calls == []
        assert ws.sent == []

    def test_kick_worker_returns_when_reconnect_wait_interrupted(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        stop = threading.Event()
        connect_calls: list[tuple[str, float, float]] = []

        def fake_connect(
            url: str,
            *,
            ping_interval: float,
            open_timeout: float,
        ) -> _FakeWebSocket:
            connect_calls.append((url, ping_interval, open_timeout))
            msg = "kick down"
            raise RuntimeError(msg)

        wait_calls: list[float] = []

        async def fake_wait(_stop_event: threading.Event, seconds: float) -> bool:
            wait_calls.append(seconds)
            return True

        monkeypatch.setattr(stream_chat, "websockets", _FakeWebsocketModule(fake_connect))
        reader = _make_reader(monkeypatch, {"KICK_CHATROOM_ID": "room-1"})
        monkeypatch.setattr(reader, "_wait_or_stop", fake_wait)
        asyncio.run(reader._kick_worker(stop))
        assert len(connect_calls) == 1
        assert wait_calls == [5.0]

    def test_kick_worker_reconnects_after_disconnect(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        stop = threading.Event()
        ws = _FakeWebSocket(stop, [])
        attempts = 0

        def fake_connect(
            _url: str,
            *,
            ping_interval: float,
            open_timeout: float,
        ) -> _FakeWebSocket:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                msg = "kick down"
                raise RuntimeError(msg)
            assert ping_interval == 30
            assert open_timeout == 3
            return ws

        wait_calls: list[float] = []

        async def fake_wait(_stop_event: threading.Event, seconds: float) -> bool:
            wait_calls.append(seconds)
            return False

        monkeypatch.setattr(stream_chat, "websockets", _FakeWebsocketModule(fake_connect))
        monkeypatch.setattr(stream_chat, "time", _FakeTime([0.0, 0.0]))
        reader = _make_reader(monkeypatch, {"KICK_CHATROOM_ID": "room-2"})
        monkeypatch.setattr(reader, "_wait_or_stop", fake_wait)
        asyncio.run(reader._kick_worker(stop))
        assert attempts == 2
        assert wait_calls == [5.0]
        assert len(ws.sent) == 1
        subscribe = json.loads(ws.sent[0])
        assert subscribe["data"]["channel"] == "chatrooms.room-2.v2"
        assert ws.exited is True

    def test_kick_worker_noops_when_stopped(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        stop = threading.Event()
        stop.set()
        reader = _make_reader(monkeypatch, {"KICK_CHATROOM_ID": "room-1"})

        def fail_resolve() -> str:
            msg = "should not resolve"
            raise AssertionError(msg)

        monkeypatch.setattr(reader, "_resolve_kick_chatroom_id", fail_resolve)
        asyncio.run(reader._kick_worker(stop))
        assert reader.poll_messages() == []


class _FakeTextContent:
    def __init__(self, text: str) -> None:
        self.text = text


class _NonTextContent:
    def __init__(self, text: str) -> None:
        self.text = text


class _FakeToolResult:
    def __init__(self, content: list[object]) -> None:
        self.content = content


class _FakeMcpSession:
    def __init__(self, responses: list[object]) -> None:
        self._responses = list(responses)
        self.initialize_calls = 0
        self.tool_calls: list[tuple[str, dict[str, object]]] = []

    async def initialize(self) -> None:
        self.initialize_calls += 1

    async def call_tool(self, name: str, arguments: dict[str, object]) -> object:
        self.tool_calls.append((name, arguments))
        if not self._responses:
            msg = "unexpected MCP tool call"
            raise AssertionError(msg)
        response = self._responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        return response


class _FakeSessionContext:
    def __init__(self, session: _FakeMcpSession) -> None:
        self.session = session
        self.entered = 0
        self.exited = 0

    async def __aenter__(self) -> _FakeMcpSession:
        self.entered += 1
        return self.session

    async def __aexit__(self, *_exc: object) -> None:
        self.exited += 1


class _FakeStdioContext:
    def __init__(self, streams: tuple[object, object]) -> None:
        self.entered = 0
        self.exited = 0
        self._streams = streams

    async def __aenter__(self) -> tuple[object, object]:
        self.entered += 1
        return self._streams

    async def __aexit__(self, *_exc: object) -> None:
        self.exited += 1


class _FakeStdioServerParameters:
    def __init__(self, *, command: str, args: list[str]) -> None:
        self.command = command
        self.args = args


class _McpRecorder:
    def __init__(self) -> None:
        self.server_params: list[object] = []
        self.stdio_contexts: list[_FakeStdioContext] = []
        self.session_contexts: list[_FakeSessionContext] = []
        self.sessions: list[_FakeMcpSession] = []
        self.ctor_args: list[tuple[object, object]] = []
        self.streams: tuple[object, object] = (object(), object())


def _install_fake_mcp(
    monkeypatch: pytest.MonkeyPatch,
    responses: list[object],
) -> _McpRecorder:
    mcp_module = importlib.import_module("mcp")
    stdio_module = importlib.import_module("mcp.client.stdio")
    types_module = importlib.import_module("mcp.types")
    recorder = _McpRecorder()

    def fake_stdio_client(params: object) -> _FakeStdioContext:
        recorder.server_params.append(params)
        context = _FakeStdioContext(recorder.streams)
        recorder.stdio_contexts.append(context)
        return context

    def fake_client_session(read: object, write: object) -> _FakeSessionContext:
        recorder.ctor_args.append((read, write))
        session = _FakeMcpSession(responses)
        recorder.sessions.append(session)
        context = _FakeSessionContext(session)
        recorder.session_contexts.append(context)
        return context

    monkeypatch.setattr(mcp_module, "ClientSession", fake_client_session)
    monkeypatch.setattr(mcp_module, "StdioServerParameters", _FakeStdioServerParameters)
    monkeypatch.setattr(stdio_module, "stdio_client", fake_stdio_client)
    monkeypatch.setattr(types_module, "TextContent", _FakeTextContent)
    return recorder


class TestMcpContext7:
    def test_query_context7_success_resolves_id_and_truncates_docs(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        recorder = _install_fake_mcp(
            monkeypatch,
            [
                _FakeToolResult([_FakeTextContent("intro /single /org/repo`,")]),
                _FakeToolResult([_FakeTextContent("D" * 1500)]),
            ],
        )
        result = asyncio.run(mcp_context7._query_context7_async("fastapi", "routing"))
        assert result == "D" * 1200
        assert len(recorder.server_params) == 1
        params = recorder.server_params[0]
        assert isinstance(params, _FakeStdioServerParameters)
        assert params.command == "npx"
        assert params.args == ["-y", "@upstash/context7-mcp@latest"]
        assert recorder.ctor_args == [(recorder.streams[0], recorder.streams[1])]
        assert recorder.stdio_contexts[0].entered == 1
        assert recorder.stdio_contexts[0].exited == 1
        assert recorder.session_contexts[0].entered == 1
        assert recorder.session_contexts[0].exited == 1
        session = recorder.sessions[0]
        assert session.initialize_calls == 1
        assert session.tool_calls == [
            ("resolve-library-id", {"libraryName": "fastapi"}),
            (
                "get-library-docs",
                {
                    "context7CompatibleLibraryID": "/org/repo",
                    "topic": "routing",
                    "tokens": 600,
                },
            ),
        ]

    def test_query_context7_handles_empty_resolve_content(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        recorder = _install_fake_mcp(monkeypatch, [_FakeToolResult([])])
        assert asyncio.run(mcp_context7._query_context7_async("fastapi", "routing")) == ""
        assert len(recorder.sessions[0].tool_calls) == 1

    def test_query_context7_ignores_non_text_resolve_content(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        recorder = _install_fake_mcp(
            monkeypatch,
            [_FakeToolResult([_NonTextContent("/org/repo")])],
        )
        assert asyncio.run(mcp_context7._query_context7_async("fastapi", "routing")) == ""
        assert len(recorder.sessions[0].tool_calls) == 1

    @pytest.mark.parametrize("raw_text", ["nothing here", "/single only", ""])
    def test_query_context7_returns_empty_without_library_id(
        self,
        monkeypatch: pytest.MonkeyPatch,
        raw_text: str,
    ) -> None:
        recorder = _install_fake_mcp(
            monkeypatch,
            [_FakeToolResult([_FakeTextContent(raw_text)])],
        )
        assert asyncio.run(mcp_context7._query_context7_async("lib", "topic")) == ""
        assert len(recorder.sessions[0].tool_calls) == 1

    def test_query_context7_returns_empty_when_docs_content_missing(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _install_fake_mcp(
            monkeypatch,
            [
                _FakeToolResult([_FakeTextContent("/org/repo")]),
                _FakeToolResult([]),
            ],
        )
        assert asyncio.run(mcp_context7._query_context7_async("fastapi", "routing")) == ""

    def test_query_context7_returns_empty_for_non_text_docs(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        recorder = _install_fake_mcp(
            monkeypatch,
            [
                _FakeToolResult([_FakeTextContent("/org/repo")]),
                _FakeToolResult([_NonTextContent("ignored")]),
            ],
        )
        assert asyncio.run(mcp_context7._query_context7_async("fastapi", "routing")) == ""
        assert len(recorder.sessions[0].tool_calls) == 2

    def test_query_context7_returns_short_docs(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _install_fake_mcp(
            monkeypatch,
            [
                _FakeToolResult([_FakeTextContent("/org/repo")]),
                _FakeToolResult([_FakeTextContent("short docs")]),
            ],
        )
        assert asyncio.run(mcp_context7._query_context7_async("fastapi", "routing")) == "short docs"

    def test_query_context7_propagates_tool_errors(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        recorder = _install_fake_mcp(monkeypatch, [RuntimeError("mcp boom")])
        with pytest.raises(RuntimeError, match="mcp boom"):
            asyncio.run(mcp_context7._query_context7_async("fastapi", "routing"))
        assert recorder.stdio_contexts[0].exited == 1
        assert recorder.session_contexts[0].exited == 1

    def test_fetch_context7_docs_returns_docs(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _install_fake_mcp(
            monkeypatch,
            [
                _FakeToolResult([_FakeTextContent("/org/repo")]),
                _FakeToolResult([_FakeTextContent("Reference docs")]),
            ],
        )
        assert mcp_context7.fetch_context7_docs("fastapi", "routing") == "Reference docs"

    def test_fetch_context7_docs_returns_empty_on_error(
        self,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        _install_fake_mcp(monkeypatch, [RuntimeError("boom")])
        with caplog.at_level(logging.WARNING):
            assert mcp_context7.fetch_context7_docs("fastapi", "routing") == ""
        assert any("fetch failed" in record.getMessage() for record in caplog.records)

    def test_fetch_context7_docs_returns_empty_on_timeout(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        async def fake_query(_library: str, _topic: str) -> str:
            msg = "timed out"
            raise TimeoutError(msg)

        monkeypatch.setattr(mcp_context7, "_query_context7_async", fake_query)
        assert mcp_context7.fetch_context7_docs("fastapi", "routing") == ""
