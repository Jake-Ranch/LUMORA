#!/usr/bin/env python3
"""
modes/text_mode.py — 3D 文字体素化模式
=======================================
控制面板 + 事件处理:
  - 文字输入 (中英文, 实时预览)
  - 字体大小/颜色/厚度/位置/旋转
  - 滚动控制 (速度/开始/暂停/重置)
  - 循环交织 (wrap-around) 参数
  - TCP/SSH/Serial 流式发送
  - SSH 批量动画预计算+发送
"""

import time
import threading
import numpy as np
import tkinter as tk
from tkinter import ttk, messagebox

from voxel_slicer_config import (
    VOXELS_X,
    TEXT_DEFAULT_STRING, TEXT_FONT_SIZE, TEXT_COLOR_PRESETS, TEXT_DEFAULT_COLOR,
    TEXT_DEPTH, TEXT_Y_OFFSET, TEXT_X_OFFSET, TEXT_Z_OFFSET,
    TEXT_ROTATION_RANGE, TEXT_SCROLL_SPEED, TEXT_SCROLL_TICK_MS,
    TEXT_WRAP_ENABLED_DEFAULT, TEXT_WRAP_Y_DEFAULT,
    TEXT_WRAP_X_OFFSET, TEXT_WRAP_Z_OFFSET,
    TEXT_WRAP_YAW, TEXT_WRAP_ROLL, TEXT_WRAP_PITCH,
    TEXT_SWAP_GB_DEFAULT, TEXT_FLIP_Z_DEFAULT,
    TEXT_ANIM_FRAMES, TEXT_ANIM_FPS,
    TEXT_DEBOUNCE_MS, TEXT_LOG_HEIGHT,
    GUI_STATUS_FONT, GUI_STATUS_BG, GUI_STATUS_FG,
    DEBOUNCE_TEXT_MS,
)
from core.color_utils import rgb888_to_rgb332, flip_z, swap_gb
from core.network import VortexSender, SSHSender, HAS_SSH

__all__ = ['TextMode']


