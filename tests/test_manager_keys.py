# pyright: reportPrivateUsage=false
"""Unit tests for dova.manager.keys: session-store backends and token resolution.

Real unit tests: no GUI, no network. The keyring backend is exercised through an
in-memory protocol double, the file backend through ``tmp_path``.
"""

import json
import logging
import sys
import time
from typing import TYPE_CHECKING
from unittest.mock import patch

from cryptography.fernet import Fernet
lazy import pytest

from dova.manager import AccountManager, AccountSession, SessionStore, resolve_access_token
from dova.manager.keys import _KEYRING_SERVICE, _try_import_keyring

if TYPE_CHECKING:
    from pathlib import Path


class _FakeKeyring:
    """In-memory double satisfying ``dova.manager.keys._KeyringProtocol``."""

    def __init__(self) -> None:
        self.passwords: dict[tuple[str, str], str] = {}
        self.fail_delete = False

    def set_password(self, service: str, username: str, password: str) -> None:
        self.passwords[(service, username)] = password

    def get_password(self, service: str, username: str) -> str | None:
        return self.passwords.get((service, username))

    def delete_password(self, service: str, username: str) -> None:
        if self.fail_delete:
            msg = "keyring backend unavailable"
            raise RuntimeError(msg)
        self.passwords.pop((service, username), None)


def _session(
    platform: str = "twitch",
    token: str = "tok-1",  # noqa: S107 - fake test credential, not a real secret
    expires_at: float | None = None,
) -> AccountSession:
    session: AccountSession = {
        "platform": platform,
        "account_label": f"{platform} Label",
        "access_token": token,
        "refresh_token": "ref-1",
        "expires_at": time.time() + 3600 if expires_at is None else expires_at,
        "scopes": ["chat:read"],
        "auth_method": "oauth_pkce",
    }
    return session


def _keyring_store(tmp_path: Path, fake: _FakeKeyring) -> SessionStore:
    with patch("dova.manager.keys._try_import_keyring", return_value=fake):
        return SessionStore(fallback_path=tmp_path / "manager_sessions.json")


def _file_store(tmp_path: Path) -> SessionStore:
    with patch("dova.manager.keys._try_import_keyring", return_value=None):
        return SessionStore(fallback_path=tmp_path / "manager_sessions.json")


def _file_manager(tmp_path: Path) -> AccountManager:
    return AccountManager(store=_file_store(tmp_path), config_path=None)


