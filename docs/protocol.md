# LUMORA 体素传输协议 v1

> 本文件是协议的**权威定义**。PC 端（`host/core/protocol.py`）、树莓派端
> （`pi/lumora_receiver.py`）和固件（`firmware/src/platform/voxel.h`）都以此为准。
>
> **English**: A minimal, versioned protocol for streaming 64³ RGB332 voxel
> frames over TCP, USB serial or files. Big-endian lengths, gzip payloads,
> optional multi-frame animation packets, plus a tiny IP-discovery query.

[← 返回文档索引](README.md)

---

## 1. 数据模型

一帧是一个 `(N, 4)` 的 `uint8` 数组，按行优先连续排列：

```
byte 0: x    0..63
byte 1: y    0..63
byte 2: z    0..63      z = 63 是顶部
byte 3: rgb332
```

- `N` 是这一帧的有效体素数，最大 262,144（64³）。
- 同一坐标出现多次时，后写的覆盖先写的；接收端不要求去重。
- 颜色是 **RGB332**：`RRRGGGBB`，R 占 bit 7–5，G 占 bit 4–2，B 占 bit 1–0。
- 约定：纯黑（`0x00`）在发送前被替换为 `0x01`，避免「黑色 = 不显示」的实现差异。

### 坐标与显示

```
索引 = y * 4096 + x * 64 + z
numpy 视图: voxels.reshape(64, 64, 64)[y, x, z]
```

固件在扫描时做一次 `(VOXELS_Z-1) - row` 翻转，所以 `z = 63` 出现在物理顶部。
如果你的画面上下颠倒，先在内容端翻转 z（Studio 的「Z轴翻转」），不要改协议。

---

## 2. 传输通道

三种通道承载**完全相同**的帧字节流：

| 通道 | 默认 | 说明 |
|------|------|------|
| TCP | `0.0.0.0:22104`（`0x5658`） | 主机 → 设备，长连接或每帧短连接 |
| USB 串口 | 自动探测 `/dev/ttyUSB*`、`/dev/ttyACM*`，3 Mbps | 主机 → 设备，字节流 |
| 文件 | `/home/pi/lumora/models/current_model.vox.gz` | SCP 落盘，接收器监控变化 |

字节序统一 **big-endian**。所有长度字段都是 `u32`。

---

## 3. 单帧

```
┌────────────────┬─────────────────────┬──────────────────────────┐
│ MAGIC  4 B     │ payload_len  4 B BE │ payload (gzip)           │
│ FF FF FF FF    │ = len(gzip_data)    │ gzip(N*4 字节体素)        │
└────────────────┴─────────────────────┴──────────────────────────┘
```

- `payload` 必须是 gzip 流（`1F 8B`）。
- 解压后长度必须是 4 的倍数；接收端按 `(-1, 4)` reshape。
- 推荐压缩级别 6；一帧 12,000 点约 17 KB。

### 测试向量

体素 `[(1,2,3,4), (5,6,7,8)]`：

```
payload (28 B):
  1f 8b 08 00 00 00 00 00 00 0a 63 64 62 66 61 65 63 e7 00 00 c5 88 ca 3f 08 00 00 00

完整帧 (36 B):
  ff ff ff ff 00 00 00 1c
  1f 8b 08 00 00 00 00 00 00 0a 63 64 62 66 61 65 63 e7 00 00 c5 88 ca 3f 08 00 00 00
```

> gzip 的具体字节会随实现（压缩级别、OS 字段）变化，上面的向量用于**解码**验证；
> 实现方不应逐字节比对自己的压缩输出。

---

## 4. 多帧动画

用于文字滚动、角色动画等「预计算整段、设备端循环播放」的场景。

```
┌──────────────────┬──────────────────┬───────────────────┬────────────────────┐
│ MAGIC_ANIM  4 B  │ header_len  4 B  │ JSON header       │ frames (raw)       │
│ FF FF FF FE      │ BE               │ header_len 字节    │ 各帧直接拼接，不压缩 │
└──────────────────┴──────────────────┴───────────────────┴────────────────────┘
```

JSON header：

```json
{
  "num_frames": 60,
  "fps": 15.0,
  "frame_offsets": [0, 17120, 34008, ...],
  "voxel_grid": [64, 64, 64],
  "version": 1
}
```

- `frame_offsets[i]` 是第 i 帧相对 `frames` 起点的字节偏移。
- 第 i 帧长度 = `frame_offsets[i+1] - frame_offsets[i]`；最后一帧到结尾。
- 帧数据是**未压缩**的 `N*4` 字节；动画包整体不再 gzip。
- 接收端会逐帧写入共享内存，形成循环播放；播放期间新帧会打断当前动画。

### 测试向量（2 帧、每帧 2 个体素）

```
header (85 B):
  {"num_frames":2,"fps":15.0,"frame_offsets":[0,8],"voxel_grid":[64,64,64],"version":1}

包开头:
  ff ff ff fe 00 00 00 55 7b 22 6e 75 6d 5f 66 72 61 6d 65 73 22 3a 32 2c ...
```

