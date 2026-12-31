# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>
# ruff: noqa: E501 - long UI strings/comments are intentional
# ruff: noqa: D102, D105, D107 - pydocstyle is not enforced
# ruff: noqa: FBT001 - established boolean APIs/call sites
# ruff: noqa: TRY300 - existing error-handling structure is intentional
"""Persistent SQLite memory for studio facts and chat history (stdlib only).

Configured through environment variables:
- MEMORY_ENABLED  Set to 0/false/off/no to disable persistence (default: enabled)
- MEMORY_DB_PATH  Optional override for the SQLite file path
                  (defaults to source.config.MEMORY_DB_PATH)
"""
import contextlib
import logging
import os
import sqlite3
import threading
import time
from pathlib import Path

from source.config import MEMORY_DB_PATH

logger = logging.getLogger(__name__)

_FALSY = {"0", "false", "off", "no"}


class StudioMemory:
    """Thread-safe SQLite store for long-term facts and recent channel messages."""

    def __init__(self, db_path: str | Path | None = None, enabled: bool | None = None) -> None:
        if enabled is None:
            raw = os.getenv("MEMORY_ENABLED", "1").strip().lower()
            self.enabled = raw not in _FALSY
        else:
            self.enabled = enabled

        if db_path is not None:
            self.db_path = Path(db_path)
        else:
            env_path = os.getenv("MEMORY_DB_PATH", "").strip()
            self.db_path = Path(env_path) if env_path else MEMORY_DB_PATH

        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None

    def _ensure_conn(self) -> sqlite3.Connection | None:
        if not self.enabled:
            return None
        if self._conn is not None:
            return self._conn
        try:
            if str(self.db_path) != ":memory:":
                self.db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS facts (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'general',
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    channel TEXT NOT NULL,
                    author TEXT NOT NULL,
                    text TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_messages_channel_id
                    ON messages(channel, id DESC);
                """,
            )
            conn.commit()
            self._conn = conn
            return conn
        except sqlite3.Error as e:
            logger.debug("[memory] failed to open %s: %s", self.db_path, e)
            return None

    def remember_fact(self, key: str, value: str, category: str = "general") -> bool:
        """Insert or update a named fact; returns True on success."""
        clean_key = key.strip()
        clean_val = value.strip()
        if not clean_key or not clean_val:
            return False
        with self._lock:
            conn = self._ensure_conn()
            if conn is None:
                return False
            try:
                conn.execute(
                    """
                    INSERT INTO facts(key, value, category, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        value = excluded.value,
                        category = excluded.category,
                        updated_at = excluded.updated_at
                    """,
                    (clean_key, clean_val, category.strip() or "general", time.time()),
                )
                conn.commit()
                return True
            except sqlite3.Error as e:
                logger.debug("[memory] remember_fact failed: %s", e)
                return False

    def recall_facts(self, limit: int = 10, category: str | None = None) -> list[dict[str, str]]:
        """Return the most recently updated facts."""
        if limit <= 0:
            return []
        with self._lock:
            conn = self._ensure_conn()
            if conn is None:
                return []
            try:
                if category:
                    rows = conn.execute(
                        "SELECT key, value, category FROM facts WHERE category = ? "
                        "ORDER BY updated_at DESC LIMIT ?",
                        (category.strip(), limit),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT key, value, category FROM facts ORDER BY updated_at DESC LIMIT ?",
                        (limit,),
                    ).fetchall()
                return [
                    {"key": str(r["key"]), "value": str(r["value"]), "category": str(r["category"])}
                    for r in rows
                ]
            except sqlite3.Error as e:
                logger.debug("[memory] recall_facts failed: %s", e)
                return []

    def delete_fact(self, key: str) -> bool:
        """Delete a stored fact by key; returns True if a row was removed."""
        with self._lock:
            conn = self._ensure_conn()
            if conn is None:
                return False
            try:
                cur = conn.execute("DELETE FROM facts WHERE key = ?", (key.strip(),))
                conn.commit()
                return cur.rowcount > 0
            except sqlite3.Error as e:
                logger.debug("[memory] delete_fact failed: %s", e)
                return False

    def log_message(self, channel: str, author: str, text: str) -> bool:
        """Append a chat or sprint event message to history."""
        clean_text = text.strip()
        if not clean_text:
            return False
        with self._lock:
            conn = self._ensure_conn()
            if conn is None:
                return False
            try:
                conn.execute(
                    "INSERT INTO messages(channel, author, text, created_at) VALUES (?, ?, ?, ?)",
                    (channel.strip() or "lounge", author.strip() or "unknown", clean_text[:500], time.time()),
                )
                conn.commit()
                return True
            except sqlite3.Error as e:
                logger.debug("[memory] log_message failed: %s", e)
                return False

    def recent_messages(self, channel: str | None = None, limit: int = 20) -> list[dict[str, str]]:
        """Return recent messages in chronological (oldest-first) order."""
        if limit <= 0:
            return []
        with self._lock:
            conn = self._ensure_conn()
            if conn is None:
                return []
            try:
                if channel:
                    rows = conn.execute(
                        "SELECT channel, author, text FROM messages WHERE channel = ? "
                        "ORDER BY id DESC LIMIT ?",
                        (channel.strip(), limit),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT channel, author, text FROM messages ORDER BY id DESC LIMIT ?",
                        (limit,),
                    ).fetchall()
                return [
                    {"channel": str(r["channel"]), "author": str(r["author"]), "text": str(r["text"])}
                    for r in reversed(rows)
                ]
            except sqlite3.Error as e:
                logger.debug("[memory] recent_messages failed: %s", e)
                return []

    def build_context_snippet(self, fact_limit: int = 5) -> str:
        """Format stored facts into a concise prompt-context block."""
        facts = self.recall_facts(limit=fact_limit)
        if not facts:
            return ""
        lines = [f"- {f['key']}: {f['value']}" for f in facts]
        return "Studio memory:\n" + "\n".join(lines)

    def start(self) -> None:
        """Eagerly initialize the database if enabled."""
        with self._lock:
            self._ensure_conn()

    def stop(self) -> None:
        """Close the underlying SQLite connection."""
        self.close()

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                with contextlib.suppress(sqlite3.Error):
                    self._conn.close()
                self._conn = None

    def __enter__(self) -> StudioMemory:  # noqa: PYI034 - explicit concrete return type for __enter__
        self.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()
