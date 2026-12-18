"""Capture labelled physical sessions from RailGuard V2 USB binary frames."""
import argparse
import binascii
import csv
import struct
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

FRAME = struct.Struct("<HIIQ6hBH")
MAGIC = b"RG"
SCALE = 9.80665 / 8192
FIELDS = ["session_id", "setup_id", "label", "motor_setting", "seq", "t_us",
          "ax1", "ay1", "az1", "ax2", "ay2", "az2", "valid", "boot_id",
          "flags", "sensor_mounting", "captured_at"]
LABELS = ("NORMAL", "LOOSE", "SEVERELY_LOOSE", "DISCONNECTED", "MOTOR_OFF", "NOISE", "SENSOR_ERROR")


def frames(buffer):
    """Consume complete CRC-valid packets, resynchronizing after boot text or corruption."""
    while True:
        start = buffer.find(MAGIC)
        if start < 0:
            buffer[:] = buffer[-1:]
            return
        del buffer[:start]
        if len(buffer) < FRAME.size:
            return
        packet = bytes(buffer[:FRAME.size])
        if binascii.crc_hqx(packet[:-2], 0xffff) != int.from_bytes(packet[-2:], "little"):
            del buffer[0]
            continue
        del buffer[:FRAME.size]
        _, boot, seq, stamp, *values, flags, _ = FRAME.unpack(packet)
        yield boot, seq, stamp, values, flags


def capture(args):
    import serial
    path = Path(args.output)
    path.parent.mkdir(parents=True, exist_ok=True)
    if args.seconds<=0 or path.exists():
        raise ValueError("Duration must be positive and output must be a new file.")
    partial=path.with_suffix(path.suffix+".partial")
    session = uuid.uuid4().hex
    stamp = datetime.now(timezone.utc).isoformat()
    buffer = bytearray()
    accepted = invalid = missing = 0
    previous = boot_id = None
    first_time = None
    completed=False
    with serial.Serial(args.port, 115200, timeout=.2) as port, partial.open("x", newline="", encoding="utf-8") as out:
        writer = csv.writer(out)
        writer.writerow(FIELDS)
        deadline = time.monotonic() + args.seconds + 15
        while time.monotonic() < deadline and not completed:
            buffer.extend(port.read(port.in_waiting or 1))
            for boot, seq, t_us, raw, flags in frames(buffer):
                if boot_id is None:
                    boot_id, first_time = boot, t_us
                if boot != boot_id:
                    raise RuntimeError("Device restarted during session. Repeat this session.")
                if t_us - first_time >= args.seconds * 1e6:
                    completed=True
                    break
                if previous is not None and seq <= previous:
                    continue
                if previous is not None:
                    missing += max(0, seq - previous - 1)
                previous = seq
                valid = flags == 3
                writer.writerow([session, args.setup, args.label, args.motor, seq, t_us,
                                 *(round(v * SCALE, 8) for v in raw), int(valid),
                                 f"{boot:08x}", flags, args.mounting, stamp])
                accepted += 1
                invalid += not valid
    if not completed:
        raise RuntimeError(f"Capture incomplete: {accepted} samples. Repeat this session.")
    partial.rename(path)
    print(f"Session {session}: rows={accepted}, invalid={invalid}, missing={missing}, file={path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--setup", required=True)
    parser.add_argument("--label", required=True, choices=LABELS)
    parser.add_argument("--motor", required=True)
    parser.add_argument("--mounting", required=True)
    parser.add_argument("--seconds", type=float, default=30)
    capture(parser.parse_args())
