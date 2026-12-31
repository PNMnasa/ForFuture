# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>
# ruff: noqa: E501 - long UI strings/comments are intentional
# ruff: noqa: D100, D107 - pydocstyle is not enforced
# ruff: noqa: C901 - complexity limits are not enforced for these flows
import json
import logging
import os
import queue
import subprocess
import threading
import time
from typing import Any

logger = logging.getLogger(__name__)


class MCPClientBridge:
    """Client giao tiếp với MCP Server qua giao thức JSON-RPC stdio."""

    def __init__(self, command: list[str] | None = None) -> None:
        # Mặc định dùng Context7 MCP; có thể đổi sang bất kỳ MCP server nào
        self.command = command or ["npx", "-y", "@upstash/context7-mcp@latest"]

    def call_tool(self, tool_name: str, arguments: dict[str, object], timeout: int = 12) -> str:
        """Khởi chạy MCP server, handshake đúng chuẩn, gọi 1 tool rồi đóng tiến trình."""
        proc: subprocess.Popen[str] | None = None
        lines: queue.SimpleQueue[str] = queue.SimpleQueue()

        def reader() -> None:
            if proc is None or proc.stdout is None:
                return
            try:
                for line in proc.stdout:
                    lines.put_nowait(line)
            except (OSError, ValueError) as e:
                logger.debug("mcp reader thread stopped: %s", e)

        def read_response(msg_id: int, deadline: float) -> dict[str, Any] | None:
            while True:
                remaining = deadline - time.time()
                if remaining <= 0:
                    return None
                try:
                    line = lines.get(timeout=remaining)
                except queue.Empty:
                    return None
                try:
                    msg = json.loads(line)
                except (json.JSONDecodeError, TypeError):
                    continue  # bỏ qua dòng banner/log không phải JSON
                if isinstance(msg, dict) and msg.get("id") == msg_id:
                    return msg

        try:
            # shell=True chỉ cần trên Windows để chạy npx.cmd; trên POSIX dùng list trực tiếp.
            proc = subprocess.Popen(  # noqa: S603 - fixed local command line
                self.command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                shell=(os.name == "nt"),
            )
            if proc.stdin is None:
                return ""
            threading.Thread(target=reader, daemon=True).start()
            deadline = time.time() + timeout

            # 1. initialize + chờ response (bắt buộc theo chuẩn MCP)
            proc.stdin.write(json.dumps({
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "asmr-studio", "version": "1.0.0"},
                },
            }) + "\n")
            proc.stdin.flush()
            if read_response(1, deadline) is None:
                return ""

            # 2. notification initialized, sau đó mới gọi tool
            proc.stdin.write(json.dumps({
                "jsonrpc": "2.0",
                "method": "notifications/initialized",
            }) + "\n")
            proc.stdin.write(json.dumps({
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": tool_name, "arguments": arguments},
            }) + "\n")
            proc.stdin.flush()

            result = read_response(2, deadline)
            if result is None or "result" not in result:
                return ""
            contents = result["result"].get("content", [])
            return "\n".join(c.get("text", "") for c in contents if c.get("type") == "text")
        except (OSError, subprocess.SubprocessError, ValueError, TypeError) as e:
            logger.warning("[mcp_bridge] call_tool failed (%s): %s", type(e).__name__, e)
            return ""
        finally:
            if proc is not None:
                if proc.poll() is None:
                    proc.kill()
                proc.wait()
