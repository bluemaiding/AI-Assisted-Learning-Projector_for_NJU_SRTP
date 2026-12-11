"""Real Tk widgets + offline transport; does NOT exercise a board."""
import json
from pathlib import Path
import sys
import tempfile
import time
import tkinter as tk
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'host'))
from bringup.gui import App

class GuiSmokeTests(unittest.TestCase):
    def spin(self,predicate,seconds=5):
        deadline=time.monotonic()+seconds
        while time.monotonic()<deadline:
            self.root.update()
            if predicate():return
            time.sleep(.005)
        self.fail('Tk smoke timeout')
    def test_connect_drag_stop_export_disconnect(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.root=tk.Tk();app=App(self.root,Path(tmp),offline=True)
            callback_errors=[]
            self.root.report_callback_exception=lambda *args:callback_errors.append(args)
            try:
                self.root.update()
                # All primary controls visible; not hidden behind menus or tabs.
                for control in (app.connect_button,app.start_button,app.stop_button,app.buttons['SELFTEST']):
                    self.assertTrue(control.winfo_ismapped())
                    x=control.winfo_rootx()-self.root.winfo_rootx()
                    y=control.winfo_rooty()-self.root.winfo_rooty()
                    self.assertLessEqual(x+control.winfo_width(),self.root.winfo_width())
                    self.assertLessEqual(y+control.winfo_height(),self.root.winfo_height())
                app.connect()
                self.spin(lambda:app.connection is not None and app.session.info is not None)
                app.send('SELFTEST')
                self.spin(lambda:app.session.selftest is not None)
                self.assertIsNone(app.session.selftest['ok'])
                app.start()
                self.spin(lambda:app.session.active is not None and app.session.active.highest>=8)
                self.spin(lambda:bool(app.canvas.find_withtag('trail')))
                self.assertTrue(app.session.pressed)
                app.send('STOP')
                self.spin(lambda:app.session.active is None and not app.busy and (app.session.directory/'summary.json').exists())
                self.assertFalse(app.session.pressed)
                result=json.loads((app.session.directory/'summary.json').read_text(encoding='utf-8'))
                self.assertFalse(result['assessment']['hardware_pass'])
                self.assertTrue(result['runs'][0]['final_counts_valid'])
                self.assertEqual(result['runs'][0]['transport_unreceived'],0)
                app.disconnect();self.spin(lambda:not app.busy and app.session.closed)
                self.assertFalse(app.session.pressed)
                self.assertEqual(callback_errors,[])
            finally:
                app.shutdown()
                deadline=time.monotonic()+5
                while time.monotonic()<deadline:
                    try:
                        self.root.update()
                        if not self.root.winfo_exists():break
                    except tk.TclError:break
                    time.sleep(.01)

if __name__=='__main__':unittest.main()
