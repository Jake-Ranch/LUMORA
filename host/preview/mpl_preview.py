#!/usr/bin/env python3
"""
preview/mpl_preview.py — Matplotlib 3D 预览面板
===============================================
为 VoxelSlicer 提供基于 matplotlib 的 3D 体素实时预览。

特性:
  - 暗色 / 白色主题切换
  - 模式感知标题
  - 支持拖拽旋转、滚轮缩放、中键平移
  - 自动适配 64³ 体素网格坐标轴
  - 中文字体自动配置
"""

import numpy as np

# ── Matplotlib (可选依赖) ──
try:
    import matplotlib
    matplotlib.use('TkAgg')
    import matplotlib.font_manager as fm
    from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
    from matplotlib.figure import Figure
    HAS_MPL = True
except ImportError:
    HAS_MPL = False

from voxel_slicer_config import (
    PREVIEW_FIGSIZE, PREVIEW_FACECOLOR,
    PREVIEW_SUBPLOT_LEFT, PREVIEW_SUBPLOT_RIGHT,
    PREVIEW_SUBPLOT_TOP, PREVIEW_SUBPLOT_BOTTOM,
    PREVIEW_AXES_COLOR, PREVIEW_PANE_EDGECOLOR,
    PREVIEW_AXIS_LABEL_COLOR, PREVIEW_TICK_COLOR,
    PREVIEW_TICK_FONTSIZE, PREVIEW_TITLE_COLOR, PREVIEW_TITLE_FONTSIZE,
    PREVIEW_AXIS_LABEL_FONTSIZE,
    PREVIEW_INITIAL_ELEVATION, PREVIEW_INITIAL_AZIMUTH,
    PREVIEW_MAX_POINTS_MODEL, PREVIEW_MAX_POINTS_TEXT, PREVIEW_MAX_POINTS_FACE,
    PREVIEW_MARKER_SIZE_MODEL, PREVIEW_MARKER_SIZE_TEXT, PREVIEW_MARKER_SIZE_FACE,
    PREVIEW_ALPHA,
    MPL_CHINESE_FONT_CANDIDATES,
)

from core.color_utils import rgb332_array_to_rgb888, rgb332_to_rgb888_scalar

__all__ = ['MplPreview', 'HAS_MPL', 'configure_matplotlib_chinese']


def configure_matplotlib_chinese():
    """配置 matplotlib 中文显示."""
    if not HAS_MPL:
        return
    available = {f.name for f in fm.fontManager.ttflist}
    found = next((n for n in MPL_CHINESE_FONT_CANDIDATES if n in available), None)
    if found:
        matplotlib.rcParams['font.sans-serif'] = [found, 'DejaVu Sans', 'Arial']
    else:
        import os
        for fp in [r'C:\Windows\Fonts\msyh.ttc', r'C:\Windows\Fonts\simhei.ttf']:
            if os.path.isfile(fp):
                try:
                    prop = fm.FontProperties(fname=fp)
                    fm.fontManager.addfont(fp)
                    matplotlib.rcParams['font.sans-serif'] = [prop.get_name(), 'DejaVu Sans']
                    break
                except Exception:
                    pass
    matplotlib.rcParams['axes.unicode_minus'] = False
    print("[matplotlib] font configured")


# 启动时配置中文字体
if HAS_MPL:
    configure_matplotlib_chinese()
    # 3D 旋转使用 trackball 四元数算法 (无万向节锁)
    # 默认 'azel' 在仰角接近 ±90° 时会锁死; trackball 用四元数增量旋转后分解回 elev/azim/roll
    try:
        matplotlib.rcParams['axes3d.mouserotationstyle'] = 'trackball'
    except Exception:
        pass


