# pyright: reportMissingImports=false, reportMissingModuleSource=false
"""Strictly local TTS (Text-to-Speech) and STT (Speech-to-Text) bridge.

No external APIs and no automatic cloud fallbacks. When TTS or STT is enabled
and a required local backend/model is missing or fails, a clear local error
(``RuntimeError`` or ``FileNotFoundError``) is raised.

Configured through environment variables:
- TTS_ENABLED          Set to 1/true/yes/on to enable local TTS output
- TTS_BACKEND          "pyttsx3" or "sapi" (Windows built-in System.Speech)
- TTS_VOICE            Optional voice name/ID for the selected local backend
- STT_ENABLED          Set to 1/true/yes/on to enable local file transcription
                       (no microphone capture)
- STT_BACKEND          "faster_whisper" (default, fully local)
- STT_MODEL            Local Whisper model name or directory path (default "tiny")
- STT_LANG             Optional language code (default "en")
"""

import contextlib
import logging
import os
import queue
import subprocess
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast

from .stream_chat import ChatMessage

if TYPE_CHECKING:
    from types import ModuleType

try:
    import pyttsx3
except ImportError:
    pyttsx3 = None

try:
    import faster_whisper
except ImportError:
    faster_whisper = None

pyttsx3_module = cast("ModuleType | None", pyttsx3)
_faster_whisper = cast("ModuleType | None", faster_whisper)


class _WhisperSegment(Protocol):
    """Minimal structural view of a faster-whisper segment."""

    text: str


class _WhisperModelInstance(Protocol):
    """Minimal structural view of a loaded faster-whisper model."""

    def transcribe(self, audio_path: str, *, language: str) -> tuple[list[_WhisperSegment], object]:
        """Transcribe an audio file path and return ``(segments, info)``."""
        ...


class _WhisperModelFactory(Protocol):
    """Minimal structural view of the faster-whisper ``WhisperModel`` class."""

    def __call__(
        self,
        model_size_or_path: str,
        *,
        device: str,
        compute_type: str,
    ) -> _WhisperModelInstance:
        """Build a local Whisper model instance."""
        ...


WhisperModel = cast(
    "_WhisperModelFactory | None",
    _faster_whisper.WhisperModel if _faster_whisper is not None else None,
)

logger = logging.getLogger(__name__)

_TRUTHY = {"1", "true", "yes", "on"}
_LOCAL_TTS_BACKENDS = {"pyttsx3", "sapi"}
_LOCAL_STT_BACKENDS = {"faster_whisper"}


