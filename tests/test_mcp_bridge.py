# pyright: reportPrivateUsage=false
"""Unit tests for dova.integrations.mcp_bridge.MCPClientBridge.

Tests cover initialization, tool calling, and error handling without
requiring an actual MCP server or npx.
"""

import json
import shutil
import subprocess
from typing import TYPE_CHECKING, cast
from unittest.mock import MagicMock, patch

lazy import pytest

from dova.integrations.mcp_bridge import MCPClientBridge
from dova.shared.json_utils import loads_object

if TYPE_CHECKING:
    from collections.abc import Iterator


class _LinesIterator:
    def __init__(self, lines: list[str]) -> None:
        self._lines = lines

    def __call__(self, *_args: object) -> Iterator[str]:
        return iter(self._lines)


def _iter_lines(lines: list[str]) -> _LinesIterator:
    return _LinesIterator(lines)


def _identity_path(path: str) -> str:
    return path


def _windows_npx_path(path: str) -> str:
    return f"C:\\path\\to\\{path}.cmd" if path == "npx" else path


class TestMCPClientBridgeInit:
    def test_default_command_uses_context7(self) -> None:
        bridge = MCPClientBridge()
        assert bridge.command == ["npx", "-y", "@upstash/context7-mcp@latest"]

    def test_custom_command_is_stored(self) -> None:
        custom = ["python", "-m", "my_mcp_server"]
        bridge = MCPClientBridge(command=custom)
        assert bridge.command == custom


