# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>
# ruff: noqa: D100, D101, D102 - pydocstyle is not enforced
# ruff: noqa: PLR2004 - magic numbers are readable here
# ruff: noqa: S101 - asserts are standard in tests/experiments
import math
import unittest
from unittest.mock import patch

from source.core.delay import calc_typing_delay


class TestTypingDelay(unittest.TestCase):
    def test_newline_delay_range(self) -> None:
        with patch("source.core.delay.random.uniform", return_value=0.18):
            assert math.isclose(calc_typing_delay("a", "\n"), 0.18, abs_tol=1e-9)

    def test_delay_has_minimum_floor(self) -> None:
        with patch("source.core.delay.random.uniform", return_value=-1.0):
            assert calc_typing_delay("a", "a") == 0.02

    def test_shift_adds_penalty(self) -> None:
        with patch("source.core.delay.random.uniform", return_value=0.0):
            lower = calc_typing_delay("f", "a")
            upper = calc_typing_delay("f", "A")
        assert math.isclose(upper - lower, 0.025, abs_tol=1e-9)


if __name__ == "__main__":
    unittest.main()
