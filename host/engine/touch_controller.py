#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
engine/touch_controller.py — ETM-P64 触控屏 Arcball 控制器
===========================================================
轻量级触控控制器，为 VoxelSlicer 提供触控屏驱动的旋转/平移/缩放。

特性:
  - pyusb/WinUSB 直读 (优先) — 不经过 Windows HID 驱动, 不控光标
  - Windows Raw Input 回退 — 自动降级
  - Arcball 四元数旋转 (Shoemake 1992)
  - 单指: Yaw (水平) + Pitch (垂直)
  - 双指: Roll (旋转) + 缩放 (Pinch) + 平移 (滑动)
  - 触控状态通过回调实时通知 GUI
  - 鼠标模拟模式 (无需触控硬件)

前置:
  pip install pyusb libusb-package numpy
  Zadig 把 VID_3356&PID_3003 驱动换成 WinUSB (可选, 用于USB直读)

用法:
    from engine.touch_controller import TouchController

    ctrl = TouchController(on_update=my_callback, use_mouse=False, canvas_widget=my_canvas)
    ctrl.start()
    # ... 触控中 ...
    state = ctrl.get_state()  # {'yaw_delta', 'pitch_delta', 'scale', 'pan_x', 'pan_y', ...}
    ctrl.stop()

设计原则:
  - 不依赖 Open3D (纯 numpy + ctypes)
  - 线程安全: 后台线程读取触控 → lock → 主线程读取
  - 不创建任何窗口 (由调用方提供 canvas 用于鼠标模拟)
