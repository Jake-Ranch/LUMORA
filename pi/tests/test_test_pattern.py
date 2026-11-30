"""Tests for pi/tools/test_pattern.py (no hardware needed)."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import test_pattern as tp  # noqa: E402

DIM = 64
SIZE = DIM ** 3 * 2 + 8


@pytest.fixture()
def fake_shm(tmp_path):
    p = tmp_path / "vortex_double_buffer"
    p.write_bytes(b"\x00" * SIZE)
    return p


def test_probe_cube(fake_shm):
    dim, size = tp.probe_cube(str(fake_shm))
    assert (dim, size) == (DIM, SIZE)


def test_probe_cube_rejects_odd_sizes(tmp_path):
    p = tmp_path / "bad"
    p.write_bytes(b"\x00" * 1000)
    with pytest.raises(SystemExit):
        tp.probe_cube(str(p))


def test_hsv332_is_in_range_and_not_black():
    codes = [tp.hsv332(h / 16, 0.9, 0.9) for h in range(16)]
    assert all(1 <= c <= 255 for c in codes)
    assert len(set(codes)) > 8


@pytest.mark.skipif(sys.platform != "linux", reason="POSIX mmap flags")
@pytest.mark.parametrize("name", sorted(tp.PATTERNS))
def test_patterns_write_and_flip(fake_shm, name):
    buf = tp.DoubleBuffer(str(fake_shm))
    vol = tp.PATTERNS[name](DIM, 0.0)
    assert vol.shape == (DIM, DIM, DIM)
    assert vol.dtype == np.uint8
    assert vol.max() > 0
    buf.write(vol)
    assert buf.page() == 1
    data = fake_shm.read_bytes()
    assert data[buf.count:buf.count * 2] == vol.tobytes()
    buf.write(vol)
    assert buf.page() == 0
    buf.close()
