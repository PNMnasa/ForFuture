# AI Vtuber Coding ASMR

A fake IDE where two local LLMs pair-program in real time while the app types their code, plays mechanical-keyboard sounds, simulates rain/weather, and drives a VTube Studio avatar.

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

Configured in `source/config.py` (place both files inside `models/`):
- code: [`qwen2.5-coder-1.5b-instruct-q4_k_m.gguf`](https://huggingface.co/Qwen/Qwen2.5-Coder-1.5B-Instruct-GGUF/resolve/main/qwen2.5-coder-1.5b-instruct-q4_k_m.gguf)
- chat: [`qwen2.5-0.5b-instruct-q4_k_m.gguf`](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/main/qwen2.5-0.5b-instruct-q4_k_m.gguf)

## Install & run

```bash
python -m pip install -r requirements.txt
python main.py
```

Optional Vtuber Studio:
[Connect with Vtube Studio](docs/vtuber.md)

Optional experiments:

```bash
python -m pip install -r requirements-extras.txt
python experiments/chess_gauntlet.py
python experiments/sd15_cpu.py
```

## Layout

```
.
├── main.py                  # application entry point
├── ROADMAP.md               # shipped, next, open decisions, exploring
├── CONTRIBUTING.md          # setup, checks, ground rules, good first issues
├── source/                  # application package
│   ├── config.py            # all absolute paths (assets, models, log file, token)
│   ├── logging_setup.py     # console + rotating file logging (LOG_LEVEL, LOG_FILE)
│   ├── runtime.py           # AppRuntime: worker threads + reload_app()
│   ├── core/                # ai_engine, ai_typing_sound, delay, fake_gh_cli,
│   │                        # llm_engine, lounge_worker, memory, sprint_agents,
│   │                        # terminal_simulator
│   ├── environment/         # fake_env (weather, simulated git repo)
│   ├── integrations/        # account_manager, browser_lookup, stream_chat, x_bridge,
│   │                        # github_bridge, discord_bridge, vtuber_bridge,
│   │                        # mcp_bridge, mcp_context7, voice_bridge,
│   │                        # vision_bridge, obs_bridge
│   ├── shared/              # audio_player (Windows MCI / portable sounddevice), virtual_clock
│   └── ui/                  # studio_ui (Tkinter IDE), browser pane, accounts dialog
├── assets/
│   ├── keyboard/            # key-sound config + concatenated WAV
│   └── rain/                # ambient rain/thunder WAVs
├── models/                  # GGUF files (gitignored)
├── experiments/             # standalone scripts (not part of the app)
├── website/                 # static GitHub Pages site (incl. roadmap.html)
├── docs/
│   ├── ARCHITECTURE.md      # design notes
│   └── preview.png          # README screenshot
├── vts_token.txt            # VTube Studio auth token
└── requirements*.txt
```

## Lint testing

Linting is static analysis: it catches import-order problems, unused names, typing
mistakes and suspicious patterns **without launching the app or its models**.
The project uses [Ruff](https://docs.astral.sh/ruff/). Lint rule selection, ignores
and per-file exceptions live in `[tool.ruff.lint]` in `pyproject.toml` - pin the tool
version to keep results reproducible across machines and CI (see
`requirements-dev.txt`).

### 1. Install the linter (once)

Ruff is a dev-only tool, so it is deliberately not in `requirements.txt`:

```bash
python -m pip install -r requirements-dev.txt
ruff --version   # should report 0.17.8
```

### 2. Run the check

Always run from the repository root, so the paths in the output match this layout:

```bash
ruff check .                  # every Python file (app + experiments)
ruff check main.py source/    # only the application
ruff check experiments/       # only the standalone scripts
```

A clean run prints `All checks passed!` and exits **0**. Findings exit non-zero,
which is what makes the command usable as a CI gate or a pre-commit hook.

Useful variants:

```bash
ruff check . --statistics               # counts per rule, no long error listings
ruff check . --output-format json       # machine-readable report
ruff check . --select I,F               # limit to specific rule families
```

### 3. Read the findings

Each finding is `CODE file:line:col: message`. The rules seen in this codebase are:

| Code | Name | What it flags | Fix approach |
|---|---|---|---|
| `I001` | unsorted-imports | Import block not sorted/grouped | autofix (`--fix`) |
| `F401` | unused-import | Imported but never used | autofix (`--fix`), or remove manually |
| `UP012` | unnecessary-encode-utf8 | `.encode("utf-8")` can be `.encode()` | autofix (`--fix`) |
| `RUF012` | mutable-class-default | Mutable class attribute (dict/list/set) | annotate with `typing.ClassVar` or move into `__init__` |
| `RUF013` | implicit-optional | `x: str = None` instead of `str \| None` | unsafe autofix (`--fix --unsafe-fixes`), review |
| `BLE001` | catch-exception-or-base-exception | `except Exception:` swallows everything | catch specific exceptions, or add a targeted `# noqa: BLE001` with a reason |
| `S110` | try-except-pass | Failed call silently ignored | log the exception, or add a targeted `# noqa: S110` with a reason |
| `SIM102` | collapsible-if | Nested `if`s that can be joined with `and` | manual refactor |
| `SIM117` | multiple-with-statements | Nested `with` statements | combine into one `with` |

### 4. Fix findings

Autofix in two passes so the risky changes stay visible in the diff:

```bash
ruff check --fix .                    # safe fixes only: imports, unused names, .encode
git diff                              # review what changed
ruff check --fix --unsafe-fixes .     # also rewrites implicit Optionals
git diff                              # review again - these can change typing behavior
```

The remaining findings (`BLE001`, `S110`, `RUF012`, `SIM102`, `SIM117`) need manual
edits. When a broad catch or silent failure is intentional, suppress it narrowly and
explain why, e.g. `except Exception:  # noqa: BLE001 - bridge must never crash the app`.
Never add a bare `# noqa` or disable a rule globally.

### 5. Definition of done

Before committing:

1. `ruff check .` exits 0.
2. Every suppression is rule-specific (`# noqa: CODE`) and has a reason.
3. The autofix diff has been reviewed - no exception handling was made stricter or
   looser by accident.
4. New files were included in the check (running `ruff check .`, not a single path,
   guarantees this).

The current tree is clean: `ruff check .` prints `All checks passed!`. Before a
future cleanup pass, record a fresh baseline with `ruff check . --statistics` so you
can tell whether the count is going down.

## Reload

`reload_app()` performs a full soft restart - it behaves like launching the app from scratch, but keeps the GGUF models in memory:

Press **Ctrl+R** in the app window, or call it from Python in the same process:

```python
from source.runtime import reload_app
reload_app()
```

It stops and joins **both** workers and the integration threads, re-imports every `source/` module from disk (the modules listed in `MODULE_ORDER` in `source/runtime.py` - all application modules except `runtime.py` itself - so edited code takes effect), destroys and rebuilds the whole Tkinter UI, resets project/tasks/chat/terminal, then restarts integration threads and fresh workers. The loaded `Llama` instances are saved from `source/core/llm_engine.py` before the re-import and restored into it afterwards (even if the re-import fails), so `init_models_auto()` never reads the models from disk again. Shared objects created in `main.py` are reused across reloads rather than recreated: the audio/weather/VTube Studio hardware bridges (`sfx`, `weather`, `vtuber`), the shared `AccountManager`, local memory, browser lookup, and the stream/social/OBS/voice/vision bridge instances. If code reload fails, the current UI/workers keep running with the restored models and integrations are restarted safely; if only the UI rebuild fails, the runtime logs it, tries the previous UI class, and restarts integrations/workers on the available studio.

Call it from the main thread; calls from another thread are marshalled onto the Tk thread through `studio.push_reload_request()`. `source/runtime.py` itself is not re-imported (it owns the live restart logic). Use `AppRuntime.shutdown()` for a full stop.

All runtime paths are centralized in `source/config.py`, so `main.py` works from any current directory. See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for threading and data flow.

## Logging

`main.py` calls `source.logging_setup.configure_logging()`, which writes timestamped
`DEBUG`/`INFO`/`WARNING`/`ERROR` lines to stderr and to a rotating UTF-8
`keysound.log` (1 MB, 3 backups) in the project root. Configure it with environment
variables:

- `LOG_LEVEL` - `DEBUG`, `INFO` (default), `WARNING`, `ERROR`, `CRITICAL`, or a numeric level.
- `LOG_FILE` - custom log path; set to `off`/`0` to log to stderr only.

Override either setting for a single run, or combine both flags:

```bash
python main.py --log-level DEBUG --no-log-file
```

`--log-level` accepts the five level names above (case-insensitive). An unknown
name exits with a usage error. `--no-log-file` disables file logging even when
`LOG_FILE` is set. Omitted flags leave the corresponding environment settings intact.

Optional bridges, audio, and integrations log warnings and degrade gracefully instead
of printing to stdout or crashing the app.

## Roadmap

See [ROADMAP.md](ROADMAP.md) for what ships today, what is next, the open decisions still blocking follow-on work, and ideas being explored. The same roadmap is published on the [project website](https://pnmnasa.github.io/ForFuture/roadmap.html).

## Contributing

Want to help? Read [CONTRIBUTING.md](CONTRIBUTING.md) for setup, the verification
commands, architectural ground rules, and a few labeled good first issues.

## License

Source-available for personal, non-commercial, and educational use until December 31, 2026. Commercial and competitive use is prohibited - see [LICENSE](LICENSE) for full terms.
