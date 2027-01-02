# pyright: reportPrivateUsage=false
import pytest

# sprint_agents pulls in llm_engine, which imports llama_cpp at module level.
pytest.importorskip("llama_cpp")

from dova.core import llm_engine
from dova.core.sprint_agents import (
    MIN_BLUEPRINT_FILES,
    PROJECT_IDEAS,
    generate_project_blueprint,
    review_code_with_reviewer_role,
)
from dova.environment.fake_env import FakeGitRepo


class FakeLlm:
    """Stands in for llama_cpp.Llama: returns a canned chat completion."""

    def __init__(self, content: str, *, fail: bool = False) -> None:
        self._content = content
        self._fail = fail
        self.calls: list[dict[str, object]] = []

    def create_chat_completion(self, **kwargs: object) -> dict[str, object]:
        self.calls.append(kwargs)
        if self._fail:
            msg = "model exploded"
            raise RuntimeError(msg)
        return {"choices": [{"message": {"content": self._content}}]}


BLUEPRINT_JSON = """
{"project_name": "kebab-service-name", "files": [
  {"filepath": "/src/core/loop.py", "task_title": "Build the loop", "task": "Implement loop."},
  {"filepath": "src/core/io.py", "task_title": "Build io", "task": "Implement io."},
  {"filepath": "notes.txt", "task_title": "Not python", "task": "Ignore me."},
  {"filepath": "src/extra.py", "task_title": "Extra", "task": "Ignored: only 3 files."}
]}
"""

REVIEW_JSON = '{"approved": true, "feedback": "Nice types.", "coder_reply": "Thanks!"}'


def test_blueprint_falls_back_to_template_without_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(llm_engine, "code_llm", None)
    blueprint = generate_project_blueprint()
    assert blueprint["project_name"] == "event-stream-worker"
    filepaths = [filepath for filepath, _title, _task in blueprint["files"]]
    assert filepaths == [
        "SPEC.md",
        "README.md",
        "src/core/models.py",
        "src/core/broker.py",
        "src/main.py",
    ]
    assert blueprint["idea"] in PROJECT_IDEAS


def test_blueprint_uses_model_output_and_normalizes_files(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeLlm(BLUEPRINT_JSON)
    monkeypatch.setattr(llm_engine, "code_llm", fake)
    blueprint = generate_project_blueprint()
    assert blueprint["project_name"] == "kebab-service-name"
    filepaths = [filepath for filepath, _title, _task in blueprint["files"]]
    # Leading slash stripped, non-.py dropped, capped at 3, then SPEC/README prepended.
    assert filepaths == ["SPEC.md", "README.md", "src/core/loop.py", "src/core/io.py"]
    assert len(fake.calls) == 1
    assert fake.calls[0]["temperature"] == 0.65


def test_blueprint_falls_back_when_model_fails_or_is_too_small(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    failing = FakeLlm("{}", fail=True)
    monkeypatch.setattr(llm_engine, "code_llm", failing)
    assert generate_project_blueprint()["project_name"] == "event-stream-worker"

    tiny = FakeLlm('{"project_name": "tiny", "files": [{"filepath": "a.py"}]}')
    monkeypatch.setattr(llm_engine, "code_llm", tiny)
    blueprint = generate_project_blueprint()
    assert blueprint["project_name"] == "event-stream-worker"
    assert len(blueprint["files"]) == 5


def test_min_blueprint_files_threshold() -> None:
    assert MIN_BLUEPRINT_FILES == 2


def test_review_parses_model_verdict(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeLlm(REVIEW_JSON)
    monkeypatch.setattr(llm_engine, "code_llm", fake)
    result = review_code_with_reviewer_role(
        "src/x.py",
        "def main() -> None:\n    pass\n",
        FakeGitRepo(),
        allow_revision=True,
    )
    assert result == {
        "approved": True,
        "feedback": "Nice types.",
        "coder_reply": "Thanks!",
    }
    prompt = str(fake.calls[0]["messages"])
    assert "src/x.py" in prompt


def test_review_force_approves_when_revision_disallowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeLlm('{"approved": false, "feedback": "redo", "coder_reply": "ok"}')
    monkeypatch.setattr(llm_engine, "code_llm", fake)
    result = review_code_with_reviewer_role(
        "src/x.py",
        "x = 1\n",
        FakeGitRepo(),
        allow_revision=False,
    )
    assert result["approved"] is True


def test_review_coerces_string_verdicts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm_engine, "code_llm", FakeLlm('{"approved": "yes"}'))
    result = review_code_with_reviewer_role(
        "src/x.py",
        "x = 1\n",
        FakeGitRepo(),
        allow_revision=True,
    )
    assert result["approved"] is True
    monkeypatch.setattr(llm_engine, "code_llm", FakeLlm('{"approved": "nope"}'))
    rejected = review_code_with_reviewer_role(
        "src/x.py",
        "x = 1\n",
        FakeGitRepo(),
        allow_revision=True,
    )
    assert rejected["approved"] is False
    assert rejected["feedback"]  # default feedback text fills blanks


def test_review_falls_back_when_model_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm_engine, "code_llm", None)
    result = review_code_with_reviewer_role(
        "src/x.py",
        "x = 1\n",
        FakeGitRepo(),
        allow_revision=True,
    )
    assert result["approved"] is True
    assert result["feedback"] == "Consistent with previous commits. LGTM!"
