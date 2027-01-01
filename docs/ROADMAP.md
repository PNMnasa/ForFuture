# Roadmap

Where **AI Vtuber Coding ASMR** is today and what comes next. This roadmap tracks themes rather than dates - items move when they are ready and tested.

- **Website version:** [website/roadmap.html](../website/roadmap.html) · [published page](https://pnmnasa.github.io/ForFuture/roadmap.html)
- **Status legend:** Shipped · Next · Decision needed · Exploring (ideas, not commitments)

## Shipped

- **Local pair-programming loop** - @Coder generates a blueprint, scaffolds a repo, looks up docs, streams every file character by character, @Reviewer audits it with an optional revision pass, then the branch is merged and pushed. Static fallbacks cover unusable model output.
- **Mechanical keyboard ASMR & ambience** - a 16-voice `sounddevice` mixer plays per-key WAV slices with Shift stagger, QWERTY-aware typing delays and occasional corrected typos, alongside simulated weather, cross-platform ambient rain and a virtual clock.
- **Cross-platform audio & structured logging** - ambient rain uses Windows `winmm` MCI on Windows and a portable `sounddevice`/`soundfile` loop player elsewhere, degrading with a logged warning when the file, device or libraries are missing; keyboard ASMR disables safely when its audio dependencies are absent. Root logging writes timestamped `DEBUG`/`INFO`/`WARNING`/`ERROR` lines to stderr and a rotating `.keysound/keysound.log` (`LOG_LEVEL`/`LOG_FILE`), replacing the remaining `print()` call sites.
- **Fake git, terminal & local `gh`** - branches, commits, merges, diff stats, `git log --graph` output and a stateful simulated `gh` CLI that persists repos and issues to a local gitignored JSON file and never runs the real binary or GitHub API.
- **24/7 `#lounge` worker** - @PM and @Intern banter, live-feed draining and viewer commands (`!help`, `!status`, `!weather`, `!rain`, `!coffee`, `!stretch`).
- **Optional streaming & desktop bridges** - Twitch/YouTube/Kick chat, X, GitHub, Discord, VTube Studio, OBS WebSocket v5, Context7 MCP, strictly local TTS/STT and vision, and read-only browser lookup with headed Firefox tabs. Missing credentials, URLs or libraries degrade cleanly.
- **OAuth Account Manager** - sign-in for YouTube, Twitch, X, Kick and GitHub with PKCE/device flows, OS keyring or restricted local session storage, automatic token refresh and environment-key precedence over stored sessions.
- **Two-endpoint split: Studio client + Dova-Manager** - the root `main.py` is gone; `dova/client` hosts the Studio (entry `python -m dova.client.main`, packaged as `keysound.exe`) and `dova/manager` is Dova-Manager (entry `python -m dova.manager.main`, packaged as `keysound-manager.exe`): API-key storage, platform-client registry and account login in `keys.py`/`clients.py`/`login.py`, also imported by the bridges as a library.
- **UI replaceability seam** - tkinter imports are confined to `dova/*/ui/` and the two entry modules; `dova/runtime.py` talks to the window through a `UiRoot` protocol, and a repo-audit invariant fails the build when the boundary breaks, keeping the UI swappable as tkinter is slated for removal from Python.
- **Strict typing everywhere** - basedpyright strict reports zero errors with local stubs for untyped deps (`typings/`), all untrusted JSON parsing goes through typed helpers in `dova/shared/json_utils.py`, and mypy --strict stays at zero; broad suppression debt was cut from ~250 comments to ~145, every one documented with a reason.
- **Runtime resilience & CI** - widgets stay on the Tk main thread through `ui_queue`, `llama_cpp` inference is lock-guarded, `Ctrl+R` soft reload keeps the GGUF models in RAM, and CI enforces Ruff, strict mypy, `compileall` and pytest.

## Next

- **Wire local memory recall into prompts** - `StudioMemory` already stores sprint facts and chat lines and ships tested recall helpers, but workers only write today. Feed relevant facts and context snippets into @Coder, @Reviewer and `#lounge` prompts, with tests proving writes become recalled context.
## Decision needed

These documented unresolved issues block follow-on work until an explicit decision is made and docs/tests are aligned:

- **GitHub posting policy** - [spec.md](spec.md) says the AI workflow never calls the real GitHub API, but `dova/core/ai_engine.py` posts sprint summary issues through `GitHubBridge.create_issue_async()` when `GITHUB_REPO` and a token are configured. Decide whether to keep real posting and update the spec, or route sprint summaries through the local simulated workflow instead.
- **Memory recall wiring** - decide whether the studio should be a writes-only log or inject recalled facts into coding, review and lounge prompts. Do not build features that assume memory is already used as prompt context until the recall wiring above lands.

## Exploring (not committed)

- **Packaged releases** - standalone builds or installers so running the studio does not require a Python toolchain.
- **Sound packs & custom hotkeys** - user-supplied keyboard/rain WAV packs and editable VTube Studio state-to-hotkey maps.
- **Sprint archive browser** - browse past simulated repos, diffs and review transcripts from local session history.
- **Broader automated UI coverage** - more headless regression tests around Tk queue draining, reload recovery and OAuth dialog flows.

## Contributing

Have an idea or want to pick something up? Read [CONTRIBUTING.md](CONTRIBUTING.md) for setup, verification commands, ground rules and a few good first issues, then open an issue using the repository's issue templates and mention the roadmap item you want to work on. Keep the architectural invariants in [AGENTS.md](AGENTS.md) in mind.
