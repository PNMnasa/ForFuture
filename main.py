"""Entry point for the AI Coding ASMR Studio."""
import tkinter as tk

from source.config import KEYBOARD_CONFIG_PATH, KEYBOARD_WAV_PATH, RAIN_WAV_PATH
from source.core.ai_typing_sound import AITypingSound
from source.environment.fake_env import VirtualWeather
from source.integrations.vtuber_bridge import VTubeStudioBridge
from source.runtime import AppRuntime, set_runtime
from source.shared.virtual_clock import VirtualClock
from source.ui.studio_ui import AICodingASMRStudio

if __name__ == "__main__":
    sfx = AITypingSound(
        json_path=str(KEYBOARD_CONFIG_PATH),
        wav_path=str(KEYBOARD_WAV_PATH),
        volume=0.65,
    )
    weather = VirtualWeather(str(RAIN_WAV_PATH), volume_percent=20)
    vtuber = VTubeStudioBridge()

    root = tk.Tk()
    fake_clock = VirtualClock(start_hour=1, start_minute=15)
    studio = AICodingASMRStudio(root, fake_clock, weather)
    runtime = AppRuntime(studio, fake_clock, weather, sfx, vtuber, root)
    set_runtime(runtime)

    def shutdown_app():
        runtime.shutdown()
        sfx.close()
        weather.stop_audio()
        root.quit()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", shutdown_app)
    runtime.start()

    try:
        root.mainloop()
    except KeyboardInterrupt:
        shutdown_app()
