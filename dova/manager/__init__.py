"""Dova-Manager: API-key management, platform-client management, account login.

Public API re-exports so bridges can ``from dova.manager import AccountManager,
resolve_access_token`` (and ``load_oauth_app_config`` where needed).
"""

from dova.manager.clients import (
    SUPPORTED_PLATFORMS,
    AccountSession,
    generate_pkce_pair,
    load_oauth_app_config,
)
from dova.manager.keys import SessionStore, resolve_access_token
from dova.manager.login import AccountManager

__all__ = [
    "SUPPORTED_PLATFORMS",
    "AccountManager",
    "AccountSession",
    "SessionStore",
    "generate_pkce_pair",
    "load_oauth_app_config",
    "resolve_access_token",
]
