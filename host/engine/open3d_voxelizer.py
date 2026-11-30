#!/usr/bin/env python3
"""
engine/open3d_voxelizer.py — Open3D 体素化引擎
===============================================
核心体素化引擎: trimesh 加载 GLB/GLTF/OBJ/STL/PLY, Open3D 做体素化。

4 种体素化模式:
  - shell:     表面采样 → flood-fill 外壳提取
  - solid:     表面采样 + 射线投射实体填充
  - wireframe: trimesh 唯一边采样 → 线框体素
  - vertex:    直接取模型顶点坐标 → 顶点云

支持:
  - PBR 材质纹理烘焙 → 顶点颜色 RGB332
  - GLTF 动画 (骨骼蒙皮 + TRS 节点动画)
  - 透明部件自动跳过 (alpha < threshold)
"""

import numpy as np
from pathlib import Path

import trimesh
import trimesh.sample
import trimesh.transformations as tra
import trimesh.ray
import open3d as o3d

from voxel_slicer_config import (
    VOXELS_X, VOXELS_Y, VOXELS_Z,
    VOXELIZER_DEFAULT_COLOR, VOXELIZER_ALPHA_THRESHOLD,
    VOXELIZER_SURFACE_SAMPLES_MIN, VOXELIZER_SURFACE_SAMPLES_MAX, VOXELIZER_SURFACE_BASE,
    VOXELIZER_WIREFRAME_MIN_SAMPLES, VOXELIZER_WIREFRAME_TINY_EDGE_RATIO,
    VOXELIZER_WIREFRAME_EDGE_SPACING_MIN,
    VOXELIZER_SOLID_FILL_DEPTH_THRESHOLD,
    VOXELIZER_VERTEX_VOXEL_SIZE_MERGE,
    VOXELIZER_ANIM_DEFAULT_FPS,
    ANIM_DEFAULT_NUM_FRAMES,
    PREVIEW_MAX_POINTS_MODEL,
)
from core.color_utils import rgb_array_to_rgb332
from engine.gltf_anim import GltfAnimParser, AnimSampler

__all__ = ['Open3DVoxelizer']


