#!/usr/bin/env python3
"""
lumora_receiver.py — LUMORA 树莓派端统一体素接收器 (三合一)
==========================================================
同时监听 TCP / USB串口 / 文件目录，接收 PC 端发来的体素数据，
自动写入 Vortex 共享内存缓冲区。

协议格式 (与 PC 端 core/protocol.py 一致):
  单帧: [MAGIC 4B 0xFFFFFFFF] [payload_len 4B BE] [gzip(voxel_data)]
  动画: [MAGIC_ANIM 4B 0xFFFFFFFE] [header_len 4B BE] [JSON header] [frames...]
  查询: [MAGIC_QUERY 4B 0xFFFFFFFD] → 回复 [MAGIC_REPLY 4B 0xFFFFFFFC] [json_len 4B] [JSON]

三种监听通道同时运行:
  1. TCP Server   — 监听 0.0.0.0:22104，接收 TCP 直连数据
  2. Serial Reader — 读取 /dev/ttyUSB0，接收 USB 串口数据
  3. File Watcher  — 监控目录，自动加载新的 .vox.gz 文件

用法 (全部硬编码配置，零命令行参数):
  sudo python3 lumora_receiver.py

开机自启 (systemd):
  sudo nano /etc/systemd/system/vortex-receiver.service
  见文件末尾注释

依赖:
  sudo apt install python3-numpy python3-pip
  pip3 install pyserial lz4

与 PC 端配合:
  PC 端 VoxelSlicer (main.py) → core/network.py
    ├── VortexSender  → TCP 22104 → 本脚本 TCP Server
    ├── SerialSender  → USB 串口 → 本脚本 Serial Reader
    └── SSHSender     → SCP 文件 → 本脚本 File Watcher
"""

import sys
import os
import struct
import gzip
import mmap
import ctypes
import time
import json
import socket
import select
import threading
import subprocess
from pathlib import Path

import numpy as np

# ── 可选依赖 ──
try:
    import serial
    import serial.tools.list_ports
    HAS_SERIAL = True
except ImportError:
    HAS_SERIAL = False
    print("[WARN] pyserial not installed — Serial mode disabled")
    print("       pip3 install pyserial")

try:
    import lz4.frame
    HAS_LZ4 = True
except ImportError:
    HAS_LZ4 = False
    print("[INFO] lz4 not installed — LZ4 decompression disabled")
    print("       pip3 install lz4  (optional, for faster decompression)")


# ═══════════════════════════════════════════════════════════════════════════
# 【用户配置区】—— 修改此区域以适配你的硬件，无需命令行参数
# ═══════════════════════════════════════════════════════════════════════════

# ── 监听模式 ──
ENABLE_TCP    = True          # TCP 服务器 (接收 PC 端 VortexSender)
ENABLE_SERIAL = True          # USB 串口 (接收 PC 端 SerialSender)
ENABLE_WATCH  = False         # 文件监控 (接收 PC 端 SSHSender 的 SCP 文件)

# ── TCP 配置 ──
TCP_HOST      = "0.0.0.0"     # 监听所有网卡接口
TCP_PORT      = 22104         # 0x5658，与 PC 端 DEFAULT_PORT 一致
TCP_BACKLOG   = 5             # 最大等待连接数
TCP_TIMEOUT   = 30.0          # 客户端空闲超时 (秒)

# ── 串口配置 ──
SERIAL_PORT   = None          # 串口设备路径，None=自动检测
                              # 手动指定示例: "/dev/ttyUSB0", "/dev/ttyACM0"
SERIAL_BAUD   = 3000000       # 波特率 3 Mbps
SERIAL_TIMEOUT = 2.0          # 串口读取超时 (秒)

# ── 文件监控配置 ──
WATCH_DIR        = "/home/pi/lumora/models/"
WATCH_FIXED_NAME = "current_model"               # 固定文件名 (配合PC端固定命名)
WATCH_INTERVAL   = 0.5                           # 轮询间隔 (秒)

# ── 共享内存 ──
SHM_PATH = "/dev/shm/vortex_double_buffer"

# ── 统计日志间隔 ──
STATUS_INTERVAL = 10.0         # 每 N 秒打印一次状态汇总

# ── 本机标识 (用于 IP 查询应答) ──
MY_HOSTNAME = "lumora-pi"


# ═══════════════════════════════════════════════════════════════════════════
# 协议常量 (与 PC 端 voxel_slicer_config.py 保持一致)
# ═══════════════════════════════════════════════════════════════════════════

VOXELS_X = 64
VOXELS_Y = 64
VOXELS_Z = 64
VOXELS_COUNT = VOXELS_X * VOXELS_Y * VOXELS_Z   # 262,144
BUF_SIZE     = VOXELS_COUNT * 2 + 8              # 524,296 bytes

