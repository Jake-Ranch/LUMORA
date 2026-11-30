# Changelog

本项目遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，
版本号遵循 [Semantic Versioning](https://semver.org/lang/zh-CN/)。

## [Unreleased]

### Planned
- Web 端实时预览与推流
- 视频 → 体素（GPU）
- 128³ 机型的结构验证
- 英文文档全文翻译

---

## [1.0.0] — 2026-12-01

首个公开版本。从私有开发仓库整理、脱敏并重新组织为可独立构建的四个子项目。

### Added

**host/ — LUMORA Studio**
- 六种内容模式：3D 模型、多模型轮播、3D 文字、单目深度、动态模型、医学图像。
- Open3D 体素化（shell / solid / wireframe / vertex），PBR 纹理烘焙，透明件跳过。
- matplotlib 3D 实时预览、参数防抖、快速切片（点云直接变换）。
- TCP / USB 串口 / SSH+SCP 三种传输，支持单帧、动画与流式。
- 触控屏 Arcball 控制（ETM-P64 HID 直读）。
- 模型预设（同名 `.txt` 导入/导出）。
- 自带演示模型 `examples/demo_torus.glb` 与生成脚本。
- 17 项单元测试。

**pi/ — Raspberry Pi 运行时**
- `lumora_receiver.py`：TCP / 串口 / 文件监控三通道并行。
- gzip / LZ4 / 原始字节自适应解压。
- 正确的 64³ 双缓冲写入与翻页。
- IP 发现查询（TCP 与串口）。
- `tools/test_pattern.py`：wheel / grid / axes / cube 四种测试图案，按共享内存大小自动推导网格。
- systemd 单元（驱动 + 接收器）。
- 17 项单元测试（含 Linux 共享内存测试）。

**firmware/ — 旋转扫描驱动（multivox fork）**
- 64×64×64 gadget（2 × 64×64 面板）。
- `PANEL_COUNT` / `PANEL_MULTIPLEX` 泛化，支持单面板机型。
- 可选单脉冲旋转同步（`SYNC_SINGLE_PULSE`）。
- 新增 `pov64` / `pov256128` gadget 配置（实验性）。
- 模拟器改为可选，支持无 X11 构建与 CI。

**hardware/**
- 15 个 STL + 11 个 STEP 结构件。
- BOM、接线指南、打印参数、CAD 文件对照表。

**docs/**
- 架构、协议（含测试向量）、构建、校准、排查、FAQ 六份文档。
- 两张手绘 SVG 架构图与一张由真实体素化生成的横幅。

**工程**
- Apache-2.0 / MIT / CERN-OHL-S-2.0 / CC-BY-4.0 分目录许可 + NOTICE。
- GitHub Actions：lint、34 项测试、固件编译。
- Issue / PR 模板、贡献指南、行为准则、安全策略。

### Changed
- 默认设备地址改为 `lumora.local`，支持 `LUMORA_*` 环境变量覆盖。
- 默认模型改为仓库自带的 `demo_torus.glb`。
- 配置中的设备地址、用户名、密码、路径全部移除，改为环境变量。
- 串口默认留空，自动选择第一个可用端口。
- SSH 支持密钥/agent（空密码时）。

### Removed
- **Minecraft 模式**：依赖未开源的 MCVoxelBridge 插件，无法随仓库分发。
- **GNM 人脸模式**：依赖 Google GNM 模型权重，许可不允许分发。
- 所有第三方 3D 模型、人体切片图像、游戏资源、商业软件安装包与注册码。
- 启动时按关键字杀进程的 Windows 兼容代码。

### Fixed
- `pi/lumora_receiver.py`：退出时 `BufferError: cannot close exported pointers exist`
  （先释放 ctypes 视图再关闭 mmap）。
- `host/engine/anim_pointcloud_viewer.py`、`modes/face_mode.py`、`modes/text_mode.py`：
  `except ... as e` 的异常变量在延迟回调中已失效，改为默认参数绑定。
- `host/engine/open3d_voxelizer.py`：默认模型缺失时的启动路径。
- 上游 `python/colourwheel.py`、`grid.py` 写死 128×128 的问题——
  新增 `pi/tools/test_pattern.py` 以共享内存大小推导网格。

### Known limitations
- 协议无认证/加密，仅适用于可信局域网。
- 256 色（RGB332）与 64³ 分辨率是硬件上限，不是软件限制。
- 触摸功能仅 Windows 验证；Linux 需自行配置 udev/WinUSB 对应方案。
- 单目深度模式需要首次联网下载模型权重。
- 固件按 Raspberry Pi 4B 的 GPIO 基址编写，Pi 5 不兼容。
