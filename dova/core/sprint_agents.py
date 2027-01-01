"""Các tác nhân AI sinh blueprint dự án và review code."""

import logging
import random
from typing import TypedDict

from dova.shared.json_utils import as_dict, as_list
lazy from dova.environment.fake_env import FakeGitRepo

from . import llm_engine
from .llm_engine import extract_json_safe


class _ChatCompletionResponseMessage(TypedDict):
    content: str | None
    role: str
    tool_calls: object | None
    function_call: object | None


class _ChatCompletionResponseChoice(TypedDict):
    index: int
    message: _ChatCompletionResponseMessage
    logprobs: object | None
    finish_reason: str | None


class _CreateChatCompletionResponse(TypedDict):
    id: str
    object: str
    created: int
    model: str
    choices: list[_ChatCompletionResponseChoice]
    usage: object


logger = logging.getLogger(__name__)

MIN_BLUEPRINT_FILES = 2  # below this the blueprint falls back to the template sprint

PROJECT_IDEAS = [
    "an async HTTP rate limiter and retry client",
    "a lightweight event-driven pub/sub message broker",
    "a mini SQLite-backed URL shortener with analytics",
    "a multi-threaded directory watcher and file syncer",
    "a token-bucket API gateway middleware in Python",
    "a simple blockchain ledger with proof-of-work verification",
    "a terminal-based system resource monitor and alert engine",
    "a minimal Pomodoro CLI timer with session statistics",
    "a local JSON key-value cache with TTL expiration",
    "a markdown-to-HTML static blog generator",
]


class ProjectBlueprint(TypedDict):
    """Project blueprint."""

    project_name: str
    idea: str
    files: list[tuple[str, str, str]]


class ReviewResult(TypedDict):
    """Review result."""

    approved: bool
    feedback: str
    coder_reply: str


def generate_project_blueprint() -> ProjectBlueprint:
    """Sinh cấu trúc thư mục và danh sách task lập trình cho một sprint mới."""
    idea = random.choice(PROJECT_IDEAS)  # noqa: S311 - non-crypto randomness is intentional for simulated jitter/weather
    prompt = (
        f"Design a realistic multi-folder Python project using standard library for {idea}. "
        f"Return ONLY a JSON object with keys: "
        f"'project_name' (kebab-case string, max 22 chars) and 'files' "
        f"(a list of 3 Python file paths inside 'src/...', "
        f"each item having 'filepath' ending in .py, 'task_title' "
        f"(short 4-5 word checklist title), "
        f"and 'task' describing what classes/functions to implement)."
    )

    code_files: list[tuple[str, str, str]] = []
    proj_name = "ai-workspace-service"

    try:
        if llm_engine.code_llm is None:
            msg = "code_llm chưa được khởi tạo"
            raise RuntimeError(msg)  # noqa: TRY301 - raise inside try is intentional (wrap/re-raise path)

        with llm_engine.code_llm_lock:
            res = llm_engine.code_llm.create_chat_completion(
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "You are a software architect. Respond directly with a single "
                            "valid JSON object only. No explanation. /no_think"
                        ),
                    },
                    {"role": "user", "content": prompt},
                ],
                response_format={"type": "json_object"},
                temperature=0.65,
                max_tokens=1500,
            )
        raw_res: _CreateChatCompletionResponse = res  # type: ignore[assignment]  # non-streaming path; union narrowed at runtime
        raw_content = str(raw_res["choices"][0]["message"]["content"])
        blueprint = extract_json_safe(raw_content)
        proj_name = str(blueprint.get("project_name", proj_name)).strip()[:24]

        files = blueprint.get("files", [])
        for item_obj in as_list(files)[:3]:
            item = as_dict(item_obj)
            fpath = str(item.get("filepath", "")).strip().lstrip("/")
            ttitle = str(
                item.get("task_title", f"Implement {fpath.split('/')[-1]}"),
            ).strip()[:32]
            task = str(item.get("task", "Implement module logic.")).strip()
            if fpath and fpath.endswith(".py"):
                code_files.append((fpath, ttitle, task))
    except Exception as e:  # noqa: BLE001 - bridges must not crash; broad catch keeps the app degraded but alive
        logger.debug(
            "project blueprint generation failed, using fallback template: %s",
            e,
        )

    if len(code_files) < MIN_BLUEPRINT_FILES:
        proj_name = "event-stream-worker"
        code_files = [
            (
                "src/core/models.py",
                "Define core event models",
                "Define Event, Topic, and Subscription dataclasses.",
            ),
            (
                "src/core/broker.py",
                "Build async pub/sub broker",
                "Implement AsyncEventBroker with publish and subscribe methods.",
            ),
            (
                "src/main.py",
                "Create runnable entry demo",
                "Create a runnable entry point demonstrating event routing.",
            ),
        ]

    all_files = [
        (
            "SPEC.md",
            "Draft architecture spec",
            (
                "Write a concise technical specification (architecture, modules, data flow) "
                f"for project `{proj_name}` ({idea}). Use clean Markdown headings "
                "and bullet points."
            ),
        ),
        (
            "README.md",
            "Write project README",
            (
                f"Write a clear README.md for `{proj_name}` including Project Overview, "
                "Directory Structure, Installation, and Usage example in Markdown."
            ),
        ),
        *code_files,
    ]

    return {"project_name": proj_name, "idea": idea, "files": all_files}


