import importlib.util
import json
from pathlib import Path
import tempfile
import unittest


class HistoryTests(unittest.TestCase):
    def test_old_source_reference_is_resolved_without_rewriting_report(self):
        self.assertIsNotNone(importlib.util.find_spec('history'), '缺少归档记录读取适配')
        import history
        import workspace
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); (root/'pic').mkdir(); (root/'pic/a.jpg').write_bytes(b'original')
            record=root/'homography-demo/record.json'; record.parent.mkdir()
            record.write_text(json.dumps({'image':str(root/'pic/a.jpg'),
                    'source_sha256':workspace.digest(root/'pic/a.jpg')}),encoding='utf-8')
            before=record.read_bytes(); plan=workspace.make_plan(root)
            workspace.apply_plan(root,plan)
            new_record=workspace.resolve_legacy(record,root,plan)
            payload=history.read_record(new_record,root,plan)
            self.assertEqual(Path(payload['image']),root/'历史图片/a.jpg')
            self.assertEqual(new_record.read_bytes(),before)
            (root/'历史图片/a.jpg').write_bytes(b'changed')
            with self.assertRaises(ValueError): history.read_record(new_record,root,plan)


if __name__=='__main__': unittest.main(verbosity=2)
