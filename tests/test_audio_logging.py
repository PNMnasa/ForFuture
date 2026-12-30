from __future__ import annotations

import logging
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from source.logging_setup import configure_logging, resolve_log_level
from source.shared.audio_player import (
    SoundDevicePlayer,
    WindowsMCIPlayer,
    create_audio_player,
)


class TestAudioPlayerSelection(unittest.TestCase):
    def test_windows_selects_mci_player(self) -> None:
        with patch("source.shared.audio_player.os.name", "nt"):
            player = create_audio_player("rain.wav", volume_percent=20)
        self.assertIsInstance(player, WindowsMCIPlayer)
        player.close()

    def test_non_windows_selects_portable_player(self) -> None:
        with patch("source.shared.audio_player.os.name", "posix"):
            player = create_audio_player("rain.wav", volume_percent=20)
        self.assertIsInstance(player, SoundDevicePlayer)
        player.close()


class TestPortableAudioPlayer(unittest.TestCase):
    def test_missing_file_and_missing_dependencies_degrade_safely(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = str(Path(tmp) / "missing.wav")
            player = SoundDevicePlayer(missing, volume_percent=120)
            with self.assertLogs("source.shared.audio_player", level="WARNING") as logs:
                self.assertFalse(player.play_loop())
            self.assertTrue(any("file not found" in line for line in logs.output))
            self.assertFalse(player.is_playing)
            player.stop()
            player.close()

    def test_missing_audio_libraries_degrade_safely(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rain.wav"
            path.write_bytes(b"RIFF")
            with patch("source.shared.audio_player.np", None):
                player = SoundDevicePlayer(str(path), volume_percent=50)
                with self.assertLogs("source.shared.audio_player", level="WARNING") as logs:
                    self.assertFalse(player.play_loop())
            self.assertTrue(any("portable playback unavailable" in line for line in logs.output))
            self.assertFalse(player.is_playing)

    def test_volume_clamping_and_safe_close(self) -> None:
        player = SoundDevicePlayer("rain.wav", volume_percent=150)
        self.assertEqual(player.volume, 1.0)
        player.set_volume(-10)
        self.assertEqual(player.volume, 0.0)
        player.set_volume(40)
        self.assertAlmostEqual(player.volume, 0.4)
        player.close()
        self.assertFalse(player.is_playing)


class TestLoggingSetup(unittest.TestCase):
    def setUp(self) -> None:
        self.root = logging.getLogger()
        self._old_level = self.root.level

    def tearDown(self) -> None:
        for handler in list(self.root.handlers):
            if getattr(handler, "_keysound_kind", ""):
                self.root.removeHandler(handler)
                handler.close()
        self.root.setLevel(self._old_level)

    def test_resolve_log_level(self) -> None:
        self.assertEqual(resolve_log_level("debug"), logging.DEBUG)
        self.assertEqual(resolve_log_level("WARNING"), logging.WARNING)
        self.assertEqual(resolve_log_level("40"), logging.ERROR)
        self.assertEqual(resolve_log_level("not-a-level"), logging.INFO)

    def test_configure_logging_is_idempotent_and_writes_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "keysound.log"
            configure_logging(level="INFO", log_file=log_path)
            configure_logging(level="INFO", log_file=log_path)

            kinded = [h for h in self.root.handlers if getattr(h, "_keysound_kind", "")]
            kinds = [getattr(h, "_keysound_kind", "") for h in kinded]
            self.assertEqual(kinds.count("console"), 1)
            self.assertEqual(kinds.count("file"), 1)

            logging.getLogger("tests.logging").info("hello log file")
            for handler in self.root.handlers:
                handler.flush()
            self.assertIn("hello log file", log_path.read_text(encoding="utf-8"))

            configure_logging(level="WARNING", log_file=False)
            kinds_after = [
                getattr(h, "_keysound_kind", "")
                for h in self.root.handlers
                if getattr(h, "_keysound_kind", "")
            ]
            self.assertEqual(kinds_after, ["console"])
            self.assertEqual(self.root.level, logging.WARNING)


if __name__ == "__main__":
    unittest.main()
