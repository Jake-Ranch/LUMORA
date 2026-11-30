# LUMORA Firmware — 旋转式体积显示驱动

> **English**: This is the Raspberry Pi 4 LED driver that turns a pair of spinning
> 64×64 HUB75 panels into a 64×64×64 volumetric image. It is a fork of
> [multivox](https://github.com/AncientJames/multivox) (MIT) with a 64³ gadget
> profile, multi-panel clean-ups and headless build support. See the
> [main README](../README.md) for the whole LUMORA system.

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Platform](https://img.shields.io/badge/platform-Raspberry%20Pi%204-c51a4a.svg)](https://www.raspberrypi.com/)

---

## 目录

- [它做什么](#它做什么)
- [与上游 multivox 的差异](#与上游-multivox-的差异)
- [硬件假设](#硬件假设)
- [GPIO 映射](#gpio-映射)
- [源码结构](#源码结构)
- [构建](#构建)
- [运行](#运行)
- [键盘调试控制](#键盘调试控制)
- [校准与调优](#校准与调优)
- [其他机型配置](#其他机型配置)
- [常见问题](#常见问题)
- [许可与致谢](#许可与致谢)

---

## 它做什么

`vortex` 是运行在树莓派 4B 上的实时扫描驱动，整个数据通路只有三步：

1. 驱动启动时创建一块 POSIX 共享内存 `/dev/shm/vortex_double_buffer`（524,296 字节）。
2. 内容端（PC 上的 LUMORA Studio，或树莓派上的 `lumora_receiver.py`）把一帧
   `64×64×64` 的 RGB332 体素写进后台页，然后翻页。
3. `vortex` 以旋转角度为时钟，逐列把体素映射到正在旋转的两块 LED 面板上；
   面板转过一整圈，人眼就积分为一个悬浮在空中的三维图像。

```
        ┌─────────────┐   write page    ┌──────────────────────┐
PC ────▶│  共享内存    │ ──────────────▶ │ vortex (本目录)        │
TCP/SSH │ 双缓冲 2×64³ │   then flip     │ 旋转同步 + 切片映射     │
        └─────────────┘                 │ BCM 扫描 → HUB75 × 2   │
                                        └──────────────────────┘
```

驱动本身**不生成内容**。它只关心：角度同步、切片几何、位深、亮度一致性、扫描时序。

---

## 与上游 multivox 的差异

本目录是 [AncientJames/multivox](https://github.com/AncientJames/multivox)
的 fork（上游 MIT，Copyright © 2025 James Brown）。上游代码对应参考提交
`a2971aad`（2026-10-04）。相对上游的改动：

| 改动 | 文件 | 说明 |
|------|------|------|
| 64³ 机型 | `src/driver/gadgets/gadget_vortex.h` | 面板从 128×64 改为 64×64，体素网格 128×128×64 → **64×64×64** |
| 面板数量泛化 | `slicemap.c`、`vortex.c` | 循环里的硬编码 `2` 改为 `PANEL_COUNT` / `PANEL_MULTIPLEX`，支持单面板机型 |
| 单脉冲旋转同步 | `rotation.c` | 新增 `SYNC_SINGLE_PULSE`：每圈只有一个边沿的霍尔/光电传感器也能锁相 |
| 新增机型 | `gadgets/gadget_pov64.h`、`gadgets/gadget_pov256128.h` | 单块 64×64 / 256×128 面板的 POV 机型（实验性） |
| 构建 | `CMakeLists.txt` | 模拟器改为可选（`MULTIVOX_BUILD_SIMULATOR=OFF` 可无 X11 构建）；安装步骤容忍裁剪后的源码树 |

除以上文件外，`src/` 均为上游原样代码。上游原始的 README 保存在
[`UPSTREAM-README.md`](UPSTREAM-README.md)。上游的 `toy` 演示程序
（`fireworks`、`zander`、`flight` 等）保留在本目录，刷完驱动后可以直接在设备上跑，
用来验证硬件是否正常。

---

## 硬件假设

| 项目 | 要求 | 备注 |
|------|------|------|
| 主控 | Raspberry Pi 4B | 需要 4B 的内存映射 GPIO；其他型号需改 `BCM_BASE` |
| 面板 | 2 × HUB75E 64×64，1:32 扫描 | `PANEL_MULTIPLEX = 2` |
| 布局 | 两块面板背靠背，绕垂直轴旋转 | 与上游 Vortex 相同 |
| 旋转同步 | 光电/霍尔传感器 → GPIO，每圈 2 个边沿（高 180°、低 180°） | 若传感器每圈只给 1 个边沿，在 gadget 头文件里定义 `SYNC_SINGLE_PULSE` |
| 电机 | 42 闭环步进 + 中空同步带（LUMORA 结构） | 驱动不控制电机，只读取同步信号 |
| 供电 | 5 V / 大电流，经滑环或无线供电到旋转体 | 面板与 Pi 的供电去耦要做足 |
| 系统 | Raspberry Pi OS (Bookworm, 64-bit) | 需要 GPIO 内存映射权限 → 以 root 运行 |

> ⚠️ 旋转体上的接线、配重与机械固定请先阅读
> [硬件说明](../hardware/README.md) 与 [总装文档](../docs/build-guide.md)。
> 高速旋转时松脱的零件非常危险。

---

## GPIO 映射

LUMORA 使用 `gadget_vortex.h`，BCM 编号：

| 信号 | BCM | 说明 |
|------|-----|------|
| `SPIN_SYNC` | 1 | 旋转同步输入 |
| RGB0 `R1/G1/B1` | 6 / 9 / 12 | 面板 0 上半场 |
| RGB0 `R2/G2/B2` | 7 / 8 / 5 | 面板 0 下半场 |
| RGB1 `R1/G1/B1` | 20 / 13 / 21 | 面板 1 上半场 |
| RGB1 `R2/G2/B2` | 16 / 19 / 26 | 面板 1 下半场 |
| `ADDR_CLK` / `ADDR_DAT` / `ADDR__EN` | 4 / 18 / 15 | 行地址 |
| `RGB_BLANK` (OE) | 11 | 输出使能 |
| `RGB_CLOCK` (CLK) | 23 | 像素时钟 |
| `RGB_STROBE` (LAT) | 27 | 锁存 |

不同机型请改 `gadgets/gadget_<name>.h`；驱动通过
`-DMULTIVOX_GADGET=<name>` 选择，编译时复制为 `build/generated/gadget.h`。

---

## 源码结构

```
firmware/
├── CMakeLists.txt          # 构建入口
├── src/
│   ├── driver/
│   │   ├── vortex.c        # 主循环：同步、切片、扫描输出
│   │   ├── rotation.c/.h   # 旋转周期估计与锁相
│   │   ├── slicemap.c/.h   # 体素坐标 → 面板像素的映射表
│   │   ├── gpio.c/.h       # /dev/gpiomem 内存映射 GPIO
│   │   └── gadgets/        # 机型定义（引脚、面板尺寸、偏心距）
│   ├── platform/           # 共享工具（数学、输入、图像、体素结构）
│   ├── multivox/           # 上游启动器
│   ├── toys/               # 上游演示程序
│   └── simulator/          # virtex：X11/GLES 模拟器（可选）
├── python/                 # 校准、测试图案、点云接收（上游）
├── models/                 # 上游演示模型（MIT，来自 multivox）
└── images/                 # 上游 README 配图（MIT，来自 multivox）
```

---

## 构建

```bash
# 1. 依赖
sudo apt update
sudo apt install -y build-essential cmake

# 2. 配置（默认机型 vortex = LUMORA）
cmake -S . -B build -DMULTIVOX_GADGET=vortex -DCMAKE_BUILD_TYPE=Release

# 3. 只编译驱动（树莓派上最常用）
cmake --build build --target vortex -j4

# 可选：编译全部演示程序
cmake --build build -j4
```

无桌面环境 / CI 上可关闭模拟器，避免 X11/EGL 依赖：

```bash
cmake -S . -B build -DMULTIVOX_GADGET=vortex -DMULTIVOX_BUILD_SIMULATOR=OFF
cmake --build build --target vortex -j4
```

编译产物：`build/vortex`。

---

## 运行

```bash
sudo ./build/vortex
```

启动后驱动会：

1. 创建 `/dev/shm/vortex_double_buffer` 并清零；
2. 等待旋转同步信号，估计转速并锁相；
3. 持续把当前页扫描到面板。

此时屏幕通常是黑的——因为还没有内容写入。用另一路程序喂数据：

```bash
# 树莓派上：接收 PC 发来的体素帧
sudo python3 ../pi/lumora_receiver.py
```

或在 PC 上运行 LUMORA Studio，选择 TCP 发送到 `<设备地址>:22104`。

### 共享内存契约

```
/dev/shm/vortex_double_buffer        524,296 bytes
  +0        262,144   volume[0]        体素字节，RGB332
  +262,144  262,144   volume[1]
  +524,288        1   page             当前前台页 0/1（写完翻页）
  +524,289        1   bits_per_channel 位深 1..3（默认 2）
  +524,290        2   debug_flags
  +524,292        2   revolutions_per_minute   驱动写
  +524,294        2   microseconds_per_frame   驱动写
```

体素索引：

```
VOXEL_INDEX(x, y, z) = y*4096 + x*64 + z      // x,y,z ∈ [0,64)
numpy: voxels.reshape(64,64,64)[y, x, z]
z = 63 是顶部（驱动读取时做 (VOXELS_Z-1)-row 翻转）
```

**翻页规则**：内容端只能写 `1 - page` 那一页，写完把 `page` 改成新页。
不要在翻页后继续写旧页，否则会撕裂。

---

## 键盘调试控制

驱动在终端里响应单键（`DEVELOPMENT_FEATURES` 默认开启）：

| 键 | 作用 |
|----|------|
| `b` | 循环切换位深 1/2/3 bpc |
| `u` | 亮度非均匀性模式：uniform / overdriven / unlimited |
| `0` | 旋转零点步进 1/64 圈（画面旋转错位时用） |
| `l` | 开/关旋转锁相 |
| `d` / `D` | 旋转 drift +1 / -1（画面缓慢漂移时微调） |
| `t` | 拖影（sweep trails）档位 |
| `x` / `y` / `z` | 冻结某一轴，便于观察单层切片 |
| `p` | 调试单面板输出 |
| `Esc` | 退出 |

---

## 校准与调优

1. **先让画面出现。** 用 LUMORA 自带的测试图案确认链路（它会按共享内存大小
   自动推导网格，64³ 和 128×128 都能用）：
   ```bash
   sudo python3 ../pi/tools/test_pattern.py --pattern wheel
   sudo python3 ../pi/tools/test_pattern.py --pattern grid --seconds 5
   ```
   > 上游 `python/colourwheel.py`、`python/grid.py` 是写死 128×128×64 的，
   > 在 64³ 机型上会因 mmap 尺寸不符而失败。请用上面的 `test_pattern.py`。
2. **旋转零点。** 画面整体旋转错位时，用 `0` 键以 1/64 圈为步进调整，
   或直接改 gadget 头文件里的 `ROTATION_ZERO`。
3. **偏心距。** `PANEL_0_ECCENTRICITY` / `PANEL_1_ECCENTRICITY` 描述面板
   到旋转轴的距离（体素单位），决定切片映射的半径。改完需要重新编译。
4. **同步稳定性。** 画面沿旋转方向抖动/错层，通常是同步信号占空比不对：
   确认传感器每个半圈翻转一次；单脉冲传感器请定义 `SYNC_SINGLE_PULSE`。
5. **亮度一致性。** 面板边缘比中心亮/暗，用 `u` 切换非均匀性补偿模式；
   上游的 `slicemap.c` 里还有 `DESHIMMER_PERIMETER` 去边缘闪烁。
6. **转速。** 驱动会打印 `revs/S`、`rpm` 和 `uS/frame`。转速越高，
   可用的切片数越少；如果出现明显分层，先降转速或减少内容密度。

---

## 其他机型配置

| gadget | 面板 | 体素网格 | 状态 |
|--------|------|----------|------|
| `vortex` | 2 × 64×64 | 64×64×64 | ✅ LUMORA 默认（本仓库维护） |
| `rotovox` | 2 × 128×64（竖直叠放） | 128×64×128 | 上游机型，未在 LUMORA 验证 |
| `pov64` | 1 × 64×64 | 64×64×64 | 🧪 实验性，单脉冲同步 |
| `pov256128` | 1 × 256×128 | 256×128×64 | 🧪 实验性，移位寄存器行选址 |

切换：`cmake -S . -B build -DMULTIVOX_GADGET=pov64 && cmake --build build --target vortex`。

---

## 常见问题

| 现象 | 原因 | 处理 |
|------|------|------|
| `cmake` 报找不到 `X11`/`EGL` | 无桌面依赖 | 加 `-DMULTIVOX_BUILD_SIMULATOR=OFF` |
| 运行报 `shm_open`/`mmap` 失败 | 残留共享内存或权限 | `sudo rm /dev/shm/vortex_double_buffer` 后重启驱动 |
| 面板全黑 | 没有内容 / OE 或 CLK 接错 / 未以 root 运行 | 先跑 `../pi/tools/test_pattern.py`；检查接线与 `sudo` |
| 画面撕裂 | 内容端写了前台页 | 只写 `1 - page`，写完立刻翻页 |
| 画面旋转错位 | 零点未校准 | 键盘 `0` 或改 `ROTATION_ZERO` |
| 画面上下颠倒 | z 轴方向 | 内容端翻转 z；或在 gadget 里改扫描方向 |
| 闪烁/抖动 | 同步信号不稳、电源纹波 | 检查传感器安装、加电源滤波、降低转速 |
| 编译警告 `system()` | 上游代码 | 无害，可忽略 |

---

## 许可与致谢

本目录基于 [multivox](https://github.com/AncientJames/multivox)，
Copyright © 2025 James Brown，MIT License。LUMORA 的修改同样以 MIT 发布，
完整文本见 [LICENSE](LICENSE)。

如果你要做一个自己的旋转体积显示器，强烈建议先读上游的 README 和
[VortexParts](https://github.com/AncientJames/VortexParts)——这个项目的
机械与电子思路大部分来自那里。
