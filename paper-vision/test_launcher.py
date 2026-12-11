"""真实 Windows cmd 入口的中文空格路径、参数和失败退出码测试。"""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

LAUNCHER=Path(__file__).resolve().parent.parent/'纸张检测.cmd'


@unittest.skipUnless(os.name=='nt','仅 Windows 启动器')
class LauncherTests(unittest.TestCase):
    def probe(self,code):
        with tempfile.TemporaryDirectory(prefix='检测 入口 ') as tmp:
            root=Path(tmp); script=root/LAUNCHER.name
            script.write_bytes(LAUNCHER.read_bytes()); (root/'paper-vision').mkdir()
            (root/'paper-vision/app.py').write_text(
                'import sys\nfrom pathlib import Path\n'
                'assert Path.cwd()==Path(__file__).resolve().parent.parent\n'
                'assert sys.argv[1:]==["--headless","中文 图片.jpg"]\n'
                'print("LAUNCH_OK")\n'
                f'raise SystemExit({code})\n',encoding='utf-8')
            command=subprocess.list2cmdline([str(script),'--headless','中文 图片.jpg'])
            return subprocess.run(f'"{os.environ.get("COMSPEC","cmd.exe")}" /d /s /c "{command}"',
                                  cwd=root.parent,input=b'\n',capture_output=True,timeout=15)

    def test_crlf(self):
        data=LAUNCHER.read_bytes()
        self.assertNotIn(b'\n',data.replace(b'\r\n',b''))
        self.assertFalse(any(c<32 and c not in (10,13) for c in data))

    def test_chinese_paths_arguments_and_other_working_directory(self):
        result=self.probe(0)
        self.assertEqual(result.returncode,0,repr(result.stdout+result.stderr))
        self.assertIn(b'LAUNCH_OK',result.stdout)

    def test_error_remains_visible_and_exit_code_is_preserved(self):
        result=self.probe(7)
        self.assertEqual(result.returncode,7,repr(result.stdout+result.stderr))
        self.assertIn(b'[ERROR]',result.stdout)


if __name__=='__main__': unittest.main(verbosity=2)
