#!/usr/bin/env python3
"""
core/network.py — TCP / SSH / Serial 网络发送器
================================================
将体素数据通过 TCP、SSH/SCP 或 USB 串口发送到树莓派。

协议格式 (与 core/protocol.py 一致):
  [MAGIC 4B 0xFFFFFFFF] [payload_len 4B BE] [gzip(voxel_data)]

类:
  - VortexSender:  TCP 直连发送 (端口 22104)
  - SSHSender:     SSH/SCP 文件传输 + 远程加载
  - SerialSender:  USB 串口发送
"""

import os
import struct
import gzip
import socket
import time
import tempfile
import threading

import numpy as np

from voxel_slicer_config import (
    DEFAULT_HOST, DEFAULT_PORT,
    DEFAULT_SSH_HOST, DEFAULT_SSH_PORT,
    DEFAULT_SSH_USER, DEFAULT_SSH_PASS, DEFAULT_SSH_KEY_FILE,
    DEFAULT_REMOTE_PATH, DEFAULT_REMOTE_FILENAME,
    DEFAULT_SERIAL_PORT, DEFAULT_SERIAL_BAUD, DEFAULT_SERIAL_TIMEOUT,
    TCP_TIMEOUT, TCP_TEST_TIMEOUT, TCP_CHUNK_SIZE,
    SSH_TIMEOUT, SSH_TEST_TIMEOUT,
    SERIAL_CHUNK_SIZE,
    MAGIC, GZIP_COMPRESSLEVEL,
    VOXELS_X, VOXELS_Y, VOXELS_Z,
    SHM_VOXEL_COUNT, SHM_BUFFER_SIZE,
)

from core.protocol import pack_multiframe

__all__ = ['VortexSender', 'SSHSender', 'SerialSender']

# ── 可选依赖检测 ──
try:
    from scp import SCPClient
    import paramiko
    HAS_SSH = True
except ImportError:
    HAS_SSH = False

try:
    import serial
    HAS_SERIAL = True
except ImportError:
    HAS_SERIAL = False


# ═══════════════════════════════════════════════════════════════════════════
# VortexSender — TCP 直连
# ═══════════════════════════════════════════════════════════════════════════

class VortexSender:
    """通过 TCP 将体素数据发送到 Vortex 设备 (树莓派 pointvision.py)."""

    def __init__(self, host=DEFAULT_HOST, port=DEFAULT_PORT):
        self.host = host
        self.port = port

    def test_connection(self, timeout=TCP_TEST_TIMEOUT):
        """测试 TCP 连接是否可用.

        Returns:
            (ok: bool, error: str|None)
        """
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(timeout)
            sock.connect((self.host, self.port))
            sock.close()
            return True, None
        except Exception as e:
            return False, str(e)

    def send(self, points, progress_callback=None):
        """发送单帧体素数据.

        Args:
            points: (N,4) uint8 ndarray [x,y,z,rgb332]
            progress_callback: callable(pct, msg) 或 None
        """
        if points is None or len(points) == 0:
            raise ValueError("没有可发送的体素数据")

        raw_bytes = points.tobytes()
        compressed = gzip.compress(raw_bytes, compresslevel=GZIP_COMPRESSLEVEL)
        payload_len = len(compressed)

        if progress_callback:
            progress_callback(30, f"压缩完成 ({len(raw_bytes)} -> {payload_len} 字节)")

        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(TCP_TIMEOUT)
        try:
            sock.connect((self.host, self.port))
            sock.sendall(MAGIC + struct.pack('!I', payload_len))
            sent = 0
            while sent < payload_len:
                chunk = compressed[sent:sent + TCP_CHUNK_SIZE]
                sock.sendall(chunk)
                sent += TCP_CHUNK_SIZE
            if progress_callback:
                progress_callback(100, f"发送完成! {len(points):,} 个体素")
        finally:
            sock.close()

    def send_animation(self, frames, fps=15.0, progress_callback=None):
        """发送多帧动画.

        Args:
            frames: list of (N,4) uint8 ndarray
            fps: float, 播放帧率
        """
        if not frames:
            raise ValueError("没有可发送的帧数据")
        packed = pack_multiframe(frames, fps)
        self.send_raw(packed, progress_callback)

    def send_raw(self, data, progress_callback=None):
        """发送原始二进制数据 (已包含协议头).

        Args:
            data: bytes, 完整的协议包
        """
        compressed = gzip.compress(data, compresslevel=GZIP_COMPRESSLEVEL)
        payload_len = len(compressed)
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(TCP_TIMEOUT)
        try:
            sock.connect((self.host, self.port))
            sock.sendall(MAGIC + struct.pack('!I', payload_len))
            sent = 0
            while sent < payload_len:
                chunk = compressed[sent:sent + TCP_CHUNK_SIZE]
                sock.sendall(chunk)
                sent += TCP_CHUNK_SIZE
        finally:
            sock.close()


