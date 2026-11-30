# LUMORA Pi Runtime — 树莓派端体素接收器

> **English**: `lumora_receiver.py` runs on the Raspberry Pi and turns network,
> USB-serial or file-drop frames into the 64³ double-buffered shared memory that
> the LED driver scans out. Three channels run at once, frames are gzip/LZ4
> decoded, and a tiny IP-query protocol lets the host discover the device.

[![Python](https://img.shields.io/badge/python-3.9%2B-blue.svg)](https://python.org)
[![License](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](../LICENSE)

---

## 目录

- [它做什么](#它做什么)
- [文件](#文件)
- [安装](#安装)
- [运行](#运行)
- [三种输入通道](#三种输入通道)
- [配置](#配置)
- [开机自启](#开机自启)
- [IP 发现协议](#ip-发现协议)
- [性能与调优](#性能与调优)
- [安全说明](#安全说明)
- [测试](#测试)
- [故障排查](#故障排查)

---

## 它做什么

LUMORA 的显示链路是「内容端 → 共享内存 → 驱动」。树莓派上的驱动
（[`firmware/`](../firmware/README.md)）只负责把共享内存扫描到旋转的 LED 面板上，
它不知道数据是怎么来的。`lumora_receiver.py` 就是中间那层：

```
PC (LUMORA Studio)                       Raspberry Pi 4B
┌──────────────────┐   TCP 22104    ┌─────────────────────────┐
│  体素化 + gzip    │ ─────────────▶ │ lumora_receiver.py       │
└──────────────────┘                │  ├─ TCP server           │
        USB 串口  ─────────────────▶ │  ├─ Serial reader        │──▶ /dev/shm/
        SCP 文件  ─────────────────▶ │  └─ File watcher         │    vortex_double_buffer
                                    └─────────────────────────┘         │
                                                                        ▼
                                                              vortex 驱动 → LED
```

特点：

- **三通道并行**：TCP、USB 串口、文件监控可以同时开启，谁先到就显示谁。
- **协议完整**：单帧、多帧动画（`.vanim`）、IP 查询/应答都支持。
- **压缩自适应**：自动识别 gzip、LZ4、原始字节。
- **容错**：TCP 断线自动回收，串口掉线自动重连，字节流中丢失同步字能重新对齐。
- **可观测**：每帧打印点数/字节数，每 10 秒打印一次吞吐统计。

> 本文件是对上游 `pointvision.py` 的重写：上游版本用
> `ctypes` 结构体直接索引 `buffer.buffers[page]`（在 ctypes 里这取到的是一个
> **字节**而不是一页），并把视图 reshape 成 `(128,128,64)`，在 64³ 机型上
> 会写坏内存。这里按 524,296 字节的线性布局重新实现，并补上了动画与串口通道。

---

## 文件

| 文件 | 作用 |
|------|------|
| `lumora_receiver.py` | 主程序：TCP / Serial / FileWatch → 共享内存 |
| `tools/test_pattern.py` | 测试图案（wheel / grid / axes / cube），验证显示链路 |
| `tools/load_vox.py` | 独立工具：把 `.vox.gz` 文件加载进共享内存（调试用） |
| `systemd/lumora-driver.service` | 开机自启：先跑驱动 |
| `systemd/lumora-receiver.service` | 开机自启：再跑接收器 |
| `tests/` | 协议、共享内存、测试图案单元测试（17 项） |
| `requirements.txt` | Python 依赖 |

---

## 安装

假设你已经把仓库放到 `/opt/lumora`（推荐布局，systemd 单元按此路径写）：

```bash
sudo mkdir -p /opt/lumora
sudo git clone https://github.com/Jake-Ranch/LUMORA.git /opt/lumora

# Python 依赖
sudo apt update
sudo apt install -y python3-numpy python3-serial
# 可选：LZ4 解压
sudo pip3 install lz4
```

先按 [firmware/README.md](../firmware/README.md) 编译并跑通驱动，
确认 `/dev/shm/vortex_double_buffer` 已经存在：

```bash
sudo /opt/lumora/firmware/build/vortex &
ls -l /dev/shm/vortex_double_buffer    # 应该是 524296 字节
```

---

## 运行

```bash
sudo python3 /opt/lumora/pi/lumora_receiver.py
```

从 PC 端发一帧（LUMORA Studio 的「TCP发送」），终端应出现：

```
[SHM] Opened: /dev/shm/vortex_double_buffer (524,296 bytes)
[TCP] Listening on 0.0.0.0:22104 (0x5658)
[TCP] Client connected: 192.168.1.10:52344
[12:00:01] [TCP] Frame: 12,243/12,243 voxels | 17,210B | 2,430 KB/s
```

看到 `Frame: ... voxels` 就说明链路通了。按 `Ctrl+C` 退出。

---

## 三种输入通道

### 1. TCP（默认开启）

监听 `0.0.0.0:22104`。协议见 [docs/protocol.md](../docs/protocol.md)。

- 单帧：`MAGIC(0xFFFFFFFF) + len(BE u32) + gzip((N,4) uint8)`
- 动画：`MAGIC_ANIM(0xFFFFFFFE) + hdr_len + JSON header + 拼接帧数据`
- 查询：`MAGIC_QUERY(0xFFFFFFFD)` → 设备回 `MAGIC_REPLY(0xFFFFFFFC) + JSON`

### 2. USB 串口（默认开启，自动探测）

PC 端把同一套帧格式从串口发出来。树莓派侧自动在 `/dev/ttyUSB*`、`/dev/ttyACM*`
中挑一个；也可以在配置区写死 `SERIAL_PORT`。

```bash
sudo python3 lumora_receiver.py     # 串口设备插上即可，无需参数
```

波特率默认 3 Mbps（`SERIAL_BAUD`）。长距离/劣质线材建议降到 1 Mbps。

### 3. 文件监控（默认关闭）

PC 端用 SSH/SCP 把 `.vox.gz` 传到设备，接收器检测到文件变化后自动加载。
适合调试和不支持长连接的场景。打开方式：

```python
ENABLE_WATCH = True
WATCH_DIR = "/home/pi/lumora/models/"
WATCH_FIXED_NAME = "current_model"
```

---

## 配置

所有可调项集中在 `lumora_receiver.py` 顶部的「用户配置区」，没有命令行参数：

| 配置 | 默认 | 说明 |
|------|------|------|
| `ENABLE_TCP` | `True` | TCP 服务器 |
| `ENABLE_SERIAL` | `True` | 串口读取 |
| `ENABLE_WATCH` | `False` | 文件监控 |
| `TCP_PORT` | `22104` | 与 PC 端 `DEFAULT_PORT` 一致 |
| `SERIAL_PORT` | `None` | `None` = 自动探测 |
| `SERIAL_BAUD` | `3000000` | 3 Mbps |
| `WATCH_DIR` | `/home/pi/lumora/models/` | 文件监控目录 |
| `SHM_PATH` | `/dev/shm/vortex_double_buffer` | **不要改**，由驱动创建 |
| `STATUS_INTERVAL` | `10.0` | 统计打印间隔（秒） |
| `MY_HOSTNAME` | `lumora-pi` | IP 查询应答里的设备名 |

改完重启接收器即可，不需要重新编译驱动。

---

## 开机自启

```bash
sudo cp /opt/lumora/pi/systemd/lumora-*.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now lumora-driver.service
sudo systemctl enable --now lumora-receiver.service
```

查看状态与日志：

```bash
systemctl status lumora-driver lumora-receiver
journalctl -u lumora-driver -f
journalctl -u lumora-receiver -f
```

> 注意：文件监控通道和「驱动 + 其他内容源」不要同时抢写。同一时刻只应有一个
> 程序翻页；接收器内部用的是同一把锁，但多个进程之间没有互斥。

---

## IP 发现协议

设备地址会变（DHCP），所以协议里留了一个极小的发现机制：

1. PC 向 `22104` 发送 8 字节：`MAGIC_QUERY(0xFFFFFFFD) + u32(0)`；
2. 设备回复：`MAGIC_REPLY(0xFFFFFFFC) + json_len(u32) + JSON`；
3. JSON 形如：

```json
{"hostname": "lumora-pi", "ips": ["192.168.1.42"], "timestamp": 1764547200.0}
```

串口通道也支持同样的查询。LUMORA Studio 的「测试」按钮走的就是这条链路。

---

## 性能与调优

以下为量级参考（Pi 4B + 64³，实际取决于点数与网络）：

| 环节 | 耗时 |
|------|------|
| gzip 解压 12k 点 | ~2 ms |
| 写入共享内存 + 翻页 | < 1 ms |
| TCP 回环传输 17 KB 帧 | ~1 ms |
| 稳定帧率（含 PC 端体素化） | 15–30 fps |

调优建议：

- **点数太多**时先降体素密度，而不是加压缩级别。64³ 最多 262,144 个格点，
  实际有效体素通常 5,000–30,000。
- gzip 级别保持 6；更高只会增加 PC 端 CPU，对 17 KB 的帧几乎没有收益。
- 串口 3 Mbps 下，17 KB 的帧约 45 ms，理论上限约 22 fps；实际受 USB 缓冲影响会更低。
- 接收器单线程写共享内存、每连接一个线程；主要开销在解压，锁竞争可以忽略。

---

## 安全说明

- 协议**没有认证和加密**，任何能访问 22104 端口的人都能改显示内容。
  只在可信局域网使用，不要把端口映射到公网。
- 接收器需要 root（要写驱动创建的共享内存），因此不要在它旁边跑不可信脚本。
- 不要在本文件里写死密码；LUMORA Studio 的 SSH 通道支持密钥认证，
  推荐用 `ssh-copy-id` 配好免密登录。

---

## 测试

```bash
cd /opt/lumora
python3 -m pytest -q pi/tests
```

- 协议测试（7 项）在任何平台都能跑；
- 共享内存测试（3 项）只在 Linux 上跑，会验证翻页、坐标映射和越界过滤。

---

## 故障排查

| 现象 | 原因 | 处理 |
|------|------|------|
| `共享内存文件 ... 不存在` | 驱动没启动 | 先 `sudo ./firmware/build/vortex` |
| TCP 连不上 | 防火墙 / IP 错 / 端口占用 | `sudo ss -lntp \| grep 22104`；检查 PC 端主机地址 |
| 有 `Frame` 日志但屏幕全黑 | 驱动未运行 / 面板接线 / 零点 | 先跑 `firmware/python/colourwheel.py` |
| 串口一直重连 | 设备被别的程序占用 / 波特率不符 | `sudo lsof /dev/ttyUSB0`；对齐 PC 端波特率 |
| `Received LZ4 data but lz4 module not installed` | PC 端开了 LZ4 | `sudo pip3 install lz4` |
| 退出时 `BufferError` | 旧版本释放顺序问题 | 已在当前版本修复（先释放 ctypes 视图再关 mmap） |
| 帧率低 / 卡顿 | 点数过多 / 串口太慢 | 降密度；改用 TCP/USB 3 Mbps |
