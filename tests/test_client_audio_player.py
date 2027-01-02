# pyright: reportPrivateUsage=false
import ctypes
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Protocol, cast
lazy from collections.abc import Iterator

import pytest

from dova.shared.audio_player import (
    AudioPlayer,
    SoundDevicePlayer,
    WindowsMCIPlayer,
    _NumpyArray,
    create_audio_player,
)

# Index keys mirroring how audio_player slices its arrays: row slices and
# (row-slice, column-slice-or-int) pairs.
type _IndexKey = slice[int | None] | tuple[slice[int | None] | int, slice[int | None] | int]


class _FakeColumn:
    """Marker for a single column of the fake 2-D array (only passed to np.interp)."""


class _FakeSlice:
    """Row-slice of the fake array; records the volume multiplier applied."""

    def __init__(self, start: int, stop: int) -> None:
        self.start = start
        self.stop = stop
        self.multipliers: list[float] = []

    def __len__(self) -> int:
        return max(0, self.stop - self.start)

    def __mul__(self, other: float) -> _FakeSlice:
        self.multipliers.append(other)
        return self


class _FakeArray:
    """Minimal 2-D float array exposing exactly what audio_player touches."""

    def __init__(self, rows: int, cols: int = 2) -> None:
        self.shape = (rows, cols)
        self.rows = rows
        self.cols = cols
        self.fills = 0
        self.written: list[tuple[int, int]] = []
        self.clip_calls: list[tuple[float, float]] = []

    def __len__(self) -> int:
        return self.rows

    def fill(self, _value: float) -> None:
        self.fills += 1

    def __getitem__(self, key: _IndexKey) -> _FakeArray | _FakeSlice | _FakeColumn:
        if isinstance(key, slice):
            start = key.start or 0
            stop = self.rows if key.stop is None else min(key.stop, self.rows)
            return _FakeSlice(start, stop)
        _row_part, col_part = key
        if isinstance(col_part, slice):
            cols = self.cols if col_part.stop is None else min(col_part.stop, self.cols)
            return _FakeArray(self.rows, cols)
        return _FakeColumn()

    def __setitem__(self, key: _IndexKey, _value: object) -> None:
        if isinstance(key, slice):
            self.written.append((key.start or 0, key.stop or 0))
            return
        msg = f"unsupported setitem: {key!r}"
        raise AssertionError(msg)

    def astype(self, _dtype: object) -> _FakeArray:
        return self


class _FakeNumpy:
    """Stands in for the numpy module: counters instead of real math."""

    float32 = "float32"

    def __init__(self) -> None:
        self.ascontiguousarray_calls = 0
        self.interp_calls = 0
        self.column_stack_calls = 0
        self.clip_calls = 0

    def ascontiguousarray(self, data: object, dtype: object = None) -> object:
        self.ascontiguousarray_calls += 1
        assert dtype == self.float32
        return data

    def linspace(self, _start: float, _stop: float, num: int) -> list[float]:
        return [0.0] * num

    def interp(self, new_idx: object, _old_idx: object, _values: object) -> list[float]:
        self.interp_calls += 1
        return [0.0] * len(cast("list[object]", new_idx))

    def column_stack(self, columns: list[object]) -> _FakeArray:
        self.column_stack_calls += 1
        return _FakeArray(24, len(columns))

    def clip(self, data: object, lo: float, hi: float, out: object) -> object:
        self.clip_calls += 1
        cast("_FakeArray", out).clip_calls.append((lo, hi))
        return data


class _PortAudioError(Exception):
    """Marker exception standing in for sounddevice.PortAudioError."""


class _FakeStream:
    def __init__(self) -> None:
        self.started = 0
        self.stopped = 0
        self.closed = 0
        self.active = False

    def start(self) -> None:
        self.started += 1
        self.active = True

    def stop(self) -> None:
        self.stopped += 1
        self.active = False

    def close(self) -> None:
        self.closed += 1
        self.active = False


