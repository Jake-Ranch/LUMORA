#!/usr/bin/env python3
"""
GLB Animation — Point Cloud Frame Extractor & Interactive Viewer
=================================================================

Workflow:
  1. Parse GLB animation, get frame time points
  2. Load scene with trimesh (preserves textures)
  3. For each frame: apply animation transforms, bake vertex colors via
     visual.to_color(), sample vertices + edges
  4. Save all frame point clouds to .npz cache
  5. Load cache and start interactive playback

Sampling: vertex + edge/wireframe (same algorithm as glb_voxel_open3d_gui.py)

Usage:
  python anim_pointcloud_viewer.py [glb_file_path]

Dependencies:
  pip install trimesh numpy matplotlib Pillow
"""

import sys
import os
import json
import struct
import time
import gc
from pathlib import Path

import numpy as np
import trimesh
import trimesh.visual
import trimesh.visual.texture

# matplotlib
import matplotlib
matplotlib.use('TkAgg')
import matplotlib.pyplot as plt
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure
import tkinter as tk
from tkinter import ttk

# =========================================================================
# GLB/GLTF Animation Parser (from voxel_slicer_only_shell.py)
# =========================================================================

class GltfAnimParser:
    """Parse animations, skins, and mesh attributes from GLB/GLTF files."""

    _CTYPE_MAP = {
        5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16,
        5125: np.uint32, 5126: np.float32,
    }
    _TYPE_DIM = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4, 'MAT4': 16}

    def __init__(self):
        self.json = {}
        self.binary_blob = b''
        self.has_animation = False
        self.animation_type = 'none'
        self._meshes_with_skin = []

    def load(self, filepath):
        raw = Path(filepath).read_bytes()
        if raw[:4] == b'glTF':
            self._parse_glb(raw)
        else:
            self._parse_gltf(filepath)
        return self._extract_animation_info()

    def _parse_glb(self, data):
        magic, version, total_len = struct.unpack_from('<III', data, 0)
        if magic != 0x46546C67:
            raise RuntimeError(f"Invalid GLB magic: {magic:#x}")
        offset = 12
        while offset < len(data):
            chunk_len, chunk_type = struct.unpack_from('<II', data, offset)
            offset += 8
            chunk_data = data[offset:offset + chunk_len]
            offset += chunk_len
            if chunk_type == 0x4E4F534A:
                self.json = json.loads(chunk_data.decode('utf-8'))
            elif chunk_type == 0x004E4942:
                self.binary_blob = chunk_data

    def _parse_gltf(self, filepath):
        with open(filepath, 'r', encoding='utf-8') as f:
            self.json = json.load(f)
        base = os.path.dirname(filepath)
        for buf in self.json.get('buffers', []):
            uri = buf.get('uri', '')
            if uri and not uri.startswith('data:'):
                bin_path = os.path.join(base, uri)
                if os.path.exists(bin_path):
                    self.binary_blob = Path(bin_path).read_bytes()

    def _extract_animation_info(self):
        animations = self.json.get('animations', [])
        if not animations:
            self.has_animation = False
            self.animation_type = 'none'
            return False
        self.has_animation = True
        animated_nodes = set()
        for anim in animations:
            for ch in anim.get('channels', []):
                animated_nodes.add(ch['target']['node'])
        skins = self.json.get('skins', [])
        for skin in skins:
            joint_set = set(skin.get('joints', []))
            if animated_nodes & joint_set:
                self.animation_type = 'skeletal'
                for node_idx, node in enumerate(self.json.get('nodes', [])):
                    sid = node.get('skin')
                    if sid is not None and node.get('mesh') is not None:
                        self._meshes_with_skin.append(
                            (node_idx, node['mesh'], sid))
                return True
        if animated_nodes:
            self.animation_type = 'node_trs'
            return True
        self.animation_type = 'none'
        return False

    def read_accessor(self, accessor_idx):
        acc = self.json['accessors'][accessor_idx]
        bv = self.json['bufferViews'][acc.get('bufferView', 0)]
        dtype = self._CTYPE_MAP[acc['componentType']]
        dim = self._TYPE_DIM[acc['type']]
        count = acc['count']
        byte_offset = bv.get('byteOffset', 0) + acc.get('byteOffset', 0)
        byte_stride = bv.get('byteStride', None)
        elem_size = np.dtype(dtype).itemsize * dim
        if byte_stride is not None and byte_stride != elem_size:
            data = np.zeros(count * dim, dtype=dtype)
            for i in range(count):
                off = byte_offset + i * byte_stride
                chunk = self.binary_blob[off:off + elem_size]
                data[i * dim:(i + 1) * dim] = np.frombuffer(chunk, dtype=dtype)
        else:
            offset_end = byte_offset + count * elem_size
            data = np.frombuffer(self.binary_blob[byte_offset:offset_end], dtype=dtype)
        return data.reshape(count, dim) if dim > 1 else data

    def read_accessor_flat(self, accessor_idx):
        return self.read_accessor(accessor_idx).flatten()

    def get_anim_range(self, anim_idx=0):
        anim = self.json['animations'][anim_idx]
        min_t, max_t = float('inf'), float('-inf')
        for sampler in anim['samplers']:
            times = self.read_accessor(sampler['input'])
            min_t = min(min_t, float(times.min()))
            max_t = max(max_t, float(times.max()))
        return min_t, max_t

    def get_channel_data(self, anim_idx=0):
        anim = self.json['animations'][anim_idx]
        sampler_cache = {}
        for si, sampler in enumerate(anim['samplers']):
            times = self.read_accessor(sampler['input']).astype(np.float32)
            values = self.read_accessor(sampler['output']).astype(np.float32)
            sampler_cache[si] = {
                'times': times,
                'values': values,
                'interpolation': sampler.get('interpolation', 'LINEAR'),
            }
        channels = []
        for ch in anim['channels']:
            s = sampler_cache[ch['sampler']]
            channels.append((ch['target']['node'], ch['target']['path'], s))
        return channels

    def get_anim_count(self):
        return len(self.json.get('animations', []))

    def get_skin_data(self, skin_idx):
        skin = self.json['skins'][skin_idx]
        joints = skin['joints']
        ibm_acc = skin.get('inverseBindMatrices')
        if ibm_acc is not None:
            ibm = self.read_accessor(ibm_acc).reshape(-1, 4, 4)
        else:
            ibm = np.tile(np.eye(4, dtype=np.float32), (len(joints), 1, 1))
        return joints, ibm

    def get_all_nodes(self):
        return self.json.get('nodes', [])


