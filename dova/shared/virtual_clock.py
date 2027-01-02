"""Simulated clock that advances at an accelerated pace for the studio."""

import time


class VirtualClock:
    """Đồng hồ giả lập."""

    def __init__(
        self,
        start_hour: int = 0,
        start_minute: int = 0,
        minutes_per_real_sec: float = 1.0,
    ) -> None:
        """Initialize the virtual clock."""
        self._start_monotonic = time.monotonic()
        self._base_minutes = start_hour * 60 + start_minute
        self._speed = minutes_per_real_sec

    def current_time(self) -> tuple[int, int]:
        """Trả về (giờ, phút) giả lập hiện tại."""
        elapsed_real_sec = time.monotonic() - self._start_monotonic
        total_min = int(self._base_minutes + elapsed_real_sec * self._speed) % (24 * 60)
        return total_min // 60, total_min % 60

    def now_hhmm(self) -> str:
        """Return the current simulated time as an HH:MM string."""
        hour, minute = self.current_time()
        return f"{hour:02d}:{minute:02d}"
