
import csv
import json
import time
import urllib.request

URL = "http://192.168.4.1/api/v2/frame"
OUTPUT = "baseline_data.csv"
TARGET = 30

FEATURES = [
    "rms1", "rms2", "ratio",
    "peak1", "peak2", "crest1", "crest2",
    "dominant_hz_s1", "dominant_hz_s2",
    "band1_s1", "band1_s2", "band1_ratio",
    "band2_s1", "band2_s2", "band2_ratio",
    "band3_s1", "band3_s2",
    "band1_frac_s1", "band2_frac_s1", "band3_frac_s1",
    "band1_frac_s2", "band2_frac_s2", "band3_frac_s2"
]

FIELDS = ["seq", "valid", "fs"] + FEATURES

rows = []
last_seq = None

print("Bat dau thu thap. Nhan Ctrl+C de dung.")

try:
    while len(rows) < TARGET:
        try:
            req = urllib.request.Request(
                URL,
                headers={"Cache-Control": "no-cache"}
            )

            with urllib.request.urlopen(req, timeout=3) as response:
                data = json.loads(response.read().decode("utf-8"))

            seq = data.get("seq")
            quality = data.get("quality", {})
            metrics = data.get("metrics", {})

            if seq is None or seq == last_seq:
                time.sleep(0.1)
                continue

            last_seq = seq

            valid = quality.get("valid", False)
            fs = quality.get("sample_rate_hz")

            if not valid or fs is None:
                print("Bo qua cua so khong hop le:", seq)
                continue

            row = {
                "seq": seq,
                "valid": 1,
                "fs": fs
            }

            for name in FEATURES:
                value = metrics.get(name)
                if value is None:
                    raise ValueError("Thieu feature: " + name)
                row[name] = value

            rows.append(row)
            print(f"Da thu {len(rows)}/{TARGET} cua so, seq={seq}")

        except Exception as e:
            print("Loi:", e)
            time.sleep(0.5)

except KeyboardInterrupt:
    print("Da dung thu thap.")

if rows:
    with open(OUTPUT, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)

    print("Da luu:", OUTPUT)
    print("So cua so hop le:", len(rows))
else:
    print("Khong co du lieu de luu.")
