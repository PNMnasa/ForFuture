"""Entry point for the AI Coding ASMR Studio client.

Builds the audio/weather/bridge stack, the Tkinter studio UI and the
:class:`dova.runtime.AppRuntime`, then runs the Tk mainloop. Optional bridges
and services degrade to logged warnings instead of crashing startup.
"""

import logging
import sys
lazy import tkinter as tk

from dova.client.ui.studio_ui import AICodingASMRStudio
from dova.config import KEYBOARD_CONFIG_PATH, KEYBOARD_WAV_PATH, RAIN_WAV_PATH
from dova.context import Bridges, Services
from dova.core.ai_typing_sound import AITypingSound
from dova.core.memory import StudioMemory
from dova.environment.fake_env import VirtualWeather
from dova.integrations.browser_lookup import BrowserLookup
from dova.integrations.discord_bridge import DiscordBridge
from dova.integrations.github_bridge import GitHubBridge
from dova.integrations.obs_bridge import OBSBridge
from dova.integrations.stream_chat import StreamChatReader
from dova.integrations.vision_bridge import VisionBridge
from dova.integrations.voice_bridge import VoiceBridge
from dova.integrations.vtuber_bridge import VTubeStudioBridge
from dova.integrations.x_bridge import XBridge
from dova.logging_setup import configure_logging
from dova.manager import AccountManager
from dova.runtime import AppRuntime, set_runtime
from dova.shared.virtual_clock import VirtualClock

logger = logging.getLogger("keysound.main")


def main() -> None:
    """Create every service, open the studio UI and run the Tk mainloop."""
    configure_logging()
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
        """Shutdown app."""
        logger.info("Shutting down AI Vtuber Coding ASMR Studio")
        runtime.shutdown()
        memory.close()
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


if __name__ == "__main__":
    main()
