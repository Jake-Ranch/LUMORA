#!/usr/bin/env python3
"""
engine/text_voxelizer.py — TextVoxelizer: PIL 文字位图 → 体素点云
=================================================================

使用 PIL 将文字渲染为灰度位图，提取非零像素坐标，映射为 3D 体素点云。
输出格式: (N,4) uint8 数组 [x, y, z, rgb332_color]。

特性:
  - 中英文字体自动检测（中文优先）
  - Y轴多层厚度支持
  - Euler 角度旋转 (Pitch/Yaw/Roll) 避免万向节锁
  - 滚动窗口切片 + 循环交织 (wrap-around) 支持
  - 预计算完整滚动周期的所有帧
  - 去重（hash-based）

依赖:
  pip install numpy Pillow

配置来源:
  from voxel_slicer_config import VOXELS_X/Y/Z, TEXT_VOXELIZER_PIXEL_THRESHOLD, PIL_FONT_CANDIDATES
  from core.color_utils import rgb888_to_rgb332
"""

import os
import sys
import numpy as np

from PIL import Image, ImageDraw, ImageFont

from voxel_slicer_config import (
    VOXELS_X,
    VOXELS_Y,
    VOXELS_Z,
    TEXT_VOXELIZER_PIXEL_THRESHOLD,
    PIL_FONT_CANDIDATES,
)
from core.color_utils import rgb888_to_rgb332


