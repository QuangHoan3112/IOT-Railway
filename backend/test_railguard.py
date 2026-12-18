import json
import threading
import time
import unittest
import uuid
import struct
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError

import server
from railguard_service import decode_wave


def frame(seq,state="NORMAL",boot="v2-test",valid=True):
    return {"node_id":"J-001","boot_id":boot,"seq":seq,"uptime_ms":seq*1280,
            "measurement_state":state,"feature_schema":"rg-v2-256-1","firmware":"RailGuard V2",
            "quality":{"valid":valid,"sensor1_ok":True,"sensor2_ok":True,"sample_rate_hz":200},
            "metrics":{"rms1":1.5,"rms2":1.2,"ratio":.8,"ewma":.8,"health_index":95},
            "reason_codes":["EWMA_DRIFT"] if state=="WARNING" else [],
            "calibration":{"id":"base-1","valid":True},"model":{"id":"UNAVAILABLE","state":"UNAVAILABLE","available":False}}


class RailGuardTest(unittest.TestCase):
    def setUp(self):
        server.DB=Path(__file__).with_name(f".rg-test-{uuid.uuid4().hex}.db")
        server.latest=None;server.effective="OFFLINE";server.seen=0;server.missed=0
        server.init()
        self.rg=server.railguard

    def tearDown(self):
        for suffix in ("","-wal","-shm"):Path(str(server.DB)+suffix).unlink(missing_ok=True)

    def test_workflow_and_live_measurement_independence(self):
        self.assertTrue(self.rg.ingest(frame(1,"WARNING")))
        self.assertFalse(self.rg.ingest(frame(1,"WARNING")))
        self.rg.ingest(frame(2,"CRITICAL"))
        event=self.rg.events()[0];eid=event["id"]
        self.assertEqual(len(self.rg.events()),1)
        self.assertEqual(event["level"],"CRITICAL")
        self.rg.action(eid,"ack",{"actor":"Tech"})
        self.rg.action(eid,"ack",{"actor":"Tech"})
        self.assertEqual(len(self.rg.events()[0]["actions"]),1)
        self.assertEqual(self.rg.status()["measurement_state"],"CRITICAL")
        self.rg.action(eid,"maintenance",{"actor":"Tech","state":"IN_PROGRESS"})
        self.rg.action(eid,"maintenance",{"actor":"Tech","state":"IN_PROGRESS","outcome":"FAIL","note":"Needs repair"})
        self.assertEqual(self.rg.events()[0]["state"],"IN_PROGRESS")
        self.rg.action(eid,"maintenance",{"actor":"Tech","state":"AWAITING_VERIFICATION","outcome":"PASS","note":"Reinstalled"})
        close={"actor":"Tech","state":"CLOSED","confirmed":True,"note":"Verified measurement"}
        with self.assertRaises(ValueError):self.rg.action(eid,"maintenance",close)
        time.sleep(.01)
        self.rg.ingest(frame(3))
        self.rg.action(eid,"maintenance",close)
        self.assertEqual(self.rg.events()[0]["state"],"CLOSED")
        self.assertEqual(self.rg.status()["measurement_state"],"NORMAL")
        self.rg.init()
        self.assertEqual(self.rg.events()[0]["state"],"CLOSED")
        self.assertEqual(self.rg.status()["transport_state"],"OFFLINE")

    def test_quality_stale_and_export(self):
        self.rg.ingest(frame(1))
        self.rg.seen=time.monotonic()-4
        stale=self.rg.status()
        self.assertEqual(stale["transport_state"],"STALE")
        self.assertEqual(stale["measurement_state"],"UNKNOWN")
        self.assertFalse(stale["quality"]["valid"])
        self.assertEqual(len(self.rg.events()),1)
        self.rg.status()
        self.assertEqual(len(self.rg.events()),1)
        bad=frame(2);bad["quality"]["sensor2_ok"]=False
        self.rg.ingest(bad)
        self.assertEqual(self.rg.status()["measurement_state"],"SENSOR_ERROR")
        self.assertIn("SENSOR_ERROR",self.rg.export("telemetry").decode("utf-8-sig"))
        self.assertIn("STALE",self.rg.export("events").decode("utf-8-sig"))

    def test_unavailable_model_baseline_and_api(self):
        self.assertEqual(self.rg.status()["transport_state"],"OFFLINE")
        bad=frame(1);bad["calibration"]["valid"]=False
        self.rg.ingest(bad)
        self.assertEqual(self.rg.status()["measurement_state"],"UNKNOWN")
        http=server.ThreadingHTTPServer(("127.0.0.1",0),server.Handler)
        thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start()
        try:
            base=f"http://127.0.0.1:{http.server_port}"
            for path in ("status","history","events","spectrum","window","calibration/status"):
                with urlopen(base+"/api/v2/"+path) as res:json.load(res)
            with urlopen(base+"/api/v2/export.csv") as res:self.assertIn(b"feature_schema",res.read())
            with urlopen(base+"/v1") as res:self.assertEqual(res.status,200)
            with self.assertRaises(HTTPError):
                urlopen(Request(base+"/api/v2/calibration/start",data=b'{"confirmed":false}',headers={"Content-Type":"application/json"}))
        finally:
            http.shutdown();http.server_close();thread.join()

    def test_edge_replay_deduplicates(self):
        packet={"boot_id":"v2-test","events":[{"id":1,"seq":1,"uptime_ms":1280,
                "state":"WARNING","reason":"EWMA_DRIFT","ratio":.5,"baseline_generation":1},
                {"id":2,"seq":2,"uptime_ms":2560,"state":"NORMAL","reason":"","ratio":.9,"baseline_generation":1}]}
        self.rg.ingest(frame(2),packet)
        self.assertEqual(len(self.rg.events()),1)
        self.assertIsNotNone(self.rg.events()[0]["end"])
        self.rg.ingest(frame(3),packet)
        self.assertEqual(len(self.rg.events()),1)

    def test_binary_waveform(self):
        payload=struct.pack("<If",7,199.8)+struct.pack("<6h",8192,0,0,-8192,0,0)*256
        value=decode_wave(payload)
        self.assertEqual(value["seq"],7)
        self.assertEqual(len(value["samples"]),256)
        self.assertAlmostEqual(value["samples"][0][0],9.80665)
        self.assertAlmostEqual(value["samples"][0][3],-9.80665)
        with self.assertRaises(ValueError):decode_wave(payload[:-1])


if __name__=="__main__":unittest.main()
