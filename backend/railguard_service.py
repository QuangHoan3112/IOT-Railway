"""RailGuard V2 persistence and workflow. Runtime requires only the standard library."""
import copy
import csv
import io
import json
import math
import threading
import time
import struct
from datetime import datetime, timezone, timedelta
from urllib.parse import urlsplit, urlunsplit
from urllib.request import Request

STATES = {"NORMAL","WARNING","CRITICAL","UNKNOWN","SENSOR_ERROR"}
WORKFLOW = {"OPEN","ACKNOWLEDGED","IN_PROGRESS","AWAITING_VERIFICATION","CLOSED"}
SCHEMA = "rg-v2-256-1"
PUBLISH_SECONDS = 1.28
STALE_SECONDS = 3 * PUBLISH_SECONDS
OFFLINE_SECONDS = 10
QUALITY_ACTIONS = {"LOW_EXCITATION","SENSOR_FAIL","SATURATION","SAMPLE_GAP","STALE","OFFLINE","CONTEXT_MISMATCH"}


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def dumps(value):
    return json.dumps(value,ensure_ascii=False,allow_nan=False,separators=(",",":"))


def csv_file(fields,rows):
    out=io.StringIO()
    writer=csv.DictWriter(out,fieldnames=fields,extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode("utf-8-sig")


def empty_status():
    return {"node_id":"J-001","mode":"DEGRADED","measurement_state":"UNKNOWN","transport_state":"OFFLINE",
            "quality":{"valid":False,"reason":"OFFLINE"},"metrics":{},"model":{"available":False,"state":"UNAVAILABLE","id":None},
            "calibration":{"valid":False,"id":None,"state":"IDLE","collected":0,"target":60},
            "reason_codes":["OFFLINE","BASELINE_MISSING","MODEL_UNAVAILABLE"],"last_received":None}


class RailGuard:
    def __init__(self, connect):
        self.connect=connect
        self.lock=threading.RLock()
        self.last=None
        self.seen=None
        self.spectrum=None
        self.wave=None
        self.last_transport=None
        self.edge_counter=None
        self.status_error=None

    def init(self):
        with self.lock,self.connect() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS rg_telemetry(
              id INTEGER PRIMARY KEY, node TEXT NOT NULL, boot TEXT NOT NULL, seq INTEGER NOT NULL,
              time TEXT NOT NULL, payload TEXT NOT NULL, UNIQUE(node,boot,seq));
            CREATE TABLE IF NOT EXISTS rg_events(
              id INTEGER PRIMARY KEY, node TEXT NOT NULL, kind TEXT NOT NULL, start TEXT NOT NULL,
              end TEXT, level TEXT NOT NULL, reason TEXT NOT NULL, state TEXT NOT NULL,
              baseline_id TEXT, model_id TEXT, snapshot TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS rg_actions(
              id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL, actor TEXT NOT NULL, state TEXT NOT NULL,
              note TEXT NOT NULL, time TEXT NOT NULL, outcome TEXT);
            CREATE TABLE IF NOT EXISTS rg_transitions(key TEXT PRIMARY KEY, time TEXT NOT NULL, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS rg_calibration(
              node TEXT NOT NULL, id TEXT NOT NULL, created TEXT NOT NULL, metadata TEXT NOT NULL,
              PRIMARY KEY(node,id));
            """)
            row=c.execute("SELECT payload,time FROM rg_telemetry ORDER BY id DESC LIMIT 1").fetchone()
            self.last={**json.loads(row["payload"]),"last_received":row["time"]} if row else None
            self.seen=None
            self.spectrum=self.wave=None
            self.last_transport=None
            self.edge_counter=None
            self.status_error=None

    def _event(self,c,frame,when,key=None):
        state=frame["measurement_state"]
        reasons=frame.get("reason_codes",[])
        node=frame["node_id"]
        if key:
            inserted=c.execute("INSERT OR IGNORE INTO rg_transitions VALUES(?,?,?)",(key,when,dumps(frame))).rowcount
            if not inserted:return
        if state=="NORMAL":
            c.execute("UPDATE rg_events SET end=? WHERE node=? AND end IS NULL",(when,node))
            return
        if state in {"WARNING","CRITICAL"}:
            kind="physical"
            c.execute("UPDATE rg_events SET end=? WHERE node=? AND kind='quality' AND end IS NULL",(when,node))
        elif state=="SENSOR_ERROR" or QUALITY_ACTIONS.intersection(reasons):
            kind="quality"
            state="UNKNOWN" if state=="UNKNOWN" else "SENSOR_ERROR"
        else:return
        active=c.execute("SELECT id,level,reason FROM rg_events WHERE node=? AND kind=? AND end IS NULL ORDER BY id DESC LIMIT 1",(node,kind)).fetchone()
        if active:
            merged=list(dict.fromkeys(json.loads(active["reason"])+reasons))
            level="CRITICAL" if state=="CRITICAL" or active["level"]=="CRITICAL" else (
                "SENSOR_ERROR" if state=="SENSOR_ERROR" or active["level"]=="SENSOR_ERROR" else active["level"])
            if active["level"]!=level or json.loads(active["reason"])!=merged:
                c.execute("UPDATE rg_events SET level=?,reason=? WHERE id=?",(level,dumps(merged),active["id"]))
            return
        c.execute("INSERT INTO rg_events(node,kind,start,level,reason,state,baseline_id,model_id,snapshot) VALUES(?,?,?,?,?,?,?,?,?)",
                  (node,kind,when,state,dumps(reasons),"OPEN",frame.get("calibration",{}).get("id"),
                   frame.get("model",{}).get("id"),dumps(frame)))

    def ingest(self,frame,edge=None):
        if not isinstance(frame,dict) or frame.get("node_id")!="J-001" or not frame.get("boot_id") or type(frame.get("seq")) is not int or frame["seq"]<1:
            return False
        if frame.get("measurement_state") not in STATES or not isinstance(frame.get("quality"),dict):
            return False
        payload=copy.deepcopy(frame)
        if payload.get("feature_schema")!=SCHEMA:
            payload["measurement_state"]="UNKNOWN"
            payload["quality"]["valid"]=False
            payload["reason_codes"]=["SCHEMA_MISMATCH"]
        if not payload["quality"].get("valid") or not payload.get("calibration",{}).get("valid"):
            if payload["measurement_state"] not in {"UNKNOWN","SENSOR_ERROR"}:
                payload["measurement_state"]="UNKNOWN"
        if not payload["quality"].get("sensor1_ok",True) or not payload["quality"].get("sensor2_ok",True):
            payload["measurement_state"]="SENSOR_ERROR"
            payload["quality"]["valid"]=False
            payload["reason_codes"]=list(dict.fromkeys([*payload.get("reason_codes",[]),"SENSOR_FAIL"]))
        when=stamp()
        with self.lock,self.connect() as c:
            if self.last and self.last.get("boot_id")==payload["boot_id"] and payload["seq"]<=self.last["seq"]:
                return False
            inserted=c.execute("INSERT OR IGNORE INTO rg_telemetry(node,boot,seq,time,payload) VALUES(?,?,?,?,?)",
                          (payload["node_id"],payload["boot_id"],payload["seq"],when,dumps(payload))).rowcount
            if not inserted:return False
            if edge and edge.get("boot_id")==payload["boot_id"]:
                for event in sorted(edge.get("events",[]),key=lambda e:e["id"]):
                    event_boot=event.get("boot_id",payload["boot_id"])
                    same_boot=event_boot==payload["boot_id"]
                    if event.get("state") not in STATES or (same_boot and event.get("seq",0)>payload["seq"]):continue
                    elapsed=max(0,payload.get("uptime_ms",0)-event.get("uptime_ms",0)) if same_boot else 0
                    edge_time=(datetime.fromisoformat(when)-timedelta(milliseconds=min(elapsed,86_400_000))).isoformat()
                    record={**payload,"boot_id":event_boot,"seq":event["seq"],"measurement_state":event["state"],
                            "reason_codes":[event["reason"]] if event.get("reason") else [],
                            "metrics":{"ratio":event.get("ratio")},
                            "time_basis":"EDGE_UPTIME_ESTIMATE" if same_boot else "RECEIVED_AFTER_RESTART",
                            "model":{"id":event.get("model_id")},
                            "calibration":{"id":f"base-{event['baseline_generation']}" if event.get("baseline_generation") else None}}
                    self._event(c,record,edge_time,f"{event_boot}:{event['seq']}:{event['state']}")
            transition_key=None
            if not self.last or self.last.get("boot_id")!=payload["boot_id"] or self.last.get("measurement_state")!=payload["measurement_state"]:
                transition_key=f"{payload['boot_id']}:{payload['seq']}:{payload['measurement_state']}"
            self._event(c,payload,when,transition_key)
            calibration=payload.get("calibration",{})
            if calibration.get("valid") and calibration.get("id"):
                c.execute("INSERT OR IGNORE INTO rg_calibration VALUES(?,?,?,?)",
                          (payload["node_id"],calibration["id"],when,dumps(calibration)))
            self.last={**payload,"last_received":when}
            self.seen=time.monotonic()
            self.last_transport="LIVE"
            self.status_error=None
            return True

    def set_chart(self,kind,payload,boot):
        if not isinstance(payload,dict) or type(payload.get("seq")) is not int:return
        with self.lock:
            if self.last and self.last.get("boot_id")==boot and payload["seq"]==self.last["seq"]:
                setattr(self,kind,{**payload,"boot_id":boot})

    def status(self,legacy=None):
        with self.lock:
            if not self.last:
                value=empty_status()
                if legacy and legacy.get("online") and legacy.get("sample"):
                    s=legacy["sample"]
                    value.update(transport_state="LIVE",last_received=s["received_at"],firmware="V1",
                                 metrics={"rms1":s.get("a1"),"rms2":s.get("a2"),"ratio":s.get("ratio")},
                                 reason_codes=["V2_FIRMWARE_REQUIRED","BASELINE_MISSING","MODEL_UNAVAILABLE"],
                                 v1={"status":s.get("status"),"ratio":s.get("filtered_ratio"),"threshold":s.get("threshold")})
                    value["quality"]["reason"]="V2_FIRMWARE_REQUIRED"
                if self.status_error:value["connection_error"]=self.status_error
                return value
            age=time.monotonic()-self.seen if self.seen is not None else float("inf")
            transport="LIVE" if age<=STALE_SECONDS else "STALE" if age<=OFFLINE_SECONDS else "OFFLINE"
            data=copy.deepcopy(self.last)
            data["transport_state"]=transport
            data["age_seconds"]=round(age,2) if math.isfinite(age) else None
            if transport!="LIVE":
                data["last_known_state"]=data["measurement_state"]
                data["measurement_state"]="UNKNOWN"
                data["quality"]["valid"]=False
                data["reason_codes"]=list(dict.fromkeys([transport,*data.get("reason_codes",[])]))
                data["quality"]["reason"]=transport
                if self.last_transport in {"LIVE","STALE"} and self.last_transport!=transport:
                    with self.connect() as c:self._event(c,data,stamp())
            self.last_transport=transport
            if self.status_error:data["connection_error"]=self.status_error
            return data

    def history(self,limit=120,since=None):
        limit=max(1,min(int(limit),2000))
        with self.connect() as c:
            if since:rows=c.execute("SELECT payload,time FROM rg_telemetry WHERE time>=? ORDER BY id DESC LIMIT ?",(since,limit)).fetchall()
            else:rows=c.execute("SELECT payload,time FROM rg_telemetry ORDER BY id DESC LIMIT ?",(limit,)).fetchall()
        return [{**json.loads(r["payload"]),"last_received":r["time"]} for r in reversed(rows)]

    def chart(self,kind):
        with self.lock:
            return copy.deepcopy(getattr(self,kind)) or {}

    def events(self,state="ALL",level="ALL"):
        if state!="ALL" and state not in WORKFLOW:raise ValueError("Invalid workflow filter")
        if level!="ALL" and level not in STATES:raise ValueError("Invalid level filter")
        with self.connect() as c:
            rows=c.execute("SELECT * FROM rg_events WHERE (?='ALL' OR state=?) AND (?='ALL' OR level=?) ORDER BY id DESC LIMIT 500",
                           (state,state,level,level)).fetchall()
            result=[]
            for row in rows:
                event=dict(row)
                event["reason_codes"]=json.loads(event.pop("reason"))
                event["snapshot"]=json.loads(event["snapshot"])
                event["actions"]=[dict(r) for r in c.execute("SELECT actor,state,note,time,outcome FROM rg_actions WHERE event_id=? ORDER BY id",(event["id"],))]
                result.append(event)
            return result

    def action(self,event_id,action,payload):
        actor=payload.get("actor","")
        note=payload.get("note","")
        if not isinstance(actor,str) or not actor.strip() or len(actor)>100:raise ValueError("Vui lòng nhập người xử lý.")
        if not isinstance(note,str) or len(note)>2000:raise ValueError("Ghi chú không hợp lệ.")
        actor,note=actor.strip(),note.strip()
        with self.lock,self.connect() as c:
            row=c.execute("SELECT * FROM rg_events WHERE id=?",(event_id,)).fetchone()
            if not row:raise ValueError("Không tìm thấy sự kiện.")
            state=row["state"];outcome=None
            if action=="ack":
                if state!="OPEN":return {"id":event_id,"state":state}
                target="ACKNOWLEDGED"
            else:
                target=payload.get("state")
                if state==target and target in {"IN_PROGRESS","AWAITING_VERIFICATION","CLOSED"} and payload.get("outcome")!="FAIL":
                    return {"id":event_id,"state":state}
                if target=="IN_PROGRESS" and state=="ACKNOWLEDGED":
                    pass
                elif state=="IN_PROGRESS" and target in {"IN_PROGRESS","AWAITING_VERIFICATION"}:
                    outcome=payload.get("outcome")
                    if not note or outcome not in {"PASS","FAIL"}:raise ValueError("Cần ghi kết quả kiểm tra và ghi chú.")
                    target="AWAITING_VERIFICATION" if outcome=="PASS" else "IN_PROGRESS"
                elif target=="CLOSED" and state=="AWAITING_VERIFICATION":
                    current=self.status()
                    verification=c.execute("SELECT time FROM rg_actions WHERE event_id=? AND state='AWAITING_VERIFICATION' ORDER BY id DESC LIMIT 1",(event_id,)).fetchone()
                    if not note or payload.get("confirmed") is not True:raise ValueError("Cần xác nhận và ghi căn cứ đóng.")
                    if (current["transport_state"]!="LIVE" or current["measurement_state"]!="NORMAL" or
                        not current["quality"].get("valid") or row["end"] is None or not verification or
                        (current.get("last_received") or "")<=verification["time"]):
                        raise ValueError("Cần phép đo NORMAL hợp lệ mới sau khi ghi nhận kiểm tra.")
                    outcome="VERIFIED"
                else:raise ValueError("Chuyển trạng thái bảo dưỡng không hợp lệ.")
            c.execute("UPDATE rg_events SET state=? WHERE id=?",(target,event_id))
            c.execute("INSERT INTO rg_actions(event_id,actor,state,note,time,outcome) VALUES(?,?,?,?,?,?)",
                      (event_id,actor,target,note,stamp(),outcome))
            return {"id":event_id,"state":target}

    def export(self,kind):
        if kind=="events":
            rows=self.events()
            return csv_file(["id","node","kind","start","end","level","state","baseline_id","model_id","reason_codes","actions"],
                            [{**r,"reason_codes":";".join(r["reason_codes"]),"actions":dumps(r["actions"])} for r in rows])
        with self.connect() as c:
            rows=c.execute("SELECT time,payload FROM rg_telemetry ORDER BY id").fetchall()
        fields=["mode","node_id","boot_id","seq","last_received","uptime_ms","feature_schema","measurement_state",
                "rms1","rms2","ratio","peak1","peak2","crest1","crest2","dominant_hz_s1","dominant_hz_s2",
                "band1_s1","band1_s2","band1_ratio","band2_s1","band2_s2","band2_ratio","band3_s1","band3_s2",
                "ewma","health_index","sample_rate_hz","quality_valid","baseline_id","model_id","model_state","reason_codes"]
        output=[]
        for row in rows:
            v=json.loads(row["payload"]);q=v.get("quality",{})
            output.append({**v,**v.get("metrics",{}),"mode":"LIVE","last_received":row["time"],
                           "sample_rate_hz":q.get("sample_rate_hz"),"quality_valid":q.get("valid"),
                           "baseline_id":v.get("calibration",{}).get("id"),"model_id":v.get("model",{}).get("id"),
                           "model_state":v.get("model",{}).get("state"),"reason_codes":";".join(v.get("reason_codes",[]))})
        return csv_file(fields,output)


def device_request(opener,url,path,body=None,timeout=1.6):
    origin=urlsplit(url)
    target=urlunsplit((origin.scheme,origin.netloc,path,"",""))
    request=Request(target,data=body,headers={"Content-Type":"text/plain"} if body is not None else {})
    with opener.open(request,timeout=timeout) as response:
        return json.load(response)


def decode_wave(data):
    """Decode the ESP's fixed little-endian waveform packet without a large JSON buffer on the node."""
    if len(data)!=8+256*12:
        raise ValueError("Invalid waveform packet size")
    seq,fs=struct.unpack_from("<If",data)
    if not seq or not math.isfinite(fs) or not 180<=fs<=220:
        raise ValueError("Invalid waveform metadata")
    scale=9.80665/8192
    return {"seq":seq,"fs":fs,"stride":1,"samples":[[round(v*scale,6) for v in row] for row in struct.iter_unpack("<6h",data[8:])]}


def device_wave(opener,url,timeout=1.6):
    origin=urlsplit(url)
    target=urlunsplit((origin.scheme,origin.netloc,"/api/v2/window","",""))
    with opener.open(target,timeout=timeout) as response:
        return decode_wave(response.read(8+256*12+1))
