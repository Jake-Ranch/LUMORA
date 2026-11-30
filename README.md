<div align="center">

<img src="docs/images/hero.png" alt="驻光 · LUMORA — 64×64×64 旋转式体积显示器" width="100%">

# 驻光 · LUMORA

**把光留在空气里。**

一台开源的 64×64×64 彩色体积显示器：两块 LED 面板在透明罩中旋转，
360 个角度切片在人眼里积分成一个悬浮的立体图像。

[![License: Apache-2.0](https://img.shields.io/badge/code-Apache--2.0-blue.svg)](LICENSE)
[![Firmware: MIT](https://img.shields.io/badge/firmware-MIT-yellow.svg)](firmware/LICENSE)
[![Hardware: CERN-OHL-S](https://img.shields.io/badge/hardware-CERN--OHL--S--2.0-green.svg)](hardware/LICENSE)
[![Python](https://img.shields.io/badge/python-3.10%20%7C%203.11%20%7C%203.12-3776AB.svg)](https://python.org)
[![Platform](https://img.shields.io/badge/platform-Raspberry%20Pi%204-c51a4a.svg)](https://www.raspberrypi.com/)
[![Tests](https://img.shields.io/badge/tests-34%20passed-brightgreen.svg)](#测试)
[![CI](https://github.com/Jake-Ranch/LUMORA/actions/workflows/ci.yml/badge.svg)](https://github.com/Jake-Ranch/LUMORA/actions/workflows/ci.yml)
[![PRs Welcome](https://img.shields.io/badge/PRs-welcome-ff69b4.svg)](CONTRIBUTING.md)

[English](README.en.md) · [文档](docs/README.md) · [构建指南](docs/build-guide.md) · [协议](docs/protocol.md) · [硬件](hardware/README.md)

</div>

---

## 目录

- [这是什么](#这是什么)
- [先看效果](#先看效果)
- [系统组成](#系统组成)
- [快速开始](#快速开始)
- [硬件规格](#硬件规格)
- [架构](#架构)
- [仓库结构](#仓库结构)
- [文档](#文档)
- [测试](#测试)
- [Roadmap](#roadmap)
- [贡献](#贡献)
- [许可](#许可)
- [致谢](#致谢)

---

## 这是什么

大多数「3D 显示」是在平面上骗眼睛。LUMORA 换了个思路：

> **一个时刻只点亮一个平面，让平面转起来，用时间换空间。**

两块 64×64 的 HUB75 面板背靠背装在转盘上，以每分钟几十到上百转旋转。
驱动把一帧 64³ 的体素按旋转角度切成 360 片，每片只在面板转到对应角度时点亮。
人眼的视觉暂留把它们积分为一个 **真的占据体积、360° 可看**的彩色图像。

```
       ┌──────────── 64³ = 262,144 个体素 ────────────┐
       │  ██  ██  ██        ██        ██  ██  ██      │
       │    ██      ██    ██  ██    ██      ██        │   ← 悬浮在空气中的图像
       │  ██  ██  ██    ██      ██    ██  ██  ██      │
       └───────────────────────────────────────────────┘
                    ▲ 360 片 × 视觉暂留
        ┌───────────┴───────────┐
        │  2 × 64×64 HUB75 面板  │  ← 背靠背，旋转
        │  树莓派 4B + 双缓冲     │
        └───────────────────────┘
```

整个项目从机械结构、LED 驱动、树莓派运行时、PC 端体素化软件到通信协议，
全部开源。

---

## 先看效果

### 真机实拍

<div align="center">
<table>
  <tr>
    <td align="center"><img src="docs/images/real_cactus.jpg" width="300" alt="仙人掌"><br><sub>仙人掌 · 单色也能看出层与体积</sub></td>
    <td align="center"><img src="docs/images/real_head.jpg" width="300" alt="头像"><br><sub>头像 · RGB332 渐变与轮廓</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="docs/images/real_figure.jpg" width="285" alt="人像"><br><sub>人像 · 低亮度下的明暗层次</sub></td>
    <td align="center"><img src="docs/images/real_ring.jpg" width="360" alt="环形"><br><sub>环形 · 大范围体素与色彩过渡</sub></td>
  </tr>
</table>
<sub>以上均为设备长曝光实拍（单张照片，非视频合成）；已去除相机 EXIF/GPS 元数据。</sub>
</div>

### 原型与测试架

<div align="center">
<img src="docs/images/real_prototype.jpg" alt="未装外壳的原型" width="340">
<br><sub>装壳前的测试架：转盘、滑环、驱动电机与裸露的面板；画面里的红色体素是一只杯子。<br>
机械件在进外壳之前，就是在这种「摊开」的状态下逐项验证的。</sub>
</div>

### Studio 界面

<div align="center">
<img src="docs/images/studio.png" alt="LUMORA Studio 界面" width="88%">
<br>
<sub>LUMORA Studio：加载模型 → 体素化 → 3D 预览 → 一键推送到设备</sub>
</div>

> 截图中的默认 demo 模型被切成 7,157 个体素，显示在 64³ 网格里。
> 顶部的品牌横幅由 `docs/images/make_hero.py` 从真实体素化结果生成，可复现。

---

## 系统组成

LUMORA 由四个可独立使用的子项目组成，每个都有自己的 README、依赖与测试：

| 子项目 | 是什么 | 技术栈 | 入口 |
|--------|--------|--------|------|
| **[host/](host/README.md)** | **LUMORA Studio** — PC 端体素化与推流工具 | Python · Tkinter · Open3D | `python host/main.py` |
| **[pi/](pi/README.md)** | 树莓派运行时 — TCP/串口/文件 → 共享内存 | Python · numpy | `sudo python3 pi/lumora_receiver.py` |
| **[firmware/](firmware/README.md)** | 旋转扫描驱动（multivox fork） | C · CMake · GPIO | `sudo ./firmware/build/vortex` |
| **[hardware/](hardware/README.md)** | 结构件、BOM、接线、打印参数 | STEP · STL · Markdown | 见硬件说明 |

外加一份**权威协议规范** [docs/protocol.md](docs/protocol.md)：
任何语言、任何引擎，只要能发一帧 `(N,4) uint8` 的 gzip 数据，就能驱动 LUMORA。

```
  ┌──────────────┐   TCP 22104 / USB / SSH   ┌───────────────┐   GPIO   ┌──────────────┐
  │ host/ Studio │ ────────────────────────▶ │ pi/ receiver  │ ───────▶ │ firmware/    │
  │ 体素化+预览   │      gzip 体素帧           │ 双缓冲 shm     │  扫描    │ 2×64×64 面板 │
  └──────────────┘                           └───────────────┘          └──────────────┘
```

---

## 快速开始

### 只想看看 / 没有硬件

```bash
git clone https://github.com/Jake-Ranch/LUMORA.git
cd LUMORA/host
python -m venv .venv && . .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

启动后自动加载演示模型并体素化。**没有设备也能预览、切片、导出 `.vox.gz`。**

### 已经有设备

```bash
# PC 端（把地址换成你的设备）
export LUMORA_HOST=lumora.local
python main.py
# 界面右下角「TCP发送」即可
```

### 从零做一台

完整步骤见 **[docs/build-guide.md](docs/build-guide.md)**，最小验证路径：

```bash
# 树莓派上
sudo apt install -y git cmake build-essential python3-numpy
sudo git clone https://github.com/Jake-Ranch/LUMORA.git /opt/lumora

cd /opt/lumora/firmware
cmake -S . -B build -DMULTIVOX_GADGET=vortex -DMULTIVOX_BUILD_SIMULATOR=OFF
cmake --build build --target vortex -j4

sudo ./build/vortex &                                   # 1. 驱动
sudo python3 /opt/lumora/pi/tools/test_pattern.py       # 2. 测试图案
sudo python3 /opt/lumora/pi/lumora_receiver.py          # 3. 接收 PC 帧
```

看到 `test_pattern.py` 的彩色圆柱，就说明显示链路通了。

### 只要一个协议客户端

20 行 Python 就能发一帧，甚至不需要这个仓库的代码：

```python
import gzip, socket, struct
import numpy as np

pts = np.array([[32, 32, 32, 0b11100000]], np.uint8)   # 中心一个红点
payload = gzip.compress(pts.tobytes())
with socket.create_connection(("lumora.local", 22104), timeout=5) as s:
    s.sendall(b"\xff\xff\xff\xff" + struct.pack("!I", len(payload)) + payload)
```

---

## 硬件规格

| 项目 | 参数 |
|------|------|
| 体素网格 | 64 × 64 × 64（262,144） |
| 角分辨率 | 360 片/圈（1°） |
| 颜色 | RGB332，256 色 |
| 显示面板 | 2 × HUB75E 64×64，背靠背 |
| 主控 | Raspberry Pi 4B（4 GB+） |
| 驱动 | 内存映射 GPIO，旋转同步扫描 |
| 结构 | 3D 打印（PETG）+ 亚克力/玻璃罩 |
| 底座外壳 | 239 × 172 × 78 mm（CAD 实测） |
| 传输 | TCP 22104 / USB 串口 / SSH+SCP |
| 交互 | PC GUI + ETM-P64 触摸面板（可选） |

> 分辨率、转速、面板型号都可以按 [architecture.md](docs/architecture.md#8-扩展点)
> 的说明替换；固件已支持 128×128×64 与单面板 POV 配置。

---

## 架构

<div align="center">
<img src="docs/images/architecture.svg" alt="LUMORA 系统架构" width="94%">
</div>

一句话版本：

> **Studio 把内容变成 `(N,4)` 体素 → 协议送到树莓派 → 接收器写双缓冲 → 驱动按角度扫描 → 人眼积分成 3D。**

关键设计：

- **双缓冲**：写后台页、翻页提交，绝不撕裂；
- **最新帧优先**：不做 ACK/重传，实时性优先；
- **分层解耦**：每一层只依赖协议，换掉 PC 端或驱动都不影响其他层；
- **纯 Python 内容层**：GLB/文字/CT/深度全部在 PC 完成，设备端零业务逻辑。

深入解释见 [docs/architecture.md](docs/architecture.md)。

---

## 仓库结构

```
LUMORA/
├── README.md                  # 你在这里
├── README.en.md               # English
├── LICENSE / NOTICE           # Apache-2.0 + 第三方声明
├── LICENSES/                  # 各许可证全文
├── host/                      # ★ PC 端 LUMORA Studio
│   ├── main.py
│   ├── voxel_slicer_config.py # 所有默认值
│   ├── core/ engine/ modes/ preview/
│   ├── examples/              # 演示模型 + 生成脚本
│   └── tests/
├── pi/                        # ★ 树莓派运行时
│   ├── lumora_receiver.py
│   ├── tools/test_pattern.py
│   ├── systemd/
│   └── tests/
├── firmware/                  # ★ 旋转扫描驱动（multivox fork, MIT）
│   ├── src/driver/            # 同步 / 切片映射 / GPIO
│   ├── src/platform/
│   └── README.md
├── hardware/                  # ★ 结构、BOM、接线、打印参数
│   ├── cad/step/ · cad/stl/
│   ├── BOM.md · wiring.md · printing.md
│   └── LICENSE                # CERN-OHL-S-2.0
├── docs/                      # 架构 / 协议 / 构建 / 校准 / 排查 / FAQ
└── .github/                   # CI、issue 模板、PR 模板
```

---

## 文档

| 文档 | 你会得到 |
|------|----------|
| [docs/build-guide.md](docs/build-guide.md) | 从系统烧录到第一次点亮的完整步骤 |
| [docs/protocol.md](docs/protocol.md) | 帧格式、动画包、IP 发现、共享内存、测试向量 |
| [docs/architecture.md](docs/architecture.md) | 分层、线程模型、坐标变换、设计取舍 |
| [docs/calibration.md](docs/calibration.md) | 零点、偏心距、同步、颜色、亮度校准 |
| [docs/troubleshooting.md](docs/troubleshooting.md) | 分层排查表 + 诊断命令 |
| [docs/faq.md](docs/faq.md) | 原理、版权、商用、为什么没有 MC/GNM |

---

## 测试

```bash
# 全部测试（无需硬件）
python -m pytest -q host/tests pi/tests        # 34 项
```

- `host/tests`（17 项）：颜色/协议/配置，以及 Open3D 体素化的端到端测试；
- `pi/tests`（17 项）：帧解析、翻页、坐标映射、测试图案。

CI 在 Ubuntu 上跑 Linux 专属的共享内存测试，并编译固件驱动
（`-DMULTIVOX_BUILD_SIMULATOR=OFF`）。

---

## Roadmap

- [x] 64³ 体素化 + 三种传输 + 六种内容模式
- [x] 树莓派接收器（TCP / 串口 / 文件监控）
- [x] 旋转扫描驱动（多面板 / 单脉冲同步）
- [x] 结构件、BOM、接线、打印参数
- [x] 协议规范 + 测试向量 + 34 项测试
- [ ] Web 端实时预览与推流（Three.js / WebSocket）
- [ ] 视频 → 体素（实时，GPU）
- [ ] 音频可视化内容源
- [ ] 128³ 机型的结构验证
- [ ] 更多面板型号的 gadget 配置（欢迎附实测时序）
- [ ] 英文文档全文翻译

不在计划内：Minecraft 桥接（依赖未开源插件）、GNM 人脸（权重许可不允许）、
任何需要分发第三方模型/游戏资源的模式。

---

## 贡献

欢迎任何形式的贡献：**bug 报告、文档修正、新面板配置、新的内容源、翻译**。

- 先读 [CONTRIBUTING.md](CONTRIBUTING.md)；
- 提交前跑 `python -m pytest -q host/tests pi/tests`；
- 不要在代码、配置、截图、issue 里包含密码、密钥、私网 IP 或个人信息；
- 行为准则见 [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)；
- 安全问题请走私密渠道，见 [SECURITY.md](SECURITY.md)。

如果你做了一个 LUMORA 或基于它的小玩意，欢迎开 issue 告诉我们——
我们会在 README 里链过去。

---

## 许可

| 目录 | 许可证 | 全文 |
|------|--------|------|
| `host/` `pi/` `tools/` | Apache License 2.0 | [LICENSE](LICENSE) |
| `firmware/` | MIT（上游 James Brown + LUMORA contributors） | [firmware/LICENSE](firmware/LICENSE) |
| `hardware/` | CERN-OHL-S-2.0 | [hardware/LICENSE](hardware/LICENSE) |
| `docs/` | CC BY 4.0 | [docs/LICENSE](docs/LICENSE) |

第三方组件与生成资源的说明见 [NOTICE](NOTICE)。

> 开源许可证授予你使用、修改、制造、销售的权利，但**不构成专利许可**，
> 也不替代第三方依赖的许可证。商用前请自行做合规与 FTO 检索。

---

## 致谢

- **[multivox](https://github.com/AncientJames/multivox)** — James Brown 的旋转
  体积显示项目，LUMORA 的扫描架构与固件基础来自这里（MIT）。没有它就没有这个项目。
- **[VortexParts](https://github.com/AncientJames/VortexParts)** — 上游的机械设计思路。
- **Open3D / trimesh / Depth-Anything-V2 / MediaPipe** — 让体素化和深度估计变得简单。
- 以及所有把「旋转 LED 显示」做成开源的先行者。

<div align="center">
<br>
<sub>驻光 · LUMORA — 让光在空气里停留一会儿。</sub>
</div>
