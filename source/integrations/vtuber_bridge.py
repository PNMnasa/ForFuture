import asyncio
import json
import logging
import threading
from pathlib import Path
from typing import Any

from ..config import VTUBER_TOKEN_PATH

try:
    import websockets
except ImportError:
    websockets = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)


class VTubeStudioBridge:
    """Kết nối nhẹ tới VTube Studio API (ws://localhost:8001) để đổi biểu cảm theo trạng thái AI."""
    def __init__(self, ws_url: str = "ws://localhost:8001", token_file: str | Path = VTUBER_TOKEN_PATH):
        self.ws_url = ws_url
        self.token_file = token_file
        # Trạng thái hiện tại (không phải hàng đợi): chỉ gửi hotkey mới nhất.
        self.desired_state: str | None = None
        self.last_sent: str | None = None
        self.connected = False
        self.enabled = (websockets is not None)

        # Map trạng thái trong AI Studio sang tên Hotkey bạn đặt trong VTube Studio
        self.state_to_hotkey = {
            "WRITING": "Typing_Focus",
            "CHATTING": "Thinking_Pause",
            "REVIEW_FAIL": "Sweat_Panic",
            "SUCCESS": "Happy_Cheer",
            "IDLE": "Neutral_Chill",
            "THINKING": "Thinking_Deep",
            "READING": "Reading_Code",
            "REVISING": "Focused_Debug",
            "FIXING_TYPO": "Quick_Fix",
            "PUSHING": "Ship_It",
            "COFFEE_BREAK": "Sip_Coffee",
            "STRETCH": "Stretch_Arms",
            "SLEEPY": "Late_Night_Yawn",
        }

        if self.enabled:
            threading.Thread(target=self._run_loop, daemon=True).start()

    def trigger_state(self, state_name: str) -> None:
        """Gọi hàm này từ bất kỳ luồng nào để đổi biểu cảm VTuber."""
        if not self.enabled:
            return
        self.desired_state = self.state_to_hotkey.get(state_name, state_name)

    def _load_token(self) -> str:
        try:
            with open(self.token_file, "r", encoding="utf-8") as f:
                return f.read().strip()
        except (OSError, UnicodeDecodeError):
            return ""

    def _save_token(self, token: str) -> None:
        try:
            with open(self.token_file, "w", encoding="utf-8") as f:
                f.write(token)
        except OSError as e:
            logger.debug("failed to save VTS token: %s", e)

    @staticmethod
    async def _recv_response(ws: Any, request_id: str, timeout: float = 5.0) -> dict[str, Any]:
        """Đọc 1 response có requestID đúng; không chờ vô hạn, không nhầm event."""
        msg: dict[str, Any] = json.loads(await asyncio.wait_for(ws.recv(), timeout=timeout))
        if msg.get("requestID") != request_id:
            raise RuntimeError(f"unexpected VTS response for {request_id}: {msg.get('requestID')}")
        return msg

    def _run_loop(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        loop.run_until_complete(self._ws_worker())

    async def _ws_worker(self) -> None:
        while True:
            try:
                async with websockets.connect(self.ws_url, ping_interval=20) as ws:
                    # 1. Xác thực Plugin với VTube Studio (chỉ hiện popup xin phép trên VTS đúng 1 lần đầu)
                    token = self._load_token()
                    if not token:
                        await ws.send(json.dumps({
                            "apiName": "VTubeStudioPublicAPI",
                            "apiVersion": "1.0",
                            "requestID": "auth_req",
                            "messageType": "AuthenticationTokenRequest",
                            "data": {
                                "pluginName": "AI_Coding_ASMR_Studio",
                                "pluginDeveloper": "ASMR_Dev"
                            }
                        }))
                        res = await self._recv_response(ws, "auth_req")
                        token = res.get("data", {}).get("authenticationToken", "")
                        if token:
                            self._save_token(token)

                    if not token:
                        await asyncio.sleep(5.0)
                        continue

                    await ws.send(json.dumps({
                        "apiName": "VTubeStudioPublicAPI",
                        "apiVersion": "1.0",
                        "requestID": "login_req",
                        "messageType": "AuthenticationRequest",
                        "data": {
                            "pluginName": "AI_Coding_ASMR_Studio",
                            "pluginDeveloper": "ASMR_Dev",
                            "authenticationToken": token
                        }
                    }))
                    auth_res = await self._recv_response(ws, "login_req")
                    self.connected = auth_res.get("data", {}).get("authenticated", False)

                    if not self.connected:
                        await asyncio.sleep(5.0)
                        continue

                    # 2. Chỉ gửi trạng thái mới nhất (tránh replay hàng loạt sau khi reconnect).
                    self.last_sent = None
                    while self.connected:
                        hotkey_id = self.desired_state
                        if hotkey_id and hotkey_id != self.last_sent:
                            await ws.send(json.dumps({
                                "apiName": "VTubeStudioPublicAPI",
                                "apiVersion": "1.0",
                                "requestID": "hotkey_exec",
                                "messageType": "HotkeyTriggerRequest",
                                "data": {"hotkeyID": hotkey_id}
                            }))
                            await self._recv_response(ws, "hotkey_exec")
                            self.last_sent = hotkey_id
                        await asyncio.sleep(0.1)

                self.connected = False

            except Exception:  # noqa: BLE001 - reconnect loop must survive any websocket/VTS failure
                # Nếu chưa bật VTube Studio, tự động thử kết nối lại sau mỗi 5s mà không làm crash app
                self.connected = False
                await asyncio.sleep(5.0)