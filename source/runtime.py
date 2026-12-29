"""Application runtime: owns worker threads and supports a full soft restart.

``reload()`` behaves like launching the app from scratch — code is re-imported
from disk, both workers are stopped and restarted, and the UI is rebuilt — but
the already-loaded Llama instances are preserved, so the GGUF models are never
loaded twice.
"""
import importlib
import logging
import sys
import threading
import tkinter as tk

from .core.ai_engine import stream_ai_coding
from .core.ai_typing_sound import AITypingSound
from .core.llm_engine import close_active_stream
from .core.lounge_worker import independent_lounge_chatter
from .core.memory import StudioMemory
from .environment.fake_env import VirtualWeather
from .integrations.browser_lookup import BrowserLookup
from .integrations.discord_bridge import DiscordBridge
from .integrations.github_bridge import GitHubBridge
from .integrations.obs_bridge import OBSBridge
from .integrations.stream_chat import StreamChatReader
from .integrations.vision_bridge import VisionBridge
from .integrations.voice_bridge import VoiceBridge
from .integrations.vtuber_bridge import VTubeStudioBridge
from .integrations.x_bridge import XBridge
from .shared.virtual_clock import VirtualClock
from .ui.studio_ui import AICodingASMRStudio

logger = logging.getLogger(__name__)

# Reloaded in dependency order: every application module under source/ except
# source.runtime itself, which is deliberately excluded — it owns the live
# restart logic and reloading it mid-call would replace the class of the
# running instance.
MODULE_ORDER = (
    "source.config",
    "source.shared.audio_player",
    "source.shared.virtual_clock",
    "source.core.delay",
    "source.environment.fake_env",
    "source.integrations.mcp_bridge",
    "source.integrations.mcp_context7",
    "source.integrations.browser_lookup",
    "source.integrations.account_manager",
    "source.integrations.vtuber_bridge",
    "source.integrations.stream_chat",
    "source.integrations.x_bridge",
    "source.integrations.github_bridge",
    "source.integrations.discord_bridge",
    "source.integrations.voice_bridge",
    "source.integrations.vision_bridge",
    "source.integrations.obs_bridge",
    "source.ui.theme",
    "source.ui.animator",
    "source.ui.tab_bar",
    "source.ui.sidebar",
    "source.ui.editor_pane",
    "source.ui.browser_pane",
    "source.ui.terminal_pane",
    "source.ui.messenger_pane",
    "source.ui.keycap_bar",
    "source.ui.accounts_dialog",
    "source.ui.studio_ui",
    "source.core.ai_typing_sound",
    "source.core.memory",
    "source.core.llm_engine",
    "source.core.lounge_worker",
    "source.core.sprint_agents",
    "source.core.fake_gh_cli",
    "source.core.terminal_simulator",
    "source.core.ai_engine",
)

_active_runtime: AppRuntime | None = None  # noqa: F821 - forward reference defined below
_runtime_registry_lock = threading.Lock()


