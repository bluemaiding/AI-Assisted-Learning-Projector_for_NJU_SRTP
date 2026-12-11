# -*- coding: utf-8 -*-
"""复刻 text_refine 流程但跳过四边形检查，把四条拟合线与交点画出来。"""
import os, glob
import numpy as np
import cv2
import paper_test as P

P.TR_MIN_STRENGTH = 2.0
out = r'results\dbg_quad2'
os.makedirs(out, exist_ok=True)

for name in ['batch2_01_math_white', 'batch2_02_math_rot', 'batch2_03_digital_hw',
             'batch2_13_book_open', 'batch2_08_math_bright']:
    fs = glob.glob(r'photos\%s.jpg' % name)
    img = cv2.imread(fs[0])
    h, w = img.shape[:2]
    sc = P.VIEW_LONG / float(max(h, w)) if hasattr(P, 'VIEW_LONG') else 2000.0 / max(h, w)
    small = cv2.resize(img, (int(w * sc), int(h * sc)), interpolation=cv2.INTER_AREA)
    g = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), (3, 3), 0)
    blk, ink = P.tr_text_block(g)
    if blk is None:
        print(name, ': 无文字块'); continue
    blk = blk / sc
    gf = cv2.GaussianBlur(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (3, 3), 0)
    c, lines, ss = blk.mean(axis=0), [], []
    del P.TR_SIDES[:]
    for i in range(4):
        a, b = blk[i], blk[(i + 1) % 4]
        d = (b - a) / np.linalg.norm(b - a)
        n = np.array([-d[1], d[0]])
        if np.dot((a + b) / 2 - c, n) < 0:
            n = -n
        dmax = int(0.80 * np.linalg.norm(blk[(i + 3) % 4] - blk[i])) + 24
        r = P.tr_edge_line(gf, a, b, n, dmax, ink=ink, sc=sc)
        if r is None:
            lines.append(None); ss.append(None); continue
        lines.append(r[0]); ss.append((r[2], r[1]))
    vis = img.copy()
    th = max(3, round(max(h, w) / 900))
    for i, L in enumerate(lines):
        if L is None:
            print('  边%d: 未拟合  强度=%s' % (i, ss[i])); continue
        vx, vy, x0, y0 = L
        p1 = np.array([x0, y0]) + np.array([vx, vy]) * -4000
        p2 = np.array([x0, y0]) + np.array([vx, vy]) * 4000
        col = [(0, 0, 255), (0, 255, 0), (255, 0, 0), (0, 255, 255)][i]
        cv2.line(vis, tuple(np.round(p1).astype(int)), tuple(np.round(p2).astype(int)), col, th)
        print('  边%d: 强度=%s 内点=%s' % (i, ss[i][0] if ss[i] else '-', ss[i][1] if ss[i] else '-'))
    if all(L is not None for L in lines):
        Q = np.array([P.tr_isect(lines[i - 1], lines[i]) for i in range(4)], float)
        print('  交点有限:', np.all(np.isfinite(Q)))
        if np.all(np.isfinite(Q)):
            e = np.array([np.linalg.norm(Q[(i + 1) % 4] - Q[i]) for i in range(4)])
            asp = max(e[0] + e[2], e[1] + e[3]) / max(min(e[0] + e[2], e[1] + e[3]), 1e-6)
            print('  边长=%s 长宽比=%.2f 凸=%s' % ([int(x) for x in e], asp,
                  cv2.isContourConvex(Q.astype(np.int32).reshape(-1, 1, 2))))
            Q = np.round(Q).astype(int)
            cv2.polylines(vis, [Q.reshape(-1, 1, 2)], True, (255, 255, 255), th)
    s2 = 900.0 / max(h, w)
    cv2.imwrite(os.path.join(out, name + '.jpg'), cv2.resize(vis, None, fx=s2, fy=s2))
    print(name, 'TR_SIDES=', P.TR_SIDES)
