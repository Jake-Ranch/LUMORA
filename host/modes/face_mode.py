#!/usr/bin/env python3
"""
modes/face_mode.py — 单目深度 → 体素模式
=========================================
实时摄像头/屏幕截图 → MediaPipe 人脸检测 → Depth-Anything-V2 深度估计 → 体素点云。
支持 OpenCV 2D 预览 + matplotlib 3D 预览, TCP/Serial 流式发送。
"""

import time
import threading
import numpy as np
import tkinter as tk
from tkinter import ttk, messagebox

from voxel_slicer_config import (
    FACE_SOURCE_DEFAULT, FACE_MIRROR_DEFAULT, FACE_CROP_DEFAULT,
    FACE_SLIDERS,
    FACE_TCP_STREAM_DEFAULT, FACE_FLIP_Z_DEFAULT, FACE_CHANNEL_ORDER_DEFAULT,
    FACE_DENOISE_ENABLED_DEFAULT,
    FACE_DENOISE_THRESHOLD_DEFAULT,
    FACE_DENOISE_THRESHOLD_RANGE,
    FACE_SEND_SCALE_DEFAULT,
    FACE_RENDER_FACE_CROP_BG,
)

try:
    import cv2
    HAS_CV2 = True
except ImportError:
    HAS_CV2 = False

try:
    from core.network import HAS_SERIAL
except ImportError:
    HAS_SERIAL = False

__all__ = ['FaceMode']


