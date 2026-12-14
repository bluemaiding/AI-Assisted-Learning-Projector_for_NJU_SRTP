# -*- coding: utf-8 -*-
"""USB 摄像头抓图工具（Windows / DirectShow）

用法：
  python capture_cam.py --shot                       抓 1 张
  python capture_cam.py --shot --n 5 --interval 1.0  间隔 1s 连抓 5 张
  python capture_cam.py --video 5                    录 5 秒视频（mp4）
  python capture_cam.py                              交互模式：预览窗口，空格/回车存一张，q 退出

常用参数：
  --index 2       摄像头索引，顺序按 DirectShow 枚举，拔插会变
                  本机实测指纹：1 = 笔记本内置 HP 5MP（只吃 YUY2，上限 2560x1920）
                               2 = 外接 UC60（吃 MJPEG，原生 2592x1944）← 项目用这台
                  0 是 Poly Camera Pro 虚拟摄像头（占位图，别用）
                  换设备后先跑 --probe --dump <目录>，每个索引存一张图肉眼确认
  --out photos    输出目录
  --prefix new_photo   文件名前缀，最终名 前缀+编号+.jpg
  --w 1920 --h 1080    请求分辨率（改完用 --info 看实际生效值）
  --info          只打印实际分辨率/帧率后退出
"""
import argparse
import os
import time

import cv2


def open_cam(index, w, h, mjpg=True, fps=None):
    cap = cv2.VideoCapture(index, cv2.CAP_DSHOW)
    if not cap.isOpened():
        raise SystemExit(f"打不开摄像头 index={index}，确认没被其他程序（腾讯会议/微信/相机App）占用")
    # 顺序很重要：先定分辨率再设 MJPG。反过来设，UC60 会退回 YUY2，
    # 1080p 掉到 3.5fps、720p 掉到 7fps（实测），等于不可用。
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, w)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, h)
    if mjpg:
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    if fps:
        cap.set(cv2.CAP_PROP_FPS, fps)
    # 前几帧自动曝光还没收敛，丢掉
    for _ in range(10):
        cap.read()
    return cap


def kb_key():
    """非阻塞读键，不依赖 OpenCV 窗口（headless 版 cv2 没有 waitKey）。"""
    try:
        import msvcrt
    except ImportError:
        return -1
    if msvcrt.kbhit():
        ch = msvcrt.getwch()
        return ord(ch) if ch else -1
    return -1


def record(cap, seconds, out_dir, prefix):
    """录 seconds 秒。先测真实帧率再开写，避免视频快放/慢放。"""
    import tempfile
    import shutil

    os.makedirs(out_dir, exist_ok=True)
    n = 1
    while os.path.exists(os.path.join(out_dir, f"{prefix}{n}.mp4")):
        n += 1

    # 测速：抓 15 帧看实际到达速率
    frames = []
    t0 = time.perf_counter()
    while len(frames) < 15:
        ret, f = cap.read()
        if not ret:
            break
        frames.append(f)
    dt = time.perf_counter() - t0
    rate = len(frames) / dt if dt > 0 else 25.0
    print(f"实测入帧 {rate:.1f} fps，录制 {seconds}s")

    tmp = os.path.join(tempfile.gettempdir(), f"camrec_{os.getpid()}.mp4")
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(tmp, fourcc, rate, (frames[0].shape[1], frames[0].shape[0]))
    if not writer.isOpened():
        tmp = os.path.join(tempfile.gettempdir(), f"camrec_{os.getpid()}.avi")
        writer = cv2.VideoWriter(tmp, cv2.VideoWriter_fourcc(*"MJPG"), rate,
                                 (frames[0].shape[1], frames[0].shape[0]))
    if not writer.isOpened():
        raise SystemExit("VideoWriter 打不开，检查 OpenCV 编码器")

    written = 0
    try:
        for f in frames:
            writer.write(f)
            written += 1
        t_end = time.perf_counter() + seconds
        while time.perf_counter() < t_end:
            ret, f = cap.read()
            if not ret:
                break
            writer.write(f)
            written += 1
            if kb_key() in (27, ord("q")):
                break
    finally:
        # 中途异常/ Ctrl+C 也要把已录部分落盘，否则整个文件白录
        writer.release()
        if written == 0:
            return None
        final = os.path.join(out_dir, f"{prefix}{n}" + os.path.splitext(tmp)[1])
        shutil.move(tmp, final)
        size = os.path.getsize(final) / 1024 / 1024
        print(f"  saved {final}  {written} 帧 @ {rate:.1f}fps  {size:.1f}MB")
    return final


def next_index(out_dir, prefix):
    os.makedirs(out_dir, exist_ok=True)
    n = 1
    while os.path.exists(os.path.join(out_dir, f"{prefix}{n}.jpg")):
        n += 1
    return n


def save(frame, out_dir, prefix, n):
    path = os.path.join(out_dir, f"{prefix}{n}.jpg")
    # 用 imencode 写，避开中文路径问题
    ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 95])
    if not ok:
        raise RuntimeError("JPEG 编码失败")
    buf.tofile(path)
    print(f"  saved {path}  {frame.shape[1]}x{frame.shape[0]}")
    return path


