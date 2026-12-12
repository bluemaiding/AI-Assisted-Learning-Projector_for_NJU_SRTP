"""验证脚本本身也要检查跨平台路径和窗口截图归属，不能只生成漂亮成功记录。"""
from pathlib import Path
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

import verify_selection


class VerificationTests(unittest.TestCase):
    def test_hash_keys_use_forward_slashes_on_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); p=root/'paper-vision'/'detector.py'; p.parent.mkdir(); p.write_bytes(b'fixed')
            with patch.object(verify_selection,'ROOT',root):
                self.assertIn('paper-vision/detector.py',verify_selection.hashes([p]))

    def test_capture_belongs_to_requested_window(self):
        self.assertTrue(hasattr(verify_selection,'capture_window'),'截图必须限定到本工具窗口')
        with tempfile.TemporaryDirectory() as tmp:
            root=tk.Tk(); root.geometry('320x240'); root.configure(bg='#12ab34'); root.update()
            try:
                image=verify_selection.capture_window(root,Path(tmp)/'own-window.png')
                self.assertGreaterEqual(image.width,320)
                self.assertEqual(image.getpixel((image.width//2,image.height//2)),(0x12,0xab,0x34))
            finally: root.destroy()


if __name__=='__main__': unittest.main(verbosity=2)
