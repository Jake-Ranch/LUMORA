#!/usr/bin/env python3
"""
core/protocol.py — 通信协议常量 + 多帧打包工具
==============================================
与树莓派端 pointvision.py 保持一致的协议格式。

协议格式:
  单帧:   [MAGIC 4B 0xFFFFFFFF] [payload_len 4B BE] [gzip(voxel_data)]
  多帧:   [MAGIC_ANIM 4B 0xFFFFFFFE] [header_len 4B BE] [JSON header] [raw frames]
  端口:   22104 (0x5658)

树莓派共享内存布局:
  /dev/shm/vortex_double_buffer
  [page0: 64*64*64 bytes] [page1: 64*64*64 bytes] [active_page: 8 bytes]
  总大小: 524296 bytes
"""

import struct
import json
import numpy as np

from voxel_slicer_config import (
    VOXELS_X, VOXELS_Y, VOXELS_Z,
    MAGIC, MAGIC_ANIM, GZIP_COMPRESSLEVEL,
    SHM_VOXEL_COUNT, SHM_BUFFER_SIZE,
)

# 重新导出以保持向后兼容
__all__ = [
    'VOXELS_X', 'VOXELS_Y', 'VOXELS_Z',
    'MAGIC', 'MAGIC_ANIM', 'GZIP_COMPRESSLEVEL',
    'SHM_VOXEL_COUNT', 'SHM_BUFFER_SIZE',
    'pack_multiframe',
]


def pack_multiframe(frames, fps=15.0):
    """将多帧体素数据打包为动画协议格式.

    Args:
        frames: list of (N,4) uint8 ndarray, 每帧 [x,y,z,rgb332]
        fps:    float, 播放帧率

    Returns:
        bytes: 完整的协议包 (MAGIC_ANIM + header_len + JSON + raw frames)
    """
    chunks, offsets, off = [], [], 0
    for f in frames:
        raw = f.tobytes()
        chunks.append(raw)
        offsets.append(off)
        off += len(raw)

    header = json.dumps({
        'num_frames': len(frames),
        'fps': fps,
        'frame_offsets': offsets,
        'voxel_grid': [VOXELS_X, VOXELS_Y, VOXELS_Z],
        'version': 1,
    }).encode('utf-8')

    return MAGIC_ANIM + struct.pack('!I', len(header)) + header + b''.join(chunks)
