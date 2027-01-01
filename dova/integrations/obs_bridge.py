# pyright: reportMissingImports=false, reportMissingModuleSource=false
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
import importlib
import importlib.util
import json
import logging
import os
import queue
import threading
import uuid
from types import ModuleType  # noqa: TC003 - annotation is evaluated at runtime; lazy import would break it
from typing import Protocol

from dova.shared.json_utils import as_dict, as_str, loads_object

_websockets_module = (
    importlib.import_module("websockets") if importlib.util.find_spec("websockets") else None
)
websockets: ModuleType | None = _websockets_module

logger = logging.getLogger(__name__)


class _WebSocketLike(Protocol):
    """Protocol for websockets.WebSocketClientProtocol to avoid explicit Any."""

    async def recv(self, decode: bool | None = None) -> str | bytes: ...  # noqa: FBT001 - boolean positional parameter kept for call-site compatibility
    async def send(self, data: str) -> None: ...
    async def close(self) -> None: ...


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
        data = loads_object(raw)
    except json.JSONDecodeError:
        return {}
    return {str(k).upper(): str(v) for k, v in data.items() if str(k).strip() and str(v).strip()}


class OBSBridge:
    """Connects to OBS Studio via WebSocket v5 and executes queued scene/source requests."""

    def __init__(self, max_queue_size: int = 50) -> None:
        """Initialize the OBS bridge."""
        self.url = os.getenv("OBS_WS_URL", "").strip()
        self.password = os.getenv("OBS_WS_PASSWORD", "")
        self.scene_map = _parse_scene_map(os.getenv("OBS_SCENE_MAP", ""))

        self._queue: queue.Queue[tuple[str, dict[str, object]]] = queue.Queue(
            maxsize=max_queue_size,
        )
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def is_configured(self) -> bool:
        """Is configured."""
        return bool(self.url and websockets is not None)

    def start(self) -> None:
        """Start the background OBS WebSocket client if configured."""
        if not self.is_configured or self._thread is not None:
            return
        stop_event = threading.Event()
        self._stop_event = stop_event
        self._thread = threading.Thread(
            target=self._run,
            args=(stop_event,),
            daemon=True,
            name="obs-ws",
        )
        self._thread.start()

    def stop(self) -> None:
        """Signal the OBS WebSocket thread to exit and wait briefly for it."""
        self._stop_event.set()
        thread = self._thread
        self._thread = None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)

    def send_request(
        self,
        request_type: str,
        request_data: dict[str, object] | None = None,
    ) -> bool:
        """Enqueue an OBS WebSocket v5 request without blocking."""
        if not self.is_configured or not request_type.strip():
            return False
        try:
            self._queue.put_nowait((request_type.strip(), request_data or {}))
            return True  # noqa: TRY300 - return inside try is intentional; else-clause split would reduce clarity
        except queue.Full:
            return False

    def set_scene(self, scene_name: str) -> bool:
        """Request OBS to switch the active program scene."""
        if not scene_name.strip():
            return False
        return self.send_request(
            "SetCurrentProgramScene",
            {"sceneName": scene_name.strip()},
        )

    def trigger_state(self, state: str) -> bool:
        """Switch scene if the studio state is present in OBS_SCENE_MAP."""
        scene = self.scene_map.get(state.strip().upper())
        if not scene:
            return False
        return self.set_scene(scene)

    def set_source_enabled(
        self,
        scene_name: str,
        scene_item_id: int,
        enabled: bool,  # noqa: FBT001 - boolean positional parameter kept for call-site compatibility
    ) -> bool:
        """Show or hide a specific scene item in OBS."""
        return self.send_request(
            "SetSceneItemEnabled",
            {
                "sceneName": scene_name,
                "sceneItemId": int(scene_item_id),
                "sceneItemEnabled": bool(enabled),
            },
        )

    def set_stream_active(self, active: bool) -> bool:  # noqa: FBT001 - boolean positional parameter kept for call-site compatibility
        """Start or stop streaming in OBS."""
        return self.send_request("StartStream" if active else "StopStream")

    @staticmethod
    async def _wait_or_stop(stop_event: threading.Event, seconds: float) -> bool:
        deadline = asyncio.get_running_loop().time() + seconds
        while asyncio.get_running_loop().time() < deadline:
            if stop_event.is_set():
                return True
            await asyncio.sleep(0.1)
        return stop_event.is_set()

    def _run(self, stop_event: threading.Event) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._worker(stop_event))
        finally:
            loop.close()

    async def _identify(self, ws: _WebSocketLike) -> bool:
        raw = await asyncio.wait_for(ws.recv(), timeout=5.0)
        hello = loads_object(raw)
        if hello.get("op") != 0:
            return False

        payload: dict[str, object] = {"rpcVersion": 1}
        auth_info = as_dict(hello.get("d")).get("authentication")
        if auth_info:
            if not self.password:
                logger.warning(
                    "[obs_bridge] OBS requires a password; set OBS_WS_PASSWORD.",
                )
                return False
            payload["authentication"] = compute_obs_auth(
                self.password,
                as_str(as_dict(auth_info).get("salt")),
                as_str(as_dict(auth_info).get("challenge")),
            )

        await ws.send(json.dumps({"op": 1, "d": payload}))
        reply = loads_object(await asyncio.wait_for(ws.recv(), timeout=5.0))
        return bool(reply.get("op") == 2)  # noqa: PLR2004 - tuned simulation threshold/limit, not a magic constant

    async def _worker(self, stop_event: threading.Event) -> None:
        assert websockets is not None  # guarded by enabled check  # noqa: S101 - runtime invariant check, not a test assertion
        while not stop_event.is_set():
            try:
                async with websockets.connect(self.url, ping_interval=20) as ws:
                    if not await self._identify(ws):
                        logger.warning(
                            "[obs_bridge] failed to identify with OBS at %s",
                            self.url,
                        )
                        if await self._wait_or_stop(stop_event, 10.0):
                            return
                        continue

                    logger.info(
                        "[obs_bridge] connected to OBS WebSocket at %s",
                        self.url,
                    )
                    while not stop_event.is_set():
                        try:
                            req_type, req_data = self._queue.get_nowait()
                        except queue.Empty:
                            if await self._wait_or_stop(stop_event, 0.25):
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
            except Exception as e:  # noqa: BLE001 - bridges must not crash; broad catch keeps the app degraded but alive
                logger.debug("[obs_bridge] disconnected (%s), retrying in 5s", e)
                if await self._wait_or_stop(stop_event, 5.0):
                    return
