# pyright: reportPrivateUsage=false
import ast
import importlib
import logging
import os
import sys
import threading
import types
from typing import TYPE_CHECKING, cast
lazy from pathlib import Path

import pytest

from dova import runtime
from dova.context import Bridges, Services, WorkerContext
from dova.runtime import AppRuntime, UiRoot, UiWidget
lazy from dova.client.ui.studio_ui import AICodingASMRStudio
lazy from dova.core import llm_engine
lazy from dova.core.ai_typing_sound import AITypingSound
lazy from dova.core.memory import StudioMemory
lazy from dova.environment.fake_env import VirtualWeather
lazy from dova.integrations.discord_bridge import DiscordBridge
lazy from dova.integrations.github_bridge import GitHubBridge
lazy from dova.integrations.obs_bridge import OBSBridge
lazy from dova.integrations.stream_chat import StreamChatReader
lazy from dova.integrations.vision_bridge import VisionBridge
lazy from dova.integrations.voice_bridge import VoiceBridge
lazy from dova.integrations.vtuber_bridge import VTubeStudioBridge
lazy from dova.integrations.x_bridge import XBridge
lazy from dova.manager import AccountManager
lazy from dova.shared.virtual_clock import VirtualClock

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence


@pytest.fixture(autouse=True)
def _isolate_runtime_state(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runtime, "_active_runtime", None)
    monkeypatch.setattr(runtime, "stream_ai_coding", runtime.stream_ai_coding)
    monkeypatch.setattr(runtime, "independent_lounge_chatter", runtime.independent_lounge_chatter)
    monkeypatch.setattr(runtime, "close_active_stream", runtime.close_active_stream)


def _module_with(name: str, **attrs: object) -> types.ModuleType:
    module = types.ModuleType(name)
    for attr, value in attrs.items():
        setattr(module, attr, value)
    return module


class _FakeStudio:
    def __init__(
        self,
        root: object = None,
        clock: object = None,
        weather: object = None,
    ) -> None:
        self.root = root
        self.clock = clock
        self.weather = weather
        self.lines: list[str] = []
        self.reload_requests = 0

    def push_term_line(self, text: str, _tag: str = "out") -> None:
        self.lines.append(text)

    def push_reload_request(self) -> None:
        self.reload_requests += 1


class _DisposableStudio(_FakeStudio):
    def __init__(
        self,
        root: object = None,
        clock: object = None,
        weather: object = None,
    ) -> None:
        super().__init__(root, clock, weather)
        self.disposed = 0

    def dispose(self) -> None:
        self.disposed += 1


class _FailableStudio(_FakeStudio):
    fail_next: bool = False

    def __init__(
        self,
        root: object = None,
        clock: object = None,
        weather: object = None,
    ) -> None:
        if _FailableStudio.fail_next:
            msg = "studio construction failed"
            raise RuntimeError(msg)
        super().__init__(root, clock, weather)


class _RaisingStudio:
    def __init__(self, _root: object, _clock: object, _weather: object) -> None:
        msg = "new studio failed"
        raise RuntimeError(msg)


class _NewStudio:
    def __init__(self, root: object, clock: object, weather: object) -> None:
        self.root = root
        self.clock = clock
        self.weather = weather


class _FakeClock:
    def __init__(self, start_hour: int, start_minute: int) -> None:
        self.start_hour = start_hour
        self.start_minute = start_minute


class _FakeWidget:
    def __init__(self) -> None:
        self.destroyed = False

    def destroy(self) -> None:
        self.destroyed = True


class _FakeRoot:
    def __init__(self) -> None:
        self.widgets: list[_FakeWidget] = []

    def winfo_children(self) -> Sequence[UiWidget]:
        return cast("Sequence[UiWidget]", self.widgets)


class _FakeStream:
    def __init__(self, *, closed: bool = False, error: Exception | None = None) -> None:
        self.closed = closed
        self.error = error
        self.close_calls = 0

    def close(self) -> None:
        self.close_calls += 1
        if self.error is not None:
            raise self.error
        self.closed = True


class _IntegrationRecorder:
    def __init__(  # noqa: PLR0913 - recorder mirrors configurable bridge lifecycle
        self,
        name: str,
        events: list[str],
        *,
        fail_start: bool = False,
        fail_stop: bool = False,
        on_start: Callable[[], None] | None = None,
        on_stop: Callable[[], None] | None = None,
    ) -> None:
        self.name = name
        self.events = events
        self.fail_start = fail_start
        self.fail_stop = fail_stop
        self.on_start = on_start
        self.on_stop = on_stop
        self.account_manager: AccountManager | None = None

    def start(self) -> None:
        self.events.append(f"start:{self.name}")
        if self.on_start is not None:
            self.on_start()
        if self.fail_start:
            msg = f"{self.name} start failed"
            raise RuntimeError(msg)

    def stop(self) -> None:
        self.events.append(f"stop:{self.name}")
        if self.on_stop is not None:
            self.on_stop()
        if self.fail_stop:
            msg = f"{self.name} stop failed"
            raise RuntimeError(msg)


class _FakeJoinableThread:
    def __init__(self, *, alive: bool = False, join_clears_alive: bool = False) -> None:
        self.alive = alive
        self.join_clears_alive = join_clears_alive
        self.join_calls: list[float | None] = []

    def join(self, timeout: float | None = None) -> None:
        self.join_calls.append(timeout)
        if self.join_clears_alive:
            self.alive = False

    def is_alive(self) -> bool:
        return self.alive


class _SpawnedThread:
    def __init__(
        self,
        *,
        target: Callable[[WorkerContext], None],
        args: tuple[object, ...],
        daemon: bool,
        name: str,
    ) -> None:
        self.target = target
        self.args = args
        self.daemon = daemon
        self.name = name
        self.started = False

    def start(self) -> None:
        self.started = True


class _SequenceEvent(threading.Event):
    def __init__(self, results: list[bool]) -> None:
        super().__init__()
        self._results = results

    def is_set(self) -> bool:
        if self._results:
            return self._results.pop(0)
        return super().is_set()


class _FakeRuntime:
    def __init__(self, result: bool) -> None:
        self.result = result
        self.reload_calls = 0

    def reload(self) -> bool:
        self.reload_calls += 1
        return self.result


def _make_services(
    *,
    account_manager: object,
    weather: object,
    vtuber: object,
    memory: object | None = None,
) -> Services:
    return Services(
        sfx=cast("AITypingSound", object()),
        weather=cast("VirtualWeather", weather),
        vtuber=cast("VTubeStudioBridge", vtuber),
        account_manager=cast("AccountManager", account_manager),
        memory=cast("StudioMemory", memory) if memory is not None else None,
    )


def _make_runtime(
    studio: _FakeStudio,
    services: Services,
    *,
    bridges: Bridges | None = None,
    root: UiRoot | None = None,
    fake_clock: object | None = None,
) -> AppRuntime:
    clock = fake_clock if fake_clock is not None else _FakeClock(0, 0)
    return AppRuntime(
        studio=cast("AICodingASMRStudio", studio),
        fake_clock=cast("VirtualClock", clock),
        root=root if root is not None else _FakeRoot(),
        services=services,
        bridges=bridges,
    )


