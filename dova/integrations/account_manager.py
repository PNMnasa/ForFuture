# pyright: reportMissingImports=false, reportMissingModuleSource=false
"""OBS-style OAuth account linking for # Manager (YouTube, Twitch, X, Kick, GitHub).

Strictly isolated from # AI's simulated ``gh-cli``: this module never imports
``dova.core.fake_gh_cli``.

How authentication works:
- The user signs in once directly inside each platform's own browser login page
  (or ``gh auth login --web`` for GitHub when the real ``gh`` CLI is installed).
- OAuth app credentials (``client_id`` / ``client_secret``) are loaded from
  environment variables (e.g. ``TWITCH_CLIENT_ID``, ``TWITCH_CLIENT_SECRET``)
  or the gitignored local JSON config file ``manager_oauth_apps.json``.
- Resulting tokens/sessions are stored locally in the OS keyring when ``keyring``
  is installed, or in the gitignored ``manager_sessions.json`` store with
  restrictive file permissions. Raw tokens are never logged.
"""

import base64
import contextlib
import hashlib
import http.server
import json
import logging
import os
import secrets
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from dataclasses import dataclass
from typing import Protocol, Self, TypedDict, override
lazy from pathlib import Path

from dova.config import MANAGER_OAUTH_CONFIG_PATH, MANAGER_SESSIONS_PATH

logger = logging.getLogger(__name__)

_KEYRING_SERVICE = "ai-coding-asmr-studio"
_USER_AGENT = "AI-Coding-ASMR-Studio/1.0"
_EXPIRY_LEEWAY_SEC = 60.0


class _KeyringProtocol(Protocol):
    def set_password(self, service: str, username: str, password: str) -> None: ...
    def get_password(self, service: str, username: str) -> str | None: ...
    def delete_password(self, service: str, username: str) -> None: ...


SUPPORTED_PLATFORMS: tuple[str, ...] = ("youtube", "twitch", "x", "kick", "github")


class OAuthAppConfig(TypedDict):
    """OAuth app configuration."""

    client_id: str
    client_secret: str


class AccountSession(TypedDict):
    """Account session."""

    platform: str
    account_label: str
    access_token: str
    refresh_token: str
    expires_at: float
    scopes: list[str]
    auth_method: str


@dataclass(frozen=True)
class PlatformOAuthSpec:
    """Platform-specific OAuth spec."""

    platform: str
    display_name: str
    authorize_url: str
    token_url: str
    scopes: tuple[str, ...]
    device_code_url: str = ""
    uses_pkce: bool = True
    prefer_cli: bool = False


PLATFORM_SPECS: dict[str, PlatformOAuthSpec] = {
    "youtube": PlatformOAuthSpec(
        platform="youtube",
        display_name="YouTube",
        authorize_url="https://accounts.google.com/o/oauth2/v2/auth",
        token_url="https://oauth2.googleapis.com/token",  # nosec: B106 - OAuth token endpoint, not a password  # noqa: S106 - hardcoded value is a placeholder token_url, not a real secret
        scopes=("https://www.googleapis.com/auth/youtube.readonly",),
        uses_pkce=True,
    ),
    "twitch": PlatformOAuthSpec(
        platform="twitch",
        display_name="Twitch",
        authorize_url="https://id.twitch.tv/oauth2/authorize",
        token_url="https://id.twitch.tv/oauth2/token",  # nosec: B106 - OAuth token endpoint, not a password  # noqa: S106 - hardcoded value is a placeholder token_url, not a real secret
        device_code_url="https://id.twitch.tv/oauth2/device",
        scopes=("chat:read",),
        uses_pkce=False,
    ),
    "x": PlatformOAuthSpec(
        platform="x",
        display_name="X (Twitter)",
        authorize_url="https://twitter.com/i/oauth2/authorize",
        token_url="https://api.x.com/2/oauth2/token",  # nosec: B106 - OAuth token endpoint, not a password  # noqa: S106 - hardcoded value is a placeholder token_url, not a real secret
        scopes=("tweet.read", "tweet.write", "users.read", "offline.access"),
        uses_pkce=True,
    ),
    "kick": PlatformOAuthSpec(
        platform="kick",
        display_name="Kick",
        authorize_url="https://id.kick.com/oauth/authorize",
        token_url="https://id.kick.com/oauth/token",  # nosec: B106 - OAuth token endpoint, not a password  # noqa: S106 - hardcoded value is a placeholder token_url, not a real secret
        scopes=("user:read", "chat:read"),
        uses_pkce=True,
    ),
    "github": PlatformOAuthSpec(
        platform="github",
        display_name="GitHub",
        authorize_url="https://github.com/login/oauth/authorize",
        token_url="https://github.com/login/oauth/access_token",  # nosec: B106 - OAuth token endpoint, not a password  # noqa: S106 - hardcoded value is a placeholder token_url, not a real secret
        device_code_url="https://github.com/login/device/code",
        scopes=("read:user", "repo"),
        uses_pkce=False,
        prefer_cli=True,
    ),
}


