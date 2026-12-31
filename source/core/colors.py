# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>

"""Basic color constants for terminal/UI output."""
from enum import Enum


class Color(Enum):
    """Standard ANSI color codes for terminal output."""

    # Reset
    RESET = "\033[0m"

    # Basic colors (foreground)
    BLACK = "\033[30m"
    RED = "\033[31m"
    GREEN = "\033[32m"
    YELLOW = "\033[33m"
    BLUE = "\033[34m"
    MAGENTA = "\033[35m"
    CYAN = "\033[36m"
    WHITE = "\033[37m"

    # Bright variants
    BRIGHT_BLACK = "\033[90m"
    BRIGHT_RED = "\033[91m"
    BRIGHT_GREEN = "\033[92m"
    BRIGHT_YELLOW = "\033[93m"
    BRIGHT_BLUE = "\033[94m"
    BRIGHT_MAGENTA = "\033[95m"
    BRIGHT_CYAN = "\033[96m"
    BRIGHT_WHITE = "\033[97m"

    # Background colors
    BG_BLACK = "\033[40m"
    BG_RED = "\033[41m"
    BG_GREEN = "\033[42m"
    BG_YELLOW = "\033[43m"
    BG_BLUE = "\033[44m"
    BG_MAGENTA = "\033[45m"
    BG_CYAN = "\033[46m"
    BG_WHITE = "\033[47m"


class Style(Enum):
    """ANSI text style codes."""

    BOLD = "\033[1m"
    DIM = "\033[2m"
    ITALIC = "\033[3m"
    UNDERLINE = "\033[4m"
    BLINK = "\033[5m"
    REVERSE = "\033[7m"
    HIDDEN = "\033[8m"
    STRIKETHROUGH = "\033[9m"


def colorize(text: str, fg: Color | None = None, bg: Color | None = None, style: Style | None = None) -> str:
    """Apply color and style to text."""
    parts: list[str] = []
    if style:
        parts.append(style.value)
    if fg:
        parts.append(fg.value)
    if bg:
        parts.append(bg.value)
    parts.append(text)
    parts.append(Color.RESET.value)
    return "".join(parts)
