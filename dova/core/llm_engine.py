"""Quản lý vòng đời model llama_cpp, đồng bộ đa luồng và làm sạch output LLM."""

import atexit
import contextlib
import json
import logging
import os
import re
import threading
from pathlib import Path
from typing import TypedDict, cast

import llama_cpp
from llama_cpp import Llama

from dova.config import CHAT_MODEL_PATH, CODE_MODEL_PATH
lazy from dova.client.ui.studio_ui import AICodingASMRStudio

logger = logging.getLogger(__name__)

code_llm: Llama | None = None
chat_llm: Llama | None = None

# Lock riêng cho từng model để đảm bảo thread-safe khi C++ decode
code_llm_lock = threading.Lock()
chat_llm_lock = threading.Lock()
abort_generation_flag = False


def reset_abort_flag() -> None:
    """Đặt lại cờ ngắt trước khi bắt đầu một phiên sinh stream mới."""
    global abort_generation_flag  # noqa: PLW0603 - intentional module-level state in llm_engine/runtime
    abort_generation_flag = False


def close_active_stream() -> None:
    """Ngắt luồng sinh token đang chạy khi đóng ứng dụng."""
    global abort_generation_flag  # noqa: PLW0603 - intentional module-level state in llm_engine/runtime
    abort_generation_flag = True


def get_chat_lock() -> threading.Lock:
    """Trả về lock phù hợp (dùng chung lock nếu chat_llm và code_llm trỏ cùng 1 instance)."""
    return code_llm_lock if chat_llm is code_llm else chat_llm_lock


class _LlamaLoadConfig(TypedDict):
    n_gpu_layers: int
    use_mmap: bool
    use_mlock: bool


def load_llama_auto(model_path: str, n_ctx: int) -> Llama:
    """Khởi tạo Llama tối ưu chống ăn ổ cứng (giảm thiểu Disk I/O sau khi nạp).

    - use_mmap=False: Nạp toàn bộ model vào RAM/VRAM 1 lần, không đọc lắt nhắt từ disk.
    - use_mlock=True: Khóa model trong RAM vật lý, hạn chế OS đẩy xuống file swap.
    - n_gpu_layers=-1: Tự động đẩy lên GPU/iGPU nếu hỗ trợ, fallback về CPU nếu thiếu bộ nhớ.
    """
    cpu_threads = max(2, (os.cpu_count() or 4) // 2)
    can_mlock = bool(getattr(llama_cpp, "llama_supports_mlock", lambda: False)())

    configs: list[_LlamaLoadConfig] = [
        {"n_gpu_layers": -1, "use_mmap": False, "use_mlock": can_mlock},
        {"n_gpu_layers": -1, "use_mmap": False, "use_mlock": False},
        {"n_gpu_layers": 0, "use_mmap": False, "use_mlock": False},
    ]

    last_err: Exception | None = None
    for cfg in configs:
        try:
            return Llama(
                model_path=model_path,
                n_ctx=n_ctx,
                n_threads=cpu_threads,
                n_batch=512,
                verbose=False,
                **cfg,
            )
        except (OSError, RuntimeError, ValueError) as e:
            last_err = e

    msg = f"Không thể nạp model {model_path}: {last_err}"
    raise RuntimeError(msg)


def init_models_auto(studio: AICodingASMRStudio | None = None) -> None:  # noqa: C901 - complexity kept to avoid a risky refactor of streaming logic
    """Tải sẵn 2 model từ đường dẫn cố định vào bộ nhớ một lần duy nhất lúc khởi động."""
    global code_llm, chat_llm  # noqa: PLW0603 - intentional module-level state in llm_engine/runtime

    code_path = Path(CODE_MODEL_PATH).expanduser().resolve()
    chat_path = Path(CHAT_MODEL_PATH).expanduser().resolve()

    if code_llm is not None and chat_llm is not None:
        return

    if not code_path.is_file():
        msg = f"[err] Không tìm thấy Code Model tại: {code_path}\n"
        if studio:
            studio.push_term_line(msg, "out")
        raise FileNotFoundError(msg)

    if not chat_path.is_file():
        msg = f"[err] Không tìm thấy Chat Model tại: {chat_path}\n"
        if studio:
            studio.push_term_line(msg, "out")
        raise FileNotFoundError(msg)

    if code_llm is None:
        if studio:
            studio.push_term_line(
                f"[llama_cpp] Loading code model into RAM: {code_path.name}...\n",
                "out",
            )
        code_llm = load_llama_auto(str(code_path), n_ctx=3072)

    if chat_path == code_path:
        chat_llm = code_llm
    elif chat_llm is None:
        if studio:
            studio.push_term_line(
                f"[llama_cpp] Loading chat model into RAM: {chat_path.name}...\n",
                "out",
            )
        chat_llm = load_llama_auto(str(chat_path), n_ctx=512)

    if studio:
        studio.push_term_line(
            "[llama_cpp] Models locked in memory (mmap=OFF, Disk I/O minimized).\n",
            "out",
        )


# ==============================================================================
# XỬ LÝ VĂN BẢN & JSON OUTPUT TỪ LLM
# ==============================================================================
def strip_think_tags(text: str) -> str:
    """Loại bỏ toàn bộ khối <think>...</think> (kể cả khi bị cắt ngang chưa đóng thẻ)."""
    return re.sub(r"<think>.*?(?:</think>|$)", "", text, flags=re.DOTALL).strip()


def extract_json_safe(raw_text: str) -> dict[str, object]:
    """Làm sạch reasoning tokens và markdown fence trước khi parse JSON."""
    cleaned = strip_think_tags(raw_text)
    cleaned = re.sub(
        r"^```(?:json)?\s*|\s*```$",
        "",
        cleaned,
        flags=re.MULTILINE,
    ).strip()
    match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    parsed: object = json.loads(match.group(0)) if match else json.loads(cleaned)
    if not isinstance(parsed, dict):
        msg = "LLM output JSON is not an object"
        raise TypeError(msg)
    return cast("dict[str, object]", parsed)


def _cleanup_llama_null_files() -> None:
    """Close llama_cpp._utils devnull handles on exit to avoid ResourceWarning."""
    global code_llm, chat_llm  # noqa: PLW0603 - intentional module-level state in llm_engine/runtime
    code_llm = None
    chat_llm = None
    try:
        from llama_cpp import _utils as llama_utils  # noqa: PLC0415 - intentional lazy/local import so optional bridges stay loadable
    except Exception:  # noqa: BLE001 - bridges must not crash; broad catch keeps the app degraded but alive
        return
    for attr in ("outnull_file", "errnull_file"):
        stream = getattr(llama_utils, attr, None)
        if stream is not None and not getattr(stream, "closed", True):
            with contextlib.suppress(OSError):
                stream.close()


atexit.register(_cleanup_llama_null_files)
