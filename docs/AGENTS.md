# AGENTS.md — AI Vtuber Coding ASMR (`keysound`)

Two-endpoint desktop app (Python 3.15). The **Studio client** (`dova.client`) runs a
fake IDE where two local `llama_cpp` GGUF models pair-program in real time
(`@Coder`/`@Reviewer` in `#pair`) while a background worker chats in `#lounge`
(`@PM`, `@Intern`, optional live feeds). **Dova-Manager** (`dova.manager`) is the
account/API-key manager endpoint: OAuth sign-in, platform-client sessions, and
credential storage. Mechanical-keyboard sounds (`sounddevice`), ambient rain
(Windows `winmm` MCI / portable `sounddevice`), simulated weather/clock/git,
optional VTube Studio avatar hotkeys.

## Project Layout

| Path | Contents |
|------|----------|
| `dova/client/` | Studio endpoint: `main.py` (entry), `ui/` (all Tkinter: studio_ui, panes, animator, theme, tk_utils). |
| `dova/manager/` | Dova-Manager endpoint: `main.py` (entry), `keys.py` (SessionStore, `resolve_access_token`), `clients.py` (platform OAuth specs/registry), `login.py` (`AccountManager` flows), `ui/dialog.py` (Connect Accounts dialog). |
| `dova/core/` | `ai_engine`, `ai_typing_sound`, `delay`, `editor_stream`, `fake_gh_cli`, `fake_gh_parsing`, `llm_engine`, `lounge_worker`, `memory`, `sprint_agents`, `terminal_simulator`. |
| `dova/integrations/` | Bridges: `browser_lookup`, `stream_chat`, `x_bridge`, `github_bridge`, `discord_bridge`, `vtuber_bridge`, `mcp_bridge`, `mcp_context7`, `voice_bridge`, `vision_bridge`, `obs_bridge`. |
| `dova/shared/` | `audio_player` (Windows MCI / portable sounddevice), `virtual_clock`, `json_utils` (typed JSON boundary helpers). |
| `dova/config.py` | All absolute paths (`PROJECT_ROOT`, `STATE_DIR`, assets, models, manager paths). |
| `dova/runtime.py` | `AppRuntime`: worker threads, integration lifecycle, `reload_app()`, `MODULE_ORDER`. Tkinter-free (uses the `UiRoot` protocol). |
| `dova/context.py`, `dova/settings.py`, `dova/logging_setup.py` | Bridges/Services bundles, pydantic-settings env config, logging setup. |
| `typings/` | Local type stubs for untyped deps (`sounddevice`, `soundfile`); basedpyright `stubPath`. |
| `tests/` | Unit tests (`pytest`, coverage `--cov=dova --cov-branch`). |
| `scripts/` | `clean_check.py` (runs `script_audit`) + `script_audit/` check modules. |
| `docs/` | All project docs: `AGENTS.md`, `ARCHITECTURE.md`, `CONTRIBUTING.md`, `LINT_TESTING.md`, `MODERN_WEB_GUIDANCE.md`, `ROADMAP.md`, `SECURITY.md`, `spec.md`, `vtuber.md`. |
| `packaging/` | PyInstaller spec (`keysound.spec`) — builds `keysound.exe` (client) + `keysound-manager.exe`. |
| `website/` | Static GitHub Pages site (mirrors `docs/ROADMAP.md`). |
| `.keysound/` | Gitignored runtime state: logs, memory DB, manager session fallback, simulated `gh` state. |
| `assets/` | Git submodule (`ForFuture-assets`) with keyboard/rain WAVs. |
| `models/` | Gitignored local `.gguf` models. |

## Endpoints (no root `main.py`)

```bash
# Studio client (loads GGUF models from ./models)
python -m dova.client.main          # or the `keysound` console script

# Dova-Manager (accounts, API keys, platform clients)
python -m dova.manager.main         # or the `keysound-manager` console script
```

`dova/manager` is also a library: bridges import
`from dova.manager import AccountManager, resolve_access_token`.

## Verification (run from repo root)

```bash
ruff check .                    # lint (ruff==0.17.8, config in pyproject.toml)
mypy --strict dova/ scripts/ tests/
basedpyright dova/ tests/       # strict; typings/ supplies local stubs
python -m compileall -q dova/ scripts/
pytest -q                       # unit tests + coverage
python scripts/clean_check.py   # optional full repo audit
```