---

## 5. IP 发现

设备地址经常变，协议留了一条极小的查询：

```
请求（8 B）:   FF FF FF FD | 00 00 00 00
应答       :   FF FF FF FC | json_len (4 B BE) | JSON
```

JSON 示例：

```json
{"hostname": "lumora-pi", "ips": ["192.168.1.42"], "timestamp": 1764547200.0}
```

- 请求的 4 字节长度字段固定为 0，接收端不读取 payload。
- 串口通道同样支持（按帧同步字扫描）。
- 主机拿到 IP 后即可切换到正常发送；这是可选的便利功能，不是必须。

---

## 6. 设备端共享内存

协议只负责把帧送到设备；设备内部通过一块 POSIX 共享内存与 LED 驱动解耦。

```
/dev/shm/vortex_double_buffer                     524,296 B
  +0        262,144   volume[0]
  +262,144  262,144   volume[1]
  +524,288        1   page              当前前台页 0/1
  +524,289        1   bits_per_channel  1..3（默认 2）
  +524,290        2   debug_flags
  +524,292        2   revolutions_per_minute   驱动写
  +524,294        2   microseconds_per_frame   驱动写
```

写入规则：

1. 读 `page`，目标页 = `1 - page`；
2. 把目标页清零；
3. 按 `y*4096 + x*64 + z` 写入颜色；
4. 最后把 `page` 改为目标页（这一写是唯一的「提交」动作）。

不要写前台页，也不要跨页写。驱动每转一圈读一次当前页。

---

## 7. 错误处理

| 情况 | 接收端行为 |
|------|-----------|
| 同步字前有垃圾字节 | 丢弃，重新对齐（记录 `[WARN] Skipped N bytes`） |
| `payload_len == 0` 或 > 200 MB | 丢弃该同步字，前进 1 字节重新扫描 |
| gzip 解压失败 | 丢弃该帧，打印错误，连接保持 |
| 数据长度不是 4 的倍数 | 丢弃该帧 |
| 客户端在帧中间断开 | 丢弃半帧，关闭连接 |
| 坐标越界（≥64） | 丢弃该体素，保留同帧其他体素 |
| 动画 header 解析失败 | 丢弃整个动画包 |

设计取舍：**不做重传、不做 ACK**。显示是「最新帧优先」的实时流，丢一帧的代价
远小于等待重传。需要可靠传输时用 SSH/SCP 通道或文件通道。

---

## 8. 实现清单

| 语言 | 文件 | 角色 |
|------|------|------|
| Python | [`host/core/protocol.py`](../host/core/protocol.py) | 打包 / 常量 |
| Python | [`host/core/network.py`](../host/core/network.py) | TCP / SSH / 串口发送 |
| Python | [`pi/lumora_receiver.py`](../pi/lumora_receiver.py) | 解析 + 写共享内存 |
| C | [`firmware/src/platform/voxel.h`](../firmware/src/platform/voxel.h) | 共享内存结构体定义 |
| C | [`firmware/src/driver/vortex.c`](../firmware/src/driver/vortex.c) | 扫描输出 |

最小 Python 发送端（无依赖）：

```python
import gzip, socket, struct
import numpy as np

pts = np.array([[32, 32, 32, 0b11100000]], dtype=np.uint8)
payload = gzip.compress(pts.tobytes(), compresslevel=6)
with socket.create_connection(("lumora.local", 22104), timeout=5) as s:
    s.sendall(b"\xff\xff\xff\xff" + struct.pack("!I", len(payload)) + payload)
```

最小 Python 接收端（只解析，不写共享内存）：

```python
import gzip, struct
import numpy as np

buf = bytearray()
def feed(chunk):
    """喂入 TCP 字节流，返回本批解析出的帧列表。"""
    buf.extend(chunk)
    frames = []
    while len(buf) >= 8:
        if bytes(buf[:4]) != b"\xff\xff\xff\xff":
            del buf[:1]
            continue
        n = struct.unpack("!I", bytes(buf[4:8]))[0]
        if n == 0 or n > 200 * 1024 * 1024 or len(buf) < 8 + n:
            break
        frames.append(np.frombuffer(gzip.decompress(bytes(buf[8:8 + n])), np.uint8).reshape(-1, 4))
        del buf[:8 + n]
    return frames
```

---

## 9. 版本与兼容

- `version` 字段当前为 `1`；新增字段必须保持向后兼容（接收端忽略未知字段）。
- 魔数不复用：`0xFFFFFFFF` 单帧、`0xFFFFFFFE` 动画、`0xFFFFFFFD` 查询、
  `0xFFFFFFFC` 应答。
- 网格尺寸不是协议的一部分：它由固件的 gadget 头文件决定，
  接收端从共享内存大小推导（524,296 B → 64³）。
