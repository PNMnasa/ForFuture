# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>
# ruff: noqa: E501 - long report strings are intentional
# ruff: noqa: D103 - pydocstyle is not enforced
# ruff: noqa: FBT001, PLR0913, PLR0917 - report helpers mirror the original flat call structure
# pyright: reportMissingImports=false, reportImplicitRelativeImport=false
"""Diagnostic report runner for the Vietnamese tokenizer experiment."""
import re
import unicodedata
from pathlib import Path

if __package__:
    from .vn_tokenizer import VietnameseTokenizer
else:
    from vn_tokenizer import VietnameseTokenizer


def strip_word_hyphens(text: str) -> str:
    """Chỉ bỏ dấu gạch nối nằm giữa hai chữ cái (giữ nguyên 10-20, 0901-234-567, a - b)."""
    nfc = unicodedata.normalize("NFC", text)
    return re.sub(r"(?<=[^\W\d_])-(?=[^\W\d_])", " ", nfc)


def _append_case(lines: list[str], label: str, text: str, is_hyphenated: bool, tok: VietnameseTokenizer, stats: dict[str, int]) -> None:
    lines.append(f"[{label}] input: {text!r}")
    try:
        result = tok.encode(text, hyphenated_input=is_hyphenated)
        lines.append(f"  tokens        : {result.tokens}")
        lines.append(f"  ids           : {result.ids}")
        lines.append(f"  decode (space): {tok.decode(result.ids, restore_hyphen=False)!r}")
        lines.append(f"  decode (hy)   : {tok.decode(result.ids, restore_hyphen=True)!r}")
    except Exception as e:  # noqa: BLE001 - report per-case error without aborting test run
        stats["error"] += 1
        lines.append(f"  [ERROR] {type(e).__name__}: {e}")


def _append_roundtrip(lines: list[str], index: int, text: str, tok: VietnameseTokenizer, stats: dict[str, int]) -> None:
    lines.append(f"[extra #{index:02d}] input: {text!r}")
    try:
        norm_text = tok.normalize(text)
        result = tok.encode(text, hyphenated_input=True)
        dec_space = tok.decode(result.ids, restore_hyphen=False)
        dec_hy = tok.decode(result.ids, restore_hyphen=True)
        if dec_hy == norm_text:
            status = "OK"
            stats["ok"] += 1
        else:
            status = "DIFF"
            stats["diff"] += 1
        lines.append(f"  norm          : {norm_text!r}")
        lines.append(f"  tokens        : {result.tokens}")
        lines.append(f"  ids           : {result.ids}")
        lines.append(f"  decode (space): {dec_space!r}")
        lines.append(f"  decode (hy)   : {dec_hy!r}")
        lines.append(f"  roundtrip     : {status}")
    except Exception as e:  # noqa: BLE001 - report per-case error without aborting test run
        stats["error"] += 1
        lines.append(f"  [ERROR] {type(e).__name__}: {e}")


def _append_plain_case(lines: list[str], index: int, text: str, tok: VietnameseTokenizer, stats: dict[str, int]) -> None:
    plain_text = strip_word_hyphens(text)
    lines.append(f"[extra #{index:02d}] plain: {plain_text!r}")
    try:
        result = tok.encode(plain_text, hyphenated_input=False)
        lines.append(f"  tokens        : {result.tokens}")
        lines.append(f"  decode (space): {tok.decode(result.ids, restore_hyphen=False)!r}")
        lines.append(f"  decode (hy)   : {tok.decode(result.ids, restore_hyphen=True)!r}")
    except Exception as e:  # noqa: BLE001 - report per-case error without aborting test run
        stats["error"] += 1
        lines.append(f"  [ERROR] {type(e).__name__}: {e}")


def _append_tone_check(lines: list[str], tok_old: VietnameseTokenizer, tok_new: VietnameseTokenizer, text: str, index: int, stats: dict[str, int]) -> None:
    lines.append(f"[extra #{index:02d}] is_nfc={unicodedata.is_normalized('NFC', text)} | input: {text!r}")
    try:
        old_norm = tok_old.normalize(text)
        new_norm = tok_new.normalize(text)
        tag = "SAME" if old_norm == new_norm else "CHANGED"
        lines.append(f"  old    : {old_norm!r}")
        lines.append(f"  new    : {new_norm!r} ({tag})")
    except Exception as e:  # noqa: BLE001 - report per-case error without aborting test run
        stats["error"] += 1
        lines.append(f"  [ERROR] {type(e).__name__}: {e}")


