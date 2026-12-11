"""新批次流程测试；合成图片只验证软件流程，不是新的实拍证据。"""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import subprocess
import sys
import time
import tkinter as tk
import unittest

import cv2
import numpy as np

from fresh_paper_review import prepare_batch, summarize_batch, FreshAnnotationApp, FreshPhotoCheck
from paper_mapping.review import load_manifest, ReviewBatch


class FreshReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='新照片 测试 ')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.old = self.root/'已测.png'
        self.new = self.root/'新拍.png'
        for p, value in [(self.old, 100), (self.new, 220)]:
            cv2.imencode('.png', np.full((400, 300, 3), value, np.uint8))[1].tofile(p)
        self.reference = self.root/'旧结果.json'
        self.reference.write_text(json.dumps({'schema':'paper-detector-evaluation/1', 'items':[
            {'image':str(self.old), 'source_sha256':hashlib.sha256(self.old.read_bytes()).hexdigest()}]}), encoding='utf-8')

    def test_fresh_batch_works_with_existing_manual_tool_without_prefill(self):
        manifest = prepare_batch([self.new], self.root/'batch', [self.reference])
        sources, automatic = load_manifest(manifest)
        self.assertEqual(sources, [self.new.resolve()])
        self.assertIsNone(automatic[sources[0]]['quad_image_px'])
        batch = ReviewBatch(sources, manifest.parent/'annotations')
        self.assertEqual(batch.get(0).corners, [])
        payload = json.loads(manifest.read_text(encoding='utf-8'))
        self.assertEqual(payload['scope'], 'new_full_flat_single_page_pilot')
        self.assertEqual(len(payload['items']), 1)
        self.assertFalse(payload['generalization_verified'])
        self.assertEqual(hashlib.sha256((manifest.parent/'detector-source.py').read_bytes()).hexdigest(), payload['detector_source_sha256'])

    def test_old_pixels_in_new_format_and_duplicate_batch_refused(self):
        same=self.root/'改名.bmp'
        cv2.imencode('.bmp',cv2.imdecode(np.fromfile(self.old,np.uint8),cv2.IMREAD_COLOR))[1].tofile(same)
        for files in ([self.old],[same],[self.new,self.new]):
            with self.subTest(files=files):
                with self.assertRaises(ValueError):
                    prepare_batch(files,self.root/'bad',[self.reference])
                self.assertFalse((self.root/'bad').exists())

    def test_incomplete_annotations_and_saved_misses_remain_in_denominator(self):
        manifest=prepare_batch([self.new],self.root/'batch',[self.reference])
        pending=summarize_batch(manifest)
        self.assertEqual(pending['counts'],{'pending_annotation':1})
        sources,_=load_manifest(manifest)
        batch=ReviewBatch(sources,manifest.parent/'annotations')
        batch.get(0).set_quad([[10,10],[280,10],[280,380],[10,380]])
        batch.get(0).export(batch.output_root)
        result=summarize_batch(manifest)
        self.assertEqual(result['total'],1)
        self.assertEqual(result['saved'],1)
        self.assertEqual(result['counts'],{'not_detected':1})
        self.assertFalse(result['generalization_verified'])

    def test_reference_tampering_and_source_change_refused(self):
        self.old.write_bytes(self.old.read_bytes()+b'change')
        with self.assertRaisesRegex(ValueError,'历史照片'):
            prepare_batch([self.new],self.root/'bad',[self.reference])

    def test_auto_hidden_until_four_corners_saved(self):
        root=tk.Tk();self.addCleanup(root.destroy)
        automatic={self.new.resolve():{'quad_image_px':[[15,15],[275,15],[275,375],[15,375]]}}
        app=FreshAnnotationApp(root,sources=[self.new],automatic=automatic,output_root=self.root/'manual')
        root.update()
        polygons=[]
        old_polygon=app.left.polygon
        def capture(points,**kw):
            polygons.append(kw.get('outline'));return old_polygon(points,**kw)
        app.left.polygon=capture
        app.session.set_quad([[10,10],[280,10],[280,380],[10,380]])
        app.show_auto.set(True);app.paint_left()
        self.assertNotIn('#fb923c',polygons)
        app.save();polygons.clear();app.paint_left()
        self.assertIn('#fb923c',polygons)

    def test_prepared_snapshot_and_missing_reference_checked(self):
        with self.assertRaises(ValueError):
            prepare_batch([self.new],self.root/'bad',[])
        manifest=prepare_batch([self.new],self.root/'batch',[self.reference])
        (manifest.parent/'detector-source.py').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'冻结'):
            summarize_batch(manifest)

    def test_first_independent_save_not_later_algorithm_guided_edit_is_scored(self):
        manifest=prepare_batch([self.new],self.root/'batch',[self.reference])
        payload=json.loads(manifest.read_text(encoding='utf-8'))
        quad=[[10,10],[280,10],[280,380],[10,380]]
        payload['items'][0].update(quad_image_px=quad,status='candidate_not_semantic_orientation')
        manifest.write_text(json.dumps(payload),encoding='utf-8')
        sources,_=load_manifest(manifest);batch=ReviewBatch(sources,manifest.parent/'annotations')
        session=batch.get(0);session.set_quad(quad);first=session.export(batch.output_root)
        session.set_quad([[100,100],[160,100],[160,150],[100,150]])
        session.export(batch.output_root)
        result=summarize_batch(manifest)
        self.assertEqual(result['counts'],{'rough_region_match':1})
        self.assertEqual(result['items'][0]['annotation_file'],str(first/'session.json'))

    def test_real_gui_worker_annotation_and_summary_roundtrip(self):
        root=tk.Tk();self.addCleanup(root.destroy)
        errors=[];root.report_callback_exception=lambda *a:errors.append(str(a))
        app=FreshPhotoCheck(root);root.update()
        app.start();self.assertIn('请先选择',app.status.get())
        def wait_for(condition):
            deadline=time.monotonic()+15
            while not condition() and time.monotonic()<deadline:
                root.update();time.sleep(.03)
            self.assertTrue(condition(),app.status.get())
        app._job(lambda:prepare_batch([self.new],self.root/'batch',[self.reference]),'prepared')
        wait_for(lambda:app.annotator is not None)
        app.annotator.session.set_quad([[10,10],[280,10],[280,380],[10,380]])
        app.annotator.save();app.annotator.close_review()
        app.summarize()
        wait_for(lambda:'首次保存 1/1' in app.result.get())
        self.assertIn('未检出 1',app.result.get())
        self.assertEqual(errors,[])
        summaries=list((self.root/'batch').glob('assessment-*/summary.json'))
        self.assertEqual(len(summaries),1)
        self.assertEqual(json.loads(summaries[0].read_text(encoding='utf-8'))['counts'],{'not_detected':1})

    @unittest.skipUnless(os.name=='nt','Windows cmd launcher only')
    def test_one_click_chinese_space_path_and_failure_visible(self):
        launcher=Path(__file__).with_name('检查新照片.cmd')
        data=launcher.read_bytes()
        self.assertNotIn(b'\n',data.replace(b'\r\n',b''))
        self.assertFalse(any(c<32 and c not in (10,13) for c in data))
        target=self.root/launcher.name;target.write_bytes(data)
        (self.root/'fresh_paper_review.py').write_text(
            'from pathlib import Path\nassert Path.cwd()==Path(__file__).resolve().parent\n'
            'print("FRESH_ENTRY_OK")\nraise SystemExit(8)\n',encoding='utf-8')
        command=subprocess.list2cmdline([str(target)])
        p=subprocess.run(f'"{os.environ["COMSPEC"]}" /d /s /c "{command}"',
                         cwd=self.root.parent,input=b'\n',capture_output=True,timeout=15)
        self.assertEqual(p.returncode,8,repr(p.stdout+p.stderr))
        self.assertIn(b'FRESH_ENTRY_OK',p.stdout)
        self.assertIn(b'[ERROR]',p.stdout)

    def test_destroyed_window_leaves_no_late_timer_error(self):
        script=('import tkinter as tk,time\nfrom fresh_paper_review import FreshPhotoCheck\n'
                'a=tk.Tk();FreshPhotoCheck(a);a.update();a.destroy()\n'
                'b=tk.Tk();stop=time.monotonic()+.4\n'
                'while time.monotonic()<stop:b.update();time.sleep(.02)\n'
                'b.destroy()\n')
        p=subprocess.run([sys.executable,'-X','utf8','-c',script],
                         cwd=Path(__file__).resolve().parent,capture_output=True,timeout=15)
        self.assertEqual(p.returncode,0,repr(p.stdout+p.stderr))
        self.assertNotIn(b'invalid command name',p.stderr)


if __name__ == '__main__':
    unittest.main(verbosity=2)
