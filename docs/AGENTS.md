# AGENTS.md — AI Vtuber Coding ASMR (`keysound`)

Tkinter desktop app (Python 3.15) where two local `llama_cpp` GGUF models pair-program in real time (`@Coder`/`@Reviewer` in `#pair`) while a background worker chats in `#lounge` (`@PM`, `@Intern`, optional live feeds). Mechanical-keyboard sounds (`sounddevice`), ambient rain (Windows `winmm` MCI / portable `sounddevice`), simulated weather/clock/git, optional VTube Studio avatar hotkeys.

## Project Layout

| Path | Contents |
|------|----------|
| `main.py` | Entry point; creates audio, weather, bridges, Tk root, and `AppRuntime`. |
| `dova/` | Application package: `config.py`, `context.py`, `logging_setup.py`, `runtime.py`, `settings.py`, `core/`, `environment/`, `integrations/`, `shared/`, `ui/`, `script_audit/`. |
| `tests/` | Unit tests (`pytest`). |
| `scripts/` | Repository helper scripts (`clean_check.py` runs `dova.script_audit`). |
| `docs/` | All project docs: `AGENTS.md`, `ARCHITECTURE.md`, `CONTRIBUTING.md`, `LINT_TESTING.md`, `ROADMAP.md`, `SECURITY.md`, `spec.md`, `vtuber.md`. |
| `packaging/` | PyInstaller spec (`keysound.spec`). |
| `website/` | Static GitHub Pages site (mirrors `docs/ROADMAP.md`). |
| `.keysound/` | Gitignored runtime state: logs, memory DB, OAuth fallback files, simulated `gh` state. |
| `assets/` | Git submodule (`ForFuture-assets`) with keyboard/rain WAVs. |
| `models/` | Gitignored local `.gguf` models. |

## Quick Start

```bash
# Core deps (runtime)
python -m pip install -r requirements.txt

# Dev deps (lint, typecheck, test)
python -m pip install -r requirements-dev.txt

# Run app (loads GGUF models from ./models)
python main.py
```

## Verification (run from repo root)

```bash
ruff check .                    # lint (ruff==0.17.8, config in pyproject.toml)
mypy --strict main.py dova/ scripts/ tests/
python -m compileall -q main.py dova/ scripts/
pytest -q                       # if tests/ exists
python scripts/clean_check.py   # optional full repo audit
```

- Do **not** launch `main.py` to verify static changes (opens GUI, loads models).
- JSON/JSONL files must parse as UTF-8.
- Assets are a git submodule: `git submodule update --init --recursive`.

## Architecture Essentials

| Area | Rule |
|------|------|
| **Tk thread** | Workers/integration threads **never** call Tk widgets. Push updates via `studio.push_*()` → `studio.ui_queue` → drained by `_poll_ui_queue()` (15 ms). |
| **LLM thread-safety** | `llama_cpp` not thread-safe. Hold `llm_engine.code_llm_lock` for `code_llm`; `llm_engine.get_chat_lock()` for `chat_llm` (handles shared instance). |
| **Soft reload** | `Ctrl+R` or `reload_app()`: stops/joins workers + integrations, reimports `dova/` modules in dependency order (`MODULE_ORDER` in `runtime.py`), restores `code_llm`/`chat_llm`, rebuilds UI, restarts workers/integrations. `dova.runtime` excluded from reload. |
| **Paths** | All asset/model/runtime paths in `dova/config.py` relative to `PROJECT_ROOT`. Writable runtime state goes under `STATE_DIR` (`PROJECT_ROOT / ".keysound"`). No cwd-relative paths. |
| **Degradation** | Optional bridges (stream_chat, x_bridge, github_bridge, discord_bridge, vtuber_bridge, mcp, voice, vision, obs) must stay inactive or log warning when creds/libs missing. Never crash. `os.name == "nt"` guards for Windows `winmm` MCI. |
| **Logging** | `logging.getLogger(__name__)` only. `main.py` calls `configure_logging()` (stderr + rotating `.keysound/keysound.log`). `LOG_LEVEL` / `LOG_FILE` env vars control it. Idempotent across reloads. |

## Unresolved — Do Not Build On

- **Real GitHub API vs simulated**: Spec forbids real API; `ai_engine.py` posts sprint summaries via `GitHubBridge.create_issue_async()` when configured. Kept as-is; conflict unresolved.
- **Memory recall not wired**: `StudioMemory.recall_facts()`/`build_context_snippet()` exist and tested, but workers only write (`remember_fact`, `log_message`). Nothing injects recalled facts into prompts.

## Code Style (Ruff 0.17.8, target py315)

- `ruff check .` = 0 findings.
- No bare `# noqa`; always `# noqa: CODE - reason`.
- No `from __future__ import annotations`; use `X | None`.
- Mutable class attrs → `ClassVar` or `__init__`.
- `.encode()` not `.encode("utf-8")`.
- `hashlib.sha256()` minimum; SHA-1 forbidden (even for fake hashes).
- Never commit `vts_token.txt`, tokens, `.gguf` models.
- Commits: `feat|fix|docs|style|refactor|test|chore|update: <msg>` (scope optional).

## Key Files

- `main.py` — entry, creates bridges/services/runtime/UI
- `dova/runtime.py` — `AppRuntime`, `reload_app()`, `MODULE_ORDER`, worker lifecycle
- `dova/config.py` — `PROJECT_ROOT`, `STATE_DIR`, all absolute paths
- `dova/core/llm_engine.py` — `code_llm`/`chat_llm`, locks, model loading
- `dova/core/ai_engine.py` — `stream_ai_coding`, `write_file_stream`
- `dova/ui/studio_ui.py` — three-column Tkinter IDE
- `dova/integrations/account_manager.py` — OAuth + env fallback
- `docs/ARCHITECTURE.md` — deeper design notes
- `docs/CONTRIBUTING.md` — setup, checks, good first issues
- `docs/ROADMAP.md` — shipped, next, open decisions, exploring
- `docs/spec.md` — plain-language product rules
- `docs/SECURITY.md` — private vulnerability reporting