def generate_pkce_pair() -> tuple[str, str]:
    """Generate an RFC 7636 PKCE ``(code_verifier, code_challenge)`` pair using S256."""
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def load_oauth_app_config(
    platform: str,
    config_path: Path | None = MANAGER_OAUTH_CONFIG_PATH,
) -> OAuthAppConfig:
    """Load OAuth client_id/client_secret from env vars or gitignored local JSON config."""
    key = platform.strip().lower()
    env_prefix = key.upper()
    client_id = os.getenv(f"{env_prefix}_CLIENT_ID", "").strip()
    client_secret = os.getenv(f"{env_prefix}_CLIENT_SECRET", "").strip()

    if (not client_id or not client_secret) and config_path is not None and config_path.is_file():
        try:
            data = json.loads(config_path.read_text(encoding="utf-8"))
        except OSError, json.JSONDecodeError:
            data = {}
        if isinstance(data, dict):
            entry = data.get(key)
            if isinstance(entry, dict):
                client_id = client_id or str(entry.get("client_id", "")).strip()
                client_secret = client_secret or str(entry.get("client_secret", "")).strip()

    return {"client_id": client_id, "client_secret": client_secret}


def _try_import_keyring() -> _KeyringProtocol | None:
    try:
        import keyring  # noqa: PLC0415 - intentional lazy/local import so optional bridges stay loadable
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

    def _read_file_store(self) -> dict[str, AccountSession]:
        if self.fallback_path is None or not self.fallback_path.is_file():
            return {}
        try:
            encoded = self.fallback_path.read_text(encoding="utf-8").strip()
            if not encoded:
                return {}
            decoded = base64.b64decode(encoded.encode("ascii")).decode("utf-8")
            raw = json.loads(decoded)
        except OSError, ValueError, json.JSONDecodeError:
            return {}
        if not isinstance(raw, dict):
            return {}
        sessions: dict[str, AccountSession] = {}
        for key, value in raw.items():
            if isinstance(key, str) and isinstance(value, dict):
                sessions[key] = _coerce_session(key, value)
        return sessions

    def _write_file_store(self, sessions: dict[str, AccountSession]) -> None:
        if self.fallback_path is None:
            return
        self.fallback_path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(sessions, ensure_ascii=False).encode("utf-8")
        encoded = base64.b64encode(payload).decode("ascii")
        self.fallback_path.write_text(encoded, encoding="utf-8")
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
            return _coerce_session(key, parsed) if isinstance(parsed, dict) else None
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


def _coerce_session(platform: str, raw: dict[str, object]) -> AccountSession:
    raw_scopes = raw.get("scopes")
    scopes = [str(s) for s in raw_scopes] if isinstance(raw_scopes, list) else []
    raw_exp = raw.get("expires_at", 0.0)
    expires_at = float(raw_exp) if isinstance(raw_exp, (int, float)) else 0.0
    return {
        "platform": str(raw.get("platform") or platform),
        "account_label": str(raw.get("account_label") or platform),
        "access_token": str(raw.get("access_token") or ""),
        "refresh_token": str(raw.get("refresh_token") or ""),
        "expires_at": expires_at,
        "scopes": scopes,
        "auth_method": str(raw.get("auth_method") or "oauth"),
    }


