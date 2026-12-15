#!/usr/bin/env python3
"""列出串口，并挑出最可能是 ESP32-S3 开发板的那个。

用法：
    python port.py list     # 打印所有串口
    python port.py pick     # 只打印一个端口名（供 bat 使用），找不到则退出码 1
    python port.py pick v   # 同上，但把候选打屏再选中

判据（按优先级）：
    1. 描述里含 CH340 / CH343 / CH910 / CP210 / Silicon Labs / USB-SERIAL / USB 串行
    2. 有 VID 的任何端口
尽量不猜：只有一个候选才自动用，多个候选时打印出来让人工选。
"""
import sys

try:
    from serial.tools import list_ports
except ImportError:
    print("缺少 pyserial：pip install pyserial", file=sys.stderr)
    sys.exit(2)

KEYS = ("CH340", "CH343", "CH910", "CP210", "SILICON LABS", "USB-SERIAL",
        "USB SERIAL", "USB 串行", "ESP32")


def ports():
    return sorted(list_ports.comports(), key=lambda p: p.device)


def is_candidate(p):
    d = (p.description or "").upper()
    return any(k in d for k in KEYS)


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "list"
    ps = ports()

    if mode == "list":
        if not ps:
            print("没有发现任何串口。检查：数据线是不是纯充电线 / 驱动 / 换一个 Type-C 口")
            return 1
        for p in ps:
            vid = f"{p.vid:04X}:{p.pid:04X}" if p.vid else "-"
            star = " <= 可能是开发板" if is_candidate(p) else ""
            print(f"  {p.device:<8} {vid:<10} {p.description}{star}")
        return 0

    if mode == "pick":
        cands = [p for p in ps if is_candidate(p)]
        if len(cands) == 1:
            print(cands[0].device)
            return 0
        if not ps:
            print("没有串口", file=sys.stderr)
            return 1
        if not cands and len(ps) == 1:
            print(ps[0].device)
            return 0
        for p in ps:
            mark = "*" if p in cands else " "
            print(f"{mark} {p.device}  {p.description}", file=sys.stderr)
        print(f"候选 {len(cands)} 个，需要人工指定", file=sys.stderr)
        return 1

    print(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(main())
