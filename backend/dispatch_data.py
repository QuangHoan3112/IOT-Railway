"""Versioned, explicitly illustrative data for the local dispatch demo."""

NETWORK = {
    "name": "Hà Nội – Vinh · mô hình điều độ",
    "stations": [
        {"id": "HN", "name": "Hà Nội", "km": 0, "x": 72, "y": 278, "platforms": 3},
        {"id": "PL", "name": "Phủ Lý", "km": 56, "x": 190, "y": 210, "platforms": 2},
        {"id": "ND", "name": "Nam Định", "km": 87, "x": 308, "y": 278, "platforms": 2},
        {"id": "NB", "name": "Ninh Bình", "km": 115, "x": 426, "y": 210, "platforms": 2},
        {"id": "BS", "name": "Bỉm Sơn", "km": 141, "x": 544, "y": 278, "platforms": 2},
        {"id": "TH", "name": "Thanh Hóa", "km": 175, "x": 662, "y": 210, "platforms": 2},
        {"id": "MK", "name": "Minh Khôi", "km": 197, "x": 780, "y": 278, "platforms": 2},
        {"id": "CS", "name": "Chợ Sy", "km": 279, "x": 898, "y": 210, "platforms": 2},
        {"id": "VI", "name": "Vinh", "km": 319, "x": 1016, "y": 278, "platforms": 3},
        {"id": "BX", "name": "Nút tránh Bắc · mô phỏng", "km": None, "x": 602, "y": 88, "platforms": 1, "synthetic": True},
        {"id": "BY", "name": "Nút tránh Nam · mô phỏng", "km": None, "x": 602, "y": 456, "platforms": 1, "synthetic": True},
    ],
    "segments": [
        {"id": "HN_PL", "from": "HN", "to": "PL", "length_km": 56, "run_min": 64, "headway_min": 8, "track": "single"},
        {"id": "PL_ND", "from": "PL", "to": "ND", "length_km": 31, "run_min": 36, "headway_min": 8, "track": "single"},
        {"id": "ND_NB", "from": "ND", "to": "NB", "length_km": 28, "run_min": 36, "headway_min": 8, "track": "single"},
        {"id": "NB_BS", "from": "NB", "to": "BS", "length_km": 26, "run_min": 32, "headway_min": 8, "track": "single"},
        {"id": "BS_TH", "from": "BS", "to": "TH", "length_km": 34, "run_min": 34, "headway_min": 8, "track": "single"},
        {"id": "TH_MK", "from": "TH", "to": "MK", "length_km": 22, "run_min": 26, "headway_min": 8, "track": "single"},
        {"id": "MK_CS", "from": "MK", "to": "CS", "length_km": 82, "run_min": 85, "headway_min": 8, "track": "single"},
        {"id": "CS_VI", "from": "CS", "to": "VI", "length_km": 40, "run_min": 46, "headway_min": 8, "track": "single"},
        {"id": "BS_BX", "from": "BS", "to": "BX", "length_km": 11, "run_min": 15, "headway_min": 8, "track": "single", "synthetic": True},
        {"id": "BX_BY", "from": "BX", "to": "BY", "length_km": 27, "run_min": 38, "headway_min": 8, "track": "single", "synthetic": True},
        {"id": "BY_TH", "from": "BY", "to": "TH", "length_km": 11, "run_min": 15, "headway_min": 8, "track": "single", "synthetic": True},
    ],
}

# Published service times are a fixed demo snapshot. Movement between stops is
# interpolated over the schematic sections; these are not live train positions.
SERVICES = [
    {"id": "SE7", "name": "SE7", "kind": "express", "weight": 3, "origin": "HN", "destination": "VI", "departure_min": 360, "arrival_min": 719, "source": "published"},
    {"id": "SE5", "name": "SE5", "kind": "express", "weight": 3, "origin": "HN", "destination": "VI", "departure_min": 480, "arrival_min": 829, "source": "published"},
    {"id": "SE9", "name": "SE9", "kind": "express", "weight": 3, "origin": "HN", "destination": "VI", "departure_min": 780, "arrival_min": 1142, "source": "published"},
    {"id": "SE8", "name": "SE8", "kind": "express", "weight": 3, "origin": "VI", "destination": "HN", "departure_min": 612, "arrival_min": 980, "source": "published"},
    {"id": "SE6", "name": "SE6", "kind": "express", "weight": 3, "origin": "VI", "destination": "HN", "departure_min": 755, "arrival_min": 1154, "source": "published"},
    {"id": "SE4", "name": "SE4", "kind": "express", "weight": 3, "origin": "VI", "destination": "HN", "departure_min": 1347, "arrival_min": 1716, "source": "published"},
    {"id": "NA1-D", "name": "NA1 · mô phỏng", "kind": "local", "weight": 2, "origin": "HN", "destination": "VI", "departure_min": 625, "arrival_min": 1045, "source": "synthetic"},
    {"id": "F01-D", "name": "F01 · mô phỏng", "kind": "freight", "weight": 1, "origin": "VI", "destination": "HN", "departure_min": 626, "arrival_min": 1166, "source": "synthetic"},
]

SCENARIOS = {
    "fault-ahead": {
        "name": "Sự cố phía trước · có đường tránh mô phỏng",
        "sim_time_min": 630,
        "bypass_enabled": True,
        "description": "SE5 đang chạy về phía Bỉm Sơn; thử phát hiện lỗi trên đoạn Bỉm Sơn–Thanh Hóa.",
    },
    "no-bypass": {
        "name": "Sự cố · không có đường tránh",
        "sim_time_min": 630,
        "bypass_enabled": False,
        "description": "Đóng đoạn chính và buộc tàu chờ tại ga an toàn.",
    },
    "occupied-section": {
        "name": "Sự cố trên đoạn đang có tàu",
        "sim_time_min": 530,
        "bypass_enabled": True,
        "description": "SE7 đang chiếm đoạn Bỉm Sơn–Thanh Hóa khi sự cố xuất hiện.",
    },
    "single-track-meet": {
        "name": "Hai chiều trên đoạn đơn",
        "sim_time_min": 630,
        "bypass_enabled": True,
        "description": "Điều chỉnh lịch để tránh hai tàu chiếm cùng đoạn đơn ngược chiều.",
    },
}

MONITORED_SECTION_ID = "BS_TH"
DATA_SOURCE = "Bảng giờ tàu ĐSVN, chụp ngày 13/12/2026; giờ dịch vụ công khai dùng làm mốc demo."
