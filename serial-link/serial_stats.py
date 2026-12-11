# -*- coding: utf-8 -*-
"""
串口链路统计 —— ESP32-S3 模拟发射器 (demo_1) 的接收端
====================================================
测三个数（V3a 之前唯一能拿到的链路实测数字）：
  1. 丢包率   : 实际收到行数 / 应收行数（按发送端 100 Hz 估算）
  2. 时间戳抖动: 发送端 micros() 间隔的均值/最小/最大/标准差
  3. 到达抖动 : 接收端 perf_counter 间隔的均值/最小/最大/标准差
     —— 两者之差即"传输+缓冲"引入的抖动

用法:
  python serial_stats.py --port COM5              # 电脑 + ESP32 直连
  python serial_stats.py --port /dev/ttyUSB0      # X5 上
  python serial_stats.py --port COM5 --duration 30

按 Ctrl+C 结束并输出总报告。
协议: t_us,x,y,type,conf\\n  (见 demo_1/src/main.cpp 文件头)
"""
import argparse
import time

import serial

SEND_HZ = 100  # 与 demo_1/src/main.cpp 的 SEND_INTERVAL_US 保持一致


def parse_line(raw: bytes):
    """解析一行协议数据, 返回 (t_us, x, y, type, conf) 或 None"""
    try:
        s = raw.decode("ascii").strip()
        if not s:
            return None
        parts = s.split(",")
        if len(parts) != 5:
            return None
        t_us, x, y, typ, conf = parts
        return (int(t_us), int(x), int(y), int(typ), int(conf))
    except (ValueError, UnicodeDecodeError):
        return None


def fmt_us(us: float) -> str:
    return f"{us:.0f} us ({us/1000:.2f} ms)"


def main():
    ap = argparse.ArgumentParser(description="ESP32->主机 串口链路统计")
    ap.add_argument("--port", required=True, help="串口号, 如 COM5 或 /dev/ttyUSB0")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--duration", type=float, default=0,
                    help="统计时长(秒), 0=一直统计直到 Ctrl+C")
    args = ap.parse_args()

    ser = serial.Serial(args.port, args.baud, timeout=1.0)
    print(f"已打开 {args.port} @ {args.baud}, 开始统计 (Ctrl+C 结束)")
    print(f"发送端标称 {SEND_HZ} Hz, 每行应相隔 {1e6//SEND_HZ} us\n")

    n_recv = 0            # 成功解析的行数
    n_parse_err = 0       # 格式错误的行数
    n_bytes = 0
    ts_first = ts_last = None   # 发送端时间戳 (us)
    ts_prev = None              # 上一行的发送端时间戳
    arr_prev = None             # 上一行的到达时刻 (perf_counter, 秒)
    send_gaps, arr_gaps = [], []  # 间隔样本
    t_start = time.perf_counter()
    t_last_report = t_start

    try:
        while True:
            elapsed = time.perf_counter() - t_start
            if args.duration > 0 and elapsed >= args.duration:
                break
            raw = ser.readline()
            if not raw:
                continue
            n_bytes += len(raw)
            now = time.perf_counter()
            evt = parse_line(raw)
            if evt is None:
                n_parse_err += 1
                continue
            t_us = evt[0]
            n_recv += 1
            if ts_first is None:
                ts_first = t_us
                arr_first = now
            ts_last = t_us
            if ts_prev is not None:
                send_gaps.append(t_us - ts_prev)
            if arr_prev is not None:
                arr_gaps.append((now - arr_prev) * 1e6)  # us
            ts_prev, arr_prev = t_us, now

            # 每 5 秒打一次实时摘要
            if now - t_last_report >= 5.0:
                t_last_report = now
                exp = int((ts_last - ts_first) / 1e6 * SEND_HZ) + 1
                loss = 1 - n_recv / exp if exp > 0 else 0.0
                print(f"[{elapsed:6.1f}s] 收到 {n_recv} 行, 估算丢包 {loss*100:.2f}%, "
                      f"解析错误 {n_parse_err}")

    except KeyboardInterrupt:
        print("\n手动结束")

    # ================= 总报告 =================
    elapsed = time.perf_counter() - t_start
    print("\n" + "=" * 60)
    print(f"串口链路统计报告  ({args.port} @ {args.baud})")
    print(f"时长 {elapsed:.1f} s, 共 {n_bytes} 字节, 收到 {n_recv} 行, "
          f"解析错误 {n_parse_err} 行")

    if len(send_gaps) < 10:
        print("样本太少 (<10 行), 结果无意义, 请延长统计时间")
        ser.close()
        return

    if ts_last > ts_first:
        expected = int((ts_last - ts_first) / 1e6 * SEND_HZ) + 1
        loss = 1 - n_recv / expected
        print(f"\n[1] 丢包率: {loss*100:.3f} %  (应收 {expected}, 实收 {n_recv})")

    def stat(name, xs):
        n = len(xs)
        mean = sum(xs) / n
        var = sum((v - mean) ** 2 for v in xs) / n
        print(f"  {name}: 均值 {fmt_us(mean)} | min {fmt_us(min(xs))} | "
              f"max {fmt_us(max(xs))} | 标准差 {fmt_us(var ** 0.5)}")

    print("\n[2] 发送端时间戳间隔 (发送节拍质量, 理想 10000 us):")
    stat("间隔", send_gaps)
    print("\n[3] 接收端到达间隔 (传输+缓冲质量, 应接近上行):")
    stat("间隔", arr_gaps)

    # 吞吐: 115200 bps 8N1 理论上限 11520 字节/s
    print(f"\n[4] 平均吞吐: {n_bytes/elapsed:.0f} 字节/s "
          f"(115200bps 8N1 理论上限 11520 字节/s)")
    print("=" * 60)
    ser.close()


if __name__ == "__main__":
    main()