class AnimSampler:
    """Evaluate GLTF animation at any time point, return world transforms."""

    @staticmethod
    def slerp(q0, q1, t):
        q0, q1 = np.asarray(q0, np.float32), np.asarray(q1, np.float32)
        dot = np.dot(q0, q1)
        if dot < 0.0:
            q1, dot = -q1, -dot
        if dot > 0.9995:
            result = q0 + t * (q1 - q0)
            return result / np.linalg.norm(result)
        theta_0 = np.arccos(dot)
        sin_theta_0 = np.sin(theta_0)
        theta = theta_0 * t
        sin_theta = np.sin(theta)
        s0 = np.cos(theta) - dot * sin_theta / sin_theta_0
        s1 = sin_theta / sin_theta_0
        return s0 * q0 + s1 * q1

    @staticmethod
    def quat_to_matrix(q):
        qx, qy, qz, qw = q
        return np.array([
            [1 - 2*qy*qy - 2*qz*qz, 2*qx*qy - 2*qz*qw, 2*qx*qz + 2*qy*qw, 0],
            [2*qx*qy + 2*qz*qw, 1 - 2*qx*qx - 2*qz*qz, 2*qy*qz - 2*qx*qw, 0],
            [2*qx*qz - 2*qy*qw, 2*qy*qz + 2*qx*qw, 1 - 2*qx*qx - 2*qy*qy, 0],
            [0, 0, 0, 1],
        ], dtype=np.float32)

    @staticmethod
    def compose_trs(translation, rotation_xyzw, scale):
        T = np.eye(4, dtype=np.float32)
        T[:3, 3] = translation
        R = AnimSampler.quat_to_matrix(rotation_xyzw)
        S = np.diag([scale[0], scale[1], scale[2], 1.0]).astype(np.float32)
        return T @ R @ S

    def __init__(self, parser):
        self.parser = parser
        self.nodes = parser.get_all_nodes()
        self._parent_of = {}
        self._children_of = {}
        self._build_hierarchy()

    def _build_hierarchy(self):
        for i, node in enumerate(self.nodes):
            for child_idx in node.get('children', []):
                self._parent_of[child_idx] = i
            self._children_of.setdefault(i, [])
        for i, node in enumerate(self.nodes):
            for child_idx in node.get('children', []):
                if i not in self._children_of:
                    self._children_of[i] = []
                self._children_of[i].append(child_idx)

    @staticmethod
    def _interpolate_value(times, values, t, interpolation):
        if t <= times[0]:
            return values[0].copy()
        if t >= times[-1]:
            return values[-1].copy()
        lo, hi = 0, len(times) - 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if times[mid] <= t:
                lo = mid
            else:
                hi = mid
        if interpolation == 'STEP':
            return values[lo].copy()
        alpha = float((t - times[lo]) / (times[hi] - times[lo] + 1e-12))
        return values[lo] + alpha * (values[hi] - values[lo])

    def _get_local_transform(self, node_idx, time, channel_map):
        node = self.nodes[node_idx] if node_idx < len(self.nodes) else {}
        t_def = np.array(node.get('translation', [0, 0, 0]), dtype=np.float32)
        r_def = np.array(node.get('rotation', [0, 0, 0, 1]), dtype=np.float32)
        s_def = np.array(node.get('scale', [1, 1, 1]), dtype=np.float32)
        for path in ('translation', 'rotation', 'scale'):
            key = (node_idx, path)
            if key in channel_map:
                cd = channel_map[key]
                val = self._interpolate_value(
                    cd['times'], cd['values'], time, cd['interpolation'])
                if path == 'translation':
                    t_def = val
                elif path == 'rotation':
                    r_def = val
                elif path == 'scale':
                    s_def = val
        r_def = r_def / (np.linalg.norm(r_def) + 1e-12)
        return self.compose_trs(t_def, r_def, s_def)

    def compute_world_matrices(self, time, anim_idx=0):
        channels = self.parser.get_channel_data(anim_idx)
        channel_map = {}
        for node_idx, path, cd in channels:
            channel_map[(node_idx, path)] = cd
        world = {}
        roots = [i for i in range(len(self.nodes)) if i not in self._parent_of]
        queue = list(roots)
        while queue:
            node_idx = queue.pop(0)
            local = self._get_local_transform(node_idx, time, channel_map)
            parent = self._parent_of.get(node_idx)
            if parent is not None and parent in world:
                w = world[parent] @ local
            else:
                w = local
            world[node_idx] = w.astype(np.float32)
            for child in self._children_of.get(node_idx, []):
                if child not in queue:
                    queue.append(child)
        return world


# =========================================================================
# Node name -> node index mapping (for matching scene graph to animation)
# =========================================================================

def build_node_name_to_index(parser):
    """Build {node_name: node_index} mapping from GLTF nodes."""
    mapping = {}
    for i, node in enumerate(parser.get_all_nodes()):
        name = node.get('name', f'node_{i}')
        mapping[name] = i
    return mapping


# =========================================================================
# Point cloud sampling (vertex + edge/wireframe, same as glb_voxel_open3d_gui.py)
# =========================================================================

# (vertex-only sampling — no separate function needed, vertices are used directly)


# =========================================================================
# Frame extractor — uses trimesh scene for proper texture/color handling
# =========================================================================