class TextVoxelizer:
    """使用PIL渲染文字到位图，提取像素坐标 → 规整体素点云.

    与3D模型体素化不同，文字点云是规整的：
    - 每个非零像素直接映射到一个体素（不丢细节）
    - 支持Y轴多层厚度
    - 支持滑动窗口滚动
    - 支持循环交织显示 (wrap-around)
    """

    def __init__(self):
        self._points = None          # (N,4) uint8 [x,y,z,rgb332]
        self._text_img = None        # 完整文字渲染位图 (H,W) uint8
        self._font_paths = self._find_fonts()

    def _find_fonts(self):
        """查找系统可用的中英文字体，中文优先."""
        fonts = []
        font_dirs = []
        if sys.platform == 'win32':
            font_dirs.append(r"C:\Windows\Fonts")
        font_dirs.extend(["/usr/share/fonts", "/System/Library/Fonts"])

        # 使用配置文件中的候选列表，中文优先
        preferred = list(PIL_FONT_CANDIDATES)

        for d in font_dirs:
            if not os.path.isdir(d):
                continue
            for f in preferred:
                fp = os.path.join(d, f)
                if os.path.isfile(fp) and fp not in fonts:
                    fonts.append(fp)
            try:
                for f in os.listdir(d):
                    if f.lower().endswith(('.ttf', '.ttc', '.otf')):
                        fp = os.path.join(d, f)
                        if fp not in fonts:
                            fonts.append(fp)
            except OSError:
                pass
        return fonts

    def _get_font(self, size):
        """获取可用字体，中文优先."""
        for fp in self._font_paths:
            try:
                return ImageFont.truetype(fp, size)
            except Exception:
                continue
        try:
            return ImageFont.truetype("arial.ttf", size)
        except Exception:
            return ImageFont.load_default()

    def voxelize_text(self, text, font_size=32, color=(255, 255, 255),
                      depth=3, y_offset=28, x_offset=0, z_offset=0,
                      main_yaw=0.0, main_roll=0.0, main_pitch=0.0):
        """将文字渲染为位图并转换为体素点云.

        Args:
            text: 要渲染的文字字符串
            font_size: PIL 字体大小 (px)
            color: RGB888 颜色元组 (R, G, B)
            depth: Y轴厚度（层数）
            y_offset: Y轴起始位置
            x_offset: X轴额外偏移
            z_offset: Z轴额外偏移
            main_yaw: 绕Z轴旋转角度 (度)
            main_roll: 绕X轴旋转角度 (度)
            main_pitch: 绕Y轴旋转角度 (度)

        Returns:
            (N,4) uint8 ndarray [x, y, z, rgb332]
        """
        if not text:
            self._points = np.zeros((0, 4), dtype=np.uint8)
            self._text_img = None
            return self._points

        font = self._get_font(font_size)
        rgb332 = rgb888_to_rgb332(*color)
        if rgb332 == 0:
            rgb332 = 1

        dummy = Image.new('L', (1, 1), 0)
        draw_dummy = ImageDraw.Draw(dummy)
        bbox = draw_dummy.textbbox((0, 0), text, font=font)
        text_w = bbox[2] - bbox[0]
        text_h = bbox[3] - bbox[1]

        if text_w < 1 or text_h < 1:
            self._points = np.zeros((0, 4), dtype=np.uint8)
            self._text_img = None
            return self._points

        margin = 4
        img_w = text_w + margin * 2
        img_h = text_h + margin * 2

        img = Image.new('L', (img_w, img_h), 0)
        draw = ImageDraw.Draw(img)
        draw.text((margin - bbox[0], margin - bbox[1]), text, fill=255, font=font)

        self._text_img = np.array(img)
        self._points = self._img_to_voxels(self._text_img, rgb332, depth,
                                           y_offset, x_offset=x_offset,
                                           z_offset=z_offset,
                                           yaw_deg=main_yaw,
                                           roll_deg=main_roll,
                                           pitch_deg=main_pitch)
        return self._points

    def _img_to_voxels(self, img_array, rgb332, depth, y_offset,
                       x_offset=0, z_offset=0,
                       yaw_deg=0.0, roll_deg=0.0, pitch_deg=0.0):
        """将位图数组转换为体素点云 [x,y,z,rgb332].

        坐标映射:
          - 位图 列(水平) → 体素 X
          - 位图 行(垂直) → 体素 Z (顶部=63)
          - Y轴: 从 y_offset 开始的 depth 层
          - x_offset: X轴额外偏移 (用于wrap-around)
          - yaw_deg:   绕Z轴旋转, Y随X倾斜 (文字斜着进入)
          - roll_deg:  绕X轴旋转, Z随X倾斜 (文字躺平/翘起进入)
          - pitch_deg: 绕Y轴旋转, X-Z平面旋转 (文字竖立→躺平)
        """
        h, w = img_array.shape

        text_pixels = np.where(img_array > TEXT_VOXELIZER_PIXEL_THRESHOLD)
        if len(text_pixels[0]) == 0:
            return np.zeros((0, 4), dtype=np.uint8)

        py, px = text_pixels

        scale_x = VOXELS_X / max(w, 1)
        scale_z = VOXELS_Z / max(h, 1)

        vox_x = np.clip((px * scale_x).astype(np.int32), 0, VOXELS_X - 1)
        vox_z = np.clip(((h - 1 - py) * scale_z).astype(np.int32), 0, VOXELS_Z - 1)

        # ── 3D旋转 (Euler: Pitch→Yaw→Roll, 避免pitch=90°时万向节锁) ──
        # 旋转中心
        cx = VOXELS_X / 2.0
        cy = y_offset + depth / 2.0
        if len(vox_z) > 0:
            cz = (vox_z.min() + vox_z.max()) / 2.0
        else:
            cz = VOXELS_Z / 2.0

        import math
        yaw_r = math.radians(yaw_deg)
        cyaw, syaw = math.cos(yaw_r), math.sin(yaw_r)
        pitch_r = math.radians(pitch_deg)
        cpitch, spitch = math.cos(pitch_r), math.sin(pitch_r)
        roll_r = math.radians(roll_deg)
        croll, sroll = math.cos(roll_r), math.sin(roll_r)

        x_f = vox_x.astype(np.float32)
        z_f = vox_z.astype(np.float32)

        all_pts = []
        for dy_offset in range(depth):
            dy = float(y_offset + dy_offset)
            xr = x_f - cx
            yr = dy - cy
            zr = z_f - cz

            # 1) Pitch (绕Y轴): X-Z平面旋转
            x1 = xr * cpitch + zr * spitch
            y1 = yr
            z1 = -xr * spitch + zr * cpitch

            # 2) Yaw (绕Z轴): X-Y平面旋转
            x2 = x1 * cyaw - y1 * syaw
            y2 = x1 * syaw + y1 * cyaw
            z2 = z1

            # 3) Roll (绕X轴): Y-Z平面旋转
            y3 = y2 * croll - z2 * sroll
            z3 = y2 * sroll + z2 * croll
            x3 = x2

            # 回到绝对坐标 + 后旋转平移 (不受旋转影响)
            vox_x2 = np.clip((cx + x3 + x_offset).astype(np.int32), 0, VOXELS_X - 1)
            vox_y2 = np.clip((cy + y3).astype(np.int32), 0, VOXELS_Y - 1)
            vox_z2 = np.clip((cz + z3 + z_offset).astype(np.int32), 0, VOXELS_Z - 1)

            pts = np.column_stack([
                vox_x2.astype(np.uint8),
                vox_y2.astype(np.uint8),
                vox_z2.astype(np.uint8),
                np.full(len(vox_x), rgb332, dtype=np.uint8),
            ])
            all_pts.append(pts)

        if not all_pts:
            return np.zeros((0, 4), dtype=np.uint8)

        points = np.vstack(all_pts)
        hashes = (points[:, 0].astype(np.uint32) * VOXELS_Y * VOXELS_Z +
                  points[:, 1].astype(np.uint32) * VOXELS_Z +
                  points[:, 2].astype(np.uint32))
        _, unique_idx = np.unique(hashes, return_index=True)

        return points[unique_idx]

    def get_scroll_slice(self, offset, rgb332, depth=3, y_offset=28,
                         wrap_enabled=False, wrap_y_offset=None,
                         wrap_yaw=0.0, wrap_roll=0.0, wrap_pitch=0.0,
                         x_offset=0, z_offset=0,
                         wrap_x_offset=0, wrap_z_offset=0,
                         main_yaw=0.0, main_roll=0.0, main_pitch=0.0):
        """获取滚动窗口的体素切片，可选循环交织.

        Args:
            offset: 滚动偏移 (像素，≥0)
            rgb332: 颜色值
            depth: Y轴厚度
            y_offset: Y轴起始位置
            wrap_enabled: 是否启用循环交织
            wrap_y_offset: 交织层的Y轴位置 (仅在wrap_enabled时生效)
            wrap_yaw/roll/pitch: 交织层旋转角度
            x_offset:   X轴整体偏移
            z_offset:   Z轴整体偏移
            wrap_x_offset: 交织层独立X偏移
            wrap_z_offset: 交织层独立Z偏移
            main_yaw/roll/pitch: 主文字层旋转角度

        Returns:
            (N,4) uint8 ndarray
        """
        if self._text_img is None:
            return np.zeros((0, 4), dtype=np.uint8)

        h, full_w = self._text_img.shape
        window_w = VOXELS_X

        if full_w <= window_w:
            padded = np.zeros((h, window_w), dtype=np.uint8)
            start_x = (window_w - full_w) // 2
            padded[:, start_x:start_x + full_w] = self._text_img
            return self._img_to_voxels(padded, rgb332, depth, y_offset,
                                       x_offset=x_offset, z_offset=z_offset,
                                       yaw_deg=main_yaw, roll_deg=main_roll,
                                       pitch_deg=main_pitch)

        # ── 滚动逻辑 ──
        cycle = full_w + window_w
        pos = offset % cycle
        text_start = window_w - pos  # 文本左边缘在窗口中的像素位置

        # 构建窗口
        window = np.zeros((h, window_w), dtype=np.uint8)
        copy_start = int(max(0, text_start))
        copy_end = int(min(window_w, text_start + full_w))
        src_start = int(max(0, -text_start))
        src_end = int(src_start + max(0, copy_end - copy_start))

        if copy_end > copy_start and src_end > src_start:
            window[:, copy_start:copy_end] = self._text_img[:, src_start:src_end]

        # 主层体素
        points = self._img_to_voxels(window, rgb332, depth, y_offset,
                                     x_offset=x_offset, z_offset=z_offset,
                                     yaw_deg=main_yaw, roll_deg=main_roll,
                                     pitch_deg=main_pitch)

        # ── 循环交织 (wrap-around) ──
        # 文字向左滚动时，超出左边界 (x<0) 的部分从右侧重新进入，
        # 使用不同的Y轴位置，形成两行文字交织在一起的效果。
        if wrap_enabled and wrap_y_offset is not None:
            wrap_y = max(0, min(VOXELS_Y - 1, wrap_y_offset))

            # 构建wrap窗口: 取 text_start - VOXELS_X 到 text_start 的文本
            # 即正常窗口左侧一屏的内容 —— 刚刚滚动出屏幕的部分
            wrap_window = np.zeros((h, window_w), dtype=np.uint8)
            w_src_start = int(max(0, -(text_start - window_w)))  # 在文本位图中的起始列
            w_src_end = int(min(full_w, w_src_start + window_w))
            w_dst_start = int(max(0, (text_start - window_w)))   # 在wrap窗口中的起始列
            w_dst_end = int(min(window_w, w_dst_start + (w_src_end - w_src_start)))

            if w_src_end > w_src_start and w_dst_end > w_dst_start:
                actual_len = min(w_src_end - w_src_start, w_dst_end - w_dst_start)
                wrap_window[:, w_dst_start:w_dst_start + actual_len] = \
                    self._text_img[:, w_src_start:w_src_start + actual_len]

                wrap_points = self._img_to_voxels(
                    wrap_window, rgb332, depth, wrap_y,
                    yaw_deg=wrap_yaw, roll_deg=wrap_roll,
                    pitch_deg=wrap_pitch,
                    x_offset=x_offset + wrap_x_offset,
                    z_offset=z_offset + wrap_z_offset)

                if len(wrap_points) > 0 and len(points) > 0:
                    points = np.vstack([points, wrap_points])
                    # 去重
                    hashes = (points[:, 0].astype(np.uint32) * VOXELS_Y * VOXELS_Z +
                              points[:, 1].astype(np.uint32) * VOXELS_Z +
                              points[:, 2].astype(np.uint32))
                    _, unique_idx = np.unique(hashes, return_index=True)
                    points = points[unique_idx]
                elif len(wrap_points) > 0:
                    points = wrap_points

        self._points = points
        return points

    def precompute_scroll_frames(self, rgb332, depth=3, y_offset=28,
                                  wrap_enabled=False, wrap_y_offset=None,
                                  wrap_yaw=0.0, wrap_roll=0.0, wrap_pitch=0.0,
                                  x_offset=0, z_offset=0,
                                  wrap_x_offset=0, wrap_z_offset=0,
                                  main_yaw=0.0, main_roll=0.0, main_pitch=0.0,
                                  num_frames=60):
        """预计算完整滚动周期的所有帧.

        Args:
            rgb332: 颜色值
            depth: Y轴厚度
            y_offset: Y轴起始位置
            wrap_enabled: 是否启用循环交织
            wrap_y_offset: 交织层Y轴位置
            wrap_yaw/roll/pitch: 交织层旋转角度
            x_offset, z_offset: 主层偏移
            wrap_x_offset, wrap_z_offset: 交织层独立偏移
            main_yaw/roll/pitch: 主文字层旋转角度
            num_frames: 预计算帧数

        Returns:
            list of (N,4) uint8 ndarray
        """
        if self._text_img is None:
            return []

        full_w = self.text_img_width
        if full_w <= VOXELS_X:
            # 短文本: 只生成一帧
            pts = self._img_to_voxels(self._text_img, rgb332, depth, y_offset,
                                      x_offset=x_offset, z_offset=z_offset,
                                      yaw_deg=main_yaw, roll_deg=main_roll,
                                      pitch_deg=main_pitch)
            return [pts]

        cycle = full_w + VOXELS_X
        frames = []
        for i in range(num_frames):
            offset = (cycle * i) / num_frames
            pts = self.get_scroll_slice(
                offset, rgb332, depth=depth, y_offset=y_offset,
                wrap_enabled=wrap_enabled, wrap_y_offset=wrap_y_offset,
                wrap_yaw=wrap_yaw, wrap_roll=wrap_roll, wrap_pitch=wrap_pitch,
                x_offset=x_offset, z_offset=z_offset,
                wrap_x_offset=wrap_x_offset, wrap_z_offset=wrap_z_offset,
                main_yaw=main_yaw, main_roll=main_roll, main_pitch=main_pitch)
            frames.append(pts)
        return frames

    @property
    def points(self):
        return self._points

    @property
    def text_img_width(self):
        return self._text_img.shape[1] if self._text_img is not None else 0

    @property
    def text_img_height(self):
        return self._text_img.shape[0] if self._text_img is not None else 0
