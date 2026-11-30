#!/usr/bin/env python3
"""Generate ``demo_torus.glb`` — the model LUMORA Studio loads on first start.

The file is a (2,3) torus knot with per-vertex rainbow colours, so the demo shows
off both the voxeliser (shell extraction) and the RGB332 colour path. It is
generated, not downloaded, so the repository stays licence-clean.

    python make_demo_model.py            # writes demo_torus.glb next to this file

Requires only numpy + trimesh.
"""
from __future__ import annotations

import colorsys
import os

import numpy as np
import trimesh

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "demo_torus.glb")

# torus-knot parameters
P, Q = 2, 3          # knot winding numbers
R_MAJOR = 2.0        # radius of the knot circle
R_TUBE = 0.55        # tube radius
N_ALONG = 160        # segments along the knot
N_AROUND = 20        # segments around the tube


def knot_point(t: float) -> np.ndarray:
    c = np.cos(Q * t)
    return np.array([
        (R_MAJOR + c) * np.cos(P * t),
        (R_MAJOR + c) * np.sin(P * t),
        np.sin(Q * t),
    ])


def build() -> trimesh.Trimesh:
    ts = np.linspace(0.0, 2.0 * np.pi, N_ALONG, endpoint=False)
    pts = np.stack([knot_point(t) for t in ts])          # (N_ALONG, 3)
    tangents = np.stack([knot_point(t + 1e-4) - knot_point(t) for t in ts])
    tangents /= np.linalg.norm(tangents, axis=1, keepdims=True)

    # stable frames: project a global up vector onto the normal plane
    up = np.array([0.0, 0.0, 1.0])
    normals = np.cross(tangents, up)
    bad = np.linalg.norm(normals, axis=1) < 1e-6
    normals[bad] = np.cross(tangents[bad], np.array([1.0, 0.0, 0.0]))
    normals /= np.linalg.norm(normals, axis=1, keepdims=True)
    binormals = np.cross(tangents, normals)

    ang = np.linspace(0.0, 2.0 * np.pi, N_AROUND, endpoint=False)
    verts = []
    for i in range(N_ALONG):
        for j in range(N_AROUND):
            offset = (np.cos(ang[j]) * normals[i] +
                      np.sin(ang[j]) * binormals[i]) * R_TUBE
            verts.append(pts[i] + offset)
    verts = np.asarray(verts)

    # faces: quad strips between consecutive rings
    faces = []
    for i in range(N_ALONG):
        for j in range(N_AROUND):
            a = i * N_AROUND + j
            b = ((i + 1) % N_ALONG) * N_AROUND + j
            c = ((i + 1) % N_ALONG) * N_AROUND + (j + 1) % N_AROUND
            d = i * N_AROUND + (j + 1) % N_AROUND
            faces.append([a, b, c])
            faces.append([a, c, d])
    faces = np.asarray(faces)

    # rainbow vertex colours: hue follows the knot, value varies around the tube
    colors = np.zeros((len(verts), 4), dtype=np.uint8)
    for idx in range(len(verts)):
        i, j = divmod(idx, N_AROUND)
        hue = (i / N_ALONG + 0.05 * j / N_AROUND) % 1.0
        val = 0.55 + 0.45 * (0.5 + 0.5 * np.cos(ang[j]))
        r, g, b = colorsys.hsv_to_rgb(hue, 0.75, val)
        colors[idx] = (int(r * 255), int(g * 255), int(b * 255), 255)

    mesh = trimesh.Trimesh(vertices=verts, faces=faces, process=True)
    mesh.visual.vertex_colors = colors
    return mesh


if __name__ == "__main__":
    mesh = build()
    mesh.export(OUT)
    print(f"wrote {OUT}: {len(mesh.vertices)} vertices, {len(mesh.faces)} faces, "
          f"{os.path.getsize(OUT) / 1024:.1f} KB")
