"""Optional OBS WebSocket v5 bridge for automated scene switching.

Configured entirely through environment variables so nothing connects unless set:
- OBS_WS_URL       WebSocket URL (e.g. ws://127.0.0.1:4455)
- OBS_WS_PASSWORD  Optional OBS WebSocket v5 server password
- OBS_SCENE_MAP    Optional JSON object mapping studio states to OBS scene names
                   (e.g. '{"WRITING":"Coding","COFFEE_BREAK":"BRB"}')
"""
import asyncio
import base64
import hashlib
import json
import logging
import os
import queue
import threading
import uuid
from typing import Any

try:
    import websockets
except ImportError:
    import types as _types
    from typing import cast as _cast

    websockets = _cast(_types.ModuleType, None)
    del _cast, _types

logger = logging.getLogger(__name__)


def compute_obs_auth(password: str, salt: str, challenge: str) -> str:
    """Compute the OBS WebSocket v5 authentication response string (RFC 4648 base64)."""
    secret_raw = hashlib.sha256((password + salt).encode()).digest()
    secret_b64 = base64.b64encode(secret_raw).decode("ascii")
    auth_raw = hashlib.sha256((secret_b64 + challenge).encode()).digest()
    return base64.b64encode(auth_raw).decode("ascii")


def _parse_scene_map(raw: str) -> dict[str, str]:
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k).upper(): str(v) for k, v in data.items() if str(k).strip() and str(v).strip()}


class OBSBridge:
    """Connects to OBS Studio via WebSocket v5 and executes queued scene/source requests."""

    def __init__(self, max_queue_size: int = 50):
        self.url = os.getenv("OBS_WS_URL", "").strip()
        self.password = os.getenv("OBS_WS_PASSWORD", "")
        self.scene_map = _parse_scene_map(os.getenv("OBS_SCENE_MAP", ""))

        self._queue: queue.Queue[tuple[str, dict[str, object]]] = queue.Queue(maxsize=max_queue_size)
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def is_configured(self) -> bool:
        return bool(self.url and websockets is not None)

    def start(self) -> None:
        """Start the background OBS WebSocket client if configured."""
        if not self.is_configured or self._thread is not None:
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="obs-ws")
        self._thread.start()

    def stop(self) -> None:
        """Signal the OBS WebSocket thread to exit."""
        self._stop_event.set()
        self._thread = None

    def send_request(self, request_type: str, request_data: dict[str, object] | None = None) -> bool:
        """Enqueue an OBS WebSocket v5 request without blocking."""
        if not self.is_configured or not request_type.strip():
            return False
        try:
            self._queue.put_nowait((request_type.strip(), request_data or {}))
            return True
        except queue.Full:
            return False

    def set_scene(self, scene_name: str) -> bool:
        """Request OBS to switch the active program scene."""
        if not scene_name.strip():
            return False
        return self.send_request("SetCurrentProgramScene", {"sceneName": scene_name.strip()})

    def trigger_state(self, state: str) -> bool:
        """Switch scene if the studio state is present in OBS_SCENE_MAP."""
        scene = self.scene_map.get(state.strip().upper())
        if not scene:
            return False
        return self.set_scene(scene)

    def set_source_enabled(self, scene_name: str, scene_item_id: int, enabled: bool) -> bool:
        """Show or hide a specific scene item in OBS."""
        return self.send_request(
            "SetSceneItemEnabled",
            {
                "sceneName": scene_name,
                "sceneItemId": int(scene_item_id),
                "sceneItemEnabled": bool(enabled),
            },
        )

    def set_stream_active(self, active: bool) -> bool:
        """Start or stop streaming in OBS."""
        return self.send_request("StartStream" if active else "StopStream")

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._worker())
        finally:
            loop.close()

    async def _identify(self, ws: Any) -> bool:
        raw = await asyncio.wait_for(ws.recv(), timeout=5.0)
        hello = json.loads(raw)
        if hello.get("op") != 0:
            return False

        payload: dict[str, object] = {"rpcVersion": 1}
        auth_info = (hello.get("d") or {}).get("authentication")
        if auth_info:
            if not self.password:
                logger.warning("[obs_bridge] OBS requires a password; set OBS_WS_PASSWORD.")
                return False
            payload["authentication"] = compute_obs_auth(
                self.password,
                str(auth_info.get("salt", "")),
                str(auth_info.get("challenge", "")),
            )

        await ws.send(json.dumps({"op": 1, "d": payload}))
        reply = json.loads(await asyncio.wait_for(ws.recv(), timeout=5.0))
        return bool(reply.get("op") == 2)

    async def _worker(self) -> None:
        while not self._stop_event.is_set():
            try:
                async with websockets.connect(self.url, ping_interval=20) as ws:
                    if not await self._identify(ws):
                        logger.warning("[obs_bridge] failed to identify with OBS at %s", self.url)
                        if self._stop_event.wait(10.0):
                            return
                        continue

                    logger.info("[obs_bridge] connected to OBS WebSocket at %s", self.url)
                    while not self._stop_event.is_set():
                        try:
                            req_type, req_data = self._queue.get_nowait()
                        except queue.Empty:
                            if self._stop_event.wait(0.25):
                                return
                            continue

                        envelope = {
                            "op": 6,
                            "d": {
                                "requestType": req_type,
                                "requestId": uuid.uuid4().hex,
                                "requestData": req_data,
                            },
                        }
                        await ws.send(json.dumps(envelope))
            except Exception as e:  # noqa: BLE001 - reconnect loop must survive OBS restarts/network blips
                logger.debug("[obs_bridge] disconnected (%s), retrying in 5s", e)
                if self._stop_event.wait(5.0):
                    return
