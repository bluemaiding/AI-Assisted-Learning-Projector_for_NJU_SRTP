"""文件输入输出测试，不把人为生成的候选当成真实检测效果。"""
import importlib.util
import json
from pathlib import Path
import tempfile
import threading
import unittest
from types import SimpleNamespace

import cv2
import numpy as np


class PipelineTests(unittest.TestCase):
    def module(self):
        self.assertIsNotNone(importlib.util.find_spec('pipeline'), '缺少图片到框图的统一接口')
        import pipeline
        return pipeline

    def make_image(self, path):
        image = np.full((160, 220, 3), 180, np.uint8)
        ok, encoded = cv2.imencode('.png', image)
        self.assertTrue(ok); encoded.tofile(path)
        return image

    def fake(self, image):
        return SimpleNamespace(quad=np.array([[20,20],[180,20],[180,140],[20,140]],float),
                               reason='candidate_not_semantic_orientation', diagnostics={'score': 2.0})

    def test_single_image_output_quad_and_source_are_preserved(self):
        p = self.module()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); source=root/'中文 图片.png'; image=self.make_image(source)
            before=source.read_bytes()
            report_path=p.run_batch([source],root/'输出',detector=self.fake)
            report=p.load_run(report_path)
            self.assertTrue(report['complete']); self.assertEqual(report['processed'],1)
            item=report['items'][0]
            self.assertEqual(item['quad_image_px'][0],[20.,20.])
            self.assertIsNone(item['paper_size_mm'])
            overlay=p.read_image(report_path.parent/item['overlay'])
            self.assertEqual(overlay.shape,image.shape)
            self.assertFalse(np.array_equal(image,overlay))
            self.assertEqual(source.read_bytes(),before)

    def test_miss_outputs_unframed_image_without_reusing_previous_quad(self):
        p=self.module()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); source=root/'a.png'; image=self.make_image(source)
            miss=lambda img: SimpleNamespace(quad=None,reason='insufficient_text_evidence',diagnostics={})
            path=p.run_batch([source],root/'results',detector=miss)
            item=p.load_run(path)['items'][0]
            self.assertIsNone(item['quad_image_px'])
            self.assertFalse(item['is_full_page_candidate'])
            np.testing.assert_array_equal(p.read_image(path.parent/item['overlay']),image)

    def test_corrupt_image_is_recorded_and_remaining_images_continue(self):
        p=self.module()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); bad=root/'坏图.jpg'; bad.write_bytes(b'not an image')
            good=root/'good.png'; self.make_image(good)
            path=p.run_batch([bad,good],root/'out',detector=self.fake)
            report=p.load_run(path)
            self.assertEqual(report['processed'],2)
            self.assertEqual(report['items'][0]['status'],'error')
            self.assertEqual(report['items'][1]['status'],'candidate_not_semantic_orientation')

    def test_invalid_quad_is_not_drawn_and_partial_is_not_full_page(self):
        p=self.module()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); source=root/'a.png'; self.make_image(source)
            for quad in (np.zeros((3,2)),np.full((4,2),np.nan),
                         np.array([[0,0],[300,0],[300,100],[0,100]]),
                         np.array([[20,20],[180,140],[180,20],[20,140]])):
                detector=lambda img,q=quad: SimpleNamespace(quad=q,reason='candidate_not_semantic_orientation',diagnostics={})
                item=p.load_run(p.run_batch([source],root/'out',detector=detector))['items'][0]
                self.assertEqual(item['status'],'error'); self.assertIsNone(item['overlay'])
            partial=lambda img: SimpleNamespace(quad=self.fake(img).quad,reason='partial_page_needs_review',diagnostics={})
            item=p.load_run(p.run_batch([source],root/'out',detector=partial))['items'][0]
            self.assertFalse(item['is_full_page_candidate'])

    def test_repeated_runs_do_not_overwrite_and_cancellation_is_explicit(self):
        p=self.module()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); source=root/'a.png'; self.make_image(source)
            one=p.run_batch([source],root/'out',detector=self.fake)
            two=p.run_batch([source],root/'out',detector=self.fake)
            self.assertNotEqual(one,two)
            event=threading.Event(); event.set()
            report=p.load_run(p.run_batch([source],root/'out',detector=self.fake,cancel=event))
            self.assertFalse(report['complete']); self.assertEqual(report['processed'],0)

    def test_selection_reads_only_images_and_empty_selection_is_rejected(self):
        p=self.module()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); self.make_image(root/'a.png')
            (root/'notes.txt').write_text('do not detect',encoding='utf-8')
            self.assertEqual(p.image_files(root),[root/'a.png'])
            with self.assertRaises(ValueError): p.run_batch([],root/'out')

    def test_relative_sources_are_resolved_from_report_and_hash_is_checked(self):
        p=self.module()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); source=root/'a.png'; self.make_image(source)
            path=p.run_batch([source],root/'out',detector=self.fake)
            item=p.load_run(path)['items'][0]
            self.assertEqual(p.source_for(item,path),source)
            source.write_bytes(b'changed')
            with self.assertRaises(ValueError): p.source_for(item,path)


if __name__=='__main__': unittest.main(verbosity=2)
