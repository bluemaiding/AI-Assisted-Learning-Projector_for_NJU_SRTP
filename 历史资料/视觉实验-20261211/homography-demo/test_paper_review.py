"""批次记录不串图、不预填自动框，图片或保存记录变化时不假装恢复成功。"""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import cv2
import numpy as np

from paper_mapping.review import ReviewBatch, load_manifest


class ReviewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root/'纸张.png'
        cv2.imencode('.png', np.full((120, 100, 3), 200, np.uint8))[1].tofile(self.source)
        self.payload = {'schema': 'paper-review/1', 'items': [
            {'image': self.source.name, 'sha256': hashlib.sha256(self.source.read_bytes()).hexdigest(),
             'quad_image_px': [[5, 5], [90, 5], [90, 110], [5, 110]]}]}
        self.manifest = self.root/'batch.json'

    def write_manifest(self):
        self.manifest.write_text(json.dumps(self.payload), encoding='utf-8')

    def test_valid_manifest_checks_source_and_does_not_prefill_manual(self):
        self.write_manifest()
        paths, automatic = load_manifest(self.manifest)
        batch = ReviewBatch(paths, self.root/'annotations')
        self.assertEqual(batch.get(0).corners, [])
        self.assertIsNotNone(automatic[paths[0]]['quad_image_px'])
        self.assertEqual(batch.saved_count, 0)

    def test_modified_source_rejected(self):
        self.write_manifest()
        self.source.write_bytes(self.source.read_bytes()+b'modified')
        with self.assertRaises(ValueError):
            load_manifest(self.manifest)

    def test_duplicate_images_rejected(self):
        self.payload['items'] *= 2
        self.write_manifest()
        with self.assertRaises(ValueError):
            load_manifest(self.manifest)
        with self.assertRaises(ValueError):
            ReviewBatch([self.source, self.source], self.root/'annotations')

    def test_invalid_auto_format_rejected(self):
        self.payload['items'][0]['quad_image_px'] = [[float('nan'), 0]]*4
        self.write_manifest()
        with self.assertRaises(ValueError):
            load_manifest(self.manifest)

    def test_saved_session_restores_and_changed_state_is_unsaved(self):
        batch = ReviewBatch([self.source], self.root/'annotations')
        session = batch.get(0)
        session.set_quad(self.payload['items'][0]['quad_image_px'])
        out = session.export(batch.output_root)
        batch.record_saved(0, out)
        self.assertEqual(batch.saved_count, 1)
        restored = ReviewBatch([self.source], batch.output_root)
        self.assertEqual(restored.saved_count, 1)
        restored.get(0).clear()
        self.assertEqual(restored.saved_count, 0)
        self.assertTrue((out/'session.json').exists())

    def test_corrupt_saved_record_warns_and_is_not_counted(self):
        folder = self.root/'annotations'/'incomplete'
        folder.mkdir(parents=True)
        (folder/'session.json').write_text('{broken', encoding='utf-8')
        batch = ReviewBatch([self.source], folder.parent)
        self.assertEqual(batch.saved_count, 0)
        self.assertEqual(len(batch.warnings), 1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
