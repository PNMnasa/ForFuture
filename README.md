# AI Vtuber Coding ASMR

A fake IDE where two local LLMs pair-program in real time while the app types their code, plays mechanical-keyboard sounds, simulates rain/weather, and drives a VTube Studio avatar. Ships as **two endpoints**:

- **Studio client** (`dova.client`) — the coding ASMR desktop app.
- **Dova-Manager** (`dova.manager`) — account & API-key management (OAuth sign-in, platform-client sessions, credential storage).

![AI Vtuber Coding ASMR Preview](docs/preview.png)

## How to clone
```bash
git clone --recurse-submodules https://github.com/PNMnasa/ForFuture.git
```
if you forget it
```bash
# git clone https://github.com/PNMnasa/ForFuture.git
# run it
git submodule update --init --recursive
```

## Requirements

- Python 3.15
- The GGUF models in `models/` (gitignored - download separately)
- Node.js + `npx` for Context7 docs via MCP (optional - lookup is skipped if unavailable)
- Mozilla Firefox for visible headed browser lookup searches (optional - lookups still run without opening tabs)
- Cross-platform rain audio: Windows uses `winmm` MCI, other platforms use `sounddevice`/`soundfile` (on Linux install PortAudio)
- VTube Studio (optional - the bridge disables itself if `websockets` is absent or VTS is offline)

## Model

