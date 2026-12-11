# -*- coding: utf-8 -*-
"""AI 辅助真值标注工具 v2：每角渲染 原图+梯度边缘 双面板（各 crop*zoom），带 25px 网格。
用法: python label_gt.py <photo_name>
"""
import sys, os, json
import numpy as np
import cv2

HERE = os.path.dirname(os.path.abspath(__file__))
PHOTOS = [os.path.join(HERE, 'photos'), os.path.join(HERE, '..', 'homography-demo', 'photos')]
OUTDIR = os.path.join(HERE, 'results', 'label')
WORK = os.path.join(HERE, 'label_work.json')


def imread_cn(path):
    return cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)


def imwrite_cn(path, img):
    ext = os.path.splitext(path)[1]
    ok, buf = cv2.imencode(ext, img)
    assert ok, path
    buf.tofile(path)


def find_photo(name):
    for d in PHOTOS:
        p = os.path.join(d, name)
        if os.path.exists(p):
            return p
    raise FileNotFoundError(name)


def draw_grid(big, crop, zoom):
    for t in range(0, crop + 1, 25):
        c = int(t * zoom)
        cv2.line(big, (c, 0), (c, big.shape[0]), (185, 185, 185) if t % 100 else (100, 100, 100), 1)
        cv2.line(big, (0, c), (big.shape[1], c), (185, 185, 185) if t % 100 else (100, 100, 100), 1)


def snap_corner(patch_gray, guess_local, crop, max_dist=260):
    """在 patch 的梯度图上用 HoughLinesP 找离 guess 最近的近垂直/近水平线，求交点。
    返回 (snap点[patch局部坐标], 选中的两条线[(a,b,x0,y0,vx,vy), ...]) 或 (None, [])。"""
    g = patch_gray.astype(np.float32)
    gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)
    mag = np.sqrt(gx * gx + gy * gy)
    mag = np.clip(mag / max(np.percentile(mag, 99), 1e-6) * 255, 0, 255).astype(np.uint8)
    lines = cv2.HoughLinesP(mag, 1, np.pi / 720, threshold=50,
                            minLineLength=90, maxLineGap=6)
    best = {'v': None, 'h': None}
    if lines is not None:
        for l in lines[:, 0]:
            p1, p2 = np.array(l[:2], float), np.array(l[2:], float)
            d = p2 - p1
            ang = np.degrees(np.arctan2(d[1], d[0])) % 180
            cls = 'v' if 60 <= ang <= 120 else ('h' if ang <= 25 or ang >= 155 else None)
            if cls is None:
                continue
            vx, vy = d / (np.hypot(*d) + 1e-6)
            x0, y0 = p1
            dist = abs((guess_local[0] - x0) * vy - (guess_local[1] - y0) * vx)
            if dist < max_dist and (best[cls] is None or dist < best[cls][0]):
                best[cls] = (dist, (vx, vy, x0, y0), (p1, p2))
    if best['v'] is None or best['h'] is None:
        return None, []
    (_, (v1x, v1y, v1x0, v1y0), s1) = best['v']
    (_, (v2x, v2y, v2x0, v2y0), s2) = best['h']
    # 交点：p = a + t*u = b + s*w
    A = np.array([[v1x, -v2x], [v1y, -v2y]])
    if abs(np.linalg.det(A)) < 1e-6:
        return None, []
    t = np.linalg.solve(A, [v2x0 - v1x0, v2y0 - v1y0])
    pt = np.array([v1x0, v1y0]) + t * np.array([v1x, v1y])
    return pt, [s1, s2]


