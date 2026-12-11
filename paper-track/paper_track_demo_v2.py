# -*- coding: utf-8 -*-
"""
纸面跟踪 demo v2（base 模块 1+2，硬件无关层）
============================================
相对 paper_track_demo.py 的改动，依据 progress-homography-demo.md 的实验结论：
  1. 锁定环节换路线。原版用 "Canny 最大四边形" 锁定，属于被动找纸边——
     11-29 已被 8 张实拍证伪 (0/8)。v2 优先找【投影仪投出的绿色 L 角标】
     (marker_prototype.py 验证过的路线，对抗场景 0.65mm)；找不到角标才退回
     被动找边，并加高宽比拒绝门：宁可不锁，不要锁错。
  2. 跟踪环节每帧做绝对测量。原版全靠光流，误差会逐帧累积；v2 先用光流
     预测各角标位置，再在预测点附近的小窗口里重新分割角标，测到就以测量
     值为准（不累积漂移）。
  3. 遮挡外推。手写字时会挡住角标：只要另外 3 个角标测到了，就以"最近一次
     可靠位姿"为锚帧，由这 3 对对应点求出锚帧->本帧的仿射变换，把被挡的那个
     从锚帧搬过来（依据：纸是刚性平面）。外推总是从锚帧一次性算到当前帧，
     不逐帧链式累积。凑不满 3 个时才用光流顶替；连续 COAST_MAX 帧凑不满 3 个，
     或四点几何不合理 -> 判丢，重新锁定。
     前提是"纸不弯折"：如果纸在手里弯着，被挡角标的位置与其余三个没有确定的
     几何关系，外推不成立（见 paper_track_test.py 的运动模型说明）。
  3b. 测量的有效性门。角标被遮挡截断（只剩一条臂）时，量出的顶点不可信，
     不当作测量值；色块面积相对锚帧过小/过大也一票否决。原则同锁定环节：
     宁可少一个测量值去外推，不要用一个错的测量值。
  4. 亚像素顶点。原型的角标顶点取 "极值轮廓像素"（整数精度，约 2px 噪声）；
     v2 对 L 的两条臂外缘分别做直线拟合，求交点得到亚像素顶点。
  5. 记录结束自动换算抖动。CSV 记录的是纸面四角；停止记录时直接给出
     各角抖动 sigma (mm)，可与 "回投误差 <= 3mm" 指标对照。

坐标约定（易错点，见进度记录里两次复发的 bug）：
  - verts : 角标【外角】在相机图像里的像素坐标，对应纸面坐标 MARKER_OUTER_MM
  - quad  : 由 verts 经单应反推的【纸四角】像素坐标，对应纸面 (0,0)~(210,297) mm
  - 俯视图: quad -> (0,0)~(VIEW_W,VIEW_H) 的 warp，VIEW_W/A4_W px/mm

按键:
  r = 重新锁定    l = 开始/停止记录 CSV    q = 退出

运行:
  pip install opencv-contrib-python numpy
  python paper_track_demo_v2.py              # 默认笔记本摄像头
  python paper_track_demo_v2.py 手机IP流     # 如 http://192.168.1.5:8080/video

离线回归测试（不需要相机和投影仪）: python paper_track_test.py
"""
import csv
import sys
import time

import cv2
import numpy as np

# ---------- 纸面与角标几何 (mm) ----------
A4_W, A4_H = 210.0, 297.0
VIEW_W, VIEW_H = 620, 877          # 俯视图尺寸(px)，保持 A4 宽高比
MM4 = np.float32([[0, 0], [A4_W, 0], [A4_W, A4_H], [0, A4_H]])       # TL TR BR BL

INSET, ARM, THK = 10.0, 14.0, 3.5  # 与 marker_prototype.py 一致
_T = THK / 2.0
# cv2.line 画臂时沿中心线向两侧各延伸 THK/2，所以检测到的"外角"比名义顶点
# 再往外 THK/2；对应点必须用外角的 mm 坐标，否则每角带固定系统偏差。
MARKER_OUTER_MM = np.float32([[INSET - _T, INSET - _T],
                              [A4_W - INSET + _T, INSET - _T],
                              [A4_W - INSET + _T, A4_H - INSET + _T],
                              [INSET - _T, A4_H - INSET + _T]])