def probe(max_index=6, dump_dir=None):
    """拔插后索引可能变，先跑这个确认哪个索引是真摄像头。

    给 dump_dir 时每个可用索引存一张 still，肉眼确认到底是哪台。
    """
    if dump_dir:
        os.makedirs(dump_dir, exist_ok=True)
    for idx in range(max_index):
        cap = cv2.VideoCapture(idx, cv2.CAP_DSHOW)
        if not cap.isOpened():
            cap.release()
            continue
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 2560)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 1920)
        ret, frame = False, None
        for _ in range(8):
            ret, frame = cap.read()
        aw, ah = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        mean = "" if not ret else f" 亮度均值={frame.mean():.0f}"
        # 用 MJPG 支持与否粗判内置/外接：内置 HP 只吃 YUY2
        fcc = int(cap.get(cv2.CAP_PROP_FOURCC))
        tag = ""
        if fcc > 0 and fcc.to_bytes(4, "little") == b"MJPG":
            tag = "  ← 支持 MJPEG，通常是外接 UVC 模块"
        print(f"index={idx} 可用 {aw}x{ah}{mean}{tag}")
        if dump_dir and ret:
            save(frame, dump_dir, f"idx{idx}_", 1)
        cap.release()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--index", type=int, default=2)
    ap.add_argument("--w", type=int, default=2560)
    ap.add_argument("--h", type=int, default=1920)
    ap.add_argument("--out", default=None, help="默认 <项目根>/待测图片")
    ap.add_argument("--prefix", default="cam_")
    ap.add_argument("--shot", action="store_true", help="不开预览，直接抓图")
    ap.add_argument("--n", type=int, default=1)
    ap.add_argument("--interval", type=float, default=0.0, help="连拍间隔秒")
    ap.add_argument("--info", action="store_true")
    ap.add_argument("--probe", action="store_true", help="列出可用摄像头索引")
    ap.add_argument("--dump", default=None, help="配合 --probe：每个索引存一张图到该目录")
    ap.add_argument("--video", type=float, nargs="?", const=20.0, default=0.0,
                    help="录像秒数；只写 --video 不带数字即 20 秒")
    ap.add_argument("--fps", type=int, default=0, help="请求帧率，0=摄像头默认")
    args = ap.parse_args()

    if args.probe:
        probe(dump_dir=args.dump)
        return

    if args.out is None:  # 相对脚本定位，双击 cmd 时 cwd 不可靠
        args.out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "待测图片")

    cap = open_cam(args.index, args.w, args.h, fps=args.fps or None)
    aw = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    ah = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    fps = cap.get(cv2.CAP_PROP_FPS)
    fourcc = int(cap.get(cv2.CAP_PROP_FOURCC))
    cc = "?" if fourcc < 0 else fourcc.to_bytes(4, "little").decode(errors="ignore")
    print(f"index={args.index} 实际 {aw}x{ah} @ {fps:.1f}fps  fourcc={cc}")

    if args.info:
        cap.release()
        return

    if args.video > 0:
        record(cap, args.video, args.out, "vid_")
        cap.release()
        return

    if args.shot:
        n = next_index(args.out, args.prefix)
        for i in range(args.n):
            for _ in range(5):  # 每次抓前刷几帧，保证曝光跟上
                ret, frame = cap.read()
            if not ret:
                print("  读帧失败")
                break
            save(frame, args.out, args.prefix, n + i)
            if args.interval > 0 and i < args.n - 1:
                time.sleep(args.interval)
        cap.release()
        return

    # 交互模式：需要带 GUI 的 OpenCV，先探一下
    try:
        cv2.namedWindow("_probe_", cv2.WINDOW_NORMAL)
        cv2.destroyWindow("_probe_")
    except cv2.error:
        cap.release()
        raise SystemExit(
            "当前 cv2 是 headless 构建，开不了预览窗口。\n"
            "  抓图用：python paper-vision\\capture_cam.py --shot\n"
            "  录像用：python paper-vision\\capture_cam.py --video 5 --w 1280 --h 720\n"
            "  确实要预览窗口，先装带 GUI 的版本：python -m pip install --force-reinstall opencv-python"
        )

    print("空格/回车=存图   q/ESC=退出")
    n = next_index(args.out, args.prefix)
    win = "capture - SPACE save, q quit"
    cv2.namedWindow(win, cv2.WINDOW_NORMAL)
    cv2.resizeWindow(win, 960, 540)
    while True:
        ret, frame = cap.read()
        if not ret:
            break
        cv2.imshow(win, frame)
        key = cv2.waitKey(1) & 0xFF
        if key in (27, ord("q")):
            break
        if key in (13, 32):
            save(frame, args.out, args.prefix, n)
            n += 1
            cv2.imshow(win, frame)  # 存完立刻重绘，避免窗口卡住
            cv2.waitKey(120)
    cap.release()
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
