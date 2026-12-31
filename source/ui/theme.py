# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>

"""Shared constants and styling definitions for the Studio IDE UI."""

SHIFT_CHARS = set('~!@#$%^&*()_+{}|:"<>?')

BUBBLE_STYLES = {
    "coder": {
        "avatar": "CD",
        "av_bg": "#1f3d2e",
        "av_fg": "#50FA7B",
        "bubble_bg": "#1c2b24",
        "align": "right",
    },
    "reviewer": {
        "avatar": "RV",
        "av_bg": "#3b2c1a",
        "av_fg": "#FFB86C",
        "bubble_bg": "#26211b",
        "align": "left",
    },
    "pm": {
        "avatar": "PM",
        "av_bg": "#381e30",
        "av_fg": "#FF79C6",
        "bubble_bg": "#241b22",
        "align": "left",
    },
    "intern": {
        "avatar": "IN",
        "av_bg": "#1b313b",
        "av_fg": "#8BE9FD",
        "bubble_bg": "#1b2329",
        "align": "left",
    },
    "twitch": {
        "avatar": "TW",
        "av_bg": "#2d1f47",
        "av_fg": "#B48AFF",
        "bubble_bg": "#201a2e",
        "align": "left",
    },
    "youtube": {
        "avatar": "YT",
        "av_bg": "#3d1d1d",
        "av_fg": "#FF6B6B",
        "bubble_bg": "#291b1b",
        "align": "left",
    },
    "kick": {
        "avatar": "KK",
        "av_bg": "#1c3318",
        "av_fg": "#53FC18",
        "bubble_bg": "#192617",
        "align": "left",
    },
    "x": {
        "avatar": "\U0001d54f",
        "av_bg": "#27272a",
        "av_fg": "#f4f4f5",
        "bubble_bg": "#1c1c20",
        "align": "left",
    },
    "github": {
        "avatar": "GH",
        "av_bg": "#24292f",
        "av_fg": "#e6edf3",
        "bubble_bg": "#1b1f24",
        "align": "left",
    },
    "discord": {
        "avatar": "DC",
        "av_bg": "#2c2f5b",
        "av_fg": "#8EA1E1",
        "bubble_bg": "#1f2136",
        "align": "left",
    },
    "voice": {
        "avatar": "VC",
        "av_bg": "#1e3a34",
        "av_fg": "#5EEAD4",
        "bubble_bg": "#182826",
        "align": "left",
    },
    "vision": {
        "avatar": "VS",
        "av_bg": "#3b2e1a",
        "av_fg": "#FCD34D",
        "bubble_bg": "#272118",
        "align": "left",
    },
}


def file_icon(filename: str) -> str:
    """Return the display icon for a workspace file."""
    return "📘" if filename.endswith(".md") else "🐍"