class TextMode:
    """3D 文字体素化模式."""

    def __init__(self, app):
        self.app = app
        self._text_voxelizer = None
        self._scroll_running = False
        self._scroll_offset = 0.0
        self._scroll_paused = False
        self._scroll_job = None
        self._text_debounce_id = None

    @property
    def text_voxelizer(self):
        if self._text_voxelizer is None:
            from engine.text_voxelizer import TextVoxelizer
            self._text_voxelizer = TextVoxelizer()
        return self._text_voxelizer

    # ═══════════════════════════════════════════════════════════════════
    # Panel Builder
    # ═══════════════════════════════════════════════════════════════════

    def build_panel(self, parent):
        p = parent

        # ── 文字输入 ──
        g1 = ttk.LabelFrame(p, text="文字输入", padding=8)
        g1.pack(fill=tk.X, pady=(4, 4))
        ttk.Label(g1, text="输入要显示的文字 (支持中英文, 实时更新):").pack(anchor=tk.W)
        self.text_var = tk.StringVar(value=TEXT_DEFAULT_STRING)
        self.text_entry = ttk.Entry(g1, textvariable=self.text_var, font=('', 12))
        self.text_entry.pack(fill=tk.X, pady=(5, 0))
        self.text_entry.bind('<Return>', lambda e: self._on_text_update())
        self.text_entry.bind('<KeyRelease>', self._on_text_keyrelease)

        # ── 字体大小 ──
        g2 = ttk.LabelFrame(p, text="字体大小", padding=8)
        g2.pack(fill=tk.X, pady=(0, 4))
        sf = ttk.Frame(g2); sf.pack(fill=tk.X)
        ttk.Label(sf, text="S", font=('', 8)).pack(side=tk.LEFT)
        self.size_var = tk.IntVar(value=TEXT_FONT_SIZE[2])
        scale = ttk.Scale(sf, from_=TEXT_FONT_SIZE[0], to=TEXT_FONT_SIZE[1],
                  variable=self.size_var, orient=tk.HORIZONTAL)
        scale.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)
        ttk.Label(sf, text="L", font=('', 8)).pack(side=tk.LEFT)
        self._size_entry, self._size_entry_var, _wrapped = self._make_slider_with_entry(
            sf, self.size_var, TEXT_FONT_SIZE[0], TEXT_FONT_SIZE[1],
            self._on_size_change, var_type='int', entry_width=4)
        self._size_entry.pack(side=tk.LEFT, padx=(2, 0))
        scale.configure(command=_wrapped)

        # ── 颜色 ──
        g3 = ttk.LabelFrame(p, text="颜色", padding=8)
        g3.pack(fill=tk.X, pady=(0, 4))
        cf = ttk.Frame(g3); cf.pack(fill=tk.X)
        self._color_buttons = []
        for i, (name, rgb, hexc) in enumerate(TEXT_COLOR_PRESETS):
            fg = 'black' if sum(rgb) > 380 else 'white'
            btn = tk.Button(cf, text=name, bg=hexc, fg=fg,
                            command=lambda c=rgb: self._on_color_change(c),
                            width=7, relief=tk.RAISED, borderwidth=2, font=('', 7, 'bold'))
            btn.grid(row=i // 4, column=i % 4, padx=2, pady=2)
            self._color_buttons.append((btn, rgb))
        self._update_color_buttons()

        of2 = ttk.Frame(g3); of2.pack(fill=tk.X, pady=(4, 0))
        self.text_swap_gb_var = tk.BooleanVar(value=TEXT_SWAP_GB_DEFAULT)
        ttk.Checkbutton(of2, text="G↔B交换", variable=self.text_swap_gb_var).pack(anchor=tk.W)
        self.text_flip_z_var = tk.BooleanVar(value=TEXT_FLIP_Z_DEFAULT)
        ttk.Checkbutton(of2, text="Z轴翻转", variable=self.text_flip_z_var).pack(anchor=tk.W)

        # ── 厚度与位置 ──
        g4 = ttk.LabelFrame(p, text="厚度与位置", padding=8)
        g4.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(g4, text="文字厚度 (Y轴层数):").pack(anchor=tk.W)
        df = ttk.Frame(g4); df.pack(fill=tk.X, pady=(2, 6))
        self.depth_var = tk.IntVar(value=TEXT_DEPTH[2])
        d_scale = ttk.Scale(df, from_=TEXT_DEPTH[0], to=TEXT_DEPTH[1],
                  variable=self.depth_var, orient=tk.HORIZONTAL)
        d_scale.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self._depth_entry, self._depth_entry_var, d_wrapped = self._make_slider_with_entry(
            df, self.depth_var, TEXT_DEPTH[0], TEXT_DEPTH[1],
            self._on_text_param_change, var_type='int', entry_width=3)
        self._depth_entry.pack(side=tk.LEFT, padx=(6, 0))
        d_scale.configure(command=d_wrapped)

        _pos_specs = [
            ("Y轴起始:", 'ypos_var', *TEXT_Y_OFFSET),
            ("X轴偏移:", 'xpos_var', *TEXT_X_OFFSET),
            ("Z轴偏移:", 'zpos_var', *TEXT_Z_OFFSET),
        ]
        self._pos_entries = {}
        for lbl, vname, fm, to, dv in _pos_specs:
            ttk.Label(g4, text=lbl).pack(anchor=tk.W, pady=(4, 0))
            f = ttk.Frame(g4); f.pack(fill=tk.X, pady=(2, 0))
            setattr(self, vname, tk.IntVar(value=dv))
            pos_scale = ttk.Scale(f, from_=fm, to=to, variable=getattr(self, vname),
                      orient=tk.HORIZONTAL)
            pos_scale.pack(side=tk.LEFT, fill=tk.X, expand=True)
            pos_entry, pos_entry_var, pos_wrapped = self._make_slider_with_entry(
                f, getattr(self, vname), fm, to,
                self._on_text_param_change, var_type='int', entry_width=4)
            pos_entry.pack(side=tk.LEFT, padx=(6, 0))
            pos_scale.configure(command=pos_wrapped)
            self._pos_entries[vname] = pos_entry_var

        # ── 主文字旋转 ──
        g5 = ttk.LabelFrame(p, text="主文字旋转", padding=8)
        g5.pack(fill=tk.X, pady=(0, 4))
        self._main_rot_entries = {}
        for lbl, vn in [("Yaw:", 'main_yaw_var'),
                         ("Roll:", 'main_roll_var'),
                         ("Pitch:", 'main_pitch_var')]:
            mf = ttk.Frame(g5); mf.pack(fill=tk.X, pady=(0, 2))
            ttk.Label(mf, text=lbl).pack(side=tk.LEFT)
            setattr(self, vn, tk.IntVar(value=int(TEXT_ROTATION_RANGE[2])))
            rot_scale = ttk.Scale(mf, from_=TEXT_ROTATION_RANGE[0], to=TEXT_ROTATION_RANGE[1],
                      variable=getattr(self, vn), orient=tk.HORIZONTAL)
            rot_scale.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)
            rot_entry, rot_entry_var, rot_wrapped = self._make_slider_with_entry(
                mf, getattr(self, vn), TEXT_ROTATION_RANGE[0], TEXT_ROTATION_RANGE[1],
                self._on_text_param_change, var_type='int', entry_width=5)
            rot_entry.pack(side=tk.LEFT)
            rot_scale.configure(command=rot_wrapped)
            self._main_rot_entries[vn] = rot_entry_var

        # ── 滚动控制 ──
        g6 = ttk.LabelFrame(p, text="滚动控制", padding=8)
        g6.pack(fill=tk.X, pady=(0, 4))
        bf = ttk.Frame(g6); bf.pack(fill=tk.X)
        self.scroll_btn = ttk.Button(bf, text="开始滚动", command=self._toggle_scroll, width=14)
        self.scroll_btn.pack(side=tk.LEFT)
        ttk.Button(bf, text="重置", command=self._reset_scroll, width=6).pack(side=tk.LEFT, padx=(5, 0))
        ttk.Label(g6, text="滚动速度:").pack(anchor=tk.W, pady=(8, 0))
        sf2 = ttk.Frame(g6); sf2.pack(fill=tk.X)
        ttk.Label(sf2, text="S", font=('', 7)).pack(side=tk.LEFT)
        self.speed_var = tk.DoubleVar(value=TEXT_SCROLL_SPEED[2])
        sp_scale = ttk.Scale(sf2, from_=TEXT_SCROLL_SPEED[0], to=TEXT_SCROLL_SPEED[1],
                  variable=self.speed_var, orient=tk.HORIZONTAL)
        sp_scale.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=5)
        ttk.Label(sf2, text="F", font=('', 7)).pack(side=tk.LEFT)
        self._speed_entry, self._speed_entry_var, sp_wrapped = self._make_slider_with_entry(
            sf2, self.speed_var, TEXT_SCROLL_SPEED[0], TEXT_SCROLL_SPEED[1],
            self._on_speed_change, var_type='float', entry_width=5)
        self._speed_entry.pack(side=tk.LEFT, padx=(2, 0))
        sp_scale.configure(command=sp_wrapped)

        # ── 循环交织 ──
        ttk.Separator(g6, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(8, 4))
        self.wrap_var = tk.BooleanVar(value=TEXT_WRAP_ENABLED_DEFAULT)
        ttk.Checkbutton(g6, text="循环交织 (左侧出屏文字从另一Y层重新进入)",
                        variable=self.wrap_var, command=self._on_wrap_toggle).pack(anchor=tk.W, pady=(0, 4))
        _wrap_specs = [
            ("交织Y位置:", 'wrap_y_var', 0, 63, TEXT_WRAP_Y_DEFAULT, 3),
            ("交织X偏移:", 'wrap_x_var', *TEXT_WRAP_X_OFFSET, 4),
            ("交织Z偏移:", 'wrap_z_var', *TEXT_WRAP_Z_OFFSET, 4),
            ("Yaw:", 'wrap_yaw_var', *TEXT_WRAP_YAW, 5),
            ("Roll:", 'wrap_roll_var', *TEXT_WRAP_ROLL, 5),
            ("Pitch:", 'wrap_pitch_var', *TEXT_WRAP_PITCH, 5),
        ]
        self._wrap_scales = {}
        self._wrap_entries = {}
        for lbl2, vn2, fm2, to2, dv2, ew in _wrap_specs:
            wf = ttk.Frame(g6); wf.pack(fill=tk.X, pady=(2, 0))
            ttk.Label(wf, text=lbl2).pack(side=tk.LEFT)
            setattr(self, vn2, tk.IntVar(value=dv2))
            s = ttk.Scale(wf, from_=fm2, to=to2, variable=getattr(self, vn2),
                          orient=tk.HORIZONTAL)
            s.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)
            self._wrap_scales[vn2] = s
            w_entry, w_entry_var, w_wrapped = self._make_slider_with_entry(
                wf, getattr(self, vn2), fm2, to2,
                self._on_text_param_change, var_type='int', entry_width=ew)
            w_entry.pack(side=tk.LEFT)
            s.configure(command=w_wrapped)
            self._wrap_entries[vn2] = w_entry
        self._update_wrap_widgets()

        # ── SSH 批量动画 ──
        ttk.Separator(g6, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(4, 2))
        ttk.Label(g6, text="SSH 批量动画", font=('', 9, 'bold')).pack(anchor=tk.W, pady=(2, 0))
        abf = ttk.Frame(g6); abf.pack(fill=tk.X, pady=(2, 0))
        ttk.Label(abf, text="帧数:").pack(side=tk.LEFT)
        self.anim_frames_var = tk.IntVar(value=TEXT_ANIM_FRAMES[2])
        af_scale = ttk.Scale(abf, from_=TEXT_ANIM_FRAMES[0], to=TEXT_ANIM_FRAMES[1],
                  variable=self.anim_frames_var, orient=tk.HORIZONTAL)
        af_scale.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=4)
        self._anim_frames_entry, _, af_wrapped = self._make_slider_with_entry(
            abf, self.anim_frames_var, TEXT_ANIM_FRAMES[0], TEXT_ANIM_FRAMES[1],
            lambda v: None, var_type='int', entry_width=4)
        self._anim_frames_entry.pack(side=tk.LEFT)
        af_scale.configure(command=af_wrapped)
        ttk.Label(abf, text="FPS:").pack(side=tk.LEFT, padx=(4, 0))
        self.anim_fps_var = tk.IntVar(value=TEXT_ANIM_FPS[2])
        ttk.Spinbox(abf, from_=TEXT_ANIM_FPS[0], to=TEXT_ANIM_FPS[1],
                    textvariable=self.anim_fps_var, width=4).pack(side=tk.LEFT)
        self.ssh_batch_btn = ttk.Button(g6, text="发送动画到树莓派",
                                        command=self._ssh_send_animation, width=20)
        self.ssh_batch_btn.pack(fill=tk.X, pady=(4, 0))

        self.scroll_info_var = tk.StringVar(value="")
        ttk.Label(g6, textvariable=self.scroll_info_var, font=('', 8),
                  foreground='#888').pack(anchor=tk.W, pady=(4, 0))

        # ── 状态日志 ──
        g7 = ttk.LabelFrame(p, text="状态日志", padding=6)
        g7.pack(fill=tk.X)
        self.status_log = tk.Text(g7, height=TEXT_LOG_HEIGHT, width=42,
                                  state=tk.DISABLED, font=GUI_STATUS_FONT,
                                  bg=GUI_STATUS_BG, fg=GUI_STATUS_FG, wrap=tk.WORD)
        self.status_log.pack(fill=tk.X)

    # ═══════════════════════════════════════════════════════════════════
    # Slider+Entry Helper
    # ═══════════════════════════════════════════════════════════════════

    def _make_slider_with_entry(self, parent, var, from_, to_, command,
                                 var_type='int', entry_width=5):
        """创建滑块+数值输入框组合。

        Args:
            parent: 父容器
            var: tk.IntVar 或 tk.DoubleVar (仅滑块绑定)
            from_, to_: 数值范围
            command: 滑块拖动回调 (接收值字符串)
            var_type: 'int' 或 'float'
            entry_width: 输入框宽度 (字符数)

        Returns: (entry, entry_var, wrapped_command)
            entry: ttk.Entry 控件
            entry_var: tk.StringVar (用于更新输入框显示)
            wrapped_command: 包装后的回调 (更新输入框后调用原始command)
        """
        entry_var = tk.StringVar()

        def _fmt(val):
            if var_type == 'float':
                return f"{float(val):.2f}"
            return str(int(val))

        entry_var.set(_fmt(var.get()))
        entry = ttk.Entry(parent, textvariable=entry_var,
                          width=entry_width, justify=tk.RIGHT)

        def _on_entry_confirm(event=None):
            """输入框确认: 解析→钳位→写回→触发回调."""
            text = entry_var.get().strip()
            # 跳过空输入和验证中触发的重复FocusOut
            if not text:
                entry_var.set(_fmt(var.get()))
                return
            try:
                if var_type == 'float':
                    val = float(text)
                    val = max(from_, min(to_, val))
                    val = round(val, 2)
                    var.set(val)
                    entry_var.set(_fmt(val))
                else:
                    val = int(float(text))  # float→int 容错 "3.0"
                    val = max(from_, min(to_, val))
                    var.set(val)
                    entry_var.set(str(val))
            except (ValueError, tk.TclError):
                # 非法输入 → 恢复当前值
                entry_var.set(_fmt(var.get()))
                return
            command(str(val))

        entry.bind('<Return>', _on_entry_confirm)
        entry.bind('<FocusOut>', _on_entry_confirm)

        def _wrapped_command(val_str):
            """包装回调: 先更新输入框, 再调用原始回调."""
            val = float(val_str)
            if var_type == 'float':
                entry_var.set(f"{val:.2f}")
            else:
                entry_var.set(str(int(val)))
            command(val_str)

        return entry, entry_var, _wrapped_command

    # ═══════════════════════════════════════════════════════════════════
    # Event Handlers
    # ═══════════════════════════════════════════════════════════════════

    def _on_text_keyrelease(self, event=None):
        if event and event.keysym in ('Control_L', 'Control_R', 'Shift_L', 'Shift_R',
                                        'Alt_L', 'Alt_R', 'Tab', 'Escape', 'Caps_Lock',
                                        'Left', 'Right', 'Up', 'Down', 'Home', 'End'):
            return
        if self._text_debounce_id:
            self.app.root.after_cancel(self._text_debounce_id)
        self._text_debounce_id = self.app.root.after(TEXT_DEBOUNCE_MS, self._on_text_update)

    def _on_text_update(self):
        if self._text_debounce_id:
            self.app.root.after_cancel(self._text_debounce_id)
            self._text_debounce_id = None
        if self._scroll_job:
            try:
                self.app.root.after_cancel(self._scroll_job)
            except Exception:
                pass
        text = self.text_var.get().strip()
        self._scroll_offset = 0.0
        self._scroll_running = False
        self._scroll_paused = False
        self.scroll_btn.configure(text="开始滚动")

        font_size = self.app._font_size
        color = self.app._current_color
        depth = self.app._depth
        y_offset = self.app._y_offset
        x_offset = self.app._x_offset
        z_offset = self.app._z_offset
        main_yaw = self.app._main_yaw
        main_roll = self.app._main_roll
        main_pitch = self.app._main_pitch

        points = self.text_voxelizer.voxelize_text(
            text, font_size=font_size, color=color,
            depth=depth, y_offset=y_offset,
            x_offset=x_offset, z_offset=z_offset,
            main_yaw=main_yaw, main_roll=main_roll, main_pitch=main_pitch,
        )
        tw = self.text_voxelizer.text_img_width
        self.scroll_info_var.set(
            f"文字宽度: {tw}px" + (f" (超出 {tw - VOXELS_X}px)" if tw > VOXELS_X else ""))
        self._log(f"'{text}' -> {len(points):,} voxels")
        self.app._update_preview_for_mode()
        self.app.voxel_count_var.set(f"体素: {len(points):,}")

    def _on_size_change(self, *a):
        self.app._font_size = int(self.size_var.get())
        self._on_text_update()

    def _on_color_change(self, rgb):
        self.app._current_color = rgb
        self.app._current_rgb332 = rgb888_to_rgb332(*rgb)
        self._update_color_buttons()
        self._on_text_update()

    def _update_color_buttons(self):
        for btn, rgb in self._color_buttons:
            active = rgb == self.app._current_color
            btn.configure(relief=tk.SUNKEN if active else tk.RAISED,
                          borderwidth=3 if active else 2)

    def _on_text_param_change(self, *a):
        self.app._depth = int(self.depth_var.get())
        self.app._y_offset = int(self.ypos_var.get())
        self.app._x_offset = int(self.xpos_var.get())
        self.app._z_offset = int(self.zpos_var.get())
        self.app._main_yaw = float(self.main_yaw_var.get())
        self.app._main_roll = float(self.main_roll_var.get())
        self.app._main_pitch = float(self.main_pitch_var.get())
        self.app._wrap_yaw = float(self.wrap_yaw_var.get())
        self.app._wrap_roll = float(self.wrap_roll_var.get())
        self.app._wrap_pitch = float(self.wrap_pitch_var.get())
        self.app._wrap_x_offset = int(self.wrap_x_var.get())
        self.app._wrap_z_offset = int(self.wrap_z_var.get())

        self._on_text_update()

    def _on_speed_change(self, *a):
        self.app._scroll_speed = self.speed_var.get()

    def _on_wrap_toggle(self):
        self._update_wrap_widgets()
        self._on_text_update()

    def _update_wrap_widgets(self):
        st = tk.NORMAL if self.wrap_var.get() else tk.DISABLED
        for vn in ['wrap_y_var', 'wrap_x_var', 'wrap_z_var',
                    'wrap_yaw_var', 'wrap_roll_var', 'wrap_pitch_var']:
            s = self._wrap_scales.get(vn)
            if s: s.configure(state=st)
            e = self._wrap_entries.get(vn)
            if e: e.configure(state=st)

    # ═══════════════════════════════════════════════════════════════════
    # Scroll
    # ═══════════════════════════════════════════════════════════════════

    def _toggle_scroll(self):
        if self._scroll_running:
            self._scroll_running = False
            self._scroll_paused = True
            self.scroll_btn.configure(text="继续滚动")
            # 暂停滚动时自动关闭串口流式
            self._auto_serial_off()
        elif self._scroll_paused:
            if self.text_voxelizer._text_img is None:
                return
            self._scroll_running = True
            self._scroll_paused = False
            self.scroll_btn.configure(text="停止滚动")
            # 继续滚动时自动开启串口流式
            self._auto_serial_on()
            self._scroll_tick()
        else:
            if self.text_voxelizer._text_img is None:
                return
            self._scroll_running = True
            self._scroll_paused = False
            self.scroll_btn.configure(text="停止滚动")
            self._scroll_offset = float(VOXELS_X)
            # 开始滚动时自动开启串口流式
            self._auto_serial_on()
            self._scroll_tick()

    def _auto_serial_on(self):
        """自动开启串口流式发送 (无需用户手动点击串口流式按钮)."""
        from core.network import HAS_SERIAL
        if not HAS_SERIAL:
            return
        if not self.app._serial_streaming:
            self.app._serial_streaming = True
            self.app._serial_send_busy = False
            self.app.serial_stream_btn.configure(text="停止串口流")
            self.app.conn_status_var.set("串口流式发送中...")
            self.app.conn_status_label.configure(foreground='orange')
            self.app.serial_sender.port = self.app.serial_port_var.get()
            self.app.serial_sender.baudrate = self.app.serial_baud_var.get()
            self._log(f"Serial stream auto-started -> {self.app.serial_port_var.get()}")

    def _auto_serial_off(self):
        """自动关闭串口流式发送."""
        if self.app._serial_streaming:
            self.app._serial_streaming = False
            self.app._serial_send_busy = False
            self.app.serial_sender.close()
            self.app.serial_stream_btn.configure(text="串口流式")
            self.app.conn_status_var.set("就绪")
            self.app.conn_status_label.configure(foreground='gray')
            self._log("Serial stream auto-stopped")

    def _reset_scroll(self):
        self._scroll_offset = 0.0
        self._scroll_running = False
        self._scroll_paused = False
        self.scroll_btn.configure(text="开始滚动")
        self.app._stream_sending = False
        self.app._ssh_streaming = False
        self.app._ssh_send_busy = False
        self._auto_serial_off()
        self._on_text_update()
        self._log("Scroll reset")

    def _scroll_tick(self):
        if not self._scroll_running or self.app._current_mode != 'text':
            return
        self._scroll_offset += self.app._scroll_speed
        we = self.wrap_var.get()
        wy = self.wrap_y_var.get() if we else None
        points = self.text_voxelizer.get_scroll_slice(
            self._scroll_offset, self.app._current_rgb332,
            depth=self.app._depth, y_offset=self.app._y_offset,
            wrap_enabled=we, wrap_y_offset=wy,
            wrap_yaw=float(self.wrap_yaw_var.get()) if we else 0,
            wrap_roll=float(self.wrap_roll_var.get()) if we else 0,
            wrap_pitch=float(self.wrap_pitch_var.get()) if we else 0,
            x_offset=self.app._x_offset,
            wrap_x_offset=int(self.wrap_x_var.get()) if we else 0,
            wrap_z_offset=int(self.wrap_z_var.get()) if we else 0,
            z_offset=self.app._z_offset,
            main_yaw=self.app._main_yaw,
            main_roll=self.app._main_roll,
            main_pitch=self.app._main_pitch,
        )
        self.text_voxelizer._points = points

        if self.app._ssh_streaming and len(points) > 0:
            self.app._ssh_stream_send_text(points)
        if self.app._serial_streaming and len(points) > 0:
            self.app._serial_stream_send_text(points)
        if self.app._stream_sending and len(points) > 0:
            try:
                self.app.tcp_sender.send(points)
            except Exception:
                self.app._stream_fail_count += 1

        self.app._update_preview_for_mode()
        self._scroll_job = self.app.root.after(TEXT_SCROLL_TICK_MS, self._scroll_tick)

    # ═══════════════════════════════════════════════════════════════════
    # SSH Batch Animation
    # ═══════════════════════════════════════════════════════════════════

    def _ssh_send_animation(self):
        if self.text_voxelizer._text_img is None:
            messagebox.showwarning("No data", "Enter text")
            return
        if not HAS_SSH:
            return

        num = self.anim_frames_var.get()
        fps = self.anim_fps_var.get()
        self.ssh_batch_btn.configure(state=tk.DISABLED, text="计算中...")
        self._log(f"Precomputing {num} frames @ {fps}fps...")

        def _do():
            try:
                we = self.wrap_var.get()
                frames = self.text_voxelizer.precompute_scroll_frames(
                    self.app._current_rgb332, depth=self.app._depth,
                    y_offset=self.app._y_offset, wrap_enabled=we,
                    wrap_y_offset=self.wrap_y_var.get() if we else None,
                    wrap_yaw=float(self.wrap_yaw_var.get()) if we else 0,
                    wrap_roll=float(self.wrap_roll_var.get()) if we else 0,
                    wrap_pitch=float(self.wrap_pitch_var.get()) if we else 0,
                    x_offset=self.app._x_offset, z_offset=self.app._z_offset,
                    wrap_x_offset=int(self.wrap_x_var.get()) if we else 0,
                    wrap_z_offset=int(self.wrap_z_var.get()) if we else 0,
                    main_yaw=self.app._main_yaw, main_roll=self.app._main_roll,
                    main_pitch=self.app._main_pitch, num_frames=num,
                )
                if self.text_flip_z_var.get():
                    frames = [flip_z(f) for f in frames]
                if self.text_swap_gb_var.get():
                    frames = [swap_gb(f) for f in frames]

                self.app.root.after(0, lambda: self._log(f"Computed {len(frames)} frames, sending..."))
                sender = SSHSender(
                    host=self.app.ssh_host_var.get(), port=self.app.ssh_port_var.get(),
                    username=self.app.ssh_user_var.get(), password=self.app.ssh_pass_var.get(),
                    remote_path=self.app.ssh_path_var.get(),
                )
                sender.send_animation(frames, filename="text_anim", fps=fps,
                    progress_callback=lambda p, m: self.app.root.after(
                        0, lambda: self.app._update_progress(p, m)))
                self.app.root.after(0, lambda: self._log(f"Animation deployed! {len(frames)}f @ {fps}fps"))
            except Exception as e:
                self.app.root.after(0, lambda e=e: self._log(f"Batch send fail: {e}"))
                self.app.root.after(0, lambda e=e: messagebox.showerror("Error", str(e)))
            finally:
                self.app.root.after(0, lambda: self.ssh_batch_btn.configure(
                    state=tk.NORMAL, text="发送动画到树莓派"))

        threading.Thread(target=_do, daemon=True).start()

    # ═══════════════════════════════════════════════════════════════════
    # Helpers
    # ═══════════════════════════════════════════════════════════════════

    def _log(self, msg):
        if not hasattr(self, 'status_log'):
            return
        self.status_log.configure(state=tk.NORMAL)
        self.status_log.insert(tk.END, f"[{time.strftime('%H:%M:%S')}] {msg}\n")
        self.status_log.see(tk.END)
        self.status_log.configure(state=tk.DISABLED)

    def get_send_points(self):
        pts = self.text_voxelizer.points
        if pts is None or len(pts) == 0:
            messagebox.showwarning("No data", "Enter text first")
            return None
        pts = pts.copy()
        if self.text_flip_z_var.get():
            pts = flip_z(pts)
        if self.text_swap_gb_var.get():
            pts = swap_gb(pts)
        return pts

    def cleanup(self):
        self._scroll_running = False
        self._scroll_paused = False
        if self._scroll_job:
            try:
                self.app.root.after_cancel(self._scroll_job)
            except Exception:
                pass
            self._scroll_job = None
        if self._text_debounce_id:
            try:
                self.app.root.after_cancel(self._text_debounce_id)
            except Exception:
                pass
            self._text_debounce_id = None
        # 停止所有流式发送
        self._auto_serial_off()
        self.app._stream_sending = False
        self.app._ssh_streaming = False
        self.app._ssh_send_busy = False
        self._text_voxelizer = None
