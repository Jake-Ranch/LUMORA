#!/usr/bin/env python3
"""
modes/medical_mode.py — 医学图像模式 (CT/MRI 切片 → 体素点云)
===============================================================
控制面板 + 事件处理:
  - 导入图像系列 (多选文件 或 整个文件夹)
  - 图像命名约定: "系列名 (序号).png/jpg" → 序号小放下层, 大放上层
  - 分割方法: 多带连通域(部位) / 强度分级(组织)
  - 轮廓提取: 只保留边缘 / 去除最外圈
  - 部位颜色跨层一致 (同一部位从上到下同色)
  - 变换参数 (缩放/旋转/平移) — 与 3D 模型模式一致
  - 触控屏 Arcball 旋转/平移/缩放 (ETM-P64)
"""

import os
import threading
import numpy as np
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from voxel_slicer_config import (
    MEDICAL_EXTENSIONS,
    MEDICAL_SEG_METHOD_DEFAULT,
    MEDICAL_INTENSITY_CLASSES,
    MEDICAL_N_BANDS,
    MEDICAL_REGION_MIN_SIZE,
    MEDICAL_SAMPLE_STEP,
    MEDICAL_TARGET_MAX,
    MEDICAL_TARGET_COUNT,
    MEDICAL_FLIP_Z_DEFAULT,
    MEDICAL_KEEP_EDGES_DEFAULT,
    MEDICAL_EDGE_WIDTH,
    MEDICAL_REMOVE_OUTER_DEFAULT,
    MEDICAL_OUTER_LAYERS,
    MEDICAL_Z_SPACING,
    MEDICAL_MIN_REGION_POINTS,
    MEDICAL_SCALE, MEDICAL_ROT_X, MEDICAL_ROT_Y, MEDICAL_ROT_Z,
    MEDICAL_OFFSET_X, MEDICAL_OFFSET_Y, MEDICAL_OFFSET_Z,
    MEDICAL_DEBOUNCE_MS,
    DEFAULT_SERIAL_TIMEOUT,
    TOUCH_ENABLED_DEFAULT, TOUCH_USE_MOUSE_SIM, TOUCH_PROTECTION_DEFAULT,
    TOUCH_THETA_OFFSET,
    TOUCH_SYNC_SCALE_DEFAULT,
    TOUCH_SYNC_ROT_X_DEFAULT, TOUCH_SYNC_ROT_Y_DEFAULT, TOUCH_SYNC_ROT_Z_DEFAULT,
    TOUCH_SYNC_OFF_X_DEFAULT, TOUCH_SYNC_OFF_Y_DEFAULT, TOUCH_SYNC_OFF_Z_DEFAULT,
)
from core.color_utils import flip_z
from core.network import SerialSender, HAS_SERIAL
from engine.touch_mixin import TouchMixin

__all__ = ['MedicalMode']


