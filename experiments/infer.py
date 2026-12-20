from pathlib import Path

import torch

from train import MiniGPT, ModelConfig, generate, load_tokenizer

ckpt_dir = Path("checkpoints/vn_gpt")
device = "cuda" if torch.cuda.is_available() else "cpu"

tok = load_tokenizer(ckpt_dir / "tokenizer.json")
ckpt = torch.load(ckpt_dir / "model.pt", map_location=device, weights_only=True)

model = MiniGPT(ModelConfig(**ckpt["config"])).to(device)
model.load_state_dict(ckpt["model_state_dict"])


print(
    generate(
        model,
        tok,
        prompt="Fe là",
        max_new_tokens=60,
        temperature=0.5,
        top_k=20,
        hyphenated_input=False,
        restore_hyphen=False,
    )
)

print(
    generate(
        model,
        tok,
        prompt="Hà Nội",
        max_new_tokens=60,
        temperature=1,  # Đổi về 0.0 nếu muốn xuất greedy đúng nguyên văn
        top_k=20,
        hyphenated_input=False,
        restore_hyphen=False,
    )
)
