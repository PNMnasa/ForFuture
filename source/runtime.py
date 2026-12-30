"""Application runtime: owns worker threads and supports a full soft restart.

``reload()`` re-imports every application module from disk, stops/joins both
workers and restarts integration threads, and rebuilds the UI. The already-loaded
Llama instances (and hardware/shared singleton objects) are preserved, so GGUF
models and audio devices are not reopened.
"""
from __future__ import annotations

import importlib
import logging
import sys
import threading
import tkinter as tk
from typing import TYPE_CHECKING, Any

from .integrations.account_manager import AccountManager

if TYPE_CHECKING:
    from .core.ai_typing_sound import AITypingSound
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


def stream_ai_coding(*args: Any, **kwargs: Any) -> None:
    """Lazy proxy so importing runtime does not require llama_cpp or audio deps."""
    from .core.ai_engine import stream_ai_coding as run_stream_ai_coding

    run_stream_ai_coding(*args, **kwargs)


def independent_lounge_chatter(*args: Any, **kwargs: Any) -> None:
    """Lazy proxy so importing runtime does not require llama_cpp or audio deps."""
    from .core.lounge_worker import independent_lounge_chatter as run_lounge_chatter

    run_lounge_chatter(*args, **kwargs)


def close_active_stream() -> None:
    """Cancel any active stream without importing the heavy LLM stack on shutdown."""
    engine = sys.modules.get("source.core.ai_engine")
    if engine is None:
        llm = sys.modules.get("source.core.llm_engine")
        if llm is None:
            return
        close_stream = getattr(llm, "close_active_stream", None)
    else:
        close_stream = getattr(engine, "close_active_stream", None)
    if callable(close_stream):
        close_stream()

