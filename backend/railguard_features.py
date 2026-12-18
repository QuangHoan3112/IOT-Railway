"""Reference feature extraction for the versioned embedded feature schema."""
import csv
import json
from collections import deque
from pathlib import Path

import numpy as np

SCHEMA = "rg-v2-256-1"
N = 256
EPS = 1e-6
MIN_A1 = .30
AXES = ["ax1", "ay1", "az1", "ax2", "ay2", "az2"]
NAMES = ["rms1", "rms2", "ratio", "peak1", "peak2", "crest1", "crest2",
         "dominant_hz_s1", "dominant_hz_s2",
         "band1_s1", "band1_s2", "band1_ratio", "band2_s1", "band2_s2", "band2_ratio",
         "band3_s1", "band3_s2"]
# The existing accelerometer DLPF is 41 Hz. Third-band values are exploratory only.
ML_TIME = NAMES[:7]
ML_FFT = NAMES[:11] + NAMES[12:14]
BANDS = [(5, 20), (20, 45), (45, 80)]
MANIFEST = {"feature_schema_version": SCHEMA, "window": N, "hop": N, "fs_target_hz": 200,
            "acceleration_unit": "m/s²", "frequency_unit": "Hz", "power_unit": "(m/s²)²/Hz",
            "eps": EPS, "min_a1": MIN_A1, "hann": "symmetric", "dc": "per-axis mean",
            "bands_hz": BANDS, "features": NAMES, "ml_time": ML_TIME, "ml_fft": ML_FFT,
            "band3_experimental": True, "sensor_dlpf_hz": 41,
            "quality": {"min_fs_hz":180,"max_fs_hz":220,"min_interval_us":3500,"max_interval_us":6500},
            "ewma": {"alpha":.2,"calibration_windows":60,"mad_floor":.02,"warning_deviation":3,
                     "recovery_deviation":2,"health_deviation":6,"warning_windows":3,"recovery_windows":4,
                     "provisional":True}}


def extract(samples, timestamps, sequences=None, valid=None):
    a = np.asarray(samples, dtype=float)
    t = np.asarray(timestamps, dtype=np.int64)
    if a.shape != (N, 6) or t.shape != (N,):
        raise ValueError("Expected 256 paired three-axis samples")
    dt = np.diff(t)
    if (not np.isfinite(a).all() or (valid is not None and not all(valid)) or
            (sequences is not None and not np.all(np.diff(sequences) == 1)) or
            not np.all((dt >= 3500) & (dt <= 6500))):
        return None
    fs = 1e6 * (N - 1) / (t[-1] - t[0])
    if not 180 <= fs <= 220:
        return None
    centered = a - a.mean(axis=0)
    vectors = centered.reshape(N, 2, 3)
    norm = np.linalg.norm(vectors, axis=2)
    rms = np.sqrt(np.mean(norm ** 2, axis=0))
    if rms[0] < MIN_A1:
        return None
    peak = norm.max(axis=0)
    hann = np.hanning(N)
    fft = np.fft.rfft(centered * hann[:, None], axis=0)
    power = (abs(fft) ** 2 / (fs * np.sum(hann ** 2))).reshape(-1, 2, 3).sum(axis=2)
    power[1:-1] *= 2
    power[0] = 0
    freq = np.fft.rfftfreq(N, 1/fs)
    energy = []
    for i, (lo, hi) in enumerate(BANDS):
        mask = (freq >= lo) & ((freq <= hi) if i == 2 else (freq < hi))
        energy.append(power[mask].sum(axis=0) * fs / N)
    ratio = lambda x, y: float(x / y) if y > EPS else None
    features = [*rms, rms[1]/(rms[0]+EPS), *peak,
                ratio(peak[0],rms[0]), ratio(peak[1],rms[1]),
                *(freq[1 + power[1:, s].argmax()] if rms[s] > EPS else None for s in range(2)),
                *energy[0], ratio(energy[0][1],energy[0][0]),
                *energy[1], ratio(energy[1][1],energy[1][0]), *energy[2]]
    return {"features": dict(zip(NAMES, [None if v is None else float(v) for v in features])),
            "fs": float(fs), "frequency_hz": freq.tolist(), "power_s1": power[:,0].tolist(),
            "power_s2": power[:,1].tolist()}


def windows(paths):
    """Yield complete, independent, nonoverlapping labelled windows."""
    seen = set()
    for path in paths:
        block, legacy = [], []
        ratios = deque(maxlen=5)
        v1_state = "WARMING_UP"
        v1_ratio = None
        previous = None
        with Path(path).open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                key = (row["session_id"], row["setup_id"], row["label"], row["motor_setting"])
                if key != previous:
                    if key in seen:
                        raise ValueError(f"Session repeated: {key[0]}")
                    seen.add(key)
                    block = []
                    legacy = []
                    ratios.clear()
                    v1_state = "WARMING_UP"
                    v1_ratio = None
                    previous = key
                legacy.append(row)
                if len(legacy)==100:
                    raw=np.array([[float(r[k]) for k in AXES] for r in legacy])
                    dt=np.diff([int(r["t_us"]) for r in legacy])
                    valid_legacy=(all(r["valid"].lower() in {"1","true"} for r in legacy) and
                                  np.all(np.diff([int(r["seq"]) for r in legacy])==1) and
                                  np.all((dt>=3500)&(dt<=6500)))
                    rms=np.sqrt(np.mean((raw-raw.mean(axis=0)).reshape(100,2,3)**2,axis=0).sum(axis=1))
                    v1_ratio=None
                    if not valid_legacy or rms[0]<MIN_A1:
                        ratios.clear();v1_state="UNKNOWN"
                    else:
                        ratios.append(rms[1]/(rms[0]+EPS))
                        if len(ratios)==5:
                            v1_ratio=float(np.median(ratios))
                            v1_state="ABNORMAL" if v1_ratio<.45 else "NORMAL"
                        else:v1_state="WARMING_UP"
                    legacy=[]
                block.append(row)
                if len(block) != N:
                    continue
                value = extract([[float(r[k]) for k in AXES] for r in block],
                                [int(r["t_us"]) for r in block], [int(r["seq"]) for r in block],
                                [r["valid"].lower() in {"1", "true"} for r in block])
                yield dict(session_id=key[0], setup_id=key[1], label=key[2], motor_setting=key[3],
                           window_start_us=int(block[0]["t_us"]), window_end_us=int(block[-1]["t_us"]), valid=bool(value),
                           v1_state=v1_state,v1_ratio=v1_ratio,
                           **(value["features"] if value else dict.fromkeys(NAMES)))
                block = []


def write_manifest(path):
    Path(path).write_text(json.dumps(MANIFEST, indent=2, ensure_ascii=False), encoding="utf-8")
