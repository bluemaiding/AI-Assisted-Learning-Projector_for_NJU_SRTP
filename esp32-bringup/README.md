# ESP32-S3 无外设测试工程

目标：只用 N16R8 开发板、USB 数据线和电脑，验证板级配置、串口双向通信与**模拟**触控事件。
不驱动传感器、电机、投影或 GPIO；不包含自动烧录。

## 先看哪里

1. 原理与协议：`D:\知识库\03 项目\詹洪陈大创\xxy\memory\ESP32S3-01-原理与接口.md`
2. 分关操作：`D:\知识库\03 项目\詹洪陈大创\xxy\memory\ESP32S3-02-上板与操作.md`
3. 验证记录及待办：`D:\知识库\03 项目\詹洪陈大创\xxy\memory\ESP32S3-03-验证记录.md`

## 快速入口

双击 `D:\知识库\03 项目\詹洪陈大创\xxy\esp32-bringup\启动测试窗口.cmd`。

**尚未烧录新固件时，旧 demo_1 不支持新协议，窗口查询超时属于预期；不是据此判定板子坏了。**
先接开发板上标为 COM 的接口，识别 Windows 的 COM 编号，再确认是否允许覆盖现有固件。

PowerShell：

```powershell
$root = 'D:\知识库\03 项目\詹洪陈大创\xxy\esp32-bringup'
python "$root\tool.py" ports                 # 仅列端口
python "$root\tool.py" gui                   # 实际串口模式，不自动连接
python "$root\tool.py" gui --offline-demo    # 离线软件演示，不是板上测试
python "$root\verify.py"                     # 桌面测试＋编译，不烧录
```

## 代码结构

工程根目录：`D:\知识库\03 项目\詹洪陈大创\xxy\esp32-bringup`

| 文件/目录（相对工程根目录） | 职责 |
|---|---|
| `platformio.ini` | 固定本机平台版本；显式 N16R8 / UART0 配置 |
| `include/core.h` | 纯 C++ 定时调度、两种模拟事件生成、限长事件编码 |
| `src/board_check.cpp` | 芯片/容量信息、256 KiB PSRAM 分配读写测试 |
| `src/main.cpp` | 命令接收、响应优先、非阻塞发送、运行最终计数 |
| `host/bringup/protocol.py` | 分块接收与严格协议解析 |
| `host/bringup/stats.py` | 序号、事件生命周期、板/PC 间隔统计 |
| `host/bringup/session.py` | 线程安全会话、CSV/原始字节/JSON、复位处理 |
| `host/bringup/transport.py` | 唯一串口所有者：后台收发、编号匹配、超时、PING |
| `host/bringup/workflow.py` | GUI/CLI 共用的开始门槛与本捕获评估 |
| `host/bringup/gui.py` | Tkinter 可视化；约 30 Hz 绘制，约 1 Hz 统计显示 |
| `host/bringup/cli.py` | 信息、自检、定时运行、13 分钟标准通信序列 |
| `host/bringup/demo.py` | 仅用于离线软件冒烟测试的串口替身，不是固件仿真器 |
| `tests/` | Python 测试（含实际 Tk 控件冒烟）及原生 C++ 核心测试 |
| `tool.py` / `verify.py` | 电脑工具入口 / 无烧录验证入口 |
| `runs/` | 自动捕获和构建/测试证据；默认不纳入 Git |

## 当前证据边界

- 桌面自动测试、原生 C++ 核心测试和固件编译：见验证记录与真实日志。
- 真实 COM 通信、物理 PSRAM、自检内存趋势、长时间运行：**待上板验证**。
- 没有执行 upload、擦除、烧录、Wi-Fi、蓝牙或原生 USB 测试。
- 旧 `demo_1` 和旧 `serial_stats.py` 保留；新旧协议不兼容，不能混用。

## 开发注意

- 本机已有 pyserial 3.5 和 Tk；没有主动升级或另装框架。
- 中文构建路径曾导致链接器无法生成 map 文件，因此构建输出固定到 `C:\tmp\esp32-bringup-build`，源代码仍在本目录。
- `verify.py` 会把镜像、哈希、测试日志复制进本工程的时间戳证据目录；不会连接板子。
- 如果复制工程到别处，请检查上述固定构建路径；不要同时构建两个共用该目录的工程副本。
- 建议在此**新工程根目录**初始化 Git，核对 `.gitignore` 后再提交；本轮没有代替你初始化仓库或提交。
