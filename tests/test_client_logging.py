# pyright: reportPrivateUsage=false
import logging
import tempfile
from pathlib import Path
from unittest.mock import patch

from dova.logging_setup import (
    _formatter,
    _handler_kind,
    configure_logging,
    resolve_log_file,
)
from dova.settings import Settings, get_settings


def _remove_kindsound_handlers(root: logging.Logger) -> None:
    for handler in list(root.handlers):
        if getattr(handler, "_keysound_kind", ""):
            root.removeHandler(handler)
            handler.close()


def test_resolve_log_file_disabled_and_absolute() -> None:
    assert resolve_log_file(log_file=False) is None
    assert resolve_log_file(log_file="off") is None
    assert resolve_log_file(log_file="0") is None
    absolute = Path(tempfile.gettempdir()) / "keysound.log"
    assert resolve_log_file(log_file=absolute) == absolute
    assert resolve_log_file(log_file=str(absolute)) == absolute


def test_resolve_log_file_relative_resolves_from_project_root() -> None:
    from dova.config import PROJECT_ROOT

    assert resolve_log_file(log_file="logs/app.log") == PROJECT_ROOT / "logs/app.log"


def test_resolve_log_file_falls_back_to_settings() -> None:
    from dova.config import LOG_FILE_PATH

    with patch("dova.logging_setup.get_settings", return_value=Settings(log_file="")):
        assert resolve_log_file(log_file=None) == LOG_FILE_PATH
    with patch("dova.logging_setup.get_settings", return_value=Settings(log_file="none")):
        assert resolve_log_file(log_file=None) is None
    with patch("dova.logging_setup.get_settings", return_value=get_settings()):
        assert resolve_log_file(log_file=None) == LOG_FILE_PATH


def test_handler_kind_and_formatter() -> None:
    plain = logging.Handler()
    assert _handler_kind(plain) == ""
    plain.__dict__["_keysound_kind"] = "console"
    assert _handler_kind(plain) == "console"
    plain.__dict__["_keysound_kind"] = 7
    assert _handler_kind(plain) == ""
    formatted = _formatter().format(
        logging.LogRecord(
            "n",
            logging.INFO,
            "p",
            1,
            "msg %s",
            ("x",),
            None,
        ),
    )
    assert "| INFO" in formatted
    assert "| n | msg x" in formatted


def test_configure_logging_survives_unwritable_log_file() -> None:
    root = logging.getLogger()
    _remove_kindsound_handlers(root)
    try:
        with patch(
            "dova.logging_setup.RotatingFileHandler",
            side_effect=OSError("denied"),
        ):
            with tempfile.TemporaryDirectory() as inner:
                target = Path(inner) / "keysound.log"
                configure_logging(_level="INFO", log_file=target)
            kinds = [
                getattr(h, "_keysound_kind", "")
                for h in root.handlers
                if getattr(h, "_keysound_kind", "")
            ]
            assert "console" in kinds
            assert "file" not in kinds
    finally:
        _remove_kindsound_handlers(root)


def test_configure_logging_replaces_stale_file_handler() -> None:
    root = logging.getLogger()
    _remove_kindsound_handlers(root)
    with tempfile.TemporaryDirectory() as tmp:
        stale_path = Path(tmp) / "old.log"
        stale = logging.FileHandler(stale_path, encoding="utf-8")
        stale.__dict__["_keysound_kind"] = "file"
        root.addHandler(stale)
        try:
            target = Path(tmp) / "new.log"
            configure_logging(_level="INFO", log_file=target)
            kinds = [
                getattr(h, "_keysound_kind", "")
                for h in root.handlers
                if getattr(h, "_keysound_kind", "")
            ]
            assert kinds.count("file") == 1
            file_handlers = [h for h in root.handlers if getattr(h, "_keysound_kind", "") == "file"]
            assert str(getattr(file_handlers[0], "baseFilename", "")).endswith("new.log")
        finally:
            _remove_kindsound_handlers(root)