class PointCloudExtractor:
    """Batch extract point clouds for all animation frames."""

    def __init__(self, glb_path, num_frames=60,
                 progress_callback=None, log_callback=None):
        self.glb_path = glb_path
        self.num_frames = num_frames
        self.progress_callback = progress_callback or (lambda p, msg: None)
        self.log_callback = log_callback or (lambda msg: None)

    def extract_all(self):
        """Extract all frame point clouds. Returns (frames_data, anim_info)."""
        t0_total = time.time()

        self.log_callback("Loading GLB scene with textures...")
        self.progress_callback(0, "Loading scene...")

        # Load scene via trimesh — preserves textures and materials
        scene = trimesh.load(self.glb_path)
        self.log_callback(f"Scene: {len(scene.geometry)} geometries")

        # Parse raw GLB for animation data
        parser = GltfAnimParser()
        has_anim = parser.load(self.glb_path)

        sampler = AnimSampler(parser) if has_anim else None
        tmin, tmax = parser.get_anim_range(0) if has_anim else (0, 0)
        duration = tmax - tmin
        anim_type = parser.animation_type

        if has_anim:
            frame_times = np.linspace(tmin, tmax, self.num_frames, dtype=np.float32)
            self.log_callback(
                f"Animation: {anim_type}, duration={duration:.3f}s, "
                f"{self.num_frames} frames")
        else:
            # Static model: just one frame at time 0
            self.num_frames = 1
            frame_times = np.array([0.0], dtype=np.float32)
            self.log_callback("Static model (no animation) — extracting 1 frame")

        # Build node_name -> node_index mapping
        name_to_idx = build_node_name_to_index(parser)

        # Build scene node_name -> trimesh geometry mapping
        # trimesh scene graph uses the node names from the GLTF
        scene_geom_by_name = {}
        if hasattr(scene, 'graph'):
            for node_name in scene.graph.nodes:
                frame_data = scene.graph[node_name]
                # frame_data is (transform_or_geom, geometry_name)
                # For mesh nodes: (Trimesh, str)
                # For transform-only nodes: (ndarray(4,4) matrix, str)
                geom, gname = frame_data
                if isinstance(geom, trimesh.Trimesh):
                    scene_geom_by_name[node_name] = geom
                    # Also index by geometry key name
                    if gname and gname not in scene_geom_by_name:
                        scene_geom_by_name[gname] = geom

        # Also try direct geometry iteration (for meshes not in scene graph)
        for geom_key in scene.geometry:
            if geom_key not in scene_geom_by_name:
                g = scene.geometry[geom_key]
                if isinstance(g, trimesh.Trimesh):
                    scene_geom_by_name[geom_key] = g

        # Build node_index -> list of trimesh geometries
        # Each mesh node may have a geometry with name matching the mesh name
        # We need to find which scene node (by name) maps to which GLTF node index
        node_to_geom = {}  # node_idx -> [Trimesh]

        # First pass: map by mesh name (geometry key is like "engineBlock_lambert2_0")
        for node_idx, node in enumerate(parser.get_all_nodes()):
            mesh_idx = node.get('mesh')
            if mesh_idx is None:
                continue
            mesh_name = parser.json['meshes'][mesh_idx].get('name', '')
            node_name = node.get('name', '')

            # Try matching by geometry key
            for geom_key, geom in scene_geom_by_name.items():
                # geom_key format: "meshName_materialName_primIdx"
                # or just node name
                if geom_key.startswith(mesh_name) or geom_key == node_name:
                    if node_idx not in node_to_geom:
                        node_to_geom[node_idx] = []
                    if geom not in node_to_geom[node_idx]:
                        node_to_geom[node_idx].append(geom)

        # Second pass: map by node name
        for node_idx, node in enumerate(parser.get_all_nodes()):
            node_name = node.get('name', '')
            if node_name and node_name in scene_geom_by_name:
                geom = scene_geom_by_name[node_name]
                if node_idx not in node_to_geom:
                    node_to_geom[node_idx] = []
                if geom not in node_to_geom[node_idx]:
                    node_to_geom[node_idx].append(geom)

        self.log_callback(f"Mapped {len(node_to_geom)} nodes to geometries")

        # Extract frames
        frames_data = []
        self.log_callback(f"Extracting {self.num_frames} frame point clouds...")

        for fi in range(self.num_frames):
            t_frame = time.time()
            t = float(frame_times[fi])
            pct = int((fi + 1) / self.num_frames * 100)
            self.progress_callback(pct, f"Frame {fi+1}/{self.num_frames} (t={t:.2f}s)")

            # Compute world matrices for this time
            if sampler is not None:
                world_mats = sampler.compute_world_matrices(t, anim_idx=0)
            else:
                # Static model: use identity for all nodes
                world_mats = {}

            # Apply transforms to geometry and merge
            all_verts, all_colors = [], []

            for node_idx, geoms in node_to_geom.items():
                wm = world_mats.get(node_idx, np.eye(4, dtype=np.float32))

                for geom in geoms:
                    if geom is None or len(geom.vertices) == 0:
                        continue

                    # Copy geometry to avoid mutating original
                    g = geom.copy()

                    # Transform vertices to world space
                    v = g.vertices.astype(np.float64)
                    v4 = np.column_stack([v, np.ones(len(v), dtype=np.float64)])
                    world_v = (v4 @ wm.T)[:, :3]

                    # Bake texture -> vertex colors
                    vis = g.visual
                    vc = None
                    if isinstance(vis, trimesh.visual.TextureVisuals):
                        try:
                            color_vis = vis.to_color()
                            if (hasattr(color_vis, 'vertex_colors')
                                    and color_vis.vertex_colors is not None):
                                vc = np.asarray(
                                    color_vis.vertex_colors[:, :3], dtype=np.uint8)
                        except Exception:
                            pass
                    if vc is None and hasattr(vis, 'vertex_colors') and vis.vertex_colors is not None:
                        vc = np.asarray(vis.vertex_colors[:, :3], dtype=np.uint8)
                    if vc is None:
                        vc = np.full((len(world_v), 3), 150, dtype=np.uint8)

                    all_verts.append(world_v)
                    all_colors.append(vc)

            if not all_verts:
                self.log_callback(f"  [WARN] Frame {fi}: empty, skipping")
                frames_data.append((np.zeros((0, 3), dtype=np.float32),
                                    np.zeros((0, 3), dtype=np.uint8)))
                continue

            # Use vertices directly as point cloud (no edge sampling)
            pts = np.vstack(all_verts).astype(np.float32)
            cols = np.vstack(all_colors).astype(np.uint8)

            frames_data.append((pts, cols))

            elapsed = time.time() - t_frame
            self.log_callback(
                f"  Frame {fi+1}/{self.num_frames}: {len(pts):,} points, "
                f"{elapsed:.2f}s")

        # ── Static-vertex stabilization ──
        # Find vertices that stay still across the animation (engine block),
        # and use their centroid as the ABSOLUTE anchor for all frames.
        # This prevents the engine frame from drifting when pistons move.
        if len(frames_data) >= 2 and len(frames_data[0][0]) > 0:
            n_verts = len(frames_data[0][0])
            # Stack all frame positions: (num_frames, n_verts, 3)
            all_positions = np.stack([p for p, _ in frames_data], axis=0)
            # Per-vertex displacement range (max - min across frames)
            vertex_range = (all_positions.max(axis=0) - all_positions.min(axis=0)).max(axis=1)
            # Keep vertices that move less than 5% of median range → static
            median_range = np.median(vertex_range)
            static_mask = vertex_range < median_range * 0.05
            n_static = static_mask.sum()
            if n_static > 100:
                # Use static vertices' centroid in each frame to compute alignment
                static_positions = all_positions[:, static_mask, :]  # (F, K, 3)
                static_centroids = static_positions.mean(axis=1)      # (F, 3)
                ref_centroid = static_centroids[0]                     # frame 0 static center
                self.log_callback(
                    f"Static-vertex stabilization: {n_static}/{n_verts} static vertices "
                    f"({100*n_static/n_verts:.1f}%), "
                    f"ref=({ref_centroid[0]:.0f}, {ref_centroid[1]:.0f}, {ref_centroid[2]:.0f})")
                for fi in range(len(frames_data)):
                    pts, cols = frames_data[fi]
                    if len(pts) > 0:
                        offset = static_centroids[fi] - ref_centroid
                        frames_data[fi] = ((pts - offset).astype(np.float32), cols)
            else:
                self.log_callback(f"[WARN] Only {n_static} static vertices found, falling back to centroid")
                ref_centroid = frames_data[0][0].mean(axis=0)
                for fi in range(len(frames_data)):
                    pts, cols = frames_data[fi]
                    if len(pts) > 0:
                        offset = pts.mean(axis=0) - ref_centroid
                        frames_data[fi] = ((pts - offset).astype(np.float32), cols)
        elif len(frames_data) == 1 and len(frames_data[0][0]) > 0:
            # Single frame: just center it
            pts, cols = frames_data[0]
            frames_data[0] = ((pts - pts.mean(axis=0)).astype(np.float32), cols)

        total_elapsed = time.time() - t0_total
        total_points = sum(len(p) for p, c in frames_data)

        anim_info = {
            'glb_path': self.glb_path,
            'num_frames': self.num_frames,
            'frame_times': frame_times.tolist(),
            'duration': duration,
            'min_time': tmin,
            'max_time': tmax,
            'anim_type': anim_type,
            'extract_time': total_elapsed,
            'total_points': total_points,
        }
        self.log_callback(
            f"Done: {self.num_frames} frames, {total_points:,} total points, "
            f"{total_elapsed:.1f}s")
        return frames_data, anim_info