MAGIC        = b'\xff\xff\xff\xff'   # 单帧
MAGIC_ANIM   = b'\xff\xff\xff\xfe'   # 多帧动画
MAGIC_QUERY  = b'\xff\xff\xff\xfd'   # IP 查询请求 (PC → Pi)
MAGIC_REPLY  = b'\xff\xff\xff\xfc'   # IP 查询应答 (Pi → PC)

# LZ4 frame magic: 0x04 0x22 0x4D 0x18
LZ4_MAGIC = b'\x04\x22\x4d\x18'


# ═══════════════════════════════════════════════════════════════════════════
# 工具函数
# ═══════════════════════════════════════════════════════════════════════════

def timestamp():
    """返回当前时间戳字符串，用于日志."""
    return time.strftime("%H:%M:%S", time.localtime())


def get_local_ips():
    """获取本机所有非回环 IPv4 地址.

    Returns:
        list of str: 例如 ["192.168.1.42", "192.168.1.5"]
    """
    ips = []
    try:
        # 方法1: 使用 socket + ioctl (Linux)
        import fcntl
        import struct as _struct
        for ifname in os.listdir('/sys/class/net/'):
            if ifname == 'lo':
                continue
            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                ip = _struct.unpack(
                    '16s',
                    fcntl.ioctl(
                        sock.fileno(), 0x8915,  # SIOCGIFADDR
                        _struct.pack('256s', ifname[:15].encode())
                    )[20:24]
                )[0].decode('utf-8').split('\x00')[0]
                sock.close()
                if ip and ip != '127.0.0.1':
                    ips.append(ip)
            except Exception:
                pass
    except Exception:
        pass

    # 方法2: 回退 (socket.connect 不实际发包)
    if not ips:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(('8.8.8.8', 80))
            ips.append(s.getsockname()[0])
            s.close()
        except Exception:
            ips.append('127.0.0.1')

    return ips


def decompress(data):
    """自动检测压缩格式并解压.

    支持: gzip, LZ4, raw (未压缩回退)

    Args:
        data: bytes, 压缩后的数据

    Returns:
        bytes, 解压后的数据
    """
    # 检测 gzip magic: 0x1f 0x8b
    if len(data) >= 2 and data[:2] == b'\x1f\x8b':
        return gzip.decompress(data)

    # 检测 LZ4 frame magic: 0x04 0x22 0x4D 0x18
    if len(data) >= 4 and data[:4] == LZ4_MAGIC:
        if HAS_LZ4:
            return lz4.frame.decompress(data)
        else:
            raise RuntimeError("Received LZ4 data but lz4 module not installed")

    # 回退: 先试 gzip，再试 LZ4，最后当 raw 数据
    try:
        return gzip.decompress(data)
    except Exception:
        pass

    if HAS_LZ4:
        try:
            return lz4.frame.decompress(data)
        except Exception:
            pass

    # 最终回退: 假设是未压缩的原始数据
    return data


def decompress_to_points(data):
    """解压并转换为 (N,4) uint8 体素数组.

    Args:
        data: bytes, 压缩后的数据

    Returns:
        np.ndarray shape (N,4), dtype uint8
    """
    raw = decompress(data)
    return np.frombuffer(raw, dtype=np.uint8).reshape(-1, 4)


# ═══════════════════════════════════════════════════════════════════════════
# SharedMemBuffer — 双缓冲共享内存管理器
# 与 vortex 驱动、pointvision.py、load_vox.py 兼容
# ═══════════════════════════════════════════════════════════════════════════

