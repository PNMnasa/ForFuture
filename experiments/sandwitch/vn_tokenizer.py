# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>
# ruff: noqa: E501 - long UI strings/comments are intentional
# ruff: noqa: D100, D101, D102, D103, D107 - pydocstyle is not enforced
# ruff: noqa: PLR2004 - magic numbers are readable here
# ruff: noqa: FBT001, FBT002 - established boolean APIs/call sites
# ruff: noqa: C901, PLR0912 - complexity limits are not enforced for these flows
# ruff: noqa: PLR0915 - complexity limits are not enforced for these flows
# pyright: reportImplicitRelativeImport=false, reportImportCycles=false
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
lazy from collections.abc import Iterable

ToneStyle = Literal["old", "new"]

# Tập chữ cái Latin/Việt sau khi chuẩn hóa NFC (loại trừ dấu x và ÷ trong Latin-1)
VN_LETTER_CORE = r"A-Za-z\u00C0-\u00D6\u00D8-\u00F6\u00F8-\u024F\u1E00-\u1EFF"
VN_LOOKAHEAD = VN_LETTER_CORE + r"\u0300-\u036F"
VN_WORD = rf"[{VN_LETTER_CORE}]+"
TONE_MARKS = {"\u0300", "\u0301", "\u0309", "\u0303", "\u0323"}

# Đổi vị trí dấu trên oa, oe, uy ở âm tiết mở (bỏ qua sau q/Q với uy để bảo vệ quý, quỳ...)
_OLD_TO_NEW_RE = re.compile(
    rf"(?P<pair>[òóỏõọÒÓỎÕỌ][aAeE]|(?<![qQ])[ùúủũụÙÚỦŨỤ][yY])(?![{VN_LOOKAHEAD}])",
)
_NEW_TO_OLD_RE = re.compile(
    rf"(?P<pair>[oO][àáảãạÀÁẢÃẠèéẻẽẹÈÉẺẼẸ]|(?<![qQ])[uU][ỳýỷỹỵỲÝỶỸỴ])(?![{VN_LOOKAHEAD}])",
)


def _move_tone(match: re.Match[str], to_new: bool) -> str:
    pair = match.group("pair")
    d1 = unicodedata.normalize("NFD", pair[0])
    d2 = unicodedata.normalize("NFD", pair[1])
    base1 = "".join(ch for ch in d1 if ch not in TONE_MARKS)
    base2 = "".join(ch for ch in d2 if ch not in TONE_MARKS)
    tones = [ch for ch in (d1 + d2) if ch in TONE_MARKS]
    if not tones:
        return pair
    tone = tones[0]
    raw = (base1 + base2 + tone) if to_new else (base1 + tone + base2)
    return unicodedata.normalize("NFC", raw)


def load_word_list(path: str) -> set[str]:
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    return {
        line.strip().lower()
        for line in lines
        if line.strip() and not line.strip().startswith("#")
    }

DEFAULT_COMPOUNDS = load_word_list("data/compounds.txt")

DEFAULT_LOANWORDS = {"cà-phê", "ô-tô", "a-xít", "wi-fi", "pa-tê"}


@dataclass
class EncodeResult:
    ids: list[int]
    tokens: list[str]


