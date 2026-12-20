from __future__ import annotations

from symbol_engine import (
    SYMBOL_TOKENS,
    SymbolInterceptor,
    decode_with_symbols,
    encode_prompt_with_symbols,
    encode_with_symbol_mask,
    get_symbol_id_map,
    load_symbol_table,
    prepare_fit_docs,
    register_symbols,
)



import json
import math
import random
import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Literal

import torch
import torch.nn.functional as F
from torch import nn
from torch.utils.data import DataLoader, Dataset
from vn_tokenizer import VietnameseTokenizer


# =========================================================
# 1. Cấu hình
# =========================================================
@dataclass
class ModelConfig:
    vocab_size: int
    block_size: int = 128      # Số token tối đa mỗi đoạn (context window)
    d_model: int = 128         # Kích thước vector ẩn (corpus lớn: 384)
    n_layer: int = 4           # Số tầng Transformer (corpus lớn: 6)
    n_head: int = 4            # Số head attention (d_model // n_head phải là số chẵn)
    dropout: float = 0.0       # 0.0 khi test dữ liệu nhỏ/học vẹt; corpus lớn: 0.1
    rope_theta: float = 10000.0
    label_smoothing: float = 0.0  # Giữ 0.0 để ghi nhớ chính xác từng fact


@dataclass
class TrainConfig:
    data_files: dict[str, int] = field(default_factory=lambda: {
            "data/train.jsonl": 1,
            "data/train/chemical_element.jsonl": 1,
            "data/train/chat_hoa_hoc.jsonl": 1
        })

    out_dir: str = "checkpoints/vn_gpt"

    # Cấu hình tokenizer
    tone_style: Literal["old", "new"] = "new"
    hyphenated_input: bool = False       # Bật True nếu dữ liệu đã gắn gạch nối từ ghép
    max_syllables: int = 8000
    min_freq: int = 1

    # Kiến trúc
    block_size: int = 128
    d_model: int = 128
    n_layer: int = 4
    n_head: int = 4
    dropout: float = 0.0                 # Corpus lớn: 0.1
    rope_theta: float = 10000.0
    label_smoothing: float = 0.0

    # Tối ưu hóa
    batch_size: int = 8
    epochs: int = 100                    # ~100 dòng thường hội tụ rất sâu trong 100-120 epoch
    lr: float = 1.5e-3                   # Corpus lớn/model to: 3e-4 đến 6e-4
    min_lr_ratio: float = 0.05           # Decay xuống 5% lr để chốt trọng số mượt hơn
    weight_decay: float = 0.0            # Corpus lớn: 0.1
    warmup_ratio: float = 0.05
    grad_clip: float = 1.0
    val_ratio: float = 0.0               # 0.0 để model học toàn bộ dòng; corpus lớn đặt 0.1
    log_every: int = 20
    max_eval_samples: int = 545          # Số câu test exact-match tự động sau khi train
    seed: int = 42
    device: str = "cuda" if torch.cuda.is_available() else "cpu"


# =========================================================
# 2. Lưu / nạp lại trạng thái VietnameseTokenizer
# =========================================================
def save_tokenizer(
    tok: VietnameseTokenizer,
    path: str | Path,
    hyphenated_input: bool = False,
) -> None:
    """Lưu đủ token_to_id, syllable_set, compounds, loanwords để decode khớp lúc train."""
    data = {
        "tone_style": tok.tone_style,
        "hyphenated_input": hyphenated_input,
        "compounds": sorted(tok.compounds),
        "loanwords": sorted(tok.loanwords),
        "syllable_set": sorted(tok.syllable_set),
        "token_to_id": tok.token_to_id,
    }
    Path(path).write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def load_tokenizer(path: str | Path) -> VietnameseTokenizer:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    tok = VietnameseTokenizer(
        tone_style=data["tone_style"],
        compounds=data["compounds"],
        loanwords=data["loanwords"],
    )
    tok.token_to_id = {k: int(v) for k, v in data["token_to_id"].items()}
    tok.id_to_token = {int(v): k for k, v in tok.token_to_id.items()}
    tok.syllable_set = set(data["syllable_set"])
    return tok


