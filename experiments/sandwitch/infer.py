# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>
# ruff: noqa: D100 - pydocstyle is not enforced
# pyright: reportMissingImports=false, reportImplicitRelativeImport=false
from pathlib import Path

import torch
from train import MiniGPT, ModelConfig, load_tokenizer

ckpt_dir = Path("checkpoints/vn_gpt")
device = "cuda" if torch.cuda.is_available() else "cpu"

tok = load_tokenizer(ckpt_dir / "tokenizer.json")
ckpt = torch.load(ckpt_dir / "model.pt", map_location=device, weights_only=True)

model = MiniGPT(ModelConfig(**ckpt["config"])).to(device)
model.load_state_dict(ckpt["model_state_dict"])



