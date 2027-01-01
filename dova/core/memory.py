"""Persistent SQLite memory for studio facts and chat history via SQLAlchemy 2.0.

Configured through environment variables (via pydantic-settings):
- MEMORY_ENABLED  Set to 0/false/off/no to disable persistence (default: enabled)
- MEMORY_DB_PATH  Optional override for the SQLite file path
                  (defaults to dova.config.MEMORY_DB_PATH)
"""

import contextlib
import logging
import threading
import time
from pathlib import Path
from typing import Self

from sqlalchemy import Float, Index, Integer, Text, create_engine, desc, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column
from sqlalchemy.pool import StaticPool
lazy from sqlalchemy.engine import Engine

from dova.config import MEMORY_DB_PATH
from dova.settings import get_settings

logger = logging.getLogger(__name__)


class Base(DeclarativeBase):
    """Declarative base for the local studio memory schema."""


class Fact(Base):
    """A named long-term studio fact."""

    __tablename__ = "facts"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(Text, nullable=False, default="general")
    updated_at: Mapped[float] = mapped_column(Float, nullable=False)


class Message(Base):
    """A stored chat or sprint event message."""

    __tablename__ = "messages"
    __table_args__ = (Index("idx_messages_channel_id", "channel", desc("id")),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    channel: Mapped[str] = mapped_column(Text, nullable=False)
    author: Mapped[str] = mapped_column(Text, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[float] = mapped_column(Float, nullable=False)


class StudioMemory:
    """Thread-safe SQLite store for long-term facts and recent channel messages."""

    def __init__(
        self,
        db_path: str | Path | None = None,
        enabled: bool | None = None,  # noqa: FBT001 - boolean positional parameter kept for call-site compatibility
    ) -> None:
        """Initialize the studio memory."""
        settings = get_settings()

        if enabled is None:
            self.enabled = settings.memory_enabled
        else:
            self.enabled = enabled

        if db_path is not None:
            self.db_path = Path(db_path)
        else:
            self.db_path = (
                Path(settings.memory_db_path) if settings.memory_db_path else MEMORY_DB_PATH
            )

        self._lock = threading.Lock()
        self._engine: Engine | None = None
        self._session: Session | None = None

    def _ensure_session(self) -> Session | None:
        if not self.enabled:
            return None
        if self._session is not None:
            return self._session
        try:
            if str(self.db_path) == ":memory:":
                self._engine = create_engine(
                    "sqlite:///:memory:",
                    connect_args={"check_same_thread": False},
                    poolclass=StaticPool,
                )
            else:
                self.db_path.parent.mkdir(parents=True, exist_ok=True)
                self._engine = create_engine(
                    f"sqlite:///{self.db_path.as_posix()}",
                    connect_args={"check_same_thread": False},
                )
            Base.metadata.create_all(self._engine)
            self._session = Session(self._engine)
            return self._session  # noqa: TRY300 - return inside try is intentional; else-clause split would reduce clarity
        except (OSError, SQLAlchemyError) as e:
            if self._engine is not None:
                with contextlib.suppress(SQLAlchemyError):
                    self._engine.dispose()
            self._engine = None
            self._session = None
            logger.debug("[memory] failed to open %s: %s", self.db_path, e)
            return None

    def remember_fact(self, key: str, value: str, category: str = "general") -> bool:
        """Insert or update a named fact; returns True on success."""
        clean_key = key.strip()
        clean_val = value.strip()
        if not clean_key or not clean_val:
            return False
        clean_category = category.strip() or "general"
        with self._lock:
            session = self._ensure_session()
            if session is None:
                return False
            try:
                fact = session.get(Fact, clean_key)
                if fact is None:
                    fact = Fact(
                        key=clean_key,
                        value=clean_val,
                        category=clean_category,
                        updated_at=time.time(),
                    )
                    session.add(fact)
                else:
                    fact.value = clean_val
                    fact.category = clean_category
                    fact.updated_at = time.time()
                session.commit()
                return True  # noqa: TRY300 - return inside try is intentional; else-clause split would reduce clarity
            except SQLAlchemyError as e:
                with contextlib.suppress(SQLAlchemyError):
                    session.rollback()
                logger.debug("[memory] remember_fact failed: %s", e)
                return False

    def recall_facts(
        self,
        limit: int = 10,
        category: str | None = None,
    ) -> list[dict[str, str]]:
        """Return the most recently updated facts."""
        if limit <= 0:
            return []
        with self._lock:
            session = self._ensure_session()
            if session is None:
                return []
            try:
                stmt = select(Fact).order_by(Fact.updated_at.desc()).limit(limit)
                if category:
                    stmt = stmt.where(Fact.category == category.strip())
                rows = session.scalars(stmt).all()
                return [
                    {"key": row.key, "value": row.value, "category": row.category} for row in rows
                ]
            except SQLAlchemyError as e:
                logger.debug("[memory] recall_facts failed: %s", e)
                return []

    def delete_fact(self, key: str) -> bool:
        """Delete a stored fact by key; returns True if a row was removed."""
        with self._lock:
            session = self._ensure_session()
            if session is None:
                return False
            try:
                fact = session.get(Fact, key.strip())
                if fact is None:
                    return False
                session.delete(fact)
                session.commit()
                return True  # noqa: TRY300 - return inside try is intentional; else-clause split would reduce clarity
            except SQLAlchemyError as e:
                with contextlib.suppress(SQLAlchemyError):
                    session.rollback()
                logger.debug("[memory] delete_fact failed: %s", e)
                return False

    def log_message(self, channel: str, author: str, text: str) -> bool:
        """Append a chat or sprint event message to history."""
        clean_text = text.strip()
        if not clean_text:
            return False
        with self._lock:
            session = self._ensure_session()
            if session is None:
                return False
            try:
                session.add(
                    Message(
                        channel=channel.strip() or "lounge",
                        author=author.strip() or "unknown",
                        text=clean_text[:500],
                        created_at=time.time(),
                    ),
                )
                session.commit()
                return True  # noqa: TRY300 - return inside try is intentional; else-clause split would reduce clarity
            except SQLAlchemyError as e:
                with contextlib.suppress(SQLAlchemyError):
                    session.rollback()
                logger.debug("[memory] log_message failed: %s", e)
                return False

    def recent_messages(
        self,
        channel: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, str]]:
        """Return recent messages in chronological (oldest-first) order."""
        if limit <= 0:
            return []
        with self._lock:
            session = self._ensure_session()
            if session is None:
                return []
            try:
                stmt = select(Message).order_by(Message.id.desc()).limit(limit)
                if channel:
                    stmt = stmt.where(Message.channel == channel.strip())
                rows = session.scalars(stmt).all()
                return [
                    {"channel": row.channel, "author": row.author, "text": row.text}
                    for row in reversed(rows)
                ]
            except SQLAlchemyError as e:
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
            self._ensure_session()

    def stop(self) -> None:
        """Close the underlying SQLite connection."""
        self.close()

    def close(self) -> None:
        """Close."""
        with self._lock:
            if self._session is not None:
                with contextlib.suppress(SQLAlchemyError):
                    self._session.close()
                self._session = None
            if self._engine is not None:
                with contextlib.suppress(SQLAlchemyError):
                    self._engine.dispose()
                self._engine = None

    def __enter__(self) -> Self:
        """Enter the runtime context."""
        self.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        """Exit the context manager."""
        self.close()
