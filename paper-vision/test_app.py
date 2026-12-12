import importlib.util
from pathlib import Path
import tempfile
import time
import tkinter as tk
import unittest

import cv2
import numpy as np


class AppTests(unittest.TestCase):
    def app_module(self):
        self.assertIsNotNone(importlib.util.find_spec('app'), '缺少统一图形入口')
        import app
        return app

    def test_launch_and_resize_and_close_have_no_late_callback(self):
        module=self.app_module()
        root=tk.Tk(); errors=[]
        root.report_callback_exception=lambda *e: errors.append(e)
        app=module.App(root,autostart=False)
        root.update(); root.geometry('1000x700'); root.update()
        self.assertIn('待测图片',app.status.get())
        app.close()
        probe=tk.Tk(); probe.withdraw()
        for _ in range(4): probe.update(); time.sleep(.05)
        probe.destroy()
        self.assertFalse(errors)

    def test_load_miss_clears_previous_image_and_invalid_index_is_rejected(self):
        module=self.app_module()
        from pipeline import run_batch
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp); image=np.full((120,180,3),200,np.uint8)
            source=folder/'照片.png'; cv2.imencode('.png',image)[1].tofile(source)
            result=SimpleNamespace(quad=None,reason='insufficient_text_evidence',diagnostics={})
            report=run_batch([source],folder/'out',detector=lambda img:result)
            root=tk.Tk(); root.withdraw()
            try:
                app=module.App(root,autostart=False)
                app.set_report(report); root.update()
                self.assertEqual(app.index,0)
                self.assertIn('未检出',app.detail.get())
                self.assertNotIn('毫米',app.detail.get())
                self.assertIsNotNone(app.preview)
                self.assertFalse(app.navigate(1))
                source.write_bytes(b'changed')
                app.show_index(0)
                self.assertIsNone(app.preview)
                self.assertIn('变化',app.detail.get())
            finally:
                app.close()

    def test_background_batch_completes_and_preserves_current_controls(self):
        module=self.app_module()
        from types import SimpleNamespace
        from unittest.mock import patch
        from pipeline import run_batch
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp); source=folder/'a.png'
            cv2.imencode('.png',np.full((120,180,3),200,np.uint8))[1].tofile(source)
            root=tk.Tk(); root.withdraw()
            app=module.App(root,output_root=folder/'out',autostart=False)
            fake=lambda image:SimpleNamespace(quad=None,reason='insufficient_text_evidence',diagnostics={})
            real_run=run_batch
            try:
                with patch.object(module,'run_batch',side_effect=lambda *a,**kw:real_run(*a,detector=fake,**kw)):
                    app.start([source])
                    end=time.monotonic()+5
                    while app.busy and time.monotonic()<end:
                        root.update(); time.sleep(.02)
                    self.assertFalse(app.busy)
                    self.assertEqual(len(app.items),1)
                    self.assertEqual(str(app.load_button['state']),'normal')
                    self.assertTrue(app.report_path.is_file())
            finally: app.close()

    def candidate_report(self, folder, *, with_miss=False):
        from pipeline import run_batch
        from types import SimpleNamespace
        source=folder/'框题 素材.png'
        cv2.imencode('.png',np.full((240,320,3),220,np.uint8))[1].tofile(source)
        count=[0]
        def detector(image):
            count[0]+=1
            quad=None if with_miss and count[0]==2 else np.array([[20,20],[280,20],[280,210],[20,210]],float)
            return SimpleNamespace(quad=quad,reason='insufficient_text_evidence' if quad is None
                else 'candidate_not_semantic_orientation',diagnostics={})
        return source,run_batch([source]*(2 if with_miss else 1),folder/'输出',detector=detector)

    def test_real_mouse_drag_save_rotate_and_miss_do_not_share_selection(self):
        module=self.app_module()
        with tempfile.TemporaryDirectory() as tmp:
            source,report=self.candidate_report(Path(tmp),with_miss=True)
            root=tk.Tk(); errors=[]
            root.report_callback_exception=lambda *e: errors.append(e)
            app=module.App(root,autostart=False)
            try:
                self.assertTrue(hasattr(app,'prepare_selection'),'尚未接入展开与框题界面')
                app.set_report(report); root.update()
                self.assertTrue(app.prepare_selection()); root.update()
                self.assertIn('展开',app.page_heading.get())
                view=app.page_canvas.transform
                start=view.to_view((30,40)); end=view.to_view((170,130))
                for event,point in (('<ButtonPress-1>',start),('<B1-Motion>',end),('<ButtonRelease-1>',end)):
                    app.page_canvas.event_generate(event,x=round(point[0]),y=round(point[1])); root.update()
                self.assertIsNotNone(app.selection.roi)
                self.assertEqual(str(app.save_selection_button['state']),'normal')
                roi=app.selection.roi
                app.show_overlay.set(False); app.show_index(0,preserve_selection=True); root.update()
                self.assertEqual(app.selection.roi,roi)
                root.geometry('1000x700'); root.update()
                self.assertEqual(app.selection.roi,roi)
                output=app.save_selection()
                self.assertTrue((output/'roi.png').is_file())
                self.assertTrue((output/'selection.json').is_file())
                app.rotate_selection(); root.update()
                self.assertIsNone(app.selection.roi)
                self.assertEqual(str(app.save_selection_button['state']),'disabled')
                app.navigate(1); root.update()
                self.assertIsNone(app.selection)
                self.assertFalse(app.prepare_selection())
                self.assertFalse(app.page_frame.winfo_ismapped())
                self.assertFalse(errors)
            finally: app.close()

    def test_drag_outside_page_and_escape_cannot_save_stale_roi(self):
        module=self.app_module()
        with tempfile.TemporaryDirectory() as tmp:
            _,report=self.candidate_report(Path(tmp))
            root=tk.Tk(); app=module.App(root,autostart=False)
            try:
                self.assertTrue(hasattr(app,'prepare_selection'),'尚未接入展开与框题界面')
                app.set_report(report); app.prepare_selection(); root.update()
                canvas=app.page_canvas; v=canvas.transform
                # 留白点击不能被当成纸面像素。
                canvas.event_generate('<ButtonPress-1>',x=-10,y=-10)
                canvas.event_generate('<ButtonRelease-1>',x=20,y=20); root.update()
                self.assertIsNone(app.selection.roi)
                p=v.to_view((30,40)); q=v.to_view((170,130))
                canvas.event_generate('<ButtonPress-1>',x=round(p[0]),y=round(p[1]))
                canvas.event_generate('<B1-Motion>',x=round(q[0]),y=round(q[1])); root.update()
                app.clear_selection(); canvas.event_generate('<ButtonRelease-1>',x=round(q[0]),y=round(q[1]))
                self.assertIsNone(app.selection.roi)
                self.assertIsNone(app.save_selection())
            finally: app.close()

    def test_saved_selection_reopens_and_source_change_invalidates_active_mapping(self):
        module=self.app_module()
        with tempfile.TemporaryDirectory() as tmp:
            source,report=self.candidate_report(Path(tmp))
            root=tk.Tk(); app=module.App(root,autostart=False)
            try:
                self.assertTrue(hasattr(app,'prepare_selection'),'尚未接入展开与框题界面')
                app.set_report(report); app.prepare_selection(); root.update()
                app.selection.set_roi((10,20,70,90)); app.refresh_annotations()
                output=app.save_selection()
                app.load_document(output/'selection.json'); root.update()
                self.assertIsNotNone(app.selection.roi)
                self.assertEqual(app.index,-1)
                source.write_bytes(b'changed')
                self.assertIsNone(app.save_selection())
                self.assertIsNone(app.selection)
                self.assertIn('变化',app.status.get())
            finally: app.close()

    def test_save_button_runs_in_background_and_reopens_without_recomputing_detection(self):
        module=self.app_module()
        with tempfile.TemporaryDirectory() as tmp:
            _,report=self.candidate_report(Path(tmp))
            root=tk.Tk(); app=module.App(root,autostart=False); errors=[]
            root.report_callback_exception=lambda *e: errors.append(e)
            try:
                app.set_report(report); app.prepare_selection(); root.update()
                app.selection.set_roi((10,20,70,90)); app.refresh_annotations()
                app.save_selection_button.invoke()
                self.assertTrue(app.selection_saving)
                self.assertFalse(app.navigate(1))
                self.assertEqual(str(app.rotate_button['state']),'disabled')
                deadline=time.monotonic()+6
                while app.selection_saving and time.monotonic()<deadline:
                    root.update(); time.sleep(.01)
                self.assertFalse(app.selection_saving)
                self.assertIsNotNone(app.last_selection_output)
                self.assertTrue((app.last_selection_output/'selection.json').is_file())
                app.load_document(app.last_selection_output/'selection.json'); root.update()
                self.assertEqual(app.index,-1)
                self.assertFalse(errors)
            finally: app.close()

    def test_async_export_failure_is_reported_and_clears_mapping(self):
        module=self.app_module()
        with tempfile.TemporaryDirectory() as tmp:
            source,report=self.candidate_report(Path(tmp))
            root=tk.Tk(); app=module.App(root,autostart=False)
            try:
                app.set_report(report); app.prepare_selection(); root.update()
                app.selection.set_roi((10,20,70,90)); app.refresh_annotations()
                source.write_bytes(b'changed')
                app.save_selection_button.invoke()
                deadline=time.monotonic()+6
                while app.selection_saving and time.monotonic()<deadline:
                    root.update(); time.sleep(.01)
                self.assertFalse(app.selection_saving)
                self.assertIsNone(app.selection)
                self.assertIn('变化',app.status.get())
            finally: app.close()

    def test_start_new_batch_immediately_clears_existing_mapping(self):
        module=self.app_module()
        from pipeline import run_batch
        from types import SimpleNamespace
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            source,report=self.candidate_report(Path(tmp))
            root=tk.Tk(); app=module.App(root,output_root=Path(tmp)/'第二批',autostart=False)
            fake=lambda image: SimpleNamespace(quad=None,reason='insufficient_text_evidence',diagnostics={})
            try:
                app.set_report(report); app.prepare_selection(); root.update()
                app.selection.set_roi((10,20,70,90))
                with patch.object(module,'run_batch',side_effect=lambda *a,**kw:run_batch(*a,detector=fake,**kw)):
                    app.start([source]); self.assertIsNone(app.selection)
                    deadline=time.monotonic()+6
                    while app.busy and time.monotonic()<deadline: root.update(); time.sleep(.01)
                self.assertIsNone(app.selection)
                self.assertEqual(str(app.prepare_button['state']),'disabled')
                self.assertIsNone(app.save_selection())
            finally: app.close()


if __name__=='__main__': unittest.main(verbosity=2)
