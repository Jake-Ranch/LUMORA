"""Unit tests for the LUMORA Pi-side receiver.

Run from the repository root::

    pytest -q pi/tests

The shared-memory tests only run on Linux, because they rely on the POSIX
``/dev/shm`` double-buffer contract of the firmware driver.
"""
from __future__ import annotations

import gzip
import os
import struct
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import lumora_receiver as lr  # noqa: E402


# ── protocol ────────────────────────────────────────────────────────────────

def _frame(points: np.ndarray) -> bytes:
    raw = points.astype(np.uint8).tobytes()
    payload = gzip.compress(raw)
    return lr.MAGIC + struct.pack("!I", len(payload)) + payload


def test_frame_roundtrip():
    pts = np.array([[1, 2, 3, 0x1F], [63, 0, 63, 0x04]], dtype=np.uint8)
    parser = lr.FrameParser()
    frames = parser.feed(_frame(pts))
    assert len(frames) == 1
    kind, payload = frames[0]
    assert kind == "frame"
    out = lr.decompress_to_points(payload)
    assert out.shape == (2, 4)
    assert np.array_equal(out, pts)


def test_frame_split_across_reads():
    pts = np.array([[10, 20, 30, 200]], dtype=np.uint8)
    data = _frame(pts)
    parser = lr.FrameParser()
    # Feed one byte at a time: the parser must buffer and resynchronise.
    out = []
    for b in data:
        out.extend(parser.feed(bytes([b])))
    assert len(out) == 1
    assert out[0][0] == "frame"
    assert np.array_equal(lr.decompress_to_points(out[0][1]), pts)


def test_back_to_back_frames_and_garbage():
    a = _frame(np.array([[1, 1, 1, 7]], dtype=np.uint8))
    b = _frame(np.array([[2, 2, 2, 8]], dtype=np.uint8))
    parser = lr.FrameParser()
    frames = parser.feed(b"\x00\x11garbage" + a + b)
    assert [f[0] for f in frames] == ["frame", "frame"]


def test_query_packet_without_payload():
    parser = lr.FrameParser()
    frames = parser.feed(lr.MAGIC_QUERY + struct.pack("!I", 0))
    assert frames == [("query", b"")]


def test_decompress_accepts_raw_bytes():
    raw = np.array([[0, 0, 0, 1]], dtype=np.uint8).tobytes()
    assert lr.decompress(raw) == raw


def test_decompress_accepts_gzip():
    raw = b"hello voxels" * 10
    assert lr.decompress(gzip.compress(raw)) == raw


def test_unknown_magic_is_not_a_frame():
    parser = lr.FrameParser()
    assert parser.feed(b"\xde\xad\xbe\xef" * 8) == []


# ── shared memory writer (Linux only) ──────────────────────────────────────

@pytest.mark.skipif(sys.platform != "linux", reason="POSIX shared-memory layout")
def test_write_points_flips_page_and_places_voxel(tmp_path):
    shm_path = tmp_path / "vortex_double_buffer"
    shm_path.write_bytes(b"\x00" * lr.BUF_SIZE)

    shm = lr.SharedMemBuffer(shm_path=str(shm_path))
    shm.open()

    # Start on page 0, so the first write must land in page 1.
    pts = np.array([[5, 6, 7, 0xAB]], dtype=np.uint8)
    written = shm.write_points(pts)
    shm.close()

    data = shm_path.read_bytes()
    assert written == 1
    assert data[lr.VOXELS_COUNT * 2] == 1  # active page flipped to 1
    index = lr.VOXELS_COUNT + 6 * 64 * 64 + 5 * 64 + 7
    assert data[index] == 0xAB


@pytest.mark.skipif(sys.platform != "linux", reason="POSIX shared-memory layout")
def test_out_of_range_points_are_dropped(tmp_path):
    shm_path = tmp_path / "vortex_double_buffer"
    shm_path.write_bytes(b"\x00" * lr.BUF_SIZE)
    shm = lr.SharedMemBuffer(shm_path=str(shm_path))
    shm.open()

    pts = np.array([[64, 0, 0, 1], [0, 64, 0, 1], [0, 0, 64, 1]], dtype=np.uint8)
    assert shm.write_points(pts) == 0
    shm.close()


@pytest.mark.skipif(sys.platform != "linux", reason="POSIX shared-memory layout")
def test_second_write_goes_back_to_page_zero(tmp_path):
    shm_path = tmp_path / "vortex_double_buffer"
    shm_path.write_bytes(b"\x00" * lr.BUF_SIZE)
    shm = lr.SharedMemBuffer(shm_path=str(shm_path))
    shm.open()

    shm.write_points(np.array([[1, 1, 1, 9]], dtype=np.uint8))
    shm.write_points(np.array([[2, 2, 2, 9]], dtype=np.uint8))
    shm.close()

    data = shm_path.read_bytes()
    assert data[lr.VOXELS_COUNT * 2] == 0
    # second frame landed in page 0
    assert data[2 * 64 * 64 + 2 * 64 + 2] == 9
    # first frame is still in page 1 (only the back page is cleared per write)
    assert data[lr.VOXELS_COUNT + 1 * 64 * 64 + 1 * 64 + 1] == 9
