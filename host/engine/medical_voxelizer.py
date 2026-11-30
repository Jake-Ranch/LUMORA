#!/usr/bin/env python3
"""
engine/medical_voxelizer.py — MedicalVoxelizer: CT/MRI 图像系列 → 体素点云
============================================================================

读取一系列医学图像 (按 "系列名 (序号).png/jpg" 命名), 将其分割为不同部位,
用不同颜色标注, 并转换为 (N,4) uint8 体素点云 [x, y, z, rgb332_color]。

关键约定:
  - 文件名 "xx (1).png" → 系列名 "xx" + 空格 + 括号序号 1
  - 序号小的切片放在下层 (z 小), 序号大的放在上层 (z 大)
  - 同一部位在所有切片上使用同一种颜色 (跨层颜色一致)

分割方法 (2 种):
  1. region    — 连通域分割: 每层前景按连通域分成独立"部位",
                 跨层通过空间重叠追踪同一部位 → 全程同一颜色。
                 适合区分左右脑、不同器官等空间上分离的结构。
  2. intensity — 强度分级: 按灰度直方图分位数分为 N 类组织,
                 每类一个颜色 (灰度决定类别, 天然跨层一致)。
                 适合 CT 的骨/软组织/液体/空气等密度分级。

依赖:
  pip install numpy Pillow

配置来源:
  from voxel_slicer_config import (VOXELS_X/Y/Z, MEDICAL_*)
  from core.color_utils import rgb888_to_rgb332
"""

import os
import re
import sys
import numpy as np

# ── 确保项目根目录在 sys.path (独立脚本运行时也能导入 config / core) ──
_BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BASE_DIR not in sys.path:
    sys.path.insert(0, _BASE_DIR)

from PIL import Image

from voxel_slicer_config import (
    VOXELS_X, VOXELS_Y, VOXELS_Z,
    MEDICAL_SEG_METHOD_DEFAULT,
    MEDICAL_INTENSITY_CLASSES,
    MEDICAL_N_BANDS,
    MEDICAL_REGION_MIN_SIZE,
    MEDICAL_REGION_OVERLAP,
    MEDICAL_BG_THRESHOLD,
    MEDICAL_MAX_SIDE,
    MEDICAL_SAMPLE_STEP,
    MEDICAL_TARGET_COUNT,
    MEDICAL_KEEP_EDGES_DEFAULT,
    MEDICAL_EDGE_WIDTH,
    MEDICAL_REMOVE_OUTER_DEFAULT,
    MEDICAL_OUTER_LAYERS,
)
from core.color_utils import rgb888_to_rgb332

__all__ = ['MedicalVoxelizer', 'parse_series_name']


# ═══════════════════════════════════════════════════════════════════════════
# 部位配色板 (RGB888 高饱和色 → RGB332, 循环使用, 保证部位间视觉可分)
# ═══════════════════════════════════════════════════════════════════════════

_PART_PALETTE = [
    (190, 50, 50),    # 暗红
    (50, 190, 50),    # 暗绿
    (60, 80, 200),    # 暗蓝
    (190, 190, 50),   # 暗黄
    (50, 190, 190),   # 暗青
    (190, 60, 190),   # 暗品红
    (190, 110, 50),   # 暗橙
    (130, 60, 200),   # 暗紫
    (50, 190, 110),   # 暗春绿
    (190, 60, 120),   # 暗粉
    (130, 190, 50),   # 暗黄绿
    (60, 110, 200),   # 暗天蓝
    (200, 200, 120),  # 暗浅黄
    (110, 190, 190),  # 暗浅青
    (190, 120, 190),  # 暗浅品红
    (180, 180, 180),  # 银灰
]

_PALETTE_RGB332 = [rgb888_to_rgb332(r, g, b) for r, g, b in _PART_PALETTE]


