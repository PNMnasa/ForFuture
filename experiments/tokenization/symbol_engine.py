# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>

"""Symbol Engine for Tokenization.

Utilities for symbol token registration, encoding/decoding with loss masking,
and runtime symbol interception for `[NameOf]` tokens (e.g., Vietnamese
chemical element names).
"""

import json
import re
from pathlib import Path
from typing import Any

SYMBOL_TOKENS: tuple[str, ...] = ("[NameOf]",)

# Bắt dạng "[NameOf] Fe" (dừng trước khoảng trắng hoặc dấu câu)
SYMBOL_ARG_RE = re.compile(r"(\[NameOf\])\s+([^\s,.;:!?()\[\]]+)")
SYMBOL_TAG_RE = re.compile(r"(\[NameOf\])")

# Bộ mẫu để chạy ngay; sau đó có thể bỏ đủ 118 nguyên tố vào
# data/elements_nameof.json
DEFAULT_ELEMENTS_NAME: dict[str, str] = {
    "H": "Hydro",
    "He": "Heli",
    "C": "Carbon",
    "N": "Nitơ",
    "O": "Oxy",
    "Na": "Natri",
    "Mg": "Magie",
    "Al": "Nhôm",
    "Si": "Silic",
    "P": "Photpho",
    "S": "Lưu huỳnh",
    "Cl": "Clo",
    "K": "Kali",
    "Ca": "Canxi",
    "Fe": "Sắt",
    "Cu": "Đồng",
    "Zn": "Kẽm",
    "Ag": "Bạc",
    "Au": "Vàng",
}


def load_symbol_table(
    elements_path: str | Path | None = None,
) -> dict[str, dict[str, str]]:
    """Nạp bảng tra cho các symbol. Nếu có file JSON riêng thì ưu tiên file đó."""
    if elements_path is not None and Path(elements_path).is_file():
        elements = json.loads(Path(elements_path).read_text(encoding="utf-8"))
    else:
        elements = dict(DEFAULT_ELEMENTS_NAME)
    return {"[NameOf]": elements}


def register_symbols(
    tok: Any,  # noqa: ANN401 - tokenizer is duck-typed
    symbols: tuple[str, ...] = SYMBOL_TOKENS,
) -> dict[str, int]:
    """Đăng ký special token symbol vào VietnameseTokenizer sau khi gọi tok.fit()."""
    symbol_ids: dict[str, int] = {}
    next_id = max(tok.token_to_id.values(), default=-1) + 1
    for sym in symbols:
        if sym in tok.token_to_id:
            symbol_ids[sym] = tok.token_to_id[sym]
        else:
            tok.token_to_id[sym] = next_id
            tok.id_to_token[next_id] = sym
            symbol_ids[sym] = next_id
            next_id += 1
    return symbol_ids


def get_symbol_id_map(
    tok: Any,  # noqa: ANN401 - tokenizer is duck-typed
    symbols: tuple[str, ...] = SYMBOL_TOKENS,
) -> dict[int, str]:
    """Return mapping from token ID to symbol string."""
    return {tok.token_to_id[s]: s for s in symbols if s in tok.token_to_id}


def prepare_fit_docs(
    docs: list[str],
    symbol_table: dict[str, dict[str, str]],
    *,
    inject_result: bool = True,
) -> list[str]:
    """Làm sạch tài liệu trước khi gọi tok.fit().

    - Bỏ tag '[NameOf]' để tokenizer không học rác '[', 'Name', 'Of', ']'.
    - Khi inject_result=True, chèn sẵn giá trị ('Sắt', ...) để vocab có token của chúng.
    """
    cleaned: list[str] = []

    def repl(m: re.Match[str]) -> str:
        sym, arg = m.group(1), m.group(2)
        if inject_result and arg in symbol_table.get(sym, {}):
            return f"{arg} {symbol_table[sym][arg]}"
        return arg

    for d in docs:
        s = SYMBOL_ARG_RE.sub(repl, d)
        s = SYMBOL_TAG_RE.sub("", s)
        s = re.sub(r"\s{2,}", " ", s).strip()
        if s:
            cleaned.append(s)
    return cleaned


def _encode_segment(
    text: str,
    tok: Any,  # noqa: ANN401 - tokenizer is duck-typed
    hyphenated_input: bool,  # noqa: FBT001 - bool flag for internal helper
) -> list[int]:
    """Encode đoạn văn bản thường (tách riêng các tag symbol nếu đứng lẻ)."""
    ids: list[int] = []
    for part in SYMBOL_TAG_RE.split(text):
        if not part:
            continue
        if part in SYMBOL_TOKENS:
            ids.append(tok.token_to_id[part])
        else:
            clean = part.strip()
            if clean:
                ids.extend(
                    tok.encode(
                        clean,
                        hyphenated_input=hyphenated_input,
                        add_special_tokens=False,
                    ).ids,
                )
    return ids


