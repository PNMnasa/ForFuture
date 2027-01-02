# pyright: reportPrivateUsage=false
"""Branch coverage tests for local voice, vision, VTube Studio, and OBS bridges."""

import asyncio
import base64
import json
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import TYPE_CHECKING, cast
from unittest.mock import MagicMock

import pytest

from dova.config import LOCAL_VISION_MODEL_PATH
from dova.integrations import obs_bridge, vision_bridge, voice_bridge, vtuber_bridge
from dova.integrations.obs_bridge import OBSBridge, _parse_scene_map, compute_obs_auth
from dova.integrations.vision_bridge import VisionBridge
from dova.integrations.voice_bridge import VoiceBridge
from dova.integrations.vtuber_bridge import VTubeStudioBridge
from dova.shared.json_utils import as_dict

if TYPE_CHECKING:
    import io
    from collections.abc import Callable, Coroutine

_REAL_SLEEP = asyncio.sleep


async def _fast_sleep(_delay: float) -> None:
    await _REAL_SLEEP(0)


class _FakeThread:
    def __init__(self) -> None:
        self.start_count = 0
        self.join_calls: list[float | None] = []

    def start(self) -> None:
        self.start_count += 1

    def join(self, timeout: float | None = None) -> None:
        self.join_calls.append(timeout)


class _FakeThreadFactory:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []
        self.thread = _FakeThread()

    def __call__(self, *_args: object, **kwargs: object) -> _FakeThread:
        self.calls.append(kwargs)
        return self.thread


class _FlipEvent(threading.Event):
    def __init__(self) -> None:
        super().__init__()
        self.calls = 0

    def is_set(self) -> bool:
        self.calls += 1
        return self.calls > 1


class _StopAfterSleep:
    def __init__(self, stop_event: threading.Event, after: int = 1) -> None:
        self._stop_event = stop_event
        self._after = after
        self.calls = 0

    async def __call__(self, _delay: float) -> None:
        await _REAL_SLEEP(0)
        self.calls += 1
        if self.calls >= self._after:
            self._stop_event.set()


class _AsyncWaitRecorder:
    def __init__(self, results: list[bool], *, default: bool = True) -> None:
        self._results = list(results)
        self._default = default
        self.calls: list[float] = []

    async def __call__(self, stop_event: threading.Event, seconds: float) -> bool:
        await _REAL_SLEEP(0)
        self.calls.append(seconds)
        result = self._results.pop(0) if self._results else self._default
        if result:
            stop_event.set()
        return result


class _FakeEventLoop:
    def __init__(self, error: BaseException | None = None) -> None:
        self._error = error
        self.run_calls: list[Coroutine[object, object, None]] = []
        self.closed = False

    def run_until_complete(self, coro: Coroutine[object, object, None]) -> None:
        self.run_calls.append(coro)
        coro.close()
        if self._error is not None:
            raise self._error

    def close(self) -> None:
        self.closed = True


def _json(payload: object) -> str:
    return json.dumps(payload)


# ---------------------------------------------------------------------------
# VoiceBridge
# ---------------------------------------------------------------------------

_VOICE_ENV_KEYS = (
    "TTS_ENABLED",
    "TTS_BACKEND",
    "TTS_VOICE",
    "STT_ENABLED",
    "STT_BACKEND",
    "STT_MODEL",
    "STT_LANG",
)


def _make_voice_bridge(
    monkeypatch: pytest.MonkeyPatch,
    env: dict[str, str] | None = None,
    *,
    max_queue_size: int = 50,
) -> VoiceBridge:
    for key in _VOICE_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    for key, value in (env or {}).items():
        monkeypatch.setenv(key, value)
    return VoiceBridge(max_queue_size=max_queue_size)