# =========================================================
# 3. Đọc dữ liệu, chẩn đoán & PerDocDataset
# =========================================================
DEMO_DOCS = [
    "Học sinh học sinh học tại trường học. Thầy giáo giảng bài rất dễ hiểu.",
    "Sáng nay trời se lạnh, tôi uống cà-phê nóng và đọc sách về hòa bình, thủy điện.",
    "Hà Nội là thủ đô của Việt Nam, nằm ở vùng đồng bằng sông Hồng.",
    "Lập trình từ đầu giúp bạn hiểu rõ cách dữ liệu chảy qua từng tầng mạng nơ-ron.",
]


def _load_single_file(p: Path) -> list[str]:
    if p.suffix.lower() == ".jsonl":
        docs: list[str] = []
        for lineno, line in enumerate(
            p.read_text(encoding="utf-8").splitlines(), start=1
        ):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Lỗi cú pháp JSON ở {p} dòng {lineno}: {exc}") from exc
            if "text" not in obj or not isinstance(obj["text"], str):
                raise ValueError(f"Thiếu trường 'text' dạng chuỗi ở {p} dòng {lineno}.")
            text = obj["text"].strip()
            if text:
                docs.append(text)
        return docs

    raw = p.read_text(encoding="utf-8").replace("\r\n", "\n")
    return [blk.strip() for blk in re.split(r"\n\s*\n", raw) if blk.strip()]


def load_documents(data_files: dict[str, int]) -> list[str]:
    if not data_files:
        print(f"[INFO] Danh sách data_files trống, dùng {len(DEMO_DOCS)} đoạn mẫu.")
        return DEMO_DOCS

    all_docs: list[str] = []
    print(f"[DATA] Đang nạp {len(data_files)} file đã chọn:")
    for file_str, weight in data_files.items():
        p = Path(file_str)
        if not p.is_file():
            raise FileNotFoundError(f"Không tìm thấy file đã chọn: {p}")
        w = int(weight)
        if w <= 0:
            print(f"  - {p}: bỏ qua (weight={w})")
            continue
        file_docs = _load_single_file(p)
        all_docs.extend(file_docs * w)
        print(f"  - {p}: {len(file_docs)} dòng (x{w} = {len(file_docs) * w} mẫu)")

    if not all_docs:
        raise ValueError("Không có đoạn văn bản hợp lệ nào từ các file đã chọn.")

    if not any(v > 1 for v in data_files.values()):
        counts = Counter(all_docs)
        dup_lines = sum(c - 1 for c in counts.values() if c > 1)
        if dup_lines > 0:
            print(f"[WARN] Phát hiện {dup_lines} dòng trùng lặp giữa các file.")

    return all_docs


