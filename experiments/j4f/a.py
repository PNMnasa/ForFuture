# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>
# ruff: noqa: D100, D103 - pydocstyle is not enforced
import pkgutil
import sys


def lay_danh_sach_lib() -> list[str]:
    # 1. Các module có sẵn trong lõi Python (os, sys, time, math...)
    libs = set(sys.builtin_module_names)
    # 2. Các thư viện chuẩn & thư viện đã cài thêm (pip install...)
    for module in pkgutil.iter_modules():
        libs.add(module.name)
    # Lọc bỏ các module ẩn bắt đầu bằng "_" cho giống code người viết
    return [name for name in libs if not name.startswith("_")]

DANH_SACH_LIB = lay_danh_sach_lib()
