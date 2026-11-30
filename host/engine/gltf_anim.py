#!/usr/bin/env python3
"""
engine/gltf_anim.py — GLTF/GLB 动画解析器 + 采样器
====================================================
纯 Python 实现 (零额外依赖), 基于 glTF 2.0 规范。

GltfAnimParser: 二进制 GLB/glTF 解析, accessor 读取, 动画检测
AnimSampler:    四元数 slerp, 关键帧插值, 骨骼蒙皮 (LBS), TRS 节点动画
"""

import os
import struct
import json
import numpy as np
from pathlib import Path

try:
    import trimesh
    import trimesh.visual
    HAS_TRIMESH = True
except ImportError:
    HAS_TRIMESH = False

__all__ = ['GltfAnimParser', 'AnimSampler']


# ═══════════════════════════════════════════════════════════════════════════
# GltfAnimParser — GLB/glTF 二进制解析器
# ═══════════════════════════════════════════════════════════════════════════

class GltfAnimParser:
    """GLTF/GLB 动画二进制解析器 (零额外依赖).

    支持 GLB 二进制容器和 glTF JSON + 外部 buffer 两种格式。
    提供 accessor 读取、动画检测、蒙皮数据获取等功能。
    """

    _CTYPE_MAP = {
        5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16,
        5125: np.uint32, 5126: np.float32,
    }
    _TYPE_DIM = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4, 'MAT4': 16}

    def __init__(self):
        self.json = {}
        self.binary_blob = b''
        self.filepath = None
        self.has_animation = False
        self.animation_type = 'none'
        self._meshes_with_skin = []

    # ── 快速检测 ──

    @staticmethod
    def quick_check(filepath):
        """快速检测 GLB/glTF 是否包含动画数据 (不解析 accessor, 极轻量).

        Returns:
            (has_animation: bool, animation_type: str)
                animation_type ∈ {'skeletal', 'node_trs', 'none'}
        """
        try:
            raw = Path(filepath).read_bytes()
            if raw[:4] == b'glTF':
                # GLB binary → 提取 JSON chunk
                offset = 12
                json_data = None
                while offset < len(raw):
                    chunk_len, chunk_type = struct.unpack_from('<II', raw, offset)
                    offset += 8
                    if chunk_type == 0x4E4F534A:  # JSON chunk
                        json_data = json.loads(raw[offset:offset + chunk_len].decode('utf-8'))
                        break
                    offset += chunk_len
                if json_data is None:
                    return False, 'none'
            else:
                json_data = json.loads(Path(filepath).read_text(encoding='utf-8'))
        except Exception:
            return False, 'none'

        anims = json_data.get('animations', [])
        if not anims:
            return False, 'none'

        animated_nodes = set()
        for anim in anims:
            for ch in anim.get('channels', []):
                target = ch.get('target')
                if target and 'node' in target:
                    animated_nodes.add(target['node'])

        if not animated_nodes:
            return False, 'none'

        skins = json_data.get('skins', [])
        for skin in skins:
            if animated_nodes & set(skin.get('joints', [])):
                return True, 'skeletal'

        return True, 'node_trs'

    # ── 加载 ──

    def load(self, filepath):
        self.filepath = filepath
        raw = Path(filepath).read_bytes()
        if raw[:4] == b'glTF':
            self._parse_glb(raw)
        else:
            self._parse_gltf(filepath)
        return self._extract_animation_info()

    def _parse_glb(self, data):
        magic, version, total_len = struct.unpack_from('<III', data, 0)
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
        self.json = json.loads(Path(filepath).read_text(encoding='utf-8'))
        base = os.path.dirname(filepath)
        for buf in self.json.get('buffers', []):
            uri = buf.get('uri', '')
            if uri and not uri.startswith('data:'):
                bp = os.path.join(base, uri)
                if os.path.exists(bp):
                    self.binary_blob = Path(bp).read_bytes()

    def _extract_animation_info(self):
        anims = self.json.get('animations', [])
        if not anims:
            return False
        animated_nodes = set()
        for anim in anims:
            for ch in anim.get('channels', []):
                animated_nodes.add(ch['target']['node'])
        skins = self.json.get('skins', [])
        for skin in skins:
            if animated_nodes & set(skin.get('joints', [])):
                self.animation_type = 'skeletal'
                self.has_animation = True
                for ni, node in enumerate(self.json.get('nodes', [])):
                    if node.get('skin') is not None and node.get('mesh') is not None:
                        self._meshes_with_skin.append((ni, node['mesh'], node['skin']))
                return True
        if animated_nodes:
            self.animation_type = 'node_trs'
            self.has_animation = True
            return True
        return False

    # ── Accessor 读取 ──

    def read_accessor(self, acc_idx):
        acc = self.json['accessors'][acc_idx]
        bv = self.json['bufferViews'][acc.get('bufferView', 0)]
        dtype = self._CTYPE_MAP[acc['componentType']]
        dim, count = self._TYPE_DIM[acc['type']], acc['count']
        byte_offset = bv.get('byteOffset', 0) + acc.get('byteOffset', 0)
        byte_stride = bv.get('byteStride')
        elem_size = np.dtype(dtype).itemsize * dim

        if byte_stride and byte_stride != elem_size:
            data = np.zeros(count * dim, dtype=dtype)
            for i in range(count):
                off = byte_offset + i * byte_stride
                data[i * dim:(i + 1) * dim] = np.frombuffer(
                    self.binary_blob[off:off + elem_size], dtype=dtype)
        else:
            data = np.frombuffer(
                self.binary_blob[byte_offset:byte_offset + count * elem_size], dtype=dtype)
        return data.reshape(count, dim) if dim > 1 else data

    def read_accessor_flat(self, acc_idx):
        return self.read_accessor(acc_idx).flatten()

    # ── 动画信息 ──

    def get_anim_range(self, anim_idx=0):
        anims = self.json.get('animations', [])
        if not anims or anim_idx >= len(anims):
            return 0.0, 0.0
        anim = anims[anim_idx]
        mn, mx = float('inf'), float('-inf')
        for s in anim.get('samplers', []):
            t = self.read_accessor(s['input'])
            mn = min(mn, float(t.min()))
            mx = max(mx, float(t.max()))
        return mn, mx

    def get_duration_info(self, anim_idx=0):
        mn, mx = self.get_anim_range(anim_idx)
        return {
            'min_time': mn, 'max_time': mx,
            'duration': mx - mn,
            'anim_count': len(self.json.get('animations', [])),
        }

    def get_skin_data(self, skin_idx):
        skin = self.json['skins'][skin_idx]
        joints = skin.get('joints', [])
        if skin.get('inverseBindMatrices') is not None:
            ibm = self.read_accessor(skin['inverseBindMatrices']).reshape(-1, 4, 4)
        else:
            ibm = np.tile(np.eye(4), (len(joints), 1, 1))
        return joints, ibm

    def get_all_nodes(self):
        return list(self.json.get('nodes', []))


