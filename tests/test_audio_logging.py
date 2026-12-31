# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>
# ruff: noqa: E501 - long UI strings/comments are intentional
# ruff: noqa: D100, D101, D102 - pydocstyle is not enforced
# ruff: noqa: PLR2004 - magic numbers are readable here
# ruff: noqa: S101 - asserts are standard in tests/experiments
import io
import logging
import tempfile
import unittest
from pathlib import Path
from typing import override
from unittest.mock import patch

import pytest

from source.logging_setup import configure_logging, configure_logging_from_args
from source.settings import get_settings
from source.shared.audio_player import (
    SoundDevicePlayer,
    WindowsMCIPlayer,
    create_audio_player,
)


class TestAudioPlayerSelection(unittest.TestCase):
    def test_windows_selects_mci_player(self) -> None:
        with patch("source.shared.audio_player.IS_WINDOWS", new=True):
            player = create_audio_player("rain.wav", volume_percent=20)
        assert isinstance(player, WindowsMCIPlayer)
        player.close()

    def test_non_windows_selects_portable_player(self) -> None:
        with patch("source.shared.audio_player.IS_WINDOWS", new=False):
            player = create_audio_player("rain.wav", volume_percent=20)
        assert isinstance(player, SoundDevicePlayer)
        player.close()


class TestPortableAudioPlayer(unittest.TestCase):
    def test_missing_file_and_missing_dependencies_degrade_safely(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = str(Path(tmp) / "missing.wav")
            player = SoundDevicePlayer(missing, volume_percent=120)
            with self.assertLogs("source.shared.audio_player", level="WARNING") as logs:
                assert not player.play_loop()
            assert any("file not found" in line for line in logs.output)
            assert not player.is_playing
            player.stop()
            player.close()

    def test_missing_audio_libraries_degrade_safely(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rain.wav"
            path.write_bytes(b"RIFF")
            with patch("source.shared.audio_player.np", None):
                player = SoundDevicePlayer(str(path), volume_percent=50)
                with self.assertLogs("source.shared.audio_player", level="WARNING") as logs:
                    assert not player.play_loop()
            assert any("portable playback unavailable" in line for line in logs.output)
            assert not player.is_playing

    def test_volume_clamping_and_safe_close(self) -> None:
        player = SoundDevicePlayer("rain.wav", volume_percent=150)
        assert player.volume == 1.0
        player.set_volume(-10)
        assert player.volume == 0.0
        player.set_volume(40)
        assert player.volume == 0.4
        player.close()
        assert not player.is_playing


class TestLoggingSetup(unittest.TestCase):
    root: logging.Logger = logging.getLogger()
    _old_level: int = logging.NOTSET

    @override
    def setUp(self) -> None:
        self.root = logging.getLogger()
        self._old_level = self.root.level

    @override
    def tearDown(self) -> None:
        for handler in list(self.root.handlers):
            if getattr(handler, "_keysound_kind", ""):
                self.root.removeHandler(handler)
                handler.close()
        self.root.setLevel(self._old_level)

    def test_resolve_log_level(self) -> None:
        with patch.dict("os.environ", {"LOG_LEVEL": "debug"}, clear=True):
            assert get_settings().log_level_int == logging.DEBUG
        with patch.dict("os.environ", {"LOG_LEVEL": "WARNING"}, clear=True):
            assert get_settings().log_level_int == logging.WARNING
        with patch.dict("os.environ", {"LOG_LEVEL": "40"}, clear=True):
            assert get_settings().log_level_int == logging.ERROR
        with patch.dict("os.environ", {"LOG_LEVEL": "not-a-level"}, clear=True):
            assert get_settings().log_level_int == logging.INFO

    def test_cli_preserves_environment_and_updates_both_handlers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "custom.log"
            env = {"LOG_LEVEL": "40", "LOG_FILE": str(path)}
            with patch.dict("os.environ", env, clear=True):
                configure_logging_from_args([])
                assert self.root.level == logging.ERROR
                assert path.is_file()

                configure_logging_from_args(["--log-level", "debug"])
                assert self.root.level == logging.DEBUG
                handlers = {
                    kind: h.level
                    for h in self.root.handlers
                    if (kind := getattr(h, "_keysound_kind", ""))
                }
                assert handlers == {"console": logging.DEBUG, "file": logging.DEBUG}
                assert "level=DEBUG" in path.read_text(encoding="utf-8")

                configure_logging_from_args(["--no-log-file"])
                assert self.root.level == logging.ERROR
                kinds = [getattr(h, "_keysound_kind", "") for h in self.root.handlers]
                assert "file" not in kinds
                assert kinds.count("console") == 1

    def test_cli_combines_overrides_without_creating_log_file(self) -> None:
        stderr = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "disabled.log"
            env = {"LOG_LEVEL": "ERROR", "LOG_FILE": str(path)}
            with patch.dict("os.environ", env, clear=True), patch("sys.stderr", stderr):
                configure_logging_from_args(["--log-level", "DEBUG", "--no-log-file"])
                self.root.debug("debug output")
            assert "debug output" in stderr.getvalue()
            assert not path.exists()

    def test_cli_rejects_unknown_level_before_configuring_logging(self) -> None:
        with (
            patch("sys.stderr", new_callable=io.StringIO) as stderr,
            pytest.raises(SystemExit) as error,
        ):
            configure_logging_from_args(["--log-level", "LOUD"])
        assert error.value.code == 2
        assert "LOUD" in stderr.getvalue()
        assert self.root.level == self._old_level

    def test_configure_logging_is_idempotent_and_writes_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "keysound.log"
            configure_logging(_level="INFO", log_file=log_path)
            configure_logging(_level="INFO", log_file=log_path)

            kinded = [h for h in self.root.handlers if getattr(h, "_keysound_kind", "")]
            kinds = [getattr(h, "_keysound_kind", "") for h in kinded]
            assert kinds.count("console") == 1
            assert kinds.count("file") == 1

            logging.getLogger("tests.logging").info("hello log file")
            for handler in self.root.handlers:
                handler.flush()
            assert "hello log file" in log_path.read_text(encoding="utf-8")

            # Close handlers to release file lock
            for handler in list(self.root.handlers):
                if getattr(handler, "_keysound_kind", ""):
                    handler.close()
                    self.root.removeHandler(handler)

        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "keysound.log"
            # Set LOG_LEVEL in env for the new Settings-based configure_logging
            with patch.dict("os.environ", {"LOG_LEVEL": "WARNING"}, clear=True):
                configure_logging(_level="WARNING", log_file=log_path)
                configure_logging(_level="WARNING", log_file=False)

                kinds_after = [
                    getattr(h, "_keysound_kind", "")
                    for h in self.root.handlers
                    if getattr(h, "_keysound_kind", "")
                ]
                assert kinds_after == ["console"]
                assert self.root.level == logging.WARNING


if __name__ == "__main__":
    unittest.main()
