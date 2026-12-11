import json,sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'host'))
from bringup.session import Session

def response(kind,data,rid=1):
    return ('R,1,%d,%s,%s\n'%(rid,kind,json.dumps(data))).encode()
def event(seq=1,kind=2):
    return ('E,1,000000ab,%d,%d,512,384,%d,100\n'%(seq,seq*10000,kind)).encode()

class SessionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.s=Session(Path(self.tmp.name),source='offline_test')
    def tearDown(self): self.s.close();self.tmp.cleanup()
    def start(self): self.s.ingest(response('START',dict(run='000000ab',rate_hz=100,mode='drag',boot='00000001')))
    def test_partial_reset_clears_pressed_and_final_unverified(self):
        self.start();self.s.ingest(event());self.assertTrue(self.s.snapshot()['pressed'])
        self.s.ingest(response('BOOT',dict(boot='00000002'),0))
        r=self.s.snapshot();self.assertFalse(r['pressed']);self.assertIsNone(r['active_run'])
        self.assertEqual(r['runs'][0]['reason'],'device_reset')
        self.assertFalse(r['runs'][0]['final_counts_valid'])
    def test_stop_reconciles_tail(self):
        self.start();self.s.ingest(event())
        self.s.ingest(response('STOP',dict(run='000000ab',generated=3,sent=3,tx_dropped=0,missed_periods=0)))
        r=self.s.snapshot();self.assertFalse(r['pressed']);self.assertIsNone(r['active_run'])
        self.assertEqual(r['runs'][0]['transport_unreceived'],2)
    def test_duplicate_does_not_redraw_and_display_sampling_separate(self):
        self.start();self.s.ingest(event()+event()+event(2,1)+event(3,3))
        self.s.take_visual();r=self.s.snapshot()
        self.assertEqual(r['runs'][0]['duplicates'],1)
        self.assertEqual(r['runs'][0]['unique_received'],3)
        self.assertEqual(r['display_sampled_out'],2)
    def test_errors_and_noise_preserved_in_export(self):
        self.s.ingest(b'ROM boot\nE,9,bad\n')
        path=self.s.export()
        r=json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual(r['noise_lines'],1);self.assertEqual(r['parse_errors'],1)
        self.assertEqual(r['source'],'offline_test')
        self.assertIn('E,9,bad',self.s.csv_path.read_text(encoding='utf-8-sig'))
    def test_new_run_does_not_mix_old(self):
        self.start();self.s.ingest(event())
        self.s.ingest(response('START',dict(run='000000ac',rate_hz=50,mode='tap',boot='00000001')))
        self.s.ingest(event(2,3))
        r=self.s.snapshot();self.assertEqual(r['runs'][-1]['unique_received'],0)
        self.assertEqual(r['orphan_events'],1)
    def test_disconnect_clears_pressed(self):
        self.start();self.s.ingest(event());self.s.close()
        r=self.s.snapshot();self.assertFalse(r['pressed']);self.assertIsNone(r['active_run'])
        self.assertEqual(r['runs'][0]['reason'],'disconnected')

if __name__=='__main__':unittest.main()