class SharedMemBuffer:
    """Vortex double-buffer shared memory manager.

    线程安全: write_points() 内部是原子的 page-flip 操作。
    """

    def __init__(self, shm_path=SHM_PATH):
        self.shm_path = shm_path
        self._lock = threading.Lock()
        self._shm_fd = None
        self._shm_mm = None
        self._buffer = None
        self._opened = False

    def open(self):
        """打开共享内存."""
        if self._opened:
            return
        if not os.path.exists(self.shm_path):
            raise FileNotFoundError(
                f"共享内存文件 {self.shm_path} 不存在。\n"
                f"请确保 vortex 驱动正在运行 (sudo ./vortex)。"
            )
        self._shm_fd = os.open(self.shm_path, os.O_RDWR)
        self._shm_mm = mmap.mmap(
            self._shm_fd, BUF_SIZE,
            mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE
        )
        self._buffer = (ctypes.c_uint8 * BUF_SIZE).from_buffer(self._shm_mm)
        self._opened = True
        print(f"[SHM] Opened: {self.shm_path} ({BUF_SIZE:,} bytes)")

    def close(self):
        """关闭共享内存.

        注意释放顺序: 先丢掉 ctypes 视图 (它持有 mmap 的导出缓冲区),
        再关闭 mmap, 否则 Python 会抛 ``BufferError: cannot close exported
        pointers exist``。旧版本在 Ctrl+C 退出时会因此打一条异常堆栈。
        """
        self._opened = False
        self._buffer = None          # must be released before the mmap is closed
        if self._shm_mm is not None:
            try:
                self._shm_mm.close()
            except BufferError:
                pass
            self._shm_mm = None
        if self._shm_fd is not None:
            try:
                os.close(self._shm_fd)
            except OSError:
                pass
            self._shm_fd = None

    def write_points(self, points):
        """将 (N,4) uint8 体素点云写入后台缓冲区并翻页.

        Args:
            points: np.ndarray shape (N,4), dtype uint8, columns [x, y, z, rgb332]

        Returns:
            int: 写入的有效体素数
        """
        if points.shape[1] != 4:
            raise ValueError(f"Invalid point cloud shape: {points.shape}, expected (N, 4)")

        with self._lock:
            # 获取后台缓冲页
            active_page = self._buffer[VOXELS_COUNT * 2]
            page = 1 - active_page
            page_offset = page * VOXELS_COUNT

            # 清空后台缓冲页
            ctypes.memset(
                ctypes.addressof(self._buffer) + page_offset,
                0, VOXELS_COUNT
            )

            # 映射为 3D 体素数组: voxels[y, x, z] = color
            voxels = np.ctypeslib.as_array(
                (ctypes.c_uint8 * VOXELS_COUNT).from_address(
                    ctypes.addressof(self._buffer) + page_offset
                )
            ).reshape(VOXELS_Y, VOXELS_X, VOXELS_Z)

            x = points[:, 0]
            y = points[:, 1]
            z = points[:, 2]
            pix = points[:, 3]

            # 过滤越界点并写入
            valid = (x < VOXELS_X) & (y < VOXELS_Y) & (z < VOXELS_Z)
            voxels[y[valid], x[valid], z[valid]] = pix[valid]

            # 翻页 → vortex 驱动开始渲染新帧
            self._buffer[VOXELS_COUNT * 2] = page

            return valid.sum()


# ═══════════════════════════════════════════════════════════════════════════
# ChannelStats — 各通道统计
# ═══════════════════════════════════════════════════════════════════════════

class ChannelStats:
    """线程安全的通道统计计数器."""

    def __init__(self, name):
        self.name = name
        self._lock = threading.Lock()
        self.frame_count = 0
        self.total_voxels = 0
        self.total_bytes = 0
        self.start_time = time.time()
        self.last_frame_time = 0

    def record(self, voxel_count, byte_count):
        """记录一帧."""
        with self._lock:
            self.frame_count += 1
            self.total_voxels += voxel_count
            self.total_bytes += byte_count
            self.last_frame_time = time.time()

    def snapshot(self):
        """获取统计快照."""
        with self._lock:
            elapsed = max(time.time() - self.start_time, 0.001)
            return {
                'name': self.name,
                'frames': self.frame_count,
                'voxels': self.total_voxels,
                'bytes': self.total_bytes,
                'elapsed': elapsed,
                'bps': self.total_bytes / elapsed,
                'fps': self.frame_count / elapsed,
            }


# ═══════════════════════════════════════════════════════════════════════════
# 帧解析器 — 从字节流中提取帧/动画/IP查询
# ═══════════════════════════════════════════════════════════════════════════

