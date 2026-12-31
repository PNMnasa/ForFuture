# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>

"""Tokenization & Symbol Processing.

Utilities for symbol/token handling, including [NameOf] symbol interception
for Vietnamese chemical element names and custom token registration.
"""

from .symbol_engine import (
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
]
