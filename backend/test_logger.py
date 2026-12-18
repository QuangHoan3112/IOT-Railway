import binascii
import struct
import unittest
from collect_raw import frames


def packet(seq):
    body=struct.pack("<HIIQ6hB",0x4752,12,seq,seq*5000,1,2,3,4,5,6,3)
    return body+struct.pack("<H",binascii.crc_hqx(body,0xffff))


class LoggerTest(unittest.TestCase):
    def test_split_and_corrupted_packet_recovery(self):
        p=packet(1);bad=bytearray(packet(2));bad[20]^=1
        buffer=bytearray(b"boot log\n"+p[:15])
        self.assertEqual(list(frames(buffer)),[])
        buffer.extend(p[15:]+bad+packet(3))
        self.assertEqual([r[1] for r in frames(buffer)],[1,3])
        self.assertEqual(buffer,bytearray())