class FrameParser:
    """从字节流中同步并解析协议帧.

    支持: 单帧(MAGIC)、多帧动画(MAGIC_ANIM)、IP查询(MAGIC_QUERY)
    """

    def __init__(self):
        self._buffer = bytearray()

    def feed(self, data):
        """喂入原始字节，返回解析出的帧列表.

        Args:
            data: bytes, 新到达的原始数据

        Returns:
            list of (magic_type, payload_bytes)
            magic_type: 'frame' | 'anim' | 'query'
        """
        self._buffer.extend(data)
        frames = []

        while True:
            # 查找同步字
            idx = -1
            for i in range(len(self._buffer) - 3):
                tail = bytes(self._buffer[i:i + 4])
                if tail in (MAGIC, MAGIC_ANIM, MAGIC_QUERY):
                    idx = i
                    break

            if idx < 0:
                # 没有找到同步字，保留最后 3 字节等待更多数据
                if len(self._buffer) > 3:
                    self._buffer = self._buffer[-3:]
                break

            # 丢弃同步字之前的垃圾字节
            if idx > 0:
                print(f"[WARN] Skipped {idx} bytes before sync")
                self._buffer = self._buffer[idx:]

            if len(self._buffer) < 8:
                # 不够读 payload_len，等更多数据
                break

            magic_type = {
                MAGIC: 'frame',
                MAGIC_ANIM: 'anim',
                MAGIC_QUERY: 'query',
            }.get(bytes(self._buffer[:4]), None)

            payload_len = struct.unpack('!I', bytes(self._buffer[4:8]))[0]

            # IP 查询请求没有 payload，直接处理
            if magic_type == 'query':
                frames.append(('query', b''))
                self._buffer = self._buffer[8:]
                continue

            # 检查 payload 长度合理性
            if payload_len == 0 or payload_len > 200 * 1024 * 1024:  # 200MB 上限
                print(f"[WARN] Abnormal payload length: {payload_len}, skipping sync byte")
                self._buffer = self._buffer[1:]
                continue

            total_needed = 8 + payload_len
            if len(self._buffer) < total_needed:
                # 不够读完整 payload，等更多数据
                break

            # 提取 payload
            payload = bytes(self._buffer[8:total_needed])
            frames.append((magic_type, payload))
            self._buffer = self._buffer[total_needed:]

        # 防止缓冲区无限增长
        if len(self._buffer) > 1024 * 1024:  # 1MB
            self._buffer = self._buffer[-1024:]

        return frames


# ═══════════════════════════════════════════════════════════════════════════
# 数据处理器 — 解压 + 写入共享内存
# ═══════════════════════════════════════════════════════════════════════════

class DataProcessor:
    """处理解析后的帧数据，解压并写入共享内存."""

    def __init__(self, shm, stats_tcp, stats_serial, stats_watch):
        self.shm = shm
        self.stats = {
            'tcp': stats_tcp,
            'serial': stats_serial,
            'watch': stats_watch,
        }

    def process_frame(self, payload, channel='tcp'):
        """处理单帧: 解压 → 写入 SHM → 更新统计.

        Args:
            payload: bytes, 压缩的体素数据
            channel: 'tcp' | 'serial' | 'watch'

        Returns:
            (voxel_count, total_count): 有效体素数和总点数
        """
        try:
            points = decompress_to_points(payload)
            count = self.shm.write_points(points)
            self.stats[channel].record(count, len(payload))
            return count, len(points)
        except Exception as e:
            print(f"[{timestamp()}] [{channel.upper()}] Decompress/write error: {e}")
            return 0, 0

    def process_animation(self, payload, channel='tcp'):
        """处理多帧动画包.

        Args:
            payload: bytes, 完整的动画协议包 (含 header)
            channel: 'tcp' | 'serial' | 'watch'

        Returns:
            int: 成功处理的帧数
        """
        try:
            header_len = struct.unpack('!I', payload[:4])[0]
            header = json.loads(payload[4:4 + header_len].decode('utf-8'))
            all_raw = payload[4 + header_len:]

            num_frames = header.get('num_frames', 0)
            fps = header.get('fps', 0)
            offsets = header.get('frame_offsets', [])

            print(f"[{timestamp()}] [{channel.upper()}] ANIM: {num_frames} frames @ {fps} fps, {len(all_raw):,} bytes")

            processed = 0
            for i, off in enumerate(offsets):
                if i == len(offsets) - 1:
                    end = len(all_raw)
                else:
                    end = offsets[i + 1]
                frame_data = all_raw[off:end]
                count, total = self.process_frame(frame_data, channel)

                if i % 20 == 0 or i == num_frames - 1:
                    print(f"  [{i + 1}/{num_frames}] {count:,}/{total:,} voxels")

                processed += 1

            print(f"[{timestamp()}] [{channel.upper()}] ANIM: {processed} frames loaded")
            return processed

        except Exception as e:
            print(f"[{timestamp()}] [{channel.upper()}] Animation parse error: {e}")
            import traceback
            traceback.print_exc()
            return 0


# ═══════════════════════════════════════════════════════════════════════════
# TCP Server (修复 pointvision.py 的所有 Bug)
# ═══════════════════════════════════════════════════════════════════════════

