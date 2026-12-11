"""用 Windows cmd 实测中文/空格路径、一键结果入口及失败退出码。"""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


HERE = Path(__file__).resolve().parent
LAUNCHER = HERE / '查看纸张定位结果.cmd'


@unittest.skipUnless(os.name == 'nt', 'Windows cmd launcher only')
class DetectionLauncherTests(unittest.TestCase):
    def probe(self, status):
        with tempfile.TemporaryDirectory(prefix='纸张 结果入口 ') as folder:
            root = Path(folder)
            (root / LAUNCHER.name).write_bytes(LAUNCHER.read_bytes())
            # 复制真实结果供入口探针验证路径；不启动长期窗口，也不运行检测器。
            relative = Path('mapping-runs/five-photo-review-20261211-210925-315056/prepared/'
                            'improvement-20261211-213830-875620/evaluation/results.json')
            target = root / relative
            target.parent.mkdir(parents=True)
            target.write_bytes((HERE / relative).read_bytes())
            (root / 'paper_detection_viewer.py').write_text(
                'import json, sys\nfrom pathlib import Path\n'
                'assert Path.cwd() == Path(__file__).resolve().parent\n'
                'assert sys.argv[1] == "--results"\n'
                'd = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))\n'
                'assert d["schema"] == "paper-detector-evaluation/1"\n'
                'assert len(d["items"]) == 25 and d["protected_inputs_unchanged"]\n'
                'print("RESULT_VIEWER_ENTRY_OK", flush=True)\n'
                f'raise SystemExit({status})\n', encoding='utf-8')
            command = subprocess.list2cmdline([str(root / LAUNCHER.name)])
            return subprocess.run(
                f'"{os.environ.get("COMSPEC", "cmd.exe")}" /d /s /c "{command}"',
                cwd=root.parent, input=b'\n', capture_output=True, timeout=15)

    def test_line_endings_and_no_control_characters(self):
        data = LAUNCHER.read_bytes()
        self.assertNotIn(b'\n', data.replace(b'\r\n', b''))
        self.assertFalse(any(c < 32 and c not in (10, 13) for c in data))

    def test_actual_results_entry_from_other_directory(self):
        result = self.probe(0)
        self.assertEqual(result.returncode, 0, repr(result.stdout + result.stderr))
        self.assertIn(b'RESULT_VIEWER_ENTRY_OK', result.stdout)
        self.assertEqual(result.stderr, b'')

    def test_failure_stays_visible(self):
        result = self.probe(9)
        self.assertEqual(result.returncode, 9, repr(result.stdout + result.stderr))
        self.assertIn(b'[ERROR]', result.stdout)
        self.assertIn(b'pause', LAUNCHER.read_bytes().lower())


if __name__ == '__main__':
    unittest.main(verbosity=2)