class TestVoiceBridgeCoverage:
    def test_env_parsing_truthy_and_defaults(self, monkeypatch: pytest.MonkeyPatch) -> None:
        bridge = _make_voice_bridge(
            monkeypatch,
            {
                "TTS_ENABLED": " YES ",
                "STT_ENABLED": "On",
                "TTS_BACKEND": " PYTTSX3 ",
                "TTS_VOICE": " Alice ",
                "STT_BACKEND": " Faster_Whisper ",
                "STT_MODEL": "   ",
                "STT_LANG": "  ",
            },
        )
        assert bridge.tts_enabled is True
        assert bridge.stt_enabled is True
        assert bridge.tts_backend == "pyttsx3"
        assert bridge.tts_voice == "Alice"
        assert bridge.stt_backend == "faster_whisper"
        assert bridge.stt_model == "tiny"
        assert bridge.stt_lang == "en"

        custom = _make_voice_bridge(
            monkeypatch,
            {
                "TTS_ENABLED": "maybe",
                "STT_ENABLED": "",
                "STT_MODEL": "base.en",
                "STT_LANG": "fr",
            },
        )
        assert custom.tts_enabled is False
        assert custom.stt_enabled is False
        assert custom.stt_model == "base.en"
        assert custom.stt_lang == "fr"

    def test_resolved_tts_backend_explicit(self, monkeypatch: pytest.MonkeyPatch) -> None:
        unsupported = _make_voice_bridge(monkeypatch, {"TTS_BACKEND": "openai"})
        with pytest.raises(RuntimeError, match="Unsupported TTS backend"):
            unsupported._resolved_tts_backend()

        assert (
            _make_voice_bridge(monkeypatch, {"TTS_BACKEND": "pyttsx3"})._resolved_tts_backend()
            == "pyttsx3"
        )
        assert (
            _make_voice_bridge(monkeypatch, {"TTS_BACKEND": "sapi"})._resolved_tts_backend()
            == "sapi"
        )

    def test_resolved_tts_backend_auto_detection(self, monkeypatch: pytest.MonkeyPatch) -> None:
        bridge = _make_voice_bridge(monkeypatch)
        monkeypatch.setattr(voice_bridge, "pyttsx3_module", object())
        monkeypatch.setattr(os, "name", "posix")
        assert bridge._resolved_tts_backend() == "pyttsx3"

        monkeypatch.setattr(voice_bridge, "pyttsx3_module", None)
        monkeypatch.setattr(os, "name", "nt")
        assert bridge._resolved_tts_backend() == "sapi"

        monkeypatch.setattr(os, "name", "posix")
        assert bridge._resolved_tts_backend() == ""

    def test_can_speak_branch_combinations(self, monkeypatch: pytest.MonkeyPatch) -> None:
        disabled = _make_voice_bridge(monkeypatch)
        assert disabled.can_speak is False

        unsupported = _make_voice_bridge(
            monkeypatch,
            {"TTS_ENABLED": "1", "TTS_BACKEND": "cloud"},
        )
        assert unsupported.can_speak is False

        explicit_pyttsx3 = _make_voice_bridge(
            monkeypatch,
            {"TTS_ENABLED": "1", "TTS_BACKEND": "pyttsx3"},
        )
        monkeypatch.setattr(voice_bridge, "pyttsx3_module", None)
        assert bool(explicit_pyttsx3.can_speak) is False
        monkeypatch.setattr(voice_bridge, "pyttsx3_module", object())
        assert bool(explicit_pyttsx3.can_speak) is True

        explicit_sapi = _make_voice_bridge(
            monkeypatch,
            {"TTS_ENABLED": "1", "TTS_BACKEND": "sapi"},
        )
        monkeypatch.setattr(os, "name", "nt")
        assert bool(explicit_sapi.can_speak) is True
        monkeypatch.setattr(os, "name", "posix")
        assert bool(explicit_sapi.can_speak) is False

        auto = _make_voice_bridge(monkeypatch, {"TTS_ENABLED": "1"})
        monkeypatch.setattr(voice_bridge, "pyttsx3_module", object())
        assert bool(auto.can_speak) is True
        monkeypatch.setattr(voice_bridge, "pyttsx3_module", None)
        monkeypatch.setattr(os, "name", "nt")
        assert bool(auto.can_speak) is True
        monkeypatch.setattr(os, "name", "posix")
        assert bool(auto.can_speak) is False

    def test_can_listen_branch_combinations(self, monkeypatch: pytest.MonkeyPatch) -> None:
        disabled = _make_voice_bridge(monkeypatch)
        assert disabled.can_listen is False

        unsupported = _make_voice_bridge(
            monkeypatch,
            {"STT_ENABLED": "1", "STT_BACKEND": "cloud"},
        )
        assert unsupported.can_listen is False

        bridge = _make_voice_bridge(
            monkeypatch,
            {"STT_ENABLED": "1", "STT_BACKEND": "faster_whisper"},
        )
        monkeypatch.setattr(voice_bridge, "WhisperModel", None)
        assert bridge.can_listen is False
        monkeypatch.setattr(voice_bridge, "WhisperModel", object())
        assert bridge.can_listen is True

    def test_require_local_tts_errors_and_success(self, monkeypatch: pytest.MonkeyPatch) -> None:
        no_pyttsx3 = _make_voice_bridge(monkeypatch, {"TTS_BACKEND": "pyttsx3"})
        monkeypatch.setattr(voice_bridge, "pyttsx3_module", None)
        with pytest.raises(RuntimeError, match="not installed"):
            no_pyttsx3._require_local_tts()

        sapi = _make_voice_bridge(monkeypatch, {"TTS_BACKEND": "sapi"})
        monkeypatch.setattr(os, "name", "posix")
        with pytest.raises(RuntimeError, match="only available on Windows"):
            sapi._require_local_tts()

        auto = _make_voice_bridge(monkeypatch)
        monkeypatch.setattr(voice_bridge, "pyttsx3_module", None)
        monkeypatch.setattr(os, "name", "posix")
        with pytest.raises(RuntimeError, match="No local TTS backend"):
            auto._require_local_tts()

        monkeypatch.setattr(voice_bridge, "pyttsx3_module", object())
        assert no_pyttsx3._require_local_tts() == "pyttsx3"
        monkeypatch.setattr(os, "name", "nt")
        assert sapi._require_local_tts() == "sapi"

    def test_require_local_stt_validation(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        unsupported = _make_voice_bridge(monkeypatch, {"STT_BACKEND": "google"})
        with pytest.raises(RuntimeError, match="Unsupported STT backend"):
            unsupported._require_local_stt()

        bridge = _make_voice_bridge(monkeypatch)
        monkeypatch.setattr(voice_bridge, "WhisperModel", None)
        with pytest.raises(RuntimeError, match="not installed"):
            bridge._require_local_stt()

        monkeypatch.setattr(voice_bridge, "WhisperModel", object())
        missing = _make_voice_bridge(
            monkeypatch,
            {"STT_MODEL": str(tmp_path / "missing-model")},
        )
        with pytest.raises(FileNotFoundError, match="does not exist"):
            missing._require_local_stt()

        model_dir = tmp_path / "whisper-model"
        model_dir.mkdir()
        existing = _make_voice_bridge(monkeypatch, {"STT_MODEL": str(model_dir)})
        existing._require_local_stt()
        simple_name = _make_voice_bridge(monkeypatch, {"STT_MODEL": "tiny"})
        simple_name._require_local_stt()

    def test_start_validation_and_thread_lifecycle(self, monkeypatch: pytest.MonkeyPatch) -> None:
        invalid_tts = _make_voice_bridge(
            monkeypatch,
            {"TTS_ENABLED": "1", "TTS_BACKEND": "openai"},
        )
        with pytest.raises(RuntimeError, match="Unsupported TTS backend"):
            invalid_tts.start()

        invalid_stt = _make_voice_bridge(
            monkeypatch,
            {"STT_ENABLED": "1", "STT_BACKEND": "google"},
        )
        with pytest.raises(RuntimeError, match="Unsupported STT backend"):
            invalid_stt.start()

        disabled = _make_voice_bridge(monkeypatch)
        factory = _FakeThreadFactory()
        monkeypatch.setattr(threading, "Thread", factory)
        disabled.start()
        assert factory.calls == []

        bridge = _make_voice_bridge(
            monkeypatch,
            {"TTS_ENABLED": "1", "TTS_BACKEND": "pyttsx3"},
        )
        monkeypatch.setattr(voice_bridge, "pyttsx3_module", object())
        bridge.start()
        assert len(factory.calls) == 1
        call = factory.calls[0]
        assert call["target"] == bridge._tts_loop
        assert call["name"] == "voice-tts"
        assert call["daemon"] is True
        args = cast("tuple[object, ...]", call["args"])
        assert args[0] is bridge._stop_event
        assert factory.thread.start_count == 1

        bridge.start()
        assert len(factory.calls) == 1

        bridge.stop()
        assert bridge._stop_event.is_set()
        assert factory.thread.join_calls == [2.0]
        assert bridge._tts_thread is None

    def test_stop_skips_join_for_current_thread(self, monkeypatch: pytest.MonkeyPatch) -> None:
        bridge = _make_voice_bridge(monkeypatch)
        fake_thread = _FakeThread()
        bridge._tts_thread = cast("threading.Thread", fake_thread)
        monkeypatch.setattr(threading, "current_thread", lambda: fake_thread)
        bridge.stop()
        assert bridge._stop_event.is_set()
        assert fake_thread.join_calls == []
        bridge.stop()
        assert bool(bridge._tts_thread is None)

    def test_speak_async_paths(self, monkeypatch: pytest.MonkeyPatch) -> None:
        disabled = _make_voice_bridge(monkeypatch)
        assert disabled.speak_async("hello") is False

        bridge = _make_voice_bridge(
            monkeypatch,
            {"TTS_ENABLED": "1", "TTS_BACKEND": "pyttsx3"},
            max_queue_size=1,
        )
        monkeypatch.setattr(voice_bridge, "pyttsx3_module", object())
        assert bridge.speak_async("   ") is False
        long_text = f"  {'x' * 450}  "
        assert bridge.speak_async(long_text) is True
        assert bridge.speak_async("second") is False
        queued = bridge._tts_queue.get_nowait()
        assert len(queued) == 400
        assert queued == "x" * 400

    def test_speak_disabled_empty_and_missing_backend(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        disabled = _make_voice_bridge(monkeypatch)
        assert disabled.speak("   ") is False
        assert disabled.speak("hello") is False

        bridge = _make_voice_bridge(monkeypatch, {"TTS_ENABLED": "1"})
        monkeypatch.setattr(voice_bridge, "pyttsx3_module", None)
        monkeypatch.setattr(os, "name", "posix")
        with pytest.raises(RuntimeError, match="No local TTS backend"):
            bridge.speak("hello")

    def test_speak_pyttsx3_success_with_and_without_voice(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        engine = MagicMock()
        fake_module = MagicMock()
        fake_module.init.return_value = engine
        monkeypatch.setattr(voice_bridge, "pyttsx3_module", fake_module)

        with_voice = _make_voice_bridge(
            monkeypatch,
            {"TTS_ENABLED": "1", "TTS_BACKEND": "pyttsx3", "TTS_VOICE": "Voice A"},
        )
        assert with_voice.speak("hello") is True
        engine.setProperty.assert_called_once_with("voice", "Voice A")
        engine.say.assert_called_once_with("hello")
        engine.runAndWait.assert_called_once_with()

        engine.reset_mock()
        fake_module.init.reset_mock()
        without_voice = _make_voice_bridge(
            monkeypatch,
            {"TTS_ENABLED": "1", "TTS_BACKEND": "pyttsx3"},
        )
        assert without_voice.speak("world") is True
        engine.setProperty.assert_not_called()
        engine.say.assert_called_once_with("world")
        engine.runAndWait.assert_called_once_with()

    def test_speak_pyttsx3_errors_and_fallback(self, monkeypatch: pytest.MonkeyPatch) -> None:
        engine = MagicMock()
        fake_module = MagicMock()
        fake_module.init.return_value = engine
        monkeypatch.setattr(voice_bridge, "pyttsx3_module", fake_module)

        bridge = _make_voice_bridge(
            monkeypatch,
            {"TTS_ENABLED": "1", "TTS_BACKEND": "pyttsx3"},
        )
        engine.runAndWait.side_effect = ValueError("synth broke")
        with pytest.raises(RuntimeError, match="synth broke"):
            bridge.speak("hello")

        native_error = RuntimeError("native failure")
        engine.runAndWait.side_effect = native_error
        with pytest.raises(RuntimeError, match=r"^native failure$"):
            bridge.speak("hello")

        monkeypatch.setattr(voice_bridge, "pyttsx3_module", None)

        def _return_pyttsx3() -> str:
            return "pyttsx3"

        monkeypatch.setattr(bridge, "_require_local_tts", _return_pyttsx3)
        with pytest.raises(RuntimeError, match="unavailable"):
            bridge.speak("hello")

        def _return_sapi() -> str:
            return "sapi"

        monkeypatch.setattr(bridge, "_require_local_tts", _return_sapi)
        monkeypatch.setattr(os, "name", "posix")
        with pytest.raises(RuntimeError, match="unavailable"):
            bridge.speak("hello")

    def test_speak_sapi_subprocess_paths(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(os, "name", "nt")
        bridge = _make_voice_bridge(
            monkeypatch,
            {"TTS_ENABLED": "1", "TTS_BACKEND": "sapi"},
        )
        recorded: list[tuple[tuple[object, ...], dict[str, object]]] = []

        def _ok_run(*args: object, **kwargs: object) -> SimpleNamespace:
            recorded.append((args, kwargs))
            return SimpleNamespace(returncode=0)

        monkeypatch.setattr(subprocess, "run", _ok_run)
        assert bridge.speak("it's ok") is True
        assert len(recorded) == 1
        call_args, call_kwargs = recorded[0]
        command = cast("list[str]", call_args[0])
        assert command[:3] == ["powershell", "-NoProfile", "-Command"]
        assert "$s.Speak('it''s ok')" in command[3]
        assert call_kwargs["check"] is False
        assert call_kwargs["timeout"] == 20
        assert call_kwargs["stdout"] == subprocess.DEVNULL
        assert call_kwargs["stderr"] == subprocess.DEVNULL

        def _nonzero_run(*_args: object, **_kwargs: object) -> SimpleNamespace:
            return SimpleNamespace(returncode=7)

        monkeypatch.setattr(subprocess, "run", _nonzero_run)
        with pytest.raises(RuntimeError, match="exited with code 7"):
            bridge.speak("hello")

        run_error = OSError("powershell missing")

        def _failing_run(*_args: object, **_kwargs: object) -> SimpleNamespace:
            raise run_error

        monkeypatch.setattr(subprocess, "run", _failing_run)
        with pytest.raises(RuntimeError, match="powershell missing"):
            bridge.speak("hello")

    def test_poll_messages_and_enqueue_stt(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        bridge = _make_voice_bridge(monkeypatch, max_queue_size=5)
        assert bridge.poll_messages() == []
        bridge._enqueue_stt("x" * 300)
        bridge._enqueue_stt("second")
        first_batch = bridge.poll_messages(max_items=1)
        assert len(first_batch) == 1
        assert first_batch[0].platform == "voice"
        assert first_batch[0].author == "audio-file"
        assert len(first_batch[0].text) == 240
        second_batch = bridge.poll_messages()
        assert [msg.text for msg in second_batch] == ["second"]
        assert bridge.poll_messages() == []

        tiny = _make_voice_bridge(monkeypatch, max_queue_size=1)
        tiny._enqueue_stt("first")
        tiny._enqueue_stt("newest")
        remaining = tiny.poll_messages()
        assert [msg.text for msg in remaining] == ["newest"]

    def test_transcribe_file_validation_and_missing_model(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        bridge = _make_voice_bridge(monkeypatch)
        with pytest.raises(ValueError, match="must not be empty"):
            bridge.transcribe_file("")
        with pytest.raises(FileNotFoundError, match="Audio file not found"):
            bridge.transcribe_file(str(tmp_path / "missing.wav"))

        audio = tmp_path / "clip.wav"
        audio.write_bytes(b"RIFFfake")
        unsupported = _make_voice_bridge(monkeypatch, {"STT_BACKEND": "google"})
        with pytest.raises(RuntimeError, match="Unsupported STT backend"):
            unsupported.transcribe_file(str(audio))

        monkeypatch.setattr(voice_bridge, "WhisperModel", None)
        no_library = _make_voice_bridge(monkeypatch)
        with pytest.raises(RuntimeError, match="not installed"):
            no_library.transcribe_file(str(audio))

        def _skip_require() -> None:
            return None

        monkeypatch.setattr(no_library, "_require_local_stt", _skip_require)
        with pytest.raises(RuntimeError, match="unavailable"):
            no_library.transcribe_file(str(audio))

        monkeypatch.setattr(voice_bridge, "WhisperModel", MagicMock())
        missing_model = _make_voice_bridge(
            monkeypatch,
            {"STT_MODEL": str(tmp_path / "missing-model")},
        )
        with pytest.raises(FileNotFoundError, match="does not exist"):
            missing_model.transcribe_file(str(audio))

    def test_transcribe_file_success_empty_and_failure(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        audio = tmp_path / "clip.wav"
        audio.write_bytes(b"RIFFfake")
        model = MagicMock()
        model.transcribe.return_value = (
            [SimpleNamespace(text=" hello "), SimpleNamespace(text="world ")],
            object(),
        )
        factory = MagicMock(return_value=model)
        monkeypatch.setattr(voice_bridge, "WhisperModel", factory)
        bridge = _make_voice_bridge(
            monkeypatch,
            {"STT_MODEL": "tiny", "STT_LANG": "es"},
        )
        assert bridge.transcribe_file(str(audio)) == "hello world"
        factory.assert_called_once_with("tiny", device="cpu", compute_type="int8")
        model.transcribe.assert_called_once_with(str(audio), language="es")

        model.transcribe.reset_mock()
        model.transcribe.return_value = ([], None)
        assert bridge.transcribe_file(str(audio)) == ""

        model.transcribe.side_effect = ValueError("bad audio")
        with pytest.raises(RuntimeError, match="bad audio"):
            bridge.transcribe_file(str(audio))

    def test_tts_loop_empty_and_queued(self, monkeypatch: pytest.MonkeyPatch) -> None:
        bridge = _make_voice_bridge(monkeypatch)
        stop_event = threading.Event()

        def _empty_get(*, timeout: float) -> str:
            del timeout
            stop_event.set()
            raise queue.Empty

        monkeypatch.setattr(bridge._tts_queue, "get", _empty_get)
        bridge._tts_loop(stop_event)
        assert stop_event.is_set()

        queued = _make_voice_bridge(monkeypatch)
        stop_event = threading.Event()
        spoken: list[str] = []

        def _fake_speak(text: str) -> bool:
            spoken.append(text)
            stop_event.set()
            return True

        monkeypatch.setattr(queued, "speak", _fake_speak)
        queued._tts_queue.put_nowait("hello")
        queued._tts_loop(stop_event)
        assert spoken == ["hello"]


# ---------------------------------------------------------------------------
# VisionBridge
# ---------------------------------------------------------------------------

_VISION_ENV_KEYS = ("VISION_ENABLED", "VISION_MODEL_PATH", "VISION_POLL_INTERVAL_SEC")


def _make_vision_bridge(
    monkeypatch: pytest.MonkeyPatch,
    env: dict[str, str] | None = None,
    *,
    max_queue_size: int = 20,
) -> VisionBridge:
    for key in _VISION_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    for key, value in (env or {}).items():
        monkeypatch.setenv(key, value)
    return VisionBridge(max_queue_size=max_queue_size)


class _FakeMSSContext:
    def __init__(self, screenshotter: object) -> None:
        self._screenshotter = screenshotter

    def __enter__(self) -> object:
        return self._screenshotter

    def __exit__(self, *_args: object) -> None:
        return None


class _FakeImage:
    def __init__(self, payload: bytes = b"png-bytes") -> None:
        self._payload = payload
        self.formats: list[str | None] = []

    def save(self, fp: io.BytesIO, *, format: str | None = None) -> None:  # noqa: A002 - mirrors Pillow Image.save keyword
        self.formats.append(format)
        fp.write(self._payload)


class _FakeLlamaInstance:
    def __init__(self, factory: _FakeLlamaFactory) -> None:
        self._factory = factory
        self.completion_calls: list[dict[str, object]] = []

    def create_chat_completion(self, **kwargs: object) -> object:
        self.completion_calls.append(kwargs)
        if self._factory.error is not None:
            raise self._factory.error
        return self._factory.result


class _FakeLlamaFactory:
    def __init__(self, result: object = None) -> None:
        self.result = result
        self.error: Exception | None = None
        self.init_calls: list[tuple[tuple[object, ...], dict[str, object]]] = []
        self.instances: list[_FakeLlamaInstance] = []

    def __call__(self, *args: object, **kwargs: object) -> _FakeLlamaInstance:
        self.init_calls.append((args, kwargs))
        instance = _FakeLlamaInstance(self)
        self.instances.append(instance)
        return instance


class _FakeLlamaCppModule(ModuleType):
    Llama: _FakeLlamaFactory


def _install_fake_llama(monkeypatch: pytest.MonkeyPatch, factory: _FakeLlamaFactory) -> None:
    module = _FakeLlamaCppModule("llama_cpp")
    module.Llama = factory
    monkeypatch.setitem(sys.modules, "llama_cpp", module)


class TestVisionBridgeCoverage:
    def test_env_parsing_and_interval_validation(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        model = tmp_path / "vision.gguf"
        bridge = _make_vision_bridge(
            monkeypatch,
            {
                "VISION_ENABLED": " YES ",
                "VISION_MODEL_PATH": str(model),
                "VISION_POLL_INTERVAL_SEC": " 42 ",
            },
        )
        assert bridge.enabled is True
        assert bridge.model_path == model
        assert bridge.poll_interval_sec == 42.0

        default = _make_vision_bridge(monkeypatch)
        assert default.enabled is False
        assert default.model_path == LOCAL_VISION_MODEL_PATH
        assert default.poll_interval_sec == 60.0

        invalid = _make_vision_bridge(
            monkeypatch,
            {"VISION_POLL_INTERVAL_SEC": "not-a-number"},
        )
        assert invalid.poll_interval_sec == 60.0
        low = _make_vision_bridge(monkeypatch, {"VISION_POLL_INTERVAL_SEC": "2"})
        assert low.poll_interval_sec == 15.0
        high = _make_vision_bridge(monkeypatch, {"VISION_POLL_INTERVAL_SEC": "90"})
        assert high.poll_interval_sec == 90.0

        expanded = _make_vision_bridge(
            monkeypatch,
            {"VISION_MODEL_PATH": "~/vision-model.gguf"},
        )
        assert expanded.model_path == Path("~/vision-model.gguf").expanduser()

    def test_capabilities_and_activity(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        model = tmp_path / "vision.gguf"
        bridge = _make_vision_bridge(monkeypatch)
        monkeypatch.setattr(vision_bridge, "mss_module", None)
        monkeypatch.setattr(vision_bridge, "image_grab", None)
        assert bool(bridge.can_capture) is False
        assert bool(bridge.can_describe) is False

        monkeypatch.setattr(vision_bridge, "mss_module", object())
        assert bool(bridge.can_capture) is True
        monkeypatch.setattr(vision_bridge, "mss_module", None)
        monkeypatch.setattr(vision_bridge, "image_grab", object())
        assert bool(bridge.can_capture) is True

        model.write_bytes(b"gguf")
        monkeypatch.setenv("VISION_MODEL_PATH", str(model))
        monkeypatch.delenv("VISION_ENABLED", raising=False)
        disabled = VisionBridge()
        assert bool(disabled.can_describe) is True
        assert bool(disabled.is_active) is False

        monkeypatch.setenv("VISION_ENABLED", "1")
        enabled = VisionBridge()
        assert bool(enabled.is_active) is True

        monkeypatch.setattr(vision_bridge, "mss_module", None)
        monkeypatch.setattr(vision_bridge, "image_grab", None)
        assert bool(enabled.is_active) is False

        monkeypatch.setattr(vision_bridge, "mss_module", object())
        model.unlink()
        assert bool(enabled.is_active) is False

    def test_require_local_runtime(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        model = tmp_path / "vision.gguf"
        bridge = _make_vision_bridge(
            monkeypatch,
            {"VISION_ENABLED": "1", "VISION_MODEL_PATH": str(model)},
        )
        monkeypatch.setattr(vision_bridge, "mss_module", None)
        monkeypatch.setattr(vision_bridge, "image_grab", None)
        with pytest.raises(RuntimeError, match="dependency is missing"):
            bridge._require_local_runtime()

        monkeypatch.setattr(vision_bridge, "mss_module", object())
        with pytest.raises(FileNotFoundError, match="Local vision model file is missing"):
            bridge._require_local_runtime()

        model.write_bytes(b"gguf")
        bridge._require_local_runtime()

    def test_start_stop_thread_lifecycle(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        model = tmp_path / "vision.gguf"
        model.write_bytes(b"gguf")
        factory = _FakeThreadFactory()
        monkeypatch.setattr(threading, "Thread", factory)

        disabled = _make_vision_bridge(monkeypatch)
        disabled.start()
        assert factory.calls == []

        missing = _make_vision_bridge(
            monkeypatch,
            {"VISION_ENABLED": "1", "VISION_MODEL_PATH": str(tmp_path / "missing.gguf")},
        )
        monkeypatch.setattr(vision_bridge, "mss_module", object())
        with pytest.raises(FileNotFoundError, match="Local vision model file is missing"):
            missing.start()

        bridge = _make_vision_bridge(
            monkeypatch,
            {"VISION_ENABLED": "1", "VISION_MODEL_PATH": str(model)},
        )
        bridge.start()
        assert len(factory.calls) == 1
        call = factory.calls[0]
        assert call["target"] == bridge._poll_loop
        assert call["name"] == "vision-poll"
        assert call["daemon"] is True
        args = cast("tuple[object, ...]", call["args"])
        assert args[0] is bridge._stop_event
        assert factory.thread.start_count == 1

        bridge.start()
        assert len(factory.calls) == 1

        bridge.stop()
        assert bridge._stop_event.is_set()
        assert factory.thread.join_calls == [2.0]
        assert bridge._thread is None

        current = _make_vision_bridge(monkeypatch)
        fake_thread = _FakeThread()
        current._thread = cast("threading.Thread", fake_thread)
        monkeypatch.setattr(threading, "current_thread", lambda: fake_thread)
        current.stop()
        assert fake_thread.join_calls == []
        assert current._thread is None

    def test_poll_messages_and_enqueue_full(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        bridge = _make_vision_bridge(monkeypatch, max_queue_size=2)
        assert bridge.poll_messages() == []
        bridge._enqueue("first")
        bridge._enqueue("second")
        one = bridge.poll_messages(max_items=1)
        assert len(one) == 1
        assert one[0].platform == "vision"
        assert one[0].author == "eye"
        assert one[0].text == "first"
        rest = bridge.poll_messages()
        assert [msg.text for msg in rest] == ["second"]
        assert bridge.poll_messages() == []

        tiny = _make_vision_bridge(monkeypatch, max_queue_size=1)
        tiny._enqueue("old")
        tiny._enqueue("x" * 300)
        remaining = tiny.poll_messages()
        assert len(remaining) == 1
        assert len(remaining[0].text) == 240
        assert remaining[0].text == "x" * 240

    def test_capture_screen_png_no_capture_and_mss_monitors(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        bridge = _make_vision_bridge(monkeypatch)
        monkeypatch.setattr(vision_bridge, "mss_module", None)
        monkeypatch.setattr(vision_bridge, "image_grab", None)
        with pytest.raises(RuntimeError, match="dependency is missing"):
            bridge.capture_screen_png()

        grab_calls: list[object] = []
        to_png_calls: list[tuple[object, object]] = []

        def _grab(monitor: object) -> SimpleNamespace:
            grab_calls.append(monitor)
            return SimpleNamespace(rgb=b"rgb-data", size=(2, 3))

        def _to_png(rgb: object, size: object) -> bytes:
            to_png_calls.append((rgb, size))
            return b"raw-png"

        monitors_two = [{"left": 0}, {"left": 1920}]
        sct_two = SimpleNamespace(monitors=monitors_two, grab=_grab)
        fake_mss = SimpleNamespace(
            mss=lambda: _FakeMSSContext(sct_two),
            tools=SimpleNamespace(to_png=_to_png),
        )
        monkeypatch.setattr(vision_bridge, "mss_module", fake_mss)
        assert bridge.capture_screen_png() == b"raw-png"
        assert grab_calls == [monitors_two[1]]
        assert to_png_calls == [(b"rgb-data", (2, 3))]

        grab_calls.clear()
        to_png_calls.clear()
        monitors_one = [{"left": 0}]
        sct_one = SimpleNamespace(monitors=monitors_one, grab=_grab)
        fake_mss_one = SimpleNamespace(
            mss=lambda: _FakeMSSContext(sct_one),
            tools=SimpleNamespace(to_png=_to_png),
        )
        monkeypatch.setattr(vision_bridge, "mss_module", fake_mss_one)
        assert bridge.capture_screen_png() == b"raw-png"
        assert grab_calls == [monitors_one[0]]

    def test_capture_screen_png_errors_and_image_grab(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        bridge = _make_vision_bridge(monkeypatch)
        grab_error = ValueError("grab fail")

        def _failing_grab(_monitor: object) -> object:
            raise grab_error

        bad_sct = SimpleNamespace(monitors=[{}, {}], grab=_failing_grab)

        def _empty_to_png(*_args: object) -> bytes:
            return b""

        bad_mss = SimpleNamespace(
            mss=lambda: _FakeMSSContext(bad_sct),
            tools=SimpleNamespace(to_png=_empty_to_png),
        )
        monkeypatch.setattr(vision_bridge, "mss_module", bad_mss)
        with pytest.raises(RuntimeError, match="Local screen capture failed: grab fail"):
            bridge.capture_screen_png()

        image = _FakeImage(b"image-png")
        fake_image_grab = SimpleNamespace(grab=lambda: image)
        monkeypatch.setattr(vision_bridge, "mss_module", None)
        monkeypatch.setattr(vision_bridge, "image_grab", fake_image_grab)
        assert bridge.capture_screen_png() == b"image-png"
        assert image.formats == ["PNG"]

        grab_exc = RuntimeError("pillow broke")

        def _failing_image_grab() -> object:
            raise grab_exc

        monkeypatch.setattr(
            vision_bridge,
            "image_grab",
            SimpleNamespace(grab=_failing_image_grab),
        )
        with pytest.raises(RuntimeError, match="Local screen capture failed: pillow broke"):
            bridge.capture_screen_png()

        monkeypatch.setattr(vision_bridge, "image_grab", None)
        monkeypatch.setattr(
            VisionBridge,
            "can_capture",
            property(lambda _self: True),
        )
        with pytest.raises(RuntimeError, match="Pillow ImageGrab is unavailable"):
            bridge.capture_screen_png()

    def test_capture_screen_b64(self, monkeypatch: pytest.MonkeyPatch) -> None:
        bridge = _make_vision_bridge(monkeypatch)
        payload = b"png-bytes"

        def _capture() -> bytes:
            return payload

        monkeypatch.setattr(bridge, "capture_screen_png", _capture)
        assert bridge.capture_screen_b64() == base64.b64encode(payload).decode("ascii")

    def test_describe_image_validation_and_import_error(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        model = tmp_path / "vision.gguf"
        bridge = _make_vision_bridge(
            monkeypatch,
            {"VISION_ENABLED": "1", "VISION_MODEL_PATH": str(model)},
        )
        with pytest.raises(ValueError, match="must not be empty"):
            bridge.describe_image("")
        with pytest.raises(FileNotFoundError, match="Local vision model file is missing"):
            bridge.describe_image("aGVsbG8=")

        model.write_bytes(b"gguf")
        monkeypatch.setitem(sys.modules, "llama_cpp", cast("ModuleType", None))
        with pytest.raises(RuntimeError, match="requires 'llama_cpp'"):
            bridge.describe_image("aGVsbG8=")

    def test_describe_image_success_and_content_variants(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        model = tmp_path / "vision.gguf"
        model.write_bytes(b"gguf")
        bridge = _make_vision_bridge(
            monkeypatch,
            {"VISION_ENABLED": "1", "VISION_MODEL_PATH": str(model)},
        )
        factory = _FakeLlamaFactory(
            result={"choices": [{"message": {"content": "  A screen with code  "}}]},
        )
        _install_fake_llama(monkeypatch, factory)
        assert bridge.describe_image("aGVsbG8=", prompt="custom prompt") == "A screen with code"
        assert factory.init_calls == [
            ((), {"model_path": str(model), "n_ctx": 1024, "verbose": False}),
        ]
        instance = factory.instances[0]
        completion = instance.completion_calls[0]
        assert completion["max_tokens"] == 80
        messages = cast("list[dict[str, object]]", completion["messages"])
        content = cast("list[dict[str, object]]", messages[0]["content"])
        text_item = as_dict(content[0])
        assert text_item["type"] == "text"
        assert text_item["text"] == "custom prompt"
        image_item = as_dict(content[1])
        image_payload = as_dict(image_item["image_url"])
        assert image_payload["url"] == "data:image/png;base64,aGVsbG8="

        factory.result = {"choices": [{"message": {"content": f"  {'y' * 300}  "}}]}
        assert bridge.describe_image("aGVsbG8=") == "y" * 240

        factory.result = {"choices": []}
        assert bridge.describe_image("aGVsbG8=") == ""
        factory.result = {}
        assert bridge.describe_image("aGVsbG8=") == ""
        factory.result = {"choices": [{"message": {"content": ["not", "text"]}}]}
        assert bridge.describe_image("aGVsbG8=") == ""
        factory.result = {"choices": ["not-a-dict"]}
        assert bridge.describe_image("aGVsbG8=") == ""

        factory.result = ["unexpected"]
        with pytest.raises(TypeError, match="unexpected response format"):
            bridge.describe_image("aGVsbG8=")

        factory.error = ValueError("inference failed")
        with pytest.raises(RuntimeError, match="Local vision inference failed: inference failed"):
            bridge.describe_image("aGVsbG8=")

    def test_poll_loop_enqueues_description(self, monkeypatch: pytest.MonkeyPatch) -> None:
        bridge = _make_vision_bridge(monkeypatch)
        bridge.poll_interval_sec = 0.0
        stop_event = threading.Event()
        captured: list[str] = []
        described: list[str] = []
        enqueued: list[str] = []

        def _capture_once() -> str:
            stop_event.set()
            captured.append("b64")
            return "b64"

        def _describe(image_b64: str, _prompt: str = "") -> str:
            described.append(image_b64)
            return "description"

        def _enqueue(text: str) -> None:
            enqueued.append(text)

        monkeypatch.setattr(bridge, "capture_screen_b64", _capture_once)
        monkeypatch.setattr(bridge, "describe_image", _describe)
        monkeypatch.setattr(bridge, "_enqueue", _enqueue)
        bridge._poll_loop(stop_event)
        assert captured == ["b64"]
        assert described == ["b64"]
        assert enqueued == ["description"]

    def test_poll_loop_empty_description_and_multiple_iterations(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        bridge = _make_vision_bridge(monkeypatch)
        bridge.poll_interval_sec = 0.0
        stop_event = threading.Event()
        empty_enqueued: list[str] = []

        def _empty_describe(_image_b64: str, _prompt: str = "") -> str:
            return ""

        def _capture_empty() -> str:
            stop_event.set()
            return "b64"

        def _enqueue_empty(text: str) -> None:
            empty_enqueued.append(text)

        monkeypatch.setattr(bridge, "capture_screen_b64", _capture_empty)
        monkeypatch.setattr(bridge, "describe_image", _empty_describe)
        monkeypatch.setattr(bridge, "_enqueue", _enqueue_empty)
        bridge._poll_loop(stop_event)
        assert empty_enqueued == []

        stop_event = threading.Event()
        capture_count = 0

        def _capture_twice() -> str:
            nonlocal capture_count
            capture_count += 1
            if capture_count == 2:
                stop_event.set()
            return "b64"

        monkeypatch.setattr(bridge, "capture_screen_b64", _capture_twice)
        bridge._poll_loop(stop_event)
        assert capture_count == 2

        skipped = threading.Event()
        skipped.set()
        called = False

        def _unexpected_capture() -> str:
            nonlocal called
            called = True
            return "b64"

        monkeypatch.setattr(bridge, "capture_screen_b64", _unexpected_capture)
        bridge._poll_loop(skipped)
        assert called is False


# ---------------------------------------------------------------------------
# VTubeStudioBridge
# ---------------------------------------------------------------------------


def _make_vtuber_bridge(
    monkeypatch: pytest.MonkeyPatch,
    token_file: Path,
    *,
    ws_url: str = "ws://test:8001",
) -> VTubeStudioBridge:
    monkeypatch.setattr(vtuber_bridge, "websockets", None)
    return VTubeStudioBridge(ws_url=ws_url, token_file=token_file)


class _FakeVtuberSocket:
    def __init__(
        self,
        responses: list[dict[str, object]],
        stop_event: threading.Event | None = None,
        *,
        stop_after: int | None = None,
    ) -> None:
        self._responses = list(responses)
        self._stop_event = stop_event
        self._stop_after = stop_after
        self.receive_count = 0
        self.sent: list[dict[str, object]] = []

    async def send(self, data: str) -> None:
        await _REAL_SLEEP(0)
        self.sent.append(as_dict(json.loads(data)))

    async def recv(self) -> str:
        await _REAL_SLEEP(0)
        self.receive_count += 1
        if (
            self._stop_event is not None
            and self._stop_after is not None
            and self.receive_count >= self._stop_after
        ):
            self._stop_event.set()
        if not self._responses:
            return _json({"requestID": "unexpected"})
        return _json(self._responses.pop(0))


class _FakeVtuberConnection:
    def __init__(self, owner: _FakeVtuberWebsockets) -> None:
        self._owner = owner

    async def __aenter__(self) -> _FakeVtuberSocket:
        await _REAL_SLEEP(0)
        return self._owner.open()

    async def __aexit__(self, _exc_type: object, _exc: object, _tb: object) -> None:
        return None


class _FakeVtuberWebsockets:
    def __init__(
        self,
        sockets: list[_FakeVtuberSocket],
        *,
        failures_before_success: int = 0,
    ) -> None:
        self._sockets = sockets
        self._failures_remaining = failures_before_success
        self._opened = 0
        self.connect_calls: list[tuple[tuple[object, ...], dict[str, object]]] = []
        self._error = RuntimeError("websocket connection failed")

    def connect(self, *args: object, **kwargs: object) -> _FakeVtuberConnection:
        self.connect_calls.append((args, kwargs))
        return _FakeVtuberConnection(self)

    def open(self) -> _FakeVtuberSocket:
        if self._failures_remaining > 0:
            self._failures_remaining -= 1
            raise self._error
        socket = self._sockets[self._opened]
        self._opened += 1
        return socket


class TestVTubeStudioBridgeCoverage:
    def test_init_disabled_and_enabled_behavior(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        bridge = _make_vtuber_bridge(monkeypatch, tmp_path / "token.txt")
        assert bridge.enabled is False
        assert bridge.connected is False
        assert bridge.desired_state is None
        assert bridge.last_sent is None
        bridge.start()
        assert bridge._thread is None
        bridge.trigger_state("WRITING")
        assert bridge.desired_state is None

        started: list[VTubeStudioBridge] = []

        def _record_start(self: VTubeStudioBridge) -> None:
            started.append(self)

        monkeypatch.setattr(vtuber_bridge, "websockets", object())
        monkeypatch.setattr(VTubeStudioBridge, "start", _record_start)
        enabled = VTubeStudioBridge(ws_url="ws://custom:8001", token_file=tmp_path / "t")
        assert enabled.enabled is True
        assert started == [enabled]
        enabled.trigger_state("WRITING")
        assert enabled.desired_state == "Typing_Focus"
        enabled.trigger_state("CUSTOM_STATE")
        assert enabled.desired_state == "CUSTOM_STATE"

    def test_start_and_stop_thread_lifecycle(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        factory = _FakeThreadFactory()
        monkeypatch.setattr(threading, "Thread", factory)

        disabled = _make_vtuber_bridge(monkeypatch, tmp_path / "token.txt")
        disabled.start()
        assert factory.calls == []

        original_start = VTubeStudioBridge.start

        def _noop_start(_self: VTubeStudioBridge) -> None:
            return None

        monkeypatch.setattr(vtuber_bridge, "websockets", object())
        monkeypatch.setattr(VTubeStudioBridge, "start", _noop_start)
        bridge = VTubeStudioBridge(ws_url="ws://test:8001", token_file=tmp_path / "token.txt")
        monkeypatch.setattr(VTubeStudioBridge, "start", original_start)
        bridge.start()
        assert len(factory.calls) == 1
        call = factory.calls[0]
        assert call["target"] == bridge._run_loop
        assert call["name"] == "vtuber-ws"
        assert call["daemon"] is True
        args = cast("tuple[object, ...]", call["args"])
        assert args[0] is bridge._stop_event
        assert factory.thread.start_count == 1

        bridge.start()
        assert len(factory.calls) == 1

        bridge.connected = True
        bridge.stop()
        assert bridge._stop_event.is_set()
        assert bridge.connected is False
        assert factory.thread.join_calls == [2.0]
        assert bridge._thread is None

        current_thread_bridge = _make_vtuber_bridge(monkeypatch, tmp_path / "token2.txt")
        fake_thread = _FakeThread()
        current_thread_bridge._thread = cast("threading.Thread", fake_thread)
        current_thread_bridge.connected = True
        monkeypatch.setattr(threading, "current_thread", lambda: fake_thread)
        current_thread_bridge.stop()
        assert fake_thread.join_calls == []
        assert current_thread_bridge.connected is False
        assert current_thread_bridge._thread is None

    def test_token_load_and_save_errors(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        token_path = tmp_path / "nested" / "token.txt"
        bridge = _make_vtuber_bridge(monkeypatch, token_path)
        assert bridge._load_token() == ""

        token_path.parent.mkdir(parents=True)
        token_path.write_text("  token-123 \n", encoding="utf-8")
        assert bridge._load_token() == "token-123"

        invalid = tmp_path / "invalid.bin"
        invalid.write_bytes(b"\xff\xfe")
        invalid_bridge = _make_vtuber_bridge(monkeypatch, invalid)
        assert invalid_bridge._load_token() == ""

        directory_bridge = _make_vtuber_bridge(monkeypatch, tmp_path)
        assert directory_bridge._load_token() == ""

        save_path = tmp_path / "deep" / "dir" / "token.txt"
        save_bridge = _make_vtuber_bridge(monkeypatch, save_path)
        save_bridge._save_token("saved-token")
        assert save_path.read_text(encoding="utf-8") == "saved-token"

        directory_bridge._save_token("ignored")
        assert tmp_path.is_dir()

    def test_recv_response_success_and_mismatch(self) -> None:
        socket = _FakeVtuberSocket([{"requestID": "req-1", "data": {"ok": True}}])
        result = asyncio.run(VTubeStudioBridge._recv_response(socket, "req-1"))
        assert result == {"requestID": "req-1", "data": {"ok": True}}

        mismatch = _FakeVtuberSocket([{"requestID": "other"}])
        with pytest.raises(RuntimeError, match="unexpected VTS response for req-2"):
            asyncio.run(VTubeStudioBridge._recv_response(mismatch, "req-2"))

    def test_wait_or_stop_paths(self, monkeypatch: pytest.MonkeyPatch) -> None:
        set_event = threading.Event()
        set_event.set()
        assert asyncio.run(VTubeStudioBridge._wait_or_stop(set_event, 1.0)) is True

        unset_event = threading.Event()
        assert asyncio.run(VTubeStudioBridge._wait_or_stop(unset_event, -1.0)) is False
        assert asyncio.run(VTubeStudioBridge._wait_or_stop(set_event, -1.0)) is True

        flip_event = _FlipEvent()
        monkeypatch.setattr(asyncio, "sleep", _fast_sleep)
        assert asyncio.run(VTubeStudioBridge._wait_or_stop(flip_event, 1.0)) is True
        assert flip_event.calls >= 2

    def test_run_loop_creates_and_closes_loop(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        bridge = _make_vtuber_bridge(monkeypatch, tmp_path / "token.txt")
        fake_loop = _FakeEventLoop()
        set_loops: list[object] = []

        def _new_loop() -> _FakeEventLoop:
            return fake_loop

        def _set_loop(loop: object) -> None:
            set_loops.append(loop)

        monkeypatch.setattr(asyncio, "new_event_loop", _new_loop)
        monkeypatch.setattr(asyncio, "set_event_loop", _set_loop)
        bridge._run_loop(threading.Event())
        assert set_loops == [fake_loop]
        assert len(fake_loop.run_calls) == 1
        assert fake_loop.closed is True

        error = RuntimeError("loop failure")
        failing_loop = _FakeEventLoop(error=error)

        def _new_failing_loop() -> _FakeEventLoop:
            return failing_loop

        monkeypatch.setattr(asyncio, "new_event_loop", _new_failing_loop)
        with pytest.raises(RuntimeError, match="loop failure"):
            bridge._run_loop(threading.Event())
        assert failing_loop.closed is True

    def test_ws_worker_missing_token_full_flow(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        token_file = tmp_path / "token.txt"
        bridge = _make_vtuber_bridge(monkeypatch, token_file)
        bridge.desired_state = "Typing_Focus"
        stop_event = threading.Event()
        socket = _FakeVtuberSocket(
            [
                {"requestID": "auth_req", "data": {"authenticationToken": "tok-1"}},
                {"requestID": "login_req", "data": {"authenticated": True}},
                {"requestID": "hotkey_exec", "data": {}},
            ],
            stop_event,
            stop_after=3,
        )
        ws_module = _FakeVtuberWebsockets([socket])
        monkeypatch.setattr(vtuber_bridge, "websockets", ws_module)
        monkeypatch.setattr(asyncio, "sleep", _fast_sleep)

        asyncio.run(bridge._ws_worker(stop_event))

        assert token_file.read_text(encoding="utf-8") == "tok-1"
        message_types = [msg.get("messageType") for msg in socket.sent]
        assert message_types == [
            "AuthenticationTokenRequest",
            "AuthenticationRequest",
            "HotkeyTriggerRequest",
        ]
        token_request_data = as_dict(socket.sent[0].get("data"))
        assert token_request_data["pluginName"] == "AI_Coding_ASMR_Studio"
        login_data = as_dict(socket.sent[1].get("data"))
        assert login_data["authenticationToken"] == "tok-1"
        hotkey_data = as_dict(socket.sent[2].get("data"))
        assert hotkey_data["hotkeyID"] == "Typing_Focus"
        assert bridge.last_sent == "Typing_Focus"
        assert bridge.connected is False
        assert ws_module.connect_calls == [
            (("ws://test:8001",), {"ping_interval": 20, "open_timeout": 3}),
        ]

    def test_ws_worker_existing_token_normal_close(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        token_file = tmp_path / "token.txt"
        token_file.write_text("saved-token", encoding="utf-8")
        bridge = _make_vtuber_bridge(monkeypatch, token_file)
        stop_event = threading.Event()
        socket = _FakeVtuberSocket(
            [{"requestID": "login_req", "data": {"authenticated": True}}],
        )
        ws_module = _FakeVtuberWebsockets([socket])
        sleeper = _StopAfterSleep(stop_event, after=1)
        monkeypatch.setattr(vtuber_bridge, "websockets", ws_module)
        monkeypatch.setattr(asyncio, "sleep", sleeper)

        asyncio.run(bridge._ws_worker(stop_event))

        assert [msg.get("messageType") for msg in socket.sent] == ["AuthenticationRequest"]
        login_data = as_dict(socket.sent[0].get("data"))
        assert login_data["authenticationToken"] == "saved-token"
        assert bridge.connected is False
        assert sleeper.calls == 1

    def test_ws_worker_sends_hotkey_once(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        token_file = tmp_path / "token.txt"
        token_file.write_text("saved-token", encoding="utf-8")
        bridge = _make_vtuber_bridge(monkeypatch, token_file)
        bridge.desired_state = "Typing_Focus"
        stop_event = threading.Event()
        socket = _FakeVtuberSocket(
            [
                {"requestID": "login_req", "data": {"authenticated": True}},
                {"requestID": "hotkey_exec", "data": {}},
            ],
        )
        ws_module = _FakeVtuberWebsockets([socket])
        sleeper = _StopAfterSleep(stop_event, after=3)
        monkeypatch.setattr(vtuber_bridge, "websockets", ws_module)
        monkeypatch.setattr(asyncio, "sleep", sleeper)

        asyncio.run(bridge._ws_worker(stop_event))

        assert [msg.get("messageType") for msg in socket.sent] == [
            "AuthenticationRequest",
            "HotkeyTriggerRequest",
        ]
        assert bridge.last_sent == "Typing_Focus"
        assert bridge.connected is False
        assert sleeper.calls == 3

    def test_ws_worker_missing_token_without_returned_token(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        token_file = tmp_path / "token.txt"
        bridge = _make_vtuber_bridge(monkeypatch, token_file)
        stop_event = threading.Event()
        socket = _FakeVtuberSocket(
            [{"requestID": "auth_req", "data": {}}],
        )
        ws_module = _FakeVtuberWebsockets([socket])
        recorder = _AsyncWaitRecorder([True])
        monkeypatch.setattr(vtuber_bridge, "websockets", ws_module)
        monkeypatch.setattr(
            VTubeStudioBridge,
            "_wait_or_stop",
            staticmethod(recorder),
        )
        monkeypatch.setattr(asyncio, "sleep", _fast_sleep)

        asyncio.run(bridge._ws_worker(stop_event))

        assert token_file.exists() is False
        assert [msg.get("messageType") for msg in socket.sent] == ["AuthenticationTokenRequest"]
        assert recorder.calls == [5.0]
        assert bridge.connected is False

    def test_ws_worker_auth_failure_waits_then_stops(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        token_file = tmp_path / "token.txt"
        token_file.write_text("saved-token", encoding="utf-8")
        bridge = _make_vtuber_bridge(monkeypatch, token_file)
        stop_event = threading.Event()
        socket = _FakeVtuberSocket(
            [{"requestID": "login_req", "data": {"authenticated": False}}],
        )
        ws_module = _FakeVtuberWebsockets([socket])
        recorder = _AsyncWaitRecorder([True])
        monkeypatch.setattr(vtuber_bridge, "websockets", ws_module)
        monkeypatch.setattr(
            VTubeStudioBridge,
            "_wait_or_stop",
            staticmethod(recorder),
        )
        monkeypatch.setattr(asyncio, "sleep", _fast_sleep)

        asyncio.run(bridge._ws_worker(stop_event))

        assert bridge.connected is False
        assert recorder.calls == [5.0]
        assert [msg.get("messageType") for msg in socket.sent] == ["AuthenticationRequest"]

    def test_ws_worker_unexpected_response_reconnects_and_stops(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        token_file = tmp_path / "token.txt"
        token_file.write_text("saved-token", encoding="utf-8")
        bridge = _make_vtuber_bridge(monkeypatch, token_file)
        stop_event = threading.Event()
        first_socket = _FakeVtuberSocket([{"requestID": "wrong-first"}])
        second_socket = _FakeVtuberSocket([{"requestID": "wrong-second"}])
        ws_module = _FakeVtuberWebsockets([first_socket, second_socket])
        recorder = _AsyncWaitRecorder([False, True])
        monkeypatch.setattr(vtuber_bridge, "websockets", ws_module)
        monkeypatch.setattr(
            VTubeStudioBridge,
            "_wait_or_stop",
            staticmethod(recorder),
        )
        monkeypatch.setattr(asyncio, "sleep", _fast_sleep)

        asyncio.run(bridge._ws_worker(stop_event))

        assert len(ws_module.connect_calls) == 2
        assert recorder.calls == [5.0, 5.0]
        assert bridge.connected is False

    def test_ws_worker_missing_token_retries_after_wait(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        token_file = tmp_path / "token.txt"
        bridge = _make_vtuber_bridge(monkeypatch, token_file)
        stop_event = threading.Event()
        first = _FakeVtuberSocket([{"requestID": "auth_req", "data": {}}])
        second = _FakeVtuberSocket([{"requestID": "auth_req", "data": {}}])
        ws_module = _FakeVtuberWebsockets([first, second])
        recorder = _AsyncWaitRecorder([False, True])
        monkeypatch.setattr(vtuber_bridge, "websockets", ws_module)
        monkeypatch.setattr(
            VTubeStudioBridge,
            "_wait_or_stop",
            staticmethod(recorder),
        )
        monkeypatch.setattr(asyncio, "sleep", _fast_sleep)

        asyncio.run(bridge._ws_worker(stop_event))

        assert len(ws_module.connect_calls) == 2
        assert recorder.calls == [5.0, 5.0]
        assert [msg.get("messageType") for msg in first.sent] == ["AuthenticationTokenRequest"]
        assert [msg.get("messageType") for msg in second.sent] == ["AuthenticationTokenRequest"]

    def test_ws_worker_auth_failure_retries_after_wait(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        token_file = tmp_path / "token.txt"
        token_file.write_text("saved-token", encoding="utf-8")
        bridge = _make_vtuber_bridge(monkeypatch, token_file)
        stop_event = threading.Event()
        first = _FakeVtuberSocket(
            [{"requestID": "login_req", "data": {"authenticated": False}}],
        )
        second = _FakeVtuberSocket(
            [{"requestID": "login_req", "data": {"authenticated": False}}],
        )
        ws_module = _FakeVtuberWebsockets([first, second])
        recorder = _AsyncWaitRecorder([False, True])
        monkeypatch.setattr(vtuber_bridge, "websockets", ws_module)
        monkeypatch.setattr(
            VTubeStudioBridge,
            "_wait_or_stop",
            staticmethod(recorder),
        )
        monkeypatch.setattr(asyncio, "sleep", _fast_sleep)

        asyncio.run(bridge._ws_worker(stop_event))

        assert len(ws_module.connect_calls) == 2
        assert recorder.calls == [5.0, 5.0]
        assert [msg.get("messageType") for msg in first.sent] == ["AuthenticationRequest"]
        assert [msg.get("messageType") for msg in second.sent] == ["AuthenticationRequest"]

    def test_ws_worker_connect_failure_retries_and_stops(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        bridge = _make_vtuber_bridge(monkeypatch, tmp_path / "token.txt")
        stop_event = threading.Event()
        ws_module = _FakeVtuberWebsockets([], failures_before_success=2)
        recorder = _AsyncWaitRecorder([False, True])
        monkeypatch.setattr(vtuber_bridge, "websockets", ws_module)
        monkeypatch.setattr(
            VTubeStudioBridge,
            "_wait_or_stop",
            staticmethod(recorder),
        )
        monkeypatch.setattr(asyncio, "sleep", _fast_sleep)

        asyncio.run(bridge._ws_worker(stop_event))

        assert len(ws_module.connect_calls) == 2
        assert recorder.calls == [5.0, 5.0]


# ---------------------------------------------------------------------------
# OBSBridge
# ---------------------------------------------------------------------------

_OBS_ENV_KEYS = ("OBS_WS_URL", "OBS_WS_PASSWORD", "OBS_SCENE_MAP")


def _make_obs_bridge(
    monkeypatch: pytest.MonkeyPatch,
    env: dict[str, str] | None = None,
    *,
    max_queue_size: int = 50,
    websockets_module: object | None = None,
) -> OBSBridge:
    for key in _OBS_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    defaults = {"OBS_WS_URL": "", "OBS_WS_PASSWORD": "", "OBS_SCENE_MAP": ""}
    defaults.update(env or {})
    for key, value in defaults.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(obs_bridge, "websockets", websockets_module)
    return OBSBridge(max_queue_size=max_queue_size)


class _FakeOBSSocket:
    def __init__(
        self,
        responses: list[str],
        on_send: Callable[[dict[str, object]], None] | None = None,
    ) -> None:
        self._responses = list(responses)
        self._on_send = on_send
        self.sent: list[dict[str, object]] = []
        self.closed = False

    async def recv(self, decode: bool | None = None) -> str:
        del decode
        await _REAL_SLEEP(0)
        if not self._responses:
            return _json({"op": 99})
        return self._responses.pop(0)

    async def send(self, data: str) -> None:
        await _REAL_SLEEP(0)
        payload = as_dict(json.loads(data))
        self.sent.append(payload)
        if self._on_send is not None:
            self._on_send(payload)

    async def close(self) -> None:
        await _REAL_SLEEP(0)
        self.closed = True


class _FakeOBSConnection:
    def __init__(self, owner: _FakeOBSWebsockets) -> None:
        self._owner = owner

    async def __aenter__(self) -> _FakeOBSSocket:
        await _REAL_SLEEP(0)
        return self._owner.open()

    async def __aexit__(self, _exc_type: object, _exc: object, _tb: object) -> None:
        return None


class _FakeOBSWebsockets:
    def __init__(
        self,
        sockets: list[_FakeOBSSocket],
        *,
        failures_before_success: int = 0,
    ) -> None:
        self._sockets = sockets
        self._failures_remaining = failures_before_success
        self._opened = 0
        self.connect_calls: list[tuple[tuple[object, ...], dict[str, object]]] = []
        self._error = RuntimeError("OBS connection failed")

    def connect(self, *args: object, **kwargs: object) -> _FakeOBSConnection:
        self.connect_calls.append((args, kwargs))
        return _FakeOBSConnection(self)

    def open(self) -> _FakeOBSSocket:
        if self._failures_remaining > 0:
            self._failures_remaining -= 1
            raise self._error
        socket = self._sockets[self._opened]
        self._opened += 1
        return socket


class TestOBSBridgeCoverage:
    def test_parse_scene_map_cases(self) -> None:
        assert _parse_scene_map("") == {}
        assert _parse_scene_map("   ") == {}
        assert _parse_scene_map("not-json") == {}
        assert _parse_scene_map("[1, 2, 3]") == {}
        parsed = _parse_scene_map(
            '{"writing": "Coding", "BRB": "Break", " ": "ignored", "empty": "  ", "num": 1}',
        )
        assert parsed == {"WRITING": "Coding", "BRB": "Break", "NUM": "1"}

    def test_init_env_parsing_and_is_configured(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        unconfigured = _make_obs_bridge(monkeypatch)
        assert unconfigured.url == ""
        assert unconfigured.password == ""
        assert unconfigured.scene_map == {}
        assert unconfigured.is_configured is False

        env = {
            "OBS_WS_URL": " ws://127.0.0.1:4455 ",
            "OBS_WS_PASSWORD": "secret",
            "OBS_SCENE_MAP": '{"writing": "Coding"}',
        }
        without_ws = _make_obs_bridge(monkeypatch, env)
        assert without_ws.url == "ws://127.0.0.1:4455"
        assert without_ws.password == "secret"
        assert without_ws.scene_map == {"WRITING": "Coding"}
        assert without_ws.is_configured is False

        configured = _make_obs_bridge(
            monkeypatch,
            env,
            websockets_module=object(),
        )
        assert configured.is_configured is True

        url_only = _make_obs_bridge(
            monkeypatch,
            {"OBS_WS_URL": "ws://127.0.0.1:4455"},
            websockets_module=object(),
        )
        assert url_only.is_configured is True

    def test_start_stop_thread_lifecycle(self, monkeypatch: pytest.MonkeyPatch) -> None:
        factory = _FakeThreadFactory()
        monkeypatch.setattr(threading, "Thread", factory)

        unconfigured = _make_obs_bridge(monkeypatch)
        unconfigured.start()
        assert factory.calls == []

        env = {"OBS_WS_URL": "ws://127.0.0.1:4455"}
        bridge = _make_obs_bridge(monkeypatch, env, websockets_module=object())
        bridge.start()
        assert len(factory.calls) == 1
        call = factory.calls[0]
        assert call["target"] == bridge._run
        assert call["name"] == "obs-ws"
        assert call["daemon"] is True
        args = cast("tuple[object, ...]", call["args"])
        assert args[0] is bridge._stop_event
        assert factory.thread.start_count == 1

        bridge.start()
        assert len(factory.calls) == 1

        bridge.stop()
        assert bridge._stop_event.is_set()
        assert factory.thread.join_calls == [2.0]
        assert bridge._thread is None

        current = _make_obs_bridge(monkeypatch, env, websockets_module=object())
        fake_thread = _FakeThread()
        current._thread = cast("threading.Thread", fake_thread)
        monkeypatch.setattr(threading, "current_thread", lambda: fake_thread)
        current.stop()
        assert fake_thread.join_calls == []
        assert current._thread is None

    def test_send_request_paths(self, monkeypatch: pytest.MonkeyPatch) -> None:
        unconfigured = _make_obs_bridge(monkeypatch)
        assert unconfigured.send_request("SetScene") is False

        env = {"OBS_WS_URL": "ws://127.0.0.1:4455"}
        bridge = _make_obs_bridge(
            monkeypatch,
            env,
            max_queue_size=2,
            websockets_module=object(),
        )
        assert bridge.send_request("   ") is False
        assert bridge.send_request("  SetScene  ") is True
        assert bridge.send_request("Other", {"k": 1}) is True
        assert bridge.send_request("Overflow") is False
        first = bridge._queue.get_nowait()
        second = bridge._queue.get_nowait()
        assert first == ("SetScene", {})
        assert second == ("Other", {"k": 1})

    def test_set_scene_trigger_state_and_mapping(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        env = {
            "OBS_WS_URL": "ws://127.0.0.1:4455",
            "OBS_SCENE_MAP": '{"writing": "Coding", "coffee_break": "BRB"}',
        }
        bridge = _make_obs_bridge(monkeypatch, env, websockets_module=object())
        assert bridge.set_scene("   ") is False
        assert bridge.set_scene(" Coding ") is True
        assert bridge._queue.get_nowait() == (
            "SetCurrentProgramScene",
            {"sceneName": "Coding"},
        )
        assert bridge.trigger_state(" writing ") is True
        assert bridge._queue.get_nowait() == (
            "SetCurrentProgramScene",
            {"sceneName": "Coding"},
        )
        assert bridge.trigger_state("COFFEE_BREAK") is True
        assert bridge._queue.get_nowait() == (
            "SetCurrentProgramScene",
            {"sceneName": "BRB"},
        )
        assert bridge.trigger_state("unknown") is False
        assert bridge._queue.empty()

    def test_set_source_enabled_and_stream_active_coercion(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        env = {"OBS_WS_URL": "ws://127.0.0.1:4455"}
        bridge = _make_obs_bridge(monkeypatch, env, websockets_module=object())
        assert (
            bridge.set_source_enabled(
                "Scene",
                cast("int", "7"),
                cast("bool", 1),
            )
            is True
        )
        item = bridge._queue.get_nowait()
        assert item[0] == "SetSceneItemEnabled"
        data = item[1]
        assert data["sceneName"] == "Scene"
        assert data["sceneItemId"] == 7
        assert isinstance(data["sceneItemId"], int)
        assert data["sceneItemEnabled"] is True
        assert isinstance(data["sceneItemEnabled"], bool)

        assert bridge.set_source_enabled("Scene", 2, cast("bool", 0)) is True
        second = bridge._queue.get_nowait()
        assert second[1]["sceneItemEnabled"] is False

        assert bridge.set_stream_active(True) is True
        assert bridge._queue.get_nowait() == ("StartStream", {})
        assert bridge.set_stream_active(False) is True
        assert bridge._queue.get_nowait() == ("StopStream", {})

    def test_wait_or_stop_paths(self, monkeypatch: pytest.MonkeyPatch) -> None:
        set_event = threading.Event()
        set_event.set()
        assert asyncio.run(OBSBridge._wait_or_stop(set_event, 1.0)) is True

        unset_event = threading.Event()
        assert asyncio.run(OBSBridge._wait_or_stop(unset_event, -1.0)) is False
        assert asyncio.run(OBSBridge._wait_or_stop(set_event, -1.0)) is True

        flip_event = _FlipEvent()
        monkeypatch.setattr(asyncio, "sleep", _fast_sleep)
        assert asyncio.run(OBSBridge._wait_or_stop(flip_event, 1.0)) is True
        assert flip_event.calls >= 2

    def test_identify_success_password_missing_and_bad_hello(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        bridge = _make_obs_bridge(monkeypatch)
        socket = _FakeOBSSocket([_json({"op": 7})])
        assert asyncio.run(bridge._identify(socket)) is False
        assert socket.sent == []

        auth_hello = _json(
            {
                "op": 0,
                "d": {"authentication": {"salt": "salty", "challenge": "chall"}},
            },
        )
        no_password = _FakeOBSSocket([auth_hello])
        assert asyncio.run(bridge._identify(no_password)) is False
        assert no_password.sent == []

        env = {
            "OBS_WS_URL": "ws://127.0.0.1:4455",
            "OBS_WS_PASSWORD": "secret-pass",
        }
        secured = _make_obs_bridge(monkeypatch, env)
        secured_socket = _FakeOBSSocket([auth_hello, _json({"op": 2})])
        assert asyncio.run(secured._identify(secured_socket)) is True
        assert len(secured_socket.sent) == 1
        expected_payload = {
            "op": 1,
            "d": {
                "rpcVersion": 1,
                "authentication": compute_obs_auth("secret-pass", "salty", "chall"),
            },
        }
        assert secured_socket.sent[0] == expected_payload

    def test_identify_no_auth_and_reply_validation(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        bridge = _make_obs_bridge(monkeypatch)
        hello_no_auth = _json({"op": 0, "d": {}})
        rejected = _FakeOBSSocket([hello_no_auth, _json({"op": 3})])
        assert asyncio.run(bridge._identify(rejected)) is False
        assert len(rejected.sent) == 1
        assert rejected.sent[0] == {"op": 1, "d": {"rpcVersion": 1}}

        accepted = _FakeOBSSocket([hello_no_auth, _json({"op": 2})])
        assert asyncio.run(bridge._identify(accepted)) is True
        assert accepted.sent[0] == {"op": 1, "d": {"rpcVersion": 1}}

    def test_run_creates_and_closes_loop(self, monkeypatch: pytest.MonkeyPatch) -> None:
        bridge = _make_obs_bridge(monkeypatch)
        fake_loop = _FakeEventLoop()
        set_loops: list[object] = []

        def _new_loop() -> _FakeEventLoop:
            return fake_loop

        def _set_loop(loop: object) -> None:
            set_loops.append(loop)

        monkeypatch.setattr(asyncio, "new_event_loop", _new_loop)
        monkeypatch.setattr(asyncio, "set_event_loop", _set_loop)
        bridge._run(threading.Event())
        assert set_loops == [fake_loop]
        assert len(fake_loop.run_calls) == 1
        assert fake_loop.closed is True

        error = RuntimeError("obs loop failure")
        failing_loop = _FakeEventLoop(error=error)

        def _new_failing_loop() -> _FakeEventLoop:
            return failing_loop

        monkeypatch.setattr(asyncio, "new_event_loop", _new_failing_loop)
        with pytest.raises(RuntimeError, match="obs loop failure"):
            bridge._run(threading.Event())
        assert failing_loop.closed is True

    def test_worker_identify_failure_waits_then_stops(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        env = {"OBS_WS_URL": "ws://127.0.0.1:4455"}
        bridge = _make_obs_bridge(monkeypatch, env)
        stop_event = threading.Event()
        socket = _FakeOBSSocket([_json({"op": 1})])
        ws_module = _FakeOBSWebsockets([socket])
        recorder = _AsyncWaitRecorder([True])
        monkeypatch.setattr(obs_bridge, "websockets", ws_module)
        monkeypatch.setattr(OBSBridge, "_wait_or_stop", staticmethod(recorder))

        asyncio.run(bridge._worker(stop_event))

        assert recorder.calls == [10.0]
        assert socket.sent == []
        assert ws_module.connect_calls == [
            (("ws://127.0.0.1:4455",), {"ping_interval": 20}),
        ]

    def test_worker_sends_queued_requests(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        env = {"OBS_WS_URL": "ws://127.0.0.1:4455"}
        bridge = _make_obs_bridge(monkeypatch, env)
        stop_event = threading.Event()

        def _on_send(payload: dict[str, object]) -> None:
            if payload.get("op") == 6:
                stop_event.set()

        socket = _FakeOBSSocket(
            [_json({"op": 0, "d": {}}), _json({"op": 2, "d": {}})],
            on_send=_on_send,
        )
        ws_module = _FakeOBSWebsockets([socket])
        monkeypatch.setattr(obs_bridge, "websockets", ws_module)
        assert bridge.send_request("SetCurrentProgramScene", {"sceneName": "Coding"}) is True

        asyncio.run(bridge._worker(stop_event))

        assert len(ws_module.connect_calls) == 1
        assert len(socket.sent) == 2
        assert socket.sent[0] == {"op": 1, "d": {"rpcVersion": 1}}
        envelope = socket.sent[1]
        assert envelope["op"] == 6
        envelope_data = as_dict(envelope["d"])
        assert envelope_data["requestType"] == "SetCurrentProgramScene"
        assert envelope_data["requestData"] == {"sceneName": "Coding"}
        request_id = envelope_data["requestId"]
        assert isinstance(request_id, str)
        assert len(request_id) == 32

    def test_worker_empty_queue_waits_then_stops(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        env = {"OBS_WS_URL": "ws://127.0.0.1:4455"}
        bridge = _make_obs_bridge(monkeypatch, env)
        stop_event = threading.Event()
        socket = _FakeOBSSocket(
            [_json({"op": 0, "d": {}}), _json({"op": 2, "d": {}})],
        )
        ws_module = _FakeOBSWebsockets([socket])
        recorder = _AsyncWaitRecorder([True])
        monkeypatch.setattr(obs_bridge, "websockets", ws_module)
        monkeypatch.setattr(OBSBridge, "_wait_or_stop", staticmethod(recorder))

        asyncio.run(bridge._worker(stop_event))

        assert recorder.calls == [0.25]
        assert len(socket.sent) == 1
        assert socket.sent[0] == {"op": 1, "d": {"rpcVersion": 1}}

    def test_worker_identify_failure_retries_after_wait(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        env = {"OBS_WS_URL": "ws://127.0.0.1:4455"}
        bridge = _make_obs_bridge(monkeypatch, env)
        stop_event = threading.Event()
        first = _FakeOBSSocket([_json({"op": 1})])
        second = _FakeOBSSocket([_json({"op": 1})])
        ws_module = _FakeOBSWebsockets([first, second])
        recorder = _AsyncWaitRecorder([False, True])
        monkeypatch.setattr(obs_bridge, "websockets", ws_module)
        monkeypatch.setattr(OBSBridge, "_wait_or_stop", staticmethod(recorder))

        asyncio.run(bridge._worker(stop_event))

        assert len(ws_module.connect_calls) == 2
        assert recorder.calls == [10.0, 10.0]

    def test_worker_empty_queue_retries_after_wait(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        env = {"OBS_WS_URL": "ws://127.0.0.1:4455"}
        bridge = _make_obs_bridge(monkeypatch, env)
        stop_event = threading.Event()
        socket = _FakeOBSSocket(
            [_json({"op": 0, "d": {}}), _json({"op": 2, "d": {}})],
        )
        ws_module = _FakeOBSWebsockets([socket])
        recorder = _AsyncWaitRecorder([False, True])
        monkeypatch.setattr(obs_bridge, "websockets", ws_module)
        monkeypatch.setattr(OBSBridge, "_wait_or_stop", staticmethod(recorder))

        asyncio.run(bridge._worker(stop_event))

        assert recorder.calls == [0.25, 0.25]
        assert len(socket.sent) == 1

    def test_worker_exception_reconnects_then_stops(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        env = {"OBS_WS_URL": "ws://127.0.0.1:4455"}
        bridge = _make_obs_bridge(monkeypatch, env)
        stop_event = threading.Event()
        ws_module = _FakeOBSWebsockets([], failures_before_success=2)
        recorder = _AsyncWaitRecorder([False, True])
        monkeypatch.setattr(obs_bridge, "websockets", ws_module)
        monkeypatch.setattr(OBSBridge, "_wait_or_stop", staticmethod(recorder))

        asyncio.run(bridge._worker(stop_event))

        assert len(ws_module.connect_calls) == 2
        assert recorder.calls == [5.0, 5.0]
