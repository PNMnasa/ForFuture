# pyright: reportPrivateUsage=false
"""Offline unit tests for the GitHub, Discord, and X bridges."""

import json
import logging
import os
import queue
import threading
import urllib.error
import urllib.parse
import urllib.request
from email.message import Message
from typing import TYPE_CHECKING, ClassVar, Protocol, Self, cast
from unittest.mock import patch

if TYPE_CHECKING:
    from collections.abc import Callable

import pytest

from dova.integrations import discord_bridge, github_bridge, x_bridge
from dova.integrations.discord_bridge import DiscordBridge, _parse_messages
from dova.integrations.github_bridge import GitHubBridge, _format_event, _parse_events
from dova.integrations.stream_chat import ChatMessage
from dova.integrations.x_bridge import XBridge, _parse_tweets_response


class _FakeResponse:
    def __init__(
        self,
        body: object = None,
        *,
        status: int = 200,
        headers: dict[str, str] | None = None,
    ) -> None:
        if isinstance(body, bytes):
            payload = body
        elif isinstance(body, str):
            payload = body.encode()
        else:
            payload = json.dumps(body).encode()
        self._payload = payload
        self.status = status
        self.headers: dict[str, str] = headers or {}

    def read(self) -> bytes:
        return self._payload

    def decode(self, encoding: str = "utf-8", errors: str = "strict") -> str:
        return self._payload.decode(encoding, errors)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_args: object) -> None:
        """No-op context manager exit."""


class _FakeOpener:
    def __init__(self, responses: list[_FakeResponse | Exception]) -> None:
        self.responses = responses
        self.requests: list[urllib.request.Request] = []
        self.timeouts: list[float] = []

    def __call__(self, req: urllib.request.Request, timeout: float) -> _FakeResponse:
        self.requests.append(req)
        self.timeouts.append(timeout)
        if not self.responses:
            msg = "unexpected HTTP request"
            raise AssertionError(msg)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class _ScriptedEvent(threading.Event):
    def __init__(self, waits: list[bool], *, is_set: bool = False) -> None:
        super().__init__()
        self._waits = waits
        self._is_set = is_set
        self.wait_timeouts: list[float | None] = []

    def is_set(self) -> bool:
        return self._is_set

    def wait(self, timeout: float | None = None) -> bool:
        self.wait_timeouts.append(timeout)
        if self._waits:
            return self._waits.pop(0)
        return True


class _ThreadTarget(Protocol):
    def __call__(self, *args: object) -> object: ...


class _InlineThread:
    instances: ClassVar[list[_InlineThread]] = []

    def __init__(
        self,
        *,
        target: _ThreadTarget,
        args: tuple[object, ...] = (),
        daemon: bool | None = None,
        name: str = "",
    ) -> None:
        self.target = target
        self.args = args
        self.daemon = daemon
        self.name = name
        self.started = False
        _InlineThread.instances.append(self)

    def start(self) -> None:
        self.started = True
        _ = self.target(*self.args)


class _AlwaysFullQueue(queue.Queue[ChatMessage]):
    def __init__(self) -> None:
        super().__init__(maxsize=1)
        self.put_calls = 0

    def put_nowait(self, item: ChatMessage) -> None:
        self.put_calls += 1
        if self.put_calls <= 2:
            raise queue.Full
        super().put_nowait(item)

    def get_nowait(self) -> ChatMessage:
        raise queue.Empty


class _UrlOnlyRequest:
    def __init__(self, url: str) -> None:
        self._url = url

    def get_full_url(self) -> str:
        return self._url


def _empty_token(_manager: object, _platform: str) -> str:
    return ""


def _http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        "https://api.github.com",
        code,
        "error",
        Message(),
        None,
    )


def _request_json(req: urllib.request.Request) -> dict[str, object]:
    data = req.data
    assert isinstance(data, bytes)
    return cast("dict[str, object]", json.loads(data.decode()))


_OPENERS: list[Callable[[urllib.request.Request, float], object]] = [
    github_bridge._safe_urlopen,
    discord_bridge._safe_urlopen,
    x_bridge._safe_urlopen,
]


