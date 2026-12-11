"""只读结果窗口：自动展开不能偷用人工四角，部分出画必须提示。"""
import hashlib
import json
from pathlib import Path
import tempfile
import tkinter as tk
import unittest

import cv2
import numpy as np

from paper_detection_viewer import DetectionViewer, load_report


class DetectionViewerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='检测 对照 ')
        self.addCleanup(self.tmp.cleanup)
        self.folder=Path(self.tmp.name)
        self.image=self.folder/'中文 素材.png'
        cv2.imencode('.png',np.full((600,400,3),230,np.uint8))[1].tofile(self.image)
        entry={'image':str(self.image),'source_sha256':hashlib.sha256(self.image.read_bytes()).hexdigest(),
               'new':{'status':'candidate_not_semantic_orientation','quad_image_px':[[30,40],[360,45],[350,550],[40,550]],'elapsed_ms':200},
               'old':{'status':'not_detected','quad_image_px':None,'elapsed_ms':500},
               'manual_quad':[[10,10],[390,10],[390,590],[10,590]],'development_labeled':True}
        self.report={'schema':'paper-detector-evaluation/1','items':[entry]}

    def open_viewer(self):
        root=tk.Tk();self.root=root
        self.addCleanup(root.destroy)
        self.errors=[]
        root.report_callback_exception=lambda *a:self.errors.append(str(a))
        self.viewer=DetectionViewer(root,self.report)
        root.update()

    def test_new_quad_used_instead_of_human_and_old_miss_has_no_warp(self):
        self.open_viewer()
        self.assertTrue(self.viewer.right_is_automatic)
        np.testing.assert_allclose(self.viewer.active_quad,self.report['items'][0]['new']['quad_image_px'])
        self.viewer.mode.set('old');self.viewer.render();self.root.update()
        self.assertFalse(self.viewer.right_is_automatic)
        self.assertIn('未检出',self.viewer.status.get())
        self.assertEqual(self.errors,[])

    def test_partial_candidate_is_not_unfolded_as_complete_page(self):
        self.report['items'][0]['new']['status']='partial_page_needs_review'
        self.open_viewer()
        self.assertFalse(self.viewer.right_is_automatic)
        self.assertIn('人工确认',self.viewer.status.get())
        self.assertEqual(self.errors,[])

    def test_source_hash_mismatch_refused(self):
        file=self.folder/'结果.json'
        file.write_text(json.dumps(self.report),encoding='utf-8')
        self.assertEqual(len(load_report(file)['items']),1)
        self.image.write_bytes(self.image.read_bytes()+b'changed')
        with self.assertRaises(ValueError):
            load_report(file)

    def test_navigation_does_not_mutate_report(self):
        second=json.loads(json.dumps(self.report['items'][0]));second['new']['quad_image_px']=None
        second['new']['status']='no_page_boundary_candidates'
        self.report['items'].append(second)
        before=json.dumps(self.report,sort_keys=True)
        self.open_viewer();self.viewer.navigate(1);self.root.update()
        self.assertEqual(self.viewer.index,1)
        self.assertFalse(self.viewer.right_is_automatic)
        self.viewer.navigate(-1);self.viewer.rotate_preview();self.root.update()
        self.assertEqual(json.dumps(self.report,sort_keys=True),before)
        self.assertEqual(self.errors,[])

    def test_known_wrong_candidate_warns_without_replacing_algorithm_output(self):
        self.report['_visual_review']={self.report['items'][0]['image']:{
            'category':'obvious_wrong_region','note':'把电脑也框进来了'}}
        self.open_viewer()
        self.assertIn('目视误框',self.viewer.status.get())
        self.assertIn('把电脑也框进来了',self.viewer.status.get())
        np.testing.assert_allclose(self.viewer.active_quad,self.report['items'][0]['new']['quad_image_px'])

    def test_bad_schema_rejected(self):
        file=self.folder/'错误.json'
        file.write_text(json.dumps({'schema':'other','items':[]}),encoding='utf-8')
        with self.assertRaises(ValueError):
            load_report(file)

    def test_malformed_quad_report_rejected(self):
        self.report['items'][0]['new']['quad_image_px']=[[0,0],[1,1]]
        file=self.folder/'坏四角.json'
        file.write_text(json.dumps(self.report),encoding='utf-8')
        with self.assertRaises(ValueError):
            load_report(file)

    def test_bad_quad_navigation_clears_old_status_without_callback_error(self):
        second=json.loads(json.dumps(self.report['items'][0]))
        second['new']['quad_image_px']=[[0,0],[1,1]]
        self.report['items'].append(second)
        self.open_viewer();self.viewer.navigate(1);self.root.update()
        self.assertFalse(self.viewer.right_is_automatic)
        self.assertIn('无法预览',self.viewer.status.get())
        self.assertEqual(self.errors,[])


if __name__=='__main__':
    unittest.main(verbosity=2)
