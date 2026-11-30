#!/usr/bin/env python3
"""
preview/face_renderer.py — High-speed 3D point cloud to 2D image renderer
=========================================================================
Extracted from voxel_slicer_integrated.py.

Renders (N,6) XYZRGB point clouds to BGR images using pure numpy + OpenCV.
No GPU required. Used as a replacement for matplotlib 3D preview.

Key design points:
  - Quaternion-based orbit camera (no gimbal lock)
  - Fixed internal resolution 480x360, resized to display canvas
  - Precomputed radius offset patterns (avoids nested loop overhead)
  - Vectorized projection + depth sorting + grouped batch drawing

Dependencies: numpy, math, cv2
              from voxel_slicer_config import FACE_RENDER_* constants
"""

import math

import numpy as np
import cv2

from voxel_slicer_config import (
    FACE_RENDER_W, FACE_RENDER_H, FACE_RENDER_MAX_PTS, FACE_RENDER_DEFAULT_ZOOM,
    FACE_RENDER_ZOOM_MIN, FACE_RENDER_ZOOM_MAX,
    FACE_RENDER_SCALE_3D, FACE_RENDER_FOCAL, FACE_RENDER_Z_OFFSET,
    FACE_RENDER_CANVAS_BG, FACE_RENDER_GRID_COLOR, FACE_RENDER_AXIS_COLOR,
)


# ═══════════════════════════════════════════════════════════════════════════
# Precompute circle offset patterns for each radius (init once, use always)
# ═══════════════════════════════════════════════════════════════════════════

_RADIUS_OFFSETS = {}
for _r in range(1, 5):
    _offs = []
    for _dy in range(-_r, _r + 1):
        for _dx in range(-_r, _r + 1):
            if _dx*_dx + _dy*_dy <= _r*_r:
                _offs.append((_dy, _dx))
    _RADIUS_OFFSETS[_r] = _offs


# ═══════════════════════════════════════════════════════════════════════════
# FacePointCloudRenderer
# ═══════════════════════════════════════════════════════════════════════════

