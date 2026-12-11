"""离线测试：数值自洽不等于四角准确，更不等于真实投影精度。"""
import json
from pathlib import Path
import tempfile
import unittest

import cv2
import numpy as np

from paper_mapping.geometry import Mapping, ViewTransform, transform_points
from paper_mapping.session import Session, replay


class GeometryTests(unittest.TestCase):
    def setUp(self):
        self.quad = np.array([[40, 30], [540, 60], [510, 730], [20, 700]], float)
        self.mapping = Mapping(self.quad, (600, 800))

    def test_corners_map_to_page_pixel_endpoints(self):
        np.testing.assert_allclose(self.mapping.to_page(self.quad),
                                   [[0, 0], [839, 0], [839, 1187], [0, 1187]], atol=1e-7)

    def test_inverse_returns_source_corners(self):
        np.testing.assert_allclose(self.mapping.to_image(
            [[0, 0], [839, 0], [839, 1187], [0, 1187]]), self.quad, atol=1e-7)

    def test_interior_roundtrip(self):
        points = np.random.default_rng(9).uniform([0, 0], [839, 1187], (200, 2))
        np.testing.assert_allclose(self.mapping.to_page(self.mapping.to_image(points)), points, atol=1e-7)

    def test_independent_known_projective_transform(self):
        # 独立公式给期望值，避免只拿 H 和 H^-1 相互验证。
        matrix = np.array([[1.2, .08, 40], [.03, 1.1, 30], [.0003, .0001, 1.]])
        page = np.array([[0, 0], [839, 0], [839, 1187], [0, 1187]], float)
        h = np.c_[page, np.ones(4)] @ matrix.T
        quad = h[:, :2] / h[:, 2:]
        mapping = Mapping(quad, (1300, 1600))
        test_page = np.array([[100, 200], [500, 900], [420, 594]], float)
        expected_h = np.c_[test_page, np.ones(3)] @ matrix.T
        expected = expected_h[:, :2] / expected_h[:, 2:]
        np.testing.assert_allclose(mapping.to_image(test_page), expected, atol=1e-4)

    def test_semantic_start_corner_is_not_auto_sorted(self):
        # 横拍时印刷左上不一定在图像左上；调用方给出的起点必须保留。
        mapping = Mapping(np.roll(self.quad, -1, axis=0), (600, 800))
        np.testing.assert_allclose(mapping.to_page([self.quad[1]]), [[0, 0]], atol=1e-7)

    def test_warp_pixels_match_independent_translation_crop(self):
        image = np.random.default_rng(6).integers(0, 256, (800, 600, 3), dtype=np.uint8)
        mapping = Mapping([[40, 50], [140, 50], [140, 250], [40, 250]],
                          (600, 800), (101, 201))
        # 独立切片作参考，同时检查 warp 的方向、输出大小和 W-1/H-1 端点。
        np.testing.assert_array_equal(mapping.warp(image), image[50:251, 40:141])

    def test_crossed_reversed_collinear_and_outside_quads_rejected(self):
        for quad in [self.quad[[0, 2, 1, 3]], self.quad[::-1],
                     [[0, 0], [1, 1], [2, 2], [3, 3]],
                     [[-1, 0], [540, 60], [510, 730], [20, 700]],
                     [[0, 0], [600, 0], [599, 799], [0, 799]],
                     [[0, 0], [1, 1], [float('nan'), 2], [0, 4]]]:
            with self.subTest(quad=quad), self.assertRaises(ValueError):
                Mapping(quad, (600, 800))

    def test_bad_sizes_rejected(self):
        for image_size, page_size in [((0, 800), (840, 1188)),
                                       ((600, 800), (1, 20)),
                                       ((600, 800), (840.5, 1188)),
                                       ((600, 800), (99999, 1188))]:
            with self.subTest(page=page_size), self.assertRaises(ValueError):
                Mapping(self.quad, image_size, page_size)

    def test_invalid_point_and_horizon_rejected(self):
        for points in [[[float('nan'), 1]], [1, 2, 3]]:
            with self.assertRaises(ValueError):
                self.mapping.to_page(points)
        with self.assertRaises(ValueError):
            transform_points([[0, 3]], np.array([[1, 0, 0], [0, 1, 0], [1, 0, 0]]))

    def test_roi_reverse_drag_is_normalized(self):
        np.testing.assert_allclose(self.mapping.roi_points((400, 600, 100, 200)),
                                   [[100, 200], [400, 200], [400, 600], [100, 600]])

    def test_roi_invalid_rejected(self):
        for box in [(1, 1, 1, 10), (-1, 0, 20, 20), (0, 0, 840, 1187)]:
            with self.assertRaises(ValueError):
                self.mapping.roi_points(box)


