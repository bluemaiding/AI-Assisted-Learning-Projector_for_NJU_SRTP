import json, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'host'))
from bringup.session import Session
from bringup.workflow import start_blocker, evaluate

def response(kind, **data):
    return ('R,1,1,%s,%s\n' % (kind, json.dumps(data))).encode()

class ReadinessTests(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.s = Session(Path(self.t.name))
    def tearDown(self):
        self.s.close(); self.t.cleanup()
    def ready(self):
        self.s.ingest(response('INFO', boot='a', capacity_match=True))
        self.s.ingest(response('SELFTEST', ok=True))
    def test_hardware_start_requires_both_checks(self):
        self.assertIsNotNone(start_blocker(self.s))
        self.s.ingest(response('INFO', boot='a', capacity_match=True))
        self.assertIsNotNone(start_blocker(self.s))
        self.s.ingest(response('SELFTEST', ok=True))
        self.assertIsNone(start_blocker(self.s))
    def test_boot_invalidates_previous_selftest(self):
        self.ready(); self.s.ingest(response('BOOT', boot='b'))
        self.assertIsNone(self.s.snapshot()['selftest'])
        self.assertIsNone(self.s.snapshot()['device_info'])
        self.assertIsNotNone(start_blocker(self.s))
    def test_changed_boot_in_info_also_invalidates_selftest(self):
        self.ready(); self.s.ingest(response('INFO', boot='b', capacity_match=True))
        self.assertIsNotNone(start_blocker(self.s))
    def test_disconnect_invalidates_readiness(self):
        self.ready(); self.s.interrupt('disconnected')
        self.assertIsNotNone(start_blocker(self.s))
    def test_offline_never_claims_hardware_pass(self):
        self.s.source='offline_test'
        result=evaluate(self.s.snapshot())
        self.assertFalse(result['hardware_pass'])
    def test_invalid_start_is_not_an_active_run(self):
        self.s.ingest(response('START', run='not-a-run', rate_hz=100))
        self.assertIsNone(self.s.snapshot()['active_run'])
        self.assertEqual(self.s.snapshot()['parse_errors'], 1)

    def test_completed_run_keeps_preflight_evidence_after_disconnect(self):
        self.ready()
        self.s.ingest(response('START', run='000000ab', rate_hz=100))
        self.s.ingest(b'E,1,000000ab,1,10000,512,384,2,100\n')
        self.s.ingest(response('STOP', run='000000ab', generated=1, sent=1, tx_dropped=0, missed_periods=0))
        self.s.interrupt('disconnected')
        # This is a constructed assertion of the evaluator, NOT a physical hardware result.
        self.assertTrue(evaluate(self.s.snapshot())['hardware_pass'])
        self.assertIsNotNone(start_blocker(self.s))
    def test_interrupted_profile_not_pass_even_if_stop_counts_are_valid(self):
        self.ready()
        self.s.ingest(response('START', run='000000ab', rate_hz=100))
        self.s.ingest(b'E,1,000000ab,1,10000,512,384,2,100\n')
        self.s.ingest(response('STOP', run='000000ab', generated=1, sent=1, tx_dropped=0, missed_periods=0))
        self.s.metadata['execution_complete']=False
        self.assertFalse(evaluate(self.s.snapshot())['hardware_pass'])

if __name__ == '__main__': unittest.main()