class _HTTPResponse(Protocol):
    """Protocol for http.client.HTTPResponse-like objects."""

    def read(self) -> bytes: ...
    def decode(self, encoding: str = "utf-8", errors: str = "strict") -> str: ...
    def __enter__(self) -> Self: ...
    def __exit__(self, *args: object) -> None: ...
    @property
    def status(self) -> int: ...
    @property
    def headers(self) -> object: ...


def _safe_urlopen(req: urllib.request.Request, timeout: float) -> _HTTPResponse:
    """Open URL only for http/https schemes (mitigates B310)."""
    full_url = req.full_url if hasattr(req, "full_url") else req.get_full_url()
    parsed = urllib.parse.urlparse(full_url)
    if parsed.scheme not in ("http", "https"):
        msg = f"Unsafe URL scheme: {parsed.scheme}"
        raise ValueError(msg)
    return urllib.request.urlopen(req, timeout=timeout)  # nosec: B310 - validated http/https scheme above  # type: ignore[no-any-return]  # noqa: S310 - URL schemes are validated upstream; only vetted schemes reach the opener


def _post_form_json(
    url: str,
    params: dict[str, str],
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 15.0,
) -> dict[str, object]:
    body = urllib.parse.urlencode(params).encode("utf-8")
    req_headers = {
        "Accept": "application/json",
        "Content-Type": "application/x-www-form-urlencoded",
        "User-Agent": _USER_AGENT,
    }
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=body, method="POST", headers=req_headers)  # noqa: S310 - URL schemes are validated upstream; only vetted schemes reach the opener
    with _safe_urlopen(req, timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if not isinstance(data, dict):
        msg = f"Unexpected OAuth response format from {url}"
        raise TypeError(msg)
    return data


def _build_session(
    platform: str,
    token_data: dict[str, object],
    *,
    auth_method: str,
    fallback_refresh: str = "",
    account_label: str = "",
) -> AccountSession:
    access_token = str(token_data.get("access_token") or "")
    if not access_token:
        err = str(
            token_data.get("error_description")
            or token_data.get("error")
            or "missing access_token",
        )
        msg = f"OAuth sign-in failed for {platform}: {err}"
        raise RuntimeError(msg)
    refresh_token = str(token_data.get("refresh_token") or fallback_refresh)
    raw_expires = token_data.get("expires_in")
    expires_at = (
        time.time() + float(raw_expires)
        if isinstance(raw_expires, (int, float)) and float(raw_expires) > 0
        else 0.0
    )
    raw_scope = token_data.get("scope")
    if isinstance(raw_scope, list):
        scopes = [str(s) for s in raw_scope]
    elif isinstance(raw_scope, str):
        scopes = [s for s in raw_scope.replace(",", " ").split() if s]
    else:
        scopes = list(PLATFORM_SPECS[platform].scopes)

    return {
        "platform": platform,
        "account_label": account_label or PLATFORM_SPECS[platform].display_name,
        "access_token": access_token,
        "refresh_token": refresh_token,
        "expires_at": expires_at,
        "scopes": scopes,
        "auth_method": auth_method,
    }


class AccountManager:
    """Manages OBS-style user-initiated account connections for # Manager."""

    def __init__(
        self,
        store: SessionStore | None = None,
        config_path: Path | None = MANAGER_OAUTH_CONFIG_PATH,
    ) -> None:
        """Initialize the account manager."""
        self.store = store if store is not None else SessionStore()
        self.config_path = config_path

    def status(self, platform: str) -> str:
        """Return 'connected' or 'disconnected' without exposing any token values."""
        session = self.store.load(platform)
        return (
            "connected" if session is not None and bool(session["access_token"]) else "disconnected"
        )

    def account_label(self, platform: str) -> str:
        """Account label."""
        session = self.store.load(platform)
        if session is None:
            return ""
        return session["account_label"]

    def disconnect(self, platform: str) -> None:
        """Remove stored local session for the platform."""
        self.store.delete(platform)
        logger.info("[account_manager] disconnected %s", platform)

    def get_valid_access_token(self, platform: str) -> str | None:
        """Return a valid access token, auto-refreshing via refresh_token if expiring."""
        key = platform.strip().lower()
        session = self.store.load(key)
        if session is None:
            return None
        expires_at = session["expires_at"]
        if expires_at == 0.0 or (expires_at - time.time()) > _EXPIRY_LEEWAY_SEC:
            return session["access_token"]
        if not session["refresh_token"]:
            return None
        refreshed = self._refresh_session(session)
        self.store.save(refreshed)
        logger.info("[account_manager] refreshed session for %s", key)
        return refreshed["access_token"]

    def _refresh_session(self, session: AccountSession) -> AccountSession:
        platform = session["platform"]
        spec = PLATFORM_SPECS[platform]
        app = load_oauth_app_config(platform, self.config_path)
        if not app["client_id"]:
            msg = f"Cannot refresh {spec.display_name} token: missing {platform.upper()}_CLIENT_ID."
            raise RuntimeError(
                msg,
            )
        params = {
            "grant_type": "refresh_token",
            "refresh_token": session["refresh_token"],
            "client_id": app["client_id"],
        }
        if app["client_secret"]:
            params["client_secret"] = app["client_secret"]
        token_data = _post_form_json(spec.token_url, params)
        return _build_session(
            platform,
            token_data,
            auth_method=session["auth_method"],
            fallback_refresh=session["refresh_token"],
            account_label=session["account_label"],
        )

    def connect(self, platform: str) -> AccountSession:
        """Start the official user-driven sign-in flow for the selected platform."""
        key = platform.strip().lower()
        if key not in PLATFORM_SPECS:
            allowed = ", ".join(SUPPORTED_PLATFORMS)
            msg = f"Unsupported platform {platform!r} (expected one of: {allowed})"
            raise ValueError(msg)
        spec = PLATFORM_SPECS[key]

        # Prefer official `gh auth login --web` for GitHub when the real gh CLI is installed.
        if spec.prefer_cli and key == "github" and shutil.which("gh"):
            session = self._connect_github_cli()
            self.store.save(session)
            logger.info("[account_manager] connected github via gh CLI")
            return session

        app = load_oauth_app_config(key, self.config_path)
        if not app["client_id"]:
            env_id = f"{key.upper()}_CLIENT_ID"
            msg = (
                f"{spec.display_name} OAuth is not configured. Set {env_id} (and optionally "
                f"{key.upper()}_CLIENT_SECRET) in your environment or {self.config_path}."
            )
            raise RuntimeError(
                msg,
            )

        if spec.device_code_url:
            session = self._connect_device_flow(spec, app)
        else:
            session = self._connect_pkce_loopback(spec, app)

        self.store.save(session)
        logger.info("[account_manager] connected %s (%s)", key, session["auth_method"])
        return session

    def _connect_github_cli(self) -> AccountSession:
        result = subprocess.run(
            ["gh", "auth", "login", "--web", "--hostname", "github.com"],  # noqa: S607 - partial path refers to a validated/installed executable
            check=False,
        )
        if result.returncode != 0:
            msg = "gh auth login did not complete successfully."
            raise RuntimeError(msg)
        token_proc = subprocess.run(
            ["gh", "auth", "token"],  # noqa: S607 - partial path refers to a validated/installed executable
            check=False,
            capture_output=True,
            text=True,
        )
        token = token_proc.stdout.strip()
        if token_proc.returncode != 0 or not token:
            msg = "Could not retrieve token from `gh auth token` after login."
            raise RuntimeError(msg)
        return {
            "platform": "github",
            "account_label": "GitHub (gh CLI)",
            "access_token": token,
            "refresh_token": "",
            "expires_at": 0.0,
            "scopes": list(PLATFORM_SPECS["github"].scopes),
            "auth_method": "gh_cli",
        }

    def _connect_device_flow(
        self,
        spec: PlatformOAuthSpec,
        app: OAuthAppConfig,
    ) -> AccountSession:
        params = {
            "client_id": app["client_id"],
            "scope": " ".join(spec.scopes),
        }
        code_data = _post_form_json(spec.device_code_url, params)
        device_code = str(code_data.get("device_code") or "")
        user_code = str(code_data.get("user_code") or "")
        verify_url = str(code_data.get("verification_uri") or "")
        raw_interval = code_data.get("interval", 5)
        interval = max(
            2.0,
            float(raw_interval) if isinstance(raw_interval, (int, float)) else 5.0,
        )
        raw_expires = code_data.get("expires_in", 300)
        deadline = time.time() + (
            float(raw_expires) if isinstance(raw_expires, (int, float)) else 300.0
        )

        if not device_code or not verify_url:
            msg = f"Invalid device-code response from {spec.display_name}."
            raise RuntimeError(msg)

        logger.info(
            "[account_manager] %s device code %s - opening browser at %s",
            spec.display_name,
            user_code,
            verify_url,
        )
        webbrowser.open(verify_url)

        while time.time() < deadline:
            time.sleep(interval)
            poll_params = {
                "client_id": app["client_id"],
                "device_code": device_code,
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            }
            if app["client_secret"]:
                poll_params["client_secret"] = app["client_secret"]
            try:
                token_data = _post_form_json(spec.token_url, poll_params)
            except urllib.error.URLError as e:
                msg = f"Network error during {spec.display_name} sign-in: {e}"
                raise RuntimeError(msg) from e

            err = str(token_data.get("error") or "")
            if err == "authorization_pending":
                continue
            if err == "slow_down":
                interval += 2.0
                continue
            if err:
                msg = f"{spec.display_name} device sign-in failed: {err}"
                raise RuntimeError(msg)
            return _build_session(spec.platform, token_data, auth_method="device_flow")

        msg = f"{spec.display_name} device sign-in expired before authorization."
        raise RuntimeError(msg)

    def _connect_pkce_loopback(  # noqa: C901 - complexity kept to avoid a risky refactor of streaming logic
        self,
        spec: PlatformOAuthSpec,
        app: OAuthAppConfig,
    ) -> AccountSession:
        state = secrets.token_urlsafe(24)
        verifier, challenge = generate_pkce_pair()

        # Start ephemeral loopback server only long enough to capture the single callback.
        result: dict[str, str] = {}
        received = threading.Event()

        class _Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                parsed = urllib.parse.urlparse(self.path)
                qs = urllib.parse.parse_qs(parsed.query)
                if "code" in qs or "error" in qs:
                    result["code"] = qs.get("code", [""])[0]
                    result["state"] = qs.get("state", [""])[0]
                    result["error"] = qs.get("error", [""])[0]
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(
                        b"<html><body><h2>Account connected.</h2><p>You can close "
                        b"this window and return to AI Coding ASMR Studio.</p></body></html>",
                    )
                    received.set()
                else:
                    self.send_response(404)
                    self.end_headers()

            @override
            def log_message(self, format: str, *args: object) -> None:
                return

        server = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
        port = int(server.server_address[1])
        redirect_uri = f"http://127.0.0.1:{port}/callback"
        thread = threading.Thread(
            target=server.serve_forever,
            daemon=True,
            name="oauth-pkce",
        )
        thread.start()

        auth_params = {
            "client_id": app["client_id"],
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": " ".join(spec.scopes),
            "state": state,
        }
        if spec.uses_pkce:
            auth_params["code_challenge"] = challenge
            auth_params["code_challenge_method"] = "S256"
        auth_url = f"{spec.authorize_url}?{urllib.parse.urlencode(auth_params)}"
        webbrowser.open(auth_url)

        try:
            if not received.wait(timeout=180.0):
                msg = f"{spec.display_name} sign-in timed out waiting for callback."
                raise RuntimeError(msg)
        finally:
            server.shutdown()
            server.server_close()

        if result.get("error"):
            msg = f"{spec.display_name} authorization rejected: {result['error']}"
            raise RuntimeError(msg)
        if result.get("state") != state:
            msg = "OAuth state mismatch; aborting sign-in for safety."
            raise RuntimeError(msg)
        code = result.get("code", "")
        if not code:
            msg = f"{spec.display_name} callback did not return an authorization code."
            raise RuntimeError(msg)

        token_params = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": app["client_id"],
        }
        if spec.uses_pkce:
            token_params["code_verifier"] = verifier
        if app["client_secret"]:
            token_params["client_secret"] = app["client_secret"]

        token_data = _post_form_json(spec.token_url, token_params)
        return _build_session(spec.platform, token_data, auth_method="oauth_pkce")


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
