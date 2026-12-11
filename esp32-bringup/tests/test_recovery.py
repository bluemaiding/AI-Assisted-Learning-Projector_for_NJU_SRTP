"""Recovery tests use software ports; no device enumeration/opening occurs."""
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'host'))
from bringup.demo import DemoSerial
from bringup.session import Session
from bringup.transport import Connection

class PausableSerial(DemoSerial):
    paused=False
    def _produce(self):
        if not self.paused:super()._produce()

class RecoveryTests(unittest.TestCase):
    def wait(self,predicate,seconds=2):
        end=time.monotonic()+seconds
        while time.monotonic()<end:
            if predicate():return
            time.sleep(.005)
        self.fail('recovery test timeout')
    def test_data_stall_releases_pressed_and_never_verifies_final(self):
        with tempfile.TemporaryDirectory() as t:
            s=Session(Path(t),'offline_test');c=Connection(s,PausableSerial)
            try:
                c.open('OFFLINE');c.request('START',100,'drag')
                self.wait(lambda:s.pressed)
                c.ser.paused=True;c.last_data=time.monotonic()-4
                self.wait(lambda:s.active is None)
                result=s.snapshot()
                self.assertFalse(result['pressed'])
                self.assertFalse(result['runs'][0]['final_counts_valid'])
                self.assertEqual(result['runs'][0]['reason'],'data_timeout')
            finally:c.close();s.close()
    def test_boot_cancels_running_state_and_requests_info(self):
        with tempfile.TemporaryDirectory() as t:
            s=Session(Path(t),'offline_test');c=Connection(s,DemoSerial)
            try:
                c.open('OFFLINE');c.request('START',100,'drag')
                self.wait(lambda:s.pressed)
                c.ser.active=False
                c.ser.buffer.extend(b'R,1,0,BOOT,{"boot":"newboot"}\n')
                self.wait(lambda:s.active is None and c.handshake)
                self.assertFalse(s.pressed)
                self.assertIsNone(s.selftest)
                self.assertEqual(s.snapshot()['runs'][0]['reason'],'device_reset')
            finally:c.close();s.close()
    def test_manual_reconnect_new_session_can_start_again(self):
        with tempfile.TemporaryDirectory() as t:
            for _ in range(2):
                s=Session(Path(t),'offline_test');c=Connection(s,DemoSerial)
                try:
                    c.open('OFFLINE');c.request('START',50,'tap')
                    self.wait(lambda:s.pressed)
                    c.request('STOP')
                    self.assertFalse(s.pressed)
                    self.assertTrue(s.snapshot()['runs'][0]['final_counts_valid'])
                finally:c.close();s.close()

if __name__=='__main__':unittest.main()
