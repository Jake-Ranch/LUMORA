#!/usr/bin/env python3
"""Render the LUMORA hero banner from a real 64³ voxelisation.

    python make_hero.py

Output: ``hero.png`` (1600x700) next to this script. The voxel data comes from
``host/examples/demo_torus.glb`` via the project's own Open3D voxeliser, so the
banner is an honest picture of what the display shows (a single frame, RGB332).
"""
from __future__ import annotations

import os
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(REPO, "host"))

from engine.open3d_voxelizer import Open3DVoxelizer  # noqa: E402
from core.color_utils import rgb332_array_to_rgb888  # noqa: E402

BG = "#0a0a12"
ACCENT = "#7ce7ff"
DIM = "#8a8aa3"


def main() -> None:
    model = os.path.join(REPO, "host", "examples", "demo_torus.glb")
    v = Open3DVoxelizer()
    v.load(model)
    pts = v.voxelize(mode="shell", auto_fit=True, margin=0.86, voxel_size=1.0)
    xyz = pts[:, :3].astype(np.float64)
    rgb = rgb332_array_to_rgb888(pts[:, 3])

    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False

    fig = plt.figure(figsize=(16, 7), dpi=100, facecolor=BG)
    ax = fig.add_axes([0.47, 0.02, 0.52, 0.96], projection="3d", facecolor=BG)
    ax.set_axis_off()

    # soft glow pass + crisp core pass
    ax.scatter(xyz[:, 0], xyz[:, 1], xyz[:, 2], c=rgb, s=26, alpha=0.10,
               depthshade=False, linewidths=0)
    ax.scatter(xyz[:, 0], xyz[:, 1], xyz[:, 2], c=rgb, s=4.5, alpha=0.95,
               depthshade=False, linewidths=0)

    # 64³ volume cage
    n = 63.0
    for (a, b) in [((0, 0, 0), (n, 0, 0)), ((0, 0, 0), (0, n, 0)),
                   ((0, 0, 0), (0, 0, n)), ((n, n, 0), (0, n, 0)),
                   ((n, n, 0), (n, 0, 0)), ((n, n, n), (0, n, n)),
                   ((n, n, n), (n, 0, n)), ((n, n, n), (n, n, 0)),
                   ((n, 0, n), (0, 0, n)), ((0, n, n), (0, 0, n)),
                   ((n, 0, 0), (n, 0, n)), ((0, n, 0), (0, n, n))]:
        ax.plot([a[0], b[0]], [a[1], b[1]], [a[2], b[2]],
                color="#2b3f63", lw=0.7, alpha=0.55)

    ax.set_xlim(0, n)
    ax.set_ylim(0, n)
    ax.set_zlim(0, n)
    ax.view_init(elev=18, azim=-58)
    ax.set_box_aspect((1, 1, 1))

    # typography
    fig.text(0.06, 0.76, "驻光", color="white", fontsize=58, fontweight="bold",
             ha="left", va="center")
    fig.text(0.07, 0.615, "LUMORA", color=ACCENT, fontsize=40, fontweight="bold",
             ha="left", va="center", family="DejaVu Sans")
    fig.text(0.062, 0.50, "64 × 64 × 64  旋转式体积显示器", color="#d8d8e8",
             fontsize=15, ha="left", va="center")
    fig.text(0.062, 0.435, "开源软硬件 · 体素即像素", color=DIM,
             fontsize=11.5, ha="left", va="center")
    fig.text(0.062, 0.135, "github.com/Jake-Ranch/LUMORA", color=ACCENT,
             fontsize=10.5, ha="left", va="center", family="DejaVu Sans")

    out = os.path.join(HERE, "hero.png")
    fig.savefig(out, facecolor=BG, dpi=100)
    print(f"wrote {out} ({os.path.getsize(out) / 1024:.0f} KB, {len(pts)} voxels)")


if __name__ == "__main__":
    main()