class _StreamCallback(Protocol):
    def __call__(
        self,
        outdata: object,
        frames: int,
        time_info: object,
        status: object,
    ) -> None: ...


class _FakeOutputStreamFactory:
    """Callable standing in for ``_sd.OutputStream``; records created streams."""

    def __init__(self) -> None:
        self.streams: list[_FakeStream] = []
        self.fail = False
        self.callback: _StreamCallback

    def __call__(self, **kwargs: object) -> _FakeStream:
        if self.fail:
            msg = "no output device"
            raise _PortAudioError(msg)
        stream = _FakeStream()
        self.streams.append(stream)
        self.callback = cast("_StreamCallback", kwargs["callback"])
        return stream


class _FakeSoundDevice:
    PortAudioError = _PortAudioError

    def __init__(self, *, check_raises: bool = False) -> None:
        self.OutputStream = _FakeOutputStreamFactory()
        self._check_raises = check_raises
        self.check_calls = 0
        self.query_calls = 0

    def check_output_settings(self, **_kwargs: object) -> None:
        self.check_calls += 1
        if self._check_raises:
            msg = "device mismatch"
            raise _PortAudioError(msg)

    def query_devices(self, *, kind: str) -> dict[str, int]:
        assert kind == "output"
        self.query_calls += 1
        return {"default_samplerate": 48000, "max_output_channels": 2}


class _FakeSoundFile:
    def __init__(self, *, fail: bool = False) -> None:
        self._fail = fail
        self.read_calls = 0

    def read(self, _path: str, dtype: str, always_2d: bool) -> tuple[_FakeArray, int]:
        assert dtype == "float32"
        assert always_2d
        self.read_calls += 1
        if self._fail:
            msg = "corrupt file"
            raise RuntimeError(msg)
        return _FakeArray(4, 2), 8000


@pytest.fixture
def wav_path() -> Iterator[Path]:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "rain.wav"
        path.write_bytes(b"RIFF")
        yield path


@pytest.fixture
def fake_audio(monkeypatch: pytest.MonkeyPatch) -> tuple[_FakeNumpy, _FakeSoundDevice]:
    np_fake = _FakeNumpy()
    sd_fake = _FakeSoundDevice()
    monkeypatch.setattr("dova.shared.audio_player.np", np_fake)
    monkeypatch.setattr("dova.shared.audio_player._sd", sd_fake)
    monkeypatch.setattr("dova.shared.audio_player._sf", _FakeSoundFile())
    return np_fake, sd_fake


def test_sound_device_player_plays_loop_and_callback(
    wav_path: Path,
    fake_audio: tuple[_FakeNumpy, _FakeSoundDevice],
) -> None:
    np_fake, sd_fake = fake_audio
    player = SoundDevicePlayer(str(wav_path), volume_percent=50)
    assert player.play_loop()
    playing_on_start = player.is_playing
    assert playing_on_start
    assert sd_fake.check_calls == 1
    assert np_fake.ascontiguousarray_calls == 1
    assert len(sd_fake.OutputStream.streams) == 1
    assert sd_fake.OutputStream.streams[0].started == 1

    outdata = _FakeArray(2, 2)
    sd_fake.OutputStream.callback(outdata, 2, None, None)
    assert outdata.fills == 1
    assert outdata.written == [(0, 2)]
    assert outdata.clip_calls == [(-1.0, 1.0)]
    assert np_fake.clip_calls == 1

    # A second play_loop while playing is a no-op and opens no extra stream.
    assert player.play_loop()
    assert len(sd_fake.OutputStream.streams) == 1

    player.stop()
    playing_after_stop = player.is_playing
    assert not playing_after_stop
    assert sd_fake.OutputStream.streams[0].stopped == 1
    player.close()
    assert sd_fake.OutputStream.streams[0].closed == 1
    assert player._data is None
    # Closing twice is safe.
    player.close()


