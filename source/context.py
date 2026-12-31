# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>
# ruff: noqa: D102 - pydocstyle is not enforced
# pyright: reportImportCycles=false
"""Typed dependency bundles shared by ``AppRuntime`` and the background workers.

Instead of threading 10+ positional arguments through every worker, the runtime
builds one :class:`WorkerContext` per worker start. Adding a new dependency means
adding a field here rather than editing every signature and ``args=(...)`` tuple.
"""
import dataclasses
from dataclasses import dataclass
from typing import Protocol
lazy import threading

lazy from .core.ai_typing_sound import AITypingSound
lazy from .core.memory import StudioMemory
lazy from .environment.fake_env import VirtualWeather
lazy from .integrations.account_manager import AccountManager
lazy from .integrations.browser_lookup import BrowserLookup
lazy from .integrations.discord_bridge import DiscordBridge
lazy from .integrations.github_bridge import GitHubBridge
lazy from .integrations.obs_bridge import OBSBridge
lazy from .integrations.stream_chat import StreamChatReader
lazy from .integrations.vision_bridge import VisionBridge
lazy from .integrations.voice_bridge import VoiceBridge
lazy from .integrations.vtuber_bridge import VTubeStudioBridge
lazy from .integrations.x_bridge import XBridge
lazy from .shared.virtual_clock import VirtualClock
lazy from .ui.studio_ui import AICodingASMRStudio


class Integration(Protocol):
    """Anything the runtime can start and stop on a background thread."""

    def start(self) -> None: ...

    def stop(self) -> None: ...


class OAuthIntegration(Integration, Protocol):
    """An integration that resolves tokens through the shared ``AccountManager``."""

    account_manager: AccountManager | None


@dataclass(frozen=True)
class Bridges:
    """Optional live feed/posting bridges; ``None`` means inactive."""

    stream_chat: StreamChatReader | None = None
    x_bridge: XBridge | None = None
    github_bridge: GitHubBridge | None = None
    discord_bridge: DiscordBridge | None = None
    voice_bridge: VoiceBridge | None = None
    vision_bridge: VisionBridge | None = None
    obs_bridge: OBSBridge | None = None

    def oauth_aware(self) -> tuple[OAuthIntegration, ...]:
        """Bridges that read tokens from the shared OAuth session manager."""
        candidates: tuple[OAuthIntegration | None, ...] = (
            self.stream_chat,
            self.x_bridge,
            self.github_bridge,
        )
        return tuple(bridge for bridge in candidates if bridge is not None)

    def active(self) -> tuple[Integration, ...]:
        """Every configured bridge, in field-declaration order."""
        found: list[Integration] = []
        for field in dataclasses.fields(self):
            bridge: Integration | None = getattr(self, field.name)
            if bridge is not None:
                found.append(bridge)
        return tuple(found)


@dataclass(frozen=True)
class Services:
    """Process-wide shared objects that survive soft reloads."""

    sfx: AITypingSound
    weather: VirtualWeather
    vtuber: VTubeStudioBridge
    account_manager: AccountManager
    memory: StudioMemory | None = None
    browser_lookup: BrowserLookup | None = None


@dataclass(frozen=True)
class WorkerContext:
    """Everything a background worker needs, bundled into a single argument."""

    studio: AICodingASMRStudio
    fake_clock: VirtualClock
    stop_event: threading.Event
    services: Services
    bridges: Bridges
