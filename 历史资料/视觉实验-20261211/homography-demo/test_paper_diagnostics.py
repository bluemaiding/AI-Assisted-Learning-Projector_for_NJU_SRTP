"""诊断器只观察，不把临时门槛或探针残留到原算法。"""
import sys
from types import SimpleNamespace
import unittest

import numpy as np

from diagnose_paper_review import inspect_run


class DiagnosticTests(unittest.TestCase):
    def make_bench(self, fail=False):
        bench = SimpleNamespace(TR_MIN_STRENGTH=3.0, TR_SIDES=[('old', 1)])
        def text_refine(image):
            blk = np.array([[1, 1], [8, 1], [8, 9], [1, 9]])
            if fail:
                raise RuntimeError('probe failure')
            bench.TR_SIDES.append((bench.TR_MIN_STRENGTH, 12))
            return blk
        bench.text_refine = text_refine
        return bench

    def test_original_output_and_trace_preserved(self):
        bench = self.make_bench()
        report = inspect_run(bench, np.zeros((10, 10, 3), np.uint8))
        self.assertEqual(report['status'], 'candidate')
        self.assertEqual(report['coarse_quad'], [[1, 1], [8, 1], [8, 9], [1, 9]])
        self.assertEqual(bench.TR_SIDES, [('old', 1)])

    def test_temporary_threshold_is_restored(self):
        bench = self.make_bench()
        report = inspect_run(bench, None, strength_override=0.0)
        self.assertEqual(report['side_strengths'], [[0.0, 12]])
        self.assertEqual(bench.TR_MIN_STRENGTH, 3.0)

    def test_threshold_profile_and_diagnostics_restored_after_exception(self):
        bench = self.make_bench(fail=True)
        before = sys.getprofile()
        report = inspect_run(bench, None, strength_override=0.0)
        self.assertIn('probe failure', report['error'])
        self.assertEqual(report['status'], 'error')
        self.assertEqual(bench.TR_MIN_STRENGTH, 3.0)
        self.assertEqual(bench.TR_SIDES, [('old', 1)])
        self.assertIs(sys.getprofile(), before)


if __name__ == '__main__':
    unittest.main(verbosity=2)
