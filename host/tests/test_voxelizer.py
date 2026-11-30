"""End-to-end voxeliser test (skipped when Open3D is not installed)."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

try:
    import open3d as o3d  # noqa: F401
    import trimesh  # noqa: F401
except Exception as exc:  # ImportError, or a missing system lib such as libEGL
    pytest.skip(f"Open3D/trimesh unavailable: {exc}", allow_module_level=True)

from engine.open3d_voxelizer import Open3DVoxelizer  # noqa: E402

DEMO = Path(__file__).resolve().parents[1] / "examples" / "demo_torus.glb"


@pytest.fixture(scope="module")
def cloud():
    v = Open3DVoxelizer()
    v.load(str(DEMO))
    return v, v.voxelize(mode="shell", auto_fit=True, margin=0.9, voxel_size=1.0)


def test_demo_model_loads(cloud):
    v, _ = cloud
    assert v.mesh is not None
    assert len(v.mesh.vertices) > 1000
    assert v.mesh.has_vertex_colors()


def test_voxels_are_inside_the_64_cube(cloud):
    _, pts = cloud
    assert pts.dtype == np.uint8
    assert pts.shape[1] == 4
    assert pts[:, :3].max() < 64
    assert len(pts) > 500


def test_voxels_carry_colour(cloud):
    _, pts = cloud
    assert len(np.unique(pts[:, 3])) > 10
    assert pts[:, 3].min() > 0  # black is remapped so voxels cannot vanish


def test_voxel_coordinates_are_unique(cloud):
    _, pts = cloud
    keys = pts[:, 0].astype(np.uint32) * 4096 + pts[:, 1].astype(np.uint32) * 64 + pts[:, 2]
    assert len(np.unique(keys)) == len(keys)


def test_shell_is_hollow(cloud):
    """A shell voxelisation must contain far fewer voxels than the solid one."""
    v, shell = cloud
    solid = v.voxelize(mode="solid", auto_fit=True, margin=0.9, voxel_size=1.0)
    assert len(solid) > len(shell)
