"""Optional TTS (Text-to-Speech) and STT (Speech-to-Text) bridge.

Configured entirely through environment variables so nothing activates unless set:
- TTS_ENABLED          Set to 1/true/yes/on to enable TTS output
- TTS_BACKEND          "pyttsx3", "sapi" (Windows built-in), or "openai"
                       (auto-selects pyttsx3 if installed, else sapi on Windows)
- TTS_VOICE            Optional voice name/ID for the selected backend
- OPENAI_API_KEY       Used when TTS_BACKEND=openai or STT_BACKEND=openai
- OPENAI_API_BASE      Optional base URL override (default https://api.openai.com/v1)
- STT_ENABLED          Set to 1/true/yes/on to enable microphone STT listener
- STT_BACKEND          "speech_recognition" (default) or "faster_whisper"
- STT_LANG             BCP-47 language code for recognition (default "en-US")
"""
from __future__ import annotations

import json
import logging
import os
import queue
import subprocess
import threading
import urllib.error
import urllib.request

from .stream_chat import ChatMessage

try:
    import pyttsx3
except ImportError:
    pyttsx3 = None

try:
    import speech_recognition as sr
except ImportError:
    sr = None

try:
    from faster_whisper import WhisperModel
except ImportError:
    WhisperModel = None

logger = logging.getLogger(__name__)

_TRUTHY = {"1", "true", "yes", "on"}
_USER_AGENT = "AI-Coding-ASMR-Studio/1.0"


