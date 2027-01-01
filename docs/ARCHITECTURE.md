# Architecture

## Endpoint split

The application is a single `dova/` package with two thin endpoints on top of one
shared core:

- **Studio client** - `python -m dova.client.main` (or the `keysound` console
  script). Builds the audio/weather/bridge stack, opens the Tkinter studio UI and
  runs the `AppRuntime` mainloop.
- **Dova-Manager** - `python -m dova.manager.main` (or `keysound-manager`). A
  small Tkinter tool for account login, platform-client management and credential
  storage. It re-exports its domain through `dova/manager/__init__.py`, so the
  studio's bridges import `from dova.manager import AccountManager,
  resolve_access_token`.

There is no root `main.py`; everything lives under the `dova/` package.

## Repository layout

- `dova/client/` - Studio endpoint: `main.py` (bootstrap) and `ui/` (all Tkinter).
- `dova/manager/` - Dova-Manager endpoint: `keys.py`, `clients.py`, `login.py`,
  `ui/dialog.py`, `main.py`.
- `dova/core/`, `dova/environment/`, `dova/integrations/`, `dova/shared/` - shared
  core used by both endpoints.
- `tests/` - unit tests.
- `scripts/` - repository helpers such as `clean_check.py` (runs `script_audit`).
- `docs/` - architecture, contributing, lint testing, roadmap, security, spec, VTube Studio setup, and agent notes.
- `packaging/keysound.spec` - PyInstaller onedir build spec producing **two**
  executables (`keysound` client, `keysound-manager`).
- `website/` - static GitHub Pages site.
- `.keysound/` - gitignored runtime state (`keysound.log`, `memory.db`, manager session fallback, `fake_gh_state.json`, `vts_token.txt`).

## Packages

- `dova/client/main.py` - Studio bootstrap: audio players, weather, bridges, the
  Tk root, `AppRuntime` and the Tk mainloop, wrapped in `main()`.
- `dova/client/ui/studio_ui.py` - three-column Tkinter IDE (Explorer/Tasks,
  Editor/Terminal, two chat channels), plus browser pane, panes, animator, theme
  and `tk_utils` modules. This directory (with `dova/manager/ui/` and the two
  entry modules) is the only place tkinter may be imported.
- `dova/manager/keys.py` - `SessionStore` (OS keyring or restricted local
  fallback file), `_KeyringProtocol`, `_try_import_keyring`, and
  `resolve_access_token` with environment-key precedence.
- `dova/manager/clients.py` - `OAuthAppConfig`, `AccountSession`, the platform
  OAuth spec registry, `load_oauth_app_config` and `generate_pkce_pair`.
- `dova/manager/login.py` - `AccountManager` (connect/refresh/status/label/disconnect)
  with `_HTTPResponse`, `_safe_urlopen`, `_post_form_json` and `_build_session`.
- `dova/manager/ui/dialog.py` - the OBS-style Connect Accounts dialog.
- `dova/core/llm_engine.py` - owns `code_llm`/`chat_llm`, loads the GGUF models with `llama_cpp`, and provides thread locks, abort flag, and safe JSON/text extraction.
- `dova/core/ai_engine.py` - generates the project blueprint, streams each file character-by-character, runs fake git operations, hosts the coding worker loop (`stream_ai_coding`), and re-exports worker helpers for runtime compatibility.
- `dova/core/editor_stream.py` - streams generated files token-by-token into the editor with think-tag stripping, fence handling and mid-file reviewer pings.
- `dova/core/lounge_worker.py` - hosts the continuous `#lounge` worker loop (`independent_lounge_chatter`).
- `dova/core/memory.py` - local SQLite store for facts and chat lines (`StudioMemory`), backed by the SQLAlchemy 2.0 ORM; recall helpers exist, but workers currently only write (recall wiring is listed as unresolved in `AGENTS.md`).
- `dova/core/fake_gh_cli.py` - stateful local simulation of `gh` without invoking the real CLI or GitHub API.
- `dova/core/ai_typing_sound.py` - slices a concatenated WAV into per-key clips and plays up to 16 overlapping voices through `sounddevice`. Shift + key clicks are staggered by ~25 ms.
- `dova/core/delay.py` - QWERTY key positions and `calc_typing_delay()` for realistic typing cadence.
- `dova/core/terminal_simulator.py` - types fake shell commands into the terminal and renders git diff/history output.
- `dova/core/sprint_agents.py` - blueprint generation and @Reviewer review flows with static fallbacks for unusable model output.
- `dova/environment/fake_env.py` - simulated weather (ambient rain audio via `dova/shared/audio_player.py`, which uses Windows `winmm` MCI on Windows and a portable `sounddevice`/`soundfile` player elsewhere), `FakeGitRepo` history, and fallback chat pools; `dova/shared/virtual_clock.py` owns the accelerated studio clock.
- `dova/integrations/browser_lookup.py` - read-only lookup across Stack Overflow, Python docs, and GitHub; opens headed Mozilla Firefox tabs when enabled, then Context7 supplements afterward.
- `dova/integrations/stream_chat.py`, `x_bridge.py`, `github_bridge.py`, `discord_bridge.py` - optional live feed/posting bridges sharing the shared `AccountManager` from `dova.manager`.
- `dova/integrations/vtuber_bridge.py`, `mcp_context7.py`, `mcp_bridge.py`, `voice_bridge.py`, `vision_bridge.py`, `obs_bridge.py` - optional VTube Studio, Context7 MCP, local voice (TTS plus explicit-file STT with no microphone capture), local vision, and OBS WebSocket bridges.
- `dova/shared/json_utils.py` - typed helpers (`as_dict`, `as_list`, `as_str`, ...) for untrusted JSON at module boundaries.
- `dova/config.py` - single source of truth for paths; derived from `__file__`. `STATE_DIR` points at the gitignored `.keysound/` directory holding logs, SQLite memory, OAuth fallback files, the VTube Studio token, and simulated `gh` state.
- `dova/logging_setup.py` - idempotent root logging setup used by both endpoints: stderr console handler plus rotating UTF-8 `.keysound/keysound.log`, controlled by `LOG_LEVEL` and `LOG_FILE`.

