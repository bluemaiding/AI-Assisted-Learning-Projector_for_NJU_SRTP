"""实验性离线诊断：旁观原函数返回时的中间量，不修改原算法文件。

运行：python -X utf8 diagnose_paper_review.py --batch <batch.json>
只降低最终强度门槛的运行是反事实探针，不是改进版检测器。
"""
import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import platform
import sys
import time

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

from paper_mapping.review import ReviewBatch, load_manifest

HERE = Path(__file__).resolve().parent


def plain(value):
    if isinstance(value, np.ndarray):
        return plain(value.tolist())
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    if isinstance(value, (np.integer, np.floating)):
        value = value.item()
    if isinstance(value, float) and not np.isfinite(value):
        return None
    return value


def inspect_run(bench, image, strength_override=None):
    """profile 回调只读取返回时的局部量；finally 保证探针状态可恢复。"""
    report = {'edges': [], 'error': None}
    previous_profile = sys.getprofile()
    original_strength = bench.TR_MIN_STRENGTH
    original_sides = list(bench.TR_SIDES)
    target = bench.text_refine.__code__
    edge_code = getattr(getattr(bench, 'tr_edge_line', None), '__code__', None)

    def observe(frame, event, result):
        if event != 'return':
            return
        state = frame.f_locals
        if frame.f_code is edge_code:
            record = {key: plain(state[key]) for key in
                      ('a', 'b', 'outward', 'dmax', 'line', 'strength', 'r') if key in state}
            record['accepted'] = result is not None
            record['inlier_count'] = int(state['k'].sum()) if state.get('k') is not None else None
            record['reason'] = ('accepted' if result is not None else
                                'weak_strength' if 'strength' in state else 'no_supported_line')
            report['edges'].append(record)
        elif frame.f_code is target:
            for key, name in [('blk', 'coarse_quad'), ('Q', 'intersections'), ('asp', 'aspect_ratio')]:
                if key in state:
                    report[name] = plain(state[key])
    try:
        bench.TR_SIDES.clear()
        if strength_override is not None:
            bench.TR_MIN_STRENGTH = strength_override
        report['strength_threshold'] = float(bench.TR_MIN_STRENGTH)
        sys.setprofile(observe)
        quad = bench.text_refine(image)
        report['quad'] = plain(quad)
        report['status'] = 'not_detected' if quad is None else 'candidate'
        report['side_strengths'] = plain(bench.TR_SIDES)
    except Exception as error:
        report.update(status='error', quad=None, error=f'{type(error).__name__}: {error}')
    finally:
        sys.setprofile(previous_profile)
        bench.TR_MIN_STRENGTH = original_strength
        bench.TR_SIDES[:] = original_sides
    if report['status'] == 'error':
        report['stop_stage'] = 'exception'
    elif report['status'] == 'candidate':
        report['stop_stage'] = 'accepted_candidate'
    elif report.get('coarse_quad') is None:
        report['stop_stage'] = 'coarse_localization'
    elif any(not edge['accepted'] for edge in report['edges']):
        report['stop_stage'] = 'edge_fitting'
    elif 'intersections' in report:
        q = np.asarray(report['intersections'], dtype=float)
        convex = bool(np.isfinite(q).all() and cv2.isContourConvex(q.astype(np.int32)))
        report['convex'] = convex
        report['stop_stage'] = 'geometry_validation'
    else:
        report['stop_stage'] = 'unknown'
    return report


def overlap(quad, manual):
    """比较覆盖区域，不假定人工角点达到像素真值，不涉及毫米。"""
    if quad is None:
        return None
    a, b = np.asarray(quad, np.float32), np.asarray(manual, np.float32)
    if not np.isfinite(a).all() or not cv2.isContourConvex(a):
        return None
    intersection, _ = cv2.intersectConvexConvex(a, b)
    union = cv2.contourArea(a) + cv2.contourArea(b) - intersection
    return float(intersection / union) if union > 0 else None


