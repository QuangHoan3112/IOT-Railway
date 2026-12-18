import shutil
import subprocess
import uuid
import unittest
from pathlib import Path
import numpy as np
from railguard_features import extract, NAMES


class FeatureTest(unittest.TestCase):
    def test_sine_and_invalid(self):
        t = np.arange(256) * 5000
        x = np.sin(2 * np.pi * 25 * t / 1e6)
        a = np.column_stack([x, x*0, x*0, x*.5, x*0, x*0])
        result = extract(a, t)
        self.assertAlmostEqual(result["features"]["dominant_hz_s1"],25)
        self.assertAlmostEqual(result["features"]["ratio"],.5,places=5)
        self.assertIsNone(extract(a, t, np.arange(256)*2))
        self.assertIsNone(extract(a*.01,t))

    @unittest.skipUnless(shutil.which("g++"), "native C++ compiler required")
    def test_ten_golden_windows(self):
        exe = Path(__file__).with_name("data") / f"parity-{uuid.uuid4().hex}.exe"
        exe.parent.mkdir(exist_ok=True)
        try:
            subprocess.run(["g++","-std=c++11","-O2",str(Path(__file__).with_name("feature_parity.cpp")),"-o",str(exe)],check=True)
            lines = subprocess.check_output([str(exe)],text=True).splitlines()
        finally:
            exe.unlink(missing_ok=True)
        for j in range(10):
            offset = j * 259
            raw = np.array([list(map(int,x.split())) for x in lines[offset:offset+256]])*9.80665/8192
            value = extract(raw, np.arange(256)*5000)
            expected = [float("nan") if value["features"][n] is None else value["features"][n] for n in NAMES]
            actual = list(map(float,lines[offset+256].split()))
            np.testing.assert_allclose(actual, expected, rtol=2e-3, atol=2e-5)
            for s in range(2):
                np.testing.assert_allclose(list(map(float,lines[offset+257+s].split())),
                                           value[f"power_s{s+1}"],rtol=2e-3,atol=2e-5)


if __name__ == "__main__":
    unittest.main()
