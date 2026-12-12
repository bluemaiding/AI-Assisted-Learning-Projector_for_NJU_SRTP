"""自动候选 → 展开 → 人工选区 → 可回放导出；不访问云端或推断毫米。

复用归档版本的 geometry.py，保持归档只读。显示缩放不进入这里的坐标计算。
展开比例仅由图像中的边长估计，不是纸张物理比例或文字阅读方向识别。
"""
from datetime import datetime
import json
import math
import os
from pathlib import Path
import uuid

import cv2
import numpy as np

from geometry import Mapping
from pipeline import decode, sha_bytes, source_for, write_json


def estimated_page_size(quad, limit=1600):
    q = np.asarray(quad, float)
    if q.shape != (4, 2) or not np.isfinite(q).all():
        raise ValueError('没有有效的纸张四角')
    lengths = np.linalg.norm(np.roll(q, -1, axis=0)-q, axis=1)
    size = np.array([(lengths[0]+lengths[2])/2, (lengths[1]+lengths[3])/2])
    if size.min() < 2:
        raise ValueError('纸面候选四角退化')
    size *= min(1., (limit-1)/size.max())
    return tuple(max(2, round(float(x))+1) for x in size)


def _relative(source, folder):
    try:
        return os.path.relpath(source, folder)
    except ValueError:  # 不同盘符不伪造相对路径。
        return None


def _write_png(path, image):
    ok, encoded = cv2.imencode('.png', image)
    if not ok:
        raise ValueError(f'无法编码图片：{path}')
    encoded.tofile(path)


