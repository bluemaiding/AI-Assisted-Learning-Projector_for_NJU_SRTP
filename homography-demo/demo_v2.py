# -*- coding: utf-8 -*-
"""
单应 demo v2 —— 多路线候选 + 精修
=================================
针对 v1 (demo_homography.py) 的三个实测失败模式改进:
  A. 碎片化: 卷曲真边的 Hough 碎段 (<300px) 进不了候选池
     -> 共线碎片合并 (角度/偏移容差聚类拼成长线) + LSD 亚像素线段补充
  B. 单一路线: 只靠直线族交点
     -> 增加轮廓法候选 (自适应阈值+形态学闭+最大四边形), 三路候选统一打分
  C. 精度: 枚举交点角点只有整数精度
     -> 胜出四边形逐边收集近邻边缘点, cv2.fitLine(DIST_HUBER) 鲁棒拟合,
        相邻边求交得到亚像素角点
可视化修正: v1 贴回的高亮带是实色, 会遮住照片上的字; v2 全部半透明,
检测四边形只画 2px 细轮廓 + 角点圆点, 不遮挡内容。

用法: python demo_v2.py photo1.jpg [photo2.jpg ...]
输出: 03_v2检测_<名>.png / 04_贴回v2_<名>.png
"""
import os
import sys

import cv2
import numpy as np

from demo_homography import (A4_W, A4_H, imread_cn, imwrite_cn, order_corners,
                             make_content_canvas, _edge_contrast_ok)

# ---------- 基础几何 ----------

def _line_from_seg(x1, y1, x2, y2):
    return (y2 - y1, x1 - x2, x2 * y1 - x1 * y2)


def _seg_offset(seg, cx, cy):
    a, b, c = _line_from_seg(*seg)
    return (a * cx + b * cy + c) / np.hypot(a, b)


def _isect(l1, l2):
    a1, b1, c1 = (l1 if len(l1) == 3 else _line_from_seg(*l1))
    a2, b2, c2 = (l2 if len(l2) == 3 else _line_from_seg(*l2))
    d = a1 * b2 - a2 * b1
    if abs(d) < 1e-9:
        return None
    return np.array([(b1 * c2 - b2 * c1) / d, (c1 * a2 - c2 * a1) / d])


def merge_collinear(info, ang_tol=8.0, off_tol=28.0):
    """共线碎片合并: 角度差 < ang_tol 且对图心偏移差 < off_tol 的段
    合并为一条长段 (端点取投影后的极值点)。返回合并后的 info 列表。"""
    merged = []  # [ [seg, ang, len], ... ]
    for seg, ang, L in info:
        placed = False
        for m in merged:
            d_ang = min(abs(ang - m[1]), 180 - abs(ang - m[1]))
            if d_ang >= ang_tol:
                continue
            if abs(_seg_offset(seg, 0, 0) - _seg_offset(m[0], 0, 0)) > off_tol:
                continue
            # 把新段两端投影到 m 所在直线上, 取跨度极值
            a, b, c = _line_from_seg(*m[0])
            n = np.hypot(a, b)
            u = np.array([b, -a]) / n  # 直线方向
            pts = [np.array([m[0][0], m[0][1]]), np.array([m[0][2], m[0][3]]),
                   np.array([seg[0], seg[1]]), np.array([seg[2], seg[3]])]
            ts = [p @ u for p in pts]
            i_min, i_max = int(np.argmin(ts)), int(np.argmax(ts))
            p1, p2 = pts[i_min], pts[i_max]
            m[0] = (p1[0], p1[1], p2[0], p2[1])
            m[1] = ang
            m[2] = float(np.linalg.norm(p2 - p1))
            placed = True
            break
        if not placed:
            merged.append([seg, ang, L])
    return [(tuple(m[0]), m[1], m[2]) for m in merged]


