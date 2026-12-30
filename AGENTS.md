# AGENTS.md

Instructions and project context for AI coding agents working in this repository (**AI Vtuber Coding ASMR** / `keysound`).

## Project Overview

A Tkinter desktop app (Python 3.15) that simulates an IDE where two local `llama_cpp` GGUF models pair-program in real time (`@Coder` & `@Reviewer` in `#pair`) while a background worker chats in `#lounge` (`@PM`, `@Intern`, and optional live external feeds). It synthesizes mechanical-keyboard sounds (`sounddevice`), ambient rain audio (Windows `winmm` MCI on Windows, portable `sounddevice`/`soundfile` elsewhere), simulated weather/clock/git history, and optional VTube Studio avatar hotkeys. Logging is configured centrally (stderr + rotating `keysound.log`, `LOG_LEVEL`/`LOG_FILE`).

## Repository Layout

- `main.py` - Application entry point; initializes audio, weather, optional bridges, Tk root, and `AppRuntime`.
- `ROADMAP.md` - Project roadmap (shipped, next, open decisions, exploring); mirrored on the static website at `website/roadmap.html`.
- `CONTRIBUTING.md` - Contributor setup, verification commands, ground rules, commit format, and good first issues.
- `source/config.py` - Single source of truth for all absolute file paths (`PROJECT_ROOT`-relative so `main.py` works from any cwd), including `LOG_FILE_PATH`.
- `source/logging_setup.py` - Idempotent root logging setup (`configure_logging()`): stderr handler plus rotating UTF-8 `keysound.log`, controlled by `LOG_LEVEL` and `LOG_FILE`; configured in `main.py`.
- `source/runtime.py` - `AppRuntime` managing worker threads, shutdown, and live soft restart (`reload_app()` / `Ctrl+R`).
- `source/core/`
  - `ai_engine.py` - Main coding sprint worker (`stream_ai_coding`) and character-by-character editor streaming (`write_file_stream`); re-exports `close_active_stream`/`init_models_auto` from `llm_engine` and `independent_lounge_chatter` from `lounge_worker`.
  - `llm_engine.py` - Owns `code_llm`/`chat_llm`, `llama_cpp` model loading, thread locks, abort flag, and safe JSON/text extraction.
  - `lounge_worker.py` - 24/7 `#lounge` worker (`independent_lounge_chatter`).
  - `memory.py` - `StudioMemory` local SQLite store for facts and chat lines (writes only; recall wiring is unresolved, see below).
  - `fake_gh_cli.py` - Local simulated `gh` CLI state (no real binary/HTTP calls).
  - `sprint_agents.py` - LLM-driven project blueprint generation and `@Reviewer` code review with static fallbacks.
  - `terminal_simulator.py` - Simulated terminal typing, project scaffolding, and fake git CLI output.
  - `ai_typing_sound.py` - Keystroke audio slicer and 16-voice `sounddevice` mixer.
  - `delay.py` - QWERTY distance map and realistic typing cadence (`calc_typing_delay`).
- `source/environment/fake_env.py` - `VirtualWeather`, `FakeGitRepo`, and fallback chat pools.
- `source/integrations/`
  - `account_manager.py` - OAuth sign-in/session storage for YouTube, Twitch, X, Kick, GitHub; `resolve_access_token()` falls back from env keys to stored OAuth sessions.
  - `browser_lookup.py` - Default-enabled read-only lookup across Stack Overflow, Python docs, and GitHub; opens headed Mozilla Firefox tabs when `BROWSER_LOOKUP_OPEN=1` (default).
  - `stream_chat.py`, `x_bridge.py`, `github_bridge.py`, `discord_bridge.py` - Optional live feed/posting bridges; env credentials take precedence over shared OAuth sessions.
  - `vtuber_bridge.py` - Optional VTube Studio WS bridge; auto-disables if `websockets` is missing.
  - `mcp_context7.py`, `mcp_bridge.py` - Context7 docs via `npx`; `mcp` imports are lazy and failures degrade to no docs.
  - `voice_bridge.py`, `vision_bridge.py`, `obs_bridge.py` - Strictly local TTS and explicit-file STT transcription (no microphone capture), local vision, and OBS WebSocket v5.
- `source/shared/` - `audio_player.py` (`WindowsMCIPlayer`, `SoundDevicePlayer`, `create_audio_player()` platform factory), `virtual_clock.py` (`VirtualClock`).
- `source/ui/` - Three-column Tkinter IDE (`studio_ui.py`), browser pane, account/OAuth dialog, and supporting panes/helpers.
- `assets/` - Git submodule (`ForFuture-assets`) holding keyboard and rain WAVs (`git submodule update --init --recursive`).
- `models/` - Gitignored local `.gguf` model files (filenames configured in `source/config.py`).
- `experiments/` - Standalone experimental scripts not imported by `main.py` (extra deps in `requirements-extras.txt`).
- `docs/` - Architecture notes (`docs/ARCHITECTURE.md`), VTube Studio setup (`docs/vtuber.md`), and commit template (`docs/.gitmessage.txt`).

## Setup & Verification Commands

