import csv
import json
import time
import urllib.request
import urllib.error

ESP_IP = "192.168.4.1"
CSV_FILE = "baseline_data.csv"

FEATURE_SCHEMA = "rg-v3-256-1"

FEATURES = [
    "rms1",
    "rms2",
    "ratio",
    "peak1",
    "peak2",
    "crest1",
    "crest2",
    "dominant_hz_s1",
    "dominant_hz_s2",
    "band1_s1",
    "band1_s2",
    "band1_ratio",
    "band2_s1",
    "band2_s2",
    "band2_ratio",
    "band3_s1",
    "band3_s2",
    "band1_frac_s1",
    "band2_frac_s1",
    "band3_frac_s1",
    "band1_frac_s2",
    "band2_frac_s2",
    "band3_frac_s2",
]

COLUMNS = ["seq", "valid", "fs"] + FEATURES


def post(path, body):
    data = body.encode("utf-8")

    req = urllib.request.Request(
        f"http://{ESP_IP}{path}",
        data=data,
        headers={"Content-Type": "text/plain"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            result = response.read().decode("utf-8")
            return json.loads(result)

    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {e.code}: {detail}")

    except Exception as e:
        raise RuntimeError(f"Connection error: {e}")


def load_rows():
    rows = []

    with open(CSV_FILE, "r", newline="", encoding="utf-8-sig") as file:
        reader = csv.DictReader(file)

        if reader.fieldnames is None:
            raise ValueError("CSV không có header")

        reader.fieldnames = [name.strip() for name in reader.fieldnames]

        missing = [name for name in COLUMNS if name not in reader.fieldnames]

        if missing:
            raise ValueError(f"CSV thiếu các cột: {missing}")

        for row in reader:
            if not row.get("valid"):
                continue

            if int(float(row["valid"])) != 1:
                continue

            values = []

            for name in COLUMNS:
                value = row[name].strip()

                if not value:
                    raise ValueError(
                        f"Thiếu dữ liệu cột {name}, seq={row['seq']}"
                    )

                number = float(value)

                if not number == number or abs(number) == float("inf"):
                    raise ValueError(
                        f"Dữ liệu không hợp lệ: {name}, seq={row['seq']}"
                    )

                values.append(value)

            fs = float(row["fs"])

            if not 180 <= fs <= 220:
                raise ValueError(
                    f"fs ngoài giới hạn tại seq={row['seq']}: {fs}"
                )

            rows.append(",".join(values))

    if len(rows) != 30:
        raise ValueError(
            f"Cần đúng 30 dòng valid=1, hiện có {len(rows)} dòng"
        )

    return rows


def main():
    print("Reading baseline_data.csv...")
    rows = load_rows()

    print(f"Found {len(rows)} valid rows.")

    print("Starting CSV import...")
    result = post("/api/v2/csv/start", FEATURE_SCHEMA)
    print(result)

    for index, row in enumerate(rows, start=1):
        result = post("/api/v2/csv/row", row)

        if not result.get("accepted"):
            raise RuntimeError(f"ESP từ chối dòng {index}: {result}")

        print(f"Uploaded {index}/30")
        time.sleep(0.05)

    print("Committing baseline...")
    result = post("/api/v2/csv/commit", "COMMIT")

    print("\nESP8266 response:")
    print(json.dumps(result, indent=2, ensure_ascii=False))

    if result.get("valid") is True:
        print("\nSUCCESS: Baseline đã được lưu và xác minh.")
    else:
        print("\nERROR: Baseline chưa được xác nhận hợp lệ.")


if __name__ == "__main__":
    main()