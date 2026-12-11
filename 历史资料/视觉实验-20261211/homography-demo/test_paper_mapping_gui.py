"""真实 Tk 窗口事件测试；不需要相机/投影仪，不自动访问串口。"""
from pathlib import Path
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from paper_mapping.gui import PaperMappingApp


class GuiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)/'界面 素材.png'
        image = np.full((800, 600, 3), 225, np.uint8)
        cv2.imencode('.png', image)[1].tofile(self.path)
        self.root = tk.Tk()
        self.addCleanup(self.destroy_root, self.root)
        self.root.geometry('1100x820+30+30')
        self.errors = []
        self.root.report_callback_exception = lambda *args: self.errors.append(str(args))
        self.app = PaperMappingApp(self.root, self.path)
        self.root.update()

    @staticmethod
    def destroy_root(root):
        try:
            root.destroy()
        except tk.TclError:
            pass

    def click(self, source_point):
        view = self.app.left.transform
        x, y = np.rint(view.to_view(source_point)).astype(int)
        self.app.left.event_generate('<ButtonPress-1>', x=x, y=y)
        self.app.left.event_generate('<ButtonRelease-1>', x=x, y=y)
        self.root.update()

    def choose_quad(self):
        for point in [(40, 30), (540, 60), (510, 730), (20, 700)]:
            self.click(point)

    def test_real_click_drag_resize_save_and_new_image(self):
        self.choose_quad()
        self.assertIsNotNone(self.app.session.mapping)
        view = self.app.right.transform
        a, b = [np.rint(view.to_view(p)).astype(int) for p in [(100, 200), (400, 600)]]
        self.app.right.event_generate('<ButtonPress-1>', x=a[0], y=a[1])
        self.app.right.event_generate('<B1-Motion>', x=b[0], y=b[1])
        self.app.right.event_generate('<ButtonRelease-1>', x=b[0], y=b[1])
        self.root.update()
        self.assertIsNotNone(self.app.session.roi)
        quad_before = np.array(self.app.session.corners)
        roi_before = self.app.session.roi
        self.root.geometry('1250x870+30+30')
        self.root.update()
        np.testing.assert_array_equal(self.app.session.corners, quad_before)
        self.assertEqual(self.app.session.roi, roi_before)
        saved = self.app.save(Path(self.temp.name)/'runs')
        self.assertTrue((saved/'session.json').exists())
        self.app.load_source(self.path)
        self.assertEqual(self.app.session.corners, [])
        self.assertIsNone(self.app.session.roi)
        self.assertEqual(self.errors, [])

    def test_letterbox_click_and_invalid_fourth_click_and_corner_edit(self):
        self.app.left.event_generate('<ButtonPress-1>', x=1, y=1)
        self.root.update()
        self.assertEqual(self.app.session.corners, [])
        self.choose_quad()
        quad = np.array(self.app.session.corners)
        quad[0] += [.37, .21]  # 模拟载入会话的亚像素角，不恰好落在屏幕像素网格。
        self.app.session.set_quad(quad)
        self.app.session.set_roi((100, 200, 400, 600))
        self.app.render()
        # 选中现有角点后，键盘微调是原图 1 px，不是缩略图 1 px。
        self.click(self.app.session.corners[0])
        self.assertIsNotNone(self.app.session.roi, '单击选中角点不应移动它或清空选区')
        before = np.array(self.app.session.corners[0])
        self.app.nudge(1, 0)
        np.testing.assert_allclose(self.app.session.corners[0], before+[1, 0])
        self.assertIsNone(self.app.session.roi)
        self.assertEqual(self.errors, [])

    def test_custom_size_undo_clear_and_real_corner_drag(self):
        self.choose_quad()
        self.app.session.set_roi((100, 200, 400, 600))
        self.app.page_width.set('600')
        self.app.page_height.set('900')
        self.app.apply_size()
        self.root.update()
        self.assertEqual(self.app.session.page_size, (600, 900))
        self.assertIsNone(self.app.session.roi)
        self.app.session.set_roi((100, 200, 300, 600))
        a = np.rint(self.app.left.transform.to_view(self.app.session.corners[0])).astype(int)
        b = a+[5, 4]
        canvas = self.app.left
        canvas.event_generate('<ButtonPress-1>', x=a[0], y=a[1])
        canvas.event_generate('<B1-Motion>', x=b[0], y=b[1])
        canvas.event_generate('<ButtonRelease-1>', x=b[0], y=b[1])
        self.root.update()
        self.assertIsNone(self.app.session.roi)
        self.app.undo()
        self.assertEqual(len(self.app.session.corners), 3)
        self.assertIsNone(self.app.session.mapping)
        self.app.clear()
        self.assertEqual(self.app.session.corners, [])
        self.assertEqual(self.errors, [])

    def test_save_enabled_with_four_corners_without_roi(self):
        self.assertEqual(str(self.app.save_button['state']), 'disabled')
        self.choose_quad()
        self.assertIsNone(self.app.session.roi)
        self.assertEqual(str(self.app.save_button['state']), 'normal')
        out = self.app.save(Path(self.temp.name)/'corners-only')
        self.assertTrue((out/'session.json').is_file())

    def test_batch_save_next_restore_and_keep_drafts_separate(self):
        second = Path(self.temp.name)/'第二张.png'
        second.write_bytes(self.path.read_bytes())
        output = Path(self.temp.name)/'batch-annotations'
        self.root.destroy()
        self.root = tk.Tk()
        self.addCleanup(self.destroy_root, self.root)
        self.app = PaperMappingApp(self.root, sources=[self.path, second], output_root=output)
        self.root.update()
        self.choose_quad()
        quad = np.array(self.app.session.corners)
        self.app.save_next()
        self.assertEqual(self.app.batch_index, 1)
        self.assertEqual(self.app.session.corners, [])
        self.click((40, 30))
        self.app.navigate(-1)
        np.testing.assert_allclose(self.app.session.corners, quad)
        self.app.navigate(1)
        self.assertEqual(len(self.app.session.corners), 1)
        for p in [(540, 60), (510, 730), (20, 700)]:
            self.click(p)
        self.app.save_next()
        self.assertEqual(self.app.batch_index, 1)
        self.assertIn('全部', self.app.status.get())
        self.assertEqual(len(list(output.glob('*/session.json'))), 2)
        self.root.destroy()
        self.root = tk.Tk()
        self.addCleanup(self.destroy_root, self.root)
        self.app = PaperMappingApp(self.root, sources=[self.path, second], output_root=output)
        self.root.update()
        self.assertEqual(self.app.saved_count, 2)
        np.testing.assert_allclose(self.app.session.corners, quad)
        self.app.session.move_corner(0, np.array(self.app.session.corners[0])+[1, 1])
        self.app.render()
        self.assertEqual(self.app.saved_count, 1, '修改后的四角不能仍显示为已保存')

    def make_review(self, quad):
        self.root.destroy()
        self.root = tk.Tk()
        self.addCleanup(self.destroy_root, self.root)
        self.app = PaperMappingApp(
            self.root, sources=[self.path], output_root=Path(self.temp.name)/'review',
            automatic={self.path.resolve(): {'quad_image_px': quad}})
        self.root.update()

    def test_auto_reveals_only_after_manual_quad_without_prefilling(self):
        automatic = [[35, 25], [545, 55], [515, 735], [15, 705]]
        self.make_review(automatic)
        self.assertFalse(self.app.show_auto.get())
        self.assertEqual(self.app.session.corners, [])
        for point in [(40, 30), (540, 60), (510, 730)]:
            self.click(point)
        self.assertFalse(self.app.show_auto.get())
        self.click((20, 700))
        self.assertTrue(self.app.show_auto.get())
        self.assertFalse(np.allclose(self.app.session.corners, automatic))

    def test_auto_miss_does_not_block_manual_save(self):
        self.make_review(None)
        self.choose_quad()
        self.app.reveal_auto()
        self.assertIn('未检出', self.app.status.get())
        output = self.app.save_next()
        self.assertTrue((output/'session.json').is_file())
        self.assertEqual(self.app.saved_count, 1)

    def test_close_warns_for_unsaved_draft_and_cleared_saved_quad(self):
        self.make_review(None)
        self.click((40, 30))
        with patch('paper_mapping.gui.messagebox.askyesno', return_value=False) as confirm:
            self.app.close_review()
            confirm.assert_called_once()
        self.assertTrue(self.root.winfo_exists())
        for point in [(540, 60), (510, 730), (20, 700)]:
            self.click(point)
        self.app.save()
        self.app.clear()
        with patch('paper_mapping.gui.messagebox.askyesno', return_value=False) as confirm:
            self.app.close_review()
            confirm.assert_called_once()
        self.assertTrue(self.root.winfo_exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)
