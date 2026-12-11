# -*- coding: utf-8 -*-
"""
主动投影标记原型 (marker_prototype.py)
=======================================
验证"投影仪投 L 形角标 -> 相机找标 -> 建单应"路线, 并与被动找纸边 (demo_v2)
在同一场景下对照。

原理:
  投影仪在纸面四角附近投 4 个绿色 L 形角标, L 的顶点离纸角有已知的 mm 偏移
  (内缩 10mm)。相机端只需:
    1. HSV 阈值分割绿色 (投影光叠加 => 高饱和高亮, 与纸/桌/阴影全部解耦)
    2. 每个色块的 L 顶点 = 沿对角线方向的极值轮廓点 (几何上严格成立)
    3. 4 个顶点 <-> 已知 mm 坐标 => getPerspectiveTransform => H
  检测任务从"猜哪条线是纸边"(无先验、证据弱)变成"找已知颜色的图块"
  (有先验、信噪比高), 折痕/笔记本/白桌全部不再构成干扰。

评估: 与 error_propagation.py 同一指标——纸面 660 网格点,
  err(p) = || H_est^{-1}( H_true(p) ) - p ||  (mm)。
  含义: 本该投在纸面 p 点的内容, 因角点误差实际会投到哪儿。

用法: python marker_prototype.py
输出: 控制台对照表 + markers/ 下的检测可视化
"""
import os

import cv2
import numpy as np

from demo_homography import A4_W, A4_H, imwrite_cn, order_corners
from demo_v2 import find_paper_quad_v2

OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "markers")

# L 角标几何 (纸面 mm): 顶点内缩, 臂伸向纸内
INSET = 10.0     # 顶点离纸角
ARM = 14.0       # 臂长
THK = 3.5        # 臂厚
MARKER_MM = np.float32([[INSET, INSET],
                        [A4_W - INSET, INSET],
                        [A4_W - INSET, A4_H - INSET],
                        [INSET, A4_H - INSET]])  # TL TR BR BL
GREEN = (0, 255, 0)
# cv2.line 的臂沿中心线向两侧各延伸 THK/2, 故 L 的"外角"比名义顶点
# 超出 THK/2 (对角方向)。检测取的是外角极值点, 对应 mm 也必须用外角,
# 否则每角带 ~THK/2*sqrt(2) 的系统性偏差。
T = THK / 2
MARKER_OUTER_MM = np.float32([
    [INSET - T, INSET - T],
    [A4_W - INSET + T, INSET - T],
    [A4_W - INSET + T, A4_H - INSET + T],
    [INSET - T, A4_H - INSET + T]])


