"""新照片先导检查：冻结检测输出，独立保存人工角点，再比较粗区域。

只排除字节/解码像素完全相同的副本，不声称自动排除了重编码、裁切或同场景。
不训练、不调参；程序测试中的合成照片不能作为新的实拍验证。
"""
from collections import Counter
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import platform
import time

import cv2
import numpy as np

from .detection import detect_paper
from .review import load_manifest
from .session import Session


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def fingerprint(path):
    raw = Path(path).read_bytes()
    image = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f'无法解码照片：{path}')
    # 加入形状，避免把不同行列但相同字节序列当成同一张图。
    digest = hashlib.sha256(str(image.shape).encode('ascii') + image.tobytes()).hexdigest()
    return {'sha256': hashlib.sha256(raw).hexdigest(), 'decoded_pixels_sha256': digest}, image


def reference_index(reports):
    byte_hashes, pixel_hashes, evidence = set(), set(), {}
    if not reports:
        raise ValueError('须提供已使用照片的历史记录，不能把未知历史当作全新样本')
    for path in reports:
        path = Path(path).resolve()
        payload = json.loads(path.read_text(encoding='utf-8'))
        if payload.get('schema') not in {'paper-detector-evaluation/1', 'paper-review/1'} or not payload.get('items'):
            raise ValueError(f'历史报告格式不支持：{path}')
        evidence[str(path)] = sha(path)
        for item in payload['items']:
            source = (path.parent / item['image']).resolve()
            expected = item.get('source_sha256', item.get('sha256'))
            fp, _ = fingerprint(source)
            if fp['sha256'] != expected:
                raise ValueError(f'历史照片发生变化：{source}')
            byte_hashes.add(fp['sha256'])
            pixel_hashes.add(fp['decoded_pixels_sha256'])
    return byte_hashes, pixel_hashes, evidence


def prepare_batch(sources, output, reference_reports, *, capture_attested=False, progress=None):
    """先去重及冻结，再检测；拒绝整个重复批次，不偷偷删掉不利/失败图片。"""
    sources = [Path(p).resolve() for p in sources]
    if not sources or len(set(sources)) != len(sources):
        raise ValueError('请选择非空且路径不重复的新照片')
    if len({p.name.casefold() for p in sources}) != len(sources):
        raise ValueError('照片文件名重复，现有标注窗口不能区分；请先自行使用不同文件名')
    if progress:
        progress('核对历史照片和像素副本，不运行旧算法……')
    byte_hashes, pixel_hashes, evidence = reference_index(reference_reports)
    inputs = []
    for source in sources:
        fp, _ = fingerprint(source)
        if fp['sha256'] in byte_hashes or fp['decoded_pixels_sha256'] in pixel_hashes:
            raise ValueError(f'不是全新照片（已测或重复像素）：{source.name}。请重新拍摄，不要改名或换格式。')
        byte_hashes.add(fp['sha256']); pixel_hashes.add(fp['decoded_pixels_sha256'])
        inputs.append(fp)
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    detector_path = Path(__file__).with_name('detection.py')
    detector_source = detector_path.read_bytes()
    (output/'detector-source.py').write_bytes(detector_source)
    payload = {'schema': 'paper-review/1', 'scope': 'new_full_flat_single_page_pilot',
               'created_at': datetime.now().astimezone().isoformat(),
               'detector_source_sha256': hashlib.sha256(detector_source).hexdigest(),
               'reference_report_sha256': evidence,
               'capture_attested_by_user': bool(capture_attested),
               'generalization_verified': False,
               'protocol': {'target': '完整入镜、平整、单张纸；书页/出画/遮挡另测',
                            'rough_area_iou_guard': .85, 'misses_count_as_failures': True,
                            'annotation_order': '先独立点四角并保存，再显示自动框；不是精密边缘真值',
                            'independence_limit': '完全相同副本可自动排除；重编码/裁切/同场景仍需用户确认；少量便利样本不证明一般准确率'},
               'environment': {'python': platform.python_version(), 'opencv': cv2.__version__, 'numpy': np.__version__},
               'items': []}
    manifest = output/'batch.json'
    for i, (source, expected) in enumerate(zip(sources, inputs)):
        if progress:
            progress(f'检测 {i+1}/{len(sources)}：{source.name}')
        fp, image = fingerprint(source)
        if fp != expected:
            raise ValueError(f'准备过程中照片变化：{source}')
        t0 = time.perf_counter(); error = None
        try:
            result = detect_paper(image)
            quad = None if result.quad is None else result.quad.tolist()
            status, diagnostics = result.reason, result.diagnostics
        except Exception as exc:
            # 一张失败也必须保留，不从总数中删掉；用户可继续人工标注。
            error = f'{type(exc).__name__}: {exc}'
            quad, status, diagnostics = None, 'error', {}
        item = {'image': os.path.relpath(source, output), **fp, 'quad_image_px': quad,
                'status': status, 'error': error, 'elapsed_ms': (time.perf_counter()-t0)*1000,
                'diagnostics': diagnostics}
        payload['items'].append(item)
        # 中断时保留已完成记录，但没有 prepared_complete 的批次不能拿来宣称完整检查。
        manifest.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    if detector_path.read_bytes() != detector_source:
        raise ValueError('检测器在本批运行期间发生变化，不能混用版本')
    if any(sha(p) != fp['sha256'] for p, fp in zip(sources, inputs)):
        raise ValueError('检测期间原图发生变化')
    payload['prepared_complete'] = True
    manifest.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    return manifest


