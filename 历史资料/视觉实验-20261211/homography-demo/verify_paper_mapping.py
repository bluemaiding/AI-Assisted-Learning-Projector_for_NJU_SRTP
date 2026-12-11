"""运行单元/Tk测试 + 四张实拍标注重放，保存真实验证记录；不接硬件。"""
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tkinter as tk

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageGrab, ImageOps

from paper_mapping.gui import PaperMappingApp
from paper_mapping.session import Session, read_image

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
PAIRS = {'20261129-205525.png': 'photo2.jpg', '20261129-205533.png': 'photo3.jpg',
         '20261129-205659.png': 'photo1.jpg', '20261129-205713.png': 'photo4.jpg'}
# 仅用于界面示例：在 750×1000 缩略图上目测后乘 4 回到原图，非精度真值。
GUI_SEED_IMAGE = '20261129-205533.png'
GUI_SEED_QUAD = np.array([[62, 256], [455, 188], [691, 729], [219, 900]], float) * 4


def preview(source_overlay, page_overlay, output):
    panels = []
    for path in [source_overlay, page_overlay]:
        with Image.open(path) as image:
            panels.append(ImageOps.contain(image.convert('RGB'), (700, 740)))
    canvas = Image.new('RGB', (1440, 820), '#edf2f7')
    draw = ImageDraw.Draw(canvas)
    draw.text((20, 10), 'SOURCE PHOTO + BACK-MAPPED REGION', fill='#17324d')
    draw.text((740, 10), 'RECTIFIED PAGE + SELECTED REGION', fill='#17324d')
    for i, image in enumerate(panels):
        canvas.paste(image, (20+i*720+(700-image.width)//2, 40))
    draw.text((20, 795), 'Offline annotation replay only. NOT automatic detection or physical projection validation.', fill='#6b7280')
    canvas.save(output)


def verify():
    directory = HERE/'mapping-runs'/datetime.now().astimezone().strftime('verification-%Y%m%d-%H%M%S-%f')
    directory.mkdir(parents=True, exist_ok=False)
    env = {**os.environ, 'PYTHONUTF8': '1'}
    completed = subprocess.run([sys.executable, '-m', 'unittest', 'test_paper_mapping',
                                'test_paper_mapping_gui', '-v'], cwd=HERE, env=env,
                               capture_output=True, text=True, encoding='utf-8')
    log = completed.stdout + completed.stderr
    (directory/'tests.log').write_text(log, encoding='utf-8')
    print(log)
    if completed.returncode:
        raise RuntimeError(f'测试失败：{directory / "tests.log"}')
    gt = json.loads((REPO/'paper-bench/ground_truth.json').read_text(encoding='utf-8'))
    runs = []
    for name, reference in PAIRS.items():
        source = REPO/'pic'/name
        # 不仅比较文件名/尺寸，逐像素确认已有标注属于同一张图。
        if not np.array_equal(read_image(source), read_image(HERE/'photos'/reference)):
            raise ValueError(f'{name} 与 {reference} 像素不一致，不可直接复用标注')
        session = Session(source)
        session.set_quad(gt[reference]['quad'])
        session.corner_source = 'existing_annotation_replay'
        session.provenance = f'paper-bench/ground_truth.json::{reference}；两输入解码像素完全一致；不是新人工真值或自动检测'
        w, h = np.array(session.page_size)-1
        session.set_roi((.12*w, .24*h, .89*w, .49*h))
        output = session.export(directory/'photos')
        reloaded = Session.load(output/'session.json')
        np.testing.assert_allclose(reloaded.mapping.quad, session.mapping.quad, atol=1e-9)
        preview(output/'source_overlay.png', output/'rectified_overlay.png', output/'preview.png')
        runs.append({'image': name, 'annotation_key': reference, 'identical_decoded_pixels': True,
                     'source_sha256': session.source_sha256,
                     'output_relative': str(output.relative_to(directory)), 'session_reload': 'passed'})
    # 实拍图上的真实 Tk 事件回放，坐标由目测种子产生、经屏幕像素取整；不冒充用户操作。
    root = tk.Tk()
    errors = []
    root.report_callback_exception = lambda *args: errors.append(str(args))
    try:
        root.geometry('1280x850+30+30')
        app = PaperMappingApp(root, REPO/'pic'/GUI_SEED_IMAGE)
        root.update()
        for point in GUI_SEED_QUAD:
            x, y = np.rint(app.left.transform.to_view(point)).astype(int)
            app.left.event_generate('<ButtonPress-1>', x=x, y=y)
            app.left.event_generate('<ButtonRelease-1>', x=x, y=y)
            root.update()
        if app.session.mapping is None:
            raise AssertionError('实拍图 GUI 四角选择失败')
        for kind, point in [('<ButtonPress-1>', (100, 285)),
                            ('<B1-Motion>', (745, 580)), ('<ButtonRelease-1>', (745, 580))]:
            x, y = np.rint(app.right.transform.to_view(point)).astype(int)
            app.right.event_generate(kind, x=x, y=y)
            root.update()
        app.session.corner_source = 'scripted_gui_clicks_from_visual_seed'
        app.session.provenance = '脚本向真实 Tk 窗口发送鼠标事件；四角来自 750×1000 缩略图目测后乘4，非用户标注或精度真值'
        gui_output = app.save(directory/'gui-photo')
        root.update()
        capture = {'status': 'not_attempted'}
        try:
            # 只捕获指定窗口，避免前台别的应用遮挡时截到用户无关页面。
            ImageGrab.grab(window=root.winfo_id()).save(directory/'gui-screenshot.png')
            capture = {'status': 'saved_window_only', 'file': 'gui-screenshot.png'}
        except OSError as error:
            capture = {'status': 'unavailable', 'error': str(error)}
        if errors:
            raise AssertionError(errors)
    finally:
        root.destroy()
    source_files = [HERE/'paper_mapping_tool.py', HERE/'verify_paper_mapping.py',
                    HERE/'test_paper_mapping.py', HERE/'test_paper_mapping_gui.py',
                    *sorted((HERE/'paper_mapping').glob('*.py'))]
    summary = {'created_at': datetime.now().astimezone().isoformat(), 'tests': 'passed',
               'tests_log': 'tests.log', 'real_photos_annotation_replay': runs,
               'real_photo_gui_event_test': 'passed', 'tk_callback_errors': errors,
               'gui_output_relative': str(gui_output.relative_to(directory)), 'screenshot': capture,
               'gui_seed': {'image': GUI_SEED_IMAGE, 'quad_image_px': GUI_SEED_QUAD.tolist(),
                            'source': 'assistant_visual_approximation_not_ground_truth'},
               'hardware_tested': False, 'automatic_detector_tested': False,
               'source_hashes': {str(p.relative_to(HERE)): hashlib.sha256(p.read_bytes()).hexdigest()
                                 for p in source_files}}
    (directory/'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'验证记录：{directory}')
    return directory


if __name__ == '__main__':
    verify()
