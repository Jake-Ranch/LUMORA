# LUMORA Hardware — 64³ 旋转体积显示器结构

> **English**: Mechanical design of LUMORA: a 3D-printed base with a hollow-belt
> driven turntable, a slip ring / battery buffer for the spinning head, and two
> 64×64 HUB75 panels scanned in sync with rotation to form a 64³ voxel image.
> STEP + STL files are in [`cad/`](cad), BOM in [`BOM.md`](BOM.md), wiring in
> [`wiring.md`](wiring.md). Licensed CERN-OHL-S-2.0.

[![License: CERN-OHL-S-2.0](https://img.shields.io/badge/License-CERN--OHL--S--2.0-blue.svg)](LICENSE)
[![3D printed](https://img.shields.io/badge/3D%20printed-PETG%20%2F%20PLA-informational.svg)](printing.md)

![LUMORA 结构示意](../docs/images/hardware-overview.svg)

<div align="center">
<img src="../docs/images/real_cactus.jpg" alt="运行中的 LUMORA" width="320">
<br><sub>运行中的 LUMORA（长曝光实拍，单个 64³ 帧）</sub>
</div>

---

## 目录

- [系统拓扑](#系统拓扑)
- [CAD 文件清单](#cad-文件清单)
- [打印](#打印)
- [装配顺序](#装配顺序)
- [电气](#电气)
- [安全须知](#安全须知)
- [尚未包含的部分](#尚未包含的部分)
- [许可](#许可)

---

## 系统拓扑

LUMORA 是「分体」结构：**底座**与**旋转显示头**可以分开搬运/维护，两者之间
通过滑环（或无线供电 + 电池缓冲）连通。

```
┌──────────────────────── 底座 (static) ────────────────────────┐
│  42 闭环步进 + 中空同步带 ──▶ 空心主轴 ──▶ 转盘                 │
│  树莓派 4B ── GPIO / HUB75 信号 ──▶ 滑环定子                    │
│  5V 电源 / 触摸屏 / 状态灯                                      │
└───────────────────────────────┬───────────────────────────────┘
                                │ 导电滑环（或无线供电）
┌───────────────────────────────┴───────────────────────────────┐
│  转盘 (rotating)                                               │
│  2 × 64×64 HUB75E 面板（背靠背）                                │
│  电池缓冲供电模块（可选，保证换向/滑环抖动时不断电）              │
│  旋转零点传感器（光电/霍尔）                                     │
└───────────────────────────────────────────────────────────────┘
```

两种可行拓扑，按你的工艺选一种：

| 拓扑 | 优点 | 代价 |
|------|------|------|
| **A. 树莓派在转盘上**（multivox 原设计） | GPIO 直连面板，时序最干净；无需高速信号过滑环 | 转盘重量大，动平衡要求高；需无线供电或大电流滑环 |
| **B. 树莓派在底座**（本设计的「分体」思路） | 转盘轻、散热好、易维护 | 20+ 路 HUB75 信号必须过滑环；滑环接触电阻会引起闪烁 |

本仓库的固件（[`firmware/`](../firmware/README.md)）对两种拓扑都适用：
它只要求「面板接在树莓派 GPIO 上」和「旋转同步信号进 GPIO1」。

> ⚠️ 拓扑 B 需要低接触电阻、低抖动的滑环，并且 HUB75 的 CLK/LAT 走线要做
> 阻抗与串扰控制。没有把握时先用拓扑 A 把画面跑出来，再改结构。

---

## CAD 文件清单

所有尺寸单位为 **mm**，取自 STL 包围盒（`trimesh` 实测）。`STEP` 是参数化源文件，
`STL` 可直接切片打印。

### 底座与外壳

| 文件 | 尺寸 (mm) | 说明 |
|------|-----------|------|
| [`cad/stl/shell_main_v2.stl`](cad/stl/shell_main_v2.stl) | 239 × 172 × 78 | **主外壳（当前版）**，容纳电机、Pi、电源 |
| [`cad/stl/shell_main_v1.stl`](cad/stl/shell_main_v1.stl) | 239 × 172 × 78 | 主外壳旧版，仅作对照 |
| [`cad/stl/shell_pi_bay.stl`](cad/stl/shell_pi_bay.stl) | 52 × 130 × 78 | 树莓派 / IO 仓盖 |
| [`cad/stl/base_plate.stl`](cad/stl/base_plate.stl) · [`cad/step/base_plate.step`](cad/step/base_plate.step) | 260 × 120 × 10 | 底板（配重/脚垫安装面） |
| [`cad/step/base_disc_cnc.step`](cad/step/base_disc_cnc.step) | — | 大圆底盘，可 CNC 或打印 |
| [`cad/stl/lower_guard.stl`](cad/stl/lower_guard.stl) | 140 × 139 × 16 | 下盘护罩（遮住转盘与走线） |
| [`cad/stl/battery_box.stl`](cad/stl/battery_box.stl) | 88 × 158 × 80 | 电池仓（放缓冲电池组） |
| [`cad/stl/touch_pcb_case.stl`](cad/stl/touch_pcb_case.stl) · [`cad/stl/touch_pcb_case_lid.stl`](cad/stl/touch_pcb_case_lid.stl) | 108 × 48 × 35 / 108 × 42 × 3 | 触摸屏控制板外壳与盖 |

### 旋转头

| 文件 | 尺寸 (mm) | 说明 |
|------|-----------|------|
| [`cad/step/rotor_inner.step`](cad/step/rotor_inner.step) | — | 内盘（转盘主体） |
| [`cad/step/rotor_outer.step`](cad/step/rotor_outer.step) | — | 外盘（面板安装环） |
| [`cad/stl/hollow_belt.stl`](cad/stl/hollow_belt.stl) | 20 × 112 × 112 | 中空同步带（空心轴传动） |
| [`cad/stl/led_backplate.stl`](cad/stl/led_backplate.stl) | 30 × 160 × 160 | LED 背板/加强板 |
| [`cad/step/screen_bracket.step`](cad/step/screen_bracket.step) | — | 屏幕角码 |
| [`cad/stl/screen_upper.stl`](cad/stl/screen_upper.stl) | 10 × 52 × 26 | 上屏支架 |
| [`cad/stl/shell_cylinder_black.stl`](cad/stl/shell_cylinder_black.stl) | 92 × 92 × 16 | 圆柱外罩（黑色） |
| [`cad/stl/shell_vented.stl`](cad/stl/shell_vented.stl) | 120 × 120 × 19 | 多孔圆柱外壳（散热） |
| [`cad/stl/shell_vented_cap.stl`](cad/stl/shell_vented_cap.stl) | 128 × 128 × 23 | 多孔外壳顶盖 |
| [`cad/step/glass_standoff.step`](cad/step/glass_standoff.step) | — | 玻璃罩短支撑 |
| [`cad/step/vertical_plate.step`](cad/step/vertical_plate.step) | — | 竖板（面板/主板固定） |
| [`cad/step/motor_shaft_adapter_m3m5.step`](cad/step/motor_shaft_adapter_m3m5.step) | — | M3 → M5 电机轴转接 |
| [`cad/step/bottom_dual_screen.step`](cad/step/bottom_dual_screen.step) · [STL](cad/stl/bottom_dual_screen.stl) | 158 × 181 × 10 | 底部双屏安装板 |
| [`cad/step/bottom_dual_screen_b.step`](cad/step/bottom_dual_screen_b.step) · [`cad/step/bottom_dual_screen_top_a.step`](cad/step/bottom_dual_screen_top_a.step) | — | 底部双屏分件 |

> 文件名与原设计稿的对应关系见 [`cad/README.md`](cad/README.md)。

---

## 打印

完整参数建议（层高、壁厚、填充、支撑）见 **[printing.md](printing.md)**。三条硬性要求：

1. **旋转件必须做动平衡。** 两面板、背板、电池的质心要落在主轴轴线上；
   装好后空转听声音、看振动，必要时在轻的一侧加配重。
2. **承力件不要用低填充。** 转盘、内/外盘、电机座建议 ≥ 5 圈壁厚、≥ 40% 填充，
   材料优先 PETG（韧性好、耐温比 PLA 高）。
3. **热件远离热源。** 5V 大电流走线和电池仓要和 LED 面板进出风口分开。

---

## 装配顺序

1. **底座**：底板 → 电机座 → 42 步进 → 中空同步带轮 → 空心主轴 → 转盘轴承。
2. **滑环**：定子固定在底座中心，转子随主轴转动；先手动转 20 圈确认无刮擦。
3. **转盘**：内盘 → 外盘 → 两块 HUB75 面板背靠背固定 → 遮光/防串光挡板。
4. **面板接线**：HUB75 排线沿转盘走线槽固定，留出旋转余量，扎带避免甩出。
5. **配重与动平衡**：空载低速（< 60 rpm）试转，逐步升速。
6. **底座电气**：Pi 4B、5V 电源、触摸屏、状态灯；所有 DC 地在一点汇合。
7. **上电顺序**：先底座电源 → 面板 5V → 树莓派 →（最后）启动电机。
8. **校准**：见 [docs/calibration.md](../docs/calibration.md)。

> 拆装时先断电并等待转盘完全停稳。**不要在旋转时插拔面板排线。**

---

## 电气

- 面板与 Pi 的详细 GPIO 对应表见 [`wiring.md`](wiring.md) 与
  [`firmware/README.md`](../firmware/README.md#gpio-映射)。
- 电源分区：LED 5V（大电流、独立走线）、Pi 5V（干净）、电机 24–48V（若有）。
- 所有分区单点共地；电机地与信号地之间加磁珠/电容隔离。
- 旋转零点传感器推荐 **槽型光电**（每半圈翻转一次）或 **霍尔 + 磁铁**
  （单脉冲时在 gadget 头文件定义 `SYNC_SINGLE_PULSE`）。

---

## 安全须知

⚠️ **这是一个会高速旋转、带大电流 LED、可能带锂电池的装置。**

- 旋转部件必须加罩；首次升速时站在侧面，不要俯视。
- 锂电池必须有独立的过充/过放保护板，充电时人不要离开。
- 5V LED 电源按峰值电流的 1.5 倍选型，线径按电流选，不要用杜邦线跑主电流。
- 滑环额定电流/转速要留 2 倍余量。
- 长时间运行时面板温度可达 60 °C 以上，外壳要通风。

---

## 尚未包含的部分

这些是第三方商品件，仓库不提供模型/固件，只给选型建议（见 [BOM.md](BOM.md)）：

- 2 × 64×64 HUB75E 面板
- 42 闭环步进电机 + 驱动器
- 导电滑环 / 无线供电模块
- 轴承、同步带轮、紧固件、亚克力/玻璃罩
- 5V 大电流电源、保险丝、开关

---

## 许可

本目录下的 CAD、装配图与结构文档以 **CERN Open Hardware Licence v2 — Strongly
Reciprocal (CERN-OHL-S-2.0)** 发布，全文见 [`LICENSE`](LICENSE)。

这意味着：你可以自由制造、修改、销售基于本设计的硬件，但**修改后的设计文件
必须以同一许可证公开**。软件部分（`host/`、`pi/`）使用 Apache-2.0，
驱动（`firmware/`）使用 MIT，详见根目录 [NOTICE](../NOTICE)。
