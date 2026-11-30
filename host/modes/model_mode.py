#!/usr/bin/env python3
"""
modes/model_mode.py — 3D 模型体素化模式 (Open3D 引擎)
=====================================================
控制面板 + 事件处理:
  - GLB/GLTF/OBJ/STL/PLY 模型加载
  - Open3D 体素化 (shell/solid/wireframe/vertex)
  - 变换参数 (缩放/旋转/平移)
  - 触控屏 Arcball 旋转/平移/缩放 (ETM-P64)
  - TCP/SSH/Serial 发送
  - 一键体素化+串口发送
"""

import threading
import time
import numpy as np
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from pathlib import Path

from voxel_slicer_config import (
    MODEL_SCALE, MODEL_MARGIN, MODEL_ROT_X, MODEL_ROT_Y, MODEL_ROT_Z,
    MODEL_OFFSET_X, MODEL_OFFSET_Y, MODEL_OFFSET_Z, MODEL_Z_SPACING,
    MODEL_DEFAULT_MODE, MODEL_DEFAULT_VOXEL_SIZE, MODEL_VOXEL_SIZE_RANGE,
    MODEL_EDGE_SPACING, MODEL_EDGE_PCT,
    MODEL_FLIP_Z_DEFAULT, MODEL_COMPLEMENT_DEFAULT, MODEL_CHANNEL_ORDER_DEFAULT,
    MODEL_SOLID_COLOR_ENABLED, MODEL_SOLID_COLOR_R, MODEL_SOLID_COLOR_G, MODEL_SOLID_COLOR_B,
    MODEL_AUTO_SEND_ENABLED, MODEL_AUTO_FIT_ENABLED, MODEL_FAST_AUTO_SLICE,
    MODEL_PREVIEW_SEND_ENABLED,
    MODEL_TARGET_COUNT_MAX, MODEL_TARGET_COUNT_DEFAULT,
    MODEL_INFO_TEXT_HEIGHT, MODEL_INFO_TEXT_FONT,
    DEBOUNCE_MODEL_MS, AUTO_LOAD_DELAY_MS, AUTO_SEND_DELAY_MS,
    DEFAULT_REMOTE_FILENAME, DEFAULT_SERIAL_TIMEOUT,
    MODEL_EXTENSIONS, VOXELS_Z,
    TOUCH_ENABLED_DEFAULT, TOUCH_USE_MOUSE_SIM, TOUCH_PROTECTION_DEFAULT,
    TOUCH_THETA_OFFSET,
    TOUCH_SYNC_SCALE_DEFAULT,
    TOUCH_SYNC_ROT_X_DEFAULT, TOUCH_SYNC_ROT_Y_DEFAULT, TOUCH_SYNC_ROT_Z_DEFAULT,
    TOUCH_SYNC_OFF_X_DEFAULT, TOUCH_SYNC_OFF_Y_DEFAULT, TOUCH_SYNC_OFF_Z_DEFAULT,
    TOUCH_SYNC_Z_SPACING_DEFAULT,
    get_slider_defaults_model,
)
from core.color_utils import rgb888_to_rgb332, flip_z
from core.network import VortexSender, SSHSender, SerialSender, HAS_SSH, HAS_SERIAL
from engine.touch_mixin import TouchMixin

__all__ = ['ModelMode']


