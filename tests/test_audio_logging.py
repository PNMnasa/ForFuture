import logging
import tempfile
import unittest
from pathlib import Path
from typing import override
from unittest.mock import patch

from dova.config import PROJECT_ROOT
from dova.logging_setup import configure_logging, resolve_log_file
from dova.settings import Settings, get_settings
from dova.shared.audio_player import (
    SoundDevicePlayer,
    WindowsMCIPlayer,
    create_audio_player,
)


class TestAudioPlayerSelection(unittest.TestCase):
    def test_windows_selects_mci_player(self) -> None:
        with patch("dova.shared.audio_player.IS_WINDOWS", new=True):
            player = create_audio_player("rain.wav", volume_percent=20)
        assert isinstance(player, WindowsMCIPlayer)
        player.close()

    def test_non_windows_selects_portable_player(self) -> None:
        with patch("dova.shared.audio_player.IS_WINDOWS", new=False):
            player = create_audio_player("rain.wav", volume_percent=20)
        assert isinstance(player, SoundDevicePlayer)
        player.close()


class TestPortableAudioPlayer(unittest.TestCase):
    def test_missing_file_and_missing_dependencies_degrade_safely(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = str(Path(tmp) / "missing.wav")
            player = SoundDevicePlayer(missing, volume_percent=120)
            with self.assertLogs("dova.shared.audio_player", level="WARNING") as logs:
                assert not player.play_loop()
            assert any("file not found" in line for line in logs.output)
            assert not player.is_playing
            player.stop()
            player.close()

    def test_missing_audio_libraries_degrade_safely(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rain.wav"
            path.write_bytes(b"RIFF")
            with patch("dova.shared.audio_player.np", None):
                player = SoundDevicePlayer(str(path), volume_percent=50)
                with self.assertLogs(
                    "dova.shared.audio_player",
                    level="WARNING",
                ) as logs:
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

    def test_settings_log_file_defaults_resolve_and_disable(self) -> None:
        assert Settings(log_file="").resolve_log_file("/fallback.log") == "/fallback.log"
        assert Settings(log_file="off").resolve_log_file("/fallback.log") is None
        with patch(
            "dova.logging_setup.get_settings",
            return_value=Settings(log_file=".keysound/custom.log"),
        ):
            resolved = resolve_log_file(log_file=None)
        assert resolved == PROJECT_ROOT / ".keysound" / "custom.log"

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
