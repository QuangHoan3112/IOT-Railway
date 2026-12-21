"""Local HTTP + SQLite backend. No third-party Python dependencies."""
import csv, io, json, os, sqlite3, threading, time
from contextlib import contextmanager
from datetime import datetime, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import build_opener, ProxyHandler
from urllib.parse import urlsplit, parse_qs
from dispatch_engine import DispatchEngine
from railguard_service import RailGuard, device_request, device_wave

ROOT=Path(__file__).resolve().parent.parent
DB=Path(os.getenv('RAILWAY_DB',str(ROOT/'backend'/'data'/'railway.db')))
URL=os.getenv('ESP_URL','http://192.168.4.1/api/data').strip()
ESP_ENABLED=URL.lower() not in {'','off','disabled','none','false','0','simulation'}
DIST=ROOT/'web'/'dist'
STATES={'NORMAL','ABNORMAL','NO_VIBRATION','WARMING_UP','SENSOR_ERROR','CLIPPED','SUSPECT','UNCERTAIN'}
SENSORS=(('sensor1_ok','S1 (0x68)'),('sensor2_ok','S2 (0x69)'))
LOCK=threading.RLock()
DEVICE_LOCK=threading.RLock()
latest=None; seen=0.0; effective='OFFLINE'; missed=0
opener=build_opener(ProxyHandler({}))
dispatch_engine=DispatchEngine()
def stamp(): return datetime.now(timezone.utc).isoformat(timespec='milliseconds')
@contextmanager
def connect():
    c=sqlite3.connect(DB,timeout=5); c.row_factory=sqlite3.Row
    try:
        with c:
            yield c
    finally:
        c.close()

railguard=RailGuard(connect)

def init():
    DB.parent.mkdir(parents=True,exist_ok=True)
    with connect() as c:
        c.execute('PRAGMA journal_mode=WAL')
        c.executescript('''CREATE TABLE IF NOT EXISTS measurements(id INTEGER PRIMARY KEY,boot TEXT,seq INTEGER,time TEXT,payload TEXT,UNIQUE(boot,seq));
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,time TEXT,status TEXT,detail TEXT);''')
    railguard.init()

def transition(status,detail=''):
    global effective
    if effective!=status or detail:
        with connect() as c: c.execute('INSERT INTO events(time,status,detail) VALUES(?,?,?)',(stamp(),status,detail))
        effective=status

def sensor_detail(p,previous):
    failed=[]; recovered=[]
    for key,label in SENSORS:
        healthy=p[key]
        was_healthy=previous.get(key) if previous else None
        if healthy is False and was_healthy is not False: failed.append(label)
        elif healthy is True and was_healthy is False: recovered.append(label)
    parts=[]
    if failed: parts.append('ESP báo lỗi cảm biến: '+', '.join(failed)+'.')
    if recovered: parts.append('ESP báo cảm biến đã hồi phục: '+', '.join(recovered)+'.')
    return ' '.join(parts)

def ingest(p):
    global latest,seen,missed
    if p.get('status') not in STATES or type(p.get('sequence')) is not int or p['sequence']<1 or not p.get('boot_id'): return False
    if any(k not in p for k in ('a1','a2','ratio','filtered_ratio','sensor1_ok','sensor2_ok','threshold','min_a1')): return False
    if any(type(p.get(key)) is not bool for key,_ in SENSORS): return False
    with LOCK:
        if latest and p['boot_id']==latest['boot_id']:
            if p['sequence']<=latest['sequence']: return False
            missed+=max(0,p['sequence']-latest['sequence']-1)
        previous=latest
        sample=dict(p)
        # A failed sensor invalidates the joint measurement, even if a malformed
        # device payload reports a normal vibration classification.
        if any(sample[key] is False for key,_ in SENSORS): sample['status']='SENSOR_ERROR'
        t=stamp()
        with connect() as c:
            c.execute('INSERT OR IGNORE INTO measurements(boot,seq,time,payload) VALUES(?,?,?,?)',(sample['boot_id'],sample['sequence'],t,json.dumps(sample,allow_nan=False)))
        latest={**sample,'received_at':t};seen=time.monotonic()
        detail=sensor_detail(sample,previous)
        if 'alarm_active' in sample and sample['alarm_active'] != (previous or {}).get('alarm_active',False):
            detail += ' Cảnh báo rung đang giữ.' if sample['alarm_active'] else ' Cảnh báo rung đã phục hồi.'
        transition(sample['status'],detail.strip())
        return True

def snapshot():
    with LOCK:
        age=time.monotonic()-seen if latest else None
        online=age is not None and age<=3
        # Snapshot is called by both the collector and HTTP requests. Record the
        # transition once instead of inserting an OFFLINE event on every poll.
        if not online and effective!='OFFLINE': transition('OFFLINE','Không có mẫu mới trong 3 giây')
        result={'online':online,'status':effective if online else 'OFFLINE','sample':latest if online else None,'last_received':latest['received_at'] if latest else None,'missed_samples':missed}
    dispatch_engine.update_sensor(result)
    return result

