# -*- coding: utf-8 -*-
"""诊断: 对一张照片, 打印两种阈值下前 10 个轮廓的
面积占比 / 外接矩形 / 四边形近似点数 / 高宽比, 并存掩码图"""
import sys
import os
import cv2
import numpy as np

path = sys.argv[1]
img = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
h0, w0 = img.shape[:2]
scale = 2000 / max(h0, w0)
img = cv2.resize(img, (int(w0 * scale), int(h0 * scale)))
gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
blur = cv2.GaussianBlur(gray, (5, 5), 0)
h_img, w_img = img.shape[:2]
area_img = h_img * w_img
print(f"图像 {w_img}x{h_img}")

blk = max(51, (min(h_img, w_img) // 12) | 1)
masks = {
    "otsu": cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1],
    "adaptive": cv2.adaptiveThreshold(blur, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                      cv2.THRESH_BINARY, blk, -5),
}
base = os.path.splitext(path)[0]
for tag, mask in masks.items():
    print(f"\n===== 掩码: {tag} (blockSize={blk}) =====")
    cv2.imencode(".jpg", mask)[1].tofile(f"{base}_mask_{tag}.jpg")
    kernel = np.ones((15, 15), np.uint8)
    closed = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    cnts, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    print(f"轮廓总数: {len(cnts)}")
    for k, c in enumerate(sorted(cnts, key=cv2.contourArea, reverse=True)[:10]):
        area = cv2.contourArea(c)
        frac = area / area_img
        x, y, w, h = cv2.boundingRect(c)
        peri = cv2.arcLength(c, True)
        quads = []
        for eps_k in (0.01, 0.02, 0.03, 0.05):
            ap = cv2.approxPolyDP(c, eps_k * peri, True)
            quads.append(f"eps{eps_k}:{len(ap)}pt")
        print(f"  #{k}: 面积占比 {frac:.3f}, bbox=({x},{y},{w}x{h}), "
              f"{' '.join(quads)}")
