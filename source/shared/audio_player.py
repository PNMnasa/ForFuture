"""Audio players for ambient sounds (rain): Windows MCI plus a portable fallback.

``WindowsMCIPlayer`` uses winmm on Windows without extra dependencies.
``SoundDevicePlayer`` uses ``sounddevice``/``soundfile`` on macOS, Linux and
any other platform supported by PortAudio. Both expose the same small interface:
``play_loop()``, ``play_once()``, ``set_volume()``, ``stop()``, ``close()`` and
``is_playing``.
"""
from __future__ import annotations

import contextlib
import ctypes
import importlib
import logging
import os
from typing import Any, Protocol

logger = logging.getLogger(__name__)


def _optional_module(name: str) -> Any:
    """Import an optional audio dependency, returning None when unavailable."""
    try:
        return importlib.import_module(name)
    except (ImportError, OSError) as exc:
        logger.debug("[audio] optional module %s unavailable: %s", name, exc)
        return None


np: Any = _optional_module("numpy")
sd: Any = _optional_module("sounddevice")
sf: Any = _optional_module("soundfile")


class AudioPlayer(Protocol):
    """Common interface implemented by all ambient audio players."""

    def play_loop(self) -> bool: ...
    def play_once(self) -> bool: ...
    def set_volume(self, volume_percent: int) -> None: ...
    def stop(self) -> None: ...
    def close(self) -> None: ...
    @property
    def is_playing(self) -> bool: ...


class WindowsMCIPlayer:
    """Trình phát âm thanh nhẹ trên Windows dùng winmm MCI (không cần thư viện ngoài)."""

    def __init__(self, file_path: str, volume_percent: int = 50):
        self.file_path = os.path.abspath(file_path)
        self.volume = max(0, min(100, volume_percent)) * 10
        self._alias = f"mci_audio_{id(self)}"
        self._opened = False
        self._playing = False

    def _mci(self, cmd: str) -> int:
        if os.name != "nt":
            return -1
        windll = getattr(ctypes, "windll", None)
        if windll is None:
            return -1
        return int(windll.winmm.mciSendStringW(cmd, None, 0, None))

    def _ensure_opened(self) -> bool:
        if self._opened:
            return True
        if not os.path.exists(self.file_path):
            logger.warning("[audio] file not found: %s", self.file_path)
            return False

        ext = os.path.splitext(self.file_path)[1].lower()
        mci_type = "waveaudio" if ext in (".wav", ".wave") else "mpegvideo"
        if self._mci(f'open "{self.file_path}" type {mci_type} alias {self._alias}') != 0:
            logger.warning("[audio] MCI failed to open %s", self.file_path)
            return False

        self._mci(f"setaudio {self._alias} volume to {self.volume}")
        self._opened = True
        logger.info("[audio] Windows MCI opened %s", os.path.basename(self.file_path))
        return True

    def play_loop(self) -> bool:
        """Phát âm thanh lặp lại liên tục (dùng cho nhạc nền, tiếng mưa)."""
        if self._playing:
            return True
        if not self._ensure_opened():
            return False

        if self._mci(f"play {self._alias} repeat") != 0:
            logger.warning("[audio] MCI failed to start loop for %s", self.file_path)
            self.close()
            return False

        self._playing = True
        logger.info("[audio] Windows MCI looping %s", os.path.basename(self.file_path))
        return True

    def play_once(self) -> bool:
        """Phát âm thanh một lần từ đầu (dùng cho hiệu ứng thông báo)."""
        if not self._ensure_opened():
            return False

        if self._mci(f"play {self._alias} from 0") != 0:
            logger.warning("[audio] MCI failed to play %s", self.file_path)
            self.close()
            return False

        self._playing = True
        return True

    def set_volume(self, volume_percent: int) -> None:
        """Cập nhật âm lượng (0 - 100%) ngay cả khi đang phát."""
        self.volume = max(0, min(100, volume_percent)) * 10
        if self._opened:
            self._mci(f"setaudio {self._alias} volume to {self.volume}")

    def stop(self) -> None:
        """Tạm dừng phát nhưng vẫn giữ file mở sẵn trong bộ nhớ."""
        if self._playing:
            self._mci(f"stop {self._alias}")
            self._playing = False

    def close(self) -> None:
        """Dừng phát và giải phóng hoàn toàn tài nguyên MCI."""
        if self._opened:
            self._mci(f"stop {self._alias}")
            self._mci(f"close {self._alias}")
            self._opened = False
            self._playing = False
            logger.debug("[audio] Windows MCI closed %s", self.file_path)

    @property
    def is_playing(self) -> bool:
        return self._playing

    def __enter__(self) -> WindowsMCIPlayer:  # noqa: PYI034 - explicit concrete return type for __enter__
        return self

    def __exit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None:
        self.close()

    def __del__(self) -> None:
        with contextlib.suppress(Exception):
            self.close()