def review_code_with_reviewer_role(
    filepath: str,
    code_text: str,
    git_repo: FakeGitRepo,
    *,
    allow_revision: bool,
) -> ReviewResult:
    """Đóng vai @Reviewer kiểm tra chất lượng code và phản hồi cho @Coder."""
    recent = git_repo.recent_logs(2)
    git_context = ""
    if recent:
        git_context = (
            "Recent git commits: "
            + ", ".join(f"{c['hash']} ({c['message']})" for c in recent)
            + ". "
        )

    approved_hint = "true"
    if allow_revision:
        approved_hint = (
            "false if you want one small improvement like try/except or validation, true if solid"
        )

    prompt = (
        f"{git_context}Review this Python file `{filepath}` written by @Coder:\n"
        f"```python\n{code_text[:1600]}\n```\n"
        f"Respond ONLY with a JSON object having keys: "
        f"'approved' (boolean: {approved_hint}), "
        f"'feedback' (one concise message under 15 words from @Reviewer to @Coder), and "
        f"'coder_reply' (short reply under 12 words from @Coder)."
    )

    try:
        if llm_engine.code_llm is None:
            msg = "code_llm chưa được khởi tạo"
            raise RuntimeError(msg)  # noqa: TRY301 - raise inside try is intentional (wrap/re-raise path)

        with llm_engine.code_llm_lock:
            res = llm_engine.code_llm.create_chat_completion(
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "You are @Reviewer pair-reviewing @Coder's Python file. "
                            "Focus on clean error handling, type hints, or input validation. "
                            "Respond with valid JSON only. /no_think"
                        ),
                    },
                    {"role": "user", "content": prompt},
                ],
                response_format={"type": "json_object"},
                temperature=0.6,
                max_tokens=900,
            )
        raw_res: _CreateChatCompletionResponse = res  # type: ignore[assignment]  # non-streaming path; union narrowed at runtime
        raw_content = str(raw_res["choices"][0]["message"]["content"])
        data = extract_json_safe(raw_content)
        raw_approved = data.get("approved", False)
        if not allow_revision:
            approved = True
        elif isinstance(raw_approved, bool):
            approved = raw_approved
        else:
            approved = str(raw_approved).strip().lower() in ("true", "1", "yes")
        return {
            "approved": approved,
            "feedback": str(
                data.get(
                    "feedback",
                    "Add explicit input validation and error handling.",
                ),
            ).strip(),
            "coder_reply": str(
                data.get("coder_reply", "Good catch, pausing to patch that now."),
            ).strip(),
        }
    except Exception:  # noqa: BLE001 - bridges must not crash; broad catch keeps the app degraded but alive
        return {
            "approved": True,
            "feedback": "Consistent with previous commits. LGTM!",
            "coder_reply": "Thanks! Merging into main now.",
        }
