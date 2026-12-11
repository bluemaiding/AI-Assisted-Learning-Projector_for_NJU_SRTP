# -*- coding: utf-8 -*-
"""自动真值初始化：亮度分割取纸四角 -> 亚像素精修 -> 写 label_work.json 并渲染。
用法: python auto_init.py            # 处理全部 batch2_*
     python auto_init.py name1 ...   # 只处理指定照片
"""
import sys, os, json
import numpy as np
import cv2
from label_gt import imread_cn, imwrite_cn, find_photo, render, WORK, HERE

PATCH = 61  # 亚像素窗口


def order_quad(pts):
    """按 左上→右上→右下→左下 排序（相对质心的象限法，容忍任意旋转<=45°）。"""
    pts = np.asarray(pts, np.float32)
    c = pts.mean(0)
    ang = np.arctan2(pts[:, 1] - c[1], pts[:, 0] - c[0])
    # 以 -45° 为起点（右上），每 90° 一档：45~-45=TR, -45~-135=BR, ...
    a = (np.degrees(ang) + 135) % 360  # TL→0, TR→90, BR→180, BL→270
    idx = np.argsort(a)
    return pts[idx]


def refine(gray, pts):
    """cornerSubPix 精修，位移超过 40px 视为失败，保留原值并标记。"""
    g = gray.astype(np.float32)
    h, w = g.shape
    out, moved = [], []
    for (x, y) in pts:
        m = PATCH // 2 + 1
        if not (m <= x < w - m and m <= y < h - m):
            out.append([round(float(x), 1), round(float(y), 1)])
            moved.append(-1.0)
            continue
        p = cv2.cornerSubPix(g, np.array([[[x, y]]], np.float32), (11, 11), (-1, -1),
                             (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 40, 0.3))
        nx, ny = float(p[0, 0, 0]), float(p[0, 0, 1])
        d = np.hypot(nx - x, ny - y)
        moved.append(round(d, 1))
        out.append([round(nx, 1) if d <= 40 else x, round(ny, 1) if d <= 40 else y])
    return out, moved


def init_quad(name):
    img = imread_cn(find_photo(name))
    h, w = img.shape[:2]
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    sc = 4
    sw, sh = w // sc, h // sc
    hsv = cv2.cvtColor(cv2.resize(img, (sw, sh), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2HSV)
    S, V = hsv[:, :, 1].astype(np.int16), hsv[:, :, 2].astype(np.int16)
    tS, _ = cv2.threshold(S.astype(np.uint8), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    mask = ((S < tS) & (V > 90)).astype(np.uint8)  # 白纸：饱和度低于桌面的自适应阈值+较亮
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
    n, lab, stats, _ = cv2.connectedComponentsWithStats(mask)
    if n < 2:
        return None, 'no-fg'
    areas = stats[1:, cv2.CC_STAT_AREA]
    k = 1 + int(np.argmax(areas))
    frac = stats[k, cv2.CC_STAT_AREA] / (small_size := sw * sh)
    cnts, _ = cv2.findContours((lab == k).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    rect = cv2.minAreaRect(cnts[0])
    pts = cv2.boxPoints(rect) * float(sc)
    q = order_quad(pts)
    q, moved = refine(gray, q)
    info = {'corners': q, 'note': 'auto hsvS frac=%.2f moved=%s' % (frac, moved)}
    return info, 'frac=%.2f moved=%s' % (frac, moved)


if __name__ == '__main__':
    photos_dir = os.path.join(HERE, 'photos')
    names = sorted(f for f in os.listdir(photos_dir) if f.startswith('batch2_'))
    if len(sys.argv) > 1:
        want = set(sys.argv[1:])
        names = [n for n in names if os.path.splitext(n)[0] in want]
    work = json.load(open(WORK, encoding='utf-8')) if os.path.exists(WORK) else {}
    for k in [k for k in work if k.startswith('batch2_') and not k.endswith('.jpg')]:
        del work[k]  # 清理历史无扩展名 key
    for n in names:
        info, msg = init_quad(n)
        if info is None:
            print(n, 'FAILED', msg)
            continue
        work[n] = info
        print(n, msg)
    json.dump(work, open(WORK, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    for n in names:
        if n in work:
            render(n, work[n]['corners'])
