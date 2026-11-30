#!/usr/bin/env python3
"""
engine/face_depth.py — FaceDepthEngine: 单目深度估计 → 体素点云
=================================================================

使用 Depth-Anything-V2 (HuggingFace transformers) + MediaPipe 人脸检测，
实时从摄像头或屏幕截图生成 RGB-D 连续点云，并转换为 (N,4) uint8 体素格式。

工作流程:
  1. 采集帧 (cv2 摄像头 / mss 屏幕截图)
  2. MediaPipe 人脸检测 → 裁剪区域 (face/upper_body/none)
  3. Depth-Anything-V2 单目深度估计
  4. 深度+RGB → 连续 (N,6) 点云 [x,y,z,r,g,b]
  5. 连续点云 → (N,4) uint8 [x,y,z,rgb332] 体素 (静态方法)

特性:
  - 支持 DSHOW/MSMF 摄像头后端，自动探测可用设备
  - 可选屏幕截图模式 (mss)
  - 深度稳定器 (可选 FaceDepthStabilizer，用于时域 EMA 平滑)
  - 降采样控制 (density 参数)
  - 深度范围控制 (zdepth 参数)

依赖:
  pip install numpy opencv-python torch mediapipe transformers Pillow mss

配置来源:
  from voxel_slicer_config import (
      FACE_MIN_DETECTION_CONFIDENCE, FACE_DOWNSCALE_MAX_SIDE, FACE_CAMERA_MAX_INDEX
  )
"""

import os
import sys
import time
import numpy as np

# ═══════════════════════════════════════════════════════════════════════════
# Fix mediapipe + protobuf 3.x/4.x/5.x compatibility:
# protobuf 4.x removed GetPrototype, 5.x removed GetMessageClass too.
# MediaPipe still calls GetPrototype → monkey-patch for all versions.
# ═══════════════════════════════════════════════════════════════════════════
if "PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION" not in os.environ:
    os.environ["PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION"] = "python"
try:
    from google.protobuf import symbol_database as _sd

    def _safe_GetPrototype(self, descriptor):
        """Resolve message class from descriptor (protobuf 3.x/4.x/5.x)."""
        # protobuf 5.x: descriptor has _concrete_class
        if hasattr(descriptor, '_concrete_class') and descriptor._concrete_class is not None:
            return descriptor._concrete_class
        # protobuf 4.x: SymbolDatabase.GetMessageClass
        if hasattr(self, 'GetMessageClass'):
            return self.GetMessageClass(descriptor)
        # protobuf 3.x fallback
        raise AttributeError(
            "Cannot resolve message class. "
            "Try: pip install protobuf==3.20.3")

    if not hasattr(_sd.SymbolDatabase, 'GetPrototype'):
        _sd.SymbolDatabase.GetPrototype = _safe_GetPrototype

    from google.protobuf import message_factory as _mf
    if not hasattr(_mf.MessageFactory, 'GetPrototype'):
        _mf.MessageFactory.GetPrototype = _safe_GetPrototype
except Exception:
    pass

import cv2

# ── 深度估计 / 人脸检测 (按需加载) ──
try:
    import torch
    HAS_TORCH = True
except ImportError:
    HAS_TORCH = False

try:
    import mediapipe as mp
    HAS_MEDIAPIPE = True
except ImportError:
    HAS_MEDIAPIPE = False

try:
    from transformers import AutoImageProcessor, AutoModelForDepthEstimation
    HAS_TRANSFORMERS = True
except ImportError:
    HAS_TRANSFORMERS = False

# ── 可选: 深度稳定器 (时域平滑) ──
try:
    from depth_stabilizer import FaceDepthStabilizer
    HAS_STABILIZER = True
except ImportError:
    HAS_STABILIZER = False

from voxel_slicer_config import (
    FACE_MIN_DETECTION_CONFIDENCE,
    FACE_DOWNSCALE_MAX_SIDE,
    FACE_CAMERA_MAX_INDEX,
    FACE_BLACK_THRESHOLD,
    NN_MODELS_DIR,
)


