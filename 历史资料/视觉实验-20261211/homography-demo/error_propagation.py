# -*- coding: utf-8 -*-
"""
误差传播实验：角点检测噪声 -> 单应性估计误差 -> 纸面投影偏差(mm)

回答答辩必问的问题："角点检测差 1px，投影内容在纸上偏多少 mm？"

方法（纯数学仿真，不依赖照片）：
  1. 建立真值相机模型：倾斜俯拍 A4，针孔投影（cv2.projectPoints）
  2. 真四角投影到图像 -> 每角加高斯噪声(σ px) -> 用带噪角点重新估计 H
  3. 纸面网格点经"真值H 映到图像、再经噪声H 的逆映回纸面"，
     与真值纸面坐标之差 = 投影偏差(mm)。这正是实机管线里的误差路径：
     检测错 -> H 错 -> 本该投在 p 的内容投到了别处。
  4. 统计 N 次试验合并分布的 mean / p95 / max。

扩展：主动投影标记方案能拿到 K>4 个已知对应点，最小二乘估计 H，
验证误差随 K 的下降（这是"推荐主动标记"的定量论据之一）。

运行: python error_propagation.py
输出: 控制台表格 + error_propagation_results.csv
"""
import csv
import os

import cv2
import numpy as np

# ---------- 真值场景 ----------
# 纸面: XY 平面 Z=0，A4 210x297mm，中心在原点
PW, PH = 210.0, 297.0
mm_corners = np.array(
    [[-PW / 2, -PH / 2], [PW / 2, -PH / 2], [PW / 2, PH / 2], [-PW / 2, PH / 2]],
    dtype=np.float64,
)

# 相机: 位于 (0,-400,600)mm，看向纸心（倾斜俯拍，有真实透视），
# f=3000px，图像 3000x4000，主点在图像中心。
# 视距 ~721mm，纸面像素比例 ~4.2 px/mm，与 demo 照片 photo1 的 4.53 px/mm 同量级。
F = 3000.0
CX, CY = 1500.0, 2000.0
Kmat = np.array([[F, 0, CX], [0, F, CY], [0, 0, 1]], dtype=np.float64)
C = np.array([0.0, -400.0, 600.0])

z_ax = -C
z_ax = z_ax / np.linalg.norm(z_ax)
up = np.array([0.0, 0.0, 1.0])
x_ax = np.cross(up, z_ax)
x_ax = x_ax / np.linalg.norm(x_ax)
y_ax = np.cross(z_ax, x_ax)
R_wc = np.vstack([x_ax, y_ax, z_ax])  # world->camera
rvec, _ = cv2.Rodrigues(R_wc)
tvec = (-R_wc @ C).reshape(3, 1)


def project(pts_mm):
    """纸面 mm 点 (N,2) -> 图像 px (N,2)（真值投影）"""
    pts3 = np.hstack([pts_mm, np.zeros((len(pts_mm), 1))]).reshape(-1, 1, 3)
    img, _ = cv2.projectPoints(pts3.astype(np.float64), rvec, tvec, Kmat, None)
    return img.reshape(-1, 2)


img_corners_true = project(mm_corners)
H_true = cv2.getPerspectiveTransform(
    mm_corners.astype(np.float32), img_corners_true.astype(np.float32)
)

# --- 自检 ---
assert img_corners_true[:, 0].min() > 0 and img_corners_true[:, 0].max() < 3000
assert img_corners_true[:, 1].min() > 0 and img_corners_true[:, 1].max() < 4000
H_inv = cv2.getPerspectiveTransform(
    img_corners_true.astype(np.float32), mm_corners.astype(np.float32)
)
back = cv2.perspectiveTransform(
    img_corners_true.reshape(-1, 1, 2).astype(np.float32), H_inv
).reshape(-1, 2)
assert np.abs(back - mm_corners).max() < 1e-3, "H_true 自检失败"

# 纸面均匀网格，间距 10mm：22 x 30 = 660 个采样点
xs = np.arange(-PW / 2, PW / 2 + 1e-9, 10.0)
ys = np.arange(-PH / 2, PH / 2 + 1e-9, 10.0)
gx, gy = np.meshgrid(xs, ys)
grid_mm = np.stack([gx.ravel(), gy.ravel()], axis=1)
grid_px_true = cv2.perspectiveTransform(
    grid_mm.reshape(-1, 1, 2).astype(np.float32), H_true
).reshape(-1, 2)

# 像素比例参考（纸面对角线 px / 对角线 mm）
diag_px = np.linalg.norm(img_corners_true[0] - img_corners_true[2])
diag_mm = np.hypot(PW, PH)
PX_PER_MM = diag_px / diag_mm