def run_extra_tests(
    extra_corpus: list[str],
    output_path: str = "data/extra_test_report.txt",
    fit_corpus: list[str] | None = None,
) -> Path:
    out_file = Path(output_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)

    lines: list[str] = []
    stats = {"ok": 0, "diff": 0, "error": 0}

    sample_1 = "Học-sinh học sinh-học tại trường-học."
    sample_2 = "Ông-già đi nhanh quá. Ông già-đi nhanh quá."
    sample_3 = "Cà-phê nóng (10-20 độ): a - b, iPhone và tởm ở nhà!"
    sample_plain = "Học sinh học sinh học tại trường học."
    raw_tone_test = "Thủy điện và hòa bình, quý trọng sức khỏe."

    # 1. Kiểm thử chuẩn hóa vị trí dấu (old vs new)
    lines.append("=== 1. Kiểm thử chuẩn hóa vị trí dấu (old vs new) ===")
    tok_old = VietnameseTokenizer(tone_style="old")
    tok_new = VietnameseTokenizer(tone_style="new")

    lines.append(f"[raw_tone_test] input : {raw_tone_test!r}")
    lines.append(f"  old: {tok_old.normalize(raw_tone_test)!r}")
    lines.append(f"  new: {tok_new.normalize(raw_tone_test)!r}")
    lines.append("")

    for i, text in enumerate(extra_corpus, start=1):
        _append_tone_check(lines, tok_old, tok_new, text, i, stats)

    # Huấn luyện vocab
    tok = VietnameseTokenizer(tone_style="new")
    train_data = fit_corpus if fit_corpus is not None else extra_corpus
    tok.fit(train_data, hyphenated_input=True)

    # 2. Các case kiểm thử gốc
    lines.append(f"\n=== 2. Kiểm thử mẫu gốc (vocab={tok.vocab_size}) ===")
    core_cases = [
        ("sample_1 (hyphenated)", sample_1, True),
        ("sample_2 ('Ông-già đi' vs 'Ông già-đi')", sample_2, True),
        ("sample_3 (cà-phê, 10-20, a - b, iPhone, OOV 'tởm')", sample_3, True),
        ("sample_plain (greedy longest-match)", sample_plain, False),
    ]
    for label, text, is_hyphenated in core_cases:
        _append_case(lines, label, text, is_hyphenated, tok, stats)

    # 3. Mã hóa & giải mã toàn bộ extra_corpus (hyphenated_input=True)
    lines.append("\n=== 3. Mã hóa toàn bộ extra_corpus (hyphenated_input=True) ===")
    for i, text in enumerate(extra_corpus, start=1):
        _append_roundtrip(lines, i, text, tok, stats)

    # 4. Văn bản thường không gạch nối trên toàn bộ extra_corpus (hyphenated_input=False)
    lines.append("\n=== 4. extra_corpus không gạch nối (greedy longest-match) ===")
    for i, text in enumerate(extra_corpus, start=1):
        _append_plain_case(lines, i, text, tok, stats)

    # Tổng kết
    lines.append("\n=== TỔNG KẾT ===")
    lines.append(f"vocab_size     : {tok.vocab_size}")
    lines.append(f"extra_cases    : {len(extra_corpus)}")
    lines.append(f"roundtrip_OK   : {stats['ok']}")
    lines.append(f"roundtrip_DIFF : {stats['diff']}")
    lines.append(f"errors         : {stats['error']}")

    out_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_file


