"""用真实 Windows cmd 执行启动器，覆盖双击入口而非只测试 Python 模块。"""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


LAUNCHER = Path(__file__).with_name('启动纸面映射.cmd')


@unittest.skipUnless(os.name == 'nt', 'Windows cmd launcher only')
class LauncherTests(unittest.TestCase):
    def run_launcher(self, status, arguments=()):
        # 不拉起长期驻留窗口：只替换目标程序，真实执行未改写的 .cmd 字节。
        with tempfile.TemporaryDirectory(prefix='纸面 启动测试 ') as folder:
            root = Path(folder)
            launcher = root / LAUNCHER.name
            launcher.write_bytes(LAUNCHER.read_bytes())
            (root / 'paper_mapping_tool.py').write_text(
                'from pathlib import Path\n'
                'import sys\n'
                'assert Path.cwd() == Path(__file__).resolve().parent\n'
                'print("LAUNCH_PROBE_OK", flush=True)\n'
                'print(repr(sys.argv[1:]), flush=True)\n'
                f'raise SystemExit({status})\n', encoding='utf-8')
            # /s /c 的整段命令再包一层引号，路径与参数同时含空格时才不会被 cmd 拆错。
            command = subprocess.list2cmdline([str(launcher), *arguments])
            return subprocess.run(
                f'"{os.environ.get("COMSPEC", "cmd.exe")}" /d /s /c "{command}"',
                cwd=root.parent, input=b'\n', capture_output=True, timeout=15)

    def test_windows_line_endings(self):
        data = LAUNCHER.read_bytes()
        self.assertNotIn(b'\n', data.replace(b'\r\n', b''),
                         'cmd launcher must use CRLF, not bare LF')

    def test_launch_from_other_folder_with_chinese_spaces(self):
        result = self.run_launcher(0)
        self.assertIn(b'LAUNCH_PROBE_OK', result.stdout, repr(result.stderr))
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, b'')

    def test_failure_is_visible_and_preserves_exit_code(self):
        result = self.run_launcher(7)
        self.assertIn(b'LAUNCH_PROBE_OK', result.stdout, repr(result.stderr))
        self.assertIn(b'[ERROR]', result.stdout)
        self.assertIn(b'pause', LAUNCHER.read_bytes().lower())
        self.assertEqual(result.returncode, 7)
        self.assertEqual(result.stderr, b'')

    def test_batch_arguments_reach_python_entry(self):
        result = self.run_launcher(0, ['--batch', '中文 批次.json'])
        self.assertIn('--batch', result.stdout.decode('utf-8'))
        self.assertIn('中文 批次.json', result.stdout.decode('utf-8'))

    def test_five_photo_shortcut_resolves_existing_manifest(self):
        shortcut = LAUNCHER.with_name('启动五张标注.cmd')
        data = shortcut.read_bytes()
        self.assertNotIn(b'\n', data.replace(b'\r\n', b''))
        self.assertFalse(any(c < 32 and c not in (10, 13) for c in data))
        with tempfile.TemporaryDirectory(prefix='五张 标注入口 ') as folder:
            root = Path(folder)
            (root / shortcut.name).write_bytes(data)
            (root / LAUNCHER.name).write_bytes(LAUNCHER.read_bytes())
            batch_relative = Path('mapping-runs/five-photo-review-20261211-210925-315056/prepared/batch.json')
            manifest = root / batch_relative
            manifest.parent.mkdir(parents=True)
            manifest.write_bytes((LAUNCHER.parent / batch_relative).read_bytes())
            (root / 'paper_mapping_tool.py').write_text(
                'import json, sys\nfrom pathlib import Path\n'
                'assert sys.argv[1] == "--batch"\n'
                'p = Path(sys.argv[2])\n'
                'assert len(json.loads(p.read_text(encoding="utf-8"))["items"]) == 5\n'
                'print("FIVE_PHOTO_ENTRY_OK")\n', encoding='utf-8')
            command = subprocess.list2cmdline([str(root / shortcut.name)])
            result = subprocess.run(
                f'"{os.environ.get("COMSPEC", "cmd.exe")}" /d /s /c "{command}"',
                cwd=root.parent, input=b'\n', capture_output=True, timeout=15)
            self.assertEqual(result.returncode, 0, repr(result.stdout + result.stderr))
            self.assertIn(b'FIVE_PHOTO_ENTRY_OK', result.stdout)


if __name__ == '__main__':
    unittest.main(verbosity=2)