def encode_with_symbol_mask(  # noqa: PLR0913 - many params needed for flexible encoding
    text: str,
    tok: Any,  # noqa: ANN401 - tokenizer is duck-typed
    symbol_table: dict[str, dict[str, str]],
    *,
    inject_result: bool = True,
    hyphenated_input: bool = False,
    add_special_tokens: bool = True,
    strict: bool = True,
) -> tuple[list[int], list[int]]:
    """Trả về (ids, loss_mask).

    - loss_mask = 1: model phải học sinh token này (gồm cả '[NameOf]' và tham số 'Fe').
    - loss_mask = 0: token do symbol trả về ('Sắt') -> giữ ở x, mask khỏi y.
    """
    ids: list[int] = []
    mask: list[int] = []

    if add_special_tokens:
        ids.append(tok.token_to_id["<BOS>"])
        mask.append(1)

    pos = 0
    for m in SYMBOL_ARG_RE.finditer(text):
        before = text[pos : m.start()]
        b_ids = _encode_segment(before, tok, hyphenated_input)
        ids.extend(b_ids)
        mask.extend([1] * len(b_ids))

        sym, arg = m.group(1), m.group(2)
        sym_id = tok.token_to_id[sym]
        arg_ids = tok.encode(
            arg.strip(),
            hyphenated_input=hyphenated_input,
            add_special_tokens=False,
        ).ids
        ids.append(sym_id)
        mask.append(1)
        ids.extend(arg_ids)
        mask.extend([1] * len(arg_ids))

        if inject_result:
            kv = symbol_table.get(sym, {})
            if arg in kv:
                val = kv[arg]
                # Tránh chèn trùng nếu văn bản gốc/prompt đã có sẵn kết quả
                # ngay sau tham số
                after_stripped = text[m.end() :].lstrip()
                if not after_stripped.startswith(val):
                    v_ids = tok.encode(
                        val.strip(),
                        hyphenated_input=hyphenated_input,
                        add_special_tokens=False,
                    ).ids
                    ids.extend(v_ids)
                    mask.extend([0] * len(v_ids))
            elif strict:
                msg = f"Chưa có khóa {arg!r} trong bảng tra cho {sym}"
                raise KeyError(msg)

        pos = m.end()

    tail = text[pos:]
    t_ids = _encode_segment(tail, tok, hyphenated_input)
    ids.extend(t_ids)
    mask.extend([1] * len(t_ids))

    if add_special_tokens:
        ids.append(tok.token_to_id["<EOS>"])
        mask.append(1)

    return ids, mask


def encode_prompt_with_symbols(
    prompt: str,
    tok: Any,  # noqa: ANN401 - tokenizer is duck-typed
    symbol_table: dict[str, dict[str, str]],
    *,
    inject_result: bool = True,
    hyphenated_input: bool = False,
) -> list[int]:
    """Encode a prompt with symbol handling, returning token IDs."""
    ids, _ = encode_with_symbol_mask(
        prompt.strip(),
        tok,
        symbol_table=symbol_table,
        inject_result=inject_result,
        hyphenated_input=hyphenated_input,
        add_special_tokens=False,
        strict=False,
    )
    return [tok.token_to_id["<BOS>"], *ids]


def decode_with_symbols(
    ids: list[int],
    tok: Any,  # noqa: ANN401 - tokenizer is duck-typed
    symbol_id_to_str: dict[int, str],
    *,
    restore_hyphen: bool = False,
) -> str:
    """Decode token IDs back to text, preserving symbol tokens."""
    parts: list[str] = []
    buf: list[int] = []

    def flush() -> None:
        if buf:
            txt = tok.decode(buf, restore_hyphen=restore_hyphen).strip()
            if txt:
                parts.append(txt)
            buf.clear()

    for tid in ids:
        if tid in symbol_id_to_str:
            flush()
            parts.append(symbol_id_to_str[tid])
        else:
            buf.append(tid)
    flush()

    out = ""
    for part in parts:
        if not out:
            out = part
        elif part[0] in ",.;:!?)]}":
            out += part
        else:
            out += " " + part
    return out


