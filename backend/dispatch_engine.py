"""Local, simulation-only railway dispatch engine.

The model is deliberately small and explainable. It never sends control
commands to trains, signals, switches, or interlocking equipment.
"""
from copy import deepcopy
import heapq
import threading
import time

from dispatch_data import DATA_SOURCE, MONITORED_SECTION_ID, NETWORK, SCENARIOS, SERVICES


def clock_label(value):
    minutes = max(0, int(value))
    days, within_day = divmod(minutes, 24 * 60)
    hours, minute = divmod(within_day, 60)
    suffix = f"+{days}" if days else ""
    return f"{hours:02d}:{minute:02d}{suffix}"


def _route_distance(segment_map, segment_ids):
    return sum(segment_map[segment_id]["length_km"] for segment_id in segment_ids)


class DispatchEngine:
    SPEEDS = (1, 10, 30, 60)

    def __init__(self):
        self.lock = threading.RLock()
        self.segment_map = {item["id"]: item for item in NETWORK["segments"]}
        self.station_map = {item["id"]: item for item in NETWORK["stations"]}
        self.adjacency = {station_id: [] for station_id in self.station_map}
        for segment in NETWORK["segments"]:
            self.adjacency[segment["from"]].append((segment["to"], segment))
            self.adjacency[segment["to"]].append((segment["from"], segment))
        self._last_real = time.monotonic()
        self.reset("fault-ahead")

    def reset(self, scenario_id="fault-ahead"):
        if scenario_id not in SCENARIOS:
            raise ValueError("Kịch bản không tồn tại.")
        with self.lock:
            scenario = deepcopy(SCENARIOS[scenario_id])
            self.scenario_id = scenario_id
            self.scenario = scenario
            self.sim_time = float(scenario["sim_time_min"])
            self.running = False
            self.speed = 30
            self._last_real = time.monotonic()
            self.incidents = []
            self.proposals = []
            self.events = []
            self.next_incident = 1
            self.next_proposal = 1
            self.sensor = {
                "online": False,
                "status": "OFFLINE",
                "sequence": None,
                "normal_streak": 0,
                "clear_ready": False,
                "message": "Chưa kết nối ESP · có thể phát lỗi mô phỏng.",
            }
            self._sensor_last_sequence = None
            self._sensor_last_boot = None
            self._sensor_was_online = False
            self.trains = {}
            for service in SERVICES:
                self.trains[service["id"]] = self._make_train(service)
            self._log("scenario_reset", f"Đã nạp kịch bản: {scenario['name']}.")
            return self.state()

    def _make_train(self, service):
        route = self._static_path(service["origin"], service["destination"], self.scenario["bypass_enabled"])
        segment_ids = route["segment_ids"]
        total_run = sum(self.segment_map[item]["run_min"] for item in segment_ids) or 1
        duration = service["arrival_min"] - service["departure_min"]
        factor = duration / total_run
        edges = []
        cursor = float(service["departure_min"])
        for segment_id in segment_ids:
            segment = self.segment_map[segment_id]
            run = segment["run_min"] * factor
            from_id, to_id = self._oriented_endpoints(segment_id, route["station_ids"], len(edges))
            edges.append({
                "segment_id": segment_id,
                "from": from_id,
                "to": to_id,
                "start_min": cursor,
                "end_min": cursor + run,
            })
            cursor += run
        return {
            **deepcopy(service),
            "path": route["station_ids"],
            "edges": edges,
            "speed_factor": factor,
            "base_arrival_min": float(service["arrival_min"]),
            "plan_state": "scheduled",
            "plan_reason": "Theo lịch mẫu.",
            "hold": None,
            "hold_at": None,
        }

    def _oriented_endpoints(self, segment_id, station_ids, edge_index):
        segment = self.segment_map[segment_id]
        left = station_ids[edge_index]
        right = station_ids[edge_index + 1]
        if {left, right} != {segment["from"], segment["to"]}:
            raise ValueError("Đoạn ray không khớp với đường đi.")
        return left, right

    def _static_path(self, source, destination, bypass_enabled=True, blocked=()):
        if source not in self.station_map or destination not in self.station_map:
            raise ValueError("Ga đi hoặc ga đến không hợp lệ.")
        if source == destination:
            return {"station_ids": [source], "segment_ids": [], "distance_km": 0}
        blocked_ids = set(blocked)
        best = {source: (0.0, 0.0)}
        previous = {}
        queue = [(0.0, 0.0, source)]
        while queue:
            minutes, distance, station_id = heapq.heappop(queue)
            if best.get(station_id) != (minutes, distance):
                continue
            if station_id == destination:
                break
            for neighbor, segment in self.adjacency[station_id]:
                if segment["id"] in blocked_ids or (segment.get("synthetic") and not bypass_enabled):
                    continue
                next_score = (minutes + segment["run_min"], distance + segment["length_km"])
                if next_score < best.get(neighbor, (float("inf"), float("inf"))):
                    best[neighbor] = next_score
                    previous[neighbor] = (station_id, segment["id"])
                    heapq.heappush(queue, (*next_score, neighbor))
        if destination not in best:
            return None
        stations = [destination]
        segments = []
        cursor = destination
        while cursor != source:
            step = previous.get(cursor)
            if not step:
                return None
            cursor, segment_id = step
            stations.append(cursor)
            segments.append(segment_id)
        stations.reverse()
        segments.reverse()
        return {"station_ids": stations, "segment_ids": segments, "distance_km": best[destination][1]}

    def _advance(self):
        now = time.monotonic()
        elapsed = max(0.0, now - self._last_real)
        self._last_real = now
        if self.running:
            self.sim_time += elapsed * self.speed / 60.0

    def control(self, action, speed=None):
        with self.lock:
            self._advance()
            if speed is not None:
                if type(speed) is not int or speed not in self.SPEEDS:
                    raise ValueError("Tốc độ hỗ trợ: 1x, 10x, 30x hoặc 60x.")
                self.speed = speed
            if action == "start":
                self.running = True
            elif action == "pause":
                self.running = False
            elif action == "step":
                self.running = False
                self.sim_time += 1
            else:
                raise ValueError("Thao tác đồng hồ không hợp lệ.")
            self._last_real = time.monotonic()
            self._log("clock", f"Đồng hồ mô phỏng {action} tại {clock_label(self.sim_time)}.")
            return self.state()

    def update_sensor(self, snapshot):
        with self.lock:
            online = bool(snapshot.get("online"))
            sample = snapshot.get("sample") if online else None
            status = sample.get("status", snapshot.get("status", "OFFLINE")) if sample else "OFFLINE"
            sequence = sample.get("sequence") if sample else None
            alarm_active = bool(sample and sample.get("alarm_active") is True)
            previous_online = self._sensor_was_online
            self._sensor_was_online = online
            self.sensor.update({"online": online, "status": status, "sequence": sequence})

            boot = sample.get("boot_id") if sample else None
            is_new_sample = sequence is not None and (sequence != self._sensor_last_sequence or boot != self._sensor_last_boot)
            if is_new_sample:
                if boot != self._sensor_last_boot:
                    self.sensor["normal_streak"] = 0
                    self.sensor["clear_ready"] = False
                self._sensor_last_sequence = sequence
                self._sensor_last_boot = boot
                if status == "NORMAL" and not alarm_active:
                    self.sensor["normal_streak"] += 1
                    if self.sensor["normal_streak"] >= 5:
                        self.sensor["clear_ready"] = True
                else:
                    self.sensor["normal_streak"] = 0
                    self.sensor["clear_ready"] = False

                if sample.get("firmware_version") == "V1" and not self.sensor["clear_ready"]:
                    for incident in self.incidents:
                        if incident["source"] == "esp" and incident["status"] == "active":
                            incident["clear_ready"] = False

                if alarm_active or status in ("ABNORMAL", "SENSOR_ERROR", "CLIPPED"):
                    kind = "vibration_anomaly" if alarm_active or status == "ABNORMAL" else "sensor_quality"
                    self._create_incident(
                        MONITORED_SECTION_ID,
                        kind,
                        "esp",
                        None,
                        f"ESP báo {status}; đoạn ray được bảo vệ trong mô phỏng.",
                    )
                elif status == "NORMAL":
                    for incident in self.incidents:
                        if incident["source"] == "esp" and incident["status"] == "active":
                            incident["clear_ready"] = self.sensor["clear_ready"]

            if not online and previous_online:
                self.sensor.update({"message": "Mất dữ liệu ESP · cần kiểm tra cảm biến."})
                self._create_incident(
                    MONITORED_SECTION_ID,
                    "sensor_unavailable",
                    "esp",
                    None,
                    "Mất kết nối cảm biến sau khi đã nhận dữ liệu.",
                )
            elif online:
                self.sensor["message"] = f"ESP {status} · mẫu {sequence}."
            else:
                self.sensor["message"] = "Chưa kết nối ESP · có thể phát lỗi mô phỏng."

    def _create_incident(self, section_id, kind, source, duration_min, detail):
        if section_id not in self.segment_map:
            raise ValueError("Đoạn ray không tồn tại.")
        existing = next((item for item in self.incidents
                         if item["section_id"] == section_id and item["status"] == "active"), None)
        if existing:
            if source == "esp" and self.sensor["clear_ready"]:
                existing["clear_ready"] = True
            return existing
        incident_id = f"I{self.next_incident:03d}"
        self.next_incident += 1
        until = self.sim_time + duration_min if duration_min is not None else None
        incident = {
            "id": incident_id,
            "type": kind,
            "section_id": section_id,
            "source": source,
            "status": "active",
            "created_min": self.sim_time,
            "until_min": until,
            "clear_ready": source != "esp",
            "detail": detail,
        }
        self.incidents.append(incident)
        self._log("incident", f"{incident_id}: {detail}")
        if kind == "speed_restriction":
            self._apply_speed_restriction(section_id, float(incident.get("slow_factor", 2.0)))
        self._create_proposal(incident)
        return incident

    def _apply_speed_restriction(self, section_id, factor):
        for train in self.trains.values():
            position = self._position(train)
            if position["state"] != "moving" or position["segment_id"] != section_id:
                continue
            index = position["edge_index"]
            edge = train["edges"][index]
            old_end = edge["end_min"]
            run = max(0.001, old_end - edge["start_min"]) * factor
            edge["start_min"] = self.sim_time - position["progress"] * run
            edge["end_min"] = edge["start_min"] + run
            shift = edge["end_min"] - old_end
            for later in train["edges"][index + 1:]:
                later["start_min"] += shift
                later["end_min"] += shift

    def inject_incident(self, section_id=MONITORED_SECTION_ID, kind="section_closure", source="manual", duration_min=120):
        with self.lock:
            self._advance()
            if source not in ("manual", "esp"):
                raise ValueError("Nguồn sự cố không hợp lệ.")
            if kind not in ("section_closure", "signal_failure", "speed_restriction", "vibration_anomaly", "sensor_quality", "sensor_unavailable"):
                raise ValueError("Loại sự cố không được hỗ trợ trong demo.")
            if duration_min is not None and (type(duration_min) not in (int, float) or duration_min < 1 or duration_min > 24 * 60):
                raise ValueError("Thời lượng sự cố phải từ 1 đến 1440 phút mô phỏng.")
            return deepcopy(self._create_incident(
                section_id, kind, source, duration_min,
                ("Hạn chế tốc độ trên đoạn ray mô phỏng." if kind == "speed_restriction" else
                 "Lỗi tín hiệu · đoạn ray được khóa trong mô phỏng." if kind == "signal_failure" else
                 "Đoạn ray bị khóa bởi sự cố mô phỏng." if source == "manual" else "Sự cố nhận từ ESP."),
            ))

    def resolve_incident(self, incident_id):
        with self.lock:
            self._advance()
            incident = next((item for item in self.incidents if item["id"] == incident_id), None)
            if not incident or incident["status"] != "active":
                raise ValueError("Sự cố đang hoạt động không tồn tại.")
            if incident["source"] == "esp" and not (incident.get("clear_ready") or self.sensor.get("clear_ready")):
                raise ValueError("Cần 5 mẫu NORMAL liên tiếp trước khi xác nhận phục hồi cảm biến.")
            incident["status"] = "cleared"
            incident["cleared_min"] = self.sim_time
            self._resume_held_trains(incident_id)
            self._log("incident_cleared", f"{incident_id} đã được xác nhận phục hồi.")
            if incident["source"] == "esp":
                self.sensor["clear_ready"] = False
                self.sensor["normal_streak"] = 0
            return deepcopy(incident)

    def _resume_held_trains(self, incident_id):
        for train in self.trains.values():
            station_hold = train.get("hold_at")
            if station_hold and station_hold.get("incident_id") == incident_id:
                prefix = train["edges"]
                station_id = station_hold["station_id"]
                reservations, station_reservations = self._edge_reservations()
                path = self._time_path(
                    station_id, train["destination"], self.sim_time, train["speed_factor"],
                    reservations, station_reservations,
                )
                if path is not None:
                    train["edges"] = prefix + path["edges"]
                    train["path"] = self._stations_from_edges(train["origin"], train["edges"])
                    train["plan_state"] = "planned"
                    train["plan_reason"] = "Đã lập lại lịch sau khi xác nhận mở đoạn ray trong mô phỏng."
                    train["hold_at"] = None
            hold = train.get("hold")
            if not hold or hold.get("incident_id") != incident_id:
                continue
            edge_index = hold["edge_index"]
            if edge_index >= len(train["edges"]):
                train["hold"] = None
                continue
            edge = train["edges"][edge_index]
            run = edge["end_min"] - edge["start_min"]
            progress = hold["progress"]
            old_end = edge["end_min"]
            edge["start_min"] = self.sim_time - progress * run
            edge["end_min"] = edge["start_min"] + run
            shift = edge["end_min"] - old_end
            for later in train["edges"][edge_index + 1:]:
                later["start_min"] += shift
                later["end_min"] += shift
            train["hold"] = None
            train["plan_state"] = "moving"
            train["plan_reason"] = "Đoạn ray đã được xác nhận mở trong mô phỏng."

    def _position(self, train):
        station_hold = train.get("hold_at")
        if station_hold:
            index = station_hold["after_edge_index"]
            ready_at = train["edges"][index]["end_min"] if 0 <= index < len(train["edges"]) else self.sim_time
            if self.sim_time >= ready_at:
                return {"state": "held", "station_id": station_hold["station_id"], "segment_id": None,
                        "from": None, "to": None, "progress": 0, "edge_index": index,
                        "safe_station_eta_min": None}
        if train.get("hold"):
            hold = train["hold"]
            edge = train["edges"][hold["edge_index"]]
            return {
                "state": "emergency_hold",
                "station_id": None,
                "segment_id": edge["segment_id"],
                "from": edge["from"], "to": edge["to"],
                "progress": hold["progress"],
                "edge_index": hold["edge_index"],
                "safe_station_eta_min": None,
            }
        if not train["edges"]:
            state = "held" if train["plan_state"] == "held" else "arrived"
            return {"state": state, "station_id": train["origin"], "segment_id": None,
                    "from": None, "to": None, "progress": 0, "edge_index": -1,
                    "safe_station_eta_min": None}
        if self.sim_time < train["edges"][0]["start_min"]:
            return {"state": "scheduled", "station_id": train["edges"][0]["from"],
                    "segment_id": None, "from": None, "to": None, "progress": 0,
                    "edge_index": -1, "safe_station_eta_min": train["edges"][0]["start_min"]}
        last_completed = None
        for index, edge in enumerate(train["edges"]):
            if self.sim_time < edge["start_min"]:
                return {"state": "waiting", "station_id": edge["from"], "segment_id": None,
                        "from": None, "to": None, "progress": 0, "edge_index": index - 1,
                        "safe_station_eta_min": edge["start_min"]}
            if self.sim_time <= edge["end_min"]:
                run = max(0.001, edge["end_min"] - edge["start_min"])
                progress = min(1.0, max(0.0, (self.sim_time - edge["start_min"]) / run))
                return {"state": "moving", "station_id": None, "segment_id": edge["segment_id"],
                        "from": edge["from"], "to": edge["to"], "progress": progress,
                        "edge_index": index, "safe_station_eta_min": edge["end_min"]}
            last_completed = edge
        if train["plan_state"] == "held":
            station_id = last_completed["to"] if last_completed else train["origin"]
            return {"state": "held", "station_id": station_id, "segment_id": None,
                    "from": None, "to": None, "progress": 0,
                    "edge_index": len(train["edges"]) - 1, "safe_station_eta_min": None}
        return {"state": "arrived", "station_id": train["destination"], "segment_id": None,
                "from": None, "to": None, "progress": 1, "edge_index": len(train["edges"]) - 1,
                "safe_station_eta_min": None}

    def _active_incident(self, section_id):
        return next((item for item in self.incidents
                     if item["section_id"] == section_id and item["status"] == "active"), None)

    def _edge_reservations(self, excluded_trains=()):
        reservations = {}
        station_reservations = {}
        excluded = set(excluded_trains)
        for train_id, train in self.trains.items():
            if train_id in excluded:
                continue
            for edge in train["edges"]:
                if edge["end_min"] <= self.sim_time:
                    continue
                reservations.setdefault(edge["segment_id"], []).append({
                    "start": edge["start_min"], "end": edge["end_min"], "train_id": train_id,
                    "direction": 1 if edge["from"] == self.segment_map[edge["segment_id"]]["from"] else -1,
                })
        return reservations, station_reservations

    def _next_segment_slot(self, segment, candidate, run, reservations):
        headway = float(segment["headway_min"])
        windows = sorted(reservations.get(segment["id"], ()), key=lambda item: item["start"])
        for _ in range(len(windows) + 2):
            shifted = False
            for window in windows:
                if candidate < window["end"] + headway and candidate + run > window["start"] - headway:
                    candidate = window["end"] + headway
                    shifted = True
                    break
            if not shifted:
                return candidate
        return candidate

    def _next_station_slot(self, station_id, arrive, depart, reservations):
        if depart <= arrive:
            return depart
        capacity = max(1, int(self.station_map[station_id].get("platforms", 1)))
        windows = sorted(reservations.get(station_id, ()), key=lambda item: item["start"])
        candidate = depart
        for _ in range(len(windows) + 2):
            overlap = [item for item in windows if item["start"] < candidate and item["end"] > arrive]
            if len(overlap) < capacity:
                return candidate
            candidate = min(item["end"] for item in overlap)
        return candidate

    def _time_path(self, source, destination, start_min, speed_factor, section_reservations, station_reservations):
        if source == destination:
            return {"station_ids": [source], "edges": [], "distance_km": 0.0, "arrival_min": start_min}
        best = {source: (float(start_min), 0.0)}
        previous = {}
        queue = [(float(start_min), 0.0, source)]
        while queue:
            arrival, distance, station_id = heapq.heappop(queue)
            if best.get(station_id) != (arrival, distance):
                continue
            if station_id == destination:
                break
            for neighbor, segment in self.adjacency[station_id]:
                if segment.get("synthetic") and not self.scenario["bypass_enabled"]:
                    continue
                incident = self._active_incident(segment["id"])
                if incident and incident["type"] == "speed_restriction" and incident.get("until_min") is not None and arrival >= incident["until_min"]:
                    incident = None
                depart = arrival
                if incident and incident["type"] != "speed_restriction":
                    if incident.get("until_min") is None:
                        continue
                    depart = max(depart, float(incident["until_min"]))
                slow_factor = float(incident.get("slow_factor", 2.0)) if incident and incident["type"] == "speed_restriction" else 1.0
                run = float(segment["run_min"]) * speed_factor * slow_factor
                for _ in range(20):
                    next_depart = self._next_segment_slot(segment, depart, run, section_reservations)
                    if next_depart > arrival:
                        next_depart = self._next_station_slot(station_id, arrival, next_depart, station_reservations)
                    if next_depart == depart:
                        break
                    depart = next_depart
                arrive = depart + run
                next_score = (arrive, distance + float(segment["length_km"]))
                if next_score < best.get(neighbor, (float("inf"), float("inf"))):
                    best[neighbor] = next_score
                    previous[neighbor] = {
                        "station_id": station_id,
                        "segment_id": segment["id"],
                        "entry_min": depart,
                        "exit_min": arrive,
                        "wait_start_min": arrival if depart > arrival else None,
                    }
                    heapq.heappush(queue, (*next_score, neighbor))
        if destination not in best:
            return None
        stations = [destination]
        edges = []
        cursor = destination
        while cursor != source:
            step = previous.get(cursor)
            if not step:
                return None
            segment = self.segment_map[step["segment_id"]]
            from_id = step["station_id"]
            to_id = cursor
            edges.append({
                "segment_id": step["segment_id"], "from": from_id, "to": to_id,
                "start_min": step["entry_min"], "end_min": step["exit_min"],
                "wait_start_min": step["wait_start_min"],
            })
            cursor = from_id
            stations.append(cursor)
        stations.reverse()
        edges.reverse()
        return {"station_ids": stations, "edges": edges, "distance_km": best[destination][1],
                "arrival_min": best[destination][0]}

    def _reserve_plan(self, train_id, plan, section_reservations, station_reservations):
        for edge in plan["edges"]:
            section_reservations.setdefault(edge["segment_id"], []).append({
                "start": edge["start_min"], "end": edge["end_min"], "train_id": train_id,
                "direction": 1 if edge["from"] == self.segment_map[edge["segment_id"]]["from"] else -1,
            })
            if edge.get("wait_start_min") is not None and edge["start_min"] > edge["wait_start_min"]:
                station_reservations.setdefault(edge["from"], []).append({
                    "start": edge["wait_start_min"], "end": edge["start_min"], "train_id": train_id,
                })

    def _prefix_for_replan(self, train, position):
        if position["state"] == "moving":
            index = position["edge_index"]
            return train["edges"][:index + 1], position["to"], position["safe_station_eta_min"], index
        if position["state"] in ("scheduled", "waiting"):
            if position["state"] == "scheduled":
                station_id = train["origin"]
                start = max(self.sim_time, float(train["departure_min"]))
                return [], station_id, start, -1
            index = position["edge_index"]
            prefix = train["edges"][:max(0, index + 1)]
            return prefix, position["station_id"], self.sim_time, index
        if position["state"] == "held":
            index = position["edge_index"]
            return train["edges"][:index + 1], position["station_id"], self.sim_time, index
        return train["edges"], train["destination"], self.sim_time, len(train["edges"]) - 1

    def _proposal_for_order(self, incident, affected_ids, order_name, ordered_ids):
        # Keep all reservations for unaffected trains, then add the currently
        # occupied section of affected trains so no new path can claim it.
        reservations, station_reservations = self._edge_reservations(affected_ids)
        for train_id in affected_ids:
            position = self._position(self.trains[train_id])
            if position["state"] in ("moving", "emergency_hold") and position.get("segment_id"):
                edge = self.trains[train_id]["edges"][position["edge_index"]]
                reservations.setdefault(edge["segment_id"], []).append({
                    "start": self.sim_time, "end": max(self.sim_time + 0.01, edge["end_min"]),
                    "train_id": train_id,
                    "direction": 1 if edge["from"] == self.segment_map[edge["segment_id"]]["from"] else -1,
                })

        plans = {}
        for train_id in ordered_ids:
            train = self.trains[train_id]
            position = self._position(train)
            prefix, anchor, ready_at, current_index = self._prefix_for_replan(train, position)
            if position["state"] == "emergency_hold" or (
                incident["type"] != "speed_restriction" and position["state"] == "moving" and position.get("segment_id") == incident["section_id"]
            ):
                plans[train_id] = {
                    "train_id": train_id, "action": "hold_current_section", "reason": "Tàu đang chiếm đoạn sự cố; giữ nguyên vị trí đến khi được xác nhận an toàn.",
                    "edges": train["edges"], "path": train["path"], "eta_min": None,
                    "changed": False, "extra_km": 0.0,
                }
                continue
            path = self._time_path(
                anchor, train["destination"], ready_at, train["speed_factor"],
                reservations, station_reservations,
            )
            prefix_ids = [edge["segment_id"] for edge in prefix]
            if path is None:
                plans[train_id] = {
                    "train_id": train_id, "action": "hold_at_station", "reason": f"Không có tuyến khả dụng từ ga {self.station_map[anchor]['name']}.",
                    "edges": prefix, "path": self._stations_from_edges(train["origin"], prefix),
                    "eta_min": None, "changed": True, "extra_km": 0.0,
                }
                continue
            combined_edges = [deepcopy(edge) for edge in prefix] + path["edges"]
            full_station_path = self._stations_from_edges(train["origin"], combined_edges)
            old_remaining = train["edges"][current_index + 1:] if current_index >= 0 else train["edges"]
            old_suffix_ids = [edge["segment_id"] for edge in old_remaining]
            changed = old_suffix_ids != [edge["segment_id"] for edge in path["edges"]]
            old_distance = _route_distance(self.segment_map, old_suffix_ids)
            extra_km = max(0.0, path["distance_km"] - old_distance)
            plans[train_id] = {
                "train_id": train_id, "action": "reroute" if changed else "retime",
                "reason": ("Đổi tuyến để tránh đoạn đang khóa." if changed else "Giữ tuyến và điều chỉnh giờ qua đoạn xung đột."),
                "edges": combined_edges, "path": full_station_path,
                "eta_min": path["arrival_min"], "changed": changed, "extra_km": extra_km,
            }
            self._reserve_plan(train_id, {"edges": path["edges"]}, reservations, station_reservations)

        weighted_delay = 0.0
        changed_count = 0
        extra_distance = 0.0
        for train_id, plan in plans.items():
            train = self.trains[train_id]
            if plan["eta_min"] is None:
                weighted_delay += train["weight"] * 100000
            else:
                weighted_delay += train["weight"] * max(0.0, plan["eta_min"] - train["base_arrival_min"])
            changed_count += int(plan["changed"])
            extra_distance += plan["extra_km"]
        return {
            "order_name": order_name,
            "plans": plans,
            "score": [round(weighted_delay, 3), changed_count, round(extra_distance, 3)],
        }

    def _stations_from_edges(self, origin, edges):
        stations = [origin]
        for edge in edges:
            if stations[-1] != edge["from"]:
                stations.append(edge["from"])
            stations.append(edge["to"])
        return stations

    def _create_proposal(self, incident):
        affected = []
        for train_id, train in self.trains.items():
            position = self._position(train)
            if position["state"] in ("arrived", "held"):
                continue
            first_future = position["edge_index"] + 1 if position["state"] == "waiting" else max(0, position["edge_index"])
            future_edges = train["edges"][first_future:]
            if any(edge["segment_id"] == incident["section_id"] for edge in future_edges):
                affected.append(train_id)
        if not affected:
            return None
        priority_order = sorted(affected, key=lambda item: (-self.trains[item]["weight"], self.trains[item]["departure_min"], item))
        schedule_order = sorted(affected, key=lambda item: (self.trains[item]["departure_min"], -self.trains[item]["weight"], item))
        candidates = [
            self._proposal_for_order(incident, affected, "ưu tiên dịch vụ", priority_order),
            self._proposal_for_order(incident, affected, "thứ tự lịch", schedule_order),
        ]
        selected = min(candidates, key=lambda item: tuple(item["score"]))
        proposal_id = f"P{self.next_proposal:03d}"
        self.next_proposal += 1
        plans = []
        for train_id in affected:
            plan = selected["plans"][train_id]
            train = self.trains[train_id]
            plans.append({
                "train_id": train_id,
                "action": plan["action"],
                "reason": plan["reason"],
                "station_ids": plan["path"],
                "segment_ids": [edge["segment_id"] for edge in plan["edges"]],
                "eta_min": plan["eta_min"],
                "eta": clock_label(plan["eta_min"]) if plan["eta_min"] is not None else None,
                "delay_min": max(0.0, plan["eta_min"] - train["base_arrival_min"]) if plan["eta_min"] is not None else None,
                "extra_km": round(plan["extra_km"], 1),
                "changed": plan["changed"],
                "_edges": deepcopy(plan["edges"]),
                "_path": list(plan["path"]),
            })
        proposal = {
            "id": proposal_id,
            "incident_id": incident["id"],
            "created_min": self.sim_time,
            "created_at": clock_label(self.sim_time),
            "status": "pending",
            "order_name": selected["order_name"],
            "score": selected["score"],
            "affected_count": len(affected),
            "plans": plans,
            "note": "Phương án mô phỏng · cần người điều phối duyệt.",
        }
        self.proposals.append(proposal)
        self._log("proposal", f"{proposal_id}: {len(affected)} tàu bị ảnh hưởng; thứ tự {selected['order_name']}.")
        return proposal

    def decide_proposal(self, proposal_id, decision):
        with self.lock:
            self._advance()
            proposal = next((item for item in self.proposals if item["id"] == proposal_id), None)
            if not proposal or proposal["status"] != "pending":
                raise ValueError("Đề xuất đang chờ xử lý không tồn tại.")
            if decision not in ("apply", "reject"):
                raise ValueError("Quyết định phải là apply hoặc reject.")
            if decision == "reject":
                proposal["status"] = "rejected"
                self._log("proposal_rejected", f"{proposal_id} bị từ chối; lịch hiện hành được giữ nguyên.")
                return {"id": proposal_id, "status": proposal["status"]}
            for plan in proposal["plans"]:
                train = self.trains[plan["train_id"]]
                if plan["action"] == "hold_current_section":
                    position = self._position(train)
                    train["hold"] = {
                        "incident_id": proposal["incident_id"],
                        "edge_index": position["edge_index"],
                        "progress": position["progress"],
                        "since_min": self.sim_time,
                    }
                    train["plan_state"] = "held"
                    train["plan_reason"] = plan["reason"]
                else:
                    train["edges"] = deepcopy(plan["_edges"])
                    train["path"] = list(plan["_path"])
                    train["plan_reason"] = plan["reason"]
                    if plan["action"] == "hold_at_station":
                        station_id = plan["_path"][-1] if plan["_path"] else train["origin"]
                        train["hold_at"] = {
                            "incident_id": proposal["incident_id"],
                            "station_id": station_id,
                            "after_edge_index": len(plan["_edges"]) - 1,
                        }
                        train["plan_state"] = "held"
                    else:
                        train["hold_at"] = None
                        train["plan_state"] = "planned"
            proposal["status"] = "applied"
            proposal["applied_min"] = self.sim_time
            self._log("proposal_applied", f"{proposal_id} áp dụng trong mô phỏng.")
            return {"id": proposal_id, "status": proposal["status"]}

    def _log(self, kind, message):
        self.events.append({"id": len(self.events) + 1, "time_min": self.sim_time,
                            "time": clock_label(self.sim_time), "type": kind, "message": message})
        self.events = self.events[-100:]

    def _train_state(self, train):
        position = self._position(train)
        route_ids = [edge["segment_id"] for edge in train["edges"]]
        arrival = train["edges"][-1]["end_min"] if train["edges"] else train["departure_min"]
        if train["plan_state"] == "held":
            projected_arrival = None
        else:
            projected_arrival = arrival
        delay = max(0.0, arrival - train["base_arrival_min"]) if projected_arrival is not None else None
        return {
            "id": train["id"], "name": train["name"], "kind": train["kind"],
            "weight": train["weight"], "source": train["source"],
            "origin": train["origin"], "destination": train["destination"],
            "departure": clock_label(train["departure_min"]),
            "scheduled_arrival": clock_label(train["base_arrival_min"]),
            "eta": clock_label(projected_arrival) if projected_arrival is not None else None,
            "eta_min": projected_arrival,
            "delay_min": round(delay, 1) if delay is not None else None,
            "state": position["state"], "station_id": position["station_id"],
            "segment_id": position["segment_id"], "from": position["from"], "to": position["to"],
            "progress": round(position["progress"], 4),
            "safe_station_eta": clock_label(position["safe_station_eta_min"]) if position["safe_station_eta_min"] is not None else None,
            "station_ids": list(train["path"]), "segment_ids": route_ids,
            "plan_state": train["plan_state"], "plan_reason": train["plan_reason"],
        }

    def state(self):
        with self.lock:
            self._advance()
            occupants = {}
            reservations = {}
            trains = [self._train_state(train) for train in self.trains.values()]
            for train in trains:
                if train["segment_id"]:
                    occupants.setdefault(train["segment_id"], []).append(train["id"])
                for segment_id in train["segment_ids"]:
                    reservations[segment_id] = reservations.get(segment_id, 0) + 1
            segments = []
            for item in NETWORK["segments"]:
                incident = self._active_incident(item["id"])
                section_status = "open"
                if incident:
                    if incident["type"] == "speed_restriction":
                        section_status = "slow"
                    else:
                        section_status = "recovery_pending" if incident.get("until_min") is not None and self.sim_time >= incident["until_min"] else "blocked"
                segments.append({
                    **item,
                    "status": section_status,
                    "incident_id": incident["id"] if incident else None,
                    "occupants": occupants.get(item["id"], []),
                    "reserved_by": [train["id"] for train in trains if item["id"] in train["segment_ids"]],
                })
            public_proposals = []
            for proposal in self.proposals[-5:]:
                public = {key: value for key, value in proposal.items() if not key.startswith("_")}
                public["plans"] = [
                    {key: value for key, value in plan.items() if not key.startswith("_")}
                    for plan in proposal["plans"]
                ]
                public_proposals.append(public)
            return {
                "scenario": {"id": self.scenario_id, "name": self.scenario["name"],
                             "description": self.scenario["description"],
                             "bypass_enabled": self.scenario["bypass_enabled"]},
                "sim_time_min": round(self.sim_time, 2),
                "sim_time": clock_label(self.sim_time),
                "running": self.running,
                "speed": self.speed,
                "supported_speeds": list(self.SPEEDS),
                "sensor": deepcopy(self.sensor),
                "network": {"name": NETWORK["name"], "stations": deepcopy(NETWORK["stations"]), "segments": segments},
                "trains": trains,
                "incidents": deepcopy(self.incidents[-20:]),
                "proposals": public_proposals,
                "events": list(reversed(self.events[-30:])),
                "stats": {
                    "train_count": len(trains),
                    "moving_count": sum(item["state"] == "moving" for item in trains),
                    "blocked_count": sum(item["status"] == "blocked" for item in segments),
                    "affected_count": max((item["affected_count"] for item in self.proposals[-1:]), default=0),
                    "weighted_delay_min": round(sum(
                        item["weight"] * item["delay_min"] for item in trains if item["delay_min"] is not None
                    ), 1),
                },
                "data_source": DATA_SOURCE,
                "simulation_only": True,
            }