@pytest.mark.parametrize("opener", _OPENERS)
def test_safe_urlopen_allows_http_and_https(
    opener: Callable[[urllib.request.Request, float], object],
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

    with patch("dova.shared.http._get_client", return_value=_FakeClient()):
        for scheme in ("http", "https"):
            req = urllib.request.Request(f"{scheme}://example.com/path")  # noqa: S310 - test URL scheme validation
            resp = opener(req, 3.5)
            assert resp is not None

    assert calls == [
        ("http://example.com/path", 3.5),
        ("https://example.com/path", 3.5),
    ]


@pytest.mark.parametrize("opener", _OPENERS)
@pytest.mark.parametrize("url", ["ftp://example.com/x", "file:///etc/passwd"])
def test_safe_urlopen_rejects_unsafe_schemes(
    opener: Callable[[urllib.request.Request, float], object],
    url: str,
) -> None:
    with pytest.raises(ValueError, match="Unsafe URL scheme"):
        opener(urllib.request.Request(url), 1.0)  # noqa: S310 - test URL scheme validation


@pytest.mark.parametrize("opener", _OPENERS)
def test_safe_urlopen_accepts_request_without_full_url(
    opener: Callable[[urllib.request.Request, float], object],
) -> None:
    import httpx

    seen: list[tuple[str, float]] = []

    class _FakeClient:
        def request(
            self,
            method: str,
            url: str,
            *,
            timeout: float = 1.0,
            **_kwargs: object,
        ) -> httpx.Response:
            seen.append((url, timeout))
            return httpx.Response(200, content=b"{}", request=httpx.Request(method, url))

    legacy = cast("urllib.request.Request", _UrlOnlyRequest("https://example.com"))
    with patch("dova.shared.http._get_client", return_value=_FakeClient()):
        assert opener(legacy, 2.5) is not None
    assert seen == [("https://example.com", 2.5)]


# ---------------------------------------------------------------------------
# GitHub bridge
# ---------------------------------------------------------------------------


def test_github_format_event_issues_and_pull_requests() -> None:
    long_title = "T" * 200
    issue = _format_event(
        {
            "type": "IssuesEvent",
            "actor": {"login": "  alice  "},
            "payload": {
                "action": "opened",
                "issue": {"title": long_title, "number": 7},
            },
        },
    )
    assert issue is not None
    assert issue.platform == "github"
    assert issue.author == "alice"
    assert issue.text == f"opened issue #7: {'T' * 120}"

    default_issue = _format_event({"type": "IssuesEvent"})
    assert default_issue is not None
    assert default_issue.author == "github"
    assert default_issue.text == "updated issue #: "

    pull = _format_event(
        {
            "type": "PullRequestEvent",
            "actor": {"login": "bob"},
            "payload": {
                "action": "closed",
                "pull_request": {"title": "  Fix  ", "number": 12},
            },
        },
    )
    assert pull is not None
    assert pull.author == "bob"
    assert pull.text == "closed PR #12: Fix"

    default_pull = _format_event({"type": "PullRequestEvent", "payload": {}})
    assert default_pull is not None
    assert default_pull.text == "updated PR #: "


def test_github_format_event_comments_and_simple_events() -> None:
    body = "line one\nline two " + "x" * 200
    comment = _format_event(
        {
            "type": "IssueCommentEvent",
            "actor": {"login": "carol"},
            "payload": {"issue": {"number": 3}, "comment": {"body": body}},
        },
    )
    assert comment is not None
    expected_body = body.strip().replace("\n", " ")[:120]
    assert comment.text == f"commented on #3: {expected_body}"
    assert "\n" not in comment.text

    empty_comment = _format_event({"type": "IssueCommentEvent"})
    assert empty_comment is not None
    assert empty_comment.text == "commented on #: "

    watch = _format_event({"type": "WatchEvent", "actor": {"login": "dave"}})
    assert watch is not None
    assert watch.text == "starred the repository ⭐"
    fork = _format_event({"type": "ForkEvent", "actor": {"login": "erin"}})
    assert fork is not None
    assert fork.text == "forked the repository"


def test_github_format_event_push_variants_and_unknown() -> None:
    zero = _format_event(
        {"type": "PushEvent", "payload": {"ref": "refs/heads/main", "commits": []}},
    )
    assert zero is not None
    assert zero.text == "pushed to main"

    one = _format_event(
        {
            "type": "PushEvent",
            "payload": {"ref": "refs/heads/dev", "commits": [{"id": "a"}]},
        },
    )
    assert one is not None
    assert one.text == "pushed 1 commit to dev"

    two = _format_event(
        {
            "type": "PushEvent",
            "payload": {"ref": "refs/tags/v1", "commits": [{}, {}]},
        },
    )
    assert two is not None
    assert two.text == "pushed 2 commits to refs/tags/v1"

    assert _format_event({"type": "CreateEvent"}) is None
    assert _format_event({}) is None


def test_github_parse_events_filters_seen_missing_and_unknown() -> None:
    events: list[object] = [
        {
            "id": "3",
            "type": "PushEvent",
            "actor": {"login": "c"},
            "payload": {"ref": "refs/heads/main", "commits": []},
        },
        "not-a-dict",
        {"id": "", "type": "WatchEvent"},
        {"id": "2", "type": "WatchEvent", "actor": {"login": "b"}},
        {"id": "1", "type": "ForkEvent", "actor": {"login": "a"}},
        {"id": "4", "type": "UnknownEvent"},
    ]
    seen: set[str] = {"1"}
    messages = _parse_events(events, seen)
    assert [(m.author, m.text) for m in messages] == [
        ("b", "starred the repository ⭐"),
        ("c", "pushed to main"),
    ]
    assert seen == {"1", "2", "3", "4"}


def test_github_env_parsing_and_capabilities() -> None:
    with patch.dict(os.environ, {}, clear=True):
        bridge = GitHubBridge()
        assert bridge.repo == ""
        assert bridge.token == ""
        assert bridge.poll_interval_sec == 30.0
        assert not bridge.can_read
        assert not bridge.can_post

    with patch.dict(os.environ, {"GITHUB_POLL_INTERVAL_SEC": "bad"}, clear=True):
        assert GitHubBridge().poll_interval_sec == 30.0

    with patch.dict(os.environ, {"GITHUB_POLL_INTERVAL_SEC": "1"}, clear=True):
        assert GitHubBridge().poll_interval_sec == 15.0

    env = {
        "GITHUB_REPO": " /owner/repo/ ",
        "GITHUB_TOKEN": " tok ",
        "GITHUB_POLL_INTERVAL_SEC": "99",
    }
    with patch.dict(os.environ, env, clear=True):
        bridge = GitHubBridge()
        assert bridge.repo == "owner/repo"
        assert bridge.token == "tok"
        assert bridge.poll_interval_sec == 99.0
        assert bridge.can_read
        assert bridge.can_post

    with patch.dict(os.environ, {"GITHUB_REPO": "noslash"}, clear=True):
        bridge = GitHubBridge()
        assert not bridge.can_read
        assert not bridge.can_post


def test_github_tokens_and_headers() -> None:
    calls: list[tuple[object, str]] = []

    def fake_resolve(manager: object, platform: str) -> str:
        calls.append((manager, platform))
        return "oauth-token"

    with (
        patch.dict(os.environ, {"GITHUB_REPO": "owner/repo"}, clear=True),
        patch("dova.integrations.github_bridge.resolve_access_token", new=fake_resolve),
    ):
        oauth_bridge = GitHubBridge()
        assert oauth_bridge._effective_token() == "oauth-token"
        assert oauth_bridge.can_post
        headers = oauth_bridge._headers()
        assert headers == {
            "Accept": "application/vnd.github+json",
            "User-Agent": "AI-Coding-ASMR-Studio/1.0",
            "X-GitHub-Api-Version": "2022-11-28",
            "Authorization": "Bearer oauth-token",
        }
        extra = oauth_bridge._headers({"X-Test": "yes"})
        assert extra["X-Test"] == "yes"
        assert calls == [(None, "github")] * 4

    with (
        patch.dict(
            os.environ,
            {"GITHUB_REPO": "owner/repo", "GITHUB_TOKEN": "env-token"},
            clear=True,
        ),
        patch("dova.integrations.github_bridge.resolve_access_token", new=fake_resolve),
    ):
        calls.clear()
        env_bridge = GitHubBridge()
        assert env_bridge._effective_token() == "env-token"
        assert env_bridge.can_post
        assert calls == []

    with (
        patch.dict(os.environ, {"GITHUB_REPO": "owner/repo"}, clear=True),
        patch("dova.integrations.github_bridge.resolve_access_token", new=_empty_token),
    ):
        no_token = GitHubBridge()
        assert no_token._effective_token() == ""
        assert not no_token.can_post
        assert "Authorization" not in no_token._headers()


def test_github_start_stop_and_poll_messages() -> None:
    with patch.dict(os.environ, {}, clear=True):
        inactive = GitHubBridge()
        inactive.start()
        assert inactive._thread is None
        inactive.stop()
        assert inactive._thread is None

    with patch.dict(os.environ, {"GITHUB_REPO": "owner/repo"}, clear=True):
        bridge = GitHubBridge()
        for index in range(3):
            bridge._queue.put_nowait(ChatMessage("github", "a", str(index)))
        assert [m.text for m in bridge.poll_messages(2)] == ["0", "1"]
        assert [m.text for m in bridge.poll_messages()] == ["2"]
        assert bridge.poll_messages() == []

        started = threading.Event()

        def fake_poll(_stop_event: threading.Event) -> None:
            started.set()

        with patch.object(bridge, "_poll_loop", new=fake_poll):
            bridge.start()
            first_thread = bridge._thread
            assert first_thread is not None
            assert started.wait(1.0)
            bridge.start()
            second_thread = bridge._thread
            assert second_thread is first_thread
            bridge.stop()
            bridge.stop()
            assert bridge._thread is None

        current_bridge = GitHubBridge()
        current_bridge._thread = threading.current_thread()
        current_bridge.stop()
        assert current_bridge._thread is None


def test_github_create_issue_payload_and_success() -> None:
    env = {"GITHUB_REPO": "owner/repo", "GITHUB_TOKEN": "tok"}
    opener = _FakeOpener(
        [
            _FakeResponse({"html_url": "https://github.com/owner/repo/issues/5"}),
            _FakeResponse({"html_url": ""}),
            _FakeResponse({}),
        ],
    )
    with (
        patch.dict(os.environ, env, clear=True),
        patch("dova.integrations.github_bridge._safe_urlopen", new=opener),
    ):
        bridge = GitHubBridge()
        title = "  " + "T" * 300 + "  "
        url = bridge.create_issue(title, "  Body  ", ["bug", "sprint"])
        assert url == "https://github.com/owner/repo/issues/5"
        assert bridge.create_issue("T", "B") is None
        assert bridge.create_issue("T", "B") is None

    assert opener.timeouts == [10.0, 10.0, 10.0]
    req = opener.requests[0]
    assert req.full_url == "https://api.github.com/repos/owner/repo/issues"
    assert req.get_method() == "POST"
    assert req.get_header("Authorization") == "Bearer tok"
    assert req.get_header("Content-type") == "application/json"
    assert req.get_header("Accept") == "application/vnd.github+json"
    assert req.get_header("X-github-api-version") == "2022-11-28"
    assert req.get_header("User-agent") == "AI-Coding-ASMR-Studio/1.0"
    assert _request_json(req) == {
        "title": "T" * 240,
        "body": "Body",
        "labels": ["bug", "sprint"],
    }
    assert _request_json(opener.requests[1]) == {"title": "T", "body": "B"}


@pytest.mark.parametrize(
    "error",
    [
        urllib.error.URLError("down"),
        TimeoutError("slow"),
        OSError("io"),
    ],
)
def test_github_create_issue_returns_none_on_errors(
    error: Exception,
    caplog: pytest.LogCaptureFixture,
) -> None:
    env = {"GITHUB_REPO": "owner/repo", "GITHUB_TOKEN": "tok"}
    caplog.set_level(logging.DEBUG, logger="dova.integrations.github_bridge")
    with (
        patch.dict(os.environ, env, clear=True),
        patch(
            "dova.integrations.github_bridge._safe_urlopen",
            new=_FakeOpener([error]),
        ),
    ):
        assert GitHubBridge().create_issue("T", "B") is None
    assert any("create_issue failed" in rec.getMessage() for rec in caplog.records)


def test_github_create_issue_handles_invalid_json_body(
    caplog: pytest.LogCaptureFixture,
) -> None:
    env = {"GITHUB_REPO": "owner/repo", "GITHUB_TOKEN": "tok"}
    caplog.set_level(logging.DEBUG, logger="dova.integrations.github_bridge")
    with (
        patch.dict(os.environ, env, clear=True),
        patch(
            "dova.integrations.github_bridge._safe_urlopen",
            new=_FakeOpener([_FakeResponse("{not json")]),
        ),
    ):
        assert GitHubBridge().create_issue("T", "B") is None
    assert any("create_issue failed" in rec.getMessage() for rec in caplog.records)


def test_github_create_issue_async() -> None:
    _InlineThread.instances.clear()
    with (
        patch.dict(os.environ, {"GITHUB_REPO": "owner/repo"}, clear=True),
        patch("threading.Thread", new=_InlineThread),
    ):
        bridge = GitHubBridge()
        assert bridge.create_issue("T", "B") is None
        bridge.create_issue_async("T", "B")
    assert _InlineThread.instances == []

    env = {"GITHUB_REPO": "owner/repo", "GITHUB_TOKEN": "tok"}
    opener = _FakeOpener([_FakeResponse({"html_url": "https://github.com/o/r/issues/1"})])
    _InlineThread.instances.clear()
    with (
        patch.dict(os.environ, env, clear=True),
        patch("dova.integrations.github_bridge._safe_urlopen", new=opener),
        patch("threading.Thread", new=_InlineThread),
    ):
        bridge = GitHubBridge()
        bridge.create_issue_async("Async", "Body", ["label"])
    assert len(_InlineThread.instances) == 1
    thread = _InlineThread.instances[0]
    assert thread.name == "github-issue"
    assert thread.started
    assert thread.daemon is True
    assert len(opener.requests) == 1
    request = opener.requests[0]
    assert request.full_url.endswith("/repos/owner/repo/issues")
    assert _request_json(request)["labels"] == ["label"]


def test_github_enqueue_full_and_suppressed_queue_errors() -> None:
    with patch.dict(os.environ, {}, clear=True):
        bridge = GitHubBridge(max_queue_size=1)
        first = ChatMessage("github", "a", "first")
        second = ChatMessage("github", "b", "second")
        bridge._enqueue(first)
        bridge._enqueue(second)
        assert bridge.poll_messages() == [second]

        bridge._queue = _AlwaysFullQueue()
        bridge._enqueue(ChatMessage("github", "c", "third"))
        assert bridge._queue.empty()


def test_github_poll_loop_first_and_subsequent_polls() -> None:
    env = {
        "GITHUB_REPO": "owner/repo",
        "GITHUB_TOKEN": "tok",
        "GITHUB_POLL_INTERVAL_SEC": "20",
    }
    first_events: list[object] = [
        {"id": "1", "type": "WatchEvent", "actor": {"login": "alice"}},
    ]
    second_events: list[object] = [
        {
            "id": "2",
            "type": "PushEvent",
            "actor": {"login": "bob"},
            "payload": {"ref": "refs/heads/main", "commits": [{}]},
        },
        {"id": "1", "type": "WatchEvent", "actor": {"login": "alice"}},
    ]
    opener = _FakeOpener(
        [
            _FakeResponse(first_events, headers={"ETag": "etag-1"}),
            _FakeResponse(second_events),
        ],
    )
    stop = _ScriptedEvent([False, True])
    with (
        patch.dict(os.environ, env, clear=True),
        patch("dova.integrations.github_bridge._safe_urlopen", new=opener),
    ):
        bridge = GitHubBridge()
        bridge._poll_loop(stop)

    assert len(opener.requests) == 2
    first_req, second_req = opener.requests
    assert first_req.full_url == "https://api.github.com/repos/owner/repo/events?per_page=15"
    assert first_req.get_header("If-none-match") is None
    assert second_req.get_header("If-none-match") == "etag-1"
    assert second_req.get_header("Authorization") == "Bearer tok"
    assert bridge._etag == "etag-1"
    assert bridge._seen_ids == {"1", "2"}
    assert stop.wait_timeouts == [20.0, 20.0]
    assert [(m.platform, m.author, m.text) for m in bridge.poll_messages()] == [
        ("github", "bob", "pushed 1 commit to main"),
    ]


def test_github_poll_loop_trims_seen_ids_and_stops() -> None:
    env = {"GITHUB_REPO": "owner/repo", "GITHUB_POLL_INTERVAL_SEC": "20"}
    opener = _FakeOpener([_FakeResponse([])])
    stop = _ScriptedEvent([True])
    with (
        patch.dict(os.environ, env, clear=True),
        patch("dova.integrations.github_bridge._safe_urlopen", new=opener),
    ):
        bridge = GitHubBridge()
        bridge._seen_ids = {str(index) for index in range(505)}
        bridge._poll_loop(stop)
    assert len(bridge._seen_ids) == 200
    assert bridge.poll_messages() == []
    assert stop.wait_timeouts == [20.0]


def test_github_poll_loop_http_errors(caplog: pytest.LogCaptureFixture) -> None:
    env = {"GITHUB_REPO": "owner/repo"}
    caplog.set_level(logging.DEBUG, logger="dova.integrations.github_bridge")

    with (
        patch.dict(os.environ, env, clear=True),
        patch(
            "dova.integrations.github_bridge._safe_urlopen",
            new=_FakeOpener([_http_error(304)]),
        ),
    ):
        GitHubBridge()._poll_loop(_ScriptedEvent([True]))
    assert caplog.records == []

    with (
        patch.dict(os.environ, env, clear=True),
        patch(
            "dova.integrations.github_bridge._safe_urlopen",
            new=_FakeOpener([_http_error(500)]),
        ),
    ):
        GitHubBridge()._poll_loop(_ScriptedEvent([True]))
    assert any("event poll HTTP error" in rec.getMessage() for rec in caplog.records)


def test_github_poll_loop_generic_error_and_stopped(caplog: pytest.LogCaptureFixture) -> None:
    env = {"GITHUB_REPO": "owner/repo"}
    caplog.set_level(logging.DEBUG, logger="dova.integrations.github_bridge")

    with (
        patch.dict(os.environ, env, clear=True),
        patch(
            "dova.integrations.github_bridge._safe_urlopen",
            new=_FakeOpener([RuntimeError("boom")]),
        ),
    ):
        stop = _ScriptedEvent([True])
        GitHubBridge()._poll_loop(stop)
    assert stop.wait_timeouts == [30.0]
    assert any("event poll failed" in rec.getMessage() for rec in caplog.records)

    opener = _FakeOpener([])
    with (
        patch.dict(os.environ, env, clear=True),
        patch("dova.integrations.github_bridge._safe_urlopen", new=opener),
    ):
        stopped = _ScriptedEvent([], is_set=True)
        GitHubBridge()._poll_loop(stopped)
    assert opener.requests == []
    assert stopped.wait_timeouts == []


# ---------------------------------------------------------------------------
# Discord bridge
# ---------------------------------------------------------------------------


def test_discord_parse_messages_handles_ids_authors_and_content() -> None:
    raw: list[dict[str, object]] = [
        {
            "id": "12",
            "content": " newest ",
            "author": {"global_name": "  ", "username": "ignored"},
        },
        {"id": "9", "content": "x" * 300, "author": {"username": "alice"}},
        {
            "id": "nonnumeric",
            "content": "numericless",
            "author": {"global_name": "NonNum", "username": "nn"},
        },
        {"id": "", "content": "missing id", "author": {"username": "missing"}},
        {"id": "7", "content": "bot", "author": {"username": "bot", "bot": True}},
        {"id": "6", "content": "", "author": {"username": "empty"}},
        {"id": "5", "content": "bad author", "author": "not-a-dict"},
        {"id": "4", "content": "no author"},
        {"id": "3", "content": "first", "author": {"username": "bob"}},
    ]
    seen: set[str] = set()
    messages, newest = _parse_messages(raw, seen)
    assert newest == "12"
    assert [(m.platform, m.author, m.text) for m in messages] == [
        ("discord", "bob", "first"),
        ("discord", "NonNum", "numericless"),
        ("discord", "alice", "x" * 240),
        ("discord", "discord", "newest"),
    ]
    again, newest_again = _parse_messages(raw, seen)
    assert again == []
    assert newest_again == "12"


def test_discord_parse_messages_default_author_and_empty_content() -> None:
    raw: list[dict[str, object]] = [
        {"id": "1", "content": "anon", "author": {}},
        {"id": "2", "content": "   ", "author": {"username": "x"}},
        {"id": "3", "content": "named", "author": {"username": "  alice  "}},
    ]
    messages, newest = _parse_messages(raw, set())
    assert [(m.author, m.text) for m in messages] == [
        ("alice", "named"),
        ("discord", "anon"),
    ]
    assert newest == "3"


def test_discord_env_parsing_and_capabilities() -> None:
    with patch.dict(os.environ, {}, clear=True):
        bridge = DiscordBridge()
        assert bridge.poll_interval_sec == 15.0
        assert not bridge.can_read
        assert not bridge.can_post

    with patch.dict(os.environ, {"DISCORD_POLL_INTERVAL_SEC": "bad"}, clear=True):
        assert DiscordBridge().poll_interval_sec == 15.0

    with patch.dict(os.environ, {"DISCORD_POLL_INTERVAL_SEC": "1"}, clear=True):
        assert DiscordBridge().poll_interval_sec == 5.0

    env = {
        "DISCORD_BOT_TOKEN": " tok ",
        "DISCORD_CHANNEL_ID": " 123 ",
        "DISCORD_WEBHOOK_URL": " https://discord.com/api/webhooks/1/tok ",
        "DISCORD_POLL_INTERVAL_SEC": "42",
    }
    with patch.dict(os.environ, env, clear=True):
        bridge = DiscordBridge()
        assert bridge.bot_token == "tok"
        assert bridge.channel_id == "123"
        assert bridge.webhook_url == "https://discord.com/api/webhooks/1/tok"
        assert bridge.poll_interval_sec == 42.0
        assert bridge.can_read
        assert bridge.can_post

    webhook_env = {"DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/1/tok"}
    with patch.dict(os.environ, webhook_env, clear=True):
        webhook_only = DiscordBridge()
        assert not webhook_only.can_read
        assert webhook_only.can_post

    with patch.dict(
        os.environ,
        {"DISCORD_BOT_TOKEN": "tok", "DISCORD_CHANNEL_ID": "123"},
        clear=True,
    ):
        bot_only = DiscordBridge()
        assert bot_only.can_read
        assert bot_only.can_post

    with patch.dict(os.environ, {"DISCORD_BOT_TOKEN": "tok"}, clear=True):
        assert not DiscordBridge().can_read
    with patch.dict(os.environ, {"DISCORD_CHANNEL_ID": "123"}, clear=True):
        assert not DiscordBridge().can_read


def test_discord_bot_headers_and_read_url() -> None:
    env = {"DISCORD_BOT_TOKEN": "tok", "DISCORD_CHANNEL_ID": "chan 1"}
    with patch.dict(os.environ, env, clear=True):
        bridge = DiscordBridge()
        assert bridge._bot_headers() == {
            "Authorization": "Bot tok",
            "User-Agent": "AI-Coding-ASMR-Studio/1.0",
        }
        with_extra = bridge._bot_headers({"Content-Type": "application/json"})
        assert with_extra["Content-Type"] == "application/json"

        parsed = urllib.parse.urlparse(bridge._build_read_url())
        assert parsed.path == "/api/v10/channels/chan%201/messages"
        assert urllib.parse.parse_qs(parsed.query) == {"limit": ["20"]}

        bridge._last_message_id = "999"
        parsed_after = urllib.parse.urlparse(bridge._build_read_url())
        assert urllib.parse.parse_qs(parsed_after.query) == {
            "limit": ["20"],
            "after": ["999"],
        }


def test_discord_send_message_webhook_and_bot_paths() -> None:
    webhook_env = {"DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/1/tok"}
    opener = _FakeOpener(
        [
            _FakeResponse(status=204),
            _FakeResponse(status=200),
            _FakeResponse(status=300),
        ],
    )
    with (
        patch.dict(os.environ, webhook_env, clear=True),
        patch("dova.integrations.discord_bridge._safe_urlopen", new=opener),
    ):
        bridge = DiscordBridge()
        assert bridge.send_message("  hello  ")
        assert bridge.send_message("x" * 2100)
        assert not bridge.send_message("ignored status")

    assert opener.timeouts == [10.0, 10.0, 10.0]
    req = opener.requests[0]
    assert req.full_url == "https://discord.com/api/webhooks/1/tok"
    assert req.get_method() == "POST"
    assert req.get_header("Content-type") == "application/json"
    assert req.get_header("User-agent") == "AI-Coding-ASMR-Studio/1.0"
    assert req.get_header("Authorization") is None
    assert _request_json(req) == {"content": "hello"}
    assert _request_json(opener.requests[1]) == {"content": "x" * 2000}

    bot_env = {"DISCORD_BOT_TOKEN": "tok", "DISCORD_CHANNEL_ID": "42"}
    bot_opener = _FakeOpener([_FakeResponse(status=200), _FakeResponse(status=199)])
    with (
        patch.dict(os.environ, bot_env, clear=True),
        patch("dova.integrations.discord_bridge._safe_urlopen", new=bot_opener),
    ):
        bot_bridge = DiscordBridge()
        assert bot_bridge.send_message("bot message")
        assert not bot_bridge.send_message("bad status")

    bot_req = bot_opener.requests[0]
    assert bot_req.full_url == "https://discord.com/api/v10/channels/42/messages"
    assert bot_req.get_header("Authorization") == "Bot tok"
    assert bot_req.get_header("Content-type") == "application/json"


def test_discord_send_message_rejects_empty_or_unconfigured() -> None:
    with (
        patch.dict(os.environ, {}, clear=True),
        patch(
            "dova.integrations.discord_bridge._safe_urlopen",
            new=_FakeOpener([]),
        ),
    ):
        bridge = DiscordBridge()
        assert not bridge.can_post
        assert not bridge.send_message("hello")

    webhook_env = {"DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/1/tok"}
    with (
        patch.dict(os.environ, webhook_env, clear=True),
        patch(
            "dova.integrations.discord_bridge._safe_urlopen",
            new=_FakeOpener([]),
        ),
    ):
        assert not DiscordBridge().send_message("   ")


@pytest.mark.parametrize(
    "error",
    [urllib.error.URLError("down"), TimeoutError("slow"), OSError("io")],
)
def test_discord_send_message_returns_false_on_errors(
    error: Exception,
    caplog: pytest.LogCaptureFixture,
) -> None:
    env = {"DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/1/tok"}
    caplog.set_level(logging.DEBUG, logger="dova.integrations.discord_bridge")
    with (
        patch.dict(os.environ, env, clear=True),
        patch(
            "dova.integrations.discord_bridge._safe_urlopen",
            new=_FakeOpener([error]),
        ),
    ):
        assert not DiscordBridge().send_message("hello")
    assert any("send_message failed" in rec.getMessage() for rec in caplog.records)


def test_discord_send_message_async() -> None:
    _InlineThread.instances.clear()
    with (
        patch.dict(os.environ, {}, clear=True),
        patch("threading.Thread", new=_InlineThread),
    ):
        bridge = DiscordBridge()
        bridge.send_message_async("ignored")
    assert _InlineThread.instances == []

    env = {"DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/1/tok"}
    opener = _FakeOpener([_FakeResponse(status=204)])
    _InlineThread.instances.clear()
    with (
        patch.dict(os.environ, env, clear=True),
        patch("dova.integrations.discord_bridge._safe_urlopen", new=opener),
        patch("threading.Thread", new=_InlineThread),
    ):
        bridge = DiscordBridge()
        bridge.send_message_async("async hello")
    assert len(_InlineThread.instances) == 1
    thread = _InlineThread.instances[0]
    assert thread.name == "discord-post"
    assert thread.started
    assert len(opener.requests) == 1
    assert _request_json(opener.requests[0]) == {"content": "async hello"}


def test_discord_enqueue_full_and_suppressed_queue_errors() -> None:
    with patch.dict(os.environ, {}, clear=True):
        bridge = DiscordBridge(max_queue_size=1)
        first = ChatMessage("discord", "a", "first")
        second = ChatMessage("discord", "b", "second")
        bridge._enqueue(first)
        bridge._enqueue(second)
        assert bridge.poll_messages() == [second]

        bridge._queue = _AlwaysFullQueue()
        bridge._enqueue(ChatMessage("discord", "c", "third"))
        assert bridge._queue.empty()


def test_discord_start_stop_and_poll_messages() -> None:
    with patch.dict(os.environ, {}, clear=True):
        inactive = DiscordBridge()
        inactive.start()
        assert inactive._thread is None
        inactive.stop()

    env = {"DISCORD_BOT_TOKEN": "tok", "DISCORD_CHANNEL_ID": "123"}
    with patch.dict(os.environ, env, clear=True):
        bridge = DiscordBridge()
        for index in range(3):
            bridge._queue.put_nowait(ChatMessage("discord", "a", str(index)))
        assert [m.text for m in bridge.poll_messages(2)] == ["0", "1"]
        assert [m.text for m in bridge.poll_messages()] == ["2"]
        assert bridge.poll_messages() == []

        started = threading.Event()

        def fake_poll(_stop_event: threading.Event) -> None:
            started.set()

        with patch.object(bridge, "_poll_loop", new=fake_poll):
            bridge.start()
            first_thread = bridge._thread
            assert first_thread is not None
            assert started.wait(1.0)
            bridge.start()
            second_thread = bridge._thread
            assert second_thread is first_thread
            bridge.stop()
            bridge.stop()
            assert bridge._thread is None

        current_bridge = DiscordBridge()
        current_bridge._thread = threading.current_thread()
        current_bridge.stop()
        assert current_bridge._thread is None


def test_discord_poll_loop_first_and_subsequent_polls() -> None:
    env = {
        "DISCORD_BOT_TOKEN": "tok",
        "DISCORD_CHANNEL_ID": "123",
        "DISCORD_POLL_INTERVAL_SEC": "9",
    }
    first = [
        {"id": "20", "content": "old two", "author": {"username": "bob"}},
        {"id": "10", "content": "old one", "author": {"username": "alice"}},
    ]
    second = [
        {"id": "30", "content": "new", "author": {"username": "carol"}},
        {"id": "20", "content": "old two", "author": {"username": "bob"}},
    ]
    opener = _FakeOpener([_FakeResponse(first), _FakeResponse(second)])
    stop = _ScriptedEvent([False, True])
    with (
        patch.dict(os.environ, env, clear=True),
        patch("dova.integrations.discord_bridge._safe_urlopen", new=opener),
    ):
        bridge = DiscordBridge()
        bridge._poll_loop(stop)

    assert len(opener.requests) == 2
    first_req, second_req = opener.requests
    first_query = urllib.parse.parse_qs(urllib.parse.urlparse(first_req.full_url).query)
    second_query = urllib.parse.parse_qs(urllib.parse.urlparse(second_req.full_url).query)
    assert first_query == {"limit": ["20"]}
    assert second_query == {"limit": ["20"], "after": ["20"]}
    assert first_req.get_header("Authorization") == "Bot tok"
    assert bridge._last_message_id == "30"
    assert bridge._seen_ids == {"10", "20", "30"}
    assert stop.wait_timeouts == [9.0, 9.0]
    assert [(m.platform, m.author, m.text) for m in bridge.poll_messages()] == [
        ("discord", "carol", "new"),
    ]


def test_discord_poll_loop_handles_missing_newest_and_trims_seen() -> None:
    env = {"DISCORD_BOT_TOKEN": "tok", "DISCORD_CHANNEL_ID": "123"}
    opener = _FakeOpener(
        [
            _FakeResponse(
                [
                    {
                        "id": "not-a-number",
                        "content": "ignored",
                        "author": {"username": "a"},
                    },
                ],
            ),
            _FakeResponse([]),
        ],
    )
    stop = _ScriptedEvent([False, True])
    with (
        patch.dict(os.environ, env, clear=True),
        patch("dova.integrations.discord_bridge._safe_urlopen", new=opener),
    ):
        bridge = DiscordBridge()
        bridge._seen_ids = {str(index) for index in range(505)}
        bridge._poll_loop(stop)
    assert bridge._last_message_id == ""
    assert len(bridge._seen_ids) == 200
    assert bridge.poll_messages() == []
    assert stop.wait_timeouts == [15.0, 15.0]


def test_discord_poll_loop_handles_errors_and_stopped(
    caplog: pytest.LogCaptureFixture,
) -> None:
    env = {"DISCORD_BOT_TOKEN": "tok", "DISCORD_CHANNEL_ID": "123"}
    caplog.set_level(logging.DEBUG, logger="dova.integrations.discord_bridge")
    with (
        patch.dict(os.environ, env, clear=True),
        patch(
            "dova.integrations.discord_bridge._safe_urlopen",
            new=_FakeOpener([OSError("boom")]),
        ),
    ):
        stop = _ScriptedEvent([True])
        DiscordBridge()._poll_loop(stop)
    assert stop.wait_timeouts == [15.0]
    assert any("message poll failed" in rec.getMessage() for rec in caplog.records)

    opener = _FakeOpener([])
    with (
        patch.dict(os.environ, env, clear=True),
        patch("dova.integrations.discord_bridge._safe_urlopen", new=opener),
    ):
        stopped = _ScriptedEvent([], is_set=True)
        DiscordBridge()._poll_loop(stopped)
    assert opener.requests == []
    assert stopped.wait_timeouts == []


# ---------------------------------------------------------------------------
# X bridge
# ---------------------------------------------------------------------------


def test_x_parse_tweets_response_builds_messages_and_newest_id() -> None:
    data: dict[str, object] = {
        "data": [
            {"id": "3", "author_id": "u2", "text": "  third  "},
            {"id": "2", "author_id": "missing"},
            {"id": "1", "author_id": "u1", "text": "x" * 300},
            {"id": "0", "text": "unknown author"},
            {"id": "4", "author_id": "u3", "text": "   "},
            {"id": "5", "author_id": "u4", "text": "empty username"},
            "not-a-dict",
        ],
        "includes": {
            "users": [
                {"id": "u1", "username": "  alice  "},
                {"id": "u2", "username": "bob"},
                {"id": "u3", "username": "carol"},
                {"id": "u4", "username": "   "},
                "bad-user",
            ],
        },
        "meta": {"newest_id": " 99 "},
    }
    messages, newest_id = _parse_tweets_response(data)
    assert newest_id == "99"
    assert [(m.platform, m.author, m.text) for m in messages] == [
        ("x", "@u4", "empty username"),
        ("x", "@x_user", "unknown author"),
        ("x", "@alice", "x" * 240),
        ("x", "@bob", "third"),
    ]


def test_x_parse_tweets_response_defaults_for_missing_sections() -> None:
    messages, newest_id = _parse_tweets_response({})
    assert messages == []
    assert newest_id == ""
    messages2, newest2 = _parse_tweets_response(
        {"data": "not-list", "includes": "not-dict", "meta": "not-dict"},
    )
    assert messages2 == []
    assert newest2 == ""


def test_x_env_parsing_and_capabilities() -> None:
    with patch.dict(os.environ, {}, clear=True):
        bridge = XBridge()
        assert bridge.poll_interval_sec == 30.0
        assert not bridge.can_read
        assert not bridge.can_post
        assert bridge._read_token() == ""
        assert bridge._post_token() == ""

    with patch.dict(os.environ, {"X_POLL_INTERVAL_SEC": "bad"}, clear=True):
        assert XBridge().poll_interval_sec == 30.0
    with patch.dict(os.environ, {"X_POLL_INTERVAL_SEC": "1"}, clear=True):
        assert XBridge().poll_interval_sec == 15.0

    env = {
        "X_BEARER_TOKEN": " bearer ",
        "X_USER_ACCESS_TOKEN": " access ",
        "X_USER_ID": " 123 ",
        "X_QUERY": " from:me ",
        "X_POLL_INTERVAL_SEC": "45",
    }
    with patch.dict(os.environ, env, clear=True):
        bridge = XBridge()
        assert bridge.bearer_token == "bearer"
        assert bridge.user_access_token == "access"
        assert bridge.user_id == "123"
        assert bridge.query == "from:me"
        assert bridge.poll_interval_sec == 45.0
        assert bridge.can_read
        assert bridge.can_post
        assert bridge._read_token() == "bearer"
        assert bridge._post_token() == "access"

    with patch.dict(os.environ, {"X_BEARER_TOKEN": "token"}, clear=True):
        only_token = XBridge()
        assert not only_token.can_read
        assert not only_token.can_post

    with patch.dict(
        os.environ,
        {"X_BEARER_TOKEN": "token", "X_QUERY": "q"},
        clear=True,
    ):
        query_only = XBridge()
        assert query_only.can_read
        assert not query_only.can_post

    with patch.dict(os.environ, {"X_USER_ACCESS_TOKEN": "access"}, clear=True):
        post_only = XBridge()
        assert post_only.can_post
        assert not post_only.can_read


def test_x_oauth_fallback_and_env_precedence() -> None:
    calls: list[tuple[object, str]] = []

    def fake_resolve(manager: object, platform: str) -> str:
        calls.append((manager, platform))
        return "oauth-token"

    with (
        patch.dict(os.environ, {"X_USER_ID": "123"}, clear=True),
        patch("dova.integrations.x_bridge.resolve_access_token", new=fake_resolve),
    ):
        bridge = XBridge()
        assert bridge._read_token() == "oauth-token"
        assert bridge._post_token() == "oauth-token"
        calls.clear()
        assert bridge.can_read
        assert bridge.can_post
        assert calls == [(None, "x"), (None, "x")]

    env = {"X_BEARER_TOKEN": "bearer", "X_USER_ACCESS_TOKEN": "access"}
    with (
        patch.dict(os.environ, env, clear=True),
        patch("dova.integrations.x_bridge.resolve_access_token", new=fake_resolve),
    ):
        calls.clear()
        bridge = XBridge()
        assert bridge._read_token() == "bearer"
        assert bridge._post_token() == "access"
        assert calls == []


def test_x_start_stop_and_poll_messages() -> None:
    with patch.dict(os.environ, {}, clear=True):
        inactive = XBridge()
        inactive.start()
        assert inactive._thread is None
        inactive.stop()

    env = {"X_BEARER_TOKEN": "tok", "X_USER_ID": "123"}
    with patch.dict(os.environ, env, clear=True):
        bridge = XBridge()
        for index in range(3):
            bridge._queue.put_nowait(ChatMessage("x", "@a", str(index)))
        assert [m.text for m in bridge.poll_messages(2)] == ["0", "1"]
        assert [m.text for m in bridge.poll_messages()] == ["2"]
        assert bridge.poll_messages() == []

        started = threading.Event()

        def fake_poll(_stop_event: threading.Event) -> None:
            started.set()

        with patch.object(bridge, "_poll_loop", new=fake_poll):
            bridge.start()
            first_thread = bridge._thread
            assert first_thread is not None
            assert started.wait(1.0)
            bridge.start()
            second_thread = bridge._thread
            assert second_thread is first_thread
            bridge.stop()
            bridge.stop()
            assert bridge._thread is None

        current_bridge = XBridge()
        current_bridge._thread = threading.current_thread()
        current_bridge.stop()
        assert current_bridge._thread is None


def test_x_post_tweet_success_payload_and_token() -> None:
    env = {"X_USER_ACCESS_TOKEN": "access"}
    opener = _FakeOpener([_FakeResponse({"data": {"id": "555"}})])
    with (
        patch.dict(os.environ, env, clear=True),
        patch("dova.integrations.x_bridge._safe_urlopen", new=opener),
    ):
        bridge = XBridge()
        tweet_id = bridge.post_tweet("  " + "x" * 400 + "  ")

    assert tweet_id == "555"
    assert opener.timeouts == [10.0]
    req = opener.requests[0]
    assert req.full_url == "https://api.x.com/2/tweets"
    assert req.get_method() == "POST"
    assert req.get_header("Authorization") == "Bearer access"
    assert req.get_header("Content-type") == "application/json"
    assert req.get_header("User-agent") == "AI-Coding-ASMR-Studio/1.0"
    assert _request_json(req) == {"text": "x" * 280}


def test_x_post_tweet_missing_id_data_and_no_token() -> None:
    opener = _FakeOpener([_FakeResponse({"data": {}}), _FakeResponse({})])
    with (
        patch.dict(os.environ, {"X_USER_ACCESS_TOKEN": "access"}, clear=True),
        patch("dova.integrations.x_bridge._safe_urlopen", new=opener),
    ):
        bridge = XBridge()
        assert bridge.post_tweet("a") is None
        assert bridge.post_tweet("b") is None

    no_token_opener = _FakeOpener([])
    with (
        patch.dict(os.environ, {}, clear=True),
        patch("dova.integrations.x_bridge._safe_urlopen", new=no_token_opener),
    ):
        assert XBridge().post_tweet("a") is None
    assert no_token_opener.requests == []


@pytest.mark.parametrize(
    "error",
    [
        urllib.error.URLError("down"),
        TimeoutError("slow"),
        OSError("io"),
    ],
)
def test_x_post_tweet_returns_none_on_errors(
    error: Exception,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG, logger="dova.integrations.x_bridge")
    with (
        patch.dict(os.environ, {"X_USER_ACCESS_TOKEN": "access"}, clear=True),
        patch("dova.integrations.x_bridge._safe_urlopen", new=_FakeOpener([error])),
    ):
        assert XBridge().post_tweet("hello") is None
    assert any("post_tweet failed" in rec.getMessage() for rec in caplog.records)


def test_x_post_tweet_handles_invalid_json_body(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="dova.integrations.x_bridge")
    with (
        patch.dict(os.environ, {"X_USER_ACCESS_TOKEN": "access"}, clear=True),
        patch(
            "dova.integrations.x_bridge._safe_urlopen",
            new=_FakeOpener([_FakeResponse("{not json")]),
        ),
    ):
        assert XBridge().post_tweet("hello") is None
    assert any("post_tweet failed" in rec.getMessage() for rec in caplog.records)


def test_x_post_tweet_async() -> None:
    _InlineThread.instances.clear()
    with (
        patch.dict(os.environ, {}, clear=True),
        patch("threading.Thread", new=_InlineThread),
    ):
        XBridge().post_tweet_async("ignored")
    assert _InlineThread.instances == []

    env = {"X_USER_ACCESS_TOKEN": "access"}
    opener = _FakeOpener([_FakeResponse({"data": {"id": "777"}})])
    _InlineThread.instances.clear()
    with (
        patch.dict(os.environ, env, clear=True),
        patch("dova.integrations.x_bridge._safe_urlopen", new=opener),
        patch("threading.Thread", new=_InlineThread),
    ):
        bridge = XBridge()
        bridge.post_tweet_async("async tweet")
    assert len(_InlineThread.instances) == 1
    thread = _InlineThread.instances[0]
    assert thread.name == "x-post"
    assert thread.started
    assert len(opener.requests) == 1
    request = opener.requests[0]
    assert request.full_url == "https://api.x.com/2/tweets"
    assert _request_json(request) == {"text": "async tweet"}


def test_x_enqueue_full_and_suppressed_queue_errors() -> None:
    with patch.dict(os.environ, {}, clear=True):
        bridge = XBridge(max_queue_size=1)
        first = ChatMessage("x", "@a", "first")
        second = ChatMessage("x", "@b", "second")
        bridge._enqueue(first)
        bridge._enqueue(second)
        assert bridge.poll_messages() == [second]

        bridge._queue = _AlwaysFullQueue()
        bridge._enqueue(ChatMessage("x", "@c", "third"))
        assert bridge._queue.empty()


def test_x_build_read_url_mentions_and_search() -> None:
    mentions_env = {"X_BEARER_TOKEN": "tok", "X_USER_ID": "user 1"}
    with patch.dict(os.environ, mentions_env, clear=True):
        bridge = XBridge()
        parsed = urllib.parse.urlparse(bridge._build_read_url())
        assert parsed.path == "/2/users/user%201/mentions"
        assert urllib.parse.parse_qs(parsed.query) == {
            "max_results": ["10"],
            "expansions": ["author_id"],
            "user.fields": ["username"],
        }
        bridge._since_id = "42"
        parsed_since = urllib.parse.urlparse(bridge._build_read_url())
        assert urllib.parse.parse_qs(parsed_since.query)["since_id"] == ["42"]

    search_env = {"X_BEARER_TOKEN": "tok", "X_QUERY": "from:me hello"}
    with patch.dict(os.environ, search_env, clear=True):
        search = XBridge()
        parsed_search = urllib.parse.urlparse(search._build_read_url())
        assert parsed_search.path == "/2/tweets/search/recent"
        assert urllib.parse.parse_qs(parsed_search.query) == {
            "max_results": ["10"],
            "expansions": ["author_id"],
            "user.fields": ["username"],
            "query": ["from:me hello"],
        }


def test_x_poll_loop_first_and_subsequent_polls() -> None:
    env = {
        "X_BEARER_TOKEN": "tok",
        "X_USER_ID": "123",
        "X_POLL_INTERVAL_SEC": "25",
    }
    first_payload: dict[str, object] = {
        "data": [{"id": "1", "author_id": "u1", "text": "first"}],
        "includes": {"users": [{"id": "u1", "username": "alice"}]},
        "meta": {"newest_id": "100"},
    }
    second_payload: dict[str, object] = {
        "data": [{"id": "2", "author_id": "u2", "text": "new mention"}],
        "includes": {"users": [{"id": "u2", "username": "bob"}]},
        "meta": {"newest_id": "200"},
    }
    opener = _FakeOpener([_FakeResponse(first_payload), _FakeResponse(second_payload)])
    stop = _ScriptedEvent([False, True])
    with (
        patch.dict(os.environ, env, clear=True),
        patch("dova.integrations.x_bridge._safe_urlopen", new=opener),
    ):
        bridge = XBridge()
        bridge._poll_loop(stop)

    assert len(opener.requests) == 2
    first_req, second_req = opener.requests
    first_query = urllib.parse.parse_qs(urllib.parse.urlparse(first_req.full_url).query)
    second_query = urllib.parse.parse_qs(urllib.parse.urlparse(second_req.full_url).query)
    assert "since_id" not in first_query
    assert second_query["since_id"] == ["100"]
    assert first_req.get_header("Authorization") == "Bearer tok"
    assert first_req.get_header("User-agent") == "AI-Coding-ASMR-Studio/1.0"
    assert bridge._since_id == "200"
    assert stop.wait_timeouts == [25.0, 25.0]
    assert [(m.platform, m.author, m.text) for m in bridge.poll_messages()] == [
        ("x", "@bob", "new mention"),
    ]


def test_x_poll_loop_returns_without_token() -> None:
    opener = _FakeOpener([])
    with (
        patch.dict(os.environ, {}, clear=True),
        patch("dova.integrations.x_bridge._safe_urlopen", new=opener),
    ):
        stop = _ScriptedEvent([True])
        XBridge()._poll_loop(stop)
    assert opener.requests == []
    assert stop.wait_timeouts == []


def test_x_poll_loop_error_and_missing_newest(caplog: pytest.LogCaptureFixture) -> None:
    env = {"X_BEARER_TOKEN": "tok", "X_USER_ID": "123"}
    caplog.set_level(logging.DEBUG, logger="dova.integrations.x_bridge")

    with (
        patch.dict(os.environ, env, clear=True),
        patch(
            "dova.integrations.x_bridge._safe_urlopen",
            new=_FakeOpener([OSError("boom")]),
        ),
    ):
        stop = _ScriptedEvent([True])
        XBridge()._poll_loop(stop)
    assert stop.wait_timeouts == [30.0]
    assert any("mention poll failed" in rec.getMessage() for rec in caplog.records)

    with (
        patch.dict(os.environ, env, clear=True),
        patch(
            "dova.integrations.x_bridge._safe_urlopen",
            new=_FakeOpener([_FakeResponse({"data": [], "meta": {}})]),
        ),
    ):
        bridge = XBridge()
        stop2 = _ScriptedEvent([True])
        bridge._poll_loop(stop2)
    assert bridge._since_id == ""
    assert stop2.wait_timeouts == [30.0]


def test_x_poll_loop_exits_immediately_when_stopped() -> None:
    opener = _FakeOpener([])
    env = {"X_BEARER_TOKEN": "tok", "X_USER_ID": "123"}
    with (
        patch.dict(os.environ, env, clear=True),
        patch("dova.integrations.x_bridge._safe_urlopen", new=opener),
    ):
        stopped = _ScriptedEvent([], is_set=True)
        XBridge()._poll_loop(stopped)
    assert opener.requests == []
    assert stopped.wait_timeouts == []