class SoundDevicePlayer:
    """Portable background audio player using ``sounddevice`` + ``soundfile``.

    Used on non-Windows platforms so ambient rain plays on macOS and Linux too.
    Audio is loaded lazily and any missing dependency, unreadable file, or
    missing output device degrades to a logged warning instead of crashing.
    """

    def __init__(self, file_path: str, volume_percent: int = 50):
        self.file_path = os.path.abspath(file_path)
        self.volume = max(0.0, min(1.0, volume_percent / 100.0))
        self._data: Any = None
        self._samplerate = 0
        self._stream: Any = None
        self._cursor = 0
        self._loop = True
        self._playing = False
        self._load_failed = False

    def _load_audio(self) -> bool:
        if self._data is not None:
            return True
        if self._load_failed:
            return False

        if not os.path.exists(self.file_path):
            logger.warning("[audio] file not found: %s", self.file_path)
            self._load_failed = True
            return False
        if np is None or sd is None or sf is None:
            logger.warning(
                "[audio] portable playback unavailable (install numpy, sounddevice and soundfile)"
            )
            self._load_failed = True
            return False

        try:
            data, sr = sf.read(self.file_path, dtype="float32", always_2d=True)
            channels = int(data.shape[1])
            try:
                sd.check_output_settings(samplerate=sr, channels=channels, dtype="float32")
            except (sd.PortAudioError, ValueError):
                dev_info = sd.query_devices(kind="output")
                target_sr = int(dev_info["default_samplerate"])
                max_channels = int(dev_info["max_output_channels"])
                channels = max(1, min(channels, max_channels))
                data = data[:, :channels]
                old_len = len(data)
                new_len = max(1, int(old_len * target_sr / sr))
                old_idx = np.linspace(0, old_len - 1, old_len)
                new_idx = np.linspace(0, old_len - 1, new_len)
                data = np.column_stack(
                    [np.interp(new_idx, old_idx, data[:, c]) for c in range(channels)]
                ).astype(np.float32)
                sr = target_sr
                logger.info(
                    "[audio] resampled %s to %d Hz (%d channel(s)) for the default output device",
                    os.path.basename(self.file_path),
                    sr,
                    channels,
                )
            self._data = np.ascontiguousarray(data, dtype=np.float32)
            self._samplerate = int(sr)
            self._cursor = 0
            self._load_failed = False
            logger.info(
                "[audio] loaded %s (%.1fs, %d Hz) for portable playback",
                os.path.basename(self.file_path),
                len(self._data) / float(self._samplerate),
                self._samplerate,
            )
            return True
        except Exception as exc:  # noqa: BLE001 - optional audio must never crash the app
            logger.warning("[audio] failed to load %s for portable playback: %s", self.file_path, exc)
            self._data = None
            self._load_failed = True
            return False

    def _ensure_stream(self) -> bool:
        if self._stream is not None:
            return True
        if not self._load_audio():
            return False
        if np is None or sd is None:
            return False
        try:
            self._stream = sd.OutputStream(
                samplerate=self._samplerate,
                channels=int(self._data.shape[1]),
                dtype="float32",
                callback=self._callback,
            )
            return True
        except Exception as exc:  # noqa: BLE001 - optional audio must never crash the app
            logger.warning("[audio] cannot open portable audio output: %s", exc)
            self._stream = None
            return False

    def _start_stream(self) -> bool:
        stream = self._stream
        if stream is None:
            return False
        try:
            if not stream.active:
                stream.start()
            return True
        except Exception as exc:  # noqa: BLE001 - optional audio must never crash the app
            logger.warning("[audio] failed to start portable audio output: %s", exc)
            return False

    def _callback(self, outdata: Any, frames: int, time_info: Any, status: Any) -> None:
        if np is None:
            return
        outdata.fill(0)
        data = self._data
        if data is None or not self._playing or len(data) == 0:
            return

        total = len(data)
        cursor = self._cursor
        remaining = frames
        offset = 0
        while remaining > 0 and self._playing:
            available = total - cursor
            if available <= 0:
                if self._loop:
                    cursor = 0
                    continue
                self._playing = False
                break
            n = min(remaining, available)
            outdata[offset:offset + n] = data[cursor:cursor + n] * self.volume
            cursor += n
            offset += n
            remaining -= n
            if cursor >= total:
                if self._loop:
                    cursor = 0
                else:
                    self._playing = False
        self._cursor = cursor
        np.clip(outdata, -1.0, 1.0, out=outdata)

    def play_loop(self) -> bool:
        """Start looping playback in the background."""
        if self._playing and self._loop:
            return True
        if not self._ensure_stream():
            return False
        self._loop = True
        self._cursor = 0
        self._playing = True
        if not self._start_stream():
            self._playing = False
            return False
        logger.info("[audio] portable playback looping %s", os.path.basename(self.file_path))
        return True

    def play_once(self) -> bool:
        """Play the file once from the beginning."""
        if not self._ensure_stream():
            return False
        self._loop = False
        self._cursor = 0
        self._playing = True
        if not self._start_stream():
            self._playing = False
            return False
        logger.info("[audio] portable playback playing %s", os.path.basename(self.file_path))
        return True

    def set_volume(self, volume_percent: int) -> None:
        """Update playback volume (0-100%) while playing or paused."""
        self.volume = max(0.0, min(1.0, volume_percent / 100.0))

    def stop(self) -> None:
        """Pause playback while keeping the audio data loaded in memory."""
        was_playing = self._playing
        self._playing = False
        self._cursor = 0
        stream = self._stream
        if stream is not None:
            try:
                if stream.active:
                    stream.stop()
            except Exception as exc:  # noqa: BLE001 - stop must never crash shutdown
                logger.debug("[audio] portable stop failed: %s", exc)
        if was_playing:
            logger.debug("[audio] portable playback stopped")

    def close(self) -> None:
        """Stop playback and release the stream and loaded audio."""
        self._playing = False
        self._cursor = 0
        stream = self._stream
        self._stream = None
        if stream is not None:
            try:
                if stream.active:
                    stream.stop()
                stream.close()
            except Exception as exc:  # noqa: BLE001 - cleanup must never crash shutdown
                logger.debug("[audio] portable close failed: %s", exc)
        self._data = None
        self._samplerate = 0
        self._load_failed = False

    @property
    def is_playing(self) -> bool:
        return self._playing

    def __enter__(self) -> SoundDevicePlayer:  # noqa: PYI034 - explicit concrete return type for __enter__
        return self

    def __exit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None:
        self.close()

    def __del__(self) -> None:
        with contextlib.suppress(Exception):
            self.close()


def create_audio_player(file_path: str, volume_percent: int = 50) -> AudioPlayer:
    """Pick the best ambient audio backend for the current platform."""
    if os.name == "nt":
        logger.debug("[audio] selecting Windows MCI backend for %s", os.path.basename(file_path))
        return WindowsMCIPlayer(file_path, volume_percent=volume_percent)
    logger.debug("[audio] selecting portable sounddevice backend for %s", os.path.basename(file_path))
    return SoundDevicePlayer(file_path, volume_percent=volume_percent)
