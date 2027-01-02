# pyright: reportPrivateUsage=false
"""Unit tests for dova.manager login/clients logic and the accounts dialog.

Real unit tests: no GUI is launched (the dialog runs against a fake tkinter
module) and no external network is contacted (OAuth endpoints and the browser
are replaced; only the ephemeral 127.0.0.1 loopback server is exercised).
"""

import base64
import contextlib
import hashlib
import importlib
import json
import logging
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from types import ModuleType
from typing import TYPE_CHECKING, Self, cast
from unittest.mock import patch

import pytest

from dova.manager import (
    SUPPORTED_PLATFORMS,
    AccountManager,
    AccountSession,
    SessionStore,
    generate_pkce_pair,
    load_oauth_app_config,
)
from dova.manager.clients import PLATFORM_SPECS, _coerce_session
from dova.manager.login import _build_session, _post_form_json, _safe_urlopen
lazy from dova.manager.ui.dialog import AccountsDialog

if TYPE_CHECKING:
    import tkinter as tk
    from collections.abc import Callable, Iterator
    from pathlib import Path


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


def _file_store(tmp_path: Path) -> SessionStore:
    with patch("dova.manager.keys._try_import_keyring", return_value=None):
        return SessionStore(fallback_path=tmp_path / "manager_sessions.json")


def _file_manager(tmp_path: Path) -> AccountManager:
    return AccountManager(store=_file_store(tmp_path), config_path=None)


class TestCoerceSession:
    def test_defaults_for_malformed_input(self) -> None:
        coerced = _coerce_session("twitch", {})

        assert coerced == {
            "platform": "twitch",
            "account_label": "twitch",
            "access_token": "",
            "refresh_token": "",
            "expires_at": 0.0,
            "scopes": [],
            "auth_method": "oauth",
        }

    def test_non_string_fields_are_coerced(self) -> None:
        coerced = _coerce_session(
            "twitch",
            {
                "platform": 42,
                "account_label": None,
                "access_token": 123,
                "refresh_token": True,
                "expires_at": "3600",
                "scopes": "chat:read",
                "auth_method": 7,
                "extra": "ignored",
            },
        )

        assert coerced["platform"] == "42"
        assert coerced["account_label"] == "twitch"
        assert coerced["access_token"] == "123"
        assert coerced["refresh_token"] == "True"
        assert coerced["expires_at"] == 0.0
        assert coerced["scopes"] == []
        assert coerced["auth_method"] == "7"

    def test_numeric_expiry_and_mixed_scopes(self) -> None:
        coerced = _coerce_session(
            "kick",
            {"expires_at": 123, "scopes": ["user:read", 42]},
        )

        assert coerced["expires_at"] == 123.0
        assert coerced["scopes"] == ["user:read", "42"]

    def test_valid_session_roundtrips_unchanged(self) -> None:
        session = _session()
        coerced = _coerce_session("twitch", dict(session))

        assert coerced == session


class TestGeneratePkcePair:
    def test_challenge_is_the_s256_of_the_verifier(self) -> None:
        verifier, challenge = generate_pkce_pair()
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        expected = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")

        assert challenge == expected
        assert "=" not in challenge
        assert verifier != challenge

    def test_pairs_are_unique(self) -> None:
        first = generate_pkce_pair()
        second = generate_pkce_pair()

        assert first != second


