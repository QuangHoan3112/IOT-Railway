import os,unittest,time,threading,json,uuid
from pathlib import Path
from urllib.request import urlopen
import server
class PipelineTest(unittest.TestCase):
    def setUp(self):
        server.DB=Path(__file__).with_name(f'.test-{uuid.uuid4().hex}.db');server.latest=None;server.seen=0;server.effective='OFFLINE';server.missed=0;server.dispatch_engine.reset('fault-ahead');server.init()
    def tearDown(self):
        for suffix in ('','-wal','-shm'):
            Path(str(server.DB)+suffix).unlink(missing_ok=True)
    def sample(self,n,status='NORMAL',boot='test-boot'):
        return dict(device_id='RAILWAY_01',boot_id=boot,sequence=n,a1=1.5,a2=1.2,ratio=.8,filtered_ratio=.8,status=status,sensor1_ok=True,sensor2_ok=True,threshold=.45,min_a1=.3,filter_count=5,window_ms=500,overruns=0)
    def test_pipeline(self):
        self.assertEqual(server.snapshot()['status'],'OFFLINE');self.assertTrue(server.ingest(self.sample(1)));self.assertFalse(server.ingest(self.sample(1)));self.assertEqual(server.snapshot()['status'],'NORMAL');self.assertTrue(server.ingest(self.sample(3,'ABNORMAL')));self.assertEqual(server.snapshot()['missed_samples'],1);self.assertEqual(len(server.history()),2);self.assertEqual(server.events()[0]['status'],'ABNORMAL');server.seen=time.monotonic()-4;self.assertIsNone(server.snapshot()['sample']);self.assertEqual(server.events()[0]['status'],'OFFLINE');self.assertTrue(server.ingest(self.sample(1,boot='restart')));self.assertEqual(len(server.history()),3)

    def test_sensor_fault_episode_is_grouped_and_recovery_is_logged(self):
        self.assertTrue(server.ingest(self.sample(1)))
        failed=self.sample(2,'SENSOR_ERROR');failed['sensor2_ok']=False
        self.assertTrue(server.ingest(failed))
        failed_again=self.sample(3,'SENSOR_ERROR');failed_again['sensor2_ok']=False
        self.assertTrue(server.ingest(failed_again))
        recovered=self.sample(4,'WARMING_UP')
        self.assertTrue(server.ingest(recovered))

        details=[event['detail'] for event in server.events() if 'S2 (0x69)' in event['detail']]
        self.assertEqual(len(details),2)
        self.assertTrue(any('lỗi cảm biến' in detail for detail in details))
        self.assertTrue(any('hồi phục' in detail for detail in details))

    def test_sensor_health_edges_are_logged_while_overall_status_stays_in_error(self):
        self.assertTrue(server.ingest(self.sample(1)))
        s1_failed=self.sample(2,'SENSOR_ERROR');s1_failed['sensor1_ok']=False
        self.assertTrue(server.ingest(s1_failed))
        s2_failed=self.sample(3,'SENSOR_ERROR');s2_failed.update(sensor1_ok=False,sensor2_ok=False)
        self.assertTrue(server.ingest(s2_failed))
        s1_recovered=self.sample(4,'SENSOR_ERROR');s1_recovered.update(sensor1_ok=True,sensor2_ok=False)
        self.assertTrue(server.ingest(s1_recovered))
        both_recovered=self.sample(5,'WARMING_UP')
        self.assertTrue(server.ingest(both_recovered))

        details=[event['detail'] for event in server.events()]
        self.assertEqual(sum('S1 (0x68)' in detail for detail in details),2)
        self.assertEqual(sum('S2 (0x69)' in detail for detail in details),2)

    def test_sensor_fault_cannot_be_reported_as_normal(self):
        bad=self.sample(1,'NORMAL');bad['sensor2_ok']=False
        self.assertTrue(server.ingest(bad))
        current=server.snapshot()
        self.assertEqual(current['status'],'SENSOR_ERROR')
        self.assertEqual(current['sample']['status'],'SENSOR_ERROR')
        self.assertEqual(server.history()[0]['status'],'SENSOR_ERROR')

    def test_non_boolean_sensor_health_is_rejected(self):
        bad=self.sample(1,'SENSOR_ERROR');bad['sensor2_ok']=0
        self.assertFalse(server.ingest(bad))
        self.assertIsNone(server.snapshot()['sample'])
    def test_v1_states_and_alarm_latch(self):
        for seq, state, alarm in [(1,'SUSPECT',False),(2,'ABNORMAL',True),(3,'UNCERTAIN',True),(4,'NORMAL',False)]:
            frame=self.sample(seq,state)
            frame.update(firmware_version='V1',algorithm_version='sliding',alarm_active=alarm,hop_size=25)
            self.assertTrue(server.ingest(frame))
            snapshot=server.snapshot()
            self.assertEqual(snapshot['status'],state)
            self.assertEqual(snapshot['sample']['alarm_active'],alarm)
        self.assertEqual(len(server.history()),4)
        self.assertIn('hop_size',server.history()[-1])
    def test_http(self):
        server.ingest(self.sample(1));http=server.ThreadingHTTPServer(('127.0.0.1',0),server.Handler);t=threading.Thread(target=http.serve_forever,daemon=True);t.start()
        try:
            base=f'http://127.0.0.1:{http.server_port}';self.assertTrue(json.load(urlopen(base+'/api/current'))['online']);self.assertEqual(len(json.load(urlopen(base+'/api/history'))),1);self.assertIn('NORMAL',urlopen(base+'/api/export.csv').read().decode('utf-8-sig'))
        finally: http.shutdown();http.server_close();t.join()
if __name__=='__main__':unittest.main()