# ═══════════════════════════════════════════════════════════════════════════
# SSHSender — SSH/SCP 传输
# ═══════════════════════════════════════════════════════════════════════════

class SSHSender:
    """通过 SSH/SCP 将体素文件传输到树莓派并自动加载到共享内存."""

    def __init__(self, host=DEFAULT_SSH_HOST, port=DEFAULT_SSH_PORT,
                 username=DEFAULT_SSH_USER, password=DEFAULT_SSH_PASS,
                 remote_path=DEFAULT_REMOTE_PATH, key_file=DEFAULT_SSH_KEY_FILE):
        self.host = host
        self.port = port
        self.username = username
        self.password = password or None   # 空密码 = 使用密钥 / ssh-agent
        self.remote_path = remote_path
        self.key_file = key_file

    def test_connection(self, timeout=SSH_TEST_TIMEOUT):
        """测试 SSH 连接.

        Returns:
            (ok: bool, error: str|None)
        """
        if not HAS_SSH:
            return False, "paramiko/scp 未安装"
        try:
            client = paramiko.SSHClient()
            client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            client.connect(self.host, port=self.port, username=self.username,
                           password=self.password, key_filename=self.key_file, timeout=timeout)
            client.close()
            return True, None
        except Exception as e:
            return False, str(e)

    def send(self, points, filename=None, progress_callback=None):
        """发送单帧体素数据到树莓派.

        Args:
            points: (N,4) uint8 ndarray
            filename: str 或 None (自动生成)
            progress_callback: callable(pct, msg) 或 None
        """
        if not HAS_SSH:
            raise RuntimeError("需要安装 paramiko 和 scp: pip install paramiko scp")
        if points is None or len(points) == 0:
            raise ValueError("没有可发送的体素数据")
        if filename is None:
            filename = f"model_{int(time.time())}"

        if progress_callback:
            progress_callback(0, "正在准备体素数据...")

        raw_bytes = points.tobytes()
        compressed = gzip.compress(raw_bytes, compresslevel=GZIP_COMPRESSLEVEL)

        tmpdir = tempfile.mkdtemp(prefix='voxel_')
        vox_file = os.path.join(tmpdir, f"{filename}.vox.gz")
        with open(vox_file, 'wb') as f:
            f.write(compressed)

        if progress_callback:
            progress_callback(20, f"体素已保存 ({len(compressed)} 字节)")

        ssh = paramiko.SSHClient()
        ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            ssh.connect(self.host, port=self.port, username=self.username,
                        password=self.password, key_filename=self.key_file, timeout=SSH_TIMEOUT)
            ssh.exec_command(f"mkdir -p {self.remote_path}")
            time.sleep(0.3)

            scp = SCPClient(ssh.get_transport())
            remote_vox = os.path.join(self.remote_path, f"{filename}.vox.gz")
            scp.put(vox_file, remote_vox)

            if progress_callback:
                progress_callback(80, f"已传输到 {remote_vox}")

            # 构建远程加载脚本
            bs = SHM_BUFFER_SIZE
            vc = SHM_VOXEL_COUNT
            vc2 = vc * 2
            load_script = (
                "import gzip,mmap,os,ctypes,numpy as np;"
                "data=gzip.open('{fname}.vox.gz').read();"
                "pts=np.frombuffer(data,dtype=np.uint8).reshape(-1,4);"
                "fd=os.open('/dev/shm/vortex_double_buffer',os.O_RDWR);"
                "mm=mmap.mmap(fd,{bs},mmap.MAP_SHARED,mmap.PROT_READ|mmap.PROT_WRITE);"
                "buf=(ctypes.c_uint8*{bs}).from_buffer(mm);"
                "page=1-buf[{vc2}];"
                "ctypes.memset(ctypes.addressof(buf)+page*{vc},0,{vc});"
                "vox=np.ctypeslib.as_array((ctypes.c_uint8*{vc}).from_address("
                "ctypes.addressof(buf)+page*{vc})).reshape(64,64,64);"
                "vox[pts[:,1],pts[:,0],pts[:,2]]=pts[:,3];"
                "buf[{vc2}]=page;os.close(fd);mm.close();"
                "print('Loaded '+str(len(pts))+' voxels to buffer')"
            ).format(fname=filename, bs=bs, vc=vc, vc2=vc2)
            load_cmd = f"cd {self.remote_path} && python3 -c \"{load_script}\""
            ssh.exec_command(load_cmd)

            if progress_callback:
                progress_callback(100, f"传输完成! {len(points)} 个体素已部署")
        finally:
            ssh.close()
            try:
                os.remove(vox_file)
                os.rmdir(tmpdir)
            except Exception:
                pass

    def send_animation(self, frames, filename=None, fps=15.0, progress_callback=None):
        """发送多帧动画到树莓派并启动循环播放.

        Args:
            frames: list of (N,4) uint8 ndarray
            filename: str 或 None
            fps: float
            progress_callback: callable(pct, msg) 或 None
        """
        if not HAS_SSH:
            raise RuntimeError("需要 paramiko 和 scp")
        if not frames:
            raise ValueError("没有可发送的帧数据")
        if filename is None:
            filename = "text_anim"

        if progress_callback:
            progress_callback(0, f"打包 {len(frames)} 帧...")

        packed = pack_multiframe(frames, fps)

        tmpdir = tempfile.mkdtemp(prefix='voxel_anim_')
        anim_file = os.path.join(tmpdir, f"{filename}.vanim")
        with open(anim_file, 'wb') as f:
            f.write(packed)

        if progress_callback:
            progress_callback(20, f"已打包 ({len(packed)} 字节)")

        ssh = paramiko.SSHClient()
        ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            ssh.connect(self.host, port=self.port, username=self.username,
                        password=self.password, key_filename=self.key_file, timeout=SSH_TIMEOUT)
            ssh.exec_command(f"mkdir -p {self.remote_path}")
            time.sleep(0.3)

            scp = SCPClient(ssh.get_transport())
            remote_file = os.path.join(self.remote_path, f"{filename}.vanim")
            scp.put(anim_file, remote_file)

            if progress_callback:
                progress_callback(80, "触发远程动画播放...")

            bs = SHM_BUFFER_SIZE
            vc = SHM_VOXEL_COUNT
            vc2 = vc * 2
            play_script = (
                "import struct,json,numpy as np,os,mmap,ctypes,time;"
                "data=open('{fname}.vanim','rb').read();"
                "magic=data[:4];hlen=struct.unpack('!I',data[4:8])[0];"
                "hdr=json.loads(data[8:8+hlen]);all_raw=data[8+hlen:];frames=[];"
                "for i,off in enumerate(hdr['frame_offsets']):"
                " end=off+hdr['voxel_grid'][0]*hdr['voxel_grid'][1]*hdr['voxel_grid'][2]*4"
                " if i==len(hdr['frame_offsets'])-1 else hdr['frame_offsets'][i+1];"
                " frames.append(np.frombuffer(all_raw[off:end],dtype=np.uint8).reshape(-1,4));"
                "fd=os.open('/dev/shm/vortex_double_buffer',os.O_RDWR);"
                "mm=mmap.mmap(fd,{bs},mmap.MAP_SHARED,mmap.PROT_READ|mmap.PROT_WRITE);"
                "buf=(ctypes.c_uint8*{bs}).from_buffer(mm);"
                "print('Playing '+str(len(frames))+' frames @ {fps}fps...');"
                "while True:"
                " for fi,frm in enumerate(frames):"
                "  page=1-buf[{vc2}];"
                "  ctypes.memset(ctypes.addressof(buf)+page*{vc},0,{vc});"
                "  vox=np.ctypeslib.as_array((ctypes.c_uint8*{vc}).from_address("
                "ctypes.addressof(buf)+page*{vc})).reshape(64,64,64);"
                "  vox[frm[:,1],frm[:,0],frm[:,2]]=frm[:,3];"
                "  buf[{vc2}]=page;time.sleep(1.0/{fps});os.close(fd);mm.close()"
            ).format(fname=filename, bs=bs, vc=vc, vc2=vc2, fps=fps)
            play_cmd = f"cd {self.remote_path} && python3 -c \"{play_script}\""
            ssh.exec_command(play_cmd)

            if progress_callback:
                progress_callback(100, f"动画已部署! {len(frames)}帧 @ {fps}fps")
        finally:
            ssh.close()
            try:
                os.remove(anim_file)
                os.rmdir(tmpdir)
            except Exception:
                pass


