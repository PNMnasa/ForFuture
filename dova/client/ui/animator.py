"""Shared tween engine for Tk UI animations (main-thread only, single `after` loop)."""

import contextlib
import time
import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass

from dova.settings import get_settings

MAX_TWEENS = 24
TICK_MS = 16

Easing = Callable[[float], float]


def linear(t: float) -> float:
    """Linear."""
    return t


def ease_out_cubic(t: float) -> float:
    """Ease out cubic."""
    return 1.0 - (1.0 - t) ** 3


def ease_in_out(t: float) -> float:
    """Ease in out."""
    return 3.0 * t * t - 2.0 * t * t * t


def animations_enabled() -> bool:
    """Reduced-motion switch: set ANIMATIONS=0 to disable all tweens."""
    return get_settings().animations


def lerp_color(hex_a: str, hex_b: str, t: float) -> str:
    """Linearly interpolate two `#rrggbb` colors; `t` is clamped to [0, 1]."""
    t = max(0.0, min(1.0, t))
    a = hex_a.lstrip("#")
    b = hex_b.lstrip("#")
    if len(a) != 6 or len(b) != 6:  # noqa: PLR2004 - tuned simulation threshold/limit, not a magic constant
        return hex_b
    channels: list[int] = []
    for i in (0, 2, 4):
        ca = int(a[i : i + 2], 16)
        cb = int(b[i : i + 2], 16)
        channels.append(round(ca + (cb - ca) * t))
    return "#{:02x}{:02x}{:02x}".format(*channels)


@dataclass
class _Tween:
    start: float
    duration: float
    easing: Easing
    on_update: Callable[[float], None]
    on_done: Callable[[], None] | None


class Animator:
    """One shared timer drives every tween; idles when nothing is animating."""

    def __init__(
        self,
        root: tk.Misc,
        clock: Callable[[], float] = time.monotonic,
        enabled: bool | None = None,  # noqa: FBT001 - boolean positional parameter kept for call-site compatibility
    ) -> None:
        """Initialize the animator."""
        self.root = root
        self._clock = clock
        self.enabled = animations_enabled() if enabled is None else enabled
        self._tweens: dict[str, _Tween] = {}
        self._timer: str | None = None

    def animate(
        self,
        key: str,
        duration_ms: int,
        on_update: Callable[[float], None],
        easing: Easing = ease_out_cubic,
        on_done: Callable[[], None] | None = None,
    ) -> None:
        """Start a tween; reusing `key` replaces the previous tween on that key."""
        self._tweens.pop(key, None)
        if not self.enabled or duration_ms <= 0 or len(self._tweens) >= MAX_TWEENS:
            on_update(1.0)
            if on_done:
                on_done()
            return
        self._tweens[key] = _Tween(
            self._clock(),
            duration_ms / 1000.0,
            easing,
            on_update,
            on_done,
        )
        on_update(0.0)
        if self._timer is None:
            self._timer = self.root.after(TICK_MS, self._tick)

    def active_count(self) -> int:
        """Active count."""
        return len(self._tweens)

    def step(self) -> None:
        """Advance all tweens once (used by the timer and by tests)."""
        now = self._clock()
        for key, tw in list(self._tweens.items()):
            progress = (now - tw.start) / tw.duration if tw.duration > 0 else 1.0
            done = progress >= 1.0
            tw.on_update(tw.easing(min(1.0, max(0.0, progress))))
            if done and self._tweens.get(key) is tw:
                del self._tweens[key]
                if tw.on_done:
                    tw.on_done()

    def _tick(self) -> None:
        self._timer = None
        try:
            self.step()
        except tk.TclError:
            self._tweens.clear()
            return
        if self._tweens:
            self._timer = self.root.after(TICK_MS, self._tick)

    def cancel_all(self) -> None:
        """Cancel all."""
        self._tweens.clear()
        if self._timer is not None:
            with contextlib.suppress(tk.TclError):
                self.root.after_cancel(self._timer)
            self._timer = None