def _step(
    events: list[str],
    name: str,
    *,
    result: bool = True,
    on_call: Callable[[], None] | None = None,
) -> Callable[[], bool]:
    def run() -> bool:
        events.append(name)
        if on_call is not None:
            on_call()
        return result

    return run


def _void_step(
    events: list[str],
    name: str,
    *,
    on_call: Callable[[], None] | None = None,
) -> Callable[[], None]:
    def run() -> None:
        events.append(name)
        if on_call is not None:
            on_call()

    return run


def test_lazy_worker_proxies_delegate(monkeypatch: pytest.MonkeyPatch) -> None:
    importlib.import_module("dova.core")
    ctx = cast("WorkerContext", object())
    ai_calls: list[WorkerContext] = []
    lounge_calls: list[WorkerContext] = []

    def fake_ai(context: WorkerContext) -> None:
        ai_calls.append(context)

    def fake_lounge(context: WorkerContext) -> None:
        lounge_calls.append(context)

    monkeypatch.setitem(
        sys.modules,
        "dova.core.ai_engine",
        _module_with("dova.core.ai_engine", stream_ai_coding=fake_ai),
    )
    monkeypatch.setitem(
        sys.modules,
        "dova.core.lounge_worker",
        _module_with("dova.core.lounge_worker", independent_lounge_chatter=fake_lounge),
    )
    runtime.stream_ai_coding(ctx)
    runtime.independent_lounge_chatter(ctx)
    assert ai_calls == [ctx]
    assert lounge_calls == [ctx]