# 各角标从外角指向纸内的方向 (sx, sy)，决定两条臂往外哪一侧伸
_ARM_DIR = ((1, 1), (-1, 1), (-1, -1), (1, -1))

# ---------- 参数 ----------
WORK_W = 960                       # 处理分辨率（长边），保持比例
HSV_LO, HSV_HI = (35, 120, 120), (85, 255, 255)   # 投影绿色角标
MARKER_MIN_AREA = 60               # px^2，滤掉噪点
ROI_R = 30.0                       # 在预测点多大半径内找角标 (px)
FB_CHECK_PX = 2.0                  # 光流前后向校验阈值 (px)
AREA_RATIO_LO, AREA_RATIO_HI = 0.35, 4.0   # 色块面积相对锚帧的可接受倍数
COAST_MAX = 45                     # 连续多少帧凑不满 3 个有效测量才判丢 (约 1.5s@30fps)
ASPECT_LO, ASPECT_HI = 1.15, 1.95  # 纸的高宽比拒绝门（A4 = 1.414）
_LK_KW = dict(winSize=(21, 21), maxLevel=3,
              criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, 0.01))


# ---------- 基础几何 ----------
def order_corners(pts):
    """返回 [左上, 右上, 右下, 左下]，(4,2) float32"""
    pts = pts.reshape(4, 2).astype(np.float32)
    s = pts.sum(axis=1)
    d = pts[:, 0] - pts[:, 1]
    return np.array([pts[np.argmin(s)], pts[np.argmax(d)],
                     pts[np.argmax(s)], pts[np.argmin(d)]], dtype=np.float32)


def _isect_lines(l1, l2):
    """两条 cv2.fitLine 直线 (vx,vy,x0,y0) 求交点"""
    (a, b, x1, y1), (c, d, x2, y2) = l1, l2
    A = np.array([[a, -c], [b, -d]], dtype=np.float64)
    if abs(np.linalg.det(A)) < 1e-6:
        return None
    t = np.linalg.solve(A, np.array([x2 - x1, y2 - y1], dtype=np.float64))
    return np.array([x1 + t[0] * a, y1 + t[0] * b])


def _fit(pts):
    return cv2.fitLine(np.asarray(pts, np.float32).reshape(-1, 1, 2),
                       cv2.DIST_L2, 0, 0.01, 0.01).ravel()


# ---------- 角标检测 ----------
def _marker_mask(bgr):
    """投影光叠加在纸面上 = 高饱和高亮，HSV 阈值与纸/桌/阴影/折痕天然解耦"""
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, HSV_LO, HSV_HI)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    return mask


def refine_vertex(pts, i):
    """由 L 形色块的轮廓点求角标外角的亚像素坐标。
    做法：先取对角线方向的极值点得到整数级顶点 v；L 有两条臂，各自有一条
    "外侧长边"（水平臂的上/下缘、竖直臂的左/右缘），把落在这两条外缘附近的
    轮廓点分别做最小二乘直线拟合，两直线求交即为亚像素外角。
    单个轮廓像素的位置有 ±1px 量化噪声，几十个点拟合后噪声被平均掉。"""
    pts = np.asarray(pts, np.float64)
    s, d = pts[:, 0] + pts[:, 1], pts[:, 0] - pts[:, 1]
    k = (np.argmin(s), np.argmax(d), np.argmax(s), np.argmin(d))[i]
    v = pts[k].copy()
    sx, sy = _ARM_DIR[i]
    ext = pts.max(axis=0) - pts.min(axis=0)
    arm = 0.6 * min(ext[0], ext[1])           # 只用臂的前 60%，避开臂末端
    e1 = pts[(np.abs(pts[:, 1] - v[1]) <= 2.5) & (np.sign(pts[:, 0] - v[0]) == sx)
              & (np.abs(pts[:, 0] - v[0]) <= arm)]
    e2 = pts[(np.abs(pts[:, 0] - v[0]) <= 2.5) & (np.sign(pts[:, 1] - v[1]) == sy)
              & (np.abs(pts[:, 1] - v[1]) <= arm)]
    if len(e1) >= 6 and len(e2) >= 6:
        x = _isect_lines(_fit(e1), _fit(e2))
        # 拟合失败或交点跑飞（轮廓有破损）时回退到整数级顶点
        if x is not None and np.linalg.norm(x - v) < 3.0:
            # 阈值内的轮廓像素中心在亮区内侧约半像素，外缘真实位置再往外 0.5px
            v = x + np.array([-sx, -sy]) * 0.5
    return v


