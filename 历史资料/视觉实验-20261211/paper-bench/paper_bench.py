# -*- coding: utf-8 -*-
"""
纸面检测台子（paper bench）
==========================
目的：回答"哪种方法能在真实画面里找对纸的四个角"。
做法：把实拍照片、检测器、评分标准三者分开——
  - 照片：photos/ 里的实拍（也可以直接用 ../homography-demo/photos/）
  - 检测器：一个函数，输入 BGR 图像，输出纸四角 (4,2) 像素坐标 [左上,右上,右下,左下]，
            找不到就返回 None。传统算法、角标、训练出来的模型都可以，只要守这个约定。
  - 评分：与人工标注的真值比，换算成纸面毫米误差（和项目指标"回投误差<=3mm"同口径）。

这样以后换方法只需要"写一个函数 + 注册一行"，不用重写测试。

用法:
  python paper_bench.py annotate            标注真值（依次点纸的 左上 右上 右下 左下）
  python paper_bench.py                     用所有检测器跑所有照片，出对照表
  python paper_bench.py run canny           只跑某个检测器
输出: 控制台对照表 + results/<照片>_<检测器>.jpg（把检测结果画在照片上，供目视验收）
      + results/bench_results.csv

环境: 需要 OpenCV 4.x（pip install "opencv-contrib-python<5" numpy）。
      edges_v2 在 OpenCV 5 下会报错；不同版本的 Canny 结果也可能不同，所以对比时各台电脑
      要用同一个大版本。

没有真值时的局限：只能知道"有没有检出"和高宽比是否合理，不能知道"找得对不对"。
11-29 的教训是"数字达标 != 检测正确"，所以凡是没标注的照片，结果一律标"未评价"。

怎么加一个新检测器（三步）:
  1. 写一个函数，例如 def my_detector(bgr): ... return quad 或 None
  2. 在它上面加一行 @detector("名字", "一句话说明")
  3. python paper_bench.py run 名字
"""
import csv
import glob
import json
import os
import sys
import time

import cv2
import numpy as np
import warnings

warnings.filterwarnings("ignore", category=RuntimeWarning)   # 旧 demo 里的数值溢出提示

HERE = os.path.dirname(os.path.abspath(__file__))
PHOTO_DIRS = [os.path.join(HERE, "photos"),
              os.path.join(HERE, "..", "homography-demo", "photos")]
GT_PATH = os.path.join(HERE, "ground_truth.json")
OUT = os.path.join(HERE, "results")

A4_W, A4_H = 210.0, 297.0
MM4 = np.float32([[0, 0], [A4_W, 0], [A4_W, A4_H], [0, A4_H]])   # 左上 右上 右下 左下
LOCK_OK_MM = 5.0          # 平均网格误差不超过它算"找对"（之后可由光流跟踪继续细化）
VIEW_LONG = 1400          # 标注窗口里图片长边的像素数

DETECTORS = {}            # 名字 -> (函数, 说明)


def detector(name, note=""):
    def deco(fn):
        DETECTORS[name] = (fn, note)
        return fn
    return deco


# ---------- 读写（支持中文路径） ----------
def imread_cn(path):
    return cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)


def imwrite_cn(path, img):
    ok, buf = cv2.imencode(os.path.splitext(path)[1], img)
    if ok:
        buf.tofile(path)
    return ok


