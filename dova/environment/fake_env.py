"""Simulated repository, git history, and issue state for the demo environment."""

import hashlib
import logging
import random
import time
from dataclasses import dataclass
from typing import ClassVar, TypedDict

from dova.shared.audio_player import create_audio_player

logger = logging.getLogger(__name__)


class WeatherDict(TypedDict):
    """Weather dict."""

    icon: str
    name: str
    temp: str
    vibe: str
    is_raining: bool


class GitCommitDict(TypedDict):
    """Git commit dict."""

    hash: str
    file: str
    message: str
    time: str
    branch: str
    is_merge: bool


@dataclass(frozen=True)
class WeatherState:
    """Weather state."""

    icon: str
    name: str
    temp: str
    vibe: str
    is_raining: bool


class VirtualWeather:
    """Thời tiết ảo tự động bật/tắt tiếng mưa nền khi trạng thái thay đổi."""

    WEATHER_STATES: ClassVar[list[WeatherState]] = [
        WeatherState(
            "🌧️",
            "Light Rain",
            "19°C",
            "soft rain tapping against the studio window",
            True,  # noqa: FBT003 - boolean positional argument kept for call-site compatibility
        ),
        WeatherState(
            "🌫️",
            "Midnight Mist",
            "17°C",
            "quiet foggy street outside, the rain has stopped",
            False,  # noqa: FBT003 - boolean positional argument kept for call-site compatibility
        ),
        WeatherState(
            "🌦️",
            "Drizzle & Breeze",
            "18°C",
            "gentle midnight drizzle and cool wind",
            True,  # noqa: FBT003 - boolean positional argument kept for call-site compatibility
        ),
        WeatherState(
            "☁️",
            "Overcast Night",
            "20°C",
            "calm cloudy night with distant city hum",
            False,  # noqa: FBT003 - boolean positional argument kept for call-site compatibility
        ),
        WeatherState(
            "🌅",
            "Cool Dawn",
            "21°C",
            "soft early morning light peeking through",
            False,  # noqa: FBT003 - boolean positional argument kept for call-site compatibility
        ),
    ]

    def __init__(
        self,
        rain_sound_path: str,
        volume_percent: int = 20,
        change_interval_sec: float = 600.0,
    ) -> None:
        """Initialize the virtual weather."""
        self.index = 0
        self.last_change = time.monotonic()
        self.change_interval_sec = change_interval_sec
        self.player = create_audio_player(
            rain_sound_path,
            volume_percent=volume_percent,
        )
        self.sync_rain_audio()

    @property
    def state(self) -> WeatherState:
        """State."""
        return self.WEATHER_STATES[self.index]

    def sync_rain_audio(self) -> None:
        """Chỉ phát tiếng mưa khi trạng thái hiện tại có mưa."""
        if self.state.is_raining:
            if not self.player.play_loop():
                logger.warning(
                    "[weather] rain audio unavailable for state %s",
                    self.state.name,
                )
        else:
            self.player.stop()

    def stop_audio(self) -> None:
        """Stop audio."""
        logger.info("[weather] stopping ambient audio")
        self.player.close()

    def cycle_weather(self) -> WeatherDict:
        """Advance immediately to the next weather state and sync rain audio."""
        self.index = (self.index + 1) % len(self.WEATHER_STATES)
        self.last_change = time.monotonic()
        logger.info(
            "[weather] state changed to %s (%s)",
            self.state.name,
            self.state.temp,
        )
        self.sync_rain_audio()
        return self.current()

    def set_rain_enabled(self, enabled: bool) -> None:  # noqa: FBT001 - boolean positional parameter kept for call-site compatibility
        """Manually start or pause the ambient rain loop."""
        logger.info("[weather] manual rain %s", "enabled" if enabled else "disabled")
        if enabled:
            if not self.player.play_loop():
                logger.warning("[weather] rain audio could not be started")
        else:
            self.player.stop()

    def set_rain_volume(self, volume_percent: int) -> int:
        """Clamp and update ambient rain volume (0-100%), returning the applied value."""
        clamped = max(0, min(100, volume_percent))
        self.player.set_volume(clamped)
        return clamped

    def current(self) -> WeatherDict:
        """Return the current weather state, auto-cycling when due."""
        if time.monotonic() - self.last_change > self.change_interval_sec:
            self.index = (self.index + 1) % len(self.WEATHER_STATES)
            self.last_change = time.monotonic()
            logger.info(
                "[weather] auto-cycled to %s (%s)",
                self.state.name,
                self.state.temp,
            )
            self.sync_rain_audio()

        s = self.state
        return {
            "icon": s.icon,
            "name": s.name,
            "temp": s.temp,
            "vibe": s.vibe,
            "is_raining": s.is_raining,
        }

    def badge_text(self) -> str:
        """Badge text."""
        w = self.current()
        return f"{w['icon']} {w['temp']} · {w['name']}"


LOUNGE_BANTER_POOL = [
    [
        ("pm", "@PM", "Anyone still awake? This late-night sprint vibe is unmatched."),
        (
            "intern",
            "@Intern",
            "Running on iced espresso and mechanical keyboard ASMR ☕",
        ),
    ],
    [
        (
            "intern",
            "@Intern",
            "Just realized I pushed a print('here') to staging yesterday 😅",
        ),
        ("pm", "@PM", "Classic rite of passage. Just clean it up before release!"),
    ],
    [
        ("pm", "@PM", "Marketing wants a 30-second CLI demo clip by tomorrow morning."),
        ("intern", "@Intern", "I'll capture the terminal once @Coder pushes main!"),
    ],
    [
        ("intern", "@Intern", "Those Topre switches sound like rain on a tin roof."),
        ("reviewer", "@Reviewer", "Best investment for late-night debugging sessions."),
    ],
    [
        (
            "pm",
            "@PM",
            "Quick reminder: stick to Python stdlib so zero extra installs needed.",
        ),
        ("intern", "@Intern", "Standard library FTW!"),
    ],
    [
        ("intern", "@Intern", "My cat just walked across my desk: asdfghjkl;"),
        ("pm", "@PM", "Ship it to prod."),
    ],
]


class FakeGitRepo:
    """Kho lưu trữ Git giả lập trong RAM hỗ trợ branch, diff, merge và git log --graph."""

    def __init__(self) -> None:
        """Initialize the fake git repo."""
        self.commits: list[GitCommitDict] = []
        self.branch = "main"

    def reset(self) -> None:
        """Reset."""
        self.commits.clear()
        self.branch = "main"

    def _make_hash(self, seed: str) -> str:
        raw = f"{seed}-{time.time()}-{random.random()}".encode()  # noqa: S311 - non-crypto randomness is intentional for simulated jitter/weather
        return hashlib.sha256(raw).hexdigest()[:7]

    def checkout_branch(self, branch_name: str) -> None:
        """Checkout branch."""
        self.branch = branch_name

    def commit(
        self,
        filepath: str,
        message: str,
        fake_time: str,
        is_merge: bool = False,  # noqa: FBT001, FBT002 - boolean positional parameter kept for call-site compatibility; boolean positional parameter kept for call-site compatibility
    ) -> GitCommitDict:
        """Commit."""
        entry: GitCommitDict = {
            "hash": self._make_hash(f"{filepath}-{message}"),
            "file": filepath,
            "message": message,
            "time": fake_time,
            "branch": self.branch,
            "is_merge": is_merge,
        }
        self.commits.append(entry)
        return entry

    def recent_logs(self, limit: int = 5) -> list[GitCommitDict]:
        """Recent logs."""
        return list(reversed(self.commits[-limit:]))
