import pkgutil
import sys


def lay_danh_sach_lib():
    # 1. Các module có sẵn trong lõi Python (os, sys, time, math...)
    libs = set(sys.builtin_module_names)
    # 2. Các thư viện chuẩn & thư viện đã cài thêm (pip install...)
    for module in pkgutil.iter_modules():
        libs.add(module.name)
    # Lọc bỏ các module ẩn bắt đầu bằng "_" cho giống code người viết
    return [name for name in libs if not name.startswith("_")]

DANH_SACH_LIB = lay_danh_sach_lib()
print(*DANH_SACH_LIB)
