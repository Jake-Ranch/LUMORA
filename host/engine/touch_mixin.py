#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
engine/touch_mixin.py — 触控屏控制通用混入 (TouchMixin)
=========================================================
把 3 个模式 (3D模型 / 多模型 / 医学图像) 复制的触控接入代码统一到此处。
核心引擎 engine/touch_controller.py 的 TouchController 本身不变，
本类只负责「模式层接入」: 控制器生命周期、状态管理、滑条同步、全屏保护窗口。

使用方式:
    from engine.touch_mixin import TouchMixin

    class ModelMode(TouchMixin):
        # 1. 覆盖类属性 (滑条 key 映射)
        _TOUCH_MODE      = 'model'
        _TOUCH_ROT_KEYS  = ('rot_x', 'rot_y', 'rot_z')
        _TOUCH_OFF_KEYS  = ('off_x', 'off_y', 'off_z')
        _TOUCH_SCALE_KEY = 'scale'
        _TOUCH_ZSP_KEY   = 'z_spacing'          # 无 z 间距则保持 None
        _TOUCH_ZSP_RANGE = MODEL_Z_SPACING[:2]  # 同上

        # 2. __init__ 中调用 self._init_touch_state()
        # 3. 实现钩子: _apply_touch_to_points / _after_touch_sync / _on_touch_slider_change

