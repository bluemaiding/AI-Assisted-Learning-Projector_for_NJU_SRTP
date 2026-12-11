# AI 多模态学习投影系统 — Demo

南京大学大创项目「基于学习过程感知的多模态 AI 投影学习系统」的 demo 代码。

## 结构

- `esp32-bringup/` — ESP32-S3 外设点亮与串口链路（PlatformIO）
- `homography-demo/` — 单应性标定与纸面检测 demo v2
- `paper-bench/` — 找纸定位评测台（text_refine 等检测器 + 21 张实拍回归）
- `paper-track/` — 投影角标跟踪 v2
- `serial-link/` — 主控与投影模组串口协议
- `pic/` — 演示图片

## paper-bench 快速上手

```
cd paper-bench
python paper_bench.py run text_refine   # 跑全 21 张回归
python paper_bench.py                   # 跑全部检测器
```

结果（CSV + 叠加图）输出到 `paper-bench/results/`。

## 环境依赖

- Python 3.13 + OpenCV 4.14（`opencv-contrib-python<5`）+ numpy
- ESP32 部分：PlatformIO（espressif32 平台）