def test_close_active_stream_noop_without_modules(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(sys.modules, "dova.core.ai_engine", raising=False)
    monkeypatch.delitem(sys.modules, "dova.core.llm_engine", raising=False)
    runtime.close_active_stream()


def test_close_active_stream_uses_callable_from_engine_or_llm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def close_ai() -> None:
        calls.append("ai")

    def close_llm() -> None:
        calls.append("llm")

    monkeypatch.setitem(
        sys.modules,
        "dova.core.ai_engine",
        _module_with("dova.core.ai_engine", close_active_stream=close_ai),
    )
    monkeypatch.delitem(sys.modules, "dova.core.llm_engine", raising=False)
    runtime.close_active_stream()
    assert calls == ["ai"]

    monkeypatch.setitem(
        sys.modules,
        "dova.core.ai_engine",
        _module_with("dova.core.ai_engine", close_active_stream=123),
    )
    runtime.close_active_stream()
    assert calls == ["ai"]

    monkeypatch.delitem(sys.modules, "dova.core.ai_engine", raising=False)
    monkeypatch.setitem(
        sys.modules,
        "dova.core.llm_engine",
        _module_with("dova.core.llm_engine", close_active_stream=close_llm),
    )
    runtime.close_active_stream()
    assert calls == ["ai", "llm"]

    monkeypatch.setitem(
        sys.modules,
        "dova.core.llm_engine",
        _module_with("dova.core.llm_engine", close_active_stream="nope"),
    )
    runtime.close_active_stream()
    monkeypatch.setitem(
        sys.modules,
        "dova.core.llm_engine",
        _module_with("dova.core.llm_engine"),
    )
    runtime.close_active_stream()
    assert calls == ["ai", "llm"]


def test_discover_modules_and_top_level_imports() -> None:
    modules = runtime._discover_modules()
    assert "dova.runtime" not in modules
    assert "dova.client.ui.studio_ui" in modules
    assert not any(name.endswith(".__init__") for name in modules)
    assert all(path.suffix == ".py" and path.is_file() for path in modules.values())

    tree = ast.parse(
        "import json\n"
        "from pathlib import Path\n"
        "from . import sibling\n"
        "def runner():\n"
        "    import os\n"
        "class Widget:\n"
        "    import re\n"
        "    handler = lambda: importlib\n",
    )
    found = {ast.unparse(node) for node in runtime._top_level_imports(tree)}
    assert found == {
        "import json",
        "from pathlib import Path",
        "from . import sibling",
        "import re",
    }


def test_module_dependencies_and_order(monkeypatch: pytest.MonkeyPatch) -> None:
    deps = runtime.module_dependencies()
    assert "dova.client.ui.animator" in deps["dova.client.ui.studio_ui"]
    for name, edges in deps.items():
        assert "dova.runtime" not in name
        for dep in edges:
            assert dep in deps
            assert dep != name
    position = {name: index for index, name in enumerate(runtime.MODULE_ORDER)}
    for module, edges in deps.items():
        for dep in edges:
            assert position[dep] < position[module]
    assert runtime.discover_module_order() == runtime.MODULE_ORDER

    monkeypatch.setattr(runtime, "module_dependencies", lambda: {"a": {"b"}, "b": {"a"}})
    with pytest.raises(RuntimeError, match="circular import-time dependency"):
        runtime.discover_module_order()


def test_app_runtime_init_assigns_oauth_account_manager_and_default_bridges() -> None:
    manager = cast("AccountManager", object())
    existing = cast("AccountManager", object())
    events: list[str] = []
    unset_bridge = _IntegrationRecorder("stream", events)
    preset_bridge = _IntegrationRecorder("x", events)
    preset_bridge.account_manager = existing
    bridges = Bridges(
        stream_chat=cast("StreamChatReader", unset_bridge),
        x_bridge=cast("XBridge", preset_bridge),
    )
    runtime_obj = _make_runtime(
        _FakeStudio(),
        _make_services(account_manager=manager, weather=object(), vtuber=object()),
        bridges=bridges,
    )
    assert unset_bridge.account_manager is manager
    assert preset_bridge.account_manager is existing
    assert runtime_obj.bridges is bridges
    assert not runtime_obj.shutdown_event.is_set()
    assert not runtime_obj.coding_stop.is_set()
    assert not runtime_obj.lounge_stop.is_set()
    assert runtime_obj.coding_thread is None
    assert runtime_obj.lounge_thread is None

    default_runtime = _make_runtime(
        _FakeStudio(),
        _make_services(account_manager=manager, weather=object(), vtuber=object()),
    )
    assert default_runtime.bridges == Bridges()
    assert default_runtime.bridges.oauth_aware() == ()


def test_worker_context_bundles_runtime_parts() -> None:
    services = _make_services(account_manager=object(), weather=object(), vtuber=object())
    bridges = Bridges()
    root = _FakeRoot()
    clock = _FakeClock(3, 4)
    runtime_obj = _make_runtime(
        _FakeStudio(),
        services,
        bridges=bridges,
        root=root,
        fake_clock=clock,
    )
    stop = threading.Event()
    ctx = runtime_obj._worker_context(stop)
    assert isinstance(ctx, WorkerContext)
    assert ctx.studio is runtime_obj.studio
    assert ctx.fake_clock is runtime_obj.fake_clock
    assert ctx.stop_event is stop
    assert ctx.services is services
    assert ctx.bridges is bridges


def test_startup_and_shutdown_order_filters_and_orders_integrations() -> None:
    events: list[str] = []
    vtuber = _IntegrationRecorder("vtuber", events)
    stream = _IntegrationRecorder("stream", events)
    x_bridge = _IntegrationRecorder("x", events)
    github = _IntegrationRecorder("github", events)
    discord = _IntegrationRecorder("discord", events)
    memory = _IntegrationRecorder("memory", events)
    voice = _IntegrationRecorder("voice", events)
    vision = _IntegrationRecorder("vision", events)
    obs = _IntegrationRecorder("obs", events)
    services = _make_services(
        account_manager=object(),
        weather=object(),
        vtuber=vtuber,
        memory=memory,
    )
    bridges = Bridges(
        stream_chat=cast("StreamChatReader", stream),
        x_bridge=cast("XBridge", x_bridge),
        github_bridge=cast("GitHubBridge", github),
        discord_bridge=cast("DiscordBridge", discord),
        voice_bridge=cast("VoiceBridge", voice),
        vision_bridge=cast("VisionBridge", vision),
        obs_bridge=cast("OBSBridge", obs),
    )
    runtime_obj = _make_runtime(_FakeStudio(), services, bridges=bridges)
    assert runtime_obj._startup_order() == (
        vtuber,
        stream,
        x_bridge,
        github,
        discord,
        memory,
        voice,
        vision,
        obs,
    )
    assert runtime_obj._shutdown_order() == (
        stream,
        x_bridge,
        github,
        discord,
        voice,
        vision,
        obs,
        vtuber,
        memory,
    )

    minimal_vtuber = _IntegrationRecorder("only", events)
    minimal = _make_runtime(
        _FakeStudio(),
        _make_services(account_manager=object(), weather=object(), vtuber=minimal_vtuber),
    )
    assert minimal._startup_order() == (minimal_vtuber,)
    assert minimal._shutdown_order() == (minimal_vtuber,)


def test_start_and_stop_integrations_continue_after_failure(
    caplog: pytest.LogCaptureFixture,
) -> None:
    events: list[str] = []
    vtuber = _IntegrationRecorder("vtuber", events, fail_start=True, fail_stop=True)
    stream = _IntegrationRecorder("stream", events)
    services = _make_services(account_manager=object(), weather=object(), vtuber=vtuber)
    bridges = Bridges(stream_chat=cast("StreamChatReader", stream))
    runtime_obj = _make_runtime(_FakeStudio(), services, bridges=bridges)
    with caplog.at_level(logging.ERROR, logger="dova.runtime"):
        runtime_obj._start_integrations()
        runtime_obj._stop_integrations()
    assert events == ["start:vtuber", "start:stream", "stop:stream", "stop:vtuber"]
    assert any("failed to start" in record.message for record in caplog.records)
    assert any("failed to stop" in record.message for record in caplog.records)


def test_refresh_integrations_handles_shutdown_and_exceptions(
    caplog: pytest.LogCaptureFixture,
) -> None:
    events: list[str] = []
    services = _make_services(account_manager=object(), weather=object(), vtuber=object())
    runtime_obj = _make_runtime(
        _FakeStudio(),
        services,
        bridges=Bridges(
            stream_chat=cast("StreamChatReader", _IntegrationRecorder("stream", events)),
        ),
    )
    runtime_obj.shutdown_event.set()
    runtime_obj.refresh_integrations()
    assert events == []

    events.clear()
    stream = _IntegrationRecorder("stream", events)
    runtime_obj = _make_runtime(
        _FakeStudio(),
        services,
        bridges=Bridges(stream_chat=cast("StreamChatReader", stream)),
    )

    def request_shutdown() -> None:
        runtime_obj.shutdown_event.set()

    stream.on_stop = request_shutdown
    runtime_obj.refresh_integrations()
    assert events == ["stop:stream"]

    events.clear()
    failing = _IntegrationRecorder("failing", events, fail_start=True)
    healthy = _IntegrationRecorder("healthy", events)
    runtime_obj = _make_runtime(
        _FakeStudio(),
        services,
        bridges=Bridges(
            stream_chat=cast("StreamChatReader", failing),
            x_bridge=cast("XBridge", healthy),
        ),
    )
    with caplog.at_level(logging.ERROR, logger="dova.runtime"):
        runtime_obj.refresh_integrations()
    assert events == ["stop:failing", "start:failing", "stop:healthy", "start:healthy"]
    assert any("failed to refresh" in record.message for record in caplog.records)


def test_start_runs_integrations_then_workers(monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[str] = []
    vtuber = _IntegrationRecorder("vtuber", events)
    runtime_obj = _make_runtime(
        _FakeStudio(),
        _make_services(account_manager=object(), weather=object(), vtuber=vtuber),
    )
    monkeypatch.setattr(runtime_obj, "_start_coding_locked", _void_step(events, "coding"))
    monkeypatch.setattr(runtime_obj, "_start_lounge_locked", _void_step(events, "lounge"))
    runtime_obj.start()
    assert events == ["start:vtuber", "coding", "lounge"]


def test_start_worker_threads_build_contexts_and_reset_stop_events(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created: list[_SpawnedThread] = []

    def make_thread(
        *,
        target: Callable[[WorkerContext], None],
        args: tuple[object, ...],
        daemon: bool,
        name: str,
    ) -> _SpawnedThread:
        thread = _SpawnedThread(target=target, args=args, daemon=daemon, name=name)
        created.append(thread)
        return thread

    def coding_target(_ctx: WorkerContext) -> None:
        pass

    def lounge_target(_ctx: WorkerContext) -> None:
        pass

    monkeypatch.setattr(threading, "Thread", make_thread)
    monkeypatch.setattr(runtime, "stream_ai_coding", coding_target)
    monkeypatch.setattr(runtime, "independent_lounge_chatter", lounge_target)
    services = _make_services(account_manager=object(), weather=object(), vtuber=object())
    bridges = Bridges()
    root = _FakeRoot()
    clock = _FakeClock(2, 30)
    runtime_obj = _make_runtime(
        _FakeStudio(),
        services,
        bridges=bridges,
        root=root,
        fake_clock=clock,
    )
    old_coding_stop = runtime_obj.coding_stop
    old_lounge_stop = runtime_obj.lounge_stop
    old_coding_stop.set()
    old_lounge_stop.set()
    runtime_obj._start_coding_locked()
    runtime_obj._start_lounge_locked()

    assert len(created) == 2
    coding_thread = created[0]
    lounge_thread = created[1]
    assert id(runtime_obj.coding_thread) == id(coding_thread)
    assert id(runtime_obj.lounge_thread) == id(lounge_thread)
    assert coding_thread.started is True
    assert lounge_thread.started is True
    assert coding_thread.daemon is True
    assert lounge_thread.daemon is True
    assert coding_thread.name == "coding-worker"
    assert lounge_thread.name == "lounge-worker"
    assert coding_thread.target is coding_target
    assert lounge_thread.target is lounge_target
    assert runtime_obj.coding_stop is not old_coding_stop
    assert runtime_obj.lounge_stop is not old_lounge_stop
    assert not runtime_obj.coding_stop.is_set()
    assert not runtime_obj.lounge_stop.is_set()
    coding_ctx = cast("WorkerContext", coding_thread.args[0])
    lounge_ctx = cast("WorkerContext", lounge_thread.args[0])
    assert coding_ctx.stop_event is runtime_obj.coding_stop
    assert lounge_ctx.stop_event is runtime_obj.lounge_stop
    assert coding_ctx.studio is runtime_obj.studio
    assert coding_ctx.fake_clock is runtime_obj.fake_clock
    assert coding_ctx.services is services
    assert coding_ctx.bridges is bridges
    assert lounge_ctx.services is services
    assert lounge_ctx.bridges is bridges


def test_stop_workers_sets_events_closes_stream_and_joins(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(runtime, "close_active_stream", lambda: calls.append("close"))
    runtime_obj = _make_runtime(
        _FakeStudio(),
        _make_services(account_manager=object(), weather=object(), vtuber=object()),
    )
    coding = _FakeJoinableThread(alive=True, join_clears_alive=True)
    lounge = _FakeJoinableThread(alive=True, join_clears_alive=True)
    runtime_obj.coding_thread = cast("threading.Thread", coding)
    runtime_obj.lounge_thread = cast("threading.Thread", lounge)
    assert runtime_obj._stop_workers() is True
    assert runtime_obj.coding_stop.is_set()
    assert runtime_obj.lounge_stop.is_set()
    assert calls == ["close"]
    assert coding.join_calls == [10.0]
    assert lounge.join_calls == [10.0]


def test_stop_workers_reports_stuck_thread_and_skips_none_and_current(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(runtime, "close_active_stream", lambda: None)
    runtime_obj = _make_runtime(
        _FakeStudio(),
        _make_services(account_manager=object(), weather=object(), vtuber=object()),
    )
    stuck = _FakeJoinableThread(alive=True)
    runtime_obj.coding_thread = cast("threading.Thread", stuck)
    runtime_obj.lounge_thread = None
    assert runtime_obj._stop_workers() is False
    assert stuck.join_calls == [10.0]

    runtime_obj.coding_thread = threading.current_thread()
    assert runtime_obj._stop_workers() is False


def test_reload_code_success_rebinds_proxies_and_restores_models(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    studio = _FakeStudio()
    runtime_obj = _make_runtime(
        studio,
        _make_services(account_manager=object(), weather=object(), vtuber=object()),
    )
    loaded = _module_with("dova.fake_loaded")
    reloaded: list[types.ModuleType] = []
    imported: list[str] = []
    saved_code = object()
    saved_chat = object()
    llm_module = _module_with(
        "dova.core.llm_engine",
        code_llm=saved_code,
        chat_llm=saved_chat,
    )

    def fake_reload(module: types.ModuleType) -> types.ModuleType:
        reloaded.append(module)
        if module is llm_module:
            module.__dict__["code_llm"] = None
            module.__dict__["chat_llm"] = None
        return module

    def fake_import(name: str) -> types.ModuleType:
        imported.append(name)
        return _module_with(name)

    def new_stream(_ctx: WorkerContext) -> None:
        pass

    def new_lounge(_ctx: WorkerContext) -> None:
        pass

    def new_close() -> None:
        pass

    engine = _module_with(
        "dova.core.ai_engine",
        stream_ai_coding=new_stream,
        independent_lounge_chatter=new_lounge,
        close_active_stream=new_close,
    )
    monkeypatch.setitem(sys.modules, "dova.core.llm_engine", llm_module)
    monkeypatch.setitem(sys.modules, "dova.core.ai_engine", engine)
    monkeypatch.setitem(sys.modules, "dova.fake_loaded", loaded)
    monkeypatch.delitem(sys.modules, "dova.fake_lazy", raising=False)
    monkeypatch.setattr(
        runtime,
        "discover_module_order",
        lambda: ("dova.fake_loaded", "dova.fake_lazy"),
    )
    monkeypatch.setattr(importlib, "reload", fake_reload)
    monkeypatch.setattr(importlib, "import_module", fake_import)
    assert runtime_obj._reload_code() is True
    assert reloaded == [loaded]
    assert imported == ["dova.fake_lazy"]
    assert runtime.stream_ai_coding is new_stream
    assert runtime.independent_lounge_chatter is new_lounge
    assert runtime.close_active_stream is new_close
    assert getattr(llm_module, "code_llm") is saved_code  # noqa: B009 - dynamic module attribute lookup
    assert getattr(llm_module, "chat_llm") is saved_chat  # noqa: B009 - dynamic module attribute lookup
    assert studio.lines == []


def test_reload_code_failure_when_engine_missing_logs_and_restores(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    studio = _FakeStudio()
    runtime_obj = _make_runtime(
        studio,
        _make_services(account_manager=object(), weather=object(), vtuber=object()),
    )
    saved_code = object()
    saved_chat = object()
    llm_module = _module_with(
        "dova.core.llm_engine",
        code_llm=saved_code,
        chat_llm=saved_chat,
    )
    monkeypatch.setitem(sys.modules, "dova.core.llm_engine", llm_module)
    monkeypatch.delitem(sys.modules, "dova.core.ai_engine", raising=False)
    monkeypatch.setattr(runtime, "discover_module_order", lambda: ())
    assert runtime_obj._reload_code() is False
    assert getattr(llm_module, "code_llm") is saved_code  # noqa: B009 - dynamic module attribute lookup
    assert getattr(llm_module, "chat_llm") is saved_chat  # noqa: B009 - dynamic module attribute lookup
    assert any(
        "code reload failed" in line and "missing after reload" in line for line in studio.lines
    )


def test_reload_code_without_llm_module_rebinds_without_restoring(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    studio = _FakeStudio()
    runtime_obj = _make_runtime(
        studio,
        _make_services(account_manager=object(), weather=object(), vtuber=object()),
    )

    def new_stream(_ctx: WorkerContext) -> None:
        pass

    def new_lounge(_ctx: WorkerContext) -> None:
        pass

    def new_close() -> None:
        pass

    engine = _module_with(
        "dova.core.ai_engine",
        stream_ai_coding=new_stream,
        independent_lounge_chatter=new_lounge,
        close_active_stream=new_close,
    )
    monkeypatch.setitem(sys.modules, "dova.core.ai_engine", engine)
    monkeypatch.delitem(sys.modules, "dova.core.llm_engine", raising=False)
    monkeypatch.setattr(runtime, "discover_module_order", lambda: ())
    assert runtime_obj._reload_code() is True
    assert runtime.stream_ai_coding is new_stream
    assert runtime.independent_lounge_chatter is new_lounge
    assert runtime.close_active_stream is new_close
    assert studio.lines == []


def test_rebuild_ui_returns_false_without_ui_module(monkeypatch: pytest.MonkeyPatch) -> None:
    studio = _DisposableStudio()
    root = _FakeRoot()
    widget = _FakeWidget()
    root.widgets.append(widget)
    runtime_obj = _make_runtime(
        studio,
        _make_services(account_manager=object(), weather=object(), vtuber=object()),
        root=root,
    )
    monkeypatch.delitem(sys.modules, "dova.client.ui.studio_ui", raising=False)
    assert runtime_obj._rebuild_ui() is False
    assert studio.disposed == 0
    assert widget.destroyed is False


def test_rebuild_ui_disposes_old_studio_destroys_widgets_and_uses_clock_module(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    studio = _DisposableStudio()
    root = _FakeRoot()
    widgets = [_FakeWidget(), _FakeWidget()]
    root.widgets.extend(widgets)
    weather = object()
    services = _make_services(account_manager=object(), weather=weather, vtuber=object())
    runtime_obj = _make_runtime(
        studio,
        services,
        root=root,
        fake_clock=_FakeClock(0, 0),
    )
    clock_module = _module_with("dova.shared.virtual_clock", VirtualClock=_FakeClock)
    ui_module = _module_with("dova.client.ui.studio_ui", AICodingASMRStudio=_NewStudio)
    monkeypatch.setitem(sys.modules, "dova.shared.virtual_clock", clock_module)
    monkeypatch.setitem(sys.modules, "dova.client.ui.studio_ui", ui_module)
    assert runtime_obj._rebuild_ui() is True
    assert studio.disposed == 1
    assert all(widget.destroyed for widget in widgets)
    rebuilt = cast("_NewStudio", runtime_obj.studio)
    assert rebuilt.root is root
    assert rebuilt.clock is runtime_obj.fake_clock
    assert rebuilt.weather is weather
    assert isinstance(runtime_obj.fake_clock, _FakeClock)
    new_clock = cast("_FakeClock", runtime_obj.fake_clock)
    assert (new_clock.start_hour, new_clock.start_minute) == (1, 15)


def test_rebuild_ui_falls_back_to_previous_studio_class(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    studio = _FakeStudio()
    root = _FakeRoot()
    weather = object()
    services = _make_services(account_manager=object(), weather=weather, vtuber=object())
    runtime_obj = _make_runtime(
        studio,
        services,
        root=root,
        fake_clock=_FakeClock(0, 0),
    )
    ui_module = _module_with("dova.client.ui.studio_ui", AICodingASMRStudio=_RaisingStudio)
    monkeypatch.setitem(sys.modules, "dova.client.ui.studio_ui", ui_module)
    monkeypatch.delitem(sys.modules, "dova.shared.virtual_clock", raising=False)
    with caplog.at_level(logging.ERROR, logger="dova.runtime"):
        assert runtime_obj._rebuild_ui() is False
    assert id(runtime_obj.studio) != id(studio)
    rebuilt = cast("_FakeStudio", runtime_obj.studio)
    assert rebuilt.root is root
    assert rebuilt.clock is runtime_obj.fake_clock
    assert rebuilt.weather is weather
    assert isinstance(runtime_obj.fake_clock, _FakeClock)
    clock_value = cast("_FakeClock", runtime_obj.fake_clock)
    assert (clock_value.start_hour, clock_value.start_minute) == (1, 15)
    assert any("failed to rebuild the studio UI" in record.message for record in caplog.records)


def test_rebuild_ui_returns_false_when_fallback_also_fails(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    studio = _FailableStudio()
    monkeypatch.setattr(_FailableStudio, "fail_next", True)
    root = _FakeRoot()
    services = _make_services(account_manager=object(), weather=object(), vtuber=object())
    runtime_obj = _make_runtime(
        studio,
        services,
        root=root,
        fake_clock=_FakeClock(0, 0),
    )
    ui_module = _module_with("dova.client.ui.studio_ui", AICodingASMRStudio=_RaisingStudio)
    monkeypatch.setitem(sys.modules, "dova.client.ui.studio_ui", ui_module)
    monkeypatch.delitem(sys.modules, "dova.shared.virtual_clock", raising=False)
    with caplog.at_level(logging.ERROR, logger="dova.runtime"):
        assert runtime_obj._rebuild_ui() is False
    assert id(runtime_obj.studio) == id(studio)
    assert any(
        "previous UI class fallback also failed" in record.message for record in caplog.records
    )


def test_reload_returns_false_when_shutdown_event_already_set() -> None:
    studio = _FakeStudio()
    runtime_obj = _make_runtime(
        studio,
        _make_services(account_manager=object(), weather=object(), vtuber=object()),
    )
    runtime_obj.shutdown_event.set()
    assert runtime_obj.reload() is False
    assert studio.reload_requests == 0
    assert studio.lines == []


def test_reload_from_worker_thread_queues_request(monkeypatch: pytest.MonkeyPatch) -> None:
    studio = _FakeStudio()
    runtime_obj = _make_runtime(
        studio,
        _make_services(account_manager=object(), weather=object(), vtuber=object()),
    )
    main = types.SimpleNamespace(name="main")
    worker = types.SimpleNamespace(name="worker")
    monkeypatch.setattr(threading, "main_thread", lambda: main)
    monkeypatch.setattr(threading, "current_thread", lambda: worker)
    assert runtime_obj.reload() is True
    assert studio.reload_requests == 1
    assert studio.lines == []


def test_reload_rechecks_shutdown_under_lock() -> None:
    studio = _FakeStudio()
    runtime_obj = _make_runtime(
        studio,
        _make_services(account_manager=object(), weather=object(), vtuber=object()),
    )
    runtime_obj.shutdown_event = _SequenceEvent([False, True])
    assert runtime_obj.reload() is False
    assert studio.reload_requests == 0
    assert studio.lines == []


def test_reload_skips_when_workers_do_not_stop(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    studio = _FakeStudio()
    runtime_obj = _make_runtime(
        studio,
        _make_services(account_manager=object(), weather=object(), vtuber=object()),
    )
    events: list[str] = []
    monkeypatch.setattr(runtime_obj, "_stop_workers", _step(events, "stop_workers", result=False))
    monkeypatch.setattr(
        runtime_obj,
        "_stop_integrations",
        _void_step(events, "stop_integrations"),
    )
    monkeypatch.setattr(runtime_obj, "_reload_code", _step(events, "reload_code"))
    with caplog.at_level(logging.WARNING, logger="dova.runtime"):
        assert runtime_obj.reload() is False
    assert events == ["stop_workers"]
    assert any("did not stop in time" in line for line in studio.lines)
    assert any("workers did not stop in time" in record.message for record in caplog.records)


def test_reload_failure_skips_restart_when_shutdown_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    studio = _FakeStudio()
    runtime_obj = _make_runtime(
        studio,
        _make_services(account_manager=object(), weather=object(), vtuber=object()),
    )
    events: list[str] = []

    def fail_reload() -> bool:
        events.append("reload_code")
        runtime_obj.shutdown_event.set()
        return False

    monkeypatch.setattr(runtime_obj, "_stop_workers", _step(events, "stop_workers"))
    monkeypatch.setattr(
        runtime_obj,
        "_stop_integrations",
        _void_step(events, "stop_integrations"),
    )
    monkeypatch.setattr(runtime_obj, "_reload_code", fail_reload)
    monkeypatch.setattr(
        runtime_obj,
        "_start_integrations",
        _void_step(events, "start_integrations"),
    )
    monkeypatch.setattr(runtime_obj, "_start_coding_locked", _void_step(events, "start_coding"))
    monkeypatch.setattr(runtime_obj, "_start_lounge_locked", _void_step(events, "start_lounge"))
    assert runtime_obj.reload() is False
    assert events == ["stop_workers", "stop_integrations", "reload_code"]


def test_reload_failure_restarts_integrations_and_workers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    studio = _FakeStudio()
    runtime_obj = _make_runtime(
        studio,
        _make_services(account_manager=object(), weather=object(), vtuber=object()),
    )
    events: list[str] = []
    monkeypatch.setattr(runtime_obj, "_stop_workers", _step(events, "stop_workers"))
    monkeypatch.setattr(
        runtime_obj,
        "_stop_integrations",
        _void_step(events, "stop_integrations"),
    )
    monkeypatch.setattr(runtime_obj, "_reload_code", _step(events, "reload_code", result=False))
    monkeypatch.setattr(
        runtime_obj,
        "_start_integrations",
        _void_step(events, "start_integrations"),
    )
    monkeypatch.setattr(runtime_obj, "_start_coding_locked", _void_step(events, "start_coding"))
    monkeypatch.setattr(runtime_obj, "_start_lounge_locked", _void_step(events, "start_lounge"))
    assert runtime_obj.reload() is False
    assert events == [
        "stop_workers",
        "stop_integrations",
        "reload_code",
        "start_integrations",
        "start_coding",
        "start_lounge",
    ]


def test_reload_failure_skips_worker_restart_when_shutdown_during_integrations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    studio = _FakeStudio()
    runtime_obj = _make_runtime(
        studio,
        _make_services(account_manager=object(), weather=object(), vtuber=object()),
    )
    events: list[str] = []

    def start_integrations() -> None:
        events.append("start_integrations")
        runtime_obj.shutdown_event.set()

    monkeypatch.setattr(runtime_obj, "_stop_workers", _step(events, "stop_workers"))
    monkeypatch.setattr(
        runtime_obj,
        "_stop_integrations",
        _void_step(events, "stop_integrations"),
    )
    monkeypatch.setattr(runtime_obj, "_reload_code", _step(events, "reload_code", result=False))
    monkeypatch.setattr(runtime_obj, "_start_integrations", start_integrations)
    monkeypatch.setattr(runtime_obj, "_start_coding_locked", _void_step(events, "start_coding"))
    monkeypatch.setattr(runtime_obj, "_start_lounge_locked", _void_step(events, "start_lounge"))
    assert runtime_obj.reload() is False
    assert events == ["stop_workers", "stop_integrations", "reload_code", "start_integrations"]


def test_reload_success_rebuilds_ui_starts_workers_and_logs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    studio = _FakeStudio()
    runtime_obj = _make_runtime(
        studio,
        _make_services(account_manager=object(), weather=object(), vtuber=object()),
    )
    events: list[str] = []
    monkeypatch.setattr(runtime_obj, "_stop_workers", _step(events, "stop_workers"))
    monkeypatch.setattr(
        runtime_obj,
        "_stop_integrations",
        _void_step(events, "stop_integrations"),
    )
    monkeypatch.setattr(runtime_obj, "_reload_code", _step(events, "reload_code"))
    monkeypatch.setattr(runtime_obj, "_rebuild_ui", _step(events, "rebuild_ui"))
    monkeypatch.setattr(
        runtime_obj,
        "_start_integrations",
        _void_step(events, "start_integrations"),
    )
    monkeypatch.setattr(runtime_obj, "_start_coding_locked", _void_step(events, "start_coding"))
    monkeypatch.setattr(runtime_obj, "_start_lounge_locked", _void_step(events, "start_lounge"))
    assert runtime_obj.reload() is True
    assert events == [
        "stop_workers",
        "stop_integrations",
        "reload_code",
        "rebuild_ui",
        "start_integrations",
        "start_coding",
        "start_lounge",
    ]
    assert any("Reloaded from disk" in line for line in studio.lines)


def test_reload_skips_restart_when_shutdown_set_after_rebuild(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    studio = _FakeStudio()
    runtime_obj = _make_runtime(
        studio,
        _make_services(account_manager=object(), weather=object(), vtuber=object()),
    )
    events: list[str] = []

    def rebuild() -> bool:
        events.append("rebuild_ui")
        runtime_obj.shutdown_event.set()
        return True

    monkeypatch.setattr(runtime_obj, "_stop_workers", _step(events, "stop_workers"))
    monkeypatch.setattr(
        runtime_obj,
        "_stop_integrations",
        _void_step(events, "stop_integrations"),
    )
    monkeypatch.setattr(runtime_obj, "_reload_code", _step(events, "reload_code"))
    monkeypatch.setattr(runtime_obj, "_rebuild_ui", rebuild)
    monkeypatch.setattr(
        runtime_obj,
        "_start_integrations",
        _void_step(events, "start_integrations"),
    )
    monkeypatch.setattr(runtime_obj, "_start_coding_locked", _void_step(events, "start_coding"))
    monkeypatch.setattr(runtime_obj, "_start_lounge_locked", _void_step(events, "start_lounge"))
    assert runtime_obj.reload() is False
    assert events == ["stop_workers", "stop_integrations", "reload_code", "rebuild_ui"]
    assert any("Reloaded from disk" in line for line in studio.lines)


def test_reload_skips_workers_when_shutdown_set_during_restart(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    studio = _FakeStudio()
    runtime_obj = _make_runtime(
        studio,
        _make_services(account_manager=object(), weather=object(), vtuber=object()),
    )
    events: list[str] = []

    def start_integrations() -> None:
        events.append("start_integrations")
        runtime_obj.shutdown_event.set()

    monkeypatch.setattr(runtime_obj, "_stop_workers", _step(events, "stop_workers"))
    monkeypatch.setattr(
        runtime_obj,
        "_stop_integrations",
        _void_step(events, "stop_integrations"),
    )
    monkeypatch.setattr(runtime_obj, "_reload_code", _step(events, "reload_code"))
    monkeypatch.setattr(runtime_obj, "_rebuild_ui", _step(events, "rebuild_ui"))
    monkeypatch.setattr(runtime_obj, "_start_integrations", start_integrations)
    monkeypatch.setattr(runtime_obj, "_start_coding_locked", _void_step(events, "start_coding"))
    monkeypatch.setattr(runtime_obj, "_start_lounge_locked", _void_step(events, "start_lounge"))
    assert runtime_obj.reload() is False
    assert events == [
        "stop_workers",
        "stop_integrations",
        "reload_code",
        "rebuild_ui",
        "start_integrations",
    ]


def test_reload_survives_ui_rebuild_failure(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    studio = _FakeStudio()
    runtime_obj = _make_runtime(
        studio,
        _make_services(account_manager=object(), weather=object(), vtuber=object()),
    )
    events: list[str] = []
    monkeypatch.setattr(runtime_obj, "_stop_workers", _step(events, "stop_workers"))
    monkeypatch.setattr(
        runtime_obj,
        "_stop_integrations",
        _void_step(events, "stop_integrations"),
    )
    monkeypatch.setattr(runtime_obj, "_reload_code", _step(events, "reload_code"))
    monkeypatch.setattr(runtime_obj, "_rebuild_ui", _step(events, "rebuild_ui", result=False))
    monkeypatch.setattr(
        runtime_obj,
        "_start_integrations",
        _void_step(events, "start_integrations"),
    )
    monkeypatch.setattr(runtime_obj, "_start_coding_locked", _void_step(events, "start_coding"))
    monkeypatch.setattr(runtime_obj, "_start_lounge_locked", _void_step(events, "start_lounge"))
    with caplog.at_level(logging.ERROR, logger="dova.runtime"):
        assert runtime_obj.reload() is False
    assert events == [
        "stop_workers",
        "stop_integrations",
        "reload_code",
        "rebuild_ui",
        "start_integrations",
        "start_coding",
        "start_lounge",
    ]
    assert not any("Reloaded from disk" in line for line in studio.lines)
    assert any("UI rebuild failed" in record.message for record in caplog.records)


def test_shutdown_sets_event_stops_everything_and_logs(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    studio = _FakeStudio()
    runtime_obj = _make_runtime(
        studio,
        _make_services(account_manager=object(), weather=object(), vtuber=object()),
    )
    events: list[str] = []
    monkeypatch.setattr(runtime_obj, "_stop_workers", _void_step(events, "stop_workers"))
    monkeypatch.setattr(
        runtime_obj,
        "_stop_integrations",
        _void_step(events, "stop_integrations"),
    )
    monkeypatch.setattr(
        runtime,
        "close_active_stream",
        lambda: events.append("close_active_stream"),
    )
    with caplog.at_level(logging.INFO, logger="dova.runtime"):
        runtime_obj.shutdown()
    assert runtime_obj.shutdown_event.is_set()
    assert events == ["stop_workers", "stop_integrations", "close_active_stream"]
    assert any("shutdown requested" in record.message for record in caplog.records)
    assert any("shutdown complete" in record.message for record in caplog.records)


def test_runtime_registry_and_reload_app() -> None:
    assert runtime.get_runtime() is None
    assert runtime.reload_app() is False

    fake = _FakeRuntime(True)
    runtime.set_runtime(cast("AppRuntime", fake))
    assert id(runtime.get_runtime()) == id(fake)
    assert runtime.reload_app() is True
    assert fake.reload_calls == 1

    fake.result = False
    assert runtime.reload_app() is False
    assert fake.reload_calls == 2


def test_llm_abort_flag_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("llama_cpp")
    monkeypatch.setattr(llm_engine, "abort_generation_flag", False)
    llm_engine.close_active_stream()
    assert llm_engine.abort_generation_flag is True
    llm_engine.reset_abort_flag()
    assert llm_engine.abort_generation_flag is False


def test_llm_get_chat_lock_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("llama_cpp")
    shared = object()
    monkeypatch.setattr(llm_engine, "code_llm", shared)
    monkeypatch.setattr(llm_engine, "chat_llm", shared)
    assert llm_engine.get_chat_lock() is llm_engine.code_llm_lock
    monkeypatch.setattr(llm_engine, "chat_llm", object())
    assert llm_engine.get_chat_lock() is llm_engine.chat_llm_lock


def test_load_llama_auto_uses_mlock_and_cpu_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("llama_cpp")
    attempts: list[dict[str, object]] = []

    class _FakeLlama:
        def __init__(self, **kwargs: object) -> None:
            attempts.append(kwargs)
            if len(attempts) < 3:
                msg = "out of memory"
                raise RuntimeError(msg)

    monkeypatch.setattr(llm_engine, "Llama", _FakeLlama)
    monkeypatch.setattr(os, "cpu_count", lambda: None)
    monkeypatch.setattr(
        "dova.core.llm_engine.llama_cpp.llama_supports_mlock",
        lambda: True,
    )
    result = llm_engine.load_llama_auto("models/x.gguf", n_ctx=8)
    assert isinstance(result, _FakeLlama)
    assert len(attempts) == 3
    assert attempts[0]["use_mlock"] is True
    assert attempts[0]["n_threads"] == 2
    assert [attempt["n_gpu_layers"] for attempt in attempts] == [-1, -1, 0]
    assert attempts[1]["use_mlock"] is False
    assert attempts[2]["n_gpu_layers"] == 0
    assert attempts[0]["n_batch"] == 512
    assert attempts[0]["verbose"] is False


def test_load_llama_auto_raises_when_all_configs_fail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("llama_cpp")
    attempts: list[dict[str, object]] = []
    errors: list[Exception] = [
        OSError("disk"),
        RuntimeError("runtime"),
        ValueError("value"),
    ]

    class _DeadLlama:
        def __init__(self, **kwargs: object) -> None:
            attempts.append(kwargs)
            raise errors[len(attempts) - 1]

    monkeypatch.setattr(llm_engine, "Llama", _DeadLlama)
    monkeypatch.setattr(os, "cpu_count", lambda: 8)
    monkeypatch.setattr(
        "dova.core.llm_engine.llama_cpp.llama_supports_mlock",
        lambda: False,
    )
    with pytest.raises(RuntimeError, match=r"models/x\.gguf"):
        llm_engine.load_llama_auto("models/x.gguf", n_ctx=8)
    assert len(attempts) == 3
    assert attempts[0]["n_threads"] == 4
    assert attempts[0]["use_mlock"] is False


def test_init_models_auto_missing_code_and_chat_messages(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    pytest.importorskip("llama_cpp")
    code_path = tmp_path / "code.gguf"
    chat_path = tmp_path / "chat.gguf"
    monkeypatch.setattr(llm_engine, "CODE_MODEL_PATH", code_path)
    monkeypatch.setattr(llm_engine, "CHAT_MODEL_PATH", chat_path)
    monkeypatch.setattr(llm_engine, "code_llm", None)
    monkeypatch.setattr(llm_engine, "chat_llm", None)

    studio = _FakeStudio()
    with pytest.raises(FileNotFoundError, match=r"Code Model"):
        llm_engine.init_models_auto(cast("AICodingASMRStudio", studio))
    assert len(studio.lines) == 1
    assert "Code Model" in studio.lines[0]

    with pytest.raises(FileNotFoundError, match=r"Code Model"):
        llm_engine.init_models_auto()

    code_path.write_bytes(b"gguf")
    studio = _FakeStudio()
    with pytest.raises(FileNotFoundError, match=r"Chat Model"):
        llm_engine.init_models_auto(cast("AICodingASMRStudio", studio))
    assert len(studio.lines) == 1
    assert "Chat Model" in studio.lines[0]

    with pytest.raises(FileNotFoundError, match=r"Chat Model"):
        llm_engine.init_models_auto()


def test_init_models_auto_returns_when_both_models_loaded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("llama_cpp")
    monkeypatch.setattr(llm_engine, "code_llm", object())
    monkeypatch.setattr(llm_engine, "chat_llm", object())
    llm_engine.init_models_auto()


def test_init_models_auto_same_path_shares_loaded_model(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    pytest.importorskip("llama_cpp")
    model_path = tmp_path / "shared.gguf"
    model_path.write_bytes(b"gguf")
    monkeypatch.setattr(llm_engine, "CODE_MODEL_PATH", model_path)
    monkeypatch.setattr(llm_engine, "CHAT_MODEL_PATH", model_path)
    monkeypatch.setattr(llm_engine, "code_llm", None)
    monkeypatch.setattr(llm_engine, "chat_llm", None)
    calls: list[tuple[str, int]] = []
    loaded = object()

    def fake_load(model_path_arg: str, n_ctx: int) -> object:
        calls.append((model_path_arg, n_ctx))
        return loaded

    monkeypatch.setattr(llm_engine, "load_llama_auto", fake_load)
    studio = _FakeStudio()
    llm_engine.init_models_auto(cast("AICodingASMRStudio", studio))
    assert calls == [(str(model_path.resolve()), 3072)]
    assert llm_engine.code_llm is loaded
    assert llm_engine.chat_llm is loaded
    assert len(studio.lines) == 2
    assert "Loading code model" in studio.lines[0]
    assert "Models locked in memory" in studio.lines[-1]
    assert not any("Loading chat model" in line for line in studio.lines)


def test_init_models_auto_loads_code_and_chat_with_studio_logs(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    pytest.importorskip("llama_cpp")
    code_path = tmp_path / "code.gguf"
    chat_path = tmp_path / "chat.gguf"
    code_path.write_bytes(b"gguf")
    chat_path.write_bytes(b"gguf")
    monkeypatch.setattr(llm_engine, "CODE_MODEL_PATH", code_path)
    monkeypatch.setattr(llm_engine, "CHAT_MODEL_PATH", chat_path)
    monkeypatch.setattr(llm_engine, "code_llm", None)
    monkeypatch.setattr(llm_engine, "chat_llm", None)
    calls: list[tuple[str, int]] = []
    code_sentinel = object()
    chat_sentinel = object()
    results = [code_sentinel, chat_sentinel]

    def fake_load(model_path_arg: str, n_ctx: int) -> object:
        calls.append((model_path_arg, n_ctx))
        return results[len(calls) - 1]

    monkeypatch.setattr(llm_engine, "load_llama_auto", fake_load)
    studio = _FakeStudio()
    llm_engine.init_models_auto(cast("AICodingASMRStudio", studio))
    assert calls == [(str(code_path.resolve()), 3072), (str(chat_path.resolve()), 512)]
    assert llm_engine.code_llm is code_sentinel
    assert llm_engine.chat_llm is chat_sentinel
    assert len(studio.lines) == 3
    assert "Loading code model" in studio.lines[0]
    assert "Loading chat model" in studio.lines[1]
    assert "Models locked in memory" in studio.lines[2]


def test_init_models_auto_loads_only_missing_model_without_studio(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    pytest.importorskip("llama_cpp")
    code_path = tmp_path / "code.gguf"
    chat_path = tmp_path / "chat.gguf"
    code_path.write_bytes(b"gguf")
    chat_path.write_bytes(b"gguf")
    monkeypatch.setattr(llm_engine, "CODE_MODEL_PATH", code_path)
    monkeypatch.setattr(llm_engine, "CHAT_MODEL_PATH", chat_path)
    calls: list[tuple[str, int]] = []
    new_chat = object()
    new_code = object()

    def fake_chat_load(model_path_arg: str, n_ctx: int) -> object:
        calls.append((model_path_arg, n_ctx))
        return new_chat

    monkeypatch.setattr(llm_engine, "code_llm", object())
    monkeypatch.setattr(llm_engine, "chat_llm", None)
    monkeypatch.setattr(llm_engine, "load_llama_auto", fake_chat_load)
    llm_engine.init_models_auto()
    assert calls == [(str(chat_path.resolve()), 512)]
    assert llm_engine.chat_llm is new_chat

    calls.clear()
    existing_chat = object()

    def fake_code_load(model_path_arg: str, n_ctx: int) -> object:
        calls.append((model_path_arg, n_ctx))
        return new_code

    monkeypatch.setattr(llm_engine, "code_llm", None)
    monkeypatch.setattr(llm_engine, "chat_llm", existing_chat)
    monkeypatch.setattr(llm_engine, "load_llama_auto", fake_code_load)
    llm_engine.init_models_auto()
    assert calls == [(str(code_path.resolve()), 3072)]
    assert llm_engine.code_llm is new_code
    assert llm_engine.chat_llm is existing_chat


def test_strip_think_tags_and_extract_json_safe_variants() -> None:
    pytest.importorskip("llama_cpp")
    tag_open = "<think>"
    tag_close = "</think>"
    assert llm_engine.strip_think_tags(f"a {tag_open}hidden{tag_close} b") == "a  b"
    assert llm_engine.strip_think_tags(f"start {tag_open}unfinished") == "start"
    assert llm_engine.extract_json_safe(
        f'{tag_open}reasoning{tag_close}\n```json\n{{"ok": true}}\n```'
    ) == {"ok": True}
    with pytest.raises(TypeError, match="not an object"):
        llm_engine.extract_json_safe('"not an object"')


def test_cleanup_llama_null_files_closes_streams_and_resets_models(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("llama_cpp")
    monkeypatch.setattr(llm_engine, "code_llm", object())
    monkeypatch.setattr(llm_engine, "chat_llm", object())
    out_stream = _FakeStream(error=OSError("already closed"))
    err_stream = _FakeStream()
    utils_module = _module_with(
        "llama_cpp._utils",
        outnull_file=out_stream,
        errnull_file=err_stream,
    )
    llama_module = _module_with("llama_cpp", _utils=utils_module)
    monkeypatch.setitem(sys.modules, "llama_cpp", llama_module)
    monkeypatch.setitem(sys.modules, "llama_cpp._utils", utils_module)

    llm_engine._cleanup_llama_null_files()
    assert llm_engine.code_llm is None
    assert llm_engine.chat_llm is None
    assert out_stream.close_calls == 1
    assert err_stream.close_calls == 1
    assert err_stream.closed is True

    monkeypatch.setattr(llm_engine, "code_llm", object())
    monkeypatch.setattr(llm_engine, "chat_llm", object())
    closed_stream = _FakeStream(closed=True)
    monkeypatch.setattr(utils_module, "outnull_file", closed_stream, raising=False)
    monkeypatch.delattr(utils_module, "errnull_file")
    llm_engine._cleanup_llama_null_files()
    assert llm_engine.code_llm is None
    assert llm_engine.chat_llm is None
    assert closed_stream.close_calls == 0


def test_cleanup_llama_null_files_handles_missing_llama_cpp(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("llama_cpp")
    monkeypatch.setattr(llm_engine, "code_llm", object())
    monkeypatch.setattr(llm_engine, "chat_llm", object())
    monkeypatch.setitem(sys.modules, "llama_cpp", None)
    llm_engine._cleanup_llama_null_files()
    assert llm_engine.code_llm is None
    assert llm_engine.chat_llm is None
