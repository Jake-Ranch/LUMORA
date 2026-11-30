# LUMORA 文档

> 这是 LUMORA（驻光）的文档中心。第一次来，请先读根目录
> [README](../README.md)，然后按你的角色选一条路径。

## 文档地图

| 文档 | 内容 | 适合谁 |
|------|------|--------|
| [architecture.md](architecture.md) | 系统分层、数据流、线程模型、设计取舍 | 想改代码/理解原理的人 |
| [protocol.md](protocol.md) | **权威**通信协议、体素格式、共享内存布局、测试向量 | 写客户端/做二次开发的人 |
| [build-guide.md](build-guide.md) | 从零到第一次点亮的完整步骤 | 想复刻整机的人 |
| [calibration.md](calibration.md) | 旋转零点、偏心距、颜色、亮度校准 | 画面已亮但不完美的人 |
| [troubleshooting.md](troubleshooting.md) | 分层排查表 | 卡住的人 |
| [faq.md](faq.md) | 常见疑问（原理、版权、商业化） | 所有人 |

## 按角色阅读

**我只想看看效果 / 跑个演示**
→ 根 README 的「快速开始」+ `firmware/README.md` 的测试图案。

**我想做一个自己的旋转体积显示器**
→ [build-guide.md](build-guide.md) → [硬件说明](../hardware/README.md) →
[固件说明](../firmware/README.md) → [校准](calibration.md)。

**我想给 LUMORA 写一个内容源（游戏、音乐可视化、AI 生成）**
→ [protocol.md](protocol.md) + `host/core/protocol.py`，20 行就能发一帧。

**我想改 Studio 的交互/加模式**
→ [host/README.md](../host/README.md) 的「开发」+ [architecture.md](architecture.md)。

**我想验证我的实现是否符合协议**
→ [protocol.md](protocol.md) 第 3、4 节的测试向量。

## 文档约定

- 代码路径统一写成仓库相对路径（如 `pi/lumora_receiver.py`）。
- 端口、引脚、魔数只在 [protocol.md](protocol.md) 与
  [firmware/README.md](../firmware/README.md) 定义一次，其他地方引用。
- 文档中的 `sudo` 都是必需的：驱动要访问 `/dev/gpiomem` 与 `/dev/shm`。

## 还没有文档的部分

- FPGA 灯板驱动方案（当前开源实现是树莓派 GPIO 直驱）。
- 触摸屏的固件/量产校准（只公开了 HID 解析与手势）。
- 无线供电模块的具体选型与效率测试。

这些在 [roadmap](../README.md#roadmap) 里，欢迎 PR。

---

文档本身以 [CC BY 4.0](LICENSE) 授权；代码示例随所在目录的许可证。
