import binascii
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'analysis'))
from backtest import split_runs, evaluate, METHODS
from capture_v1 import packets, MAGIC, FRAME


def row(seq, ratio=.2, status='WARMING_UP', boot='boot'):
    return dict(boot_id=boot, sequence=str(seq), status=status, a1='1',
                a2=str(ratio),ratio=str(ratio),sensor1_ok='True',sensor2_ok='True')


class AnalysisTest(unittest.TestCase):
    def test_gaps_and_bad_quality_break_runs(self):
        rows=[row(1),row(3),row(4,status='CLIPPED'),row(5),row(6,status='SENSOR_ERROR'),row(7),row(1,boot='next')]
        self.assertEqual(split_runs(rows),[[.2]]*5)
        self.assertEqual(evaluate(rows,METHODS[2])['alarm_entries'],0)

    def test_median_and_consecutive(self):
        rows=[row(i) for i in range(1,4)]
        self.assertEqual(evaluate(rows,METHODS[0])['alarm_entries'],0)
        self.assertEqual(evaluate(rows,METHODS[1])['alarm_entries'],1)
        self.assertEqual(evaluate(rows,METHODS[2])['observed_latency_median_ms'],1000)

    def test_raw_packet_crc_and_fragmentation(self):
        payload=FRAME.pack(123,456,3,-3,4,8192,5,-6,8192)
        valid=MAGIC+payload+struct.pack('<H',binascii.crc_hqx(payload,0xffff))
        damaged=bytearray(valid)
        damaged[-1]^=1
        buffer=bytearray(b'junk'+damaged+valid[:11])
        self.assertEqual(list(packets(buffer)),[])
        buffer.extend(valid[11:])
        self.assertEqual(list(packets(buffer)),[FRAME.unpack(payload)])


if __name__=='__main__':
    unittest.main()
