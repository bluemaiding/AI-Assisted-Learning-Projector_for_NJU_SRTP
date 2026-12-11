# -*- coding: utf-8 -*-
"""
纸面跟踪 demo（base 模块 1+2，硬件无关层）
  模块2: Canny 检测纸面四边形 + PyrLK 光流跟踪四角（前后向校验）
  模块1: 每帧由四角求单应，warp 出纸面正视图（俯视图窗口）

按键:
  r = 重新检测/锁定纸面
  l = 开始/停止记录 CSV（角点轨迹，供算抖动 sigma）
  q = 退出

运行:
  pip install opencv-contrib-python numpy
  python paper_track_demo.py            # 默认笔记本摄像头
  python paper_track_demo.py 手机IP流    # 如 http://192.168.1.5:8080/video
"""
import sys
import time
import csv
import cv2
import numpy as np

A4_W, A4_H = 620, 877          # 俯视图尺寸(px)，保持 A4 宽高比
WORK_W = 960                   # 处理分辨率（宽度），保持比例
FB_CHECK_PX = 2.0              # 前后向光流校验阈值(px)


def order_corners(pts):
    """返回 [左上, 右上, 右下, 左下]，(4,2) float32"""
    pts = pts.reshape(4, 2).astype(np.float32)
    s = pts.sum(axis=1)
    d = pts[:, 0] - pts[:, 1]          # x-y
    tl = pts[np.argmin(s)]
    br = pts[np.argmax(s)]
    tr = pts[np.argmax(d)]
    bl = pts[np.argmin(d)]
    return np.array([tl, tr, br, bl], dtype=np.float32)


def detect_paper_quad(bgr):
    """Canny+轮廓找最大凸四边形。成功返回 (4,2) 全分辨率坐标，失败 None"""
    h, w = bgr.shape[:2]
    scale = WORK_W / float(max(h, w))
    small = cv2.resize(bgr, (int(w * scale), int(h * scale)))
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (5, 5), 0)
    edges = cv2.Canny(gray, 50, 150)
    edges = cv2.dilate(edges, np.ones((3, 3), np.uint8))
    cnts, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    best, best_area = None, 0.0
    img_area = small.shape[0] * small.shape[1]
    for c in cnts:
        area = cv2.contourArea(c)
        if area < 0.04 * img_area:
            continue
        approx = cv2.approxPolyDP(c, 0.02 * cv2.arcLength(c, True), True)
        if len(approx) == 4 and cv2.isContourConvex(approx) and area > best_area:
            best, best_area = approx, area
    if best is None:
        return None
    return order_corners(best / scale)


def main():
    src = sys.argv[1] if len(sys.argv) > 1 else 0
    cam = cv2.VideoCapture(src)
    if not cam.isOpened():
        print("[错误] 摄像头打不开，检查索引或 IP 流地址")
        return

    quad = None          # 当前四角 (4,2)
    prev_gray = None     # 上一帧灰度图
    logging = False
    csvfile = None
    writer = None
    fps_t = time.time()
    fps_n = 0
    fps_show = 0.0
    miss = 0

    cv2.namedWindow("camera", cv2.WINDOW_NORMAL)
    cv2.namedWindow("paper", cv2.WINDOW_NORMAL)

    print("r=重新检测  l=记录CSV  q=退出")

    while True:
        ok, frame = cam.read()
        if not ok:
            print("[警告] 取帧失败")
            break
        frame = cv2.resize(frame, None, fx=0.75, fy=0.75) if frame.shape[1] > 1280 else frame
        t0 = time.time()
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

        if quad is not None and prev_gray is not None:
            # --- PyrLK 跟踪四角 ---
            p0 = quad.reshape(4, 1, 2)
            p1, st, _ = cv2.calcOpticalFlowPyrLK(
                prev_gray, gray, p0, None,
                winSize=(21, 21), maxLevel=3,
                criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, 0.01))
            # 前后向校验: 反向再跟踪一次，偏差大则该点不可信
            p2, st2, _ = cv2.calcOpticalFlowPyrLK(
                gray, prev_gray, p1, None,
                winSize=(21, 21), maxLevel=3,
                criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, 0.01))
            fb = np.linalg.norm(p0.reshape(4, 2) - p2.reshape(4, 2), axis=1)
            good = (st.ravel() == 1) & (st2.ravel() == 1) & (fb < FB_CHECK_PX)
            if good.sum() >= 3:
                quad = p1.reshape(4, 2)
                # 可信角点不动，不可信的用均值位移补（防个别角飞掉）
                if good.sum() < 4:
                    mean_d = (p1.reshape(4, 2)[good] - p0.reshape(4, 2)[good]).mean(axis=0)
                    quad[~good] = p0.reshape(4, 2)[~good] + mean_d
            else:
                quad = None   # 跟丢，走重新检测

        if quad is None:
            miss += 1
            if miss > 5:                       # 连续丢帧才重新检测，防闪烁
                quad = detect_paper_quad(frame)
                if quad is not None:
                    miss = 0
        else:
            miss = 0

        dt_ms = (time.time() - t0) * 1000

        # --- 显示 ---
        vis = frame.copy()
        if quad is not None:
            pts = quad.astype(int)
            cv2.polylines(vis, [pts.reshape(-1, 1, 2)], True, (0, 255, 0), 2)
            for p in pts:
                cv2.circle(vis, tuple(p), 4, (0, 0, 255), -1)
            # --- 单应: 纸面 -> 俯视图 (getPerspectiveTransform 即 4 点单应) ---
            dst = np.float32([[0, 0], [A4_W, 0], [A4_W, A4_H], [0, A4_H]])
            H = cv2.getPerspectiveTransform(quad, dst)
            paper = cv2.warpPerspective(frame, H, (A4_W, A4_H))
            cv2.imshow("paper", paper)

            if logging and writer is not None:
                writer.writerow([f"{time.time():.3f}"] + [f"{v:.2f}" for v in quad.ravel()]
                                + [f"{dt_ms:.1f}"])
        else:
            cv2.putText(vis, "no paper - press r", (20, 40),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 255), 2)

        # FPS
        fps_n += 1
        if time.time() - fps_t >= 1.0:
            fps_show = fps_n / (time.time() - fps_t)
            fps_t, fps_n = time.time(), 0
        cv2.putText(vis, f"{fps_show:.1f} fps  proc {dt_ms:.1f} ms", (20, vis.shape[0] - 15),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 0), 2)
        cv2.putText(vis, "l=log  r=relock  q=quit" + (" [LOGGING]" if logging else ""),
                    (20, 70),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 1)
        cv2.imshow("camera", vis)

        key = cv2.waitKey(1) & 0xFF
        if key == ord('q'):
            break
        elif key == ord('r'):
            quad = detect_paper_quad(frame)
            print("[i] 重新检测:", "成功" if quad is not None else "失败")
        elif key == ord('l'):
            logging = not logging
            if logging:
                fname = time.strftime("track_%m%d_%H%M%S.csv")
                csvfile = open(fname, "w", newline="", encoding="utf-8")
                writer = csv.writer(csvfile)
                writer.writerow(["t", "tl_x", "tl_y", "tr_x", "tr_y",
                                 "br_x", "br_y", "bl_x", "bl_y", "proc_ms"])
                print(f"[i] 开始记录 -> {fname}（静置时角点方差即抖动 sigma 的来源）")
            else:
                if csvfile:
                    csvfile.close()
                csvfile, writer = None, None
                print("[i] 记录结束")

        prev_gray = gray

    if csvfile:
        csvfile.close()
    cam.release()
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