# =========================================================================
# NPZ Cache
# =========================================================================

def get_cache_path(glb_path, num_frames):
    glb_stem = Path(glb_path).stem
    return Path(glb_path).parent / f"{glb_stem}_vertex_{num_frames}f.npz"


def save_frames_cache(cache_path, frames_data, anim_info):
    save_dict = {}
    for fi, (pts, cols) in enumerate(frames_data):
        save_dict[f'f{fi}_pts'] = pts.astype(np.float32)
        save_dict[f'f{fi}_col'] = cols.astype(np.uint8)
    save_dict['num_frames'] = np.array(anim_info['num_frames'], dtype=np.int32)
    save_dict['frame_times'] = np.array(anim_info['frame_times'], dtype=np.float32)
    meta = {
        'glb_path': anim_info['glb_path'],
        'duration': anim_info['duration'],
        'anim_type': anim_info['anim_type'],
        'extract_time': anim_info['extract_time'],
        'total_points': anim_info['total_points'],
    }
    save_dict['meta_json'] = np.array(json.dumps(meta))
    np.savez_compressed(str(cache_path), **save_dict)
    return cache_path.stat().st_size / (1024 * 1024)


def load_frames_cache(cache_path):
    data = np.load(str(cache_path), allow_pickle=True)
    num_frames = int(data['num_frames'])
    frames_data = []
    for fi in range(num_frames):
        pts = data[f'f{fi}_pts']
        cols = data[f'f{fi}_col']
        frames_data.append((pts, cols))
    anim_info = {
        'num_frames': num_frames,
        'frame_times': data['frame_times'].tolist(),
    }
    meta = json.loads(str(data['meta_json']))
    anim_info.update(meta)
    return frames_data, anim_info


# =========================================================================
# Interactive Player GUI
# =========================================================================

