"""Local HTTP and SQLite backend for the Railway IoT V1 dashboard."""
import csv
import io
import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parent.parent
DB = Path(os.getenv("RAILWAY_DB", str(ROOT / "backend" / "data" / "railway.db")))
URL = os.getenv("ESP_URL", "http://192.168.4.1/api/data").strip()
ESP_ENABLED = URL.lower() not in {"", "off", "disabled", "none", "false", "0", "simulation"}
DIST = ROOT / "web" / "dist"
STATES = {
    "NORMAL", "ABNORMAL", "NO_VIBRATION", "WARMING_UP", "SENSOR_ERROR",
    "CLIPPED", "SUSPECT", "UNCERTAIN",
}
SENSORS = (("sensor1_ok", "S1 (0x68)"), ("sensor2_ok", "S2 (0x69)"))
LOCK = threading.RLock()
latest = None
seen = 0.0
effective = "OFFLINE"
missed = 0
opener = build_opener(ProxyHandler({}))


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


@contextmanager
def connect():
    connection = sqlite3.connect(DB, timeout=5)
    connection.row_factory = sqlite3.Row
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def init():
    DB.parent.mkdir(parents=True, exist_ok=True)
    with connect() as connection:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.executescript(
            """CREATE TABLE IF NOT EXISTS measurements(
                   id INTEGER PRIMARY KEY,
                   boot TEXT,
                   seq INTEGER,
                   time TEXT,
                   payload TEXT,
                   UNIQUE(boot, seq)
               );
               CREATE TABLE IF NOT EXISTS events(
                   id INTEGER PRIMARY KEY,
                   time TEXT,
                   status TEXT,
                   detail TEXT
               );"""
        )


def transition(status, detail=""):
    global effective
    if effective != status or detail:
        with connect() as connection:
            connection.execute(
                "INSERT INTO events(time,status,detail) VALUES(?,?,?)",
                (stamp(), status, detail),
            )
        effective = status


def sensor_detail(sample, previous):
    failed = []
    recovered = []
    for key, label in SENSORS:
        healthy = sample[key]
        was_healthy = previous.get(key) if previous else None
        if healthy is False and was_healthy is not False:
            failed.append(label)
        elif healthy is True and was_healthy is False:
            recovered.append(label)

    parts = []
    if failed:
        parts.append("ESP báo lỗi cảm biến: " + ", ".join(failed) + ".")
    if recovered:
        parts.append("ESP báo cảm biến đã hồi phục: " + ", ".join(recovered) + ".")
    return " ".join(parts)


def ingest(payload):
    global latest, seen, missed
    if payload.get("status") not in STATES:
        return False
    if type(payload.get("sequence")) is not int or payload["sequence"] < 1 or not payload.get("boot_id"):
        return False
    required = ("a1", "a2", "ratio", "filtered_ratio", "threshold", "min_a1", "sensor1_ok", "sensor2_ok")
    if any(key not in payload for key in required):
        return False
    if any(type(payload.get(key)) is not bool for key, _ in SENSORS):
        return False

    with LOCK:
        if latest and payload["boot_id"] == latest["boot_id"]:
            if payload["sequence"] <= latest["sequence"]:
                return False
            missed += max(0, payload["sequence"] - latest["sequence"] - 1)

        previous = latest
        sample = dict(payload)
        # A failed sensor invalidates the joint measurement even if the ESP
        # payload contains a conflicting vibration classification.
        if any(sample[key] is False for key, _ in SENSORS):
            sample["status"] = "SENSOR_ERROR"

        received_at = stamp()
        with connect() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO measurements(boot,seq,time,payload) VALUES(?,?,?,?)",
                (sample["boot_id"], sample["sequence"], received_at, json.dumps(sample, allow_nan=False)),
            )
        latest = {**sample, "received_at": received_at}
        seen = time.monotonic()

        detail = sensor_detail(sample, previous)
        if "alarm_active" in sample and sample["alarm_active"] != (previous or {}).get("alarm_active", False):
            detail += " Cảnh báo rung đang giữ." if sample["alarm_active"] else " Cảnh báo rung đã phục hồi."
        transition(sample["status"], detail.strip())
        return True