def summarize_batch(manifest):
    """读取冻结的自动框与独立人工保存，不重新检测，不把缺失/错误剔出分母。"""
    manifest = Path(manifest).resolve()
    payload = json.loads(manifest.read_text(encoding='utf-8'))
    if payload.get('scope') != 'new_full_flat_single_page_pilot' or not payload.get('prepared_complete'):
        raise ValueError('不是完整准备的新照片批次')
    if sha(manifest.parent/'detector-source.py') != payload['detector_source_sha256']:
        raise ValueError('冻结检测器副本变化')
    sources, automatic = load_manifest(manifest)
    # 看过算法后可以复查/修改，但统计必须保留首次独立保存，不能取最新一次贴着算法的标注。
    first = {}
    for path in sorted((manifest.parent/'annotations').glob('*/session.json')):
        saved = json.loads(path.read_text(encoding='utf-8'))
        source = Path(saved['source']['absolute_path']).resolve()
        if source in sources and source not in first and saved.get('corner_source') == 'manual':
            first[source] = (Session.load(path), path)
    items = []
    for i, source in enumerate(sources):
        item = automatic[source]; q = item.get('quad_image_px'); iou = None
        if source not in first:
            outcome = 'pending_annotation'
        elif item.get('error') or item['status'] == 'error':
            outcome = 'detector_error'
        elif q is None:
            outcome = 'not_detected'
        else:
            a = cv2.convexHull(np.asarray(q, np.float32))
            b = cv2.convexHull(np.asarray(first[source][0].corners, np.float32))
            inter, _ = cv2.intersectConvexConvex(a, b)
            union = cv2.contourArea(a)+cv2.contourArea(b)-inter
            if union <= 0:
                raise ValueError(f'四角区域退化：{source}')
            iou = float(inter/union)
            outcome = ('needs_confirmation' if item['status'] == 'partial_page_needs_review' else
                       'rough_region_match' if iou >= payload['protocol']['rough_area_iou_guard'] else 'region_mismatch')
        items.append({'image': str(source), 'outcome': outcome, 'rough_area_iou': iou,
                      'automatic_quad': q, 'manual_quad': first[source][0].corners if source in first else None,
                      'annotation_file': str(first[source][1]) if source in first else None})
    return {'schema': 'paper-fresh-summary/1', 'manifest': str(manifest), 'manifest_sha256': sha(manifest),
            'total': len(sources), 'saved': len(first), 'counts': dict(Counter(i['outcome'] for i in items)),
            'generalization_verified': False, 'precision_verified': False,
            'note': '粗区域吻合不等于精准贴边；本轮新拍摄与独立场景由用户确认。看完结果后调参，就只能作为开发集。',
            'items': items}