class FaceMode:
    """单目深度 → 体素点云模式."""

    def __init__(self, app):
        self.app = app
        self._face_engine = None
        self._face_running = False
        self._face_frame_n = 0
        self._face_xform = {}

    @property
    def face_engine(self):
        if self._face_engine is None:
            from engine.face_depth import FaceDepthEngine
            self._face_engine = FaceDepthEngine(grid_size=64)
        return self._face_engine

    def build_panel(self, parent):
        p = parent
        ttk.Label(p, text="单目深度 → 体素模式", font=('', 12, 'bold')).pack(anchor=tk.W, pady=(8, 4))

        # ── Start/Stop ──
        g1 = ttk.Frame(p); g1.pack(fill=tk.X, pady=4)
        self.btn_face_run = ttk.Button(g1, text="▶ 启动", command=self._face_start)
        self.btn_face_run.pack(side=tk.LEFT, padx=2)
        self.btn_face_stop_btn = ttk.Button(g1, text="⏹ 停止", command=self._face_stop, state=tk.DISABLED)
        self.btn_face_stop_btn.pack(side=tk.LEFT, padx=2)
        self.face_fps_var = tk.StringVar(value="--")
        ttk.Label(g1, textvariable=self.face_fps_var, foreground='#0078d4',
                  font=('Consolas', 10)).pack(side=tk.LEFT, padx=12)

        # ── Camera preview ──
        self.face_preview_canvas = tk.Canvas(p, bg=FACE_RENDER_FACE_CROP_BG, height=120,
                                             highlightthickness=1, highlightbackground='#333')
        self.face_preview_canvas.pack(fill=tk.X, pady=(4, 8))

        # ── Capture source ──
        g1b = ttk.Frame(p); g1b.pack(fill=tk.X, pady=2)
        self.face_source_var = tk.StringVar(value=FACE_SOURCE_DEFAULT)
        ttk.Radiobutton(g1b, text="摄像头", variable=self.face_source_var,
                        value='camera', command=self._face_on_source_change).pack(side=tk.LEFT, padx=2)
        ttk.Radiobutton(g1b, text="屏幕截图", variable=self.face_source_var,
                        value='screen', command=self._face_on_source_change).pack(side=tk.LEFT, padx=2)
        self.btn_face_region = ttk.Button(g1b, text="框选区域", command=self._face_select_region)
        self.face_mirror_var = tk.BooleanVar(value=FACE_MIRROR_DEFAULT)
        ttk.Checkbutton(g1b, text="水平镜像", variable=self.face_mirror_var).pack(side=tk.LEFT, padx=(12, 0))

        # ── Z-flip + 通道顺序 + Crop ──
        g2a = ttk.Frame(p); g2a.pack(fill=tk.X, pady=4)
        self.face_flip_z_var = tk.BooleanVar(value=FACE_FLIP_Z_DEFAULT)
        ttk.Checkbutton(g2a, text="Z轴翻转", variable=self.face_flip_z_var).pack(side=tk.LEFT)
        ttk.Label(g2a, text="  发送通道:").pack(side=tk.LEFT)
        self.face_channel_var = tk.StringVar(value=FACE_CHANNEL_ORDER_DEFAULT)
        ttk.Entry(g2a, textvariable=self.face_channel_var, width=5,
                  font=('Consolas', 9)).pack(side=tk.LEFT, padx=(2, 0))
        # ── 点云滤波器 (飞点去除): 开关 + 阈值滑条 ──
        g2d = ttk.Frame(p); g2d.pack(fill=tk.X, pady=2)
        self.face_denoise_on_var = tk.BooleanVar(value=FACE_DENOISE_ENABLED_DEFAULT)
        ttk.Checkbutton(g2d, text="点云滤波器", variable=self.face_denoise_on_var).pack(side=tk.LEFT)
        ttk.Label(g2d, text="阈值:", font=('', 9)).pack(side=tk.LEFT, padx=(8, 4))
        lo, hi = FACE_DENOISE_THRESHOLD_RANGE
        self.face_denoise_var = tk.DoubleVar(value=FACE_DENOISE_THRESHOLD_DEFAULT)
        den_scl = ttk.Scale(g2d, from_=lo, to=hi, variable=self.face_denoise_var,
                            length=140, orient=tk.HORIZONTAL)
        den_scl.pack(side=tk.LEFT, fill=tk.X, expand=True)
        den_ent = ttk.Entry(g2d, width=6, font=('Consolas', 9))
        den_ent.pack(side=tk.RIGHT, padx=(2, 0))
        den_ent.insert(0, f"{FACE_DENOISE_THRESHOLD_DEFAULT:.3f}")

        def _sync_den(*_a):
            den_ent.delete(0, tk.END)
            den_ent.insert(0, f"{self.face_denoise_var.get():.3f}")

        def _on_den_enter(_e):
            try:
                v = float(den_ent.get())
                v = max(lo, min(hi, v))
                self.face_denoise_var.set(v)
            except ValueError:
                pass

        self.face_denoise_var.trace_add('write', _sync_den)
        den_ent.bind('<Return>', _on_den_enter)
        den_ent.bind('<FocusOut>', _on_den_enter)
        g2 = ttk.Frame(p); g2.pack(fill=tk.X, pady=2)
        ttk.Label(g2, text="裁剪:").pack(side=tk.LEFT)
        self.face_crop_var = tk.StringVar(value=FACE_CROP_DEFAULT)
        for txt, val in [("无裁剪", 'none'), ("上半身", 'upper_body'), ("仅人脸", 'face')]:
            ttk.Radiobutton(g2, text=txt, variable=self.face_crop_var, value=val).pack(side=tk.LEFT, padx=4)

        # ── Stream + Send (Serial 流式使用共享面板的"串口流式"按钮) ──
        g3 = ttk.Frame(p); g3.pack(fill=tk.X, pady=4)
        self.face_stream_var = tk.BooleanVar(value=FACE_TCP_STREAM_DEFAULT)
        ttk.Checkbutton(g3, text="TCP", variable=self.face_stream_var).pack(side=tk.LEFT)
        ttk.Button(g3, text="SSH发送", command=self._face_send_ssh).pack(side=tk.RIGHT, padx=2)

        # ── Transform sliders ──
        ttk.Label(p, text="体素变换", font=('', 10, 'bold')).pack(anchor=tk.W, pady=(8, 2))
        self._face_xform = {}
        for name, lo, hi, default, fmt in FACE_SLIDERS:
            row_frame = ttk.Frame(p); row_frame.pack(fill=tk.X, pady=1)
            ttk.Label(row_frame, text=name, font=('', 9), width=7).pack(side=tk.LEFT, padx=(0, 4))
            var = tk.DoubleVar(value=default)
            self._face_xform[name.lower()] = var
            ttk.Scale(row_frame, from_=lo, to=hi, variable=var, length=160,
                      orient=tk.HORIZONTAL).pack(side=tk.LEFT, fill=tk.X, expand=True)
            ent = ttk.Entry(row_frame, width=5, font=('', 8))
            ent.pack(side=tk.RIGHT, padx=(2, 0))
            ent.insert(0, str(default))

            def mk_cb(e=ent, v=var, f=fmt):
                def on_slider(*a):
                    e.delete(0, tk.END)
                    e.insert(0, f"{v.get():.1f}" if f == "float" else f"{int(v.get())}")
                def on_entry(event, ev=e, vr=v, fl=lo, fh=hi, ff=fmt):
                    try:
                        val = float(ev.get())
                        val = max(fl, min(fh, val))
                        vr.set(val)
                    except ValueError:
                        pass
                v.trace_add('write', on_slider)
                e.bind('<Return>', on_entry)
                e.bind('<FocusOut>', on_entry)
                on_slider()
            mk_cb()

        self.face_status_var = tk.StringVar(value="就绪 — 点击「启动」")
        ttk.Label(p, textvariable=self.face_status_var, foreground='#888',
                  font=('', 8)).pack(anchor=tk.W, pady=(6, 0))

    # ═══════════════════════════════════════════════════════════════════
    # Lifecycle
    # ═══════════════════════════════════════════════════════════════════

    def _face_preload_models(self):
        """后台预加载 ML 模型 (模式切换时调用)."""
        try:
            skip_mp = (self.face_crop_var.get() == 'none')
            self.face_engine.init_models(
                skip_face_detection=skip_mp,
                progress_cb=lambda p, m: self.app.root.after(0,
                    lambda p=p, m=m: self.face_status_var.set(f"Loading: {m} ({p}%)")))
            self.app.root.after(0, lambda: self.face_status_var.set(
                "Models loaded — camera/screen ready, click Start"))
        except Exception as e:
            import traceback
            traceback.print_exc()
            self.app.root.after(0, lambda e=e: self.face_status_var.set(f"Preload failed: {e}"))

    def _face_start(self):
        self.btn_face_run.configure(state=tk.DISABLED)
        src = self.face_source_var.get()
        if src == 'screen':
            if getattr(self.face_engine, '_screen_region', None) is None:
                self.face_status_var.set("Select screen region first")
                self.btn_face_run.configure(state=tk.NORMAL)
                return
            self.face_engine._use_screen = True
        else:
            self.face_status_var.set("Opening camera...")
            self.app.root.update()
            if not self.face_engine.open_camera():
                self.face_status_var.set("ERROR: No camera — check if another app is using it")
                self.btn_face_run.configure(state=tk.NORMAL)
                return

        # 保持 matplotlib 3D 预览可见，不切换到 face canvas
        self.app._show_mpl_canvas()

        if self.face_engine._loaded:
            self._start_loop()
        else:
            self.face_status_var.set("Loading models...")
            threading.Thread(target=self._face_init_thread, daemon=True).start()

    def _face_init_thread(self):
        try:
            skip_mp = (self.face_crop_var.get() == 'none')
            self.face_engine.init_models(
                skip_face_detection=skip_mp,
                progress_cb=lambda p, m: self.app.root.after(0,
                    lambda p=p, m=m: self.face_status_var.set(f"{m} ({p}%)")))
        except Exception as e:
            import traceback
            traceback.print_exc()
            self.app.root.after(0, lambda e=e: self.face_status_var.set(f"ERROR: {e}"))
            self.app.root.after(0, lambda: self.btn_face_run.configure(state=tk.NORMAL))
            return
        # init_models 可能因预加载线程(_loading=True)而提前返回,
        # 此时模型尚未就绪 → 轮询等待加载完成后再启动循环
        self._check_loaded_and_start()

    def _check_loaded_and_start(self):
        if self.face_engine._loaded:
            self._start_loop()
        elif getattr(self.face_engine, '_loading', False):
            self.face_status_var.set("Waiting for models...")
            self.app.root.after(500, self._check_loaded_and_start)
        else:
            self.face_status_var.set("ERROR: Model loading failed")
            self.btn_face_run.configure(state=tk.NORMAL)

    def _start_loop(self):
        """启动采集+预览循环 (使用 matplotlib 3D 预览)."""
        self._face_running = True
        self.btn_face_stop_btn.configure(state=tk.NORMAL)
        self.face_status_var.set("Running — use mouse to rotate 3D view")
        self.app.root.after(10, self._face_loop)

    def _face_stop(self):
        self._face_running = False
        self.face_engine.close_camera()
        self.btn_face_run.configure(state=tk.NORMAL)
        self.btn_face_stop_btn.configure(state=tk.DISABLED)
        self.face_status_var.set("已停止")
        self.face_fps_var.set("--")
        # 恢复 matplotlib 预览
        self.app._show_mpl_canvas()

    # ═══════════════════════════════════════════════════════════════════
    # Main Loop
    # ═══════════════════════════════════════════════════════════════════

    def _face_loop(self):
        if not self._face_running:
            return
        t0 = time.perf_counter()
        try:
            crop = self.face_crop_var.get()
            density = int(self._face_xform['density'].get())
            zdepth = int(self._face_xform['zdepth'].get())
            mirror = self.face_mirror_var.get()

            pts = self.face_engine.capture_and_voxelize(
                crop_mode=crop, density=density, zdepth=zdepth, mirror=mirror)

            fbgr = self.face_engine._latest_bgr
            if pts is not None and len(pts) > 0:
                # Step 1.5: 飞点去除 (基于邻域平均距离, 变换前)
                if self.face_denoise_on_var.get():
                    pts = self._denoise_points(pts, threshold=self.face_denoise_var.get())
                # ── Step 2: apply transforms ──
                pts = self._apply_xform(pts)
                # Z-flip applied per send-path, preview stays unflipped
                self.app._full_points = pts
                self._face_frame_n += 1

                refresh_n = max(1, int(self._face_xform['refresh'].get()))

                # 摄像机预览
                if self._face_frame_n % refresh_n == 0 and fbgr is not None and fbgr.size > 0:
                    from PIL import Image, ImageTk
                    cw_pv = max(self.face_preview_canvas.winfo_width(), 100)
                    ch_pv = max(self.face_preview_canvas.winfo_height(), 80)
                    fbgr_rgb = cv2.cvtColor(fbgr, cv2.COLOR_BGR2RGB)
                    scale = min(cw_pv / fbgr.shape[1], ch_pv / fbgr.shape[0])
                    fbgr_small = cv2.resize(fbgr_rgb, (int(fbgr.shape[1] * scale), int(fbgr.shape[0] * scale)))
                    self._face_tk_img = ImageTk.PhotoImage(Image.fromarray(fbgr_small))
                    self.face_preview_canvas.delete('all')
                    self.face_preview_canvas.create_image(cw_pv // 2, ch_pv // 2,
                                                          image=self._face_tk_img, anchor='center')

                # matplotlib 3D 预览
                if self._face_frame_n % refresh_n == 0:
                    self.app._update_preview_for_mode()

                dt_total = time.perf_counter() - t0
                detected = getattr(self.face_engine, '_face_detected', False)
                d = int(self._face_xform['density'].get())
                self.face_fps_var.set(f"FPS: {1/dt_total:.1f} | D={d} | {len(pts):,}pts | {'OK' if detected else 'no face'}")

                # ── TCP streaming (Z-flip + G↔B swap + SendScale on copy) ──
                if self.face_stream_var.get():
                    send_pts = self._prepare_send_pts(pts)
                    vox = self.face_engine.pointcloud_to_voxels(send_pts, 64)
                    if len(vox) > 0:
                        self.app.tcp_sender.host = self.app.host_var.get()
                        self.app.tcp_sender.port = self.app.port_var.get()
                        threading.Thread(target=lambda v=vox.copy(): self._tcp_send_safe(v), daemon=True).start()

                # ── Serial streaming (Z-flip + G↔B swap + SendScale on copy) ──
                if self.app._serial_streaming and HAS_SERIAL:
                    if not self.app._serial_send_busy:
                        send_pts2 = self._prepare_send_pts(pts)
                        vox = self.face_engine.pointcloud_to_voxels(send_pts2, 64)
                        if len(vox) > 0:
                            self.app._serial_send_busy = True
                            self.app.serial_sender.port = self.app.serial_port_var.get()
                            self.app.serial_sender.baudrate = self.app.serial_baud_var.get()
                            # 同步共享面板按钮状态
                            if not self.app._serial_streaming:
                                self.app._serial_streaming = True
                                self.app.serial_stream_btn.configure(text="停止串口流")
                                self.app.conn_status_var.set("串口流式发送中...")
                                self.app.conn_status_label.configure(foreground='orange')

                            def _do(v=vox.copy()):
                                try:
                                    self.app.serial_sender.send(v)
                                except Exception as e:
                                    self.app.root.after(0, lambda e=e: print(f"Face serial fail: {e}"))
                                finally:
                                    self.app._serial_send_busy = False
                            threading.Thread(target=_do, daemon=True).start()
            else:
                dt_total = time.perf_counter() - t0
                self.face_fps_var.set(f"FPS: {1/dt_total:.1f} | 无数据" if dt_total > 0 else "--")
        except Exception as e:
            import traceback
            traceback.print_exc()
            self.face_status_var.set(f"Error: {e}")

        if self._face_running:
            self.app.root.after(10, self._face_loop)

    def _apply_xform(self, pts):
        if pts is None or len(pts) == 0:
            return pts
        xf = self._face_xform
        s = xf['scale'].get()
        roll = np.radians(xf['roll'].get())
        pitch = np.radians(xf['pitch'].get())
        yaw = np.radians(xf['yaw'].get())
        tx = xf['tx'].get() / 64.0
        ty = xf['ty'].get() / 64.0
        tz = xf['tz'].get() / 64.0

        x = pts[:, 0].astype(np.float32) * s
        y = pts[:, 1].astype(np.float32) * s
        z = pts[:, 2].astype(np.float32) * s

        # Initial orient
        x, y, z = -x, z - 0.45, y + 0.44

        # Roll
        cr, sr = np.cos(roll), np.sin(roll)
        y1 = y * cr - z * sr; z1 = y * sr + z * cr; y, z = y1, z1
        # Pitch
        cp, sp = np.cos(pitch), np.sin(pitch)
        x1 = x * cp + z * sp; z1 = -x * sp + z * cp; x, z = x1, z1
        # Yaw
        cy, sy = np.cos(yaw), np.sin(yaw)
        x1 = x * cy - y * sy; y1 = x * sy + y * cy; x, y = x1, y1

        x += tx; y += ty; z += tz
        return np.column_stack([x, y, z, pts[:, 3], pts[:, 4], pts[:, 5]])

    def _denoise_points(self, pts, threshold=0.04):
        """飞点去除: 基于 3D 邻域平均距离。

        单目深度点云位于固定像素网格上, 相邻像素在 3D 中也相邻, 只是深度不同。
        对每个有效点计算其与 8 邻域有效点的平均欧氏距离:
          - 平坦/缓坡表面: 邻居深度接近, 平均距离 ≈ 像素间距(很小)
          - 飞点(深度离群): 邻居深度差异大, 平均距离远大于阈值
        平均距离 > threshold 的点视为飞点剔除; 无有效邻居的孤立点也剔除。
        threshold: 归一化3D空间中的最大允许平均距离(越小越激进)。
        """
        if pts is None or len(pts) < 10:
            return pts

        engine = self.face_engine
        keep = getattr(engine, '_last_keep', None)
        Z = getattr(engine, '_last_Z', None)
        if keep is None or Z is None or not keep.any():
            return pts
        spacing = float(getattr(engine, '_last_spacing', 0.0))
        if spacing <= 0:
            return pts

        H, W = keep.shape
        # 无效像素置 NaN, 距离计算自动跳过
        Zv = np.where(keep, Z, np.float32(np.nan))
        dist_sum = np.zeros((H, W), dtype=np.float32)
        cnt = np.zeros((H, W), dtype=np.int32)

        # 8 邻域: XY 偏移是固定像素间距的整数倍, 只算深度差 dz
        for dr in (-1, 0, 1):
            for dc in (-1, 0, 1):
                if dr == 0 and dc == 0:
                    continue
                r_src = slice(max(0, -dr), min(H, H - dr))
                c_src = slice(max(0, -dc), min(W, W - dc))
                r_dst = slice(max(0, dr), min(H, H + dr))
                c_dst = slice(max(0, dc), min(W, W + dc))

                dz = Zv[r_src, c_src] - Zv[r_dst, c_dst]
                xy = spacing * (dr * dr + dc * dc) ** 0.5
                d = np.hypot(dz, xy)
                valid = ~np.isnan(d)
                dist_sum[r_dst, c_dst] += np.where(valid, d, np.float32(0.0))
                cnt[r_dst, c_dst] += valid.astype(np.int32)

        # 平均距离 = 总距离 / 有效邻居数
        mean_dist = np.divide(dist_sum, cnt, out=np.zeros_like(dist_sum), where=cnt > 0)

        md_flat = mean_dist.ravel()[keep.ravel()]
        cnt_flat = cnt.ravel()[keep.ravel()]
        keep_pts = (cnt_flat > 0) & (md_flat <= threshold)
        return pts[keep_pts]

    def _prepare_send_pts(self, pts):
        """复制点云并应用发送专属变换: Z-flip + 通道重排 + SendScale.

        预览点云不受影响 —— 仅在发送到树莓派时调用。
        通道顺序: 用户输入 "rgb"/"bgr"/"brg" 等, 指定发送时 R/G/B 通道的排列。
        SendScale 以点云中心为原点缩放 XYZ: >1拉大间隙, <1压缩, =1不变。
        """
        send_pts = pts.copy()
        if self.face_flip_z_var.get():
            send_pts[:, 2] = 1.0 - send_pts[:, 2]
        # 通道重排: 点云列为 [x,y,z, R,G,B], 索引 3=R, 4=G, 5=B
        ch_order = self.face_channel_var.get().strip().lower()
        if ch_order != "rgb" and len(ch_order) == 3:
            ch_map = {'r': 3, 'g': 4, 'b': 5}
            try:
                src_cols = [ch_map[c] for c in ch_order]
                send_pts[:, 3:6] = send_pts[:, src_cols].copy()
            except (KeyError, IndexError):
                pass  # 无效输入, 保持原始 rgb 顺序
        scl = self._face_xform.get('sendscl')
        if scl is not None:
            scale_val = scl.get()
            if abs(scale_val - 1.0) > 1e-6:
                send_pts[:, 0] *= scale_val
                send_pts[:, 1] *= scale_val
                send_pts[:, 2] = (send_pts[:, 2] - 0.5) * scale_val + 0.5
        return send_pts

    def _tcp_send_safe(self, vox):
        try:
            self.app.tcp_sender.send(vox)
        except Exception:
            pass

    def _face_send_ssh(self):
        pts = self.app._full_points
        if pts is None or len(pts) == 0:
            self.face_status_var.set("无点云数据可发送")
            return
        send_pts = self._prepare_send_pts(pts)
        vox = self.face_engine.pointcloud_to_voxels(send_pts, 64)
        if len(vox) == 0:
            self.face_status_var.set("体素转换为空")
            return
        threading.Thread(target=self._face_ssh_thread, args=(vox,), daemon=True).start()

    def _face_ssh_thread(self, pts):
        try:
            self.app.root.after(0, lambda: self.face_status_var.set("SSH: 传输中..."))
            self.app.ssh_sender.host = self.app.ssh_host_var.get()
            self.app.ssh_sender.port = self.app.ssh_port_var.get()
            self.app.ssh_sender.username = self.app.ssh_user_var.get()
            self.app.ssh_sender.password = self.app.ssh_pass_var.get()
            self.app.ssh_sender.remote_path = self.app.ssh_path_var.get()
            self.app.ssh_sender.send(pts, filename="face_depth",
                progress_callback=lambda p, m: self.app.root.after(
                    0, lambda: self.face_status_var.set(f"SSH: {m} ({p}%)")))
            self.app.root.after(0, lambda: self.face_status_var.set(f"SSH完成: {len(pts):,}体素"))
        except Exception as e:
            self.app.root.after(0, lambda e=e: self.face_status_var.set(f"SSH失败: {e}"))

    def _face_select_region(self):
        was_running = self._face_running
        self._face_running = False
        saved_geo = self.app.root.geometry()
        self.app.root.update()

        from ctypes import windll
        user32 = windll.user32
        phys_w = user32.GetSystemMetrics(0)
        phys_h = user32.GetSystemMetrics(1)

        sel = tk.Toplevel(self.app.root)
        sel.overrideredirect(True); sel.attributes('-alpha', 0.25); sel.attributes('-topmost', True)
        sel.geometry(f"{phys_w}x{phys_h}+0+0"); sel.configure(bg='black')
        sel.lift(); sel.focus_force()

        canvas = tk.Canvas(sel, bg='black', highlightthickness=0)
        canvas.pack(fill=tk.BOTH, expand=True)
        canvas.create_text(phys_w // 2, phys_h // 3,
            text=f"Drag to select screen region ({phys_w}x{phys_h})\nRelease to confirm, ESC to cancel",
            fill='white', font=('Arial', 20, 'bold'))

        prev = getattr(self.face_engine, '_screen_region', None)
        if prev:
            canvas.create_rectangle(prev['left'], prev['top'],
                prev['left'] + prev['width'], prev['top'] + prev['height'],
                outline='#ffff00', width=2, dash=(3, 2))

        result, start, rect = [], [None, None], [None]

        def on_press(e):
            start[0], start[1] = e.x, e.y
        def on_drag(e):
            if rect[0]: canvas.delete(rect[0])
            rect[0] = canvas.create_rectangle(start[0], start[1], e.x, e.y,
                                              outline='#00ff00', width=3, dash=(5, 3))
        def on_release(e):
            x0, x1 = min(start[0], e.x), max(start[0], e.x)
            y0, y1 = min(start[1], e.y), max(start[1], e.y)
            if x1 - x0 > 30 and y1 - y0 > 30:
                r = {'left': x0, 'top': y0, 'width': x1 - x0, 'height': y1 - y0}
                result.append(r)
                self.face_engine._screen_region = r
                self.face_engine.open_screen_capture(r)
                self.face_status_var.set(f"Screen: {x0},{y0} {x1 - x0}x{y1 - y0}")
                if not was_running:
                    self.face_status_var.set("Screen ready — click Start")
            sel.destroy()

        canvas.bind('<ButtonPress-1>', on_press)
        canvas.bind('<B1-Motion>', on_drag)
        canvas.bind('<ButtonRelease-1>', on_release)
        sel.bind('<Escape>', lambda e: sel.destroy())
        self.app.root.wait_window(sel)
        self.app.root.geometry(saved_geo)

        if was_running:
            self._face_running = True
            self.app.root.after(50, self._face_loop)

    def _face_on_source_change(self):
        if self.face_source_var.get() == 'screen':
            self.btn_face_region.pack(side=tk.LEFT, padx=4)
            self.face_engine._use_screen = True
            if self.face_engine.cap:
                self.face_engine.close_camera()
        else:
            self.btn_face_region.pack_forget()
            self.face_engine._use_screen = False

    def _log(self, msg):
        if hasattr(self.app, '_text_mode') and hasattr(self.app._text_mode, 'status_log'):
            self.app._text_mode._log(msg)

    def get_send_points(self):
        pts = self.app._full_points
        if pts is None or len(pts) == 0:
            messagebox.showwarning("No data", "Start face depth first")
            return None
        send_pts = self._prepare_send_pts(pts)
        return self.face_engine.pointcloud_to_voxels(send_pts, 64)

    def cleanup(self):
        self._face_stop()
        # 同步关闭共享面板的串口流式状态
        if self.app._serial_streaming:
            self.app._serial_streaming = False
            self.app._serial_send_busy = False
            self.app.serial_sender.close()
            self.app.serial_stream_btn.configure(text="串口流式")
            self.app.conn_status_var.set("就绪")
            self.app.conn_status_label.configure(foreground='gray')
        self._face_engine = None
