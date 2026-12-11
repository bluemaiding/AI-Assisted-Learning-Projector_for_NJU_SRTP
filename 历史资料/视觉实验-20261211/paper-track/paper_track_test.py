# -*- coding: utf-8 -*-
"""
paper_track_demo_v2 的离线回归测试（不需要相机和投影仪）
======================================================
方法沿用 marker_prototype.py / progress-homography-demo.md 的合成对照实验：
同一场景同时喂给【原版 paper_track_demo】和【v2】，比较每帧估计的纸面位置。

场景（每段 40 帧，整张纸做小幅平移/旋转/缩放 + 图像噪声 + 渐晕）：
  A 常规        : 干净桌面、文字行
  B 对抗        : 折痕 + 阴影带 + 紧贴纸上边缘摆放的笔记本（干扰"找最大四边形"）
  C 对抗 + 遮挡 : 在 B 的基础上，第 15~27 帧用手（椭圆）挡住右下角标

局限（必须知道）：
  - 这是合成图，复现不出实拍中的失败模式（白纸白桌低对比、折痕被当成边等，
    见 progress-homography-demo.md 的 0/8）。原版在合成图上的表现会比实拍好，
    所以这里的对照只能说明"精度和遮挡处理"，不能代替实机验证。
  - 运动模型假设纸是刚性平面。遮挡外推依赖这个假设；纸弯折时外推不成立。

指标（与误差传播实验同口径）：纸面 10mm 网格点，经估计单应映回纸面的偏差 (mm)。
  另给出四角像素误差。估计缺失的帧（未锁定/跟丢）单独计数，不计入误差。

用法: python paper_track_test.py
输出: 控制台对照表 + results/track_test_*.csv（逐帧误差）
"""
import os
import sys
import time

import cv2
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))            # 原版 demo 在上一级 xxy/
import paper_track_demo as base                       # noqa: E402
import paper_track_demo_v2 as v2                      # noqa: E402

W, H, N = 960, 1280, 40
OCCL = (15, 27)                                       # 遮挡帧区间
OUT = os.path.join(HERE, "results")

# 纸面画布 (mm*ppm 像素)，构建一次反复 warp
PPM = 4
_CANVAS = {}


def _canvas(adversarial):
    if adversarial in _CANVAS:
        return _CANVAS[adversarial]
    pw, ph = int(v2.A4_W * PPM), int(v2.A4_H * PPM)
    paper = np.full((ph, pw, 3), 232, np.uint8)
    for ymm in range(20, int(v2.A4_H) - 15, 12):
        cv2.line(paper, (15 * PPM, ymm * PPM), (int(v2.A4_W - 15) * PPM, ymm * PPM),
                 (196, 196, 196), 3)
    if adversarial:
        cv2.line(paper, (0, int(v2.A4_H * 0.38 * PPM)),
                 (pw, int(v2.A4_H * 0.38 * PPM)), (168, 168, 168), 14)   # 折痕
        cv2.line(paper, (0, int(v2.A4_H * 0.62 * PPM)),
                 (pw, int(v2.A4_H * 0.62 * PPM)), (150, 150, 150), 10)
        sh = paper.astype(np.float32)
        sh[int(v2.A4_H * 0.55 * PPM):] *= 0.78                            # 阴影带
        paper = sh.astype(np.uint8)
    arm, thk, green = int(v2.ARM * PPM), int(v2.THK * PPM), (0, 255, 0)
    for i, (mx, my) in enumerate([(v2.INSET, v2.INSET),
                                  (v2.A4_W - v2.INSET, v2.INSET),
                                  (v2.A4_W - v2.INSET, v2.A4_H - v2.INSET),
                                  (v2.INSET, v2.A4_H - v2.INSET)]):
        px, py = int(mx * PPM), int(my * PPM)
        sx, sy = v2._ARM_DIR[i]
        cv2.line(paper, (px, py), (px + sx * arm, py), green, thk)
        cv2.line(paper, (px, py), (px, py + sy * arm), green, thk)
    _CANVAS[adversarial] = paper
    return paper