def collect_segments(img, gray_cl):
    """三路线段来源: HoughLinesP + LSD(若可用)。已按长度降序。"""
    h_img, w_img = img.shape[:2]
    edges = cv2.Canny(cv2.GaussianBlur(gray_cl, (5, 5), 0), 40, 120)
    edges = cv2.dilate(edges, np.ones((3, 3), np.uint8))

    segs = []
    hl = cv2.HoughLinesP(edges, 1, np.pi / 360, threshold=50,
                         minLineLength=int(0.10 * min(h_img, w_img)),
                         maxLineGap=35)
    if hl is not None:
        segs += [tuple(s[0]) for s in hl]
    try:
        lsd = cv2.createLineSegmentDetector()
        res = lsd.detect(cv2.GaussianBlur(gray_cl, (5, 5), 0))
        lines = res[0]
        if lines is not None:
            for l in lines[:400]:
                x1, y1, x2, y2 = l[0]
                if np.hypot(x2 - x1, y2 - y1) > 0.10 * min(h_img, w_img):
                    segs.append((float(x1), float(y1), float(x2), float(y2)))
    except cv2.error:
        print("  [v2] LSD 不可用, 仅用 Hough")
    info = []
    for s in segs:
        ang = np.degrees(np.arctan2(s[3] - s[1], s[2] - s[0])) % 180
        L = np.hypot(s[2] - s[0], s[3] - s[1])
        info.append((s, ang, L))
    info.sort(key=lambda t: -t[2])
    return info[:150], edges