class FacePointCloudRenderer:
    """High-speed point cloud renderer: accepts (N,6) XYZRGB continuous point cloud,
    outputs BGR image via pure numpy + OpenCV.

    Ported and adapted from demo_gui.py's PointCloudRenderer, used to replace
    matplotlib 3D preview.

    Key design points:
      - Quaternion-based orbit camera (no gimbal lock)
      - Fixed internal resolution 640x480 render, then resize to canvas
        (dramatically reduces pixel writes)
      - Precomputed radius offset patterns (avoids nested loop overhead)
      - Vectorized projection + depth sorting + grouped batch drawing
    """

    # Fixed internal render resolution (smaller = faster, resize to canvas)
    RENDER_W = FACE_RENDER_W
    RENDER_H = FACE_RENDER_H
    MAX_DISPLAY_PTS = FACE_RENDER_MAX_PTS  # random subsample cap for display (quality threshold)

    def __init__(self, display_w=640, display_h=480):
        self.display_w = display_w
        self.display_h = display_h

        # ── Quaternion-based orbit camera (no gimbal lock) ──
        # Initial orientation: looking forward along -Z, slightly from above
        self._quat = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float64)  # w,x,y,z
        self.zoom = FACE_RENDER_DEFAULT_ZOOM
        self.pan_x = 0.0
        self.pan_y = 0.0

    # ── Quaternion helpers ────────────────────────────────────────────

    @staticmethod
    def _quat_from_axis_angle(axis, angle_rad):
        half = angle_rad * 0.5
        s = math.sin(half)
        return np.array([math.cos(half), axis[0]*s, axis[1]*s, axis[2]*s], dtype=np.float64)

    @staticmethod
    def _quat_mul(a, b):
        aw, ax, ay, az = a; bw, bx, by, bz = b
        return np.array([
            aw*bw - ax*bx - ay*by - az*bz,
            aw*bx + ax*bw + ay*bz - az*by,
            aw*by - ax*bz + ay*bw + az*bx,
            aw*bz + ax*by - ay*bx + az*bw,
        ], dtype=np.float64)

    @staticmethod
    def _quat_normalize(q):
        n = np.linalg.norm(q)
        return q / n if n > 1e-12 else np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float64)

    def orbit(self, d_azimuth_deg, d_elevation_deg):
        """Rotate view: d_azimuth = horizontal (around world Y), d_elevation = vertical (around local X)."""
        q_yaw = self._quat_from_axis_angle([0.0, 1.0, 0.0], math.radians(-d_azimuth_deg))
        q_pitch = self._quat_from_axis_angle([1.0, 0.0, 0.0], math.radians(d_elevation_deg))
        self._quat = self._quat_normalize(self._quat_mul(q_yaw, self._quat_mul(self._quat, q_pitch)))

    def zoom_in(self, factor):
        self.zoom = max(FACE_RENDER_ZOOM_MIN, min(FACE_RENDER_ZOOM_MAX, self.zoom * factor))

    # ── Main render ───────────────────────────────────────────────────

    def render_from_points(self, pts_xyzrgb, max_display=None):
        """Render BGR image at fixed 480x360 from (N,6) [x,y,z,r,g,b] point cloud.

        Args:
            pts_xyzrgb: (N,6) point cloud
            max_display: max points to render (random subsample for speed).
                         None = use MAX_DISPLAY_PTS
        """
        if pts_xyzrgb is None or len(pts_xyzrgb) < 5:
            return np.zeros((self.RENDER_H, self.RENDER_W, 3), dtype=np.uint8)

        # Random subsample for display speed (point cloud is dense enough)
        cap = max_display if max_display is not None else self.MAX_DISPLAY_PTS
        if len(pts_xyzrgb) > cap:
            idx = np.random.choice(len(pts_xyzrgb), cap, replace=False)
            pts_xyzrgb = pts_xyzrgb[idx]

        X = pts_xyzrgb[:, 0].astype(np.float32)
        Y = pts_xyzrgb[:, 1].astype(np.float32)
        Z = pts_xyzrgb[:, 2].astype(np.float32)

        # RGB -> BGR for OpenCV display
        colors_bgr = pts_xyzrgb[:, [5, 4, 3]].astype(np.float32)

        # Map normalized [-0.5,0.5] coords to 3D world units
        scale_3d = FACE_RENDER_SCALE_3D
        x3d = X * scale_3d
        y3d = Y * scale_3d
        z3d = Z * scale_3d + 330.0

        # ── Quaternion rotation (no gimbal lock) ──
        # Rotate all points by the inverse of the camera quaternion
        q = self._quat  # (w, x, y, z)
        qx, qy, qz, qw = q[1], q[2], q[3], q[0]

        # Optimized quaternion rotation: v' = v + 2*cross(q.xyz, cross(q.xyz, v) + q.w*v)
        # cross1 = cross(q.xyz, v) + q.w * v
        cx1 = qy * z3d - qz * y3d + qw * x3d
        cy1 = qz * x3d - qx * z3d + qw * y3d
        cz1 = qx * y3d - qy * x3d + qw * z3d

        # cross2 = cross(q.xyz, cross1)
        cx2 = qy * cz1 - qz * cy1
        cy2 = qz * cx1 - qx * cz1
        cz2 = qx * cy1 - qy * cx1

        # v' = v + 2 * cross2
        x3d = x3d + 2.0 * cx2
        y3d = y3d + 2.0 * cy2
        z3d = z3d + 2.0 * cz2

        # ── Perspective projection ──
        f = FACE_RENDER_FOCAL * self.zoom
        w2 = self.RENDER_W / 2.0
        h2 = self.RENDER_H / 2.0
        z_safe = np.maximum(z3d + FACE_RENDER_Z_OFFSET, 1.0)
        proj_x = (x3d * f / z_safe + w2 + self.pan_x).astype(np.int32)
        proj_y = (-y3d * f / z_safe + h2 + self.pan_y).astype(np.int32)

        # ── Depth sort (far->near, painter's algorithm) ──
        order = np.argsort(-z3d)
        proj_x = proj_x[order]
        proj_y = proj_y[order]
        clrs = colors_bgr[order]
        z_sorted = z3d[order]

        # ── Clip to render bounds ──
        in_bounds = (proj_x >= 0) & (proj_x < self.RENDER_W) & \
                    (proj_y >= 0) & (proj_y < self.RENDER_H)
        px = proj_x[in_bounds]
        py = proj_y[in_bounds]
        pc = clrs[in_bounds]
        pz = z_sorted[in_bounds]

        # ── Dark background with 3D coordinate axes ──
        canvas = np.full((self.RENDER_H, self.RENDER_W, 3), FACE_RENDER_CANVAS_BG, dtype=np.uint8)

        # Compute average Z for grid projection (use actual data if available)
        avg_z = float(z_sorted.mean()) if len(z_sorted) > 0 else 200.0
        f_now = FACE_RENDER_FOCAL * self.zoom

        # Grid lines projected through 3D origin
        for gx in range(-300, 301, 100):
            px_g = int(w2 + gx * f_now / max(avg_z, 1))
            if 0 <= px_g < self.RENDER_W:
                cv2.line(canvas, (px_g, 0), (px_g, self.RENDER_H), FACE_RENDER_GRID_COLOR, 1)
        for gy in range(-300, 301, 100):
            py_g = int(h2 - gy * f_now / max(avg_z, 1))
            if 0 <= py_g < self.RENDER_H:
                cv2.line(canvas, (0, py_g), (self.RENDER_W, py_g), FACE_RENDER_GRID_COLOR, 1)

        # Coordinate axes at center (brighter, thicker)
        cv2.line(canvas, (int(w2), 0), (int(w2), self.RENDER_H), FACE_RENDER_AXIS_COLOR, 2)
        cv2.line(canvas, (0, int(h2)), (self.RENDER_W, int(h2)), FACE_RENDER_AXIS_COLOR, 2)

        if len(px) == 0:
            # Draw axis labels when empty
            cv2.putText(canvas, "X", (self.RENDER_W - 30, int(h2) - 8),
                       cv2.FONT_HERSHEY_SIMPLEX, 0.5, FACE_RENDER_AXIS_COLOR, 1)
            cv2.putText(canvas, "Y", (int(w2) + 8, 20),
                       cv2.FONT_HERSHEY_SIMPLEX, 0.5, FACE_RENDER_AXIS_COLOR, 1)
            return canvas

        # ── Radius by depth: near=big, far=small ──
        z_min, z_max = pz.min(), pz.max()
        if z_max - z_min > 1e-3:
            z_norm = (pz - z_min) / (z_max - z_min)
        else:
            z_norm = np.ones_like(pz) * 0.5
        radii = np.clip((1.0 - z_norm) * 3.0 + 1.0, 1.0, 4.0).astype(np.int32)

        # ── Batch draw with PRECOMPUTED offsets (no nested loops per frame) ──
        for r in range(1, 5):
            mask_r = radii == r
            if not mask_r.any():
                continue
            x_r = px[mask_r]
            y_r = py[mask_r]
            c_r = pc[mask_r].astype(np.uint8)

            for dy, dx in _RADIUS_OFFSETS[r]:
                ny = y_r + dy
                nx = x_r + dx
                valid = (ny >= 0) & (ny < self.RENDER_H) & (nx >= 0) & (nx < self.RENDER_W)
                if valid.any():
                    canvas[ny[valid], nx[valid]] = c_r[valid]

        return canvas

    def render_to_display(self, pts_xyzrgb, max_display=None):
        """Render at fixed resolution then resize to display. Returns RGB for tkinter."""
        img_bgr = self.render_from_points(pts_xyzrgb, max_display=max_display)
        if (self.display_w, self.display_h) != (self.RENDER_W, self.RENDER_H):
            img_bgr = cv2.resize(img_bgr, (self.display_w, self.display_h),
                                 interpolation=cv2.INTER_NEAREST)
        return cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB)