def _is_full_l(cnt):
    """色块的外接框是否接近正方形。完整的 L 两条臂等长 -> 外接框约为正方形；
    只剩一条臂（被遮挡截断）-> 外接框又细又长，此时量出的"顶点"不可靠。"""
    _, _, w, h = cv2.boundingRect(cnt)
    return min(w, h) / max(w, h) >= 0.5


def find_markers(bgr, near=None, radius=ROI_R):
    """找 4 个绿色 L 角标的外角。
    near=None : 全图找，必须恰好 4 个色块才认为成功 -> (verts(4,2) 或 None, found, areas, full)
    near 给定 : 只在各预测点 radius 邻域内找各自对应的色块
                -> (verts, found(4,)bool, areas(4,), full(4,)bool)
                没找到的角标位置保持预测值不变；full 表示色块是完整的 L 形"""
    cnts, _ = cv2.findContours(_marker_mask(bgr), cv2.RETR_EXTERNAL,
                               cv2.CHAIN_APPROX_NONE)
    big = [c for c in cnts if cv2.contourArea(c) >= MARKER_MIN_AREA]
    blobs = [c.reshape(-1, 2).astype(np.float64) for c in big]
    areas = [float(cv2.contourArea(c)) for c in big]
    if not blobs:
        return (None, np.zeros(4, bool) if near is not None else None, None,
                np.zeros(4, bool) if near is not None else None)
    cents = np.array([b.mean(axis=0) for b in blobs])

    if near is None:
        if len(blobs) != 4:       # 锁定时只要求恰好 4 个色块；个别角标被截断
            return None, None, None, None   # 也没关系，跟踪阶段会重新测量/外推
        order = order_corners(cents)
        idx, used = [], set()
        for p in order:                       # 质心最近匹配，且不允许重复
            k = int(np.argmin([np.linalg.norm(c - p) if j not in used else 1e9
                               for j, c in enumerate(cents)]))
            idx.append(k)
            used.add(k)
        return (np.array([refine_vertex(blobs[k], i) for i, k in enumerate(idx)]),
                np.ones(4, bool), np.array([areas[k] for k in idx], float),
                np.array([_is_full_l(c) for c in big]))

    verts = np.array(near, np.float64).copy()
    found = np.zeros(4, bool)
    out_area = np.zeros(4)
    full = np.zeros(4, bool)
    for i in range(4):
        dist = np.linalg.norm(cents - verts[i], axis=1)
        k = int(np.argmin(dist))
        if dist[k] <= radius:
            full[i] = _is_full_l(big[k])
            verts[i] = refine_vertex(blobs[k], i)
            found[i] = True
            out_area[i] = areas[k]
    return verts, found, out_area, full


# ---------- 被动找纸边（仅作无角标时的退路，已知不可靠）----------
def detect_paper_quad(bgr):
    """CLAHE + Canny 找最大凸四边形。成功返回 (4,2)，失败 None。
    注意：此路线在"白纸白桌/折痕/笔记本"场景已被实拍证伪，只当退路用。"""
    h, w = bgr.shape[:2]
    scale = WORK_W / float(max(h, w))
    if scale < 1.0:
        bgr = cv2.resize(bgr, (int(w * scale), int(h * scale)))
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    gray = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)
    edges = cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 40, 120)
    edges = cv2.dilate(edges, np.ones((3, 3), np.uint8))
    cnts, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    best, best_area = None, 0.0
    img_area = edges.shape[0] * edges.shape[1]
    for c in cnts:
        area = cv2.contourArea(c)
        if area < 0.04 * img_area:
            continue
        ap = cv2.approxPolyDP(c, 0.02 * cv2.arcLength(c, True), True)
        if len(ap) == 4 and cv2.isContourConvex(ap) and area > best_area:
            best, best_area = ap, area
    return None if best is None else order_corners(best / scale)


