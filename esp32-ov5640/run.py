#!/usr/bin/env python3
"""OV5640 工程的电脑端流程入口。

三个子命令，供同目录的 0-查串口 / 1-烧录 / 2-看串口 三个 .cmd 调用：
    ports    列出串口并给出判读
    flash    选口 -> 编译 -> 烧录（--dry 只打印将要执行的命令）
    monitor  打开串口监视，端口断开可自动重连

为什么不用批处理写逻辑：cmd.exe 在 chcp 65001 下读 UTF-8 批处理文件时，
会在内部读块边界处把含中文的长行截断，导致半行被当成命令执行。
批处理只留 ASCII 的调用壳，中文与流程都在这里。
"""
import os
import shutil
import subprocess
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace") if hasattr(sys.stdout, "reconfigure") else None

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable
ENV = "esp32s3_n16r8"


# --------------------------------------------------------------------------
# 串口
# --------------------------------------------------------------------------
def _serial_ports():
    try:
        from serial.tools import list_ports
    except ImportError:
        print("缺少 pyserial：pip install pyserial")
        sys.exit(2)
    return sorted(list_ports.comports(), key=lambda p: p.device)


KEYS = ("CH340", "CH343", "CH910", "CP210", "SILICON LABS", "USB-SERIAL",
        "USB SERIAL", "USB 串行", "ESP32")


def _is_candidate(p):
    d = (p.description or "").upper()
    return any(k in d for k in KEYS)


def _vidpid(p):
    return f"{p.vid:04X}:{p.pid:04X}" if p.vid else "-"


def _hint(p):
    if p.vid == 0x303A:
        return "原生 USB（USB-Serial-JTAG）"
    if p.vid == 0x1A86:
        return "CH340 桥接"
    if p.vid == 0x10C4:
        return "CP210x 桥接"
    return ""


def cmd_ports(_args):
    ps = _serial_ports()
    if not ps:
        print("一个串口都没有。按顺序查：")
        print("  1. 这根线是不是纯充电线")
        print("  2. 换板子另一个 Type-C 口")
        print("  3. 设备管理器里有没有带感叹号的未知设备（驱动没装）")
        return 1
    print(f"{'端口':<8}{'VID:PID':<12}{'类型':<22}描述")
    for p in ps:
        print(f"{p.device:<8}{_vidpid(p):<12}{_hint(p):<22}{p.description}")
    print()
    print("两个口都能用：本版固件同时往原生 USB 和 UART0 输出日志。")
    return 0


def pick_port(interactive=True):
    ps = _serial_ports()
    cands = [p for p in ps if _is_candidate(p)]
    if len(cands) == 1:
        return cands[0].device
    if len(ps) == 1:
        return ps[0].device
    if not ps:
        return None
    for p in ps:
        mark = "*" if p in cands else " "
        print(f" {mark} {p.device:<8}{_vidpid(p):<12}{p.description}")
    if not interactive:
        return None
    print()
    while True:
        s = input("输入要用的 COM 号（直接回车=重新扫描，输入 q=退出）: ").strip()
        if s.lower() == "q":
            return None
        if not s:
            ps = _serial_ports()
            if len(ps) == 1:
                return ps[0].device
            for p in ps:
                print(f"   {p.device:<8}{p.description}")
            continue
        if not s.upper().startswith("COM"):
            s = "COM" + s
        if any(p.device.upper() == s.upper() for p in ps):
            return s.upper()
        print(f"  {s} 不在当前列表里，再来一次")


# --------------------------------------------------------------------------
# 子进程
# --------------------------------------------------------------------------
def _pio():
    exe = shutil.which("pio") or shutil.which("platformio")
    if exe:
        return exe
    guess = os.path.join(os.path.dirname(PY), "Scripts", "platformio.exe")
    if os.path.exists(guess):
        return guess
    print("找不到 pio（PlatformIO）。检查 Python 的 Scripts 目录是否在 PATH。")
    sys.exit(2)


def run(cmd, dry=False):
    print("$ " + " ".join(cmd))
    if dry:
        return 0
    return subprocess.call(cmd, cwd=HERE)


# --------------------------------------------------------------------------
# flash
# --------------------------------------------------------------------------
def cmd_flash(args):
    dry = "--dry" in args
    print("=" * 60)
    print(" 1/3 选串口")
    print("=" * 60)
    cmd_ports([])
    print()
    port = pick_port()
    if not port:
        print("没有可用串口，退出。")
        return 1
    print(f"选定: {port}")

    print()
    print("=" * 60)
    print(" 2/3 编译")
    print("=" * 60)
    if run([_pio(), "run", "-e", ENV], dry) != 0:
        print()
        print("[失败] 编译没过，没有进入烧录。上面是编译器的原始输出。")
        return 1

    print()
    print("=" * 60)
    print(" 3/3 烧录")
    print("=" * 60)
    if run([_pio(), "run", "-e", ENV, "-t", "upload", "--upload-port", port], dry) != 0:
        print()
        print("[失败] 烧录没成功。依次试：")
        print("  1. 按住 BOOT 不放，点一下 RST，松开 BOOT，然后重跑")
        print("  2. 换另一个 Type-C 口")
        print("  3. 关掉占用该串口的窗口")
        return 1

    print()
    print("=" * 60)
    print(" 完成。判定标准只有一条：上面出现过 SUCCESS。")
    print(" 接下来可以关掉本窗口，不影响板子里已写入的程序。")
    print(" 想看日志：双击 2-看串口.cmd")
    print("=" * 60)
    return 0


# --------------------------------------------------------------------------
# monitor
# --------------------------------------------------------------------------
def cmd_monitor(args):
    port = pick_port()
    if not port:
        print("没有可用串口，退出。")
        return 1
    print(f"监视 {port} @115200。Ctrl+C 退出。")
    print("如果板子复位导致端口暂时消失，会自动重连（最多 10 次）。")
    print("-" * 60)
    for attempt in range(10):
        rc = run([_pio(), "device", "monitor", "--port", port, "--baud", "115200"])
        if rc == 0:
            return 0
        if attempt == 0:
            print()
            print("[端口断开] 常见原因：原生 USB 口在芯片复位时重新枚举。")
        print(f"2 秒后重连（第 {attempt + 2} 次）…")
        import time
        time.sleep(2)
    print("多次重连失败，可能是线松了或板子没上电。")
    return 1


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 0
    sub, args = sys.argv[1], sys.argv[2:]
    table = {"ports": cmd_ports, "flash": cmd_flash, "monitor": cmd_monitor}
    if sub not in table:
        print(f"未知子命令 {sub}")
        return 2
    try:
        return table[sub](args)
    except KeyboardInterrupt:
        print("\n已中断。")
        return 130


if __name__ == "__main__":
    sys.exit(main())
