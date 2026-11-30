# LUMORA Studio — 驻光 · 体素切片与推流工具

> **English**: LUMORA Studio is the desktop companion for the LUMORA volumetric
> display. It voxelises 3D models, text, webcam depth, CT/MRI stacks and GLB
> animations into 64×64×64 RGB332 point clouds, previews them in 3D, and streams
> them to the device over TCP, USB serial or SSH/SCP. Python + Tkinter + Open3D.

[![Python](https://img.shields.io/badge/python-3.10%20%7C%203.11%20%7C%203.12-blue.svg)](https://python.org)
[![License](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](../LICENSE)
[![Tests](https://img.shields.io/badge/tests-17%20passed-brightgreen.svg)](tests)
[![PRs welcome](https://img.shields.io/badge/PRs-welcome-ff69b4.svg)](../CONTRIBUTING.md)

![LUMORA Studio 界面](../docs/images/studio.png)

---

## 目录

- [这是什么](#这是什么)
- [功能](#功能)
- [快速开始](#快速开始)
- [五分钟上手](#五分钟上手)
- [界面导览](#界面导览)
- [六种内容模式](#六种内容模式)
- [架构](#架构)
- [配置系统](#配置系统)
- [体素格式与协议](#体素格式与协议)
- [触控屏（可选）](#触控屏可选)
- [单目深度模式（可选）](#单目深度模式可选)
- [开发](#开发)
- [故障排查](#故障排查)
- [常见问题](#常见问题)
- [许可](#许可)

---

## 这是什么

LUMORA 设备本身只会显示 **64×64×64 个彩色体素**，它不知道什么是模型、文字或人脸。
LUMORA Studio 负责把这些内容变成体素：

```
  GLB / OBJ / STL ─┐
  文字 / 字体      ├─▶ 体素化（Open3D / PIL / 深度网络）─▶ (N,4) uint8
  CT/MRI 切片      │                                        [x, y, z, rgb332]
  GLB 动画         ┘                                              │
                                                                  ▼
                                        ┌──────────────────────────────┐
                                        │ Tkinter + matplotlib 3D 预览  │
                                        └──────────────────────────────┘
                                                                  │
                              TCP 22104 / USB 串口 / SSH+SCP ◀────┘
                                                                  │
                                                                  ▼
                                                        LUMORA 设备 64³ 显示
```

它不是 Blender 的替代品：没有建模、没有渲染管线，只做「体素化 → 预览 → 推到设备」
这一条最短路径，并且把每个参数都做成了可以边拖边看的滑条。

---

## 功能

| 模式 | 输入 | 引擎 | 典型用途 |
|------|------|------|----------|
| **3D 模型** | GLB / glTF / OBJ / STL / PLY / OFF / DAE / 3DS / FBX | Open3D + trimesh | 展示作品、文物、产品 |
| **多模型** | 一批模型文件 | Open3D | 展会轮播、自动播放 |
| **3D 文字** | 键盘输入（中/英） | PIL | 灯牌、告示、滚动字幕 |
| **单目深度** | 摄像头 / 屏幕区域 | MediaPipe + Depth-Anything-V2 | 实时人脸/上半身 |
| **动态模型** | 带骨骼或 TRS 动画的 GLB | 自研 glTF 解析器 | 动画角色、机械运动 |
| **医学图像** | CT/MRI 切片系列（PNG/JPG） | numpy + PIL | 解剖教学、影像可视化 |

所有模式共享：

- **3D 实时预览**：拖拽旋转、滚轮缩放、中键平移，参数变化自动重算（500 ms 防抖）。
- **三种传输**：TCP 直连（最快）、USB 串口（免网络）、SSH/SCP（可远程、支持动画文件）。
- **体素缓存**：模型同目录 `voxels/` 下自动保存 `.vox.gz`，二次加载秒开。
- **模型预设**：把滑条参数导出为同名 `.txt`，下次加载模型自动套用。
- **触控屏**：ETM-P64 单指旋转 / 双指缩放平移 / 三指调 Z 间距。
- **零配置启动**：没有设备也能用——预览、切片、导出全部离线可用。

---

## 快速开始

### 环境要求

- Python **3.10 / 3.11 / 3.12**（3.13+ 的 Open3D / MediaPipe 轮子尚不完整）
- Windows 10/11、Linux（需要 `python3-tk`）、macOS（未充分测试）
- 内存 ≥ 4 GB（体素化大模型时 8 GB 更稳）

### 安装

```bash
git clone https://github.com/Jake-Ranch/LUMORA.git
cd LUMORA/host

python -m venv .venv
# Windows
.venv\Scripts\activate
# Linux / macOS
source .venv/bin/activate

pip install -U pip
pip install -r requirements.txt
```

Linux 额外装 Tk：

```bash
sudo apt install -y python3-tk
```

### 运行

```bash
python main.py
```

首次启动会自动加载 `examples/demo_torus.glb`（一个彩色环面纽结），
并自动完成一次体素化——你能立刻看到 64³ 网格里的点云。

### 连到设备

设备地址默认是 `lumora.local`（mDNS）。用环境变量覆盖：

```bash
# Linux / macOS
export LUMORA_HOST=192.168.1.42

# Windows PowerShell
$env:LUMORA_HOST = "192.168.1.42"
```

也可以在界面右下角的 **TCP 设置** 里直接改。设备端先启动驱动和接收器
（见 [pi/README.md](../pi/README.md)），然后点 **TCP发送**。

> 没有设备也完全可用：预览、切片、导出 `.vox.gz` 都不需要硬件。

---

## 五分钟上手

1. **换模型**：`文件 → 打开模型`（`Ctrl+O`），选一个 `.glb` / `.obj` / `.stl`。
2. **调外观**：右侧「变换参数」拖动 `Scale`、`Margin`、`Yaw`，左侧预览实时更新。
3. **选体素模式**：`Shell`（默认，只保留外壳，最省点）、`Solid`（实心）、
   `Wireframe`（线框）、`Vertex`（顶点云）。点云数量不够就调小 `Voxel Size`。
4. **接设备**：填好主机地址 → `测试` → `TCP发送`。状态栏出现
   `TCP发送完成` 即成功。
5. **存下来**：体素会自动保存到模型同目录的 `voxels/`；右侧
   「导出模型预设（同名txt）」可以把当前滑条参数存成 `模型名.txt`，下次加载自动套用。

---

## 界面导览

```
┌──────────────────────────────────────────────────────────────────────────┐
│ 文件  视图  帮助                                                          │
├──────────────────────────────────────────────────────────────────────────┤
│ [3D模型] [多模型] [3D文字] [单目深度] [动态模型] [医学图像]      进度条    │
├───────────────────────────────────────────┬──────────────────────────────┤
│                                           │  模型信息                     │
│                                           │  快捷操作（自动切片/预览发送） │
│           matplotlib 3D 预览              │  触控屏控制                   │
│        （拖拽旋转 / 滚轮缩放 / 中键平移）   │  变换参数（滑条 + 数值框）     │
│                                           │  体素模式 / 采样参数           │
│                                           │  ────────────────────────    │
│                                           │  TCP 设置                     │
│                                           │  SSH/SCP 传输                 │
│                                           │  Serial/USB 传输              │
├───────────────────────────────────────────┴──────────────────────────────┤
│ 状态栏：模式提示 / 体素数 / 连接状态                                       │
└──────────────────────────────────────────────────────────────────────────┘
```

右侧控制面板按模式整体替换，网络三个分组在所有模式间共享。

### 常用快捷键

| 快捷键 | 作用 |
|--------|------|
| `Ctrl+O` | 打开模型 |
| `F5` | 重新体素化并预览 |
| `Ctrl+Q` | 退出 |

---

## 六种内容模式

### 1. 3D 模型

- 四种体素化模式：`shell` / `solid` / `wireframe` / `vertex`。
- PBR 纹理自动烘焙为顶点色；alpha < 128 的透明部件（车窗、玻璃）自动跳过。
- 坐标变换：缩放、边距、Roll/Pitch/Yaw、XYZ 平移、`Z spacing`（层间距压缩/展开）。
- 后处理：纯色覆盖、Z 轴翻转、G↔B 交换、通道重排、补色。
- 自动保存到模型同目录 `voxels/<模型名>.vox.gz`。
- 「快速切片」：拖动旋转/平移时直接变换已有点云，不重新采样，触控拖动也不卡。

### 2. 多模型

选中一批模型 → 批量切片 → 按设定停留时间轮播；可选每切一个就自动通过串口推送。
适合展会、门店循环展示。

### 3. 3D 文字

- 中英文输入，自动探测系统中文字体（微软雅黑 / 黑体 / 思源等）。
- 字体大小、8 色预设、Y 轴层数（厚度）、Y/X/Z 位置、Yaw/Roll/Pitch 旋转。
- 滚动：速度可调，开始/暂停/继续/重置。
- **循环交织**：文字滚出后从另一 Y 层重新进入，形成双行交织效果（可独立设置
  交织层的 Y、X/Z 偏移和三个旋转角）。
- SSH 批量动画：预计算一整圈滚动 → 打包 `.vanim` → 传到设备循环播放，
  不依赖 PC 持续在线。

### 4. 单目深度

- 输入：摄像头（自动探测 DSHOW/MSMF）或屏幕区域（`mss` 框选）。
- MediaPipe 人脸检测 → 裁剪（仅脸 / 上半身 / 不裁）。
- Depth-Anything-V2-Small 单目深度估计 → 深度+RGB 点云 → 64³ 体素。
- 无 GPU 也能跑：内部用 numpy + OpenCV 做点云光栅化，带四元数轨道相机。
- 支持实时 TCP/串口流式推送，可调密度、Z 深度、缩放、位移。

> 模型权重不在仓库里，首次使用自动从 Hugging Face 下载（约 100 MB）。

### 5. 动态模型

- 解析 GLB 骨骼动画（LBS 蒙皮）和节点 TRS 动画，逐帧提取点云。
- 帧缓存 `.npz`，第二次打开秒开。
- 播放：循环 / 往复、1–60 fps、帧滑块、上一帧/下一帧。
- 手动变换 + 球面坐标预览，可推送当前帧或整段流式播放。

### 6. 医学图像

- 读取 `系列名 (序号).png` 形式的切片系列，序号小的在下层。
- 两种分割：
  - **多带连通域**：按灰度分位数分带 + 8 邻域连通域 + 跨层重叠追踪，
    同一器官从上到下颜色一致；
  - **强度分级**：按强度直接分 N 类组织。
- 轮廓提取：只保留边缘（空心）或删除最外圈（皮肤/体外）。
- 区域复选框矩阵：勾选哪些部位显示/发送；点数过少的区域自动丢弃。
- Z 间距滑条把整摞切片压进 64 层内，不会顶穿网格。

> 医学图像模式只做可视化，**不是医疗器械**，不能用于诊断。

---

## 架构

```
host/
├── main.py                    # 应用外壳：窗口、工具栏、共享网络面板、模式切换
├── voxel_slicer_config.py     # 唯一配置源（网格 / 网络 / 默认值 / 颜色）
├── core/                      # 始终加载的轻量模块
│   ├── protocol.py            # MAGIC 常量 + 多帧打包
│   ├── color_utils.py         # RGB888 ↔ RGB332、Z 翻转、G↔B
│   └── network.py             # VortexSender / SSHSender / SerialSender
├── engine/                    # 重量级引擎，按模式懒加载
│   ├── open3d_voxelizer.py    # 模型 → 体素（4 种模式）
│   ├── text_voxelizer.py      # 文字位图 → 体素
│   ├── gltf_anim.py           # glTF 动画解析 + 蒙皮采样（纯 numpy）
│   ├── anim_pointcloud_viewer.py
│   ├── face_depth.py          # MediaPipe + Depth-Anything-V2
│   ├── medical_voxelizer.py   # CT/MRI 分割
│   ├── touch_controller.py    # ETM-P64 USB HID 解析
│   ├── touch_arcball.py       # Arcball 四元数
│   └── touch_mixin.py         # 模式与触控的桥接
├── modes/                     # 每个模式一个面板（懒加载 + cleanup）
├── preview/                   # matplotlib 预览 / 快速点云光栅化
├── examples/                  # 演示模型 + 生成脚本
└── tests/                     # 17 个单元测试
```

设计约束：

1. **懒加载**：`modes/*` 和 `engine/*` 只在第一次切到该模式时 import，
   启动只加载 `core` 和预览。
2. **配置集中**：所有默认值在 `voxel_slicer_config.py`，不在业务代码里硬编码。
3. **线程安全**：耗时操作在后台线程，UI 更新一律通过 `root.after(0, ...)`。
4. **模式隔离**：每个模式实现 `build_panel()` / `get_send_points()` / `cleanup()`，
   切换模式时先 `cleanup()` 再构建新面板。

更细的调用关系见 [docs/architecture.md](../docs/architecture.md)。

---

## 配置系统

### 环境变量（推荐用于个人机器）

| 变量 | 默认 | 说明 |
|------|------|------|
| `LUMORA_HOST` | `lumora.local` | 设备地址（TCP + SSH 共用） |
| `LUMORA_PORT` | `22104` | TCP 端口 |
| `LUMORA_SSH_USER` | `pi` | SSH 用户 |
| `LUMORA_SSH_PASS` | 空 | 留空 = 使用密钥 / ssh-agent（推荐） |
| `LUMORA_SSH_KEY` | 自动 | 私钥路径 |
| `LUMORA_REMOTE` | `/home/pi/lumora/models/` | 设备端模型目录 |
| `LUMORA_SERIAL_PORT` | 自动 | 串口设备名（如 `COM5`、`/dev/ttyUSB0`） |
| `LUMORA_MODELS_DIR` | `host/models` | 可选离线模型缓存（HF_HOME） |

**仓库里不保存任何密码。** 不要把 `LUMORA_SSH_PASS` 写进 `.env` 再提交。

### 配置文件

`voxel_slicer_config.py` 按功能分成十几个区块（体素网格、TCP、SSH、串口、协议、路径、
GUI、预览、各模式默认值、引擎参数、颜色、防抖、共享内存、字体……）。
改默认值只需要改这一个文件，重启生效。

```python
from voxel_slicer_config import VOXELS_X, DEFAULT_HOST, get_slider_defaults_model
print(get_slider_defaults_model())   # {'scale': 1.0, 'margin': 0.9, ...}
```

---

## 体素格式与协议

一帧体素是 **`(N, 4)` 的 `uint8` 数组**：

```
[x, y, z, rgb332]     x, y, z ∈ [0, 64)，z = 63 是顶部
rgb332 = RRRGGGBB     R 3 bit | G 3 bit | B 2 bit
```

传输时 gzip 压缩，前面加 8 字节头：

```
[0xFF 0xFF 0xFF 0xFF] [u32 BE: 压缩后长度] [gzip(voxel bytes)]
```

多帧动画换用 `0xFFFFFFFE` 魔数 + JSON header。完整定义（含共享内存布局、
IP 发现、错误处理）见 **[docs/protocol.md](../docs/protocol.md)**。

用 Python 手工发一帧：

```python
import gzip, socket, struct
import numpy as np

pts = np.array([[32, 32, 32, 0b11100000]], np.uint8)   # 中心一个红点
payload = gzip.compress(pts.tobytes())
s = socket.create_connection(("lumora.local", 22104))
s.sendall(b"\xff\xff\xff\xff" + struct.pack("!I", len(payload)) + payload)
s.close()
```

---

## 触控屏（可选）

LUMORA 的触摸面板是 **ETM-P64**（USB VID `0x3356` / PID `0x3003`）。
Studio 直接读 HID 报文，不经过系统鼠标，所以触摸不会移动光标。

Windows 需要给设备装 WinUSB 驱动：

1. 下载 [Zadig](https://zadig.akeo.ie/)；
2. `Options → List All Devices`，选中 `ETM-P64`；
3. 驱动选 `WinUSB`，点 `Replace Driver`；
4. 重启 Studio，在「触控屏控制」里勾选 `启用触控屏旋转/平移/缩放`。

没有硬件时勾选 `鼠标模拟触控`，用鼠标拖拽即可调试手势逻辑。

| 手势 | 作用 |
|------|------|
| 单指拖动 | 旋转（Yaw + Pitch） |
| 双指捏合 | 缩放 |
| 双指滑动 | 平移 |
| 双指旋转 | Roll |
| 三指上下 | Z 间距（两指中点 vs 第三指） |

---

## 单目深度模式（可选）

```bash
pip install -r requirements-face.txt
# GPU（可选）
pip uninstall -y torch
pip install torch --index-url https://download.pytorch.org/whl/cu124
```

- 首次进入该模式会下载 `depth-anything/Depth-Anything-V2-Small-hf`。
- 想离线部署：把模型缓存放到 `host/models/`，或设 `LUMORA_MODELS_DIR` 指向它。
- CPU 上 320×240 输入约 5–10 fps；有 CUDA 时会自动用 `float16`。

---

## 开发

```bash
pip install -r requirements-dev.txt
pytest -q tests          # 17 项，无需硬件
ruff check .             # 代码风格
```

### 添加一个新模式

1. `modes/xxx_mode.py` 里实现 `XxxMode`，至少提供：
   ```python
   class XxxMode:
       def __init__(self, app): ...
       def build_panel(self, parent): ...
       def get_send_points(self):  # -> (N,4) uint8 或 None
       def cleanup(self): ...
   ```
2. 在 `main.py` 的 `_get_mode()` 里注册；
3. 在 `_build_ui()` 的 `tab_specs`、两个模式列表、`_update_status_for_mode()`
   和 `_update_preview_for_mode()` 里补上；
4. 新参数加到 `voxel_slicer_config.py`，不要硬编码。

### 添加一种传输方式

在 `core/network.py` 里实现 `test_connection()` / `send()` / `send_animation()`，
协议复用 `core/protocol.py`，然后在 `main.py` 的共享网络面板加一组控件即可。

### 代码约定

- 4 空格缩进；类 `PascalCase`，函数 `snake_case`，常量 `UPPER_SNAKE_CASE`。
- 中文注释保留（项目原生语言），公共 API 用英文 docstring 也可。
- 任何后台线程都必须 `daemon=True`，并且只通过 `root.after` 碰 UI。

---

## 故障排查

| 现象 | 原因 | 处理 |
|------|------|------|
| `No module named 'open3d'` | 没装模型依赖 | `pip install -r requirements.txt` |
| 启动空白 / matplotlib 报字体 | 中文字体缺失 | 装 Noto Sans CJK，或在配置里换字体候选 |
| 预览很暗 / 颜色不对 | 通道顺序与面板不一致 | 调「通道顺序」「补色」「暗色提亮」 |
| TCP 连接被拒绝 | 设备端接收器没起 / 防火墙 | 先 `sudo python3 pi/lumora_receiver.py`，放行 22104 |
| 设备显示上下颠倒 | Z 轴方向 | 勾选 `Z轴翻转` |
| 串口 `拒绝访问` | 端口被别的实例占用 | 关掉其他 Studio / 串口助手；换端口 |
| SSH 认证失败 | 密码为空 | 配置密钥（`ssh-copy-id`）或用 `LUMORA_SSH_PASS` |
| 人脸模式很卡 | CPU 推理 | 降到 320×240 输入；或装 CUDA 版 torch |
| 动画模型首帧慢 | 无帧缓存 | 首次会写 `.npz`，之后秒开 |
| 切换模式后卡死 | 旧模式线程没停 | 检查该模式 `cleanup()` 是否停掉线程/定时器 |

---

## 常见问题

**Q：没有 LUMORA 硬件，能用吗？**
能。体素化、预览、保存 `.vox.gz`、导出模型预设都不依赖设备。

**Q：为什么 `Shell` 模式比 `Solid` 少那么多点？**
`Shell` 只保留与外部空间相邻的体素，正好是旋转体积显示最需要的「可见表面」；
`Solid` 会把内部填满，点数多但大部分看不见。

**Q：能把点云发给别的显示器 / 游戏吗？**
协议是公开的，见 [docs/protocol.md](../docs/protocol.md)。任何能读
`(N,4)` 体素 + gzip 的程序都能接。

**Q：模型版权怎么办？**
仓库自带的 `examples/demo_torus.glb` 是脚本生成的，随仓库以 Apache-2.0 提供。
你加载的模型版权归你/原作者，Studio 不会上传任何内容。

**Q：为什么没有 Minecraft 模式？**
该模式依赖一个未开源的服务器插件（MCVoxelBridge），无法随仓库分发，
因此在公开版本中移除了。协议层仍然可以自行对接。

---

## 许可

LUMORA Studio 以 **Apache License 2.0** 发布，见 [../LICENSE](../LICENSE)。
第三方组件与模型许可见 [../NOTICE](../NOTICE)。

上游灵感：[multivox](https://github.com/AncientJames/multivox)（MIT）——
LUMORA 的显示架构与驱动源自那里，Studio 是独立实现。
