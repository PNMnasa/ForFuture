# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>
# ruff: noqa: E501 - long UI strings/comments are intentional
# ruff: noqa: D100, D102, D107 - pydocstyle is not enforced
# ruff: noqa: PLR2004 - magic numbers are readable here
# ruff: noqa: S311 - non-cryptographic randomness for simulation
# ruff: noqa: ANN401 - Any at dynamic/optional dependency boundaries
import importlib
import json
import logging
import queue
import random
from pathlib import Path
from typing import Any, ClassVar

lazy from numpy.typing import NDArray

logger = logging.getLogger(__name__)


def _optional_module(name: str) -> Any:
    try:
        return importlib.import_module(name)
    except (ImportError, OSError) as exc:
        logger.warning("[typing_sound] optional dependency %s unavailable: %s", name, exc)
        return None


np: Any = _optional_module("numpy")
sd: Any = _optional_module("sounddevice")
sf: Any = _optional_module("soundfile")

CHAR_MAP = {
    " ": "Space", "\n": "Enter", "\r": "Enter", "\t": "Tab", "\b": "Backspace",
    "`": "Backquote", "~": "Backquote",
    "1": "Digit1", "!": "Digit1", "2": "Digit2", "@": "Digit2", "3": "Digit3", "#": "Digit3",
    "4": "Digit4", "$": "Digit4", "5": "Digit5", "%": "Digit5", "6": "Digit6", "^": "Digit6",
    "7": "Digit7", "&": "Digit7", "8": "Digit8", "*": "Digit8", "9": "Digit9", "(": "Digit9",
    "0": "Digit0", ")": "Digit0", "-": "Minus", "_": "Minus", "=": "Equal", "+": "Equal",
    "[": "BracketLeft", "{": "BracketLeft", "]": "BracketRight", "}": "BracketRight",
    "\\": "Backslash", "|": "Backslash", ";": "Semicolon", ":": "Semicolon",
    "'": "Quote", '"': "Quote", ",": "Comma", "<": "Comma", ".": "Period", ">": "Period",
    "/": "Slash", "?": "Slash",
}
CHAR_MAP.update({chr(c): f"Key{chr(c).upper()}" for c in range(ord("a"), ord("z") + 1)})