class AnimationPointCloudViewer:
    """Interactive animated point cloud player — all frames pre-extracted."""

    def __init__(self, glb_path, num_frames=60):
        self.glb_path = glb_path
        self.num_frames = num_frames

        self.frames_data = []
        self.anim_info = {}
        self.current_frame = 0

        self.playing = False
        self.play_direction = 1
        self.loop_mode = 'cycle'
        self.fps = 15
        self._play_job = None
        self._extracting = False

        # Quaternion-based data rotation (no gimbal lock, correct drag after 90°)
        self._view_quat = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float64)  # w,x,y,z
        self._drag_active = False
        self._drag_start = None
        self._max_radius = 500.0  # set after data loaded
        self._range_scale = 1.0   # axis range multiplier

        # Manual transform sliders
        self._trans_x = 0.0
        self._trans_y = 0.0
        self._trans_z = 0.0
        self._yaw = 0.0     # rotation around Y axis (degrees)
        self._pitch = 0.0   # rotation around X axis (degrees)
        self._roll = 0.0    # rotation around Z axis (degrees)

        self._build_gui()
        self.root.after(200, self._check_cache_or_extract)

    # -- GUI Layout --

    def _build_gui(self):
        self.root = tk.Tk()
        model_name = Path(self.glb_path).stem
        self.root.title(f"{model_name} — Point Cloud Animation Viewer")
        self.root.geometry("1200x820")
        self.root.configure(bg='#f0f0f0')
        self.root.grid_rowconfigure(0, weight=1)
        self.root.grid_columnconfigure(0, weight=1)

        self._setup_3d_view()
        self._build_control_panel()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _setup_3d_view(self):
        self.fig = Figure(figsize=(8, 7), dpi=100)
        self.fig.patch.set_facecolor('white')
        self.ax = self.fig.add_subplot(111, projection='3d')
        self.ax.set_facecolor('white')
        self.ax.set_xticks([])
        self.ax.set_yticks([])
        self.ax.set_zticks([])
        for axis in [self.ax.xaxis, self.ax.yaxis, self.ax.zaxis]:
            axis.pane.set_edgecolor('#cccccc')
            axis.pane.set_facecolor('white')
            axis.pane.set_alpha(1.0)

        # Lock camera to default view — data rotation handles all interaction
        self.ax.view_init(elev=30, azim=-60)

        self.canvas = FigureCanvasTkAgg(self.fig, master=self.root)
        self.canvas.get_tk_widget().grid(row=0, column=0, sticky='nsew',
                                          padx=(5, 5), pady=(5, 0))

        self.scatter = self.ax.scatter([], [], [], c=[], s=1, marker='.', alpha=0.9)
        self.info_text = self.ax.text2D(0.5, 0.95, "Preparing...",
                                        transform=self.ax.transAxes,
                                        color='#666666', ha='center', fontsize=12)

        # Mouse bindings for data rotation
        self.canvas.mpl_connect('button_press_event', self._on_press)
        self.canvas.mpl_connect('button_release_event', self._on_release)
        self.canvas.mpl_connect('motion_notify_event', self._on_drag)
        self.canvas.mpl_connect('scroll_event', self._on_scroll)

    # ── Quaternion arcball (local-frame rotation, no direction reversal) ──

    @staticmethod
    def _arcball_map(x, y, w, h):
        """Map screen (x,y) to a point on the virtual trackball sphere."""
        nx = (2.0 * x / max(w, 1)) - 1.0
        ny = 1.0 - (2.0 * y / max(h, 1))
        r2 = nx * nx + ny * ny
        if r2 > 1.0:
            r = np.sqrt(r2)
            return np.array([nx / r, ny / r, 0.0])
        else:
            return np.array([nx, ny, np.sqrt(max(0.0, 1.0 - r2))])

    @staticmethod
    def _quat_from_arcball(p0, p1):
        """Quaternion [w,x,y,z] that rotates p0 to p1 on the sphere."""
        p0 = p0 / max(np.linalg.norm(p0), 1e-12)
        p1 = p1 / max(np.linalg.norm(p1), 1e-12)
        d = np.dot(p0, p1)
        if d > 0.99999:
            return np.array([1.0, 0.0, 0.0, 0.0])
        if d < -0.99999:
            perp = np.array([-p0[1], p0[0], 0.0])
            if np.linalg.norm(perp) < 1e-10:
                perp = np.array([-p0[2], 0.0, p0[0]])
            perp /= np.linalg.norm(perp)
            return np.array([0.0, perp[0], perp[1], perp[2]])
        axis = np.cross(p0, p1)
        s = np.sqrt((1.0 + d) * 2.0)
        return np.array([s * 0.5, axis[0] / s, axis[1] / s, axis[2] / s])

    @staticmethod
    def _quat_mul(q1, q2):
        """Quaternion multiplication: q1 * q2."""
        w1, x1, y1, z1 = q1
        w2, x2, y2, z2 = q2
        return np.array([
            w1*w2 - x1*x2 - y1*y2 - z1*z2,
            w1*x2 + x1*w2 + y1*z2 - z1*y2,
            w1*y2 - x1*z2 + y1*w2 + z1*x2,
            w1*z2 + x1*y2 - y1*x2 + z1*w2,
        ])

    @staticmethod
    def _quat_to_matrix(q):
        """Quaternion [w,x,y,z] → 3x3 rotation matrix."""
        w, x, y, z = q / np.linalg.norm(q)
        xx, yy, zz = x*x, y*y, z*z
        xy, xz, yz = x*y, x*z, y*z
        wx, wy, wz = w*x, w*y, w*z
        return np.array([
            [1-2*(yy+zz), 2*(xy-wz),   2*(xz+wy)],
            [2*(xy+wz),   1-2*(xx+zz), 2*(yz-wx)],
            [2*(xz-wy),   2*(yz+wx),   1-2*(xx+yy)],
        ])

    def _on_press(self, event):
        if event.inaxes != self.ax:
            return
        if event.button in (1, 2):
            self._drag_active = True
            self._drag_start = (event.x, event.y)

    def _on_release(self, event):
        self._drag_active = False
        self._drag_start = None

    def _on_drag(self, event):
        if not self._drag_active or self._drag_start is None:
            return
        if event.inaxes != self.ax or event.x is None or event.y is None:
            return

        fig_w = max(self.fig.bbox.width, 1)
        fig_h = max(self.fig.bbox.height, 1)

        p0 = self._arcball_map(self._drag_start[0], self._drag_start[1], fig_w, fig_h)
        p1 = self._arcball_map(event.x, event.y, fig_w, fig_h)

        if np.linalg.norm(p1 - p0) > 1e-8:
            dq = self._quat_from_arcball(p0, p1)
            # LOCAL-frame multiply: q_new = q_old * dq
            # dq rotates in the object's current frame → drag direction
            # never reverses, even after 180° flips.
            self._view_quat = self._quat_mul(self._view_quat, dq)

        self._drag_start = (event.x, event.y)
        self._display_current_frame()

    def _on_scroll(self, event):
        if event.inaxes != self.ax:
            return
        if event.button == 'up':
            self._range_scale = max(0.1, self._range_scale * 0.9)
        else:
            self._range_scale = min(5.0, self._range_scale * 1.1)
        self._range_scale = round(self._range_scale, 3)
        self.range_slider.set(self._range_scale * 100)
        self._apply_fixed_limits()
        self.canvas.draw_idle()

    def _apply_fixed_limits(self):
        """Set axis limits based on max_radius and range scale."""
        r = self._max_radius * self._range_scale * 1.1
        self.ax.set_xlim3d(-r, r)
        self.ax.set_ylim3d(-r, r)
        self.ax.set_zlim3d(-r, r)
        self.ax.set_box_aspect((1, 1, 1))

    def _build_control_panel(self):
        panel = tk.Frame(self.root, bg='#e8e8e8', height=190)
        panel.grid(row=1, column=0, sticky='ew', padx=5, pady=5)
        panel.grid_propagate(False)

        # -- Progress bar area --
        self.progress_frame = tk.Frame(panel, bg='#e8e8e8')
        self.progress_frame.pack(fill=tk.X, padx=15, pady=(5, 0))

        self.progress_bar = ttk.Progressbar(self.progress_frame, orient=tk.HORIZONTAL,
                                             length=400, mode='determinate')
        self.progress_bar.pack(side=tk.LEFT, padx=(0, 10))

        self.lbl_progress = tk.Label(self.progress_frame, text="",
                                      bg='#e8e8e8', fg='#666666',
                                      font=('Arial', 9))
        self.lbl_progress.pack(side=tk.LEFT)

        # -- Transform sliders row (XYZ translation + Roll/Pitch/Yaw) --
        xform_row = tk.Frame(panel, bg='#e8e8e8')
        xform_row.pack(fill=tk.X, padx=15, pady=(3, 0))

        tk.Label(xform_row, text="Trans:", bg='#e8e8e8', fg='#555555',
                 font=('Arial', 8, 'bold')).pack(side=tk.LEFT, padx=(0, 2))
        for label, attr in [("X", "_trans_x"), ("Y", "_trans_y"), ("Z", "_trans_z")]:
            tk.Label(xform_row, text=label, bg='#e8e8e8', fg='#888888',
                     font=('Arial', 7)).pack(side=tk.LEFT)
            s = tk.Scale(xform_row, from_=-300, to=300, orient=tk.HORIZONTAL,
                         length=90, showvalue=False, resolution=1,
                         command=lambda v, a=attr: self._on_xform_change(a, v),
                         bg='#e8e8e8', troughcolor='#cccccc', highlightthickness=0)
            s.set(0)
            s.pack(side=tk.LEFT, padx=(0, 4))
            setattr(self, f'_slider{attr}', s)

        tk.Label(xform_row, text="  Rot:", bg='#e8e8e8', fg='#555555',
                 font=('Arial', 8, 'bold')).pack(side=tk.LEFT, padx=(8, 2))
        for label, attr, rng in [("Yaw", "_yaw", 180), ("Pitch", "_pitch", 180), ("Roll", "_roll", 180)]:
            tk.Label(xform_row, text=label, bg='#e8e8e8', fg='#888888',
                     font=('Arial', 7)).pack(side=tk.LEFT)
            s = tk.Scale(xform_row, from_=-rng, to=rng, orient=tk.HORIZONTAL,
                         length=90, showvalue=False, resolution=1,
                         command=lambda v, a=attr: self._on_xform_change(a, v),
                         bg='#e8e8e8', troughcolor='#cccccc', highlightthickness=0)
            s.set(0)
            s.pack(side=tk.LEFT, padx=(0, 4))
            setattr(self, f'_slider{attr}', s)

        # Reset xform button
        tk.Button(xform_row, text="Reset", command=self._reset_xform,
                  bg='#d0d0d0', fg='#333333', font=('Arial', 7),
                  relief='raised', padx=6, pady=1, cursor='hand2').pack(side=tk.LEFT, padx=(4, 0))

        # -- Control buttons row --
        ctrl_row = tk.Frame(panel, bg='#e8e8e8')
        ctrl_row.pack(fill=tk.X, padx=15, pady=5)

        ctrl_left = tk.Frame(ctrl_row, bg='#e8e8e8')
        ctrl_left.pack(side=tk.LEFT)

        # Play/Pause
        self.btn_play = tk.Button(ctrl_left, text="Play", command=self._toggle_play,
                                   bg='#d0d0d0', fg='#333333',
                                   font=('Arial', 11, 'bold'),
                                   relief='raised', padx=15, pady=3, cursor='hand2',
                                   state='disabled')
        self.btn_play.pack(side=tk.LEFT, padx=3)

        # Prev/Next frame
        self.btn_prev = tk.Button(ctrl_left, text="< Prev", command=self._prev_frame,
                                   bg='#d0d0d0', fg='#333333',
                                   font=('Arial', 10),
                                   relief='raised', padx=10, pady=3, cursor='hand2',
                                   state='disabled')
        self.btn_prev.pack(side=tk.LEFT, padx=2)

        self.btn_next = tk.Button(ctrl_left, text="Next >", command=self._next_frame,
                                   bg='#d0d0d0', fg='#333333',
                                   font=('Arial', 10),
                                   relief='raised', padx=10, pady=3, cursor='hand2',
                                   state='disabled')
        self.btn_next.pack(side=tk.LEFT, padx=2)

        # Frame slider
        self.frame_slider = tk.Scale(ctrl_left, from_=0, to=59,
                                      orient=tk.HORIZONTAL, length=300,
                                      command=self._on_slider_move,
                                      bg='#e8e8e8', fg='#333333',
                                      troughcolor='#cccccc', highlightthickness=0,
                                      font=('Arial', 8), state='disabled')
        self.frame_slider.pack(side=tk.LEFT, padx=5)

        # Frame label
        self.lbl_frame = tk.Label(ctrl_left, text="-/--", bg='#e8e8e8', fg='#333333',
                                   font=('Consolas', 10), width=8)
        self.lbl_frame.pack(side=tk.LEFT, padx=3)

        # -- Right side parameters --
        ctrl_right = tk.Frame(ctrl_row, bg='#e8e8e8')
        ctrl_right.pack(side=tk.RIGHT)

        # Speed
        tk.Label(ctrl_right, text="Speed:", bg='#e8e8e8', fg='#666666',
                 font=('Arial', 9)).pack(side=tk.LEFT, padx=(0, 2))
        self.speed_var = tk.IntVar(value=15)
        speed_spin = tk.Spinbox(ctrl_right, from_=1, to=60, textvariable=self.speed_var,
                                 width=4, bg='white', fg='#333333', font=('Consolas', 9),
                                 relief='sunken', command=self._on_speed_change)
        speed_spin.pack(side=tk.LEFT, padx=2)
        tk.Label(ctrl_right, text="fps", bg='#e8e8e8', fg='#666666',
                 font=('Arial', 8)).pack(side=tk.LEFT, padx=(0, 10))

        # Loop mode
        self.loop_var = tk.StringVar(value='cycle')
        cmb_loop = ttk.Combobox(ctrl_right, textvariable=self.loop_var,
                                 values=['cycle', 'pingpong'], state='readonly',
                                 width=8, font=('Arial', 9))
        cmb_loop.pack(side=tk.LEFT, padx=3)
        cmb_loop.bind('<<ComboboxSelected>>',
                       lambda e: setattr(self, 'loop_mode', self.loop_var.get()))

        # Display points
        tk.Label(ctrl_right, text="Disp:", bg='#e8e8e8', fg='#666666',
                 font=('Arial', 9)).pack(side=tk.LEFT, padx=(10, 2))
        self.display_var = tk.IntVar(value=15000)
        display_spin = tk.Spinbox(ctrl_right, from_=2000, to=100000, increment=2000,
                                   textvariable=self.display_var, width=6,
                                   bg='white', fg='#333333', font=('Consolas', 9),
                                   relief='sunken', command=self._on_display_change)
        display_spin.pack(side=tk.LEFT, padx=2)

        # Range (zoom)
        tk.Label(ctrl_right, text="Range:", bg='#e8e8e8', fg='#666666',
                 font=('Arial', 9)).pack(side=tk.LEFT, padx=(10, 2))
        self.range_slider = tk.Scale(ctrl_right, from_=10, to=300,
                                      orient=tk.HORIZONTAL, length=120,
                                      command=self._on_range_change,
                                      bg='#e8e8e8', fg='#333333',
                                      troughcolor='#cccccc', highlightthickness=0,
                                      font=('Arial', 8))
        self.range_slider.set(100)
        self.range_slider.pack(side=tk.LEFT, padx=2)

        self.lbl_info = tk.Label(ctrl_right, text="", bg='#e8e8e8', fg='#999999',
                                  font=('Arial', 8))
        self.lbl_info.pack(side=tk.LEFT, padx=(15, 0))

        # -- Keyboard shortcuts --
        self.root.bind('<space>', lambda e: self._toggle_play())
        self.root.bind('<Left>', lambda e: self._prev_frame())
        self.root.bind('<Right>', lambda e: self._next_frame())
        self.root.bind('<Home>', lambda e: self._goto_frame(0))
        self.root.bind('<End>', lambda e: self._goto_frame(
            len(self.frames_data) - 1 if self.frames_data else 0))
        self.root.bind('<r>', lambda e: self._reset_view())
        self.root.bind('<R>', lambda e: self._reset_view())

    def _reset_view(self):
        """Reset rotation, range, and transforms to defaults."""
        self._view_quat = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float64)
        self._range_scale = 1.0
        self.range_slider.set(100)
        self._reset_xform()
        self._apply_fixed_limits()
        if self.frames_data:
            self._display_current_frame()

    # -- Cache check / extraction --

    def _check_cache_or_extract(self):
        cache_path = get_cache_path(self.glb_path, self.num_frames)
        if cache_path.exists():
            self._log(f"Cache found: {cache_path.name}")
            self._log(f"Size: {cache_path.stat().st_size / (1024*1024):.1f} MB")
            self._log("Loading...")
            self._load_from_cache(cache_path)
        else:
            self._log(f"No cache found, extracting point clouds...")
            self._log(f"Target: {self.num_frames} frames, vertex-only sampling")
            self._start_extract()

    def _load_from_cache(self, cache_path):
        import threading

        def load_worker():
            try:
                t0 = time.time()
                frames_data, anim_info = load_frames_cache(cache_path)
                elapsed = time.time() - t0
                self.root.after(0, lambda: self._on_cache_loaded(
                    frames_data, anim_info, elapsed))
            except Exception as e:
                import traceback
                traceback.print_exc()
                self.root.after(0, lambda e=e: self._on_extract_error(str(e)))

        threading.Thread(target=load_worker, daemon=True).start()

    def _on_cache_loaded(self, frames_data, anim_info, load_time):
        self.frames_data = frames_data
        self.anim_info = anim_info
        self.num_frames = len(frames_data)

        self._compute_global_bounds()
        self._setup_ui_for_data(anim_info, load_time)

    def _compute_global_bounds(self):
        """Compute max radius from centroid across ALL frames for spherical bounds."""
        all_pts = []
        for pts, _ in self.frames_data:
            if len(pts) > 0:
                all_pts.append(pts)
        if not all_pts:
            self._max_radius = 500.0
            return
        all_cat = np.vstack(all_pts)
        centroid = all_cat.mean(axis=0)
        dists = np.linalg.norm(all_cat - centroid, axis=1)
        self._max_radius = float(dists.max())
        self._apply_fixed_limits()

    def _setup_ui_for_data(self, anim_info, load_time=0):
        """Configure UI based on whether this is animation or static model."""
        is_static = (anim_info.get('anim_type', 'none') == 'none')

        if is_static:
            # Static model: hide playback controls
            self.btn_play.configure(text="Static", state='disabled')
            self.btn_prev.configure(state='disabled')
            self.btn_next.configure(state='disabled')
            self.frame_slider.configure(state='disabled')
            self.frame_slider.configure(to=0)
            self.lbl_frame.configure(text="static")
            self.root.title(f"{Path(self.glb_path).stem} — Static Model | "
                           f"{len(self.frames_data[0][0]):,} vertices")
            self.lbl_info.configure(text="Static model")
            if load_time > 0:
                self.lbl_info.configure(text=f"Loaded {load_time:.1f}s | static")
        else:
            self.frame_slider.configure(to=self.num_frames - 1, state='normal')
            self.btn_play.configure(state='normal')
            self.btn_prev.configure(state='normal')
            self.btn_next.configure(state='normal')

            total_pts = sum(len(p) for p, c in self.frames_data)
            model_name = Path(self.glb_path).stem
            self.root.title(
                f"{model_name} — {self.num_frames}frames | "
                f"{total_pts:,} pts | {anim_info.get('duration', 0):.1f}s")
            if load_time > 0:
                self.lbl_info.configure(
                    text=f"Loaded {load_time:.1f}s | "
                         f"{anim_info.get('anim_type', '?')}")
        self.lbl_progress.configure(text="Ready")
        self.progress_bar.configure(value=100)
        self._log(f"Loaded: {self.num_frames} frames")
        self._goto_frame(0)
        self.fig.canvas.draw_idle()

    def _start_extract(self):
        import threading
        self._extracting = True
        self.btn_play.configure(text="Wait...", state='disabled')

        def extract_worker():
            try:
                extractor = PointCloudExtractor(
                    self.glb_path,
                    num_frames=self.num_frames,
                    progress_callback=lambda p, msg: self.root.after(
                        0, lambda: self._on_extract_progress(p, msg)),
                    log_callback=lambda msg: self.root.after(
                        0, lambda: self._log(msg)),
                )
                frames_data, anim_info = extractor.extract_all()
                self.root.after(0, lambda: self._on_extract_done(frames_data, anim_info))
            except Exception as e:
                import traceback
                traceback.print_exc()
                self.root.after(0, lambda e=e: self._on_extract_error(str(e)))

        threading.Thread(target=extract_worker, daemon=True).start()

    def _on_extract_progress(self, pct, msg):
        self.progress_bar.configure(value=pct)
        self.lbl_progress.configure(text=msg)

    def _on_extract_done(self, frames_data, anim_info):
        self._extracting = False
        self.frames_data = frames_data
        self.anim_info = anim_info
        self.num_frames = len(frames_data)

        # Save cache
        cache_path = get_cache_path(self.glb_path, self.num_frames)
        self._log(f"Saving cache to: {cache_path.name}")
        size_mb = save_frames_cache(cache_path, frames_data, anim_info)
        self._log(f"Cache size: {size_mb:.1f} MB")

        self._compute_global_bounds()
        self._setup_ui_for_data(anim_info)
        extract_time = anim_info.get('extract_time', 0)
        total_pts = sum(len(p) for p, c in frames_data)
        self.lbl_info.configure(
            text=f"Extract {extract_time:.1f}s | "
                 f"{anim_info.get('anim_type', '?')} | {total_pts:,} pts")
        self.lbl_progress.configure(text=f"Done: {self.num_frames}f {total_pts:,}pts")
        self._log(f"Done: {self.num_frames} frames, {total_pts:,} total points")

    def _on_extract_error(self, msg):
        self._extracting = False
        self.lbl_progress.configure(text=f"Error: {msg}")
        self._log(f"Error: {msg}")

    def _log(self, msg):
        print(f"[V8Viewer] {msg}")

    # -- Frame display --

    def _goto_frame(self, frame_idx):
        if self._extracting or not self.frames_data:
            return
        frame_idx = max(0, min(frame_idx, len(self.frames_data) - 1))
        self.current_frame = frame_idx
        self._display_current_frame()

    def _display_current_frame(self):
        fi = self.current_frame
        if fi >= len(self.frames_data):
            return

        pts, cols = self.frames_data[fi]
        if len(pts) == 0:
            self.info_text.set_text(f"Frame {fi}: empty")
            self.canvas.draw_idle()
            return

        # Subsample for display
        max_display = self.display_var.get()
        if len(pts) > max_display:
            idx = np.random.choice(len(pts), max_display, replace=False)
            pts_disp = pts[idx]
            cols_disp = cols[idx]
        else:
            pts_disp = pts
            cols_disp = cols

        # Apply arcball rotation to data (quaternion → matrix, no gimbal lock)
        R_arc = self._quat_to_matrix(self._view_quat)
        pts_rot = pts_disp.astype(np.float64) @ R_arc.T

        # Apply manual Euler rotation (Yaw=Y, Pitch=X, Roll=Z)
        yr, pr, rr = np.radians(self._yaw), np.radians(self._pitch), np.radians(self._roll)
        cy, sy = np.cos(yr), np.sin(yr)
        Ry = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
        cp, sp = np.cos(pr), np.sin(pr)
        Rx = np.array([[1, 0, 0], [0, cp, -sp], [0, sp, cp]])
        cr, sr = np.cos(rr), np.sin(rr)
        Rz = np.array([[cr, -sr, 0], [sr, cr, 0], [0, 0, 1]])
        R_manual = Rz @ Rx @ Ry  # apply Yaw → Pitch → Roll
        pts_rot = pts_rot @ R_manual.T

        # Apply manual translation
        pts_rot[:, 0] += self._trans_x
        pts_rot[:, 1] += self._trans_y
        pts_rot[:, 2] += self._trans_z

        pts_rot = pts_rot.astype(np.float32)

        colors = cols_disp.astype(np.float32) / 255.0

        self.scatter.remove()
        self.scatter = self.ax.scatter(
            pts_rot[:, 0], pts_rot[:, 1], pts_rot[:, 2],
            c=colors, s=1.5, marker='.', alpha=0.85, rasterized=True
        )

        # Keep axes fixed
        self._apply_fixed_limits()

        frame_time = (self.anim_info.get('frame_times', [0])[fi]
                      if 'frame_times' in self.anim_info and fi < len(self.anim_info['frame_times'])
                      else 0)
        total_frames = len(self.frames_data) - 1
        self.info_text.set_text(
            f"Frame {fi}/{total_frames} | t={frame_time:.3f}s | "
            f"showing {len(pts_rot):,}/{len(pts):,} pts"
        )
        self.lbl_frame.configure(text=f"{fi}/{total_frames}")
        self.frame_slider.set(fi)
        self.canvas.draw_idle()

    def _prev_frame(self):
        self.play_direction = 1
        self._goto_frame(self.current_frame - 1)

    def _next_frame(self):
        self.play_direction = 1
        self._goto_frame(self.current_frame + 1)

    def _on_slider_move(self, val):
        frame = int(val)
        if frame != self.current_frame and self.frames_data:
            self._goto_frame(frame)

    def _on_display_change(self):
        if self.frames_data:
            self._display_current_frame()

    def _on_range_change(self, val):
        self._range_scale = float(val) / 100.0
        if self.frames_data:
            self._apply_fixed_limits()
            self.canvas.draw_idle()

    def _on_xform_change(self, attr, val):
        """Generic callback for all transform sliders."""
        setattr(self, attr, float(val))
        if self.frames_data:
            self._display_current_frame()

    def _reset_xform(self):
        """Reset all transform sliders to zero."""
        for attr in ['_trans_x', '_trans_y', '_trans_z', '_yaw', '_pitch', '_roll']:
            setattr(self, attr, 0.0)
            slider = getattr(self, f'_slider{attr}', None)
            if slider:
                slider.set(0)
        self._display_current_frame()

    # -- Playback --

    def _toggle_play(self):
        if self._extracting or not self.frames_data:
            return
        if self.playing:
            self._stop_play()
        else:
            self._start_play()

    def _start_play(self):
        self.playing = True
        self.btn_play.configure(text="Pause")
        self._play_step()

    def _stop_play(self):
        self.playing = False
        self.btn_play.configure(text="Play")
        if self._play_job is not None:
            self.root.after_cancel(self._play_job)
            self._play_job = None

    def _play_step(self):
        if not self.playing or not self.frames_data:
            return

        nxt = self.current_frame + self.play_direction
        total = len(self.frames_data)

        if nxt >= total:
            if self.loop_mode == 'pingpong':
                self.play_direction = -1
                nxt = total - 2
            else:
                nxt = 0
        elif nxt < 0:
            if self.loop_mode == 'pingpong':
                self.play_direction = 1
                nxt = 1
            else:
                nxt = total - 1

        nxt = max(0, min(nxt, total - 1))
        self._goto_frame(nxt)

        delay_ms = int(1000 / max(1, self.fps))
        self._play_job = self.root.after(delay_ms, self._play_step)

    def _on_speed_change(self):
        try:
            self.fps = max(1, min(60, self.speed_var.get()))
        except Exception:
            pass

    def _on_close(self):
        self._stop_play()
        self.frames_data.clear()
        plt.close(self.fig)
        self.root.destroy()

    def run(self):
        self.root.mainloop()


