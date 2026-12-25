"""Minimal GitHub REST API integration using Python stdlib only.

Configured entirely through environment variables so nothing runs unless set:
- GITHUB_REPO               Target repository in 'owner/repo' format (required)
- GITHUB_TOKEN              Optional for reading public repos; required to open
                            sprint summary issues or read private repos
- GITHUB_POLL_INTERVAL_SEC  Poll interval in seconds (default 30, minimum 15)
"""
from __future__ import annotations

import json
import logging
import os
import queue
import threading
import urllib.error
import urllib.request
from typing import Any

from .stream_chat import ChatMessage

logger = logging.getLogger(__name__)

_GITHUB_API_BASE = "https://api.github.com"
_USER_AGENT = "AI-Coding-ASMR-Studio/1.0"


def _format_event(event: dict[str, Any]) -> ChatMessage | None:
    """Convert a GitHub repository event payload into a normalized ChatMessage."""
    event_type = str(event.get("type", ""))
    actor = str((event.get("actor") or {}).get("login", "")).strip() or "github"
    payload = event.get("payload") or {}

    if event_type == "IssuesEvent":
        action = payload.get("action", "updated")
        issue = payload.get("issue") or {}
        title = str(issue.get("title", "")).strip()[:120]
        num = issue.get("number", "")
        text = f"{action} issue #{num}: {title}"
    elif event_type == "PullRequestEvent":
        action = payload.get("action", "updated")
        pr = payload.get("pull_request") or {}
        title = str(pr.get("title", "")).strip()[:120]
        num = pr.get("number", "")
        text = f"{action} PR #{num}: {title}"
    elif event_type == "IssueCommentEvent":
        issue = payload.get("issue") or {}
        comment = str((payload.get("comment") or {}).get("body", "")).strip().replace("\n", " ")[:120]
        num = issue.get("number", "")
        text = f"commented on #{num}: {comment}"
    elif event_type == "WatchEvent":
        text = "starred the repository ⭐"
    elif event_type == "ForkEvent":
        text = "forked the repository"
    elif event_type == "PushEvent":
        count = len(payload.get("commits") or [])
        ref = str(payload.get("ref", "")).replace("refs/heads/", "")
        noun = "commit" if count == 1 else "commits"
        text = f"pushed {count} {noun} to {ref}" if count else f"pushed to {ref}"
    else:
        return None

    return ChatMessage(platform="github", author=actor, text=text[:240])


def _parse_events(events: list[dict[str, Any]], seen_ids: set[str]) -> list[ChatMessage]:
    """Return unseen formatted events in oldest-first order, updating seen_ids."""
    messages: list[ChatMessage] = []
    for event in reversed(events):
        event_id = str(event.get("id", "")).strip()
        if not event_id or event_id in seen_ids:
            continue
        seen_ids.add(event_id)
        msg = _format_event(event)
        if msg is not None:
            messages.append(msg)
    return messages


class GitHubBridge:
    """Polls repository events into #lounge and opens summary issues on sprint ship."""

    def __init__(self, max_queue_size: int = 100):
        self.repo = os.getenv("GITHUB_REPO", "").strip().strip("/")
        self.token = os.getenv("GITHUB_TOKEN", "").strip()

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

    @property
    def can_read(self) -> bool:
        return bool(self.repo and "/" in self.repo)

    @property
    def can_post(self) -> bool:
        return bool(self.can_read and self.token)

    def start(self) -> None:
        """Start the background event-polling thread if GITHUB_REPO is configured."""
        if not self.can_read or self._thread is not None:
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._poll_loop, daemon=True, name="github-events")
        self._thread.start()

    def stop(self) -> None:
        """Signal the polling thread to stop."""
        self._stop_event.set()
        self._thread = None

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
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if extra:
            headers.update(extra)
        return headers

    def create_issue(self, title: str, body: str, labels: list[str] | None = None) -> str | None:
        """Create a GitHub issue; returns its HTML URL on success or None."""
        if not self.can_post:
            return None
        payload: dict[str, object] = {"title": title.strip()[:240], "body": body.strip()}
        if labels:
            payload["labels"] = labels
        req = urllib.request.Request(
            f"{_GITHUB_API_BASE}/repos/{self.repo}/issues",
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers=self._headers({"Content-Type": "application/json"}),
        )
        try:
            with urllib.request.urlopen(req, timeout=10.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            return str(data.get("html_url", "")) or None
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as e:
            logger.debug("[github_bridge] create_issue failed: %s", e)
            return None

    def create_issue_async(self, title: str, body: str, labels: list[str] | None = None) -> None:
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
            try:
                self._queue.get_nowait()
            except queue.Empty:
                pass
            try:
                self._queue.put_nowait(msg)
            except queue.Full:
                pass

    def _poll_loop(self) -> None:
        first_poll = True
        url = f"{_GITHUB_API_BASE}/repos/{self.repo}/events?per_page=15"
        while not self._stop_event.is_set():
            try:
                extra = {"If-None-Match": self._etag} if self._etag else None
                req = urllib.request.Request(url, headers=self._headers(extra))
                with urllib.request.urlopen(req, timeout=10.0) as resp:
                    self._etag = resp.headers.get("ETag", self._etag)
                    events = json.loads(resp.read().decode("utf-8"))

                messages = _parse_events(events if isinstance(events, list) else [], self._seen_ids)
                # Keep seen_ids bounded.
                if len(self._seen_ids) > 500:
                    self._seen_ids = set(list(self._seen_ids)[-200:])

                # Skip historical events on the first poll so #lounge stays fresh.
                if not first_poll:
                    for msg in messages:
                        self._enqueue(msg)
                first_poll = False
            except urllib.error.HTTPError as e:
                if e.code != 304:
                    logger.debug("[github_bridge] event poll HTTP error: %s", e)
            except Exception as e:  # noqa: BLE001 - polling loop must survive transient API/network errors
                logger.debug("[github_bridge] event poll failed: %s", e)

            if self._stop_event.wait(self.poll_interval_sec):
                return
