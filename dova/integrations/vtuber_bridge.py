# pyright: reportMissingImports=false, reportMissingModuleSource=false
"""VTube Studio websocket bridge for avatar hotkey events."""

import asyncio
import importlib
import importlib.util
import json
import logging
import threading
import time
from types import ModuleType  # noqa: TC003 - annotation is evaluated at runtime; lazy import would break it
lazy from pathlib import Path

from dova.config import VTUBER_TOKEN_PATH

_websockets_module = (
    importlib.import_module("websockets") if importlib.util.find_spec("websockets") else None
)
websockets: ModuleType | None = _websockets_module

logger = logging.getLogger(__name__)


class VTubeStudioBridge:
    """Kết nối nhẹ tới VTube Studio API (ws://localhost:8001) để đổi biểu cảm theo trạng thái AI."""

    def __init__(
        self,
        ws_url: str = "ws://localhost:8001",
        token_file: str | Path = VTUBER_TOKEN_PATH,
    ) -> None:
        """Initialize the VTube Studio bridge."""
        self.ws_url = ws_url
        self.token_file = token_file
        # Trạng thái hiện tại (không phải hàng đợi): chỉ gửi hotkey mới nhất.
        self.desired_state: str | None = None
        self.last_sent: str | None = None
        self.connected = False
        self.enabled = websockets is not None
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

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
            self.start()

    def start(self) -> None:
        """Start the VTube Studio reconnect loop if websockets is available."""
        if not self.enabled or self._thread is not None:
            return
        stop_event = threading.Event()
        self._stop_event = stop_event
        self._thread = threading.Thread(
            target=self._run_loop,
            args=(stop_event,),
            daemon=True,
            name="vtuber-ws",
        )
        self._thread.start()

    def stop(self) -> None:
        """Signal the VTube Studio reconnect loop to stop and wait briefly for it."""
        self._stop_event.set()
        self.connected = False
        thread = self._thread
        self._thread = None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)

    def trigger_state(self, state_name: str) -> None:
        """Gọi hàm này từ bất kỳ luồng nào để đổi biểu cảm VTuber."""
        if not self.enabled:
            return
        self.desired_state = self.state_to_hotkey.get(state_name, state_name)

    def _load_token(self) -> str:
        try:
            return Path(self.token_file).read_text(encoding="utf-8").strip()
        except OSError, UnicodeDecodeError:
            return ""

    def _save_token(self, token: str) -> None:
        try:
            token_path = Path(self.token_file)
            token_path.parent.mkdir(parents=True, exist_ok=True)
            token_path.write_text(token, encoding="utf-8")
        except OSError as e:
            logger.debug("failed to save VTS token: %s", e)

    @staticmethod
    async def _recv_response(
        ws: object,
        request_id: str,
        timeout_seconds: float = 5.0,
    ) -> dict[str, object]:
        """Đọc 1 response có requestID đúng; không chờ vô hạn, không nhầm event."""
        msg: dict[str, object] = json.loads(
            await asyncio.wait_for(ws.recv(), timeout=timeout_seconds),  # type: ignore[attr-defined]
        )
        if msg.get("requestID") != request_id:
            msg_0 = f"unexpected VTS response for {request_id}: {msg.get('requestID')}"
            raise RuntimeError(msg_0)
        return msg

    def _run_loop(self, stop_event: threading.Event) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._ws_worker(stop_event))
        finally:
            loop.close()

    @staticmethod
    async def _wait_or_stop(stop_event: threading.Event, seconds: float) -> bool:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if stop_event.is_set():
                return True
            await asyncio.sleep(0.1)
        return stop_event.is_set()

    async def _ws_worker(self, stop_event: threading.Event) -> None:  # noqa: C901, PLR0912 - complexity kept to avoid a risky refactor of streaming logic; branch structure kept to avoid a risky refactor
        assert websockets is not None  # guarded by self.enabled check  # noqa: S101 - runtime invariant check, not a test assertion
        while not stop_event.is_set():
            try:
                async with websockets.connect(
                    self.ws_url,
                    ping_interval=20,
                    open_timeout=3,
                ) as ws:
                    # 1. Xác thực Plugin với VTube Studio
                    # (chỉ hiện popup xin phép trên VTS đúng 1 lần đầu)
                    token = self._load_token()
                    if not token:
                        await ws.send(
                            json.dumps(
                                {
                                    "apiName": "VTubeStudioPublicAPI",
                                    "apiVersion": "1.0",
                                    "requestID": "auth_req",
                                    "messageType": "AuthenticationTokenRequest",
                                    "data": {
                                        "pluginName": "AI_Coding_ASMR_Studio",
                                        "pluginDeveloper": "ASMR_Dev",
                                    },
                                },
                            ),
                        )
                        res = await self._recv_response(ws, "auth_req")
                        data_obj = res.get("data")
                        if isinstance(data_obj, dict):
                            token = data_obj.get("authenticationToken", "")
                        else:
                            token = ""
                        if token:
                            self._save_token(token)

                    if not token:
                        if await self._wait_or_stop(stop_event, 5.0):
                            return
                        continue

                    await ws.send(
                        json.dumps(
                            {
                                "apiName": "VTubeStudioPublicAPI",
                                "apiVersion": "1.0",
                                "requestID": "login_req",
                                "messageType": "AuthenticationRequest",
                                "data": {
                                    "pluginName": "AI_Coding_ASMR_Studio",
                                    "pluginDeveloper": "ASMR_Dev",
                                    "authenticationToken": token,
                                },
                            },
                        ),
                    )
                    auth_res = await self._recv_response(ws, "login_req")
                    data_obj = auth_res.get("data")
                    if isinstance(data_obj, dict):
                        self.connected = data_obj.get("authenticated", False)
                    else:
                        self.connected = False

                    if not self.connected:
                        if await self._wait_or_stop(stop_event, 5.0):
                            return
                        continue

                    # 2. Chỉ gửi trạng thái mới nhất (tránh replay hàng loạt sau khi reconnect).
                    self.last_sent = None
                    while self.connected and not stop_event.is_set():
                        hotkey_id = self.desired_state
                        if hotkey_id and hotkey_id != self.last_sent:
                            await ws.send(
                                json.dumps(
                                    {
                                        "apiName": "VTubeStudioPublicAPI",
                                        "apiVersion": "1.0",
                                        "requestID": "hotkey_exec",
                                        "messageType": "HotkeyTriggerRequest",
                                        "data": {"hotkeyID": hotkey_id},
                                    },
                                ),
                            )
                            await self._recv_response(ws, "hotkey_exec")
                            self.last_sent = hotkey_id
                        await asyncio.sleep(0.1)

                self.connected = False

            except Exception:  # noqa: BLE001 - bridges must not crash; broad catch keeps the app degraded but alive
                # Nếu chưa bật VTube Studio, tự động thử kết nối lại sau mỗi 5s
                # mà không làm crash app
                self.connected = False
                if await self._wait_or_stop(stop_event, 5.0):
                    return