class TcpServer:
    """多线程 TCP 服务器，监听 PC 端 VortexSender 的连接.

    与 pointvision.py 的区别:
      - 使用 threading + socket + select (不是 asyncio)，更稳定
      - 正确共享 Processor 和 Stats
      - 支持多个客户端同时连接 (每个客户端独立线程)
      - 正确处理 MAGIC_ANIM 动画协议
      - 自动断线重连
    """

    def __init__(self, host=TCP_HOST, port=TCP_PORT, processor=None):
        self.host = host
        self.port = port
        self.processor = processor
        self._server_sock = None
        self._running = False
        self._client_threads = []

    def start(self):
        """启动 TCP 服务器 (后台线程)."""
        self._running = True
        self._server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server_sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        self._server_sock.bind((self.host, self.port))
        self._server_sock.listen(TCP_BACKLOG)
        self._server_sock.settimeout(1.0)  # 允许定期检查 _running 标志

        print(f"[TCP] Listening on {self.host}:{self.port} (0x{self.port:04X})")

        accept_thread = threading.Thread(target=self._accept_loop, daemon=True, name="tcp-accept")
        accept_thread.start()

    def stop(self):
        """停止 TCP 服务器."""
        self._running = False
        if self._server_sock:
            try:
                self._server_sock.close()
            except Exception:
                pass
            self._server_sock = None

    def _accept_loop(self):
        """接受连接的主循环."""
        while self._running:
            try:
                client_sock, addr = self._server_sock.accept()
                print(f"[TCP] Client connected: {addr[0]}:{addr[1]}")
                t = threading.Thread(
                    target=self._handle_client,
                    args=(client_sock, addr),
                    daemon=True,
                    name=f"tcp-{addr[0]}"
                )
                t.start()
                self._client_threads.append(t)
            except socket.timeout:
                continue
            except Exception as e:
                if self._running:
                    print(f"[TCP] Accept error: {e}")
                    time.sleep(1)

    def _handle_client(self, sock, addr):
        """处理单个客户端连接."""
        sock.settimeout(TCP_TIMEOUT)
        parser = FrameParser()
        t0 = time.time()
        bytes_total = 0

        try:
            while self._running:
                # 使用 select 等待数据
                readable, _, errored = select.select([sock], [], [sock], 1.0)
                if errored:
                    break
                if not readable:
                    continue

                try:
                    data = sock.recv(65536)
                except ConnectionError:
                    break
                except socket.timeout:
                    continue

                if not data:
                    break  # 客户端正常断开

                bytes_total += len(data)
                frames = parser.feed(data)

                for magic_type, payload in frames:
                    # 检查是否是 IP 查询
                    if magic_type == 'query':
                        self._handle_ip_query(sock)
                        continue

                    if magic_type == 'frame':
                        count, total = self.processor.process_frame(payload, 'tcp')
                        elapsed = time.time() - t0
                        bps = bytes_total / elapsed if elapsed > 0 else 0
                        if count > 0:
                            print(f"[{timestamp()}] [TCP] Frame: {count:,}/{total:,} voxels | "
                                  f"{len(payload)}B | {bps/1024:.0f} KB/s")
                    elif magic_type == 'anim':
                        self.processor.process_animation(payload, 'tcp')

        except Exception as e:
            print(f"[TCP] Client {addr[0]}:{addr[1]} error: {e}")
        finally:
            try:
                sock.close()
            except Exception:
                pass
            elapsed = time.time() - t0
            print(f"[TCP] Client {addr[0]}:{addr[1]} disconnected "
                  f"(transferred {bytes_total:,} bytes in {elapsed:.1f}s)")

    def _handle_ip_query(self, sock):
        """响应 IP 查询: 发送本机所有 IP 地址."""
        try:
            ips = get_local_ips()
            reply_data = json.dumps({
                'hostname': MY_HOSTNAME,
                'ips': ips,
                'timestamp': time.time(),
            }).encode('utf-8')

            sock.sendall(MAGIC_REPLY + struct.pack('!I', len(reply_data)) + reply_data)
            print(f"[TCP] IP query answered: {ips}")
        except Exception as e:
            print(f"[TCP] IP query reply error: {e}")


# ═══════════════════════════════════════════════════════════════════════════
# Serial Reader (从 serial_receiver.py 移植)
# ═══════════════════════════════════════════════════════════════════════════

