"""单张照片的交互状态与可重放导出；不修改输入图片和评测标注。"""
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import platform
import uuid

import cv2
import numpy as np

from .geometry import Mapping


def read_image(path):
    """沿用旧 demo 的 imdecode/fromfile 思路，支持 Windows 中文路径。"""
    image = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f'无法解码图片：{path}')
    return image


def write_image(path, image):
    ok, encoded = cv2.imencode(Path(path).suffix, image)
    if not ok:
        raise ValueError(f'图片编码失败：{path}')
    encoded.tofile(path)


class Session:
    def __init__(self, source):
        self.source = Path(source).resolve()
        # 校验的是解码时的同一份字节，而不是导出时才给可能已变化的源图做哈希。
        raw = self.source.read_bytes()
        self.source_sha256 = hashlib.sha256(raw).hexdigest()
        self.image = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_COLOR)
        if self.image is None:
            raise ValueError(f'无法解码图片：{self.source}')
        self.corners = []
        self.mapping = None
        self.rectified = None
        self.roi = None
        self.page_size = (840, 1188)
        self.corner_source = 'manual'
        self.provenance = '用户按印刷页面阅读方向选择四角；不是检测结果或精度真值'
        self.confirm_a4 = False

    @property
    def image_size(self):
        return self.image.shape[1], self.image.shape[0]

    def set_quad(self, points, page_size=None):
        """先验证/生成成功再提交状态；失败不会污染已有可用四角。"""
        mapping = Mapping(points, self.image_size, page_size or self.page_size)
        rectified = mapping.warp(self.image)
        self.mapping = mapping
        self.rectified = rectified
        self.corners = mapping.quad.tolist()
        self.page_size = mapping.page_size
        self.roi = None  # 四角或展开尺寸变更后，旧选区不能继续沿用。

    def add_corner(self, point):
        if len(self.corners) >= 4:
            raise ValueError('已有四角；拖动角点微调，或点击“重选四角”')
        p = np.asarray(point, dtype=float)
        if (p.shape != (2,) or not np.isfinite(p).all() or (p < 0).any() or
                (p > np.array(self.image_size)-1).any()):
            raise ValueError('请选择原图内部的有效坐标')
        candidate = self.corners + [p.tolist()]
        if len(candidate) == 4:
            self.set_quad(candidate)
        else:
            self.corners = candidate

    def move_corner(self, index, point):
        if self.mapping is None:
            raise ValueError('请先选完四角')
        candidate = np.array(self.corners)
        candidate[index] = point
        self.set_quad(candidate)
        self.corner_source = 'manual'
        self.provenance = '用户手工拖动四角；不是检测结果或精度真值'

    def undo_corner(self):
        self.corners = self.corners[:-1]
        self.mapping = self.rectified = self.roi = None
        self.corner_source = 'manual'

    def clear(self):
        self.corners = []
        self.mapping = self.rectified = self.roi = None
        self.corner_source = 'manual'

    def set_roi(self, box):
        if self.mapping is None:
            raise ValueError('请先选择四角，得到展开图')
        points = self.mapping.roi_points(box)
        self.roi = (float(points[0, 0]), float(points[0, 1]),
                    float(points[2, 0]), float(points[2, 1]))

    def overlays(self):
        if self.mapping is None:
            raise ValueError('尚未建立纸面映射')
        original, page = self.image.copy(), self.rectified.copy()
        thickness = max(2, round(max(self.image_size)/900))
        cv2.polylines(original, [np.rint(self.mapping.quad).astype(np.int32)],
                      True, (60, 220, 80), thickness)
        if self.roi is not None:
            points = self.mapping.roi_points(self.roi)
            projected = self.mapping.to_image(points)
            for image, quad, width in [(original, projected, thickness), (page, points, 3)]:
                # 只画细框，不整体压暗/遮住纸上文字。
                cv2.polylines(image, [np.rint(quad).astype(np.int32)], True, (0, 150, 255), width)
                for i, p in enumerate(quad):
                    cv2.putText(image, str(i+1), tuple(np.rint(p).astype(int)),
                                cv2.FONT_HERSHEY_SIMPLEX, .7 if image is page else .9,
                                (0, 100, 240), 2, cv2.LINE_AA)
        return original, page

    def export(self, output_root):
        if self.mapping is None:
            raise ValueError('请先选完纸张四角，再保存；题目选区为可选')
        if hashlib.sha256(self.source.read_bytes()).hexdigest() != self.source_sha256:
            raise ValueError('输入图片自打开后已改变，请重新打开，避免错误记录来源')
        output_root = Path(output_root).resolve()
        name = datetime.now().astimezone().strftime('%Y%m%d-%H%M%S-%f') + '-' + uuid.uuid4().hex[:6]
        output = output_root / (self.source.stem + '-' + name)
        output.mkdir(parents=True, exist_ok=False)  # 永远建新目录，不覆盖已有结果。
        source_overlay, page_overlay = self.overlays()
        write_image(output/'source_overlay.png', source_overlay)
        write_image(output/'rectified.png', self.rectified)
        write_image(output/'rectified_overlay.png', page_overlay)
        mapping = self.mapping
        roi_payload = None
        # 只有四角也能保存，不伪造一个全页选区来冒充用户框选。
        page_points = mapping.page_quad
        if self.roi is not None:
            x0, y0, x1, y1 = self.roi
            crop = self.rectified[int(np.floor(y0)):int(np.ceil(y1))+1,
                                  int(np.floor(x0)):int(np.ceil(x1))+1]
            write_image(output/'roi.png', crop)
            page_points = mapping.roi_points(self.roi)
            normalized = page_points / (np.array(mapping.page_size)-1)
            roi_payload = {'page_px': page_points.tolist(), 'normalized': normalized.tolist(),
                           'image_px': mapping.to_image(page_points).tolist(),
                           'assumed_mm': (normalized*[210, 297]).tolist() if self.confirm_a4 else None}
        source_points = mapping.to_image(page_points)
        # 这是数值自洽检查，不是使用独立真值测量定位误差。
        numerical = np.linalg.norm(mapping.to_page(source_points)-page_points, axis=1).max()
        try:
            relative = os.path.relpath(self.source, output)
        except ValueError:  # 不同盘符无法生成相对路径，保留绝对路径作后备。
            relative = None
        payload = {
            'schema': 'paper-mapping/1',
            'created_at': datetime.now().astimezone().isoformat(),
            'source': {'relative_path': relative, 'absolute_path': str(self.source),
                       'sha256': self.source_sha256, 'size_px': list(self.image_size)},
            'corner_source': self.corner_source, 'provenance': self.provenance,
            'quad_image_px': mapping.quad.tolist(),
            'corner_order': ['page_top_left', 'page_top_right', 'page_bottom_right', 'page_bottom_left'],
            'page_size_px': list(mapping.page_size),
            'paper_size_mm': [210, 297] if self.confirm_a4 else None,
            'coordinate_convention': 'x right, y down; pixel centers 0..W-1, 0..H-1; normalized 0..1',
            'H_image_to_page': mapping.H_image_to_page.tolist(),
            'H_page_to_image': mapping.H_page_to_image.tolist(),
            'roi': roi_payload,  # null 表示只保存纸角；旧的带选区会话仍可读取。
            'validation': {'numerical_roundtrip_max_page_px': float(numerical),
                           'corner_accuracy_measured': False,
                           'physical_projection_tested': False,
                           'warning': '仅照片上的平面映射；往返数值误差不是定位误差或投影精度'},
            'environment': {'python': platform.python_version(),
                            'opencv': cv2.__version__, 'numpy': np.__version__},
        }
        # JSON 最后写；没有 session.json 的目录表示导出尚未完整结束。
        (output/'session.json').write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
        return output

    @classmethod
    def load(cls, path):
        path = Path(path).resolve()
        payload = json.loads(path.read_text(encoding='utf-8'))
        if payload.get('schema') != 'paper-mapping/1':
            raise ValueError('不支持的会话版本；需要本工具导出的 session.json')
        candidates = []
        if payload['source'].get('relative_path'):
            candidates.append(path.parent / payload['source']['relative_path'])
        candidates.append(Path(payload['source']['absolute_path']))
        source = next((p for p in candidates if p.is_file()), None)
        if source is None:
            raise ValueError('会话源图不存在，请保留原图相对目录或重新打开图片')
        session = cls(source)
        if session.source_sha256 != payload['source']['sha256']:
            raise ValueError('源图 SHA-256 不匹配；拒绝把旧四角套到另一张图片')
        if list(session.image_size) != payload['source']['size_px']:
            raise ValueError('源图尺寸不匹配')
        # 不相信 JSON 保存的矩阵，始终由四角重新求解。
        session.set_quad(payload['quad_image_px'], payload['page_size_px'])
        if payload['roi'] is not None:
            roi = np.asarray(payload['roi']['page_px'], dtype=float)
            if roi.shape != (4, 2):
                raise ValueError('会话选区格式错误')
            session.set_roi((*roi[0], *roi[2]))
        session.confirm_a4 = payload.get('paper_size_mm') == [210, 297]
        session.corner_source = payload.get('corner_source', 'saved_session')
        session.provenance = payload.get('provenance', '保存会话重放')
        return session


def replay(path, output_root):
    return Session.load(path).export(output_root)
