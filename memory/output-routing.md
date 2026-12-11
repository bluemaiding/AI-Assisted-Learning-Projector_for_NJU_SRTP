---
name: output-routing
description: 产出分流规则：demo 类直接写入 xxy/，有用类写入 AI GND（写入前需用户确认）
metadata:
  type: feedback
---

用户规则（2026-12-11）：项目产出按两类分流落盘——

- **demo 类**（试验脚本、原型演示、跑通性/联调验证等中间产物）：**直接写入** `D:\知识库\03 项目\詹洪陈大创-AI多模态学习投影系统\xxy\`（向星宇个人工作区，无需事先确认；现有 homography-demo/、esp32-bringup/、serial-link/、paper_track_demo.py 即属此类）。
- **有用类**（阶段性成果、共识/口径汇总、方案规划文档等，Markdown 为主）：写入项目根的 `AI GND（中间产物理解用）\`，**写入前必须先经用户确认**（沿用 2026-12-03 的 AI GND 写入规则）。

**Why:** xxy 是个人工作区，demo 先落地快速迭代、不污染公共区；AI GND 是三人共享的 AI 中间产物区（用途见同目录说明文件），内容需用户把关后再进。

**How to apply:** 生成新文件前先判断类别再落盘；demo/有用拿不准时先问用户。注意 AI GND 文件夹全称带后缀“（中间产物理解用）”；姜乃卓大创下另有同名 AI GND 文件夹，勿写错项目。链接：[[MEMORY]]、[[AGENT]]。

**注：** 2026-12 项目文件夹由「詹洪陈大创」更名为「詹洪陈大创-AI多模态学习投影系统」，memory/ 已移入 xxy/ 下；AGENT.md / SKILL.md / feedback-memory-location.md 中的旧路径尚未同步更新。