class PaperSelection:
    def __init__(self, source, quad, *, page_size=None, expected_sha256=None, provenance=None):
        self.source = Path(source).resolve()
        raw = self.source.read_bytes()
        self.source_sha256 = sha_bytes(raw)
        if expected_sha256 is not None and self.source_sha256 != expected_sha256:
            raise ValueError('原图发生变化，拒绝沿用旧四角或选区')
        self.image = decode(raw, self.source)
        size = (self.image.shape[1], self.image.shape[0])
        self.mapping = Mapping(quad, size, page_size or estimated_page_size(quad))
        self.rectified = self.mapping.warp(self.image)
        self.roi = None
        self.roi_source = None
        self.rotation_quarters = 0
        self.provenance = dict(provenance or {})

    @classmethod
    def from_detection(cls, item, report_path, *, page_size=None):
        # 部分出画、错误和拒识结果不能直接进入“完整纸面”流程。
        if (item.get('status') != 'candidate_not_semantic_orientation' or
                not item.get('is_full_page_candidate') or item.get('quad_image_px') is None):
            raise ValueError('本张没有完整纸面候选，不能展开；不沿用上一张选区')
        source = source_for(item, report_path)
        report = Path(report_path).resolve()
        model = cls(source, item['quad_image_px'], page_size=page_size,
                    expected_sha256=item['source_sha256'],
                    provenance={'detection_report': str(report),
                                'detection_report_sha256': sha_bytes(report.read_bytes()),
                                'detection_status': item['status']})
        if list(model.mapping.image_size) != item.get('size_px'):
            raise ValueError('检测记录的原图尺寸不匹配')
        return model

    def set_roi(self, box, *, source='programmatic'):
        points = self.mapping.roi_points(box)
        self.roi = (float(points[0,0]), float(points[0,1]),
                    float(points[2,0]), float(points[2,1]))
        self.roi_source = source

    def clear_roi(self):
        self.roi = None
        self.roi_source = None

    def image_points(self):
        return None if self.roi is None else self.mapping.to_image(self.mapping.roi_points(self.roi))

    def rotate_clockwise(self):
        # 新的 TL 使用旧 BL；交换展开宽高，保持四边形正向，不猜阅读方向。
        mapping = Mapping(np.roll(self.mapping.quad, 1, axis=0), self.mapping.image_size,
                          self.mapping.page_size[::-1])
        rectified = mapping.warp(self.image)
        self.mapping, self.rectified = mapping, rectified
        self.rotation_quarters = (self.rotation_quarters+1) % 4
        self.clear_roi()

    def crop_bounds(self):
        if self.roi is None:
            raise ValueError('请先在展开图上拖动框选题目，再保存')
        x0,y0,x1,y1 = self.roi
        # 用户选区是像素中心坐标；切片右下界是 exclusive，多出的覆盖像素明确记录。
        return [math.floor(x0), math.floor(y0), math.ceil(x1)+1, math.ceil(y1)+1]

    def overlays(self):
        original, page = self.image.copy(), self.rectified.copy()
        width = max(2, round(max(self.mapping.image_size)/900))
        cv2.polylines(original, [np.rint(self.mapping.quad).astype(np.int32)], True, (0,110,255), width)
        if self.roi is not None:
            for image, points, stroke in ((original,self.image_points(),width),
                    (page,self.mapping.roi_points(self.roi),2)):
                cv2.polylines(image,[np.rint(points).astype(np.int32)],True,(60,200,40),stroke)
        return original, page

    def export(self, output_root):
        bounds = self.crop_bounds()
        if sha_bytes(self.source.read_bytes()) != self.source_sha256:
            raise ValueError('原图发生变化，请重新检测；不保存错误归属的选区')
        output = Path(output_root).resolve() / (datetime.now().astimezone().strftime('%Y%m%d-%H%M%S-%f')
                                                + '-' + uuid.uuid4().hex[:6])
        output.mkdir(parents=True, exist_ok=False)
        original, page = self.overlays()
        x0,y0,x1,y1 = bounds
        crop = self.rectified[y0:y1,x0:x1]
        for name, image in (('roi.png',crop), ('rectified.png',self.rectified),
                            ('rectified_overlay.png',page), ('source_overlay.png',original)):
            _write_png(output/name, image)
        mapping = self.mapping
        points = mapping.roi_points(self.roi)
        translation = np.array([[1,0,x0],[0,1,y0],[0,0,1]],float)
        # 云端若返回裁图局部像素，先加裁剪偏移再回原图；不能把局部坐标当整页坐标。
        crop_to_image = mapping.H_page_to_image @ translation
        numerical = np.linalg.norm(mapping.to_page(self.image_points())-points,axis=1).max()
        payload = {
            'schema':'paper-selection/1', 'created_at':datetime.now().astimezone().isoformat(),
            'source':{'absolute_path':str(self.source), 'relative_path':_relative(self.source,output),
                      'sha256':self.source_sha256, 'size_px':list(mapping.image_size)},
            'provenance':self.provenance, 'corner_source':'automatic_candidate',
            'quad_image_px':mapping.quad.tolist(), 'page_size_px':list(mapping.page_size),
            'paper_size_mm':None, 'rotation_quarters_clockwise':self.rotation_quarters,
            'semantic_orientation_verified':False,
            'page_size_note':'由图像边长估计的展开画布；非物理比例、非A4尺寸',
            'coordinate_convention':'x right, y down; pixel centers 0..W-1, 0..H-1; crop bounds exclusive',
            'H_image_to_page':mapping.H_image_to_page.tolist(),
            'H_page_to_image':mapping.H_page_to_image.tolist(),
            'H_crop_to_image':crop_to_image.tolist(),
            'roi':{'box_page_px':list(self.roi), 'page_px':points.tolist(),
                   'image_px':self.image_points().tolist(),
                   'normalized':(points/(np.array(mapping.page_size)-1)).tolist(),
                   'crop_box_page_px_xyxy_exclusive':bounds,
                   'crop_size_px':[x1-x0,y1-y0], 'selection_source':self.roi_source},
            'validation':{'numerical_roundtrip_max_page_px':float(numerical),
                          'corner_accuracy_measured':False, 'physical_projection_tested':False,
                          'cloud_ocr_called':False,
                          'warning':'仅照片坐标链路；数值往返误差不是检测精度或真实投影误差'},
            'files':{'crop':'roi.png','page':'rectified.png','page_overlay':'rectified_overlay.png',
                     'source_overlay':'source_overlay.png'},
        }
        # 最后写完整记录：没有 selection.json 表示导出未完整结束。
        write_json(output/'selection.json',payload)
        return output

    @classmethod
    def load(cls, path):
        path = Path(path).resolve()
        payload = json.loads(path.read_text(encoding='utf-8'))
        if payload.get('schema') != 'paper-selection/1':
            raise ValueError('不是本入口生成的 selection.json')
        info = payload['source']
        candidates = []
        if info.get('relative_path'):
            candidates.append(path.parent/info['relative_path'])
        candidates.append(Path(info['absolute_path']))
        source = next((p for p in candidates if p.is_file() and sha_bytes(p.read_bytes())==info['sha256']),None)
        if source is None:
            raise ValueError('选区原图缺失或发生变化，不能回放')
        # 不直接信任保存的矩阵，使用四角重新计算。
        model = cls(source,payload['quad_image_px'],page_size=payload['page_size_px'],
                    expected_sha256=info['sha256'],provenance=payload.get('provenance'))
        if list(model.mapping.image_size) != info['size_px']:
            raise ValueError('选区原图尺寸不匹配')
        turns = payload.get('rotation_quarters_clockwise',0)
        if type(turns) is not int or not 0 <= turns <= 3:
            raise ValueError('选区旋转次数无效')
        model.rotation_quarters = turns
        model.set_roi(payload['roi']['box_page_px'],source=payload['roi'].get('selection_source','saved_selection'))
        return model
