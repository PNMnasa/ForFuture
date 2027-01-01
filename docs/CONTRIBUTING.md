# Contributing to AI Vtuber Coding ASMR

Thanks for wanting to help! This project is a Tkinter desktop app where two local
`llama_cpp` GGUF models pair-program in a simulated IDE while a background worker
keeps `#lounge` alive. Contributions of all sizes are welcome — bug reports, docs,
tests, and focused features.

## Quick setup

1. Fork the repository and clone it **with the assets submodule**:

   ```bash
   git clone --recurse-submodules https://github.com/<your-user>/ForFuture.git
   cd ForFuture
   ```

   If you already cloned without submodules, run:

   ```bash
   git submodule update --init --recursive
   ```

2. Install [Python 3.15](https://www.python.org/) (the target runtime and CI version).

3. Install runtime and development dependencies:

   ```bash
   python -m pip install -r requirements.txt
   python -m pip install -r requirements-dev.txt
   ```

   The GGUF models are gitignored and large — you only need them to actually run the
   app, not for linting, type checking, or unit tests. See
   [README.md](../README.md#model) for the two expected filenames.

4. (Optional) Enable and configure external integrations by copying
   [.env.example](../.env.example) to `.env`. Everything optional degrades cleanly when
   credentials or libraries are missing.

## Verification before opening a pull request

Run the same checks as CI from the repository root:

```bash
ruff check .
mypy --strict dova/ scripts/ tests/
basedpyright dova/ tests/
python -m compileall -q dova/ scripts/
pytest -q
python scripts/clean_check.py   # optional: full repo audit
```

- Do **not** launch the endpoints just to verify static changes — they open GUI
  windows and (for the client) load local GGUF models.
- If you add or change a `.json` / `.jsonl` file, make sure it parses as UTF-8 JSON.
- If you add or modify HTML/CSS under `website/`, keep relative links consistent and
  check them locally.

## Ground rules

The full architectural invariants live in [AGENTS.md](AGENTS.md). The short version:

- **Tk main-thread ownership** — worker and integration threads must never call Tk
  widget methods. Push updates through `studio.push_*()` / `studio.ui_queue`.
- **Thread-safe LLM access** — hold `llm_engine.code_llm_lock` for `code_llm` calls
  and `llm_engine.get_chat_lock()` for `chat_llm` calls.
- **Soft reload compatibility** — adding, renaming, or removing a module under
  `dova/` requires updating `MODULE_ORDER` in `dova/runtime.py` in dependency
  order. Keep `dova.runtime` out of that list.
- **Centralized paths** — define new runtime/asset/model file paths in
  `dova/config.py` relative to `PROJECT_ROOT`; no cwd-relative paths.
- **Graceful degradation & platform safety** — optional bridges/audio/vision must
  stay inactive or log a warning when credentials, devices, or optional libraries are
  missing. Guard OS-specific code (such as Windows `winmm` MCI) with
  `os.name == "nt"`.
- **No secrets or binaries in git** — never commit `vts_token.txt`, API tokens,
  `.env`, `.keysound/`, or `.gguf` model files.
- **Runtime state lives in `.keysound/`** — logs, the SQLite memory DB, OAuth fallback
  files, and the simulated `gh` state are gitignored and centralized via
  `STATE_DIR` in `dova/config.py`.
- **Logging, not `print()`** — use `logging.getLogger(__name__)` with
  `debug`/`info`/`warning`/`error` as appropriate. Both endpoints configure the root
  logger (stderr + rotating `.keysound/keysound.log`); `LOG_LEVEL` and `LOG_FILE`
  control it.

### Code style

- Ruff (`ruff==0.17.8`, rules configured in `[tool.ruff.lint]` in `pyproject.toml`) must pass with zero findings. See [LINT_TESTING.md](LINT_TESTING.md) for the full linting workflow and fix guidance.
- Never use bare `# noqa` or disable rules globally; use a rule-specific suppression
  with a brief reason, e.g. `except Exception:  # noqa: BLE001 - bridge must never crash the app`.
- Do not use `from __future__ import annotations`; use `X | None` unions.
- Annotate mutable class attributes with `typing.ClassVar` or set them in `__init__`.
- Use `.encode()` instead of `.encode("utf-8")`.
- Use `hashlib.sha256()` (or stronger) for any hashing; SHA-1 is forbidden.

### Commit messages

Follow `docs/.gitmessage.txt`:

```text
feat | fix | docs | style | refactor | test | chore | update : <message>
```

Scopes are optional, e.g. `refactor(dova): ...` or `docs: ...`.

## Issues and pull requests

- Use the repository issue templates for bug reports and feature requests. For
  setup questions or ideas, start a GitHub Discussion.
- Report security vulnerabilities privately — see [SECURITY.md](SECURITY.md), not
  public issues.
- Keep pull requests focused. Include tests for behavior changes and update docs
  (README, ROADMAP, website, AGENTS if architecture changed) when relevant.
- Mention which roadmap item or issue a PR addresses, and note any platform you
  tested on (Windows, macOS, Linux).

## Good first issues

These are small, self-contained starter tasks that don't require loading a local
model. Claim one by commenting on or opening an issue with the
`good first issue` label:

1. **Add CLI logging flags to `dova/client/main.py`** — support optional `--log-level` and
   `--no-log-file` arguments that forward to `configure_logging()`, while keeping
   current defaults and env vars working. Add unit tests for argument parsing and
   the resulting logger configuration.
2. **Test the portable audio callback with stubbed backends** — add deterministic
   unit tests for `SoundDevicePlayer._callback` and `play_loop`/`play_once` in
   `dova/shared/audio_player.py` using fake `sounddevice`/`soundfile` objects. Cover
   loop wrap-around, one-shot completion, volume clamping, and short buffers without
   touching a real output device.
3. **Add MCP bridge failure-mode tests** — cover `MCPClientBridge.call_tool` in
   `dova/integrations/mcp_bridge.py` with a fake subprocess: handshake timeout,
   malformed/non-JSON lines, missing `result`, and spawn errors. Assert it returns
   `""` and logs a warning instead of raising or printing.
4. **Add cross-platform audio setup notes** — document the runtime requirements for
   the `sounddevice` backend on Linux (PortAudio package) and macOS in
   [README.md](../README.md) and `website/quickstart.html`, and mention Windows uses
   `winmm` MCI while other platforms use the portable `sounddevice` player.
5. **Test logging reload idempotency** — add a test that reloads
   `dova/logging_setup.py` (or runs `AppRuntime._reload_code`) and verifies
   `configure_logging()` still leaves exactly one console handler and one file
   handler, including when `LOG_FILE` changes between reloads.

If none of these fit, pick a small item from [ROADMAP.md](ROADMAP.md) or propose your
own idea in an issue first so we can agree on scope.