class MplPreview:
    """Matplotlib 3D 体素预览面板.

    封装了 Figure、Axes3D 和 Canvas，提供统一的预览接口。
    """

    def __init__(self, parent_frame):
        """在 tkinter Frame 中创建 matplotlib 预览.

        Args:
            parent_frame: tkinter Frame widget
        """
        self.parent = parent_frame
        self.fig = None
        self.ax = None
        self.canvas = None
        self.widget = None
        self._initialized = False

        if HAS_MPL:
            self._create()

    def _create(self):
        """创建 matplotlib figure 和 canvas."""
        self.fig = Figure(figsize=PREVIEW_FIGSIZE, facecolor=PREVIEW_FACECOLOR)
        self.ax = self.fig.add_subplot(111, projection='3d')
        self.ax.set_facecolor(PREVIEW_FACECOLOR)
        self.fig.subplots_adjust(
            left=PREVIEW_SUBPLOT_LEFT, right=PREVIEW_SUBPLOT_RIGHT,
            top=PREVIEW_SUBPLOT_TOP, bottom=PREVIEW_SUBPLOT_BOTTOM,
        )
        self.canvas = FigureCanvasTkAgg(self.fig, master=self.parent)
        self.widget = self.canvas.get_tk_widget()
        self._initialized = True

    def pack(self, **kwargs):
        """显示 matplotlib canvas."""
        if self.widget:
            self.widget.pack(**kwargs)

    def pack_forget(self):
        """隐藏 matplotlib canvas."""
        if self.widget:
            self.widget.pack_forget()

    @property
    def elev(self):
        return self.ax.elev if self.ax else 0

    @property
    def azim(self):
        return self.ax.azim if self.ax else 0

    def setup_axes(self, title="", grid_size=64):
        """配置坐标轴样式.

        Args:
            title: str, 图表标题
            grid_size: int, 网格大小 (默认 64)
        """
        if not self.ax:
            return

        self.ax.set_facecolor(PREVIEW_AXES_COLOR)
        if self.fig:
            self.fig.patch.set_facecolor(PREVIEW_FACECOLOR)

        for p in [self.ax.xaxis.pane, self.ax.yaxis.pane, self.ax.zaxis.pane]:
            p.fill = False
            p.set_facecolor(PREVIEW_AXES_COLOR)
            p.set_edgecolor(PREVIEW_PANE_EDGECOLOR)

        gs = grid_size
        self.ax.set_xlim(0, gs)
        self.ax.set_ylim(0, gs)
        self.ax.set_zlim(0, gs)

        self.ax.set_xlabel('X', color=PREVIEW_AXIS_LABEL_COLOR, fontsize=PREVIEW_AXIS_LABEL_FONTSIZE)
        self.ax.set_ylabel('Y', color=PREVIEW_AXIS_LABEL_COLOR, fontsize=PREVIEW_AXIS_LABEL_FONTSIZE)
        self.ax.set_zlabel('Z', color=PREVIEW_AXIS_LABEL_COLOR, fontsize=PREVIEW_AXIS_LABEL_FONTSIZE)
        self.ax.tick_params(colors=PREVIEW_TICK_COLOR, labelsize=PREVIEW_TICK_FONTSIZE)
        self.ax.set_box_aspect((gs, gs, gs))
        self.ax.set_title(title, color=PREVIEW_TITLE_COLOR, fontsize=PREVIEW_TITLE_FONTSIZE)

    def display_points(self, points, mode='model', title_extra=""):
        """在 3D 视图中显示体素点云.

        Args:
            points: (N,4) uint8 [x,y,z,rgb332] 或 None
            mode: 'model' | 'text' | 'face' | 'mc' | 'anim'
            title_extra: str, 附加标题文本
        """
        if not self.ax:
            return

        self.ax.clear()

        if points is None or len(points) == 0:
            self.setup_axes(f"{mode} (empty)")
            return

        # 子采样以保持交互流畅
        max_pts = {
            'face': PREVIEW_MAX_POINTS_FACE,
            'text': PREVIEW_MAX_POINTS_TEXT,
        }.get(mode, PREVIEW_MAX_POINTS_MODEL)

        n = min(len(points), max_pts)
        idx = np.random.choice(len(points), n, replace=False) if len(points) > n else slice(None)
        p = points[idx]

        # 颜色转换
        if mode in ('text', 'face'):
            colors = np.array([rgb332_to_rgb888_scalar(c) for c in p[:, 3]])
        else:
            colors = rgb332_array_to_rgb888(p[:, 3])

        # 标记大小
        ms = {
            'text': PREVIEW_MARKER_SIZE_TEXT,
            'face': PREVIEW_MARKER_SIZE_FACE,
        }.get(mode, PREVIEW_MARKER_SIZE_MODEL)

        self.ax.scatter(p[:, 0], p[:, 1], p[:, 2],
                        c=colors, s=ms, marker='s', alpha=PREVIEW_ALPHA)

        title = f"{mode} | {len(points):,} voxels"
        if title_extra:
            title += f" {title_extra}"
        self.setup_axes(title)

    def display_anim_frame(self, pts_t, colors, frame_idx, total_frames, frame_time=0):
        """显示动画模式的单帧.

        Args:
            pts_t: (N,3) float32 变换后的点坐标
            colors: (N,3) float32 [0-1] 颜色
            frame_idx: int
            total_frames: int
            frame_time: float, 帧时间戳
        """
        if not self.ax:
            return

        # 保存视角
        saved_elev = self.ax.elev
        saved_azim = self.ax.azim

        if hasattr(self, '_anim_scatter') and self._anim_scatter is not None:
            try:
                self._anim_scatter.remove()
            except Exception:
                pass

        self._anim_scatter = self.ax.scatter(
            pts_t[:, 0], pts_t[:, 1], pts_t[:, 2],
            c=colors, s=1.5, marker='.', alpha=0.85, rasterized=True)

        self.ax.view_init(elev=saved_elev, azim=saved_azim)
        self.ax.set_title(
            f"Frame {frame_idx}/{total_frames - 1}  t={frame_time:.2f}s  {len(pts_t):,}pts",
            fontsize=PREVIEW_TITLE_FONTSIZE - 2, color=PREVIEW_TITLE_COLOR)

    def set_anim_axes(self, max_radius, range_scale=1.0):
        """为动画模式设置坐标轴 (球面坐标系).

        Args:
            max_radius: float
            range_scale: float
        """
        if not self.ax:
            return

        r = max_radius * range_scale
        self.ax.cla()
        self.ax.set_facecolor('white')
        tp = [-r, -r / 2, 0, r / 2, r]
        tl = [f'{v:.0f}' for v in tp]
        self.ax.set_xticks(tp); self.ax.set_xticklabels(tl, fontsize=7, color='#333')
        self.ax.set_yticks(tp); self.ax.set_yticklabels(tl, fontsize=7, color='#333')
        self.ax.set_zticks(tp); self.ax.set_zticklabels(tl, fontsize=7, color='#333')

        for axis in [self.ax.xaxis, self.ax.yaxis, self.ax.zaxis]:
            axis.pane.set_edgecolor('#cccccc')
            axis.pane.set_facecolor('white')
            axis.pane.set_alpha(1.0)
            axis.line.set_color('#666666')

        self.ax.set_xlabel('X', fontsize=8, color='#333')
        self.ax.set_ylabel('Y', fontsize=8, color='#333')
        self.ax.set_zlabel('Z', fontsize=8, color='#333')
        self.ax.set_box_aspect((1, 1, 1))
        self.ax.set_xlim3d(-r, r)
        self.ax.set_ylim3d(-r, r)
        self.ax.set_zlim3d(-r, r)

    def draw(self):
        """刷新 canvas."""
        if self.canvas:
            self.canvas.draw()

    def draw_idle(self):
        """空闲时刷新 canvas."""
        if self.canvas:
            self.canvas.draw_idle()

    def clear(self):
        """清空预览."""
        if self.ax:
            self.ax.clear()
            self.setup_axes("3D Preview (empty)")
            self.canvas.draw()