class TestTryImportKeyring:
    def test_returns_none_when_keyring_module_is_missing(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setitem(sys.modules, "keyring", None)
        assert _try_import_keyring() is None

    def test_returns_the_imported_module_when_present(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        fake = _FakeKeyring()
        monkeypatch.setitem(sys.modules, "keyring", fake)
        assert _try_import_keyring() is fake


class TestSessionStoreFileBackend:
    def test_save_load_roundtrip_persists_sessions(self, tmp_path: Path) -> None:
        store = _file_store(tmp_path)
        session = _session()

        store.save(session)

        assert store.load("twitch") == session

    def test_sessions_survive_across_instances(self, tmp_path: Path) -> None:
        store = _file_store(tmp_path)
        session = _session()

        store.save(session)
        reopened = _file_store(tmp_path)

        assert reopened.load("twitch") == session

    def test_delete_removes_only_the_target_platform(self, tmp_path: Path) -> None:
        store = _file_store(tmp_path)
        twitch = _session()
        youtube = _session(platform="youtube", token="tok-yt")  # noqa: S106 - fake test credential, not a real secret

        store.save(twitch)
        store.save(youtube)
        store.delete("twitch")

        assert store.load("twitch") is None
        assert store.load("youtube") == youtube

    def test_load_returns_none_for_unknown_platform(self, tmp_path: Path) -> None:
        assert _file_store(tmp_path).load("kick") is None

    def test_platform_keys_are_case_normalized(self, tmp_path: Path) -> None:
        store = _file_store(tmp_path)
        session = _session(platform="Twitch")

        store.save(session)

        assert store.load("TWITCH") == session

    def test_malformed_files_degrade_to_an_empty_store(self, tmp_path: Path) -> None:
        store_path = tmp_path / "manager_sessions.json"
        key_path = tmp_path / "manager_sessions.key"
        # Missing key file degrades cleanly
        store_path.write_text("not-encrypted", encoding="utf-8")
        assert _file_store(tmp_path).load("twitch") is None

        # Invalid token, non-JSON, non-object, and non-dict entry all degrade cleanly
        key = Fernet.generate_key()
        key_path.write_bytes(key)
        fernet = Fernet(key)
        for bad_bytes in (
            b"!!! not a fernet token !!!",
            fernet.encrypt(b"{definitely not json"),
            fernet.encrypt(b"[1, 2, 3]"),
            fernet.encrypt(json.dumps({"twitch": ["not", "a", "dict"]}).encode()),
        ):
            store_path.write_bytes(bad_bytes)
            assert _file_store(tmp_path).load("twitch") is None

    def test_empty_file_loads_as_empty_store(self, tmp_path: Path) -> None:
        (tmp_path / "manager_sessions.json").write_text("", encoding="utf-8")
        assert _file_store(tmp_path).load("twitch") is None

    def test_none_fallback_path_is_a_safe_noop(self, tmp_path: Path) -> None:
        with patch("dova.manager.keys._try_import_keyring", return_value=None):
            store = SessionStore(fallback_path=None)

        store.save(_session())

        assert store.backend_name == "local_file"
        assert store.load("twitch") is None
        store.delete("twitch")
        assert list(tmp_path.iterdir()) == []


class TestSessionStoreKeyringBackend:
    def test_save_load_roundtrip_stores_json_in_the_keyring(self, tmp_path: Path) -> None:
        fake = _FakeKeyring()
        store = _keyring_store(tmp_path, fake)
        session = _session()

        store.save(session)

        assert store.backend_name == "keyring"
        stored = json.loads(fake.passwords[(_KEYRING_SERVICE, "twitch")])
        assert stored["access_token"] == "tok-1"
        assert store.load("twitch") == session

    def test_keyring_backend_never_touches_the_fallback_file(self, tmp_path: Path) -> None:
        fake = _FakeKeyring()
        store = _keyring_store(tmp_path, fake)

        store.save(_session())
        store.delete("kick")

        assert not (tmp_path / "manager_sessions.json").exists()

    def test_delete_removes_the_keyring_entry(self, tmp_path: Path) -> None:
        fake = _FakeKeyring()
        store = _keyring_store(tmp_path, fake)

        store.save(_session())
        store.delete("twitch")

        assert (_KEYRING_SERVICE, "twitch") not in fake.passwords
        assert store.load("twitch") is None

    def test_delete_swallows_backend_errors(self, tmp_path: Path) -> None:
        fake = _FakeKeyring()
        fake.fail_delete = True
        store = _keyring_store(tmp_path, fake)
        session = _session()

        store.save(session)
        store.delete("twitch")

        assert store.load("twitch") == session

    def test_corrupt_keyring_payload_returns_none(self, tmp_path: Path) -> None:
        fake = _FakeKeyring()
        fake.set_password(_KEYRING_SERVICE, "twitch", "{not json")
        store = _keyring_store(tmp_path, fake)

        assert store.load("twitch") is None

    def test_non_dict_keyring_payload_returns_none(self, tmp_path: Path) -> None:
        fake = _FakeKeyring()
        fake.set_password(_KEYRING_SERVICE, "twitch", "[1, 2, 3]")
        store = _keyring_store(tmp_path, fake)

        assert store.load("twitch") is None


class TestResolveAccessToken:
    def test_without_manager_returns_empty_string(self) -> None:
        assert resolve_access_token(None, "twitch") == ""

    def test_returns_the_valid_token_from_the_manager(self, tmp_path: Path) -> None:
        manager = _file_manager(tmp_path)
        manager.store.save(_session())

        assert resolve_access_token(manager, "twitch") == "tok-1"

    def test_missing_session_returns_empty_string(self, tmp_path: Path) -> None:
        assert resolve_access_token(_file_manager(tmp_path), "twitch") == ""

    def test_expired_token_without_refresh_returns_empty_string(self, tmp_path: Path) -> None:
        manager = _file_manager(tmp_path)
        session = _session(expires_at=time.time() - 10.0)
        session["refresh_token"] = ""
        manager.store.save(session)

        assert resolve_access_token(manager, "twitch") == ""

    def test_logs_and_swallows_manager_errors(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        manager = _file_manager(tmp_path)

        def boom(_platform: str) -> str:
            msg = "boom"
            raise RuntimeError(msg)

        monkeypatch.setattr(manager, "get_valid_access_token", boom)
        with caplog.at_level(logging.DEBUG, logger="dova.manager.keys"):
            assert resolve_access_token(manager, "twitch") == ""

        assert "[account_manager] token lookup failed for twitch" in caplog.text
        assert "boom" in caplog.text