def render_symbols(
    text: str,
    symbol_table: dict[str, dict[str, str]],
    *,
    inject_result: bool = True,
) -> str:
    """Biến chuỗi sinh thô có [NameOf] thành câu sạch cho người dùng."""

    def repl(m: re.Match[str]) -> str:
        sym, arg = m.group(1), m.group(2)
        val = symbol_table.get(sym, {}).get(arg)
        if val is None:
            return m.group(0)
        return "" if inject_result else val

    out = SYMBOL_ARG_RE.sub(repl, text)
    out = re.sub(r"\s{2,}", " ", out)
    out = re.sub(r"\s+([,.;:!?)\]])", r"\1", out)
    return out.strip()


class SymbolInterceptor:
    """Can thiệp ngay trong vòng lặp generate() để chèn kết quả symbol vào context."""

    def __init__(
        self,
        tok: Any,  # noqa: ANN401 - tokenizer is duck-typed
        symbol_table: dict[str, dict[str, str]],
        *,
        hyphenated_input: bool = False,
    ) -> None:
        """Initialize the symbol interceptor.

        Args:
            tok: Tokenizer instance (duck-typed, needs token_to_id, id_to_token,
                encode).
            symbol_table: Mapping from symbol to key-value mappings.
            hyphenated_input: Whether input uses hyphenated compound words.

        """
        self.rules: dict[int, dict[tuple[int, ...], list[int]]] = {}
        self.prefixes: dict[int, set[tuple[int, ...]]] = {}

        for sym_str, kv_map in symbol_table.items():
            if sym_str not in tok.token_to_id:
                continue
            sym_id = tok.token_to_id[sym_str]
            compiled: dict[tuple[int, ...], list[int]] = {}
            pref_set: set[tuple[int, ...]] = set()
            for key, val in kv_map.items():
                k_ids = tuple(
                    tok.encode(
                        key.strip(),
                        hyphenated_input=hyphenated_input,
                        add_special_tokens=False,
                    ).ids,
                )
                v_ids = tok.encode(
                    val.strip(),
                    hyphenated_input=hyphenated_input,
                    add_special_tokens=False,
                ).ids
                if not k_ids:
                    continue
                compiled[k_ids] = v_ids
                for i in range(1, len(k_ids)):
                    pref_set.add(k_ids[:i])
            self.rules[sym_id] = compiled
            self.prefixes[sym_id] = pref_set

        self.active_sym: int | None = None
        self.arg_buf: list[int] = []
        self.pending_result: list[int] | None = None

    def prime_from_prompt(self, prompt_ids: list[int]) -> list[int]:
        """Nếu prompt kết thúc bằng '[NameOf]' (chờ tham số) hoặc khóa dở dang."""
        for i in range(len(prompt_ids) - 1, -1, -1):
            tid = prompt_ids[i]
            if tid in self.rules:
                after = tuple(prompt_ids[i + 1 :])
                compiled = self.rules[tid]
                pref_set = self.prefixes[tid]
                if not after:
                    self.active_sym = tid
                    self.arg_buf = []
                    self.pending_result = None
                    return []
                if after in compiled and after not in pref_set:
                    return list(compiled[after])
                if after in pref_set:
                    self.active_sym = tid
                    self.arg_buf = list(after)
                    self.pending_result = compiled.get(after)
                    return []
                break
        return []

    def step(self, next_id: int) -> tuple[bool, list[int]]:
        """Trả về (keep_next_id, inject_ids)."""
        if self.active_sym is None:
            if next_id in self.rules:
                self.active_sym = next_id
                self.arg_buf = []
                self.pending_result = None
            return True, []

        sym_id = self.active_sym
        compiled = self.rules[sym_id]
        pref_set = self.prefixes[sym_id]
        cand = (*self.arg_buf, next_id)

        # Khớp trọn khóa và không trùng tiền tố khóa dài hơn -> chèn ngay
        if cand in compiled and cand not in pref_set:
            res = list(compiled[cand])
            self._reset()
            return True, res

        # Vẫn có khả năng là tiền tố khóa dài hơn (vd: H vs He) -> chờ thêm 1 token
        if cand in pref_set:
            self.arg_buf.append(next_id)
            self.pending_result = compiled.get(cand)
            return True, []

        # Token mới không nối tiếp khóa dài hơn, nhưng khóa cũ đã hợp lệ
        # -> bỏ token mới, chèn kết quả cũ để model dự đoán lại
        if self.pending_result is not None:
            res = list(self.pending_result)
            self._reset()
            return False, res

        # Tham số lạ -> hủy bắt, sinh bình thường
        self._reset()
        return True, []

    def flush_on_eos(self) -> list[int]:
        """Flush any pending result on EOS."""
        res = list(self.pending_result) if self.pending_result is not None else []
        self._reset()
        return res

    def _reset(self) -> None:
        self.active_sym = None
        self.arg_buf = []
        self.pending_result = None
