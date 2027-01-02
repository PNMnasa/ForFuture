"""QWERTY-aware typing delays for human-like streaming cadence."""

import math
import random

# Tọa độ (hàng, cột) của các phím trên bàn phím QWERTY chuẩn
KEY_POSITIONS = {
    # Hàng số (hàng 0)
    "`": (0, 0),
    "1": (0, 1),
    "2": (0, 2),
    "3": (0, 3),
    "4": (0, 4),
    "5": (0, 5),
    "6": (0, 6),
    "7": (0, 7),
    "8": (0, 8),
    "9": (0, 9),
    "0": (0, 10),
    "-": (0, 11),
    "=": (0, 12),
    # Hàng trên (hàng 1)
    "\t": (1, 0),
    "q": (1, 1.5),
    "w": (1, 2.5),
    "e": (1, 3.5),
    "r": (1, 4.5),
    "t": (1, 5.5),
    "y": (1, 6.5),
    "u": (1, 7.5),
    "i": (1, 8.5),
    "o": (1, 9.5),
    "p": (1, 10.5),
    "[": (1, 11.5),
    "]": (1, 12.5),
    "\\": (1, 13.5),
    # Hàng giữa - Home row (hàng 2)
    "a": (2, 1.8),
    "s": (2, 2.8),
    "d": (2, 3.8),
    "f": (2, 4.8),
    "g": (2, 5.8),
    "h": (2, 6.8),
    "j": (2, 7.8),
    "k": (2, 8.8),
    "l": (2, 9.8),
    ";": (2, 10.8),
    "'": (2, 11.8),
    "\n": (2, 13.0),
    "\r": (2, 13.0),
    # Hàng dưới (hàng 3)
    "z": (3, 2.2),
    "x": (3, 3.2),
    "c": (3, 4.2),
    "v": (3, 5.2),
    "b": (3, 6.2),
    "n": (3, 7.2),
    "m": (3, 8.2),
    ",": (3, 9.2),
    ".": (3, 10.2),
    "/": (3, 11.2),
    # Phím Space (hàng 4, ở giữa)
    " ": (4, 6.5),
}

# Ánh xạ ký tự cần Shift về vị trí phím gốc trên bàn phím
SHIFT_TO_BASE = {
    "~": "`",
    "!": "1",
    "@": "2",
    "#": "3",
    "$": "4",
    "%": "5",
    "^": "6",
    "&": "7",
    "*": "8",
    "(": "9",
    ")": "0",
    "_": "-",
    "+": "=",
    "{": "[",
    "}": "]",
    "|": "\\",
    ":": ";",
    '"': "'",
    "<": ",",
    ">": ".",
    "?": "/",
}


def calc_typing_delay(prev_ch: str, curr_ch: str) -> float:
    """Tính thời gian nghỉ dựa trên khoảng cách vật lý giữa 2 phím."""
    if curr_ch in ("\n", "\r"):
        return random.uniform(0.14, 0.25)  # Xuống dòng luôn khựng lại lâu hơn chút  # noqa: S311 - non-crypto randomness is intentional for simulated jitter/weather

    c1 = SHIFT_TO_BASE.get(prev_ch, prev_ch.lower()) if prev_ch else "f"
    c2 = SHIFT_TO_BASE.get(curr_ch, curr_ch.lower())

    p1 = KEY_POSITIONS.get(c1, (2, 5.0))
    p2 = KEY_POSITIONS.get(c2, (2, 5.0))

    # Khoảng cách Euclid giữa 2 phím (thường dao động từ 0 đến ~11 đơn vị)
    dist = math.hypot(p2[0] - p1[0], p2[1] - p1[1])

    # Cơ bản 35ms + cộng thêm 6ms cho mỗi đơn vị khoảng cách + chút dao động tự nhiên
    delay = 0.035 + (dist * 0.006) + random.uniform(-0.008, 0.012)  # noqa: S311 - non-crypto randomness is intentional for simulated jitter/weather

    # Nếu phím hiện tại phải dùng thêm Shift -> cộng thêm 25ms thao tác ngón út
    if curr_ch.isupper() or curr_ch in SHIFT_TO_BASE:
        delay += 0.025

    return max(0.02, delay)
