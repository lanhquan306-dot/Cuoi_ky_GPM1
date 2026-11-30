"""Nhãn & thông điệp tiếng Việt dùng chung cho giao diện ExecScreen.

Tách khỏi template/biểu đồ để tránh lệch chữ giữa tab Chi tiết mã và các nơi khác.
"""
from __future__ import annotations

FACTOR_LABELS = {
    "mom_ref": "Động lượng vs tham chiếu",
    "range_pos": "Vị trí giá trong phiên",
    "rvol_tod": "Khối lượng tương đối theo giờ",
    "obi3": "Mất cân bằng sổ lệnh (3 mức)",
    "range_pct": "Biên độ giá phiên",
    "foreign_net": "Khối ngoại ròng",
}

FACTOR_TIPS = {
    "mom_ref": "Mức tăng/giảm phần trăm so với giá tham chiếu, phản ánh sức mạnh xu hướng ngắn hạn trong phiên.",
    "range_pos": "Vị trí giá hiện tại nằm gần đỉnh hay đáy phiên (0 = đáy, 1 = đỉnh). Giá sát đỉnh cho thấy lực giữ giá tốt.",
    "rvol_tod": "Tỷ lệ khối lượng khớp hiện tại so với trung bình cùng khung giờ các phiên trước. Giúp phát hiện dòng tiền đột biến sớm.",
    "obi3": "Chênh lệch khối lượng giữa 3 mức giá chờ mua và chờ bán tốt nhất. Giá trị dương thể hiện lực cầu chủ động áp đảo.",
    "range_pct": "Mức độ dao động giá (cao nhất - thấp nhất) trong phiên. Biên độ mở rộng thường đi kèm dòng tiền mạnh.",
    "foreign_net": "Giá trị mua ròng của khối ngoại trong phiên.",
}

# Mã lỗi kỹ thuật -> câu chữ tự nhiên cho tab Chất lượng dữ liệu.
ERROR_LABELS = {
    "gaierror": "Mất kết nối mạng / Lỗi DNS",
    "ConnectionError": "Mất kết nối tới máy chủ",
    "ConnectionRefusedError": "Máy chủ từ chối kết nối",
    "TimeoutError": "Hết thời gian chờ kết nối",
    "InvalidStatus": "Máy chủ từ chối phiên kết nối",
    "InvalidStatusCode": "Máy chủ từ chối phiên kết nối",
}


def human_error(value) -> str:
    """Đổi mã lỗi kỹ thuật (vd. gaierror) sang câu chữ dễ hiểu; giữ nguyên nếu không nhận diện."""
    text = str(value or "").strip()
    if not text:
        return ""
    for code, label in ERROR_LABELS.items():
        if code in text:
            return label
    return text
