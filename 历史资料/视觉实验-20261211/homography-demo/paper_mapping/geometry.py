"""纯几何层：原图像素 ↔ 展开画布像素；不涉及真实投影仪或毫米。"""
import cv2
import numpy as np


def _size(value, name, limit=None):
    a = np.asarray(value, dtype=float)
    if (a.shape != (2,) or not np.isfinite(a).all() or
            (a < 2).any() or (a != np.floor(a)).any()):
        raise ValueError(f'{name} 必须是两个不小于 2 的整数（宽、高）')
    if limit is not None and ((a > limit).any() or np.prod(a) > 16_000_000):
        raise ValueError('展开画布过大：单边最多 6000，总像素最多 1600 万')
    return tuple(int(x) for x in a)


def transform_points(points, matrix):
    """显式齐次除法，拒绝无穷远点；永远返回 N×2 浮点数组。"""
    p, h = np.asarray(points, dtype=float), np.asarray(matrix, dtype=float)
    if p.ndim != 2 or p.shape[1] != 2 or not np.isfinite(p).all():
        raise ValueError('点集必须是有限数值的 N×2 数组')
    if h.shape != (3, 3) or not np.isfinite(h).all():
        raise ValueError('单应矩阵必须是有限数值的 3×3 数组')
    homogeneous = np.c_[p, np.ones(len(p))] @ h.T
    if (np.abs(homogeneous[:, 2]) < 1e-12).any():
        raise ValueError('映射接近无穷远，不能进行齐次除法')
    result = homogeneous[:, :2] / homogeneous[:, 2:]
    if not np.isfinite(result).all():
        raise ValueError('映射产生非有限坐标')
    return result


def _normalize(points):
    center = points.mean(axis=0)
    scale = np.sqrt(2) / np.linalg.norm(points - center, axis=1).mean()
    matrix = np.array([[scale, 0, -scale * center[0]],
                       [0, scale, -scale * center[1]], [0, 0, 1]])
    return transform_points(points, matrix), matrix


def _homography(source, destination):
    """归一化 DLT，使用 float64，避免原图大坐标导致数值病态。"""
    src, ns = _normalize(source)
    dst, nd = _normalize(destination)
    rows = []
    for (x, y), (u, v) in zip(src, dst):
        rows.extend([[-x, -y, -1, 0, 0, 0, u*x, u*y, u],
                     [0, 0, 0, -x, -y, -1, v*x, v*y, v]])
    _, singular, vt = np.linalg.svd(np.asarray(rows))
    if singular[-1] < 1e-10 or singular[0] / singular[-1] > 1e10:
        raise ValueError('四角几何退化，无法稳定计算映射')
    h = np.linalg.inv(nd) @ vt[-1].reshape(3, 3) @ ns
    return h / np.linalg.norm(h)


class Mapping:
    """输入 quad 按纸面阅读方向 TL/TR/BR/BL；不自动排序、不猜纸张朝向。"""
    def __init__(self, quad, image_size, page_size=(840, 1188)):
        self.image_size = _size(image_size, '原图大小')
        self.page_size = _size(page_size, '展开画布', 6000)
        q = np.asarray(quad, dtype=float)
        if q.shape != (4, 2) or not np.isfinite(q).all():
            raise ValueError('需要 4 个有限坐标：纸面左上→右上→右下→左下')
        if (q < 0).any() or (q > np.array(self.image_size) - 1).any():
            raise ValueError('四角必须在原图内；本版不猜测画面外的纸角')
        edges = np.roll(q, -1, axis=0) - q
        following = np.roll(edges, -1, axis=0)
        cross = edges[:, 0] * following[:, 1] - edges[:, 1] * following[:, 0]
        # 图像 y 向下，TL/TR/BR/BL 的凸四边形每处叉积应为正。
        if (cross <= 1e-6).any() or (np.linalg.norm(edges, axis=1) < 2).any():
            raise ValueError('四角交叉、反序或退化；请按纸面左上→右上→右下→左下重新选择')
        self.quad = q.copy()
        w, h = self.page_size
        self.page_quad = np.array([[0, 0], [w-1, 0], [w-1, h-1], [0, h-1]], float)
        # 矩阵名固定写方向，防止把像素→画布误用于画布→像素。
        self.H_image_to_page = _homography(self.quad, self.page_quad)
        self.H_page_to_image = np.linalg.inv(self.H_image_to_page)

    def to_page(self, points):
        return transform_points(points, self.H_image_to_page)

    def to_image(self, points):
        return transform_points(points, self.H_page_to_image)

    def warp(self, image):
        if (image.shape[1], image.shape[0]) != self.image_size:
            raise ValueError('原图尺寸与四角所属图片不一致')
        return cv2.warpPerspective(image, self.H_image_to_page, self.page_size)

    def roi_points(self, box):
        b = np.asarray(box, dtype=float)
        if b.shape != (4,) or not np.isfinite(b).all():
            raise ValueError('选区必须是四个有限数值 x0,y0,x1,y1')
        x0, x1 = sorted(b[[0, 2]])
        y0, y1 = sorted(b[[1, 3]])
        w, h = self.page_size
        if x0 < 0 or y0 < 0 or x1 > w-1 or y1 > h-1 or x1-x0 < 1 or y1-y0 < 1:
            raise ValueError('选区需在展开图内，宽、高均至少 1 像素')
        return np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]])


class ViewTransform:
    """画布缩放/留白 ↔ 原始像素。显示缩小不修改存储的四角和选区。"""
    def __init__(self, image_size, view_size):
        self.image_size = _size(image_size, '图像大小')
        vw, vh = (max(1, int(v)) for v in view_size)
        w, h = self.image_size
        scale = min(vw/w, vh/h)
        dw, dh = max(1, int(w*scale)), max(1, int(h*scale))
        self.draw_size = (dw, dh)
        self.offset = ((vw-dw)//2, (vh-dh)//2)
        # 整数缩略图可能有 1 像素取整差；两轴使用实际尺寸，不混用理想 scale。
        self.scale = np.array([dw/w, dh/h])

    def to_view(self, point):
        return np.asarray(point, dtype=float) * self.scale + self.offset

    def to_image(self, point, clamp=False):
        p = np.asarray(point, dtype=float)
        local = p - self.offset
        if not clamp and ((local < 0).any() or (local >= self.draw_size).any()):
            return None
        return np.clip(local / self.scale, 0, np.array(self.image_size)-1)