class SerialReader:
    """USB 串口读取器，接收 PC 端 SerialSender 的数据.

    自动检测 USB 串口设备，支持断线重连。
    """

    def __init__(self, port=None, baudrate=SERIAL_BAUD, timeout=SERIAL_TIMEOUT,
                 processor=None):
        self.port = port
        self.baudrate = baudrate
        self.timeout = timeout
        self.processor = processor
        self._ser = None
        self._running = False

    def _detect_port(self):
        """自动检测最可能的 USB 串口."""
        if not HAS_SERIAL or not hasattr(serial.tools, 'list_ports'):
            return None

        # 优先匹配已知 USB 串口芯片
        usb_keywords = (
            'cp210', 'ch340', 'ch341', 'ft232', 'ftdi', 'pl230',
            'usb', 'acm', 'ttyusb', 'arduino', 'serial',
        )
        for p in serial.tools.list_ports.comports():
            name_lower = (p.device + p.description).lower()
            if any(kw in name_lower for kw in usb_keywords):
                return p.device

        # 回退: 第一个非 ttySx 端口
        for p in serial.tools.list_ports.comports():
            if 'ttyUSB' in p.device or 'ttyACM' in p.device:
                return p.device

        return None

    def start(self):
        """启动串口读取 (后台线程)."""
        self._running = True
        thread = threading.Thread(target=self._read_loop, daemon=True, name="serial-reader")
        thread.start()

    def stop(self):
        """停止串口读取."""
        self._running = False
        self._close_serial()

    def _open_serial(self):
        """打开串口."""
        port = self.port
        if port is None:
            port = self._detect_port()
            if port is None:
                print(f"[SERIAL] No USB serial device found, will retry...")
                return False

        try:
            self._ser = serial.Serial(
                port,
                baudrate=self.baudrate,
                timeout=self.timeout,
                write_timeout=self.timeout,
            )
            self.port = port  # 记住检测到的端口
            print(f"[SERIAL] {port} @ {self.baudrate:,} bps — open")
            return True
        except Exception as e:
            print(f"[SERIAL] Cannot open {port}: {e}")
            return False

    def _close_serial(self):
        """关闭串口."""
        if self._ser and self._ser.is_open:
            try:
                self._ser.close()
            except Exception:
                pass
            print(f"[SERIAL] {self.port} closed")
        self._ser = None

    def _read_exact(self, n):
        """从串口读取恰好 n 字节 (带超时)."""
        buf = bytearray()
        deadline = time.time() + self.timeout
        while len(buf) < n:
            chunk = self._ser.read(n - len(buf))
            if not chunk:
                if time.time() > deadline:
                    return None
                continue
            buf.extend(chunk)
        return bytes(buf)

    def _read_loop(self):
        """串口读取主循环."""
        # 等待共享内存就绪
        time.sleep(1)

        while self._running:
            # 尝试打开串口
            if self._ser is None or not self._ser.is_open:
                if not self._open_serial():
                    time.sleep(3)  # 3秒后重试
                    continue

            try:
                parser = FrameParser()
                last_frame_time = time.time()

                while self._running:
                    # 逐字节扫描同步字 (串口数据流可能从中间开始)
                    sync = bytearray()
                    sync_deadline = time.time() + self.timeout * 3

                    # 扫描同步字
                    magic_type = None
                    while True:
                        b = self._ser.read(1)
                        if not b:
                            if time.time() > sync_deadline:
                                break
                            continue
                        sync.append(b[0])

                        if len(sync) >= 4:
                            tail = bytes(sync[-4:])
                            if tail == MAGIC:
                                magic_type = 'frame'
                                break
                            elif tail == MAGIC_ANIM:
                                magic_type = 'anim'
                                break
                            elif tail == MAGIC_QUERY:
                                magic_type = 'query'
                                break

                        if len(sync) > 1024:
                            sync = sync[-4:]

                    if magic_type is None:
                        # 超时无数据，正常空闲状态
                        continue

                    # 读取 payload 长度
                    len_bytes = self._read_exact(4)
                    if len_bytes is None:
                        print(f"[SERIAL] Timeout reading payload length")
                        continue

                    payload_len = struct.unpack('!I', len_bytes)[0]

                    if payload_len == 0 or payload_len > 200 * 1024 * 1024:
                        print(f"[SERIAL] Abnormal payload length: {payload_len}, skipping")
                        continue

                    # 处理 IP 查询
                    if magic_type == 'query':
                        self._handle_serial_query(payload_len)
                        continue

                    # 读取 payload
                    payload = self._read_exact(payload_len)
                    if payload is None:
                        print(f"[SERIAL] Timeout reading payload ({payload_len} bytes)")
                        continue

                    # 处理帧
                    if magic_type == 'frame':
                        count, total = self.processor.process_frame(payload, 'serial')
                        now = time.time()
                        if count > 0:
                            bps = payload_len / max(now - last_frame_time, 0.001)
                            print(f"[{timestamp()}] [SERIAL] Frame: {count:,}/{total:,} voxels | "
                                  f"{payload_len}B | {bps/1024:.0f} KB/s")
                        last_frame_time = now

                    elif magic_type == 'anim':
                        self.processor.process_animation(payload, 'serial')

            except serial.SerialException as e:
                print(f"[SERIAL] Error: {e}")
                self._close_serial()
                time.sleep(2)  # 等2秒后重连
            except Exception as e:
                print(f"[SERIAL] Unexpected error: {e}")
                import traceback
                traceback.print_exc()
                self._close_serial()
                time.sleep(2)

    def _handle_serial_query(self, payload_len):
        """通过串口响应 IP 查询."""
        try:
            if payload_len > 0:
                # 有些实现可能在查询中附带数据，跳过
                _ = self._read_exact(payload_len)

            ips = get_local_ips()
            reply_data = json.dumps({
                'hostname': MY_HOSTNAME,
                'ips': ips,
                'timestamp': time.time(),
            }).encode('utf-8')

            self._ser.write(MAGIC_REPLY + struct.pack('!I', len(reply_data)) + reply_data)
            self._ser.flush()
            print(f"[SERIAL] IP query answered via serial: {ips}")
        except Exception as e:
            print(f"[SERIAL] IP query reply error: {e}")


