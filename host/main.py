#!/usr/bin/env python3
"""
main.py — VoxelSlicer 主入口 (多模式 UI 总控)
==============================================
基于模块化架构的 3D 体素切片与传输工具。

7 个独立模式 (按需懒加载):
  1. 3D模型模式  (modes/model_mode.py)  — Open3D 体素化
  2. 多模型模式  (modes/multi_mode.py)  — 批量切片 + 轮播
  3. 3D文字模式  (modes/text_mode.py)  — 滚动文字体素
    5. 单目深度模式 (modes/face_mode.py) — 人脸深度→体素
  6. 动态模型模式 (modes/anim_mode.py) — GLB 动画点云
  7. 医学图像模式 (modes/medical_mode.py) — CT/MRI 切片

用法:
    python main.py

    首次启动自动加载默认模型 (mini_car_low-poly.glb)。
    点击工具栏按钮切换模式。
    修改 voxel_slicer_config.py 自定义所有默认值。
"""

import os
import sys
import threading
import traceback
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from pathlib import Path

# ── 确保项目根目录在 sys.path ──
_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if _BASE_DIR not in sys.path:
    sys.path.insert(0, _BASE_DIR)

# ── 配置 ──
from voxel_slicer_config import (
    GUI_WINDOW_TITLE, GUI_WINDOW_SIZE, GUI_WINDOW_MINSIZE, GUI_RESIZABLE,
    GUI_TOOLBAR_TAB_FONT, GUI_TOOLBAR_TAB_WIDTH,
    GUI_TOOLBAR_ACTIVE_BG, GUI_TOOLBAR_ACTIVE_FG,
    GUI_TOOLBAR_INACTIVE_BG, GUI_TOOLBAR_INACTIVE_FG,
    GUI_PROGRESS_BAR_LENGTH, GUI_PROGRESS_LABEL_WIDTH,
    GUI_CTRL_PANEL_WIDTH, GUI_CTRL_CANVAS_WIDTH,
    DEFAULT_HOST, DEFAULT_PORT,
    DEFAULT_SSH_HOST, DEFAULT_SSH_USER, DEFAULT_SSH_PASS, DEFAULT_REMOTE_PATH,
    DEFAULT_SSH_PORT, DEFAULT_SERIAL_PORT, DEFAULT_SERIAL_BAUD,
    SERIAL_BAUD_OPTIONS, DEFAULT_SERIAL_TIMEOUT,
    DEFAULT_MODEL_PATH, MODEL_EXTENSIONS,
    PREVIEW_INITIAL_ELEVATION, PREVIEW_INITIAL_AZIMUTH,
    FACE_3D_CANVAS_BG, FACE_3D_CANVAS_HIGHLIGHT,
    TEXT_DEFAULT_COLOR, TEXT_SCROLL_SPEED, TEXT_DEPTH, TEXT_Y_OFFSET, TEXT_FONT_SIZE,
    TEXT_X_OFFSET, TEXT_Z_OFFSET, TEXT_ROTATION_RANGE,
    TEXT_WRAP_X_OFFSET, TEXT_WRAP_Z_OFFSET,
    TEXT_WRAP_YAW, TEXT_WRAP_ROLL, TEXT_WRAP_PITCH,
)

# ── 核心模块 (始终加载 — 轻量) ──
from core.color_utils import rgb888_to_rgb332, flip_z, swap_gb
from core.network import VortexSender, SSHSender, SerialSender, HAS_SSH, HAS_SERIAL

# ── 串口枚举工具 ──
def list_serial_ports():
    """扫描系统中可用的串口列表. 返回 [(device, description), ...]."""
    ports = []
    if HAS_SERIAL:
        try:
            import serial.tools.list_ports
            for p in serial.tools.list_ports.comports():
                desc = p.description or p.device
                ports.append((p.device, desc))
        except Exception:
            pass
    # 如果 pyserial 不可用，尝试 Windows 注册表回退
    if not ports and os.name == 'nt':
        try:
            import winreg
            key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DEVICEMAP\SERIALCOMM")
            i = 0
            while True:
                try:
                    name, value, _ = winreg.EnumValue(key, i)
                    ports.append((value, name))
                    i += 1
                except OSError:
                    break
            winreg.CloseKey(key)
        except Exception:
            pass
    return ports


# ── 预览模块 ──
from preview.mpl_preview import MplPreview, HAS_MPL

# ── 可选依赖检测 ──
try:
    import numpy as np
    HAS_NUMPY = True
except ImportError:
    HAS_NUMPY = False

# ═══════════════════════════════════════════════════════════════════════════
# 主应用类
# ═══════════════════════════════════════════════════════════════════════════

