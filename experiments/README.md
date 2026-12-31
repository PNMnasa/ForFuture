# Experiments

Standalone scripts and utilities, not imported by `main.py`. Install their dependencies with:

```bash
python -m pip install -r requirements-extras.txt
```

## Structure

```
experiments/
├── ui_demos/              # UI demonstrations and previews
│   └── animation_preview.py
└── tokenization/          # Symbol/token processing utilities
    └── symbol_engine.py
```

## UI Demos & Previews

| Script | Purpose | Key Dependencies |
|---|---|---|
| `ui_demos/animation_preview.py` | Opens the real Studio UI with scripted events, no models loaded | `tkinter`, `source.ui.studio_ui`, `source.shared.virtual_clock` |

Run:
```bash
python -m experiments.ui_demos.animation_preview [--no-anim]
```
Keys: <kbd>Space</kbd> = replay demo, <kbd>Esc</kbd> = quit.

## Tokenization & Symbol Processing

| Module | Purpose |
|---|---|
| `tokenization/symbol_engine.py` | Symbol token registration, encoding/decoding with loss masking, and runtime symbol interception for `[NameOf]` tokens (e.g., Vietnamese chemical element names) |

Key exports:
- `SYMBOL_TOKENS`, `SYMBOL_ARG_RE`, `SYMBOL_TAG_RE`
- `DEFAULT_ELEMENTS_NAME` — built-in Vietnamese element name map (H→Hydro, Fe→Sắt, etc.)
- `load_symbol_table()`, `register_symbols()`, `get_symbol_id_map()`
- `prepare_fit_docs()`, `encode_with_symbol_mask()`, `encode_prompt_with_symbols()`
- `decode_with_symbols()`, `render_symbols()`
- `SymbolInterceptor` — intercepts generation to inject symbol results into context

Usage:
```python
from experiments.tokenization import SymbolInterceptor, load_symbol_table, register_symbols
```

## Archived Experiments

The following experiments were moved to a separate repository ([`keysound-experiments-archive`](https://github.com/PNMnasa/keysound-experiments-archive)):

- **Chess Gauntlet** — Ladder match: local Ollama model vs "Cá Kho" boss (`chess_gauntlet.py` + modules)
- **Stable Diffusion v1.5 CPU** — Prompt loop on CPU (`sd15_cpu.py`)
- **Simple Ollama Chat** — Two-model conversation with session persistence (`simple/`)
- **Just For Fun** — Random string generator (`j4f/`)
- **Vietnamese Tokenizer & Mini-GPT** — Custom tokenizer and transformer training (`sandwitch/`)
- **Quaternion/Matrix Benchmark** — C++ SIMD math benchmark (`quad/`)