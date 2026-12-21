# Danh sách công việc cần chỉnh sửa Bộ phân giải Token tiếng Việt

Dựa trên kết quả phân tích từ báo cáo kiểm thử `extra_test_report.txt` (mục tiêu: hoàn thiện từ mức đạt `38/38` `roundtrip_OK` trên tập mẫu sang sẵn sàng cho dữ liệu thực tế).

---

## 1. Ưu tiên cao (Cần xử lý ngay)

- [ ] **Mở rộng quy mô từ vựng (Vocab)**
  - **Vấn đề:** Vocab hiện tại quá nhỏ (`604` token, chỉ khoảng `296` âm tiết/từ), khiến các từ thông dụng (`Ông`, `già`, `nhanh`, `quá`, `nóng`, `tởm`) rơi về byte UTF-8 và kéo dài chuỗi token gấp nhiều lần.
  - **Công việc:**
    - Huấn luyện/xây dựng lại vocab trên corpus tiếng Việt đủ lớn (vài nghìn âm tiết thực tế) để đo đúng tỷ lệ byte fallback.
    - Tách riêng cơ chế xử lý từ tiếng Anh/thuật ngữ (dùng subword hoặc byte fallback) thay vì đưa nguyên từ vào vocab âm tiết.

- [ ] **Sửa tính nhất quán ở ranh giới Byte Fallback**
  - **Vấn đề:**
    - Từ ghép nửa trong vocab, nửa OOV bị rơi mất token `<JOIN>` (ví dụ: `già-đi` ở `sample_2` dùng gạch nối thường `'-'` thay vì `<JOIN>`).
    - Khi rơi về byte UTF-8, cơ chế chuẩn hóa hoa/thường bị bỏ qua (mã hóa thẳng byte chữ hoa cho `'Ông'`, `'iPhone'`).
  - **Công việc:**
    - Thống nhất quy tắc giữ `<JOIN>` cho từ ghép dù một trong hai âm tiết là OOV (byte fallback).
    - Quyết định và đồng nhất việc có áp dụng `<CAP>`/`<ALLCAP>` cho chuỗi rơi về byte hay không.

- [ ] **Quy chuẩn rõ chính sách biến thể chính tả `i`/`y`**
  - **Vấn đề:** Hiện tại bộ chuẩn hóa chỉ xử lý vị trí dấu thanh (`oa`/`oe`/`uy`), chưa đồng nhất `i`/`y` nên sinh ra ID trùng nghĩa (`'quý'`=`364` vs `'quí'`=`507`, `'lý'`=`464` vs `'lí'`=`461`).
  - **Công việc:**
    - Chốt quy ước giữ nguyên hay hợp nhất các cặp `i`/`y` (`quí`/`quý`, `lí`/`lý`, `kĩ`/`kỹ`, `mĩ`/`mỹ`).
    - Nếu hợp nhất, bổ sung luật vào bước normalize và cập nhật lại test case tương ứng.

---

## 2. Ưu tiên trung bình (Cải thiện chất lượng & thuật toán)

- [ ] **Nâng cấp hoặc thống nhất chế độ tách từ tự động (Plain text)**
  - **Vấn đề:** Ở chế độ không gạch nối (greedy longest-match), chỉ `6/38` câu có `<JOIN>`, bỏ sót nhiều từ ghép phổ biến (`bác-sĩ`, `công-ty`, `học-sinh`, `Hà-Nội`, `Việt-Nam`...) và ghép sai ngữ cảnh ở `#28` (`dữ-liệu-lớn`).
  - **Công việc:**
    - Xác định rõ mục tiêu sử dụng:
      - Nếu cần tách từ cho mô hình/tìm kiếm: thay greedy longest-match bằng bộ tách từ tiếng Việt có ngữ cảnh (hoặc mở rộng từ điển ghép và xử lý mơ hồ).
      - Nếu ưu tiên đơn giản/ổn định: tách thuần theo âm tiết khi đầu vào không có gạch nối sẵn.

- [ ] **Chuẩn hóa cách báo cáo chỉ số `roundtrip`**
  - **Vấn đề:** Chỉ số `roundtrip_OK: 38/38` hiện đang so sánh `decode(encode(x)) == normalize(x)`, chưa phản ánh sự khác biệt so với chuỗi gốc ở 9 ca `(CHANGED)` và các ca gộp khoảng trắng (`#33`, `#34`). Ngoài ra `sample_1–3` và Mục 4 chưa nằm trong bảng tổng kết.
  - **Công việc:**
    - Tách báo cáo thành 2 chỉ số riêng biệt: `raw_exact` và `normalized_exact`.
    - Quy ước rõ việc giữ hay cắt (strip) khoảng trắng thừa ở đầu/cuối chuỗi (`#33`, `#34`).
    - Gộp toàn bộ `sample_1–3` và Mục 4 vào bảng tổng kết kiểm thử.

---

## 3. Tối ưu & Kiểm thử mở rộng (CI)

- [ ] **Xem xét tối ưu độ dài chuỗi cho `<ALLCAP>` và số**
  - **Vấn đề:** `<ALLCAP>` lặp lại cho từng âm tiết (ở `#35`, 7 âm tiết in hoa tạo ra 7 `<ALLCAP>`, tổng 19 token) và số bị tách từng chữ số (`0901-234-567` = 12 token).
  - **Công việc:** Đánh giá giữ nguyên để decode đơn giản hay chuyển sang cặp thẻ phạm vi cho `<ALLCAP>` / gom nhóm số nếu dữ liệu thực tế có nhiều văn bản in hoa và bảng biểu.

- [ ] **Bổ sung bộ kiểm thử các ca biên (Edge Cases / Fuzz)**
  - **Dấu thanh sai vị trí ngoài `oa`/`oe`/`uy`:** `muà`, `thủe`, `chụyen`, `trưở`, `qúy`, `gìa`.
  - **Mixed-case / CamelCase cho từ đã có trong vocab:** `iPhone`, `VNeID`, `macOS`, `HÓa`.
  - **Ký tự trắng và điều khiển:** `\n`, `\t`, `\r\n`, `\u00a0` (NBSP), `\u200b` (zero-width space).
  - **Dấu câu, ký hiệu và chuỗi lai:** ngoặc kép (`"..."`, `“...”`), gạch ngang dài (`–`, `—`), dấu ba chấm đơn (`…`), emoji, URL (`https://...`), gạch nối biên (`-học`, `học-`, `xe---máy`), ghép chữ–số (`COVID-19`, `24-giờ`).
  - **Đa dạng hóa ca NFD (`is_nfc=False`):** kết hợp NFD với `<ALLCAP>`, tiếng Anh, số và dấu thanh kiểu mới.
  - **Kiểm tra ổn định & tính lũy đẳng:**
    - Decode chuỗi token bất thường (`<JOIN>` đầu/cuối, hai `<JOIN>` liên tiếp, `<CAP>` trước dấu câu, byte UTF-8 lỗi).
    - Kiểm tra `encode(decode(ids)) == ids`.