class Open3DVoxelizer:
    """体素化引擎: trimesh 加载 → Open3D 体素化.

    用法:
        v = Open3DVoxelizer()
        v.load("model.glb", progress_callback=cb)
        points = v.voxelize(scale=1.0, auto_fit=True, mode='shell')
    """

    def __init__(self, vox_x=VOXELS_X, vox_y=VOXELS_Y, vox_z=VOXELS_Z):
        self.vox_x, self.vox_y, self.vox_z = vox_x, vox_y, vox_z
        self.mesh = None
        self.model_path = None
        self._points = None
        self._frames = []
        self._anim_parser = None
        self._anim_sampler = None
        self._has_animation = False
        self._anim_type = 'none'

    # ═══════════════════════════════════════════════════════════════════
    # Load
    # ═══════════════════════════════════════════════════════════════════

    def load(self, filepath, progress_callback=None):
        """trimesh 加载模型 + PBR 材质烘焙 → Open3D TriangleMesh.

        智能识别模型类型：静态模型完全跳过动画解析，仅有动画的 GLB/glTF
        才创建 GltfAnimParser 和 AnimSampler。
        """
        path = Path(filepath)
        if not path.exists():
            raise FileNotFoundError(f"文件不存在: {filepath}")
        self.model_path = filepath
        if progress_callback:
            progress_callback(5, "正在读取文件...")

        # ── 智能动画检测 ──
        self._has_animation = False
        self._anim_type = 'none'
        self._anim_parser = None
        self._anim_sampler = None

        ext = path.suffix.lower()
        if ext in ('.glb', '.gltf'):
            has_anim, anim_type = GltfAnimParser.quick_check(str(path))
            if has_anim:
                try:
                    self._anim_parser = GltfAnimParser()
                    self._anim_parser.load(str(path))
                    self._has_animation = True
                    self._anim_type = anim_type
                    self._anim_sampler = AnimSampler(self._anim_parser)
                except Exception:
                    self._has_animation = False
                    self._anim_type = 'none'
                    self._anim_parser = None
                    self._anim_sampler = None

        # ── trimesh 加载 + 颜色 ──
        scene = trimesh.load(str(path))
        if progress_callback:
            progress_callback(30, "正在提取颜色...")

        all_verts, all_faces, all_colors = [], [], []
        total_verts = 0

        if isinstance(scene, trimesh.Trimesh):
            m = self._bake_one(scene)
            all_verts.append(np.asarray(m.vertices, np.float64))
            all_faces.append(np.asarray(m.faces, np.int32))
            all_colors.append(self._get_vc(m, len(m.vertices)))
        elif isinstance(scene, trimesh.Scene):
            skipped = 0
            for node_id in scene.graph.nodes_geometry:
                xf, gname = scene.graph[node_id]
                g = scene.geometry[gname]
                if not isinstance(g, trimesh.Trimesh):
                    continue
                mc = g.copy()
                if xf is not None:
                    mc.apply_transform(xf)
                mc = self._bake_one(mc)
                if mc is None:  # 透明部件
                    skipped += 1
                    continue
                all_verts.append(np.asarray(mc.vertices, np.float64))
                all_faces.append(np.asarray(mc.faces, np.int32) + total_verts)
                all_colors.append(self._get_vc(mc, len(mc.vertices)))
                total_verts += len(mc.vertices)
            if skipped:
                print(f"[加载] 跳过 {skipped} 个透明部件 (车窗/玻璃)")

        if not all_verts:
            raise RuntimeError("场景中无有效几何体")

        verts = np.vstack(all_verts)
        faces = np.vstack(all_faces).astype(np.int32)
        colors = np.vstack(all_colors)

        self.mesh = o3d.geometry.TriangleMesh()
        self.mesh.vertices = o3d.utility.Vector3dVector(verts)
        self.mesh.triangles = o3d.utility.Vector3iVector(faces)
        self.mesh.vertex_colors = o3d.utility.Vector3dVector(colors.astype(np.float64) / 255.0)

        uniq_colors = len(np.unique(colors, axis=0))
        print(f"[加载] {len(verts):,} 顶点, {len(faces):,} 面, {uniq_colors} 种颜色"
              + (f" | {'骨骼' if self._anim_type == 'skeletal' else 'TRS'}动画"
                 if self._has_animation else " | 静态模型"))
        if self._has_animation:
            dur = self._anim_parser.get_duration_info()
            print(f"[动画] 类型={self._anim_type}, 时长={dur['duration']:.2f}s, 动画数={dur['anim_count']}")

        if progress_callback:
            progress_callback(100, "加载完成")
        return self.mesh

    def _bake_one(self, mesh):
        """为单个 trimesh 烘焙颜色。透明部件返回 None."""
        n = len(mesh.vertices)
        vc = getattr(mesh.visual, 'vertex_colors', None)
        if vc is not None:
            vc = np.asarray(vc)
            if vc.ndim == 1:
                vc = vc.reshape(n, -1) if len(vc) % n == 0 else np.tile(vc[:3], (n, 1))
            mesh.visual = trimesh.visual.ColorVisuals(vertex_colors=vc[:, :3].astype(np.uint8))
            return mesh

        mat = getattr(mesh.visual, 'material', None)
        if mat is not None:
            bcf = getattr(mat, 'baseColorFactor', None)
            if bcf is not None and len(bcf) >= 4:
                if bcf[3] < VOXELIZER_ALPHA_THRESHOLD:
                    return None  # 透明部件
                c = np.array(bcf[:3], np.uint8)
                mesh.visual = trimesh.visual.ColorVisuals(vertex_colors=np.tile(c, (n, 1)))
                return mesh
            elif bcf is not None and len(bcf) >= 3:
                c = np.array(bcf[:3], np.uint8)
                mesh.visual = trimesh.visual.ColorVisuals(vertex_colors=np.tile(c, (n, 1)))
                return mesh

        try:
            cv = mesh.visual.to_color()
            vc = getattr(cv, 'vertex_colors', None)
            if vc is not None:
                vc = np.asarray(vc)
                if vc.ndim == 1:
                    vc = vc.reshape(n, -1) if len(vc) % n == 0 else np.tile(vc[:3], (n, 1))
                mesh.visual = trimesh.visual.ColorVisuals(vertex_colors=vc[:, :3].astype(np.uint8))
                return mesh
        except Exception:
            pass

        mesh.visual = trimesh.visual.ColorVisuals(
            vertex_colors=np.full((n, 3), VOXELIZER_DEFAULT_COLOR, np.uint8))
        return mesh

    def _get_vc(self, mesh, n):
        """提取 uint8 (N,3) 颜色."""
        vc = getattr(mesh.visual, 'vertex_colors', None)
        if vc is None:
            return np.full((n, 3), VOXELIZER_DEFAULT_COLOR, np.uint8)
        vc = np.asarray(vc)
        if vc.ndim == 1:
            vc = vc.reshape(n, -1) if len(vc) % n == 0 else np.tile(vc[:3], (n, 1))
        vc = vc[:, :3]
        if vc.dtype == np.uint8:
            return vc
        return (vc * 255).astype(np.uint8) if vc.max() <= 1.0 else vc.astype(np.uint8)

    # ═══════════════════════════════════════════════════════════════════
    # Voxelize
    # ═══════════════════════════════════════════════════════════════════

    def voxelize(self, scale=1.0, rot_x=0, rot_y=0, rot_z=0,
                 offset_x=0, offset_y=0, offset_z=0, auto_fit=True, margin=0.90,
                 mode='shell', edge_spacing=0.5, edge_pct=20.0,
                 voxel_size=1.0, z_spacing=1.0, progress_callback=None):
        """对加载的模型体素化.

        Args:
            mode: 'solid' | 'shell' | 'wireframe' | 'vertex'
            voxel_size: 体素大小 (0.5=密, 3.0=疏)
            edge_spacing: 线框沿边采样间距
            edge_pct: 线框保留最长边的百分比
            z_spacing: Z 间距 (1.0=不变):
                       >1 沿 Z 轴分散已切好的离散层 (层间留空隙, 便于观察单片);
                       <1 缩小有效采样间距, 得到更密更多的点云 (模型尺寸不变)。
        """
        if self.mesh is None:
            raise RuntimeError("请先加载模型")

        # z_spacing < 1: 更密采样 (缩小有效体素/边间距 → 更多点云, 尺寸不变)
        densify = (z_spacing < 1.0)
        eff_voxel_size = voxel_size * z_spacing if densify else voxel_size
        eff_edge_spacing = edge_spacing * z_spacing if densify else edge_spacing

        if mode == 'wireframe':
            pts = self._voxelize_wireframe(scale, rot_x, rot_y, rot_z,
                       offset_x, offset_y, offset_z, auto_fit, margin,
                       eff_edge_spacing, edge_pct, progress_callback)
        elif mode == 'vertex':
            pts = self._voxelize_vertex(scale, rot_x, rot_y, rot_z,
                       offset_x, offset_y, offset_z, auto_fit, margin,
                       eff_voxel_size, progress_callback)
        else:
            pts = self._voxelize_solid(scale, rot_x, rot_y, rot_z,
                       offset_x, offset_y, offset_z, auto_fit, margin,
                       mode == 'shell', eff_voxel_size, progress_callback)

        # z_spacing > 1: 沿 Z 分散离散层 (后处理, 不重新采样 → 不会把层填满)
        if z_spacing > 1.0:
            pts = self._spread_z_layers(pts, z_spacing)

        self._points = pts
        return self._points

    def _spread_z_layers(self, points, z_spacing):
        """沿 Z 轴分散已体素化的离散层 (后处理, 不重新采样).

        保留每一层的离散点, 仅缩放层间 Z 间距 (绕网格中心)。z_spacing > 1 时
        层间留出空隙, 便于细致观察某一片; 因为不重新采样, 不会把层再填满。
        """
        if points is None or len(points) == 0 or abs(z_spacing - 1.0) < 1e-6:
            return points
        pts = points.astype(np.float64)
        cz = (self.vox_z - 1) / 2.0
        pts[:, 2] = np.clip(np.round((pts[:, 2] - cz) * z_spacing + cz),
                            0, self.vox_z - 1)
        return pts.astype(np.uint8)

    def _transform_mesh(self, scale, rot_x, rot_y, rot_z,
                        offset_x, offset_y, offset_z, auto_fit, margin):
        """将 Open3D 网格变换到体素空间."""
        vx, vy, vz = self.vox_x, self.vox_y, self.vox_z
        mesh_t = o3d.geometry.TriangleMesh(self.mesh)

        bbox = mesh_t.get_axis_aligned_bounding_box()
        bmin, bmax = bbox.min_bound, bbox.max_bound
        ms = bmax - bmin
        mc = (bmin + bmax) / 2.0

        off = np.array([offset_x, offset_y, offset_z])
        grid_size = np.array([vx, vy, vz], dtype=np.float64)

        if auto_fit:
            fit_scale = min(vx / max(ms[0], 1e-6),
                            vy / max(ms[1], 1e-6),
                            vz / max(ms[2], 1e-6)) * margin * scale
        else:
            fit_scale = scale

        vc = grid_size / 2.0 + off

        mesh_t.translate(-mc)
        R_base = o3d.geometry.TriangleMesh.get_rotation_matrix_from_xyz(
            np.radians([90, 0, 0]))
        mesh_t.rotate(R_base, center=np.zeros(3))
        R = o3d.geometry.TriangleMesh.get_rotation_matrix_from_xyz(
            np.radians([rot_x, rot_y, rot_z]))
        mesh_t.rotate(R, center=np.zeros(3))
        mesh_t.scale(fit_scale, center=np.zeros(3))
        mesh_t.translate(vc)

        return mesh_t, fit_scale, ms

    # ── Solid / Shell ──

    def _voxelize_solid(self, scale, rot_x, rot_y, rot_z,
                        offset_x, offset_y, offset_z, auto_fit, margin,
                        shell_only, voxel_size, progress_callback):
        vx, vy, vz = self.vox_x, self.vox_y, self.vox_z
        mesh_t, fit_scale, model_size = self._transform_mesh(
            scale, rot_x, rot_y, rot_z, offset_x, offset_y, offset_z, auto_fit, margin)
        print(f"[体素化] 缩放={fit_scale:.4f}, 尺寸={voxel_size}, 模式={'外壳' if shell_only else '实体'}")

        verts_t = np.asarray(mesh_t.vertices, dtype=np.float64)
        tris_t = np.asarray(mesh_t.triangles, dtype=np.int32)
        if mesh_t.has_vertex_colors():
            vc = (np.asarray(mesh_t.vertex_colors) * 255).astype(np.uint8)
        else:
            vc = np.full((len(verts_t), 3), VOXELIZER_DEFAULT_COLOR, dtype=np.uint8)
        nv = len(vc)

        if progress_callback:
            progress_callback(25, "表面采样...")

        n_samples = max(VOXELIZER_SURFACE_SAMPLES_MIN,
                        int(VOXELIZER_SURFACE_BASE / (voxel_size ** 2)))
        n_samples = min(n_samples, VOXELIZER_SURFACE_SAMPLES_MAX)

        try:
            tm = trimesh.Trimesh(vertices=verts_t, faces=tris_t, process=False)
            points, face_idx = trimesh.sample.sample_surface(tm, n_samples)
        except Exception:
            pcd = mesh_t.sample_points_uniformly(number_of_points=n_samples)
            points = np.asarray(pcd.points)
            face_idx = None

        if progress_callback:
            progress_callback(50, "颜色插值...")

        if face_idx is not None and len(face_idx) > 0:
            fv = tris_t[face_idx]
            fv = np.clip(fv, 0, nv - 1)
            v0 = verts_t[fv[:, 0]]; v1 = verts_t[fv[:, 1]]; v2 = verts_t[fv[:, 2]]
            eps = 1e-10
            d0 = np.linalg.norm(points - v0, axis=1) + eps
            d1 = np.linalg.norm(points - v1, axis=1) + eps
            d2 = np.linalg.norm(points - v2, axis=1) + eps
            w0, w1, w2 = 1 / d0, 1 / d1, 1 / d2
            w_sum = w0 + w1 + w2
            c0 = vc[fv[:, 0]].astype(np.float64)
            c1 = vc[fv[:, 1]].astype(np.float64)
            c2 = vc[fv[:, 2]].astype(np.float64)
            colors = ((w0[:, None] * c0 + w1[:, None] * c1 + w2[:, None] * c2) /
                      w_sum[:, None]).astype(np.uint8)
        else:
            from scipy.spatial import cKDTree
            tree = cKDTree(verts_t)
            _, nn = tree.query(points, k=1)
            colors = vc[nn]

        if not shell_only and len(points) > 0:
            points, colors = self._fill_interior(points, colors, vx, vy, vz)

        rgb332 = rgb_array_to_rgb332(colors)
        rgb332[rgb332 == 0] = 1

        coords = np.round(points).astype(np.int32)
        valid = ((coords[:, 0] >= 0) & (coords[:, 0] < vx) &
                 (coords[:, 1] >= 0) & (coords[:, 1] < vy) &
                 (coords[:, 2] >= 0) & (coords[:, 2] < vz))
        coords, rgb332 = coords[valid], rgb332[valid]

        hashes = (coords[:, 0].astype(np.uint32) * (vy * vz) +
                  coords[:, 1].astype(np.uint32) * vz +
                  coords[:, 2].astype(np.uint32))
        _, ui = np.unique(hashes, return_index=True)
        coords, rgb332 = coords[ui], rgb332[ui]

        if shell_only and len(coords) > 0:
            coords, rgb332 = self._extract_shell(coords, rgb332)

        self._points = np.column_stack([
            coords[:, 0].astype(np.uint8), coords[:, 1].astype(np.uint8),
            coords[:, 2].astype(np.uint8), rgb332])
        print(f"[体素化] {len(self._points)} 体素, {len(np.unique(rgb332))} 色")
        return self._points

    def _fill_interior(self, surf_pts, surf_colors, vx, vy, vz):
        """射线投射填充内部: 沿 Z 方向扫描, 奇偶规则填孔."""
        grid = np.zeros((vx, vy, vz), dtype=np.uint8)
        sc = np.round(surf_pts).astype(np.int32)
        valid = ((sc[:, 0] >= 0) & (sc[:, 0] < vx) &
                 (sc[:, 1] >= 0) & (sc[:, 1] < vy) &
                 (sc[:, 2] >= 0) & (sc[:, 2] < vz))
        sc, sclr = sc[valid], surf_colors[valid]
        hashes = (sc[:, 0].astype(np.uint32) * (vy * vz) +
                  sc[:, 1].astype(np.uint32) * vz +
                  sc[:, 2].astype(np.uint32))
        _, ui = np.unique(hashes, return_index=True)
        sc, sclr = sc[ui], sclr[ui]
        grid[sc[:, 0], sc[:, 1], sc[:, 2]] = 1
        color_map = {(sc[i, 0], sc[i, 1], sc[i, 2]): sclr[i] for i in range(len(sc))}

        interior_pts, interior_clr = [], []
        for x in range(vx):
            for y in range(vy):
                z_vals = np.where(grid[x, y, :] > 0)[0]
                if len(z_vals) < 2:
                    continue
                z_vals = sorted(z_vals)
                for seg in range(0, len(z_vals) - 1, 2):
                    zs, ze = z_vals[seg] + 1, z_vals[seg + 1]
                    for z in range(zs, ze):
                        interior_pts.append([x, y, z])
                        neighbor_colors = [color_map.get((x, y, zv), sclr[0]) for zv in z_vals]
                        avg_c = np.mean(neighbor_colors, axis=0).astype(np.uint8)
                        interior_clr.append(avg_c)

        if interior_pts:
            ip = np.array(interior_pts, dtype=np.float64) + 0.5
            ic = np.array(interior_clr, dtype=np.uint8)
            all_pts = np.vstack([surf_pts, ip])
            all_clr = np.vstack([surf_colors, ic])
            print(f"[填充] 表面 {len(surf_pts)} + 内部 {len(ip)}")
            return all_pts, all_clr
        return surf_pts, surf_colors

    # ── Wireframe ──

    def _voxelize_wireframe(self, scale, rot_x, rot_y, rot_z,
                            offset_x, offset_y, offset_z, auto_fit, margin,
                            edge_spacing, edge_pct, progress_callback):
        vx, vy, vz = self.vox_x, self.vox_y, self.vox_z
        mesh_t, fit_scale, model_size = self._transform_mesh(
            scale, rot_x, rot_y, rot_z, offset_x, offset_y, offset_z, auto_fit, margin)
        print(f"[线框] 缩放={fit_scale:.4f}, 边距={edge_spacing}, 保留{edge_pct:.0f}%最长边")

        if progress_callback:
            progress_callback(15, "提取网格边线...")

        verts_t = np.asarray(mesh_t.vertices, dtype=np.float64)
        tris_t = np.asarray(mesh_t.triangles, dtype=np.int32)
        tm = trimesh.Trimesh(vertices=verts_t, faces=tris_t, process=False)
        edges_all = tm.edges_unique
        if len(edges_all) == 0:
            return np.zeros((0, 4), dtype=np.uint8)

        ev = verts_t[edges_all]
        edge_vecs = ev[:, 1] - ev[:, 0]
        edge_lengths = np.linalg.norm(edge_vecs, axis=1)
        total_len = edge_lengths.sum()
        if total_len < 1e-6:
            return np.zeros((0, 4), dtype=np.uint8)

        median_len = np.median(edge_lengths[edge_lengths > 0]) if np.any(edge_lengths > 0) else 1.0
        tiny = edge_lengths < median_len * VOXELIZER_WIREFRAME_TINY_EDGE_RATIO
        active_lengths = edge_lengths.copy()
        active_lengths[tiny] = 0
        active_total = active_lengths.sum()
        if active_total < 1e-6:
            active_total = 1.0

        sample_count = int(active_total / max(edge_spacing, VOXELIZER_WIREFRAME_EDGE_SPACING_MIN))
        sample_count = max(VOXELIZER_WIREFRAME_MIN_SAMPLES, int(sample_count * edge_pct / 100.0))
        sample_count = min(sample_count, VOXELIZER_SURFACE_SAMPLES_MAX)

        n_per_edge = np.maximum(1, (active_lengths / active_total * sample_count).astype(np.int32))
        n_per_edge[tiny] = 0
        while n_per_edge.sum() > sample_count:
            idx = n_per_edge.argmax()
            if n_per_edge[idx] > 1:
                n_per_edge[idx] -= 1
            else:
                break

        print(f"[线框] {len(edges_all):,} 边, {sample_count:,} 采样点 (edge_pct={edge_pct:.0f}%)")

        if progress_callback:
            progress_callback(40, f"沿 {len(edges_all):,} 边采样 ({n_per_edge.sum():,} 点)...")

        if mesh_t.has_vertex_colors():
            vc = (np.asarray(mesh_t.vertex_colors) * 255).astype(np.uint8)
        else:
            vc = np.full((len(verts_t), 3), VOXELIZER_DEFAULT_COLOR, dtype=np.uint8)
        nv = len(vc)
        vc = vc[:, :3].copy()

        eidx_flat = []
        for ei in range(len(edges_all)):
            n = int(n_per_edge[ei])
            if n == 0:
                continue
            eidx_flat.extend([ei] * n)
        eidx = np.array(eidx_flat)
        if len(eidx) == 0:
            return np.zeros((0, 4), dtype=np.uint8)

        v0 = ev[eidx, 0]; v1 = ev[eidx, 1]
        c0 = vc[np.clip(edges_all[eidx, 0], 0, nv - 1)].astype(np.float32)
        c1 = vc[np.clip(edges_all[eidx, 1], 0, nv - 1)].astype(np.float32)

        n_per_list = [int(n_per_edge[ei]) for ei in range(len(edges_all)) if n_per_edge[ei] > 0]
        t_list = [np.linspace(0, 1, n, dtype=np.float32) for n in n_per_list]
        t_all = np.concatenate(t_list)
        t3 = t_all[:, np.newaxis]

        points = v0 + t3 * (v1 - v0)
        sample_colors = (c0 + t3 * (c1 - c0)).clip(0, 255).astype(np.uint8)

        coords = np.round(points).astype(np.int32)
        valid = ((coords[:, 0] >= 0) & (coords[:, 0] < vx) &
                 (coords[:, 1] >= 0) & (coords[:, 1] < vy) &
                 (coords[:, 2] >= 0) & (coords[:, 2] < vz))
        coords, sample_colors = coords[valid], sample_colors[valid]

        hashes = (coords[:, 0].astype(np.uint32) * (vy * vz) +
                  coords[:, 1].astype(np.uint32) * vz +
                  coords[:, 2].astype(np.uint32))
        _, ui = np.unique(hashes, return_index=True)
        coords, sample_colors = coords[ui], sample_colors[ui]

        rgb332 = rgb_array_to_rgb332(sample_colors)
        rgb332[rgb332 == 0] = 1

        self._points = np.column_stack([
            coords[:, 0].astype(np.uint8), coords[:, 1].astype(np.uint8),
            coords[:, 2].astype(np.uint8), rgb332])
        print(f"[线框] {len(self._points)} 体素, {len(np.unique(rgb332))} 色")
        return self._points

    # ── Vertex ──

    def _voxelize_vertex(self, scale, rot_x, rot_y, rot_z,
                         offset_x, offset_y, offset_z, auto_fit, margin,
                         voxel_size, progress_callback):
        vx, vy, vz = self.vox_x, self.vox_y, self.vox_z
        mesh_t, fit_scale, model_size = self._transform_mesh(
            scale, rot_x, rot_y, rot_z, offset_x, offset_y, offset_z, auto_fit, margin)
        print(f"[顶点] 缩放={fit_scale:.4f}, 体素尺寸={voxel_size}")

        if progress_callback:
            progress_callback(20, "提取顶点...")

        verts = np.asarray(mesh_t.vertices)
        n_verts = len(verts)

        if mesh_t.has_vertex_colors():
            vc = (np.asarray(mesh_t.vertex_colors) * 255).astype(np.uint8)
        else:
            vc = np.full((n_verts, 3), VOXELIZER_DEFAULT_COLOR, dtype=np.uint8)

        if voxel_size > VOXELIZER_VERTEX_VOXEL_SIZE_MERGE:
            coords = (np.round(verts / voxel_size) * voxel_size).astype(np.int32)
        else:
            coords = np.round(verts).astype(np.int32)

        if progress_callback:
            progress_callback(40, "去重...")

        valid = ((coords[:, 0] >= 0) & (coords[:, 0] < vx) &
                 (coords[:, 1] >= 0) & (coords[:, 1] < vy) &
                 (coords[:, 2] >= 0) & (coords[:, 2] < vz))
        coords, vc = coords[valid], vc[valid]

        combined = np.column_stack([coords.astype(np.uint32), vc.astype(np.uint32)])
        _, ui = np.unique(combined, axis=0, return_index=True)
        coords, vc = coords[ui], vc[ui]

        rgb332 = rgb_array_to_rgb332(vc)
        rgb332[rgb332 == 0] = 1

        self._points = np.column_stack([
            coords[:, 0].astype(np.uint8), coords[:, 1].astype(np.uint8),
            coords[:, 2].astype(np.uint8), rgb332])
        print(f"[顶点] {len(self._points)} 体素 (原始 {n_verts} 顶点 → {len(ui)} 唯一坐标+颜色, {len(np.unique(rgb332))} 色)")
        return self._points

    # ── Shell Extraction ──

    def _extract_shell(self, coords, colors):
        """Flood-fill 外壳提取."""
        vx, vy, vz = self.vox_x, self.vox_y, self.vox_z
        grid = np.zeros((vx, vy, vz), dtype=np.uint8)
        grid[coords[:, 0], coords[:, 1], coords[:, 2]] = 1
        padded = np.pad(grid, 1)
        outside = np.zeros_like(padded, dtype=bool)
        outside[0, :, :] = outside[-1, :, :] = True
        outside[:, 0, :] = outside[:, -1, :] = True
        outside[:, :, 0] = outside[:, :, -1] = True

        for _ in range(max(vx, vy, vz)):
            prev = outside.sum()
            e = outside.copy()
            e[1:, :, :] |= outside[:-1, :, :]; e[:-1, :, :] |= outside[1:, :, :]
            e[:, 1:, :] |= outside[:, :-1, :]; e[:, :-1, :] |= outside[:, 1:, :]
            e[:, :, 1:] |= outside[:, :, :-1]; e[:, :, :-1] |= outside[:, :, 1:]
            outside = e & (padded == 0)
            if outside.sum() == prev:
                break

        oc = outside[1:-1, 1:-1, 1:-1]
        fl = padded[1:-1, 1:-1, 1:-1] > 0
        nb = np.zeros_like(oc, dtype=bool)
        nb[1:, :, :] |= oc[:-1, :, :]; nb[:-1, :, :] |= oc[1:, :, :]
        nb[:, 1:, :] |= oc[:, :-1, :]; nb[:, :-1, :] |= oc[:, 1:, :]
        nb[:, :, 1:] |= oc[:, :, :-1]; nb[:, :, :-1] |= oc[:, :, 1:]
        sf = fl & nb

        sx, sy, sz = np.where(sf)
        hmap = {(int(coords[i, 0]), int(coords[i, 1]), int(coords[i, 2])): colors[i]
                for i in range(len(coords))}
        nc = np.array([hmap.get((int(sx[i]), int(sy[i]), int(sz[i])), 1)
                       for i in range(len(sx))], dtype=np.uint8)
        print(f"[外壳] {len(coords)} → {len(sx)}")
        return np.column_stack([sx.astype(np.int32), sy.astype(np.int32), sz.astype(np.int32)]), nc

    # ═══════════════════════════════════════════════════════════════════
    # Animation Voxelization
    # ═══════════════════════════════════════════════════════════════════

    def voxelize_animation(self, num_frames=ANIM_DEFAULT_NUM_FRAMES,
                           fps=VOXELIZER_ANIM_DEFAULT_FPS, anim_idx=0,
                           progress_callback=None, **kwargs):
        """对所有帧采样并体素化."""
        if not self._has_animation or self._anim_sampler is None:
            raise RuntimeError("模型没有动画数据")

        tmin, tmax = self._anim_parser.get_anim_range(anim_idx)
        times = np.linspace(tmin, tmax, num_frames)
        self._frames = []

        for i, t in enumerate(times):
            if progress_callback:
                progress_callback(int(10 + 80 * i / num_frames), f"动画帧 {i + 1}/{num_frames}")

            anim_mesh = self._anim_sampler.sample_mesh(t, anim_idx)
            if anim_mesh is None:
                continue

            v = np.asarray(anim_mesh.vertices, np.float64)
            f = np.asarray(anim_mesh.faces, np.int32)
            vc = getattr(anim_mesh.visual, 'vertex_colors', None)
            if vc is None:
                vc_arr = np.full((len(v), 3), VOXELIZER_DEFAULT_COLOR, np.float64) / 255
            else:
                vc_arr = np.asarray(vc)
                if vc_arr.ndim == 1:
                    vc_arr = vc_arr.reshape(len(v), -1)
                vc_arr = vc_arr[:, :3].astype(np.float64) / 255.0

            om = o3d.geometry.TriangleMesh()
            om.vertices = o3d.utility.Vector3dVector(v)
            om.triangles = o3d.utility.Vector3iVector(f)
            om.vertex_colors = o3d.utility.Vector3dVector(vc_arr)

            saved, self.mesh = self.mesh, om
            self.voxelize(**kwargs)
            if self._points is not None and len(self._points) > 0:
                self._frames.append(self._points.copy())
            self.mesh = saved

        self._points = self._frames[0] if self._frames else None
        print(f"[动画] {len(self._frames)}/{num_frames} 帧体素化完成")
        return self._frames

    # ═══════════════════════════════════════════════════════════════════
    # Properties
    # ═══════════════════════════════════════════════════════════════════

    @property
    def voxel_count(self):
        return len(self._points) if self._points is not None else 0

    @property
    def points(self):
        return self._points

    @property
    def frames(self):
        return self._frames

    @property
    def frame_count(self):
        return len(self._frames)

    @property
    def has_animation(self):
        return self._has_animation

    def get_preview_points(self, max_points=PREVIEW_MAX_POINTS_MODEL):
        if self._points is None:
            return None
        n = len(self._points)
        if n > max_points:
            return self._points[np.random.choice(n, min(n, max_points), replace=False)]
        return self._points

    def get_model_info(self):
        if self.mesh is None:
            return {}
        verts = np.asarray(self.mesh.vertices)
        tris = np.asarray(self.mesh.triangles)
        bbox = self.mesh.get_axis_aligned_bounding_box()
        ms = bbox.max_bound - bbox.min_bound
        has_vc = self.mesh.has_vertex_colors()
        vc_count = len(np.unique((np.asarray(self.mesh.vertex_colors) * 255).astype(np.uint8), axis=0)) if has_vc else 0
        return {
            'vertices': len(verts), 'faces': len(tris),
            'size_x': ms[0], 'size_y': ms[1], 'size_z': ms[2],
            'has_vertex_colors': has_vc, 'unique_colors': vc_count,
            'has_animation': self._has_animation, 'anim_type': self._anim_type,
        }