class AppRuntime:
    """Owns both workers, the Tk root, and the application shutdown signal."""

    def __init__(
        self,
        studio: AICodingASMRStudio,
        fake_clock: VirtualClock,
        weather: VirtualWeather,
        sfx: AITypingSound,
        vtuber: VTubeStudioBridge,
        root: tk.Tk,
        stream_chat: StreamChatReader | None = None,
        x_bridge: XBridge | None = None,
        github_bridge: GitHubBridge | None = None,
        discord_bridge: DiscordBridge | None = None,
        memory: StudioMemory | None = None,
        voice_bridge: VoiceBridge | None = None,
        vision_bridge: VisionBridge | None = None,
        obs_bridge: OBSBridge | None = None,
        browser_lookup: BrowserLookup | None = None,
    ) -> None:
        self.studio = studio
        self.fake_clock = fake_clock
        self.weather = weather
        self.sfx = sfx
        self.vtuber = vtuber
        self.root = root
        self.stream_chat = stream_chat
        self.x_bridge = x_bridge
        self.github_bridge = github_bridge
        self.discord_bridge = discord_bridge
        self.memory = memory
        self.voice_bridge = voice_bridge
        self.vision_bridge = vision_bridge
        self.obs_bridge = obs_bridge
        self.browser_lookup = browser_lookup

        self.shutdown_event = threading.Event()
        self.coding_stop = threading.Event()
        self.lounge_stop = threading.Event()
        self.coding_thread: threading.Thread | None = None
        self.lounge_thread: threading.Thread | None = None
        self._state_lock = threading.Lock()
        self._reload_lock = threading.Lock()

    def start(self) -> None:
        """Start both workers and any configured external integrations."""
        for integration in (
            self.stream_chat,
            self.x_bridge,
            self.github_bridge,
            self.discord_bridge,
            self.memory,
            self.voice_bridge,
            self.vision_bridge,
            self.obs_bridge,
        ):
            if integration is not None:
                try:
                    integration.start()
                except Exception:  # one bridge must not prevent others from starting
                    logger.exception("[runtime] failed to start %s; continuing with remaining integrations", type(integration).__name__)
        with self._state_lock:
            self._start_coding_locked()
            self._start_lounge_locked()

    def _start_coding_locked(self) -> None:
        self.coding_stop = threading.Event()
        self.coding_thread = threading.Thread(
            target=stream_ai_coding,
            args=(
                self.studio,
                self.fake_clock,
                self.sfx,
                self.vtuber,
                self.coding_stop,
                self.x_bridge,
                self.github_bridge,
                self.discord_bridge,
                self.obs_bridge,
                self.memory,
                self.browser_lookup,
            ),
            daemon=True,
            name="coding-worker",
        )
        self.coding_thread.start()

    def _start_lounge_locked(self) -> None:
        self.lounge_stop = threading.Event()
        self.lounge_thread = threading.Thread(
            target=independent_lounge_chatter,
            args=(
                self.studio,
                self.lounge_stop,
                self.stream_chat,
                self.weather,
                self.vtuber,
                self.fake_clock,
                self.x_bridge,
                self.github_bridge,
                self.discord_bridge,
                self.voice_bridge,
                self.vision_bridge,
                self.memory,
            ),
            daemon=True,
            name="lounge-worker",
        )
        self.lounge_thread.start()

    def _stop_workers(self) -> bool:
        self.coding_stop.set()
        self.lounge_stop.set()
        close_active_stream()
        for thread in (self.coding_thread, self.lounge_thread):
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout=10.0)
        return all(
            t is None or not t.is_alive()
            for t in (self.coding_thread, self.lounge_thread)
        )

    def _reload_code(self) -> bool:
        """Re-import changed source files while keeping the loaded models."""
        # The Llama instances live in llm_engine (ai_engine only re-exports its
        # functions); reloading llm_engine resets its globals to None, so save
        # them first and restore them into the reloaded module below.
        llm = sys.modules.get("source.core.llm_engine")
        saved_models = (
            (getattr(llm, "code_llm", None), getattr(llm, "chat_llm", None))
            if llm is not None
            else None
        )

        try:
            for name in MODULE_ORDER:
                module = sys.modules.get(name)
                if module is not None:
                    importlib.reload(module)
        except Exception as e:  # noqa: BLE001 - reload runs freshly edited code; any failure keeps the running app alive
            self.studio.push_term_line(
                f"[runtime] code reload failed ({e}); keeping previously loaded code.\n", "out"
            )
            return False

        engine = sys.modules.get("source.core.ai_engine")
        if engine is None:
            self.studio.push_term_line("[runtime] ai_engine missing; reload aborted.\n", "out")
            return False
        llm = sys.modules.get("source.core.llm_engine")
        if llm is not None and saved_models is not None:
            # Module-global models were reset to None by the reload — restore them.
            saved_code_llm, saved_chat_llm = saved_models
            llm.__dict__["code_llm"] = saved_code_llm
            llm.__dict__["chat_llm"] = saved_chat_llm

        # runtime imported these functions once; rebind to the fresh versions.
        globals()["stream_ai_coding"] = engine.stream_ai_coding
        globals()["independent_lounge_chatter"] = engine.independent_lounge_chatter
        globals()["close_active_stream"] = engine.close_active_stream
        return True

    def _rebuild_ui(self) -> bool:
        """Recreate the whole IDE from the freshly reloaded class."""
        ui_module = sys.modules.get("source.ui.studio_ui")
        if ui_module is None:
            return False

        old_studio = self.studio
        if hasattr(old_studio, "dispose"):
            old_studio.dispose()
        for widget in self.root.winfo_children():
            widget.destroy()

        clock_module = sys.modules.get("source.shared.virtual_clock")
        clock_cls = clock_module.VirtualClock if clock_module is not None else type(self.fake_clock)
        self.fake_clock = clock_cls(start_hour=1, start_minute=15)
        self.studio = ui_module.AICodingASMRStudio(
            self.root, self.fake_clock, self.weather
        )
        return True

    def reload(self) -> bool:
        """Full soft restart: fresh code + fresh UI + fresh workers, same models."""
        if threading.current_thread() is not threading.main_thread():
            self.root.after(0, self.reload)
            return True
        if self.shutdown_event.is_set():
            return False

        with self._reload_lock:
            with self._state_lock:
                if self.shutdown_event.is_set():
                    return False

            if not self._stop_workers():
                self.studio.push_term_line(
                    "[runtime] workers did not stop in time; reload skipped.\n", "out"
                )
                return False

            self._reload_code()
            try:
                self._rebuild_ui()
            except Exception as e:  # noqa: BLE001 - UI rebuild after reload must not crash the app
                self.studio.push_term_line(
                    f"[runtime] UI rebuild failed ({e}); continuing with available widgets.\n", "out"
                )
            self.studio.push_term_line(
                "[runtime] Reloaded from disk — models kept in memory.\n", "out"
            )

            with self._state_lock:
                if self.shutdown_event.is_set():
                    return False
                self._start_coding_locked()
                self._start_lounge_locked()
        return True

    def shutdown(self) -> None:
        """Signal all workers and integrations to stop and cancel active generation."""
        self.shutdown_event.set()
        self.coding_stop.set()
        self.lounge_stop.set()
        for integration in (
            self.stream_chat,
            self.x_bridge,
            self.github_bridge,
            self.discord_bridge,
            self.voice_bridge,
            self.vision_bridge,
            self.obs_bridge,
            self.memory,
        ):
            if integration is not None:
                integration.stop()
        close_active_stream()


def set_runtime(runtime: AppRuntime) -> None:
    """Register the active runtime so ``reload_app()`` can be called anywhere."""
    global _active_runtime
    with _runtime_registry_lock:
        _active_runtime = runtime


def get_runtime() -> AppRuntime | None:
    with _runtime_registry_lock:
        return _active_runtime


def reload_app() -> bool:
    """Public reload entry point: full soft restart, models loaded only once."""
    runtime = get_runtime()
    return runtime.reload() if runtime is not None else False
