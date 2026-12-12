"""自动候选接入坐标链路；合成图只验证几何与来源，不评价检测准确率。"""
import importlib.util
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

import cv2
import numpy as np

from pipeline import load_run, read_image, run_batch


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / '中文 原照片.png'
        self.image = np.random.default_rng(8).integers(0, 256, (160, 220, 3), dtype=np.uint8)
        cv2.imencode('.png', self.image)[1].tofile(self.source)
        self.quad = [[20, 20], [180, 20], [180, 140], [20, 140]]
        fake = lambda img: SimpleNamespace(quad=np.array(self.quad, float),
                    reason='candidate_not_semantic_orientation', diagnostics={})
        self.report = run_batch([self.source], self.root/'检测结果', detector=fake)
        self.item = load_run(self.report)['items'][0]

    def model(self, **kwargs):
        self.assertIsNotNone(importlib.util.find_spec('selection'), '尚未接通自动候选到纸面选区')
        from selection import PaperSelection
        return PaperSelection.from_detection(self.item, self.report, **kwargs)

    def test_translation_warp_and_roi_pixels_match_independent_slicing(self):
        model = self.model(page_size=(161, 121))
        np.testing.assert_array_equal(model.rectified, self.image[20:141, 20:181])
        model.set_roi((70, 80, 10, 30))  # 反向拖动也应规范化。
        np.testing.assert_allclose(model.image_points(), [[30,50],[90,50],[90,100],[30,100]], atol=1e-7)
        output = model.export(self.root/'选区')
        np.testing.assert_array_equal(read_image(output/'roi.png'), self.image[50:101,30:91])

    def test_auto_size_is_not_a4_and_is_bounded(self):
        model = self.model()
        w, h = model.mapping.page_size
        self.assertGreater(w, h)
        self.assertLessEqual(max(w,h), 1800)
        np.testing.assert_allclose(model.mapping.to_page(self.quad),
                                  [[0,0],[w-1,0],[w-1,h-1],[0,h-1]], atol=1e-7)

    def test_independent_projective_formula_not_just_inverse_roundtrip(self):
        matrix = np.array([[1.1,.05,25],[.02,1.05,22],[.0007,.0002,1.]])
        page = np.array([[0,0],[100,0],[100,80],[0,80]], float)
        homogeneous = np.c_[page,np.ones(4)] @ matrix.T
        self.item['quad_image_px'] = (homogeneous[:,:2]/homogeneous[:,2:]).tolist()
        model = self.model(page_size=(101,81))
        model.set_roi((10,15,70,60))
        points = np.array([[10,15],[70,15],[70,60],[10,60]],float)
        expected = np.c_[points,np.ones(4)] @ matrix.T
        np.testing.assert_allclose(model.image_points(), expected[:,:2]/expected[:,2:], atol=1e-7)

    def test_export_has_crop_transform_source_provenance_and_no_accuracy_claim(self):
        model = self.model(page_size=(161,121))
        before = self.source.read_bytes(), self.report.read_bytes()
        model.set_roi((10.2,30.3,70.6,80.4))
        out = model.export(self.root/'选区')
        payload = json.loads((out/'selection.json').read_text(encoding='utf-8'))
        self.assertEqual(payload['schema'], 'paper-selection/1')
        self.assertEqual(payload['corner_source'], 'automatic_candidate')
        self.assertIsNone(payload['paper_size_mm'])
        self.assertFalse(payload['validation']['physical_projection_tested'])
        self.assertFalse(payload['validation']['corner_accuracy_measured'])
        self.assertEqual(payload['roi']['crop_box_page_px_xyxy_exclusive'], [10,30,72,82])
        self.assertEqual(payload['roi']['crop_size_px'], [62,52])
        crop_to_image = np.array(payload['H_crop_to_image'])
        point = crop_to_image @ [0,0,1]
        np.testing.assert_allclose(point[:2]/point[2], [30,50], atol=1e-7)
        self.assertEqual((self.source.read_bytes(),self.report.read_bytes()), before)
        self.assertEqual({p.name for p in out.iterdir()},
                         {'roi.png','rectified.png','rectified_overlay.png','source_overlay.png','selection.json'})

    def test_rotation_clears_roi_and_four_turns_restore_geometry(self):
        model = self.model(page_size=(161,121))
        original = model.rectified.copy()
        model.set_roi((10,20,40,60))
        model.rotate_clockwise()
        self.assertIsNone(model.roi)
        self.assertEqual(model.mapping.page_size, (121,161))
        np.testing.assert_array_equal(model.rectified, cv2.rotate(original, cv2.ROTATE_90_CLOCKWISE))
        for _ in range(3): model.rotate_clockwise()
        self.assertEqual(model.rotation_quarters, 0)
        np.testing.assert_array_equal(model.rectified, original)

    def test_load_recomputes_matrices_and_preserves_rotation_and_roi(self):
        model = self.model(page_size=(161,121))
        model.rotate_clockwise(); model.set_roi((10,20,60,100))
        out = model.export(self.root/'选区')
        record = out/'selection.json'
        payload = json.loads(record.read_text(encoding='utf-8'))
        payload['H_page_to_image'] = [[0]*3]*3  # 不信保存的矩阵。
        record.write_text(json.dumps(payload),encoding='utf-8')
        restored = type(model).load(record)
        self.assertEqual(restored.rotation_quarters,1)
        np.testing.assert_array_equal(restored.rectified,model.rectified)
        np.testing.assert_allclose(restored.image_points(),model.image_points(),atol=1e-7)
        self.assertNotEqual(restored.export(self.root/'选区'),out)

    def test_miss_partial_bad_size_and_changed_source_are_rejected(self):
        for changes in ({'quad_image_px':None}, {'status':'error'},
                        {'status':'partial_page_needs_review','is_full_page_candidate':False},
                        {'size_px':[1,1]}, {'quad_image_px':[[0,0]]*4}):
            with self.subTest(changes=changes):
                old = self.item.copy(); self.item.update(changes)
                with self.assertRaises(ValueError): self.model()
                self.item = old
        model = self.model(); model.set_roi((10,20,40,60))
        self.source.write_bytes(b'changed')
        with self.assertRaises(ValueError): model.export(self.root/'选区')
        self.assertFalse((self.root/'选区').exists())
        with self.assertRaises(ValueError): self.model()

    def test_empty_invalid_or_cleared_roi_cannot_be_exported(self):
        model = self.model(page_size=(161,121))
        with self.assertRaises(ValueError): model.export(self.root/'选区')
        for box in ((1,1,1,8),(-1,0,10,20),(0,0,161,120),(0,0,float('nan'),20)):
            with self.subTest(box=box), self.assertRaises(ValueError): model.set_roi(box)
        model.set_roi((10,20,40,60)); model.clear_roi()
        self.assertIsNone(model.image_points())
        with self.assertRaises(ValueError): model.export(self.root/'选区')

    def test_corrupt_or_changed_source_replay_is_rejected(self):
        model = self.model(); model.set_roi((10,20,40,60))
        out = model.export(self.root/'选区')
        record = out/'selection.json'
        payload = json.loads(record.read_text(encoding='utf-8'))
        payload['roi']['box_page_px'] = [-100,0,20,30]
        record.write_text(json.dumps(payload),encoding='utf-8')
        with self.assertRaises(ValueError): type(model).load(record)
        self.source.write_bytes(b'changed')
        with self.assertRaises(ValueError): type(model).load(record)


if __name__ == '__main__': unittest.main(verbosity=2)
