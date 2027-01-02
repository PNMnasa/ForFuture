"""Platform OAuth registry and app-credential loading for Dova-Manager.

OAuth app credentials (``client_id`` / ``client_secret``) are loaded from
environment variables (e.g. ``TWITCH_CLIENT_ID``, ``TWITCH_CLIENT_SECRET``)
or the gitignored local JSON config file ``manager_oauth_apps.json``.
"""

import base64
import hashlib
import json
import os
import secrets
from dataclasses import dataclass
from typing import TypedDict
lazy from pathlib import Path

from dova.config import MANAGER_OAUTH_CONFIG_PATH
from dova.shared.json_utils import as_dict, as_list, as_str, loads_object

# ``_coerce_session`` is re-exported on purpose: ``SessionStore`` (keys.py)
# coerces persisted sessions through this seam.
__all__ = ["SUPPORTED_PLATFORMS", "_coerce_session"]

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
            data = loads_object(config_path.read_text(encoding="utf-8"))
        except OSError, json.JSONDecodeError:
            data = {}
        entry = as_dict(data.get(key))
        client_id = client_id or as_str(entry.get("client_id", "")).strip()
        client_secret = client_secret or as_str(entry.get("client_secret", "")).strip()

    return {"client_id": client_id, "client_secret": client_secret}


def _coerce_session(platform: str, raw: dict[str, object]) -> AccountSession:
    raw_scopes = raw.get("scopes")
    scopes = [as_str(s) for s in as_list(raw_scopes)]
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