def quad_plausible(q):
    """四点是否还像一个 A4 纸面：凸四边形 + 边不太短 + 高宽比在门内"""
    q = np.asarray(q, np.float64)
    # 边按 TL->TR->BR->BL->TL 的顺序：e[0]上 e[1]右 e[2]下 e[3]左，
    # 宽 = 上下边均值，高 = 左右边均值
    e = np.array([np.linalg.norm(q[(i + 1) % 4] - q[i]) for i in range(4)])
    if e.min() < 40.0:
        return False
    w, h = (e[0] + e[2]) / 2.0, (e[1] + e[3]) / 2.0
    asp = max(w, h) / max(min(w, h), 1e-6)
    return (ASPECT_LO < asp < ASPECT_HI and
            cv2.isContourConvex(np.round(q).astype(np.int32).reshape(-1, 1, 2)))


# ---------- 跟踪器 ----------
class PaperTracker:
    def __init__(self):
        self.mode = "none"        # none / marker / passive
        self.quad = None          # 纸四角（处理分辨率下的像素坐标）
        self.verts = None         # 角标外角
        self.coast = np.zeros(4, int)   # 各角标连续多少帧没有有效测量
        self.weak = 0                   # 连续多少帧凑不满 3 个有效测量
        self.prev_gray = None
        self.miss = 5               # 让第一帧 update 就尝试锁定
        self.scale = 1.0          # 原图 -> 处理分辨率的缩放
        self.proc_ms = 0.0
        self.occluded = []        # 当前被遮挡、正在外推的角标编号
        self.ref_verts = None     # 锚帧：最近一次由 >=3 个实测角标确定的四个顶点
        self.ref_area = None      # 4 个角标都完整时各色块的面积，作为面积基准

    # -- 内部工具 --
    def _prep(self, frame):
        h, w = frame.shape[:2]
        self.scale = WORK_W / float(max(h, w))
        if self.scale < 1.0:
            frame = cv2.resize(frame, (int(w * self.scale), int(h * self.scale)),
                               interpolation=cv2.INTER_AREA)
        return frame, cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

    def _lk(self, pts, gray):
        """PyrLK 光流 + 前后向校验。返回 (预测位置, 各点是否可信)"""
        p0 = np.asarray(pts, np.float32).reshape(-1, 1, 2)
        p1, st, _ = cv2.calcOpticalFlowPyrLK(self.prev_gray, gray, p0, None, **_LK_KW)
        p2, st2, _ = cv2.calcOpticalFlowPyrLK(gray, self.prev_gray, p1, None, **_LK_KW)
        fb = np.linalg.norm(p0.reshape(-1, 2) - p2.reshape(-1, 2), axis=1)
        ok = (st.ravel() == 1) & (st2.ravel() == 1) & (fb < FB_CHECK_PX)
        return p1.reshape(-1, 2), ok

    def _quad_from_verts(self, verts):
        # H_px2mm: 角标像素 -> 纸面 mm。要由 mm 反求像素必须用它的逆，
        # 不能拿 H_px2mm 直接去变换 mm 坐标（方向反了，坐标约定 bug 高发处）。
        H_px2mm = cv2.getPerspectiveTransform(np.asarray(verts, np.float32),
                                              MARKER_OUTER_MM)
        H_mm2px = np.linalg.inv(H_px2mm)
        return cv2.perspectiveTransform(MM4.reshape(-1, 1, 2), H_mm2px).reshape(4, 2)

    def _lose(self):
        self.mode, self.quad, self.verts, self.miss = "none", None, None, 99
        self.occluded, self.ref_verts, self.ref_area = [], None, None
        self.weak = 0

    def _accept_marker(self, verts, areas=None, full=None):
        q = self._quad_from_verts(verts)
        if not quad_plausible(q):
            return False
        self.verts, self.quad, self.mode = np.array(verts, np.float64), q, "marker"
        self.coast[:] = 0
        self.occluded = []
        self.ref_verts = self.verts.copy()
        self.ref_area = (None if (areas is None or full is None or not full.all())
                         else np.array(areas, np.float64))
        return True

    # -- 对外接口 --
    def lock(self, frame):
        """重新锁定：先找角标，找不到再退回被动找边（带拒绝门）。成功返回 True"""
        self.miss = 0
        frame, gray = self._prep(frame)       # 之后所有坐标都在处理分辨率下
        verts, _, areas, full = find_markers(frame)
        if verts is not None and self._accept_marker(verts, areas, full):
            self.prev_gray = gray
            return True
        q = detect_paper_quad(frame)
        if q is None or not quad_plausible(q):
            self.mode, self.quad, self.verts = "none", None, None
            return False
        self.mode, self.quad, self.verts = "passive", np.asarray(q, np.float64), None
        self.prev_gray = gray
        return True

    def _step_marker(self, frame, gray):
        pred, ok = self._lk(self.verts, gray)
        meas, found, areas, full = find_markers(frame, near=pred)
        found &= full                     # 被截断的 L 不当作完整测量
        # 有效性门：色块面积要和锚帧里同一个角标的面积相当。
        # 只剩一小截（被手挡住一部分）或异常大（与别的色块粘连）都不算完整测量——
        # 残缺的 L 量出来的顶点是错的，宁可不量。
        if self.ref_area is not None:
            for i in range(4):
                if found[i]:
                    r = areas[i] / max(self.ref_area[i], 1e-6)
                    if not (AREA_RATIO_LO <= r <= AREA_RATIO_HI):
                        found[i] = False
        if found.sum() >= 3:                     # 测量足够，外推可靠
            self.weak = 0
            if found.all():                   # 4 个都测到：以测量为准，误差不累积
                new = meas.copy()
            else:
                # 只测到 3 个：由锚帧的 3 个对应点确定"锚帧 -> 本帧"的仿射变换，
                # 用它把锚帧里的第 4 个顶点搬过来。依据：纸是刚性平面，两帧之间
                # 的成像变化近似仿射。必须以锚帧为基准做一次性外推，不能用
                # "上一帧 -> 本帧"逐步链式外推，否则每帧的小误差会一直累积。
                A = cv2.getAffineTransform(self.ref_verts[found].astype(np.float32),
                                           meas[found].astype(np.float32))
                new = self.ref_verts @ A[:, :2].T + A[:, 2]
                new[found] = meas[found]
            self.ref_verts = new.copy()       # 刷新锚帧
            if full.all():
                self.ref_area = np.array(areas, np.float64)
        else:                                 # 只测到 0~2 个：测到的用测量值，
            self.weak += 1                    # 其余用光流预测值顶替
            new = self.verts.copy()
            for i in range(4):
                if found[i]:
                    new[i] = meas[i]
                elif ok[i]:
                    new[i] = pred[i]
        self.coast[found] = 0
        self.coast[~found] += 1
        if self.weak > COAST_MAX:
            self._lose()
            return
        q = self._quad_from_verts(new)
        if not quad_plausible(q):
            self._lose()
            return
        self.verts, self.quad = new, q
        self.occluded = [i for i in range(4) if not found[i]]

    def _step_passive(self, gray):
        p1, ok = self._lk(self.quad, gray)
        if ok.sum() >= 3:
            q = p1.copy()
            if ok.sum() < 4:                  # 坏点用可信点的平均位移补
                q[~ok] = self.quad[~ok] + (p1[ok] - self.quad[ok]).mean(axis=0)
            self.quad = q
        else:
            self._lose()

    def update(self, frame):
        """输入一帧 BGR 图像，返回纸四角 (4,2)（处理分辨率坐标）；未锁定返回 None"""
        t0 = time.time()
        frame, gray = self._prep(frame)
        if self.mode == "marker":
            self._step_marker(frame, gray)
        elif self.mode == "passive":
            self._step_passive(gray)
        if self.mode == "none":
            self.miss += 1
            if self.miss > 5:
                verts, _, areas, full = find_markers(frame)
                if verts is not None and self._accept_marker(verts, areas, full):
                    pass
                else:
                    q = detect_paper_quad(frame)
                    if q is not None and quad_plausible(q):
                        self.mode, self.quad = "passive", np.asarray(q, np.float64)
        else:
            self.miss = 0
        self.prev_gray = gray
        self.proc_ms = (time.time() - t0) * 1000.0
        return self.quad


