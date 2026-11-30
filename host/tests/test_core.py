"""Tests for core/color_utils.py and core/protocol.py."""
from __future__ import annotations

import gzip
import json
import struct

import numpy as np

from core.color_utils import (
    flip_z,
    rgb332_array_to_rgb888,
    rgb888_to_rgb332,
    rgb_array_to_rgb332,
    swap_gb,
)
from core.protocol import MAGIC, MAGIC_ANIM, SHM_BUFFER_SIZE, pack_multiframe
from voxel_slicer_config import VOXELS_X, VOXELS_Y, VOXELS_Z


# ── RGB332 ──────────────────────────────────────────────────────────────────

def test_scalar_pack_known_values():
    assert rgb888_to_rgb332(255, 0, 0) == 0b11100000
    assert rgb888_to_rgb332(0, 255, 0) == 0b00011100
    assert rgb888_to_rgb332(0, 0, 255) == 0b00000011
    assert rgb888_to_rgb332(0, 0, 0) == 0


def test_array_pack_matches_scalar_when_no_channel_is_dark():
    rgb = np.array([[64, 64, 64], [255, 64, 64], [64, 255, 64],
                    [64, 64, 255], [200, 120, 80], [255, 255, 255]], np.uint8)
    packed = rgb_array_to_rgb332(rgb)
    expect = [rgb888_to_rgb332(*map(int, c)) for c in rgb]
    assert packed.tolist() == expect


def test_dark_channel_boost_is_intentional():
    """A zero channel is lifted to level 1 so it does not disappear on the LEDs."""
    packed = rgb_array_to_rgb332(np.array([[255, 0, 0], [0, 0, 0]], np.uint8))
    assert packed[0] == 0b111_001_00      # (7, 1, 0), not (7, 0, 0)
    assert packed[1] > 0


def test_rgb332_roundtrip_is_exact_when_no_channel_is_zero():
    packed = np.arange(256, dtype=np.uint8)
    lv_r = (packed >> 5) & 0x07
    lv_g = (packed >> 2) & 0x07
    lv_b = packed & 0x03
    stable = (lv_r > 0) & (lv_g > 0) & (lv_b > 0)   # outside the dark-boost zone

    rgb = rgb332_array_to_rgb888(packed[stable])
    assert rgb.min() >= 0.0 and rgb.max() <= 1.0
    again = rgb_array_to_rgb332(np.clip(np.round(rgb * 255), 0, 255).astype(np.uint8))
    assert np.array_equal(again, packed[stable])


def test_flip_z_and_swap_gb_do_not_mutate_input():
    pts = np.array([[1, 2, 3, 0b11100000], [4, 5, 6, 0b00011100]], np.uint8)
    before = pts.copy()
    flipped = flip_z(pts)
    assert flipped[0, 2] == 63 - 3
    assert flipped[1, 2] == 63 - 6
    assert np.array_equal(pts, before)

    swapped = swap_gb(pts)
    assert swapped[0, 2] == before[0, 2]
    assert not np.array_equal(swapped[:, 3], before[:, 3])


# ── protocol ────────────────────────────────────────────────────────────────

def test_pack_multiframe_layout():
    frames = [
        np.array([[1, 2, 3, 4], [5, 6, 7, 8]], np.uint8),
        np.array([[9, 10, 11, 12]], np.uint8),
    ]
    blob = pack_multiframe(frames, fps=12.0)

    assert blob[:4] == MAGIC_ANIM
    header_len = struct.unpack("!I", blob[4:8])[0]
    header = json.loads(blob[8:8 + header_len])
    body = blob[8 + header_len:]

    assert header["num_frames"] == 2
    assert header["fps"] == 12.0
    assert header["voxel_grid"] == [VOXELS_X, VOXELS_Y, VOXELS_Z]
    assert header["frame_offsets"] == [0, 8]
    assert len(body) == 12
    assert np.array_equal(np.frombuffer(body[:8], np.uint8).reshape(-1, 4), frames[0])


def test_magic_constants_and_shared_memory_size():
    assert MAGIC == b"\xff\xff\xff\xff"
    assert MAGIC_ANIM == b"\xff\xff\xff\xfe"
    assert SHM_BUFFER_SIZE == VOXELS_X * VOXELS_Y * VOXELS_Z * 2 + 8 == 524_296


def test_single_frame_payload_is_gzip_of_n_by_4():
    pts = np.array([[1, 2, 3, 200]], np.uint8)
    payload = gzip.compress(pts.tobytes())
    assert gzip.decompress(payload) == pts.tobytes()
    assert payload[:2] == b"\x1f\x8b"
