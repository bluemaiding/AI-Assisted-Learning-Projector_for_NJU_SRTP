# -*- coding: utf-8 -*-
"""
单应 demo —— 真实照片版
=======================
输入一张真实俯拍 A4 照片, 完成:
  1. 找纸四角 (Otsu + 轮廓 + approxPolyDP)
  2. 建立 纸面mm -> 相机像素 单应 H
  3. 把"投影内容"(网格+橙色高亮+3mm下划线) 经 H 贴回照片, 生成预览
     —— 这张预览等价于"投影仪应该输出的 pre-warp 画面叠在实拍上"
  4. 打印: 检测到的四角 / 纸面尺寸校验(210x297) / 像素尺度 px/mm
           / mm->px->mm 往返量化误差

用法:
  python demo_homography.py 照片.jpg
  python demo_homography.py            (无参数 = 合成图自检)
输出: 02_贴回结果_<名字>.png 到照片同目录
"""
import sys
import os
import cv2
import numpy as np

A4_W, A4_H = 210.0, 297.0  # mm


def imread_cn(path):
    """支持中文路径的 imread"""
    return cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)


def imwrite_cn(path, img):
    """支持中文路径的 imwrite"""
    ext = os.path.splitext(path)[1]
    ok, buf = cv2.imencode(ext, img)
    if ok:
        buf.tofile(path)
    return ok


def order_corners(pts):
    """按 左上/右上/右下/左下 排序"""
    pts = np.asarray(pts, dtype=np.float32).reshape(4, 2)
    s = pts.sum(axis=1)
    d = np.diff(pts, axis=1).ravel()
    tl = pts[np.argmin(s)]
    br = pts[np.argmax(s)]
    tr = pts[np.argmin(d)]   # x-y 最大
    bl = pts[np.argmax(d)]   # x-y 最小
    return np.array([tl, tr, br, bl], dtype=np.float32)


def _line_from_seg(x1, y1, x2, y2):
    """直线一般式 ax+by+c=0"""
    return (y2 - y1, x1 - x2, x2 * y1 - x1 * y2)


def _seg_offset(seg, cx, cy):
    """线段所在直线相对点(cx,cy)的有符号距离"""
    a, b, c = _line_from_seg(*seg)
    n = np.hypot(a, b)
    return (a * cx + b * cy + c) / n


def _isect(l1, l2):
    a1, b1, c1 = _line_from_seg(*l1)
    a2, b2, c2 = _line_from_seg(*l2)
    d = a1 * b2 - a2 * b1
    if abs(d) < 1e-9:
        return None
    return np.array([(b1 * c2 - b2 * c1) / d, (c1 * a2 - c2 * a1) / d])