# ---------- 抖动统计 ----------
def jitter_mm(rows):
    """rows: 每行 [t, mode, 8 个四角坐标, proc_ms]。返回 (各角 sigma_mm(4,), 平均 px/mm)。
    纸静止时四角坐标的标准差就是跟踪抖动；用上下边长/210mm 把像素换算成毫米。"""
    q = np.array([[float(v) for v in r[2:10]] for r in rows]).reshape(-1, 4, 2)
    sig_px = q.std(axis=0)                                   # (4,2)
    scale = (np.linalg.norm(q[:, 1] - q[:, 0], axis=1).mean() +
             np.linalg.norm(q[:, 2] - q[:, 3], axis=1).mean()) / 2.0 / A4_W
    return np.linalg.norm(sig_px, axis=1) / scale, scale


def main():
    src = sys.argv[1] if len(sys.argv) > 1 else 0
    cam = cv2.VideoCapture(src)
    if not cam.isOpened():
        print("[错误] 摄像头打不开，检查索引或 IP 流地址")
        return

    tr = PaperTracker()
    rows, logging = [], False
    fps_t, fps_n, fps_show = time.time(), 0, 0.0
    cv2.namedWindow("camera", cv2.WINDOW_NORMAL)
    cv2.namedWindow("paper", cv2.WINDOW_NORMAL)
    print("r=重新锁定  l=记录CSV  q=退出")
    print("锁定模式: MARKER=投影角标(可靠)  PASSIVE=被动找边(退路,不可靠)")

    dst = np.float32([[0, 0], [VIEW_W, 0], [VIEW_W, VIEW_H], [0, VIEW_H]])
    while True:
        ok, frame = cam.read()
        if not ok:
            print("[警告] 取帧失败")
            break
        quad = tr.update(frame)

        vis = frame.copy()
        if quad is not None:
            s = tr.scale
            pts = (quad / s).astype(int)
            cv2.polylines(vis, [pts.reshape(-1, 1, 2)], True, (0, 255, 0), 2)
            for i, p in enumerate(pts):
                col = (0, 0, 255) if i not in tr.occluded else (0, 165, 255)
                cv2.circle(vis, tuple(p), 5, col, -1)
            H = cv2.getPerspectiveTransform((quad / s).astype(np.float32), dst)
            paper = cv2.warpPerspective(frame, H, (VIEW_W, VIEW_H))
            cv2.imshow("paper", paper)
            if logging:
                rows.append([f"{time.time():.3f}", tr.mode] +
                            [f"{v:.3f}" for v in (quad / s).ravel()] +
                            [f"{tr.proc_ms:.2f}"])

        fps_n += 1
        if time.time() - fps_t >= 1.0:
            fps_show, fps_t, fps_n = fps_n / (time.time() - fps_t), time.time(), 0
        cv2.putText(vis, f"{fps_show:.1f} fps  proc {tr.proc_ms:.1f} ms",
                    (20, vis.shape[0] - 15), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 0), 2)
        cv2.putText(vis, f"mode: {tr.mode.upper()}" +
                    (f"  hidden:{tr.occluded}" if tr.occluded else "") +
                    ("  [LOGGING]" if logging else ""),
                    (20, 70), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 2)
        if tr.mode == "none":
            cv2.putText(vis, "no lock - press r", (20, 40),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 255), 2)
        cv2.imshow("camera", vis)

        key = cv2.waitKey(1) & 0xFF
        if key == ord('q'):
            break
        elif key == ord('r'):
            print("[i] 重新锁定:", tr.mode if tr.lock(frame) else "失败")
        elif key == ord('l'):
            logging = not logging
            if logging:
                rows = []
                print("[i] 开始记录（保持纸和相机静止，抖动 sigma 才有意义）")
            else:
                fname = time.strftime("track_%m%d_%H%M%S.csv")
                with open(fname, "w", newline="", encoding="utf-8") as f:
                    wtr = csv.writer(f)
                    wtr.writerow(["t", "mode"] + [f"{c}_{a}" for c in
                               ("tl", "tr", "br", "bl") for a in ("x", "y")] + ["proc_ms"])
                    wtr.writerows(rows)
                print(f"[i] 记录结束 -> {fname}（{len(rows)} 帧）")
                if len(rows) >= 30:
                    sig, scale = jitter_mm(rows)
                    print(f"    跟踪抖动 sigma (mm): " +
                          "  ".join(f"{n}={s:.3f}" for n, s in
                                    zip(("左上", "右上", "右下", "左下"), sig)) +
                          f"   [尺度 {scale:.2f} px/mm，指标: 回投误差 <= 3mm]")
                else:
                    print("    帧数不足 30，不计算抖动")

    cam.release()
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
