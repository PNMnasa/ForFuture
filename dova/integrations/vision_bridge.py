# pyright: reportMissingImports=false, reportMissingModuleSource=false
"""Strictly local screen-vision bridge (no external APIs or cloud fallbacks).

Configured through environment variables:
- VISION_ENABLED            Set to 1/true/yes/on to enable local screen observation
- VISION_MODEL_PATH         Path to a local GGUF vision model file
                            (defaults to ``LOCAL_VISION_MODEL_PATH`` in ``dova.config``)
- VISION_POLL_INTERVAL_SEC  Poll interval in seconds (default 60, minimum 15)

When enabled, missing local capture dependencies or a missing local vision
model file raise a clear local error (``RuntimeError`` or ``FileNotFoundError``).
"""

import base64
import contextlib
import io
import logging
import os
import queue
import threading
from pathlib import Path
from typing import TYPE_CHECKING, cast

from dova.config import LOCAL_VISION_MODEL_PATH
from dova.shared.json_utils import as_dict, as_list

from .stream_chat import ChatMessage

if TYPE_CHECKING:
    from types import ModuleType

try:
    import mss
except ImportError:
    mss = None

try:
    import PIL.ImageGrab as _ImageGrabModule
except ImportError:
    _ImageGrabModule = None

mss_module = cast("ModuleType | None", mss)
image_grab = cast("ModuleType | None", _ImageGrabModule)

logger = logging.getLogger(__name__)

_TRUTHY = {"1", "true", "yes", "on"}
_DEFAULT_PROMPT = (
    "Briefly describe what is on this developer's screen in one short sentence (under 18 words)."
)


class VisionBridge:
    """Captures screenshots and runs strictly local vision inference."""

    def __init__(self, max_queue_size: int = 20) -> None:
        """Initialize the vision bridge."""
        self.enabled = os.getenv("VISION_ENABLED", "").strip().lower() in _TRUTHY
        env_model = os.getenv("VISION_MODEL_PATH", "").strip()
        self.model_path = Path(env_model).expanduser() if env_model else LOCAL_VISION_MODEL_PATH

        raw_interval = os.getenv("VISION_POLL_INTERVAL_SEC", "60").strip()
        try:
            self.poll_interval_sec = max(15.0, float(raw_interval))
        except ValueError:
            self.poll_interval_sec = 60.0

        self._queue: queue.Queue[ChatMessage] = queue.Queue(maxsize=max_queue_size)
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def can_capture(self) -> bool:
        """Can capture."""
        return mss_module is not None or image_grab is not None

    @property
    def can_describe(self) -> bool:
        """Can describe."""
        return self.model_path.is_file()

    @property
    def is_active(self) -> bool:
        """Is active."""
        return bool(self.enabled and self.can_capture and self.can_describe)

    def _require_local_runtime(self) -> None:
        if not self.can_capture:
            msg = (
                "Local screen capture dependency is missing (install 'mss' or 'Pillow'). "
                "Cloud fallbacks are disabled."
            )
            raise RuntimeError(
                msg,
            )
        if not self.model_path.is_file():
            msg = (
                f"Local vision model file is missing: {self.model_path}. "
                "Place a local vision model at VISION_MODEL_PATH; external APIs are disabled."
            )
            raise FileNotFoundError(
                msg,
            )

    def start(self) -> None:
        """Start periodic local screen observation; fail loudly if local model is missing."""
        if not self.enabled or self._thread is not None:
            return
        self._require_local_runtime()
        stop_event = threading.Event()
        self._stop_event = stop_event
        self._thread = threading.Thread(
            target=self._poll_loop,
            args=(stop_event,),
            daemon=True,
            name="vision-poll",
        )
        self._thread.start()

    def stop(self) -> None:
        """Signal the vision polling thread to stop and wait briefly for it to exit."""
        self._stop_event.set()
        thread = self._thread
        self._thread = None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)

    def poll_messages(self, max_items: int = 5) -> list[ChatMessage]:
        """Drain up to max_items queued local vision observations without blocking."""
        items: list[ChatMessage] = []
        for _ in range(max_items):
            try:
                items.append(self._queue.get_nowait())
            except queue.Empty:
                break
        return items

    def capture_screen_png(self) -> bytes:
        """Capture the primary screen locally as PNG bytes; raises RuntimeError on failure."""
        if not self.can_capture:
            msg = "Local screen capture dependency is missing (install 'mss' or 'Pillow')."
            raise RuntimeError(
                msg,
            )
        try:
            if mss_module is not None:
                with mss_module.mss() as sct:
                    monitor = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
                    raw = sct.grab(monitor)
                    return bytes(mss_module.tools.to_png(raw.rgb, raw.size))
            if image_grab is None:
                msg = "Pillow ImageGrab is unavailable."
                raise RuntimeError(msg)  # noqa: TRY301 - raise inside try is intentional (wrap/re-raise path)
            img = image_grab.grab()
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            return buf.getvalue()
        except Exception as e:
            msg = f"Local screen capture failed: {e}"
            raise RuntimeError(msg) from e

    def capture_screen_b64(self) -> str:
        """Return the primary screen capture as a base64 PNG string."""
        return base64.b64encode(self.capture_screen_png()).decode("ascii")

    def describe_image(self, image_b64: str, prompt: str = _DEFAULT_PROMPT) -> str:
        """Describe a base64 PNG image using the strictly local vision model."""
        if not image_b64:
            msg = "image_b64 must not be empty."
            raise ValueError(msg)
        if not self.model_path.is_file():
            msg = (
                f"Local vision model file is missing: {self.model_path}. "
                "External vision APIs and cloud fallbacks are disabled."
            )
            raise FileNotFoundError(
                msg,
            )
        try:
            from llama_cpp import Llama  # noqa: PLC0415 - intentional lazy/local import so optional bridges stay loadable
        except ImportError as e:
            msg = (
                "Local vision inference requires 'llama_cpp' installed locally. "
                "External APIs are disabled."
            )
            raise RuntimeError(
                msg,
            ) from e

        try:
            model = Llama(model_path=str(self.model_path), n_ctx=1024, verbose=False)
            res = model.create_chat_completion(
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": f"data:image/png;base64,{image_b64}",
                                },
                            },
                        ],
                    },
                ],
                max_tokens=80,
            )
        except Exception as e:
            msg = f"Local vision inference failed: {e}"
            raise RuntimeError(msg) from e

        raw = res
        if not isinstance(raw, dict):
            msg = "Local vision model returned an unexpected response format."
            raise TypeError(msg)
        choices = as_list(raw.get("choices"))
        if not choices:
            return ""
        message = as_dict(as_dict(choices[0]).get("message"))
        content = message.get("content")
        return (content if isinstance(content, str) else "").strip()[:240]

    def _enqueue(self, text: str) -> None:
        msg = ChatMessage(platform="vision", author="eye", text=text[:240])
        try:
            self._queue.put_nowait(msg)
        except queue.Full:
            with contextlib.suppress(queue.Empty):
                self._queue.get_nowait()
            with contextlib.suppress(queue.Full):
                self._queue.put_nowait(msg)

    def _poll_loop(self, stop_event: threading.Event) -> None:
        while not stop_event.is_set():
            b64 = self.capture_screen_b64()
            description = self.describe_image(b64)
            if description:
                self._enqueue(description)
            if stop_event.wait(self.poll_interval_sec):
                return
