# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>
# ruff: noqa: E501 - long UI strings/comments are intentional
# ruff: noqa: FBT001 - established boolean APIs/call sites
# ruff: noqa: C901, PLR0912 - complexity limits are not enforced for these flows
# ruff: noqa: PLR0915 - complexity limits are not enforced for these flows
"""Centralized logging configuration for AI Vtuber Coding ASMR.

Logs go to stderr and a rotating UTF-8 log file so INFO, WARNING and ERROR
messages stay visible even when the app is launched without a console.

Environment variables:
- ``LOG_LEVEL``  Optional level name: DEBUG, INFO (default), WARNING, ERROR, CRITICAL.
- ``LOG_FILE``   Optional log file path. Set to ``off``/``0``/empty to disable
                 the file handler; defaults to ``source.config.LOG_FILE_PATH``.
"""
import argparse
import contextlib
import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from source.config import LOG_FILE_PATH, PROJECT_ROOT
from source.settings import get_settings

LOG_FORMAT = "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

logger = logging.getLogger(__name__)

_DISABLED_VALUES = {"", "0", "off", "false", "no", "none"}


def _handler_kind(handler: logging.Handler) -> str:
    kind = getattr(handler, "_keysound_kind", "")
    return kind if isinstance(kind, str) else ""


def _formatter() -> logging.Formatter:
    return logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT)


def _resolve_log_file(log_file: str | Path | bool | None) -> Path | None:
    if log_file is False:
        return None
    if isinstance(log_file, (str, Path)):
        text = str(log_file).strip()
        if text.lower() in _DISABLED_VALUES:
            return None
        if text:
            path = Path(text).expanduser()
            return path if path.is_absolute() else PROJECT_ROOT / path

    settings = get_settings()
    resolved = settings.resolve_log_file(str(LOG_FILE_PATH))
    return Path(resolved) if resolved else None


def configure_logging(
    _level: str | None = None,
    log_file: str | Path | bool | None = None,
) -> logging.Logger:
    """Configure root logging with an idempotent console handler and rotating file handler.

    Safe to call more than once: existing keysound handlers are reused or updated
    instead of duplicated, which keeps soft reloads and tests clean.
    """
    settings = get_settings()
    if _level is not None:
        settings.log_level = _level
    resolved = settings.log_level_int
    root = logging.getLogger()
    root.setLevel(resolved)

    # Console handler (stderr).
    console_handlers = [h for h in root.handlers if _handler_kind(h) == "console"]
    console: logging.Handler
    if console_handlers:
        console = console_handlers[0]
        for extra in console_handlers[1:]:
            root.removeHandler(extra)
            with contextlib.suppress(OSError):
                extra.close()
    else:
        console = logging.StreamHandler(sys.stderr)
        console.__dict__["_keysound_kind"] = "console"
        root.addHandler(console)
    console.setLevel(resolved)
    console.setFormatter(_formatter())

    # Optional rotating file handler.
    target = _resolve_log_file(log_file)
    file_handlers = [h for h in root.handlers if _handler_kind(h) == "file"]
    if target is None:
        for handler in file_handlers:
            root.removeHandler(handler)
            with contextlib.suppress(OSError):
                handler.close()
    else:
        target_abs = str(target.resolve())
        matching: list[logging.Handler] = []
        stale: list[logging.Handler] = []
        for handler in file_handlers:
            if str(Path(str(getattr(handler, "baseFilename", ""))).resolve()) == target_abs:
                matching.append(handler)
            else:
                stale.append(handler)
        for handler in stale:
            root.removeHandler(handler)
            with contextlib.suppress(OSError):
                handler.close()

        file_handler: logging.Handler | None
        if matching:
            file_handler = matching[0]
            for extra in matching[1:]:
                root.removeHandler(extra)
                with contextlib.suppress(OSError):
                    extra.close()
        else:
            file_handler = None
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                file_handler = RotatingFileHandler(
                    target_abs,
                    maxBytes=1_000_000,
                    backupCount=3,
                    encoding="utf-8",
                )
            except OSError as exc:
                logger.warning(
                    "[logging] cannot open log file %s (%s); using console logging only",
                    target_abs,
                    exc,
                )
            if file_handler is not None:
                file_handler.__dict__["_keysound_kind"] = "file"
                root.addHandler(file_handler)
        if file_handler is not None:
            file_handler.setLevel(resolved)
            file_handler.setFormatter(_formatter())

    logger.info(
        "[logging] initialized (level=%s, file=%s)",
        logging.getLevelName(resolved),
        str(target) if target is not None else "disabled",
    )
    return root


def configure_logging_from_args(argv: list[str] | None = None) -> logging.Logger:
    """Apply startup overrides without changing the process environment."""
    parser = argparse.ArgumentParser(description="Start AI Coding ASMR Studio.")
    parser.add_argument(
        "--log-level",
        type=str.upper,
        choices=("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"),
        help="Override LOG_LEVEL for this run.",
    )
    parser.add_argument(
        "--no-log-file",
        action="store_true",
        help="Log only to stderr, even when LOG_FILE is set.",
    )
    args = parser.parse_args(argv)
    return configure_logging(args.log_level, log_file=False if args.no_log_file else None)