def contour_candidates(img):
    """轮廓法候选: 自适应阈值 -> 闭运算 -> 大轮廓 -> approxPolyDP 四边形"""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    bw = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C,
                               cv2.THRESH_BINARY, 51, 5)
    bw = cv2.morphologyEx(bw, cv2.MORPH_CLOSE,
                          np.ones((15, 15), np.uint8))
    cnts, _ = cv2.findContours(bw, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    area_img = img.shape[0] * img.shape[1]
    cands = []
    for c in sorted(cnts, key=cv2.contourArea, reverse=True)[:8]:
        if cv2.contourArea(c) < 0.15 * area_img:
            break
        peri = cv2.arcLength(c, True)
        for eps in (0.02, 0.05):
            ap = cv2.approxPolyDP(c, eps * peri, True)
            if len(ap) == 4 and cv2.isContourConvex(ap):
                cands.append(ap.reshape(-1, 2).astype(np.float32))
                break
    return cands


def quad_stats(q):
    """高宽比(按 297/210 方向归一: 大边/小边) 与 面积占比在调用处算"""
    e = [np.linalg.norm(q[(i + 1) % 4] - q[i]) for i in range(4)]
    return max(e) / max(min(e), 1e-6)


def edge_support(q, edges_img, nsamp=16):
    """每条边的 Canny 支持率 (0~1), 返回数组"""
    h_e, w_e = edges_img.shape
    covs = []
    for i in range(4):
        p1, p2 = q[i], q[(i + 1) % 4]
        ts = np.linspace(0.06, 0.94, nsamp)
        xs = np.clip(p1[0] + ts * (p2[0] - p1[0]), 0, w_e - 2).astype(int)
        ys = np.clip(p1[1] + ts * (p2[1] - p1[1]), 0, h_e - 2).astype(int)
        hit = sum(1 for x, y in zip(xs, ys)
                  if edges_img[y - 1:y + 2, x - 1:x + 2].any())
        covs.append(hit / nsamp)
    return np.array(covs)


def _inband_ratio(q, gray_blur):
    """边内侧带亮度比: 每条边内侧 25~55px 带的中位亮度 / 四边形内部中位亮度。
    真纸四边形: 紧贴每条边内侧都是纸面(亮) -> ~1.0;
    抓错边的四边形(如把笔记本下沿当纸的上边): 错边内侧是阴影/机身(暗) -> 该边比值低。"""
    h, w = gray_blur.shape
    mask = np.zeros((h, w), np.uint8)
    cv2.fillPoly(mask, [q.astype(np.int32)], 1)
    interior_med = float(np.median(gray_blur[mask == 1]))
    if interior_med < 1e-3:
        return 0.0
    ratios = []
    for i in range(4):
        p1, p2 = q[i].astype(np.float64), q[(i + 1) % 4].astype(np.float64)
        e = p2 - p1
        L = np.linalg.norm(e)
        if L < 1e-6:
            return 0.0
        e = e / L
        n = np.array([-e[1], e[0]])
        c = q.mean(axis=0)
        if np.dot(n, c - (p1 + p2) / 2) < 0:
            n = -n  # 指向内部
        vals = []
        for t in np.linspace(0.12, 0.88, 10):
            base = p1 + t * (p2 - p1)
            for r in (25, 40, 55):
                p = base + r * n
                x, y = int(round(p[0])), int(round(p[1]))
                if 0 <= x < w and 0 <= y < h:
                    vals.append(gray_blur[y, x])
        if not vals:
            return 0.0
        ratios.append(min(1.0, float(np.median(vals)) / interior_med))
    return float(np.mean(ratios))


def _interior_texture(q, edges_img):
    """四边形内部 Canny 边缘密度(收缩 20px 后)。
    纸面平滑(只有文字)密度低; 键盘/机身高频纹理密度高。"""
    h, w = edges_img.shape
    eroded = q.copy()
    c = q.mean(axis=0)
    eroded = c + (eroded - c) * 0.90  # 向质心收缩 10%, 排除边框自身
    mask = np.zeros((h, w), np.uint8)
    cv2.fillPoly(mask, [eroded.astype(np.int32)], 1)
    area = int(mask.sum())
    if area < 100:
        return 1.0
    return float((edges_img[mask == 1] > 0).mean())


def verify_and_score(q, edges, blur_gray, area_img):
    """统一验证器: 返回 (score 或 None)"""
    if not cv2.isContourConvex(q.reshape(-1, 1, 2).astype(np.int32)):
        return None
    area = abs(cv2.contourArea(q))
    frac = area / area_img
    if not (0.10 < frac < 0.85):
        return None
    aspect = quad_stats(q)
    if not (1.15 < aspect < 1.95):
        return None
    covs = edge_support(q, edges)
    cov = float(covs.mean())
    if cov < 0.20:
        return None
    blur = cv2.GaussianBlur(blur_gray, (5, 5), 0).astype(np.float32)
    if not _edge_contrast_ok(blur, q.astype(np.float32),
                             edges.shape[1], edges.shape[0]):
        return None
    complete = float((covs >= 0.35).mean())  # 有多少条边是"全长有支撑"的
    inband = _inband_ratio(q, blur_gray)
    tex = _interior_texture(q, edges)
    score = (0.25 * cov + 0.25 * (1 - abs(aspect - 1.414) / 1.414) +
             0.10 * min(frac / 0.45, 1.0) + 0.10 * complete +
             0.15 * inband + 0.15 * (1 - min(tex / 0.10, 1.0)))
    if os.environ.get("DBG_CORNER"):
        print(f"  [dbg] cov={cov:.2f} asp={aspect:.2f} frac={frac:.2f} "
              f"cmp={complete:.2f} inband={inband:.2f} tex={tex:.3f} "
              f"score={score:.3f} q={np.round(q, 0).tolist()}")
    return score


def quad_from_edge_lines(ls):
    """由 4 条边线 [top, right, bottom, left] (每条 (a,b,c)) 重建四边形"""
    cs = [_isect(ls[3], ls[0]), _isect(ls[0], ls[1]),
          _isect(ls[1], ls[2]), _isect(ls[2], ls[3])]
    if any(p is None for p in cs):
        return None
    return np.array(cs, dtype=np.float32)


def swap_edges(q, pool, edges, gray, area_img, passes=2):
    """逐边换线精修: 胜出四边形往往 3 条边对、1 条边错 (如纸内折痕被当上边)。
    对每条边, 在池中找与它近平行、偏移相近的候选线逐一替换, 用统一验证器
    重打分, 保留更优者。这是"局部搜索"—— 枚举阶段被更高分的错误四边形
    压住的真边, 有机会在这里翻盘。"""
    best = order_corners(q)
    best_s = verify_and_score(best, edges, gray, area_img)
    if best_s is None:
        return best
    for _ in range(passes):
        improved = False
        for i in range(4):
            p1, p2 = best[i].astype(np.float64), best[(i + 1) % 4].astype(np.float64)
            e = p2 - p1
            L = float(np.linalg.norm(e))
            if L < 1e-6:
                continue
            ang = np.degrees(np.arctan2(e[1], e[0])) % 180
            seg = (p1[0], p1[1], p2[0], p2[1])
            off_e = _seg_offset(seg, 0, 0)
            cands = []
            for s2, a2, _L2 in pool:
                if min(abs(a2 - ang), 180 - abs(a2 - ang)) < 12 and \
                        abs(_seg_offset(s2, 0, 0) - off_e) < 0.35 * L:
                    cands.append(s2)
            for alt in cands:
                ls = []
                for j in range(4):
                    if j == i:
                        ls.append(_line_from_seg(*alt))
                    else:
                        pa, pb = best[j], best[(j + 1) % 4]
                        ls.append(_line_from_seg(pa[0], pa[1], pb[0], pb[1]))
                q2 = quad_from_edge_lines(ls)
                if q2 is None:
                    continue
                q2 = order_corners(q2)
                s2 = verify_and_score(q2, edges, gray, area_img)
                if s2 is not None and s2 > best_s + 1e-4:
                    best, best_s, improved = q2, s2, True
                    break  # 该边已改善, 换下一条边
        if not improved:
            break
    return best


def refine_quad(q, edges_img):
    """亚像素精修: 每条边收集 ±10px 内的边缘点, Huber 拟合直线, 相邻边求交。
    某条边支撑点不足 (<40) 时该角点回退为原值。"""
    ys, xs = np.nonzero(edges_img)
    pts = np.column_stack([xs, ys]).astype(np.float64)
    lines = []
    for i in range(4):
        p1, p2 = q[i].astype(np.float64), q[(i + 1) % 4].astype(np.float64)
        e = p2 - p1
        L = np.linalg.norm(e)
        if L < 1e-6:
            return None
        e = e / L
        n = np.array([-e[1], e[0]])
        rel = pts - p1
        along = rel @ e
        dist = np.abs(rel @ n)
        sel = pts[(dist < 10) & (along > 0.08 * L) & (along < 0.92 * L)]
        if len(sel) < 40:
            lines.append(None)
            continue
        vx, vy, x0, y0 = cv2.fitLine(sel.astype(np.float32),
                                     cv2.DIST_HUBER, 0, 0.01, 0.01).ravel()
        lines.append((np.array([x0, y0]), np.array([vx, vy])))
    out = []
    for i in range(4):
        li, lj = lines[i - 1], lines[i]
        if li is None or lj is None:
            out.append(q[i])
            continue
        (p1, d1), (p2, d2) = li, lj
        A = np.array([d1, -d2]).T
        if abs(np.linalg.det(A)) < 1e-9:
            out.append(q[i])
            continue
        t = np.linalg.solve(A, p2 - p1)
        out.append(p1 + t[0] * d1)
    return np.array(out, dtype=np.float32)


def find_paper_quad_v2(img, dbg=False):
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    gray_cl = clahe.apply(gray)
    h_img, w_img = img.shape[:2]
    area_img = h_img * w_img

    info, edges = collect_segments(img, gray_cl)
    merged = merge_collinear(info, ang_tol=10.0, off_tol=40.0)
    if dbg:
        print(f"  [v2] 原始段 {len(info)} -> 合并后 {len(merged)}")

    candidates = []
    # 路线1: 合并线段按角度分族 -> 对边 -> 枚举交点
    hist = np.zeros(90)
    for s, ang, L in merged[:40]:
        hist[int(ang // 2) % 90] += L
    theta = (np.argmax(hist) * 2 + 1) % 180

    def fam(ang_target):
        return [t for t in merged
                if min(abs(t[1] - ang_target), 180 - abs(t[1] - ang_target)) < 15]

    famA, famB = fam(theta), fam((theta + 90) % 180)
    cx, cy = w_img / 2, h_img / 2

    def two_sides(f):
        if len(f) < 2:
            return [], []
        offs = [_seg_offset(t[0], cx, cy) for t in f[:30]]
        med = np.median(offs)
        pos = [t for t, o in zip(f[:30], offs) if o >= med]
        neg = [t for t, o in zip(f[:30], offs) if o < med]
        pos.sort(key=lambda t: -t[2]); neg.sort(key=lambda t: -t[2])
        return pos[:12], neg[:12]

    # 枚举: A 族两条对边 x B 族两条对边
    posA, negA = two_sides(famA)
    posB, negB = two_sides(famB)
    for a1 in posA:
        for a2 in negA:
            for b1 in posB:
                for b2 in negB:
                    pts = [_isect(a1[0], b1[0]), _isect(a1[0], b2[0]),
                           _isect(a2[0], b2[0]), _isect(a2[0], b1[0])]
                    if any(p is None for p in pts):
                        continue
                    q = np.array(pts, dtype=np.float32)
                    if not np.all((q[:, 0] > -0.15 * w_img) & (q[:, 0] < 1.15 * w_img) &
                                  (q[:, 1] > -0.15 * h_img) & (q[:, 1] < 1.15 * h_img)):
                        continue
                    candidates.append(q)
    # 路线2: 轮廓法候选
    for q in contour_candidates(img):
        candidates.append(order_corners(q))
    if dbg:
        print(f"  [v2] 候选四边形 {len(candidates)} 个")

    best, best_score, best_src = None, 0.0, ""
    for q in candidates:
        s = verify_and_score(q, edges, gray, area_img)
        if s is not None and s > best_score:
            best, best_score = order_corners(q), s
    if best is None:
        return None, edges
    best = swap_edges(best, merged, edges, gray, area_img)
    ref = refine_quad(best, edges)
    if ref is not None:
        ref = order_corners(ref)
        if cv2.isContourConvex(ref.reshape(-1, 1, 2).astype(np.int32)):
            if 1.15 < quad_stats(ref) < 1.95:
                best = ref
    return best, edges


def analyze_v2(path):
    img = imread_cn(path)
    if img is None:
        print(f"[FAIL] 读图失败: {path}")
        return None
    h0, w0 = img.shape[:2]
    if max(h0, w0) > 2000:
        sc = 2000 / max(h0, w0)
        img = cv2.resize(img, (int(w0 * sc), int(h0 * sc)))

    quad, edges = find_paper_quad_v2(img)
    if quad is None:
        print(f"[FAIL] {os.path.basename(path)}: 无合格候选")
        return None

    e_top = np.linalg.norm(quad[1] - quad[0]); e_bot = np.linalg.norm(quad[2] - quad[3])
    e_l = np.linalg.norm(quad[3] - quad[0]); e_r = np.linalg.norm(quad[2] - quad[1])
    w_avg, h_avg = (e_top + e_bot) / 2, (e_l + e_r) / 2
    ratio = h_avg / w_avg
    print(f"[v2 OK] {os.path.basename(path)}: 宽{w_avg:.0f} 高{h_avg:.0f}px "
          f"高宽比 {ratio:.3f} ({(ratio - 1.414) / 1.414 * 100:+.1f}%) "
          f"尺度 {w_avg / A4_W:.2f} px/mm")
    for name, p in zip(["左上", "右上", "右下", "左下"], quad):
        print(f"  {name}: ({p[0]:.1f}, {p[1]:.1f})")

    # 可视化1: 检测结果 —— 细轮廓+角点, 不遮挡
    vis = img.copy()
    cv2.polylines(vis, [quad.astype(np.int32)], True, (0, 255, 0), 2)
    for p in quad:
        cv2.circle(vis, (int(p[0]), int(p[1])), 7, (0, 0, 255), -1)
    out1 = os.path.join(os.path.dirname(path),
                        "03_v2检测_" + os.path.splitext(os.path.basename(path))[0] + ".png")
    imwrite_cn(out1, vis)

    # 可视化2: 贴回 —— 只对内容像素做 alpha 合成 (网格线/高亮带 55%),
    # 画布黑色背景不参与合成, 修复 v1 "实色高亮遮字 + 整体压暗"问题
    canvas = make_content_canvas(ppm=4)
    Hc = cv2.getPerspectiveTransform(
        np.float32([[0, 0], [A4_W * 4, 0], [A4_W * 4, A4_H * 4], [0, A4_H * 4]]), quad)
    warped = cv2.warpPerspective(canvas, Hc, (img.shape[1], img.shape[0]))
    wm = cv2.warpPerspective(
        (canvas.max(axis=2) > 0).astype(np.uint8) * 255,
        Hc, (img.shape[1], img.shape[0])) > 0
    overlay = img.copy()
    a = 0.55
    overlay[wm] = (a * warped[wm] + (1 - a) * img[wm].astype(np.float32)).astype(np.uint8)
    out2 = os.path.join(os.path.dirname(path),
                        "04_贴回v2_" + os.path.splitext(os.path.basename(path))[0] + ".png")
    imwrite_cn(out2, overlay)
    print(f"  已保存: {out1}")
    print(f"  已保存: {out2}")
    return ratio


if __name__ == "__main__":
    ratios = {}
    for p in sys.argv[1:]:
        print(f"\n{'=' * 60}\n处理: {p}")
        r = analyze_v2(p)
        if r:
            ratios[os.path.basename(p)] = r
    print(f"\n总结: {len(ratios)}/{len(sys.argv) - 1} 张检出")
    for k, v in ratios.items():
        print(f"  {k}: 高宽比 {v:.3f}")
