# -*- coding: utf-8 -*-
"""逐边诊断：四条边各自的 (强度, 内点数)、哪条边返回 None。"""
import sys, glob
import numpy as np
import cv2

import paper_test as P

for name in sys.argv[1:]:
    fs = glob.glob(r'photos\%s.jpg' % name) or glob.glob(r'..\homography-demo\photos\%s.jpg' % name)
    img = cv2.imread(fs[0])
    del P.TR_SIDES[:]
    q = P.DETECTORS['text_refine'][0](img)
    print('%s -> %s' % (name, 'OK' if q is not None else 'None'))
    print('  TR_SIDES 上 右 下 左 =', P.TR_SIDES)
