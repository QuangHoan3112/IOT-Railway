import json
import threading
import unittest
import uuid
from pathlib import Path
from urllib.request import Request, urlopen

import server
from dispatch_engine import DispatchEngine


class DispatchEngineTest(unittest.TestCase):
    def setUp(self):
        self.engine = DispatchEngine()

    def plan_for(self, proposal, train_id):
        return next(plan for plan in proposal["plans"] if plan["train_id"] == train_id)

    def test_fault_ahead_reroutes_train_without_using_closed_section(self):
        self.engine.reset("fault-ahead")
        incident = self.engine.inject_incident("BS_TH", duration_min=None)
        proposal = self.engine.proposals[-1]
        plan = self.plan_for(proposal, "SE5")

        self.assertEqual(incident["status"], "active")
        self.assertEqual(plan["action"], "reroute")
        self.assertIn("BS_BX", plan["segment_ids"])
        self.assertNotIn("BS_TH", plan["segment_ids"])

        self.engine.decide_proposal(proposal["id"], "apply")
        train = next(item for item in self.engine.state()["trains"] if item["id"] == "SE5")
        self.assertIn("BS_BX", train["segment_ids"])
        self.assertNotEqual(train["plan_state"], "held")

    def test_fault_in_occupied_section_freezes_train_until_clearance(self):
        self.engine.reset("occupied-section")
        before = next(item for item in self.engine.state()["trains"] if item["id"] == "SE7")
        self.assertEqual(before["segment_id"], "BS_TH")
        progress = before["progress"]

        self.engine.inject_incident("BS_TH", duration_min=None)
        proposal = self.engine.proposals[-1]
        self.assertEqual(self.plan_for(proposal, "SE7")["action"], "hold_current_section")
        self.engine.decide_proposal(proposal["id"], "apply")

        self.engine.sim_time += 8
        held = next(item for item in self.engine.state()["trains"] if item["id"] == "SE7")
        self.assertEqual(held["state"], "emergency_hold")
        self.assertEqual(held["segment_id"], "BS_TH")
        self.assertAlmostEqual(held["progress"], progress, places=3)

    def test_no_bypass_holds_at_station_and_replans_after_manual_clear(self):
        self.engine.reset("no-bypass")
        incident = self.engine.inject_incident("BS_TH", duration_min=None)
        proposal = self.engine.proposals[-1]
        plan = self.plan_for(proposal, "SE5")
        self.assertEqual(plan["action"], "hold_at_station")
        self.engine.decide_proposal(proposal["id"], "apply")

        train = self.engine.trains["SE5"]
        self.engine.sim_time = train["edges"][-1]["end_min"]
        held = next(item for item in self.engine.state()["trains"] if item["id"] == "SE5")
        self.assertEqual(held["state"], "held")
        self.assertEqual(held["station_id"], "BS")

        self.engine.resolve_incident(incident["id"])
        resumed = next(item for item in self.engine.state()["trains"] if item["id"] == "SE5")
        self.assertEqual(resumed["plan_state"], "planned")
        self.assertEqual(resumed["station_ids"][-1], "VI")

    def test_single_track_reservation_enforces_headway(self):
        self.engine.reset("no-bypass")
        reservations = {"BS_TH": [{"start": 630, "end": 700, "train_id": "OTHER", "direction": -1}]}
        path = self.engine._time_path("BS", "TH", 630, 1, reservations, {})
        self.assertIsNotNone(path)
        self.assertGreaterEqual(path["edges"][0]["start_min"], 708)

    def test_speed_restriction_slows_section_without_marking_it_closed(self):
        self.engine.reset("fault-ahead")
        incident = self.engine.inject_incident("BS_TH", "speed_restriction", "manual", None)
        state = self.engine.state()
        section = next(item for item in state["network"]["segments"] if item["id"] == "BS_TH")
        self.assertEqual(incident["type"], "speed_restriction")
        self.assertEqual(section["status"], "slow")
        path = self.engine._time_path("BS", "TH", 630, 1, {}, {})
        self.assertEqual(path["edges"][0]["segment_id"], "BS_TH")
        self.assertEqual(path["arrival_min"], 698)

    def test_sensor_incident_requires_five_normal_samples_to_clear(self):
        self.engine.reset("fault-ahead")
        self.engine.update_sensor({"online": True, "status": "ABNORMAL", "sample": {"status": "ABNORMAL", "sequence": 1}})
        incident = next(item for item in self.engine.incidents if item["source"] == "esp")
        for sequence in range(2, 6):
            self.engine.update_sensor({"online": True, "status": "NORMAL", "sample": {"status": "NORMAL", "sequence": sequence}})
        with self.assertRaisesRegex(ValueError, "5 mẫu NORMAL"):
            self.engine.resolve_incident(incident["id"])
        self.engine.update_sensor({"online": True, "status": "NORMAL", "sample": {"status": "NORMAL", "sequence": 6}})
        self.engine.resolve_incident(incident["id"])
        self.assertEqual(self.engine.incidents[0]["status"], "cleared")

    def test_dispatch_http_endpoints(self):
        server.dispatch_engine.reset("fault-ahead")
        server.DB = Path(__file__).with_name(f".dispatch-test-{uuid.uuid4().hex}.db")
        server.latest = None
        server.seen = 0
        server.effective = "OFFLINE"
        server.missed = 0
        server.init()
        http = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        thread = threading.Thread(target=http.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{http.server_port}"
            current = json.load(urlopen(base + "/api/dispatch/state"))
            self.assertEqual(current["scenario"]["id"], "fault-ahead")
            self.assertEqual(len(current["network"]["stations"]), 11)

            request = Request(
                base + "/api/dispatch/incidents",
                data=json.dumps({"section_id": "BS_TH", "duration_min": None}).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            created = json.load(urlopen(request))
            self.assertEqual(created["incident"]["section_id"], "BS_TH")
            self.assertTrue(created["state"]["proposals"])
        finally:
            http.shutdown()
            http.server_close()
            thread.join()
            for suffix in ("", "-wal", "-shm"):
                Path(str(server.DB) + suffix).unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
