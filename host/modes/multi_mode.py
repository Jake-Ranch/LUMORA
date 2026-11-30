#!/usr/bin/env python3
"""
modes/multi_mode.py — 多模型轮播模式 (批量切片 + 轮播)
=========================================================
控制面板 + 事件处理:
  - 读取多个 3D 模型 (多选文件 或 整个文件夹)
  - 逐模型单独体素化 (Open3D, 与 3D模型模式一致)
  - 按文件名顺序轮播点云, 停留时间可调, 自动切换下一个模型
  - 播放时经串口发送当前模型点云到树莓派
  - 变换参数 (缩放/旋转/平移) — 与 3D模型模式一致的 7 个滑条 + 数值框
  - 触控屏 Arcball 旋转/平移/缩放 (ETM-P64)
"""

import os
import threading
import numpy as np
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from voxel_slicer_config import (
    MODEL_EXTENSIONS, MODEL_EDGE_SPACING, MODEL_EDGE_PCT,
    MULTI_VOXEL_MODE_DEFAULT, MULTI_VOXEL_SIZE,
    MULTI_DWELL, MULTI_AUTO_SEND_ON_PLAY,
    MULTI_SCALE, MULTI_ROT_X, MULTI_ROT_Y, MULTI_ROT_Z,
    MULTI_OFFSET_X, MULTI_OFFSET_Y, MULTI_OFFSET_Z,
    MULTI_FLIP_Z_DEFAULT, MULTI_DEBOUNCE_MS,
    DEFAULT_SERIAL_TIMEOUT,
    TOUCH_ENABLED_DEFAULT, TOUCH_USE_MOUSE_SIM, TOUCH_PROTECTION_DEFAULT,
    TOUCH_THETA_OFFSET,
    TOUCH_SYNC_SCALE_DEFAULT,
    TOUCH_SYNC_ROT_X_DEFAULT, TOUCH_SYNC_ROT_Y_DEFAULT, TOUCH_SYNC_ROT_Z_DEFAULT,
    TOUCH_SYNC_OFF_X_DEFAULT, TOUCH_SYNC_OFF_Y_DEFAULT, TOUCH_SYNC_OFF_Z_DEFAULT,
    get_slider_defaults_multi,
)
from core.color_utils import flip_z
from core.network import SerialSender, HAS_SERIAL
from engine.touch_mixin import TouchMixin

__all__ = ['MultiMode']


