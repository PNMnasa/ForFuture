# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>
# ruff: noqa: E501 - long UI strings/comments are intentional
# ruff: noqa: D100 - pydocstyle is not enforced
# pyright: reportMissingImports=false, reportMissingModuleSource=false
import os

import torch
from diffusers import StableDiffusionPipeline

os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
model_id = "runwayml/stable-diffusion-v1-5"

# 1. Nạp model 1 lần duy nhất vào RAM
pipe = StableDiffusionPipeline.from_pretrained(
    model_id,
    torch_dtype=torch.float32,
    low_cpu_mem_usage=False,
).to("cpu")

torch.set_num_threads(os.cpu_count() or 4)

# 2. Vòng lặp thử nhiều prompt trực tiếp trên RAM (không ghi ra disk)
ram_images = [] # Danh sách lưu tạm các ảnh ngay trên RAM nếu cần dùng lại

while True:
    prompt = input("\nNhập prompt (hoặc gõ 'exit' để thoát): ").strip()
    if prompt.lower() == "exit":
        break
    if not prompt:
        continue

    # Tắt tính toán gradient để tiết kiệm RAM và tăng tốc
    with torch.no_grad():
        image = pipe(
            prompt,
            num_inference_steps=20,
            height=256,
            width=256,
        ).images[0]

    # Lưu ảnh vào biến trong RAM (tuyệt đối không dùng image.save("..."))
    ram_images.append((prompt, image))

    # Cách A: Nếu dùng Jupyter Notebook / Google Colab, chỉ cần gọi display(image).

    # Cách B: Nếu chạy trên máy cá nhân (Python terminal), mở cửa sổ xem trực tiếp từ RAM:
    image.show()