# ═══════════════════════════════════════════════════════════════════════════
# File Watcher (从 load_vox.py 移植)
# ═══════════════════════════════════════════════════════════════════════════

class FileWatcher:
    """监控目录中的 .vox.gz 文件变化，自动加载到共享内存.

    支持两种模式:
      - fixed: 只监控固定文件名 (current_model.vox.gz)
      - latest: 监控目录中最新文件
    """

    def __init__(self, watch_dir=WATCH_DIR, fixed_name=WATCH_FIXED_NAME,
                 interval=WATCH_INTERVAL, processor=None):
        self.watch_dir = watch_dir
        self.fixed_name = fixed_name
        self.interval = interval
        self.processor = processor
        self._running = False

    def start(self):
        """启动文件监控 (后台线程)."""
        self._running = True
        thread = threading.Thread(target=self._watch_loop, daemon=True, name="file-watcher")
        thread.start()

    def stop(self):
        """停止文件监控."""
        self._running = False

    def _load_file(self, filepath):
        """加载单个 .vox.gz 文件到共享内存.

        Returns:
            int: 加载的体素数
        """
        try:
            with open(filepath, 'rb') as f:
                data = f.read()
            count, total = self.processor.process_frame(data, 'watch')
            print(f"[{timestamp()}] [WATCH] Loaded {os.path.basename(filepath)}: "
                  f"{count:,}/{total:,} voxels ({len(data):,} bytes)")
            return count
        except Exception as e:
            print(f"[{timestamp()}] [WATCH] Error loading {filepath}: {e}")
            return 0

    def _watch_loop(self):
        """文件监控主循环."""
        target_file = os.path.join(self.watch_dir, self.fixed_name + '.vox.gz')
        last_mtime = 0
        last_size = 0

        print(f"[WATCH] Monitoring: {target_file}")
        print(f"[WATCH] Waiting for {self.fixed_name}.vox.gz updates...")

        # 启动时加载已有文件
        if os.path.exists(target_file):
            self._load_file(target_file)
            last_mtime = os.path.getmtime(target_file)
            last_size = os.path.getsize(target_file)

        while self._running:
            time.sleep(self.interval)

            if not os.path.exists(target_file):
                continue

            cur_mtime = os.path.getmtime(target_file)
            cur_size = os.path.getsize(target_file)

            if cur_mtime != last_mtime or cur_size != last_size:
                # SCP 可能还在写入中，短暂等待
                time.sleep(0.3)
                if os.path.exists(target_file):
                    cur_size = os.path.getsize(target_file)

                self._load_file(target_file)
                last_mtime = os.path.getmtime(target_file)
                last_size = os.path.getsize(target_file)


# ═══════════════════════════════════════════════════════════════════════════
# VortexReceiver — 三合一主控
# ═══════════════════════════════════════════════════════════════════════════

