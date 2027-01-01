# pyright: reportImportCycles=false
"""Application runtime: owns worker threads and supports a full soft restart.

``reload()`` re-imports every application module from disk, stops/joins both
workers and restarts integration threads, and rebuilds the UI. The already-loaded
Llama instances (and hardware/shared singleton objects) are preserved, so GGUF
models and audio devices are not reopened.
"""

import ast
import importlib
import logging
import sys
import threading
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import Protocol, cast
lazy from collections.abc import Sequence

from .context import Bridges, Integration, Services, WorkerContext
lazy from .client.ui.studio_ui import AICodingASMRStudio
lazy from .environment.fake_env import VirtualWeather
lazy from .shared.virtual_clock import VirtualClock

logger = logging.getLogger(__name__)


class UiWidget(Protocol):
    """Anything the runtime may tear down while rebuilding the UI."""

    def destroy(self) -> None: ...  # noqa: D102 - one-line protocol stub


class UiRoot(Protocol):
    """Minimal surface of the Tk root that the runtime touches.

    The tkinter seam: the runtime stays tkinter-free so the UI layer (the only
    place tkinter may be imported, enforced by the script_audit invariants
    check) can be replaced later without touching worker/reload logic.
    """

    def winfo_children(self) -> Sequence[UiWidget]: ...  # noqa: D102 - one-line protocol stub


class _StudioFactory(Protocol):
    """Constructor view of the studio UI class, typed against the UiRoot seam.

    The real ``AICodingASMRStudio.__init__`` requires the Tk root; this protocol
    lets the runtime rebuild the UI without importing tkinter.
    """

    def __call__(
        self,
        root: UiRoot,
        clock: VirtualClock,
        weather: VirtualWeather,
    ) -> AICodingASMRStudio: ...


def stream_ai_coding(ctx: WorkerContext) -> None:
    """Lazy proxy so importing runtime does not require llama_cpp or audio deps."""
    from .core.ai_engine import stream_ai_coding as run_stream_ai_coding  # noqa: PLC0415 - intentional lazy/local import so optional bridges stay loadable

    run_stream_ai_coding(ctx)


def independent_lounge_chatter(ctx: WorkerContext) -> None:
    """Lazy proxy so importing runtime does not require llama_cpp or audio deps."""
    from .core.lounge_worker import independent_lounge_chatter as run_lounge_chatter  # noqa: PLC0415 - intentional lazy/local import so optional bridges stay loadable

    run_lounge_chatter(ctx)


def close_active_stream() -> None:
    """Cancel any active stream without importing the heavy LLM stack on shutdown."""
    engine = sys.modules.get("dova.core.ai_engine")
    if engine is None:
        llm = sys.modules.get("dova.core.llm_engine")
        if llm is None:
            return
        close_stream = getattr(llm, "close_active_stream", None)
    else:
        close_stream = getattr(engine, "close_active_stream", None)
    if callable(close_stream):
        close_stream()


_PACKAGE_ROOT = Path(__file__).resolve().parent
_PACKAGE_NAME = "dova"
# dova.runtime is deliberately excluded from reloading: it owns the live restart
# logic and reloading it mid-call would replace the class of the running instance.
_RELOAD_EXCLUDED = frozenset({f"{_PACKAGE_NAME}.runtime"})


def _discover_modules() -> dict[str, Path]:
    """Map every reloadable ``dova.*`` module name to its file."""
    modules: dict[str, Path] = {}
    for path in sorted(_PACKAGE_ROOT.rglob("*.py")):
        if path.name == "__init__.py" or "__pycache__" in path.parts:
            continue
        relative = path.relative_to(_PACKAGE_ROOT).with_suffix("")
        name = ".".join((_PACKAGE_NAME, *relative.parts))
        if name not in _RELOAD_EXCLUDED:
            modules[name] = path
    return modules


def _top_level_imports(tree: ast.Module) -> list[ast.Import | ast.ImportFrom]:
    """Import statements that run at import time (skips function/method bodies)."""
    found: list[ast.Import | ast.ImportFrom] = []
    pending: list[ast.stmt] = list(tree.body)
    while pending:
        node = pending.pop()
        if isinstance(node, ast.Import | ast.ImportFrom):
            found.append(node)
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            continue
        else:
            pending.extend(
                child for child in ast.iter_child_nodes(node) if isinstance(child, ast.stmt)
            )
    return found