class FaceDepthEngine:
    """实时单目深度估计, 输出 (N,4) uint8 [x,y,z,rgb332] 体素格式."""

    def __init__(self, grid_size=64):
        self.grid_size = grid_size
        self._loaded = False
        self._loading = False
        self.cap = None
        self._points = None
        self._latest_bgr = None
        self._latest_depth = None
        self._latest_face_crop = None
        self._stabilizer = None
        self._use_screen = False
        self._screen_region = None
        self._screen_sct = None
        self._face_detected = False

    # ── 模型初始化 ─────────────────────────────────────────────────────

    def init_models(self, progress_cb=None, skip_face_detection=False):
        """初始化 Depth-Anything-V2 + 可选 MediaPipe 模型.

        Args:
            progress_cb: 可选回调 progress_cb(percent, message)
            skip_face_detection: 为 True 时跳过 MediaPipe 人脸检测，
                                 适用于 'none' 裁剪模式 (全图深度估计)。
        """
        if self._loaded:
            return
        if getattr(self, '_loading', False):
            return  # another thread is loading
        self._loading = True
        try:
            self._init_models_impl(progress_cb, skip_face_detection)
        finally:
            self._loading = False

    def _ensure_mediapipe(self):
        """按需加载 MediaPipe (用户从 'none' 切换到人脸裁剪模式时调用)."""
        if self._detector is not None:
            return
        if not HAS_MEDIAPIPE:
            raise ImportError("mediapipe not installed. pip install mediapipe")
        self._detector = mp.solutions.face_detection.FaceDetection(
            model_selection=1,
            min_detection_confidence=FACE_MIN_DETECTION_CONFIDENCE,
        )
        print("[FaceDepth] MediaPipe loaded on demand")

    def _init_models_impl(self, progress_cb=None, skip_face_detection=False):
        """实际模型加载实现."""
        if not HAS_TORCH:
            raise ImportError("PyTorch not installed. pip install torch")
        if not HAS_TRANSFORMERS:
            raise ImportError("transformers not installed. pip install transformers")

        if progress_cb:
            progress_cb(10, "Depth Anything V2...")

        model_id = "depth-anything/Depth-Anything-V2-Small-hf"
        self._device = "cuda" if torch.cuda.is_available() else "cpu"
        # 可选离线缓存: 设置了 LUMORA_MODELS_DIR 且目录存在时，优先用它作为 HF_HOME，
        # 避免重复下载；否则使用 transformers 默认缓存 (~/.cache/huggingface)。
        if NN_MODELS_DIR and os.path.isdir(NN_MODELS_DIR):
            os.environ.setdefault("HF_HOME", NN_MODELS_DIR)
        # 先读本地缓存 (离线秒启), 本地没有再在线下载
        for local_only in (True, False):
            try:
                self._processor = AutoImageProcessor.from_pretrained(
                    model_id, local_files_only=local_only)
                self._depth_model = AutoModelForDepthEstimation.from_pretrained(
                    model_id,
                    torch_dtype=torch.float16 if self._device == "cuda" else torch.float32,
                    local_files_only=local_only,
                ).to(self._device)
                if not local_only:
                    print("[FaceDepth] Downloaded model from HuggingFace")
                break
            except Exception as e:
                if local_only:
                    print(f"[FaceDepth] Local cache miss ({e}), downloading...")
                    continue
                raise  # 在线下载也失败 → 报错
        self._depth_model.eval()

        if skip_face_detection:
            self._detector = None  # 按需延迟加载
            print("[FaceDepth] MediaPipe skipped (crop_mode='none'), will load on demand")
        else:
            if not HAS_MEDIAPIPE:
                raise ImportError("mediapipe not installed. pip install mediapipe")
            if progress_cb:
                progress_cb(40, "MediaPipe...")
            self._detector = mp.solutions.face_detection.FaceDetection(
                model_selection=1,
                min_detection_confidence=FACE_MIN_DETECTION_CONFIDENCE,
            )

        if HAS_STABILIZER:
            self._stabilizer = FaceDepthStabilizer(ema_alpha=0.3)

        if progress_cb:
            progress_cb(100, "Ready")

        self._loaded = True
        print(f"[FaceDepth] loaded on {self._device}"
              + (" (no face detection)" if skip_face_detection else ""))

    # ── 摄像头 / 屏幕采集 ──────────────────────────────────────────────

    def open_camera(self, camera_id=0):
        """打开摄像头 (DSHOW → MSMF 回退).

        Returns:
            bool: 成功打开摄像头
        """
        if self.cap is not None and self.cap.isOpened():
            return True

        if "OPENCV_LOG_LEVEL" not in os.environ:
            os.environ["OPENCV_LOG_LEVEL"] = "ERROR"
        # Block obsensor from probing — it locks camera resources away from DSHOW/MSMF
        if "OPENCV_VIDEOIO_PRIORITY_DSHOW" not in os.environ:
            os.environ["OPENCV_VIDEOIO_PRIORITY_DSHOW"] = "1"

        print("[FaceDepth] Scanning for cameras (DSHOW only, obsensor blocked)...")
        # DSHOW only — obsensor is blocked, no more "camera index out of range"
        for cid in range(FACE_CAMERA_MAX_INDEX):
            cap = cv2.VideoCapture(cid, cv2.CAP_DSHOW)
            if not cap.isOpened():
                cap.release()
                continue
            if self._cam_try_read(cap, cid, "DSHOW"):
                return True
            cap.release()

        print("[FaceDepth] DSHOW: no working camera. Trying MSMF...")
        for cid in range(3):
            cap = cv2.VideoCapture(cid, cv2.CAP_MSMF)
            if not cap.isOpened():
                cap.release()
                continue
            if self._cam_try_read(cap, cid, "MSMF"):
                return True
            cap.release()

        print("[FaceDepth] No camera accessible.")
        print("  -> Open Windows 'Camera' app to verify the hardware works.")
        print("  -> If Camera app works but OpenCV fails, OpenCV build is broken.")
        print("     Fix: pip uninstall opencv-python && pip install opencv-python")
        print("  -> Use screen capture mode as workaround.")
        return False

    def _cam_try_read(self, cap, cid, backend_name):
        """尝试从已打开的 capture 读取有效帧。成功返回 True."""
        for _ in range(20):
            ret, frame = cap.read()
            if ret and frame is not None and frame.size > 0 and frame.max() > 0:
                w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
                h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
                print(f"[FaceDepth] Camera {cid} ({backend_name}): {w}x{h}")
                self.cap = cap
                return True
        return False

    def open_screen_capture(self, region):
        """使用屏幕截图替代摄像头.

        Args:
            region: mss 区域字典, 如 {"top": 0, "left": 0, "width": 640, "height": 480}

        Returns:
            bool: True
        """
        import mss
        self._screen_sct = mss.MSS()
        self._screen_region = region
        self._use_screen = True
        return True

    def close_camera(self):
        """释放摄像头资源."""
        if self.cap is not None:
            try:
                self.cap.release()
            except Exception:
                pass
            self.cap = None
        self._use_screen = False

    # ── 采集 + 深度估计 + 体素化 ────────────────────────────────────────

    def capture_and_voxelize(self, crop_mode='upper_body', density=3,
                             zdepth=41, mirror=True):
        """一帧捕获+深度估计 → 连续点云 (N,6) [x,y,z,r,g,b].

        Args:
            crop_mode: 'face' | 'upper_body' | 'none'
            density: 降采样步长 (1=全分辨率, 越大越快/越稀疏)
            zdepth: Z深度范围参数
            mirror: 是否水平镜像摄像头画面

        Returns:
            (N,6) float32 ndarray [x, y, z, r, g, b] 连续点云, 或 None
        """
        if not self._loaded:
            return None

        if getattr(self, '_use_screen', False):
            # Screen capture mode
            import mss
            try:
                img = np.array(self._screen_sct.grab(self._screen_region))
                frame = cv2.cvtColor(img, cv2.COLOR_BGRA2BGR)
            except Exception:
                return None
        else:
            if self.cap is None:
                return None
            ret, frame = self.cap.read()
            if not ret:
                return None
            if mirror:
                frame = cv2.flip(frame, 1)

        self._latest_bgr = frame.copy()
        h, w = frame.shape[:2]

        # 人脸检测 — 'none' 模式直接跳过，使用全图
        face_detected = False
        if crop_mode == 'none':
            face_crop = frame  # 全图深度估计，不需人脸检测
        else:
            if self._detector is None:
                self._ensure_mediapipe()
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            dets = self._detector.process(rgb)
            if not dets.detections:
                # No face — use center crop as fallback
                sz = min(w, h) // 2
                cx_img, cy_img = w // 2, h // 2
                face_crop = frame[max(0, cy_img - sz // 2):min(h, cy_img + sz // 2),
                                 max(0, cx_img - sz // 2):min(w, cx_img + sz // 2)].copy()
            else:
                face_detected = True
                bb = dets.detections[0].location_data.relative_bounding_box
                bbox = (int(bb.xmin * w), int(bb.ymin * h),
                        int(bb.width * w), int(bb.height * h))
                face_crop = self._crop_region(frame, bbox, crop_mode)

        self._latest_face_crop = face_crop
        self._face_detected = face_detected

        # Downscale: max px to balance quality vs speed
        max_side = max(face_crop.shape[0], face_crop.shape[1])
        if max_side > FACE_DOWNSCALE_MAX_SIDE:
            s = FACE_DOWNSCALE_MAX_SIDE / max_side
            face_crop = cv2.resize(face_crop, None, fx=s, fy=s,
                                   interpolation=cv2.INTER_AREA)
        self._latest_face_crop = face_crop

        # 深度估计
        rgb_in = cv2.cvtColor(face_crop, cv2.COLOR_BGR2RGB)
        inputs = self._processor(images=rgb_in, return_tensors="pt")
        inputs = {k: v.to(self._device) for k, v in inputs.items()}
        with torch.amp.autocast('cuda', enabled=self._device == "cuda"):
            pred = self._depth_model(**inputs).predicted_depth
        pred = torch.nn.functional.interpolate(
            pred.unsqueeze(1),
            size=face_crop.shape[:2],
            mode="bilinear",
            align_corners=False,
        ).squeeze()
        raw_depth = pred.detach().cpu().numpy().astype(np.float32)
        self._latest_depth = raw_depth

        # Generate continuous point cloud (no grid constraint)
        self._points = self._depth_to_pointcloud(face_crop, raw_depth, density, zdepth)
        return self._points

    def _depth_to_pointcloud(self, bgr_crop, depth, density=3, zdepth=41):
        """RGB-D → (N,6) float32 [x,y,z, r,g,b] continuous point cloud.

        优化版：移除 Sobel 边缘滤波和百分位计算（原版每帧 ~50ms 开销），
        直接用子采样生成连续点云，由渲染器负责投影绘制。
        """
        h_img, w_img = depth.shape
        if bgr_crop.shape[:2] != (h_img, w_img):
            bgr_crop = cv2.resize(bgr_crop, (w_img, h_img))

        d = depth
        valid = d > 1e-6
        if not valid.any():
            return np.zeros((0, 6), dtype=np.float32)

        dmin, dmax = d[valid].min(), d[valid].max()
        if dmax - dmin < 1e-6:
            return np.zeros((0, 6), dtype=np.float32)

        disp_norm = (d - dmin) / (dmax - dmin)

        step = max(1, int(density))
        r_idx = np.arange(0, h_img, step)
        c_idx = np.arange(0, w_img, step)
        cc, rr = np.meshgrid(c_idx, r_idx)

        # Simple centering: use image center (fast, no np.where scan)
        cx_img = w_img / 2.0
        cy_img = h_img / 2.0

        # XY: centered, fills ~80% of normalized range
        norm_scale = 0.82 / max(w_img, h_img, 1)
        X_vals = (cc - cx_img) * norm_scale
        Y_vals = (cy_img - rr) * norm_scale

        # Z: continuous depth range
        z_range = max(1, zdepth) / 64.0
        z_center = 0.5
        z_near = z_center - z_range / 2
        z_far = z_center + z_range / 2
        Z_vals = (1.0 - disp_norm[::step, ::step]) * z_range + z_near

        # Filter valid XY (within view frustum)
        in_range = (X_vals > -0.6) & (X_vals < 0.6) & (Y_vals > -0.6) & (Y_vals < 0.6)
        valid_subsampled = valid[::step, ::step]
        # Filter black/dark background: skip pixels that produce invisible rgb332 voxels.
        # rgb332 encoding: R>>5|G>>5|B>>6. Non-zero needs R>=32 or G>=32 or B>=64.
        bgr_sub = bgr_crop[::step, ::step, :]
        has_color = (bgr_sub[:, :, 2] >= 32) | (bgr_sub[:, :, 1] >= 32) | (bgr_sub[:, :, 0] >= 64)
        keep = in_range & valid_subsampled & has_color
        self._last_keep = keep       # 供 2D 去噪使用
        self._last_step = step
        # 深度网格 + 相邻像素基线间距, 供飞点去噪(邻域平均距离)使用
        self._last_Z = Z_vals.astype(np.float32)
        self._last_spacing = float(norm_scale * step)
        if not keep.any():
            return np.zeros((0, 6), dtype=np.float32)

        Xf = X_vals[keep].astype(np.float32)
        Yf = Y_vals[keep].astype(np.float32)
        Zf = Z_vals[keep].astype(np.float32)

        # Colors (RGB from BGR input)
        clrs_flat = bgr_crop[::step, ::step, :].reshape(-1, 3)
        clrs = clrs_flat[keep.ravel()].astype(np.float32)

        return np.column_stack([Xf, Yf, Zf, clrs[:, 2], clrs[:, 1], clrs[:, 0]])  # BGR→RGB

    # ── 静态工具方法 ────────────────────────────────────────────────────

    @staticmethod
    def pointcloud_to_voxels(pts_xyzrgb, grid_size=64):
        """Continuous (N,6) [x,y,z,r,g,b] → (M,4) uint8 [x,y,z,rgb332].

        Args:
            pts_xyzrgb: (N,6) float32 连续点云 [x,y,z,r,g,b], 坐标归一化到 [-0.5, 0.5]
            grid_size: 体素网格边长 (默认 64)

        Returns:
            (M,4) uint8 ndarray [x, y, z, rgb332], 已去重
        """
        if pts_xyzrgb is None or len(pts_xyzrgb) == 0:
            return np.zeros((0, 4), dtype=np.uint8)

        gs = grid_size
        # Map normalized [-0.5, 0.5] to [0, gs-1]
        x = np.round((pts_xyzrgb[:, 0] + 0.5) * (gs - 1)).clip(0, gs - 1).astype(np.int32)
        y = np.round((pts_xyzrgb[:, 1] + 0.5) * (gs - 1)).clip(0, gs - 1).astype(np.int32)
        z = np.round(pts_xyzrgb[:, 2] * (gs - 1)).clip(0, gs - 1).astype(np.int32)

        # RGB888 → RGB332
        r = (pts_xyzrgb[:, 3].astype(np.uint8) >> 5) & 0x07
        g = (pts_xyzrgb[:, 4].astype(np.uint8) >> 5) & 0x07
        b = (pts_xyzrgb[:, 5].astype(np.uint8) >> 6) & 0x03
        rgb332 = (r << 5) | (g << 2) | b
        rgb332[rgb332 == 0] = 1

        hashes = (x.astype(np.uint32) * gs * gs +
                  y.astype(np.uint32) * gs +
                  z.astype(np.uint32))
        _, ui = np.unique(hashes, return_index=True)
        return np.column_stack([x[ui].astype(np.uint8),
                                y[ui].astype(np.uint8),
                                z[ui].astype(np.uint8),
                                rgb332[ui]])

    @staticmethod
    def _crop_region(bgr, bbox, mode):
        """根据人脸检测框 + 裁剪模式提取区域.

        Args:
            bgr: (H, W, 3) BGR 图像
            bbox: (x, y, w, h) 人脸边界框
            mode: 'face' | 'upper_body' | 'none'

        Returns:
            裁剪后的 BGR 图像
        """
        h, w_img = bgr.shape[:2]
        x, y, bw, bh = bbox
        cx = x + bw / 2

        if mode == 'face':
            sz = int(max(bw, bh) * 1.5)
            x0 = int(cx - sz // 2)
            y0 = int(y + bh / 2 - sz // 2)
            x1, y1 = min(w_img, x0 + sz), min(h, y0 + sz)
        elif mode == 'upper_body':
            x0 = int(cx - bw * 1.8)
            y0 = int(y - bh * 0.4)
            x1, y1 = min(w_img, x0 + int(bw * 3.6)), min(h, y0 + int(bh * 3.6))
        else:  # 'none'
            return bgr

        return bgr[max(0, y0):y1, max(0, x0):x1].copy()

    # ── 属性 ────────────────────────────────────────────────────────────

    @property
    def points(self):
        return self._points

    @property
    def voxel_count(self):
        return len(self._points) if self._points is not None else 0

    @property
    def is_loaded(self):
        return self._loaded

    @property
    def face_detected(self):
        return getattr(self, '_face_detected', False)

    @property
    def latest_bgr(self):
        return self._latest_bgr

    @property
    def latest_depth(self):
        return self._latest_depth

    @property
    def latest_face_crop(self):
        return self._latest_face_crop
