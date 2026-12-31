# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>
# ruff: noqa: E501 - long UI strings/comments are intentional
# ruff: noqa: D100, D101, D102 - pydocstyle is not enforced
# ruff: noqa: S101 - asserts are standard in tests/experiments
import unittest
from unittest.mock import patch

from source.shared.virtual_clock import VirtualClock


class TestVirtualClock(unittest.TestCase):
    def test_initial_time_and_format(self) -> None:
        with patch("source.shared.virtual_clock.time.monotonic", return_value=100.0):
            clock = VirtualClock(start_hour=1, start_minute=15, minutes_per_real_sec=1.0)
            assert clock.current_time() == (1, 15)
            assert clock.now_hhmm() == "01:15"

    def test_advances_and_wraps_midnight(self) -> None:
        with patch("source.shared.virtual_clock.time.monotonic", side_effect=[10.0, 25.0]):
            clock = VirtualClock(start_hour=23, start_minute=50, minutes_per_real_sec=1.0)
            assert clock.current_time() == (0, 5)


if __name__ == "__main__":
    unittest.main()