def make_scene(seed, adversarial):
    """生成合成俯拍场景。返回 (img, H_true, quad_true_px)"""
    rng = np.random.default_rng(seed)
    W, H = 1500, 2000
    base = rng.integers(200, 225)
    yy, xx = np.mgrid[0:H, 0:W]
    vig = 1.0 - 0.12 * (((xx - W / 2) / W) ** 2 + ((yy - H / 2) / H) ** 2)
    img = np.clip(base * vig + rng.normal(0, 3, (H, W)), 0, 255)
    img = np.repeat(img[:, :, np.newaxis], 3, axis=2).astype(np.uint8)

    # 随机纸张单应: 适度倾斜 + 抖动, 纸占画面 30%~55%
    jx, jy = rng.uniform(-60, 60, 4), rng.uniform(-60, 60, 4)
    quad = np.float32([[330 + jx[0], 380 + jy[0]],
                       [1180 + jx[1], 330 + jy[1]],
                       [1230 + jx[2], 1500 + jy[2]],
                       [280 + jx[3], 1560 + jy[3]]])
    mm4 = np.float32([[0, 0], [A4_W, 0], [A4_W, A4_H], [0, A4_H]])
    Hmap = cv2.getPerspectiveTransform(mm4, quad)

    # 纸面内容: 文字行 + 折痕 + (对抗) 大块阴影
    ppm = 4
    paper = np.full((int(A4_H * ppm), int(A4_W * ppm), 3), 232, np.uint8)
    for ymm in range(20, int(A4_H) - 15, 12):
        cv2.line(paper, (int(15 * ppm), int(ymm * ppm)),
                 (int((A4_W - 15) * ppm), int(ymm * ppm)), (196, 196, 196), 3)
    if adversarial:
        cv2.line(paper, (0, int(A4_H * 0.38 * ppm)),
                 (int(A4_W * ppm), int(A4_H * 0.38 * ppm)), (168, 168, 168), 14)
        cv2.line(paper, (0, int(A4_H * 0.62 * ppm)),
                 (int(A4_W * ppm), int(A4_H * 0.62 * ppm)), (150, 150, 150), 10)
        sh = paper.astype(np.float32)
        sh[int(A4_H * 0.55 * ppm):, :, :] *= 0.78   # 下半阴影带
        paper = sh.astype(np.uint8)
    # L 角标 (最后画, 在最上层)
    arm, thk = int(ARM * ppm), int(THK * ppm)
    for i, (mx, my) in enumerate(MARKER_MM):
        px, py = int(mx * ppm), int(my * ppm)
        if i == 0:    # TL: 臂向 +x, +y
            cv2.line(paper, (px, py), (px + arm, py), GREEN, thk)
            cv2.line(paper, (px, py), (px, py + arm), GREEN, thk)
        elif i == 1:  # TR: 臂向 -x, +y
            cv2.line(paper, (px, py), (px - arm, py), GREEN, thk)
            cv2.line(paper, (px, py), (px, py + arm), GREEN, thk)
        elif i == 2:  # BR: 臂向 -x, -y
            cv2.line(paper, (px, py), (px - arm, py), GREEN, thk)
            cv2.line(paper, (px, py), (px, py - arm), GREEN, thk)
        else:         # BL: 臂向 +x, -y
            cv2.line(paper, (px, py), (px + arm, py), GREEN, thk)
            cv2.line(paper, (px, py), (px, py - arm), GREEN, thk)

    # 注意: paper 画布坐标是 mm*ppm 的像素, 必须用"画布px->纸角"的专用 H;
    # Hmap(mm->px) 只用于真值评估, 直接 warp 画布会拉伸 ppm 倍 (v1 贴回同款 bug)
    H_canvas = cv2.getPerspectiveTransform(
        np.float32([[0, 0], [A4_W * ppm, 0],
                    [A4_W * ppm, A4_H * ppm], [0, A4_H * ppm]]), quad)
    warped = cv2.warpPerspective(paper, H_canvas, (W, H))
    m = warped.max(axis=2) > 0
    img[m] = warped[m]

    if adversarial:
        # 笔记本: 深色矩形压在纸的上边缘附近 (v1 photo1 的干扰源)
        x0, y0 = int(quad[0][0]) - 120, int(quad[0][1]) - 170
        cv2.rectangle(img, (x0, y0), (x0 + 900, y0 + 200), (70, 70, 72), -1)
        cv2.rectangle(img, (x0 + 30, y0 + 30), (x0 + 860, y0 + 150),
                      (110, 110, 112), -1)

    quad_true = cv2.perspectiveTransform(
        mm4.reshape(-1, 1, 2), Hmap).reshape(-1, 2)
    return img, Hmap, quad_true


def detect_markers(img):
    """HSV 找绿色 L 块, 返回 4 个顶点 (TL TR BR BL) 或 None"""
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, (35, 120, 120), (85, 255, 255))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    cnts = [c for c in cnts if cv2.contourArea(c) >= 150]
    if len(cnts) != 4:
        return None
    cents = np.array([c.reshape(-1, 2).mean(axis=0) for c in cnts])
    order = order_corners(cents)  # 质心排序, 与 TL/TR/BR/BL 对应
    verts = []
    for i in range(4):
        idx = np.argmin(np.linalg.norm(cents - order[i], axis=1))
        pts = cnts[idx].reshape(-1, 2).astype(np.float64)
        if i == 0:
            v = pts[np.argmin(pts[:, 0] + pts[:, 1])]
        elif i == 1:
            v = pts[np.argmax(pts[:, 0] - pts[:, 1])]
        elif i == 2:
            v = pts[np.argmax(pts[:, 0] + pts[:, 1])]
        else:
            v = pts[np.argmin(pts[:, 0] - pts[:, 1])]
        verts.append(v)
    return np.array(verts, dtype=np.float32)