class MultiMode(TouchMixin):
    """多模型轮播模式 — 批量切片多个 3D 模型并轮播点云."""

    # ── 触控 key 映射 (TouchMixin 类属性) ──
    _TOUCH_MODE      = 'multi'
    _TOUCH_ROT_KEYS  = ('multi_rot_x', 'multi_rot_y', 'multi_rot_z')
    _TOUCH_OFF_KEYS  = ('multi_off_x', 'multi_off_y', 'multi_off_z')
    _TOUCH_SCALE_KEY = 'multi_scale'

    def __init__(self, app):
        self.app = app
        self._sld = app._sld
        self._voxelizer = None       # Open3DVoxelizer (懒加载, 切片复用)
        self._base_frames = []       # [(N,4) uint8] 未变换体素点云 (按文件名顺序)
        self._frame_names = []       # [str] 文件名 (与 _base_frames 对齐)
        self._frame_idx = 0          # 当前帧索引
        self._last_files = []        # 上次导入的文件列表 (重新切片用)
        self._full_points = None     # (N,4) uint8 变换后点云 (scale+rot+offset)
        self._busy = False
        self._transform_timer = None # 变换防抖定时器

        # ── 播放状态 ──
        self._playing = False
        self._play_job = None
        self._serial_busy = False    # 防止串口发送重叠
        self._suppress_frame_slider = False  # 防止程序化 set() 触发 command 递归

        # ── 触控控制状态 (通用部分由 TouchMixin 提供) ──
        self._init_touch_state()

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
        p = parent

        # ── 导入 ──
        af = ttk.LabelFrame(p, text="导入多个 3D 模型", padding=6)
        af.pack(fill=tk.X, pady=(4, 2))
        ttk.Label(af, text="逐个切片后按文件名顺序轮播",
                  font=('', 7), foreground='#666').pack(anchor=tk.W, pady=(0, 2))
        ttk.Button(af, text="📁 读取多个模型 (多选)", command=self._on_import_files).pack(fill=tk.X, pady=2)
        ttk.Button(af, text="📂 读取整个文件夹", command=self._on_import_dir).pack(fill=tk.X, pady=2)

        self.multi_status_var = tk.StringVar(value="请导入 3D 模型 (多选 或 整个文件夹)")
        ttk.Label(p, textvariable=self.multi_status_var, font=('', 8),
                  foreground='#2a7de1').pack(anchor=tk.W, padx=2, pady=(2, 0))

        # ── 体素化 (切片) 参数 ──
        vf = ttk.LabelFrame(p, text="体素化参数 (切片)", padding=6)
        vf.pack(fill=tk.X, pady=2)
        self._var_mode = tk.StringVar(value=MULTI_VOXEL_MODE_DEFAULT)
        for txt, val in [("Shell (外壳)", 'shell'), ("Solid (实体)", 'solid'),
                         ("Wireframe (线框)", 'wireframe'), ("Vertex (顶点)", 'vertex')]:
            ttk.Radiobutton(vf, text=txt, variable=self._var_mode, value=val).pack(anchor=tk.W)
        self._add_slider(vf, "体素尺寸", "multi_voxel_size", *MULTI_VOXEL_SIZE)
        ttk.Button(vf, text="🔄 重新切片 (参数变化后)", command=self._on_reslice).pack(fill=tk.X, pady=(4, 0))

        # ── 播放 ──
        pf = ttk.LabelFrame(p, text="轮播播放", padding=6)
        pf.pack(fill=tk.X, pady=2)
        g2 = ttk.Frame(pf); g2.pack(fill=tk.X)
        self.btn_play = ttk.Button(g2, text="▶ 播放", command=self._on_play_toggle, state=tk.DISABLED)
        self.btn_play.pack(side=tk.LEFT, padx=2)
        ttk.Button(g2, text="<", width=3, command=self._prev).pack(side=tk.LEFT, padx=1)
        ttk.Button(g2, text=">", width=3, command=self._next).pack(side=tk.LEFT, padx=1)
        self.frame_slider = tk.Scale(g2, from_=0, to=0, orient=tk.HORIZONTAL, length=140,
                                     showvalue=False, command=self._on_frame_slider,
                                     state=tk.DISABLED)
        self.frame_slider.pack(side=tk.LEFT, padx=4)
        self.frame_label = tk.Label(g2, text="- / -", width=7, font=('Consolas', 9))
        self.frame_label.pack(side=tk.LEFT)

        self._add_slider(pf, "停留时间", "multi_dwell", *MULTI_DWELL)
        ttk.Label(pf, text="  每个模型停留的秒数, 到时间自动切换下一个",
                  font=('', 7), foreground='#666').pack(anchor=tk.W, padx=5)
        self._auto_send_var = tk.BooleanVar(value=MULTI_AUTO_SEND_ON_PLAY)
        ttk.Checkbutton(pf, text="📡 播放时自动串口发送",
                        variable=self._auto_send_var).pack(anchor=tk.W)

        # ── 变换参数 (缩放/旋转/平移, 与 3D 模型模式一致) ──
        xf = ttk.LabelFrame(p, text="变换参数 (缩放/旋转/平移)", padding=6)
        xf.pack(fill=tk.X, pady=2)
        self._add_slider_with_sync(xf, "缩放", "multi_scale", *MULTI_SCALE, TOUCH_SYNC_SCALE_DEFAULT)
        self._add_slider_with_sync(xf, "Roll", "multi_rot_x", *MULTI_ROT_X, TOUCH_SYNC_ROT_X_DEFAULT)
        self._add_slider_with_sync(xf, "Pitch", "multi_rot_y", *MULTI_ROT_Y, TOUCH_SYNC_ROT_Y_DEFAULT)
        self._add_slider_with_sync(xf, "Yaw", "multi_rot_z", *MULTI_ROT_Z, TOUCH_SYNC_ROT_Z_DEFAULT)
        self._add_slider_with_sync(xf, "平移X", "multi_off_x", *MULTI_OFFSET_X, TOUCH_SYNC_OFF_X_DEFAULT)
        self._add_slider_with_sync(xf, "平移Y", "multi_off_y", *MULTI_OFFSET_Y, TOUCH_SYNC_OFF_Y_DEFAULT)
        self._add_slider_with_sync(xf, "平移Z", "multi_off_z", *MULTI_OFFSET_Z, TOUCH_SYNC_OFF_Z_DEFAULT)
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
        self._add_slider(tcf, "Theta off", "multi_theta_off", *TOUCH_THETA_OFFSET)
        self._theta_offset_var = self._sld.get('multi_theta_off', (None,))[0]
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
        self.flip_z_var = tk.BooleanVar(value=MULTI_FLIP_Z_DEFAULT)
        ttk.Checkbutton(sf, text="Z轴翻转 (上下颠倒)", variable=self.flip_z_var).pack(anchor=tk.W)
        ttk.Button(sf, text="📤 串口发送当前模型", command=self._on_serial_send).pack(fill=tk.X, pady=(2, 0))

        # ── 变换滑条 trace: 数值框编辑同样触发 (滑条 command 只响应拖动) ──
        for k in ['multi_scale', 'multi_rot_x', 'multi_rot_y', 'multi_rot_z',
                  'multi_off_x', 'multi_off_y', 'multi_off_z']:
            entry = self._sld.get(k)
            if entry:
                entry[0].trace_add('write', lambda *_, k=k: self._on_transform_changed(k))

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
            scale=self._get_sld('multi_scale'),
            rot_x=self._get_sld('multi_rot_x'),
            rot_y=self._get_sld('multi_rot_y'),
            rot_z=self._get_sld('multi_rot_z'),
            off_x=self._get_sld('multi_off_x'),
            off_y=self._get_sld('multi_off_y'),
            off_z=self._get_sld('multi_off_z'),
        )

    def _current_base(self):
        """当前帧的未变换点云 (无帧时返回 None)."""
        if not self._base_frames:
            return None
        idx = min(max(self._frame_idx, 0), len(self._base_frames) - 1)
        return self._base_frames[idx]

    def _on_transform_changed(self, key=None):
        """变换滑条/数值框变化 → 防抖后重新应用变换 (纯 numpy, 无需重切片)."""
        if self.app._current_mode != 'multi':
            return
        if not self._base_frames:
            return
        if self._transform_timer:
            self.app.root.after_cancel(self._transform_timer)
        self._transform_timer = self.app.root.after(MULTI_DEBOUNCE_MS, self._apply_transform_debounced)

    def _apply_transform_debounced(self):
        self._transform_timer = None
        self._recompute_points()
        # 播放中实时推送变换后的点云
        if self._playing:
            self._send_current_serial()

    def _recompute_points(self):
        base = self._current_base()
        if base is None or len(base) == 0:
            self._full_points = np.zeros((0, 4), dtype=np.uint8)
            self.app._update_preview_for_mode()
            self.app.voxel_count_var.set("")
            return
        tv = self._transform_vals()
        pts = self._apply_transform(base, **tv)
        self._full_points = pts
        self.app._update_preview_for_mode()
        n = len(self._base_frames)
        self.app.voxel_count_var.set(f"体素: {len(pts):,} | 模型 {self._frame_idx + 1}/{n}")

    def _reset_transforms(self):
        for key, default in (('multi_scale', MULTI_SCALE[2]),
                             ('multi_rot_x', MULTI_ROT_X[2]), ('multi_rot_y', MULTI_ROT_Y[2]),
                             ('multi_rot_z', MULTI_ROT_Z[2]), ('multi_off_x', MULTI_OFFSET_X[2]),
                             ('multi_off_y', MULTI_OFFSET_Y[2]), ('multi_off_z', MULTI_OFFSET_Z[2])):
            self._set_sld(key, default)
        self._on_transform_changed()

    # ═══════════════════════════════════════════════════════════════════
    # Import & Slice
    # ═══════════════════════════════════════════════════════════════════

    def _on_import_files(self):
        if self.app._current_mode != 'multi':
            return
        fps = filedialog.askopenfilenames(title="选择多个 3D 模型", filetypes=MODEL_EXTENSIONS)
        if not fps:
            return
        self._start_pipeline(list(fps))

    def _on_import_dir(self):
        if self.app._current_mode != 'multi':
            return
        d = filedialog.askdirectory(title="选择包含 3D 模型的文件夹")
        if not d:
            return
        exts = ('.glb', '.gltf', '.obj', '.stl', '.ply', '.off', '.dae', '.3ds', '.fbx')
        fps = [os.path.join(d, f) for f in sorted(os.listdir(d))
               if f.lower().endswith(exts)]
        if not fps:
            messagebox.showwarning("无模型", "该文件夹内没有支持的 3D 模型文件")
            return
        self._start_pipeline(fps)

    def _on_reslice(self):
        if self._last_files:
            self._start_pipeline(list(self._last_files))

    def _start_pipeline(self, fps):
        if self._busy:
            return
        self._busy = True
        self._last_files = list(fps)
        # 停止当前播放
        self._stop_play()
        self.multi_status_var.set(f"正在切片 {len(fps)} 个模型...")
        self.app._set_buttons_state(tk.DISABLED)
        self.app.progress_var.set(0)
        self.app.root.config(cursor="watch")
        threading.Thread(target=self._pipeline_thread, args=(fps,), daemon=True).start()

    def _pipeline_thread(self, fps):
        try:
            v = self.voxelizer
            mode = self._var_mode.get()
            voxel_size = self._get_sld('multi_voxel_size')
            frames = []
            names = []
            total = len(fps)
            for i, fp in enumerate(fps):
                pct = int(10 + 85 * i / total)
                self.app._update_progress(pct, f"切片 {i + 1}/{total}: {os.path.basename(fp)}")
                v.load(fp)
                v.voxelize(scale=1.0, auto_fit=True, mode=mode,
                           voxel_size=voxel_size,
                           edge_spacing=MODEL_EDGE_SPACING[2],
                           edge_pct=MODEL_EDGE_PCT[2])
                pts = v.points
                if pts is None:
                    pts = np.zeros((0, 4), dtype=np.uint8)
                frames.append(pts.copy())
                names.append(os.path.basename(fp))
            self.app.root.after(0, lambda: self._on_pipeline_done(frames, names))
        except Exception as e:
            import traceback
            traceback.print_exc()
            self.app.root.after(0, lambda e=e: self._on_pipeline_error(e))

    def _on_pipeline_done(self, frames, names):
        self._busy = False
        self._base_frames = frames
        self._frame_names = names
        self._frame_idx = 0
        self.app._set_buttons_state(tk.NORMAL)
        self.app.root.config(cursor="")
        self.app.progress_var.set(100)

        n = len(frames)
        total_pts = sum(len(f) for f in frames)
        self.frame_slider.configure(to=max(0, n - 1), state=tk.NORMAL if n > 1 else tk.DISABLED)
        self.btn_play.configure(state=tk.NORMAL if n > 0 else tk.DISABLED)
        self._update_frame_label()
        self.multi_status_var.set(f"完成: {n} 个模型 · 共 {total_pts:,} 点")
        self.app._set_status(f"多模型 — {n} 个模型, {total_pts:,} 点")
        self._recompute_points()

    def _on_pipeline_error(self, e):
        self._busy = False
        self.app._set_buttons_state(tk.NORMAL)
        self.app.root.config(cursor="")
        self.multi_status_var.set(f"错误: {e}")
        messagebox.showerror("切片错误", str(e))

    # ═══════════════════════════════════════════════════════════════════
    # Navigation & Playback
    # ═══════════════════════════════════════════════════════════════════

    def _dwell_ms(self):
        return max(200, int(self._get_sld('multi_dwell') * 1000))

    def _update_frame_label(self):
        n = len(self._base_frames)
        self.frame_label.configure(text=f"{self._frame_idx + 1}/{n}" if n else "- / -")

    def _goto_frame(self, idx):
        if not self._base_frames:
            return
        n = len(self._base_frames)
        self._frame_idx = max(0, min(idx, n - 1))
        self._suppress_frame_slider = True
        try:
            self.frame_slider.set(self._frame_idx)
        except Exception:
            pass
        finally:
            self._suppress_frame_slider = False
        self._update_frame_label()
        self._recompute_points()

    def _prev(self):
        if self._base_frames:
            self._goto_frame((self._frame_idx - 1) % len(self._base_frames))

    def _next(self):
        if self._base_frames:
            self._goto_frame((self._frame_idx + 1) % len(self._base_frames))

    def _on_frame_slider(self, v):
        if getattr(self, '_suppress_frame_slider', False):
            return
        if not self._base_frames:
            return
        try:
            self._goto_frame(int(v))
        except Exception:
            pass

    def _on_play_toggle(self):
        if self._playing:
            self._stop_play()
        else:
            self._start_play()

    def _start_play(self):
        if not self._base_frames:
            return
        self._playing = True
        self.btn_play.configure(text="⏸ 暂停")
        self._play_send_current()  # 立即发送当前帧, 发完再轮播

    def _stop_play(self):
        self._playing = False
        if self._play_job:
            try:
                self.app.root.after_cancel(self._play_job)
            except Exception:
                pass
            self._play_job = None
        try:
            self.btn_play.configure(text="▶ 播放")
        except Exception:
            pass

    def _play_send_current(self):
        """发送当前帧; 发送完成后停留 dwell 再切下一帧 (不因发送慢而跳帧)."""
        if not self._playing:
            return
        try:
            self._send_current_serial(on_done=self._on_play_frame_done)
        except Exception:
            import traceback
            traceback.print_exc()
            self._on_play_frame_done()

    def _on_play_frame_done(self):
        """当前帧发送完成 → 停留 dwell 后切到下一帧."""
        if not self._playing:
            return
        self._play_job = self.app.root.after(self._dwell_ms(), self._play_next_frame)

    def _play_next_frame(self):
        """切到下一帧并发送 (按文件名顺序循环)."""
        if not self._playing:
            return
        n = len(self._base_frames)
        if n == 0:
            self._stop_play()
            return
        self._goto_frame((self._frame_idx + 1) % n)
        self._play_send_current()

    # ═══════════════════════════════════════════════════════════════════
    # Preview / Send
    # ═══════════════════════════════════════════════════════════════════

    def _get_display_points(self):
        pts = getattr(self, '_full_points', None)
        if pts is None or len(pts) == 0:
            return None
        return pts

    def _current_send_points(self):
        pts = getattr(self, '_full_points', None)
        if pts is None or len(pts) == 0:
            return None
        pts = pts.copy()
        if self.flip_z_var.get():
            pts = flip_z(pts)
        return pts

    def get_send_points(self):
        pts = self._current_send_points()
        if pts is None:
            messagebox.showwarning("无数据", "请先导入并切片模型")
            return None
        return pts

    def _send_current_serial(self, on_done=None):
        """播放时经串口发送当前模型点云.

        每帧独立创建 SerialSender 并在同一后台线程内 send + close,
        与"手动串口发送"走完全相同的可靠路径, 避免共享 sender 跨线程复用
        串口导致的"只发一帧"问题.

        on_done: 发送完成 (或跳过) 后通过 root.after 调用的回调, 用于链式轮播.
        """
        def _notify():
            if on_done is not None:
                try:
                    on_done()
                except Exception:
                    pass

        if not HAS_SERIAL or not self._auto_send_var.get():
            # 不串口发送 (但预览轮播仍继续)
            self.app.root.after(0, _notify)
            return
        if self._serial_busy:
            # 忙: 稍后重试, 不丢帧
            self.app.root.after(80, lambda: self._send_current_serial(on_done))
            return
        pts = self._current_send_points()
        if pts is None or len(pts) == 0:
            self.app.root.after(0, _notify)
            return
        port = self.app._serial_port()
        baud = self.app.serial_baud_var.get()
        self._serial_busy = True

        def _do(v=pts.copy(), port=port, baud=baud):
            sender = None
            try:
                sender = SerialSender(port=port, baudrate=baud,
                                      timeout=DEFAULT_SERIAL_TIMEOUT)
                sender.send(v)
                self.app.root.after(0, self._on_auto_send_ok)
            except Exception as e:
                self.app.root.after(0, lambda e=e: self._on_auto_send_fail(e))
            finally:
                if sender is not None:
                    try:
                        sender.close()
                    except Exception:
                        pass
                self._serial_busy = False
                self.app.root.after(0, _notify)
        threading.Thread(target=_do, daemon=True).start()

    def _on_auto_send_ok(self):
        n = len(self._base_frames)
        self.app.conn_status_var.set(f"串口已发送 模型{self._frame_idx + 1}/{n}")
        self.app.conn_status_label.configure(foreground='green')
        print(f"[多模型] 已发送 模型 {self._frame_idx + 1}/{n} ({len(self._full_points or []):,} 点)")

    def _on_auto_send_fail(self, e):
        print(f"Multi serial fail: {e}")
        self.app.conn_status_var.set("串口失败")
        self.app.conn_status_label.configure(foreground='red')

    def _on_serial_send(self):
        """手动串口发送当前模型 (一次性, 发送后关闭串口)."""
        if not HAS_SERIAL:
            messagebox.showwarning("Serial", "pyserial not installed! pip install pyserial")
            return
        pts = self.get_send_points()
        if pts is None:
            return
        sender = SerialSender(port=self.app._serial_port(),
                              baudrate=self.app.serial_baud_var.get(),
                              timeout=DEFAULT_SERIAL_TIMEOUT)
        self.app._set_buttons_state(tk.DISABLED)
        threading.Thread(target=self._serial_send_thread, args=(sender, pts), daemon=True).start()

    def _serial_send_thread(self, sender, pts):
        try:
            sender.send(pts)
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
        finally:
            sender.close()  # 释放串口

    # ═══════════════════════════════════════════════════════════════════
    # Touch Control (ETM-P64 Arcball)
    # ═══════════════════════════════════════════════════════════════════

    def _apply_touch_to_points(self, state):
        """触控增量应用到当前帧点云坐标 (从当前帧基线 + 触控增量实时变换)."""
        base = self._current_base()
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

            rot_x = self._touch_rot_base.get('multi_rot_x', 0) + (roll if self._touch_sync('multi_rot_x') else 0)
            rot_y = self._touch_rot_base.get('multi_rot_y', 0) + (pitch if self._touch_sync('multi_rot_y') else 0)
            rot_z = self._touch_rot_base.get('multi_rot_z', 0) + (yaw if self._touch_sync('multi_rot_z') else 0)
            s = self._touch_scale_base * (scale if self._touch_sync('multi_scale') else 1.0)
            off_x = self._touch_offset_base.get('multi_off_x', 0) + (pan_x * 30 if self._touch_sync('multi_off_x') else 0)
            off_y = self._touch_offset_base.get('multi_off_y', 0) + (pan_y * 30 if self._touch_sync('multi_off_y') else 0)
            off_z = self._touch_offset_base.get('multi_off_z', 0) + (pan_z * 30 if self._touch_sync('multi_off_z') else 0)

            display_pts = self._apply_transform(base, s, rot_x, rot_y, rot_z, off_x, off_y, off_z)
            self._touch_display_pts = display_pts
            self._display_transformed_points(display_pts)
        except Exception:
            pass

    def _after_touch_sync(self, changed, state):
        """手势结束后: 重算点云 + 播放时发送."""
        if changed:
            self._recompute_points()
            if self._playing:
                self._send_current_serial()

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
        self._stop_play()
        if self._transform_timer:
            try:
                self.app.root.after_cancel(self._transform_timer)
            except Exception:
                pass
            self._transform_timer = None
        self._close_protection()
        self._disable_touch()
        self._serial_busy = False
        # 释放共享串口资源, 确保其他模式可用
        try:
            self.app.serial_sender.close()
        except Exception:
            pass
        self._base_frames = []
        self._frame_names = []
        self._full_points = None
        self._voxelizer = None
