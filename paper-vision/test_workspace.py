"""整理与单入口的回归测试；合成数据不作为实拍准确率证据。"""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest


class WorkspaceTests(unittest.TestCase):
    def workspace(self):
        self.assertIsNotNone(importlib.util.find_spec('workspace'), '缺少可审计的迁移实现')
        import workspace
        return workspace

    def test_plan_does_not_move_and_apply_preserves_every_byte(self):
        w = self.workspace()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'pic').mkdir()
            image = root/'pic/a.png'; image.write_bytes(b'original')
            (root/'homography-demo/photos').mkdir(parents=True)
            (root/'homography-demo/photos/photo1.jpg').write_bytes(b'photo')
            (root/'homography-demo/photos/debug.jpg').write_bytes(b'derived')
            (root/'待测图片').mkdir()
            inbox = root/'待测图片/new.jpg'; inbox.write_bytes(b'new')
            plan = w.make_plan(root)
            self.assertTrue(image.exists())
            self.assertEqual(len(plan['files']), 3)
            report = w.apply_plan(root, plan)
            self.assertEqual(report['verified_files'], 3)
            self.assertEqual((root/'历史图片/a.png').read_bytes(), b'original')
            self.assertEqual((root/'历史图片/photo1.jpg').read_bytes(), b'photo')
            self.assertEqual(inbox.read_bytes(), b'new')
            for item in plan['files']:
                self.assertEqual(w.digest(root/item['to']), item['sha256'])
            index = root/'index.json'
            index.write_text(json.dumps(plan), encoding='utf-8')
            self.assertEqual(w.resolve_legacy(image, root, plan), root/'历史图片/a.png')

    def test_modified_input_is_rejected_before_any_move(self):
        w = self.workspace()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); (root/'pic').mkdir()
            image = root/'pic/a.png'; image.write_bytes(b'old')
            plan = w.make_plan(root); image.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, '变化'):
                w.apply_plan(root, plan)
            self.assertTrue(image.exists())

    def test_existing_destination_and_outside_paths_are_rejected(self):
        w = self.workspace()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); (root/'pic').mkdir()
            (root/'pic/a.png').write_bytes(b'one')
            plan = w.make_plan(root)
            (root/'历史图片').mkdir(); (root/'历史图片/a.png').write_bytes(b'keep')
            with self.assertRaises(FileExistsError):
                w.apply_plan(root, plan)
            (root/'历史图片/a.png').unlink()
            plan['files'][0]['to'] = '../escape.png'
            with self.assertRaises(ValueError):
                w.apply_plan(root, plan)
            self.assertTrue((root/'pic/a.png').exists())

    def test_duplicate_original_names_are_not_overwritten(self):
        w = self.workspace()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for folder, data in [('pic', b'first'), ('paper-bench/photos', b'second')]:
                (root/folder).mkdir(parents=True)
                (root/folder/'a.jpg').write_bytes(data)
            plan = w.make_plan(root)
            self.assertEqual(len({x['to'] for x in plan['files']}), 2)
            w.apply_plan(root, plan)
            self.assertEqual({p.read_bytes() for p in (root/'历史图片').iterdir()}, {b'first', b'second'})

    def test_late_added_file_prevents_partial_migration(self):
        w = self.workspace()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); (root/'pic').mkdir()
            (root/'pic/a.jpg').write_bytes(b'a')
            plan = w.make_plan(root)
            (root/'pic/b.jpg').write_bytes(b'b')
            with self.assertRaisesRegex(ValueError, '变化'):
                w.apply_plan(root, plan)
            self.assertTrue((root/'pic/a.jpg').exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)