def test_sound_device_player_callback_wraps_around_loop(
    wav_path: Path,
    fake_audio: tuple[_FakeNumpy, _FakeSoundDevice],
) -> None:
    _np_fake, sd_fake = fake_audio
    player = SoundDevicePlayer(str(wav_path), volume_percent=50)
    assert player.play_loop()
    player._cursor = 3

    outdata = _FakeArray(2, 2)
    sd_fake.OutputStream.callback(outdata, 2, None, None)
    # One frame from the tail, then one wrapped frame from the head.
    assert outdata.written == [(0, 1), (1, 2)]
    assert player._cursor == 1
    assert player.is_playing


def test_sound_device_player_play_once_stops_at_end(
    wav_path: Path,
    fake_audio: tuple[_FakeNumpy, _FakeSoundDevice],
) -> None:
    _np_fake, sd_fake = fake_audio
    player = SoundDevicePlayer(str(wav_path), volume_percent=50)
    assert player.play_once()
    assert not player._loop

    player._cursor = 2
    outdata = _FakeArray(4, 2)
    sd_fake.OutputStream.callback(outdata, 4, None, None)
    assert outdata.written == [(0, 2)]
    assert player._cursor == 4
    assert not player.is_playing


def test_sound_device_player_callback_short_circuits(
    wav_path: Path,
    fake_audio: tuple[_FakeNumpy, _FakeSoundDevice],
) -> None:
    _np_fake, sd_fake = fake_audio
    player = SoundDevicePlayer(str(wav_path), volume_percent=50)
    assert player.play_loop()

    # Not playing: only the fill happens.
    player._playing = False
    outdata = _FakeArray(2, 2)
    sd_fake.OutputStream.callback(outdata, 2, None, None)
    assert outdata.fills == 1
    assert outdata.written == []

    # No data loaded: return before writing anything.
    player._playing = True
    player._data = None
    empty = _FakeArray(2, 2)
    sd_fake.OutputStream.callback(empty, 2, None, None)
    assert empty.fills == 1
    assert empty.written == []
    player.close()


