"""实验性单批准备脚本：固定五张平面试卷，复跑原 text_refine，不读旧真值。"""
import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import platform
import sys
import time

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
SELECTION = [
    ('pic/20261129-205533.png', '斜放数学试卷'),
    ('pic/20261129-205713.png', '阴影与亮斑下的数学试卷'),
    ('paper-bench/photos/batch2_03_digital_hw.jpg', '含表格的电子学试卷'),
    ('paper-bench/photos/batch2_05_digital_rot2.jpg', '含手写和电路图的试卷'),
    ('paper-bench/photos/batch2_06_digital_90.jpg', '旋转约90度的试卷'),
]


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def prepare(output):
    sys.path.insert(0, str(REPO/'paper-bench'))
    import paper_bench as bench
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    detector_path = REPO/'paper-bench'/'paper_bench.py'
    detector_sha = sha(detector_path)
    items, pixel_hashes = [], set()
    font_path = Path('C:/Windows/Fonts/msyh.ttc')
    font = ImageFont.truetype(str(font_path), 21) if font_path.exists() else ImageFont.load_default(size=21)
    overview = Image.new('RGB', (1800, 640), '#edf2f7')
    for i, (relative, label) in enumerate(SELECTION, 1):
        path = REPO/relative
        before = sha(path)
        bgr = bench.imread_cn(str(path))
        if bgr is None:
            raise ValueError(f'读图失败：{path}')
        pixel_sha = hashlib.sha256(bgr.tobytes()).hexdigest()
        if pixel_sha in pixel_hashes:
            raise ValueError('选图存在相同解码像素，拒绝把副本算作不同照片')
        pixel_hashes.add(pixel_sha)
        t0 = time.perf_counter()
        error, quad = None, None
        bench.TR_SIDES.clear()  # 清除上张诊断数据，不改变检测参数或算法。
        try:
            quad = bench.text_refine(bgr)
        except Exception as exc:
            error = f'{type(exc).__name__}: {exc}'
        elapsed = (time.perf_counter()-t0)*1000
        status = 'error' if error else ('not_detected' if quad is None else 'candidate')
        item = {'image': os.path.relpath(path, output), 'label': label,
                'sha256': before, 'decoded_pixels_sha256': pixel_sha,
                'quad_image_px': None if quad is None else np.asarray(quad, dtype=float).tolist(),
                'status': status, 'error': error, 'elapsed_ms': elapsed,
                'side_diagnostics': list(bench.TR_SIDES)}
        items.append(item)
        print(f'{i}/5 {path.name}: {status} ({elapsed:.0f} ms)', flush=True)
        image = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
        image = ImageOps.contain(image, (340, 520))
        if quad is not None:
            q = np.asarray(quad)*[image.width/bgr.shape[1], image.height/bgr.shape[0]]
            points = [tuple(p) for p in q]
            ImageDraw.Draw(image).line(points+[points[0]], fill='#ff8d24', width=3)
        x = (i-1)*360
        overview.paste(image, (x+(360-image.width)//2, 82))
        d = ImageDraw.Draw(overview)
        d.text((x+8, 8), f'{i}. {label}', font=font, fill='#17324d')
        d.text((x+8, 42), '自动未检出' if quad is None else '自动候选（未确认）', font=font, fill='#8b5500')
        if sha(path) != before:
            raise ValueError('运行中原图发生变化')
    if sha(detector_path) != detector_sha:
        raise ValueError('运行中检测器发生变化')
    overview.save(output/'automatic-overview.png')
    payload = {'schema': 'paper-review/1', 'created_at': datetime.now().astimezone().isoformat(),
               'detector': 'text_refine', 'detector_source_sha256': detector_sha,
               'selection_note': '五张平面试卷的人工粗定位检查，不是随机样本或泛化精度评测；暂不混入书页',
               'environment': {'python': platform.python_version(), 'opencv': cv2.__version__, 'numpy': np.__version__},
               'generator_sha256': sha(__file__), 'items': items,
               'human_annotations': 'annotations/ 下新建会话；不自动填角、不覆盖 ground_truth.json'}
    manifest = output/'batch.json'
    manifest.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    return manifest


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=HERE/'mapping-runs'/datetime.now().astimezone().strftime('review-five-%Y%m%d-%H%M%S-%f'))
    args = parser.parse_args()
    print('BATCH:', prepare(args.output))
