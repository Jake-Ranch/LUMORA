#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
ETM-P64 触控屏 Arcball 3D 模型旋转查看器
==========================================
使用触摸屏 xy 坐标驱动 Arcball 四元数旋转 3D 模型，
实时显示 Yaw / Pitch / Roll 欧拉角。

核心算法：Shoemake 1992 Arcball（弧球旋转）
  - 屏幕坐标 → 虚拟球面投影
  - 球面两点间四元数旋转
  - 局部帧累积（无万向节锁）

触控格式（ETM-P64）:
  9B 头部 + 6B/触点 × N：[状态 1B][编号 1B][X LE 2B][Y LE 2B]
  坐标范围: X=[0, 20000], Y=[0, 20000]

用法:
  python touch_arcball_viewer.py                          # 默认加载 donald_trump.glb
  python touch_arcball_viewer.py model.glb                # 加载指定模型
  python touch_arcball_viewer.py --mouse                  # 鼠标模拟模式（无触控屏时调试）
  python touch_arcball_viewer.py --list                   # 列出目录下所有 GLB 模型
"""

import ctypes
from ctypes import wintypes, Structure, POINTER, byref, sizeof, cast
import sys
import os
import sys
import time
import math
import struct
import tempfile
import threading
import argparse
import numpy as np

# ═══════════════════════════════════════════
# 可选导入: Open3D (3D 渲染)
# ═══════════════════════════════════════════
try:
    import open3d as o3d
    HAS_O3D = True
except ImportError:
    HAS_O3D = False
    print("❌ 需要安装 Open3D:  pip install open3d")
    sys.exit(1)

# ═══════════════════════════════════════════
# Windows Raw Input API
# ═══════════════════════════════════════════

user32   = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

SZ = ctypes.sizeof(ctypes.c_void_p)
LP = ctypes.c_longlong if SZ == 8 else ctypes.c_long
WP = ctypes.c_ulonglong if SZ == 8 else ctypes.c_ulong

WM_INPUT        = 0x00FF
RID_INPUT       = 0x10000003
RIDEV_INPUTSINK = 0x00000100
RIM_TYPEHID     = 2

WNDPROC = ctypes.WINFUNCTYPE(LP, wintypes.HWND, wintypes.UINT, WP, LP)

# 确保正确的调用约定（64位兼容）
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, WP, LP]
user32.DefWindowProcW.restype = LP


class WNDCLASSEXW(Structure):
    _fields_ = [
        ("cbSize",        wintypes.UINT),
        ("style",         wintypes.UINT),
        ("lpfnWndProc",   ctypes.c_void_p),
        ("cbClsExtra",    ctypes.c_int),
        ("cbWndExtra",    ctypes.c_int),
        ("hInstance",     wintypes.HANDLE),
        ("hIcon",         wintypes.HANDLE),
        ("hCursor",       wintypes.HANDLE),
        ("hbrBackground", wintypes.HANDLE),
        ("lpszMenuName",  wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm",       wintypes.HANDLE),
    ]


class RAWINPUTDEVICE(Structure):
    _fields_ = [
        ("usUsagePage", wintypes.USHORT),
        ("usUsage",     wintypes.USHORT),
        ("dwFlags",     wintypes.DWORD),
        ("hwndTarget",  wintypes.HWND),
    ]


class RAWINPUTHEADER(Structure):
    _fields_ = [
        ("dwType",  wintypes.DWORD),
        ("dwSize",  wintypes.DWORD),
        ("hDevice", wintypes.HANDLE),
        ("wParam",  wintypes.WPARAM),
    ]


class MSG(Structure):
    _fields_ = [
        ("hwnd",    wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam",  WP),
        ("lParam",  LP),
        ("time",    wintypes.DWORD),
        ("pt_x",    wintypes.LONG),
        ("pt_y",    wintypes.LONG),
    ]


# ═══════════════════════════════════════════
# ETM-P64 触控数据解析
# ═══════════════════════════════════════════

HEADER      = bytes([0x40, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x02])
HEADER_LEN  = 9
CONTACT_SZ  = 6
STOP_ZEROS  = 5


def parse_touch(data: bytes) -> dict:
    """
    解析 ETM-P64 Raw Input HID 触控数据。

    格式:
      [0..8]   9B 固定头: 40 00 00 00 01 00 00 00 02
      [9..14]  触点0: [状态 1B][编号 1B][X LE 2B][Y LE 2B]
               状态: 0x07=按下  0x04=抬起
               坐标: 小端序 (LE)
      [15..]   触点1... 同上
      终止条件: 连续 5 个 0x00 字节

    返回: {'status': int, 'contacts': [{'id','status','x','y'}, ...]}
    """
    if len(data) < 11:
        return {'status': 0, 'contacts': []}

    # 查找 9 字节固定头
    head_pos = -1
    for i in range(min(16, len(data) - 9)):
        if data[i:i + 9] == HEADER:
            head_pos = i
            break

    if head_pos < 0:
        # 回退: 找 02 07 或 02 04
        for i in range(min(16, len(data) - 1)):
            if data[i] == 0x02 and data[i + 1] in (0x04, 0x07):
                head_pos = i - 1
                break

    if head_pos < 0:
        return {'status': 0, 'contacts': []}

    payload = data[head_pos + HEADER_LEN:]
    if len(payload) < 6:
        return {'status': 0, 'contacts': []}

    contacts = []
    offset = 0

    while len(contacts) < 10:
        if offset + CONTACT_SZ > len(payload):
            break

        chunk = payload[offset:offset + CONTACT_SZ]

        # 连续 5 个零 → 终止
        if all(b == 0 for b in chunk):
            remaining = payload[offset:offset + STOP_ZEROS]
            if len(remaining) >= STOP_ZEROS and all(b == 0 for b in remaining[:STOP_ZEROS]):
                break

        status  = chunk[0]                       # 0x07=激活  0x04=抬起
        cid     = chunk[1]                       # 触点编号
        x       = chunk[2] | (chunk[3] << 8)     # 小端序
        y       = chunk[4] | (chunk[5] << 8)

        if status in (0x07, 0x04) or x > 0 or y > 0:
            contacts.append({'id': cid, 'status': status, 'x': x, 'y': y})
        offset += CONTACT_SZ

    frame_status = contacts[0]['status'] if contacts else 0
    return {'status': frame_status, 'contacts': contacts}


# ═══════════════════════════════════════════
# 四元数 / Arcball 数学
# ═══════════════════════════════════════════

def quat_normalize(q: np.ndarray) -> np.ndarray:
    """归一化四元数 [w, x, y, z]"""
    n = np.linalg.norm(q)
    return q / n if n > 1e-12 else np.array([1.0, 0.0, 0.0, 0.0])


def quat_mul(q1: np.ndarray, q2: np.ndarray) -> np.ndarray:
    """四元数乘法: q1 * q2  (q = [w, x, y, z])"""
    w1, x1, y1, z1 = q1
    w2, x2, y2, z2 = q2
    return np.array([
        w1*w2 - x1*x2 - y1*y2 - z1*z2,
        w1*x2 + x1*w2 + y1*z2 - z1*y2,
        w1*y2 - x1*z2 + y1*w2 + z1*x2,
        w1*z2 + x1*y2 - y1*x2 + z1*w2,
    ])


def quat_to_matrix(q: np.ndarray) -> np.ndarray:
    """四元数 [w, x, y, z] → 3×3 旋转矩阵"""
    q = quat_normalize(q)
    w, x, y, z = q
    xx, yy, zz = x*x, y*y, z*z
    xy, xz, yz = x*y, x*z, y*z
    wx, wy, wz = w*x, w*y, w*z
    return np.array([
        [1 - 2*(yy + zz),  2*(xy - wz),      2*(xz + wy)],
        [2*(xy + wz),      1 - 2*(xx + zz),  2*(yz - wx)],
        [2*(xz - wy),      2*(yz + wx),      1 - 2*(xx + yy)],
    ])


def quat_to_euler(q: np.ndarray) -> tuple:
    """
    四元数 [w, x, y, z] → Yaw / Pitch / Roll（度）
    内旋 ZYX 顺序（Tait-Bryan, 航空航天惯例）
    """
    q = quat_normalize(q)
    w, x, y, z = q

    # 旋转矩阵元素
    r11 = 1 - 2*(y*y + z*z)
    r12 = 2*(x*y - w*z)
    r13 = 2*(x*z + w*y)
    r21 = 2*(x*y + w*z)
    r22 = 1 - 2*(x*x + z*z)
    r23 = 2*(y*z - w*x)
    r31 = 2*(x*z - w*y)
    r32 = 2*(y*z + w*x)
    r33 = 1 - 2*(x*x + y*y)

    # ZYX 内旋: R = Rz(yaw) * Ry(pitch) * Rx(roll)
    # pitch ∈ [-90°, 90°]
    pitch = math.asin(max(-1.0, min(1.0, -r31)))
    cos_p = math.cos(pitch)

    if abs(cos_p) > 1e-8:
        yaw   = math.atan2(r21, r11)
        roll  = math.atan2(r32, r33)
    else:
        # 万向节锁: pitch = ±90°
        yaw   = math.atan2(-r12, r22)
        roll  = 0.0

    return math.degrees(yaw), math.degrees(pitch), math.degrees(roll)


def arcball_map(sx: float, sy: float, w: float = 20000.0, h: float = 20000.0) -> np.ndarray:
    """
    Shoemake 1992 Arcball 投影: 屏幕坐标 → 虚拟单位球面上的点

    参数:
      sx, sy: 触控屏原始坐标 (X∈[0,20000], Y∈[0,20000])
      w, h:   触控屏范围

    球外点映射到赤道边缘（双曲线方案），避免旋转跳变。
    """
    nx = (2.0 * sx / max(w, 1)) - 1.0      # → [-1, 1]
    ny = 1.0 - (2.0 * sy / max(h, 1))      # → [1, -1]，翻转 Y（屏幕 Y 向下）

    r2 = nx * nx + ny * ny

    if r2 > 1.0:
        # 球外 → 双曲线映射到赤道
        r = math.sqrt(r2)
        return np.array([nx / r, ny / r, 0.0])
    else:
        # 球内 → 半球面
        return np.array([nx, ny, math.sqrt(max(0.0, 1.0 - r2))])


def quat_from_arcball(p0: np.ndarray, p1: np.ndarray) -> np.ndarray:
    """
    计算从球面点 p0 旋转到 p1 的四元数 [w, x, y, z]

    参考: Graphics Gems IV, "Arcball Rotation Control" (Shoemake 1992)
    """
    p0 = p0 / max(np.linalg.norm(p0), 1e-12)
    p1 = p1 / max(np.linalg.norm(p1), 1e-12)
    d = np.dot(p0, p1)

    if d > 0.99999:
        # 几乎重合 → 恒等旋转
        return np.array([1.0, 0.0, 0.0, 0.0])
    if d < -0.99999:
        # 几乎对径 → 180° 绕任意正交轴
        perp = np.array([-p0[1], p0[0], 0.0])
        if np.linalg.norm(perp) < 1e-10:
            perp = np.array([-p0[2], 0.0, p0[0]])
        perp /= np.linalg.norm(perp)
        return np.array([0.0, perp[0], perp[1], perp[2]])

    axis = np.cross(p0, p1)
    s = math.sqrt((1.0 + d) * 2.0)
    return np.array([s * 0.5, axis[0] / s, axis[1] / s, axis[2] / s])


# ═══════════════════════════════════════════
# TouchArcballViewer — 主类
# ═══════════════════════════════════════════

class TouchArcballViewer:
    """
    ETM-P64 触控屏驱动的 Arcball 3D 模型旋转查看器。

    架构:
      - 后台线程: Windows Raw Input → 触控数据 → 共享状态
      - 主线程:   Open3D 渲染循环 → 读取触控 → Arcball → 更新模型
    """

    # 触控屏坐标范围
    TOUCH_RANGE_X  = 20000.0
    TOUCH_RANGE_Y  = 20000.0

    # 固定球面半径（用于 arcball 映射）
    SPHERE_W = 20000.0
    SPHERE_H = 20000.0

    def __init__(self, model_path: str, use_mouse: bool = False):
        self.model_path   = model_path
        self.use_mouse    = use_mouse          # True = 用鼠标模拟触控

        # ── 共享触控状态（后台线程写入，主线程读取） ──
        self._lock              = threading.Lock()
        self._latest_contacts   = []
        self._touch_active      = False
        self._touch_first_seen  = False   # 用于诊断：首次触控检测
        self._running           = True

        # ── Arcball 状态 ──
        self._view_quat         = np.array([1.0, 0.0, 0.0, 0.0])
        self._prev_contact      = None         # 单指：上一帧触点
        self._finger_start_x    = None         # 单指: 起始X坐标 (决定径向轴角度)
        self._prev_two_finger   = None         # 双指：(mx, my, angle_rad)
        self._frame_count       = 0
        self._touch_frame_count = 0

        # ── 平移 + 缩放状态（双指滑动） ──
        self._model_translation = np.array([0.0, 0.0, 0.0])  # XYZ 世界平移
        self._model_scale       = 1.0          # 累积缩放因子
        self._scale_at_start    = 1.0          # 本次双指手势开始时的缩放值
        self._two_finger_zone   = None         # 锁定区域
        self._two_finger_start  = None         # 双指起始: (mx, my, distance)

        # ── Open3D 对象 ──
        self._original_mesh  = None
        self._display_mesh   = None
        self._is_pointcloud  = False
        self._vis            = None
        self._coord_frame    = None

        # ── 触控后台线程 ──
        self._touch_thread   = None
        self._hwnd           = None
        self._wndproc_ref    = None     # 保持 WNDPROC 引用，防止 GC

        # ── 鼠标模拟 ──
        self._mouse_down     = False
        self._mouse_x        = 0        # 归一化到 [0, TOUCH_RANGE]
        self._mouse_y        = 0

    # ═══════════════════════════════════════
    # 触控后台线程
    # ═══════════════════════════════════════

    def _wnd_proc(self, hwnd, msg, wparam, lparam):
        """Raw Input 窗口回调（在触控线程中调用）"""
        if msg == WM_INPUT:
            size = wintypes.UINT()
            user32.GetRawInputData(lparam, RID_INPUT, None, byref(size),
                                   sizeof(RAWINPUTHEADER))
            if 0 < size.value <= 8192:
                buf = (wintypes.BYTE * size.value)()
                got = user32.GetRawInputData(lparam, RID_INPUT, buf, byref(size),
                                              sizeof(RAWINPUTHEADER))
                if got == size.value:
                    header = cast(buf, POINTER(RAWINPUTHEADER)).contents
                    if header.dwType == RIM_TYPEHID:
                        hid_start = sizeof(RAWINPUTHEADER)
                        hid_size = header.dwSize - sizeof(RAWINPUTHEADER)
                        if hid_size > 0:
                            raw_len = min(hid_size, 256)
                            raw = bytes(b & 0xFF for b in buf[hid_start:hid_start + raw_len])
                            if len(raw) >= 10:
                                report = parse_touch(raw)
                                with self._lock:
                                    self._latest_contacts = report['contacts']
                                    self._touch_active = (report['status'] == 0x07)
                                    self._touch_frame_count += 1
                                    if not self._touch_first_seen and report['contacts']:
                                        self._touch_first_seen = True
                                        c = report['contacts'][0]
                                        print(f"\n[Touch] FIRST CONTACT DETECTED: "
                                              f"id={c['id']} x={c['x']} y={c['y']} "
                                              f"(frame #{self._touch_frame_count})")
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _touch_thread_func(self):
        """后台线程: 创建隐藏 Raw Input 窗口 + Windows 消息泵"""
        hinst = kernel32.GetModuleHandleW(None)
        # 唯一类名：避免与 etm_touch_live.py 及旧实例冲突
        cn = f"ArcballTouch_{os.getpid()}"

        wc = WNDCLASSEXW()
        wc.cbSize = sizeof(WNDCLASSEXW)
        self._wndproc_ref = WNDPROC(self._wnd_proc)
        wc.lpfnWndProc   = cast(self._wndproc_ref, ctypes.c_void_p)
        wc.hInstance     = hinst
        wc.lpszClassName = cn

        if not user32.RegisterClassExW(byref(wc)):
            err = kernel32.GetLastError()
            if err != 1410:   # ERROR_CLASS_ALREADY_EXISTS
                print(f"[Touch] RegisterClassExW error: {err}")
                return
            # 1410: 已注册 → 可能来自上次崩溃，使用它
            print(f"[Touch] reusing existing class (err=1410)")

        self._hwnd = user32.CreateWindowExW(
            0, cn, "ArcballTouch", 0,
            0, 0, 0, 0, None, None, hinst, None)
        if not self._hwnd:
            print(f"[Touch] CreateWindowExW 失败: {kernel32.GetLastError()}")
            return

        # 注册 Raw Input: HID UsagePage=0x0D (Digitizer), Usage=0x04 (Touch)
        rid = RAWINPUTDEVICE()
        rid.usUsagePage = 0x0D
        rid.usUsage     = 0x04
        rid.dwFlags     = RIDEV_INPUTSINK
        rid.hwndTarget  = self._hwnd

        if not user32.RegisterRawInputDevices(byref(rid), 1, sizeof(rid)):
            print(f"[Touch] RegisterRawInputDevices 失败: {kernel32.GetLastError()}")
            user32.DestroyWindow(self._hwnd)
            self._hwnd = None
            return

        print(f"[Touch] Raw Input HID 触控就绪  (范围: {self.TOUCH_RANGE_X:.0f}×{self.TOUCH_RANGE_Y:.0f})")

        # Windows 消息循环
        msg = MSG()
        while self._running:
            has_msg = user32.PeekMessageW(byref(msg), None, 0, 0, 1)  # PM_REMOVE
            if has_msg:
                if msg.message == 0x0012:   # WM_QUIT
                    break
                user32.TranslateMessage(byref(msg))
                user32.DispatchMessageW(byref(msg))
            else:
                time.sleep(0.005)           # 200 Hz 轮询

        if self._hwnd:
            user32.DestroyWindow(self._hwnd)
            self._hwnd = None

    def _start_touch_thread(self):
        """启动触控读取线程"""
        self._touch_thread = threading.Thread(
            target=self._touch_thread_func,
            daemon=True,
            name="TouchReader"
        )
        self._touch_thread.start()
        time.sleep(0.05)   # 等待窗口创建完成

    # ═══════════════════════════════════════
    # 圆柱面 Arcball — 触摸屏左右边缘连接，分离水平/垂直
    # ═══════════════════════════════════════
    #
    # 触摸屏是圆柱形的（左右连通），因此：
    #   水平拖动 → Yaw（绕世界 Y 轴）      — 控制模型"转向"
    #   垂直拖动 → Pitch（绕模型局部 X 轴）— Yaw 后坐标系跟随旋转
    #
    # 组合: q_new = dq_yaw * q_old * dq_pitch
    #   dq_yaw   世界系（pre-multiply）→ 不受当前朝向影响
    #   dq_pitch 局部系（post-multiply）→ 始终指向手指方向

    YAW_FULL_SWIPE_DEG   = 180.0    # 整屏横扫 = 180° yaw
    PITCH_FULL_SWIPE_DEG = 90.0     # 整屏上下 = 90° pitch
    ROLL_SENSITIVITY     = 1.0      # 双指旋转角度 1:1 映射到模型 roll
    TRANSLATE_SENS       = 3.0 / 20000.0  # 整屏滑动 = 3 单位平移

    def _process_touch(self):
        """
        圆柱面触控：
          单指 → 水平=Yaw, 垂直=局部Pitch (旋转)
          双指 → 旋转角度=局部Roll + 平行滑动=模型XYZ平移

        双指平移区域划分（圆柱面 4 区，各占 25% 宽度）:
          Front [0-25%):  水平→X 平移,  垂直→Z 平移
          Right [25-50%): 水平→Y 平移,  垂直→Z 平移
          Back  [50-75%): 水平→X 平移,  垂直→Z 平移
          Left  [75-100%):水平→Y 平移,  垂直→Z 平移
        区域在手指落下时锁定，平移量相对于起始位置计算。
        """
        if self.use_mouse:
            self._process_mouse()
            return

        with self._lock:
            contacts = list(self._latest_contacts)

        if not contacts:
            self._prev_contact = None
            self._prev_two_finger = None
            self._two_finger_zone = None
            self._two_finger_start = None
            return

        active = [c for c in contacts if c['status'] == 0x07]

        # ═══════════════════════════════════════
        # 双指模式：缩放 + 平移 + Roll
        # ═══════════════════════════════════════
        if len(active) >= 2:
            self._prev_contact = None

            c1, c2 = active[0], active[1]
            x1 = max(0.0, min(self.TOUCH_RANGE_X, float(c1['x'])))
            y1 = max(0.0, min(self.TOUCH_RANGE_Y, float(c1['y'])))
            x2 = max(0.0, min(self.TOUCH_RANGE_X, float(c2['x'])))
            y2 = max(0.0, min(self.TOUCH_RANGE_Y, float(c2['y'])))

            mx     = (x1 + x2) / 2.0
            my     = (y1 + y2) / 2.0
            angle  = math.atan2(y2 - y1, x2 - x1)
            dist   = math.hypot(x2 - x1, y2 - y1)

            # ── 首次双指接触：锁定区域 + 记录起始状态 ──
            if self._prev_two_finger is None:
                zone_x = mx / self.TOUCH_RANGE_X
                if zone_x < 0.25:
                    self._two_finger_zone = 'front'
                elif zone_x < 0.50:
                    self._two_finger_zone = 'right'
                elif zone_x < 0.75:
                    self._two_finger_zone = 'back'
                else:
                    self._two_finger_zone = 'left'
                self._scale_at_start = self._model_scale  # 累积起点
                self._two_finger_start = (mx, my, dist)
                self._prev_two_finger = (mx, my, angle)
                return

            start_mx, start_my, start_dist = self._two_finger_start

            # ── 缩放（累积：本次增量 × 手势开始时的 scale） ──
            # 靠拢(dist↓) → 缩小,  拉开(dist↑) → 放大
            if start_dist > 10.0:
                ratio = dist / start_dist
                self._model_scale = max(0.1, min(5.0,
                    self._scale_at_start * ratio))

            # ── 平移（相对起始中点） ──
            tdx = mx - start_mx
            tdy = my - start_my

            if abs(tdx) > 1.0 or abs(tdy) > 1.0:
                zone = self._two_finger_zone
                if zone in ('front', 'back'):
                    dx =  tdx * self.TRANSLATE_SENS
                    dy =  0.0
                else:
                    dx =  0.0
                    dy =  tdx * self.TRANSLATE_SENS
                dz = -tdy * self.TRANSLATE_SENS
                self._model_translation = np.array([dx, dy, dz])

            # ── Roll（双指旋转角度） ──
            prev_angle = self._prev_two_finger[2]
            d_angle = angle - prev_angle
            if d_angle > math.pi:
                d_angle -= 2.0 * math.pi
            elif d_angle < -math.pi:
                d_angle += 2.0 * math.pi

            if abs(d_angle) > 0.001:
                roll_rad  = d_angle * self.ROLL_SENSITIVITY
                half_roll = roll_rad / 2.0
                dq_roll = np.array([math.cos(half_roll), 0.0, 0.0, math.sin(half_roll)])
                self._view_quat = quat_mul(self._view_quat, dq_roll)

            self._prev_two_finger = (mx, my, angle)
            return

        # ═══════════════════════════════════════
        # 单指模式：水平=Yaw, 竖向=绕切线轴旋转使模型向触控点倾斜
        # ═══════════════════════════════════════
        if len(active) == 1:
            self._prev_two_finger = None   # 清除双指状态

            c      = active[0]
            cx     = max(0.0, min(self.TOUCH_RANGE_X, float(c['x'])))
            cy     = max(0.0, min(self.TOUCH_RANGE_Y, float(c['y'])))

            # 首次触控: 记录起始位置确定切线轴角度
            if self._prev_contact is None or self._prev_contact.get('status') != 0x07:
                self._finger_start_x = cx
                self._touch_theta = (cx / self.TOUCH_RANGE_X) * 2.0 * math.pi
                self._prev_contact = {'x': cx, 'y': cy, 'status': 0x07}
                return

            if self._prev_contact is not None and self._prev_contact['status'] == 0x07:
                dx = cx - self._prev_contact['x']
                dy = cy - self._prev_contact['y']

                if abs(dx) > 0.5 or abs(dy) > 0.5:
                    # 水平: Yaw 绕世界Y轴
                    yaw_rad  = dx / self.TOUCH_RANGE_X * math.radians(self.YAW_FULL_SWIPE_DEG)
                    half_yaw = yaw_rad / 2.0
                    dq_yaw   = np.array([math.cos(half_yaw), 0.0, math.sin(half_yaw), 0.0])

                    # 竖向: 绕切线轴旋转 (垂直于径向, 在XZ平面)
                    pitch_rad  = -dy / self.TOUCH_RANGE_Y * math.radians(self.PITCH_FULL_SWIPE_DEG)
                    half_pitch = pitch_rad / 2.0
                    theta = (self._finger_start_x / self.TOUCH_RANGE_X) * 2.0 * math.pi
                    # 切线方向: 垂直于径向(cosθ,0,sinθ), 在XZ平面 = (-sinθ, 0, cosθ)
                    axis_x = -math.sin(theta)
                    axis_z =  math.cos(theta)
                    dq_tilt = np.array([math.cos(half_pitch),
                                        axis_x * math.sin(half_pitch),
                                        0.0,
                                        axis_z * math.sin(half_pitch)])

                    # yaw first (世界Y轴), tilt second (世界切线轴)
                    # quat_mul(dq_tilt, q) = apply q first, then tilt
                    self._view_quat = quat_mul(dq_tilt,
                        quat_mul(dq_yaw, self._view_quat))

            self._prev_contact = {'x': cx, 'y': cy, 'status': 0x07}
            return

        # 无 active 触点（全部抬起）
        self._prev_contact = None
        self._prev_two_finger = None

    def _process_mouse(self):
        """鼠标模拟触控（用于无触控屏时的调试）"""
        # 鼠标状态由 Open3D 回调更新: _on_mouse_down / _on_mouse_drag / _on_mouse_up
        pass

    # ═══════════════════════════════════════
    # 3D 模型加载与更新
    # ═══════════════════════════════════════

    # ═══════════════════════════════════════
    # 模型加载（trimesh 优先 → GLB 编码修复 → Open3D 回退）
    # ═══════════════════════════════════════

    def _load_model(self):
        """加载 GLB/GLTF 模型（trimesh 优先，自动修复 GLB JSON 编码问题）"""
        print(f"[Model] 加载: {os.path.basename(self.model_path)}")

        mesh = self._load_via_trimesh()
        source = "trimesh"

        if mesh is None:
            mesh, source = self._load_via_open3d_fixed()

        if mesh is None or len(mesh.vertices) == 0:
            raise RuntimeError(f"无法加载模型: {self.model_path}")

        self._is_pointcloud = False

        # 计算法线
        if not self._is_pointcloud:
            if not mesh.has_vertex_normals():
                mesh.compute_vertex_normals()
            if not mesh.has_triangle_normals():
                mesh.compute_triangle_normals()

        # 居中
        center = mesh.get_center()
        mesh.translate(-center)

        # 缩放到 [-1, 1]
        bbox = mesh.get_axis_aligned_bounding_box()
        max_ext = max(bbox.get_extent())
        if max_ext > 1e-6 and abs(max_ext - 1.0) > 0.01:
            mesh.scale(2.0 / max_ext, center=np.zeros(3))

        self._original_mesh = mesh
        if self._is_pointcloud:
            self._display_mesh = o3d.geometry.PointCloud()
            self._display_mesh.points = o3d.utility.Vector3dVector(
                np.asarray(mesh.vertices))
            if mesh.has_vertex_colors():
                self._display_mesh.colors = o3d.utility.Vector3dVector(
                    np.asarray(mesh.vertex_colors))
        else:
            self._display_mesh = o3d.geometry.TriangleMesh(mesh)

        nv = len(mesh.vertices)
        nt = len(mesh.triangles) if not self._is_pointcloud else 0
        print(f"[Model] OK ({source})  |  verts:{nv:,}  faces:{nt:,}  "
              f"color:{'Y' if mesh.has_vertex_colors() else 'N'}  "
              f"tex:{'Y' if mesh.has_textures() else 'N'}")
        if nv > 200000:
            print(f"[Model] WARNING: {nv:,} verts, may affect FPS")

    # ── 路径1: trimesh ──

    def _load_via_trimesh(self):
        """trimesh 加载 → 转为 Open3D mesh（对编码问题容忍度高）"""
        try:
            import trimesh as tm
        except ImportError:
            return None

        try:
            scene = tm.load(self.model_path)
        except Exception as e:
            print(f"[Model] trimesh exception: {e}")
            return None

        if isinstance(scene, tm.Scene):
            trimeshes = [g for g in scene.geometry.values()
                         if isinstance(g, tm.Trimesh)]
            if not trimeshes:
                return None
            tm_mesh = trimeshes[0] if len(trimeshes) == 1 else tm.util.concatenate(trimeshes)
            if len(trimeshes) > 1:
                print(f"[Model] merged {len(trimeshes)} sub-meshes")
        elif isinstance(scene, tm.Trimesh):
            tm_mesh = scene
        else:
            return None

        if len(tm_mesh.vertices) == 0:
            return None

        o3d_mesh = o3d.geometry.TriangleMesh()
        o3d_mesh.vertices = o3d.utility.Vector3dVector(
            np.asarray(tm_mesh.vertices, dtype=np.float64))
        o3d_mesh.triangles = o3d.utility.Vector3iVector(
            np.asarray(tm_mesh.faces, dtype=np.int32))

        vc = getattr(tm_mesh.visual, 'vertex_colors', None)
        if vc is not None and len(vc) > 0:
            c = np.asarray(vc, dtype=np.float64)[:, :3]
            if c.max() > 1.0:
                c /= 255.0
            o3d_mesh.vertex_colors = o3d.utility.Vector3dVector(c)

        uv = getattr(tm_mesh.visual, 'uv', None)
        if uv is not None and len(uv) > 0:
            o3d_mesh.triangle_uvs = o3d.utility.Vector2dVector(
                np.asarray(uv, dtype=np.float64))

        return o3d_mesh

    # ── 路径2: GLB 编码修复 + Open3D 加载 ──

    @staticmethod
    def _fix_glb_json_encoding(filepath):
        """
        修复 GLB 文件 JSON chunk 中的非 UTF-8 字节。
        某些导出器在 GLB JSON 中写入 Latin-1 字符，
        导致 Open3D 的 UTF-8 解析器报错。

        返回: (path_to_use, is_temp)
        """
        with open(filepath, 'rb') as f:
            data = f.read()

        if len(data) < 20:
            return filepath, False

        offset = 12
        fixed_chunks = []
        needs_fix = False

        while offset + 8 <= len(data):
            chunk_len  = struct.unpack_from('<I', data, offset)[0]
            chunk_type = struct.unpack_from('<I', data, offset + 4)[0]
            chunk_start = offset + 8
            chunk_end   = min(chunk_start + chunk_len, len(data))
            chunk_bytes = data[chunk_start:chunk_end]

            if chunk_type == 0x4E4F534A:   # "JSON"
                try:
                    chunk_bytes.decode('utf-8')
                except UnicodeDecodeError:
                    n_bad = 0
                    raw = bytearray(chunk_bytes)
                    i = 0
                    while i < len(raw):
                        b = raw[i]
                        if b < 0x80:
                            i += 1
                        elif b < 0xC0:
                            raw[i] = ord('?'); i += 1; n_bad += 1
                        elif b < 0xE0:
                            if i + 1 < len(raw) and 0x80 <= raw[i+1] < 0xC0: i += 2
                            else: raw[i] = ord('?'); i += 1; n_bad += 1
                        elif b < 0xF0:
                            if i + 2 < len(raw) and all(0x80 <= raw[i+j] < 0xC0 for j in [1,2]): i += 3
                            else: raw[i] = ord('?'); i += 1; n_bad += 1
                        else:
                            if i + 3 < len(raw) and all(0x80 <= raw[i+j] < 0xC0 for j in [1,2,3]): i += 4
                            else: raw[i] = ord('?'); i += 1; n_bad += 1
                    chunk_bytes = bytes(raw)
                    chunk_len = len(chunk_bytes)
                    needs_fix = True
                    print(f"[Model] GLB JSON: fixed {n_bad} bad UTF-8 byte(s)")

            fixed_chunks.append((chunk_type, chunk_bytes, chunk_len))
            offset = chunk_start + chunk_len

        if not needs_fix:
            return filepath, False

        # 重建 GLB
        total_len = 12 + sum(8 + cl for _, _, cl in fixed_chunks)
        out = bytearray(total_len)
        out[0:12] = data[0:12]
        struct.pack_into('<I', out, 8, total_len)
        off = 12
        for ct, cb, cl in fixed_chunks:
            struct.pack_into('<I', out, off, cl)
            struct.pack_into('<I', out, off + 4, ct)
            out[off + 8 : off + 8 + cl] = cb
            off += 8 + cl

        tmp = tempfile.NamedTemporaryFile(suffix='.glb', delete=False)
        tmp.write(bytes(out))
        tmp.close()
        return tmp.name, True

    def _load_via_open3d_fixed(self):
        """
        加载策略:
          1. 将模型复制到 ASCII 路径的临时文件（避免中文路径编码问题）
          2. 修复 GLB JSON 中的非 UTF-8 字节（如果存在）
          3. Open3D 加载 → 清理临时文件
        """
        tmp_path = None
        fixed_path = None
        try:
            # 复制到 ASCII 安全路径的临时文件
            tmp = tempfile.NamedTemporaryFile(suffix='.glb', delete=False)
            tmp_path = tmp.name
            tmp.close()

            with open(self.model_path, 'rb') as src:
                data = src.read()
            with open(tmp_path, 'wb') as dst:
                dst.write(data)

            # 修复 GLB JSON 编码（可能因路径或内容编码问题）
            fixed_path, _ = self._fix_glb_json_encoding(tmp_path)

            # Open3D 加载
            mesh = None
            source = "Open3D"
            try:
                mesh = o3d.io.read_triangle_mesh(fixed_path)
            except Exception as e:
                print(f"[Model] Open3D exception: {e}")

            if mesh is not None and len(mesh.vertices) == 0:
                try:
                    pcd = o3d.io.read_point_cloud(fixed_path)
                except Exception:
                    pcd = None
                if pcd is not None and len(pcd.points) > 0:
                    self._is_pointcloud = True
                    mesh = o3d.geometry.TriangleMesh()
                    mesh.vertices = pcd.points
                    if pcd.has_colors():
                        mesh.vertex_colors = pcd.colors
                    source = "Open3D(pointcloud)"
                else:
                    mesh = None

            return mesh, source

        except Exception as e:
            print(f"[Model] _load_via_open3d_fixed error: {e}")
            return None, ""

        finally:
            for p in (tmp_path, fixed_path):
                if p and p != self.model_path:
                    try:
                        os.unlink(p)
                    except OSError:
                        pass

    def _apply_rotation(self):
        """
        将累积四元数旋转 + 世界平移应用到显示网格。

        每帧用原始顶点 × 旋转矩阵 + 平移，避免浮点漂移累积。
        """
        if self._original_mesh is None:
            return

        rot_mat = quat_to_matrix(self._view_quat)
        translation = getattr(self, '_model_translation', np.zeros(3))
        scale = getattr(self, '_model_scale', 1.0)

        # 缩放 → 旋转 → 平移
        orig_verts = np.asarray(self._original_mesh.vertices)
        rot_verts  = (orig_verts * scale) @ rot_mat.T + translation

        if self._is_pointcloud:
            self._display_mesh.points = o3d.utility.Vector3dVector(rot_verts)
            if self._original_mesh.has_vertex_colors():
                self._display_mesh.colors = self._original_mesh.vertex_colors
        else:
            self._display_mesh.vertices = o3d.utility.Vector3dVector(rot_verts)

            # 旋转法线（不平移）
            if self._original_mesh.has_vertex_normals():
                orig_norms = np.asarray(self._original_mesh.vertex_normals)
                rot_norms  = orig_norms @ rot_mat.T
                self._display_mesh.vertex_normals = o3d.utility.Vector3dVector(rot_norms)

            if self._original_mesh.has_vertex_colors():
                self._display_mesh.vertex_colors = self._original_mesh.vertex_colors
            if self._original_mesh.has_triangle_uvs():
                self._display_mesh.triangle_uvs = self._original_mesh.triangle_uvs

    def _get_angles(self) -> tuple:
        """获取当前 Yaw / Pitch / Roll（度）"""
        return quat_to_euler(self._view_quat)

    # ═══════════════════════════════════════
    # Open3D 场景搭建
    # ═══════════════════════════════════════

    def _setup_scene(self):
        """创建 Open3D 可视化窗口和场景"""
        self._vis = o3d.visualization.VisualizerWithKeyCallback()
        self._vis.create_window(
            window_name="Touch Arcball Viewer — 等待触控...",
            width=1280, height=800
        )

        # 渲染选项
        opt = self._vis.get_render_option()
        opt.background_color   = np.array([0.08, 0.08, 0.15])
        opt.point_size         = 3.0
        opt.line_width         = 1.5
        opt.show_coordinate_frame = False

        opt.light_on = True

        # 添加模型
        if self._original_mesh is not None:
            self._vis.add_geometry(self._display_mesh)

        # 坐标轴
        self._coord_frame = o3d.geometry.TriangleMesh.create_coordinate_frame(size=0.3)
        self._vis.add_geometry(self._coord_frame)

        # 相机视角设置推迟到第一帧（create_window 后 viewport 尚未就绪）
        self._camera_needs_init = True

        # ── 键盘回调（VisualizerWithKeyCallback 支持） ──
        self._vis.register_key_callback(ord('R'), self._on_key)
        self._vis.register_key_callback(ord('r'), self._on_key)
        self._vis.register_key_callback(ord('Q'), self._on_key)
        self._vis.register_key_callback(ord('q'), self._on_key)
        self._vis.register_key_callback(27,        self._on_key)   # ESC

        # ── 动画回调（每帧触发） ──
        self._vis.register_animation_callback(self._on_animation_frame)

        # ── 鼠标回调（鼠标模拟模式） ──
        if self.use_mouse:
            self._vis.register_mouse_button_callback(self._on_mouse_button)
            self._vis.register_mouse_move_callback(self._on_mouse_move)
            self._vis.register_mouse_scroll_callback(self._on_mouse_scroll)

        print("[Scene] Open3D 场景就绪")

    # ═══════════════════════════════════════
    # Tkinter HUD 小窗 — 实时显示角度和触控状态
    # ═══════════════════════════════════════

    def _create_hud(self):
        """创建小型 tkinter 窗口，实时显示 Yaw/Pitch/Roll + 触控状态"""
        import tkinter as tk
        self._hud_root = tk.Tk()
        self._hud_root.title("Arcball HUD")
        self._hud_root.geometry("380x148+10+10")
        self._hud_root.attributes('-topmost', True)
        self._hud_root.configure(bg='#0d0d1a')
        self._hud_root.protocol("WM_DELETE_WINDOW", self._on_hud_close)

        # 角度大字
        self._hud_angles = tk.Label(
            self._hud_root,
            text="Yaw:   +0.00\nPitch: +0.00\nRoll:  +0.00",
            font=('Consolas', 15, 'bold'), fg='#00ff88', bg='#0d0d1a',
            justify='left', anchor='w')
        self._hud_angles.pack(padx=12, pady=(8, 0))

        # 状态栏
        self._hud_status = tk.Label(
            self._hud_root,
            text="FPS:  0  [TOUCH:NO DATA]",
            font=('Consolas', 10), fg='#888', bg='#0d0d1a',
            anchor='w')
        self._hud_status.pack(padx=12, pady=(2, 0), fill='x')

        # 平移 + 缩放显示
        self._hud_trans = tk.Label(
            self._hud_root,
            text="X:+0.00 Y:+0.00 Z:+0.00  S:1.00",
            font=('Consolas', 10), fg='#666', bg='#0d0d1a',
            anchor='w')
        self._hud_trans.pack(padx=12, pady=(0, 6), fill='x')

        # 操作提示
        self._hud_hint = tk.Label(
            self._hud_root,
            text="1F=yaw/pitch  2F=rotate  R=reset  Q/Esc=quit",
            font=('Consolas', 8), fg='#555', bg='#0d0d1a',
            anchor='w')
        self._hud_hint.pack(padx=12, pady=(0, 4), fill='x')

        self._last_hud_update = 0.0

    def _on_hud_close(self):
        """HUD 窗口关闭 → 退出整个程序"""
        self._running = False

    # ═══════════════════════════════════════
    # 动画帧回调（替代 _render_loop）
    # ═══════════════════════════════════════

    def _on_animation_frame(self, vis):
        """每帧由 Open3D 调用：处理触控 → 更新模型 → 刷新显示"""
        if not self._running:
            vis.close()
            return False

        # ── 首帧：初始化相机（viewport 此时已就绪） ──
        if getattr(self, '_camera_needs_init', False):
            ctrl = vis.get_view_control()
            ctrl.set_front([0.0, -0.3, -1.0])
            ctrl.set_up([0.0, 1.0, 0.0])
            ctrl.set_lookat([0.0, 0.0, 0.0])
            ctrl.set_zoom(1.0)
            self._camera_needs_init = False

        # ── 触控 → Arcball ──
        self._process_touch()

        # ── 旋转模型 ──
        self._apply_rotation()

        # ── 更新几何体 ──
        if self._display_mesh is not None:
            vis.update_geometry(self._display_mesh)

        # 坐标轴跟随模型旋转
        if self._coord_frame is not None:
            rot_mat = quat_to_matrix(self._view_quat)
            cf_verts = np.asarray(
                o3d.geometry.TriangleMesh.create_coordinate_frame(size=0.3).vertices)
            cf_verts_rot = cf_verts @ rot_mat.T
            self._coord_frame.vertices = o3d.utility.Vector3dVector(cf_verts_rot)
            vis.update_geometry(self._coord_frame)

        # ── 刷新显示（节流到 ~10 Hz） ──
        now = time.time()
        if not hasattr(self, '_last_title_update'):
            self._last_title_update = 0.0
            self._fps_frame_count = 0
            self._fps_last_time = now

        self._fps_frame_count += 1

        if now - self._last_title_update >= 0.1:
            yaw, pitch, roll = self._get_angles()
            elapsed = max(now - self._fps_last_time, 0.001)
            fps = self._fps_frame_count / elapsed

            # ── 触控状态字符串 ──
            two_finger = (self._prev_two_finger is not None)
            if self.use_mouse:
                ts, color = "MOUSE", '#ffaa00'
            elif self._touch_frame_count == 0:
                ts, color = "NO DATA", '#ff4444'
            elif two_finger:
                ts, color = f"2F ROT #{self._touch_frame_count}", '#ff44ff'
            elif self._touch_active:
                ts, color = f"DRAG #{self._touch_frame_count}", '#00ff88'
            else:
                ts, color = f"IDLE #{self._touch_frame_count}", '#888888'

            # ── 更新 tkinter HUD ──
            if hasattr(self, '_hud_root') and self._hud_root:
                angle_text = (f"Yaw:   {yaw:+7.2f}\n"
                              f"Pitch: {pitch:+7.2f}\n"
                              f"Roll:  {roll:+7.2f}")
                try:
                    self._hud_angles.config(text=angle_text, fg=color)
                    self._hud_status.config(
                        text=f"FPS: {fps:3.0f}  [TOUCH:{ts}]", fg=color)
                    tx, ty, tz = self._model_translation
                    sc = self._model_scale
                    self._hud_trans.config(
                        text=f"X:{tx:+6.2f} Y:{ty:+6.2f} Z:{tz:+6.2f}  S:{sc:.2f}",
                        fg='#ffaa00' if two_finger else '#555')
                    self._hud_root.update()
                except Exception:
                    pass

            # ── 控制台输出 ──
            print(f"\rYaw:{yaw:+8.2f}  Pitch:{pitch:+8.2f}  Roll:{roll:+8.2f}  "
                  f"FPS:{fps:4.0f}  [TOUCH:{ts}]  ", end='', flush=True)

            self._fps_frame_count = 0
            self._fps_last_time = now
            self._last_title_update = now

        return True

    # ═══════════════════════════════════════
    # 键盘回调（VisualizerWithKeyCallback 兼容签名）
    # ═══════════════════════════════════════

    def _on_key(self, vis, *args):
        """
        键盘回调 — 兼容多种 Open3D 版本签名：
          v0.12-0.14:  vis → key, action, mods?
          v0.15+:      vis, key, action
        """
        # 解析参数
        key = args[0] if len(args) >= 1 else -1
        action = args[1] if len(args) >= 2 else 1   # 默认按下

        if action != 1:   # 只响应按下事件
            return True

        if key == ord('R') or key == ord('r'):
            self._view_quat = np.array([1.0, 0.0, 0.0, 0.0])
            self._model_translation = np.array([0.0, 0.0, 0.0])
            self._model_scale = 1.0
            self._scale_at_start = 1.0
            self._prev_contact = None
            self._finger_start_x = None
            self._prev_two_finger = None
            self._two_finger_zone = None
            self._two_finger_start = None
            y, p, r = self._get_angles()
            print(f"\n[Reset] Yaw:{y:+.1f} Pitch:{p:+.1f} Roll:{r:+.1f}  "
                  f"XYZ:(0,0,0) Scale:1.0")

        elif key == ord('Q') or key == ord('q') or key == 27:
            print("\n[Quit]")
            self._running = False
            vis.close()
            return False

        return True


    # ═══════════════════════════════════════
    # 鼠标模拟回调
    # ═══════════════════════════════════════

    def _on_mouse_button(self, vis, button, action, mods):
        if button == 0:
            if action == 1:
                self._mouse_down = True
                self._prev_contact = None  # 触发重新记录起始位置
            elif action == 0:
                self._mouse_down = False
                self._prev_contact = None
                self._finger_start_x = None
                self._prev_two_finger = None
        return True

    def _on_mouse_move(self, vis, x, y):
        if not self.use_mouse:
            return True
        mx = (x / 1280.0) * self.TOUCH_RANGE_X
        my = (y / 800.0)  * self.TOUCH_RANGE_Y
        if self._mouse_down:
            # 首次按下: 记录起始X确定切线轴角度
            if self._prev_contact is None:
                self._finger_start_x = mx
                self._touch_theta = (mx / self.TOUCH_RANGE_X) * 2.0 * math.pi
                self._prev_contact = {'x': mx, 'y': my, 'status': 0x07}
                self._touch_active = True
                return True

            if self._prev_contact is not None:
                dx = mx - self._prev_contact['x']
                dy = my - self._prev_contact['y']
                if abs(dx) > 0.5 or abs(dy) > 0.5:
                    # 圆柱面：水平→Yaw(绕Y), 竖向→绕切线轴倾斜
                    yaw_rad  = dx / self.TOUCH_RANGE_X * math.radians(self.YAW_FULL_SWIPE_DEG)
                    half_yaw = yaw_rad / 2.0
                    dq_yaw   = np.array([math.cos(half_yaw), 0.0, math.sin(half_yaw), 0.0])

                    pitch_rad  = -dy / self.TOUCH_RANGE_Y * math.radians(self.PITCH_FULL_SWIPE_DEG)
                    half_pitch = pitch_rad / 2.0
                    theta = (self._finger_start_x / self.TOUCH_RANGE_X) * 2.0 * math.pi
                    # 切线: 垂直于径向(cosθ,0,sinθ) = (-sinθ, 0, cosθ)
                    axis_x = -math.sin(theta)
                    axis_z =  math.cos(theta)
                    dq_tilt = np.array([math.cos(half_pitch),
                                        axis_x * math.sin(half_pitch),
                                        0.0,
                                        axis_z * math.sin(half_pitch)])

                    # yaw first (世界Y轴), tilt second (世界切线轴)
                    q_temp = quat_mul(dq_yaw, self._view_quat)
                    self._view_quat = quat_mul(dq_tilt, q_temp)
            self._prev_contact = {'x': mx, 'y': my, 'status': 0x07}
            self._touch_active = True
        else:
            self._touch_active = False
        return True

    def _on_mouse_scroll(self, vis, x, y):
        return True

    # ═══════════════════════════════════════
    # 主入口
    # ═══════════════════════════════════════

    def run(self):
        """主入口"""
        # 1. 加载模型
        self._load_model()

        # 2. 启动触控线程
        if not self.use_mouse:
            self._start_touch_thread()
            dev_ok = "OK" if self._hwnd else "NOT FOUND (check USB)"
            print(f"[Touch] thread started | device: {dev_ok}")
        else:
            print(f"[Input] mouse mode | drag=rotate  scroll=zoom")

        # 3. Open3D 场景（含全部回调注册）
        self._setup_scene()

        # 4. Tkinter HUD 小窗
        self._create_hud()

        # 5. 操作提示
        print()
        print("=" * 60)
        print("  Touch Arcball 3D Viewer")
        print("  " + "-" * 56)
        if self.use_mouse:
            print("  INPUT: MOUSE (left-drag=rotate)")
        else:
            received = "WAITING..." if self._touch_frame_count == 0 else f"ACTIVE ({self._touch_frame_count} frames)"
            print(f"  INPUT: ETM-P64 TOUCH  [{received}]")
            if self._hwnd is None:
                print("  WARNING: Touch device not found - check USB connection!")
        print("  HUD:   top-left overlay shows angles + touch status")
        print("  Keys:  R=reset   Q/Esc=quit")
        print("=" * 60)
        print()

        # 6. 阻塞式运行（动画回调驱动每一帧 + HUD 刷新）
        self._vis.run()

        # 7. 清理
        self._running = False
        self._vis.destroy_window()
        if hasattr(self, '_hud_root') and self._hud_root:
            try:
                self._hud_root.destroy()
            except Exception:
                pass
        print("\nExited\n")

# ═══════════════════════════════════════════
# CLI 入口
# ═══════════════════════════════════════════

def main():
    parser = argparse.ArgumentParser(
        description='ETM-P64 触控屏 Arcball 3D 模型旋转查看器')

    parser.add_argument('model', nargs='?',
                        default=os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                            'donald_trump.glb'),
                        help='GLB/GLTF 模型文件路径  (默认: donald_trump.glb)')

    parser.add_argument('--mouse', action='store_true',
                        help='鼠标模拟触控模式（无 ETM-P64 触控屏时调试用）')

    parser.add_argument('--list', action='store_true',
                        help='列出当前目录下所有 GLB 模型')

    args = parser.parse_args()

    # --list: 列出可用模型
    if args.list:
        model_dir = os.path.dirname(os.path.abspath(__file__))
        glb_files = [f for f in os.listdir(model_dir) if f.lower().endswith('.glb')]
        glb_files.sort(key=lambda f: os.path.getsize(os.path.join(model_dir, f)), reverse=True)

        print(f"\n📁 {model_dir}")
        print(f"   GLB 模型 ({len(glb_files)} 个):\n")
        for i, f in enumerate(glb_files, 1):
            size_mb = os.path.getsize(os.path.join(model_dir, f)) / (1024 * 1024)
            print(f"  {i:3d}. {f}  ({size_mb:.1f} MB)")
        print()
        return 0

    # 检查模型文件
    if not os.path.exists(args.model):
        print(f"❌ 模型文件不存在: {args.model}")
        print(f"   使用 --list 查看可用模型")
        return 1

    # 启动查看器
    viewer = TouchArcballViewer(args.model, use_mouse=args.mouse)
    try:
        viewer.run()
    except KeyboardInterrupt:
        print("\n\n用户中断 (Ctrl+C)")
        viewer._running = False
    except Exception as e:
        print(f"\n❌ 运行错误: {e}")
        import traceback
        traceback.print_exc()
        viewer._running = False
        return 1

    return 0


if __name__ == '__main__':
    sys.exit(main())
