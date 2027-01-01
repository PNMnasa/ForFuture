"""Mechanical-keyboard typing sounds with resampling and playback jitter."""

import importlib
import json
import logging
import queue
import random
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar
lazy from types import ModuleType

logger = logging.getLogger(__name__)


if TYPE_CHECKING:
    import numpy as _np  # noqa: ICN001 - optional dependency alias
    import sounddevice as _sd
    import soundfile as _sf
else:
    _np = None  # type: ignore[assignment]
    _sd = None  # type: ignore[assignment]
    _sf = None  # type: ignore[assignment]


def _optional_module(name: str) -> ModuleType | None:
    try:
        return importlib.import_module(name)
    except (ImportError, OSError) as exc:
        logger.warning(
            "[typing_sound] optional dependency %s unavailable: %s",
            name,
            exc,
        )
        return None


np: object | None = _optional_module("numpy")
sd: object | None = _optional_module("sounddevice")
sf: object | None = _optional_module("soundfile")

CHAR_MAP = {
    " ": "Space",
    "\n": "Enter",
    "\r": "Enter",
    "\t": "Tab",
    "\b": "Backspace",
    "`": "Backquote",
    "~": "Backquote",
    "1": "Digit1",
    "!": "Digit1",
    "2": "Digit2",
    "@": "Digit2",
    "3": "Digit3",
    "#": "Digit3",
    "4": "Digit4",
    "$": "Digit4",
    "5": "Digit5",
    "%": "Digit5",
    "6": "Digit6",
    "^": "Digit6",
    "7": "Digit7",
    "&": "Digit7",
    "8": "Digit8",
    "*": "Digit8",
    "9": "Digit9",
    "(": "Digit9",
    "0": "Digit0",
    ")": "Digit0",
    "-": "Minus",
    "_": "Minus",
    "=": "Equal",
    "+": "Equal",
    "[": "BracketLeft",
    "{": "BracketLeft",
    "]": "BracketRight",
    "}": "BracketRight",
    "\\": "Backslash",
    "|": "Backslash",
    ";": "Semicolon",
    ":": "Semicolon",
    "'": "Quote",
    '"': "Quote",
    ",": "Comma",
    "<": "Comma",
    ".": "Period",
    ">": "Period",
    "/": "Slash",
    "?": "Slash",
}
CHAR_MAP.update({chr(c): f"Key{chr(c).upper()}" for c in range(ord("a"), ord("z") + 1)})