def test_sound_device_player_resamples_for_device_mismatch(
    wav_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    np_fake = _FakeNumpy()
    sd_fake = _FakeSoundDevice(check_raises=True)
    monkeypatch.setattr("dova.shared.audio_player.np", np_fake)
    monkeypatch.setattr("dova.shared.audio_player._sd", sd_fake)
    monkeypatch.setattr("dova.shared.audio_player._sf", _FakeSoundFile())
    player = SoundDevicePlayer(str(wav_path), volume_percent=50)
    assert player.play_loop()
    assert sd_fake.query_calls == 1
    assert np_fake.interp_calls == 2
    assert np_fake.column_stack_calls == 1
    assert player._samplerate == 48000


def test_sound_device_player_stream_failure_degrades(
    wav_path: Path,
    fake_audio: tuple[_FakeNumpy, _FakeSoundDevice],
) -> None:
    _np_fake, sd_fake = fake_audio
    sd_fake.OutputStream.fail = True
    player = SoundDevicePlayer(str(wav_path), volume_percent=50)
    assert not player.play_loop()
    assert not player.is_playing
    assert sd_fake.OutputStream.streams == []


def test_sound_device_player_file_failure_degrades_and_caches(
    wav_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sound_file = _FakeSoundFile(fail=True)
    monkeypatch.setattr("dova.shared.audio_player.np", _FakeNumpy())
    monkeypatch.setattr("dova.shared.audio_player._sd", _FakeSoundDevice())
    monkeypatch.setattr("dova.shared.audio_player._sf", sound_file)
    player = SoundDevicePlayer(str(wav_path), volume_percent=50)
    assert not player.play_loop()
    assert not player.is_playing
    # The failure is cached: a retry does not re-read the file.
    assert not player.play_loop()
    assert sound_file.read_calls == 1
    assert player._load_failed


def test_sound_device_player_ensure_stream_needs_modules(
    wav_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("dova.shared.audio_player.np", None)
    monkeypatch.setattr("dova.shared.audio_player._sd", None)
    player = SoundDevicePlayer(str(wav_path), volume_percent=50)
    player._data = cast("_NumpyArray", _FakeArray(4, 2))
    assert not player._ensure_stream()


def test_sound_device_player_missing_file_degrades(wav_path: Path) -> None:
    player = SoundDevicePlayer(str(wav_path.parent / "missing.wav"), volume_percent=50)
    assert not player.play_loop()
    assert player._load_failed
    player.stop()
    player.close()
    assert not player.is_playing


def test_mci_player_success_path_with_fake_winmm(
    wav_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def fake_send(cmd: object, *_args: object) -> int:
        calls.append(str(cmd))
        return 0

    windll = SimpleNamespace(winmm=SimpleNamespace(mciSendStringW=fake_send))
    monkeypatch.setattr("dova.shared.audio_player.ctypes.windll", windll, raising=False)
    monkeypatch.setattr("dova.shared.audio_player.IS_WINDOWS", True)
    player = WindowsMCIPlayer(str(wav_path), volume_percent=50)
    assert player.play_loop()
    playing_on_start = player.is_playing
    assert playing_on_start
    assert player._opened
    assert any("type waveaudio alias" in cmd for cmd in calls)
    assert any("play " in cmd and "repeat" in cmd for cmd in calls)

    player.set_volume(70)
    assert player.volume == 700
    assert sum("setaudio" in cmd for cmd in calls) >= 2

    player.stop()
    playing_after_stop = player.is_playing
    assert not playing_after_stop
    player.close()
    assert not player._opened


def test_mci_player_without_winmm_returns_failure(
    wav_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if hasattr(ctypes, "windll"):
        monkeypatch.delattr("ctypes.windll")
    player = WindowsMCIPlayer(str(wav_path), volume_percent=50)
    assert player._mci("status anything") == -1
    assert not player.play_loop()


def test_mci_player_degrades_on_non_windows(
    wav_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("dova.shared.audio_player.IS_WINDOWS", False)
    player = WindowsMCIPlayer(str(wav_path), volume_percent=120)
    assert player.volume == 1000
    assert not player.play_loop()
    assert not player.play_once()
    player.set_volume(-5)
    assert player.volume == 0
    player.set_volume(40)
    assert player.volume == 400
    player.stop()
    player.close()
    assert not player.is_playing


def test_mci_player_missing_file_degrades_before_mci(wav_path: Path) -> None:
    player = WindowsMCIPlayer(str(wav_path.parent / "missing.wav"), volume_percent=50)
    assert not player.play_loop()
    assert not player._opened
    player.close()
    assert not player.is_playing


def test_create_audio_player_selects_backend(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("dova.shared.audio_player.IS_WINDOWS", True)
    assert isinstance(create_audio_player("rain.wav"), WindowsMCIPlayer)
    monkeypatch.setattr("dova.shared.audio_player.IS_WINDOWS", False)
    assert isinstance(create_audio_player("rain.wav"), SoundDevicePlayer)


def test_audio_player_base_lifecycle(wav_path: Path) -> None:
    class NullPlayer(AudioPlayer):
        def play_loop(self) -> bool:
            return False

        def play_once(self) -> bool:
            return False

        def set_volume(self, volume_percent: int) -> None:
            self.volume = volume_percent

        def stop(self) -> None:
            self._playing = False

        def close(self) -> None:
            self._playing = False

    player = NullPlayer(str(wav_path))
    assert Path(player.file_path).is_absolute()
    assert player.file_path.endswith("rain.wav")
    assert not player.is_playing
    with NullPlayer(str(wav_path)) as entered:
        assert entered is not None
        assert not entered.is_playing