def collector():
    next_v2=0.0
    while True:
        try:
            with DEVICE_LOCK:
                with opener.open(URL,timeout=1.8) as r: ingest(json.load(r))
        except (OSError,ValueError,TypeError,sqlite3.Error) as e:
            print('Collector:',e,flush=True)
        if not (latest and latest.get('firmware_version') == 'V1') and time.monotonic()>=next_v2:
            try:
                with DEVICE_LOCK:
                    frame=device_request(opener,URL,'/api/v2/frame')
                    if frame.get('seq') and frame.get('boot_id'):
                        event_key=(frame['boot_id'],frame.get('event_counter'))
                        edge=None
                        if event_key!=railguard.edge_counter:
                            try:
                                edge=device_request(opener,URL,'/api/v2/events')
                                if edge.get('boot_id')==frame['boot_id'] and edge.get('event_counter')==frame.get('event_counter'):railguard.edge_counter=event_key
                            except (OSError,ValueError): pass
                        railguard.ingest(frame,edge)
                        if frame.get('quality',{}).get('valid'):
                            for kind,path in [('spectrum','/api/v2/spectrum'),('wave','/api/v2/window')]:
                                old=railguard.chart(kind)
                                if old.get('seq')!=frame['seq'] or old.get('boot_id')!=frame['boot_id']:
                                    try:railguard.set_chart(kind,device_wave(opener,URL) if kind=='wave' else device_request(opener,URL,path),frame['boot_id'])
                                    except (OSError,ValueError):pass
                next_v2=time.monotonic()+.65
            except (OSError,ValueError,TypeError,sqlite3.Error) as e:
                railguard.status_error=str(e)
                next_v2=time.monotonic()+2.5
        railguard.status()
        snapshot();time.sleep(.08 if latest and latest.get('firmware_version') == 'V1' else .20)

def history(limit=120):
    with connect() as c:
        rows=c.execute('SELECT time,payload FROM measurements ORDER BY id DESC LIMIT ?',(limit,)).fetchall()
    return [{**json.loads(r['payload']),'received_at':r['time']} for r in reversed(rows)]

def events():
    with connect() as c: return [dict(r) for r in c.execute('SELECT * FROM events ORDER BY id DESC LIMIT 100')]