class DisplayTests(unittest.TestCase):
    def test_letterbox_rejects_margin(self):
        view = ViewTransform((3000, 4000), (600, 600))
        self.assertEqual(view.draw_size, (450, 600))
        self.assertEqual(view.offset, (75, 0))
        self.assertIsNone(view.to_image((50, 200)))
        np.testing.assert_allclose(view.to_image((75, 0)), (0, 0))

    def test_resize_roundtrip_and_clamped_drag(self):
        for size in [(600, 700), (1300, 500), (1, 1)]:
            view = ViewTransform((3000, 4000), size)
            point = (1700, 2900)
            np.testing.assert_allclose(view.to_image(view.to_view(point)), point, atol=1e-9)
            np.testing.assert_allclose(view.to_image((-100, 99999), clamp=True), (0, 3999))


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / '中文 素材.png'
        image = np.full((800, 600, 3), 200, np.uint8)
        cv2.rectangle(image, (150, 250), (450, 450), (40, 70, 120), -1)
        cv2.imencode('.png', image)[1].tofile(self.path)
        self.session = Session(self.path)
        self.quad = [[40, 30], [540, 60], [510, 730], [20, 700]]

    def ready(self):
        self.session.set_quad(self.quad)
        self.session.set_roi((100, 200, 400, 600))

    def test_fourth_point_builds_mapping_and_undo_clears_roi(self):
        for p in self.quad:
            self.session.add_corner(p)
        self.assertIsNotNone(self.session.mapping)
        self.assertEqual(self.session.rectified.shape[:2], (1188, 840))
        self.session.set_roi((100, 200, 400, 600))
        self.session.undo_corner()
        self.assertEqual(len(self.session.corners), 3)
        self.assertIsNone(self.session.mapping)
        self.assertIsNone(self.session.roi)

    def test_invalid_fourth_click_retains_first_three(self):
        for p in self.quad[:3]:
            self.session.add_corner(p)
        with self.assertRaises(ValueError):
            self.session.add_corner(self.quad[1])
        self.assertEqual(len(self.session.corners), 3)

    def test_corner_edit_invalidates_old_selection(self):
        self.ready()
        self.session.move_corner(0, (45, 35))
        self.assertIsNone(self.session.roi)
        np.testing.assert_allclose(self.session.mapping.quad[0], (45, 35))

    def test_invalid_edit_does_not_mutate_previous_state(self):
        self.ready()
        with self.assertRaises(ValueError):
            self.session.move_corner(0, self.quad[2])
        np.testing.assert_allclose(self.session.mapping.quad, self.quad)
        self.assertIsNotNone(self.session.roi)

    def test_fifth_point_and_premature_roi_and_export_rejected(self):
        with self.assertRaises(ValueError):
            self.session.set_roi((1, 2, 30, 40))
        with self.assertRaises(ValueError):
            self.session.export(self.root / 'runs')
        self.ready()
        with self.assertRaises(ValueError):
            self.session.add_corner((10, 20))

    def test_export_has_explicit_coordinates_and_no_claim_of_mm_accuracy(self):
        self.ready()
        out = self.session.export(self.root / 'runs')
        data = json.loads((out / 'session.json').read_text(encoding='utf-8'))
        self.assertEqual(data['schema'], 'paper-mapping/1')
        self.assertEqual(data['corner_source'], 'manual')
        self.assertIsNone(data['paper_size_mm'])
        self.assertFalse(data['validation']['physical_projection_tested'])
        np.testing.assert_allclose(data['roi']['normalized'],
            np.array([[100, 200], [400, 200], [400, 600], [100, 600]]) / [839, 1187])
        self.assertLess(data['validation']['numerical_roundtrip_max_page_px'], 1e-7)
        self.assertEqual({p.name for p in out.iterdir()},
            {'source_overlay.png', 'rectified.png', 'rectified_overlay.png', 'roi.png', 'session.json'})
        overlay = cv2.imdecode(np.fromfile(out/'source_overlay.png', np.uint8), 1)
        np.testing.assert_array_equal(overlay[0, 0], self.session.image[0, 0])

    def test_export_is_non_overwriting_and_preserves_source(self):
        before = self.path.read_bytes()
        self.ready()
        a = self.session.export(self.root / 'runs')
        b = self.session.export(self.root / 'runs')
        self.assertNotEqual(a, b)
        self.assertEqual(self.path.read_bytes(), before)

    def test_four_corners_can_be_saved_and_replayed_without_roi(self):
        self.session.set_quad(self.quad)
        out = self.session.export(self.root / 'corners-only')
        data = json.loads((out/'session.json').read_text(encoding='utf-8'))
        self.assertIsNone(data['roi'])
        self.assertFalse((out/'roi.png').exists())
        restored = Session.load(out/'session.json')
        np.testing.assert_allclose(restored.corners, self.quad)
        self.assertIsNone(restored.roi)
        replayed = replay(out/'session.json', self.root/'replayed')
        self.assertIsNone(json.loads((replayed/'session.json').read_text(encoding='utf-8'))['roi'])

    def test_replay_recomputes_coordinates_not_saved_matrices(self):
        self.ready()
        out = self.session.export(self.root / 'runs')
        payload = json.loads((out/'session.json').read_text(encoding='utf-8'))
        payload['H_image_to_page'] = np.zeros((3, 3)).tolist()
        (out/'session.json').write_text(json.dumps(payload), encoding='utf-8')
        replayed = replay(out/'session.json', self.root/'replayed')
        b = json.loads((replayed/'session.json').read_text(encoding='utf-8'))
        np.testing.assert_allclose(b['roi']['image_px'], payload['roi']['image_px'])

    def test_replay_refuses_changed_source_and_unsupported_schema(self):
        self.ready()
        out = self.session.export(self.root / 'runs')
        self.path.write_bytes(self.path.read_bytes() + b'changed')
        with self.assertRaises(ValueError):
            replay(out/'session.json', self.root/'replayed')
        payload = json.loads((out/'session.json').read_text(encoding='utf-8'))
        payload['schema'] = 'unknown'
        (out/'session.json').write_text(json.dumps(payload), encoding='utf-8')
        with self.assertRaises(ValueError):
            replay(out/'session.json', self.root/'replayed')

    def test_confirmed_a4_adds_assumed_mm_not_measured_error(self):
        self.ready()
        self.session.confirm_a4 = True
        out = self.session.export(self.root / 'runs')
        data = json.loads((out/'session.json').read_text(encoding='utf-8'))
        self.assertEqual(data['paper_size_mm'], [210, 297])
        np.testing.assert_allclose(data['roi']['assumed_mm'],
                                   np.array(data['roi']['normalized']) * [210, 297])
        self.assertFalse(data['validation']['physical_projection_tested'])

    def test_new_session_has_no_old_corners_or_roi(self):
        self.ready()
        fresh = Session(self.path)
        self.assertEqual(fresh.corners, [])
        self.assertIsNone(fresh.roi)
        self.assertFalse(fresh.confirm_a4)


if __name__ == '__main__':
    unittest.main(verbosity=2)
