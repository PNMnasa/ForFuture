# Experiments

Standalone scripts, not imported by `main.py`. Install their dependencies with:

```bash
python -m pip install -r requirements-extras.txt
```

| Script | Purpose | Extra requirements |
|---|---|---|
| `chess_gauntlet.py` | Ladder match: local Ollama model vs "Cá Kho" | Ollama at `http://localhost:11434` (`qwen2.5:0.5b`), optional Stockfish, `python-chess` |
| `sd15_cpu.py` | Stable Diffusion v1.5 prompt loop on CPU | `torch`, `diffusers` (and their support stack) |

`output.png` is a sample produced by `sd15_cpu.py`.