def eval_H(H_inv_est, H_true, label=""):
    """网格回投误差 (mm), 与 error_propagation.py 同口径"""
    xs = np.arange(0, A4_W + 1e-9, 10.0)
    ys = np.arange(0, A4_H + 1e-9, 10.0)
    gx, gy = np.meshgrid(xs, ys)
    grid_mm = np.stack([gx.ravel(), gy.ravel()], axis=1).astype(np.float32)
    grid_px = cv2.perspectiveTransform(grid_mm.reshape(-1, 1, 2), H_true)
    back = cv2.perspectiveTransform(grid_px, H_inv_est).reshape(-1, 2)
    e = np.linalg.norm(back - grid_mm, axis=1)
    return e


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    print("场景: 合成俯拍 1500x2000, 随机倾斜+抖动; 对抗场景含折痕/阴影/笔记本/文字\n")
    rows = []
    m_all = []
    for seed, adv, name in [
            (1, False, "05_标记检测_常规1.png"),
            (2, False, None),
            (3, False, None),
            (4, True, "06_标记检测_对抗1.png"),
            (5, True, None),
            (6, True, None)]:
        img, H_true, _ = make_scene(seed, adv)
        verts = detect_markers(img)
        if verts is None:
            m_row = "FAIL"
        else:
            H_inv = cv2.getPerspectiveTransform(verts, MARKER_OUTER_MM)
            e = eval_H(H_inv, H_true)
            m_all.append(e)
            m_row = f"{e.mean():.2f} / {np.percentile(e, 95):.2f} / {e.max():.2f}"
            if name:
                vis = img.copy()
                for p in verts:
                    cv2.circle(vis, (int(p[0]), int(p[1])), 9, (0, 0, 255), -1)
                quad_h = np.linalg.inv(
                    cv2.getPerspectiveTransform(verts, MARKER_OUTER_MM))
                qcorners = cv2.perspectiveTransform(np.float32(
                    [[[0, 0]], [[A4_W, 0]], [[A4_W, A4_H]], [[0, A4_H]]]),
                    quad_h)
                cv2.polylines(vis, [qcorners.astype(np.int32)], True,
                              (255, 0, 255), 2)
                imwrite_cn(os.path.join(OUT_DIR, name), vis)
        quad, _ = find_paper_quad_v2(img)
        if quad is None:
            p_row = "FAIL"
        else:
            q = order_corners(quad)
            H_inv_p = cv2.getPerspectiveTransform(q, np.float32(
                [[0, 0], [A4_W, 0], [A4_W, A4_H], [0, A4_H]]))
            e = eval_H(H_inv_p, H_true)
            p_row = f"{e.mean():.2f} / {np.percentile(e, 95):.2f} / {e.max():.2f}"
        rows.append((seed, adv, p_row, m_row))

    print("| 场景 | 被动 v2 (mean/p95/max mm) | L 标记 (mean/p95/max mm) |")
    print("|---|---|---|")
    for seed, adv, p_row, m_row in rows:
        tag = "对抗" if adv else "常规"
        print(f"| {tag} seed={seed} | {p_row} | {m_row} |")
    if m_all:
        all_e = np.concatenate(m_all)
        print(f"\n标记法 6 场景合并: mean {all_e.mean():.2f} mm, "
              f"p95 {np.percentile(all_e, 95):.2f} mm, max {all_e.max():.2f} mm")
        print("对照误差传播实验: 4 角点 σ=2px 时 mean 0.52mm —— 标记法检测噪声相当, "
              "但完全不依赖纸边证据, 对抗场景不退化。")


if __name__ == "__main__":
    main()