# Reloaded in dependency order: every application module under source/ except
# source.runtime itself, which is deliberately excluded — it owns the live
# restart logic and reloading it mid-call would replace the class of the
# running instance.
MODULE_ORDER = (
    "source.config",
    "source.logging_setup",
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

_active_runtime: AppRuntime | None = None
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
        account_manager: AccountManager | None = None,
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
        self.account_manager = account_manager if account_manager is not None else AccountManager()

        # Share the single OAuth session manager with every bridge that supports it.
        for bridge in (self.stream_chat, self.x_bridge, self.github_bridge):
            if bridge is not None and getattr(bridge, "account_manager", None) is None:
                bridge.account_manager = self.account_manager

        self.shutdown_event = threading.Event()
        self.coding_stop = threading.Event()
        self.lounge_stop = threading.Event()
        self.coding_thread: threading.Thread | None = None
        self.lounge_thread: threading.Thread | None = None
        self._state_lock = threading.Lock()
        self._reload_lock = threading.Lock()

    def _start_integrations(self) -> None:
        integrations: tuple[object | None, ...] = (
            self.vtuber,
            self.stream_chat,
            self.x_bridge,
            self.github_bridge,
            self.discord_bridge,
            self.memory,
            self.voice_bridge,
            self.vision_bridge,
            self.obs_bridge,
        )
        for integration in integrations:
            if integration is None:
                continue
            start = getattr(integration, "start", None)
            if not callable(start):
                continue
            try:
                start()
            except Exception:  # one bridge must not prevent others from starting
                logger.exception(
                    "[runtime] failed to start %s; continuing with remaining integrations",
                    type(integration).__name__,
                )

    def _stop_integrations(self) -> None:
        integrations: tuple[object | None, ...] = (
            self.stream_chat,
            self.x_bridge,
            self.github_bridge,
            self.discord_bridge,
            self.voice_bridge,
            self.vision_bridge,
            self.obs_bridge,
            self.vtuber,
            self.memory,
        )
        for integration in integrations:
            if integration is None:
                continue
            stop = getattr(integration, "stop", None)
            if not callable(stop):
                continue
            try:
                stop()
            except Exception:  # one bridge must not prevent others from stopping
                logger.exception(
                    "[runtime] failed to stop %s; continuing shutdown",
                    type(integration).__name__,
                )

    def refresh_integrations(self) -> None:
        """Restart OAuth-aware bridge threads after an account connects/disconnects."""
        if self.shutdown_event.is_set():
            return
        integrations: tuple[object | None, ...] = (
            self.stream_chat,
            self.x_bridge,
            self.github_bridge,
        )
        for integration in integrations:
            if integration is None:
                continue
            stop = getattr(integration, "stop", None)
            start = getattr(integration, "start", None)
            try:
                if callable(stop):
                    stop()
                if callable(start) and not self.shutdown_event.is_set():
                    start()
            except Exception:  # account changes must never crash the runtime
                logger.exception(
                    "[runtime] failed to refresh %s after account change",
                    type(integration).__name__,
                )

    def start(self) -> None:
        """Start both workers and any configured external integrations."""
        logger.info("[runtime] starting integrations and workers")
        self._start_integrations()
        with self._state_lock:
            self._start_coding_locked()
            self._start_lounge_locked()
        logger.info("[runtime] startup complete")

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
        """Re-import every MODULE_ORDER module while keeping the loaded models."""
        # The Llama instances live in llm_engine (ai_engine only re-exports its
        # functions); reloading llm_engine resets its globals to None, so save
        # them first and restore them into the reloaded module even on failure.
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
                else:
                    # Lazy modules that were never imported yet still need to load fresh.
                    importlib.import_module(name)

            engine = sys.modules.get("source.core.ai_engine")
            if engine is None:
                raise RuntimeError("source.core.ai_engine missing after reload")

            # runtime imported these functions once; rebind to the fresh versions.
            globals()["stream_ai_coding"] = engine.stream_ai_coding
            globals()["independent_lounge_chatter"] = engine.independent_lounge_chatter
            globals()["close_active_stream"] = engine.close_active_stream
            return True
        except Exception as e:
            logger.exception("[runtime] code reload failed; keeping the running app alive")
            self.studio.push_term_line(
                f"[runtime] code reload failed ({e}); restored models and kept current UI/workers.\n",
                "out",
            )
            return False
        finally:
            llm = sys.modules.get("source.core.llm_engine")
            if llm is not None and saved_models is not None:
                # Module-global models were reset to None by the reload — restore them.
                saved_code_llm, saved_chat_llm = saved_models
                llm.__dict__["code_llm"] = saved_code_llm
                llm.__dict__["chat_llm"] = saved_chat_llm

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
        new_studio_cls = ui_module.AICodingASMRStudio
        previous_studio_cls = type(old_studio)
        try:
            self.studio = new_studio_cls(self.root, self.fake_clock, self.weather)
            return True
        except Exception:
            logger.exception("[runtime] failed to rebuild the studio UI after reload; trying previous UI class")
        try:
            self.studio = previous_studio_cls(self.root, self.fake_clock, self.weather)
        except Exception:
            logger.exception("[runtime] previous UI class fallback also failed")
            return False
        return False

    def reload(self) -> bool:
        """Full soft restart: fresh code + fresh UI + fresh workers, same models."""
        if self.shutdown_event.is_set():
            return False
        if threading.current_thread() is not threading.main_thread():
            # Tk widgets may only be touched on the main thread; enqueue a request.
            logger.info("[runtime] reload requested from worker thread; queued for UI thread")
            self.studio.push_reload_request()
            return True

        with self._reload_lock:
            with self._state_lock:
                if self.shutdown_event.is_set():
                    return False

            logger.info("[runtime] soft reload starting")
            if not self._stop_workers():
                logger.warning("[runtime] workers did not stop in time; reload skipped")
                self.studio.push_term_line(
                    "[runtime] workers did not stop in time; reload skipped.\n", "out"
                )
                return False

            self._stop_integrations()
            if not self._reload_code():
                if not self.shutdown_event.is_set():
                    self._start_integrations()
                    with self._state_lock:
                        if not self.shutdown_event.is_set():
                            self._start_coding_locked()
                            self._start_lounge_locked()
                return False

            rebuild_ok = self._rebuild_ui()
            if rebuild_ok:
                logger.info("[runtime] soft reload complete; models kept in memory")
                self.studio.push_term_line(
                    "[runtime] Reloaded from disk — models kept in memory.\n", "out"
                )
            else:
                logger.error("[runtime] UI rebuild failed; restarting workers on the available studio")

            if self.shutdown_event.is_set():
                return False
            self._start_integrations()
            with self._state_lock:
                if self.shutdown_event.is_set():
                    return False
                self._start_coding_locked()
                self._start_lounge_locked()
            return rebuild_ok

    def shutdown(self) -> None:
        """Stop workers and integrations and cancel active generation."""
        logger.info("[runtime] shutdown requested")
        self.shutdown_event.set()
        self._stop_workers()
        self._stop_integrations()
        close_active_stream()
        logger.info("[runtime] shutdown complete")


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