def load_gt():
    if os.path.exists(GT_PATH):
        with open(GT_PATH, encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_gt(gt):
    with open(GT_PATH, "w", encoding="utf-8") as f:
        json.dump(gt, f, ensure_ascii=False, indent=1)


def list_photos():
    out = []
    for d in PHOTO_DIRS:
        for ext in ("jpg", "jpeg", "png"):
            out += sorted(glob.glob(os.path.join(d, "*." + ext)))
    return [p for p in out                       # 排除旧 demo 的调试图，只要原图
            if not os.path.basename(p).startswith(("debug_", "02_", "03_", "04_", "dbg_"))
            and "_mask_" not in os.path.basename(p)]


# ---------- 评分 ----------
def score(est, gt):
    """est/gt: 纸四角 (4,2)，顺序 左上 右上 右下 左下。
    返回 dict: 四角误差 (px)、纸面 10mm 网格回投误差 mean/max (mm)。
    思路：真值四角给出"纸面mm -> 像素"的真值映射，把网格点投到照片上；
    再用估计的四角做"像素 -> 纸面mm"的映射把它们映回纸面，偏差即为误差。"""
    est = np.asarray(est, np.float32).reshape(4, 2)
    gt = np.asarray(gt, np.float32).reshape(4, 2)
    xs, ys = np.arange(0, A4_W + 1e-9, 10.0), np.arange(0, A4_H + 1e-9, 10.0)
    gx, gy = np.meshgrid(xs, ys)
    grid = np.stack([gx.ravel(), gy.ravel()], axis=1).astype(np.float32)
    h_true = cv2.getPerspectiveTransform(MM4, gt)      # mm -> px
    h_est = cv2.getPerspectiveTransform(est, MM4)      # px -> mm
    gpx = cv2.perspectiveTransform(grid.reshape(-1, 1, 2), h_true)
    back = cv2.perspectiveTransform(gpx, h_est).reshape(-1, 2)
    err = np.linalg.norm(back - grid, axis=1)
    finite = np.isfinite(err)
    if finite.mean() < 0.9:          # 估错得太离谱，点被映射到了无穷远
        return dict(px=np.nan, mm_mean=np.inf, mm_max=np.inf)
    return dict(px=float(np.linalg.norm(est - gt, axis=1).max()),
                mm_mean=float(err[finite].mean()), mm_max=float(err[finite].max()))


# ---------- 基线检测器 ----------
# 基线直接写在这里，不从别的文件导入：否则同一个名字在不同电脑上可能
# 实际跑的是不同的代码，对照结果就不可信了。
def _order_corners(pts):
    """返回 [左上, 右上, 右下, 左下]"""
    pts = np.asarray(pts, np.float64).reshape(4, 2)
    s, d = pts.sum(axis=1), pts[:, 0] - pts[:, 1]
    return np.array([pts[s.argmin()], pts[d.argmax()], pts[s.argmax()], pts[d.argmin()]])


def _largest_quad(edges, min_frac=0.04):
    h, w = edges.shape[:2]
    cnts, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    best, best_area = None, 0.0
    for c in cnts:
        area = cv2.contourArea(c)
        if area < min_frac * h * w:
            continue
        ap = cv2.approxPolyDP(c, 0.02 * cv2.arcLength(c, True), True)
        if len(ap) == 4 and cv2.isContourConvex(ap) and area > best_area:
            best, best_area = ap, area
    return None if best is None else _order_corners(best.reshape(4, 2))


@detector("canny", "最简基线：缩到 960px，模糊后 Canny(50,150)，取最大四边形")
def canny(bgr):
    h, w = bgr.shape[:2]
    sc = 960.0 / max(h, w)
    gray = cv2.cvtColor(cv2.resize(bgr, (int(w * sc), int(h * sc)),
                                   interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (5, 5), 0)
    edges = cv2.dilate(cv2.Canny(gray, 50, 150), np.ones((3, 3), np.uint8))
    q = _largest_quad(edges)
    return None if q is None else q / sc


@detector("canny_clahe", "最简基线 + 对比度增强：CLAHE 后 Canny(40,120)（paper_track_demo_v2 的退路）")
def canny_clahe(bgr):
    h, w = bgr.shape[:2]
    sc = 960.0 / max(h, w)
    gray = cv2.cvtColor(cv2.resize(bgr, (int(w * sc), int(h * sc)),
                                   interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
    gray = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)
    edges = cv2.dilate(cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 40, 120),
                       np.ones((3, 3), np.uint8))
    q = _largest_quad(edges)
    return None if q is None else q / sc


def _import(name, rel_dir):
    d = os.path.normpath(os.path.join(HERE, "..", rel_dir))
    if d not in sys.path:
        sys.path.insert(0, d)
    return __import__(name)


@detector("edges_v2", "线段合并 + 三路候选 + 打分 + 亚像素精修（homography-demo/demo_v2.py）")
def edges_v2(bgr):
    mod = _import("demo_v2", "homography-demo")
    h, w = bgr.shape[:2]
    sc = 2000.0 / max(h, w)                  # 与 demo_v2 自己的用法保持一致
    small = cv2.resize(bgr, (int(w * sc), int(h * sc)), interpolation=cv2.INTER_AREA)
    quad, _ = mod.find_paper_quad_v2(small)
    return None if quad is None else np.asarray(quad, np.float64) / sc


# ---------- 先粗略找到，再精细修正（纯算法，不需要投影仪和深色桌面） ----------
TR_MIN_STRENGTH = 3.0   # 单条边的证据强度低于它就判"找不到"：这个值是在 8 张实拍上定的，样本少，待新照片检验
TR_SIDES = []           # 最近一次调用里四条边的 (证据强度, 内点数)，按 上 右 下 左 的顺序


def tr_isect(l1, l2):
    (a, b, x1, y1), (c, d, x2, y2) = l1, l2
    A = np.array([[a, -c], [b, -d]])
    if abs(np.linalg.det(A)) < 1e-6:
        return np.array([np.nan, np.nan])
    t = np.linalg.solve(A, [x2 - x1, y2 - y1])
    return np.array([x1 + t[0] * a, y1 + t[0] * b])


def tr_fit_line(P):
    return cv2.fitLine(np.asarray(P, np.float32).reshape(-1, 1, 2),
                       cv2.DIST_HUBER, 0, 0.01, 0.01).ravel()


def tr_fit_robust(pts, res_tol=40.0, iters=2):
    """直线拟合 + 残差剔除（迭代 iters 轮）。
    返回 (line, keep, res_last)：keep 是相对传入 pts 的布尔掩膜（幸存点），
    res_last 是最后一次拟合的残差（对应过滤前的幸存点，仅供调试）。
    用掩膜而非过滤后的点集返回，是为了让调用方能用同一掩膜同步过滤伴生数组（如段号）。"""
    keep = np.ones(len(pts), bool)
    line, res = None, None
    for _ in range(iters):
        line = tr_fit_line(pts[keep])
        vx, vy, x0, y0 = line
        res = np.abs((pts[keep, 0] - x0) * vy - (pts[keep, 1] - y0) * vx) / np.hypot(vx, vy)
        bad = res > res_tol
        if not bad.any() or keep.sum() - int(bad.sum()) <= 2:
            break
        keep[np.nonzero(keep)[0][bad]] = False
    return line, keep, res


def tr_text_block(g):
    """粗定位：找纸上的文字块。g 为缩小后的灰度图。
    返回 (文字块四角[左上,右上,右下,左下], 墨迹掩膜)；找不到返回 (None, None)。
    墨迹 = 比周围明显暗的像素（自适应阈值，整体偏亮偏暗都能用）。
    只保留"像文字"的小块，丢掉纸边、笔记本边缘这类细长线条；
    把小块连成片后，按疏密区分文字块（稀疏）与贴纸、Logo 之类的密集色块。"""
    ink = 255 - cv2.adaptiveThreshold(g, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                      cv2.THRESH_BINARY, 41, 10)
    n, lab, st, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    keep = np.zeros_like(ink)
    for i in range(1, n):
        a, wd, ht = st[i, cv2.CC_STAT_AREA], st[i, cv2.CC_STAT_WIDTH], st[i, cv2.CC_STAT_HEIGHT]
        if 3 <= a <= 800 and wd <= 45 and ht <= 45:
            keep[lab == i] = 255
    blk = cv2.dilate(keep, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (41, 41)))
    n, lab, st, _ = cv2.connectedComponentsWithStats(blk, connectivity=8)
    ys0, xs0 = np.nonzero(keep)
    labk = lab[ys0, xs0]
    best, best_area = None, 0
    for i in range(1, n):
        xs, ys = xs0[labk == i], ys0[labk == i]
        if len(xs) < 300:
            continue
        rect = cv2.minAreaRect(np.stack([xs, ys], 1).astype(np.float32))
        (rw, rh) = rect[1]
        if min(rw, rh) < 120 or len(xs) > 0.22 * rw * rh:     # 太小，或太密（不是文字）
            continue
        if rw * rh > best_area:
            best, best_area = rect, rw * rh
    if best is None:
        return None, None
    return _order_corners(cv2.boxPoints(best)), keep


def tr_boxsum(A, w):
    """沿第 2 维（搜索方向）做宽度 w 的滑动求和，输出与 A 同形状。"""
    cs = np.concatenate([np.zeros((A.shape[0], 1)), np.cumsum(A, axis=1)], axis=1)
    h = w // 2
    T = np.arange(A.shape[1])
    return cs[:, np.clip(T + h + 1, 0, A.shape[1])] - cs[:, np.clip(T - h, 0, A.shape[1])]


def tr_drop(prof, r, W=24):
    """亮度下降量（沿搜索方向）：前 = 交界前 2r 像素的平均亮度，后 = 交界再往外 4px 起 W 像素的平均亮度。
    "后"取得长是为了区分纸边和折痕：过了纸边是桌面，亮度不会回升；过了折痕会回到纸面亮度。
    返回数组的下标 j 对应 prof 的列 j + 2r；无法计算的位置为 -1e9。"""
    cs = np.concatenate([np.zeros((prof.shape[0], 1)), np.cumsum(prof, axis=1)], axis=1)
    no = prof.shape[1]
    T = np.arange(2 * r, no - 3 - W)
    before = (cs[:, T] - cs[:, T - 2 * r]) / (2 * r)          # [t-2r, t)
    after = (cs[:, T + 4 + W] - cs[:, T + 4]) / W             # [t+4, t+4+W)
    out = np.full((prof.shape[0], no), -1e9)
    out[:, 2 * r:no - 3 - W] = before - after
    return out


def tr_edge_line(g, a, b, outward, dmax, start=10, ns=160, thr=4.0, ink=None, sc=1.0):
    """精细修正的一条边：在原图灰度图 g 上，从文字块的边 a->b 出发，沿 outward（指向纸外）
    在 [start, dmax] 像素内找"纸 -> 暗线 -> 桌面"的亮度下降处，返回 (直线, 内点数, 证据强度)。
    - g 必须是原图分辨率：纸边的暗线只有 1~2px 宽，图缩小后会被平均掉。
    - 文字块的边与纸边并不平行（同一条边上偏移能差上百像素），所以把边分成 5 段，各段取
      "最先出现、且本段多半采样线都看得到"的下降处，再把互相印证的至少 2 段连成直线。
      不取"最强"的下降，是因为桌沿、台灯底座都比纸边黑得多。
    - 之后逐轮只在直线附近重新定位并剔除离群点，只在局部出现的折痕、文字行会被丢掉。"""
    d = (b - a) / np.linalg.norm(b - a)
    s = np.linspace(0.06, 0.94, ns)[:, None]
    o = np.arange(start, dmax + 1)[None, :]
    base = a + (b - a) * s                                  # ns 条采样线的起点 (ns,2)
    X = np.clip(base[:, 0][:, None] + outward[0] * o, 0, g.shape[1] - 2).astype(np.float32)
    Y = np.clip(base[:, 1][:, None] + outward[1] * o, 0, g.shape[0] - 2).astype(np.float32)
    prof = cv2.remap(g, X, Y, cv2.INTER_LINEAR).astype(np.float64)   # 亮度剖面 (ns, no)
    inkp = None
    if ink is not None:                 # 各采样位置是否碰到文字（按墨迹掩膜自己的分辨率取样）
        inkp = cv2.remap(ink, (X * sc).astype(np.float32), (Y * sc).astype(np.float32),
                         cv2.INTER_NEAREST)
    line, k, val = None, None, None
    for r, tol in [(6, 40.0), (6, 25.0), (2, 12.0), (2, 6.0)]:      # 由粗到细
        drp = tr_drop(prof, r)
        if inkp is not None:            # 交界前后碰到文字的位置不采用
            drp[tr_boxsum(inkp.astype(np.float64), int(2 * r / sc) + 9) > 0] = -1e9
        cols = np.arange(drp.shape[1])[None, :]
        if line is None:
            tl = 40
            ok = (drp >= thr).astype(np.float64)
            pts = []
            for idx in np.array_split(np.arange(ns), 5):
                frac = (tr_boxsum(ok[idx], 2 * tl + 1) > 0).mean(axis=0)   # ±tl 内有下降的采样线比例
                cand = np.nonzero(frac[tl:-tl] >= 0.5)[0]       # 两端窗口不完整，不参与
                if len(cand) == 0:
                    continue
                t0 = int(cand[0]) + tl
                wl, wh = max(0, t0 - tl), min(drp.shape[1], t0 + tl + 1)
                lc = wl + np.argmax(drp[idx][:, wl:wh], axis=1)
                km = drp[idx, lc] >= thr
                if km.sum() == 0:
                    continue
                pts.append(base[idx][km] + outward * (start + lc[km] + 2 * r)[:, None])
            if len(pts) >= 2:
                pts = np.vstack(pts)
                line, keep, _ = tr_fit_robust(pts)
                pts = pts[keep]
            if line is not None and len(pts) >= 2:
                line, tol = tr_fit_line(pts), 40.0
            else:
                line = None
        if line is None:
            # 兜底：浅色桌/书页上交界弱（逐线最大 drp 中位数可低于 thr），
            # 段级 frac>=0.5 凑不齐互证。改为每条线各自取最早交界（种子门槛 0.75*thr），
            # 点集鲁棒拟合后要求内点跨 >=2 段且数量足够，防止被单条折痕/异物带偏。
            thr_seed = 0.75 * thr
            ok = (drp >= thr_seed).astype(np.float64)
            has = tr_boxsum(ok, 2 * tl + 1) > 0            # 每条线 ±tl 搜索范围内要有候选交界（平滑单点噪声）
            rows = np.nonzero(has.any(axis=1))[0]
            if len(rows):
                j0 = np.argmax(has, axis=1)                # 每条线自己的最早候选位置
                lc = np.empty(ns, int)
                lc[rows] = [max(0, j0[i] - tl)
                            + np.argmax(drp[i, max(0, j0[i] - tl):min(drp.shape[1], j0[i] + tl + 1)])
                            for i in rows]
                pts = base[rows] + outward * (start + lc[rows] + 2 * r)[:, None]
                seg_of = (rows // (ns // 5)).clip(0, 4)    # 每个点属于 5 段中的哪一段
                line, keep, _ = tr_fit_robust(pts)
                if line is not None and keep.sum() >= max(10, ns // 12) \
                        and len(np.unique(seg_of[keep])) >= 2:
                    pts = pts[keep]
                else:
                    line = None
            if line is None:
                return None
            line, tol = tr_fit_line(pts), 40.0
        vx, vy, x0, y0 = line
        rel = (base[:, 0] - x0) * (-vy) + (base[:, 1] - y0) * vx  # 采样线起点到直线的有向距离
        off_line = -np.dot(outward, [-vy, vx]) * rel               # 换算到搜索方向上的偏移（像素）
        lo = np.clip(np.round(off_line - tol - start - 2 * r).astype(int), 0, drp.shape[1] - 1)
        hi = np.clip(np.round(off_line + tol - start - 2 * r).astype(int) + 1, 1, drp.shape[1])
        win = np.where((cols >= lo[:, None]) & (cols < hi[:, None]), drp, -1e9)
        loc = np.argmax(win, axis=1)
        val = win[np.arange(ns), loc]
        k = val >= 0.4 * np.median(val)
        if k.sum() < ns * 0.3:
            break
        P = base[k] + outward * (start + loc[k] + 2 * r)[:, None]
        line = tr_fit_line(P)
    strength = float(np.median(val[k]))
    TR_SIDES.append((round(strength, 1), int(k.sum())))
    if strength < TR_MIN_STRENGTH:      # 这条边看不出纸与桌面的亮度差别，位置只是猜测，不输出
        return None
    return line, int(k.sum()), strength


@detector("text_refine", "先粗定位再精细修正：文字块定位置 -> 原图上沿四边找纸边暗线（无需投影仪/深色桌面）")
def text_refine(bgr, long_side=2000):
    """输入 BGR 原图，输出四角 [左上,右上,右下,左下]（原图像素坐标），找不到返回 None。
    1) 粗定位（缩小的图）：用纸上的文字块估计纸的位置和大致转角——纸上必须有文字，空白纸找不到；
    2) 精细修正（原图）：从文字块的四条边向外找纸边的亮度下降，拟合成直线，求交点得四角。
    某一条边上看不出纸与桌面的亮度差别时（例如光顺着那条边照、没有阴影），整体判为找不到。
    四条边的证据强度可在运行后查看 TR_SIDES（上 右 下 左）。"""
    h, w = bgr.shape[:2]
    sc = long_side / float(max(h, w))
    small = cv2.resize(bgr, (int(w * sc), int(h * sc)), interpolation=cv2.INTER_AREA)
    g = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), (3, 3), 0)
    blk, ink = tr_text_block(g)
    if blk is None:
        return None
    blk = blk / sc                                         # 换算到原图坐标
    gf = cv2.GaussianBlur(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY), (3, 3), 0)
    c, lines = blk.mean(axis=0), []
    del TR_SIDES[:]
    for i in range(4):                                     # 依次 上 右 下 左
        a, b = blk[i], blk[(i + 1) % 4]
        d = (b - a) / np.linalg.norm(b - a)
        n = np.array([-d[1], d[0]])
        if np.dot((a + b) / 2 - c, n) < 0:
            n = -n                                         # 保证指向纸外
        dmax = int(0.80 * np.linalg.norm(blk[(i + 3) % 4] - blk[i])) + 24
        r = tr_edge_line(gf, a, b, n, dmax, ink=ink, sc=sc)
        if r is None:
            return None
        lines.append(r[0])
    Q = np.array([tr_isect(lines[i - 1], lines[i]) for i in range(4)], float)
    if not np.all(np.isfinite(Q)):
        return None
    e = np.array([np.linalg.norm(Q[(i + 1) % 4] - Q[i]) for i in range(4)])
    asp = max(e[0] + e[2], e[1] + e[3]) / max(min(e[0] + e[2], e[1] + e[3]), 1e-6)
    if not (1.15 < asp < 1.95) or not cv2.isContourConvex(Q.astype(np.int32).reshape(-1, 1, 2)):
        return None                                       # 长宽比不像 A4，判为找错
    return _order_corners(Q)