# ═══════════════════════════════════════════════════════════════════════════
# SerialSender — USB 串口
# ═══════════════════════════════════════════════════════════════════════════

class SerialSender:
    """通过 USB 串口发送体素数据 (Vortex 协议).

    协议格式与 TCP 一致:
      [MAGIC 4B] [payload_len 4B BE] [gzip(voxel_data)]

    树莓派端需运行串口监听程序读取 /dev/ttyUSB0 或 /dev/ttyACM0.
    """

    def __init__(self, port=DEFAULT_SERIAL_PORT, baudrate=DEFAULT_SERIAL_BAUD,
                 timeout=DEFAULT_SERIAL_TIMEOUT):
        self.port = port
        self.baudrate = baudrate
        self.timeout = timeout
        self._ser = None  # 延迟打开，避免占用串口
        self._lock = threading.RLock()  # 串口写锁 (可重入), 防止并发发送交错

    def test_connection(self, timeout=None):
        """测试串口是否可用 (打开后立即关闭).

        Returns:
            (ok: bool, error: str|None)
        """
        if not HAS_SERIAL:
            return False, "pyserial 未安装 (pip install pyserial)"
        if timeout is None:
            timeout = self.timeout
        try:
            s = serial.Serial(self.port, baudrate=self.baudrate,
                              timeout=timeout, write_timeout=timeout)
            s.close()
            return True, None
        except Exception as e:
            return False, str(e)

    def _ensure_open(self):
        """确保串口已打开 (延迟初始化), 端口/波特率变化时自动重开."""
        if self._ser is not None and self._ser.is_open:
            cur_port = str(getattr(self._ser, 'port', '')).upper()
            cur_baud = getattr(self._ser, 'baudrate', None)
            if cur_port == str(self.port).upper() and cur_baud == self.baudrate:
                return
            # 参数变了, 关闭旧串口
            try:
                self._ser.close()
            except Exception:
                pass
            self._ser = None
        if not HAS_SERIAL:
            raise RuntimeError("需要安装 pyserial: pip install pyserial")
        self._ser = serial.Serial(self.port, baudrate=self.baudrate,
                                  timeout=self.timeout, write_timeout=self.timeout)

    def close(self):
        """关闭串口."""
        with self._lock:
            if self._ser is not None and self._ser.is_open:
                self._ser.close()
                self._ser = None

    def send(self, points, progress_callback=None):
        """通过串口发送单帧体素数据.

        Args:
            points: (N,4) uint8 ndarray [x,y,z,rgb332]
            progress_callback: callable(pct, msg) 或 None
        """
        if points is None or len(points) == 0:
            raise ValueError("没有可发送的体素数据")

        raw_bytes = points.tobytes()
        compressed = gzip.compress(raw_bytes, compresslevel=GZIP_COMPRESSLEVEL)
        payload_len = len(compressed)

        if progress_callback:
            progress_callback(30, f"压缩完成 ({len(raw_bytes)}->{payload_len}字节)")

        with self._lock:
            try:
                self._ensure_open()
                self._ser.write(MAGIC + struct.pack('!I', payload_len))
                sent = 0
                while sent < payload_len:
                    chunk = compressed[sent:sent + SERIAL_CHUNK_SIZE]
                    self._ser.write(chunk)
                    sent += len(chunk)
                self._ser.flush()
                if progress_callback:
                    progress_callback(100, f"串口发送完成! {len(points):,}体素 @ {self.baudrate}bps")
            except Exception as e:
                self.close()
                raise e

    def send_animation(self, frames, fps=15.0, progress_callback=None):
        """通过串口发送多帧动画."""
        if not frames:
            raise ValueError("没有可发送的帧数据")
        packed = pack_multiframe(frames, fps)
        self.send_raw(packed, progress_callback)

    def send_raw(self, data, progress_callback=None):
        """通过串口发送原始二进制数据 (带 MAGIC + 长度头)."""
        compressed = gzip.compress(data, compresslevel=GZIP_COMPRESSLEVEL)
        payload_len = len(compressed)
        with self._lock:
            try:
                self._ensure_open()
                self._ser.write(MAGIC + struct.pack('!I', payload_len))
                sent = 0
                while sent < payload_len:
                    chunk = compressed[sent:sent + SERIAL_CHUNK_SIZE]
                    self._ser.write(chunk)
                    sent += len(chunk)
                self._ser.flush()
            except Exception as e:
                self.close()
                raise e
