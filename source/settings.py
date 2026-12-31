# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>
"""Typed environment configuration loaded through pydantic-settings.

Every environment variable consumed by ``main.py`` and ``source/`` is declared
here. :func:`get_settings` returns a fresh :class:`Settings` instance so the
runtime and tests always observe the current process environment without a
stale global cache.
"""

import logging
from typing import Final

from pydantic import ValidationInfo, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_FALSY: Final = frozenset({"0", "false", "off", "no"})
_TRUTHY: Final = frozenset({"1", "true", "yes", "on"})

_FLOAT_RULES: Final[dict[str, tuple[float, float]]] = {
    "browser_lookup_timeout_sec": (8.0, 2.0),
    "discord_poll_interval_sec": (15.0, 5.0),
    "github_poll_interval_sec": (30.0, 15.0),
    "vision_poll_interval_sec": (60.0, 15.0),
    "x_poll_interval_sec": (30.0, 15.0),
}
_INT_RULES: Final[dict[str, tuple[int, int]]] = {
    "browser_lookup_max_chars": (1000, 200),
}


def _parse_falsy_flag(value: object) -> bool:
    return str(value).strip().lower() not in _FALSY


def _parse_truthy_flag(value: object) -> bool:
    return str(value).strip().lower() in _TRUTHY


def _parse_clamped_float(value: object, default: float, minimum: float) -> float:
    try:
        parsed = float(str(value).strip())
    except ValueError:
        return default
    return max(minimum, parsed)


def _parse_clamped_int(value: object, default: int, minimum: int) -> int:
    try:
        parsed = int(str(value).strip())
    except ValueError:
        return default
    return max(minimum, parsed)


class Settings(BaseSettings):  # type: ignore[explicit-any]
    """Environment-backed application settings with tolerant fallbacks."""

    model_config = SettingsConfigDict(
        extra="ignore",
        env_file=".env",
        env_file_encoding="utf-8",
    )

    # Logging and UI
    log_level: str = "INFO"
    log_file: str = ""
    animations: bool = True

    # Local SQLite memory
    memory_enabled: bool = True
    memory_db_path: str = ""

    # Browser lookup
    browser_lookup_enabled: bool = True
    browser_lookup_open: bool = True
    browser_lookup_timeout_sec: float = 8.0
    browser_lookup_max_chars: int = 1000

    # Live stream chat readers
    twitch_channel: str = ""
    youtube_video_id: str = ""
    youtube_api_key: str = ""
    youtube_live_chat_id: str = ""
    kick_channel: str = ""
    kick_chatroom_id: str = ""

    # X (Twitter) API bridge
    x_bearer_token: str = ""
    x_user_access_token: str = ""
    x_user_id: str = ""
    x_query: str = ""
    x_poll_interval_sec: float = 30.0

    # GitHub REST bridge
    github_repo: str = ""
    github_token: str = ""
    github_poll_interval_sec: float = 30.0

    # Discord REST bridge
    discord_bot_token: str = ""
    discord_channel_id: str = ""
    discord_webhook_url: str = ""
    discord_poll_interval_sec: float = 15.0

    # Manager OAuth app credentials
    youtube_client_id: str = ""
    youtube_client_secret: str = ""
    twitch_client_id: str = ""
    twitch_client_secret: str = ""
    x_client_id: str = ""
    x_client_secret: str = ""
    kick_client_id: str = ""
    kick_client_secret: str = ""
    github_client_id: str = ""
    github_client_secret: str = ""

    # OBS WebSocket v5 bridge
    obs_ws_url: str = ""
    obs_ws_password: str = ""
    obs_scene_map: str = ""

    # Strictly local voice TTS/STT bridge
    tts_enabled: bool = False
    tts_backend: str = ""
    tts_voice: str = ""
    stt_enabled: bool = False
    stt_backend: str = "faster_whisper"
    stt_model: str = "tiny"
    stt_lang: str = "en"

    # Strictly local vision bridge
    vision_enabled: bool = False
    vision_model_path: str = ""
    vision_poll_interval_sec: float = 60.0

    @property
    def log_level_int(self) -> int:
        """Return log level as logging constant."""
        raw = self.log_level.strip().upper()
        if not raw:
            return logging.INFO
        if raw.isdigit():
            return int(raw)
        return {
            "CRITICAL": logging.CRITICAL,
            "ERROR": logging.ERROR,
            "WARNING": logging.WARNING,
            "INFO": logging.INFO,
            "DEBUG": logging.DEBUG,
        }.get(raw, logging.INFO)

    def resolve_log_file(self, default_path: str | None = None) -> str | None:
        """Resolve log file path, returning None if disabled."""
        text = self.log_file.strip()
        if text.lower() in {"", "0", "off", "false", "no", "none"}:
            return None
        return text or (default_path or "")

    def get_oauth_client_id(self, platform: str) -> str:
        """Get OAuth client_id for a platform."""
        key = f"{platform.lower()}_client_id"
        return getattr(self, key, "").strip()

    def get_oauth_client_secret(self, platform: str) -> str:
        """Get OAuth client_secret for a platform."""
        key = f"{platform.lower()}_client_secret"
        return getattr(self, key, "").strip()

    @field_validator("animations", "memory_enabled", mode="before")
    @classmethod
    def _validate_falsy_flag(cls, value: object) -> bool:
        return _parse_falsy_flag(value)

    @field_validator(
        "browser_lookup_enabled",
        "browser_lookup_open",
        "tts_enabled",
        "stt_enabled",
        "vision_enabled",
        mode="before",
    )
    @classmethod
    def _validate_truthy_flag(cls, value: object) -> bool:
        return _parse_truthy_flag(value)

    @field_validator(*_FLOAT_RULES, mode="before")
    @classmethod
    def _validate_clamped_float(cls, value: object, info: ValidationInfo) -> float:  # type: ignore[explicit-any]
        field_name = info.field_name
        if field_name is None:
            msg = "field_name is None"
            raise ValueError(msg)
        default, minimum = _FLOAT_RULES[field_name]
        return _parse_clamped_float(value, default, minimum)

    @field_validator(*_INT_RULES, mode="before")
    @classmethod
    def _validate_clamped_int(cls, value: object, info: ValidationInfo) -> int:  # type: ignore[explicit-any]
        field_name = info.field_name
        if field_name is None:
            msg = "field_name is None"
            raise ValueError(msg)
        default, minimum = _INT_RULES[field_name]
        return _parse_clamped_int(value, default, minimum)


def get_settings() -> Settings:
    """Load the current process environment through pydantic-settings."""
    return Settings()
