"""Capture raw paired MPU6500 samples from V1 over USB serial (pyserial)."""
import argparse
import binascii
import csv
from pathlib import Path
import struct
import time
import serial

MAGIC = b'\xa5\x5a'
FRAME = struct.Struct('<IIB6h')


def packets(buffer):
    while True:
        start = buffer.find(MAGIC)
        if start < 0:
            buffer[:] = buffer[-1:]
            return
        del buffer[:start]
        if len(buffer) < 25:
            return
        payload = bytes(buffer[2:23])
        expected = int.from_bytes(buffer[23:25], 'little')
        if binascii.crc_hqx(payload, 0xffff) != expected:
            del buffer[0]
            continue
        del buffer[:25]
        yield FRAME.unpack(payload)


def capture(port, duration, path):
    if duration <= 0:
        raise ValueError('Duration must be positive')
    with path.open('x',newline='',encoding='utf-8') as output, serial.Serial(port,115200,timeout=.1) as connection:
        writer=csv.writer(output)
        writer.writerow(['received_ns','sample_sequence','time_us','flags','s1x','s1y','s1z','s2x','s2y','s2z'])
        time.sleep(2)
        connection.reset_input_buffer()
        connection.write(b'r')
        deadline=time.monotonic()+duration
        buffer=bytearray()
        frames=gaps=0
        previous=None
        try:
            while time.monotonic()<deadline:
                buffer.extend(connection.read(max(1,min(4096,connection.in_waiting))))
                for packet in packets(buffer):
                    seq=packet[0]
                    if previous is not None:
                        delta=(seq-previous)&0xffffffff
                        if delta > 0x80000000:
                            raise RuntimeError('Sample counter reset; start a new capture session')
                        gaps+=max(0,delta-1)
                    previous=seq
                    frames+=1
                    writer.writerow([time.time_ns(),*packet])
        finally:
            connection.write(b's')
        print(f'Frames={frames}, missing sequence numbers={gaps}; raw ADC counts at ±4 g')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('port')
    parser.add_argument('output',type=Path)
    parser.add_argument('--seconds',type=float,default=60)
    args=parser.parse_args()
    capture(args.port,args.seconds,args.output)
