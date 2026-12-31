# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>


# pyright: reportPrivateUsage=false
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from typing import cast
from unittest.mock import patch
lazy import tkinter as tk

from source.context import Bridges, Services
from source.integrations.account_manager import (
    AccountManager,
    AccountSession,
    SessionStore,
    resolve_access_token,
)
from source.integrations.github_bridge import GitHubBridge
from source.integrations.stream_chat import StreamChatReader
from source.integrations.vtuber_bridge import VTubeStudioBridge
from source.integrations.x_bridge import XBridge
from source.runtime import (
    MODULE_ORDER,
    AppRuntime,
    discover_module_order,
    module_dependencies,
)
lazy from source.core.ai_typing_sound import AITypingSound
lazy from source.environment.fake_env import VirtualWeather
lazy from source.shared.virtual_clock import VirtualClock
lazy from source.ui.studio_ui import AICodingASMRStudio


def _session(platform: str, token: str) -> AccountSession:
    return {
        "platform": platform,
        "account_label": platform,
        "access_token": token,
        "refresh_token": "",
        "expires_at": time.time() + 3600,
        "scopes": [],
        "auth_method": "oauth_pkce",
    }


class _DummyStudio:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.reload_requests = 0

    def push_term_line(self, text: str, _tag: str = "out") -> None:
        self.lines.append(text)

    def push_reload_request(self) -> None:
        self.reload_requests += 1


class _BridgeRecorder:
    def __init__(self, events: list[str], name: str) -> None:
        self.events = events
        self.name = name
        self.account_manager: AccountManager | None = None

    def stop(self) -> None:
        self.events.append(f"stop:{self.name}")

    def start(self) -> None:
        self.events.append(f"start:{self.name}")


def _make_runtime(studio: _DummyStudio, bridges: Bridges | None = None) -> AppRuntime:
    return AppRuntime(
        studio=cast("AICodingASMRStudio", cast("object", studio)),
        fake_clock=cast("VirtualClock", object()),
        root=cast("tk.Tk", object()),
        services=Services(
            sfx=cast("AITypingSound", object()),
            weather=cast("VirtualWeather", object()),
            vtuber=cast("VTubeStudioBridge", object()),
            account_manager=cast("AccountManager", object()),
        ),
        bridges=bridges,
    )