"""

import ctypes
from ctypes import wintypes, Structure, POINTER, byref, sizeof, cast
import os
import time
import math
import struct
import threading
import numpy as np

__all__ = ['TouchController', 'quat_to_euler', 'HAS_TOUCH_SUPPORT', 'HAS_USB_TOUCH']

# ═══════════════════════════════════════════════════════════════════════════
# 平台检测
# ═══════════════════════════════════════════════════════════════════════════

HAS_TOUCH_SUPPORT = (os.name == 'nt')

# ── pyusb/WinUSB 直读检测 ──
try:
    import usb.core
    import usb.backend.libusb1
    import usb.util
    import libusb_package
    _usb_backend = usb.backend.libusb1.get_backend(
        find_library=libusb_package.find_library)
    if _usb_backend is not None:
        HAS_USB_TOUCH = True
    else:
        HAS_USB_TOUCH = False
except ImportError:
    HAS_USB_TOUCH = False

_VID, _PID = 0x3356, 0x3003

# ═══════════════════════════════════════════════════════════════════════════
# ETM-P64 触控数据解析
# ═══════════════════════════════════════════════════════════════════════════

HEADER      = bytes([0x40, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x02])
HEADER_LEN  = 9
CONTACT_SZ  = 6
STOP_ZEROS  = 5


def parse_etm_touch(data: bytes) -> dict:
    """解析 ETM-P64 HID 触控报告 (USB 直读 / Raw Input 通用).

    USB 直读格式 (无前缀, 坐标 big-endian):
      [0]      02            Report ID
      [1]      07/04         帧状态: 07=按下  04=抬起
      [2..7]   00 xx xx xx  xx xx  触点0: [ID][Flags][X BE 2B][Y BE 2B]
      [8..]    ...           触点1...
      终止:     连续 5 个 0x00

    Raw Input 格式 (有 9B 前缀, 坐标可能 LE/BE):
      [0..8]   40 00 00 00 01 00 00 00 02  前缀 + Report ID
      [9]      07/04         帧状态
      [10..]   触点 (同上结构)
      终止:     连续 5 个 0x00

    Returns:
        {'status': int, 'contacts': [{'id','status','x','y'}, ...]}
    """
    if len(data) < 5:
        return {'status': 0, 'contacts': []}

    # ── 检测格式: USB 直读以 02 开头, Raw Input 以 40 开头 ──
    if data[0] == 0x02:
        payload = data               # USB: 直接用
        is_usb = True
    elif len(data) >= 9 and data[:9] == HEADER:
        payload = data[HEADER_LEN:]  # Raw Input: 跳过 9B 前缀
        is_usb = False
    else:
        # 回退: 搜索 02 07 / 02 04
        for i in range(min(16, len(data) - 1)):
            if data[i] == 0x02 and data[i + 1] in (0x04, 0x07):
                payload = data[i:]
                is_usb = True
                break
        else:
            return {'status': 0, 'contacts': []}

    if len(payload) < 4:
        return {'status': 0, 'contacts': []}

    frame_status = payload[1]  # 0x07=激活, 0x04=抬起

    contacts = []
    offset = 2  # 跳过 Report ID + Status

    while len(contacts) < 10:
        if offset + CONTACT_SZ > len(payload):
            break

        chunk = payload[offset:offset + CONTACT_SZ]

        if all(b == 0 for b in chunk):
            if offset + STOP_ZEROS <= len(payload) and \
               all(b == 0 for b in payload[offset:offset + STOP_ZEROS]):
                break

        cid    = chunk[0]
        flags  = chunk[1]

        # USB: big-endian 坐标;  Raw Input: 尝试 BE, 失败则 LE
        x_be = (chunk[2] << 8) | chunk[3]
        y_be = (chunk[4] << 8) | chunk[5]
        x_le = chunk[2] | (chunk[3] << 8)
        y_le = chunk[4] | (chunk[5] << 8)

        x = x_be if (0 <= x_be <= 20000) else x_le
        y = y_be if (0 <= y_be <= 20000) else y_le

        contacts.append({
            'id': cid, 'status': frame_status,
            'flags': flags, 'x': x, 'y': y,
        })
        offset += CONTACT_SZ

    return {'status': frame_status, 'contacts': contacts}


# ═══════════════════════════════════════════════════════════════════════════
# 四元数 / Arcball 数学
# ═══════════════════════════════════════════════════════════════════════════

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
    """四元数 [w, x, y, z] → Roll / Pitch / Yaw（度）, XYZ 内旋

    分解为 XYZ 欧拉角, 匹配 voxelizer 的 get_rotation_matrix_from_xyz([rx, ry, rz]).
    返回: (yaw, pitch, roll) — 兼容现有 API, yaw=rot_z, pitch=rot_y, roll=rot_x.
    """
    q = quat_normalize(q)
    w, x, y, z = q

    # 旋转矩阵元素 (四元数 → 矩阵)
    r11 = 1 - 2*(y*y + z*z)
    r12 = 2*(x*y - w*z)
    r13 = 2*(x*z + w*y)
    r21 = 2*(x*y + w*z)
    r22 = 1 - 2*(x*x + z*z)
    r23 = 2*(y*z - w*x)
    r31 = 2*(x*z - w*y)
    r32 = 2*(y*z + w*x)
    r33 = 1 - 2*(x*x + y*y)

    # XYZ 顺序: R = Rx * Ry * Rz
    # rx (Roll):  atan2(r32, r33)
    # ry (Pitch): asin(-r31)
    # rz (Yaw):   atan2(r21, r11)

    pitch = math.asin(max(-1.0, min(1.0, -r31)))
    cos_p = math.cos(pitch)

    if abs(cos_p) > 1e-8:
        yaw  = math.atan2(r21, r11)
        roll = math.atan2(r32, r33)
    else:
        yaw  = 0.0
        roll = math.atan2(-r23, r22)

    return math.degrees(yaw), math.degrees(pitch), math.degrees(roll)


# ═══════════════════════════════════════════════════════════════════════════
# Windows Raw Input API 结构体 (模块级别, 避免类作用域问题)
# ═══════════════════════════════════════════════════════════════════════════

if HAS_TOUCH_SUPPORT:
    _user32   = ctypes.windll.user32
    _kernel32 = ctypes.windll.kernel32

    _SZ = ctypes.sizeof(ctypes.c_void_p)
    _LP = ctypes.c_longlong if _SZ == 8 else ctypes.c_long
    _WP = ctypes.c_ulonglong if _SZ == 8 else ctypes.c_ulong

    _WM_INPUT        = 0x00FF
    _RID_INPUT       = 0x10000003
    _RIDEV_INPUTSINK = 0x00000100
    _RIM_TYPEHID     = 2

    class _WNDCLASSEXW(Structure):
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

    class _RAWINPUTDEVICE(Structure):
        _fields_ = [
            ("usUsagePage", wintypes.USHORT),
            ("usUsage",     wintypes.USHORT),
            ("dwFlags",     wintypes.DWORD),
            ("hwndTarget",  wintypes.HWND),
        ]

    class _RAWINPUTHEADER(Structure):
        _fields_ = [
            ("dwType",  wintypes.DWORD),
            ("dwSize",  wintypes.DWORD),
            ("hDevice", wintypes.HANDLE),
            ("wParam",  wintypes.WPARAM),
        ]

    class _MSG(Structure):
        _fields_ = [
            ("hwnd",    wintypes.HWND),
            ("message", wintypes.UINT),
            ("wParam",  _WP),
            ("lParam",  _LP),
            ("time",    wintypes.DWORD),
            ("pt_x",    wintypes.LONG),
            ("pt_y",    wintypes.LONG),
        ]

    _WNDPROC = ctypes.WINFUNCTYPE(_LP, wintypes.HWND, wintypes.UINT, _WP, _LP)
    _user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, _WP, _LP]
    _user32.DefWindowProcW.restype = _LP

# ═══════════════════════════════════════════════════════════════════════════
# TouchController — 主类
# ═══════════════════════════════════════════════════════════════════════════

class TouchController:
    """ETM-P64 触控屏 Arcball 控制器.

    在后台线程中读取 Windows Raw Input 触控数据,
    处理手势 (单指旋转, 双指缩放/平移/Roll, 三指 Z 间距),
    通过回调通知 GUI 更新。

    Attributes:
        on_update: callable(state_dict) — 触控状态变化时调用
        use_mouse: bool — True = 用鼠标模拟触控
        canvas_widget: tk.Widget — 鼠标模拟用的 canvas (需绑定事件)
    """

    # ── 触控屏坐标范围 ──
    TOUCH_RANGE_X  = 20000.0
    TOUCH_RANGE_Y  = 20000.0

    # ── 灵敏度 ──
    YAW_FULL_SWIPE_DEG   = 180.0      # 整屏横扫 = 180° yaw
    PITCH_FULL_SWIPE_DEG = 180.0      # 整屏上下 = 180° tilt
    ROLL_SENSITIVITY     = 1.0        # 双指旋转 1:1

    # ── 平移 / 缩放灵敏度 ──
    TRANSLATE_SENS_X     = 3.0 / 20000.0   # 整屏滑动 = 3 单位平移 X
    TRANSLATE_SENS_Y     = 3.0 / 20000.0   # 整屏滑动 = 3 单位平移 Y
    TRANSLATE_SENS_Z     = 3.0 / 20000.0   # 整屏滑动 = 3 单位平移 Z
    SCALE_MIN            = 0.1
    SCALE_MAX            = 5.0
    PINCH_SENSITIVITY    = 0.25            # 双指缩放灵敏度 (<1=更不敏感, 默认0.25)
    Z_SPACING_SENSITIVITY = 3.0            # 三指上下拉满整屏 → z 间距放大 (1.0 + 此值) 倍

    def __init__(self, on_update=None, use_mouse=False, canvas_widget=None,
                 yaw_sensitivity=None, pitch_sensitivity=None, roll_sensitivity=None,
                 translate_sensitivity=None, pinch_sensitivity=None,
                 z_spacing_sensitivity=None,
                 theta_offset_deg=60.0):
        """
        Args:
            on_update: callable(dict) — 触控状态变化回调
            use_mouse: bool, True = 鼠标模拟触控
            canvas_widget: tk.Widget, 鼠标模拟用的 canvas
            yaw_sensitivity: float, 整屏横扫对应多少度 Yaw (默认 180)
            pitch_sensitivity: float, 整屏上下对应多少度 Pitch (默认 90)
            roll_sensitivity: float, 双指旋转灵敏度 (默认 1.0, 1:1)
            translate_sensitivity: float, 整屏滑动对应多少单位平移 (默认 3/20000)
            pinch_sensitivity: float, 缩放灵敏度 (默认 0.25, <1=更不敏感)
            z_spacing_sensitivity: float, 三指上下拉满整屏放大的 z 间距倍率增量 (默认 3.0)
            theta_offset_deg: float, 触控点方位角偏移 (度), 加到由触控位置计算的theta上
        """
        self.on_update = on_update
        self.use_mouse = use_mouse
        self.canvas_widget = canvas_widget

        # ── 灵敏度 (实例属性, 可覆盖类默认值) ──
        self.yaw_sens = (yaw_sensitivity if yaw_sensitivity is not None
                         else TouchController.YAW_FULL_SWIPE_DEG)
        self.pitch_sens = (pitch_sensitivity if pitch_sensitivity is not None
                           else TouchController.PITCH_FULL_SWIPE_DEG)
        self.roll_sens = (roll_sensitivity if roll_sensitivity is not None
                          else TouchController.ROLL_SENSITIVITY)
        self.trans_sens = (translate_sensitivity if translate_sensitivity is not None
                           else TouchController.TRANSLATE_SENS_X)
        self.pinch_sens = (pinch_sensitivity if pinch_sensitivity is not None
                           else TouchController.PINCH_SENSITIVITY)
        self.z_spacing_sens = (z_spacing_sensitivity if z_spacing_sensitivity is not None
                               else TouchController.Z_SPACING_SENSITIVITY)

        # ── 触控点方位偏移 (度) ──
        self._theta_offset_deg = theta_offset_deg

        # ── 共享触控状态 (后台线程写入, 主线程读取) ──
        self._lock = threading.Lock()
        self._latest_contacts = []
        self._touch_active = False
        self._touch_frame_count = 0
        self._running = False

        # ── 手势状态 ──
        self._prev_contact = None           # 单指: 上一帧触点 {'x','y','status'}
        self._prev_two_finger = None        # 双指: (mx, my, angle_rad)
        self._two_finger_start = None       # 双指起始: (mx, my, dist)
        self._two_finger_zone = None        # 锁定区域: 'front'|'right'|'back'|'left'
        self._one_finger_start = None       # 单指起始: (x, y) — 用于计算累计位移
        self._three_finger_start = None     # 三指起始: 组中点与第三指的竖向距离 (base_dy)
        self._three_finger_pair = None      # 三指锁定的分组索引 (pi, pj, pk)
        self._last_active_count = 0         # 调试: 上次活动触点数 (用于打印切换)
        self._last_zsp_print_time = 0.0     # 调试: z_spacing 打印节流时间戳

        # ── 累积输出值 ──
        self._touch_quat = np.array([1.0, 0.0, 0.0, 0.0])
        self.scale = 1.0
        self._scale_at_start = 1.0
        self.z_spacing = 1.0
        self._z_spacing_at_start = 1.0
        self.pan_x = 0.0
        self.pan_y = 0.0
        self.pan_z = 0.0
        self.gesture_type = 'none'

        # ── Raw Input 线程 ──
        self._touch_thread = None
        self._hwnd = None
        self._wndproc_ref = None

        # ── 鼠标模拟状态 ──
        self._mouse_down = False
        self._mouse_x = 0
        self._mouse_y = 0

        # ── 回调节流 ──
        self._last_callback_time = 0.0
        self._callback_throttle = 0.033  # ~30 Hz

    # ═══════════════════════════════════════════════════════════════════
    # 公开方法
    # ═══════════════════════════════════════════════════════════════════

    def start(self):
        """启动触控读取 (后台线程).  优先 USB 直读, 回退 Raw Input."""
        if self._running:
            return
        self._running = True
        self._reset_state()

        if self.use_mouse:
            self._setup_mouse()
            print("[TouchCtrl] 鼠标模拟模式已启动")
        elif HAS_USB_TOUCH:
            # 优先: pyusb/WinUSB 直读 (不控光标)
            self._start_usb_thread()
            print(f"[TouchCtrl] USB 直读已启动 (端点 0x81)")
        elif HAS_TOUCH_SUPPORT:
            # 回退: Windows Raw Input (会控制光标)
            self._start_touch_thread()
            dev_ok = "OK" if self._hwnd else "NOT FOUND"
            print(f"[TouchCtrl] Raw Input 已启动 | 设备: {dev_ok}")
        else:
            print("[TouchCtrl] 非 Windows 平台, 触控不可用")

    def stop(self):
        """停止触控读取."""
        self._running = False
        if self._touch_thread and self._touch_thread.is_alive():
            self._touch_thread.join(timeout=0.5)
        self._touch_thread = None
        self._reset_state()
        print("[TouchCtrl] 已停止")

    def get_state(self) -> dict:
        """获取当前触控状态 (线程安全).

        从四元数分解 XYZ 欧拉角返回 yaw/pitch/roll.
        XYZ 分解: dq_yaw(绕Z) → yaw, dq_pitch(绕X) → roll, 残差 → pitch.
        """
        with self._lock:
            yaw, pitch, roll = quat_to_euler(self._touch_quat)
            return {
                'yaw_delta': yaw,
                'pitch_delta': pitch,
                'roll_delta': roll,
                'scale': self.scale,
                'z_spacing': self.z_spacing,
                'pan_x': self.pan_x,
                'pan_y': self.pan_y,
                'pan_z': self.pan_z,
                'touch_active': self._touch_active,
                'gesture_type': self.gesture_type,
                'touch_theta': getattr(self, '_touch_theta', None),
                'touch_start_x': getattr(self, '_touch_start_x', None),
                'touch_current_x': getattr(self, '_touch_current_x', None),
            }

    def reset(self):
        """重置所有累积状态."""
        with self._lock:
            self._reset_state()

    def is_running(self) -> bool:
        return self._running

    @property
    def theta_offset_deg(self) -> float:
        """触控点方位角偏移 (度)."""
        return self._theta_offset_deg

    @theta_offset_deg.setter
    def theta_offset_deg(self, value: float):
        """设置触控点方位角偏移 (度).

        运行时动态修改, 下一个手势的 theta 生效。
        不需要重置累积状态 (除非已在拖拽中, 但 theta 只用于 tilt 轴方向,
        偏移变化不影响已累积的旋转增量).
        """
        self._theta_offset_deg = float(value)

    def _reset_state(self):
        """清零累积值 (内部使用, 不加锁)."""
        self._prev_contact = None
        self._prev_two_finger = None
        self._two_finger_start = None
        self._two_finger_zone = None
        self._one_finger_start = None
        self._three_finger_start = None
        self._three_finger_pair = None
        self._touch_quat = np.array([1.0, 0.0, 0.0, 0.0])
        self._scale_at_start = 1.0
        self.scale = 1.0
        self._z_spacing_at_start = 1.0
        self.z_spacing = 1.0
        self.pan_x = 0.0
        self.pan_y = 0.0
        self.pan_z = 0.0
        self.gesture_type = 'none'
        self._touch_theta = None
        self._touch_start_x = None
        self._touch_current_x = None

    def _notify(self, force=False):
        """回调通知 (~30 Hz 节流).

        Args:
            force: True = 强制发送 (用于手势结束等关键事件, 不节流)
        """
        now = time.time()
        if not force and now - self._last_callback_time < self._callback_throttle:
            return
        self._last_callback_time = now
        if self.on_update:
            try:
                self.on_update(self.get_state())
            except Exception:
                pass

    # ═══════════════════════════════════════════════════════════════════
    # 手势处理
    # ═══════════════════════════════════════════════════════════════════

    def _process_touch_contacts(self):
        """处理触控数据 (由触控线程或鼠标回调调用)."""
        with self._lock:
            contacts = list(self._latest_contacts)

        if not contacts:
            # 手指全部抬起 → 重置手势状态 (强制通知, 不节流)
            if (self._prev_contact is not None or self._prev_two_finger is not None
                    or self._three_finger_start is not None):
                self._prev_contact = None
                self._prev_two_finger = None
                self._two_finger_start = None
                self._two_finger_zone = None
                self._one_finger_start = None
                self._three_finger_start = None
                self._three_finger_pair = None
                self.gesture_type = 'none'
                self._notify(force=True)   # 手势结束必须通知, 否则滑条永不更新
            return

        active = [c for c in contacts if c['status'] == 0x07]
        n = len(active)

        # 调试: 触点数变化时打印, 便于观察三指是否被识别
        if n != self._last_active_count:
            print(f"[TouchCtrl] 活动触点数 {self._last_active_count} -> {n}")
            self._last_active_count = n

        # ── 三指及以上: Z 间距 (最近两指组中点 vs 第三指) ──
        # 与二指互斥: 触点数 > 2 时只做 Z 间距, 不做缩放/z平移。
        if n >= 3:
            self._prev_contact = None
            self._one_finger_start = None
            self._prev_two_finger = None
            self._two_finger_start = None
            self._two_finger_zone = None
            self._process_three_finger(active[:3])
            self._notify()
            return

        # ── 双指模式 (缩放 / 平移 / Roll) — 仅恰好 2 指 ──
        if n == 2:
            self._prev_contact = None
            self._one_finger_start = None   # 切入双指, 清掉单指起点
            self._three_finger_start = None
            self._three_finger_pair = None
            self._process_two_finger(active)
            self._notify()
            return

        # ── 单指模式 (旋转) ──
        if n == 1:
            self._prev_two_finger = None
            self._two_finger_start = None
            self._two_finger_zone = None
            self._three_finger_start = None
            self._three_finger_pair = None
            # 如果是从双指切回来, _one_finger_start 是 None, 会重新记录起点
            self._process_one_finger(active[0])
            self._notify()
            return

        # ── 无活动触点 (手指全部抬起, 硬件发送 status=0x04) ──
        # 关键: 必须强制通知, 否则滑条永不更新, 累积失效。
        # 注意: 这里只清标记, 不清累积值 — 累积值要随 get_state() 一起
        # 发给 GUI 端同步到滑条, 之后由 GUI 的 touch_ctrl.reset() 归零。
        if (self._prev_contact is not None or self._prev_two_finger is not None
                or self._three_finger_start is not None):
            self._prev_contact = None
            self._prev_two_finger = None
            self._two_finger_start = None
            self._two_finger_zone = None
            self._one_finger_start = None
            self._three_finger_start = None
            self._three_finger_pair = None
            self.gesture_type = 'none'
            self._notify(force=True)

    def _process_one_finger(self, contact):
        """单指: 水平=Yaw (绕Z), 竖向=绕切线轴旋转使模型向触控点倾斜.

        触控膜为环形圆柱面 (左右相接):
          - X增大 → 绕圆柱顺时针旋转 (从上方俯视)
          - θ = -(X / TOUCH_RANGE_X) * 2π, 顺时针走向
          - 水平滑动: Yaw 绕世界Z轴 (控制模型转向)
          - 竖向滑动: 绕切线轴旋转 = (-sinθ, cosθ, 0)
            切线轴垂直于触控点方向(径向), 旋转后模型向触控点倾斜.
            例: θ=0°(右侧)→切线=(0,1,0)→绕Y轴→模型倾向+X(右侧)
                θ=-90°(前方)→切线=(1,0,0)→绕X轴→模型倾向+Y(前方)

        四元数: q = dq_tilt(绕切线轴) · dq_yaw(绕Z)
        绕Z的Yaw映射到 rot_z slider, 绕切线轴的Tilt按θ分解到 rot_x+rot_y.
        """
        cx = max(0.0, min(self.TOUCH_RANGE_X, float(contact['x'])))
        cy = max(0.0, min(self.TOUCH_RANGE_Y, float(contact['y'])))

        if self._one_finger_start is None:
            self._one_finger_start = (cx, cy)
            self._prev_contact = {'x': cx, 'y': cy, 'status': 0x07}
            # 记录起始X用于确定切线轴角度 (顺时针, X增大→θ减小)
            # theta = 位置比例计算的角度 + 用户配置的偏移
            theta = -(cx / self.TOUCH_RANGE_X) * 2.0 * math.pi + math.radians(self._theta_offset_deg)
            self._touch_theta = theta
            self._touch_start_x = cx
            self._touch_current_x = cx
            return

        start_x, start_y = self._one_finger_start
        total_dx = cx - start_x
        total_dy = cy - start_y

        if abs(total_dx) > 0.5 or abs(total_dy) > 0.5:
            # 水平: Yaw 绕世界Z轴
            yaw_deg = -total_dx / self.TOUCH_RANGE_X * self.yaw_sens
            yr = math.radians(yaw_deg)
            dq_yaw = np.array([math.cos(yr/2), 0.0, 0.0, math.sin(yr/2)])

            # 竖向: 绕切线轴旋转 (始终垂直于当前触控点径向, 跟随手指)
            # θ = 当前触控X坐标决定的方位角 + 用户配置的偏移
            tilt_deg = total_dy / self.TOUCH_RANGE_Y * self.pitch_sens
            tr = math.radians(tilt_deg)
            theta = -(cx / self.TOUCH_RANGE_X) * 2.0 * math.pi + math.radians(self._theta_offset_deg)
            # 切线方向 (垂直于径向, 在XY平面内)
            axis_x = -math.sin(theta)   # 切线X分量
            axis_y =  math.cos(theta)   # 切线Y分量
            half_tr = tr / 2.0
            dq_tilt = np.array([math.cos(half_tr),
                                axis_x * math.sin(half_tr),
                                axis_y * math.sin(half_tr),
                                0.0])

            # q = tilt(绕切线轴) · yaw(绕Z)  → 先yaw再tilt
            # 关键: 必须先yaw后tilt, 这样tilt在yaw后的世界坐标系中执行,
            # tilt方向才始终指向用户所在的圆柱面位置.
            self._touch_quat = quat_mul(dq_tilt, dq_yaw)
            self.gesture_type = 'rotate'

        self._touch_current_x = cx
        self._prev_contact = {'x': cx, 'y': cy, 'status': 0x07}

    def _process_two_finger(self, active):
        """双指: Roll + 缩放 + 平移."""
        c1, c2 = active[0], active[1]
        x1 = max(0.0, min(self.TOUCH_RANGE_X, float(c1['x'])))
        y1 = max(0.0, min(self.TOUCH_RANGE_Y, float(c1['y'])))
        x2 = max(0.0, min(self.TOUCH_RANGE_X, float(c2['x'])))
        y2 = max(0.0, min(self.TOUCH_RANGE_Y, float(c2['y'])))

        mx    = (x1 + x2) / 2.0
        my    = (y1 + y2) / 2.0
        angle = math.atan2(y2 - y1, x2 - x1)
        dist  = math.hypot(x2 - x1, y2 - y1)

        # 首次双指接触: 锁定区域 + 记录起始状态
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
            self._scale_at_start = self.scale      # 累积起点
            self._two_finger_start = (mx, my, dist)
            self._prev_two_finger = (mx, my, angle)
            self.gesture_type = 'two_finger'
            return

        start_mx, start_my, start_dist = self._two_finger_start

        # ── 缩放 (累积: 灵敏度衰减 + 手势开始时的 scale) ──
        # 靠拢(dist↓) → 缩小,  拉开(dist↑) → 放大
        # PINCH_SENSITIVITY < 1 → 手指移动的缩放效果被衰减
        if start_dist > 10.0:
            raw_ratio = dist / start_dist
            ratio = 1.0 + (raw_ratio - 1.0) * self.pinch_sens
            self.scale = max(self.SCALE_MIN, min(self.SCALE_MAX,
                self._scale_at_start * ratio))

        # ── 平移 (相对起始中点) ──
        tdx = mx - start_mx
        tdy = my - start_my

        if abs(tdx) > 1.0 or abs(tdy) > 1.0:
            zone = self._two_finger_zone
            if zone in ('front', 'back'):
                self.pan_x =  tdx * self.trans_sens
                self.pan_y =  0.0
            else:
                self.pan_x =  0.0
                self.pan_y =  tdx * self.trans_sens
            self.pan_z = -tdy * self.trans_sens
        else:
            # 手势作用后复位(仅在无变化时保持上次值，避免跳变)
            pass

        # ── Roll (双指旋转, 绕局部Z, post-multiply) ──
        prev_angle = self._prev_two_finger[2]
        d_angle = angle - prev_angle
        if d_angle > math.pi:
            d_angle -= 2.0 * math.pi
        elif d_angle < -math.pi:
            d_angle += 2.0 * math.pi

        if abs(d_angle) > 0.001:
            roll_rad = d_angle * self.roll_sens
            dq_roll = np.array([math.cos(roll_rad/2), 0.0, 0.0, math.sin(roll_rad/2)])
            self._touch_quat = quat_mul(self._touch_quat, dq_roll)

        self._prev_two_finger = (mx, my, angle)
        self.gesture_type = 'two_finger'

    def _process_three_finger(self, active):
        """三指: 最近两指为一组(取中点), 与第三指调整 Z 间距.

        从 3 个触点中找距离最近的两指作为一组, 组质心 = 两点中点;
        剩下的第三指为另一组。以两组质心的竖向距离作为唯一输入:
          - 上下拉大 (组中点与第三指竖向远离) → z_spacing 增大 → 层间分散
          - 上下缩小 (竖向靠拢)               → z_spacing 减小 → 层间压缩
          - 左右相对移动无效果 (只取竖向分量)

        三指与二指互斥: 触点数 > 2 时不做缩放/z平移, 只做 Z 间距。
        分组在手势开始时锁定 (最近两指的索引), 避免拖动中途两指交错
        导致 base 跳变。
        z_spacing 是相对手势起点 (self._z_spacing_at_start) 的累积倍率,
        手势结束由 GUI 端同步到 slider 并 reset 归 1。
        """
        pts = active[:3]
        x = [float(p['x']) for p in pts]
        y = [float(p['y']) for p in pts]

        # ── 手势开始: 锁定最近两指为一组 ──
        if self._three_finger_start is None:
            d01 = math.hypot(x[0] - x[1], y[0] - y[1])
            d02 = math.hypot(x[0] - x[2], y[0] - y[2])
            d12 = math.hypot(x[1] - x[2], y[1] - y[2])
            if d01 <= d02 and d01 <= d12:
                pi, pj, pk = 0, 1, 2
            elif d02 <= d01 and d02 <= d12:
                pi, pj, pk = 0, 2, 1
            else:
                pi, pj, pk = 1, 2, 0
            self._three_finger_pair = (pi, pj, pk)
            mid_y = (y[pi] + y[pj]) / 2.0
            base_dy = abs(mid_y - y[pk])
            self._three_finger_start = base_dy
            self._z_spacing_at_start = self.z_spacing
            self.gesture_type = 'three_finger'
            print(f"[TouchCtrl] 三指手势开始: 组=指{pi+1}指{pj+1}(中点y={mid_y:.0f}) "
                  f"vs 指{pk+1}, 竖向距离 base_dy={base_dy:.0f}, "
                  f"z_spacing 起点={self._z_spacing_at_start:.3f}")
            return

        # ── 手势进行中: 复用锁定的分组 ──
        pi, pj, pk = self._three_finger_pair
        mid_y = (y[pi] + y[pj]) / 2.0
        abs_dy = abs(mid_y - y[pk])
        base_dy = self._three_finger_start
        new_zsp = self.z_spacing
        if abs(abs_dy - base_dy) > 1.0:
            # 竖向远离 → delta>0 → 间距放大; 靠拢 → delta<0 → 间距缩小
            delta = (abs_dy - base_dy) / self.TOUCH_RANGE_Y * self.z_spacing_sens
            new_zsp = max(0.001, self._z_spacing_at_start * (1.0 + delta))
            self.z_spacing = new_zsp
            # 调试打印 (节流 ~10Hz, 避免刷屏)
            now = time.time()
            if now - self._last_zsp_print_time >= 0.1:
                self._last_zsp_print_time = now
                print(f"[TouchCtrl] 三指竖向距离 {base_dy:.0f} -> {abs_dy:.0f} "
                      f"(delta={delta:+.3f}), z_spacing={new_zsp:.3f}")

        self.gesture_type = 'three_finger'

    # ═══════════════════════════════════════════════════════════════════
    # 鼠标模拟 (用于无触控硬件时的调试)
    # ═══════════════════════════════════════════════════════════════════

    def _setup_mouse(self):
        """为 canvas 绑定鼠标事件来模拟触控."""
        if self.canvas_widget is None:
            print("[TouchCtrl] WARNING: use_mouse=True but no canvas_widget provided")
            return

        w = self.canvas_widget

        def on_press(event):
            self._mouse_down = True
            self._mouse_x = event.x
            self._mouse_y = event.y

        def on_drag(event):
            if not self._mouse_down:
                return
            # 将鼠标坐标映射到触控范围 [0, TOUCH_RANGE]
            cw = max(w.winfo_width(), 1)
            ch = max(w.winfo_height(), 1)
            tx = (event.x / cw) * self.TOUCH_RANGE_X
            ty = (event.y / ch) * self.TOUCH_RANGE_Y
            self._mouse_x = tx
            self._mouse_y = ty

            with self._lock:
                self._latest_contacts = [
                    {'id': 0, 'status': 0x07, 'x': tx, 'y': ty}
                ]
                self._touch_active = True
                self._touch_frame_count += 1
            self._process_touch_contacts()

        def on_release(event):
            self._mouse_down = False
            with self._lock:
                self._latest_contacts = []
                self._touch_active = False
            self._process_touch_contacts()

        def on_scroll(event):
            # 滚轮 = 缩放 (模拟双指 pinch)
            if event.delta > 0:
                self.scale = min(self.SCALE_MAX, self.scale * 1.1)
            else:
                self.scale = max(self.SCALE_MIN, self.scale / 1.1)
            self._notify()

        w.bind('<ButtonPress-1>', on_press, add='+')
        w.bind('<B1-Motion>', on_drag, add='+')
        w.bind('<ButtonRelease-1>', on_release, add='+')
        w.bind('<MouseWheel>', on_scroll, add='+')
        print("[TouchCtrl] 鼠标模拟绑定完成 (左键拖动=旋转, 滚轮=缩放)")

    # ═══════════════════════════════════════════════════════════════════
    # USB 直读触控线程 (pyusb/WinUSB, 优先)
    # ═══════════════════════════════════════════════════════════════════

    def _start_usb_thread(self):
        """启动 USB 直读触控线程."""
        self._touch_thread = threading.Thread(
            target=self._usb_thread_func,
            daemon=True,
            name="TouchCtrl-USB",
        )
        self._touch_thread.start()
        time.sleep(0.3)

    def _usb_thread_func(self):
        """后台线程: pyusb 轮询 USB 中断端点 0x81."""
        try:
            dev = usb.core.find(idVendor=_VID, idProduct=_PID,
                                 backend=_usb_backend)
            if dev is None:
                print("[TouchCtrl] USB 设备未找到")
                return
            try:
                if dev.is_kernel_driver_active(0):
                    dev.detach_kernel_driver(0)
            except Exception:
                pass
            try:
                dev.set_configuration()
            except Exception:
                pass

            # ETM Enable 序列
            for wVal, data in [
                (0x0304, b'\x04\x02\x00'),
                (0x0353, b'\x53\x50' + b'\x00' * 62),
                (0x0353, b'\x53\x5D' + b'\x00' * 62),
                (0x0353, b'\x53\x57' + b'\x00' * 62),
            ]:
                try:
                    dev.ctrl_transfer(0x21, 0x09, wVal, 0, data, timeout=1000)
                except Exception:
                    pass

            print(f"[TouchCtrl] USB 直读就绪 (端点 0x81, 不控光标)")

            while self._running:
                try:
                    data = dev.read(0x81, 64, timeout=500)
                    raw = bytes(data)
                    if len(raw) >= 10:
                        report = parse_etm_touch(raw)
                        with self._lock:
                            self._latest_contacts = report['contacts']
                            self._touch_active = (report['status'] == 0x07)
                            self._touch_frame_count += 1
                        self._process_touch_contacts()
                except usb.core.USBTimeoutError:
                    pass
                except Exception:
                    if self._running:
                        time.sleep(0.1)

            usb.util.dispose_resources(dev)
            print("[TouchCtrl] USB 已释放")

        except Exception as e:
            print(f"[TouchCtrl] USB 初始化失败: {e}")
            import traceback
            traceback.print_exc()

    # ═══════════════════════════════════════════════════════════════════
    # Windows Raw Input 触控线程 (回退)
    # ═══════════════════════════════════════════════════════════════════

    if HAS_TOUCH_SUPPORT:
        def _start_touch_thread(self):
            """启动 Windows Raw Input HID 触控读取线程."""
            self._touch_thread = threading.Thread(
                target=self._touch_thread_func,
                daemon=True,
                name="TouchCtrl-RawInput"
            )
            self._touch_thread.start()
            time.sleep(0.05)

        def _touch_thread_func(self):
            """后台线程: Raw Input 消息泵."""
            hinst = _kernel32.GetModuleHandleW(None)
            cn = f"VSTouchCtrl_{os.getpid()}"

            wc = _WNDCLASSEXW()
            wc.cbSize = sizeof(_WNDCLASSEXW)
            self._wndproc_ref = _WNDPROC(self._wnd_proc)
            wc.lpfnWndProc = cast(self._wndproc_ref, ctypes.c_void_p)
            wc.hInstance = hinst
            wc.lpszClassName = cn

            if not _user32.RegisterClassExW(byref(wc)):
                err = _kernel32.GetLastError()
                if err != 1410:
                    print(f"[TouchCtrl] RegisterClassExW error: {err}")
                    return

            self._hwnd = _user32.CreateWindowExW(
                0, cn, "VSTouchCtrl", 0,
                0, 0, 0, 0, None, None, hinst, None)
            if not self._hwnd:
                print(f"[TouchCtrl] CreateWindowExW 失败: {_kernel32.GetLastError()}")
                return

            rid = _RAWINPUTDEVICE()
            rid.usUsagePage = 0x0D   # Digitizer
            rid.usUsage     = 0x04   # Touch Screen
            rid.dwFlags     = _RIDEV_INPUTSINK
            rid.hwndTarget  = self._hwnd

            if not _user32.RegisterRawInputDevices(byref(rid), 1, sizeof(rid)):
                print(f"[TouchCtrl] RegisterRawInputDevices 失败: {_kernel32.GetLastError()}")
                _user32.DestroyWindow(self._hwnd)
                self._hwnd = None
                return

            print(f"[TouchCtrl] Raw Input HID 触控就绪 (范围: {self.TOUCH_RANGE_X:.0f}×{self.TOUCH_RANGE_Y:.0f})")

            msg = _MSG()
            while self._running:
                has_msg = _user32.PeekMessageW(byref(msg), None, 0, 0, 1)
                if has_msg:
                    if msg.message == 0x0012:
                        break
                    _user32.TranslateMessage(byref(msg))
                    _user32.DispatchMessageW(byref(msg))
                else:
                    time.sleep(0.005)

            if self._hwnd:
                _user32.DestroyWindow(self._hwnd)
                self._hwnd = None

        def _wnd_proc(self, hwnd, msg, wparam, lparam):
            """Raw Input 窗口回调 (在触控线程中调用)."""
            if msg == _WM_INPUT:
                size = wintypes.UINT()
                _user32.GetRawInputData(lparam, _RID_INPUT, None, byref(size),
                                              sizeof(_RAWINPUTHEADER))
                if 0 < size.value <= 8192:
                    buf = (wintypes.BYTE * size.value)()
                    got = _user32.GetRawInputData(lparam, _RID_INPUT, buf, byref(size),
                                                        sizeof(_RAWINPUTHEADER))
                    if got == size.value:
                        header = cast(buf, POINTER(_RAWINPUTHEADER)).contents
                        if header.dwType == _RIM_TYPEHID:
                            hid_start = sizeof(_RAWINPUTHEADER)
                            hid_size = header.dwSize - sizeof(_RAWINPUTHEADER)
                            if hid_size > 0:
                                raw_len = min(hid_size, 256)
                                raw = bytes(b & 0xFF for b in buf[hid_start:hid_start + raw_len])
                                if len(raw) >= 10:
                                    report = parse_etm_touch(raw)
                                    with self._lock:
                                        self._latest_contacts = report['contacts']
                                        self._touch_active = (report['status'] == 0x07)
                                        self._touch_frame_count += 1
                                    self._process_touch_contacts()
                return 0
            return _user32.DefWindowProcW(hwnd, msg, wparam, lparam)
    else:
        # 非 Windows: 提供空实现
        def _start_touch_thread(self):
            print("[TouchCtrl] 非 Windows 平台, 触控线程不可用")

        def _touch_thread_func(self):
            pass

        def _wnd_proc(self, hwnd, msg, wparam, lparam):
            return 0
