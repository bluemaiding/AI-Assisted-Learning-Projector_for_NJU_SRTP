import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'host'))
from bringup.protocol import LineDecoder, Event, Response, Noise, Malformed
from bringup.stats import RunStats


def evt(seq=1, run='000000ab', t=10000, kind=1):
    return Event(run, seq, t, 512, 384, kind, 100)

class ProtocolTests(unittest.TestCase):
    def test_fragmented_multiple_lines(self):
        d = LineDecoder()
        self.assertEqual(d.feed(b'E,1,000000ab,1,100'), [])
        frames = d.feed(b'00,512,384,2,100\nE,1,000000ab,2,20000,513,384,3,100\r\n')
        self.assertEqual(frames, [evt(kind=2), Event('000000ab',2,20000,513,384,3,100)])
    def test_response_json_commas(self):
        f = LineDecoder().feed(b'R,1,2,INFO,{"flash":16,"psram":8}\n')[0]
        self.assertIsInstance(f, Response)
        self.assertEqual(f.data['psram'], 8)
    def test_noise_and_invalid_are_distinct(self):
        frames = LineDecoder().feed(b'ESP-ROM startup\nE,2,bad\n\xff\n')
        self.assertIsInstance(frames[0], Noise)
        self.assertIsInstance(frames[1], Malformed)
        self.assertIsInstance(frames[2], Noise)
    def test_range_checks(self):
        for s in [b'E,1,000000ab,0,10,0,0,1,100\n', b'E,1,000000ab,1,10,1024,0,1,100\n',
                  b'E,1,000000ab,1,10,0,0,4,100\n', b'E,1,000000ab,1,-1,0,0,1,100\n',
                  b'E,1,000000ab,1,10,0,0,1,101\n', b'R,1,1,INFO,[]\n']:
            self.assertIsInstance(LineDecoder().feed(s)[0], Malformed)
    def test_overlong_recovers_only_at_newline(self):
        d = LineDecoder(max_line=80)
        a = d.feed(b'E,' + b'x'*90)
        b = d.feed(b'garbage\nE,1,000000ab,1,10,0,0,1,100\n')
        self.assertEqual(sum(isinstance(x, Malformed) for x in a+b), 1)
        self.assertIsInstance(b[-1], Event)

class StatsTests(unittest.TestCase):
    def test_gaps_duplicates_reordering(self):
        s = RunStats('000000ab', 100)
        for i in [1, 3, 3, 2, 5]: s.add(evt(i, t=i*10000), i*.01)
        r=s.summary()
        self.assertEqual(r['unique_received'], 4)
        self.assertEqual(r['duplicates'], 1)
        self.assertEqual(r['out_of_order'], 1)
        self.assertEqual(r['sequence_gaps_observed'], 1)
        self.assertIsNone(r['transport_unreceived'])
    def test_stop_counts_include_missing_tail_and_board_drop(self):
        s = RunStats('000000ab',100)
        s.add(evt(1),1); s.add(evt(3,t=30000),1.02)
        s.finish({'run':'000000ab','generated':5,'sent':4,'tx_dropped':1,'missed_periods':2})
        r=s.summary()
        self.assertEqual(r['generated_unreceived'],3)
        self.assertEqual(r['transport_unreceived'],2)
        self.assertTrue(r['final_counts_valid'])
    def test_inconsistent_final_counts_not_pass(self):
        s=RunStats('000000ab',100); s.add(evt(),1)
        s.finish({'run':'000000ab','generated':0,'sent':0,'tx_dropped':0,'missed_periods':0})
        self.assertFalse(s.summary()['final_counts_valid'])
        self.assertIsNone(s.summary()['transport_unreceived'])
    def test_wrong_run_does_not_pollute(self):
        s=RunStats('000000ab',100)
        self.assertFalse(s.add(evt(run='000000ac'),1))
        self.assertEqual(s.summary()['unique_received'],0)
    def test_long_timestamp_and_no_cross_clock_latency(self):
        s=RunStats('000000ab',100)
        s.add(evt(t=2**32+100), 100)
        s.add(evt(2,t=2**32+10100),100.012)
        r=s.summary()
        self.assertAlmostEqual(r['board_interval_us']['mean'],10000)
        self.assertAlmostEqual(r['arrival_interval_us']['mean'],12000)
        self.assertNotIn('one_way_latency',r)
    def test_few_samples_safe(self):
        r=RunStats('000000ab',100).summary()
        self.assertEqual(r['board_interval_us']['count'],0)
        self.assertIsNone(r['board_interval_us']['p95'])

class RobustnessTests(unittest.TestCase):
    def test_missing_up_without_sequence_loss_is_lifecycle_error(self):
        s=RunStats('000000ab',100)
        s.add(evt(1,kind=2),1)
        s.add(evt(2,t=20000,kind=0),1.01)
        self.assertEqual(s.summary()['lifecycle_errors'],1)
    def test_sequence_ranges_match_reference_set(self):
        import random
        from bringup.stats import SequenceSet
        rng=random.Random(41);reference=set();observed=SequenceSet()
        for _ in range(2000):
            seq=rng.randrange(1,500)
            self.assertEqual(observed.add(seq),seq not in reference)
            reference.add(seq)
            self.assertEqual(observed.count,len(reference))
        self.assertEqual(sum(end-start+1 for start,end in observed.ranges),len(reference))
    def test_unknown_response_kind_is_malformed(self):
        self.assertIsInstance(LineDecoder().feed(b'R,1,1,FAKE,{}\n')[0],Malformed)

if __name__ == '__main__': unittest.main()