class AITypingSound:
    """Bộ phát tiếng gõ phím an toàn, tương thích mọi card âm thanh."""

    def __init__(self, json_path: str, wav_path: str | None = None, volume: float = 0.8) -> None:
        self.volume = volume
        self.cmd_queue: queue.SimpleQueue[tuple[Any, int]] = queue.SimpleQueue()
        self.voices: list[Any] = [None] * 16
        self.positions = [0] * 16
        self.next_slot = 0
        self.key_slices: dict[str, tuple[Any, ...]] = {}
        self.fallback_list: tuple[Any, ...] = ()
        self.stream: Any = None
        self.sample_rate = 44100

        self._load(json_path, wav_path)

    def _load(self, json_path: str, wav_path: str | None = None) -> None:
        if np is None or sd is None or sf is None:
            logger.warning(
                "[typing_sound] keyboard ASMR disabled: missing audio dependency (install numpy, sounddevice and soundfile)",
            )
            return

        try:
            with Path(json_path).open(encoding="utf-8") as f:
                config = json.load(f)

            if wav_path is None:
                sound_name = config.get("audio_file") or config.get("sound") or "concatenated_audio.wav"
                wav_path = str(Path(json_path).absolute().parent / sound_name)

            data, sr = sf.read(wav_path, dtype="float32", always_2d=True)
            channels = int(data.shape[1])

            # Thử mở stream với sample rate gốc; nếu thiết bị không hỗ trợ thì lấy sample rate mặc định của máy
            try:
                sd.check_output_settings(samplerate=sr, channels=channels, dtype="float32")
            except (sd.PortAudioError, ValueError):
                dev_info = sd.query_devices(kind="output")
                target_sr = int(dev_info["default_samplerate"])
                channels = max(1, min(channels, int(dev_info["max_output_channels"])))
                data = data[:, :channels]

                # Nội suy tuyến tính bằng numpy thuần (không cần scipy)
                old_len = len(data)
                new_len = max(1, int(old_len * target_sr / sr))
                old_idx = np.linspace(0, old_len - 1, old_len)
                new_idx = np.linspace(0, old_len - 1, new_len)
                data = np.column_stack([np.interp(new_idx, old_idx, data[:, c]) for c in range(channels)]).astype(np.float32)
                sr = target_sr
                logger.info("[typing_sound] resampled key sounds to %d Hz (%d channel(s))", sr, channels)

            all_clips: list[NDArray[Any]] = []
            for key_name, item in config.get("definitions", {}).items():
                clips: list[NDArray[Any]] = []
                for start_ms, end_ms in item.get("timing", []):
                    s = int((start_ms / 1000.0) * sr)
                    e = int((end_ms / 1000.0) * sr)
                    clip = np.ascontiguousarray(data[s:e])
                    if len(clip) > 0:
                        clips.append(clip)
                        all_clips.append(clip)
                if clips:
                    self.key_slices[key_name] = tuple(clips)

            self.fallback_list = self.key_slices.get("KeyA", tuple(all_clips))
            self.sample_rate = int(sr)

            # Mở stream mặc định của hệ thống (an toàn nhất, không ép driver/latency)
            self.stream = sd.OutputStream(
                samplerate=self.sample_rate,
                channels=channels,
                dtype="float32",
                callback=self._callback,
            )
            if self.stream is not None:
                self.stream.start()
            logger.info(
                "[typing_sound] loaded %d key slices at %d Hz",
                len(self.key_slices),
                self.sample_rate,
            )
        except Exception as exc:  # noqa: BLE001 - optional audio must never crash the app
            logger.warning(
                "[typing_sound] keyboard ASMR disabled (%s: %s)",
                type(exc).__name__,
                exc,
            )
            self.stream = None
            self.key_slices.clear()
            self.fallback_list = ()

    def _callback(self, outdata: Any, frames: int, _time_info: Any, _status: Any) -> None:
        outdata.fill(0)
        while not self.cmd_queue.empty():
            try:
                clip, delay = self.cmd_queue.get_nowait()
                self.voices[self.next_slot] = clip
                # delay > 0 -> vị trí âm: tiếng này còn chờ trước khi bắt đầu.
                self.positions[self.next_slot] = -int(delay)
                self.next_slot = (self.next_slot + 1) % 16
            except queue.Empty:
                break

        vol = self.volume
        for i in range(16):
            clip = self.voices[i]
            if clip is None:
                continue
            pos = self.positions[i]
            if pos < 0:
                if -pos >= frames:
                    self.positions[i] = pos + frames
                    continue
                skip = -pos
                src_start = 0
            else:
                skip = 0
                src_start = pos

            available = len(clip) - src_start
            if available <= 0:
                self.voices[i] = None
                continue
            n = min(frames - skip, available)
            outdata[skip:skip + n] += clip[src_start:src_start + n] * vol
            new_pos = pos + skip + n
            if new_pos >= len(clip):
                self.voices[i] = None
            else:
                self.positions[i] = new_pos

        np.clip(outdata, -1.0, 1.0, out=outdata)

    SHIFT_CHARS: ClassVar[set[str]] = set('~!@#$%^&*()_+{}|:"<>?')

    def play_char(self, ch: str) -> None:
        """Gọi hàm này mỗi khi AI in/stream ra 1 ký tự."""
        if not ch or self.volume <= 0.01 or not self.fallback_list or self.stream is None:
            return

        needs_shift = ch.isupper() or ch in self.SHIFT_CHARS
        if needs_shift:
            shift_clips = self.key_slices.get("ShiftLeft")
            if shift_clips:
                self.cmd_queue.put_nowait((random.choice(shift_clips), 0))

        code = CHAR_MAP.get(ch.lower())
        clips = self.key_slices.get(code, self.fallback_list) if code is not None else self.fallback_list
        clip = clips[0] if len(clips) == 1 else random.choice(clips)
        # Delay main key slightly after ShiftLeft so both sounds do not stack.
        delay = int(0.025 * self.sample_rate) if needs_shift else 0
        self.cmd_queue.put_nowait((clip, delay))

    def close(self) -> None:
        stream = self.stream
        self.stream = None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception as exc:  # noqa: BLE001 - cleanup must never crash shutdown
                logger.debug("[typing_sound] close failed: %s", exc)
