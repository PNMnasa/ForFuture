# Architecture

## Packages

- `source/core/ai_engine.py` — loads the GGUF models with `llama_cpp`, generates the project blueprint, streams each file character-by-character, runs fake git operations, and hosts the two worker loops (`stream_ai_coding`, `independent_lounge_chatter`).
- `source/core/ai_typing_sound.py` — slices a concatenated WAV into per-key clips and plays up to 16 overlapping voices through `sounddevice`. Shift + key clicks are staggered by ~25 ms.
- `source/core/delay.py` — QWERTY key positions and `calc_typing_delay()` for realistic typing cadence.
- `source/environment/fake_env.py` — simulated weather (with Windows MCI rain audio), accelerated studio clock, and in-memory git history.
- `source/ui/studio_ui.py` — three-column Tkinter IDE (Explorer/Tasks, Editor/Terminal, two chat channels).
- `source/integrations/` — VTube Studio websocket bridge and Context7 MCP clients.
- `source/config.py` — single source of truth for paths; derived from `__file__`.

## Threading

The Tkinter mainloop owns all widgets on the main thread. Worker threads never touch widgets: every `studio.push_*()` call enqueues an event into `queue.SimpleQueue`, which `_poll_ui_queue()` drains every 15 ms on the main thread. Two daemon threads run continuously until `stop_event` is set: the coding worker and the lounge chatter worker. The lounge worker shares the same lock as the coding worker when both model globals point at one `Llama`.

`source/runtime.py` owns both workers and the Tk root. `AppRuntime.reload()` (also exposed as `reload_app()`) is a full soft restart: it stops and joins **both** workers, re-imports every `source/` module from disk in dependency order, restores the saved `code_llm`/`chat_llm` objects into the reloaded `ai_engine`, rebinds the worker function references held by `runtime`, disposes the old studio, destroys its widgets and builds a fresh `AICodingASMRStudio`, then starts both workers again. `init_models_auto()` sees both globals populated and returns without touching disk. `source/runtime.py` is excluded from the reload list because it owns the live restart logic; the audio/VTuber bridge objects are reused to avoid reopening devices. `AppRuntime.shutdown()` stops everything.

## Data flow

```
LLM stream -> ai_engine -> studio.push_char()/push_term_*()/push_chat_msg()
                        -> ui_queue -> _poll_ui_queue() -> Tk widgets
                        -> sfx.play_char() -> sounddevice callback -> speakers
                        -> vtuber.trigger_state() -> VTube Studio hotkeys
```

`write_file_stream()` holds the model lock while typing, so the UI updates stay synchronized with the generated tokens. Repetition detection only triggers on repeated markdown fences, so ordinary repeated source lines are never discarded.

## External dependencies

- GGUF files under `models/` (see `source/config.py` for expected names).
- Context7 MCP is fetched with `npx` at runtime; failures are logged and the app continues without docs.
- VTube Studio uses `ws://localhost:8001` and a token stored in `vts_token.txt`.
