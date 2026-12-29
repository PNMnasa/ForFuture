# AGENTS.md

Instructions and project context for AI coding agents working in this repository (**AI Vtuber Coding ASMR** / `keysound`).

## Project Overview

A Tkinter desktop app (Python 3.15) that simulates an IDE where two local `llama_cpp` GGUF models pair-program in real time (`@Coder` & `@Reviewer` in `#pair`) while a background worker chats in `#lounge` (`@PM`, `@Intern`, and optional live external feeds). It synthesizes mechanical-keyboard sounds (`sounddevice`), ambient rain audio (Windows `winmm` MCI), simulated weather/clock/git history, and optional VTube Studio avatar hotkeys.

## Repository Layout

- `main.py` — Application entry point; initializes audio, weather, optional bridges, Tk root, and `AppRuntime`.
- `source/config.py` — Single source of truth for all absolute file paths (`PROJECT_ROOT`-relative so `main.py` works from any cwd).
- `source/runtime.py` — `AppRuntime` managing worker threads, shutdown, and live soft restart (`reload_app()` / `Ctrl+R`).
- `source/core/`
  - `ai_engine.py` — Main coding sprint worker (`stream_ai_coding`) and character-by-character editor streaming (`write_file_stream`).
  - `llm_engine.py` — `llama_cpp` model loading, thread locks, abort flag, and safe JSON/text extraction.
  - `lounge_worker.py` — 24/7 `#lounge` worker (`independent_lounge_chatter`).
  - `sprint_agents.py` — LLM-driven project blueprint generation and `@Reviewer` code review with static fallbacks.
  - `terminal_simulator.py` — Simulated terminal typing, project scaffolding, and fake git CLI output.
  - `ai_typing_sound.py` — Keystroke audio slicer and 16-voice `sounddevice` mixer.
  - `delay.py` — QWERTY distance map and realistic typing cadence (`calc_typing_delay`).
- `source/environment/fake_env.py` — `VirtualWeather`, `FakeGitRepo`, and fallback chat pools.
- `source/integrations/` — Optional bridges: `vtuber_bridge.py` (VTube Studio WS), `mcp_context7.py` & `mcp_bridge.py` (Context7 docs via `npx`), `stream_chat.py` (Twitch/YouTube/Kick), `x_bridge.py` (X API v2), `github_bridge.py` (GitHub REST API).
- `source/shared/` — `audio_player.py` (`WindowsMCIPlayer`), `virtual_clock.py` (`VirtualClock`).
- `source/ui/studio_ui.py` — Three-column Tkinter IDE (`AICodingASMRStudio`).
- `assets/` — Git submodule (`ForFuture-assets`) holding keyboard and rain WAVs (`git submodule update --init --recursive`).
- `models/` — Gitignored local `.gguf` model files (filenames configured in `source/config.py`).
- `experiments/` — Standalone experimental scripts not imported by `main.py` (extra deps in `requirements-extras.txt`).
- `docs/` — Architecture notes (`docs/ARCHITECTURE.md`), VTube Studio setup (`docs/vtuber.md`), and commit template (`docs/.gitmessage.txt`).

## Setup & Verification Commands

```bash
# Core runtime dependencies
python -m pip install -r requirements.txt

# Dev linter (pinned Ruff 0.17.7; there is no ruff.toml — default rule set applies)
python -m pip install -r requirements-dev.txt

# Run the application
python main.py
```

Before concluding any code change, run the checks enforced by `.github/workflows/ci.yml` from the repo root:

```bash
ruff check .
mypy --strict main.py source/ tests/
python -m compileall -q main.py source/ experiments/
```

- If any `.json` or `.jsonl` file is added or modified, verify it parses cleanly as UTF-8 JSON.
- If a `tests/` directory exists, run `pytest -q`.
- Do not launch `main.py` just to verify static changes unless explicitly requested (it opens a GUI window and loads local GGUF models).

## Architectural Invariants

1. **Tkinter main-thread ownership**
   - Worker threads (`coding-worker`, `lounge-worker`, and integration threads) must **never** call Tk widget methods directly.
   - Always push UI updates through `studio.push_*()` methods onto `studio.ui_queue` (`queue.SimpleQueue`), drained on the main thread by `_poll_ui_queue()`.
   - Long waits inside workers must use `stop_event.wait(...)` (or check `stop_event.is_set()`) so shutdown and reload terminate cleanly within the join timeout.

2. **Thread-safe LLM access**
   - `llama_cpp` inference is not thread-safe. Always hold `llm_engine.code_llm_lock` when calling `code_llm` and `llm_engine.get_chat_lock()` when calling `chat_llm` (handles the case where `chat_llm is code_llm`).

3. **Soft reload compatibility (`source/runtime.py`)**
   - Adding, renaming, or removing any module under `source/` requires updating `MODULE_ORDER` in `source/runtime.py` in dependency order.
   - `source.runtime` is intentionally omitted from `MODULE_ORDER`.
   - `AppRuntime._reload_code()` saves and restores `llm_engine.code_llm` and `llm_engine.chat_llm` across reloads and rebinds `stream_ai_coding`, `independent_lounge_chatter`, and `close_active_stream` from `source.core.ai_engine`. Keep those exports intact.
   - Hardware/bridge singletons (`sfx`, `weather`, `vtuber`) are reused across reloads rather than recreated.

4. **Centralized paths**
   - Define any new asset, model, or runtime file path in `source/config.py` relative to `PROJECT_ROOT`. Do not hardcode cwd-relative paths.

5. **Graceful degradation & platform safety**
   - All external integrations (`stream_chat`, `x_bridge`, `github_bridge`, `vtuber_bridge`, `mcp_context7`) must stay inactive when their environment variables or optional libraries are absent, and network/subprocess failures must never crash the app.
   - Keep stdlib-only bridges (`github_bridge.py`, `x_bridge.py`) free of third-party dependencies.
   - Platform-specific code (e.g., `winmm` MCI in `source/shared/audio_player.py`) must guard with `os.name == "nt"` so non-Windows environments continue to run cleanly.

## Code Style, Linting & Conventions

- **Ruff (`ruff==0.17.7`)**: `ruff check .` must pass with 0 findings across `main.py`, `source/`, and `experiments/`.
- **Suppressions**: Never use bare `# noqa` or disable rules globally. Always use a rule-specific suppression with a brief reason, e.g. `except Exception:  # noqa: BLE001 - bridge must never crash the app`.
- **Typing & idioms**:
  - Prefer `from __future__ import annotations` and `X | None` union syntax (avoids `RUF013`).
  - Annotate mutable class attributes with `typing.ClassVar` or initialize them in `__init__` (avoids `RUF012`).
  - Use `.encode()` instead of `.encode("utf-8")` (`UP012`).
- **Secrets & large files**: Never commit `vts_token.txt`, API tokens, or `.gguf` model binaries.
- **Cryptographic hashing**: Use `hashlib.sha256()` (or stronger) for any hashing. `hashlib.sha1()` is forbidden — it fails static analysis. Even for non-security uses like fake commit hashes in `fake_env.py`, SHA-1 is not permitted.
- **Commit messages** (`docs/.gitmessage.txt`): Follow `feat | fix | docs | style | refactor | test | chore | update : <message>` (optional scope, e.g. `refactor(source): ...`).
