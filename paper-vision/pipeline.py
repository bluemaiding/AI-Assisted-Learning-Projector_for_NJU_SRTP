"""图片 -> 冻结检测器 -> 原尺寸叠框图；不读取人工标注，不推断物理尺寸。"""
from collections import Counter
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import platform
import time
import uuid

import cv2
import numpy as np

from detector import detect_paper

IMAGE_SUFFIXES = {'.jpg', '.jpeg', '.png', '.bmp', '.webp', '.tif', '.tiff'}
STATUS = {'candidate_not_semantic_orientation': '纸张候选（不保证正确）',
          'partial_page_needs_review': '靠近画面边缘，可能不完整，需检查',
          'insufficient_text_evidence': '未检出：文字证据不足',
          'no_page_boundary_candidates': '未检出：没有合适边界',
          'boundary_or_text_validation_failed': '未检出：边界或文字检查未通过',
          'error': '读取或检测失败'}


def sha_bytes(data):
    return hashlib.sha256(data).hexdigest()


def image_files(folder):
    """只读当前文件夹，避免误把子目录中的旧框图再次当原图检测。"""
    return sorted(p for p in Path(folder).iterdir() if p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES)


def read_image(path):
    return decode(Path(path).read_bytes(), path)


def decode(raw, path):
    image = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f'无法解码图片：{path}')
    return image


def validate_quad(quad, width, height):
    if quad is None:
        return None
    q = np.asarray(quad, float)
    if q.shape != (4, 2) or not np.isfinite(q).all():
        raise ValueError('检测器没有返回有效的四个角点')
    if (q < 0).any() or (q > [width-1, height-1]).any():
        raise ValueError('检测角点超出图片')
    if not cv2.isContourConvex(q.astype(np.float32)) or cv2.contourArea(q.astype(np.float32)) < 1:
        raise ValueError('检测四角交叉或退化')
    return q


def overlay_image(image, quad):
    result = image.copy()
    if quad is not None:
        width = max(2, round(max(image.shape[:2]) / 450))
        points = np.rint(quad).astype(np.int32)
        cv2.polylines(result, [points], True, (0, 110, 255), width, cv2.LINE_AA)
        for index, point in enumerate(points, 1):
            cv2.circle(result, tuple(point), width * 2, (0, 110, 255), -1, cv2.LINE_AA)
            cv2.putText(result, str(index), tuple(point + [width * 2, width * 3]),
                        cv2.FONT_HERSHEY_SIMPLEX, max(.5, width / 4), (0, 70, 210), width, cv2.LINE_AA)
    return result


def write_json(path, payload):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    temp.replace(path)


def run_batch(sources, output_root, *, detector=None, cancel=None, progress=None):
    sources = [Path(p).resolve() for p in sources]
    if not sources:
        raise ValueError('没有选择图片，请先把照片放入待测图片')
    detector = detector or detect_paper
    output = Path(output_root).resolve() / (datetime.now().astimezone().strftime('%Y%m%d-%H%M%S-%f') + '-' + uuid.uuid4().hex[:6])
    output.mkdir(parents=True, exist_ok=False)
    report_path = output / 'result.json'
    report = {'schema': 'paper-locator-run/1', 'created_at': datetime.now().astimezone().isoformat(),
              'total': len(sources), 'processed': 0, 'complete': False, 'cancelled': False, 'items': [],
              'detector_sha256': sha_bytes(Path(__file__).with_name('detector.py').read_bytes()),
              'environment': {'python': platform.python_version(), 'opencv': cv2.__version__, 'numpy': np.__version__},
              'accuracy_measured': False, 'physical_size_measured': False,
              'note': '四角是原图像素坐标；返回候选不等于找对纸。未检出不等于图中无纸。无人工真值，不计算准确率。'}
    write_json(report_path, report)
    for index, source in enumerate(sources, 1):
        if cancel is not None and cancel.is_set():
            report['cancelled'] = True
            break
        item = {'source': str(source), 'source_relative': os.path.relpath(source, output)
                if source.drive == output.drive else None, 'source_sha256': None,
                'quad_image_px': None, 'paper_size_mm': None, 'overlay': None,
                'is_full_page_candidate': False, 'size_px': None}
        start = time.perf_counter()
        try:
            raw = source.read_bytes()
            item['source_sha256'] = sha_bytes(raw)
            image = decode(raw, source)
            height, width = image.shape[:2]
            item['size_px'] = [width, height]
            result = detector(image)
            quad = validate_quad(result.quad, width, height)
            item.update(status=result.reason, quad_image_px=None if quad is None else quad.tolist(),
                        diagnostics=result.diagnostics,
                        is_full_page_candidate=quad is not None and result.reason == 'candidate_not_semantic_orientation')
            filename = f'{index:03d}-{source.stem}.png'
            ok, encoded = cv2.imencode('.png', overlay_image(image, quad))
            if not ok:
                raise ValueError('无法保存叠框图片')
            encoded.tofile(output / filename)
            item['overlay'] = filename
        except Exception as error:
            # 一张失败也保留记录，不吞掉失败、复用上一张框或跳过分母。
            item.update(status='error', error=f'{type(error).__name__}: {error}',
                        quad_image_px=None, overlay=None, is_full_page_candidate=False)
        item['elapsed_ms'] = (time.perf_counter() - start) * 1000
        report['items'].append(item)
        report['processed'] = len(report['items'])
        report['counts'] = dict(Counter(x['status'] for x in report['items']))
        write_json(report_path, report)
        if progress:
            progress(index, len(sources), item)
    report['complete'] = report['processed'] == report['total']
    write_json(report_path, report)
    return report_path


def load_run(path):
    payload = json.loads(Path(path).read_text(encoding='utf-8'))
    if payload.get('schema') != 'paper-locator-run/1' or not isinstance(payload.get('items'), list):
        raise ValueError('不是本入口生成的检测记录')
    return payload


def source_for(item, report_path):
    candidates = []
    if item.get('source_relative'):
        candidates.append((Path(report_path).parent / item['source_relative']).resolve())
    candidates.append(Path(item['source']))
    for source in candidates:
        if source.is_file() and sha_bytes(source.read_bytes()) == item['source_sha256']:
            return source
    raise ValueError('原图已移动、缺失或发生变化；不把旧框套到另一张图片上')