class TestOAuthBridgeFallback(unittest.TestCase):
    def _manager_with_session(
        self,
        tmp: str,
        platform: str,
        token: str,
    ) -> AccountManager:
        with patch(
            "source.integrations.account_manager._try_import_keyring",
            return_value=None,
        ):
            store = SessionStore(fallback_path=Path(tmp) / "manager_sessions.json")
        manager = AccountManager(store=store, config_path=None)
        store.save(_session(platform, token))
        return manager

    def test_x_bridge_uses_oauth_when_env_tokens_are_blank(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._manager_with_session(tmp, "x", "oauth-x")
            with patch.dict(os.environ, {"X_USER_ID": "42"}, clear=True):
                bridge = XBridge(account_manager=manager)
                assert bridge.can_read
                assert bridge.can_post
                assert bridge._read_token() == "oauth-x"
                assert bridge._post_token() == "oauth-x"

            env = {
                "X_USER_ID": "42",
                "X_BEARER_TOKEN": "manual-read",
                "X_USER_ACCESS_TOKEN": "manual-post",
            }
            with patch.dict(os.environ, env, clear=True):
                bridge = XBridge(account_manager=manager)
                assert bridge._read_token() == "manual-read"
                assert bridge._post_token() == "manual-post"

    def test_github_bridge_uses_oauth_for_posting_when_env_token_blank(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._manager_with_session(tmp, "github", "oauth-gh")
            with patch.dict(os.environ, {"GITHUB_REPO": "owner/repo"}, clear=True):
                bridge = GitHubBridge(account_manager=manager)
                assert bridge.can_post
                assert bridge._headers()["Authorization"] == "Bearer oauth-gh"

            env = {"GITHUB_REPO": "owner/repo", "GITHUB_TOKEN": "manual-gh"}
            with patch.dict(os.environ, env, clear=True):
                bridge = GitHubBridge(account_manager=manager)
                assert bridge._headers()["Authorization"] == "Bearer manual-gh"

    def test_stream_chat_uses_youtube_oauth_when_api_key_blank(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._manager_with_session(tmp, "youtube", "oauth-yt")
            with patch.dict(
                os.environ,
                {"YOUTUBE_LIVE_CHAT_ID": "live-chat"},
                clear=True,
            ):
                reader = StreamChatReader(account_manager=manager)
                assert reader.active_platforms() == ["youtube"]
                assert reader._youtube_api_token() == "oauth-yt"
                assert reader._youtube_headers() == {"Authorization": "Bearer oauth-yt"}

            env = {"YOUTUBE_LIVE_CHAT_ID": "live-chat", "YOUTUBE_API_KEY": "manual-key"}
            with patch.dict(os.environ, env, clear=True):
                reader = StreamChatReader(account_manager=manager)
                assert reader._youtube_api_token() == ""
                assert reader._youtube_headers() is None

    def test_resolve_access_token_degrades_when_manager_fails(self) -> None:
        assert resolve_access_token(None, "x") == ""
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._manager_with_session(tmp, "x", "token")
            with patch.object(
                manager,
                "get_valid_access_token",
                side_effect=RuntimeError("expired"),
            ):
                assert resolve_access_token(manager, "x") == ""


class TestOptionalDependencies(unittest.TestCase):
    def test_vtuber_bridge_disables_itself_without_websockets(self) -> None:
        with patch("source.integrations.vtuber_bridge.websockets", None):
            bridge = VTubeStudioBridge()
            assert not bridge.enabled
            bridge.start()
            bridge.trigger_state("WRITING")
            bridge.stop()
            assert bridge._thread is None

    def test_mcp_context7_imports_mcp_lazily_and_degrades(self) -> None:
        from source.integrations import mcp_context7

        source = Path("source/integrations/mcp_context7.py").read_text(encoding="utf-8")
        assert "\nfrom mcp" not in source
        with patch.dict(sys.modules, {"mcp": None}):
            assert mcp_context7.fetch_context7_docs("fastapi", "routing") == ""


class TestRuntimeReloadAndRefresh(unittest.TestCase):
    def test_module_order_covers_every_source_module_except_runtime(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        expected: set[str] = set()
        for path in (repo_root / "source").rglob("*.py"):
            if path.name == "__init__.py":
                continue
            relative = path.relative_to(repo_root).with_suffix("")
            name = ".".join(relative.parts)
            if name != "source.runtime":
                expected.add(name)
        assert set(MODULE_ORDER) - expected == set()
        assert expected - set(MODULE_ORDER) == set()
        assert "source.runtime" not in MODULE_ORDER

    def test_module_order_places_dependencies_first(self) -> None:
        position = {name: index for index, name in enumerate(MODULE_ORDER)}
        for module, deps in module_dependencies().items():
            for dep in deps:
                assert position[dep] < position[module], f"{dep} must reload before {module}"

    def test_module_order_is_derived_not_hardcoded(self) -> None:
        assert discover_module_order() == MODULE_ORDER
        assert MODULE_ORDER.index("source.core.editor_stream") < MODULE_ORDER.index(
            "source.core.ai_engine",
        )
        assert MODULE_ORDER.index("source.context") < MODULE_ORDER.index(
            "source.core.lounge_worker",
        )

    def test_non_main_thread_reload_is_marshalled_to_ui_queue(self) -> None:
        studio = _DummyStudio()
        runtime = _make_runtime(studio)
        results: list[bool] = []

        def worker() -> None:
            results.append(runtime.reload())

        thread = threading.Thread(target=worker)
        thread.start()
        thread.join(timeout=2.0)
        assert results == [True]
        assert studio.reload_requests == 1

    def test_reload_code_failure_restores_models_and_logs(self) -> None:
        studio = _DummyStudio()
        runtime = _make_runtime(studio)
        sentinel_code = object()
        sentinel_chat = object()
        fake_llm = types.ModuleType("source.core.llm_engine")
        fake_llm.code_llm = sentinel_code  # type: ignore[attr-defined]
        fake_llm.chat_llm = sentinel_chat  # type: ignore[attr-defined]
        with (
            patch.dict(sys.modules, {"source.core.llm_engine": fake_llm}),
            patch(
                "source.runtime.importlib.reload",
                side_effect=RuntimeError("syntax error"),
            ),
        ):
            assert not runtime._reload_code()
        assert fake_llm.code_llm is sentinel_code
        assert fake_llm.chat_llm is sentinel_chat
        assert any("code reload failed" in line for line in studio.lines)

    def test_refresh_integrations_restarts_oauth_aware_bridges(self) -> None:
        studio = _DummyStudio()
        events: list[str] = []
        stream_chat = _BridgeRecorder(events, "stream")
        x_bridge = _BridgeRecorder(events, "x")
        github_bridge = _BridgeRecorder(events, "github")
        runtime = _make_runtime(
            studio,
            Bridges(
                stream_chat=cast("StreamChatReader", stream_chat),
                x_bridge=cast("XBridge", x_bridge),
                github_bridge=cast("GitHubBridge", github_bridge),
            ),
        )
        runtime.refresh_integrations()
        assert events == [
            "stop:stream",
            "start:stream",
            "stop:x",
            "start:x",
            "stop:github",
            "start:github",
        ]

    def test_reload_restarts_integrations_and_workers_after_rebuild(self) -> None:
        studio = _DummyStudio()
        runtime = _make_runtime(studio)
        events: list[str] = []

        def record(name: str, result: bool) -> object:
            def _side_effect(*_args: object, **_kwargs: object) -> bool:
                events.append(name)
                return result

            return _side_effect

        with (
            patch.object(
                runtime,
                "_stop_workers",
                side_effect=record("stop_workers", True),
            ),
            patch.object(
                runtime,
                "_stop_integrations",
                side_effect=record("stop_integrations", True),
            ),
            patch.object(
                runtime,
                "_reload_code",
                side_effect=record("reload_code", True),
            ),
            patch.object(
                runtime,
                "_rebuild_ui",
                side_effect=record("rebuild_ui", True),
            ),
            patch.object(
                runtime,
                "_start_integrations",
                side_effect=record("start_integrations", True),
            ),
            patch.object(
                runtime,
                "_start_coding_locked",
                side_effect=record("start_coding", True),
            ),
            patch.object(
                runtime,
                "_start_lounge_locked",
                side_effect=record("start_lounge", True),
            ),
        ):
            assert runtime.reload()
        assert events == [
            "stop_workers",
            "stop_integrations",
            "reload_code",
            "rebuild_ui",
            "start_integrations",
            "start_coding",
            "start_lounge",
        ]

    def test_reload_failure_restarts_existing_integrations_and_workers(self) -> None:
        studio = _DummyStudio()
        runtime = _make_runtime(studio)
        events: list[str] = []

        def record(name: str, result: bool) -> object:
            def _side_effect(*_args: object, **_kwargs: object) -> bool:
                events.append(name)
                return result

            return _side_effect

        with (
            patch.object(
                runtime,
                "_stop_workers",
                side_effect=record("stop_workers", True),
            ),
            patch.object(
                runtime,
                "_stop_integrations",
                side_effect=record("stop_integrations", True),
            ),
            patch.object(
                runtime,
                "_reload_code",
                side_effect=record("reload_code", False),
            ),
            patch.object(
                runtime,
                "_rebuild_ui",
                side_effect=record("rebuild_ui", True),
            ),
            patch.object(
                runtime,
                "_start_integrations",
                side_effect=record("start_integrations", True),
            ),
            patch.object(
                runtime,
                "_start_coding_locked",
                side_effect=record("start_coding", True),
            ),
            patch.object(
                runtime,
                "_start_lounge_locked",
                side_effect=record("start_lounge", True),
            ),
        ):
            assert not runtime.reload()
        assert events == [
            "stop_workers",
            "stop_integrations",
            "reload_code",
            "start_integrations",
            "start_coding",
            "start_lounge",
        ]


if __name__ == "__main__":
    unittest.main()