_K = 0.64     # 原 1500x2000 场景 -> 本测试 960x1280
_CORNERS = np.float32([[330, 380], [1180, 330], [1230, 1500], [280, 1560]]) * _K
_CANVAS_PX = np.float32([[0, 0], [v2.A4_W * PPM, 0],
                         [v2.A4_W * PPM, v2.A4_H * PPM], [0, v2.A4_H * PPM]])


def render(quad, adversarial, rng, cover=None):
    """把纸面画布按 quad 透视变换到一帧图像上。cover=(x,y) 时用手挡住该处。"""
    img = np.full((H, W, 3), 212, np.uint8)
    img = np.clip(img.astype(np.float32) + rng.normal(0, 3, (H, W, 3)), 0, 255)
    yy, xx = np.mgrid[0:H, 0:W]
    vig = 1.0 - 0.12 * (((xx - W / 2) / W) ** 2 + ((yy - H / 2) / H) ** 2)
    img = np.clip(img * vig[:, :, None], 0, 255).astype(np.uint8)
    Hc = cv2.getPerspectiveTransform(_CANVAS_PX, quad.astype(np.float32))
    warped = cv2.warpPerspective(_canvas(adversarial), Hc, (W, H))
    m = warped.max(axis=2) > 0
    img[m] = warped[m]
    if adversarial:                      # 笔记本放在纸的上方、紧贴纸边，但不压住角标（角标被部分遮挡是另一种情况，不在此混测）
        ytop = min(quad[0][1], quad[1][1])      # 纸上边缘的最高点
        x0, y0 = int(quad[0][0] - 120 * _K), int(ytop - int(200 * _K) - 10)
        cv2.rectangle(img, (x0, y0), (x0 + int(900 * _K), y0 + int(200 * _K)),
                      (70, 70, 72), -1)
        cv2.rectangle(img, (x0 + 20, y0 + 20), (x0 + int(550 * _K), y0 + int(96 * _K)),
                      (110, 110, 112), -1)
    if cover is not None:
        cv2.ellipse(img, (int(cover[0]) - 55, int(cover[1]) - 55), (135, 105), -35, 0, 360,
                    (150, 190, 225), -1)
    return img


def make_seq(seed, adversarial, occlude):
    rng = np.random.default_rng(seed)
    base_q = _CORNERS + rng.uniform(-40, 40, (4, 2))
    # 运动模型：纸是平放在桌面上的刚性平面 -> 整张纸做"平移 + 微小旋转 +
    # 微小缩放"，四角一起动；再叠加 σ=0.5px 的各角独立抖动，代表纸面并非
    # 理想平面。注意：如果让四角各自独立大幅抖动（纸在弯折），那么被挡住的
    # 角标就不可能从其余三个角标外推出来——那是场景假设的问题，不是跟踪器的问题。
    amp_t, phi_t = rng.uniform(6, 12, 2), rng.uniform(0, 2 * np.pi, 2)
    amp_r, phi_r = rng.uniform(0.3, 0.6), rng.uniform(0, 2 * np.pi)      # 度
    amp_s, phi_s = rng.uniform(0.002, 0.004), rng.uniform(0, 2 * np.pi)
    ctr = base_q.mean(axis=0)
    frames, truth, covers = [], [], []
    for k in range(N):
        t = 2 * np.pi * k / N
        th, sc = np.deg2rad(amp_r * np.sin(t + phi_r)), 1 + amp_s * np.sin(t + phi_s)
        R = sc * np.array([[np.cos(th), -np.sin(th)], [np.sin(th), np.cos(th)]])
        quad = (base_q - ctr) @ R.T + ctr + amp_t * np.sin(t + phi_t) \
            + rng.normal(0, 0.5, (4, 2))
        cover = None
        if occlude and OCCL[0] <= k <= OCCL[1]:
            Ht = cv2.getPerspectiveTransform(v2.MM4.astype(np.float32),
                                             quad.astype(np.float32))
            cover = cv2.perspectiveTransform(
                v2.MARKER_OUTER_MM[2].reshape(1, 1, 2), Ht).ravel()
        frames.append(render(quad, adversarial, rng, cover))
        truth.append(quad.astype(np.float64))
        covers.append(cover)
    return frames, truth, covers


