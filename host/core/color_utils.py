"""Color conversion utilities: RGB888 <-> RGB332 for voxel data.

Provides:
  rgb888_to_rgb332(r, g, b)    — scalar pack
  rgb_array_to_rgb332(colors)  — (N,3) uint8 -> (N,) uint8 RGB332
  rgb332_array_to_rgb888(packed) — (N,) uint8 RGB332 -> (N,3) float [0,1]
"""

import numpy as np

# ── Config (with fallback defaults if voxel_slicer_config is unavailable) ──
try:
    from voxel_slicer_config import (
        COLOR_DARK_THRESHOLD,
        COLOR_DARK_BOOST,
        RGB332_BLACK_REPLACE,
    )
except ImportError:
    COLOR_DARK_THRESHOLD = 32
    COLOR_DARK_BOOST = 32
    RGB332_BLACK_REPLACE = 0x04


def rgb888_to_rgb332(r, g, b):
    """Pack three 8-bit R,G,B values into a single 8-bit RGB332 byte."""
    return ((r >> 5) & 0x07) << 5 | ((g >> 5) & 0x07) << 2 | ((b >> 6) & 0x03)


def rgb_array_to_rgb332(colors):
    """Convert (N,3) uint8 RGB array to (N,) uint8 RGB332.

    Channels below ``COLOR_DARK_THRESHOLD`` are boosted (per channel) so that
    a nearly-black channel does not quantise to level 0 and disappear on the
    LED volume. Note this intentionally differs from :func:`rgb888_to_rgb332`
    for saturated colours: ``(255, 0, 0)`` becomes ``(7, 1, 0)`` rather than
    ``(7, 0, 0)``. Set ``COLOR_DARK_THRESHOLD = 0`` in the config to disable.

    Args:
        colors: (N, 3) uint8 array of RGB888 colors.

    Returns:
        (N,) uint8 array of packed RGB332 colors.
    """
    c = colors.astype(np.float32)
    low = c < COLOR_DARK_THRESHOLD
    if low.any():
        # Non-linear map: [0..threshold] -> [boost .. boost+(threshold-1)]
        c[low] = COLOR_DARK_BOOST + c[low] * ((COLOR_DARK_BOOST - 1) / float(COLOR_DARK_THRESHOLD))
    r = (c[:, 0].astype(np.uint8) >> 5) & 0x07
    g = (c[:, 1].astype(np.uint8) >> 5) & 0x07
    b = (c[:, 2].astype(np.uint8) >> 6) & 0x03
    return (r << 5) | (g << 2) | b


def rgb332_array_to_rgb888(packed):
    """Expand (N,) uint8 RGB332 array to (N,3) float [0..1] RGB.

    Args:
        packed: (N,) uint8 array of packed RGB332 colors.

    Returns:
        (N, 3) float32 array in range [0.0, 1.0].
    """
    p = packed.astype(np.uint8)
    r = ((p >> 5) & 0x07) * 36 / 255.0
    g = ((p >> 2) & 0x07) * 36 / 255.0
    b = (p & 0x03) * 85 / 255.0
    return np.column_stack([r, g, b])


def rgb332_to_rgb888_scalar(packed):
    """Expand a single RGB332 byte to (R, G, B) float [0..1] tuple."""
    return (
        ((packed >> 5) & 0x07) / 7.0,
        ((packed >> 2) & 0x07) / 7.0,
        (packed & 0x03) / 3.0,
    )


# ── VOXELS_Z (with fallback) ──
try:
    from voxel_slicer_config import VOXELS_Z
except ImportError:
    VOXELS_Z = 64


def flip_z(points):
    """Z-axis flip: z → (VOXELS_Z - 1) - z.

    Args:
        points: (N,4) uint8 [x,y,z,rgb332] or None.

    Returns:
        (N,4) uint8 copy.
    """
    if points is None or len(points) == 0:
        return points
    flipped = points.copy()
    flipped[:, 2] = (VOXELS_Z - 1) - flipped[:, 2]
    return flipped


def swap_gb(points):
    """G↔B channel swap (fixes color bias on some displays).

    Extracts R/G/B from RGB332 and repacks as R/B_low/G_high.

    Args:
        points: (N,4) uint8 [x,y,z,rgb332] or None.

    Returns:
        (N,4) uint8 copy.
    """
    if points is None or len(points) == 0:
        return points
    swapped = points.copy()
    pix = swapped[:, 3].astype(np.uint32)
    r = (pix >> 5) & 0x07
    g = (pix >> 2) & 0x07
    b = pix & 0x03
    new_pix = (r << 5) | ((b & 0x03) << 3) | ((g >> 1) & 0x03)
    swapped[:, 3] = new_pix.astype(np.uint8)
    return swapped