依赖的实例属性 (由模式提供): self.app, self._sld
"""

import threading
import numpy as np
import tkinter as tk
from tkinter import ttk, messagebox

from voxel_slicer_config import (
    TOUCH_USE_MOUSE_SIM,
    TOUCH_YAW_SENSITIVITY, TOUCH_PITCH_SENSITIVITY, TOUCH_ROLL_SENSITIVITY,
    TOUCH_TRANSLATE_SENS, TOUCH_PINCH_SENSITIVITY, TOUCH_Z_SPACING_SENSITIVITY,
    TOUCH_SCALE_MIN, TOUCH_SCALE_MAX,
    TOUCH_THETA_OFFSET,
)

__all__ = ['TouchMixin']


class TouchMixin:
    """触控屏 Arcball 控制的通用接入逻辑 (mixin).

    子类覆盖以下类属性配置滑条 key 映射:
      _TOUCH_MODE       模式名 (用于 _current_mode 判断)
      _TOUCH_ROT_KEYS   旋转滑条 key 三元组 (Roll, Pitch, Yaw 顺序)
      _TOUCH_OFF_KEYS   平移滑条 key 三元组 (X, Y, Z 顺序)
      _TOUCH_SCALE_KEY  缩放滑条 key
      _TOUCH_SCALE_RANGE 缩放 clamp 范围 (min, max)
      _TOUCH_ZSP_KEY    Z 间距滑条 key (无则 None)
      _TOUCH_ZSP_RANGE  Z 间距 clamp 范围 (无则 None)

    子类必须实现钩子:
      _apply_touch_to_points(state)   模式特定的点云实时变换
      _after_touch_sync(changed, state) 手势结束后的动作
      _on_touch_slider_change(key)    滑条拖动回调 (默认委托 _on_transform_changed)
    """

    # ── 子类覆盖的类属性 ──
    _TOUCH_MODE       = 'model'
    _TOUCH_ROT_KEYS   = ('rot_x', 'rot_y', 'rot_z')
    _TOUCH_OFF_KEYS   = ('off_x', 'off_y', 'off_z')
    _TOUCH_SCALE_KEY  = 'scale'
    _TOUCH_SCALE_RANGE = (TOUCH_SCALE_MIN, TOUCH_SCALE_MAX)
    _TOUCH_ZSP_KEY    = None
    _TOUCH_ZSP_RANGE  = None

    # ═══════════════════════════════════════════════════════════════════
    # 状态初始化 (在子类 __init__ 中调用)
    # ═══════════════════════════════════════════════════════════════════

    def _init_touch_state(self):
        """初始化触控相关的所有实例状态."""
        self._touch_ctrl = None       # TouchController 实例 (懒加载)
        self._touch_enabled = False   # 触控复选框状态
        self._touch_var = None        # BooleanVar for checkbox
        self._touch_rot_base = {k: 0 for k in self._TOUCH_ROT_KEYS}
        self._touch_scale_base = 1.0
        self._touch_offset_base = {k: 0 for k in self._TOUCH_OFF_KEYS}
        if self._TOUCH_ZSP_KEY:
            self._touch_z_spacing_base = 1.0
        self._last_touch_state = None   # 上一次回调状态, 用于检测手指抬起
        self._touch_display_pts = None  # 触控实时变换后的点云 (保护窗口用)
        self._touch_sync_vars = {}      # {key: BooleanVar} 每个滑条独立控制触控同步
        self._theta_offset_var = None   # DoubleVar, 在 build_panel 中创建

        # ── 触控保护全屏窗口 ──
        self._protection_win = None
        self._protection_canvas = None
        self._protection_ax = None
        self._protection_fig = None
        self._protection_var = None

    # ═══════════════════════════════════════════════════════════════════
    # TouchController 懒加载
    # ═══════════════════════════════════════════════════════════════════

    @property
    def touch_ctrl(self):
        """懒加载 TouchController (使用 config 中的灵敏度参数)."""
        if self._touch_ctrl is None:
            from engine.touch_controller import TouchController
            canvas = getattr(self.app, '_mpl_widget', None)
            theta_off = (self._theta_offset_var.get()
                         if self._theta_offset_var else TOUCH_THETA_OFFSET[2])
            kwargs = dict(
                on_update=self._on_touch_update,
                use_mouse=TOUCH_USE_MOUSE_SIM,
                canvas_widget=canvas,
                yaw_sensitivity=TOUCH_YAW_SENSITIVITY,
                pitch_sensitivity=TOUCH_PITCH_SENSITIVITY,
                roll_sensitivity=TOUCH_ROLL_SENSITIVITY,
                translate_sensitivity=TOUCH_TRANSLATE_SENS,
                pinch_sensitivity=TOUCH_PINCH_SENSITIVITY,
                theta_offset_deg=theta_off,
            )
            if self._TOUCH_ZSP_KEY:
                kwargs['z_spacing_sensitivity'] = TOUCH_Z_SPACING_SENSITIVITY
            self._touch_ctrl = TouchController(**kwargs)
        return self._touch_ctrl

    # ═══════════════════════════════════════════════════════════════════
    # 触控生命周期
    # ═══════════════════════════════════════════════════════════════════

    def _on_theta_offset_changed(self, *_):
        """触控点角度偏移滑块变化时, 实时更新 TouchController."""
        if self._touch_ctrl is not None:
            val = self._theta_offset_var.get() if self._theta_offset_var else TOUCH_THETA_OFFSET[2]
            self._touch_ctrl.theta_offset_deg = val

    def _on_touch_toggle(self):
        """触控复选框切换: 启用/禁用触控屏控制."""
        if self._touch_var.get():
            self._enable_touch()
        else:
            self._disable_touch()

    def _enable_touch(self):
        """启动触控控制器, 记录当前 slider 值作为手势起始基准."""
        if self._touch_enabled:
            return
        try:
            for k in self._TOUCH_ROT_KEYS:
                self._touch_rot_base[k] = self._get_sld(k)
            for k in self._TOUCH_OFF_KEYS:
                self._touch_offset_base[k] = self._get_sld(k)
            self._touch_scale_base = self._get_sld(self._TOUCH_SCALE_KEY)
            if self._TOUCH_ZSP_KEY:
                self._touch_z_spacing_base = self._get_sld(self._TOUCH_ZSP_KEY)

            self.touch_ctrl.reset()
            self.touch_ctrl.start()
            self._touch_enabled = True
            self.app._set_status("触控屏控制已启用 — 单指旋转/双指缩放平移")
        except Exception as e:
            messagebox.showerror("触控错误", f"无法启动触控控制器:\n{e}")
            self._touch_var.set(False)
            self._touch_enabled = False

    def _disable_touch(self):
        """停止触控控制器."""
        self._touch_enabled = False
        if self._touch_ctrl:
            self._touch_ctrl.stop()
        self._last_touch_state = None
        self.app._set_status("触控屏控制已禁用")

    # ═══════════════════════════════════════════════════════════════════
    # 触控回调 (线程安全: 抛回主线程)
    # ═══════════════════════════════════════════════════════════════════

    def _on_touch_update(self, state):
        """触控状态变化回调 (由 TouchController 调用, 可能来自后台线程)."""
        if not self._touch_enabled or self.app._current_mode != self._TOUCH_MODE:
            return
        root = getattr(self.app, 'root', None)
        if root is None:
            return
        # 复制 state 避免跨线程竞态 (state 中的值可能被 TouchController 覆盖)
        state_copy = state.copy() if state else {}
        root.after(0, lambda: self._on_touch_update_main(state_copy))

    def _on_touch_update_main(self, state):
        """主线程上的触控处理 (由 root.after 调度)."""
        if not self._touch_enabled or self.app._current_mode != self._TOUCH_MODE:
            return

        gesture = state.get('gesture_type', 'none')
        was_active = (self._last_touch_state is not None and
                      self._last_touch_state.get('touch_active'))

        # ── 即时变换点云数据 (触控进行中) ──
        if gesture != 'none':
            self._apply_touch_to_points(state)

        # ── 手势结束 → 同步到 slider → 触发重体素化 ──
        if was_active and not state.get('touch_active'):
            self._sync_touch_to_sliders(state)
            self._last_touch_state = None
            return

        self._last_touch_state = state.copy() if state else None

    # ═══════════════════════════════════════════════════════════════════
    # 滑条辅助
    # ═══════════════════════════════════════════════════════════════════

    def _touch_sync(self, key):
        """检查某个 slider key 的触控同步是否开启."""
        v = self._touch_sync_vars.get(key)
        return v.get() if v else True

    def _get_sld(self, key):
        v = self._sld.get(key)
        return v[0].get() if v else 0

    def _set_sld(self, key, value):
        """设置 slider 值 (线程安全, 通过 root.after)."""
        entry = self._sld.get(key)
        if entry:
            var, _ = entry
            if threading.current_thread() is not threading.main_thread():
                self.app.root.after(0, lambda: var.set(value))
            else:
                var.set(value)

    def _add_slider_with_sync(self, parent, label, key, mn, mx, default, sync_default=True):
        """添加带触控同步复选框的参数行.

        布局: [label] [====slider====] [entry] [☑]
        """
        f = ttk.Frame(parent); f.pack(fill=tk.X, padx=5, pady=1)
        ttk.Label(f, text=f"{label}:", width=10).pack(side=tk.LEFT)
        var = tk.DoubleVar(value=default)
        ttk.Scale(f, from_=mn, to=mx, variable=var, orient=tk.HORIZONTAL,
                  command=lambda v, k=key: self._on_touch_slider_change(k)).pack(
                      side=tk.LEFT, fill=tk.X, expand=True)
        ent = ttk.Entry(f, textvariable=var, width=6); ent.pack(side=tk.RIGHT)
        sync_var = tk.BooleanVar(value=sync_default)
        ttk.Checkbutton(f, variable=sync_var, width=3).pack(side=tk.RIGHT, padx=(2, 0))
        self._sld[key] = (var, ent)
        self._touch_sync_vars[key] = sync_var

    # ═══════════════════════════════════════════════════════════════════
    # 手势结束同步
    # ═══════════════════════════════════════════════════════════════════

    def _sync_touch_to_sliders(self, state):
        """手势结束后将触控累积值同步到 slider, 触发 debounce 重体素化.

        每个滑条右侧的 ☑ 独立控制该参数是否被触控修改.
        同步完成后调用钩子 _after_touch_sync(changed, state) 让各模式自行收尾.
        """
        yaw   = state.get('yaw_delta', 0)
        pitch = state.get('pitch_delta', 0)
        roll  = state.get('roll_delta', 0)
        scale = state.get('scale', 1.0)
        pan_x = state.get('pan_x', 0)
        pan_y = state.get('pan_y', 0)
        pan_z = state.get('pan_z', 0)
        z_spacing = state.get('z_spacing', 1.0)

        changed = False

        # ── 旋转 (rot_x=Roll, rot_y=Pitch, rot_z=Yaw) — 各轴独立 ──
        rk0, rk1, rk2 = self._TOUCH_ROT_KEYS
        base_rot = self._touch_rot_base
        if self._touch_sync(rk0):
            self._set_sld(rk0, base_rot.get(rk0, 0) + roll); changed = True
        if self._touch_sync(rk1):
            self._set_sld(rk1, base_rot.get(rk1, 0) + pitch); changed = True
        if self._touch_sync(rk2):
            self._set_sld(rk2, base_rot.get(rk2, 0) + yaw); changed = True

        # ── 缩放 ──
        sk = self._TOUCH_SCALE_KEY
        if self._touch_sync(sk):
            lo, hi = self._TOUCH_SCALE_RANGE
            ns = max(lo, min(hi, self._touch_scale_base * scale))
            self._set_sld(sk, ns); changed = True

        # ── Z 间距 (三指上下拉, 仅部分模式有) ──
        if self._TOUCH_ZSP_KEY:
            zk = self._TOUCH_ZSP_KEY
            if self._touch_sync(zk):
                lo, hi = self._TOUCH_ZSP_RANGE
                ns = max(lo, min(hi, self._touch_z_spacing_base * z_spacing))
                print(f"[TouchMixin] 同步 Z 间距: 手势倍率={z_spacing:.3f}, "
                      f"base={self._touch_z_spacing_base:.3f} -> 新值={ns:.3f} "
                      f"(滑条 key={zk})")
                self._set_sld(zk, ns); changed = True

        # ── 平移 — 各轴独立 ──
        ok0, ok1, ok2 = self._TOUCH_OFF_KEYS
        base_off = self._touch_offset_base
        if self._touch_sync(ok0):
            self._set_sld(ok0, base_off.get(ok0, 0) + pan_x * 30); changed = True
        if self._touch_sync(ok1):
            self._set_sld(ok1, base_off.get(ok1, 0) + pan_y * 30); changed = True
        if self._touch_sync(ok2):
            self._set_sld(ok2, base_off.get(ok2, 0) + pan_z * 30); changed = True

        # 更新基准为当前值 (为下次手势做准备)
        for k in self._TOUCH_ROT_KEYS:
            self._touch_rot_base[k] = self._get_sld(k)
        for k in self._TOUCH_OFF_KEYS:
            self._touch_offset_base[k] = self._get_sld(k)
        self._touch_scale_base = self._get_sld(sk)
        if self._TOUCH_ZSP_KEY:
            self._touch_z_spacing_base = self._get_sld(self._TOUCH_ZSP_KEY)

        # 重置触控累积状态
        self.touch_ctrl.reset()
        self._touch_display_pts = None

        self._after_touch_sync(changed, state)

    # ═══════════════════════════════════════════════════════════════════
    # 全屏保护窗口
    # ═══════════════════════════════════════════════════════════════════

    def _on_protection_toggle(self):
        """触控保护复选框切换."""
        if self._protection_var.get() and self._protection_win is None:
            self._open_protection()
        elif not self._protection_var.get() and self._protection_win is not None:
            self._close_protection()

    def _open_protection(self):
        """打开全屏保护窗口, 显示放大版点云预览."""
        if self._protection_win is not None:
            return
        try:
            import matplotlib
            matplotlib.use('TkAgg')
            from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
            from matplotlib.figure import Figure
        except ImportError:
            self._protection_var.set(False)
            return

        win = tk.Toplevel(self.app.root)
        win.title("触控保护 — 按任意键退出")
        win.attributes('-fullscreen', True)
        win.configure(bg='#0d0d1a')

        hint = tk.Label(win, text="触控保护模式 — 单指旋转 / 双指缩放平移 — 按任意键或关闭窗口退出",
                        font=('', 14), fg='#888', bg='#0d0d1a')
        hint.pack(pady=(10, 0))

        fig = Figure(figsize=(12, 10), facecolor='#0d0d1a')
        ax = fig.add_subplot(111, projection='3d')
        ax.set_facecolor('#0d0d1a')
        fig.subplots_adjust(left=0.02, right=0.98, top=0.95, bottom=0.05)
        ax.set_axis_off()
        for p in [ax.xaxis.pane, ax.yaxis.pane, ax.zaxis.pane]:
            p.fill = False
            p.set_edgecolor('#0d0d1a')
        ax.set_xlim(0, 64); ax.set_ylim(0, 64); ax.set_zlim(0, 64)
        ax.set_box_aspect((1, 1, 1))
        ax.view_init(elev=25, azim=-55)

        canvas = FigureCanvasTkAgg(fig, master=win)
        canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)
        canvas.draw()

        # 定期重置视角, 锁定坐标系不随鼠标移动
        def _lock_view():
            if self._protection_win is not None and self._protection_ax is not None:
                try:
                    self._protection_ax.view_init(elev=25, azim=-55)
                except Exception:
                    pass
            self.app.root.after(200, _lock_view)
        _lock_view()

        self._protection_win = win
        self._protection_fig = fig
        self._protection_ax = ax
        self._protection_canvas = canvas

        win.bind('<Key>', lambda e: self._close_protection())
        win.bind('<Escape>', lambda e: self._close_protection())
        win.protocol('WM_DELETE_WINDOW', lambda: None)
        win.focus_force()

        hint.configure(text='触控保护模式 — 单指旋转 / 双指缩放平移\n按任意键退出 (鼠标无法退出)')

        self._refresh_protection()

    def _refresh_protection(self):
        """定时刷新保护窗口的点云预览 (简单版, 无 flip_z 补偿)."""
        if self._protection_win is None:
            return
        try:
            pts = self._touch_display_pts if self._touch_display_pts is not None else self._full_points
            ax = self._protection_ax
            if pts is not None and len(pts) > 0 and ax is not None:
                from core.color_utils import rgb332_array_to_rgb888
                n = min(len(pts), 12000)
                idx = np.random.choice(len(pts), n, replace=False) if len(pts) > n else slice(None)
                p = pts[idx]
                colors = rgb332_array_to_rgb888(p[:, 3])
                ax.clear()
                ax.scatter(p[:, 0], p[:, 1], p[:, 2], c=colors, s=6, marker='s', alpha=0.9)
                ax.set_xlim(0, 64); ax.set_ylim(0, 64); ax.set_zlim(0, 64)
                ax.set_box_aspect((1, 1, 1))
                self._draw_coord_indicators(ax)
                ax.set_axis_off()
                self._protection_canvas.draw_idle()
        except Exception:
            pass
        self.app.root.after(33, self._refresh_protection)

    def _close_protection(self, *_):
        """关闭保护窗口."""
        win = self._protection_win
        self._protection_win = None
        self._protection_fig = None
        self._protection_ax = None
        self._protection_canvas = None
        if win is not None:
            try:
                win.destroy()
            except Exception:
                pass
        if self._protection_var and self._protection_var.get():
            self._protection_var.set(False)

    # ═══════════════════════════════════════════════════════════════════
    # 简单版坐标指示器 (多模型/医学图像使用; 3D模型覆盖为复杂版)
    # ═══════════════════════════════════════════════════════════════════

    def _draw_coord_indicators(self, ax):
        """绘制世界参考坐标系 + 触控方位指示器 (固定中心 32)."""
        cx, cy, cz = 32.0, 32.0, 32.0
        arrow_len = 18.0
        ring_radius = 22.0
        ax.quiver(cx, cy, cz, arrow_len + 2, 0, 0, color='#555555', linewidth=1,
                  arrow_length_ratio=0.15, linestyle=':')
        ax.quiver(cx, cy, cz, 0, arrow_len + 2, 0, color='#555555', linewidth=1,
                  arrow_length_ratio=0.15, linestyle=':')
        ax.quiver(cx, cy, cz, 0, 0, arrow_len + 2, color='#555555', linewidth=1,
                  arrow_length_ratio=0.15, linestyle=':')
        ring_theta_vals = np.linspace(0, 2 * np.pi, 120)
        ax.plot(cx + ring_radius * np.cos(ring_theta_vals),
                cy + ring_radius * np.sin(ring_theta_vals),
                np.full_like(ring_theta_vals, cz), color='#444444', linewidth=1,
                linestyle=':', alpha=0.5)

    # ═══════════════════════════════════════════════════════════════════
    # 钩子 (子类必须实现)
    # ═══════════════════════════════════════════════════════════════════

    def _apply_touch_to_points(self, state):
        """模式特定的点云实时变换 (触控进行中)."""
        raise NotImplementedError

    def _after_touch_sync(self, changed, state):
        """手势结束同步后的动作 (重体素化 / 重算 / 轮播发送)."""
        raise NotImplementedError

    def _on_touch_slider_change(self, key):
        """滑条拖动回调. 默认委托给 _on_transform_changed (multi/medical)."""
        self._on_transform_changed(key)