class Baseline:
    """原版 paper_track_demo 的跟踪逻辑（锁定=最大四边形，之后纯光流）。
    为了对原版公平：第 0 帧强制锁定，之后每帧跟丢都允许立即重新检测。"""

    def __init__(self):
        self.quad, self.prev = None, None

    def step(self, frame):
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        if self.quad is not None and self.prev is not None:
            p0 = self.quad.reshape(4, 1, 2)
            kw = dict(winSize=(21, 21), maxLevel=3,
                      criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, 0.01))
            p1, st, _ = cv2.calcOpticalFlowPyrLK(self.prev, gray, p0, None, **kw)
            p2, st2, _ = cv2.calcOpticalFlowPyrLK(gray, self.prev, p1, None, **kw)
            fb = np.linalg.norm(p0.reshape(4, 2) - p2.reshape(4, 2), axis=1)
            good = (st.ravel() == 1) & (st2.ravel() == 1) & (fb < 2.0)
            if good.sum() >= 3:
                q = p1.reshape(4, 2).copy()
                if good.sum() < 4:
                    q[~good] = self.quad[~good] + (p1.reshape(4, 2)[good] -
                                                    self.quad[good]).mean(axis=0)
                self.quad = q
            else:
                self.quad = None
        if self.quad is None:
            self.quad = base.detect_paper_quad(frame)
        self.prev = gray
        return self.quad


def mm_err(q_est, q_true):
    """纸面 10mm 网格回投误差 (mm) 与四角像素误差 (px)；q_est 为 None 时返回 None"""
    if q_est is None:
        return None
    q_est = np.asarray(q_est, np.float32)
    xs, ys = np.arange(0, v2.A4_W + 1e-9, 10.0), np.arange(0, v2.A4_H + 1e-9, 10.0)
    gx, gy = np.meshgrid(xs, ys)
    grid = np.stack([gx.ravel(), gy.ravel()], axis=1).astype(np.float32)
    Ht = cv2.getPerspectiveTransform(v2.MM4.astype(np.float32), q_true.astype(np.float32))
    He = cv2.getPerspectiveTransform(q_est, v2.MM4.astype(np.float32))
    gpx = cv2.perspectiveTransform(grid.reshape(-1, 1, 2), Ht)
    e = np.linalg.norm(cv2.perspectiveTransform(gpx, He).reshape(-1, 2) - grid, axis=1)
    return e, np.linalg.norm(q_est - q_true, axis=1)


def run(name, seed, adversarial, occlude, save_vis=False):
    frames, truth, covers = make_seq(seed, adversarial, occlude)
    bl = Baseline()
    tr = v2.PaperTracker()
    rows = []
    for k, (fr, qt) in enumerate(zip(frames, truth)):
        qb = bl.step(fr)
        qv = tr.update(fr)
        qv_full = None if qv is None else qv / tr.scale
        eb = mm_err(qb, qt)
        ev = mm_err(qv_full, qt)
        rows.append((k, covers[k] is not None, tr.mode, eb, ev))
        if save_vis and k in (0, OCCL[0] + 4):
            vis = fr.copy()
            for q, col in ((qb, (255, 0, 0)), (qv_full, (0, 255, 0))):
                if q is not None:
                    cv2.polylines(vis, [np.round(q).astype(np.int32).reshape(-1, 1, 2)],
                                  True, col, 3)
            cv2.imwrite(os.path.join(OUT, f"vis_{name}_f{k:02d}.png"), vis)
    return rows


