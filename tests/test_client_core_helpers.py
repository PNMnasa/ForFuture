# pyright: reportPrivateUsage=false
import tempfile
from pathlib import Path
from typing import cast

import pytest

# llm_engine imports llama_cpp at module level, which is absent from CI's
# pytest-only environment; skip cleanly there instead of failing collection.
pytest.importorskip("llama_cpp")

from dova.core import llm_engine
from dova.core.memory import StudioMemory
lazy from dova.client.ui.studio_ui import AICodingASMRStudio


class FakeStudio:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def push_term_line(self, text: str, _tag: str = "out") -> None:
        self.lines.append(text)


def test_strip_think_tags_removes_closed_and_unclosed_blocks() -> None:
    tag = "<think>"
    close = "</think>"
    assert llm_engine.strip_think_tags(f"before {tag}hidden{close} after") == "before  after"
    assert llm_engine.strip_think_tags(f"start {tag}never closed") == "start"
    assert llm_engine.strip_think_tags(f"{tag}a{close}{tag}b{close}x") == "x"


def test_extract_json_safe_rejects_non_object() -> None:
    with pytest.raises(TypeError, match=r"not an object"):
        llm_engine.extract_json_safe("[1, 2]")


def test_get_chat_lock_shares_when_models_are_the_same_instance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shared = object()
    monkeypatch.setattr(llm_engine, "code_llm", shared)
    monkeypatch.setattr(llm_engine, "chat_llm", shared)
    assert llm_engine.get_chat_lock() is llm_engine.code_llm_lock
    monkeypatch.setattr(llm_engine, "chat_llm", object())
    assert llm_engine.get_chat_lock() is llm_engine.chat_llm_lock


def test_abort_flag_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm_engine, "abort_generation_flag", False)
    llm_engine.close_active_stream()
    assert llm_engine.abort_generation_flag is True
    llm_engine.reset_abort_flag()
    assert llm_engine.abort_generation_flag is False


def test_load_llama_auto_falls_back_through_configs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts: list[dict[str, object]] = []

    class FlakyLlama:
        def __init__(self, **kwargs: object) -> None:
            attempts.append(kwargs)
            if len(attempts) < 3:
                msg = "out of memory"
                raise RuntimeError(msg)

    monkeypatch.setattr(llm_engine, "Llama", FlakyLlama)
    llm = llm_engine.load_llama_auto("models/x.gguf", n_ctx=8)
    assert isinstance(llm, FlakyLlama)
    # GPU attempt, GPU retry without mlock, then CPU-only.
    assert [cfg["n_gpu_layers"] for cfg in attempts] == [-1, -1, 0]


def test_load_llama_auto_raises_after_all_configs_fail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class DeadLlama:
        def __init__(self, **_kwargs: object) -> None:
            msg = "nope"
            raise OSError(msg)

    monkeypatch.setattr(llm_engine, "Llama", DeadLlama)
    with pytest.raises(RuntimeError, match=r"models/x\.gguf"):
        llm_engine.load_llama_auto("models/x.gguf", n_ctx=8)


def test_init_models_auto_requires_existing_model_files(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(llm_engine, "code_llm", None)
    monkeypatch.setattr(llm_engine, "chat_llm", None)
    with tempfile.TemporaryDirectory() as tmp:
        monkeypatch.setattr(
            "dova.core.llm_engine.CODE_MODEL_PATH",
            Path(tmp) / "missing-code.gguf",
        )
        with pytest.raises(FileNotFoundError):
            llm_engine.init_models_auto()

        code_path = Path(tmp) / "code.gguf"
        code_path.write_bytes(b"gguf")
        chat_path = Path(tmp) / "chat.gguf"
        monkeypatch.setattr(
            "dova.core.llm_engine.CODE_MODEL_PATH",
            code_path,
        )
        monkeypatch.setattr(
            "dova.core.llm_engine.CHAT_MODEL_PATH",
            chat_path,
        )
        studio = FakeStudio()
        with pytest.raises(FileNotFoundError):
            llm_engine.init_models_auto(cast("AICodingASMRStudio", studio))
        assert any("Chat Model" in line for line in studio.lines)


def test_init_models_auto_reuses_loaded_models(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(llm_engine, "code_llm", object())
    monkeypatch.setattr(llm_engine, "chat_llm", object())
    llm_engine.init_models_auto()  # early return: both models already loaded


class FakeChatLlama:
    """Chat-side stand-in for the shared-instance check."""

    def create_chat_completion(self, **kwargs: object) -> dict[str, object]:
        return kwargs


def _fresh_memory(tmp_path: Path) -> StudioMemory:
    memory = StudioMemory(db_path=tmp_path / "memory.db", enabled=True)
    memory.start()
    return memory


def test_memory_roundtrip_and_rec(tmp_path: Path) -> None:
    with _fresh_memory(tmp_path) as memory:
        memory.remember_fact("stack", "py3.15", category="env")
        memory.remember_fact("mood", "cozy", category="vibe")
        facts = memory.recall_facts()
        assert {"key": "stack", "value": "py3.15", "category": "env"} in facts
        env_facts = memory.recall_facts(category="env")
        assert all(fact["category"] == "env" for fact in env_facts)
        memory.delete_fact("stack")
        assert all(fact["key"] != "stack" for fact in memory.recall_facts())


def test_memory_messages_and_context_snippet(tmp_path: Path) -> None:
    with _fresh_memory(tmp_path) as memory:
        memory.log_message("#pair", "@Coder", "shipping the broker")
        memory.log_message("#lounge", "@PM", "nice pace tonight")
        recent = memory.recent_messages(limit=1)
        assert len(recent) == 1
        snippet = memory.build_context_snippet(fact_limit=2)
        assert isinstance(snippet, str)


def test_memory_disabled_is_inert(tmp_path: Path) -> None:
    memory = StudioMemory(db_path=tmp_path / "unused.db", enabled=False)
    memory.remember_fact("k", "v")
    assert memory.recall_facts() == []
    memory.close()
