#!/usr/bin/env python3
"""
modes/anim_mode.py — 动态模型点云查看器模式
=============================================
从 GLB/glTF 动画文件中提取帧点云 (anim_pointcloud_viewer),
提供帧导航、播放控制、变换参数、串口流式发送。
"""

import os
import threading
import numpy as np
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from pathlib import Path

from voxel_slicer_config import (
    ANIM_DEFAULT_NUM_FRAMES, ANIM_DEFAULT_SPEED_FPS,
    ANIM_LOOP_MODE, ANIM_LOOP_OPTIONS,
    ANIM_DISP_PTS, ANIM_RANGE,
    ANIM_TRANSFORM_RANGE, ANIM_ROT_RANGE, ANIM_PITCH_DEFAULT,
    ANIM_SEND_SCALE, ANIM_FLIP_Z_DEFAULT,
    ANIM_PLAY_TICK_FACTOR, ANIM_DEBOUNCE_MS,
    get_slider_defaults_anim,
    MODEL_EXTENSIONS, DEFAULT_SERIAL_TIMEOUT,
)
from core.network import SerialSender, HAS_SERIAL

__all__ = ['AnimMode']


class AnimMode:
    """动态模型 (Animation Point Cloud) 查看器模式."""

    def __init__(self, app):
        self.app = app
        self._sld = app._sld
        self._anim_frames = []
        self._anim_info = {}
        self._anim_frame_idx = 0
        self._anim_playing = False
        self._anim_play_dir = 1
        self._anim_play_job = None
        self._anim_max_radius = 500.0
        self._anim_range_scale = ANIM_RANGE[2] / 100.0
        self._anim_trans = [ANIM_TRANSFORM_RANGE[2]] * 3
        self._anim_euler = [ANIM_ROT_RANGE[2], ANIM_PITCH_DEFAULT, ANIM_ROT_RANGE[2]]
        self._anim_send_scale = ANIM_SEND_SCALE[2]
        self._anim_flip_z = ANIM_FLIP_Z_DEFAULT
        self._anim_debounce_id = None
        self._anim_need_full_redraw = True
        self._anim_scatter = None
        self._anim_suppress_slider = False

    def build_panel(self, parent):
        p = parent
        ttk.Button(p, text="加载模型 (Ctrl+O)",
                   command=self.on_load_model).pack(fill=tk.X, pady=(4, 2))
        self.anim_status_var = tk.StringVar(value="Load a GLB to extract animation frames")
        ttk.Label(p, textvariable=self.anim_status_var, font=('', 8),
                  foreground='#666').pack(anchor=tk.W, pady=(0, 2))
        self.anim_prog_var = tk.DoubleVar(value=0)
        self.anim_prog_bar = ttk.Progressbar(p, variable=self.anim_prog_var, length=380, mode='determinate')
        self.anim_prog_bar.pack(fill=tk.X, pady=(2, 4))

        # ── Playback ──
        pf = ttk.LabelFrame(p, text="Playback", padding=6)
        pf.pack(fill=tk.X, pady=2)
        g2 = ttk.Frame(pf); g2.pack(fill=tk.X)
        self.btn_anim_play = ttk.Button(g2, text="Play", command=self._anim_toggle_play, state=tk.DISABLED)
        self.btn_anim_play.pack(side=tk.LEFT, padx=2)
        ttk.Button(g2, text="<", width=3, command=self._anim_prev).pack(side=tk.LEFT, padx=1)
        ttk.Button(g2, text=">", width=3, command=self._anim_next).pack(side=tk.LEFT, padx=1)
        self.anim_frame_slider = tk.Scale(g2, from_=0, to=ANIM_DEFAULT_NUM_FRAMES - 1,
                                          orient=tk.HORIZONTAL, length=160,
                                          command=self._anim_slider_move, state=tk.DISABLED)
        self.anim_frame_slider.pack(side=tk.LEFT, padx=4)
        self.anim_frame_label = tk.Label(g2, text="- / --", width=7, font=('Consolas', 9))
        self.anim_frame_label.pack(side=tk.LEFT)

        g3 = ttk.Frame(pf); g3.pack(fill=tk.X, pady=(2, 0))
        ttk.Label(g3, text="Speed:", width=8).pack(side=tk.LEFT)
        self.anim_speed_var = tk.IntVar(value=ANIM_DEFAULT_SPEED_FPS)
        ttk.Spinbox(g3, from_=1, to=60, textvariable=self.anim_speed_var, width=5).pack(side=tk.LEFT)
        ttk.Label(g3, text="fps  Loop:").pack(side=tk.LEFT, padx=(8, 0))
        self.anim_loop_var = tk.StringVar(value=ANIM_LOOP_MODE)
        ttk.Combobox(g3, textvariable=self.anim_loop_var, values=ANIM_LOOP_OPTIONS,
                      state='readonly', width=9).pack(side=tk.LEFT, padx=2)

        self.btn_anim_serial = ttk.Button(g3, text="Serial Send", command=self._on_serial_send, width=11)
        self.btn_anim_serial.pack(side=tk.RIGHT, padx=2)
        self.anim_serial_stream_var = tk.BooleanVar(value=False)
        self.btn_anim_serial_stream = ttk.Checkbutton(g3, text="Stream",
            variable=self.anim_serial_stream_var, command=self._anim_toggle_stream)
        self.btn_anim_serial_stream.pack(side=tk.RIGHT)

        # ── Display ──
        gf = ttk.LabelFrame(p, text="Display", padding=6)
        gf.pack(fill=tk.X, pady=2)
        self._add_slider(gf, "Disp pts", "anim_disp", *ANIM_DISP_PTS)
        self._add_slider(gf, "Range", "anim_range", *ANIM_RANGE)
        ttk.Button(gf, text="Reset View (R)", command=self._anim_reset_view).pack(fill=tk.X, pady=(2, 0))

        # ── Transform ──
        tf = ttk.LabelFrame(p, text="Transform", padding=6)
        tf.pack(fill=tk.X, pady=2)
        self._add_slider(tf, "Trans X", "anim_tx", *ANIM_TRANSFORM_RANGE)
        self._add_slider(tf, "Trans Y", "anim_ty", *ANIM_TRANSFORM_RANGE)
        self._add_slider(tf, "Trans Z", "anim_tz", *ANIM_TRANSFORM_RANGE)
        self._add_slider(tf, "Yaw (Y)", "anim_yaw", *ANIM_ROT_RANGE)
        self._add_slider(tf, "Pitch (X)", "anim_pitch", ANIM_ROT_RANGE[0], ANIM_ROT_RANGE[1], ANIM_PITCH_DEFAULT)
        self._add_slider(tf, "Roll (Z)", "anim_roll", *ANIM_ROT_RANGE)

        # ── Send Scale ──
        ssf = ttk.LabelFrame(p, text="Send Scale (发送缩放)", padding=6)
        ssf.pack(fill=tk.X, pady=2)
        ttk.Label(ssf, text="控制发送到显示器的点云扩散半径。\n"
                  "值越大 → 体素间距越大 → 显示越大",
                  font=('', 7), foreground='#666').pack(anchor=tk.W, pady=(0, 2))
        self._add_slider(ssf, "Scale", "anim_scale", *ANIM_SEND_SCALE)
        self.anim_flip_z_var = tk.BooleanVar(value=ANIM_FLIP_Z_DEFAULT)
        ttk.Checkbutton(ssf, text="Z轴翻转 (Flip Z)", variable=self.anim_flip_z_var,
                        command=self._anim_flip_z_changed).pack(anchor=tk.W, pady=(2, 0))
        ttk.Button(ssf, text="Reset Transform", command=self._anim_reset_xform).pack(fill=tk.X, pady=(2, 0))

        for k in ['anim_tx', 'anim_ty', 'anim_tz', 'anim_yaw', 'anim_pitch', 'anim_roll', 'anim_disp', 'anim_range', 'anim_scale']:
            entry = self._sld.get(k)
            if entry:
                entry[0].trace_add('write', lambda *_, k=k: self._anim_slider_changed(k))

    def _add_slider(self, parent, label, key, mn, mx, default):
        f = ttk.Frame(parent); f.pack(fill=tk.X, padx=5, pady=1)
        ttk.Label(f, text=f"{label}:", width=10).pack(side=tk.LEFT)
        var = tk.DoubleVar(value=default)
        ttk.Scale(f, from_=mn, to=mx, variable=var, orient=tk.HORIZONTAL,
                  command=lambda v, k=key: None).pack(side=tk.LEFT, fill=tk.X, expand=True)
        ent = ttk.Entry(f, textvariable=var, width=6); ent.pack(side=tk.RIGHT)
        self._sld[key] = (var, ent)

    def _get_sld(self, key):
        v = self._sld.get(key)
        return v[0].get() if v else 0

    # ═══════════════════════════════════════════════════════════════════
    # Load & Extract
    # ═══════════════════════════════════════════════════════════════════

    def on_load_model(self):
        fp = filedialog.askopenfilename(title="Open GLB for Animation", filetypes=MODEL_EXTENSIONS)
        if not fp:
            return
        self.app._current_file = fp
        self._anim_trigger_extract(fp)

    def _anim_trigger_extract(self, fp):
        self.anim_status_var.set("Extracting...")
        self.anim_prog_var.set(0)
        self._anim_frames = []
        self._anim_frame_idx = 0
        self.btn_anim_play.configure(state=tk.DISABLED)
        threading.Thread(target=self._anim_extract_thread, args=(fp,), daemon=True).start()

    def _anim_extract_thread(self, fp):
        try:
            from engine.anim_pointcloud_viewer import (PointCloudExtractor, get_cache_path,
                                          save_frames_cache, load_frames_cache)
            cache_path = get_cache_path(fp, ANIM_DEFAULT_NUM_FRAMES)
            if cache_path.exists():
                self.app.root.after(0, lambda: self.anim_status_var.set("Loading cache..."))
                frames, info = load_frames_cache(cache_path)
            else:
                def _progress_cb(pct, msg):
                    self.app.root.after(0,
                        lambda p=pct, m=msg: (self.anim_prog_var.set(p), self.anim_status_var.set(m)))
                ext = PointCloudExtractor(fp, num_frames=ANIM_DEFAULT_NUM_FRAMES,
                    progress_callback=_progress_cb,
                    log_callback=lambda msg: print(f"[Anim] {msg}"))
                frames, info = ext.extract_all()
                save_frames_cache(cache_path, frames, info)
            self.app.root.after(0, lambda: self._anim_on_loaded(frames, info))
        except Exception as _ex:
            import traceback
            traceback.print_exc()
            _msg = str(_ex)
            self.app.root.after(0, lambda m=_msg: self.anim_status_var.set(f"Error: {m}"))

    def _anim_on_loaded(self, frames, info):
        self._anim_frames = frames
        self._anim_info = info
        nf = len(frames)
        total_pts = sum(len(p) for p, c in frames)
        is_static = info.get('anim_type', 'none') == 'none'
        all_pts = np.vstack([p for p, c in frames if len(p) > 0])
        self._anim_max_radius = float(np.linalg.norm(all_pts - all_pts.mean(axis=0), axis=1).max())
        if not is_static:
            self.anim_frame_slider.configure(to=nf - 1, state=tk.NORMAL)
            self.btn_anim_play.configure(state=tk.NORMAL)
        self.anim_frame_label.configure(text=f"0/{nf - 1}" if not is_static else "static")
        self.anim_status_var.set(f"Ready: {nf}f, {total_pts:,}pts, r={self._anim_max_radius:.0f}")
        self._anim_frame_idx = 0
        self.app._show_mpl_canvas()
        self._anim_display_frame()

    # ═══════════════════════════════════════════════════════════════════
    # Display
    # ═══════════════════════════════════════════════════════════════════

    def _anim_display_frame(self, *args):
        if not self._anim_frames:
            return
        fi = self._anim_frame_idx
        if fi >= len(self._anim_frames):
            return
        pts, cols = self._anim_frames[fi]
        if len(pts) == 0:
            return

        pts_t, colors = self._anim_prep_points(pts, cols)
        if hasattr(self.app.mpl, 'ax') and self.app.mpl.ax:
            self._anim_saved_elev = self.app.mpl.ax.elev
            self._anim_saved_azim = self.app.mpl.ax.azim

        need_full = getattr(self, '_anim_need_full_redraw', True)
        if need_full:
            self._anim_setup_axes()
            self._anim_need_full_redraw = False

        self.app.mpl.display_anim_frame(pts_t, colors, fi, len(self._anim_frames),
            self._anim_info.get('frame_times', [0] * len(self._anim_frames))[fi]
            if 'frame_times' in self._anim_info else 0)

        self._anim_apply_limits()
        self.app.mpl.ax.view_init(elev=self._anim_saved_elev, azim=self._anim_saved_azim)
        self.app.mpl.canvas.draw_idle()

        # 串口流式发送 (由共享面板按钮控制)
        if self.app._serial_streaming:
            self._anim_serial_send_current()

    def _anim_setup_axes(self):
        if not self.app.mpl.ax:
            return
        self.app.mpl.set_anim_axes(self._anim_max_radius, self._anim_range_scale)
        self.app.mpl.ax.view_init(elev=getattr(self, '_anim_saved_elev', 30),
                                  azim=getattr(self, '_anim_saved_azim', -60))

    def _anim_apply_limits(self):
        r = self._anim_max_radius * self._anim_range_scale * 1.1
        if r < 1:
            r = 1
        self.app.mpl.ax.set_xlim3d(-r, r)
        self.app.mpl.ax.set_ylim3d(-r, r)
        self.app.mpl.ax.set_zlim3d(-r, r)
        self.app.mpl.ax.set_box_aspect((1, 1, 1))

    def _anim_prep_points(self, pts, cols):
        max_disp = int(self._get_sld('anim_disp'))
        if len(pts) > max_disp:
            idx = np.random.choice(len(pts), max_disp, replace=False)
            pts, cols = pts[idx], cols[idx]
        yr = np.radians(self._anim_euler[0])
        pr = np.radians(self._anim_euler[1])
        rr = np.radians(self._anim_euler[2])
        cy, sy = np.cos(yr), np.sin(yr)
        Ry = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
        cp, sp = np.cos(pr), np.sin(pr)
        Rx = np.array([[1, 0, 0], [0, cp, -sp], [0, sp, cp]])
        cr, sr = np.cos(rr), np.sin(rr)
        Rz = np.array([[cr, -sr, 0], [sr, cr, 0], [0, 0, 1]])
        pts_t = pts.astype(np.float64) @ (Rz @ Rx @ Ry).T
        pts_t[:, 0] += self._anim_trans[0]
        pts_t[:, 1] += self._anim_trans[1]
        pts_t[:, 2] += self._anim_trans[2]
        return pts_t.astype(np.float32), cols.astype(np.float32) / 255.0

    # ═══════════════════════════════════════════════════════════════════
    # Navigation & Playback
    # ═══════════════════════════════════════════════════════════════════

    def _anim_goto_frame(self, fi):
        if not self._anim_frames:
            return
        self._anim_frame_idx = max(0, min(fi, len(self._anim_frames) - 1))
        self._anim_suppress_slider = True
        self.anim_frame_slider.set(self._anim_frame_idx)
        self._anim_suppress_slider = False
        self.anim_frame_label.configure(text=f"{self._anim_frame_idx}/{len(self._anim_frames) - 1}")
        self._anim_display_frame()

    def _anim_prev(self):
        self._anim_goto_frame(self._anim_frame_idx - 1)

    def _anim_next(self):
        self._anim_goto_frame(self._anim_frame_idx + 1)

    def _anim_slider_move(self, v):
        if getattr(self, '_anim_suppress_slider', False):
            return
        self._anim_goto_frame(int(v))

    def _anim_toggle_play(self):
        if self._anim_playing:
            self._anim_stop_play()
        else:
            self._anim_start_play()

    def _anim_start_play(self):
        self._anim_playing = True
        self.btn_anim_play.configure(text="Pause")
        self._anim_fps = self.anim_speed_var.get()
        self._anim_play_step()

    def _anim_stop_play(self):
        self._anim_playing = False
        self.btn_anim_play.configure(text="Play")
        if self._anim_play_job:
            self.app.root.after_cancel(self._anim_play_job)
            self._anim_play_job = None

    def _anim_play_step(self):
        if not self._anim_playing:
            return
        nf = len(self._anim_frames)
        nxt = self._anim_frame_idx + self._anim_play_dir
        loop = self.anim_loop_var.get()
        if nxt >= nf:
            self._anim_play_dir = -1 if loop == 'pingpong' else 1
            nxt = nf - 2 if loop == 'pingpong' else 0
        elif nxt < 0:
            self._anim_play_dir = 1
            nxt = 1 if loop == 'pingpong' else nf - 1
        self._anim_goto_frame(max(0, min(nxt, nf - 1)))
        self._anim_play_job = self.app.root.after(
            int(ANIM_PLAY_TICK_FACTOR / max(1, self._anim_fps)), self._anim_play_step)

    # ═══════════════════════════════════════════════════════════════════
    # Slider & Reset
    # ═══════════════════════════════════════════════════════════════════

    def _anim_slider_changed(self, key):
        entry = self._sld.get(key)
        if not entry:
            return
        val = entry[0].get()
        if key == 'anim_tx': self._anim_trans[0] = val
        elif key == 'anim_ty': self._anim_trans[1] = val
        elif key == 'anim_tz': self._anim_trans[2] = val
        elif key == 'anim_yaw': self._anim_euler[0] = val
        elif key == 'anim_pitch': self._anim_euler[1] = val
        elif key == 'anim_roll': self._anim_euler[2] = val
        elif key == 'anim_scale':
            self._anim_send_scale = val
        elif key == 'anim_range':
            self._anim_range_scale = val / 100.0
            self._anim_need_full_redraw = True

        if self._anim_debounce_id:
            self.app.root.after_cancel(self._anim_debounce_id)
        self._anim_debounce_id = self.app.root.after(ANIM_DEBOUNCE_MS, self._anim_debounced_redraw)

    def _anim_flip_z_changed(self):
        self._anim_flip_z = self.anim_flip_z_var.get()

    def _anim_debounced_redraw(self):
        if self._anim_frames:
            self._anim_display_frame()

    def _anim_reset_xform(self):
        self._anim_trans = [ANIM_TRANSFORM_RANGE[2]] * 3
        self._anim_euler = [ANIM_ROT_RANGE[2], ANIM_PITCH_DEFAULT, ANIM_ROT_RANGE[2]]
        self._anim_send_scale = ANIM_SEND_SCALE[2]
        self._anim_flip_z = ANIM_FLIP_Z_DEFAULT
        self.anim_flip_z_var.set(ANIM_FLIP_Z_DEFAULT)
        defaults = get_slider_defaults_anim()
        for k, dv in defaults.items():
            entry = self._sld.get(k)
            if entry:
                entry[0].set(dv)
        self._anim_display_frame()

    def _anim_reset_view(self):
        if self.app.mpl.ax:
            self.app.mpl.ax.view_init(elev=30, azim=-60)
        self._anim_range_scale = 1.0
        entry = self._sld.get('anim_range')
        if entry:
            entry[0].set(ANIM_RANGE[2])
        self._anim_reset_xform()
        if self._anim_frames:
            self._anim_apply_limits()
            self._anim_display_frame()

    # ═══════════════════════════════════════════════════════════════════
    # Send
    # ═══════════════════════════════════════════════════════════════════

    def _anim_toggle_stream(self):
        """同步 anim 本地 Stream 复选框 ↔ 共享串口流式状态."""
        if self.anim_serial_stream_var.get():
            self.app._serial_streaming = True
            self.app._serial_send_busy = False
            self.app.serial_stream_btn.configure(text="停止串口流")
            self.app.conn_status_var.set("串口流式发送中...")
            self.app.conn_status_label.configure(foreground='orange')
            self.app.serial_sender.port = self.app._serial_port()
            self.app.serial_sender.baudrate = self.app.serial_baud_var.get()
        else:
            self.app._serial_streaming = False
            self.app._serial_send_busy = False
            try:
                self.app.serial_sender.close()
            except Exception:
                pass
            self.app.serial_stream_btn.configure(text="串口流式")
            self.app.conn_status_var.set("就绪")
            self.app.conn_status_label.configure(foreground='gray')

    def _on_serial_send(self):
        pts = self.get_send_points()
        if pts is None:
            return
        sender = SerialSender(port=self.app._serial_port(),
                              baudrate=self.app.serial_baud_var.get(),
                              timeout=DEFAULT_SERIAL_TIMEOUT)
        self.app._set_buttons_state(tk.DISABLED)
        threading.Thread(target=lambda: self._serial_send_thread(sender, pts), daemon=True).start()

    def _serial_send_thread(self, sender, pts):
        try:
            sender.send(pts)
            self.app.root.after(0, lambda: (self.app._set_buttons_state(tk.NORMAL),
                self.app._update_progress(100, "串口发送完成")))
        except Exception as e:
            self.app.root.after(0, lambda e=e: (messagebox.showerror("Serial Error", str(e)),
                self.app._set_buttons_state(tk.NORMAL)))

    def _anim_serial_send_current(self):
        if not HAS_SERIAL or self.app._serial_send_busy:
            return
        pts = self.get_send_points()
        if pts is None or len(pts) == 0:
            return
        self.app._serial_send_busy = True
        port = self.app._serial_port()
        baud = self.app.serial_baud_var.get()
        self.app.serial_sender.port = port
        self.app.serial_sender.baudrate = baud

        def _do(v=pts.copy()):
            try:
                self.app.serial_sender.send(v)
            except Exception as e:
                self.app.root.after(0, lambda e=e: print(f"Anim serial fail: {e}"))
            finally:
                self.app._serial_send_busy = False
        threading.Thread(target=_do, daemon=True).start()

    def get_send_points(self):
        if not self._anim_frames:
            messagebox.showwarning("No data", "Load animation first")
            return None
        fi = self._anim_frame_idx
        if fi >= len(self._anim_frames):
            fi = 0
        raw_pts, raw_cols = self._anim_frames[fi]
        if len(raw_pts) == 0:
            messagebox.showwarning("No data", "Empty frame")
            return None
        return self._anim_to_voxel_points(raw_pts, raw_cols)

    def _anim_to_voxel_points(self, raw_pts, raw_cols):
        pts = raw_pts.astype(np.float64)
        # 1. 中心化
        centroid = pts.mean(axis=0)
        pts -= centroid
        # 2. 应用用户设定的 Yaw/Pitch/Roll 旋转 (与预览一致)
        yr = np.radians(self._anim_euler[0])
        pr = np.radians(self._anim_euler[1])
        rr = np.radians(self._anim_euler[2])
        cy, sy = np.cos(yr), np.sin(yr)
        Ry = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
        cp, sp = np.cos(pr), np.sin(pr)
        Rx = np.array([[1, 0, 0], [0, cp, -sp], [0, sp, cp]])
        cr, sr = np.cos(rr), np.sin(rr)
        Rz = np.array([[cr, -sr, 0], [sr, cr, 0], [0, 0, 1]])
        pts = pts @ (Rz @ Rx @ Ry).T
        # 3. 应用用户设定的平移
        pts[:, 0] += self._anim_trans[0]
        pts[:, 1] += self._anim_trans[1]
        pts[:, 2] += self._anim_trans[2]
        # 4. 缩放并映射到 64³ 体素网格
        max_ext = np.abs(pts).max()
        if max_ext < 1e-6:
            max_ext = 1.0
        scale = self._anim_send_scale / max_ext
        pts *= scale
        pts += 32.0
        pts = np.clip(np.round(pts), 0, 63).astype(np.uint8)
        # 5. Z轴翻转 (上下颠倒)
        if self._anim_flip_z:
            pts[:, 2] = 63 - pts[:, 2]
        if raw_cols.dtype == np.float32 or raw_cols.dtype == np.float64:
            rgb = np.clip(raw_cols * 255.0, 0, 255).astype(np.uint8)
        else:
            rgb = raw_cols.astype(np.uint8)
        r3 = (rgb[:, 0] >> 5) & 0x07
        g3 = (rgb[:, 1] >> 5) & 0x07
        b2 = (rgb[:, 2] >> 6) & 0x03
        rgb332 = (r3 << 5) | (g3 << 2) | b2
        rgb332[rgb332 == 0] = 1
        return np.column_stack([pts, rgb332]).astype(np.uint8)

    def cleanup(self):
        self._anim_stop_play()
        self._anim_frames = []
        # 停止本地的 Stream 复选框
        self.anim_serial_stream_var.set(False)
        # 释放共享串口资源，确保其他模式可用
        if self.app._serial_streaming:
            self.app._serial_streaming = False
        if self.app._serial_send_busy:
            self.app._serial_send_busy = False
        try:
            self.app.serial_sender.close()
        except Exception:
            pass
        try:
            self.app.serial_stream_btn.configure(text="串口流式")
            self.app.conn_status_var.set("就绪")
            self.app.conn_status_label.configure(foreground='gray')
        except Exception:
            pass