class VoxelSlicerApp:
    """多模式体素切片主应用 — UI 外壳 + 模式切换.

    设计原则:
      - main.py 只负责窗口、工具栏、共享网络面板和模式切换
      - 每个模式是独立的模块，按需懒加载
      - 共享状态 (host/port/sender) 由 App 持有并传递给各模式
    """

    def __init__(self):
        """初始化主窗口和所有共享组件."""
        # ── 窗口 ──
        self.root = tk.Tk()
        self.root.title(GUI_WINDOW_TITLE)
        self.root.geometry(f"{GUI_WINDOW_SIZE[0]}x{GUI_WINDOW_SIZE[1]}")
        self.root.minsize(*GUI_WINDOW_MINSIZE)
        self.root.resizable(GUI_RESIZABLE, GUI_RESIZABLE)

        # ── 状态变量 ──
        self._current_mode = 'model'
        self._current_file = None
        self._full_points = None
        self._sld = {}                 # slider 注册表: key → (DoubleVar, Entry)
        self._auto_send_pending = False

        # ── 文字模式共享状态 ──
        self._scroll_running = False
        self._scroll_speed = TEXT_SCROLL_SPEED[2]
        self._current_rgb332 = rgb888_to_rgb332(*TEXT_DEFAULT_COLOR)
        self._current_color = TEXT_DEFAULT_COLOR
        self._depth = TEXT_DEPTH[2]
        self._y_offset = TEXT_Y_OFFSET[2]
        self._font_size = TEXT_FONT_SIZE[2]
        self._x_offset = TEXT_X_OFFSET[2]
        self._z_offset = TEXT_Z_OFFSET[2]
        self._wrap_x_offset = TEXT_WRAP_X_OFFSET[2]
        self._wrap_z_offset = TEXT_WRAP_Z_OFFSET[2]
        self._main_yaw = TEXT_ROTATION_RANGE[2]
        self._main_roll = TEXT_ROTATION_RANGE[2]
        self._main_pitch = TEXT_ROTATION_RANGE[2]
        self._wrap_yaw = TEXT_WRAP_YAW[2]
        self._wrap_roll = TEXT_WRAP_ROLL[2]
        self._wrap_pitch = TEXT_WRAP_PITCH[2]

        # ── 流式发送状态 ──
        self._stream_sending = False
        self._stream_fail_count = 0
        self._ssh_streaming = False
        self._ssh_send_busy = False
        self._serial_streaming = False
        self._serial_send_busy = False
        self._revox_timer = None

        # ── 网络发送器 ──
        self.tcp_sender = VortexSender()
        self.ssh_sender = SSHSender()
        self.serial_sender = SerialSender()

        # ── 模式实例 (懒加载) ──
        self._mode_instances = {}

        # ── 构建 UI ──
        self._setup_style()
        self._build_menu()
        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._bind_keys()

        # ── 设置默认网络值 ──
        self.host_var.set(DEFAULT_HOST)
        self.ssh_host_var.set(DEFAULT_SSH_HOST)
        self.ssh_user_var.set(DEFAULT_SSH_USER)
        self.ssh_pass_var.set(DEFAULT_SSH_PASS)
        self.ssh_path_var.set(DEFAULT_REMOTE_PATH)

        # ── 自动加载默认模型 ──
        self._auto_load()

    # ═══════════════════════════════════════════════════════════════════
    # Mode Access (lazy import)
    # ═══════════════════════════════════════════════════════════════════

    def _get_mode(self, name):
        """懒加载模式模块并返回实例.

        首次访问时 import 对应模块 → 创建实例 → 缓存。
        后续访问直接返回缓存实例。
        """
        if name not in self._mode_instances:
            if name == 'model':
                from modes.model_mode import ModelMode
                self._mode_instances[name] = ModelMode(self)
            elif name == 'text':
                from modes.text_mode import TextMode
                self._mode_instances[name] = TextMode(self)
            elif name == 'face':
                from modes.face_mode import FaceMode
                self._mode_instances[name] = FaceMode(self)
            elif name == 'anim':
                from modes.anim_mode import AnimMode
                self._mode_instances[name] = AnimMode(self)
            elif name == 'medical':
                from modes.medical_mode import MedicalMode
                self._mode_instances[name] = MedicalMode(self)
            elif name == 'multi':
                from modes.multi_mode import MultiMode
                self._mode_instances[name] = MultiMode(self)
        return self._mode_instances[name]

    # ═══════════════════════════════════════════════════════════════════
    # Style, Menu, Keys
    # ═══════════════════════════════════════════════════════════════════

    def _setup_style(self):
        s = ttk.Style()
        for theme in ('clam', 'vista', 'default'):
            if theme in s.theme_names():
                s.theme_use(theme)
                break
        s.configure('Action.TButton', font=GUI_TOOLBAR_TAB_FONT)

    def _build_menu(self):
        mb = tk.Menu(self.root)
        self.root.config(menu=mb)

        fm = tk.Menu(mb, tearoff=0)
        fm.add_command(label="打开模型 (Ctrl+O)", command=self._on_load_model)
        fm.add_separator()
        fm.add_command(label="退出 (Ctrl+Q)", command=self._on_close)
        mb.add_cascade(label="文件", menu=fm)

        vm = tk.Menu(mb, tearoff=0)
        vm.add_command(label="体素化并预览 (F5)", command=lambda: self._on_voxelize_and_preview())
        vm.add_command(label="清除预览", command=self._on_clear_preview)
        mb.add_cascade(label="视图", menu=vm)

        hm = tk.Menu(mb, tearoff=0)
        hm.add_command(label="关于", command=self._on_about)
        mb.add_cascade(label="帮助", menu=hm)

    def _bind_keys(self):
        self.root.bind('<Control-o>', lambda e: self._on_load_model())
        self.root.bind('<Control-q>', lambda e: self._on_close())
        self.root.bind('<F5>', lambda e: self._on_voxelize_and_preview())

    # ═══════════════════════════════════════════════════════════════════
    # UI Layout
    # ═══════════════════════════════════════════════════════════════════

    def _build_ui(self):
        # ── 工具栏 ──
        tbf = ttk.Frame(self.root, padding=(8, 6))
        tbf.pack(fill=tk.X)

        tw = GUI_TOOLBAR_TAB_WIDTH
        bf = GUI_TOOLBAR_TAB_FONT
        abg, afg = GUI_TOOLBAR_ACTIVE_BG, GUI_TOOLBAR_ACTIVE_FG
        ibg, ifg = GUI_TOOLBAR_INACTIVE_BG, GUI_TOOLBAR_INACTIVE_FG

        tab_specs = [
            ("3D模型",    'model'),
            ("多模型",    'multi'),
            ("3D文字",    'text'),
            ("单目深度",  'face'),
            ("动态模型",  'anim'),
            ("医学图像",  'medical'),
        ]

        self._tab_buttons = {}
        for i, (text, mode) in enumerate(tab_specs):
            is_active = (mode == self._current_mode)
            btn = tk.Button(tbf, text=text, font=bf, width=tw,
                bg=abg if is_active else ibg,
                fg=afg if is_active else ifg,
                relief=tk.SUNKEN if is_active else tk.RAISED,
                borderwidth=3 if is_active else 2,
                command=lambda m=mode: self._switch_mode(m))
            btn.pack(side=tk.LEFT, padx=(0, 2))
            self._tab_buttons[mode] = btn

        # ── 进度条 ──
        self.progress_var = tk.DoubleVar(value=0)
        self.progress_bar = ttk.Progressbar(tbf, variable=self.progress_var,
                                            length=GUI_PROGRESS_BAR_LENGTH, mode='determinate')
        self.progress_bar.pack(side=tk.RIGHT, padx=(12, 4))
        self.progress_label = ttk.Label(tbf, text="", width=GUI_PROGRESS_LABEL_WIDTH, anchor=tk.E)
        self.progress_label.pack(side=tk.RIGHT, padx=(0, 6))

        # ── 主内容区 ──
        pw = ttk.PanedWindow(self.root, orient=tk.HORIZONTAL)
        pw.pack(fill=tk.BOTH, expand=True, padx=8, pady=4)

        # 左侧: 3D 预览
        lf = ttk.Frame(pw)
        pw.add(lf, weight=3)
        self._build_preview(lf)

        # 右侧: 控制面板 (可滚动)
        rf = ttk.Frame(pw, width=GUI_CTRL_PANEL_WIDTH)
        pw.add(rf, weight=0)
        rf.pack_propagate(False)

        canvas = tk.Canvas(rf, width=GUI_CTRL_CANVAS_WIDTH, highlightthickness=0)
        sb = ttk.Scrollbar(rf, orient=tk.VERTICAL, command=canvas.yview)
        sf = ttk.Frame(canvas)
        self._ctrl_canvas = canvas

        canvas.create_window((0, 0), window=sf, anchor='nw', tags=("sf",))
        canvas.bind('<Configure>', lambda e: (
            canvas.itemconfig("sf", width=e.width - 4),
            canvas.configure(scrollregion=canvas.bbox("all")),
        ))
        sf.bind('<Configure>', lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)

        def _mw(event):
            canvas.yview_scroll(-int(event.delta / 120), "units")
        canvas.bind('<Enter>', lambda e: canvas.bind_all('<MouseWheel>', _mw))
        canvas.bind('<Leave>', lambda e: canvas.unbind_all('<MouseWheel>'))

        # ── 控制面板容器 ──
        self._mode_panels = {}
        for m in ['model', 'multi', 'text', 'face', 'anim', 'medical']:
            self._mode_panels[m] = ttk.Frame(sf)

        self._shared_net_panel = ttk.Frame(sf)

        # 构建各模式面板
        for mode_name in ['model', 'multi', 'text', 'face', 'anim', 'medical']:
            mode = self._get_mode(mode_name)
            mode.build_panel(self._mode_panels[mode_name])

        self._build_shared_network()
        self._mode_panels['model'].pack(fill=tk.X, padx=4)
        self._shared_net_panel.pack(fill=tk.X, padx=4, pady=(2, 8))

        # ── 状态栏 ──
        stf = ttk.Frame(self.root, relief=tk.SUNKEN, padding=(8, 3))
        stf.pack(fill=tk.X, side=tk.BOTTOM)
        self.status_var = tk.StringVar(value="就绪 — 3D模型模式 (Open3D)")
        ttk.Label(stf, textvariable=self.status_var).pack(side=tk.LEFT)
        self.voxel_count_var = tk.StringVar(value="")
        ttk.Label(stf, textvariable=self.voxel_count_var).pack(side=tk.RIGHT)

    # ═══════════════════════════════════════════════════════════════════
    # 3D Preview
    # ═══════════════════════════════════════════════════════════════════

    def _build_preview(self, parent):
        self._preview_container = ttk.Frame(parent)
        self._preview_container.pack(fill=tk.BOTH, expand=True)

        # Matplotlib 3D 预览
        self.mpl = MplPreview(self._preview_container)
        if self.mpl.widget:
            self.mpl.pack(fill=tk.BOTH, expand=True)
            self._mpl_widget = self.mpl.widget
        else:
            ttk.Label(self._preview_container,
                      text="matplotlib not installed").pack(expand=True)
            self._mpl_widget = None

        # Face 3D canvas (hidden by default)
        self._face_3d_canvas = tk.Canvas(
            self._preview_container, bg=FACE_3D_CANVAS_BG,
            highlightthickness=1, highlightbackground=FACE_3D_CANVAS_HIGHLIGHT,
            cursor='fleur')
        self._face_3d_canvas.bind('<B1-Motion>', self._on_face_3d_drag)
        self._face_3d_canvas.bind('<ButtonPress-1>', self._on_face_3d_press)
        self._face_3d_canvas.bind('<MouseWheel>', self._on_face_3d_scroll)
        self._face_3d_canvas.bind('<Button-4>', lambda e: self._on_face_3d_scroll_linux(1))
        self._face_3d_canvas.bind('<Button-5>', lambda e: self._on_face_3d_scroll_linux(-1))

        ttk.Label(parent, text="拖拽旋转 / 滚轮缩放 / 中键平移",
                  font=('', 8), foreground='#666').pack(side=tk.BOTTOM)

    def _show_face_3d_canvas(self):
        if self._mpl_widget:
            self._mpl_widget.pack_forget()
        self._face_3d_canvas.pack(fill=tk.BOTH, expand=True)

    def _show_mpl_canvas(self):
        self._face_3d_canvas.pack_forget()
        if self._mpl_widget:
            self._mpl_widget.pack(fill=tk.BOTH, expand=True)

    def _update_preview_for_mode(self):
        if not HAS_MPL or self.mpl.ax is None:
            return

        if self._current_mode == 'face':
            raw_pts = self._full_points
            if raw_pts is not None and len(raw_pts) > 0:
                points = np.zeros((len(raw_pts), 4), dtype=np.uint8)
                points[:, 0] = np.clip(np.round((raw_pts[:, 0] + 0.5) * 64), 0, 63)
                points[:, 1] = np.clip(np.round((raw_pts[:, 1] + 0.5) * 64), 0, 63)
                points[:, 2] = np.clip(np.round(raw_pts[:, 2] * 64), 0, 63)
                ncols = raw_pts.shape[1]
                if ncols >= 6:
                    r = raw_pts[:, 3].astype(np.uint8)
                    g = raw_pts[:, 4].astype(np.uint8)
                    b = raw_pts[:, 5].astype(np.uint8)
                    points[:, 3] = ((r >> 5) << 5) | ((g >> 5) << 2) | (b >> 6)
                else:
                    points[:, 3] = raw_pts[:, 3].astype(np.uint8)
            else:
                points = None
        elif self._current_mode == 'anim':
            self._show_mpl_canvas()
            mode = self._get_mode('anim')
            if mode._anim_frames:
                mode._anim_display_frame()
            else:
                self.mpl.setup_axes("Animation Viewer")
                self.mpl.draw_idle()
            return
        elif self._current_mode == 'text':
            mode = self._get_mode('text')
            points = mode.text_voxelizer.points
        elif self._current_mode == 'medical':
            mode = self._get_mode('medical')
            points = mode._get_display_points()
        elif self._current_mode == 'multi':
            mode = self._get_mode('multi')
            points = mode._get_display_points()
        else:
            mode = self._get_mode('model')
            points = mode._get_display_points()

        self.mpl.display_points(points, mode=self._current_mode)
        self.mpl.draw_idle()

    def _on_clear_preview(self):
        self.mpl.clear()
        self.voxel_count_var.set("")

    # ═══════════════════════════════════════════════════════════════════
    # Face 3D Canvas Mouse
    # ═══════════════════════════════════════════════════════════════════

    def _on_face_3d_press(self, event):
        self._face_drag_prev = (event.x, event.y)

    def _on_face_3d_drag(self, event):
        if self._face_drag_prev is None:
            return
        mode = self._get_mode('face')
        if mode._face_renderer is None:
            return
        dx = event.x - self._face_drag_prev[0]
        dy = event.y - self._face_drag_prev[1]
        mode._face_renderer.orbit(dx * 0.3, -dy * 0.3)
        self._face_drag_prev = (event.x, event.y)

    def _on_face_3d_scroll(self, event):
        mode = self._get_mode('face')
        if mode._face_renderer is None:
            return
        if event.delta > 0:
            mode._face_renderer.zoom_in(1.15)
        else:
            mode._face_renderer.zoom_in(0.85)

    def _on_face_3d_scroll_linux(self, direction):
        mode = self._get_mode('face')
        if mode._face_renderer is None:
            return
        if direction > 0:
            mode._face_renderer.zoom_in(1.15)
        else:
            mode._face_renderer.zoom_in(0.85)

    # ═══════════════════════════════════════════════════════════════════
    # Shared Network Panel
    # ═══════════════════════════════════════════════════════════════════

    def _build_shared_network(self):
        p = self._shared_net_panel

        # ── TCP ──
        tf = ttk.LabelFrame(p, text="TCP 设置", padding=8)
        tf.pack(fill=tk.X, pady=(0, 4))
        f = ttk.Frame(tf); f.pack(fill=tk.X)
        ttk.Label(f, text="主机:").pack(side=tk.LEFT)
        self.host_var = tk.StringVar()
        ttk.Entry(f, textvariable=self.host_var, width=16).pack(side=tk.LEFT, padx=2)
        ttk.Label(f, text="端口:").pack(side=tk.LEFT)
        self.port_var = tk.IntVar(value=DEFAULT_PORT)
        ttk.Entry(f, textvariable=self.port_var, width=6).pack(side=tk.LEFT, padx=2)
        self.conn_status_var = tk.StringVar(value="就绪")
        self.conn_status_label = ttk.Label(tf, textvariable=self.conn_status_var,
                                           foreground='gray', font=('', 8))
        self.conn_status_label.pack(anchor=tk.W)

        bf = ttk.Frame(tf); bf.pack(fill=tk.X, pady=(4, 0))
        self.tcp_send_btn = ttk.Button(bf, text="TCP发送", command=self._on_tcp_send, width=12)
        self.tcp_send_btn.pack(side=tk.LEFT)
        self.tcp_stream_btn = ttk.Button(bf, text="TCP流式", command=self._toggle_tcp_stream, width=12)
        self.tcp_stream_btn.pack(side=tk.LEFT, padx=3)
        ttk.Button(bf, text="测试", command=self._on_test_tcp, width=6).pack(side=tk.LEFT, padx=3)

        # ── SSH ──
        sf = ttk.LabelFrame(p, text="SSH/SCP 传输", padding=8)
        sf.pack(fill=tk.X, pady=(0, 4))
        self.ssh_host_var = tk.StringVar()
        self.ssh_user_var = tk.StringVar()
        self.ssh_pass_var = tk.StringVar()
        self.ssh_port_var = tk.IntVar(value=DEFAULT_SSH_PORT)
        self.ssh_path_var = tk.StringVar()

        for lbl, var in [("Host:", self.ssh_host_var), ("User:", self.ssh_user_var),
                          ("Pass:", self.ssh_pass_var), ("Path:", self.ssh_path_var)]:
            f2 = ttk.Frame(sf); f2.pack(fill=tk.X)
            ttk.Label(f2, text=lbl).pack(side=tk.LEFT)
            sh = "*" if lbl == "Pass:" else None
            ttk.Entry(f2, textvariable=var, width=22, show=sh or '').pack(side=tk.LEFT, padx=2)

        self.ssh_status_var = tk.StringVar(
            value="SSH就绪" if HAS_SSH else "SSH不可用 (需paramiko)")
        ttk.Label(sf, textvariable=self.ssh_status_var,
                  foreground='green' if HAS_SSH else 'red', font=('', 8)).pack(anchor=tk.W, pady=2)

        ssbf = ttk.Frame(sf); ssbf.pack(fill=tk.X, pady=(4, 0))
        self.ssh_send_btn = ttk.Button(ssbf, text="SSH发送", command=self._on_ssh_send, width=12)
        self.ssh_send_btn.pack(side=tk.LEFT)
        self.ssh_stream_btn = ttk.Button(ssbf, text="SSH流式", command=self._toggle_ssh_stream, width=12)
        self.ssh_stream_btn.pack(side=tk.LEFT, padx=3)
        ttk.Button(ssbf, text="测试", command=self._on_test_ssh, width=6).pack(side=tk.LEFT, padx=3)

        # ── Serial ──
        sef = ttk.LabelFrame(p, text="Serial/USB 传输", padding=8)
        sef.pack(fill=tk.X, pady=(0, 4))
        f3 = ttk.Frame(sef); f3.pack(fill=tk.X)
        ttk.Label(f3, text="端口:").pack(side=tk.LEFT)
        self.serial_port_var = tk.StringVar(value=DEFAULT_SERIAL_PORT)
        self.serial_port_combo = ttk.Combobox(f3, textvariable=self.serial_port_var, width=10)
        self.serial_port_combo.pack(side=tk.LEFT, padx=2)
        # 下拉框 value 是 "COM20  (描述)" 形式, 选择后立即取回纯端口号, 避免污染 serial_port_var
        self.serial_port_combo.bind('<<ComboboxSelected>>', lambda e: (
            self.serial_port_var.set(self._serial_port())
        ))
        self.serial_port_refresh_btn = ttk.Button(f3, text="↻", width=2,
            command=self._refresh_serial_ports)
        self.serial_port_refresh_btn.pack(side=tk.LEFT)
        self._refresh_serial_ports()
        ttk.Label(f3, text=" 波特率:").pack(side=tk.LEFT)
        self.serial_baud_var = tk.IntVar(value=DEFAULT_SERIAL_BAUD)
        ttk.Combobox(f3, textvariable=self.serial_baud_var, width=10,
                     values=SERIAL_BAUD_OPTIONS).pack(side=tk.LEFT, padx=2)
        self.serial_status_var = tk.StringVar(
            value="Serial就绪" if HAS_SERIAL else "Serial不可用 (需pyserial)")
        ttk.Label(sef, textvariable=self.serial_status_var,
                  foreground='green' if HAS_SERIAL else 'red', font=('', 8)).pack(anchor=tk.W, pady=2)

        sbf2 = ttk.Frame(sef); sbf2.pack(fill=tk.X, pady=(4, 0))
        self.serial_send_btn = ttk.Button(sbf2, text="串口发送", command=self._on_serial_send, width=12)
        self.serial_send_btn.pack(side=tk.LEFT)
        self.serial_stream_btn = ttk.Button(sbf2, text="串口流式", command=self._toggle_serial_stream, width=12)
        self.serial_stream_btn.pack(side=tk.LEFT, padx=3)
        ttk.Button(sbf2, text="测试", command=self._on_test_serial, width=6).pack(side=tk.LEFT, padx=3)

    # ═══════════════════════════════════════════════════════════════════
    # Mode Switching
    # ═══════════════════════════════════════════════════════════════════

    def _switch_mode(self, new_mode):
        if new_mode == self._current_mode:
            return

        try:
            # ═════════════════════════════════════════════════════════════
            # 强制停止旧模式的所有运行中活动
            # ═════════════════════════════════════════════════════════════

            # 1. 关闭所有流式发送
            if self._stream_sending:
                self._stream_sending = False
                self.tcp_stream_btn.configure(text="TCP流式")
            if self._ssh_streaming:
                self._ssh_streaming = False
                self._ssh_send_busy = False
                self.ssh_stream_btn.configure(text="SSH流式")
            if self._serial_streaming:
                self._serial_streaming = False
                self._serial_send_busy = False
                self.serial_stream_btn.configure(text="串口流式")
            # 无条件释放共享串口: 3D模型模式的"快速切片+预览发送"/自动发送
            # 也会复用这个共享 SerialSender 并保持端口打开 (send() 不关闭端口),
            # 若不强制释放, 切换到医学模式后新建 SerialSender 会因端口被占用而发送失败.
            try:
                self.serial_sender.close()
            except Exception:
                pass

            # 2. 重置连接状态指示器
            self.conn_status_var.set("就绪")
            self.conn_status_label.configure(foreground='gray')

            # 3. 清理旧模式实例 (各模式的 cleanup() 会停止各自的滚动/播放/捕获)
            old_mode = self._get_mode(self._current_mode)
            old_mode.cleanup()

            # 4. 取消所有防抖定时器
            if self._revox_timer:
                try:
                    self.root.after_cancel(self._revox_timer)
                except Exception:
                    pass
                self._revox_timer = None

            # ═════════════════════════════════════════════════════════════
            # 更新 UI
            # ═════════════════════════════════════════════════════════════

            for mode_name, btn in self._tab_buttons.items():
                if mode_name == new_mode:
                    btn.configure(bg=GUI_TOOLBAR_ACTIVE_BG, fg=GUI_TOOLBAR_ACTIVE_FG,
                                  relief=tk.SUNKEN, borderwidth=3)
                else:
                    btn.configure(bg=GUI_TOOLBAR_INACTIVE_BG, fg=GUI_TOOLBAR_INACTIVE_FG,
                                  relief=tk.RAISED, borderwidth=2)

            # 切换面板
            self._mode_panels[self._current_mode].pack_forget()
            self._mode_panels[new_mode].pack(fill=tk.X, padx=4, before=self._shared_net_panel)

            self._ctrl_canvas.configure(scrollregion=self._ctrl_canvas.bbox("all"))
            self._ctrl_canvas.yview_moveto(0)

            self._current_mode = new_mode
            self._update_status_for_mode()
            self._update_preview_for_mode()

            # 新模式初始化
            if new_mode == 'face':
                mode = self._get_mode('face')
                if not mode.face_engine._loaded:
                    self.status_var.set("Preloading depth models...")
                    threading.Thread(target=mode._face_preload_models, daemon=True).start()

        except Exception:
            traceback.print_exc()
            self.status_var.set(f"Switch Error: {traceback.format_exc()}")

    def _update_status_for_mode(self):
        msgs = {
            'model': "就绪 — 3D模型模式 (Open3D)",
            'multi': "就绪 — 多模型轮播模式",
            'text': "就绪 — 3D文字模式",
            'face': "就绪 — 单目深度模式",
            'anim': "就绪 — 动态模型查看器",
            'medical': "就绪 — 医学图像模式 (CT/MRI)",
        }
        self.status_var.set(msgs.get(self._current_mode, ""))

    # ═══════════════════════════════════════════════════════════════════
    # Event Delegation
    # ═══════════════════════════════════════════════════════════════════

    def _on_load_model(self):
        if self._current_mode == 'anim':
            self._get_mode('anim').on_load_model()
        elif self._current_mode == 'model':
            self._get_mode('model').on_load_model()

    def _on_voxelize_and_preview(self):
        if self._current_mode == 'model':
            self._get_mode('model')._on_voxelize_and_preview()

    def _on_tcp_send(self):
        mode = self._get_mode(self._current_mode)
        pts = mode.get_send_points()
        if pts is None:
            return
        sender = VortexSender(host=self.host_var.get(), port=self.port_var.get())
        self._set_buttons_state(tk.DISABLED)
        threading.Thread(target=lambda: self._send_tcp_thread(sender, pts), daemon=True).start()

    def _send_tcp_thread(self, sender, pts):
        try:
            sender.send(pts)
            self.root.after(0, lambda: (self._set_buttons_state(tk.NORMAL),
                self._update_progress(100, "TCP发送完成")))
        except Exception as e:
            self.root.after(0, lambda e=e: (messagebox.showerror("TCP Error", str(e)),
                self._set_buttons_state(tk.NORMAL)))

    def _on_ssh_send(self):
        if not HAS_SSH:
            messagebox.showwarning("SSH", "paramiko not installed")
            return
        mode = self._get_mode(self._current_mode)
        pts = mode.get_send_points()
        if pts is None:
            return
        sender = SSHSender(host=self.ssh_host_var.get(), port=self.ssh_port_var.get(),
                           username=self.ssh_user_var.get(), password=self.ssh_pass_var.get(),
                           remote_path=self.ssh_path_var.get())
        self._set_buttons_state(tk.DISABLED)
        threading.Thread(target=lambda: self._ssh_thread(sender, pts), daemon=True).start()

    def _ssh_thread(self, sender, pts):
        try:
            from voxel_slicer_config import DEFAULT_REMOTE_FILENAME
            sender.send(pts, filename=DEFAULT_REMOTE_FILENAME)
            self.root.after(0, lambda: (self._set_buttons_state(tk.NORMAL),
                self._update_progress(100, "SSH发送完成")))
        except Exception as e:
            self.root.after(0, lambda e=e: (messagebox.showerror("SSH Error", str(e)),
                self._set_buttons_state(tk.NORMAL)))

    def _on_voxelize_and_serial(self):
        if self._current_mode == 'model':
            self._get_mode('model')._on_voxelize_and_serial()

    def _on_serial_send(self):
        if not HAS_SERIAL:
            messagebox.showwarning("Serial", "pyserial not installed! pip install pyserial")
            return
        mode = self._get_mode(self._current_mode)
        pts = mode.get_send_points()
        if pts is None:
            return
        self._set_buttons_state(tk.DISABLED)
        threading.Thread(target=lambda: self._serial_send_thread(pts), daemon=True).start()

    def _serial_send_thread(self, pts):
        try:
            # 复用共享 serial_sender (与流式/预览发送统一, 避免端口竞争)
            self.serial_sender.port = self._serial_port()
            self.serial_sender.baudrate = self.serial_baud_var.get()
            self.serial_sender.send(pts)
            self.root.after(0, lambda: (self._set_buttons_state(tk.NORMAL),
                self._update_progress(100, "串口发送完成"),
                self.conn_status_var.set("串口已发送"),
                self.conn_status_label.configure(foreground='green')))
        except Exception as e:
            self.root.after(0, lambda e=e: (messagebox.showerror("Serial Error", str(e)),
                self._set_buttons_state(tk.NORMAL),
                self.conn_status_var.set("串口失败"),
                self.conn_status_label.configure(foreground='red')))
        finally:
            # 一次性发送后立即释放串口, 否则本实例一直占用 COM 口,
            # 后续"测试"或新建 SerialSender 会报"拒绝访问" (WinError 5)
            try:
                self.serial_sender.close()
            except Exception:
                pass

    # ═══════════════════════════════════════════════════════════════════
    # Stream Toggles
    # ═══════════════════════════════════════════════════════════════════

    def _toggle_tcp_stream(self):
        if self._stream_sending:
            self._stream_sending = False
            self.tcp_stream_btn.configure(text="TCP流式")
            self.conn_status_var.set("就绪")
            self.conn_status_label.configure(foreground='gray')
        else:
            self._stream_sending = True
            self._stream_fail_count = 0
            self.tcp_stream_btn.configure(text="停止TCP流")
            self.conn_status_var.set("TCP流式发送中...")
            self.conn_status_label.configure(foreground='orange')
            self.tcp_sender.host = self.host_var.get().strip()
            self.tcp_sender.port = self.port_var.get()

    def _toggle_ssh_stream(self):
        if not HAS_SSH:
            messagebox.showerror("Error", "paramiko not installed")
            return
        if self._ssh_streaming:
            self._ssh_streaming = False
            self.ssh_stream_btn.configure(text="SSH流式")
            self.conn_status_var.set("就绪")
            self.conn_status_label.configure(foreground='gray')
        else:
            self._ssh_streaming = True
            self._ssh_send_busy = False
            self.ssh_stream_btn.configure(text="停止SSH流")
            self.conn_status_var.set("SSH流式发送中...")
            self.conn_status_label.configure(foreground='orange')

    def _toggle_serial_stream(self):
        if not HAS_SERIAL:
            messagebox.showerror("Error", "pyserial not installed")
            return
        if self._serial_streaming:
            self._serial_streaming = False
            self.serial_sender.close()
            self.serial_stream_btn.configure(text="串口流式")
            self.conn_status_var.set("就绪")
            self.conn_status_label.configure(foreground='gray')
        else:
            self._serial_streaming = True
            self._serial_send_busy = False
            self.serial_stream_btn.configure(text="停止串口流")
            self.conn_status_var.set("串口流式发送中...")
            self.conn_status_label.configure(foreground='orange')
            self.serial_sender.port = self._serial_port()
            self.serial_sender.baudrate = self.serial_baud_var.get()

    def _ssh_stream_send_text(self, points):
        if self._ssh_send_busy or not self._ssh_streaming:
            return
        self._ssh_send_busy = True
        self.ssh_sender.host = self.ssh_host_var.get().strip()
        self.ssh_sender.username = self.ssh_user_var.get().strip()
        self.ssh_sender.password = self.ssh_pass_var.get()
        self.ssh_sender.remote_path = self.ssh_path_var.get().strip()

        text_mode = self._get_mode('text')
        pts2 = points.copy()
        if text_mode.text_flip_z_var.get():
            pts2 = flip_z(pts2)
        if text_mode.text_swap_gb_var.get():
            pts2 = swap_gb(pts2)

        def _do():
            try:
                from voxel_slicer_config import DEFAULT_REMOTE_FILENAME
                self.ssh_sender.send(pts2, filename=DEFAULT_REMOTE_FILENAME)
            except Exception as e:
                self.root.after(0, lambda e=e: print(f"SSH stream fail: {e}"))
            finally:
                self._ssh_send_busy = False
        threading.Thread(target=_do, daemon=True).start()

    def _serial_stream_send_text(self, points):
        if self._serial_send_busy or not self._serial_streaming:
            return
        self._serial_send_busy = True
        self.serial_sender.port = self._serial_port()
        self.serial_sender.baudrate = self.serial_baud_var.get()

        text_mode = self._get_mode('text')
        pts2 = points.copy()
        if text_mode.text_flip_z_var.get():
            pts2 = flip_z(pts2)
        if text_mode.text_swap_gb_var.get():
            pts2 = swap_gb(pts2)

        def _do():
            try:
                self.serial_sender.send(pts2)
            except Exception as e:
                self.root.after(0, lambda e=e: print(f"Serial stream fail: {e}"))
                self._serial_streaming = False
                self.root.after(0, lambda: self.serial_stream_btn.configure(text="串口流式"))
            finally:
                self._serial_send_busy = False
        threading.Thread(target=_do, daemon=True).start()

    # ═══════════════════════════════════════════════════════════════════
    # Connection Tests
    # ═══════════════════════════════════════════════════════════════════

    def _on_test_tcp(self):
        sender = VortexSender(host=self.host_var.get(), port=self.port_var.get())

        def _t():
            ok, err = sender.test_connection()
            self.root.after(0, lambda: (
                self.conn_status_var.set("TCP已连接" if ok else "TCP失败"),
                self.conn_status_label.configure(foreground='green' if ok else 'red'),
            ))
        threading.Thread(target=_t, daemon=True).start()

    def _on_test_ssh(self):
        if not HAS_SSH:
            return
        sender = SSHSender(host=self.ssh_host_var.get(), port=self.ssh_port_var.get(),
                           username=self.ssh_user_var.get(), password=self.ssh_pass_var.get(),
                           remote_path=self.ssh_path_var.get())

        def _t():
            ok, err = sender.test_connection()
            self.root.after(0, lambda: (
                self.ssh_status_var.set("SSH已连接" if ok else f"SSH失败: {err}"),
            ))
        threading.Thread(target=_t, daemon=True).start()

    def _refresh_serial_ports(self):
        """刷新串口下拉列表: 扫描系统可用 COM 口."""
        ports = list_serial_ports()
        values = [f"{dev}  ({desc})" for dev, desc in ports] if ports else [DEFAULT_SERIAL_PORT]
        self.serial_port_combo['values'] = values
        # 如果当前值不在列表中, 自动选数字最大的 COM 口
        current = self._serial_port()
        devices = [p[0] for p in ports]
        if devices and current not in devices:
            # 按 COM 口数字降序排列, 选最大的
            import re
            def _com_num(d):
                m = re.search(r'(\d+)', d)
                return int(m.group(1)) if m else 0
            devices.sort(key=_com_num, reverse=True)
            self.serial_port_var.set(devices[0])
        count = len(ports)
        if hasattr(self, 'serial_port_refresh_btn'):
            self.serial_port_refresh_btn.configure(text=f"↻{count}" if count else "↻")

    def _serial_port(self):
        """返回当前选中的串口纯端口名 (去掉 ' (描述)' 后缀).

        串口下拉框的 value 是 "COM20  (USB Serial Port (COM20))" 这种带描述的形式,
        用户从下拉框选择后 serial_port_var 会变成带描述字符串, 直接传给 pyserial
        会报 "could not open port" 错误. 这里统一取第一段纯端口号.
        """
        var = getattr(self, 'serial_port_var', None)
        raw = (var.get() if var else "") or ""
        return raw.strip().split()[0] if raw.strip() else ""

    def _on_test_serial(self):
        if not HAS_SERIAL:
            messagebox.showwarning("Serial", "pyserial not installed! pip install pyserial")
            return
        port = self._serial_port()
        baud = self.serial_baud_var.get()

        def _t():
            # 先释放可能被流式/自动发送占用的共享串口, 避免"拒绝访问"
            try:
                self.serial_sender.close()
            except Exception:
                pass
            sender = SerialSender(port=port, baudrate=baud)
            ok, err = sender.test_connection()
            if ok:
                self.root.after(0, lambda: (
                    self.conn_status_var.set(f"串口 {port} 就绪"),
                    self.conn_status_label.configure(foreground='green'),
                    self.serial_status_var.set(f"✅ {port} @ {baud}bps"),
                ))
            else:
                self.root.after(0, lambda: (
                    self.conn_status_var.set("串口失败"),
                    self.conn_status_label.configure(foreground='red'),
                    self.serial_status_var.set(f"❌ {err}"),
                ))
        threading.Thread(target=_t, daemon=True).start()

    # ═══════════════════════════════════════════════════════════════════
    # Helpers
    # ═══════════════════════════════════════════════════════════════════

    def _set_buttons_state(self, state):
        """工具栏按钮已移除，保留空方法以免其他模块调用报错."""
        pass

    def _update_progress(self, pct, msg=""):
        try:
            self.progress_var.set(pct)
            self.progress_label.config(text=f"{msg}"[:30])
        except Exception:
            pass

    def _set_status(self, msg):
        self.status_var.set(msg)

    def _auto_load(self):
        if DEFAULT_MODEL_PATH and Path(DEFAULT_MODEL_PATH).exists():
            self._current_file = DEFAULT_MODEL_PATH
            mode = self._get_mode('model')
            self._set_buttons_state(tk.DISABLED)
            threading.Thread(target=mode._load_thread,
                             args=(DEFAULT_MODEL_PATH,), daemon=True).start()

    def _on_about(self):
        messagebox.showinfo("关于 LUMORA Studio",
            "LUMORA Studio — 驻光 · 体素切片与推流工具\n\n"
            "六种内容模式:\n"
            "  1. 3D 模型 (Open3D 体素化)\n"
            "  2. 多模型轮播\n"
            "  3. 3D 文字 (滚动文字体素)\n"
            "  4. 单目深度 (人脸 → 体素)\n"
            "  5. 动态模型 (GLB 动画)\n"
            "  6. 医学图像 (CT/MRI 切片)\n\n"
            "修改 voxel_slicer_config.py 自定义所有参数\n"
            "https://github.com/Jake-Ranch/LUMORA")

    def _on_close(self):
        """清理并退出."""
        # 停止所有模式
        for mode_name in list(self._mode_instances.keys()):
            try:
                self._mode_instances[mode_name].cleanup()
            except Exception:
                pass
        self._stream_sending = False
        self._ssh_streaming = False
        self._serial_streaming = False
        self.serial_sender.close()
        self.root.destroy()

    def run(self):
        """启动 GUI 主循环."""
        self.root.update_idletasks()
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        w, h = GUI_WINDOW_SIZE
        self.root.geometry(f"{w}x{h}+{(sw - w) // 2}+{(sh - h) // 2}")
        self.root.mainloop()


# ═══════════════════════════════════════════════════════════════════════════
# 入口
# ═══════════════════════════════════════════════════════════════════════════

def main():
    """VoxelSlicer 主入口."""
    # 验证核心依赖
    try:
        import numpy  # noqa: F401
    except ImportError:
        print("ERROR: numpy is required. pip install numpy")
        sys.exit(1)

    app = VoxelSlicerApp()
    app.run()


if __name__ == '__main__':
    main()
