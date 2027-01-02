# Minimal local stub for `soundfile` (upstream ships no type information).
# Only the API surface used by this project is modeled; the real module exposes
# more (see https://python-soundfile.readthedocs.io). Lives in `typings/`,
# which basedpyright picks up via its default stubPath.

from os import PathLike
from typing import Any

import numpy as np
from numpy.typing import NDArray

def read(
    file: str | PathLike[str] | Any,
    frames: int = -1,
    start: int = 0,
    stop: int | None = None,
    dtype: str | None = None,
    always_2d: bool = False,
    fill_value: float | None = None,
    out: NDArray[np.float32] | None = None,
) -> tuple[NDArray[np.float32], int]: ...
def write(
    data: NDArray[np.float32],
    file: str | PathLike[str],
    samplerate: int,
    subtype: str | None = None,
    endian: str = "FILE",
    format: str | None = None,
    closefd: bool = True,
) -> None: ...