class AITypingSound:
    """Bộ phát tiếng gõ phím an toàn, tương thích mọi card âm thanh."""

    def __init__(
        self,
        json_path: str,
        wav_path: str | None = None,
        volume: float = 0.8,
    ) -> None:
        """Initialize the AI typing sound."""
        self.volume = volume
        self.cmd_queue: queue.SimpleQueue[tuple[object, int]] = queue.SimpleQueue()
        self.voices: list[object | None] = [None] * 16
        self.positions = [0] * 16
        self.next_slot = 0
        self.key_slices: dict[str, tuple[object, ...]] = {}
        self.fallback_list: tuple[object, ...] = ()
        self.stream: _sd.OutputStream | None = None
        self.sample_rate = 44100

        self._load(json_path, wav_path)

    def _load(self, json_path: str, wav_path: str | None = None) -> None:
        if _np is None or _sd is None or _sf is None:
            logger.warning(
                "[typing_sound] keyboard ASMR disabled: missing audio dependency "
                "(install numpy, sounddevice and soundfile)",
            )
            return

        try:
            with Path(json_path).open(encoding="utf-8") as f:
                config = json.load(f)

            if wav_path is None:
                sound_name = (
                    config.get("audio_file") or config.get("sound") or "concatenated_audio.wav"
                )
                wav_path = str(Path(json_path).absolute().parent / sound_name)

            data, sr = _sf.read(wav_path, dtype="float32", always_2d=True)
            channels = int(data.shape[1])

            # Thử mở stream với sample rate gốc; nếu thiết bị không hỗ trợ thì lấy
            # sample rate mặc định của máy
            try:
                _sd.check_output_settings(
                    samplerate=sr,
                    channels=channels,
                    dtype="float32",
                )
            except _sd.PortAudioError, ValueError:
                dev_info = _sd.query_devices(kind="output")
                target_sr = int(dev_info["default_samplerate"])
                channels = max(1, min(channels, int(dev_info["max_output_channels"])))
                data = data[:, :channels]

                # Nội suy tuyến tính bằng numpy thuần (không cần scipy)
                old_len = len(data)
                new_len = max(1, int(old_len * target_sr / sr))
                old_idx = _np.linspace(0, old_len - 1, old_len)
                new_idx = _np.linspace(0, old_len - 1, new_len)
                data = _np.column_stack(
                    [_np.interp(new_idx, old_idx, data[:, c]) for c in range(channels)],
                ).astype(_np.float32)
                sr = target_sr
                logger.info(
                    "[typing_sound] resampled key sounds to %d Hz (%d channel(s))",
                    sr,
                    channels,
                )

            all_clips: list[object] = []
            for key_name, item in config.get("definitions", {}).items():
                clips: list[object] = []
                for start_ms, end_ms in item.get("timing", []):
                    s = int((start_ms / 1000.0) * sr)
                    e = int((end_ms / 1000.0) * sr)
                    clip = _np.ascontiguousarray(data[s:e])
                    if len(clip) > 0:
                        clips.append(clip)
                        all_clips.append(clip)
                if clips:
                    self.key_slices[key_name] = tuple(clips)

            self.fallback_list = self.key_slices.get("KeyA", tuple(all_clips))
            self.sample_rate = int(sr)

            # Mở stream mặc định của hệ thống (an toàn nhất, không ép driver/latency)
            self.stream = _sd.OutputStream(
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
        except Exception as exc:  # noqa: BLE001 - bridges must not crash; broad catch keeps the app degraded but alive
            logger.warning(
                "[typing_sound] keyboard ASMR disabled (%s: %s)",
                type(exc).__name__,
                exc,
            )
            self.stream = None
            self.key_slices.clear()
            self.fallback_list = ()

    def _callback(
        self,
        outdata: object,
        frames: int,
        _time_info: object,
        _status: object,
    ) -> None:
        outdata.fill(0)  # type: ignore[attr-defined]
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
            clip_arr = clip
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

            available = len(clip_arr) - src_start  # type: ignore[arg-type]
            if available <= 0:
                self.voices[i] = None
                continue
            n = min(frames - skip, available)
            outdata[skip : skip + n] += (  # type: ignore[index]
                clip_arr[src_start : src_start + n] * vol  # type: ignore[index]
            )
            new_pos = pos + skip + n
            if new_pos >= len(clip_arr):  # type: ignore[arg-type]
                self.voices[i] = None
            else:
                self.positions[i] = new_pos

        # np is guaranteed available when callback runs (guarded by _load_audio)
        assert np is not None  # noqa: S101 - runtime invariant check, not a test assertion
        np.clip(outdata, -1.0, 1.0, out=outdata)  # type: ignore[attr-defined]  # np validated at runtime

    SHIFT_CHARS: ClassVar[set[str]] = set('~!@#$%^&*()_+{}|:"<>?')

    def play_char(self, ch: str) -> None:
        """Gọi hàm này mỗi khi AI in/stream ra 1 ký tự."""
        if not ch or self.volume <= 0.01 or not self.fallback_list or self.stream is None:  # noqa: PLR2004 - tuned simulation threshold/limit, not a magic constant
            return

        needs_shift = ch.isupper() or ch in self.SHIFT_CHARS
        if needs_shift:
            shift_clips = self.key_slices.get("ShiftLeft")
            if shift_clips:
                self.cmd_queue.put_nowait((random.choice(shift_clips), 0))  # noqa: S311 - non-crypto randomness is intentional for simulated jitter/weather

        code = CHAR_MAP.get(ch.lower())
        clips = (
            self.key_slices.get(code, self.fallback_list)
            if code is not None
            else self.fallback_list
        )
        clip = clips[0] if len(clips) == 1 else random.choice(clips)  # noqa: S311 - non-crypto randomness is intentional for simulated jitter/weather
        # Delay main key slightly after ShiftLeft so both sounds do not stack.
        delay = int(0.025 * self.sample_rate) if needs_shift else 0
        self.cmd_queue.put_nowait((clip, delay))

    def close(self) -> None:
        """Close."""
        stream = self.stream
        self.stream = None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception as exc:  # noqa: BLE001 - bridges must not crash; broad catch keeps the app degraded but alive
                logger.debug("[typing_sound] close failed: %s", exc)
