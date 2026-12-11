"""Offline UI/host smoke-test ONLY. This is NOT a firmware emulator or board test."""
import json
import math
import time
from .protocol import command

class DemoSerial:
    def __init__(self,port='OFFLINE'):
        self.buffer=bytearray();self.active=False;self.run=0xd0000000
        self.rate=100;self.mode='drag';self.seq=0;self.next=0.;self.missed=0
    def _response(self,rid,kind,data):
        self.buffer.extend(('R,1,%d,%s,%s\n'%(rid,kind,json.dumps(data,separators=(',',':')))).encode())
    def _status(self):
        return dict(run=f'{self.run:08x}',boot='d00b0001',running=self.active,rate_hz=self.rate,
                    mode=self.mode,generated=self.seq,sent=self.seq,tx_dropped=0,
                    missed_periods=self.missed,simulation=True)
    def write(self,raw):
        f=raw.decode().strip().split(',');rid=int(f[2]);op=f[3]
        if op=='INFO':
            self._response(rid,'INFO',dict(boot='d00b0001',chip='OFFLINE SOFTWARE MODEL',
                capacity_match=None,flash_bytes=None,psram_bytes=None,simulation=True,
                note='No hardware connected; capacities not measured'))
        elif op=='SELFTEST':self._response(rid,'SELFTEST',dict(ok=None,not_executed=True,note='No physical PSRAM tested'))
        elif op=='START':
            self.rate=int(f[4]);self.mode=f[5];self.seq=0;self.missed=0;self.run+=1
            self.active=True;self.next=time.monotonic()+1/self.rate
            self._response(rid,'START',self._status())
        elif op in ('STOP','STATUS'):
            if op=='STOP':self.active=False
            self._response(rid,op,self._status())
        elif op=='PING':self._response(rid,'PONG',{})
        return len(raw)
    def _produce(self):
        now=time.monotonic()
        if self.active and now>=self.next:
            slots=int((now-self.next)*self.rate)+1;self.next+=slots/self.rate;self.missed+=slots-1
            i=self.seq;self.seq+=1
            if self.mode=='tap':
                k=i%self.rate;x,y=512,384
                kind=2 if k==0 else 3 if k==self.rate//2 else 1 if k<self.rate//2 else 0
            else:
                n=2*self.rate;k=i%n;phase=2*math.pi*k/(n-1)
                x,y=512+int(100*math.cos(phase)),384+int(100*math.sin(phase))
                kind=2 if k==0 else 3 if k==n-1 else 1
            self.buffer.extend((f'E,1,{self.run:08x},{self.seq},{int(now*1e6)},{x},{y},{kind},100\n').encode())
    @property
    def in_waiting(self):self._produce();return len(self.buffer)
    def read(self,n):
        self._produce()
        if not self.buffer:time.sleep(.001);return b''
        data=bytes(self.buffer[:n]);del self.buffer[:n];return data
    def close(self):self.active=False