def summarize(rows, pick):
    """pick: 取每行的哪一项误差。返回 (估计帧数, mean, p95, max, 角点px均值, 最大角点px)"""
    es = [r[pick] for r in rows if r[pick] is not None]
    if not es:
        return 0, None
    mm = np.concatenate([e[0] for e in es])
    px = np.concatenate([e[1] for e in es])
    return len(es), (mm.mean(), np.percentile(mm, 95), mm.max(), px.mean(), px.max())


def _cell(s):
    """一行误差单元格：网格误差 mm 三项 + 四角误差 px 两项；无估计时为 —"""
    if s is None:
        return "— | —"
    return (f"{s[0]:.2f} / {s[1]:.2f} / {s[2]:.2f} "
            f"| {s[3]:.2f} / {s[4]:.2f}")


def main():
    os.makedirs(OUT, exist_ok=True)
    print(f"合成序列 {W}x{H}，每段 {N} 帧；遮挡区间 frame {OCCL[0]}~{OCCL[1]}\n")
    print("| 场景 | 方法 | 有估计帧 | 网格回投误差 mean/p95/max (mm) | 四角误差 mean/max (px) |")
    print("|---|---|---|---|---|")
    all_rows = {}
    for name, seed, adv, occ in (("A 常规", 11, False, False),
                                 ("B 对抗", 12, True, False),
                                 ("C 对抗+遮挡", 13, True, True)):
        rows = run(name.split()[0], seed, adv, occ, save_vis=True)
        all_rows[name] = rows
        sb, sv = summarize(rows, 3), summarize(rows, 4)
        print(f"| {name} | 原版 | {sb[0]}/{N} | {_cell(sb[1])} |")
        print(f"| {name} | v2 | {sv[0]}/{N} | {_cell(sv[1])} |")

    print("\n逐段说明：")
    for name, rows in all_rows.items():
        occ = [r for r in rows if r[1]]
        modes = {}
        for r in rows:
            modes[r[2]] = modes.get(r[2], 0) + 1
        msg = f"- {name}：v2 模式分布 {modes}"
        if occ:
            eo = [r[4][0] for r in occ if r[4] is not None]
            lost = sum(1 for r in occ if r[4] is None)
            msg += f"；遮挡 {len(occ)} 帧：v2 丢失 {lost} 帧"
            eb = [r[3][0] for r in occ if r[3] is not None]
            for tag, ee in (("原版", eb), ("v2", eo)):   # ee: 每帧全部网格点的误差
                if ee:
                    per = [e.mean() for e in ee]      # 每帧的平均误差
                    pmx = [e.max() for e in ee]       # 每帧的最大误差
                    msg += (f"，{tag} mean {np.mean(per):.2f} / "
                            f"max {np.max(pmx):.2f} mm"
                            f"（最差点超 3mm 的帧 {int(np.sum(np.array(pmx) > 3))}）")
        print(msg)
        with open(os.path.join(OUT, f"track_test_{name.split()[0]}.csv"), "w",
                  encoding="utf-8") as f:
            f.write("frame,occluded,v2_mode,"
                    "base_mm_mean,base_mm_max,base_px_max,v2_mm_mean,v2_mm_max,v2_px_max\n")
            for k, o, m, eb, ev in rows:
                b = ("%.3f,%.3f,%.3f" % (eb[0].mean(), eb[0].max(), eb[1].max())
                     if eb else ",,")
                v = ("%.3f,%.3f,%.3f" % (ev[0].mean(), ev[0].max(), ev[1].max())
                     if ev else ",,")
                f.write(f"{k},{int(o)},{m},{b},{v}\n")
    print(f"\n逐帧 CSV 与可视化已写入 {OUT}")


if __name__ == "__main__":
    t = time.time()
    main()
    print(f"耗时 {time.time() - t:.1f}s")