Configured in `dova/config.py` (place both files inside `models/`):
- code: [`qwen2.5-coder-1.5b-instruct-q4_k_m.gguf`](https://huggingface.co/Qwen/Qwen2.5-Coder-1.5B-Instruct-GGUF/resolve/main/qwen2.5-coder-1.5b-instruct-q4_k_m.gguf)
- chat: [`qwen2.5-0.5b-instruct-q4_k_m.gguf`](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/main/qwen2.5-0.5b-instruct-q4_k_m.gguf)

## Install & run

```bash
python -m pip install .

# Studio client (loads GGUF models from ./models)
python -m dova.client.main

# Dova-Manager (accounts, API keys, platform clients)
python -m dova.manager.main
```

If the package is installed (`pip install .`), the same endpoints are available as
console scripts: `keysound` and `keysound-manager`.

### What Dova-Manager manages

Dova-Manager is a small Tkinter tool for the platform accounts the studio's live
bridges use:

- **Account login** - OBS-style Connect Account dialog for YouTube, Twitch, X, Kick
  and GitHub. You sign in once through each platform's own browser popup; tokens
  are stored locally and never logged.
- **Platform-client management** - OAuth app identifiers/secrets come from
  environment variables or a gitignored local config file; PKCE/device flows and
  session coercion live in `dova/manager/clients.py`.
- **Credential storage** - sessions go to the OS keyring when available, or a
  gitignored local fallback file under `.keysound/` (`dova/manager/keys.py`).
  Manual environment keys take precedence over stored sessions; expiring tokens
  refresh automatically when a refresh token exists.
- The Manager's real GitHub connection is strictly separate from the AI's
  simulated `gh` CLI.

Optional Vtuber Studio:
[Connect with Vtube Studio](docs/vtuber.md)

## Layout

```
.
├── dova/                      # application package
│   ├── client/                # endpoint 1: Studio client
│   │   ├── main.py            # entry point (audio, weather, bridges, runtime, UI)
│   │   └── ui/                # all Tkinter code: studio_ui, panes, animator,
│   │                          #   keycap bar, theme, tk_utils
│   ├── manager/               # endpoint 2: Dova-Manager
│   │   ├── main.py            # entry point (Tk dialog launcher)
│   │   ├── keys.py            # SessionStore, resolve_access_token (keyring/fallback)
│   │   ├── clients.py         # OAuth app configs, platform registry, PKCE
│   │   ├── login.py           # AccountManager (connect/refresh/status/disconnect)
│   │   └── ui/dialog.py       # Connect Accounts dialog
│   ├── core/                  # ai_engine, ai_typing_sound, delay, editor_stream,
│   │                          # fake_gh_cli, fake_gh_parsing, llm_engine,
│   │                          # lounge_worker, memory, sprint_agents,
│   │                          # terminal_simulator
│   ├── environment/           # fake_env (weather, simulated git repo)
│   ├── integrations/          # browser_lookup, stream_chat, x_bridge,
│   │                          # github_bridge, discord_bridge, vtuber_bridge,
│   │                          # mcp_bridge, mcp_context7, voice_bridge,
│   │                          # vision_bridge, obs_bridge
│   ├── shared/                # audio_player, virtual_clock, json_utils
│   ├── config.py              # all absolute paths (assets, models, .keysound state)
│   ├── context.py             # Bridges / Services / WorkerContext bundles
│   ├── logging_setup.py       # console + rotating file logging (LOG_LEVEL, LOG_FILE)
│   ├── runtime.py             # AppRuntime: worker threads + reload_app()
│   └── settings.py            # pydantic-settings environment configuration
├── tests/                     # unit tests
├── scripts/
│   └── clean_check.py         # repo audit entry point (script_audit)
├── packaging/
│   └── keysound.spec          # PyInstaller onedir build (keysound + keysound-manager)
├── docs/                      # AGENTS, ARCHITECTURE, CONTRIBUTING, LINT_TESTING,
│                              # ROADMAP, SECURITY, spec, vtuber, preview.png
├── website/                   # static GitHub Pages site (incl. roadmap.html)
├── assets/
│   ├── keyboard/              # key-sound config + concatenated WAV
│   └── rain/                  # ambient rain/thunder WAVs
├── models/                    # GGUF files (gitignored)
├── .keysound/                 # gitignored runtime state (logs, memory DB, tokens)
└── pyproject.toml             # project metadata, dependencies, dev group, tool config
```

Tkinter is confined to `dova/client/ui/`, `dova/manager/ui/` and the two thin
`main.py` entry modules - core, runtime and bridges are tkinter-free behind small
Protocols, enforced by a repo audit invariant (tkinter is slated for removal from
Python, so the UI stays replaceable).

## Lint testing

See [docs/LINT_TESTING.md](docs/LINT_TESTING.md) for installing Ruff, running the
linter, understanding findings, and fixing issues.

## Reload

`reload_app()` performs a full soft restart - it behaves like launching the app from scratch, but keeps the GGUF models in memory:

Press **Ctrl+R** in the app window, or call it from Python in the same process:

```python
from dova.runtime import reload_app

reload_app()
```

It stops and joins **both** workers and the integration threads, re-imports every `dova/` module from disk (the modules listed in `MODULE_ORDER` in `dova/runtime.py` - all application modules except `runtime.py` itself - so edited code takes effect), destroys and rebuilds the whole Tkinter UI, resets project/tasks/chat/terminal, then restarts integration threads and fresh workers. The loaded `Llama` instances are saved from `dova/core/llm_engine.py` before the re-import and restored into it afterwards (even if the re-import fails), so `init_models_auto()` never reads the models from disk again. Shared objects created in `dova/client/main.py` are reused across reloads rather than recreated: the audio/weather/VTube Studio hardware bridges (`sfx`, `weather`, `vtuber`), the shared `AccountManager`, local memory, browser lookup, and the stream/social/OBS/voice/vision bridge instances. If code reload fails, the current UI/workers keep running with the restored models and integrations are restarted safely; if only the UI rebuild fails, the runtime logs it, tries the previous UI class, and restarts integrations/workers on the available studio.

Call it from the main thread; calls from another thread are marshalled onto the Tk thread through `studio.push_reload_request()`. `dova/runtime.py` itself is not re-imported (it owns the live restart logic). Use `AppRuntime.shutdown()` for a full stop.

All runtime paths are centralized in `dova/config.py`, so the endpoints work from any current directory. Writable state (logs, SQLite memory, OAuth fallback files, simulated `gh` state, VTube Studio token) lives in the gitignored `.keysound/` directory via `STATE_DIR`. See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for threading and data flow.

## Logging

Both endpoints call `dova.logging_setup.configure_logging()`, which writes timestamped
`DEBUG`/`INFO`/`WARNING`/`ERROR` lines to stderr and to a rotating UTF-8
`.keysound/keysound.log` (1 MB, 3 backups). Configure it with environment
variables:

- `LOG_LEVEL` - `DEBUG`, `INFO` (default), `WARNING`, `ERROR`, `CRITICAL`, or a numeric level.
- `LOG_FILE` - custom log path; set to `off`/`0` to log to stderr only.

Optional bridges, audio, and integrations log warnings and degrade gracefully instead
of printing to stdout or crashing the app.

## Roadmap

See [docs/ROADMAP.md](docs/ROADMAP.md) for what ships today, what is next, the open decisions still blocking follow-on work, and ideas being explored. The same roadmap is published on the [project website](https://pnmnasa.github.io/ForFuture/roadmap.html).

## Contributing

Want to help? Read [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md) for setup, the verification
commands, architectural ground rules, and a few labeled good first issues.

## License

Source-available for personal, non-commercial, and educational use until December 31, 2026. Commercial and competitive use is prohibited - see [LICENSE](LICENSE) for full terms.