def draw_panel(image, manual, run, kind):
    raw = Image.fromarray(cv2.cvtColor(image, cv2.COLOR_BGR2RGB))
    small = ImageOps.contain(raw, (470, 460))
    scale = np.array([small.width/raw.width, small.height/raw.height])
    draw = ImageDraw.Draw(small)
    def polygon(q, color, width):
        if q is not None and np.isfinite(np.asarray(q, dtype=float)).all():
            points = [tuple(p) for p in np.asarray(q)*scale]
            draw.line(points+[points[0]], fill=color, width=width)
    if kind == 'coarse':
        polygon(run.get('coarse_quad'), '#40a8ff', 4)
    elif kind == 'edges':
        for edge in run['edges']:
            line = edge.get('line')
            if line is None:
                continue
            vx, vy, x, y = line
            a, b = (np.array([x, y])-100000*np.array([vx, vy]))*scale, (np.array([x, y])+100000*np.array([vx, vy]))*scale
            hit, start, end = cv2.clipLine((0, 0, small.width, small.height),
                                          tuple(np.rint(a).astype(int)), tuple(np.rint(b).astype(int)))
            if hit:
                draw.line([start, end], fill='#fb923c' if edge['accepted'] else '#ed374a', width=3)
        polygon(run.get('intersections'), '#fb923c', 3)
    else:
        polygon(run.get('quad'), '#e85cdb', 4)
        # 即使仍被拒绝也显示交点，明确不冒充输出结果。
        if run.get('quad') is None:
            polygon(run.get('intersections'), '#e85cdb', 2)
    polygon(manual, '#18c76b', 2)
    return small


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--batch', type=Path, required=True)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    manifest = args.batch.resolve()
    sources, saved = load_manifest(manifest)
    annotations = ReviewBatch(sources, manifest.parent/'annotations')
    if annotations.saved_count != len(sources) or annotations.warnings:
        raise ValueError('须先保存完整人工四角，且无恢复警告')
    sys.path.insert(0, str(HERE.parent/'paper-bench'))
    import paper_bench as bench
    stamp = datetime.now().astimezone().strftime('%Y%m%d-%H%M%S-%f')
    output = (args.output or manifest.parent/f'diagnosis-{stamp}').resolve()
    output.mkdir(parents=True, exist_ok=False)
    detector_path = Path(bench.__file__)
    protected = [detector_path, manifest, HERE.parent/'paper-bench/ground_truth.json',
                 *sources, *list((manifest.parent/'annotations').glob('*/session.json'))]
    hashes = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in protected}
    (output/'detector-source.py').write_bytes(detector_path.read_bytes())
    report = {'schema': 'paper-diagnosis/1', 'created_at': datetime.now().astimezone().isoformat(),
              'command': sys.argv, 'script_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
              'protected_sha256': hashes, 'environment': {'python': platform.python_version(),
              'opencv': cv2.__version__, 'numpy': np.__version__},
              'hypotheses': ['weak boundary strength gate', 'wrong edge yields invalid geometry',
                             'coarse text region incorrect'], 'items': [],
              'relaxed_is_diagnostic_only': True, 'manual_labels_not_detector_inputs': True}
    titles = {'accepted_candidate': '输出候选', 'coarse_localization': '文字块未找到',
              'edge_fitting': '纸边拟合/强度拒绝', 'geometry_validation': '几何检查拒绝',
              'exception': '异常', 'unknown': '待查'}
    font = ImageFont.truetype('C:/Windows/Fonts/msyh.ttc', 20)
    sheet = Image.new('RGB', (1500, 80+len(sources)*550), '#edf2f7')
    draw = ImageDraw.Draw(sheet)
    draw.text((12, 10), '绿＝人工纸边；蓝＝文字粗框；橙＝拟合边；红＝拒绝边；紫＝临时放开门槛后的交点', font=font, fill='#183348')
    draw.text((12, 40), '只诊断五张照片；不修改原检测器，不把放开门槛或人工展开当作自动定位成功。', font=font, fill='#183348')
    for i, source in enumerate(sources):
        session = annotations.get(i)
        # 独立运行与旁观运行必须一致，先确认探针没有改变输出。
        t0 = time.perf_counter()
        original = bench.text_refine(session.image)
        elapsed = time.perf_counter()-t0
        normal = inspect_run(bench, session.image)
        expected = saved[source].get('quad_image_px')
        def equal(a, b):
            return (a is None and b is None) or (a is not None and b is not None and np.allclose(a,b,rtol=0,atol=1e-5))
        if not equal(original, normal['quad']) or not equal(original, expected):
            raise ValueError(f'当前结果/旁观结果与已有基线不一致：{source.name}')
        relaxed = inspect_run(bench, session.image, strength_override=0.0)
        item = {'image': str(source), 'label': saved[source]['label'],
                'annotation': str((annotations.outputs[source]/'session.json').resolve()),
                'direct_seconds_not_profiled': elapsed, 'baseline_reproduced': True,
                'instrumentation_equivalent': True, 'normal': normal, 'strength_gate_disabled': relaxed,
                'normal_area_overlap_iou': overlap(normal['quad'], session.corners),
                'relaxed_area_overlap_iou': overlap(relaxed['quad'], session.corners)}
        report['items'].append(item)
        y = 80+i*550
        for col, kind in enumerate(('coarse', 'edges', 'relaxed')):
            run = relaxed if kind == 'relaxed' else normal
            title = (f'{i+1}. 文字粗定位' if kind == 'coarse' else titles[run['stop_stage']] +
                     ('（原门槛）' if kind == 'edges' else '（临时强度门槛=0）'))
            draw.text((col*500+10, y), title, font=font, fill='#183348')
            panel = draw_panel(session.image, session.corners, run, kind)
            sheet.paste(panel, (col*500+(500-panel.width)//2, y+38))
        draw.text((10, y+506), source.name, font=font, fill='#183348')
        (output/'diagnosis.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
        sheet.save(output/'diagnosis-overview.png')
        print(f'{i+1}/{len(sources)} {source.name}: {normal["stop_stage"]}; relaxed={relaxed["stop_stage"]}; iou={item["relaxed_area_overlap_iou"]}', flush=True)
    for path, digest in hashes.items():
        if hashlib.sha256(Path(path).read_bytes()).hexdigest() != digest:
            raise ValueError(f'受保护输入运行中发生变化：{path}')
    report['all_protected_inputs_unchanged'] = True
    (output/'diagnosis.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
    print('RESULT:', output, flush=True)


if __name__ == '__main__':
    main()
