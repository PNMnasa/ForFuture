# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>

"""Experiments Package.

Standalone scripts and utilities, not imported by `main.py`.
Install extra dependencies with: `pip install -r requirements-extras.txt`

Structure:
  experiments.ui_demos       - UI demonstrations and previews
  experiments.tokenization   - Symbol/token processing utilities
"""

from .tokenization import (
    DEFAULT_ELEMENTS_NAME,
    SYMBOL_ARG_RE,
    SYMBOL_TAG_RE,
    SYMBOL_TOKENS,
    SymbolInterceptor,
    decode_with_symbols,
    encode_prompt_with_symbols,
    encode_with_symbol_mask,
    get_symbol_id_map,
    load_symbol_table,
    prepare_fit_docs,
    register_symbols,
    render_symbols,
)
from .ui_demos import run_animation_preview

__all__ = [
    "DEFAULT_ELEMENTS_NAME",
    "SYMBOL_ARG_RE",
    "SYMBOL_TAG_RE",
    "SYMBOL_TOKENS",
    "SymbolInterceptor",
    "decode_with_symbols",
    "encode_prompt_with_symbols",
    "encode_with_symbol_mask",
    "get_symbol_id_map",
    "load_symbol_table",
    "prepare_fit_docs",
    "register_symbols",
    "render_symbols",
    "run_animation_preview",
]
