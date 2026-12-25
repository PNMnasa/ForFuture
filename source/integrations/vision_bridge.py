"""Optional screen-vision bridge using stdlib HTTP + optional capture libraries.

Configured entirely through environment variables so nothing runs unless set:
- VISION_ENABLED            Set to 1/true/yes/on to enable periodic screen checks
- VISION_API_KEY            API key for an OpenAI-compatible vision endpoint
                            (falls back to OPENAI_API_KEY if unset)
- VISION_API_BASE           Base URL (default https://api.openai.com/v1)
- VISION_MODEL              Vision model name (default gpt-4o-mini)
- VISION_POLL_INTERVAL_SEC  Poll interval in seconds (default 60, minimum 15)
"""
from __future__ import annotations

import base64
import io
import json
import logging
import os
import queue
import threading
import urllib.error
import urllib.request

from .stream_chat import ChatMessage

try:
    import mss
except ImportError:
    mss = None

try:
    from PIL import ImageGrab
except ImportError:
    ImageGrab = None

logger = logging.getLogger(__name__)

_TRUTHY = {"1", "true", "yes", "on"}
_USER_AGENT = "AI-Coding-ASMR-Studio/1.0"
_DEFAULT_PROMPT = (
    "Briefly describe what is on this developer's screen in one short sentence (under 18 words)."
)


class VisionBridge:
    """Captures screenshots and sends them to an OpenAI-compatible vision API."""

    def __init__(self, max_queue_size: int = 20):
        self.enabled = os.getenv("VISION_ENABLED", "").strip().lower() in _TRUTHY
        self.api_key = (os.getenv("VISION_API_KEY", "") or os.getenv("OPENAI_API_KEY", "")).strip()
        self.api_base = os.getenv("VISION_API_BASE", "https://api.openai.com/v1").strip().rstrip("/")
        self.model = os.getenv("VISION_MODEL", "gpt-4o-mini").strip() or "gpt-4o-mini"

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
        return mss is not None or ImageGrab is not None

    @property
    def can_describe(self) -> bool:
        return bool(self.api_key and self.api_base)

    @property
    def is_active(self) -> bool:
        return bool(self.enabled and self.can_capture and self.can_describe)

    def start(self) -> None:
        """Start periodic screen observation if enabled and fully configured."""
        if not self.is_active or self._thread is not None:
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._poll_loop, daemon=True, name="vision-poll")
        self._thread.start()

    def stop(self) -> None:
        """Signal the vision polling thread to stop."""
        self._stop_event.set()
        self._thread = None

    def poll_messages(self, max_items: int = 5) -> list[ChatMessage]:
        """Drain up to max_items queued vision observations without blocking."""
        items: list[ChatMessage] = []
        for _ in range(max_items):
            try:
                items.append(self._queue.get_nowait())
            except queue.Empty:
                break
        return items

    def capture_screen_png(self) -> bytes | None:
        """Capture the primary screen as PNG bytes, or None if unavailable."""
        try:
            if mss is not None:
                with mss.mss() as sct:
                    monitor = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
                    raw = sct.grab(monitor)
                    return bytes(mss.tools.to_png(raw.rgb, raw.size))
            if ImageGrab is not None:
                img = ImageGrab.grab()
                buf = io.BytesIO()
                img.save(buf, format="PNG")
                return buf.getvalue()
        except Exception as e:  # noqa: BLE001 - screen capture must degrade gracefully in headless envs
            logger.debug("[vision_bridge] capture_screen_png failed: %s", e)
        return None

    def capture_screen_b64(self) -> str | None:
        """Return the primary screen capture as a base64 PNG string."""
        png = self.capture_screen_png()
        if not png:
            return None
        return base64.b64encode(png).decode("ascii")

    def describe_image(self, image_b64: str, prompt: str = _DEFAULT_PROMPT) -> str | None:
        """Send a base64 PNG image to the configured OpenAI-compatible vision API."""
        if not self.can_describe or not image_b64:
            return None
        payload = json.dumps({
            "model": self.model,
            "max_tokens": 80,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/png;base64,{image_b64}"},
                        },
                    ],
                }
            ],
        }).encode()
        req = urllib.request.Request(
            f"{self.api_base}/chat/completions",
            data=payload,
            method="POST",
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "User-Agent": _USER_AGENT,
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=20.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            choices = data.get("choices") or []
            if not choices:
                return None
            content = str((choices[0].get("message") or {}).get("content", "")).strip()
            return content[:240] or None
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as e:
            logger.debug("[vision_bridge] describe_image failed: %s", e)
            return None

    def _enqueue(self, text: str) -> None:
        msg = ChatMessage(platform="vision", author="eye", text=text[:240])
        try:
            self._queue.put_nowait(msg)
        except queue.Full:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                pass
            try:
                self._queue.put_nowait(msg)
            except queue.Full:
                pass

    def _poll_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                b64 = self.capture_screen_b64()
                if b64:
                    description = self.describe_image(b64)
                    if description:
                        self._enqueue(description)
            except Exception as e:  # noqa: BLE001 - vision poll loop must survive transient errors
                logger.debug("[vision_bridge] poll failed: %s", e)
            if self._stop_event.wait(self.poll_interval_sec):
                return
