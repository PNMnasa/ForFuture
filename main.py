# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>
# ruff: noqa: D103 - pydocstyle is not enforced
"""Entry point for the AI Coding ASMR Studio."""
import logging
import sys
import tkinter as tk

from source.config import KEYBOARD_CONFIG_PATH, KEYBOARD_WAV_PATH, RAIN_WAV_PATH
from source.context import Bridges, Services
from source.core.ai_typing_sound import AITypingSound
from source.core.memory import StudioMemory
from source.environment.fake_env import VirtualWeather
from source.integrations.account_manager import AccountManager
from source.integrations.browser_lookup import BrowserLookup
from source.integrations.discord_bridge import DiscordBridge
from source.integrations.github_bridge import GitHubBridge
from source.integrations.obs_bridge import OBSBridge
from source.integrations.stream_chat import StreamChatReader
from source.integrations.vision_bridge import VisionBridge
from source.integrations.voice_bridge import VoiceBridge
from source.integrations.vtuber_bridge import VTubeStudioBridge
from source.integrations.x_bridge import XBridge
from source.logging_setup import configure_logging_from_args
from source.runtime import AppRuntime, set_runtime
from source.shared.virtual_clock import VirtualClock
from source.ui.studio_ui import AICodingASMRStudio

logger = logging.getLogger("keysound.main")

if __name__ == "__main__":
    configure_logging_from_args()
    logger.info("Starting AI Vtuber Coding ASMR Studio on %s", sys.platform)

    sfx = AITypingSound(
        json_path=str(KEYBOARD_CONFIG_PATH),
        wav_path=str(KEYBOARD_WAV_PATH),
        volume=0.65,
    )
    weather = VirtualWeather(str(RAIN_WAV_PATH), volume_percent=20)
    vtuber = VTubeStudioBridge()
    account_manager = AccountManager()
    stream_chat = StreamChatReader(account_manager=account_manager)
    x_bridge = XBridge(account_manager=account_manager)
    github_bridge = GitHubBridge(account_manager=account_manager)
    discord_bridge = DiscordBridge()
    memory = StudioMemory()
    voice_bridge = VoiceBridge()
    vision_bridge = VisionBridge()
    obs_bridge = OBSBridge()
    browser_lookup = BrowserLookup()

    root = tk.Tk()
    fake_clock = VirtualClock(start_hour=1, start_minute=15)
    studio = AICodingASMRStudio(root, fake_clock, weather)
    runtime = AppRuntime(
        studio,
        fake_clock,
        root,
        Services(
            sfx=sfx,
            weather=weather,
            vtuber=vtuber,
            account_manager=account_manager,
            memory=memory,
            browser_lookup=browser_lookup,
        ),
        Bridges(
            stream_chat=stream_chat,
            x_bridge=x_bridge,
            github_bridge=github_bridge,
            discord_bridge=discord_bridge,
            voice_bridge=voice_bridge,
            vision_bridge=vision_bridge,
            obs_bridge=obs_bridge,
        ),
    )
    set_runtime(runtime)

    def shutdown_app() -> None:
        logger.info("Shutting down AI Vtuber Coding ASMR Studio")
        runtime.shutdown()
        sfx.close()
        weather.stop_audio()
        root.quit()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", shutdown_app)
    logger.info("Runtime and UI initialized; starting workers")
    runtime.start()

    try:
        root.mainloop()
    except KeyboardInterrupt:
        logger.warning("Keyboard interrupt received; shutting down")
        shutdown_app()
    logger.info("Studio stopped")