class ModelMode(TouchMixin):
    """3D 模型体素化模式 — 控制面板 + 事件处理."""

    # ── 触控 key 映射 (TouchMixin 类属性) ──
    _TOUCH_MODE        = 'model'
    _TOUCH_SCALE_RANGE = (0.05, 5.0)          # 匹配 MODEL_SCALE 下限
    _TOUCH_ZSP_KEY     = 'z_spacing'
    _TOUCH_ZSP_RANGE   = MODEL_Z_SPACING[:2]

    # ── 模型预设 (同名 txt) 保存/恢复的滑条 key 清单 ──
    _PRESET_SLIDER_KEYS = [
        'scale', 'margin',
        'rot_x', 'rot_y', 'rot_z',   # Roll / Pitch / Yaw
        'off_x', 'off_y', 'off_z',
        'z_spacing', 'voxel_size', 'edge_sp', 'edge_pct',
    ]

    def __init__(self, app):
        """
        Args:
            app: 主应用实例 (提供 shared state 访问)
        """
        self.app = app
        self._sld = app._sld          # slider 注册表 (共享)
        self._full_points = None      # 完整体素点云

        # ── 快速自动切片基线 (上次完整体素化时的状态) ──
        self._fast_base_points = None  # 基线点云
        self._fast_base_rot = {'rot_x': 0, 'rot_y': 0, 'rot_z': 0}
        self._fast_base_scale = 1.0
        self._fast_base_off = {'off_x': 0, 'off_y': 0, 'off_z': 0}
        self._last_changed_key = None  # 最后变化的 slider key
        self._changed_keys = []          # 防抖期内累积的所有变化 keys

        # 引擎 (懒加载)
        self._voxelizer = None

        # ── 触控控制状态 (通用部分由 TouchMixin 提供) ──
        self._init_touch_state()

        # ── 触控模式特定状态 ──
        self._last_preview_send_time = 0.0  # 预览实时发送节流时间戳
        self._current_pivot = (32.0, 32.0, 32.0)  # 当前点云旋转/缩放轴心 (随 offset 变化)
        self._effective_rot_z = None  # 触控拖动时的有效 Yaw (base+delta), None=用 slider
        self._effective_rot_y = None  # 触控拖动时的有效 Pitch (base+delta), None=用 slider

    @property
    def voxelizer(self):
        if self._voxelizer is None:
            from engine.open3d_voxelizer import Open3DVoxelizer
            self._voxelizer = Open3DVoxelizer()
        return self._voxelizer

    # ═══════════════════════════════════════════════════════════════════
    # Panel Builder
    # ═══════════════════════════════════════════════════════════════════

    def build_panel(self, parent):
        """构建模型模式控制面板.

        Args:
            parent: ttk.Frame
        """
        p = parent

        # 检查依赖
        try:
            import open3d as o3d  # noqa: F401
        except ImportError:
            ttk.Label(p, text="Open3D not installed! pip install open3d",
                      foreground='red').pack(pady=20)
            return

        # ── 模型信息 ──
        ttk.LabelFrame(p, text="模型信息", padding=6).pack(fill=tk.X, pady=(4, 2))
        self.model_info_text = tk.Text(p, height=MODEL_INFO_TEXT_HEIGHT, width=38,
                                       state=tk.DISABLED, font=MODEL_INFO_TEXT_FONT, bg='#f0f0f0')
        self.model_info_text.pack(fill=tk.X, padx=2)
        self.load_status_var = tk.StringVar(value="")
        ttk.Label(p, textvariable=self.load_status_var, foreground='blue',
                  font=('', 9)).pack(anchor=tk.W, padx=2)

        # ── 快捷操作 ──
        af = ttk.LabelFrame(p, text="快捷操作", padding=6)
        af.pack(fill=tk.X, pady=2)
        self.auto_send_var = tk.BooleanVar(value=MODEL_AUTO_SEND_ENABLED)
        ttk.Checkbutton(af, text="自动切片 任意参数变化触发切片",
                        variable=self.auto_send_var,
                        command=self._on_auto_send_toggle).pack(anchor=tk.W)

        # ── 快速自动切片 (与上面互斥) ──
        self._fast_slice_var = tk.BooleanVar(value=MODEL_FAST_AUTO_SLICE)
        ttk.Checkbutton(af, text="快速切片 旋转不切片",
                        variable=self._fast_slice_var,
                        command=self._on_fast_slice_toggle).pack(anchor=tk.W)
        ttk.Label(af, text="  仅缩放/平移/Margin变化时才重新切片, 大幅节约时间",
                  font=('', 7), foreground='#666').pack(anchor=tk.W, padx=5)

        # ── 快速切片 + 切片预览发送 (与上面两个互斥) ──
        self._preview_send_var = tk.BooleanVar(value=MODEL_PREVIEW_SEND_ENABLED)
        ttk.Checkbutton(af, text="快速切片+切片预览发送",
                        variable=self._preview_send_var,
                        command=self._on_preview_send_toggle).pack(anchor=tk.W)
        ttk.Label(af, text="  手指按住拖动时也实时发送点云, 不等到抬手",
                  font=('', 7), foreground='#666').pack(anchor=tk.W, padx=5)

        ttk.Button(af, text="加载模型 (Ctrl+O)",
                   command=self.on_load_model).pack(fill=tk.X, pady=2)
        ttk.Button(af, text="恢复默认参数",
                   command=self._reset_transforms).pack(fill=tk.X, pady=2)
        ttk.Button(af, text="导出模型预设 (同名txt)",
                   command=self._on_export_preset).pack(fill=tk.X, pady=2)

        # ── 触控屏控制 (ETM-P64 Arcball) ──
        tcf = ttk.LabelFrame(p, text="触控屏控制 (ETM-P64)", padding=6)
        tcf.pack(fill=tk.X, pady=2)
        self._touch_var = tk.BooleanVar(value=TOUCH_ENABLED_DEFAULT)
        ttk.Checkbutton(tcf, text="🖐 启用触控屏旋转/平移/缩放",
                        variable=self._touch_var,
                        command=self._on_touch_toggle).pack(anchor=tk.W)

        # ── 触控保护 ──
        self._protection_var = tk.BooleanVar(value=TOUCH_PROTECTION_DEFAULT)
        ttk.Checkbutton(tcf, text="🛡 触控保护 按键盘任意键退出",
                        variable=self._protection_var,
                        command=self._on_protection_toggle).pack(anchor=tk.W)

        # ── 触控点角度偏移 ──
        self._add_slider(tcf, "Theta off", "theta_off", *TOUCH_THETA_OFFSET)
        self._theta_offset_var = self._sld.get('theta_off', (None,))[0]
        if self._theta_offset_var:
            self._theta_offset_var.trace_add('write', self._on_theta_offset_changed)
        ttk.Label(tcf, text="  触控点方位角偏移: 0°=右侧, 90°=前方, 180°=左侧",
                  font=('', 7), foreground='#666').pack(anchor=tk.W, padx=5)

        ttk.Label(tcf, text="单指=旋转  双指=缩放/平移  三指=Z间距(最近两指中点vs第三指)  |  "
                  "每个滑条右侧 ☑ = 触控是否同步该参数",
                  font=('', 7), foreground='#666').pack(anchor=tk.W, padx=5)
        if TOUCH_USE_MOUSE_SIM:
            ttk.Label(tcf, text="(鼠标模拟模式: 左键拖动=旋转, 滚轮=缩放)",
                      font=('', 7), foreground='#888').pack(anchor=tk.W, padx=5)

        # ── 变换参数 ──
        xf = ttk.LabelFrame(p, text="变换参数", padding=6)
        xf.pack(fill=tk.X, pady=2)
        self.auto_fit_var = tk.BooleanVar(value=MODEL_AUTO_FIT_ENABLED)
        ttk.Checkbutton(xf, text="自动适配",
                        variable=self.auto_fit_var).pack(anchor=tk.W)
        self._add_slider_with_sync(xf, "Scale", "scale", *MODEL_SCALE, TOUCH_SYNC_SCALE_DEFAULT)
        self._add_slider_with_sync(xf, "Margin", "margin", *MODEL_MARGIN, True)
        self._add_slider_with_sync(xf, "Roll deg", "rot_x", *MODEL_ROT_X, TOUCH_SYNC_ROT_X_DEFAULT)
        self._add_slider_with_sync(xf, "Pitch deg", "rot_y", *MODEL_ROT_Y, TOUCH_SYNC_ROT_Y_DEFAULT)
        self._add_slider_with_sync(xf, "Yaw deg", "rot_z", *MODEL_ROT_Z, TOUCH_SYNC_ROT_Z_DEFAULT)
        self._add_slider_with_sync(xf, "Offset X", "off_x", *MODEL_OFFSET_X, TOUCH_SYNC_OFF_X_DEFAULT)
        self._add_slider_with_sync(xf, "Offset Y", "off_y", *MODEL_OFFSET_Y, TOUCH_SYNC_OFF_Y_DEFAULT)
        self._add_slider_with_sync(xf, "Offset Z", "off_z", *MODEL_OFFSET_Z, TOUCH_SYNC_OFF_Z_DEFAULT)
        self._add_slider_with_sync(xf, "Z spacing", "z_spacing", *MODEL_Z_SPACING, TOUCH_SYNC_Z_SPACING_DEFAULT)

        # ── 体素模式 ──
        mf = ttk.LabelFrame(p, text="体素模式 (Open3D)", padding=6)
        mf.pack(fill=tk.X, pady=2)
        self._var_mode = tk.StringVar(value=MODEL_DEFAULT_MODE)
        for txt, val in [("Shell (surface)", 'shell'), ("Solid fill", 'solid'),
                         ("Wireframe (edges)", 'wireframe'), ("Vertex (point cloud)", 'vertex')]:
            ttk.Radiobutton(mf, text=txt, variable=self._var_mode, value=val,
                            command=self._schedule_revoxelize).pack(anchor=tk.W)

        # ── 体素密度 ──
        df = ttk.LabelFrame(p, text="体素密度", padding=6)
        df.pack(fill=tk.X, pady=2)
        self._add_slider_with_sync(df, "Voxel size", "voxel_size",
                                 *MODEL_VOXEL_SIZE_RANGE, MODEL_DEFAULT_VOXEL_SIZE, True)

        # ── 线框参数 ──
        self._wf_frame = ttk.Frame(p)
        self._wf_frame.pack(fill=tk.X, padx=5)
        ttk.Label(self._wf_frame, text="线框参数",
                  font=('', 9, 'bold')).pack(anchor=tk.W, pady=(4, 0))
        self._add_slider_with_sync(self._wf_frame, "Edge spacing", "edge_sp", *MODEL_EDGE_SPACING, True)
        self._add_slider_with_sync(self._wf_frame, "Keep edges %", "edge_pct", *MODEL_EDGE_PCT, True)

        # ── 点云数量 ──
        cf = ttk.LabelFrame(p, text="点云数量 (发送 & 预览)", padding=6)
        cf.pack(fill=tk.X, pady=2)
        self._var_target_count = tk.IntVar(value=MODEL_TARGET_COUNT_DEFAULT)
        ttk.Scale(cf, from_=0, to=MODEL_TARGET_COUNT_MAX,
                  variable=self._var_target_count, orient=tk.HORIZONTAL,
                  command=self._on_target_count_cb).pack(fill=tk.X)
        self._lbl_total = ttk.Label(cf, text=" / 0", foreground="gray")
        self._lbl_total.pack(anchor=tk.E)

        # ── 发送选项 ──
        sof = ttk.LabelFrame(p, text="发送选项", padding=6)
        sof.pack(fill=tk.X, pady=2)
        self.flip_z_var = tk.BooleanVar(value=MODEL_FLIP_Z_DEFAULT)
        ttk.Checkbutton(sof, text="Z轴翻转", variable=self.flip_z_var).pack(anchor=tk.W)
        self._var_complement = tk.BooleanVar(value=MODEL_COMPLEMENT_DEFAULT)
        ttk.Checkbutton(sof, text="发送补色 (全位取反)", variable=self._var_complement).pack(anchor=tk.W)
        f = ttk.Frame(sof); f.pack(fill=tk.X, pady=2)
        ttk.Label(f, text="通道顺序:").pack(side=tk.LEFT)
        self._var_ch_order = tk.StringVar(value=MODEL_CHANNEL_ORDER_DEFAULT)
        ttk.Entry(f, textvariable=self._var_ch_order, width=5).pack(side=tk.LEFT, padx=2)
        ttk.Label(f, text="(如 rgb/gbr/brg)", foreground='gray',
                  font=('', 7)).pack(side=tk.LEFT)

        # ── 纯色覆盖 ──
        scf = ttk.LabelFrame(p, text="纯色覆盖", padding=6)
        scf.pack(fill=tk.X, pady=2)
        self.solid_color_var = tk.BooleanVar(value=MODEL_SOLID_COLOR_ENABLED)
        ttk.Checkbutton(scf, text="启用", variable=self.solid_color_var).pack(anchor=tk.W)
        sf2 = ttk.Frame(scf); sf2.pack(fill=tk.X, padx=5)
        self._var_solid = {}
        _solid_defaults = {'R': MODEL_SOLID_COLOR_R, 'G': MODEL_SOLID_COLOR_G, 'B': MODEL_SOLID_COLOR_B}
        for i, ch in enumerate(['R', 'G', 'B']):
            ttk.Label(sf2, text=ch).grid(row=0, column=i * 2)
            v = tk.IntVar(value=_solid_defaults[ch])
            self._var_solid[ch] = v
            ttk.Spinbox(sf2, from_=0, to=255, textvariable=v, width=5).grid(row=0, column=i * 2 + 1)

        # ── Trace 绑定 (参数变化 → 自动重体素化) ──
        for var in [self._var_mode, self.auto_fit_var, self.solid_color_var,
                     self.flip_z_var, self._var_ch_order,
                     self._var_complement, self.auto_send_var]:
            var.trace_add('write', lambda *_, k='__any__': self._schedule_revoxelize())

    # ═══════════════════════════════════════════════════════════════════
    # Slider Helpers
    # ═══════════════════════════════════════════════════════════════════

    def _add_slider(self, parent, label, key, mn, mx, default):
        """添加一个带标签、滑块和输入框的参数行 (无触控复选框, 用占位符对齐)."""
        f = ttk.Frame(parent); f.pack(fill=tk.X, padx=5, pady=1)
        ttk.Label(f, text=f"{label}:", width=10).pack(side=tk.LEFT)
        var = tk.DoubleVar(value=default)
        ttk.Scale(f, from_=mn, to=mx, variable=var, orient=tk.HORIZONTAL,
                  command=lambda v, k=key: self._schedule_revoxelize(k)).pack(
                      side=tk.LEFT, fill=tk.X, expand=True)
        ent = ttk.Entry(f, textvariable=var, width=6); ent.pack(side=tk.RIGHT)
        # 禁用复选框占位 — 与 _add_slider_with_sync 的 ☑ 像素级对齐
        spacer = ttk.Checkbutton(f, state='disabled')
        spacer.pack(side=tk.RIGHT, padx=(2, 0))
        self._sld[key] = (var, ent)

    # ═══════════════════════════════════════════════════════════════════
    # Event Handlers
    # ═══════════════════════════════════════════════════════════════════

    def _schedule_revoxelize(self, key=None):
        """防抖: 延迟 DEBOUNCE_MODEL_MS 后处理.

        Args:
            key: 变化的 slider key, 用于快速切片判断
        """
        if self.app._current_mode != 'model':
            return
        # 累积变化的 keys (列表), 用于多轴同时变化时的快速路径判断
        if key and key not in self._changed_keys:
            self._changed_keys.append(key)
        if hasattr(self.app, '_revox_timer') and self.app._revox_timer:
            self.app.root.after_cancel(self.app._revox_timer)
        # 快速模式或普通模式下都标记需要发送
        if self.auto_send_var.get() or self._is_fast_slice():
            self.app._auto_send_pending = True
        self.app._revox_timer = self.app.root.after(
            DEBOUNCE_MODEL_MS, self._on_voxelize_and_preview)

    def _is_fast_slice(self):
        """快速切片 (含预览发送) 是否启用.

        快速切片与快速切片+预览发送共享同一套"旋转不重切片"的快速路径,
        区别仅在于预览发送模式会在手指按住拖动时实时发送点云.
        """
        return self._fast_slice_var.get() or self._preview_send_var.get()

    def _use_shared_serial(self):
        """是否复用共享串口通道发送 (而非新建 SerialSender).

        串口流式开启 或 快速切片+预览发送开启时, 共享 sender 已占用 COM 口,
        此时必须复用共享 sender, 否则新建 SerialSender 会因端口被占用而报错.
        """
        return self.app._serial_streaming or self._preview_send_var.get()

    def _on_auto_send_toggle(self):
        """互斥: 三个开关 (自动切片 / 快速切片 / 快速切片+预览发送) 只能启用其一."""
        if self.auto_send_var.get():
            self._fast_slice_var.set(False)
            self._preview_send_var.set(False)

    def _on_fast_slice_toggle(self):
        """互斥: 三个开关只能启用其一."""
        if self._fast_slice_var.get():
            self.auto_send_var.set(False)
            self._preview_send_var.set(False)

    def _on_preview_send_toggle(self):
        """互斥: 三个开关只能启用其一."""
        if self._preview_send_var.get():
            self.auto_send_var.set(False)
            self._fast_slice_var.set(False)

    # ── 旋转 keys (快速路径可跳过重切片; 平移/缩放会触发完整重切片) ──
    _FAST_KEYS = {'rot_x', 'rot_y', 'rot_z'}

    @staticmethod
    def _rotate_translate_pts(pts, rot_x, rot_y, rot_z, off_x=0, off_y=0, off_z=0,
                              pivot=(32.0, 32.0, 32.0), scale=1.0):
        """共享的点云旋转+平移+缩放变换 (应用顺序 Yaw→Pitch→Roll, 与 Open3D 引擎一致).

        所有点云变换都走这个方法, 保证预览与最终结果完全一致.
        pivot: 旋转/缩放的轴心 (模型中心在体素空间的坐标, 默认网格中心).
               基线点云已把 base_off 烤进去, 轴心应为 center + base_off.
        scale: 缩放增量 (绕 pivot), 1.0 = 不变.
        """
        if (max(abs(rot_x), abs(rot_y), abs(rot_z), abs(off_x), abs(off_y), abs(off_z)) < 0.01
                and abs(scale - 1.0) < 1e-6):
            return pts
        pts_f = pts.astype(np.float64).copy()
        gs = 64.0
        px, py, pz = pivot
        pts_f[:, 0] -= px; pts_f[:, 1] -= py; pts_f[:, 2] -= pz
        if abs(scale - 1.0) > 1e-6:
            pts_f[:, :3] *= scale
        rx, ry, rz = np.radians(rot_x), np.radians(rot_y), np.radians(rot_z)
        # Z (Yaw) — 应用顺序 1 (匹配 Open3D: R = Rx·Ry·Rz, Z 先作用)
        if abs(rz) > 1e-6:
            cs, sn = np.cos(rz), np.sin(rz)
            x, y = pts_f[:, 0].copy(), pts_f[:, 1].copy()
            pts_f[:, 0] = x * cs - y * sn; pts_f[:, 1] = x * sn + y * cs
        # Y (Pitch) — 应用顺序 2
        if abs(ry) > 1e-6:
            cs, sn = np.cos(ry), np.sin(ry)
            x, z = pts_f[:, 0].copy(), pts_f[:, 2].copy()
            pts_f[:, 0] = x * cs + z * sn; pts_f[:, 2] = -x * sn + z * cs
        # X (Roll) — 应用顺序 3
        if abs(rx) > 1e-6:
            cs, sn = np.cos(rx), np.sin(rx)
            y, z = pts_f[:, 1].copy(), pts_f[:, 2].copy()
            pts_f[:, 1] = y * cs - z * sn; pts_f[:, 2] = y * sn + z * cs
        pts_f[:, 0] += px + off_x; pts_f[:, 1] += py + off_y; pts_f[:, 2] += pz + off_z
        pts_f[:, 0] = np.clip(pts_f[:, 0], 0, gs - 1)
        pts_f[:, 1] = np.clip(pts_f[:, 1], 0, gs - 1)
        pts_f[:, 2] = np.clip(pts_f[:, 2], 0, gs - 1)
        return pts_f.astype(np.uint8)

    @staticmethod
    def _stretch_z_pts(pts, z_spacing):
        """沿 Z 轴缩放点云层间间距 (绕网格中心), 仅供触控三指手势的实时预览近似.

        注意: 这只用于手指拖动期间的实时预览反馈 (无法实时重切片), 属于近似;
        手势结束后会同步到 z_spacing 滑条并触发真正的重新切片
        (引擎 >1 时分散离散层 _spread_z_layers / <1 时缩小采样间距加密)。
        z_spacing 是相对基线点云的增量倍率: >1 分散, <1 压缩, ==1 不变。
        左/右 (X/Y) 不受影响。
        """
        if pts is None or len(pts) == 0 or abs(z_spacing - 1.0) < 1e-6:
            return pts
        pts_f = pts.astype(np.float64).copy()
        cz = (VOXELS_Z - 1) / 2.0
        pts_f[:, 2] = np.clip(np.round((pts_f[:, 2] - cz) * z_spacing + cz),
                              0, VOXELS_Z - 1)
        return pts_f.astype(np.uint8)

    def _fast_transform_points(self, base_pts):
        """直接对基线点云做旋转+平移变换 (无重体素化, 极快).

        基线点云是上次完整体素化时的结果。
        当前 slider 值与基线 slider 值的差值即为增量变换。
        """
        pivot = (32.0 + self._fast_base_off['off_x'],
                 32.0 + self._fast_base_off['off_y'],
                 32.0 + self._fast_base_off['off_z'])
        self._current_pivot = pivot
        return self._rotate_translate_pts(
            base_pts,
            rot_x=self._get_sld('rot_x') - self._fast_base_rot['rot_x'],
            rot_y=self._get_sld('rot_y') - self._fast_base_rot['rot_y'],
            rot_z=self._get_sld('rot_z') - self._fast_base_rot['rot_z'],
            off_x=self._get_sld('off_x') - self._fast_base_off['off_x'],
            off_y=self._get_sld('off_y') - self._fast_base_off['off_y'],
            off_z=self._get_sld('off_z') - self._fast_base_off['off_z'],
            pivot=pivot,
        )

    def _on_target_count_cb(self, *_):
        pts = self._get_display_points()
        if pts is not None:
            self.app.voxel_count_var.set(
                f"Voxels: {len(pts):,} / {len(getattr(self, '_full_points', pts)):,}")
            self.app._update_preview_for_mode()

    def _get_display_points_raw(self):
        """返回原始子采样点云 (未应用 flip_z, 供发送路径使用)."""
        pts = getattr(self, '_full_points', None)
        if pts is None or len(pts) == 0:
            return None
        target = self._var_target_count.get()
        total = len(pts)
        if target >= total:
            return pts.copy()
        idx = np.random.choice(total, target, replace=False)
        return pts[idx].copy()

    def _get_display_points(self):
        """返回预览点云 (应用 flip_z 几何变换, 与发送到树莓派的最终点云方向一致)."""
        pts = self._get_display_points_raw()
        if pts is None:
            return None
        return self._apply_flip_z_geometry(pts)

    def _apply_flip_z_geometry(self, pts, rot_z=None, rot_y=None):
        """应用 Z 轴翻转 + 手性补偿 (与发送到树莓派的几何变换完全一致).

        预览与最终点云共用此方法, 保证两者方向一致 (消除"预览旋转方向反"的问题).

        flip_z 是镜像变换 (改变坐标系手性), 会反转 Yaw/Pitch 的旋转方向;
        这里追加 -2*angle 的旋转补偿, 与 _transform_model_points 的发送逻辑一致.

        rot_z / rot_y: 覆盖用的有效旋转值 (触控拖动时传入 base+delta,
        否则用当前 slider 值).
        """
        if not self.flip_z_var.get():
            return pts
        pts = pts.copy()
        pts[:, 2] = (VOXELS_Z - 1) - pts[:, 2]
        if rot_z is None:
            rot_z = self._get_sld('rot_z')
        if rot_y is None:
            rot_y = self._get_sld('rot_y')

        # ── Yaw 补偿 (Z轴旋转, 影响 XY) ──
        if abs(rot_z) > 0.01:
            rz = np.radians(-2 * rot_z)
            c, s = np.cos(rz), np.sin(rz)
            cx, cy = 32.0, 32.0
            x = pts[:, 0].astype(np.float64) - cx
            y = pts[:, 1].astype(np.float64) - cy
            pts[:, 0] = np.clip(np.round(x * c - y * s + cx), 0, 63).astype(np.uint8)
            pts[:, 1] = np.clip(np.round(x * s + y * c + cy), 0, 63).astype(np.uint8)

        # ── Pitch 补偿 (Y轴旋转, 影响 XZ) ──
        if abs(rot_y) > 0.01:
            ry = np.radians(-2 * rot_y)
            c, s = np.cos(ry), np.sin(ry)
            cx, cz = 32.0, 32.0
            x = pts[:, 0].astype(np.float64) - cx
            z = pts[:, 2].astype(np.float64) - cz
            pts[:, 0] = np.clip(np.round(x * c + z * s + cx), 0, 63).astype(np.uint8)
            pts[:, 2] = np.clip(np.round(-x * s + z * c + cz), 0, 63).astype(np.uint8)
        return pts

    def _apply_flip_z_to_point(self, cx, cy, cz):
        """对单个点 (坐标指示器中心) 应用与点云相同的 flip_z 几何变换."""
        if not self.flip_z_var.get():
            return cx, cy, cz
        p = np.array([[cx, cy, cz, 0]], dtype=np.float64)
        p = self._apply_flip_z_geometry(
            p, rot_z=self._effective_rot_z, rot_y=self._effective_rot_y)
        return float(p[0, 0]), float(p[0, 1]), float(p[0, 2])

    def _transform_model_points(self, pts, rot_z=None, rot_y=None):
        """应用发送选项 (Z翻转/Yaw补偿/G↔B交换/通道重排/补色/纯色覆盖).

        rot_z / rot_y: 触控拖动时传入有效旋转值 (base+delta), 否则用 slider.
        """
        pts = pts.copy()
        if self.solid_color_var.get():
            r = self._var_solid['R'].get()
            g = self._var_solid['G'].get()
            b = self._var_solid['B'].get()
            c = rgb888_to_rgb332(r, g, b)
            pts[:, 3] = c if c else 1
        pts = self._apply_flip_z_geometry(pts, rot_z=rot_z, rot_y=rot_y)
        order = self._var_ch_order.get().strip().lower()
        if order and len(order) == 3 and set(order) == {'r', 'g', 'b'} and order != "rgb":
            r3 = (pts[:, 3] >> 5) & 7
            g3 = (pts[:, 3] >> 2) & 7
            b2 = pts[:, 3] & 3
            ch = {'r': (r3, 3), 'g': (g3, 3), 'b': (b2, 2)}

            def _fit(v, sw, dw):
                return v if sw == dw else v * ((1 << dw) - 1) // ((1 << sw) - 1)

            nr, nw = ch[order[0]]; nr = _fit(nr, nw, 3)
            ng, nw2 = ch[order[1]]; ng = _fit(ng, nw2, 3)
            nb, nw3 = ch[order[2]]; nb = _fit(nb, nw3, 2)
            pts[:, 3] = (nr << 5) | (ng << 2) | nb
        if self._var_complement.get():
            pts[:, 3] ^= 0xFF
        return pts

    def _reset_transforms(self):
        defaults = get_slider_defaults_model()
        for k, (var, _) in self._sld.items():
            if k in defaults:
                var.set(defaults[k])
        self.auto_fit_var.set(MODEL_AUTO_FIT_ENABLED)
        # 重置后基线失效, 下次变化走完整重切片
        self._fast_base_points = None
        # 取消防抖计时器, 立即触发完整重体素化
        if hasattr(self.app, '_revox_timer') and self.app._revox_timer:
            self.app.root.after_cancel(self.app._revox_timer)
            self.app._revox_timer = None
        self.app._set_status("参数已恢复默认 — 重新体素化中...")
        self._on_voxelize_and_preview()

    def _update_model_info(self, info):
        self.model_info_text.config(state=tk.NORMAL)
        self.model_info_text.delete(1.0, tk.END)
        self.model_info_text.insert(tk.END,
            f"Verts: {info.get('vertices', 0):,}  Faces: {info.get('faces', 0):,}\n"
            f"Size: {info.get('size_x', 0):.1f} x {info.get('size_y', 0):.1f} x {info.get('size_z', 0):.1f}\n"
            f"Colors: {info.get('unique_colors', 0)}  "
            f"Anim: {'Yes (' + info.get('anim_type', '') + ')' if info.get('has_animation') else 'No'}")
        self.model_info_text.config(state=tk.DISABLED)

    # ═══════════════════════════════════════════════════════════════════
    # Load & Voxelize
    # ═══════════════════════════════════════════════════════════════════

    def on_load_model(self):
        """打开文件对话框并加载模型."""
        if self.app._current_mode != 'model':
            return
        fp = filedialog.askopenfilename(title="Open 3D Model", filetypes=MODEL_EXTENSIONS)
        if not fp:
            return
        self.app._current_file = fp
        self.app._set_buttons_state(tk.DISABLED)
        threading.Thread(target=self._load_thread, args=(fp,), daemon=True).start()

    def _load_thread(self, fp):
        try:
            self.app._update_progress(5, "正在加载...")
            self.voxelizer.load(fp, progress_callback=self.app._update_progress)
            preset = self._load_preset_if_exists(fp)   # 后台线程: 只解析, 不碰 Tk
            self.app.root.after(0, lambda: self._on_load_complete(preset))
        except Exception as e:
            self.app.root.after(0, lambda e=e: (
                messagebox.showerror("Load Error", str(e)),
                self.app._set_buttons_state(tk.NORMAL),
            ))

    def _on_load_complete(self, preset=None):
        info = self.voxelizer.get_model_info()
        self._update_model_info(info)
        self.app._set_buttons_state(tk.NORMAL)
        self.app._update_progress(100, "加载完成")
        if preset:
            applied = self._apply_preset(preset)
            # mode/ch_order 的 trace 会触发防抖重切片, 取消它, 统一由下方调度一次
            if hasattr(self.app, '_revox_timer') and self.app._revox_timer:
                self.app.root.after_cancel(self.app._revox_timer)
                self.app._revox_timer = None
            self._changed_keys = []
            self._fast_base_points = None  # 参数已变, 快速切片基线失效
            self.load_status_var.set(f"已加载，应用预设 ({len(applied)} 项)，自动体素化...")
            self.app._set_status(f"已加载同名预设 — 应用 {len(applied)} 项参数")
        else:
            self.load_status_var.set("已加载，正在自动体素化...")
        if self.auto_send_var.get() or self._is_fast_slice():
            self.app._auto_send_pending = True
        self.app.root.after(AUTO_LOAD_DELAY_MS, self._on_voxelize_and_preview)

    # ═══════════════════════════════════════════════════════════════════
    # 模型预设 (同名 txt 导入/导出)
    # ═══════════════════════════════════════════════════════════════════

    @staticmethod
    def _preset_path(model_path):
        """同名 txt 预设路径: model.glb → model.txt."""
        return Path(model_path).with_suffix('.txt')

    def _load_preset_if_exists(self, model_path):
        """检查同名 txt 预设; 存在则解析为 dict, 否则返回 None.

        格式: 每行 `key = value`, `#` 开头为注释, 空行忽略。
        """
        pp = self._preset_path(model_path)
        if not pp.exists():
            return None
        try:
            data = {}
            for raw in pp.read_text(encoding='utf-8').splitlines():
                line = raw.strip()
                if not line or line.startswith('#'):
                    continue
                if '=' in line:
                    k, v = line.split('=', 1)
                    k, v = k.strip(), v.strip()
                    if k and v:
                        data[k] = v
            return data or None
        except Exception as e:
            print(f"[预设] 读取失败 {pp}: {e}")
            return None

    def _apply_preset(self, data):
        """把预设应用到滑条 + 触控同步勾选 + 模式/触控开关/通道顺序 (须在主线程调用)."""
        applied = []
        touch_enabled = None
        for key, val in data.items():
            if key in self._sld:
                try:
                    self._sld[key][0].set(float(val))
                    applied.append(key)
                except (ValueError, TypeError):
                    continue
            elif key == 'mode':
                if val in ('shell', 'solid', 'wireframe', 'vertex'):
                    self._var_mode.set(val)
                    applied.append(key)
            elif key == 'ch_order':
                self._var_ch_order.set(val)
                applied.append(key)
            elif key == 'touch_enabled':
                touch_enabled = val.strip().lower() in ('1', 'true', 'yes', 'on')
                applied.append(key)
            elif key.startswith('sync_'):
                sk = key[len('sync_'):]
                sv = self._touch_sync_vars.get(sk)
                if sv is not None:
                    sv.set(val.strip().lower() in ('1', 'true', 'yes', 'on'))
                    applied.append(key)
        # 触控开关最后应用 (滑条值就位后再记录手势基准)
        if touch_enabled is not None:
            self._touch_var.set(touch_enabled)
            if touch_enabled:
                self._enable_touch()
            else:
                self._disable_touch()
        if applied:
            print(f"[预设] 应用 {len(applied)} 项: {', '.join(applied)}")
        return applied

    def _on_export_preset(self):
        """把当前滑条 + 触控同步勾选 + 模式/触控开关/通道顺序导出为同名 txt."""
        fp = getattr(self.app, '_current_file', None)
        if not fp:
            messagebox.showwarning("导出预设", "请先加载模型")
            return
        pp = self._preset_path(fp)
        try:
            lines = ["# VoxelSlicer 模型预设", f"# 模型: {Path(fp).name}", ""]
            # ── 体素模式 / 发送选项 / 触控开关 ──
            lines.append(f"mode = {self._var_mode.get()}")
            lines.append(f"ch_order = {self._var_ch_order.get()}")
            lines.append(f"touch_enabled = {1 if self._touch_var.get() else 0}")
            lines.append("")
            lines.append("# 变换参数 (rot_x=Roll, rot_y=Pitch, rot_z=Yaw)")
            for key in self._PRESET_SLIDER_KEYS:
                entry = self._sld.get(key)
                if entry:
                    lines.append(f"{key} = {entry[0].get()}")
            lines.append("")
            lines.append("# 触控同步勾选 (1=勾选, 0=取消)")
            for key in self._PRESET_SLIDER_KEYS:
                sv = self._touch_sync_vars.get(key)
                if sv is not None:
                    lines.append(f"sync_{key} = {1 if sv.get() else 0}")
            pp.write_text("\n".join(lines) + "\n", encoding='utf-8')
            self.app._set_status(f"预设已导出: {pp.name}")
            messagebox.showinfo("导出预设", f"已导出到:\n{pp}")
        except Exception as e:
            messagebox.showerror("导出预设", f"导出失败: {e}")

    def _on_voxelize_and_preview(self):
        if self.app._current_mode != 'model' or self.voxelizer.mesh is None:
            return
        # 快照并清除 accumulated keys
        changed_keys_snapshot = list(self._changed_keys) if self._changed_keys else []
        self._changed_keys = []

        # ── 快速路径: 仅旋转/平移变化 → 直接变换点云 (不重新采样) ──
        all_fast = (
            changed_keys_snapshot and
            all(k in self._FAST_KEYS for k in changed_keys_snapshot)
        )
        if (self._is_fast_slice()
                and all_fast
                and self._fast_base_points is not None
                and len(self._fast_base_points) > 0):
            pts = self._fast_transform_points(self._fast_base_points)
            self._full_points = pts
            total = len(pts)
            self._var_target_count.set(total)
            self._lbl_total.configure(text=f" / {total:,}")
            self.app._update_preview_for_mode()
            self._draw_coord_indicators(self.app.mpl.ax)
            uniq = len(np.unique(pts[:, 3]))
            self.app.voxel_count_var.set(f"体素: {total:,} | 颜色: {uniq}")
            self.app.root.config(cursor="")
            self.load_status_var.set("快速变换完成 (无重切片)")
            self.app._set_status(f"快速 — {total:,} 体素, {uniq} 色")
            # 基线不变: _fast_base_rot/_fast_base_points 只在完整体素化时更新
            # 否则增量公式 delta = current - base 会归零
            # 自动发送
            if self.app._auto_send_pending:
                self.app._auto_send_pending = False
                if self._use_shared_serial() and HAS_SERIAL:
                    self.app.root.after(AUTO_SEND_DELAY_MS, lambda: self._send_current_to_serial())
                else:
                    self.app.root.after(AUTO_SEND_DELAY_MS, lambda: self._on_serial_send())
            return

        # ── 常规路径: 完整重体素化 ──
        self.app._set_status("正在体素化 (Open3D)...")
        self.app.progress_var.set(0)
        self.app._set_buttons_state(tk.DISABLED)
        self.app.root.config(cursor="watch")

        kwargs = dict(
            scale=self._get_sld('scale'), rot_x=self._get_sld('rot_x'),
            rot_y=self._get_sld('rot_y'), rot_z=self._get_sld('rot_z'),
            offset_x=self._get_sld('off_x'), offset_y=self._get_sld('off_y'),
            offset_z=self._get_sld('off_z'), auto_fit=self.auto_fit_var.get(),
            margin=self._get_sld('margin'), mode=self._var_mode.get(),
            edge_spacing=self._get_sld('edge_sp'), edge_pct=self._get_sld('edge_pct'),
            voxel_size=self._get_sld('voxel_size'),
            z_spacing=self._get_sld('z_spacing'),
            progress_callback=self.app._update_progress,
        )

        def _vt():
            try:
                self.voxelizer.voxelize(**kwargs)
                self.app.root.after(0, self._on_voxelize_complete)
            except Exception as e:
                self.app.root.after(0, lambda e=e: (
                    messagebox.showerror("Voxelize Error", str(e)),
                    self.app._set_buttons_state(tk.NORMAL),
                ))

        threading.Thread(target=_vt, daemon=True).start()

    def _on_voxelize_complete(self):
        pts = self.voxelizer.points
        if pts is not None and len(pts) > 0:
            self._full_points = pts.copy()
            # ── 保存快速切片基线 ──
            self._fast_base_points = pts.copy()
            self._fast_base_rot = {
                'rot_x': self._get_sld('rot_x'),
                'rot_y': self._get_sld('rot_y'),
                'rot_z': self._get_sld('rot_z'),
            }
            self._fast_base_scale = self._get_sld('scale')
            self._fast_base_off = {
                'off_x': self._get_sld('off_x'),
                'off_y': self._get_sld('off_y'),
                'off_z': self._get_sld('off_z'),
            }
            # 触控/坐标指示标记跟随最终点云的轴心 (网格中心 + 当前 offset)
            self._current_pivot = (
                32.0 + self._fast_base_off['off_x'],
                32.0 + self._fast_base_off['off_y'],
                32.0 + self._fast_base_off['off_z'],
            )
            total = len(pts)
            self._var_target_count.set(total)
            self._lbl_total.configure(text=f" / {total:,}")
            self.app._update_preview_for_mode()
            self._draw_coord_indicators(self.app.mpl.ax)
            uniq = len(np.unique(pts[:, 3]))
            self.app.voxel_count_var.set(f"体素: {total:,} | 颜色: {uniq}")
            self.app.progress_var.set(100)
            self.app.root.config(cursor="")
            self.load_status_var.set("体素化完成 (Open3D)")
            self.app._set_status(f"完成 — {total:,} 体素, {uniq} 色")
            # 自动发送 (共享串口优先，其次 auto_send 一次性发送)
            if self._use_shared_serial() and HAS_SERIAL:
                # 共享串口(流式/预览发送)时，参数变化重体素化后自动发送 (复用共享sender)
                self.app._auto_send_pending = False
                self.app.root.after(AUTO_SEND_DELAY_MS, lambda: self._send_current_to_serial())
            elif self.app._auto_send_pending:
                self.app._auto_send_pending = False
                self.app.root.after(AUTO_SEND_DELAY_MS, lambda: self._on_serial_send())

    # ═══════════════════════════════════════════════════════════════════
    # Send
    # ═══════════════════════════════════════════════════════════════════

    def get_send_points(self):
        pts = self._get_display_points_raw()
        if pts is None:
            messagebox.showwarning("No data", "Voxelize first")
            return None
        return self._transform_model_points(pts)

    def _on_tcp_send(self):
        pts = self.get_send_points()
        if pts is None:
            return
        sender = VortexSender(host=self.app.host_var.get(), port=self.app.port_var.get())
        self.app._set_buttons_state(tk.DISABLED)
        threading.Thread(target=lambda: self._send_tcp_thread(sender, pts), daemon=True).start()

    def _send_tcp_thread(self, sender, pts):
        try:
            sender.send(pts)
            self.app.root.after(0, lambda: (
                self.app._set_buttons_state(tk.NORMAL),
                self.app._update_progress(100, "TCP发送完成"),
            ))
        except Exception as e:
            self.app.root.after(0, lambda e=e: (
                messagebox.showerror("TCP Error", str(e)),
                self.app._set_buttons_state(tk.NORMAL),
            ))

    def _on_ssh_send(self):
        if not HAS_SSH:
            messagebox.showwarning("SSH", "paramiko not installed")
            return
        pts = self.get_send_points()
        if pts is None:
            return
        sender = SSHSender(
            host=self.app.ssh_host_var.get(), port=self.app.ssh_port_var.get(),
            username=self.app.ssh_user_var.get(), password=self.app.ssh_pass_var.get(),
            remote_path=self.app.ssh_path_var.get(),
        )
        self.app._set_buttons_state(tk.DISABLED)
        threading.Thread(target=lambda: self._ssh_thread(sender, pts), daemon=True).start()

    def _ssh_thread(self, sender, pts):
        try:
            sender.send(pts, filename=DEFAULT_REMOTE_FILENAME)
            self.app.root.after(0, lambda: (
                self.app._set_buttons_state(tk.NORMAL),
                self.app._update_progress(100, "SSH发送完成"),
            ))
        except Exception as e:
            self.app.root.after(0, lambda e=e: (
                messagebox.showerror("SSH Error", str(e)),
                self.app._set_buttons_state(tk.NORMAL),
            ))

    def _on_voxelize_and_serial(self):
        """一键体素化+串口发送."""
        if self._full_points is None:
            self.app._auto_send_pending = True
            self._on_voxelize_and_preview()
            return
        self._on_serial_send()

    def _on_serial_send(self):
        if not HAS_SERIAL:
            messagebox.showwarning("Serial", "pyserial not installed! pip install pyserial")
            return
        pts = self.get_send_points()
        if pts is None:
            return
        self.app._set_buttons_state(tk.DISABLED)
        threading.Thread(target=lambda: self._serial_send_thread(pts), daemon=True).start()

    def _serial_send_thread(self, pts):
        try:
            # 复用共享 serial_sender (与流式/预览发送统一, 避免端口竞争)
            self.app.serial_sender.port = self.app.serial_port_var.get()
            self.app.serial_sender.baudrate = self.app.serial_baud_var.get()
            self.app.serial_sender.send(pts)
            self.app.root.after(0, lambda: (
                self.app._set_buttons_state(tk.NORMAL),
                self.app._update_progress(100, "串口发送完成"),
                self.app.conn_status_var.set("串口已发送"),
                self.app.conn_status_label.configure(foreground='green'),
            ))
        except Exception as e:
            self.app.root.after(0, lambda e=e: (
                messagebox.showerror("Serial Error", str(e)),
                self.app._set_buttons_state(tk.NORMAL),
                self.app.conn_status_var.set("串口失败"),
                self.app.conn_status_label.configure(foreground='red'),
            ))

    def _send_current_to_serial(self):
        """通过共享串口通道发送当前体素 (用于串口流式模式)."""
        if not HAS_SERIAL or self.app._serial_send_busy:
            return
        pts = self.get_send_points()
        if pts is None:
            return
        self.app._serial_send_busy = True
        self.app.serial_sender.port = self.app.serial_port_var.get()
        self.app.serial_sender.baudrate = self.app.serial_baud_var.get()

        def _do(v=pts.copy()):
            try:
                self.app.serial_sender.send(v)
            except Exception as e:
                print(f"Model serial fail: {e}")
            finally:
                self.app._serial_send_busy = False
        threading.Thread(target=_do, daemon=True).start()

    def _send_preview_points(self, pts):
        """触控预览期间实时发送点云 (复用共享串口, busy + 15Hz 节流).

        与 _send_current_to_serial 类似, 但直接使用传入的已变换点云,
        避免读取 _full_points (那是不含本次触控增量的基线).
        """
        if not HAS_SERIAL or self.app._serial_send_busy:
            return
        if pts is None or len(pts) == 0:
            return
        # 节流: 最多 ~15 次/秒
        now = time.time()
        if now - self._last_preview_send_time < (1.0 / 15.0):
            return
        self._last_preview_send_time = now
        # 目标点数子采样 (与 get_send_points 一致)
        target = self._var_target_count.get()
        if target < len(pts):
            idx = np.random.choice(len(pts), target, replace=False)
            pts = pts[idx]
        # 发送选项后处理 (Z翻转/通道重排/纯色覆盖等)
        pts = self._transform_model_points(
            pts, rot_z=self._effective_rot_z, rot_y=self._effective_rot_y)
        self.app._serial_send_busy = True
        self.app.serial_sender.port = self.app.serial_port_var.get()
        self.app.serial_sender.baudrate = self.app.serial_baud_var.get()

        def _do(v=pts.copy()):
            try:
                self.app.serial_sender.send(v)
            except Exception as e:
                print(f"Model preview serial fail: {e}")
            finally:
                self.app._serial_send_busy = False
        threading.Thread(target=_do, daemon=True).start()

    # ═══════════════════════════════════════════════════════════════════
    # Touch Control (ETM-P64 Arcball)
    # ═══════════════════════════════════════════════════════════════════

    def _apply_touch_to_points(self, state):
        """将触控状态直接应用到点云数据坐标 (变换 xyz, 非变换视角).

        这是关键: 修改的是点云坐标本身, 不是 matplotlib 摄像头角度。
        这样发送到树莓派的数据才会反映触控操作。
        速度很快 (纯 numpy 数组运算, 无重体素化).
        """
        pts = self._full_points
        if pts is None or len(pts) == 0:
            return

        try:
            yaw   = state.get('yaw_delta', 0)
            pitch = state.get('pitch_delta', 0)
            roll  = state.get('roll_delta', 0)
            scale = state.get('scale', 1.0)
            pan_x = state.get('pan_x', 0)
            pan_y = state.get('pan_y', 0)
            pan_z = state.get('pan_z', 0)
            z_spacing = state.get('z_spacing', 1.0)

            # 触控增量: 基线点云 _full_points 已包含 base 的旋转/缩放/偏移,
            # 这里只应用"增量", 且直接复用最终点云的同一套变换 _rotate_translate_pts,
            # 保证预览与最终点云完全一致 (不再有单独的预览变换).
            rot_z_deg = (yaw if self._touch_sync('rot_z') else 0)
            rot_y_deg = (pitch if self._touch_sync('rot_y') else 0)
            rot_x_deg = (roll if self._touch_sync('rot_x') else 0)
            eff_scale = (scale if self._touch_sync('scale') else 1.0)
            eff_zsp = (z_spacing if self._touch_sync('z_spacing') else 1.0)
            off_x = (pan_x * 30 if self._touch_sync('off_x') else 0)
            off_y = (pan_y * 30 if self._touch_sync('off_y') else 0)
            off_z = (pan_z * 30 if self._touch_sync('off_z') else 0)

            # 旋转/缩放轴心 = 基线点云中模型中心位置 = center + base_off
            # (voxelizer 的 vc = grid/2 + off, 基线已把 base_off 烤进去)
            pivot = (32.0 + self._touch_offset_base.get('off_x', 0),
                     32.0 + self._touch_offset_base.get('off_y', 0),
                     32.0 + self._touch_offset_base.get('off_z', 0))

            display_pts = self._rotate_translate_pts(
                pts,
                rot_x=rot_x_deg, rot_y=rot_y_deg, rot_z=rot_z_deg,
                off_x=off_x, off_y=off_y, off_z=off_z,
                pivot=pivot, scale=eff_scale,
            )
            # Z 间距: 三指上下拉增量拉伸 (绕网格中心, 左/右不影响)
            if abs(eff_zsp - 1.0) > 1e-6:
                display_pts = self._stretch_z_pts(display_pts, eff_zsp)
            self._current_pivot = pivot
            self._touch_display_pts = display_pts

            # 7. 更新主预览 (传入有效旋转值, 使 flip_z 补偿与最终发送一致)
            eff_rot_z = self._touch_rot_base.get('rot_z', 0) + (yaw if self._touch_sync('rot_z') else 0)
            eff_rot_y = self._touch_rot_base.get('rot_y', 0) + (pitch if self._touch_sync('rot_y') else 0)
            self._effective_rot_z = eff_rot_z
            self._effective_rot_y = eff_rot_y
            self._display_transformed_points(display_pts, rot_z=eff_rot_z, rot_y=eff_rot_y)

            # 8. 快速切片+预览发送: 手指按住时实时发送点云
            if self._preview_send_var.get():
                self._send_preview_points(display_pts)

        except Exception:
            pass

    def _display_transformed_points(self, pts, rot_z=None, rot_y=None):
        """显示变换后的点云到 matplotlib 预览 (含坐标指示器).

        应用 flip_z 几何变换, 使预览与发送到树莓派的最终点云方向一致.
        rot_z/rot_y: 触控拖动时的有效旋转值 (base+delta), 否则用 slider.
        """
        ax = self.app.mpl.ax
        if ax is None or pts is None or len(pts) == 0:
            return
        try:
            pts = self._apply_flip_z_geometry(pts, rot_z=rot_z, rot_y=rot_y)
            from core.color_utils import rgb332_array_to_rgb888
            n = min(len(pts), 16000)
            idx = np.random.choice(len(pts), n, replace=False) if len(pts) > n else slice(None)
            p = pts[idx]
            colors = rgb332_array_to_rgb888(p[:, 3])
            ax.clear()
            ax.scatter(p[:, 0], p[:, 1], p[:, 2], c=colors, s=2, marker='s', alpha=0.8)
            gs = 64
            ax.set_xlim(0, gs); ax.set_ylim(0, gs); ax.set_zlim(0, gs)
            ax.set_box_aspect((1, 1, 1))
            ax.set_axis_off()
            self._draw_coord_indicators(ax)
            self.app.mpl.draw_idle()
        except Exception:
            pass

    # ── TouchMixin 钩子 ──

    def _on_touch_slider_change(self, key):
        """滑条拖动 → 防抖重体素化."""
        self._schedule_revoxelize(key)

    def _after_touch_sync(self, changed, state):
        """手势结束后: 重置 flip_z 有效旋转, 快速切片或重体素化."""
        self._effective_rot_z = None
        self._effective_rot_y = None

        if not changed:
            return

        scale = state.get('scale', 1.0)
        pan_x = state.get('pan_x', 0)
        pan_y = state.get('pan_y', 0)
        pan_z = state.get('pan_z', 0)
        z_spacing = state.get('z_spacing', 1.0)

        # ── 快速切片: 无缩放/平移/Z间距变化 → 直接变换点云, 不重采样 ──
        scale_changed = self._touch_sync('scale') and abs(scale - 1.0) > 0.001
        zsp_changed = self._touch_sync('z_spacing') and abs(z_spacing - 1.0) > 0.001
        offset_changed = (
            (self._touch_sync('off_x') and abs(pan_x) > 1e-6)
            or (self._touch_sync('off_y') and abs(pan_y) > 1e-6)
            or (self._touch_sync('off_z') and abs(pan_z) > 1e-6)
        )
        if (self._is_fast_slice() and not scale_changed and not offset_changed
                and not zsp_changed
                and self._fast_base_points is not None and len(self._fast_base_points) > 0):
            self.app._auto_send_pending = True
            # 取消任何 pending 的 debounce (避免重复执行)
            if hasattr(self.app, '_revox_timer') and self.app._revox_timer:
                self.app.root.after_cancel(self.app._revox_timer)
                self.app._revox_timer = None
            # 直接快速变换
            pts = self._fast_transform_points(self._fast_base_points)
            self._full_points = pts
            total = len(pts)
            self._var_target_count.set(total)
            self._lbl_total.configure(text=f" / {total:,}")
            self.app._update_preview_for_mode()
            self._draw_coord_indicators(self.app.mpl.ax)
            uniq = len(np.unique(pts[:, 3]))
            self.app.voxel_count_var.set(f"体素: {total:,} | 颜色: {uniq}")
            self.load_status_var.set("触控快速变换 (无重切片)")
            self.app._set_status(f"触控 → {total:,} 体素, {uniq} 色")
            # 注意: _fast_base_rot _fast_base_points 不更新 —
            # 基线必须始终指向上次完整体素化时的状态，
            # 否则增量公式 current - base 会算错。
            # 自动发送
            if self.app._auto_send_pending:
                self.app._auto_send_pending = False
                if self._use_shared_serial() and HAS_SERIAL:
                    self.app.root.after(AUTO_SEND_DELAY_MS, lambda: self._send_current_to_serial())
                else:
                    self.app.root.after(AUTO_SEND_DELAY_MS, lambda: self._on_serial_send())
        else:
            self._schedule_revoxelize()

    # ═══════════════════════════════════════════════════════════════════
    # Touch Protection (全屏预览, 防误触滑条)
    # ═══════════════════════════════════════════════════════════════════

    def _draw_coord_indicators(self, ax):
        """在 3D 视图中绘制世界参考坐标系 + 触控方位指示器.

        坐标系/触控点/旋转轴都锚定在最终点云的中心 (current_pivot),
        跟随点云的 offset 一起移动, 与显示的模型对齐.
        """
        px, py, pz = getattr(self, '_current_pivot', (32.0, 32.0, 32.0))
        cx, cy, cz = self._apply_flip_z_to_point(px, py, pz)
        arrow_len = 18.0
        ring_radius = 22.0

        # ── 世界坐标系 (灰色虚线, 固定) ──
        ax.quiver(cx, cy, cz, arrow_len+2, 0, 0, color='#555555', linewidth=1,
                  arrow_length_ratio=0.15, linestyle=':')
        ax.quiver(cx, cy, cz, 0, arrow_len+2, 0, color='#555555', linewidth=1,
                  arrow_length_ratio=0.15, linestyle=':')
        ax.quiver(cx, cy, cz, 0, 0, arrow_len+2, color='#555555', linewidth=1,
                  arrow_length_ratio=0.15, linestyle=':')

        # ── 圆柱面参考环 ──
        ring_theta_vals = np.linspace(0, 2*np.pi, 120)
        ring_x = cx + ring_radius * np.cos(ring_theta_vals)
        ring_y = cy + ring_radius * np.sin(ring_theta_vals)
        ring_z = np.full_like(ring_theta_vals, cz)
        ax.plot(ring_x, ring_y, ring_z, color='#444444', linewidth=1, linestyle=':', alpha=0.5)

        # ── 触控方位指示 (仅触控激活时) ──
        theta = None
        state = None
        if self._touch_enabled and self._touch_ctrl is not None:
            from engine.touch_controller import TouchController
            state = self._touch_ctrl.get_state()
            if state.get('touch_theta') is not None:
                theta = state['touch_theta']
            elif state.get('touch_start_x') is not None:
                # 匹配 _process_one_finger 中的 theta 公式 (顺时针, X增大→θ减小)
                offset_rad = np.radians(
                    self._theta_offset_var.get() if self._theta_offset_var else TOUCH_THETA_OFFSET[2])
                theta = -(state['touch_start_x'] / TouchController.TOUCH_RANGE_X) * 2.0 * np.pi + offset_rad

        if theta is not None:
            # 径向 (世界系: 从中心指向触控点在圆柱面的位置)
            rad_x = ring_radius * np.cos(theta)
            rad_y = ring_radius * np.sin(theta)
            ax.quiver(cx, cy, cz, rad_x, rad_y, 0, color='#ffcc00', linewidth=2.5,
                      arrow_length_ratio=0.12, linestyle='-')
            tip_x = cx + rad_x * 1.15
            tip_y = cy + rad_y * 1.15
            ax.text(tip_x, tip_y, cz, f'T θ={np.degrees(theta):.0f}°', color='#ffcc00', fontsize=7)

            # ── 随动触控点 (红色, 跟随手指当前位置) ──
            theta_live = None
            if state.get('touch_current_x') is not None:
                offset_rad = np.radians(
                    self._theta_offset_var.get() if self._theta_offset_var else TOUCH_THETA_OFFSET[2])
                theta_live = -(state['touch_current_x'] / TouchController.TOUCH_RANGE_X) * 2.0 * np.pi + offset_rad

            if theta_live is not None and abs(theta_live - theta) > 0.01:
                live_rad_x = ring_radius * np.cos(theta_live)
                live_rad_y = ring_radius * np.sin(theta_live)
                ax.quiver(cx, cy, cz, live_rad_x, live_rad_y, 0, color='#ff3333', linewidth=2.5,
                          arrow_length_ratio=0.12, linestyle='-')
                live_tip_x = cx + live_rad_x * 1.15
                live_tip_y = cy + live_rad_y * 1.15
                ax.text(live_tip_x, live_tip_y, cz, f'live θ={np.degrees(theta_live):.0f}°',
                        color='#ff3333', fontsize=7)

            # 切线 = 竖向滑动旋转轴 (世界系), 始终跟随当前(红色)触控方位, 与X轴成90°
            theta_tangent = theta_live if theta_live is not None else theta
            tan_x = -np.sin(theta_tangent)
            tan_y =  np.cos(theta_tangent)
            tan_len = 14.0
            ax.quiver(cx - tan_x * tan_len, cy - tan_y * tan_len, cz,
                      2*tan_x*tan_len, 2*tan_y*tan_len, 0,
                      color='#00ddff', linewidth=2, arrow_length_ratio=0.0, linestyle='--')
            ax.text(cx + tan_x * tan_len * 1.3, cy + tan_y * tan_len * 1.3, cz,
                    'tilt', color='#00ddff', fontsize=6)

    def _refresh_protection(self):
        """定时刷新保护窗口的点云预览."""
        if self._protection_win is None:
            return
        try:
            # 优先用触控实时变换点云 (拖动时有中间帧), 否则用 _full_points
            pts = self._touch_display_pts if self._touch_display_pts is not None else self._full_points
            ax = self._protection_ax
            if pts is not None and len(pts) > 0 and ax is not None:
                pts = self._apply_flip_z_geometry(
                    pts, rot_z=self._effective_rot_z, rot_y=self._effective_rot_y)
                from core.color_utils import rgb332_array_to_rgb888
                n = min(len(pts), 12000)
                idx = np.random.choice(len(pts), n, replace=False) if len(pts) > n else slice(None)
                p = pts[idx]
                colors = rgb332_array_to_rgb888(p[:, 3])
                ax.clear()
                ax.scatter(p[:, 0], p[:, 1], p[:, 2], c=colors, s=6, marker='s', alpha=0.9)
                ax.set_xlim(0, 64); ax.set_ylim(0, 64); ax.set_zlim(0, 64)
                ax.set_box_aspect((1, 1, 1))
                # ── 绘制坐标系 + 触控方位指示器 ──
                self._draw_coord_indicators(ax)
                # ── 保持坐标轴不可见 ──
                ax.set_axis_off()
                self._protection_canvas.draw_idle()
        except Exception:
            pass
        # 30fps 刷新
        self.app.root.after(33, self._refresh_protection)

    # ═══════════════════════════════════════════════════════════════════
    # Cleanup
    # ═══════════════════════════════════════════════════════════════════

    def cleanup(self):
        """模式切换时清理."""
        if hasattr(self.app, '_revox_timer') and self.app._revox_timer:
            self.app.root.after_cancel(self.app._revox_timer)
            self.app._revox_timer = None
        # 关闭自动发送/快速切片/预览发送, 停止后台线程继续复用共享串口
        try:
            self._preview_send_var.set(False)
            self._fast_slice_var.set(False)
            self.auto_send_var.set(False)
        except Exception:
            pass
        self._close_protection()
        self._disable_touch()
        self._voxelizer = None