class VietnameseTokenizer:
    JOIN_MARKER = "<JOIN>"
    SPECIAL_TOKENS = ("<PAD>", "<UNK>", "<BOS>", "<EOS>", "<CAP>", "<ALLCAP>", JOIN_MARKER)

    def __init__(
        self,
        tone_style: ToneStyle = "old",
        compounds: Iterable[str] | None = None,
        loanwords: Iterable[str] | None = None,
    ) -> None:
        self.tone_style = tone_style

        raw_compounds = DEFAULT_COMPOUNDS if compounds is None else compounds
        raw_loanwords = DEFAULT_LOANWORDS if loanwords is None else loanwords

        self.compounds = {self.normalize(c).lower() for c in raw_compounds if c.strip()}
        self.loanwords = {self.normalize(w).lower() for w in raw_loanwords if w.strip()}
        self.max_compound_len = max((len(c.split()) for c in self.compounds), default=0)

        self.token_to_id: dict[str, int] = {}
        self.id_to_token: dict[int, str] = {}
        self.syllable_set: set[str] = set()

        self._init_base_vocab()
        self._scan_re_raw = self._build_scan_re(include_hyphen_word=False)
        self._scan_re_hy = self._build_scan_re(include_hyphen_word=True)

    @property
    def vocab_size(self) -> int:
        return len(self.token_to_id)

    def _add_token(self, token: str) -> int:
        if token in self.token_to_id:
            return self.token_to_id[token]
        idx = len(self.token_to_id)
        self.token_to_id[token] = idx
        self.id_to_token[idx] = token
        return idx

    def _init_base_vocab(self) -> None:
        for tok in self.SPECIAL_TOKENS:
            self._add_token(tok)
        for ch in ("\n", "\t"):
            self._add_token(ch)
        # Chỉ nạp ký tự ASCII không phải chữ cái (khoảng trắng, chữ số, dấu câu)
        # để tránh lẫn chữ cái đơn với âm tiết 1 chữ như "ở", "à", "ý"
        for code in range(0x20, 0x7F):
            ch = chr(code)
            if not ch.isalpha():
                self._add_token(ch)
        # 256 byte fallback (0x00..0xFF) giúp mã hóa lossless từ OOV, emoji, tên riêng
        for b in range(256):
            self._add_token(f"<0x{b:02X}>")

    def _build_scan_re(self, include_hyphen_word: bool) -> re.Pattern[str]:
        parts: list[str] = []
        if self.loanwords:
            lw = "|".join(
                re.escape(w) for w in sorted(self.loanwords, key=len, reverse=True)
            )
            parts.append(
                rf"(?P<loan>(?<![{VN_LETTER_CORE}])(?:{lw})(?![{VN_LETTER_CORE}]))",
            )
        parts.append(r"(?P<ws>\n|\t| +)")
        if include_hyphen_word:
            parts.append(rf"(?P<hyword>{VN_WORD}(?:-{VN_WORD})+)")
        parts.append(rf"(?P<word>{VN_WORD})")
        parts.append(r"(?P<other>.)")
        return re.compile("|".join(parts), re.IGNORECASE | re.DOTALL)

    def normalize(self, text: str) -> str:
        text = unicodedata.normalize("NFC", text)
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        text = re.sub(r"[ \t]+", " ", text)
        if self.tone_style == "new":
            return _OLD_TO_NEW_RE.sub(lambda m: _move_tone(m, to_new=True), text)
        return _NEW_TO_OLD_RE.sub(lambda m: _move_tone(m, to_new=False), text)

    @staticmethod
    def _case_kind(word: str) -> str:
        if word.islower():
            return "lower"
        if word.istitle() or (len(word) == 1 and word.isupper()):
            return "title"
        if word.isupper():
            return "upper"
        return "mixed"

    def add_syllables(self, syllables: Iterable[str]) -> None:
        for s in syllables:
            norm = self.normalize(s).strip().lower()
            if not norm or self._case_kind(norm) == "mixed":
                continue
            self.syllable_set.add(norm)
            self._add_token(norm)

    def fit(
        self,
        texts: Iterable[str],
        max_syllables: int = 8000,
        min_freq: int = 1,
        hyphenated_input: bool = False,
    ) -> None:
        freq: Counter[str] = Counter()
        for text in texts:
            events = self._segment(
                text, hyphenated_input=hyphenated_input, use_compounds=False,
            )
            for kind, val, _, _ in events:
                if kind == "word" and self._case_kind(val) != "mixed":
                    freq[val.lower()] += 1

        chosen = [
            s
            for s, c in sorted(freq.items(), key=lambda x: (-x[1], x[0]))
            if c >= min_freq
        ][:max_syllables]

        for s in chosen:
            self.syllable_set.add(s)
            self._add_token(s)

    def _segment(
        self, text: str, hyphenated_input: bool, use_compounds: bool = True,
    ) -> list[tuple[str, str, bool, bool]]:
        """Trả về list (kind, value, is_word_start, space_before)."""
        text = self.normalize(text)
        pattern = self._scan_re_hy if hyphenated_input else self._scan_re_raw
        events: list[tuple[str, str, bool, bool]] = []
        word_run: list[tuple[str, bool]] = []
        pending_space = False

        def flush_word_run() -> None:
            if not word_run:
                return
            if not use_compounds or hyphenated_input or self.max_compound_len < 2:
                for w, sp in word_run:
                    events.append(("word", w, True, sp))
                word_run.clear()
                return

            i = 0
            n = len(word_run)
            while i < n:
                matched = 1
                upper = min(self.max_compound_len, n - i)
                for length in range(upper, 1, -1):
                    slice_words = [w for w, _ in word_run[i : i + length]]
                    cand = " ".join(w.lower() for w in slice_words)
                    if cand in self.compounds and all(
                        w.lower() in self.syllable_set and self._case_kind(w) != "mixed"
                        for w in slice_words
                    ):
                        matched = length
                        break
                for offset in range(matched):
                    w, sp = word_run[i + offset]
                    events.append(("word", w, offset == 0, sp))
                i += matched
            word_run.clear()

        for m in pattern.finditer(text):
            kind = m.lastgroup
            val = m.group(0)

            if kind == "ws":
                if val == " ":
                    pending_space = True
                else:
                    flush_word_run()
                    if pending_space:
                        events.append(("other", " ", False, False))
                        pending_space = False
                    events.append(("other", val, False, False))
            elif kind == "word":
                word_run.append((val, pending_space))
                pending_space = False
            elif kind == "loan":
                flush_word_run()
                parts = val.split("-")
                for j, p in enumerate(parts):
                    if j > 0:
                        events.append(("other", "-", False, False))
                    events.append(("word", p, j == 0, pending_space if j == 0 else False))
                pending_space = False
            elif kind == "hyword":
                flush_word_run()
                parts = val.split("-")
                all_known = all(
                    p.lower() in self.syllable_set and self._case_kind(p) != "mixed"
                    for p in parts
                )
                if all_known:
                    for j, p in enumerate(parts):
                        events.append(
                            ("word", p, j == 0, pending_space if j == 0 else False),
                        )
                else:
                    # Giữ dấu '-' gốc nếu cụm chứa từ OOV (tránh nuốt '-' ở tên riêng/ngoại lai)
                    for j, p in enumerate(parts):
                        if j > 0:
                            events.append(("other", "-", False, False))
                        events.append(
                            ("word", p, j == 0, pending_space if j == 0 else False),
                        )
                pending_space = False
            else:
                flush_word_run()
                events.append(("other", val, False, pending_space))
                pending_space = False

        flush_word_run()
        if pending_space:
            events.append(("other", " ", False, False))
        return events

    def _emit_token(self, tok: str, ids: list[int], tokens: list[str]) -> None:
        ids.append(self.token_to_id[tok])
        tokens.append(tok)

    def _emit_bytes(self, text: str, ids: list[int], tokens: list[str]) -> None:
        for b in text.encode("utf-8"):
            self._emit_token(f"<0x{b:02X}>", ids, tokens)

    def encode(
        self,
        text: str,
        hyphenated_input: bool = False,
        add_special_tokens: bool = True,
    ) -> EncodeResult:
        ids: list[int] = []
        tokens: list[str] = []

        if add_special_tokens:
            self._emit_token("<BOS>", ids, tokens)

        prev_is_word = False
        events = self._segment(text, hyphenated_input=hyphenated_input)

        for kind, val, is_start, sp in events:
            if kind == "other":
                if sp:
                    self._emit_token(" ", ids, tokens)
                if val in self.token_to_id:
                    self._emit_token(val, ids, tokens)
                else:
                    self._emit_bytes(val, ids, tokens)
                prev_is_word = False
                continue

            ck = self._case_kind(val)
            low = val.lower()
            is_known = low in self.syllable_set and ck != "mixed"

            # Chỉ bỏ token " " khi hai âm tiết đã biết đứng cạnh nhau
            if sp and (not prev_is_word or not is_known):
                self._emit_token(" ", ids, tokens)

            if not is_known:
                self._emit_bytes(val, ids, tokens)
                prev_is_word = False
                continue

            # Chèn token <JOIN> để nối âm tiết kế tiếp vào cùng từ ghép
            if prev_is_word and not is_start:
                self._emit_token(self.JOIN_MARKER, ids, tokens)

            if ck == "title":
                self._emit_token("<CAP>", ids, tokens)
            elif ck == "upper":
                self._emit_token("<ALLCAP>", ids, tokens)

            self._emit_token(low, ids, tokens)
            prev_is_word = True

        if add_special_tokens:
            self._emit_token("<EOS>", ids, tokens)

        return EncodeResult(ids=ids, tokens=tokens)

    def decode(self, ids: Iterable[int], restore_hyphen: bool = False) -> str:
        out: list[str] = []
        byte_buf = bytearray()
        pending_cap = False
        pending_allcap = False
        pending_join = False
        prev_is_syllable = False
        prev_emitted_space = True

        def flush_bytes() -> None:
            if byte_buf:
                out.append(byte_buf.decode("utf-8", errors="replace"))
                byte_buf.clear()

        for tok_id in ids:
            tok = self.id_to_token.get(tok_id, "<UNK>")

            if tok.startswith("<0x") and tok.endswith(">") and len(tok) == 6:
                byte_buf.append(int(tok[3:5], 16))
                pending_cap = False
                pending_allcap = False
                pending_join = False
                prev_is_syllable = False
                prev_emitted_space = False
                continue

            flush_bytes()

            if tok in ("<PAD>", "<BOS>", "<EOS>"):
                continue
            if tok == "<CAP>":
                pending_cap = True
                continue
            if tok == "<ALLCAP>":
                pending_allcap = True
                continue
            if tok == self.JOIN_MARKER:
                pending_join = True
                continue

            if tok in self.syllable_set:
                is_joined = pending_join
                pending_join = False

                if prev_is_syllable and not prev_emitted_space:
                    out.append("-" if (restore_hyphen and is_joined) else " ")

                word = tok
                if pending_allcap:
                    word = word.upper()
                elif pending_cap:
                    word = word.capitalize()
                pending_cap = False
                pending_allcap = False

                out.append(word)
                prev_is_syllable = True
                prev_emitted_space = False
            else:
                pending_cap = False
                pending_allcap = False
                pending_join = False
                out.append(tok)
                prev_is_syllable = False
                prev_emitted_space = tok in (" ", "\t", "\n")

        flush_bytes()
        return "".join(out)


def strip_word_hyphens(text: str) -> str:
    """Chỉ bỏ dấu gạch nối nằm giữa hai chữ cái (giữ nguyên 10-20, 0901-234-567, a - b)."""
    nfc = unicodedata.normalize("NFC", text)
    return re.sub(r"(?<=[^\W\d_])-(?=[^\W\d_])", " ", nfc)


def run_extra_tests(
    extra_corpus: list[str],
    output_path: str = "data/extra_test_report.txt",
    fit_corpus: list[str] | None = None,
) -> Path:
    """Delegate to the report runner kept in a separate experiment module."""
    if __package__:
        from .vn_tokenizer_report import run_extra_tests as impl  # noqa: PLC0415 - avoids import cycle
    else:
        from vn_tokenizer_report import run_extra_tests as impl  # noqa: PLC0415 - script-local module

    return impl(extra_corpus, output_path, fit_corpus)


if __name__ == "__main__":
    from vn_tokenizer_report import main

    main()