```bash
# Core runtime dependencies
python -m pip install -r requirements.txt

# Dev linter (pinned Ruff 0.17.8; rules configured in [tool.ruff.lint] in pyproject.toml, target py315)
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
   - Long waits inside workers must use `stop_event.wait(...)` (or check `stop_event.is_set()`), and async loops must yield/poll stop state instead of blocking `Event.wait`, so shutdown and reload terminate cleanly within the join timeout.
   - Integration threads must never call Tk methods either. Account/OAuth dialog workers post results back to the dialog via a queue drained on the main thread, and non-main `reload()` calls enqueue through `studio.push_reload_request()`.

2. **Thread-safe LLM access**
   - `llama_cpp` inference is not thread-safe. Always hold `llm_engine.code_llm_lock` when calling `code_llm` and `llm_engine.get_chat_lock()` when calling `chat_llm` (handles the case where `chat_llm is code_llm`).

3. **Soft reload compatibility (`source/runtime.py`)**
   - Adding, renaming, or removing any module under `source/` requires updating `MODULE_ORDER` in `source/runtime.py` in dependency order.
   - `source.runtime` is intentionally omitted from `MODULE_ORDER`.
   - `AppRuntime._reload_code()` reloads every module in `MODULE_ORDER` (or imports lazy ones), saves/restores `llm_engine.code_llm` and `llm_engine.chat_llm` even on reload failure, and rebinds `stream_ai_coding`, `independent_lounge_chatter`, and `close_active_stream` from `source.core.ai_engine` only after success. Keep those exports intact.
   - `reload()` stops/joins both workers and integration threads, reloads code, rebuilds the UI, then restarts integration threads and workers. On code reload failure it keeps the current UI/workers and restarts integrations/workers with the restored models; on UI rebuild failure it logs the error, tries the previous UI class, and restarts integrations/workers on the available studio.
   - Reused objects across reloads: `sfx`, `weather`, `vtuber`, the shared `AccountManager`, local memory/browser lookup, and all bridge instances created in `main.py` (integration threads are restarted, not recreated). Workers, UI, and application modules are refreshed.
   - `AppRuntime` owns the single shared `AccountManager` passed from `main.py` to OAuth-aware bridges, the Accounts dialog, and `main.py`; keep env token precedence and OAuth fallback intact.

4. **Centralized paths**
   - Define any new asset, model, or runtime file path in `source/config.py` relative to `PROJECT_ROOT`. Do not hardcode cwd-relative paths.

5. **Graceful degradation & platform safety**
   - Optional feed/posting bridges (`stream_chat`, `x_bridge`, `github_bridge`, `discord_bridge`, `obs_bridge`, `voice_bridge`, `vision_bridge`, `vtuber_bridge`) must stay inactive or degrade safely when credentials, required URLs, or optional libraries (`websockets`, `mcp`, etc.) are absent. Network/subprocess failures must never crash the app.
   - Browser lookup and local SQLite memory are enabled by default and must still degrade safely offline/missing dependencies. VTube Studio is optional: it auto-disables when `websockets` is unavailable. Context7 imports `mcp` lazily and skips docs when `npx`/MCP is unavailable.
   - Keep stdlib-only bridges (`github_bridge.py`, `x_bridge.py`) free of third-party dependencies.
   - Platform-specific code (e.g., `winmm` MCI in `source/shared/audio_player.py`) must guard with `os.name == "nt"` so non-Windows environments continue to run cleanly; non-Windows ambient audio uses the portable `sounddevice` player.
   - Use module loggers (`logging.getLogger(__name__)`) for info/warnings/errors instead of `print()`; logging setup must stay idempotent across soft reloads.

## Unresolved Issues

Do not build extensions on top of these unresolved issues without an explicit decision first.

- **Real GitHub API vs simulated GitHub workflow (`spec.md` line 16)**: The spec says the AI workflow must never call the real GitHub API, but `source/core/ai_engine.py` posts sprint summary issues through the real `GitHubBridge.create_issue_async()` when `GITHUB_REPO`/token is configured. Decision: keep real GitHub posting; the spec/implementation conflict remains unresolved.
- **Memory recall is not wired**: `StudioMemory.recall_facts()` and `build_context_snippet()` exist and are unit-tested, but `ai_engine.py` and `lounge_worker.py` only write (`remember_fact`, `log_message`); nothing injects recalled facts into prompts. This is an unimplemented feature gap, not obsolescence. Do not claim memory is used as future context until recall is wired.

## Code Style, Linting & Conventions

- **Ruff (`ruff==0.17.8`)**: `ruff check .` must pass with 0 findings across `main.py`, `source/`, and `experiments/`.
- **Suppressions**: Never use bare `# noqa` or disable rules globally. Always use a rule-specific suppression with a brief reason, e.g. `except Exception:  # noqa: BLE001 - bridge must never crash the app`.
- **Typing & idioms**:
  - Do not use `from __future__ import annotations` (see `.agents/rules/no-future-annotations.md`); use `X | None` union syntax (avoids `RUF013`).
  - Annotate mutable class attributes with `typing.ClassVar` or initialize them in `__init__` (avoids `RUF012`).
  - Use `.encode()` instead of `.encode("utf-8")` (`UP012`).
- **Secrets & large files**: Never commit `vts_token.txt`, API tokens, or `.gguf` model binaries.
- **Cryptographic hashing**: Use `hashlib.sha256()` (or stronger) for any hashing. `hashlib.sha1()` is forbidden - it fails static analysis. Even for non-security uses like fake commit hashes in `fake_env.py`, SHA-1 is not permitted.
- **Commit messages** (`docs/.gitmessage.txt`): Follow `feat | fix | docs | style | refactor | test | chore | update : <message>` (optional scope, e.g. `refactor(source): ...`).
