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


if __name__=='__main__': unittest.main(verbosity=2)
