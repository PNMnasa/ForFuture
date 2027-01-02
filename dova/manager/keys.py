"""Local credential storage for Dova-Manager.

Resulting tokens/sessions are stored locally in the OS keyring when ``keyring``
is installed, or in the gitignored ``manager_sessions.json`` store encrypted
with Fernet (key stored alongside with restrictive file permissions). Raw
tokens are never logged.
"""

import contextlib
import json
import logging
from typing import Protocol
lazy from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from dova.config import MANAGER_SESSIONS_PATH
from dova.manager.clients import AccountSession, _coerce_session
from dova.shared.json_utils import as_dict, loads_object
lazy from dova.manager import AccountManager

logger = logging.getLogger(__name__)

_KEYRING_SERVICE = "ai-coding-asmr-studio"


class _KeyringProtocol(Protocol):
    def set_password(self, service: str, username: str, password: str) -> None: ...
    def get_password(self, service: str, username: str) -> str | None: ...
    def delete_password(self, service: str, username: str) -> None: ...


def _try_import_keyring() -> _KeyringProtocol | None:
    try:
        import keyring  # noqa: PLC0415 - intentional lazy/local import so optional bridges stay loadable  # pyright: ignore[reportMissingImports, reportMissingModuleSource] - optional dependency; ImportError falls back to the JSON store below
    except ImportError:
        return None
    return keyring  # type: ignore[no-any-return]


class SessionStore:
    """Local session store backed by OS keyring when available, else gitignored JSON."""

    def __init__(self, fallback_path: Path | None = MANAGER_SESSIONS_PATH) -> None:
        """Initialize the session store."""
        self.fallback_path = fallback_path
        self._keyring: _KeyringProtocol | None = _try_import_keyring()

    @property
    def backend_name(self) -> str:
        """Backend name."""
        return "keyring" if self._keyring is not None else "local_file"

    def _key_path(self) -> Path | None:
        if self.fallback_path is None:
            return None
        return self.fallback_path.with_suffix(".key")

    def _load_or_create_fernet(self, *, create: bool) -> Fernet | None:
        key_path = self._key_path()
        if key_path is None:
            return None
        if key_path.is_file():
            try:
                key = key_path.read_bytes().strip()
                return Fernet(key)
            except OSError, ValueError:
                return None
        if not create:
            return None
        key_path.parent.mkdir(parents=True, exist_ok=True)
        key = Fernet.generate_key()
        key_path.write_bytes(key)
        with contextlib.suppress(OSError):
            key_path.chmod(0o600)
        return Fernet(key)

    def _read_file_store(self) -> dict[str, AccountSession]:
        if self.fallback_path is None or not self.fallback_path.is_file():
            return {}
        fernet = self._load_or_create_fernet(create=False)
        if fernet is None:
            return {}
        try:
            token = self.fallback_path.read_bytes().strip()
            if not token:
                return {}
            decoded = fernet.decrypt(token).decode("utf-8")
            raw = loads_object(decoded)
        except OSError, ValueError, InvalidToken:
            return {}
        sessions: dict[str, AccountSession] = {}
        for key, value in raw.items():
            value_map = as_dict(value)
            if isinstance(value, dict):
                sessions[key] = _coerce_session(key, value_map)
        return sessions

    def _write_file_store(self, sessions: dict[str, AccountSession]) -> None:
        if self.fallback_path is None:
            return
        fernet = self._load_or_create_fernet(create=True)
        if fernet is None:
            return
        self.fallback_path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(sessions, ensure_ascii=False).encode("utf-8")
        encrypted = fernet.encrypt(payload)
        self.fallback_path.write_bytes(encrypted)
        with contextlib.suppress(OSError):
            self.fallback_path.chmod(0o600)

    def save(self, session: AccountSession) -> None:
        """Save."""
        platform = session["platform"].lower()
        if self._keyring is not None:
            self._keyring.set_password(
                _KEYRING_SERVICE,
                platform,
                json.dumps(session, ensure_ascii=False),
            )
            return
        sessions = self._read_file_store()
        sessions[platform] = session
        self._write_file_store(sessions)

    def load(self, platform: str) -> AccountSession | None:
        """Load."""
        key = platform.lower()
        if self._keyring is not None:
            raw = self._keyring.get_password(_KEYRING_SERVICE, key)
            if not raw:
                return None
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                return None
            session = as_dict(parsed)
            return _coerce_session(key, session) if isinstance(parsed, dict) else None
        return self._read_file_store().get(key)

    def delete(self, platform: str) -> None:
        """Delete."""
        key = platform.lower()
        if self._keyring is not None:
            with contextlib.suppress(Exception):
                self._keyring.delete_password(_KEYRING_SERVICE, key)
            return
        sessions = self._read_file_store()
        if key in sessions:
            del sessions[key]
            self._write_file_store(sessions)


def resolve_access_token(manager: AccountManager | None, platform: str) -> str:
    """Return a valid OAuth access token from manager, or '' when unavailable.

    Manual API keys/tokens in environment variables take precedence in callers;
    this helper only supplies the Connect Account fallback and never raises into
    a live integration.
    """
    if manager is None:
        return ""
    try:
        return manager.get_valid_access_token(platform) or ""
    except Exception as e:  # noqa: BLE001 - bridges must not crash; broad catch keeps the app degraded but alive
        logger.debug("[account_manager] token lookup failed for %s: %s", platform, e)
        return ""
