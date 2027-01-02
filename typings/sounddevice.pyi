# Minimal local stub for `sounddevice` (upstream ships no type information).
# Only the API surface used by this project is modeled; the real module exposes
# more (see https://python-sounddevice.readthedocs.io). Lives in `typings/`,
# which basedpyright picks up via its default stubPath.

from collections.abc import Callable
from typing import Any

import numpy as np
from numpy.typing import NDArray

type _OutputCallback = Callable[[NDArray[np.float32], int, Any, Any], None]

class PortAudioError(Exception): ...

class _StreamBase:
    @property
    def active(self) -> bool: ...
    @property
    def closed(self) -> bool: ...
    def start(self) -> None: ...
    def stop(self) -> None: ...
    def abort(self) -> None: ...
    def close(self) -> None: ...

class OutputStream(_StreamBase):
    def __init__(
        self,
        *,
        samplerate: float | None = None,
        blocksize: int = 0,
        device: int | str | tuple[int, int] | None = None,
        channels: int | None = None,
        dtype: str | tuple[str, str] | None = None,
        latency: float | tuple[float, float] | str | None = None,
        callback: _OutputCallback | None = None,
        finished_callback: Callable[[], None] | None = None,
        clip_off: bool = False,
        dither_off: bool = False,
        never_drop_input: bool = False,
        prime_output_buffers_using_stream_callback: bool = False,
        extra_settings: Any | None = None,
    ) -> None: ...

def check_output_settings(
    *,
    samplerate: float | None = None,
    channels: int | None = None,
    dtype: str | None = None,
    device: int | str | None = None,
) -> None: ...
def query_devices(
    device: int | str | None = None,
    *,
    kind: str | None = None,
) -> dict[str, Any]: ...