def marker_sets():
    """不同 K 的已知对应点布局（均布、覆盖全纸面）"""
    sets = {4: mm_corners.copy()}
    # K=8: 四角 + 四边中点
    mids = (mm_corners + np.roll(mm_corners, -1, axis=0)) / 2
    sets[8] = np.vstack([mm_corners, mids])
    # K=16: 4x4 均布
    gx4 = np.linspace(-90, 90, 4)
    gy4 = np.linspace(-126, 126, 4)
    a, b = np.meshgrid(gx4, gy4)
    sets[16] = np.stack([a.ravel(), b.ravel()], axis=1)
    # K=32: 4x8 均布
    gx8 = np.linspace(-90, 90, 4)
    gy8 = np.linspace(-129, 129, 8)
    a, b = np.meshgrid(gx8, gy8)
    sets[32] = np.stack([a.ravel(), b.ravel()], axis=1)
    # K=60: 6x10 均布
    gx10 = np.linspace(-90, 90, 6)
    gy10 = np.linspace(-130, 130, 10)
    a, b = np.meshgrid(gx10, gy10)
    sets[60] = np.stack([a.ravel(), b.ravel()], axis=1)
    return sets


MARKERS = marker_sets()


def run_experiment(sigma, pts_mm, trials, rng):
    """加噪 -> 估计 H -> 网格回投误差。返回合并误差数组(mm)"""
    n = len(pts_mm)
    errs = []
    for _ in range(trials):
        px = project(pts_mm) + rng.normal(0.0, sigma, (n, 2))
        # px -> mm 的单应性；K>4 时 method=0 即 DLT 最小二乘
        H_est = cv2.findHomography(
            px.astype(np.float32), pts_mm.astype(np.float32), method=0
        )[0]
        back = cv2.perspectiveTransform(
            grid_px_true.reshape(-1, 1, 2).astype(np.float32), H_est
        ).reshape(-1, 2)
        errs.append(np.linalg.norm(back - grid_mm, axis=1))
    return np.concatenate(errs)


def stats(errs):
    return errs.mean(), np.percentile(errs, 95), errs.max()


def main():
    rng = np.random.default_rng(42)
    trials = 500

    print(f"场景: 相机(0,-400,600)mm 倾斜俯拍 A4, f={F:.0f}px, "
          f"纸面像素比例 ~{PX_PER_MM:.2f} px/mm")
    print(f"纸面网格 {len(grid_mm)} 点, 每组 {trials} 次试验, 合并统计\n")

    results = []  # (kind, K, sigma, trials, mean, p95, max)

    print("== 表1: 4 角点 + 高斯噪声 σ(px) -> 纸面投影偏差(mm) ==")
    print("| σ (px) | mean (mm) | p95 (mm) | max (mm) |")
    print("|---|---|---|---|")
    for sigma in [1.0, 2.0, 4.0, 8.0]:
        errs = run_experiment(sigma, MARKERS[4], trials, rng)
        m, p, mx = stats(errs)
        results.append(("4corners", 4, sigma, trials, m, p, mx))
        print(f"| {sigma:.0f} | {m:.2f} | {p:.2f} | {mx:.2f} |")

    print()
    print("== 表2: K 个对应点(均布) + 噪声 σ=2px -> 纸面偏差(mm) ==")
    print("| K | mean (mm) | p95 (mm) | max (mm) | 相对 K=4 |")
    print("|---|---|---|---|---|")
    base = None
    for k in [4, 8, 16, 32, 60]:
        errs = run_experiment(2.0, MARKERS[k], trials, rng)
        m, p, mx = stats(errs)
        if k == 4:
            base = m
        results.append(("Kpoints", k, 2.0, trials, m, p, mx))
        print(f"| {k} | {m:.2f} | {p:.2f} | {mx:.2f} | "
              f"{(m / base if base else float('nan')):.2f}x |")

    # 3mm 指标反推：对 4 角点方案，p95 达到 3mm 所需的 σ（线性内插）
    sig = np.array([r[2] for r in results if r[0] == "4corners"])
    p95 = np.array([r[5] for r in results if r[0] == "4corners"])
    sigma_3mm = np.interp(3.0, p95, sig)
    print()
    print(f"3mm 指标反推（4 角点, {PX_PER_MM:.1f} px/mm 几何）: "
          f"p95 ≤ 3mm 要求角点精度 σ ≤ {sigma_3mm:.1f} px")
    print(f"换算: 1mm 纸面偏差 ≈ {PX_PER_MM:.1f} px 相机分辨率, "
          f"1080p 投影 3.78 px/mm -> 1mm ≈ 3.78 投影像素")

    out = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "error_propagation_results.csv")
    with open(out, "w", newline="", encoding="utf-8-sig") as fcsv:
        w = csv.writer(fcsv)
        w.writerow(["kind", "K", "sigma_px", "trials", "mean_mm", "p95_mm", "max_mm"])
        for r in results:
            w.writerow([r[0], r[1], r[2], r[3],
                        f"{r[4]:.3f}", f"{r[5]:.3f}", f"{r[6]:.3f}"])
    print(f"\n结果已写入 {out}")


if __name__ == "__main__":
    main()
