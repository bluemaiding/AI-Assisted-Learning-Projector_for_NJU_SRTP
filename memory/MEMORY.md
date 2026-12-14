# MEMORY.md — 项目记忆索引

> 本文件是记忆索引（每次会话加载）。规则：所有记忆/上下文文件只放在本 `memory/` 文件夹内，别处不放。
> 主体上下文见 [AGENT.md](AGENT.md)。

## 记忆条目（每条一行）

- [AGENT.md](AGENT.md) — 项目操作上下文总览：做什么、三个文档、七篇文献一句话、开发原则、验证编号与指标、阶段预算、回答边界。
- [project-brief.md](project-brief.md) — 三个权威文档的提炼与相互关系（总体规划 v0.3 / 申请书 / 文献调研），以及申请书待修订点。
- [papers-notes.md](papers-notes.md) — 两批共 12 篇论文 + 1 教程逐篇要点（xxy算法 7 篇译稿；硬件投影 5 篇英文原文）：解决的问题、方法、关键数字、可借/不可照搬、对应验证项。
- [open-questions.md](open-questions.md) — 待定事项、文档间张力、风险点（不做成结论，仅登记）。
- [feedback-memory-location.md](feedback-memory-location.md) — 用户要求：所有记忆/上下文/agent.md/memory.md 放本 memory 文件夹，避免污染。
- [output-routing.md](output-routing.md) — 产出分流规则（2026-12-11）：demo 类直接写入 xxy/，有用类写入 AI GND（写入前需用户确认）。
- [progress-paper-track-v2.md](progress-paper-track-v2.md) — 纸面跟踪 v2（角标锁定+遮挡外推）改动、合成测试数字、局限与本次踩的坑（2026-12-11，仅合成验证，实机未测）。
- [progress-paper-bench.md](progress-paper-bench.md) — 纸面检测台子（xxy/paper-bench）：统一对比各种找纸方法；8 张实拍的真值来源与精度、首轮基准（人工规则 0/8 达标）、下一步两个纯算法方向（2026-12-11）。
- [progress-paper-refine.md](progress-paper-refine.md) — 找纸的"先粗定位再精细修正"方法 text_refine：8 张实拍找对 5 张、平均 1.1~1.4 mm；调试中确认的经验、没做好的三张、局限与下一步（2026-12-11）。
- [progress-paper-mapping-20261211.md](progress-paper-mapping-20261211.md) — 无硬件纸面坐标工具：手选四角、展开、框选回贴、保存与重放；代码入口、原理及离线/实拍图片验证边界。
- [progress-camera-capture-20261214.md](progress-camera-capture-20261214.md) — 采集设备型号与实测数据：UC60 2592×1944@20fps、SDYH-8P0P 1920×1080@30fps；MJPG 必须后设否则帧率崩到 3.5~7fps；相机像素与找纸精度无关（检测固定 1100 长边）、ROI dpi 受展开画布 1600 上限约束。
