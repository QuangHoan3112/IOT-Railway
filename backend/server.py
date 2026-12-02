"""Local HTTP + SQLite backend. No third-party Python dependencies."""
import csv, io, json, os, sqlite3, threading, time
from datetime import datetime, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import build_opener, ProxyHandler
from urllib.parse import urlsplit

ROOT=Path(__file__).resolve().parent.parent
DB=Path(os.getenv('RAILWAY_DB',str(ROOT/'backend'/'data'/'railway.db')))
URL=os.getenv('ESP_URL','http://192.168.4.1/api/data')
DIST=ROOT/'web'/'dist'
STATES={'NORMAL','ABNORMAL','NO_VIBRATION','WARMING_UP','SENSOR_ERROR','CLIPPED'}
SENSORS=(('sensor1_ok','S1 (0x68)'),('sensor2_ok','S2 (0x69)'))
LOCK=threading.RLock()
latest=None; seen=0.0; effective='OFFLINE'; missed=0
opener=build_opener(ProxyHandler({}))
def stamp(): return datetime.now(timezone.utc).isoformat(timespec='milliseconds')
def connect():
    c=sqlite3.connect(DB,timeout=5); c.row_factory=sqlite3.Row; return c

def init():
    DB.parent.mkdir(parents=True,exist_ok=True)
    with connect() as c:
        c.execute('PRAGMA journal_mode=WAL')
        c.executescript('''CREATE TABLE IF NOT EXISTS measurements(id INTEGER PRIMARY KEY,boot TEXT,seq INTEGER,time TEXT,payload TEXT,UNIQUE(boot,seq));
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,time TEXT,status TEXT,detail TEXT);''')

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
        latest={**sample,'received_at':t};seen=time.monotonic();transition(sample['status'],sensor_detail(sample,previous))
        return True

def snapshot():
    with LOCK:
        age=time.monotonic()-seen if latest else None
        online=age is not None and age<=3
        if not online: transition('OFFLINE','Không có mẫu mới trong 3 giây')
        return {'online':online,'status':effective if online else 'OFFLINE','sample':latest if online else None,'last_received':latest['received_at'] if latest else None,'missed_samples':missed}

def collector():
    while True:
        try:
            with opener.open(URL,timeout=1.8) as r: ingest(json.load(r))
        except (OSError,ValueError,TypeError,sqlite3.Error) as e:
            print('Collector:',e,flush=True)
        snapshot();time.sleep(.20)

def history(limit=120):
    with connect() as c:
        rows=c.execute('SELECT time,payload FROM measurements ORDER BY id DESC LIMIT ?',(limit,)).fetchall()
    return [{**json.loads(r['payload']),'received_at':r['time']} for r in reversed(rows)]

def events():
    with connect() as c: return [dict(r) for r in c.execute('SELECT * FROM events ORDER BY id DESC LIMIT 100')]

class Handler(SimpleHTTPRequestHandler):
    def __init__(self,*a,**kw): super().__init__(*a,directory=str(DIST),**kw)
    def send_bytes(self,body,typ,filename=None):
        self.send_response(200);self.send_header('Content-Type',typ);self.send_header('Cache-Control','no-store');self.send_header('Content-Length',str(len(body)))
        if filename:self.send_header('Content-Disposition',f'attachment; filename="{filename}"')
        self.end_headers();self.wfile.write(body)
    def data(self,obj): self.send_bytes(json.dumps(obj,ensure_ascii=False,allow_nan=False).encode(),'application/json; charset=utf-8')
    def do_GET(self):
        path=urlsplit(self.path).path
        if path=='/api/current':return self.data(snapshot())
        if path=='/api/history':return self.data(history())
        if path=='/api/events':return self.data(events())
        if path=='/api/export.csv':
            out=io.StringIO();fields=['received_at','boot_id','sequence','a1','a2','ratio','filtered_ratio','status','sensor1_ok','sensor2_ok','window_ms','overruns','threshold','min_a1'];w=csv.DictWriter(out,fieldnames=fields,extrasaction='ignore');w.writeheader()
            with connect() as c:
                for row in c.execute('SELECT time,payload FROM measurements ORDER BY id'):w.writerow({**json.loads(row['payload']),'received_at':row['time']})
            return self.send_bytes(out.getvalue().encode('utf-8-sig'),'text/csv; charset=utf-8','railway.csv')
        if path.startswith('/api/'):return self.send_error(404)
        if path in ('/','/technical','/safety'):self.path='/index.html'
        return super().do_GET()

if __name__=='__main__':
    init();threading.Thread(target=collector,daemon=True).start()
    host=os.getenv('RAILWAY_HOST','127.0.0.1');port=int(os.getenv('RAILWAY_PORT','8000'))
    print(f'Backend: http://{host}:{port} | ESP: {URL}',flush=True)
    ThreadingHTTPServer((host,port),Handler).serve_forever()