class LumoraReceiver:
    """三合一接收器主控 — TCP + Serial + FileWatch 同时运行."""

    def __init__(self):
        self.shm = SharedMemBuffer()
        self.stats = {
            'tcp': ChannelStats('TCP'),
            'serial': ChannelStats('Serial'),
            'watch': ChannelStats('Watch'),
        }
        self.processor = DataProcessor(
            self.shm, self.stats['tcp'], self.stats['serial'], self.stats['watch']
        )

        self.tcp_server = TcpServer(processor=self.processor) if ENABLE_TCP else None
        self.serial_reader = SerialReader(
            port=SERIAL_PORT, baudrate=SERIAL_BAUD,
            timeout=SERIAL_TIMEOUT, processor=self.processor
        ) if ENABLE_SERIAL else None
        self.file_watcher = FileWatcher(processor=self.processor) if ENABLE_WATCH else None

        self._running = False

    def start(self):
        """启动所有启用的通道."""
        self._running = True

        # 打开共享内存
        try:
            self.shm.open()
        except FileNotFoundError as e:
            print(f"\n{'='*60}")
            print(f"FATAL: {e}")
            print(f"Please start vortex driver first: sudo ./vortex")
            print(f"{'='*60}\n")
            sys.exit(1)

        # 打印启动信息
        print(f"\n{'='*60}")
        print(f"  LUMORA Receiver — 统一体素接收器")
        print(f"  {timestamp()} | Python {sys.version.split()[0]}")
        print(f"{'='*60}")
        print(f"  TCP Server:   {'ON' if ENABLE_TCP else 'OFF':>6}  "
              f"{TCP_HOST}:{TCP_PORT}")
        print(f"  Serial:       {'ON' if ENABLE_SERIAL else 'OFF':>6}  "
              f"{SERIAL_PORT or 'auto-detect'} @ {SERIAL_BAUD:,} bps")
        print(f"  File Watch:   {'ON' if ENABLE_WATCH else 'OFF':>6}  "
              f"{WATCH_DIR}")
        print(f"  Compression:  gzip + {'lz4' if HAS_LZ4 else 'lz4 (not installed)'}")
        print(f"  IP query:     MAGIC_QUERY on TCP + Serial")
        print(f"{'='*60}")
        print(f"  Local IPs:    {get_local_ips()}")
        print(f"  SHM:          {SHM_PATH}")
        print(f"{'='*60}\n")

        # 启动各通道
        if self.tcp_server:
            self.tcp_server.start()
        if self.serial_reader:
            self.serial_reader.start()
        if self.file_watcher:
            self.file_watcher.start()

        print(f"[MAIN] All channels started. Press Ctrl+C to stop.\n")

        # 主循环 — 定期打印状态
        last_status = time.time()
        try:
            while self._running:
                time.sleep(STATUS_INTERVAL)

                # 打印汇总状态
                print(f"\n{'─'*50}")
                print(f"  Status @ {timestamp()} (uptime {time.time()-self.stats['tcp'].start_time:.0f}s)")
                for key in ('tcp', 'serial', 'watch'):
                    s = self.stats[key].snapshot()
                    if s['frames'] > 0:
                        print(f"  [{s['name']:>6}] {s['frames']:5d} frames | "
                              f"{s['voxels']:>10,} voxels | "
                              f"{s['bytes']/1024:>8.1f} KB | "
                              f"{s['bps']/1024:>7.1f} KB/s | "
                              f"{s['fps']:.1f} fps")
                    else:
                        print(f"  [{s['name']:>6}] (idle)")
                print(f"{'─'*50}")

        except KeyboardInterrupt:
            print(f"\n[MAIN] Shutting down...")
        finally:
            self.stop()

    def stop(self):
        """停止所有通道."""
        self._running = False
        print(f"[MAIN] Stopping all channels...")

        if self.tcp_server:
            self.tcp_server.stop()
        if self.serial_reader:
            self.serial_reader.stop()
        if self.file_watcher:
            self.file_watcher.stop()

        self.shm.close()
        print(f"[MAIN] All stopped.")


# ═══════════════════════════════════════════════════════════════════════════
# 入口
# ═══════════════════════════════════════════════════════════════════════════

def main():
    """启动统一接收器."""
    receiver = LumoraReceiver()
    receiver.start()


if __name__ == '__main__':
    main()


# ═══════════════════════════════════════════════════════════════════════════
# 开机自启配置 (systemd service)
# ═══════════════════════════════════════════════════════════════════════════
#
# 创建服务文件:
#   sudo nano /etc/systemd/system/lumora-receiver.service
#
# 内容:
# ┌─────────────────────────────────────────────────────────────┐
# │ [Unit]                                                      │
# │ Description=LUMORA Receiver (TCP + Serial + File Watch)     │
# │ After=network.target multi-user.target                      │
# │                                                             │
# │ [Service]                                                   │
# │ Type=simple                                                 │
# │ User=root                                                   │
# │ WorkingDirectory=/home/pi/lumora                             │
# │ ExecStart=/usr/bin/python3 lumora_receiver.py               │
# │ Restart=always                                              │
# │ RestartSec=5                                                │
# │ StandardOutput=journal                                      │
# │ StandardError=journal                                       │
# │                                                             │
# │ [Install]                                                   │
# │ WantedBy=multi-user.target                                  │
# └─────────────────────────────────────────────────────────────┘
#
# 启用服务:
#   sudo systemctl daemon-reload
#   sudo systemctl enable lumora-receiver
#   sudo systemctl start lumora-receiver
#
# 查看状态:
#   sudo systemctl status lumora-receiver
#   journalctl -u lumora-receiver -f