def find_paper_quad(img):
    """Hough 直线法找纸四角: 对亮度不敏感, 只依赖几何
    步骤: CLAHE -> Canny -> HoughLinesP -> 按角度分成两个正交族 ->
    每族按偏移量中位数分成两条对边 -> 枚举组合求交 -> 打分
    已知边界 (2026-11-29 四张实拍): 纸边卷曲/波浪时真边进不了候选池;
    桌面比纸亮时明暗符号判据失效; 详见 memory/progress-homography-demo.md"""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    # CLAHE: 局部对比度增强, 专门救暗区和反光区的边缘
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    gray_cl = clahe.apply(gray)
    blur = cv2.GaussianBlur(gray_cl, (5, 5), 0)
    # 明暗校验必须用 CLAHE 之前的原始灰度 (CLAHE 会提亮暗区桌面, 破坏纸亮桌暗关系)
    blur_gray = cv2.GaussianBlur(gray, (5, 5), 0).astype(np.float32)
    h_img, w_img = img.shape[:2]
    area_img = h_img * w_img
    diag = np.hypot(w_img, h_img)

    edges = cv2.Canny(blur, 40, 120)
    edges = cv2.dilate(edges, np.ones((3, 3), np.uint8))
    # 降采样 HSV 供纸面相似度判定
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    hsv_small = hsv[::4, ::4]
    h_s, w_s = hsv_small.shape[:2]
    segs = cv2.HoughLinesP(edges, 1, np.pi / 360, threshold=80,
                           minLineLength=int(0.20 * min(h_img, w_img)),
                           maxLineGap=25)
    if segs is None:
        return None
    segs = [tuple(s[0]) for s in segs]

    # 每条线段的角度(0~180)与长度
    info = []
    for s in segs:
        ang = np.degrees(np.arctan2(s[3] - s[1], s[2] - s[0])) % 180
        length = np.hypot(s[2] - s[0], s[3] - s[1])
        info.append((s, ang, length))
    info.sort(key=lambda t: -t[2])

    # 主方向: 最长 30 条线段的角度加权直方图, 2° 一档
    hist = np.zeros(90)
    for s, ang, L in info[:30]:
        hist[int(ang // 2) % 90] += L
    theta = (np.argmax(hist) * 2 + 1) % 180
    famA = [t for t in info if min(abs(t[1] - theta), 180 - abs(t[1] - theta)) < 15]
    famB = [t for t in info
            if min(abs((t[1] + 90) % 180 - theta), 180 - abs((t[1] + 90) % 180 - theta)) < 15]
    if len(famA) < 2 or len(famB) < 2:
        return None

    cx, cy = w_img / 2, h_img / 2

    def two_sides(fam):
        """族内按偏移量中位数分两组(纸的两条对边), 各取最长 5 条"""
        offs = [_seg_offset(t[0], cx, cy) for t in fam[:30]]
        med = np.median(offs)
        pos, neg = [], []
        for t, off in zip(fam[:30], offs):
            (pos if off >= med else neg).append(t)
        pos.sort(key=lambda t: -t[2]); neg.sort(key=lambda t: -t[2])
        return pos[:12], neg[:12]

    posA, negA = two_sides(famA)
    posB, negB = two_sides(famB)

    best, best_score = None, 0.0
    for a1 in posA or [None]:
        for a2 in negA or [None]:
            if a1 is None or a2 is None:
                continue
            for b1 in (posB or [None]):
                for b2 in (negB or [None]):
                    if b1 is None or b2 is None:
                        continue
                    pts = [_isect(a1[0], b1[0]), _isect(a1[0], b2[0]),
                           _isect(a2[0], b2[0]), _isect(a2[0], b1[0])]
                    if any(p is None for p in pts):
                        continue
                    q = np.array(pts, dtype=np.float32)
                    if not np.all((q[:, 0] > -0.15 * w_img) & (q[:, 0] < 1.15 * w_img) &
                                  (q[:, 1] > -0.15 * h_img) & (q[:, 1] < 1.15 * h_img)):
                        continue
                    if not cv2.isContourConvex(q.reshape(-1, 1, 2).astype(np.int32)):
                        continue
                    area = abs(cv2.contourArea(q))
                    frac = area / area_img
                    if not (0.10 < frac < 0.85):
                        continue
                    e_w = (np.linalg.norm(q[1] - q[0]) + np.linalg.norm(q[2] - q[3])) / 2
                    e_h = (np.linalg.norm(q[3] - q[0]) + np.linalg.norm(q[2] - q[1])) / 2
                    if e_w <= 0:
                        continue
                    aspect = e_h / e_w
                    # 只拦极端值: 斜拍/近距会拉伸高宽比, 不能当硬门槛
                    if not (1.15 < aspect < 1.95):
                        continue
                    # 边缘支撑度 + 亮度跳变 + 纸面相似度
                    cov = _edge_coverage(q, edges)
                    if not _edge_contrast_ok(blur_gray, q, w_img, h_img):
                        continue
                    pfrac = _paper_likeness(hsv_small, q / 4.0, w_s, h_s)
                    # 注: 纸面相似度判据实测会误杀带阴影的真纸 (阴影带使内部
                    # Otsu 切在光照边界), 仅记录不拦截, 见 memory 调试记录
                    score = (0.35 * cov + 0.35 * (1 - abs(aspect - 1.414) / 1.414) +
                             0.30 * min(frac / 0.4, 1.0))
                    if score > best_score:
                        best, best_score = q, score
                        if os.environ.get("DBG_CORNER"):
                            print(f"  [dbg] 新最优: cov={cov:.2f} "
                                  f"aspect={aspect:.3f} frac={frac:.2f} "
                                  f"paper={pfrac:.2f} score={score:.3f}")
    if best is not None:
        print(f"[直线法: 得分 {best_score:.3f}]")
    return best


def _edge_contrast_ok(blur_gray, q, w_img, h_img):
    """真纸边界沿线必有明暗突变: 在每条边中点沿法线跨内外采样,
    |内外亮度差| > 15 的边 >= 3 条才算纸。悬在纸内/阴影带上的假边被淘汰。
    注意不比符号: 桌面可能比纸亮 (灯直射), 只比是否"跳变"。"""
    diffs = []
    for i in range(4):
        p1, p2 = q[i], q[(i + 1) % 4]
        mid = (p1 + p2) / 2
        e = p2 - p1
        n = np.linalg.norm(e)
        if n < 1e-6:
            return False
        e /= n
        normal = np.array([-e[1], e[0]])
        # 法线方向取指向四边形内部的那一支 (与指向质心方向同号)
        c = q.mean(axis=0)
        if np.dot(normal, c - mid) < 0:
            normal = -normal
        vin, vout = [], []
        for r in (60, 90):
            for sgn, acc in ((1, vin), (-1, vout)):
                p = mid + sgn * r * normal
                x, y = int(round(p[0])), int(round(p[1]))
                if 0 <= x < w_img and 0 <= y < h_img:
                    acc.append(blur_gray[y, x])
        if not vin or not vout:
            return False
        diffs.append(abs(float(np.mean(vin)) - float(np.mean(vout))))
    if os.environ.get("DBG_CORNER"):
        print("  [dbg] 边亮度跳变:", [f"{d:.1f}" for d in diffs])
    good = sum(1 for d in diffs if d > 15)
    return good >= 3


def _edge_coverage(q, edges_img):
    """边缘支撑度: 四条边沿线 Canny 边缘点的覆盖率 (0~1)。
    真纸边全长连续有边缘; 纸内竖线/阴影带只有局部有, 覆盖率低。"""
    h_e, w_e = edges_img.shape
    covs = []
    for i in range(4):
        p1, p2 = q[i], q[(i + 1) % 4]
        ts = np.linspace(0.08, 0.92, 12)
        xs = p1[0] + ts * (p2[0] - p1[0])
        ys = p1[1] + ts * (p2[1] - p1[1])
        xs = np.clip(xs, 0, w_e - 2).astype(int)
        ys = np.clip(ys, 0, h_e - 2).astype(int)
        hit = 0
        for x, y in zip(xs, ys):
            if edges_img[y - 1:y + 2, x - 1:x + 2].any():
                hit += 1
        covs.append(hit / len(ts))
    return float(np.mean(covs))


def _paper_likeness(hsv_small, qs, w_s, h_s):
    """纸面相似度: 四边形内部 Otsu 自分割后, 亮类占比。
    真纸内部是"白纸+黑字"双峰 → 亮类占比 ~0.8-0.9;
    混合区域 (键盘+桌面+纸) 多峰 → 占比低。
    用内部自分割而非绝对亮度阈值, 免疫曝光差异。"""
    mask = np.zeros((h_s, w_s), np.uint8)
    cv2.fillPoly(mask, qs.astype(np.int32).reshape(-1, 1, 2), 1)
    if mask.sum() < 30:
        return 0.0
    V = hsv_small[:, :, 2][mask == 1]
    t, _ = cv2.threshold(V, 0, 255, cv2.THRESH_OTSU)
    return float(np.mean(V > t))


def make_content_canvas(ppm=4):
    """生成纸面坐标系下的"投影内容": 网格 + 橙色高亮带 + 3mm 下划线"""
    w, h = int(A4_W * ppm), int(A4_H * ppm)
    canvas = np.zeros((h, w, 3), np.uint8)
    # 5mm 青色网格
    for x in range(0, int(A4_W) + 1, 5):
        cv2.line(canvas, (int(x * ppm), 0), (int(x * ppm), h), (255, 255, 0), 1)
    for y in range(0, int(A4_H) + 1, 5):
        cv2.line(canvas, (0, int(y * ppm)), (w, int(y * ppm)), (255, 255, 0), 1)
    # 橙色高亮带: 压住第 6 行 (约 y=60~70mm)
    cv2.rectangle(canvas, (int(10 * ppm), int(60 * ppm)),
                  (int(200 * ppm), int(70 * ppm)), (0, 140, 255), -1)
    # 3mm 下划线 (y=75mm 处一条 3mm 粗的线)
    cv2.line(canvas, (int(10 * ppm), int(75 * ppm)),
             (int(200 * ppm), int(75 * ppm)), (0, 255, 255), max(1, int(3 * ppm)))
    return canvas


def analyze(path):
    img = imread_cn(path)
    if img is None:
        print(f"[FAIL] 读图失败: {path}")
        return False
    # 大图缩到长边 2000 处理, 省时间且对结论影响很小
    scale = 1.0
    h0, w0 = img.shape[:2]
    if max(h0, w0) > 2000:
        scale = 2000 / max(h0, w0)
        img = cv2.resize(img, (int(w0 * scale), int(h0 * scale)))
    print(f"图像: {w0}x{h0} -> 处理分辨率 {img.shape[1]}x{img.shape[0]}")

    quad = find_paper_quad(img)
    if quad is None:
        print("[FAIL] 未找到纸四边形 (阈值/轮廓/四边形判定失败)")
        # 存一张二值图帮助诊断
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        _, bw = cv2.threshold(cv2.GaussianBlur(gray, (5, 5), 0), 0, 255,
                              cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        dbg = os.path.join(os.path.dirname(path), "debug_otsu_" + os.path.basename(path))
        imwrite_cn(dbg, bw)
        print(f"  已保存 Otsu 二值图供诊断: {dbg}")
        return False

    quad = order_corners(quad)
    print("检测到四角 (px):")
    for name, p in zip(["左上", "右上", "右下", "左下"], quad):
        print(f"  {name}: ({p[0]:.1f}, {p[1]:.1f})")

    # 尺寸校验: 边长比 vs 297/210 = 1.414
    e_top = np.linalg.norm(quad[1] - quad[0])
    e_bot = np.linalg.norm(quad[2] - quad[3])
    e_l = np.linalg.norm(quad[3] - quad[0])
    e_r = np.linalg.norm(quad[2] - quad[1])
    w_avg, h_avg = (e_top + e_bot) / 2, (e_l + e_r) / 2
    ratio = h_avg / w_avg
    print(f"纸面尺寸校验: 宽 {w_avg:.0f}px 高 {h_avg:.0f}px "
          f"高宽比 {ratio:.3f} (真值 {A4_H/A4_W:.3f}, 偏差 {(ratio-1.414)/1.414*100:+.1f}%)")

    # 像素尺度
    ppm_px = w_avg / A4_W
    print(f"像素尺度: {ppm_px:.2f} px/mm  (1080p 投影时为 3.78 px/mm)")

    # 单应: 纸面 mm -> 图像 px
    mm_pts = np.array([[0, 0], [A4_W, 0], [A4_W, A4_H], [0, A4_H]],
                      dtype=np.float32)
    H = cv2.getPerspectiveTransform(mm_pts, quad)

    # 往返误差: 网格采样点 mm -> px -> mm
    rng = np.random.default_rng(42)
    sample_mm = np.column_stack([rng.uniform(0, A4_W, 2000),
                                 rng.uniform(0, A4_H, 2000)]).astype(np.float32)
    sample_px = cv2.perspectiveTransform(sample_mm.reshape(-1, 1, 2), H)
    back_mm = cv2.perspectiveTransform(sample_px, np.linalg.inv(H)).reshape(-1, 2)
    err_mm = np.linalg.norm(back_mm - sample_mm, axis=1)
    err_px = err_mm * ppm_px
    print(f"往返映射误差(2000点): 均值 {err_mm.mean():.4f} mm ({err_px.mean():.2f} px)"
          f" | 最大 {err_mm.max():.4f} mm ({err_px.max():.2f} px)")

    # 贴回可视化: 内容画布 warp 到照片上
    # 注意: H 是 mm->px 映射, 而画布坐标是像素 (ppm px/mm),
    # 必须用 "画布px -> 纸角" 的专用 H, 否则内容被拉伸 ppm 倍
    canvas = make_content_canvas(ppm=4)
    H_canvas = cv2.getPerspectiveTransform(
        np.array([[0, 0], [A4_W * 4, 0], [A4_W * 4, A4_H * 4], [0, A4_H * 4]],
                 dtype=np.float32), quad)
    warped = cv2.warpPerspective(canvas, H_canvas, (img.shape[1], img.shape[0]))
    overlay = cv2.addWeighted(img, 0.65, warped, 0.35, 0)
    # 高亮带和下划线要实色, 不透明
    mask = cv2.warpPerspective(
        (canvas.max(axis=2) > 100).astype(np.uint8) * 255,
        H_canvas, (img.shape[1], img.shape[0]))
    solid = warped.copy()
    solid[mask > 0] = warped[mask > 0]
    overlay[mask > 0] = solid[mask > 0]

    out = os.path.join(os.path.dirname(path),
                       "02_贴回结果_" + os.path.splitext(os.path.basename(path))[0] + ".png")
    imwrite_cn(out, overlay)
    print(f"[OK] 贴回结果已保存: {out}")
    return True


def synth_mode():
    """无参数: 生成合成斜俯拍图自检整条链路"""
    rng = np.random.default_rng(7)
    W, H_ = 1920, 1440
    desk = np.full((H_, W_, 3), 60, np.uint8)
    desk += rng.integers(-10, 10, desk.shape, dtype=np.int16).astype(np.uint8)
    img = desk.astype(np.uint8)
    src = np.float32([[300, 250], [1500, 180], [1620, 1150], [230, 1230]])
    mm = np.float32([[0, 0], [A4_W, 0], [A4_W, A4_H], [0, A4_H]])
    H = cv2.getPerspectiveTransform(mm, src)
    paper = np.full((int(A4_H * 4), int(A4_W * 4), 3), 235, np.uint8)
    for y in range(40, int(A4_H * 4) - 20, 56):
        cv2.line(paper, (30, y), (int(A4_W * 4) - 30, y), (90, 90, 90), 3)
    warped = cv2.warpPerspective(paper, H, (W, H_))
    m = warped.max(axis=2) > 0
    img[m] = warped[m]
    tmp = os.path.join(os.path.dirname(os.path.abspath(__file__)), "00_合成图.png")
    imwrite_cn(tmp, img)
    print(f"合成图已保存: {tmp}\n")
    return analyze(tmp)


if __name__ == "__main__":
    ok_all = []
    if len(sys.argv) > 1:
        for p in sys.argv[1:]:
            print(f"\n{'='*60}\n处理: {p}")
            ok_all.append(analyze(p))
    else:
        ok_all.append(synth_mode())
    print(f"\n总结: {sum(ok_all)}/{len(ok_all)} 张成功")