- Do **not** launch the endpoints to verify static changes (they open GUIs / load models).
- JSON/JSONL files must parse as UTF-8.
- Assets are a git submodule: `git submodule update --init --recursive`.

## Architecture Essentials

| Area | Rule |
|------|------|
| **UI seam** | tkinter imports exist ONLY in `dova/*/ui/**` and the two `dova/*/main.py` entry modules. Core/runtime/bridges use the `UiRoot` protocol instead — enforced by a `script_audit` invariant (tkinter is slated for removal from Python; keep the UI replaceable). |
| **Tk thread** | Workers/integration threads **never** call widgets. Push updates via `studio.push_*()` → `studio.ui_queue` → drained by `_poll_ui_queue()` (15 ms). |
| **LLM thread-safety** | `llama_cpp` not thread-safe. Hold `llm_engine.code_llm_lock` for `code_llm`; `llm_engine.get_chat_lock()` for `chat_llm` (handles shared instance). |
| **Soft reload** | `Ctrl+R` or `reload_app()`: stops/joins workers + integrations, reimports `dova/` modules in dependency order (`MODULE_ORDER` in `runtime.py`), restores `code_llm`/`chat_llm`, rebuilds UI, restarts workers/integrations. `dova.runtime` excluded from reload. |
| **Paths** | All asset/model/runtime paths in `dova/config.py` relative to `PROJECT_ROOT`. Writable runtime state goes under `STATE_DIR` (`PROJECT_ROOT / ".keysound"`). No cwd-relative paths. |
| **Degradation** | Optional bridges must stay inactive or log a warning when creds/libs are missing. Never crash. `os.name == "nt"` guards for Windows `winmm` MCI. |
| **JSON boundaries** | Parse untrusted payloads with `dova/shared/json_utils.py` (`as_dict`/`as_list`/`as_str`/`loads_object`/...). Never hand-roll `isinstance(x, dict)` narrowing (breaks strict type checking). |
| **Logging** | `logging.getLogger(__name__)` only. Endpoints call `configure_logging()` (stderr + rotating `.keysound/keysound.log`). `LOG_LEVEL` / `LOG_FILE` env vars control it. Idempotent across reloads. |

## Unresolved — Do Not Build On

- **Real GitHub API vs simulated**: Spec forbids real API; `ai_engine.py` posts sprint summaries via `GitHubBridge.create_issue_async()` when configured. Kept as-is; conflict unresolved.
- **Memory recall not wired**: `StudioMemory.recall_facts()`/`build_context_snippet()` exist and tested, but workers only write (`remember_fact`, `log_message`). Nothing injects recalled facts into prompts.
- **Base64 session fallback**: `dova/manager/keys.py` stores fallback OAuth sessions Base64-obfuscated (not encrypted) when the keyring is unavailable; flagged by the repo audit invariant by design.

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

- `dova/client/main.py` — Studio entry: audio, weather, bridges, `AppRuntime`, Tk UI
- `dova/manager/main.py` — Dova-Manager entry (accounts, API keys, platform clients)
- `dova/runtime.py` — `AppRuntime`, `reload_app()`, `MODULE_ORDER`, worker lifecycle
- `dova/config.py` — `PROJECT_ROOT`, `STATE_DIR`, all absolute paths
- `dova/core/llm_engine.py` — `code_llm`/`chat_llm`, locks, model loading
- `dova/core/ai_engine.py` — `stream_ai_coding`, `write_file_stream`
- `dova/client/ui/studio_ui.py` — three-column Tkinter IDE
- `dova/manager/keys.py` — `SessionStore` + `resolve_access_token` (keyring / file fallback)
- `docs/ARCHITECTURE.md` — deeper design notes
- `docs/CONTRIBUTING.md` — setup, checks, good first issues
- `docs/ROADMAP.md` — shipped, next, open decisions, exploring
- `docs/spec.md` — plain-language product rules
- `docs/MODERN_WEB_GUIDANCE.md` — website SVG icon & static web guidelines
- `docs/SECURITY.md` — private vulnerability reporting