class PerDocDataset(Dataset):
    """Mỗi dòng là 1 mẫu độc lập bắt đầu bằng <BOS> tại pos=0 (tránh lệch vị trí & rò rỉ chéo)."""

    def __init__(
        self,
        docs: list[str],
        tok: VietnameseTokenizer,
        block_size: int,
        hyphenated_input: bool = False,
    ) -> None:
        max_len = block_size + 1
        stride = max(1, block_size // 2)
        self.samples: list[list[int]] = []
        self.total_tokens = 0
        self.byte_fallback_tokens = 0
        self.split_docs = 0

        for doc in docs:
            doc = doc.strip()
            if not doc:
                continue
            res = tok.encode(
                doc, hyphenated_input=hyphenated_input, add_special_tokens=True
            )
            ids = res.ids
            if len(ids) < 2:
                continue

            self.total_tokens += len(ids)
            self.byte_fallback_tokens += sum(
                1 for t in res.tokens if t.startswith("<0x") and t.endswith(">") and len(t) == 6
            )

            if len(ids) <= max_len:
                self.samples.append(ids)
            else:
                self.split_docs += 1
                for start in range(0, len(ids), stride):
                    chunk = ids[start : start + max_len]
                    if len(chunk) >= 2:
                        self.samples.append(chunk)
                    if start + max_len >= len(ids):
                        break

        if not self.samples:
            raise ValueError("Không có mẫu hợp lệ nào sau khi mã hóa.")

        lengths = [len(s) for s in self.samples]
        self.min_len = min(lengths)
        self.max_len = max(lengths)
        self.avg_len = sum(lengths) / len(lengths)

    def __len__(self) -> int:
        return len(self.samples)

    def __getitem__(self, idx: int) -> list[int]:
        return self.samples[idx]


def make_collate_fn(pad_id: int):
    """Đệm động theo mẫu dài nhất trong batch thay vì đệm cứng toàn bộ lên block_size."""

    def collate_fn(batch: list[list[int]]) -> tuple[torch.Tensor, torch.Tensor]:
        max_len = max(len(seq) for seq in batch)
        padded = [seq + [pad_id] * (max_len - len(seq)) for seq in batch]
        t = torch.tensor(padded, dtype=torch.long)
        return t[:, :-1], t[:, 1:]

    return collate_fn


# =========================================================
# 4. Kiến trúc Mini-GPT (RMSNorm + RoPE + Causal SDPA)
# =========================================================
class RMSNorm(nn.Module):
    def __init__(self, dim: int, eps: float = 1e-6) -> None:
        super().__init__()
        self.eps = eps
        self.weight = nn.Parameter(torch.ones(dim))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x_f32 = x.float()
        normed = x_f32 * torch.rsqrt(x_f32.pow(2).mean(dim=-1, keepdim=True) + self.eps)
        return (normed * self.weight.float()).to(x.dtype)


def apply_rope(x: torch.Tensor, cos: torch.Tensor, sin: torch.Tensor) -> torch.Tensor:
    half = x.size(-1) // 2
    x1, x2 = x[..., :half], x[..., half:]
    return torch.cat([x1 * cos - x2 * sin, x2 * cos + x1 * sin], dim=-1)


class CausalSelfAttention(nn.Module):
    def __init__(self, cfg: ModelConfig) -> None:
        super().__init__()
        assert cfg.d_model % cfg.n_head == 0, "d_model phải chia hết cho n_head"
        self.n_head = cfg.n_head
        self.head_dim = cfg.d_model // cfg.n_head
        assert self.head_dim % 2 == 0, "head_dim phải là số chẵn để dùng RoPE"
        self.dropout = cfg.dropout

        self.c_attn = nn.Linear(cfg.d_model, 3 * cfg.d_model, bias=False)
        self.c_proj = nn.Linear(cfg.d_model, cfg.d_model, bias=False)
        self.resid_drop = nn.Dropout(cfg.dropout)

        inv_freq = 1.0 / (
            cfg.rope_theta
            ** (torch.arange(0, self.head_dim, 2, dtype=torch.float32) / self.head_dim)
        )
        positions = torch.arange(cfg.block_size, dtype=torch.float32)
        freqs = torch.outer(positions, inv_freq)
        self.register_buffer("rope_cos", freqs.cos()[None, None, :, :], persistent=False)
        self.register_buffer("rope_sin", freqs.sin()[None, None, :, :], persistent=False)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        b, t, c = x.shape
        q, k, v = self.c_attn(x).chunk(3, dim=-1)
        q = q.view(b, t, self.n_head, self.head_dim).transpose(1, 2)
        k = k.view(b, t, self.n_head, self.head_dim).transpose(1, 2)
        v = v.view(b, t, self.n_head, self.head_dim).transpose(1, 2)

        cos = self.rope_cos[:, :, :t, :].to(q.dtype)
        sin = self.rope_sin[:, :, :t, :].to(q.dtype)
        q = apply_rope(q, cos, sin)
        k = apply_rope(k, cos, sin)

        # Với right-padding + is_causal=True, token thật không thể nhìn thấy <PAD> phía sau
        y = F.scaled_dot_product_attention(
            q,
            k,
            v,
            attn_mask=None,
            dropout_p=self.dropout if self.training else 0.0,
            is_causal=True,
        )
        y = y.transpose(1, 2).contiguous().view(b, t, c)
        return self.resid_drop(self.c_proj(y))


class MLP(nn.Module):
    def __init__(self, cfg: ModelConfig) -> None:
        super().__init__()
        self.fc = nn.Linear(cfg.d_model, 4 * cfg.d_model, bias=False)
        self.act = nn.GELU()
        self.c_proj = nn.Linear(4 * cfg.d_model, cfg.d_model, bias=False)
        self.drop = nn.Dropout(cfg.dropout)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.drop(self.c_proj(self.act(self.fc(x))))


class Block(nn.Module):
    def __init__(self, cfg: ModelConfig) -> None:
        super().__init__()
        self.ln1 = RMSNorm(cfg.d_model)
        self.attn = CausalSelfAttention(cfg)
        self.ln2 = RMSNorm(cfg.d_model)
        self.mlp = MLP(cfg)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = x + self.attn(self.ln1(x))
        x = x + self.mlp(self.ln2(x))
        return x


class MiniGPT(nn.Module):
    def __init__(self, cfg: ModelConfig) -> None:
        super().__init__()
        self.cfg = cfg
        self.tok_emb = nn.Embedding(cfg.vocab_size, cfg.d_model)
        self.emb_drop = nn.Dropout(cfg.dropout)
        self.blocks = nn.ModuleList([Block(cfg) for _ in range(cfg.n_layer)])
        self.ln_f = RMSNorm(cfg.d_model)
        self.lm_head = nn.Linear(cfg.d_model, cfg.vocab_size, bias=False)

        self.apply(self._init_weights)
        for name, param in self.named_parameters():
            if name.endswith("c_proj.weight"):
                nn.init.normal_(param, mean=0.0, std=0.02 / math.sqrt(2 * cfg.n_layer))

        # Chia sẻ trọng số embedding & lm_head
        self.lm_head.weight = self.tok_emb.weight

    @staticmethod
    def _init_weights(module: nn.Module) -> None:
        if isinstance(module, (nn.Linear, nn.Embedding)):
            nn.init.normal_(module.weight, mean=0.0, std=0.02)
            if isinstance(module, nn.Linear) and module.bias is not None:
                nn.init.zeros_(module.bias)

    def forward(
        self,
        idx: torch.Tensor,
        targets: torch.Tensor | None = None,
        pad_id: int = 0,
    ) -> tuple[torch.Tensor, torch.Tensor | None]:
        _, t = idx.shape
        if t > self.cfg.block_size:
            raise ValueError(f"Độ dài chuỗi {t} vượt quá block_size={self.cfg.block_size}")

        x = self.emb_drop(self.tok_emb(idx))
        for block in self.blocks:
            x = block(x)
        logits = self.lm_head(self.ln_f(x))

        loss = None
        if targets is not None:
            loss = F.cross_entropy(
                logits.reshape(-1, logits.size(-1)),
                targets.reshape(-1),
                ignore_index=pad_id,
                label_smoothing=self.cfg.label_smoothing,
            )
        return logits, loss


# =========================================================
# 5. Optimizer, lịch LR, đánh giá & sinh văn bản
# =========================================================
def set_seed(seed: int) -> None:
    random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


def build_optimizer(model: MiniGPT, lr: float, weight_decay: float) -> torch.optim.AdamW:
    # Chỉ áp weight_decay lên Linear weights (loại trừ Embedding, RMSNorm, bias)
    emb_ids = {id(m.weight) for m in model.modules() if isinstance(m, nn.Embedding)}
    decay_ids = {id(m.weight) for m in model.modules() if isinstance(m, nn.Linear)} - emb_ids

    seen: set[int] = set()
    decay_params, nodecay_params = [], []
    for p in model.parameters():
        if not p.requires_grad or id(p) in seen:
            continue
        seen.add(id(p))
        if id(p) in decay_ids:
            decay_params.append(p)
        else:
            nodecay_params.append(p)

    return torch.optim.AdamW(
        [
            {"params": decay_params, "weight_decay": weight_decay},
            {"params": nodecay_params, "weight_decay": 0.0},
        ],
        lr=lr,
        betas=(0.9, 0.95),
    )


def get_lr(
    step: int,
    total_steps: int,
    max_lr: float,
    warmup_steps: int,
    min_lr_ratio: float,
) -> float:
    min_lr = max_lr * min_lr_ratio
    if warmup_steps > 0 and step < warmup_steps:
        return max_lr * (step + 1) / warmup_steps
    if total_steps <= warmup_steps:
        return max_lr
    progress = min(1.0, (step - warmup_steps) / (total_steps - warmup_steps))
    coeff = 0.5 * (1.0 + math.cos(math.pi * progress))
    return min_lr + coeff * (max_lr - min_lr)


@torch.no_grad()
def evaluate_loss(
    model: MiniGPT, loader: DataLoader, device: str, pad_id: int
) -> float:
    """Tính cross-entropy trung bình chính xác theo tổng số token thật (không theo batch)."""
    was_training = model.training
    model.eval()
    loss_sum, total_toks = 0.0, 0
    for x, y in loader:
        x, y = x.to(device), y.to(device)
        logits, _ = model(x)
        loss_sum += F.cross_entropy(
            logits.view(-1, logits.size(-1)),
            y.reshape(-1),
            ignore_index=pad_id,
            reduction="sum",
        ).item()
        total_toks += int((y != pad_id).sum().item())
    model.train(was_training)
    return loss_sum / max(1, total_toks)


@torch.no_grad()
def generate(
    model: MiniGPT,
    tok: VietnameseTokenizer,
    prompt: str,
    max_new_tokens: int = 80,
    temperature: float = 0.0,
    top_k: int | None = 20,
    hyphenated_input: bool = False,
    restore_hyphen: bool = False,
    debug_top_k: int = 0,
) -> str:
    was_training = model.training
    model.eval()
    device = next(model.parameters()).device
    bos_id = tok.token_to_id["<BOS>"]
    eos_id = tok.token_to_id["<EOS>"]
    banned_ids = [tok.token_to_id["<PAD>"], tok.token_to_id["<UNK>"], bos_id]

    # Bỏ khoảng trắng đầu/cuối để khớp tokenizer (tránh token " " thừa sau từ tiếng Việt)
    clean_prompt = prompt.strip()
    prompt_ids = [bos_id] + tok.encode(
        clean_prompt, hyphenated_input=hyphenated_input, add_special_tokens=False
    ).ids
    idx = torch.tensor([prompt_ids], dtype=torch.long, device=device)

    for _ in range(max_new_tokens):
        idx_cond = idx[:, -model.cfg.block_size :]
        logits, _ = model(idx_cond)
        logits = logits[:, -1, :]
        for bid in banned_ids:
            logits[:, bid] = float("-inf")

        if debug_top_k > 0:
            probs_dbg = F.softmax(logits, dim=-1)
            k_dbg = min(debug_top_k, probs_dbg.size(-1))
            top_p, top_i = torch.topk(probs_dbg, k_dbg)
            pairs = [
                f"{tok.id_to_token.get(i.item(), '<UNK>')!r}:{p.item():.3f}"
                for p, i in zip(top_p[0], top_i[0])
            ]
            print(f"  [debug] {', '.join(pairs)}")

        if temperature <= 0.0:
            next_id = torch.argmax(logits, dim=-1, keepdim=True)
        else:
            logits = logits / temperature
            if top_k is not None and top_k > 0:
                k = min(top_k, logits.size(-1))
                v, _ = torch.topk(logits, k)
                logits[logits < v[:, [-1]]] = float("-inf")
            probs = F.softmax(logits, dim=-1)
            next_id = torch.multinomial(probs, num_samples=1)

        if next_id.item() == eos_id:
            break
        idx = torch.cat([idx, next_id], dim=1)

    model.train(was_training)
    return tok.decode(idx[0].tolist(), restore_hyphen=restore_hyphen)


def _find_unique_prefix(doc: str, all_norms: list[str], max_words: int = 4) -> str:
    words = doc.split()
    if len(words) <= 1:
        return doc
    max_k = min(max_words, len(words) - 1)
    for k in range(1, max_k + 1):
        prefix = " ".join(words[:k])
        hits = sum(1 for d in all_norms if d == prefix or d.startswith(prefix))
        if hits == 1:
            return prefix
    return " ".join(words[:max_k])


def evaluate_exact_match(
    model: MiniGPT,
    tok: VietnameseTokenizer,
    docs: list[str],
    hyphenated_input: bool,
    max_samples: int = 30,
    max_new_tokens: int = 128,
) -> None:
    norm_docs = list(dict.fromkeys(tok.normalize(d.strip()) for d in docs if d.strip()))
    # Ưu tiên đưa vài mẫu đầu tiên vào tập test, phần còn lại lấy đều
    if len(norm_docs) <= max_samples:
        selected = norm_docs
    else:
        head = norm_docs[: min(5, max_samples)]
        rest = norm_docs[len(head) :]
        need = max_samples - len(head)
        step = max(1, len(rest) // need)
        selected = head + rest[::step][:need]

    ok = 0
    mismatches: list[tuple[str, str, str]] = []
    for target in selected:
        prefix = _find_unique_prefix(target, norm_docs)
        pred = generate(
            model,
            tok,
            prompt=prefix,
            max_new_tokens=max_new_tokens,
            temperature=0.0,
            hyphenated_input=hyphenated_input,
            restore_hyphen=hyphenated_input,
        )
        if pred == target:
            ok += 1
        else:
            mismatches.append((prefix, target, pred))

    print(f"\n[Kiểm tra nhớ chính xác] {ok}/{len(selected)} khớp nguyên văn ({100.0 * ok / max(1, len(selected)):.1f}%)")
    for prefix, target, pred in mismatches[:5]:
        print(f"  ✗ prompt={prefix!r}\n    chuẩn : {target!r}\n    sinh  : {pred!r}")


# =========================================================
# 6. Vòng lặp huấn luyện chính
# =========================================================
def train(cfg: TrainConfig) -> None:
    if not (0.0 <= cfg.val_ratio < 1.0):
        raise ValueError("val_ratio phải nằm trong [0.0, 1.0).")

    set_seed(cfg.seed)
    docs = load_documents(cfg.data_files)

    # Bước 1: Fit vocabulary
    tok = VietnameseTokenizer(tone_style=cfg.tone_style)
    tok.fit(
        docs,
        max_syllables=cfg.max_syllables,
        min_freq=cfg.min_freq,
        hyphenated_input=cfg.hyphenated_input,
    )
    pad_id = tok.token_to_id["<PAD>"]

    # Bước 2: Mã hóa từng dòng độc lập (PerDocDataset)
    full_ds = PerDocDataset(
        docs,
        tok,
        block_size=cfg.block_size,
        hyphenated_input=cfg.hyphenated_input,
    )
    if full_ds.split_docs > 0:
        print(
            f"[WARN] Có {full_ds.split_docs} dòng vượt quá block_size={cfg.block_size}, "
            "đã tự cắt sliding window."
        )

    collate_fn = make_collate_fn(pad_id)
    val_loader = None
    if cfg.val_ratio > 0.0 and len(full_ds) >= 2:
        n_val = min(len(full_ds) - 1, max(1, int(len(full_ds) * cfg.val_ratio)))
        n_train = len(full_ds) - n_val
        train_ds, val_ds = torch.utils.data.random_split(
            full_ds, [n_train, n_val], generator=torch.Generator().manual_seed(cfg.seed)
        )
        val_loader = DataLoader(
            val_ds, batch_size=cfg.batch_size, shuffle=False, collate_fn=collate_fn
        )
    else:
        train_ds = full_ds

    train_loader = DataLoader(
        train_ds,
        batch_size=cfg.batch_size,
        shuffle=True,
        collate_fn=collate_fn,
        generator=torch.Generator().manual_seed(cfg.seed),
    )

    # Bước 3: Khởi tạo mô hình
    model_cfg = ModelConfig(
        vocab_size=tok.vocab_size,
        block_size=cfg.block_size,
        d_model=cfg.d_model,
        n_layer=cfg.n_layer,
        n_head=cfg.n_head,
        dropout=cfg.dropout,
        rope_theta=cfg.rope_theta,
        label_smoothing=cfg.label_smoothing,
    )
    model = MiniGPT(model_cfg).to(cfg.device)
    n_params = sum(p.numel() for p in model.parameters())
    byte_ratio = 100.0 * full_ds.byte_fallback_tokens / max(1, full_ds.total_tokens)
    print(
        f"device={cfg.device} | vocab={tok.vocab_size} | docs={len(docs)} | samples={len(full_ds)} "
        f"| tokens={full_ds.total_tokens} (len {full_ds.min_len}/{full_ds.avg_len:.1f}/{full_ds.max_len}, "
        f"byte={byte_ratio:.1f}%) | params={n_params:,}"
    )

    optimizer = build_optimizer(model, lr=cfg.lr, weight_decay=cfg.weight_decay)
    total_steps = max(1, cfg.epochs * len(train_loader))
    warmup_steps = int(total_steps * cfg.warmup_ratio) if total_steps > 1 else 0
    step = 0
    lr_now = cfg.lr

    best_metric = float("inf")
    best_epoch = 0
    best_state: dict[str, torch.Tensor] | None = None

    def snapshot_state() -> dict[str, torch.Tensor]:
        return {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}

    # Bước 4: Huấn luyện
    model.train()
    for epoch in range(1, cfg.epochs + 1):
        epoch_loss_sum = 0.0
        epoch_tokens = 0
        epoch_body_loss_sum = 0.0
        epoch_body_tokens = 0

        for x, y in train_loader:
            x, y = x.to(cfg.device), y.to(cfg.device)
            lr_now = get_lr(step, total_steps, cfg.lr, warmup_steps, cfg.min_lr_ratio)
            for pg in optimizer.param_groups:
                pg["lr"] = lr_now

            logits, loss = model(x, y, pad_id=pad_id)
            optimizer.zero_grad(set_to_none=True)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), cfg.grad_clip)
            optimizer.step()

            batch_tokens = int((y != pad_id).sum().item())
            epoch_loss_sum += loss.item() * batch_tokens
            epoch_tokens += batch_tokens

            # Tính thêm body_loss (bỏ qua vị trí dự đoán đầu tiên ngay sau <BOS>)
            if y.size(1) > 1:
                with torch.no_grad():
                    body_y = y[:, 1:]
                    body_logits = logits[:, 1:, :]
                    body_sum = F.cross_entropy(
                        body_logits.reshape(-1, body_logits.size(-1)),
                        body_y.reshape(-1),
                        ignore_index=pad_id,
                        label_smoothing=cfg.label_smoothing,
                        reduction="sum",
                    ).item()
                    epoch_body_loss_sum += body_sum
                    epoch_body_tokens += int((body_y != pad_id).sum().item())

            step += 1

        train_loss = epoch_loss_sum / max(1, epoch_tokens)
        body_loss = epoch_body_loss_sum / max(1, epoch_body_tokens)
        should_log = epoch == 1 or epoch % cfg.log_every == 0 or epoch == cfg.epochs

        if val_loader is None:
            if train_loss < best_metric:
                best_metric = train_loss
                best_epoch = epoch
                best_state = snapshot_state()
            if should_log:
                ppl = math.exp(min(train_loss, 20.0))
                print(
                    f"epoch {epoch:4d}/{cfg.epochs} | lr={lr_now:.2e} "
                    f"| train_loss={train_loss:.5f} | body_loss={body_loss:.5f} | ppl={ppl:.3f}"
                )
        elif should_log:
            val_loss = evaluate_loss(model, val_loader, cfg.device, pad_id)
            if val_loss < best_metric:
                best_metric = val_loss
                best_epoch = epoch
                best_state = snapshot_state()
            print(
                f"epoch {epoch:4d}/{cfg.epochs} | lr={lr_now:.2e} "
                f"| train_loss={train_loss:.5f} | body_loss={body_loss:.5f} | val_loss={val_loss:.5f}"
            )

    if best_state is not None:
        model.load_state_dict(best_state)
        metric_name = "val_loss" if val_loader is not None else "train_loss"
        print(f"Đã chọn best checkpoint ở epoch {best_epoch} ({metric_name}={best_metric:.5f})")

    # Bước 5: Lưu checkpoint & tokenizer đi kèm
    out_dir = Path(cfg.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    save_tokenizer(tok, out_dir / "tokenizer.json", hyphenated_input=cfg.hyphenated_input)
    save_state = best_state if best_state is not None else snapshot_state()
    torch.save(
        {"config": asdict(model_cfg), "model_state_dict": save_state},
        out_dir / "model.pt",
    )
    print(f"Đã lưu mô hình & tokenizer tại: {out_dir}")

    # Bước 6: Tự kiểm tra độ nhớ trên dữ liệu thật
    evaluate_exact_match(
        model,
        tok,
        docs,
        hyphenated_input=cfg.hyphenated_input,
        max_samples=cfg.max_eval_samples,
        max_new_tokens=cfg.block_size,
    )


if __name__ == "__main__":
    train(TrainConfig())