## Tkinter replacement boundary

tkinter is slated for removal from Python, so every tkinter import is confined to
`dova/client/ui/**`, `dova/manager/ui/**`, `dova/client/main.py` and
`dova/manager/main.py`. The rest of the code stays tkinter-free behind small
Protocols:

- `dova/runtime.py` defines `UiRoot`/`UiWidget` - the minimal surface of the Tk
  root the runtime touches (`winfo_children()`/`destroy()`). No tkinter import
  exists in `runtime.py`, so a future non-Tk UI only has to satisfy the protocol.
- `scripts/script_audit/checks/invariants.py` enforces the seam: the repo audit
  fails when `import tkinter` / `from tkinter` appears outside the allowed UI
  layers and entry modules. Tests are exempt (they fake tkinter objects without
  launching a GUI).

## Threading

The Tkinter mainloop owns all widgets on the main thread. Worker and integration threads never touch widgets: every `studio.push_*()` call enqueues an event into `queue.SimpleQueue`, which `_poll_ui_queue()` drains every 15 ms on the main thread. The OAuth dialog runs its blocking sign-in worker off-thread and posts results back through a queue drained on the main thread; non-main reload calls are marshalled through `studio.push_reload_request()`. Two daemon threads run continuously until `stop_event` is set: the coding worker and the lounge chatter worker. The lounge worker shares the same lock as the coding worker when both model globals point at one `Llama`. Integration threads use stop events with bounded join timeouts, and async loops poll stop state instead of blocking the event loop.

`dova/runtime.py` owns both workers, integration lifecycle, the shared `AccountManager`, and the UI root. `AppRuntime.reload()` (also exposed as `reload_app()`) is a full soft restart: it stops and joins **both** workers and integration threads, reloads every `dova/` module from disk in dependency order (importing lazy modules too), saves `code_llm`/`chat_llm` from `dova/core/llm_engine.py` and restores them into `llm_engine` afterwards even if reloading fails, rebinds the worker function references held by `runtime`, disposes the old studio, destroys its widgets and builds a fresh `AICodingASMRStudio`, then restarts integration threads and both workers. `init_models_auto()` sees both globals populated and returns without touching disk. On code reload failure, the current UI/workers are kept and integrations/workers restart with the restored models; if only the UI rebuild fails, it logs the error, tries the previous UI class, and restarts integrations/workers on the available studio. `dova/runtime.py` is excluded from the reload list because it owns the live restart logic. Shared objects created in `dova/client/main.py` are reused rather than recreated: `sfx`, `weather`, `vtuber`, the shared `AccountManager`, `memory`, `browser_lookup`, and all bridge instances (their threads are restarted). `AppRuntime.shutdown()` stops workers, integrations, and active generation.

## Data flow

```
LLM stream -> ai_engine -> studio.push_char()/push_term_*()/push_chat_msg()
                        -> ui_queue -> _poll_ui_queue() -> Tk widgets
                        -> sfx.play_char() -> sounddevice callback -> speakers
                        -> vtuber.trigger_state() -> VTube Studio hotkeys
```

`write_file_stream()` holds the model lock while typing, so the UI updates stay synchronized with the generated tokens. Repetition detection only triggers on repeated markdown fences, so ordinary repeated source lines are never discarded.

## External dependencies

- GGUF files under `models/` (see `dova/config.py` for expected names).
- Browser lookup searches the read-only dev sources over HTTP and opens visible headed Mozilla Firefox tabs when available; missing Firefox or offline failures degrade gracefully to no opened tab/results.
- Context7 MCP is fetched with `npx` at runtime; `mcp` is imported lazily and failures are logged while the app continues without docs.
- VTube Studio uses `ws://localhost:8001` and a token stored in `.keysound/vts_token.txt`; the bridge auto-disables when the optional `websockets` library is absent.
- SQLite memory writes to `.keysound/memory.db` by default through SQLAlchemy 2.0 (path centralized in `dova/config.py`); OAuth sessions use the OS keyring or a gitignored fallback session file under `.keysound/`.