def _is_truthy(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in _TRUTHY


class VoiceBridge:
    """Strictly local TTS speaker and explicit-file STT transcriber (no microphone capture)."""

    def __init__(self, max_queue_size: int = 50) -> None:
        """Initialize the voice bridge."""
        self.tts_enabled = _is_truthy("TTS_ENABLED")
        self.stt_enabled = _is_truthy("STT_ENABLED")
        self.tts_backend = os.getenv("TTS_BACKEND", "").strip().lower()
        self.tts_voice = os.getenv("TTS_VOICE", "").strip()
        self.stt_backend = os.getenv("STT_BACKEND", "faster_whisper").strip().lower()
        self.stt_model = os.getenv("STT_MODEL", "tiny").strip() or "tiny"
        self.stt_lang = os.getenv("STT_LANG", "en").strip() or "en"

        self._tts_queue: queue.Queue[str] = queue.Queue(maxsize=max_queue_size)
        self._stt_queue: queue.Queue[ChatMessage] = queue.Queue(maxsize=max_queue_size)
        self._stop_event = threading.Event()
        self._tts_thread: threading.Thread | None = None

    def _resolved_tts_backend(self) -> str:
        if self.tts_backend:
            if self.tts_backend not in _LOCAL_TTS_BACKENDS:
                msg = (
                    f"Unsupported TTS backend {self.tts_backend!r}: only local backends "
                    f"({', '.join(sorted(_LOCAL_TTS_BACKENDS))}) are allowed."
                )
                raise RuntimeError(
                    msg,
                )
            return self.tts_backend
        if pyttsx3_module is not None:
            return "pyttsx3"
        if os.name == "nt":
            return "sapi"
        return ""

    @property
    def can_speak(self) -> bool:
        """Can speak."""
        if not self.tts_enabled:
            return False
        if self.tts_backend and self.tts_backend not in _LOCAL_TTS_BACKENDS:
            return False
        backend = self.tts_backend or (
            "pyttsx3" if pyttsx3_module is not None else ("sapi" if os.name == "nt" else "")
        )
        if backend == "pyttsx3":
            return pyttsx3_module is not None
        if backend == "sapi":
            return os.name == "nt"
        return False

    @property
    def can_listen(self) -> bool:
        """Can listen."""
        if not self.stt_enabled:
            return False
        return self.stt_backend == "faster_whisper" and WhisperModel is not None

    def _require_local_tts(self) -> str:
        backend = self._resolved_tts_backend()
        if backend == "pyttsx3":
            if pyttsx3_module is None:
                msg = (
                    "Local TTS backend 'pyttsx3' is not installed. "
                    "Install pyttsx3 locally; cloud fallbacks are disabled."
                )
                raise RuntimeError(
                    msg,
                )
            return backend
        if backend == "sapi":
            if os.name != "nt":
                msg = (
                    "Local TTS backend 'sapi' is only available on Windows. "
                    "Cloud fallbacks are disabled."
                )
                raise RuntimeError(
                    msg,
                )
            return backend
        msg = (
            "No local TTS backend is available. Install pyttsx3 or use Windows SAPI; "
            "cloud fallbacks are disabled."
        )
        raise RuntimeError(
            msg,
        )

    def _require_local_stt(self) -> None:
        if self.stt_backend not in _LOCAL_STT_BACKENDS:
            msg = (
                f"Unsupported STT backend {self.stt_backend!r}: only local backend "
                "'faster_whisper' is allowed. Cloud fallbacks are disabled."
            )
            raise RuntimeError(
                msg,
            )
        if WhisperModel is None:
            msg = (
                "Local STT model library 'faster_whisper' is not installed. "
                "Install faster-whisper and download a local model; cloud fallbacks are disabled."
            )
            raise RuntimeError(
                msg,
            )
        # If the user supplied an explicit filesystem path for the model, verify it exists.
        if ("/" in self.stt_model or "\\" in self.stt_model) and not Path(
            self.stt_model,
        ).exists():
            msg = f"Local STT model path does not exist: {self.stt_model}"
            raise FileNotFoundError(
                msg,
            )

    def start(self) -> None:
        """Start local TTS worker or validate STT file transcription; fail loudly if missing."""
        if self.tts_enabled:
            self._require_local_tts()
        if self.stt_enabled:
            self._require_local_stt()
        if self.tts_enabled and self._tts_thread is None:
            stop_event = threading.Event()
            self._stop_event = stop_event
            self._tts_thread = threading.Thread(
                target=self._tts_loop,
                args=(stop_event,),
                daemon=True,
                name="voice-tts",
            )
            self._tts_thread.start()

    def stop(self) -> None:
        """Signal local voice worker threads to stop and wait briefly for them."""
        self._stop_event.set()
        thread = self._tts_thread
        self._tts_thread = None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)

    def speak_async(self, text: str) -> bool:
        """Queue text for asynchronous local speech synthesis; returns False if skipped."""
        clean = text.strip()
        if not self.can_speak or not clean:
            return False
        try:
            self._tts_queue.put_nowait(clean[:400])
            return True  # noqa: TRY300 - return inside try is intentional; else-clause split would reduce clarity
        except queue.Full:
            return False

    def speak(self, text: str) -> bool:
        """Synthesize speech locally and synchronously; raises RuntimeError if unavailable."""
        clean = text.strip()
        if not clean:
            return False
        if not self.tts_enabled:
            return False
        backend = self._require_local_tts()
        try:
            if backend == "pyttsx3" and pyttsx3_module is not None:
                engine = pyttsx3_module.init()
                if self.tts_voice:
                    engine.setProperty("voice", self.tts_voice)
                engine.say(clean)
                engine.runAndWait()
                return True
            if backend == "sapi" and os.name == "nt":
                escaped = clean.replace("'", "''")
                script = (
                    "Add-Type -AssemblyName System.Speech; "
                    "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                    f"$s.Speak('{escaped}')"
                )
                result = subprocess.run(  # noqa: S603 - subprocess args are validated and constructed in-repo
                    ["powershell", "-NoProfile", "-Command", script],  # noqa: S607 - partial path refers to a validated/installed executable
                    check=False,
                    timeout=20,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                if result.returncode != 0:
                    msg = f"Windows SAPI TTS exited with code {result.returncode}."
                    raise RuntimeError(msg)  # noqa: TRY301 - raise inside try is intentional (wrap/re-raise path)
                return True
        except RuntimeError:
            raise
        except Exception as e:
            msg = f"Local TTS synthesis failed ({backend}): {e}"
            raise RuntimeError(msg) from e
        msg = f"Local TTS backend {backend!r} is unavailable."
        raise RuntimeError(msg)

    def poll_messages(self, max_items: int = 5) -> list[ChatMessage]:
        """Drain up to max_items queued local voice messages (no microphone listener)."""
        items: list[ChatMessage] = []
        for _ in range(max_items):
            try:
                items.append(self._stt_queue.get_nowait())
            except queue.Empty:
                break
        return items

    def transcribe_file(self, audio_path: str) -> str:
        """Transcribe an explicit local audio file using the strictly local model."""
        if not audio_path:
            msg = "audio_path must not be empty."
            raise ValueError(msg)
        if not Path(audio_path).is_file():
            msg = f"Audio file not found: {audio_path}"
            raise FileNotFoundError(msg)
        self._require_local_stt()
        if WhisperModel is None:
            msg = "Local Whisper backend is unavailable."
            raise RuntimeError(msg)
        try:
            model = WhisperModel(self.stt_model, device="cpu", compute_type="int8")
            segments, _ = model.transcribe(audio_path, language=self.stt_lang)
            return " ".join(seg.text.strip() for seg in segments).strip()
        except Exception as e:
            msg = f"Local STT transcription failed: {e}"
            raise RuntimeError(msg) from e

    def _enqueue_stt(self, text: str) -> None:
        msg = ChatMessage(platform="voice", author="audio-file", text=text[:240])
        try:
            self._stt_queue.put_nowait(msg)
        except queue.Full:
            with contextlib.suppress(queue.Empty):
                self._stt_queue.get_nowait()
            with contextlib.suppress(queue.Full):
                self._stt_queue.put_nowait(msg)

    def _tts_loop(self, stop_event: threading.Event) -> None:
        while not stop_event.is_set():
            try:
                text = self._tts_queue.get(timeout=0.5)
            except queue.Empty:
                continue
            self.speak(text)