def corner_tile(img, x, y, nm, crop=400, zoom=2.5):
    h, w = img.shape[:2]
    x0, y0 = int(round(x - crop / 2)), int(round(y - crop / 2))
    xs0, ys0 = max(0, x0), max(0, y0)
    xs1, ys1 = min(w, x0 + crop), min(h, y0 + crop)
    sub = img[ys0:ys1, xs0:xs1].copy()
    pad = np.zeros((crop, crop, 3), np.uint8)
    pad[ys0 - y0:ys0 - y0 + sub.shape[0], xs0 - x0:xs0 - x0 + sub.shape[1]] = sub
    gpatch = cv2.cvtColor(pad, cv2.COLOR_BGR2GRAY)
    gx = cv2.Sobel(gpatch.astype(np.float32), cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gpatch.astype(np.float32), cv2.CV_32F, 0, 1, ksize=3)
    mag = np.sqrt(gx * gx + gy * gy)
    mag = np.clip(mag / max(np.percentile(mag, 99), 1e-6) * 255, 0, 255).astype(np.uint8)
    mag3 = cv2.cvtColor(mag, cv2.COLOR_GRAY2BGR)
    guess_local = (x - x0, y - y0)
    snap, segs = snap_corner(gpatch, guess_local, crop)
    z = int(crop * zoom)
    big = np.hstack([cv2.resize(pad, (z, z), interpolation=cv2.INTER_NEAREST),
                     cv2.resize(mag3, (z, z), interpolation=cv2.INTER_NEAREST)])
    draw_grid(big, crop, zoom)
    gi = (int(round(guess_local[0] * zoom)), int(round(guess_local[1] * zoom)))
    for off in (0, z):
        cv2.drawMarker(big, (gi[0] + off, gi[1]), (0, 0, 255), cv2.MARKER_CROSS, 40, 2)
        for (p1, p2) in segs:
            a = (int((p1[0] - x0) * zoom) + off, int((p1[1] - y0) * zoom))
            b = (int((p2[0] - x0) * zoom) + off, int((p2[1] - y0) * zoom))
            cv2.line(big, a, b, (0, 255, 0), 2)
        if snap is not None:
            sp = (int(round(snap[0] * zoom)) + off, int(round(snap[1] * zoom)))
            cv2.drawMarker(big, sp, (0, 255, 0), cv2.MARKER_TILTED_CROSS, 36, 2)
    tag = 'snap=%s' % (('(%.0f,%.0f)' % (x0 + snap[0], y0 + snap[1])) if snap is not None else 'FAIL')
    cv2.putText(big, '%s crop@(%d,%d) %s' % (nm, x0, y0, tag),
                (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 255), 2)
    return big


def render(name, corners):
    img = imread_cn(find_photo(name))
    h, w = img.shape[:2]
    os.makedirs(OUTDIR, exist_ok=True)
    stem = os.path.splitext(name)[0]
    sc = 1100.0 / max(h, w)
    vis = cv2.resize(img, None, fx=sc, fy=sc, interpolation=cv2.INTER_AREA)
    q = (np.array(corners) * sc).astype(int)
    cv2.polylines(vis, [q.reshape(-1, 1, 2)], True, (0, 255, 255), 2)
    for (x, y), nm in zip(q, ['1-TL', '2-TR', '3-BR', '4-BL']):
        cv2.drawMarker(vis, (x, y), (0, 0, 255), cv2.MARKER_CROSS, 24, 2)
        cv2.putText(vis, nm, (x + 10, y - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2)
    imwrite_cn(os.path.join(OUTDIR, stem + '_full.jpg'), vis)
    tiles = [corner_tile(img, x, y, nm) for (x, y), nm in
             zip(corners, ['TL', 'TR', 'BR', 'BL'])]
    imwrite_cn(os.path.join(OUTDIR, stem + '_crops.jpg'),
               np.vstack([np.hstack(tiles[:2]), np.hstack(tiles[2:])]))
    print('written:', stem + '_full.jpg,', stem + '_crops.jpg')


if __name__ == '__main__':
    name = sys.argv[1]
    work = json.load(open(WORK, encoding='utf-8')) if os.path.exists(WORK) else {}
    render(name, work[name]['corners'])