# ---------- 运行 ----------
def run(only=None, match=None):
    os.makedirs(OUT, exist_ok=True)
    photos = [p for p in list_photos() if match is None or match in os.path.basename(p)]
    names = [n for n in DETECTORS if only is None or n == only]
    if not names:
        print(f"没有名为 {only!r} 的检测器。已有: {list(DETECTORS)}")
        return
    gt = load_gt()
    rows, t_all = [], {}
    print(f"照片 {len(photos)} 张，检测器 {len(names)} 个\n")
    print("| 照片 | 检测器 | 结果 | 网格误差 mean/max (mm) | 四角最大误差 (px) | 耗时 (ms) |")
    print("|---|---|---|---|---|---|")
    for p in photos:
        key, bgr = os.path.basename(p), imread_cn(p)
        if bgr is None:
            print(f"| {key} | — | 读图失败 | | | |")
            continue
        for n in names:
            fn, _ = DETECTORS[n]
            t0 = time.perf_counter()
            quad, err = None, None
            try:
                quad = fn(bgr)
            except Exception as e:                   # 单个检测器出错不拖垮整张表
                err = f"{type(e).__name__}: {e}"
            dt = (time.perf_counter() - t0) * 1e3
            t_all.setdefault(n, []).append(dt)
            color, txt = (0, 0, 255), "FAIL"
            if quad is None:
                res = f"出错：{err}" if err else "未检出"
                cell = "— | —"
            else:
                quad = np.asarray(quad, np.float64).reshape(4, 2)
                if key in gt:
                    s = score(quad, np.array(gt[key]["quad"]))
                    ok = s["mm_mean"] <= LOCK_OK_MM
                    res, color, txt = ("找对" if ok else "找错"), ((0, 200, 0) if ok else (0, 0, 255)), \
                        ("OK" if ok else "WRONG")
                    cell = (f"{s['mm_mean']:.2f} / {s['mm_max']:.2f} | {s['px']:.1f}"
                            if np.isfinite(s["mm_mean"]) else f"极大 | {s['px']:.1f}")
                else:
                    res, txt, color = "未评价（没有真值）", "DETECTED (no ground truth)", (0, 200, 255)
                    cell = "— | —"
            print(f"| {key} | {n} | {res} | {cell} | {dt:.0f} |")
            rows.append([key, n, res, cell.split(" | ")[0], cell.split(" | ")[-1], f"{dt:.1f}"])
            vis = _overlay(bgr, quad, color, txt)
            imwrite_cn(os.path.join(OUT, f"{os.path.splitext(key)[0]}_{n}.jpg"), vis)

    with open(os.path.join(OUT, "bench_results.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["photo", "detector", "result", "mm_mean_max", "corner_px_max", "ms"])
        w.writerows(rows)

    print("\n汇总（只统计有真值的照片）：")
    for n in names:
        r = [x for x in rows if x[1] == n]
        judged = [x for x in r if x[2] in ("找对", "找错")]
        missed = [x for x in r if x[2] == "未检出" and x[0] in gt]
        if judged or missed:
            print(f"  {n:10s} 找对 {sum(x[2] == '找对' for x in judged)}/{len(judged) + len(missed)}"
                  f"（检出 {len(judged)}，其中找对；未检出 {len(missed)}），"
                  f"单张耗时中位数 {np.median(t_all[n]):.0f} ms")
        else:
            print(f"  {n:10s} 检出 {sum(x[2].startswith('未评价') for x in r)}/{len(r)}，"
                  f"单张耗时中位数 {np.median(t_all[n]):.0f} ms（尚无真值，不能判断对错）")
    missing = [os.path.basename(p) for p in photos if os.path.basename(p) not in load_gt()]
    if missing:
        print(f"\n还没有真值的照片 {len(missing)} 张：{missing}")
        print("先运行  python paper_bench.py annotate  标注，否则只能看'有没有检出'。")
    print(f"\n标注图与 CSV 已写入 {OUT}")


def _overlay(bgr, quad, color, txt):
    h, w = bgr.shape[:2]
    sc = min(1.0, VIEW_LONG / max(h, w))
    vis = cv2.resize(bgr, (int(w * sc), int(h * sc)), interpolation=cv2.INTER_AREA)
    if quad is not None:
        pts = np.round(np.asarray(quad) * sc).astype(np.int32).reshape(-1, 1, 2)
        cv2.polylines(vis, [pts], True, color, 3)
    cv2.putText(vis, txt, (20, 50), cv2.FONT_HERSHEY_SIMPLEX, 1.3, color, 3)
    return vis


# ---------- 真值标注 ----------
class Annotator:
    """记录鼠标点的状态机，与窗口代码分开，方便不开窗口也能测试。"""

    def __init__(self, gt):
        self.gt, self.order, self.pts = gt, ["左上", "右上", "右下", "左下"], []

    def reset(self, key):
        self.pts = list(np.array(self.gt.get(key, {}).get("quad", []), np.float64).reshape(-1, 2))
        if len(self.pts) != 4:
            self.pts = []

    def click(self, x, y):
        """x, y 为原图坐标。凑满 4 个点时返回四角，否则返回 None。"""
        if len(self.pts) < 4:
            self.pts.append([float(x), float(y)])
        if len(self.pts) == 4:
            return np.array(self.pts, np.float64)
        return None

    def undo(self):
        if self.pts:
            self.pts.pop()


def annotate():
    """逐张点出纸的四个角，点满 4 个立即存盘。已标注的照片会显示原来的点。"""
    photos = list_photos()
    if not photos:
        print("photos/ 里没有照片")
        return
    gt, idx, window, cur = load_gt(), 0, "annotate", {"sc": 1.0}

    def show():
        bgr = imread_cn(photos[idx])
        h, w = bgr.shape[:2]
        cur["sc"] = min(1.0, VIEW_LONG / max(h, w))
        vis = cv2.resize(bgr, (int(w * cur["sc"]), int(h * cur["sc"])),
                         interpolation=cv2.INTER_AREA)
        for j, p in enumerate(state.pts):
            q = (int(p[0] * cur["sc"]), int(p[1] * cur["sc"]))
            cv2.circle(vis, q, 8, (0, 0, 255), -1)
            cv2.putText(vis, str(j + 1), (q[0] + 12, q[1] - 12),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 0, 255), 2)
        nxt = state.order[len(state.pts)] if len(state.pts) < 4 else "完成，按 n 看下一张"
        done = sum(1 for p in photos if os.path.basename(p) in gt)
        for y, msg in ((40, f"[{idx + 1}/{len(photos)}] {os.path.basename(photos[idx])}"),
                       (80, f"click: {nxt}"), (120, "u=undo  n=next  q=save&quit")):
            cv2.putText(vis, msg, (20, y), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 200, 255), 2)
        cv2.putText(vis, f"annotated {done}/{len(photos)}", (20, 160),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 200, 255), 2)
        cv2.imshow(window, vis)

    def on_mouse(event, x, y, flags, param):
        if event == cv2.EVENT_LBUTTONDOWN:
            state.click(x / cur["sc"], y / cur["sc"])
            gt[os.path.basename(photos[idx])] = {"quad": np.round(state.pts, 1).tolist()}
            save_gt(gt)                 # 点一次存一次，中途关窗口也不丢
            show()

    state = Annotator(gt)
    cv2.namedWindow(window, cv2.WINDOW_AUTOSIZE)
    cv2.setMouseCallback(window, on_mouse)
    while True:
        key = os.path.basename(photos[idx])
        state.reset(key)                # 已点满 4 个的保持显示；没点满的可以接着点
        show()
        while True:
            k = cv2.waitKey(30) & 0xFF
            if k in (ord('n'), 13):
                break
            if k == ord('u'):
                state.undo()
                gt[key] = {"quad": np.round(state.pts, 1).tolist()}
                save_gt(gt)
                show()
            elif k == ord('q'):
                print(f"已保存到 {GT_PATH}，退出")
                cv2.destroyAllWindows()
                return
        idx = (idx + 1) % len(photos)


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "all"
    if mode == "annotate":
        annotate()
    elif mode == "run":
        run(only=sys.argv[2] if len(sys.argv) > 2 else None,
            match=sys.argv[3] if len(sys.argv) > 3 else None)
    else:
        run()