def module_dependencies() -> dict[str, set[str]]:
    """Import-time dependencies between reloadable modules, derived from the package tree.

    Only imports executed at module import time count, so lazy imports inside
    functions (e.g. ``studio_ui`` reaching back into ``runtime``) never form cycles.
    """
    modules = _discover_modules()
    graph: dict[str, set[str]] = {name: set() for name in modules}
    for name, path in modules.items():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        package_parts = name.split(".")[:-1]
        for node in _top_level_imports(tree):
            candidates: list[str] = []
            if isinstance(node, ast.Import):
                candidates.extend(alias.name for alias in node.names)
            else:
                if node.level:
                    base_parts = package_parts[: len(package_parts) - (node.level - 1)]
                    base = ".".join(
                        [*base_parts, node.module] if node.module else base_parts,
                    )
                else:
                    base = node.module or ""
                candidates.append(base)
                candidates.extend(f"{base}.{alias.name}" for alias in node.names)
            for candidate in candidates:
                if candidate in modules and candidate != name:
                    graph[name].add(candidate)
    return graph


def discover_module_order() -> tuple[str, ...]:
    """Topologically sort ``dova.*`` modules so dependencies reload first."""
    graph = module_dependencies()
    try:
        return tuple(TopologicalSorter(graph).static_order())
    except CycleError as exc:
        msg = f"circular import-time dependency between modules: {exc.args[1]}"
        raise RuntimeError(msg) from exc


# Computed from the package tree, so adding/renaming/removing a module needs no manual edit.
MODULE_ORDER = discover_module_order()

_active_runtime: AppRuntime | None = None
_runtime_registry_lock = threading.Lock()


