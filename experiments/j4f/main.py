import msvcrt
import os
import pkgutil
import random
import string
import sys
import time

DANH_SACH_LIB = [
    name for name in (set(sys.builtin_module_names) | {m.name for m in pkgutil.iter_modules()})
    if not name.startswith("_")
]

def co_dong_toan_so(chuoi):
    # Lưu ý: "".isdigit() trả về False nên dòng trống sẽ tự động bị bỏ qua
    return any(dong.isdigit() for dong in chuoi.split("\n"))

def clear_console():
    # 'nt' là Windows -> dùng 'cls'
    # Còn lại (macOS, Linux) -> dùng 'clear'
    os.system('cls' if os.name == 'nt' else 'clear')

def tao_chuoi_ngau_nhien(do_dai=100):
    ky_tu = string.ascii_letters + string.digits + string.punctuation + " \n"
    khong_phai_chu = string.digits + string.punctuation + " \n"
    ket_qua = ""

    while len(ket_qua) < do_dai:
        if ket_qua.endswith(("import", "from", "def", "class", "return", "for", "as", "is")):
            ket_qua += " "
        elif ket_qua.endswith(("import ", "from ")):
            # Chèn thẳng tên 1 lib có thật trên máy
            ket_qua += random.choice(DANH_SACH_LIB)
        elif len(ket_qua) >= 2 and ket_qua[-2] == " " and "1" <= ket_qua[-1] <= "9":
            ket_qua += random.choice(khong_phai_chu)
        else:
            ket_qua += random.choice(ky_tu)

    return ket_qua


print("Đang chạy... Bấm phím 'q' để dừng.")

tong_vong_lap = 0
count = 0
start_time = time.perf_counter()

cache = ""

so_lan_trung = 0

while True:
    # Kiểm tra nếu có phím được bấm
    if msvcrt.kbhit():
        key = msvcrt.getch().decode('utf-8', errors='ignore').lower()
        if key == 'q':
            break

    chuoi = tao_chuoi_ngau_nhien(7)
    tong_vong_lap += 1
    if co_dong_toan_so(chuoi):
        so_lan_trung += 1

    xac_suat = (so_lan_trung / tong_vong_lap) * 100

    clear_console()
    print(cache)
    print(f"Xác suất có dòng toàn số: {xac_suat:.4f}% ({so_lan_trung}/{tong_vong_lap})")
    print(chuoi)

    # --- Đặt công việc bạn muốn chạy trong mỗi vòng lặp ở đây ---
    count += 1

    # Cứ mỗi 1 giây thì in kết quả
    current_time = time.perf_counter()
    if current_time - start_time >= 0.5:
        ips = count / (current_time - start_time)
        print(f"Tốc độ: {ips:,.0f} vòng lặp/giây")

        cache = f"Tốc độ: {ips:,.0f} vòng lặp/giây"

        count = 0
        start_time = current_time

print("Đã dừng chương trình.")