# =========================================================================
# Entry point / Integration launcher
# =========================================================================

def launch_animation_viewer(glb_path, num_frames=60):
    """Launch the animated point cloud viewer for a GLB file.

    This can be called from voxel_slicer_only_shell.py integration.
    Runs in a background thread so it doesn't block the caller.
    """
    import threading

    def _run():
        viewer = AnimationPointCloudViewer(
            glb_path=glb_path,
            num_frames=num_frames,
        )
        viewer.run()

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return t


def main():
    if len(sys.argv) > 1:
        glb_path = sys.argv[1]
    else:
        script_dir = os.path.dirname(os.path.abspath(__file__))
        candidates = [
            os.path.join(script_dir, 'v8_engine.glb'),
            os.path.join(script_dir, 'animated_engine_v8.glb'),
        ]
        glb_path = None
        for c in candidates:
            if os.path.exists(c):
                glb_path = c
                break
        if glb_path is None:
            print("Error: No GLB file found. Please specify path:")
            print(f"  python {os.path.basename(__file__)} <glb_file_path>")
            print(f"\nAvailable .glb files in current directory:")
            for f in sorted(os.listdir(script_dir)):
                if f.endswith('.glb'):
                    print(f"  - {f}")
            sys.exit(1)

    if not os.path.exists(glb_path):
        print(f"Error: File not found: {glb_path}")
        sys.exit(1)

    print(f"V8 Engine Animated Point Cloud Viewer")
    print(f"  File: {glb_path}")
    print(f"  Dependencies: trimesh={trimesh.__version__}, numpy={np.__version__}")

    viewer = AnimationPointCloudViewer(
        glb_path=glb_path,
        num_frames=60,
    )
    viewer.run()


if __name__ == '__main__':
    main()