class AppRuntime:
    """Owns both workers, the UI root, and the application shutdown signal."""

    def __init__(
        self,
        studio: AICodingASMRStudio,
        fake_clock: VirtualClock,
        root: UiRoot,
        services: Services,
        bridges: Bridges | None = None,
    ) -> None:
        """Initialize the app runtime."""
        self.studio = studio
        self.fake_clock = fake_clock
        self.root = root
        self.services = services
        self.bridges = bridges if bridges is not None else Bridges()

        # Share the single OAuth session manager with every bridge that supports it.
        for bridge in self.bridges.oauth_aware():
            if bridge.account_manager is None:
                bridge.account_manager = self.services.account_manager

        self.shutdown_event = threading.Event()
        self.coding_stop = threading.Event()
        self.lounge_stop = threading.Event()
        self.coding_thread: threading.Thread | None = None
        self.lounge_thread: threading.Thread | None = None
        self._state_lock = threading.Lock()
        self._reload_lock = threading.Lock()

    def _worker_context(self, stop_event: threading.Event) -> WorkerContext:
        """Bundle the current UI/clock/services/bridges for one worker start."""
        return WorkerContext(
            studio=self.studio,
            fake_clock=self.fake_clock,
            stop_event=stop_event,
            services=self.services,
            bridges=self.bridges,
        )

    def _startup_order(self) -> tuple[Integration, ...]:
        """VTube Studio first, then feed bridges, with local memory before voice/vision/OBS."""
        bridges = self.bridges
        ordered: list[Integration | None] = [
            self.services.vtuber,
            bridges.stream_chat,
            bridges.x_bridge,
            bridges.github_bridge,
            bridges.discord_bridge,
            self.services.memory,
            bridges.voice_bridge,
            bridges.vision_bridge,
            bridges.obs_bridge,
        ]
        return tuple(item for item in ordered if item is not None)

    def _shutdown_order(self) -> tuple[Integration, ...]:
        """Stop feed bridges first; VTube Studio and memory last so they can flush."""
        bridges = self.bridges
        ordered: list[Integration | None] = [
            bridges.stream_chat,
            bridges.x_bridge,
            bridges.github_bridge,
            bridges.discord_bridge,
            bridges.voice_bridge,
            bridges.vision_bridge,
            bridges.obs_bridge,
            self.services.vtuber,
            self.services.memory,
        ]
        return tuple(item for item in ordered if item is not None)

    def _start_integrations(self) -> None:
        for integration in self._startup_order():
            try:
                integration.start()
            except Exception:  # one bridge must not prevent others from starting
                logger.exception(
                    "[runtime] failed to start %s; continuing with remaining integrations",
                    type(integration).__name__,
                )

    def _stop_integrations(self) -> None:
        for integration in self._shutdown_order():
            try:
                integration.stop()
            except Exception:  # one bridge must not prevent others from stopping
                logger.exception(
                    "[runtime] failed to stop %s; continuing shutdown",
                    type(integration).__name__,
                )

    def refresh_integrations(self) -> None:
        """Restart OAuth-aware bridge threads after an account connects/disconnects."""
        if self.shutdown_event.is_set():
            return
        for integration in self.bridges.oauth_aware():
            try:
                integration.stop()
                if not self.shutdown_event.is_set():
                    integration.start()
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
            args=(self._worker_context(self.coding_stop),),
            daemon=True,
            name="coding-worker",
        )
        self.coding_thread.start()

    def _start_lounge_locked(self) -> None:
        self.lounge_stop = threading.Event()
        self.lounge_thread = threading.Thread(
            target=independent_lounge_chatter,
            args=(self._worker_context(self.lounge_stop),),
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
        return all(t is None or not t.is_alive() for t in (self.coding_thread, self.lounge_thread))

    def _reload_code(self) -> bool:
        """Re-import discovered modules dependency-first while keeping loaded models."""
        # The Llama instances live in llm_engine (ai_engine only re-exports its
        # functions); reloading llm_engine resets its globals to None, so save
        # them first and restore them into the reloaded module even on failure.
        llm = sys.modules.get("dova.core.llm_engine")
        saved_models = (
            (getattr(llm, "code_llm", None), getattr(llm, "chat_llm", None))
            if llm is not None
            else None
        )

        try:
            for name in discover_module_order():
                module = sys.modules.get(name)
                if module is not None:
                    importlib.reload(module)
                else:
                    # Lazy modules that were never imported yet still need to load fresh.
                    importlib.import_module(name)

            engine = sys.modules.get("dova.core.ai_engine")
            if engine is None:
                msg = "dova.core.ai_engine missing after reload"
                raise RuntimeError(msg)  # noqa: TRY301 - raise inside try is intentional (wrap/re-raise path)

            # runtime imported these functions once; rebind to the fresh versions.
            globals()["stream_ai_coding"] = engine.stream_ai_coding
            globals()["independent_lounge_chatter"] = engine.independent_lounge_chatter
            globals()["close_active_stream"] = engine.close_active_stream
            return True  # noqa: TRY300 - return inside try is intentional; else-clause split would reduce clarity
        except Exception as e:
            logger.exception(
                "[runtime] code reload failed; keeping the running app alive",
            )
            self.studio.push_term_line(
                f"[runtime] code reload failed ({e}); restored models "
                "and kept current UI/workers.\n",
                "out",
            )
            return False
        finally:
            llm = sys.modules.get("dova.core.llm_engine")
            if llm is not None and saved_models is not None:
                # Module-global models were reset to None by the reload - restore them.
                saved_code_llm, saved_chat_llm = saved_models
                llm.__dict__["code_llm"] = saved_code_llm
                llm.__dict__["chat_llm"] = saved_chat_llm

    def _rebuild_ui(self) -> bool:
        """Recreate the whole IDE from the freshly reloaded class."""
        ui_module = sys.modules.get("dova.client.ui.studio_ui")
        if ui_module is None:
            return False

        old_studio = self.studio
        if hasattr(old_studio, "dispose"):
            old_studio.dispose()
        for widget in self.root.winfo_children():
            widget.destroy()

        clock_module = sys.modules.get("dova.shared.virtual_clock")
        clock_cls = (
            cast("type[VirtualClock]", clock_module.VirtualClock)
            if clock_module is not None
            else type(self.fake_clock)
        )
        self.fake_clock = clock_cls(start_hour=1, start_minute=15)
        # The studio UI requires the real Tk root; the runtime only guarantees
        # the minimal UiRoot seam, so both classes are invoked through a factory
        # view instead of importing tkinter here.
        new_studio_cls = cast("type[AICodingASMRStudio]", ui_module.AICodingASMRStudio)
        previous_studio_cls = type(old_studio)
        studio_factory = cast("_StudioFactory", new_studio_cls)
        previous_factory = cast("_StudioFactory", previous_studio_cls)
        try:
            self.studio = studio_factory(
                self.root,
                self.fake_clock,
                self.services.weather,
            )
            return True  # noqa: TRY300 - return inside try is intentional; else-clause split would reduce clarity
        except Exception:
            logger.exception(
                "[runtime] failed to rebuild the studio UI after reload; trying previous UI class",
            )
        try:
            self.studio = previous_factory(
                self.root,
                self.fake_clock,
                self.services.weather,
            )
        except Exception:
            logger.exception("[runtime] previous UI class fallback also failed")
            return False
        return False

    def reload(self) -> bool:  # noqa: C901, PLR0911 - complexity kept to avoid a risky refactor of streaming logic; branch structure kept to avoid a risky refactor
        """Full soft restart: fresh code + fresh UI + fresh workers, same models."""
        if self.shutdown_event.is_set():
            return False
        if threading.current_thread() is not threading.main_thread():
            # Tk widgets may only be touched on the main thread; enqueue a request.
            logger.info(
                "[runtime] reload requested from worker thread; queued for UI thread",
            )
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
                    "[runtime] workers did not stop in time; reload skipped.\n",
                    "out",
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
                    "[runtime] Reloaded from disk - models kept in memory.\n",
                    "out",
                )
            else:
                logger.error(
                    "[runtime] UI rebuild failed; restarting workers on the available studio",
                )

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
    global _active_runtime  # noqa: PLW0603 - intentional module-level state in llm_engine/runtime
    with _runtime_registry_lock:
        _active_runtime = runtime


def get_runtime() -> AppRuntime | None:
    """Get runtime."""
    with _runtime_registry_lock:
        return _active_runtime


def reload_app() -> bool:
    """Public reload entry point: full soft restart, models loaded only once."""
    runtime = get_runtime()
    return runtime.reload() if runtime is not None else False
