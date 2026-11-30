#!/usr/bin/env python3
"""LUMORA test patterns — prove the display chain without any PC software.

Writes animated patterns straight into the driver's shared memory, so it only
needs the driver running and numpy. Works with any cube size the firmware
exposes (the geometry is derived from the shared-memory file size).

Examples::

    sudo python3 test_pattern.py --pattern wheel
    sudo python3 test_pattern.py --pattern grid --seconds 0
    sudo python3 test_pattern.py --pattern axes --rpm 120
    sudo python3 test_pattern.py --pattern cube --shm /tmp/fake_shm   # offline test

Patterns:

    wheel   rainbow cylinder, rotating hue      (colour + geometry)
    grid    8-voxel grid planes                 (linearity / mapping)
    axes    R=X, G=Y, B=Z lines through centre   (orientation)
    cube    hollow wireframe cube                (corners / alignment)
"""
from __future__ import annotations

import argparse
import math
import mmap
import os
import struct
import time

import numpy as np

DEFAULT_SHM = "/dev/shm/vortex_double_buffer"


# ── geometry helpers ────────────────────────────────────────────────────────

def probe_cube(shm_path: str) -> tuple[int, int]:
    """Return (dim, buffer_size) for the double buffer at *shm_path*."""
    size = os.path.getsize(shm_path)
    n = (size - 8) // 2
    dim = round(n ** (1.0 / 3.0))
    if dim ** 3 * 2 + 8 != size:
        raise SystemExit(
            f"{shm_path} is {size} bytes, which is not a cube double buffer "
            f"(expected 2*dim^3 + 8)"
        )
    return dim, size


def hsv332(h: float, s: float, v: float) -> int:
    """HSV in [0,1] -> RGB332 byte."""
    h = (h % 1.0) * 6.0
    i = int(h)
    f = h - i
    p = v * (1 - s)
    q = v * (1 - s * f)
    t = v * (1 - s * (1 - f))
    r, g, b = [(v, t, p), (q, v, p), (p, v, t),
               (p, q, v), (t, p, v), (v, p, q)][i % 6]
    return (int(r * 7) << 5) | (int(g * 7) << 2) | int(b * 3)


# ── patterns: each returns a (dim, dim, dim) uint8 array indexed [y, x, z] ──

def pattern_wheel(dim: int, t: float) -> np.ndarray:
    vol = np.zeros((dim, dim, dim), np.uint8)
    c = (dim - 1) / 2.0
    yy, xx, zz = np.mgrid[0:dim, 0:dim, 0:dim]
    dx, dy = xx - c, yy - c
    radius = np.hypot(dx, dy)
    inside = (radius <= c) & (zz >= dim * 0.08) & (zz <= dim * 0.92)
    angle = (np.arctan2(dy, dx) / (2 * math.pi)) % 1.0
    hue = (angle + t * 0.1 + zz / dim * 0.35) % 1.0
    # vectorised HSV->RGB332 (same maths as hsv332)
    h6 = hue * 6.0
    i = h6.astype(np.int32)
    f = h6 - i
    v = np.full_like(f, 0.9)
    s = np.full_like(f, 0.85)
    p = v * (1 - s)
    q = v * (1 - s * f)
    tt = v * (1 - s * (1 - f))
    r = np.select([i % 6 == 0, i % 6 == 1, i % 6 == 2, i % 6 == 3, i % 6 == 4],
                  [v, q, p, p, tt], v)
    g = np.select([i % 6 == 0, i % 6 == 1, i % 6 == 2, i % 6 == 3, i % 6 == 4],
                  [tt, v, v, q, p], p)
    b = np.select([i % 6 == 0, i % 6 == 1, i % 6 == 2, i % 6 == 3, i % 6 == 4],
                  [p, p, tt, v, v], q)
    packed = ((r * 7).astype(np.uint8) << 5) | ((g * 7).astype(np.uint8) << 2) | (b * 3).astype(np.uint8)
    vol[inside] = packed[inside]
    vol[vol == 0] = 1
    return vol


