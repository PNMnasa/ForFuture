from __future__ import annotations

import unittest
from unittest.mock import patch

from source.core.delay import calc_typing_delay


class TestTypingDelay(unittest.TestCase):
    def test_newline_delay_range(self) -> None:
        with patch("source.core.delay.random.uniform", return_value=0.18):
            self.assertAlmostEqual(calc_typing_delay("a", "\n"), 0.18)

    def test_delay_has_minimum_floor(self) -> None:
        with patch("source.core.delay.random.uniform", return_value=-1.0):
            self.assertEqual(calc_typing_delay("a", "a"), 0.02)

    def test_shift_adds_penalty(self) -> None:
        with patch("source.core.delay.random.uniform", return_value=0.0):
            lower = calc_typing_delay("f", "a")
            upper = calc_typing_delay("f", "A")
        self.assertAlmostEqual(upper - lower, 0.025)


if __name__ == "__main__":
    unittest.main()