def main() -> None:
    extra_corpus = [
        # 1. Nhập nhằng tách từ & từ đồng âm (giống câu 1 & 2)
        "Bác-sĩ khám-bệnh cho bác sĩ-quan về-hưu.",
        "Con-ngựa đá con-ngựa-đá, con-ngựa-đá không đá con-ngựa.",
        "Người-lớn sống có trách-nhiệm. Đứa trẻ lớn-lên từng ngày.",
        "Cô-gái mặc áo-dài đi mua thêm một chiếc áo dài.",
        "Con-bò đang bò chậm-chạp qua bãi-cỏ xanh.",
        "Mùa thu này, chúng-tôi thu-hoạch lúa và thu tiền thuê-nhà.",
        "Cả nhóm ngồi quanh cái bàn-gỗ để bàn-bạc kế-hoạch.",
        "Cửa-hàng bán hàng-hóa rất đắt-hàng nhưng cũng hay bị trả-hàng.",
        "Năm 2026, tôi năm nay đã nghỉ-việc và chỉ nằm ở nhà-trọ.",

        # 2. Quy tắc đặt dấu thanh (kiểu cũ vs kiểu mới) & từ vay mượn (giống câu 3)
        "Họa-sĩ vẽ hoa-quả ở tòa-nhà cạnh bệnh-viện.",
        "Hoạ-sĩ ngồi trên toà-nhà uống trà-sữa và ăn bánh-mì.",
        "Thủy-triều dâng cao, tàu-thủy khó cập cảng khu du-lịch.",
        "Thuỷ-điện cung-cấp điện-năng cho cả vùng duyên-hải.",
        "Quý-khách giữ vệ-sinh chung; chúc quý-vị luôn mạnh khỏe.",
        "Quí-tộc thời-xưa sống khoẻ-mạnh trong lâu-đài lộng-lẫy.",
        "Sáng nay trời se-lạnh, tôi nghe ra-đi-ô, kéo va-li ra ga bắt xe-buýt.",
        "Chuyến bay từ Pa-ri về Hà-Nội bị hoãn do thời-tiết xấu.",

        # 3. Dấu thanh hỏi/ngã, phụ âm đ/Đ, gi, qu, y/i & nguyên âm khó (giống câu 4)
        "Đường-đời dằng-dặc, giữ vững lập-trường và đạo-đức.",
        "Gìn-giữ giá-trị truyền-thống, giải-quyết vấn-đề quy-hoạch đô-thị.",
        "Quả-quýt, quyển-sách, quạ-đen, quê-hương và quán-nước ven-đường.",
        "Kỹ-sư xử-lý lỗi kỹ-thuật, cập-nhật tỷ-lệ và kiểm-tra lí-thuyết.",
        "Mưa phùn lất-phất trên những thửa ruộng bậc-thang vùng Tây-Bắc.",
        "Y-tá kiểm-tra y-tế cho người-bệnh tại viện-y-học.",

        # 4. Từ láy & từ ghép nhiều âm tiết (3-4 tiếng)
        "Lá cây xào-xạc rơi lác-đác trên con-đường quanh-co, vắng-vẻ.",
        "Cán-bộ công-nhân-viên nghiêm-túc chấp-hành nội-quy công-ty.",
        "Chậm-chạp, lóng-ngóng nhưng vẫn chăm-chỉ học-tập không ngừng-nghỉ.",

        # 5. Số, ngày tháng, dấu câu, từ viết tắt & xen kẽ tiếng Anh (code-switching)
        "Ngày 17/12/2026, công-ty giảm-giá 50% cho đơn-hàng từ 500.000đ.",
        "TP.HCM đẩy-mạnh chuyển-đổi số trong lĩnh-vực AI và dữ-liệu lớn (Big Data).",
        "Sáng họp online qua Zoom, chiều đi review code với team-dev.",
        "Liên-hệ: 0901-234-567 hoặc test@example.com trước 17h30.",
        "Ồ! Thật không-thể tin-nổi... Giá-vàng lại tăng-vọt rồi à?!!!",

        # 6. Edge cases: chuỗi rỗng, khoảng trắng, viết hoa/thường, gạch nối nhiễu, Unicode NFD
        "",
        "   ",
        "  Học-sinh   học   sinh-học .  ",
        "ĐỘ DỮ-LIỆU MÃ-HÓA VÀ NĂM.",
        "học-sinh học sinh-học tại trường-học",
        "đường - bộ và xe--máy",
        unicodedata.normalize("NFD", "Hòa-bình và thủy-điện ở Việt-Nam."),
    ]

    run_extra_tests(
        extra_corpus=extra_corpus,
        output_path="data/extra_test_report.txt",
    )


if __name__ == "__main__":
    main()
