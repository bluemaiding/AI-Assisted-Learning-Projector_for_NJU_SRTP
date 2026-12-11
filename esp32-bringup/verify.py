"""Reproducible desktop verification. Builds/tests only; NEVER opens or flashes a board."""
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT=Path(__file__).resolve().parent

def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def main():
    out=ROOT/'runs'/('verification-'+datetime.now().strftime('%Y%m%d-%H%M%S'))
    out.mkdir(parents=True,exist_ok=False)
    evidence=dict(timestamp_local=datetime.now().astimezone().isoformat(),scope='desktop_only_no_upload',
                  python=sys.version,steps=[],hardware_tested=False)
    def step(name,command):
        print('验证：'+name,flush=True)
        env=os.environ.copy();env['PYTHONIOENCODING']='utf-8';env['PYTHONUTF8']='1'
        completed=subprocess.run(command,cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                                 encoding='utf-8',errors='replace',env=env)
        (out/(name+'.log')).write_text(completed.stdout,encoding='utf-8')
        evidence['steps'].append(dict(name=name,command=list(map(str,command)),exit_code=completed.returncode))
        print(completed.stdout[-1600:],flush=True)
        if completed.returncode:raise RuntimeError(name+' 失败；请查看日志，不得宣称通过')
        return completed.stdout
    code=0
    try:
        import serial
        import tkinter
        evidence['pyserial']=serial.__version__
        evidence['tk_patchlevel']=tkinter.Tcl().eval('info patchlevel')
        tests=step('python-tests',[sys.executable,'-m','unittest','discover','-s',str(ROOT/'tests'),'-v'])
        match=re.search(r'Ran (\d+) tests',tests)
        evidence['python_test_count']=int(match[1]) if match else None
        compiler=shutil.which('g++');pio=shutil.which('pio')
        if not compiler or not pio:raise RuntimeError('缺少本机 g++ 或 PlatformIO；没有自动安装或升级')
        step('gpp-version',[compiler,'--version'])
        native=out/'native_core.exe'
        step('native-build',[compiler,'-std=c++17','-Wall','-Wextra','-Werror','-I',str(ROOT/'include'),str(ROOT/'tests/native_core.cpp'),'-o',str(native)])
        step('native-tests',[str(native)])
        step('pio-version',[pio,'--version'])
        build=step('firmware-build',[pio,'run','-d',str(ROOT)])
        evidence['ram_line']=next((line for line in build.splitlines() if line.startswith('RAM:')),None)
        evidence['flash_line']=next((line for line in build.splitlines() if line.startswith('Flash:')),None)
        step('compilation-database',[pio,'run','-d',str(ROOT),'-t','compiledb'])
        database=json.loads((ROOT/'compile_commands.json').read_text(encoding='utf-8'))
        row=next(row for row in database if row['file'].endswith('board_check.cpp'))
        command=row.get('command') or ' '.join(row['arguments'])
        evidence['config_flags']={key:key in command for key in ('qio_opi','BOARD_HAS_PSRAM','ARDUINO_USB_CDC_ON_BOOT=0')}
        if not all(evidence['config_flags'].values()):raise RuntimeError('实际编译参数与 N16R8 / COM 方案不一致')
        artifact=Path('C:/tmp/esp32-bringup-build/esp32s3_n16r8_com')
        esptool=Path.home()/'.platformio/packages/tool-esptool/esptool.exe'
        image=step('image-info',[str(esptool),'image-info',str(artifact/'firmware.bin')])
        if 'Flash size: 16MB' not in image:raise RuntimeError('固件镜像头不是 16MB')
        evidence['artifacts']={}
        for name in ('firmware.bin','bootloader.bin','partitions.bin'):
            shutil.copy2(artifact/name,out/name)
            evidence['artifacts'][name]=sha256(out/name)
        # Compare only the two pre-existing files with known before-edit digests.
        baseline={r'C:\Users\bluem\Documents\PlatformIO\Projects\demo_1\src\main.cpp':
                  '0DDF7C075C41FF7B8E386C72A59FCDD04E1229D02EB838CDA855B34C51CEA27B',
                  r'D:\知识库\03 项目\詹洪陈大创\xxy\serial-link\serial_stats.py':
                  '0752AD170063C778364722B0FCD6DD05518312377BF12F48F9774B582FAF44CB'}
        evidence['baseline_unchanged']={path:sha256(path).upper()==wanted for path,wanted in baseline.items()}
        if not all(evidence['baseline_unchanged'].values()):raise RuntimeError('旧对照文件发生变化，需先核对原因')
        evidence['status']='desktop_verified_hardware_pending'
    except Exception as exc:
        evidence['status']='failed';evidence['error']=str(exc);print(str(exc),file=sys.stderr);code=1
    finally:
        evidence['source_sha256']={str(p.relative_to(ROOT)):sha256(p) for p in ROOT.rglob('*')
            if p.is_file() and p.suffix in ('.py','.cpp','.h','.ini','.cmd','.txt','.ps1','.md')
            and not any(part in ('runs','__pycache__','.pio','.git') for part in p.relative_to(ROOT).parts)}
        (out/'evidence.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2),encoding='utf-8')
        print('证据目录：'+str(out))
    return code

if __name__=='__main__':raise SystemExit(main())