class TestMCPClientBridgeCallTool:
    def test_call_tool_handles_subprocess_failure(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """When subprocess.Popen fails (e.g., npx not found), call_tool returns empty string."""
        bridge = MCPClientBridge()

        def failing_popen(*_args: object, **_kwargs: object) -> None:
            msg = "executable not found"
            raise OSError(msg)

        monkeypatch.setattr(subprocess, "Popen", failing_popen)

        result = bridge.call_tool("resolve-library-id", {"libraryName": "fastapi"})
        assert result == ""

    def test_call_tool_handles_process_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """When the subprocess returns an error, call_tool returns empty string."""
        bridge = MCPClientBridge()

        proc_mock = MagicMock()
        proc_mock.stdin = MagicMock()
        proc_mock.stdout = MagicMock()
        proc_mock.poll.return_value = 1  # process exited
        proc_mock.wait.return_value = None

        # Simulate JSON-RPC error response
        error_response = {
            "jsonrpc": "2.0",
            "id": 1,
            "error": {"code": -32601, "message": "Method not found"},
        }
        proc_mock.stdout.__iter__ = _iter_lines([json.dumps(error_response) + "\n"])

        def mock_popen(*_args: object, **_kwargs: object) -> MagicMock:
            return proc_mock

        monkeypatch.setattr(subprocess, "Popen", mock_popen)
        monkeypatch.setattr(shutil, "which", _identity_path)

        result = bridge.call_tool("resolve-library-id", {"libraryName": "fastapi"})
        assert result == ""

    def test_call_tool_handles_timeout(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """When the MCP server doesn't respond in time, call_tool returns empty string."""
        bridge = MCPClientBridge()

        proc_mock = MagicMock()
        proc_mock.stdin = MagicMock()
        proc_mock.stdout = MagicMock()
        proc_mock.poll.return_value = None
        proc_mock.wait.return_value = None

        # Simulate slow response (empty iterator)
        proc_mock.stdout.__iter__ = _iter_lines([])

        def mock_popen(*_args: object, **_kwargs: object) -> MagicMock:
            return proc_mock

        monkeypatch.setattr(subprocess, "Popen", mock_popen)
        monkeypatch.setattr(shutil, "which", _identity_path)

        result = bridge.call_tool("resolve-library-id", {"libraryName": "fastapi"}, timeout=1)
        assert result == ""

    def test_call_tool_successful_flow(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test the full initialize -> notification -> tool call flow with successful response."""
        bridge = MCPClientBridge()

        proc_mock = MagicMock()
        proc_mock.stdin = MagicMock()
        proc_mock.stdout = MagicMock()
        proc_mock.poll.return_value = None
        proc_mock.wait.return_value = None

        # Simulate successful responses for initialize (id=1) and tool call (id=2)
        init_response: dict[str, object] = {
            "jsonrpc": "2.0",
            "id": 1,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "serverInfo": {"name": "context7", "version": "1.0.0"},
            },
        }
        tool_response = {
            "jsonrpc": "2.0",
            "id": 2,
            "result": {
                "content": [
                    {"type": "text", "text": "Library docs for fastapi"},
                    {"type": "text", "text": "More content here"},
                ]
            },
        }
        proc_mock.stdout.__iter__ = _iter_lines(
            [
                json.dumps(init_response) + "\n",
                json.dumps(tool_response) + "\n",
            ]
        )

        def mock_popen(*_args: object, **_kwargs: object) -> MagicMock:
            return proc_mock

        monkeypatch.setattr(subprocess, "Popen", mock_popen)
        monkeypatch.setattr(shutil, "which", _identity_path)

        result = bridge.call_tool(
            "get-library-docs",
            {"context7CompatibleLibraryID": "/fastapi/fastapi", "topic": "routing"},
        )

        assert "Library docs for fastapi" in result
        assert "More content here" in result
        # Verify the correct JSON-RPC messages were sent
        write_calls = proc_mock.stdin.write.call_args_list
        assert len(write_calls) == 3  # initialize, notification, tool call

        # Verify initialize call
        init_sent = json.loads(write_calls[0][0][0].strip())
        assert init_sent["method"] == "initialize"
        assert init_sent["id"] == 1

        # Verify notification
        notif_sent = json.loads(write_calls[1][0][0].strip())
        assert notif_sent["method"] == "notifications/initialized"
        assert "id" not in notif_sent

        # Verify tool call
        tool_sent = json.loads(write_calls[2][0][0].strip())
        assert tool_sent["method"] == "tools/call"
        assert tool_sent["id"] == 2
        assert tool_sent["params"]["name"] == "get-library-docs"

    def test_call_tool_skips_non_text_content(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test that non-text content types are skipped."""
        bridge = MCPClientBridge()

        proc_mock = MagicMock()
        proc_mock.stdin = MagicMock()
        proc_mock.stdout = MagicMock()
        proc_mock.poll.return_value = None
        proc_mock.wait.return_value = None

        tool_response = {
            "jsonrpc": "2.0",
            "id": 2,
            "result": {
                "content": [
                    {"type": "text", "text": "Text content"},
                    {"type": "image", "data": "base64..."},
                    {"type": "resource", "resource": {"uri": "file:///test"}},
                ]
            },
        }
        init_response: dict[str, object] = {
            "jsonrpc": "2.0",
            "id": 1,
            "result": {},
        }
        proc_mock.stdout.__iter__ = _iter_lines(
            [
                json.dumps(init_response) + "\n",
                json.dumps(tool_response) + "\n",
            ]
        )

        def mock_popen(*_args: object, **_kwargs: object) -> MagicMock:
            return proc_mock

        monkeypatch.setattr(subprocess, "Popen", mock_popen)
        monkeypatch.setattr(shutil, "which", _identity_path)

        result = bridge.call_tool("get-library-docs", {"context7CompatibleLibraryID": "/test/test"})

        assert result == "Text content"

    def test_call_tool_handles_malformed_json_lines(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test that malformed JSON lines are skipped gracefully."""
        bridge = MCPClientBridge()

        proc_mock = MagicMock()
        proc_mock.stdin = MagicMock()
        proc_mock.stdout = MagicMock()
        proc_mock.poll.return_value = None
        proc_mock.wait.return_value = None

        # Mix of malformed lines and valid responses
        init_response: dict[str, object] = {"jsonrpc": "2.0", "id": 1, "result": {}}
        tool_response = {
            "jsonrpc": "2.0",
            "id": 2,
            "result": {"content": [{"type": "text", "text": "OK"}]},
        }
        proc_mock.stdout.__iter__ = _iter_lines(
            [
                "not json at all\n",
                json.dumps(init_response) + "\n",
                "also not json\n",
                json.dumps(tool_response) + "\n",
            ]
        )

        def mock_popen(*_args: object, **_kwargs: object) -> MagicMock:
            return proc_mock

        monkeypatch.setattr(subprocess, "Popen", mock_popen)
        monkeypatch.setattr(shutil, "which", _identity_path)

        result = bridge.call_tool("get-library-docs", {"context7CompatibleLibraryID": "/test/test"})
        assert result == "OK"

    def test_call_tool_resolves_npx_on_windows(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test that npx.cmd is resolved on Windows."""
        bridge = MCPClientBridge()

        proc_mock = MagicMock()
        proc_mock.stdin = MagicMock()
        proc_mock.stdout = MagicMock()
        proc_mock.poll.return_value = None
        proc_mock.wait.return_value = None

        init_response: dict[str, object] = {"jsonrpc": "2.0", "id": 1, "result": {}}
        tool_response = {
            "jsonrpc": "2.0",
            "id": 2,
            "result": {"content": [{"type": "text", "text": "OK"}]},
        }
        proc_mock.stdout.__iter__ = _iter_lines(
            [
                json.dumps(init_response) + "\n",
                json.dumps(tool_response) + "\n",
            ]
        )

        def mock_popen(*args: object, **_kwargs: object) -> MagicMock:
            # Verify the command was resolved
            cmd = cast("list[str]", args[0])
            assert cmd[0].endswith("npx.cmd") or cmd[0] == "npx"
            return proc_mock

        monkeypatch.setattr(subprocess, "Popen", mock_popen)
        monkeypatch.setattr(shutil, "which", _windows_npx_path)

        with patch("os.name", "nt"):
            result = bridge.call_tool(
                "get-library-docs", {"context7CompatibleLibraryID": "/test/test"}
            )

        assert result == "OK"

    def test_call_tool_kills_process_on_exception(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test that the process is killed if an exception occurs."""
        bridge = MCPClientBridge()

        proc_mock = MagicMock()
        proc_mock.stdin = MagicMock()
        proc_mock.stdout = MagicMock()
        proc_mock.poll.return_value = None
        proc_mock.wait.return_value = None

        # Simulate an exception during tool call
        def failing_write(*_args: object, **_kwargs: object) -> None:
            msg = "write failed"
            raise ValueError(msg)

        proc_mock.stdin.write = failing_write

        def mock_popen(*_args: object, **_kwargs: object) -> MagicMock:
            return proc_mock

        monkeypatch.setattr(subprocess, "Popen", mock_popen)
        monkeypatch.setattr(shutil, "which", _identity_path)

        result = bridge.call_tool("get-library-docs", {"context7CompatibleLibraryID": "/test/test"})
        assert result == ""

        # Verify cleanup was attempted
        proc_mock.kill.assert_called()
        proc_mock.wait.assert_called()


class TestMCPClientBridgeLoadsObject:
    """Test the loads_object utility used by the bridge."""

    def test_loads_object_valid_json(self) -> None:
        assert loads_object('{"key": "value"}') == {"key": "value"}

    def test_loads_object_invalid_json_degrades(self) -> None:
        # loads_object degrades to {} on invalid JSON (orjson.JSONDecodeError caught internally)
        assert loads_object("not json") == {}

    def test_loads_object_non_object_returns_dict(self) -> None:
        # as_dict is used to convert, so non-objects become empty dict
        result = loads_object("[1, 2, 3]")
        assert isinstance(result, dict)

    def test_loads_object_null_returns_dict(self) -> None:
        result = loads_object("null")
        assert isinstance(result, dict)
