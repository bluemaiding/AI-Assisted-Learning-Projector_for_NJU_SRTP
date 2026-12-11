import json,queue,sys,tempfile,time,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'host'))
from bringup.session import Session
from bringup.transport import Connection

class FakeSerial:
    def __init__(self,*args,**kwargs):self.q=queue.Queue();self.closed=False
    @property
    def in_waiting(self):return 0
    def read(self,n):
        try:return self.q.get(timeout=.01)
        except queue.Empty:return b''
    def write(self,b):
        f=b.decode().strip().split(',');rid=int(f[2]);cmd=f[3]
        if cmd=='PING':kind='PONG';data={}
        elif cmd=='INFO':kind='INFO';data={'boot':'b1','capacity_match':True}
        elif cmd=='STOP':kind='STOP';data={}
        else:kind='ERROR';data={'error':'fake rejects command'}
        self.q.put(('R,1,%d,%s,%s\n'%(rid,kind,json.dumps(data))).encode())
        return len(b)
    def close(self):self.closed=True

class TransportTests(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory();self.s=Session(Path(self.t.name),source='offline_test')
        self.c=Connection(self.s,serial_factory=FakeSerial);self.c.open('FAKE')
    def tearDown(self):self.c.close();self.s.close();self.t.cleanup()
    def test_info_and_matched_ping(self):
        self.assertTrue(self.c.request('INFO').data['capacity_match'])
        self.assertEqual(self.c.request('PING').kind,'PONG')
        self.assertEqual(len(self.s.snapshot()['ping_rtt_ms']),1)
    def test_device_error_not_success(self):
        with self.assertRaises(RuntimeError):self.c.request('SELFTEST')
    def test_close_is_idempotent(self):
        self.c.close();self.c.close();self.assertFalse(self.c.connected)
    def test_host_automatically_stops_preexisting_stream(self):
        self.assertEqual(self.c.reply_for(1).kind,'STOP')

class WrongKindSerial(FakeSerial):
    def write(self, b):
        f=b.decode().strip().split(',')
        if f[3]=='PING':
            self.q.put(('R,1,%s,STATUS,{}\n' % f[2]).encode())
            return len(b)
        return super().write(b)

class TransportSafetyTests(unittest.TestCase):
    def test_wrong_response_type_does_not_complete_successfully(self):
        with tempfile.TemporaryDirectory() as t:
            s=Session(Path(t), source='offline_test');c=Connection(s,WrongKindSerial)
            try:
                c.open('FAKE')
                with self.assertRaises(RuntimeError):c.request('PING')
            finally:c.close();s.close()
    def test_hardware_start_gate_exists_in_transport(self):
        with tempfile.TemporaryDirectory() as t:
            s=Session(Path(t));c=Connection(s,FakeSerial)
            try:
                c.open('FAKE')
                with self.assertRaises(RuntimeError):c.send('START',100,'drag')
            finally:c.close();s.close()

if __name__=='__main__':unittest.main()