def pattern_grid(dim: int, t: float) -> np.ndarray:
    vol = np.zeros((dim, dim, dim), np.uint8)
    step = max(4, dim // 8)
    yy, xx, zz = np.mgrid[0:dim, 0:dim, 0:dim]
    line = (xx % step == 0) | (yy % step == 0) | (zz % step == 0)
    col = np.where(zz > dim // 2, 0b111_000_00, 0b000_111_00).astype(np.uint8)
    vol[line] = np.broadcast_to(col, vol.shape)[line]
    vol[vol == 0] = 1
    return vol


def pattern_axes(dim: int, t: float) -> np.ndarray:
    vol = np.zeros((dim, dim, dim), np.uint8)
    c = dim // 2
    vol[c, :, c] = 0b111_000_00          # X axis, red
    vol[:, c, c] = 0b000_111_00          # Y axis, green
    vol[c, c, :] = 0b000_000_11          # Z axis, blue
    vol[vol == 0] = 1
    return vol


def pattern_cube(dim: int, t: float) -> np.ndarray:
    vol = np.zeros((dim, dim, dim), np.uint8)
    lo, hi = 2, dim - 3
    col = hsv332(t * 0.05, 0.8, 0.9) or 1
    edges = []
    for a in (lo, hi):
        for b in (lo, hi):
            edges.append((slice(lo, hi), a, b))
            edges.append((a, slice(lo, hi), b))
            edges.append((a, b, slice(lo, hi)))
    for e in edges:
        vol[e] = col
    return vol


PATTERNS = {
    "wheel": pattern_wheel,
    "grid": pattern_grid,
    "axes": pattern_axes,
    "cube": pattern_cube,
}


# ── writer ──────────────────────────────────────────────────────────────────

class DoubleBuffer:
    """Minimal writer for the firmware's double-buffered voxel volume."""

    def __init__(self, path: str):
        self.path = path
        self.dim, self.size = probe_cube(path)
        self.fd = os.open(path, os.O_RDWR)
        self.mm = mmap.mmap(self.fd, self.size, mmap.MAP_SHARED,
                            mmap.PROT_READ | mmap.PROT_WRITE)
        self.count = self.dim ** 3

    def page(self) -> int:
        return self.mm[self.count * 2]

    def write(self, vol: np.ndarray) -> None:
        if vol.shape != (self.dim, self.dim, self.dim):
            raise ValueError(f"expected {(self.dim,) * 3}, got {vol.shape}")
        target = 1 - self.page()
        self.mm[target * self.count:(target + 1) * self.count] = vol.astype(np.uint8).tobytes()
        self.mm[self.count * 2] = target          # commit

    def rpm(self) -> int:
        return struct.unpack("<H", self.mm[self.count * 2 + 4:self.count * 2 + 6])[0]

    def close(self) -> None:
        try:
            self.mm.close()
        finally:
            os.close(self.fd)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pattern", choices=sorted(PATTERNS), default="wheel")
    ap.add_argument("--shm", default=DEFAULT_SHM)
    ap.add_argument("--fps", type=float, default=15.0)
    ap.add_argument("--seconds", type=float, default=0.0,
                    help="0 = run until Ctrl+C")
    ap.add_argument("--rpm", action="store_true", help="print driver telemetry")
    args = ap.parse_args()

    if not os.path.exists(args.shm):
        raise SystemExit(f"{args.shm} not found — start the driver first (sudo ./build/vortex)")

    buf = DoubleBuffer(args.shm)
    print(f"[test] {args.shm}: {buf.dim}³ ({buf.count:,} voxels)")
    print(f"[test] pattern={args.pattern} fps={args.fps} — Ctrl+C to stop")

    fn = PATTERNS[args.pattern]
    t0 = time.time()
    frames = 0
    try:
        while True:
            t = time.time() - t0
            buf.write(fn(buf.dim, t))
            frames += 1
            if args.rpm and frames % 30 == 0:
                print(f"[test] t={t:6.1f}s frames={frames} rpm={buf.rpm()}")
            if args.seconds and t >= args.seconds:
                break
            time.sleep(max(0.0, 1.0 / args.fps))
    except KeyboardInterrupt:
        pass
    finally:
        elapsed = max(time.time() - t0, 1e-6)
        print(f"[test] wrote {frames} frames in {elapsed:.1f}s ({frames / elapsed:.1f} fps)")
        buf.close()


if __name__ == "__main__":
    main()