def _is_truthy(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in _TRUTHY


class VoiceBridge:
    """Queued TTS speaker and optional background STT listener."""

    def __init__(self, max_queue_size: int = 50):
        self.tts_enabled = _is_truthy("TTS_ENABLED")
        self.stt_enabled = _is_truthy("STT_ENABLED")
        self.tts_backend = os.getenv("TTS_BACKEND", "").strip().lower()
        self.tts_voice = os.getenv("TTS_VOICE", "").strip()
        self.stt_backend = os.getenv("STT_BACKEND", "speech_recognition").strip().lower()
        self.stt_lang = os.getenv("STT_LANG", "en-US").strip() or "en-US"
        self.openai_api_key = os.getenv("OPENAI_API_KEY", "").strip()
        self.openai_api_base = os.getenv("OPENAI_API_BASE", "https://api.openai.com/v1").strip().rstrip("/")

        self._tts_queue: queue.Queue[str] = queue.Queue(maxsize=max_queue_size)
        self._stt_queue: queue.Queue[ChatMessage] = queue.Queue(maxsize=max_queue_size)
        self._stop_event = threading.Event()
        self._tts_thread: threading.Thread | None = None
        self._stt_thread: threading.Thread | None = None

    def _resolved_tts_backend(self) -> str:
        if self.tts_backend:
            return self.tts_backend
        if pyttsx3 is not None:
            return "pyttsx3"
        if os.name == "nt":
            return "sapi"
        if self.openai_api_key:
            return "openai"
        return ""

    @property
    def can_speak(self) -> bool:
        if not self.tts_enabled:
            return False
        backend = self._resolved_tts_backend()
        if backend == "pyttsx3":
            return pyttsx3 is not None
        if backend == "sapi":
            return os.name == "nt"
        if backend == "openai":
            return bool(self.openai_api_key)
        return False

    @property
    def can_listen(self) -> bool:
        if not self.stt_enabled:
            return False
        if self.stt_backend == "faster_whisper":
            return WhisperModel is not None
        return sr is not None

    def start(self) -> None:
        """Start TTS and/or STT worker threads when enabled and supported."""
        self._stop_event.clear()
        if self.can_speak and self._tts_thread is None:
            self._tts_thread = threading.Thread(target=self._tts_loop, daemon=True, name="voice-tts")
            self._tts_thread.start()
        if self.can_listen and self._stt_thread is None:
            self._stt_thread = threading.Thread(target=self._stt_loop, daemon=True, name="voice-stt")
            self._stt_thread.start()

    def stop(self) -> None:
        """Signal TTS and STT worker threads to stop."""
        self._stop_event.set()
        self._tts_thread = None
        self._stt_thread = None

    def speak_async(self, text: str) -> bool:
        """Queue text for asynchronous speech synthesis; returns False if skipped."""
        clean = text.strip()
        if not self.can_speak or not clean:
            return False
        try:
            self._tts_queue.put_nowait(clean[:400])
            return True
        except queue.Full:
            return False

    def speak(self, text: str) -> bool:
        """Synchronously synthesize a short utterance using the active backend."""
        clean = text.strip()
        if not self.can_speak or not clean:
            return False
        backend = self._resolved_tts_backend()
        try:
            if backend == "pyttsx3" and pyttsx3 is not None:
                engine = pyttsx3.init()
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
                subprocess.run(
                    ["powershell", "-NoProfile", "-Command", script],
                    check=False,
                    timeout=20,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return True
            if backend == "openai" and self.openai_api_key:
                return self._synthesize_openai(clean) is not None
        except Exception as e:  # noqa: BLE001 - optional voice output must never crash the app
            logger.debug("[voice_bridge] speak failed (%s): %s", backend, e)
        return False

    def _synthesize_openai(self, text: str) -> bytes | None:
        payload = json.dumps({
            "model": "gpt-4o-mini-tts",
            "input": text,
            "voice": self.tts_voice or "alloy",
        }).encode()
        req = urllib.request.Request(
            f"{self.openai_api_base}/audio/speech",
            data=payload,
            method="POST",
            headers={
                "Authorization": f"Bearer {self.openai_api_key}",
                "Content-Type": "application/json",
                "User-Agent": _USER_AGENT,
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=15.0) as resp:
                return bytes(resp.read())
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            logger.debug("[voice_bridge] OpenAI TTS request failed: %s", e)
            return None

    def poll_messages(self, max_items: int = 5) -> list[ChatMessage]:
        """Drain up to max_items transcribed voice messages without blocking."""
        items: list[ChatMessage] = []
        for _ in range(max_items):
            try:
                items.append(self._stt_queue.get_nowait())
            except queue.Empty:
                break
        return items

    def transcribe_file(self, audio_path: str) -> str | None:
        """Transcribe an audio file via the configured optional STT backend."""
        if not audio_path:
            return None
        try:
            if self.stt_backend == "faster_whisper" and WhisperModel is not None:
                model = WhisperModel("tiny", device="cpu", compute_type="int8")
                segments, _ = model.transcribe(audio_path)
                text = " ".join(seg.text.strip() for seg in segments).strip()
                return text or None
            if sr is not None:
                recognizer = sr.Recognizer()
                with sr.AudioFile(audio_path) as source:
                    audio = recognizer.record(source)
                text = recognizer.recognize_google(audio, language=self.stt_lang)
                return str(text).strip() or None
        except Exception as e:  # noqa: BLE001 - optional STT must degrade gracefully
            logger.debug("[voice_bridge] transcribe_file failed: %s", e)
        return None

    def _enqueue_stt(self, text: str) -> None:
        msg = ChatMessage(platform="voice", author="mic", text=text[:240])
        try:
            self._stt_queue.put_nowait(msg)
        except queue.Full:
            try:
                self._stt_queue.get_nowait()
            except queue.Empty:
                pass
            try:
                self._stt_queue.put_nowait(msg)
            except queue.Full:
                pass

    def _tts_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                text = self._tts_queue.get(timeout=0.5)
            except queue.Empty:
                continue
            self.speak(text)

    def _stt_loop(self) -> None:
        if sr is None:
            logger.info("[voice_bridge] STT listener requires SpeechRecognition installed.")
            return
        try:
            recognizer = sr.Recognizer()
            with sr.Microphone() as source:
                recognizer.adjust_for_ambient_noise(source, duration=0.5)
                while not self._stop_event.is_set():
                    try:
                        audio = recognizer.listen(source, timeout=1.0, phrase_time_limit=6.0)
                    except sr.WaitTimeoutError:
                        continue
                    try:
                        text = str(recognizer.recognize_google(audio, language=self.stt_lang)).strip()
                        if text:
                            self._enqueue_stt(text)
                    except Exception as e:  # noqa: BLE001 - ignore unrecognized speech or transient errors
                        logger.debug("[voice_bridge] STT phrase error: %s", e)
        except Exception as e:  # noqa: BLE001 - missing mic/PyAudio must never crash the app
            logger.debug("[voice_bridge] STT loop stopped: %s", e)