def _natural_key(s):
    """自然排序 key: 把字符串中的数字段转成整数比较."""
    return [int(t) if t.isdigit() else t.lower()
            for t in re.split(r'(\d+)', s)]


def parse_series_name(filename):
    """从文件名解析 (系列名, 序号).

    支持格式 "系列名 (序号).扩展名", 如 "左脑 (3).png" → ("左脑", 3)。
    若不含括号序号, 返回 (去掉扩展名的名字, None)。
    """
    base = os.path.basename(filename)
    m = re.match(r'^(.*?)\s*\((\d+)\)\s*\.[A-Za-z0-9]+$', base)
    if m:
        return m.group(1).strip(), int(m.group(2))
    stem = base.rsplit('.', 1)[0] if '.' in base else base
    return stem.strip(), None


# ═══════════════════════════════════════════════════════════════════════════
# MedicalVoxelizer — 医学图像系列引擎
# ═══════════════════════════════════════════════════════════════════════════

class MedicalVoxelizer:
    """读取 CT/MRI 图像系列 → 分割部位 → 体素点云.

    用法:
        v = MedicalVoxelizer()
        v.load_series(paths, progress_callback=cb)     # 读取+排序+缩放为灰度
        labels = v.segment(method='region')            # 分割为部位标签 (跨层一致)
        pts = v.to_voxel_points(labels, sample_step=2) # → (N,4) uint8 [x,y,z,rgb332]
    """

    def __init__(self):
        self._slices = []          # list of (H,W) float32 灰度图 (已缩放)
        self._series_names = []    # 与 _slices 对应的系列名
        self._seq_numbers = []     # 与 _slices 对应的序号
        self._orig_paths = []      # 原始文件路径
        self._labels = None        # list of (H,W) int32 部位标签 (0=背景)
        self._num_parts = 0        # 分割出的部位总数
        self._method = MEDICAL_SEG_METHOD_DEFAULT

    # ═══════════════════════════════════════════════════════════════════
    # 载入
    # ═══════════════════════════════════════════════════════════════════

    def load_series(self, paths, progress_callback=None):
        """载入并排序图像系列.

        Args:
            paths: 图像文件路径列表 (可来自多选或文件夹扫描)
            progress_callback: (pct, msg) 进度回调
        """
        if not paths:
            raise ValueError("未选择任何图像文件")

        # 1. 解析 (系列名, 序号) 并按自然序分组
        entries = []  # (series, seq_or_None, path)
        for p in paths:
            series, seq = parse_series_name(p)
            entries.append((series, seq, p))

        # 2. 同一系列内, seq=None 的按自然文件名排序补序号
        by_series = {}
        for series, seq, p in entries:
            by_series.setdefault(series, []).append((seq, p))
        ordered = []
        for series in sorted(by_series.keys(), key=_natural_key):
            items = by_series[series]
            # 有括号序号的按序号排; 无括号的按文件名自然序排在后面
            numbered = sorted([(s, p) for s, p in items if s is not None],
                              key=lambda t: t[0])
            unnamed = sorted([(s, p) for s, p in items if s is None],
                             key=lambda t: _natural_key(os.path.basename(t[1])))
            next_seq = (numbered[-1][0] + 1) if numbered else 1
            for p in [p for _, p in unnamed]:
                numbered.append((next_seq, p))
                next_seq += 1
            for seq, p in numbered:
                ordered.append((series, seq, p))

        # 3. 载入每张图 → 灰度 + 等比缩放
        self._slices = []
        self._series_names = []
        self._seq_numbers = []
        self._orig_paths = []
        n = len(ordered)
        for i, (series, seq, p) in enumerate(ordered):
            gray = self._load_gray(p)
            self._slices.append(gray)
            self._series_names.append(series)
            self._seq_numbers.append(seq)
            self._orig_paths.append(p)
            if progress_callback:
                progress_callback(int((i + 1) / n * 50), f"读取 {os.path.basename(p)}")

        self._labels = None
        self._num_parts = 0
        return len(self._slices)

    def _load_gray(self, path):
        """读取单张图并转为 float32 灰度 (等比缩放, 最长边 ≤ MEDICAL_MAX_SIDE)."""
        img = Image.open(path)
        img = img.convert('L')
        # 等比缩放 (不放大超出阈值的小图, 只缩小大图)
        w, h = img.size
        max_side = max(w, h)
        if max_side > MEDICAL_MAX_SIDE:
            scale = MEDICAL_MAX_SIDE / max_side
            img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))),
                             Image.LANCZOS)
        return np.asarray(img, dtype=np.float32)

    # ═══════════════════════════════════════════════════════════════════
    # 分割
    # ═══════════════════════════════════════════════════════════════════

    def segment(self, method=None, n_classes=None, n_bands=None, min_size=None,
                progress_callback=None):
        """对已载入的图像系列进行分割.

        Args:
            method: 'region' | 'intensity' (默认用 config)
            n_classes: intensity 模式类别数
            n_bands: region 模式强度带数
            min_size: region 模式最小区域面积
            progress_callback: (pct, msg)

        Returns:
            list of (H,W) int32 部位标签 (0=背景), 跨层部位编号一致
        """
        method = method or self._method
        if not self._slices:
            raise ValueError("尚未载入图像, 请先 load_series")

        n = len(self._slices)
        if method == 'intensity':
            labels = self._segment_intensity(n_classes or MEDICAL_INTENSITY_CLASSES[2],
                                             progress_callback)
        else:  # region
            labels = self._segment_region(min_size or MEDICAL_REGION_MIN_SIZE,
                                          n_bands or MEDICAL_N_BANDS[2],
                                          progress_callback)

        self._labels = labels
        self._method = method
        self._num_parts = max(int(np.max(l)) for l in labels) if labels else 0
        return labels

    # ── 强度分级 ──
    def _segment_intensity(self, n_classes, progress_callback=None):
        """按灰度分位数把前景分为 n_classes 类 (每类一个部位, 跨层一致)."""
        n = len(self._slices)
        # 收集所有前景像素, 求分位数阈值
        fg = np.concatenate([s[s > MEDICAL_BG_THRESHOLD] for s in self._slices])
        if fg.size == 0:
            fg = np.array([0.0])
        qs = np.linspace(0, 100, n_classes + 1)[1:-1]
        threshs = np.percentile(fg, qs)

        labels = []
        for i, s in enumerate(self._slices):
            lab = np.digitize(s, threshs).astype(np.int32) + 1  # 1..n_classes
            lab[s <= MEDICAL_BG_THRESHOLD] = 0                   # 背景
            labels.append(lab)
            if progress_callback:
                progress_callback(50 + int((i + 1) / n * 50),
                                  f"强度分级 {i + 1}/{n}")
        return labels

    # ── 多强度带 + 连通域分割 + 跨层追踪 ──
    def _segment_region(self, min_size, n_bands=4, progress_callback=None):
        """多强度带 + 连通域 + 跨层追踪 (区分部位/器官, 跨层颜色一致).

        流程:
          1) 全局灰度分位数把前景分成 n_bands 个强度带 (组织密度分级)
          2) 每个强度带内做 2D 连通域, 分离空间上不相连的结构 (如左右脑)
          3) 跨层按空间重叠 (IoU) 追踪同一部位 → 全程同一颜色

        相比单一阈值连通域, 多带策略能把骨/软组织/液体等密度差异
        以及空间上分离的左右结构分开, 避免"整张前景连成一个部位"。
        """
        n = len(self._slices)
        # ── 1. 全局分位数 → 强度带阈值 (保证同一种组织在所有层落入同一带) ──
        fg = np.concatenate([s[s > MEDICAL_BG_THRESHOLD] for s in self._slices])
        if fg.size == 0:
            fg = np.array([0.0])
        qs = np.linspace(0, 100, n_bands + 1)[1:-1]
        band_threshs = np.percentile(fg, qs)

        labels = []
        prev_props = None       # 上一层的部位属性列表 (含全局 id)
        next_gid = 1            # 下一个可分配的全局部位 id

        for i, s in enumerate(self._slices):
            # ── 2. 分带: 0=背景, 1..n_bands=强度带 ──
            #    digitize 对小于首个阈值的值返回 0, 故 +1 让最低强度带也从 1 开始
            band = np.digitize(s, band_threshs).astype(np.int32) + 1
            band[s <= MEDICAL_BG_THRESHOLD] = 0

            # ── 3. 每个强度带内做连通域, 汇总该层全部部位 ──
            all_comps = []
            for b in range(1, n_bands + 1):
                mask = band == b
                if not mask.any():
                    continue
                cc = self._connected_components(mask)
                for comp in self._component_props(cc, min_size):
                    comp['band'] = b
                    all_comps.append(comp)

            # ── 4. 跨层追踪: 与上一层重叠 → 继承全局 id (颜色一致) ──
            out = np.zeros_like(s, dtype=np.int32)
            assigned = set()
            for comp in all_comps:
                best_gid, best_iou = (self._best_overlap(comp, prev_props)
                                      if prev_props else (None, 0.0))
                if (best_gid is not None and best_iou >= MEDICAL_REGION_OVERLAP
                        and best_gid not in assigned):
                    gid = best_gid
                    assigned.add(gid)
                else:
                    gid = next_gid
                    next_gid += 1
                out[comp['ys'], comp['xs']] = gid
                comp['gid'] = gid

            labels.append(out)
            prev_props = all_comps
            if progress_callback:
                progress_callback(50 + int((i + 1) / n * 50),
                                  f"连通域分割 {i + 1}/{n}")
        return labels

    # ── 连通域 (union-find, 8 邻接) ──
    @staticmethod
    def _connected_components(mask):
        """对布尔 mask 做 8 邻接连通域标记. 返回 int32 标签图 (0=背景)."""
        h, w = mask.shape
        labels = np.zeros((h, w), dtype=np.int32)
        parent = [0]
        nxt = 1
        for y in range(h):
            for x in range(w):
                if not mask[y, x]:
                    continue
                neigh = []
                if x > 0 and labels[y, x - 1]:
                    neigh.append(labels[y, x - 1])
                if y > 0 and labels[y - 1, x]:
                    neigh.append(labels[y - 1, x])
                if y > 0 and x > 0 and labels[y - 1, x - 1]:
                    neigh.append(labels[y - 1, x - 1])
                if y > 0 and x < w - 1 and labels[y - 1, x + 1]:
                    neigh.append(labels[y - 1, x + 1])
                if not neigh:
                    labels[y, x] = nxt
                    parent.append(nxt)
                    nxt += 1
                else:
                    m = min(neigh)
                    labels[y, x] = m
                    for nb in neigh:
                        MedicalVoxelizer._union(parent, m, nb)
        # 扁平化
        for i in range(1, nxt):
            parent[i] = MedicalVoxelizer._find(parent, parent[i])
        flat = parent
        out = np.zeros((h, w), dtype=np.int32)
        fg = mask
        out[fg] = [flat[l] for l in labels[fg]]
        # 重新映射为 1..K 连续编号
        uniq = np.unique(out[fg])
        remap = {int(u): k + 1 for k, u in enumerate(uniq)}
        vec = np.vectorize(lambda v: remap.get(v, 0))
        return vec(out)

    @staticmethod
    def _find(parent, i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    @staticmethod
    def _union(parent, a, b):
        ra, rb = MedicalVoxelizer._find(parent, a), MedicalVoxelizer._find(parent, b)
        if ra != rb:
            parent[rb] = ra

    # ── 部位属性 & 重叠 ──
    @staticmethod
    def _component_props(cc, min_size):
        """提取连通域属性 (过滤面积 < min_size 的区域)."""
        props = []
        for lid in np.unique(cc):
            if lid == 0:
                continue
            ys, xs = np.nonzero(cc == lid)
            if len(ys) < min_size:
                continue
            props.append({'id': int(lid), 'area': int(len(ys)),
                          'ys': ys, 'xs': xs,
                          'flat': (ys * cc.shape[1] + xs)})
        return props

    @staticmethod
    def _best_overlap(comp, prev_props):
        """返回与上一层部位重叠 (IoU) 最大的 (全局id, iou). 无重叠 → (None, 0)."""
        a = comp['flat']
        if a.size == 0:
            return None, 0.0
        a_set = set(a.tolist())
        best_gid, best_iou = None, 0.0
        for pp in prev_props:
            b = pp['flat']
            inter = len(a_set.intersection(b.tolist()))
            if inter == 0:
                continue
            union = a.size + b.size - inter
            iou = inter / union if union else 0.0
            if iou > best_iou:
                best_iou, best_gid = iou, pp['gid']
        return best_gid, best_iou

    # ═══════════════════════════════════════════════════════════════════
    # 轮廓提取 (只保留边缘 / 去除最外圈)
    # ═══════════════════════════════════════════════════════════════════

    @staticmethod
    def _erode8(mask):
        """8 邻域二值腐蚀 (纯 numpy): 自身及 8 邻域全为 True 才保留.

        边界处越界的邻域视为 False, 故外圈像素被腐蚀掉。
        """
        m = mask.astype(bool)
        h, w = m.shape
        res = np.ones((h, w), dtype=bool)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                shifted = np.zeros((h, w), dtype=bool)
                y0s, y1s = max(0, -dy), h - max(0, dy)
                x0s, x1s = max(0, -dx), w - max(0, dx)
                y0d, x0d = max(0, dy), max(0, dx)
                shifted[y0d:y0d + (y1s - y0s),
                        x0d:x0d + (x1s - x0s)] = m[y0s:y1s, x0s:x1s]
                res &= shifted
        return res

    @classmethod
    def _erode_n(cls, mask, n):
        """连续腐蚀 n 次 (得到缩进 n 像素的内核)."""
        m = mask.astype(bool)
        for _ in range(max(1, int(n))):
            m = cls._erode8(m)
            if not m.any():
                break
        return m

    @classmethod
    def _keep_region_edges(cls, labels, edge_width):
        """每个部位只保留边缘一圈 (mask 减其腐蚀内核), 内部挖空."""
        out = np.zeros_like(labels)
        for k in np.unique(labels):
            if k == 0:
                continue
            mask = labels == k
            eroded = cls._erode_n(mask, edge_width)
            out[mask & ~eroded] = k
        return out

    @classmethod
    def _remove_outer(cls, labels, outer_layers=1):
        """去除最外圈: 删除覆盖前景外轮廓最多的整个部位 (皮肤/体壁/体外).

        皮肤/体壁/CT台这类包裹在最外的结构, 通常是一整块部位,
        只削薄外边界不够 (最外圈还是一片同色点云), 需要把该部位整体删掉。
        outer_layers 控制依次删除几层最外部位 (1=只删最外一层, 2=再删次外层...).
        """
        out = labels.copy()
        for _ in range(max(1, int(outer_layers))):
            fg = out > 0
            if not fg.any():
                break
            # 前景的 1px 外轮廓 = 最外圈所在位置
            contour = fg & ~cls._erode8(fg)
            if not contour.any():
                break
            on_c = out[contour]
            on_c = on_c[on_c > 0]
            if on_c.size == 0:
                break
            # 外轮廓上覆盖像素最多的部位 = 最外圈结构 → 整体删除
            vals, counts = np.unique(on_c, return_counts=True)
            outer_part = int(vals[int(np.argmax(counts))])
            if outer_part <= 0:
                break
            out[out == outer_part] = 0
        return out

    def _extract_outline(self, labels, keep_edges, edge_width,
                         remove_outer, outer_layers):
        """对每层标签图做轮廓提取 (返回新标签列表, 不改动原 labels).

        顺序: 先去最外圈(皮肤/体外, 删除整个最外部位), 再挖空留边缘。
        Args:
            keep_edges: 只保留每个部位的边缘 (内部不填充)
            edge_width: 边缘保留宽度 (像素)
            remove_outer: 去除最外圈 (删掉最外层部位)
            outer_layers: 依次删除几层最外部位
        """
        if not labels:
            return labels
        out = labels
        if remove_outer:
            out = [self._remove_outer(l, outer_layers) for l in labels]
        if keep_edges:
            out = [self._keep_region_edges(l, edge_width) for l in out]
        return out

    # ═══════════════════════════════════════════════════════════════════
    # 体素点云生成
    # ═══════════════════════════════════════════════════════════════════

    def part_color(self, part_id):
        """部位 id → RGB332 颜色 (确定性, 同一部位始终同色)."""
        if part_id <= 0:
            return 1  # 背景兜底 (非零, 避免 invisible)
        return _PALETTE_RGB332[(part_id - 1) % len(_PALETTE_RGB332)]

    def to_voxel_points(self, labels=None, sample_step=None, target_count=None,
                        keep_edges=None, edge_width=None,
                        remove_outer=None, outer_layers=None, z_spacing=None):
        """把部位标签转成 (N,4) uint8 体素点云 (不带部位 id).

        兼容旧接口: 等价于 to_voxel_points_with_labels(...)[0]。
        """
        pts, _ = self.to_voxel_points_with_labels(
            labels=labels, sample_step=sample_step, target_count=target_count,
            keep_edges=keep_edges, edge_width=edge_width,
            remove_outer=remove_outer, outer_layers=outer_layers,
            z_spacing=z_spacing)
        return pts

    def to_voxel_points_with_labels(self, labels=None, sample_step=None,
                                    target_count=None, keep_edges=None,
                                    edge_width=None, remove_outer=None,
                                    outer_layers=None, z_spacing=None):
        """把部位标签转成 (N,4) uint8 体素点云 + 每点部位 id.

        Args:
            labels: 分割结果 (默认用最近一次 segment 的结果)
            sample_step: 采样步长 (每 N 个像素取 1)
            target_count: 目标点数 (0/None=全部, 超过则随机子采样)
            keep_edges: 只保留每个部位边缘 (内部不填充), None=用 config 默认
            edge_width: 边缘保留宽度 (像素)
            remove_outer: 去除最外圈 (删掉最外层部位), None=用 config 默认
            outer_layers: 依次删除几层最外部位
            z_spacing: 相邻切片 Z 间距 (体素), None=铺满整个 0..63 高度

        Returns:
            (pts, part_ids):
              pts      — (N,4) uint8 ndarray [x, y, z, rgb332]
              part_ids — (N,) int32 ndarray, 每行点所属的部位 id (0=无)
        """
        labels = labels if labels is not None else self._labels
        if not labels:
            raise ValueError("尚未分割, 请先 segment")
        # ── 轮廓提取 (只保留边缘 / 去除最外圈) ──
        keep_edges = MEDICAL_KEEP_EDGES_DEFAULT if keep_edges is None else bool(keep_edges)
        remove_outer = MEDICAL_REMOVE_OUTER_DEFAULT if remove_outer is None else bool(remove_outer)
        edge_width = MEDICAL_EDGE_WIDTH[2] if edge_width is None else int(edge_width)
        outer_layers = MEDICAL_OUTER_LAYERS[2] if outer_layers is None else int(outer_layers)
        if keep_edges or remove_outer:
            labels = self._extract_outline(labels, keep_edges, edge_width,
                                           remove_outer, outer_layers)
        step = sample_step if sample_step else MEDICAL_SAMPLE_STEP[2]
        step = max(1, int(step))
        S = len(labels)
        grid = VOXELS_X  # 64

        # 在平面映射: 等比适配到 64×64 (保持纵横比, 居中)
        h0, w0 = labels[0].shape
        scale = (grid - 1.0) / max(w0, h0)
        ox = (grid - w0 * scale) / 2.0
        oy = (grid - h0 * scale) / 2.0

        xs_all, ys_all, zs_all, cs_all, ids_all = [], [], [], [], []
        for i, lab in enumerate(labels):
            fg = lab > 0
            ys, xs = np.nonzero(fg)
            if ys.size == 0:
                continue
            # 采样步长
            ys = ys[::step]
            xs = xs[::step]
            # 序号小 → 下层 (z 小)
            z = np.full(ys.shape, self._z_for_index(i, S, z_spacing), dtype=np.float32)
            # 平面坐标映射到 0..63
            px = np.round(xs * scale + ox)
            py = np.round(ys * scale + oy)
            # 部位 id + 颜色 (跨层一致)
            lids = lab[ys, xs]
            colors = self._labels_to_colors(lids)

            xs_all.append(px)
            ys_all.append(py)
            zs_all.append(z)
            cs_all.append(colors)
            ids_all.append(lids)

        if not xs_all:
            return (np.zeros((0, 4), dtype=np.uint8),
                    np.zeros((0,), dtype=np.int32))

        x = np.clip(np.concatenate(xs_all), 0, grid - 1).astype(np.uint8)
        y = np.clip(np.concatenate(ys_all), 0, grid - 1).astype(np.uint8)
        z = np.clip(np.concatenate(zs_all), 0, grid - 1).astype(np.uint8)
        c = np.concatenate(cs_all).astype(np.uint8)
        pts = np.column_stack([x, y, z, c])
        part_ids = np.concatenate(ids_all).astype(np.int32)

        # 目标点数子采样 (点与部位 id 用同一索引, 保持一一对应)
        tc = target_count if target_count is not None else MEDICAL_TARGET_COUNT
        if tc and tc > 0 and len(pts) > tc:
            idx = np.random.choice(len(pts), tc, replace=False)
            pts = pts[idx]
            part_ids = part_ids[idx]
        return pts, part_ids

    @staticmethod
    def _z_for_index(i, S, z_spacing=None):
        """第 i 层 → z 坐标 (0..63).

        z_spacing=None → 均匀铺满整个 0..63 高度;
        否则相邻切片间隔 z_spacing 体素, 整摞在 Z 方向居中。

        关键: 当 (S-1)*z_spacing 超过 63 时, 若仍用请求的间距会导致
        顶部/底部切片超出 0..63 被 clip 成同一平面 (头部被压成一片),
        因此这里把间距上限 clamp 到 63/(S-1), 保证整摞始终完整适配在网格内。
        """
        if S <= 1:
            return 32.0
        if z_spacing is None:
            return i * (VOXELS_Z - 1.0) / (S - 1.0)
        gap = float(z_spacing)
        max_gap = (VOXELS_Z - 1.0) / (S - 1.0)
        if gap > max_gap:
            gap = max_gap
        total_h = (S - 1) * gap
        z0 = (VOXELS_Z - 1.0 - total_h) / 2.0
        return z0 + i * gap

    def _labels_to_colors(self, lids):
        """部位 id 数组 → RGB332 颜色数组 (确定性, 向量化)."""
        uniq = np.unique(lids)
        lut = np.zeros(int(uniq.max()) + 1, dtype=np.uint8) if uniq.size else np.zeros(1, dtype=np.uint8)
        for u in uniq:
            lut[int(u)] = self.part_color(int(u))
        return lut[lids]

    # ═══════════════════════════════════════════════════════════════════
    # 信息
    # ═══════════════════════════════════════════════════════════════════

    def get_info(self):
        """返回载入/分割概要信息."""
        if not self._slices:
            return "未载入图像"
        n = len(self._slices)
        h, w = self._slices[0].shape
        series = sorted(set(self._series_names))
        return (f"切片: {n} 张 ({w}×{h})\n"
                f"系列: {', '.join(series) if series else '-'}\n"
                f"部位: {self._num_parts} 个")


# ═══════════════════════════════════════════════════════════════════════════
# 独立脚本入口 (命令行使用)
#   python engine/medical_voxelizer.py <目录> [--method region|intensity]
#        [--classes N] [--step N] [--out points.npy]
# ═══════════════════════════════════════════════════════════════════════════

if __name__ == '__main__':
    import sys
    import argparse

    ap = argparse.ArgumentParser(
        description="医学图像 (CT/MRI) 系列 → 体素点云. 图像按 '系列名 (序号).png' 命名.")
    ap.add_argument('paths', nargs='+', help="图像文件路径 或 包含图像的目录")
    ap.add_argument('--method', default=MEDICAL_SEG_METHOD_DEFAULT,
                    choices=['region', 'intensity'], help="分割方法")
    ap.add_argument('--classes', type=int, default=MEDICAL_INTENSITY_CLASSES[2],
                    help="强度分级类别数 (intensity 方法)")
    ap.add_argument('--bands', type=int, default=MEDICAL_N_BANDS[2],
                    help="强度带数 (region 方法)")
    ap.add_argument('--min-size', type=int, default=MEDICAL_REGION_MIN_SIZE,
                    help="连通域最小区域面积")
    ap.add_argument('--step', type=int, default=MEDICAL_SAMPLE_STEP[2],
                    help="采样步长")
    ap.add_argument('--target', type=int, default=MEDICAL_TARGET_COUNT,
                    help="目标点数 (0=全部)")
    ap.add_argument('--no-edges', action='store_true',
                    help="不保留边缘 (关闭空心)")
    ap.add_argument('--edge-width', type=int, default=MEDICAL_EDGE_WIDTH[2],
                    help="边缘保留宽度 (像素)")
    ap.add_argument('--no-outer', action='store_true',
                    help="不去除最外圈")
    ap.add_argument('--outer-layers', type=int, default=MEDICAL_OUTER_LAYERS[2],
                    help="依次删除几层最外部位")
    ap.add_argument('--out', default=None, help="输出 .npy 路径 (可选)")
    args = ap.parse_args()

    # 展开目录 → 文件列表
    exts = ('.png', '.jpg', '.jpeg', '.bmp', '.tif', '.tiff')
    files = []
    for p in args.paths:
        if os.path.isdir(p):
            files += [os.path.join(p, f) for f in sorted(os.listdir(p))
                      if f.lower().endswith(exts)]
        else:
            files.append(p)
    if not files:
        print("未找到图像文件")
        sys.exit(1)

    v = MedicalVoxelizer()
    n = v.load_series(files, progress_callback=lambda pct, msg: print(f"  {pct:3d}% {msg}"))
    labels = v.segment(method=args.method, n_classes=args.classes,
                       n_bands=args.bands, min_size=args.min_size,
                       progress_callback=lambda pct, msg: print(f"  {pct:3d}% {msg}"))
    pts = v.to_voxel_points(labels, sample_step=args.step, target_count=args.target,
                            keep_edges=not args.no_edges, edge_width=args.edge_width,
                            remove_outer=not args.no_outer, outer_layers=args.outer_layers)

    print("-" * 50)
    print(v.get_info())
    print(f"方法: {'连通域分割' if args.method == 'region' else '强度分级'}")
    print(f"体素点云: {pts.shape[0]:,} 点, shape={pts.shape}")
    print(f"颜色数: {len(np.unique(pts[:, 3]))}")
    if args.out:
        np.save(args.out, pts)
        print(f"已保存: {args.out}")