class Handler(SimpleHTTPRequestHandler):
    def __init__(self,*a,**kw): super().__init__(*a,directory=str(DIST),**kw)
    def send_bytes(self,body,typ,filename=None,status=200):
        self.send_response(status);self.send_header('Content-Type',typ);self.send_header('Cache-Control','no-store');self.send_header('Content-Length',str(len(body)))
        if filename:self.send_header('Content-Disposition',f'attachment; filename="{filename}"')
        self.end_headers();self.wfile.write(body)
    def data(self,obj,status=200): self.send_bytes(json.dumps(obj,ensure_ascii=False,allow_nan=False).encode(),'application/json; charset=utf-8',status=status)
    def body(self):
        length=int(self.headers.get('Content-Length','0'))
        if length>100_000: raise ValueError('Request body quá lớn.')
        raw=self.rfile.read(length) if length else b'{}'
        value=json.loads(raw)
        if not isinstance(value,dict): raise ValueError('Request body phải là JSON object.')
        return value
    def do_GET(self):
        path=urlsplit(self.path).path
        query=parse_qs(urlsplit(self.path).query)
        if path.startswith('/api/v2/'):
            try:
                if path=='/api/v2/status':return self.data(railguard.status(snapshot()))
                if path=='/api/v2/history':
                    return self.data(railguard.history(query.get('limit',['120'])[0],query.get('from',[None])[0]))
                if path=='/api/v2/spectrum':return self.data(railguard.chart('spectrum'))
                if path=='/api/v2/window':return self.data(railguard.chart('wave'))
                if path=='/api/v2/events':return self.data(railguard.events(query.get('state',['ALL'])[0],query.get('level',['ALL'])[0]))
                if path=='/api/v2/calibration/status':return self.data(railguard.status(snapshot())['calibration'])
                if path=='/api/v2/export.csv':
                    kind=query.get('kind',['telemetry'])[0]
                    if kind not in ('telemetry','events'):raise ValueError('Loại dữ liệu không hợp lệ.')
                    return self.send_bytes(railguard.export(kind),'text/csv; charset=utf-8',f'railguard_{kind}.csv')
                return self.send_error(404)
            except (ValueError,TypeError,sqlite3.Error) as error:
                return self.data({'error':str(error)},status=400)
        if path=='/api/current':return self.data(snapshot())
        if path=='/api/history':return self.data(history())
        if path=='/api/events':return self.data(events())
        if path=='/api/dispatch/state':
            snapshot()
            return self.data(dispatch_engine.state())
        if path=='/api/export.csv':
            out=io.StringIO();fields=['received_at','boot_id','sequence','a1','a2','ratio','filtered_ratio','status','sensor1_ok','sensor2_ok','window_ms','overruns','threshold','min_a1','firmware_version','algorithm_version','uptime_ms','sampling_rate_hz','actual_sampling_rate_hz','window_size','hop_size','overlap_percent','sample_count','raw_ratio','signal_quality','min_a2','exit_threshold','abnormal_duration_ms','recovery_duration_ms','alarm_active','processing_time_us','missed_samples_total','i2c_errors_s1','i2c_errors_s2','raw_dropped','free_heap'];w=csv.DictWriter(out,fieldnames=fields,extrasaction='ignore');w.writeheader()
            with connect() as c:
                for row in c.execute('SELECT time,payload FROM measurements ORDER BY id'):w.writerow({**json.loads(row['payload']),'received_at':row['time']})
            return self.send_bytes(out.getvalue().encode('utf-8-sig'),'text/csv; charset=utf-8','railway.csv')
        if path.startswith('/api/'):return self.send_error(404)
        if path in ('/','/technical','/safety','/v1','/v1/','/v2','/v2/'):self.path='/index.html'
        return super().do_GET()
    def do_POST(self):
        path=urlsplit(self.path).path
        try:
            payload=self.body()
            if path.startswith('/api/v2/'):
                parts=path.strip('/').split('/')
                if len(parts)==5 and parts[:3]==['api','v2','events'] and parts[4] in ('ack','maintenance'):
                    return self.data(railguard.action(int(parts[3]),parts[4],payload))
                if path in ('/api/v2/calibration/start','/api/v2/calibration/rollback','/api/v2/storage/init'):
                    if payload.get('confirmed') is not True:raise ValueError('Cần xác nhận trước khi hiệu chuẩn.')
                    current=railguard.status()
                    if not ESP_ENABLED or current['transport_state']!='LIVE' or current.get('firmware')!='RailGuard V2':
                        raise ValueError('Cần kết nối firmware RailGuard V2 đang hoạt động.')
                    context=payload.get('context','')
                    if path.endswith('/start') and (not isinstance(context,str) or not 1<=len(context.strip().encode('utf-8'))<=63):
                        raise ValueError('Cần mô tả điều kiện motor (tối đa 63 byte).')
                    try:
                        with DEVICE_LOCK:
                            body=context.strip().encode() if path.endswith('/start') else b'INITIALIZE' if path.endswith('/init') else b''
                            result=device_request(opener,URL,path,body)
                        return self.data(result)
                    except (OSError,ValueError) as error:
                        return self.data({'error':'Thiết bị không thực hiện được yêu cầu: '+str(error)},status=503)
                return self.send_error(404)
            if path=='/api/dispatch/demo/reset':
                return self.data(dispatch_engine.reset(payload.get('scenario_id','fault-ahead')))
            if path=='/api/dispatch/demo/control':
                return self.data(dispatch_engine.control(payload.get('action'),payload.get('speed')))
            if path=='/api/dispatch/incidents':
                incident=dispatch_engine.inject_incident(
                    section_id=payload.get('section_id','BS_TH'),
                    kind=payload.get('type','section_closure'),
                    source=payload.get('source','manual'),
                    duration_min=payload.get('duration_min',120),
                )
                return self.data({'incident':incident,'state':dispatch_engine.state()},status=201)
            if path.startswith('/api/dispatch/incidents/') and path.endswith('/resolve'):
                incident_id=path.split('/')[-2]
                incident=dispatch_engine.resolve_incident(incident_id)
                return self.data({'incident':incident,'state':dispatch_engine.state()})
            parts=path.strip('/').split('/')
            if len(parts)==5 and parts[:3]==['api','dispatch','proposals'] and parts[4]=='decision':
                result=dispatch_engine.decide_proposal(parts[3],payload.get('decision'))
                return self.data({'result':result,'state':dispatch_engine.state()})
            return self.send_error(404)
        except (ValueError,TypeError,KeyError,json.JSONDecodeError) as error:
            return self.data({'error':str(error)},status=400)

if __name__=='__main__':
    init()
    if ESP_ENABLED: threading.Thread(target=collector,daemon=True).start()
    host=os.getenv('RAILWAY_HOST','127.0.0.1');port=int(os.getenv('RAILWAY_PORT','8000'))
    sensor_source=URL if ESP_ENABLED else 'disabled · demo simulation only'
    print(f'Backend: http://{host}:{port} | ESP: {sensor_source} | Dispatch API: enabled',flush=True)
    ThreadingHTTPServer((host,port),Handler).serve_forever()