# ═══════════════════════════════════════════════════════════════════════════
# AnimSampler — 动画采样器
# ═══════════════════════════════════════════════════════════════════════════

class AnimSampler:
    """GLTF 动画采样器: 四元数球面线性插值 + 骨骼蒙皮 + 节点 TRS 动画."""

    @staticmethod
    def slerp(q0, q1, t):
        """四元数球面线性插值."""
        q0 = np.asarray(q0, np.float32)
        q1 = np.asarray(q1, np.float32)
        dot = np.dot(q0, q1)
        if dot < 0:
            q1 = -q1
            dot = -dot
        if dot > 0.9995:
            result = q0 + t * (q1 - q0)
            return result / np.linalg.norm(result)
        theta_0 = np.arccos(np.clip(dot, -1, 1))
        theta = theta_0 * t
        return (q0 * np.sin(theta_0 - theta) + q1 * np.sin(theta)) / np.sin(theta_0)

    @staticmethod
    def quat_to_matrix(q):
        """四元数 (x,y,z,w) → 4×4 旋转矩阵."""
        qx, qy, qz, qw = q[0], q[1], q[2], q[3]
        return np.array([
            [1 - 2 * (qy ** 2 + qz ** 2), 2 * (qx * qy - qz * qw), 2 * (qx * qz + qy * qw), 0],
            [2 * (qx * qy + qz * qw), 1 - 2 * (qx ** 2 + qz ** 2), 2 * (qy * qz - qx * qw), 0],
            [2 * (qx * qz - qy * qw), 2 * (qy * qz + qx * qw), 1 - 2 * (qx ** 2 + qy ** 2), 0],
            [0, 0, 0, 1],
        ], dtype=np.float32)

    @staticmethod
    def compose_trs(translation, rotation_xyzw, scale):
        T = np.eye(4, dtype=np.float32)
        T[:3, 3] = translation[:3]
        R = AnimSampler.quat_to_matrix(rotation_xyzw)
        s = np.diag([scale[0], scale[1], scale[2], 1.0])
        return T @ R @ s

    def __init__(self, parser):
        self.parser = parser
        self.nodes = parser.get_all_nodes()
        self._build_hierarchy()

    def _build_hierarchy(self):
        self.children = {}
        self.parent = {}
        for i, node in enumerate(self.nodes):
            for c in node.get('children', []):
                self.children.setdefault(i, []).append(c)
                self.parent[c] = i

    @staticmethod
    def _interpolate_value(times, values, t, interpolation):
        times = np.asarray(times, np.float32)
        values = np.asarray(values, np.float32)
        if interpolation == 'STEP' or len(times) < 2:
            idx = np.searchsorted(times, t, side='right') - 1
            return values[max(0, min(idx, len(values) - 1))]
        idx = np.searchsorted(times, t, side='right') - 1
        i0 = max(0, min(idx, len(times) - 2))
        i1 = i0 + 1
        dt = times[i1] - times[i0]
        alpha = (t - times[i0]) / dt if dt > 1e-10 else 0
        return values[i0] + alpha * (values[i1] - values[i0])

    def compute_world_matrices(self, time, anim_idx=0):
        anims = self.parser.json.get('animations', [])
        if not anims or anim_idx >= len(anims):
            return {}

        anim = anims[anim_idx]
        channel_map = {}
        for ch in anim.get('channels', []):
            sampler = anim['samplers'][ch['sampler']]
            times = self.parser.read_accessor(sampler['input'])
            values = self.parser.read_accessor(sampler['output'])
            channel_map[(ch['target']['node'], ch['target']['path'])] = (
                times, values, sampler.get('interpolation', 'LINEAR'))

        local = {}
        for i in range(len(self.nodes)):
            local[i] = self._get_local_transform(i, time, channel_map)

        world = {}
        def get_world(ni):
            if ni in world:
                return world[ni]
            p = self.parent.get(ni)
            if p is None:
                world[ni] = local[ni]
            else:
                world[ni] = get_world(p) @ local[ni]
            return world[ni]

        for i in range(len(self.nodes)):
            get_world(i)
        return world

    def _get_local_transform(self, node_idx, time, channel_map):
        T = np.eye(4, dtype=np.float32)
        for path in ['translation', 'rotation', 'scale']:
            key = (node_idx, path)
            if key in channel_map:
                times, values, interp = channel_map[key]
                v = self._interpolate_value(times, values, time, interp)
                if path == 'translation':
                    T[:3, 3] = v[:3]
                elif path == 'scale':
                    T[0, 0] = v[0]; T[1, 1] = v[1]; T[2, 2] = v[2]
                elif path == 'rotation':
                    R = self.quat_to_matrix(v)
                    T = T @ R
        return T

    def apply_skinning(self, rest_verts, joints, ibm, world_matrices):
        # 查找正确的 skin index
        skin_idx = None
        for si, skin in enumerate(self.parser.json.get('skins', [])):
            if skin.get('joints') == joints:
                skin_idx = si
                break
        if skin_idx is not None:
            jlist, ibm_list = self.parser.get_skin_data(skin_idx)
        else:
            jlist, ibm_list = self.parser.get_skin_data(0)

        rest_verts = np.asarray(rest_verts, np.float32)
        deformed = np.zeros_like(rest_verts)

        # 获取蒙皮属性
        attrs_list = []
        if hasattr(self.parser, '_cached_attrs'):
            attrs_list = self.parser._cached_attrs
        else:
            meshes = self.parser.json.get('meshes', [])
            for mi, m in enumerate(meshes):
                for pi, prim in enumerate(m.get('primitives', [])):
                    attrs = prim.get('attributes', {})
                    if 'POSITION' in attrs:
                        j = self.parser.read_accessor_flat(attrs['JOINTS_0']) if 'JOINTS_0' in attrs else np.zeros(len(rest_verts) * 4, dtype=np.uint8)
                        w = self.parser.read_accessor(attrs['WEIGHTS_0']) if 'WEIGHTS_0' in attrs else np.ones(len(rest_verts) * 4, dtype=np.float32)
                        attrs_list.append((j.reshape(-1, 4), w.reshape(-1, 4)))
            self.parser._cached_attrs = attrs_list

        for joints_arr, weights_arr in attrs_list:
            nv = min(len(joints_arr), len(rest_verts))
            for vi in range(nv):
                v = rest_verts[vi]
                total = np.zeros(3, np.float32)
                for ji in range(4):
                    jidx = int(joints_arr[vi, ji])
                    wgt = weights_arr[vi, ji]
                    if wgt > 0 and jidx < len(jlist):
                        node_idx = jlist[jidx]
                        wm = world_matrices.get(node_idx, np.eye(4, dtype=np.float32))
                        ib = ibm_list[jidx]
                        v4 = np.array([v[0], v[1], v[2], 1.0], np.float32)
                        total += wgt * (wm @ ib @ v4)[:3]
                deformed[vi] = total
        return deformed

    def sample_mesh(self, time, anim_idx=0):
        """在指定时间采样一帧 Trimesh.

        Returns:
            trimesh.Trimesh 或 None
        """
        if not HAS_TRIMESH:
            return None

        world_mats = self.compute_world_matrices(time, anim_idx)
        all_verts, all_faces, all_colors = [], [], []
        meshes = self.parser.json.get('meshes', [])

        for node_idx, node in enumerate(self.nodes):
            mesh_idx = node.get('mesh')
            if mesh_idx is None:
                continue
            world_mat = world_mats.get(node_idx, np.eye(4, dtype=np.float32))
            skin_idx = node.get('skin')

            if skin_idx is not None:
                jlist, ibm = self.parser.get_skin_data(skin_idx)
                mesh_data = meshes[mesh_idx]
                for pi, prim in enumerate(mesh_data.get('primitives', [])):
                    pos_acc = prim['attributes'].get('POSITION')
                    if pos_acc is None:
                        continue
                    rest_verts = self.parser.read_accessor_flat(pos_acc).reshape(-1, 3).astype(np.float32)
                    deformed = self.apply_skinning(rest_verts, jlist, ibm, world_mats)
                    v4 = np.column_stack([deformed, np.ones(len(deformed), np.float32)])
                    wv = (v4 @ world_mat.T)[:, :3]

                    idx_acc = prim.get('indices')
                    faces_arr = self.parser.read_accessor_flat(idx_acc).reshape(-1, 3).astype(np.int32) if idx_acc else np.arange(len(rest_verts)).reshape(-1, 3)

                    color_acc = prim['attributes'].get('COLOR_0')
                    if color_acc:
                        vc = self.parser.read_accessor_flat(color_acc).reshape(-1, 3)
                        vc = (vc * 255).astype(np.uint8) if vc.max() <= 1 else vc.astype(np.uint8)
                    else:
                        vc = np.full((len(rest_verts), 3), 200, np.uint8)

                    nv = len(all_verts)
                    all_verts.append(wv)
                    all_faces.append(faces_arr + nv)
                    all_colors.append(vc[:, :3])
                continue

            mesh_data = meshes[mesh_idx]
            for pi, prim in enumerate(mesh_data.get('primitives', [])):
                pos_acc = prim['attributes'].get('POSITION')
                if pos_acc is None:
                    continue
                verts = self.parser.read_accessor_flat(pos_acc).reshape(-1, 3).astype(np.float32)
                v4 = np.column_stack([verts, np.ones(len(verts), np.float32)])
                wv = (v4 @ world_mat.T)[:, :3]

                idx_acc = prim.get('indices')
                faces_arr = self.parser.read_accessor_flat(idx_acc).reshape(-1, 3).astype(np.int32) if idx_acc else np.arange(len(verts)).reshape(-1, 3)

                color_acc = prim['attributes'].get('COLOR_0')
                if color_acc:
                    vc = self.parser.read_accessor_flat(color_acc).reshape(-1, 3)
                    vc = (vc * 255).astype(np.uint8) if vc.max() <= 1 else vc.astype(np.uint8)
                else:
                    vc = np.full((len(verts), 3), 200, np.uint8)

                nv = len(all_verts)
                all_verts.append(wv)
                all_faces.append(faces_arr + nv)
                all_colors.append(vc[:, :3])

        if not all_verts:
            return None
        verts = np.vstack(all_verts)
        faces = np.vstack(all_faces).astype(np.int32)
        col = np.vstack(all_colors)
        return trimesh.Trimesh(vertices=verts, faces=faces, process=False,
                               visual=trimesh.visual.ColorVisuals(vertex_colors=col))