class TestLoadOauthAppConfig:
    def test_env_vars_win_over_config_file(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        cfg = tmp_path / "manager_oauth_apps.json"
        cfg.write_text(
            json.dumps({"x": {"client_id": "file-id", "client_secret": "file-secret"}}),
            encoding="utf-8",
        )
        monkeypatch.setenv("X_CLIENT_ID", "env-id")

        loaded = load_oauth_app_config("X", config_path=cfg)

        assert loaded == {"client_id": "env-id", "client_secret": "file-secret"}

    def test_config_file_used_when_env_blank(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        cfg = tmp_path / "manager_oauth_apps.json"
        cfg.write_text(
            json.dumps({"x": {"client_id": "file-id", "client_secret": "file-secret"}}),
            encoding="utf-8",
        )
        monkeypatch.delenv("X_CLIENT_ID", raising=False)
        monkeypatch.delenv("X_CLIENT_SECRET", raising=False)

        loaded = load_oauth_app_config("x", config_path=cfg)

        assert loaded == {"client_id": "file-id", "client_secret": "file-secret"}

    def test_missing_everywhere_yields_empty_strings(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.delenv("KICK_CLIENT_ID", raising=False)
        monkeypatch.delenv("KICK_CLIENT_SECRET", raising=False)

        assert load_oauth_app_config("kick", config_path=None) == {
            "client_id": "",
            "client_secret": "",
        }
        assert load_oauth_app_config("kick", config_path=tmp_path / "absent.json") == {
            "client_id": "",
            "client_secret": "",
        }

    def test_malformed_config_file_degrades_to_empty(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.delenv("KICK_CLIENT_ID", raising=False)
        monkeypatch.delenv("KICK_CLIENT_SECRET", raising=False)
        bad_json = tmp_path / "manager_oauth_apps.json"
        bad_json.write_text("{not json", encoding="utf-8")
        non_object = tmp_path / "manager_oauth_apps_list.json"
        non_object.write_text("[1, 2]", encoding="utf-8")

        assert load_oauth_app_config("kick", config_path=bad_json) == {
            "client_id": "",
            "client_secret": "",
        }
        assert load_oauth_app_config("kick", config_path=non_object) == {
            "client_id": "",
            "client_secret": "",
        }


class TestBuildSession:
    def test_builds_session_from_token_payload(self) -> None:
        session = _build_session(
            "twitch",
            {
                "access_token": "tok",
                "refresh_token": "ref",
                "expires_in": 3600,
                "scope": "chat:read user:read",
            },
            auth_method="device_flow",
        )

        assert session["platform"] == "twitch"
        assert session["account_label"] == "Twitch"
        assert session["access_token"] == "tok"
        assert session["refresh_token"] == "ref"
        assert session["expires_at"] == pytest.approx(time.time() + 3600, abs=5.0)
        assert session["scopes"] == ["chat:read", "user:read"]
        assert session["auth_method"] == "device_flow"

    def test_comma_separated_scope_and_fallbacks(self) -> None:
        session = _build_session(
            "kick",
            {"access_token": "tok", "scope": "user:read,chat:read"},
            auth_method="oauth_pkce",
            fallback_refresh="ref-old",
            account_label="My Kick",
        )

        assert session["scopes"] == ["user:read", "chat:read"]
        assert session["refresh_token"] == "ref-old"
        assert session["account_label"] == "My Kick"
        assert session["expires_at"] == 0.0

    def test_missing_scope_falls_back_to_platform_spec(self) -> None:
        session = _build_session("github", {"access_token": "tok"}, auth_method="gh_cli")

        assert session["scopes"] == list(PLATFORM_SPECS["github"].scopes)
        assert session["expires_at"] == 0.0

    def test_non_positive_expiry_is_non_expiring(self) -> None:
        session = _build_session(
            "twitch",
            {"access_token": "tok", "expires_in": -5},
            auth_method="x",
        )

        assert session["expires_at"] == 0.0

    def test_missing_access_token_raises_with_error_description(self) -> None:
        with pytest.raises(RuntimeError, match="OAuth sign-in failed for twitch: bad client"):
            _build_session("twitch", {"error_description": "bad client"}, auth_method="x")

    def test_missing_access_token_raises_with_error_field(self) -> None:
        with pytest.raises(RuntimeError, match="slow_down"):
            _build_session("twitch", {"error": "slow_down"}, auth_method="x")

    def test_missing_access_token_raises_generic_message(self) -> None:
        with pytest.raises(RuntimeError, match="missing access_token"):
            _build_session("twitch", {}, auth_method="x")


class _FakeResponse:
    """http.client.HTTPResponse stand-in for the OAuth POST helpers."""

    def __init__(self, payload: bytes) -> None:
        self.payload = payload

    def read(self) -> bytes:
        return self.payload

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        return None


class TestSafeUrlopen:
    def test_rejects_non_http_schemes(self) -> None:
        req = urllib.request.Request("ftp://example.com/file")  # noqa: S310 - deliberately invalid scheme to assert _safe_urlopen rejects it

        with pytest.raises(ValueError, match="Unsafe URL scheme"):
            _safe_urlopen(req, timeout=1.0)

    def test_opens_validated_https_urls(self, monkeypatch: pytest.MonkeyPatch) -> None:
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
                assert url == "https://oauth.test/token"
                assert timeout == 1.0
                return httpx.Response(200, content=b"{}", request=httpx.Request(method, url))

        monkeypatch.setattr("dova.shared.http._get_client", _FakeClient)
        req = urllib.request.Request("https://oauth.test/token", data=b"grant_type=x")

        with _safe_urlopen(req, timeout=1.0) as resp:
            assert resp.read() == b"{}"


class TestPostFormJson:
    def test_posts_form_and_parses_json(self) -> None:
        captured: list[urllib.request.Request] = []

        def fake_open(req: urllib.request.Request, _timeout: float) -> _FakeResponse:
            captured.append(req)
            return _FakeResponse(b'{"access_token": "tok"}')

        with patch("dova.manager.login._safe_urlopen", side_effect=fake_open):
            data = _post_form_json("https://oauth.test/token", {"grant_type": "authorization_code"})

        assert data == {"access_token": "tok"}
        req = captured[0]
        assert req.get_header("Accept") == "application/json"
        assert req.get_header("Content-type") == "application/x-www-form-urlencoded"
        assert req.get_header("User-agent") == "AI-Coding-ASMR-Studio/1.0"
        body = req.data
        assert isinstance(body, bytes)
        assert b"grant_type=authorization_code" in body

    def test_non_object_response_raises_type_error(self) -> None:
        with (
            patch("dova.manager.login._safe_urlopen", return_value=_FakeResponse(b"[1, 2]")),
            pytest.raises(TypeError, match="Unexpected OAuth response format"),
        ):
            _post_form_json("https://oauth.test/token", {"a": "b"})


class TestAccountManagerBasics:
    def test_fresh_manager_reports_disconnected(self, tmp_path: Path) -> None:
        manager = _file_manager(tmp_path)

        assert manager.status("twitch") == "disconnected"
        assert manager.status("GITHUB") == "disconnected"
        assert manager.account_label("twitch") == ""

    def test_disconnect_without_session_is_clean(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        manager = _file_manager(tmp_path)
        caplog.set_level(logging.INFO, logger="dova.manager.login")

        manager.disconnect("twitch")

        assert manager.status("twitch") == "disconnected"
        assert "[account_manager] disconnected twitch" in caplog.text

    def test_connected_session_exposes_label_but_not_tokens(self, tmp_path: Path) -> None:
        manager = _file_manager(tmp_path)
        manager.store.save(_session())

        assert manager.status("twitch") == "connected"
        assert manager.account_label("twitch") == "twitch Label"


class TestGetValidAccessToken:
    def test_returns_none_without_session(self, tmp_path: Path) -> None:
        assert _file_manager(tmp_path).get_valid_access_token("twitch") is None

    def test_returns_token_when_not_expiring(self, tmp_path: Path) -> None:
        manager = _file_manager(tmp_path)
        manager.store.save(_session())

        assert manager.get_valid_access_token("twitch") == "tok-1"

    def test_non_expiring_session_never_refreshes(self, tmp_path: Path) -> None:
        manager = _file_manager(tmp_path)
        manager.store.save(_session(expires_at=0.0))

        assert manager.get_valid_access_token("twitch") == "tok-1"

    def test_expired_session_without_refresh_token_returns_none(self, tmp_path: Path) -> None:
        manager = _file_manager(tmp_path)
        session = _session(expires_at=time.time() - 10.0)
        session["refresh_token"] = ""
        manager.store.save(session)

        assert manager.get_valid_access_token("twitch") is None

    def test_refreshes_expiring_session_and_persists(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        manager = _file_manager(tmp_path)
        expired = _session(expires_at=time.time() - 10.0)
        manager.store.save(expired)
        refreshed = _session(token="tok-new", expires_at=time.time() + 3600.0)  # noqa: S106 - fake test credential, not a real secret

        def fake_refresh(_old: AccountSession) -> AccountSession:
            return refreshed

        monkeypatch.setattr(manager, "_refresh_session", fake_refresh)

        assert manager.get_valid_access_token("twitch") == "tok-new"
        assert manager.store.load("twitch") == refreshed


class TestRefreshSession:
    def test_rebuilds_session_from_token_endpoint(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        manager = _file_manager(tmp_path)
        session = _session(expires_at=time.time() - 10.0)
        captured: list[tuple[str, dict[str, str]]] = []

        def fake_post(url: str, params: dict[str, str]) -> dict[str, object]:
            captured.append((url, dict(params)))
            return {"access_token": "tok-new", "refresh_token": "ref-new", "expires_in": 7200}

        monkeypatch.setattr("dova.manager.login._post_form_json", fake_post)
        monkeypatch.setenv("TWITCH_CLIENT_ID", "cid")
        monkeypatch.setenv("TWITCH_CLIENT_SECRET", "csec")

        rebuilt = manager._refresh_session(session)

        assert rebuilt["access_token"] == "tok-new"
        assert rebuilt["refresh_token"] == "ref-new"
        assert rebuilt["auth_method"] == "oauth_pkce"
        assert rebuilt["account_label"] == "twitch Label"
        url, params = captured[0]
        assert url == PLATFORM_SPECS["twitch"].token_url
        assert params["grant_type"] == "refresh_token"
        assert params["refresh_token"] == "ref-1"
        assert params["client_id"] == "cid"
        assert params["client_secret"] == "csec"

    def test_missing_client_id_raises(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        manager = _file_manager(tmp_path)
        monkeypatch.delenv("TWITCH_CLIENT_ID", raising=False)

        with pytest.raises(RuntimeError, match="Cannot refresh Twitch token"):
            manager._refresh_session(_session())


class TestConnect:
    def test_unsupported_platform_raises(self, tmp_path: Path) -> None:
        manager = _file_manager(tmp_path)

        with pytest.raises(ValueError, match="Unsupported platform 'myspace'"):
            manager.connect("myspace")

    def test_unconfigured_platform_raises(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        manager = _file_manager(tmp_path)
        monkeypatch.delenv("YOUTUBE_CLIENT_ID", raising=False)
        monkeypatch.delenv("YOUTUBE_CLIENT_SECRET", raising=False)

        with pytest.raises(RuntimeError, match="YOUTUBE_CLIENT_ID"):
            manager.connect("youtube")

    def test_github_uses_cli_when_installed(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        manager = _file_manager(tmp_path)
        calls: list[list[str]] = []

        def fake_run(args: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
            calls.append(list(args))
            if "--web" in args:
                return subprocess.CompletedProcess(args, 0)
            return subprocess.CompletedProcess(args, 0, stdout="  ghp_tok  \n")

        monkeypatch.setattr("dova.manager.login.shutil.which", _gh_installed)
        monkeypatch.setattr("dova.manager.login.subprocess.run", fake_run)

        with patch.dict(os.environ, {}, clear=True):
            session = manager.connect("github")

        assert session["auth_method"] == "gh_cli"
        assert session["access_token"] == "ghp_tok"
        assert session["account_label"] == "GitHub (gh CLI)"
        assert calls[0] == ["gh", "auth", "login", "--web", "--hostname", "github.com"]
        assert calls[1] == ["gh", "auth", "token"]
        assert manager.status("github") == "connected"

    def test_github_cli_login_failure_raises(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        manager = _file_manager(tmp_path)

        def fake_run(args: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(args, 1)

        monkeypatch.setattr("dova.manager.login.shutil.which", _gh_installed)
        monkeypatch.setattr("dova.manager.login.subprocess.run", fake_run)

        with pytest.raises(RuntimeError, match="did not complete successfully"):
            manager.connect("github")

    def test_github_cli_token_failure_raises(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        manager = _file_manager(tmp_path)

        def fake_run(args: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
            if "--web" in args:
                return subprocess.CompletedProcess(args, 0)
            return subprocess.CompletedProcess(args, 1, stdout="")

        monkeypatch.setattr("dova.manager.login.shutil.which", _gh_installed)
        monkeypatch.setattr("dova.manager.login.subprocess.run", fake_run)

        with pytest.raises(RuntimeError, match="Could not retrieve token"):
            manager.connect("github")


def _gh_installed(_name: str) -> str | None:
    return "gh"


def _no_sleep(_seconds: float) -> None:
    return None


def _open_any_browser(_url: str) -> bool:
    return True


def _device_flow_manager(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AccountManager:
    monkeypatch.setattr("dova.manager.login.time.sleep", _no_sleep)
    monkeypatch.setattr("dova.manager.login.webbrowser.open", _open_any_browser)
    monkeypatch.setenv("TWITCH_CLIENT_ID", "cid")
    monkeypatch.setenv("TWITCH_CLIENT_SECRET", "csec")
    return _file_manager(tmp_path)


class TestConnectDeviceFlow:
    def test_happy_path_polls_until_authorized(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        manager = _device_flow_manager(tmp_path, monkeypatch)
        captured: list[tuple[str, dict[str, str]]] = []
        responses: list[dict[str, object]] = [
            {
                "device_code": "dc-1",
                "user_code": "ABCD-1234",
                "verification_uri": "https://example.com/activate",
                "interval": 2,
                "expires_in": 300,
            },
            {"error": "authorization_pending"},
            {"error": "slow_down"},
            {
                "access_token": "tok-device",
                "refresh_token": "ref-device",
                "expires_in": 3600,
                "scope": "chat:read",
            },
        ]

        def fake_post(url: str, params: dict[str, str]) -> dict[str, object]:
            captured.append((url, dict(params)))
            return responses.pop(0)

        monkeypatch.setattr("dova.manager.login._post_form_json", fake_post)

        session = manager.connect("twitch")

        assert session["auth_method"] == "device_flow"
        assert session["access_token"] == "tok-device"
        assert session["scopes"] == ["chat:read"]
        assert manager.status("twitch") == "connected"
        first_url, first_params = captured[0]
        assert first_url == PLATFORM_SPECS["twitch"].device_code_url
        assert first_params["client_id"] == "cid"
        assert first_params["scope"] == "chat:read"
        poll_url, poll_params = captured[1]
        assert poll_url == PLATFORM_SPECS["twitch"].token_url
        assert poll_params["grant_type"] == "urn:ietf:params:oauth:grant-type:device_code"
        assert poll_params["device_code"] == "dc-1"
        assert poll_params["client_secret"] == "csec"

    def test_device_error_raises(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        manager = _device_flow_manager(tmp_path, monkeypatch)
        responses: list[dict[str, object]] = [
            {"device_code": "dc-1", "verification_uri": "https://example.com/activate"},
            {"error": "expired_token"},
        ]

        def fake_post(_url: str, _params: dict[str, str]) -> dict[str, object]:
            return responses.pop(0)

        monkeypatch.setattr("dova.manager.login._post_form_json", fake_post)

        with pytest.raises(RuntimeError, match="device sign-in failed: expired_token"):
            manager.connect("twitch")

    def test_network_error_is_wrapped(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        manager = _device_flow_manager(tmp_path, monkeypatch)
        responses: list[dict[str, object]] = [
            {"device_code": "dc-1", "verification_uri": "https://example.com/activate"},
        ]

        def fake_post(_url: str, _params: dict[str, str]) -> dict[str, object]:
            if responses:
                return responses.pop(0)
            msg = "no network"
            raise urllib.error.URLError(msg)

        monkeypatch.setattr("dova.manager.login._post_form_json", fake_post)

        with pytest.raises(RuntimeError, match="Network error during Twitch sign-in"):
            manager.connect("twitch")

    def test_invalid_device_response_raises(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        manager = _device_flow_manager(tmp_path, monkeypatch)

        def fake_post(_url: str, _params: dict[str, str]) -> dict[str, object]:
            return {"device_code": "", "verification_uri": ""}

        monkeypatch.setattr("dova.manager.login._post_form_json", fake_post)

        with pytest.raises(RuntimeError, match="Invalid device-code response from Twitch"):
            manager.connect("twitch")


def _pkce_browser(
    callback_qs: dict[str, list[str]],
    opened: list[str],
) -> Callable[[str], bool]:
    """Stand-in browser: hits the local loopback callback like the real flow."""

    def open_auth_url(auth_url: str) -> bool:
        opened.append(auth_url)
        parsed = urllib.parse.urlparse(auth_url)
        qs = urllib.parse.parse_qs(parsed.query)
        redirect_uri = qs["redirect_uri"][0]
        with contextlib.suppress(urllib.error.URLError):
            urllib.request.urlopen(redirect_uri, timeout=5.0)  # noqa: S310 - loopback URL built from the server's own redirect_uri
        merged = {"state": qs["state"], **callback_qs}
        query = urllib.parse.urlencode(merged, doseq=True)
        with urllib.request.urlopen(f"{redirect_uri}?{query}", timeout=5.0) as resp:  # noqa: S310 - loopback URL built from the server's own redirect_uri
            assert resp.status == 200
        return True

    return open_auth_url


class TestConnectPkceLoopback:
    def test_happy_path_captures_code_via_loopback(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        manager = _file_manager(tmp_path)
        monkeypatch.setenv("YOUTUBE_CLIENT_ID", "yt-id")
        opened: list[str] = []
        monkeypatch.setattr(
            "dova.manager.login.webbrowser.open",
            _pkce_browser({"code": ["good-code"]}, opened),
        )
        token_payload: dict[str, object] = {
            "access_token": "tok-yt",
            "refresh_token": "ref-yt",
            "expires_in": 3600,
            "scope": ["https://www.googleapis.com/auth/youtube.readonly"],
        }
        captured: list[tuple[str, dict[str, str]]] = []

        def fake_post(url: str, params: dict[str, str]) -> dict[str, object]:
            captured.append((url, dict(params)))
            return token_payload

        monkeypatch.setattr("dova.manager.login._post_form_json", fake_post)

        session = manager.connect("youtube")

        assert session["platform"] == "youtube"
        assert session["auth_method"] == "oauth_pkce"
        assert session["access_token"] == "tok-yt"
        assert session["account_label"] == "YouTube"
        assert session["scopes"] == ["https://www.googleapis.com/auth/youtube.readonly"]
        assert manager.status("youtube") == "connected"
        auth_qs = urllib.parse.parse_qs(urllib.parse.urlparse(opened[0]).query)
        assert auth_qs["client_id"] == ["yt-id"]
        assert auth_qs["response_type"] == ["code"]
        assert auth_qs["code_challenge_method"] == ["S256"]
        assert len(auth_qs["state"][0]) > 0
        url, params = captured[0]
        assert url == PLATFORM_SPECS["youtube"].token_url
        assert params["grant_type"] == "authorization_code"
        assert params["code"] == "good-code"
        assert params["code_verifier"]

    def test_state_mismatch_aborts(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        manager = _file_manager(tmp_path)
        monkeypatch.setenv("YOUTUBE_CLIENT_ID", "yt-id")
        opened: list[str] = []
        monkeypatch.setattr(
            "dova.manager.login.webbrowser.open",
            _pkce_browser({"code": ["good-code"], "state": ["tampered"]}, opened),
        )

        with pytest.raises(RuntimeError, match="OAuth state mismatch"):
            manager.connect("youtube")

        assert manager.status("youtube") == "disconnected"

    def test_authorization_error_surfaces(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        manager = _file_manager(tmp_path)
        monkeypatch.setenv("YOUTUBE_CLIENT_ID", "yt-id")
        opened: list[str] = []
        monkeypatch.setattr(
            "dova.manager.login.webbrowser.open",
            _pkce_browser({"error": ["access_denied"]}, opened),
        )

        with pytest.raises(RuntimeError, match="authorization rejected: access_denied"):
            manager.connect("youtube")

    def test_missing_code_raises(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        manager = _file_manager(tmp_path)
        monkeypatch.setenv("YOUTUBE_CLIENT_ID", "yt-id")
        opened: list[str] = []
        monkeypatch.setattr(
            "dova.manager.login.webbrowser.open",
            _pkce_browser({"code": [""]}, opened),
        )
        real_parse_qs = urllib.parse.parse_qs

        def keep_blank_parse_qs(query: str) -> dict[str, list[str]]:
            # The handler drops blank params by default; keep them so the empty
            # ``code`` callback (a defensive guard) becomes observable.
            return real_parse_qs(query, keep_blank_values=True)

        monkeypatch.setattr(urllib.parse, "parse_qs", keep_blank_parse_qs)

        with pytest.raises(RuntimeError, match="did not return an authorization code"):
            manager.connect("youtube")


# --- AccountsDialog (tkinter replaced by fakes; no GUI is ever launched) ---


class _FakeTclError(Exception):
    """Mimics tkinter.TclError."""


class _FakeStringVar:
    """Mimics tkinter.StringVar."""

    def __init__(self, value: str = "") -> None:
        self._value = value

    def set(self, value: str) -> None:
        self._value = value

    def get(self) -> str:
        return self._value


class _FakeWidget:
    """Mimics tk.Label/tk.Button/tk.Frame well enough for AccountsDialog."""

    def __init__(self, master: object, **kwargs: object) -> None:
        self.master = master
        self.options: dict[str, object] = dict(kwargs)

    def pack(self, **kwargs: object) -> None:
        self.options.update(kwargs)

    def config(self, **kwargs: object) -> None:
        self.options.update(kwargs)


class _FakeToplevel:
    """Mimics tk.Toplevel well enough for AccountsDialog."""

    def __init__(self, master: object) -> None:
        self.master = master
        self.destroyed = False
        self.cancelled: list[str] = []
        self._next_after_id = 0

    def title(self, _text: str) -> None:
        return None

    def geometry(self, _geometry: str) -> None:
        return None

    def configure(self, **_kwargs: object) -> None:
        return None

    def transient(self, _master: object) -> None:
        return None

    def grab_set(self) -> None:
        return None

    def protocol(self, _name: str, _handler: Callable[[], None]) -> None:
        return None

    def after(self, _ms: int, _fn: Callable[[], None]) -> str:
        if self.destroyed:
            msg = "window destroyed"
            raise _FakeTclError(msg)
        self._next_after_id += 1
        return str(self._next_after_id)

    def after_cancel(self, after_id: str) -> None:
        if self.destroyed:
            msg = "invalid command name"
            raise _FakeTclError(msg)
        self.cancelled.append(after_id)

    def destroy(self) -> None:
        self.destroyed = True


class _FakeTkinterModule(ModuleType):
    """Typed tkinter stand-in module for GUI-free dialog imports."""

    TclError: type[Exception]
    Toplevel: type[_FakeToplevel]
    Label: type[_FakeWidget]
    Frame: type[_FakeWidget]
    Button: type[_FakeWidget]
    StringVar: type[_FakeStringVar]


def _fake_tkinter_module() -> _FakeTkinterModule:
    """Build a tkinter stand-in so ``dova.manager.ui.dialog`` imports GUI-free."""
    module = _FakeTkinterModule("tkinter")
    module.TclError = _FakeTclError
    module.Toplevel = _FakeToplevel
    module.Label = _FakeWidget
    module.Frame = _FakeWidget
    module.Button = _FakeWidget
    module.StringVar = _FakeStringVar
    return module


@pytest.fixture
def dialog_cls() -> Iterator[type[AccountsDialog]]:
    """Import the dialog with a fake tkinter and restore the real binding after."""
    original_tk = sys.modules.get("tkinter")
    sys.modules["tkinter"] = _fake_tkinter_module()
    sys.modules.pop("dova.manager.ui.dialog", None)
    try:
        module = importlib.import_module("dova.manager.ui.dialog")
        yield cast("type[AccountsDialog]", module.AccountsDialog)
    finally:
        sys.modules.pop("dova.manager.ui.dialog", None)
        if original_tk is not None:
            sys.modules["tkinter"] = original_tk
        else:
            sys.modules.pop("tkinter", None)
        with contextlib.suppress(ImportError):
            importlib.import_module("dova.manager.ui.dialog")


def _widget(widget: object) -> _FakeWidget:
    return cast("_FakeWidget", widget)


def _wait_for_connect_result(dialog: AccountsDialog) -> None:
    """Block until the connect worker has posted its result, without draining it."""
    for _ in range(200):
        if not dialog._results.empty():
            return
        time.sleep(0.05)
    pytest.fail("connect worker did not post a result in time")


class TestAccountsDialog:
    def test_rows_render_all_platforms_disconnected(
        self,
        dialog_cls: type[AccountsDialog],
        tmp_path: Path,
    ) -> None:
        manager = _file_manager(tmp_path)

        dialog = dialog_cls(cast("tk.Tk", object()), manager=manager)

        assert len(dialog.rows) == len(SUPPORTED_PLATFORMS)
        for platform in SUPPORTED_PLATFORMS:
            status_lbl, connect_btn, disconnect_btn = dialog.rows[platform]
            assert _widget(status_lbl).options["text"] == "○ Disconnected"
            assert _widget(connect_btn).options["text"] == "Connect Account"
            assert _widget(disconnect_btn).options["state"] == "disabled"
        assert dialog.feedback_var.get() == "Session store: local_file"

    def test_rows_show_connected_session(
        self,
        dialog_cls: type[AccountsDialog],
        tmp_path: Path,
    ) -> None:
        manager = _file_manager(tmp_path)
        manager.store.save(_session())

        dialog = dialog_cls(cast("tk.Tk", object()), manager=manager)

        status_lbl, connect_btn, disconnect_btn = dialog.rows["twitch"]
        assert _widget(status_lbl).options["text"] == "● twitch Label"
        assert _widget(connect_btn).options["text"] == "Reconnect"
        assert _widget(disconnect_btn).options["state"] == "normal"

    def test_disconnect_updates_rows_and_fires_callback(
        self,
        dialog_cls: type[AccountsDialog],
        tmp_path: Path,
    ) -> None:
        manager = _file_manager(tmp_path)
        manager.store.save(_session())
        changes: list[str] = []
        dialog = dialog_cls(cast("tk.Tk", object()), manager=manager, on_change=changes.append)

        dialog._disconnect("twitch")

        assert manager.status("twitch") == "disconnected"
        assert dialog.feedback_var.get() == "Disconnected Twitch."
        assert changes == ["twitch"]
        status_lbl, connect_btn, disconnect_btn = dialog.rows["twitch"]
        assert _widget(status_lbl).options["text"] == "○ Disconnected"
        assert _widget(connect_btn).options["text"] == "Connect Account"
        assert _widget(disconnect_btn).options["state"] == "disabled"

    def test_callback_failure_is_logged(
        self,
        dialog_cls: type[AccountsDialog],
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        manager = _file_manager(tmp_path)
        manager.store.save(_session())

        def bad(_platform: str) -> None:
            msg = "callback exploded"
            raise RuntimeError(msg)

        dialog = dialog_cls(cast("tk.Tk", object()), manager=manager, on_change=bad)
        caplog.set_level(logging.ERROR, logger="dova.manager.ui.dialog")

        dialog._disconnect("twitch")

        assert "account-change callback failed" in caplog.text

    def test_connect_async_reports_failure(
        self,
        dialog_cls: type[AccountsDialog],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.delenv("TWITCH_CLIENT_ID", raising=False)
        monkeypatch.delenv("TWITCH_CLIENT_SECRET", raising=False)
        manager = _file_manager(tmp_path)
        dialog = dialog_cls(cast("tk.Tk", object()), manager=manager)

        dialog._connect_async("twitch")

        status_lbl, connect_btn, _ = dialog.rows["twitch"]
        assert _widget(status_lbl).options["text"] == "Waiting for browser..."
        assert _widget(connect_btn).options["state"] == "disabled"
        assert dialog.feedback_var.get() == "Opening Twitch sign-in in your browser..."
        _wait_for_connect_result(dialog)
        dialog._poll_results()
        assert "Twitch sign-in failed" in dialog.feedback_var.get()
        assert _widget(connect_btn).options["state"] == "normal"

    def test_connect_async_reports_success(
        self,
        dialog_cls: type[AccountsDialog],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        manager = _file_manager(tmp_path)
        saved = _session(token="tok-dialog")  # noqa: S106 - fake test credential, not a real secret

        def fake_connect(_platform: str) -> AccountSession:
            return saved

        monkeypatch.setattr(manager, "connect", fake_connect)
        changes: list[str] = []
        dialog = dialog_cls(cast("tk.Tk", object()), manager=manager, on_change=changes.append)

        dialog._connect_async("twitch")

        _wait_for_connect_result(dialog)
        dialog._poll_results()
        assert dialog.feedback_var.get() == "Connected Twitch."
        assert changes == ["twitch"]

    def test_close_cancels_timer_and_destroys_window(
        self,
        dialog_cls: type[AccountsDialog],
        tmp_path: Path,
    ) -> None:
        dialog = dialog_cls(cast("tk.Tk", object()), manager=_file_manager(tmp_path))
        win = cast("_FakeToplevel", dialog.win)
        timer = dialog._poll_timer

        dialog._close()

        assert timer is not None
        assert win.cancelled == [timer]
        assert win.destroyed is True
        assert dialog._closed is True

    def test_close_tolerates_already_destroyed_window(
        self,
        dialog_cls: type[AccountsDialog],
        tmp_path: Path,
    ) -> None:
        dialog = dialog_cls(cast("tk.Tk", object()), manager=_file_manager(tmp_path))
        win = cast("_FakeToplevel", dialog.win)
        win.destroyed = True

        dialog._close()

        assert dialog._closed is True

    def test_poll_marks_dialog_closed_when_window_gone(
        self,
        dialog_cls: type[AccountsDialog],
        tmp_path: Path,
    ) -> None:
        dialog = dialog_cls(cast("tk.Tk", object()), manager=_file_manager(tmp_path))
        win = cast("_FakeToplevel", dialog.win)
        win.destroyed = True
        dialog._closed = False

        dialog._poll_results()

        assert dialog._closed is True