def snapshot():
    with LOCK:
        age = time.monotonic() - seen if latest else None
        online = age is not None and age <= 3
        # HTTP requests and the collector both read snapshots; store one event
        # when the device goes offline instead of inserting one on every poll.
        if not online and effective != "OFFLINE":
            transition("OFFLINE", "Không có mẫu mới trong 3 giây")
        return {
            "online": online,
            "status": effective if online else "OFFLINE",
            "sample": latest if online else None,
            "last_received": latest["received_at"] if latest else None,
            "missed_samples": missed,
        }


def collector():
    while True:
        try:
            with opener.open(URL, timeout=1.8) as response:
                ingest(json.load(response))
        except (OSError, ValueError, TypeError, sqlite3.Error) as error:
            print("Collector:", error, flush=True)
        snapshot()
        time.sleep(0.08)


def history(limit=120):
    with connect() as connection:
        rows = connection.execute(
            "SELECT time,payload FROM measurements ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [{**json.loads(row["payload"]), "received_at": row["time"]} for row in reversed(rows)]


def events():
    with connect() as connection:
        rows = connection.execute("SELECT * FROM events ORDER BY id DESC LIMIT 100").fetchall()
    return [dict(row) for row in rows]


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(DIST), **kwargs)

    def send_bytes(self, body, content_type, filename=None):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(body)

    def data(self, value):
        body = json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
        self.send_bytes(body, "application/json; charset=utf-8")

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/api/current":
            return self.data(snapshot())
        if path == "/api/history":
            return self.data(history())
        if path == "/api/events":
            return self.data(events())
        if path == "/api/export.csv":
            fields = [
                "received_at", "boot_id", "sequence", "a1", "a2", "ratio", "filtered_ratio",
                "status", "sensor1_ok", "sensor2_ok", "window_ms", "overruns", "threshold", "min_a1",
                "firmware_version", "algorithm_version", "uptime_ms", "sampling_rate_hz",
                "actual_sampling_rate_hz", "window_size", "hop_size", "overlap_percent", "sample_count",
                "raw_ratio", "signal_quality", "min_a2", "exit_threshold", "abnormal_duration_ms",
                "recovery_duration_ms", "alarm_active", "processing_time_us", "missed_samples_total",
                "i2c_errors_s1", "i2c_errors_s2", "raw_dropped", "free_heap",
            ]
            output = io.StringIO()
            writer = csv.DictWriter(output, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            with connect() as connection:
                rows = connection.execute("SELECT time,payload FROM measurements ORDER BY id").fetchall()
            for row in rows:
                writer.writerow({**json.loads(row["payload"]), "received_at": row["time"]})
            return self.send_bytes(output.getvalue().encode("utf-8-sig"), "text/csv; charset=utf-8", "railway.csv")

        if path.startswith("/api/"):
            return self.send_error(404)
        if path in ("/", "/technical", "/safety", "/v1", "/v1/"):
            self.path = "/index.html"
        return super().do_GET()

    def do_POST(self):
        if urlsplit(self.path).path.startswith("/api/"):
            return self.send_error(404)
        return self.send_error(501)


if __name__ == "__main__":
    init()
    if ESP_ENABLED:
        threading.Thread(target=collector, daemon=True).start()
    host = os.getenv("RAILWAY_HOST", "127.0.0.1")
    port = int(os.getenv("RAILWAY_PORT", "8000"))
    sensor_source = URL if ESP_ENABLED else "disabled · V1 demo without sensors"
    print(f"Backend: http://{host}:{port} | ESP: {sensor_source}", flush=True)
    ThreadingHTTPServer((host, port), Handler).serve_forever()
