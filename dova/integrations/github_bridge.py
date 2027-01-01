"""Minimal GitHub REST API integration using Python stdlib only.

Configured through environment variables or the in-app Connect Account flow:
- GITHUB_REPO               Target repository in 'owner/repo' format (required)
- GITHUB_TOKEN              Optional for reading public repos; required to open
                            sprint summary issues or read private repos. When
                            blank, a connected GitHub OAuth session is used.
- GITHUB_POLL_INTERVAL_SEC  Poll interval in seconds (default 30, minimum 15)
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
    @property
    def status(self) -> int: ...
    @property
    def headers(self) -> dict[str, str]: ...


def _safe_urlopen(req: urllib.request.Request, timeout: float) -> _HTTPResponse:
    """Open URL only for http/https schemes (mitigates B310)."""
    full_url = req.full_url if hasattr(req, "full_url") else req.get_full_url()
    parsed = urllib.parse.urlparse(full_url)
    if parsed.scheme not in ("http", "https"):
        msg = f"Unsafe URL scheme: {parsed.scheme}"
        raise ValueError(msg)
    return urllib.request.urlopen(req, timeout=timeout)  # nosec: B310 - validated http/https scheme above  # type: ignore[no-any-return]  # noqa: S310 - URL schemes are validated upstream; only vetted schemes reach the opener


_GITHUB_API_BASE = "https://api.github.com"
_USER_AGENT = "AI-Coding-ASMR-Studio/1.0"


def _format_event(event: dict[str, object]) -> ChatMessage | None:
    """Convert a GitHub repository event payload into a normalized ChatMessage."""
    event_type = str(event.get("type", ""))
    actor_obj = event.get("actor")
    actor = (
        str((actor_obj if isinstance(actor_obj, dict) else {}).get("login", "")).strip() or "github"
    )
    payload_obj = event.get("payload")
    payload = payload_obj if isinstance(payload_obj, dict) else {}

    if event_type == "IssuesEvent":
        action = str(payload.get("action", "updated"))
        issue_obj = payload.get("issue")
        issue = issue_obj if isinstance(issue_obj, dict) else {}
        title = str(issue.get("title", "")).strip()[:120]
        num = issue.get("number", "")
        text = f"{action} issue #{num}: {title}"
    elif event_type == "PullRequestEvent":
        action = str(payload.get("action", "updated"))
        pr_obj = payload.get("pull_request")
        pr = pr_obj if isinstance(pr_obj, dict) else {}
        title = str(pr.get("title", "")).strip()[:120]
        num = pr.get("number", "")
        text = f"{action} PR #{num}: {title}"
    elif event_type == "IssueCommentEvent":
        issue_obj = payload.get("issue")
        issue = issue_obj if isinstance(issue_obj, dict) else {}
        comment_obj = payload.get("comment")
        comment = (
            str((comment_obj if isinstance(comment_obj, dict) else {}).get("body", ""))
            .strip()
            .replace("\n", " ")[:120]
        )
        num = issue.get("number", "")
        text = f"commented on #{num}: {comment}"
    elif event_type == "WatchEvent":
        text = "starred the repository ⭐"
    elif event_type == "ForkEvent":
        text = "forked the repository"
    elif event_type == "PushEvent":
        commits_obj = payload.get("commits")
        commits = commits_obj if isinstance(commits_obj, list) else []
        count = len(commits)
        ref_obj = payload.get("ref")
        ref = str(ref_obj if isinstance(ref_obj, str) else "").replace("refs/heads/", "")
        noun = "commit" if count == 1 else "commits"
        text = f"pushed {count} {noun} to {ref}" if count else f"pushed to {ref}"
    else:
        return None

    return ChatMessage(platform="github", author=actor, text=text[:240])


def _parse_events(
    events: list[dict[str, object]],
    seen_ids: set[str],
) -> list[ChatMessage]:
    """Return unseen formatted events in oldest-first order, updating seen_ids."""
    messages: list[ChatMessage] = []
    for event in reversed(events):
        event_id_obj = event.get("id")
        event_id = str(event_id_obj if isinstance(event_id_obj, str) else "").strip()
        if not event_id or event_id in seen_ids:
            continue
        seen_ids.add(event_id)
        msg = _format_event(event)
        if msg is not None:
            messages.append(msg)
    return messages


class GitHubBridge:
    """Polls repository events into #lounge and opens summary issues on sprint ship."""

    def __init__(
        self,
        max_queue_size: int = 100,
        account_manager: AccountManager | None = None,
    ) -> None:
        """Initialize the GitHub bridge."""
        self.repo = os.getenv("GITHUB_REPO", "").strip().strip("/")
        self.token = os.getenv("GITHUB_TOKEN", "").strip()
        self.account_manager = account_manager

        raw_interval = os.getenv("GITHUB_POLL_INTERVAL_SEC", "30").strip()
        try:
            self.poll_interval_sec = max(15.0, float(raw_interval))
        except ValueError:
            self.poll_interval_sec = 30.0

        self._queue: queue.Queue[ChatMessage] = queue.Queue(maxsize=max_queue_size)
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._seen_ids: set[str] = set()
        self._etag = ""

    def _effective_token(self) -> str:
        return self.token or resolve_access_token(self.account_manager, "github")

    @property
    def can_read(self) -> bool:
        """Can read."""
        return bool(self.repo and "/" in self.repo)

    @property
    def can_post(self) -> bool:
        """Can post."""
        return bool(self.can_read and self._effective_token())

    def start(self) -> None:
        """Start the background event-polling thread if GITHUB_REPO is configured."""
        if not self.can_read or self._thread is not None:
            return
        stop_event = threading.Event()
        self._stop_event = stop_event
        self._thread = threading.Thread(
            target=self._poll_loop,
            args=(stop_event,),
            daemon=True,
            name="github-events",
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
        """Drain up to max_items queued GitHub events without blocking."""
        items: list[ChatMessage] = []
        for _ in range(max_items):
            try:
                items.append(self._queue.get_nowait())
            except queue.Empty:
                break
        return items

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": _USER_AGENT,
            "X-GitHub-Api-Version": "2022-11-28",
        }
        token = self._effective_token()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if extra:
            headers.update(extra)
        return headers

    def create_issue(
        self,
        title: str,
        body: str,
        labels: list[str] | None = None,
    ) -> str | None:
        """Create a GitHub issue; returns its HTML URL on success or None."""
        if not self.can_post:
            return None
        payload: dict[str, object] = {
            "title": title.strip()[:240],
            "body": body.strip(),
        }
        if labels:
            payload["labels"] = labels
        req = urllib.request.Request(  # noqa: S310 - URL schemes are validated upstream; only vetted schemes reach the opener
            f"{_GITHUB_API_BASE}/repos/{self.repo}/issues",
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers=self._headers({"Content-Type": "application/json"}),
        )
        try:
            with _safe_urlopen(req, 10.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            return str(data.get("html_url", "")) or None
        except (
            urllib.error.URLError,
            TimeoutError,
            json.JSONDecodeError,
            OSError,
        ) as e:
            logger.debug("[github_bridge] create_issue failed: %s", e)
            return None

    def create_issue_async(
        self,
        title: str,
        body: str,
        labels: list[str] | None = None,
    ) -> None:
        """Fire-and-forget issue creation so sprint flow never blocks on network latency."""
        if not self.can_post:
            return
        threading.Thread(
            target=self.create_issue,
            args=(title, body, labels),
            daemon=True,
            name="github-issue",
        ).start()

    def _enqueue(self, msg: ChatMessage) -> None:
        try:
            self._queue.put_nowait(msg)
        except queue.Full:
            with contextlib.suppress(queue.Empty):
                self._queue.get_nowait()
            with contextlib.suppress(queue.Full):
                self._queue.put_nowait(msg)

    def _poll_loop(self, stop_event: threading.Event) -> None:
        first_poll = True
        url = f"{_GITHUB_API_BASE}/repos/{self.repo}/events?per_page=15"
        while not stop_event.is_set():
            try:
                extra = {"If-None-Match": self._etag} if self._etag else None
                req = urllib.request.Request(url, headers=self._headers(extra))  # noqa: S310 - URL schemes are validated upstream; only vetted schemes reach the opener
                with _safe_urlopen(req, 10.0) as resp:
                    self._etag = resp.headers.get("ETag", self._etag)
                    raw_events = json.loads(resp.read().decode("utf-8"))

                events_list = raw_events if isinstance(raw_events, list) else []
                messages = _parse_events(events_list, self._seen_ids)
                # Keep seen_ids bounded.
                if len(self._seen_ids) > 500:  # noqa: PLR2004 - tuned simulation threshold/limit, not a magic constant
                    self._seen_ids = set(list(self._seen_ids)[-200:])

                # Skip historical events on the first poll so #lounge stays fresh.
                if not first_poll:
                    for msg in messages:
                        self._enqueue(msg)
                first_poll = False
            except urllib.error.HTTPError as e:
                if e.code != 304:  # noqa: PLR2004 - tuned simulation threshold/limit, not a magic constant
                    logger.debug("[github_bridge] event poll HTTP error: %s", e)
            except Exception as e:  # noqa: BLE001 - bridges must not crash; broad catch keeps the app degraded but alive
                logger.debug("[github_bridge] event poll failed: %s", e)

            if stop_event.wait(self.poll_interval_sec):
                return