class MedicalMode(TouchMixin):
    """医学图像模式 — 读取 CT/MRI 图像系列并转为体素点云."""

    # ── 触控 key 映射 (TouchMixin 类属性) ──
    _TOUCH_MODE      = 'medical'
    _TOUCH_ROT_KEYS  = ('med_rot_x', 'med_rot_y', 'med_rot_z')
    _TOUCH_OFF_KEYS  = ('med_off_x', 'med_off_y', 'med_off_z')
    _TOUCH_SCALE_KEY = 'med_scale'

    def __init__(self, app):
        self.app = app
        self._sld = app._sld
        self._voxelizer = None       # MedicalVoxelizer (懒加载)
        self._base_points = None     # (N,4) uint8 未变换体素点云 (分割结果)
        self._full_points = None     # (N,4) uint8 变换后点云 (scale+rot+offset)
        self._num_parts = 0          # 分割部位数
        self._busy = False
        self._transform_timer = None # 变换防抖定时器
        self._zspacing_timer = None  # Z 间距变化防抖定时器
        self._threshold_timer = None # 丢弃阈值变化防抖定时器

        # ── 自动发送 (滑条/区域变化后自动经串口发送一次) ──
        self.auto_send_var = None     # BooleanVar (build_panel 时创建)
        self._auto_send_busy = False  # 防止自动发送重叠

        # ── 区域显示选择 (连通域复选框矩阵) ──
        self._all_points = None      # (N,4) 全部区域点云 (未变换, 丢弃阈值前)
        self._all_part_ids = None    # (N,) 全部区域点云对应部位 id
        self._point_part_ids = None  # (N,) int32 每点所属部位 id (与 _base_points 行对齐)
        self._region_ids = []        # 点云中实际存在的部位 id (按点数降序, 区域1=最多)
        self._region_vars = []       # 每个部位的显示 BooleanVar (True=显示)
        self._region_grid = None     # 区域复选框矩阵容器 (build_panel 时创建)
        self._select_all_var = None  # 全选复选框 var
        self._invert_var = None      # 反选复选框 var

        # ── 触控控制状态 (通用部分由 TouchMixin 提供) ──
        self._init_touch_state()

    @property
    def voxelizer(self):
        if self._voxelizer is None:
            from engine.medical_voxelizer import MedicalVoxelizer
            self._voxelizer = MedicalVoxelizer()
        return self._voxelizer

    # ═══════════════════════════════════════════════════════════════════
    # Panel Builder
    # ═══════════════════════════════════════════════════════════════════

    def build_panel(self, parent):
        p = parent

        # ── 导入 ──
        af = ttk.LabelFrame(p, text="导入医学图像", padding=6)
        af.pack(fill=tk.X, pady=(4, 2))
        ttk.Label(af, text="图像命名: \"系列名 (序号).png/jpg\"\n"
                  "序号小 → 下层, 序号大 → 上层",
                  font=('', 7), foreground='#666').pack(anchor=tk.W, pady=(0, 2))
        ttk.Button(af, text="📁 导入图像 (多选)", command=self._on_import_files).pack(fill=tk.X, pady=2)
        ttk.Button(af, text="📂 导入整个文件夹", command=self._on_import_dir).pack(fill=tk.X, pady=2)

        self.med_status_var = tk.StringVar(value="请导入 CT/MRI 图像系列")
        ttk.Label(p, textvariable=self.med_status_var, font=('', 8),
                  foreground='#2a7de1').pack(anchor=tk.W, padx=2, pady=(2, 0))

        # ── 分割方法 ──
        mf = ttk.LabelFrame(p, text="分割方法", padding=6)
        mf.pack(fill=tk.X, pady=2)
        self.seg_method_var = tk.StringVar(value=MEDICAL_SEG_METHOD_DEFAULT)
        ttk.Radiobutton(mf, text="多带连通域 (区分部位/器官)",
                        variable=self.seg_method_var, value='region').pack(anchor=tk.W)
        ttk.Radiobutton(mf, text="强度分级 (区分组织密度)",
                        variable=self.seg_method_var, value='intensity').pack(anchor=tk.W)

        # ── 参数 ──
        pf = ttk.LabelFrame(p, text="参数", padding=6)
        pf.pack(fill=tk.X, pady=2)
        self._add_slider(pf, "采样步长", "med_step", *MEDICAL_SAMPLE_STEP)
        self._add_slider(pf, "目标点数", "med_target", 0, MEDICAL_TARGET_MAX, MEDICAL_TARGET_COUNT)
        self._add_slider(pf, "强度带数", "med_nbands", *MEDICAL_N_BANDS)
        self._add_slider(pf, "强度类别", "med_ncls", *MEDICAL_INTENSITY_CLASSES)
        self._add_slider(pf, "最小区域", "med_minsz", 1, 200, MEDICAL_REGION_MIN_SIZE)
        self._add_slider(pf, "Z间距", "med_zspacing", *MEDICAL_Z_SPACING)
        self._sld['med_zspacing'][0].trace_add('write', self._on_zspacing_changed)

        # ── 轮廓提取 ──
        of = ttk.LabelFrame(p, text="轮廓提取 (只留边缘/去外圈)", padding=6)
        of.pack(fill=tk.X, pady=2)
        self.keep_edges_var = tk.BooleanVar(value=MEDICAL_KEEP_EDGES_DEFAULT)
        ttk.Checkbutton(of, text="只保留边缘一圈 (空心, 内部不填充)",
                        variable=self.keep_edges_var).pack(anchor=tk.W)
        self._add_slider(of, "边缘宽度", "med_edgew", *MEDICAL_EDGE_WIDTH)
        self.remove_outer_var = tk.BooleanVar(value=MEDICAL_REMOVE_OUTER_DEFAULT)
        ttk.Checkbutton(of, text="去除最外圈 (删掉皮肤/体壁整个部位)",
                        variable=self.remove_outer_var).pack(anchor=tk.W)
        self._add_slider(of, "外圈层数", "med_outerlayers", *MEDICAL_OUTER_LAYERS)

        # ── 区域显示选择 (连通域复选框矩阵) ──
        rf = ttk.LabelFrame(p, text="区域显示选择 (连通域)", padding=6)
        rf.pack(fill=tk.X, pady=2)
        self._add_slider(rf, "丢弃阈值", "med_minpoints", *MEDICAL_MIN_REGION_POINTS)
        self._sld['med_minpoints'][0].trace_add('write', self._on_threshold_changed)
        ttk.Label(rf, text="点数 < 阈值的区域直接丢弃, 不出现在下方列表",
                  font=('', 7), foreground='#666').pack(anchor=tk.W, padx=5)
        self._select_all_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(rf, text="☑ 选择全部", variable=self._select_all_var,
                        command=self._on_select_all).pack(anchor=tk.W)
        self._invert_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(rf, text="🔄 反选", variable=self._invert_var,
                        command=self._on_invert_selection).pack(anchor=tk.W)
        self._region_grid = ttk.Frame(rf)
        self._region_grid.pack(fill=tk.X, pady=(4, 0))
        ttk.Label(self._region_grid, text="导入并分割后显示区域列表",
                  font=('', 8), foreground='#888').pack(anchor=tk.W)

        # ── 变换参数 (缩放/旋转/平移, 与 3D 模型模式一致) ──
        xf = ttk.LabelFrame(p, text="变换参数 (缩放/旋转/平移)", padding=6)
        xf.pack(fill=tk.X, pady=2)
        self._add_slider_with_sync(xf, "缩放", "med_scale", *MEDICAL_SCALE, TOUCH_SYNC_SCALE_DEFAULT)
        self._add_slider_with_sync(xf, "Roll", "med_rot_x", *MEDICAL_ROT_X, TOUCH_SYNC_ROT_X_DEFAULT)
        self._add_slider_with_sync(xf, "Pitch", "med_rot_y", *MEDICAL_ROT_Y, TOUCH_SYNC_ROT_Y_DEFAULT)
        self._add_slider_with_sync(xf, "Yaw", "med_rot_z", *MEDICAL_ROT_Z, TOUCH_SYNC_ROT_Z_DEFAULT)
        self._add_slider_with_sync(xf, "平移X", "med_off_x", *MEDICAL_OFFSET_X, TOUCH_SYNC_OFF_X_DEFAULT)
        self._add_slider_with_sync(xf, "平移Y", "med_off_y", *MEDICAL_OFFSET_Y, TOUCH_SYNC_OFF_Y_DEFAULT)
        self._add_slider_with_sync(xf, "平移Z", "med_off_z", *MEDICAL_OFFSET_Z, TOUCH_SYNC_OFF_Z_DEFAULT)
        ttk.Button(xf, text="恢复默认变换", command=self._reset_transforms).pack(fill=tk.X, pady=(4, 0))

        # ── 触控屏控制 (ETM-P64 Arcball) ──
        tcf = ttk.LabelFrame(p, text="触控屏控制 (ETM-P64)", padding=6)
        tcf.pack(fill=tk.X, pady=2)
        self._touch_var = tk.BooleanVar(value=TOUCH_ENABLED_DEFAULT)
        ttk.Checkbutton(tcf, text="🖐 启用触控屏旋转/平移/缩放",
                        variable=self._touch_var,
                        command=self._on_touch_toggle).pack(anchor=tk.W)
        self._protection_var = tk.BooleanVar(value=TOUCH_PROTECTION_DEFAULT)
        ttk.Checkbutton(tcf, text="🛡 触控保护 按键盘任意键退出",
                        variable=self._protection_var,
                        command=self._on_protection_toggle).pack(anchor=tk.W)
        self._add_slider(tcf, "Theta off", "med_theta_off", *TOUCH_THETA_OFFSET)
        self._theta_offset_var = self._sld.get('med_theta_off', (None,))[0]
        if self._theta_offset_var:
            self._theta_offset_var.trace_add('write', self._on_theta_offset_changed)
        ttk.Label(tcf, text="  触控点方位角偏移: 0°=右侧, 90°=前方, 180°=左侧",
                  font=('', 7), foreground='#666').pack(anchor=tk.W, padx=5)
        ttk.Label(tcf, text="单指拖动=旋转  双指捏合=缩放  双指滑动=平移  |  "
                  "每个滑条右侧 ☑ = 触控是否同步该参数",
                  font=('', 7), foreground='#666').pack(anchor=tk.W, padx=5)
        if TOUCH_USE_MOUSE_SIM:
            ttk.Label(tcf, text="(鼠标模拟模式: 左键拖动=旋转, 滚轮=缩放)",
                      font=('', 7), foreground='#888').pack(anchor=tk.W, padx=5)

        # ── 发送选项 ──
        sf = ttk.LabelFrame(p, text="发送选项", padding=6)
        sf.pack(fill=tk.X, pady=2)
        self.flip_z_var = tk.BooleanVar(value=MEDICAL_FLIP_Z_DEFAULT)
        ttk.Checkbutton(sf, text="Z轴翻转 (上下颠倒)", variable=self.flip_z_var).pack(anchor=tk.W)
        self.auto_send_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(sf, text="🔄 自动发送 (滑条/区域变化后经串口发送一次)",
                        variable=self.auto_send_var).pack(anchor=tk.W)
        ttk.Label(sf, text="  拖动缩放/旋转/平移、Z间距、丢弃阈值或勾选区域后自动推送到显示设备",
                  font=('', 7), foreground='#666').pack(anchor=tk.W, padx=5)

        ttk.Button(p, text="🔄 重新分割 (分割参数变化后)",
                   command=self._on_resegment).pack(fill=tk.X, pady=(6, 2))

    # ═══════════════════════════════════════════════════════════════════
    # Slider Helpers
    # ═══════════════════════════════════════════════════════════════════

    def _add_slider(self, parent, label, key, mn, mx, default):
        f = ttk.Frame(parent); f.pack(fill=tk.X, padx=5, pady=1)
        ttk.Label(f, text=f"{label}:", width=10).pack(side=tk.LEFT)
        var = tk.DoubleVar(value=default)
        ttk.Scale(f, from_=mn, to=mx, variable=var, orient=tk.HORIZONTAL).pack(
            side=tk.LEFT, fill=tk.X, expand=True)
        ent = ttk.Entry(f, textvariable=var, width=6); ent.pack(side=tk.RIGHT)
        self._sld[key] = (var, ent)

    # ═══════════════════════════════════════════════════════════════════
    # Transform
    # ═══════════════════════════════════════════════════════════════════

    @staticmethod
    def _apply_transform(pts, scale=1.0, rot_x=0.0, rot_y=0.0, rot_z=0.0,
                         off_x=0.0, off_y=0.0, off_z=0.0):
        """对点云应用缩放+旋转+平移 (绕中心 32, XYZ 顺序: Roll→Pitch→Yaw)."""
        if pts is None or len(pts) == 0:
            return pts
        pts_f = pts.astype(np.float64).copy()
        c = 32.0
        pts_f[:, :3] -= c
        if abs(scale - 1.0) > 1e-6:
            pts_f[:, :3] *= scale
        rx, ry, rz = np.radians(rot_x), np.radians(rot_y), np.radians(rot_z)
        if abs(rx) > 1e-6:
            cs, sn = np.cos(rx), np.sin(rx)
            y, z = pts_f[:, 1].copy(), pts_f[:, 2].copy()
            pts_f[:, 1] = y * cs - z * sn
            pts_f[:, 2] = y * sn + z * cs
        if abs(ry) > 1e-6:
            cs, sn = np.cos(ry), np.sin(ry)
            x, z = pts_f[:, 0].copy(), pts_f[:, 2].copy()
            pts_f[:, 0] = x * cs + z * sn
            pts_f[:, 2] = -x * sn + z * cs
        if abs(rz) > 1e-6:
            cs, sn = np.cos(rz), np.sin(rz)
            x, y = pts_f[:, 0].copy(), pts_f[:, 1].copy()
            pts_f[:, 0] = x * cs - y * sn
            pts_f[:, 1] = x * sn + y * cs
        pts_f[:, 0] += c + off_x
        pts_f[:, 1] += c + off_y
        pts_f[:, 2] += c + off_z
        pts_f[:, 0] = np.clip(pts_f[:, 0], 0, 63)
        pts_f[:, 1] = np.clip(pts_f[:, 1], 0, 63)
        pts_f[:, 2] = np.clip(pts_f[:, 2], 0, 63)
        return pts_f.astype(np.uint8)

    def _transform_vals(self):
        return dict(
            scale=self._get_sld('med_scale'),
            rot_x=self._get_sld('med_rot_x'),
            rot_y=self._get_sld('med_rot_y'),
            rot_z=self._get_sld('med_rot_z'),
            off_x=self._get_sld('med_off_x'),
            off_y=self._get_sld('med_off_y'),
            off_z=self._get_sld('med_off_z'),
        )

    def _on_transform_changed(self, key=None):
        """变换滑条变化 → 防抖后重新应用变换 (纯 numpy, 无需重分割)."""
        if self.app._current_mode != 'medical':
            return
        if self._base_points is None:
            return
        if self._transform_timer:
            self.app.root.after_cancel(self._transform_timer)
        self._transform_timer = self.app.root.after(MEDICAL_DEBOUNCE_MS, self._recompute_points)

    def _recompute_points(self):
        if self._base_points is None or len(self._base_points) == 0:
            return
        base = self._visible_base()
        if base is None or len(base) == 0:
            self._full_points = np.zeros((0, 4), dtype=np.uint8)
            self.app._update_preview_for_mode()
            self.app.voxel_count_var.set(f"体素: 0 | 部位: {self._num_parts}")
            return
        tv = self._transform_vals()
        pts = self._apply_transform(base, **tv)
        self._full_points = pts
        self.app._update_preview_for_mode()
        self.app.voxel_count_var.set(f"体素: {len(pts):,} | 部位: {self._num_parts}")
        self._maybe_auto_send()

    def _reset_transforms(self):
        for key, default in (('med_scale', MEDICAL_SCALE[2]),
                             ('med_rot_x', MEDICAL_ROT_X[2]), ('med_rot_y', MEDICAL_ROT_Y[2]),
                             ('med_rot_z', MEDICAL_ROT_Z[2]), ('med_off_x', MEDICAL_OFFSET_X[2]),
                             ('med_off_y', MEDICAL_OFFSET_Y[2]), ('med_off_z', MEDICAL_OFFSET_Z[2])):
            self._set_sld(key, default)
        self._on_transform_changed()

    # ═══════════════════════════════════════════════════════════════════
    # 区域显示选择 (连通域复选框矩阵)
    # ═══════════════════════════════════════════════════════════════════

    def _build_region_matrix(self):
        """根据当前点云中实际存在的部位重建复选框矩阵 (每行 4 列)."""
        grid = self._region_grid
        if grid is None:
            return
        for w in grid.winfo_children():
            w.destroy()
        self._region_vars = []

        if not self._region_ids:
            ttk.Label(grid, text="导入并分割后显示区域列表",
                      font=('', 8), foreground='#888').pack(anchor=tk.W)
            if self._select_all_var is not None:
                self._select_all_var.set(True)
            return

        from core.color_utils import rgb332_to_rgb888_scalar
        cols = 4
        for i, pid in enumerate(self._region_ids):
            # 用部位颜色给复选框文字着色, 便于对照 3D 预览中的彩色区域
            try:
                r, g, b = rgb332_to_rgb888_scalar(self.voxelizer.part_color(pid))
                fg = f'#{int(r * 255):02x}{int(g * 255):02x}{int(b * 255):02x}'
            except Exception:
                fg = None
            var = tk.BooleanVar(value=True)
            cb = tk.Checkbutton(grid, text=f"区域{i + 1}", variable=var,
                                command=self._on_region_toggle,
                                anchor='w', padx=2)
            if fg:
                cb.configure(fg=fg, selectcolor='#ffffff')
            cb.grid(row=i // cols, column=i % cols, sticky='w', padx=4, pady=1)
            self._region_vars.append(var)
        if self._select_all_var is not None:
            self._select_all_var.set(True)

    def _visible_mask(self):
        """返回 (N,) 布尔掩码: 哪些点属于当前勾选的部位."""
        if self._base_points is None or self._point_part_ids is None:
            return None
        if not self._region_ids:
            return np.zeros(len(self._base_points), dtype=bool)
        visible = {pid for pid, var in zip(self._region_ids, self._region_vars)
                   if var.get()}
        return np.isin(self._point_part_ids, list(visible))

    def _visible_base(self):
        """返回按当前勾选部位过滤后的未变换点云 (无部位勾选时返回 None)."""
        mask = self._visible_mask()
        if mask is None:
            return self._base_points
        if not mask.any():
            return None
        return self._base_points[mask]

    def _on_select_all(self):
        if not self._region_vars:
            return
        val = self._select_all_var.get() if self._select_all_var else True
        for var in self._region_vars:
            var.set(val)
        self._recompute_points()

    def _on_invert_selection(self):
        if not self._region_vars:
            return
        for var in self._region_vars:
            var.set(not var.get())
        # 反选是一键动作, 立即复位自身 (不保持勾选状态)
        if self._invert_var is not None:
            self._invert_var.set(False)
        # 同步"全选"状态
        if self._select_all_var is not None:
            self._select_all_var.set(all(v.get() for v in self._region_vars))
        self._recompute_points()

    def _on_region_toggle(self):
        if not self._region_vars:
            return
        if self._select_all_var is not None:
            self._select_all_var.set(all(v.get() for v in self._region_vars))
        self._recompute_points()

    # ═══════════════════════════════════════════════════════════════════
    # 区域丢弃阈值 / Z 间距
    # ═══════════════════════════════════════════════════════════════════

    def _store_points(self, pts, part_ids):
        """保存完整点云 (全部区域, 丢弃阈值前) 并应用丢弃阈值."""
        self._all_points = pts
        self._all_part_ids = part_ids
        self._apply_threshold()

    def _apply_threshold(self):
        """按丢弃阈值过滤区域, 并按点数降序排序 (区域1 = 点数最多)."""
        if self._all_points is None or self._all_part_ids is None:
            return
        thr = int(self._get_sld('med_minpoints'))
        ids = self._all_part_ids
        uniq, counts = np.unique(ids, return_counts=True)
        # 丢弃点数 < 阈值的区域
        dropped = False
        if thr > 0:
            keep_mask = counts >= thr
            dropped = bool((~keep_mask).any())
            uniq, counts = uniq[keep_mask], counts[keep_mask]
        # 按点数降序排序: 区域1 = 点数最多
        order = np.argsort(-counts, kind='stable')
        self._region_ids = [int(u) for u in uniq[order] if u > 0]
        # 过滤点云, 仅保留存活区域
        if dropped:
            keep_set = set(self._region_ids)
            mask = np.isin(ids, list(keep_set))
            self._base_points = self._all_points[mask]
            self._point_part_ids = ids[mask]
        else:
            self._base_points = self._all_points
            self._point_part_ids = ids
        self._num_parts = len(self._region_ids)
        self._build_region_matrix()
        self._recompute_points()

    def _on_threshold_changed(self, *_):
        if self.app._current_mode != 'medical' or self._all_points is None:
            return
        if self._threshold_timer:
            self.app.root.after_cancel(self._threshold_timer)
        self._threshold_timer = self.app.root.after(100, self._apply_threshold_debounced)

    def _apply_threshold_debounced(self):
        self._threshold_timer = None
        self._apply_threshold()

    def _on_zspacing_changed(self, *_):
        if self.app._current_mode != 'medical' or self._all_points is None:
            return
        if self._zspacing_timer:
            self.app.root.after_cancel(self._zspacing_timer)
        self._zspacing_timer = self.app.root.after(200, self._start_regen)

    def _start_regen(self):
        self._zspacing_timer = None
        if self._busy or self._all_points is None:
            return
        self._busy = True
        threading.Thread(target=self._regen_thread, daemon=True).start()

    def _regen_thread(self):
        """Z 间距变化 → 用缓存标签重新生成点云 (不重新分割)."""
        try:
            v = self.voxelizer
            if not getattr(v, '_labels', None):
                self.app.root.after(0, lambda: setattr(self, '_busy', False))
                return
            zsp = self._get_sld('med_zspacing')
            pts, part_ids = v.to_voxel_points_with_labels(
                sample_step=int(self._get_sld('med_step')),
                target_count=int(self._get_sld('med_target')),
                keep_edges=self.keep_edges_var.get(),
                edge_width=int(self._get_sld('med_edgew')),
                remove_outer=self.remove_outer_var.get(),
                outer_layers=int(self._get_sld('med_outerlayers')),
                z_spacing=zsp,
            )

            def _done():
                self._busy = False
                self._store_points(pts, part_ids)
            self.app.root.after(0, _done)
        except Exception:
            import traceback
            traceback.print_exc()
            self.app.root.after(0, lambda: setattr(self, '_busy', False))

    # ═══════════════════════════════════════════════════════════════════
    # Import
    # ═══════════════════════════════════════════════════════════════════

    def _on_import_files(self):
        if self.app._current_mode != 'medical':
            return
        fps = filedialog.askopenfilenames(title="选择医学图像系列 (CT/MRI)",
                                          filetypes=MEDICAL_EXTENSIONS)
        if not fps:
            return
        self._start_pipeline(list(fps))

    def _on_import_dir(self):
        if self.app._current_mode != 'medical':
            return
        d = filedialog.askdirectory(title="选择包含医学图像系列的文件夹")
        if not d:
            return
        exts = ('.png', '.jpg', '.jpeg', '.bmp', '.tif', '.tiff')
        fps = [os.path.join(d, f) for f in sorted(os.listdir(d))
               if f.lower().endswith(exts)]
        if not fps:
            messagebox.showwarning("无图像", "该文件夹内没有图像文件")
            return
        self._start_pipeline(fps)

    def _start_pipeline(self, fps):
        if self._busy:
            return
        self._busy = True
        self.med_status_var.set(f"正在载入 {len(fps)} 张图像...")
        self.app._set_buttons_state(tk.DISABLED)
        self.app.progress_var.set(0)
        self.app.root.config(cursor="watch")
        threading.Thread(target=self._pipeline_thread, args=(fps,), daemon=True).start()

    def _pipeline_thread(self, fps):
        try:
            v = self.voxelizer
            # 1. 载入
            n = v.load_series(fps, progress_callback=self.app._update_progress)
            # 2. 分割
            method = self.seg_method_var.get()
            v.segment(
                method=method,
                n_classes=int(self._get_sld('med_ncls')),
                n_bands=int(self._get_sld('med_nbands')),
                min_size=int(self._get_sld('med_minsz')),
                progress_callback=self.app._update_progress,
            )
            # 3. 点云 (含轮廓提取: 只留边缘 / 去外圈) + 每点部位 id
            pts, part_ids = v.to_voxel_points_with_labels(
                sample_step=int(self._get_sld('med_step')),
                target_count=int(self._get_sld('med_target')),
                keep_edges=self.keep_edges_var.get(),
                edge_width=int(self._get_sld('med_edgew')),
                remove_outer=self.remove_outer_var.get(),
                outer_layers=int(self._get_sld('med_outerlayers')),
                z_spacing=self._get_sld('med_zspacing'),
            )
            self.app.root.after(0, lambda: self._on_pipeline_done(pts, part_ids, v, method, n))
        except Exception as e:
            import traceback
            traceback.print_exc()
            self.app.root.after(0, lambda e=e: self._on_pipeline_error(e))

    def _on_pipeline_done(self, pts, part_ids, voxelizer, method, n):
        self._busy = False
        self._store_points(pts, part_ids)
        self.app._set_buttons_state(tk.NORMAL)
        self.app.root.config(cursor="")
        self.app.progress_var.set(100)
        method_name = "连通域" if method == 'region' else "强度分级"
        self.med_status_var.set(
            f"完成: {n} 层 · {self._num_parts} 区域 · {len(pts):,} 点 ({method_name})")
        self.app._set_status(f"医学图像 — {len(pts):,} 点, {self._num_parts} 区域")

    def _on_pipeline_error(self, e):
        self._busy = False
        self.app._set_buttons_state(tk.NORMAL)
        self.app.root.config(cursor="")
        self.med_status_var.set(f"错误: {e}")
        messagebox.showerror("医学图像错误", str(e))

    def _on_resegment(self):
        if self.voxelizer._slices:
            self._busy = True
            self.med_status_var.set("正在重新分割...")
            self.app._set_buttons_state(tk.DISABLED)
            threading.Thread(target=self._resegment_thread, daemon=True).start()

    def _resegment_thread(self):
        try:
            v = self.voxelizer
            method = self.seg_method_var.get()
            v.segment(method=method,
                      n_classes=int(self._get_sld('med_ncls')),
                      n_bands=int(self._get_sld('med_nbands')),
                      min_size=int(self._get_sld('med_minsz')),
                      progress_callback=self.app._update_progress)
            pts, part_ids = v.to_voxel_points_with_labels(
                sample_step=int(self._get_sld('med_step')),
                target_count=int(self._get_sld('med_target')),
                keep_edges=self.keep_edges_var.get(),
                edge_width=int(self._get_sld('med_edgew')),
                remove_outer=self.remove_outer_var.get(),
                outer_layers=int(self._get_sld('med_outerlayers')),
                z_spacing=self._get_sld('med_zspacing'))
            self.app.root.after(0, lambda: self._on_pipeline_done(pts, part_ids, v, method, len(v._slices)))
        except Exception as e:
            self.app.root.after(0, lambda e=e: self._on_pipeline_error(e))

    # ═══════════════════════════════════════════════════════════════════
    # Preview / Send
    # ═══════════════════════════════════════════════════════════════════

    def _get_display_points(self):
        pts = getattr(self, '_full_points', None)
        if pts is None or len(pts) == 0:
            return None
        return pts

    def get_send_points(self):
        pts = getattr(self, '_full_points', None)
        if pts is None or len(pts) == 0:
            messagebox.showwarning("无数据", "请先导入医学图像")
            return None
        pts = pts.copy()
        if self.flip_z_var.get():
            pts = flip_z(pts)
        return pts

    # ── 自动发送 ──
    def _maybe_auto_send(self):
        """滑条/区域变化后自动发送一次 (经串口, 后台线程, 失败静默)."""
        if self.auto_send_var is None or not self.auto_send_var.get():
            return
        if self.app._current_mode != 'medical':
            return
        if self._auto_send_busy or not HAS_SERIAL:
            return
        pts = getattr(self, '_full_points', None)
        if pts is None or len(pts) == 0:
            return
        self._auto_send_busy = True
        sender = SerialSender(port=self.app.serial_port_var.get(),
                              baudrate=self.app.serial_baud_var.get(),
                              timeout=DEFAULT_SERIAL_TIMEOUT)
        threading.Thread(target=self._auto_send_thread, args=(sender, pts), daemon=True).start()

    def _auto_send_thread(self, sender, pts):
        try:
            pts2 = pts.copy()
            if self.flip_z_var.get():
                pts2 = flip_z(pts2)
            sender.send(pts2)
            self.app.root.after(0, lambda: self._auto_send_done(True))
        except Exception:
            # 失败静默: 拖动滑条时反复弹窗会阻塞交互
            self.app.root.after(0, lambda: self._auto_send_done(False))
        finally:
            try:
                sender.close()  # 释放串口
            except Exception:
                pass

    def _auto_send_done(self, ok):
        self._auto_send_busy = False
        if ok:
            self.app._set_status("已自动发送 (串口)")

    # ═══════════════════════════════════════════════════════════════════
    # Touch Control (ETM-P64 Arcball)
    # ═══════════════════════════════════════════════════════════════════

    def _apply_touch_to_points(self, state):
        """触控增量应用到点云坐标 (从基线点云 + 触控增量实时变换)."""
        base = self._visible_base()
        if base is None or len(base) == 0:
            return
        try:
            yaw = state.get('yaw_delta', 0)
            pitch = state.get('pitch_delta', 0)
            roll = state.get('roll_delta', 0)
            scale = state.get('scale', 1.0)
            pan_x = state.get('pan_x', 0)
            pan_y = state.get('pan_y', 0)
            pan_z = state.get('pan_z', 0)

            rot_x = self._touch_rot_base.get('med_rot_x', 0) + (roll if self._touch_sync('med_rot_x') else 0)
            rot_y = self._touch_rot_base.get('med_rot_y', 0) + (pitch if self._touch_sync('med_rot_y') else 0)
            rot_z = self._touch_rot_base.get('med_rot_z', 0) + (yaw if self._touch_sync('med_rot_z') else 0)
            s = self._touch_scale_base * (scale if self._touch_sync('med_scale') else 1.0)
            off_x = self._touch_offset_base.get('med_off_x', 0) + (pan_x * 30 if self._touch_sync('med_off_x') else 0)
            off_y = self._touch_offset_base.get('med_off_y', 0) + (pan_y * 30 if self._touch_sync('med_off_y') else 0)
            off_z = self._touch_offset_base.get('med_off_z', 0) + (pan_z * 30 if self._touch_sync('med_off_z') else 0)

            display_pts = self._apply_transform(base, s, rot_x, rot_y, rot_z, off_x, off_y, off_z)
            self._touch_display_pts = display_pts
            self._display_transformed_points(display_pts)
        except Exception:
            pass

    def _after_touch_sync(self, changed, state):
        """手势结束后: 重算点云."""
        if changed:
            self._recompute_points()

    def _display_transformed_points(self, pts):
        """触控实时变换后刷新 matplotlib 预览."""
        ax = getattr(self.app.mpl, 'ax', None)
        if ax is None or pts is None or len(pts) == 0:
            return
        try:
            from core.color_utils import rgb332_array_to_rgb888
            n = min(len(pts), 16000)
            idx = np.random.choice(len(pts), n, replace=False) if len(pts) > n else slice(None)
            p = pts[idx]
            colors = rgb332_array_to_rgb888(p[:, 3])
            ax.clear()
            ax.scatter(p[:, 0], p[:, 1], p[:, 2], c=colors, s=2, marker='s', alpha=0.8)
            ax.set_xlim(0, 64); ax.set_ylim(0, 64); ax.set_zlim(0, 64)
            ax.set_box_aspect((1, 1, 1))
            ax.set_axis_off()
            self._draw_coord_indicators(ax)
            self.app.mpl.draw_idle()
        except Exception:
            pass

    # ═══════════════════════════════════════════════════════════════════
    # Cleanup
    # ═══════════════════════════════════════════════════════════════════

    def cleanup(self):
        self._busy = False
        for attr in ('_transform_timer', '_zspacing_timer', '_threshold_timer'):
            t = getattr(self, attr, None)
            if t:
                try:
                    self.app.root.after_cancel(t)
                except Exception:
                    pass
                setattr(self, attr, None)
        self._close_protection()
        self._disable_touch()
        self._auto_send_busy = False
        self._full_points = None
        self._base_points = None
        self._all_points = None
        self._all_part_ids = None
        self._point_part_ids = None
        self._region_ids = []
        self._voxelizer = None
