"""整页检测回归：粗人工区域只用于评测，从不传给检测器。"""
from pathlib import Path
import unittest

import cv2
import numpy as np

from paper_mapping.detection import detect_paper
from paper_mapping.review import ReviewBatch, load_manifest

HERE = Path(__file__).resolve().parent
MANIFEST = HERE/'mapping-runs/five-photo-review-20261211-210925-315056/prepared/batch.json'


def area_iou(a, b):
    a, b = np.asarray(a, np.float32), np.asarray(b, np.float32)
    inter, _ = cv2.intersectConvexConvex(a, b)
    return inter/(cv2.contourArea(a)+cv2.contourArea(b)-inter)


class PaperDetectionTests(unittest.TestCase):
    def test_invalid_input_rejected(self):
        for image in (None, np.zeros((40, 50),np.uint8), np.zeros((40, 50,3),float)):
            with self.subTest(shape=getattr(image,'shape',None)):
                with self.assertRaises(ValueError):
                    detect_paper(image)

    def test_extreme_aspect_ratio_is_explicitly_rejected_before_resize(self):
        with self.assertRaisesRegex(ValueError,'缩放'):
            detect_paper(np.zeros((32,100000,3),np.uint8))

    def test_blank_and_random_texture_do_not_claim_paper(self):
        rng=np.random.default_rng(310)
        for image in (np.full((600,800,3),220,np.uint8),
                      rng.integers(0,256,(600,800,3),dtype=np.uint8)):
            self.assertIsNone(detect_paper(image).quad)

    def test_separated_text_blocks_are_enclosed_together(self):
        image=np.full((900,800,3),(110,125,135),np.uint8)
        quad=np.array([[150,80],[650,95],[680,820],[120,800]],np.int32)
        cv2.fillConvexPoly(image,quad,(225,228,230))
        for y in (160,200,240,510,550,590,710,750):
            cv2.putText(image,'Example question 123',(200,y),cv2.FONT_HERSHEY_SIMPLEX,.6,(50,50,50),1,cv2.LINE_AA)
        result=detect_paper(image)
        self.assertIsNotNone(result.quad,result.reason)
        self.assertGreater(area_iou(result.quad,quad),.9)

    def test_text_on_full_canvas_does_not_invent_a_sheet(self):
        image=np.full((600,800,3),225,np.uint8)
        for y in range(80,550,35):
            cv2.putText(image,'Paragraph on an unbounded surface',(70,y),
                        cv2.FONT_HERSHEY_SIMPLEX,.6,(45,45,45),1,cv2.LINE_AA)
        before=image.copy()
        self.assertIsNone(detect_paper(image).quad)
        np.testing.assert_array_equal(image,before)

    def test_rotated_separated_blocks_preserve_page_region(self):
        image=np.full((900,800,3),100,np.uint8)
        quad=np.array([[150,80],[650,95],[680,820],[120,800]],np.int32)
        cv2.fillConvexPoly(image,quad,(230,230,230))
        for y in (160,200,240,510,550,590,710,750):
            cv2.putText(image,'Example question 123',(200,y),cv2.FONT_HERSHEY_SIMPLEX,.6,(50,50,50),1,cv2.LINE_AA)
        for k in (1,2):
            rotated=np.rot90(image,k).copy()
            expected=quad.astype(float).copy()
            w,h=image.shape[1],image.shape[0]
            for _ in range(k):
                expected=np.c_[expected[:,1],w-1-expected[:,0]]
                w,h=h,w
            result=detect_paper(rotated)
            self.assertIsNotNone(result.quad,result.reason)
            expected=cv2.convexHull(expected.astype(np.float32))[:,0]
            self.assertGreater(area_iou(result.quad,expected),.9)

    @unittest.skipUnless(MANIFEST.is_file(),'local development photos not distributed with code')
    def test_five_development_photos_cover_rough_manual_paper(self):
        sources,_=load_manifest(MANIFEST)
        batch=ReviewBatch(sources,MANIFEST.parent/'annotations')
        self.assertEqual(batch.saved_count,5)
        for i,source in enumerate(sources):
            with self.subTest(image=source.name):
                session=batch.get(i)
                result=detect_paper(session.image)
                self.assertIsNotNone(result.quad,result.reason)
                self.assertGreaterEqual(area_iou(result.quad,session.corners),.85)
                self.assertEqual(np.asarray(result.quad).shape,(4,2))
                self.assertTrue(np.isfinite(result.quad).all())
                if source.name=='batch2_05_digital_rot2.jpg':
                    self.assertEqual(result.reason,'partial_page_needs_review',
                                     '部分出画不能当作完整纸张自动定位成功')


if __name__=='__main__':
    unittest.main(verbosity=2)
