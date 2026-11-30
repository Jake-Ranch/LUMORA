#!/usr/bin/env python3
"""
load_vox.py - 树莓派端体素文件加载器 (零额外依赖)
====================================================
读取 .vox.gz 文件 (gzip压缩的体素点云) 并写入共享内存缓冲区，
供Vortex体积显示器驱动读取显示。

用法:
  python3 load_vox.py <file.vox.gz>              # 加载指定文件
  python3 load_vox.py                             # 加载当前目录最新 .vox.gz
  python3 load_vox.py --watch <dir> --fixed       # 固定文件名模式 (推荐)
  python3 load_vox.py --watch <dir>               # 监听目录，自动加载新文件

与 VoxelSlicer (PC端GUI) 配合使用:
  树莓派: python3 load_vox.py --watch /home/pi/lumora/models/ --fixed
  PC端:   运行GUI，加载模型，点击"SSH传输" (自动传为 current_model.vox.gz)

依赖: 仅 Python 标准库 + numpy (树莓派通常已预装)
"""

import sys
import os
import gzip
import mmap
import ctypes
import time
import argparse
from pathlib import Path

import numpy as np

# Vortex 体素网格常量 (与 gadget_vortex.h 保持一致: 64x64x64)
VOXELS_X = 64
VOXELS_Y = 64
VOXELS_Z = 64
VOXELS_COUNT = VOXELS_X * VOXELS_Y * VOXELS_Z  # 262,144
BUF_SIZE = VOXELS_COUNT * 2 + 8                  # 双缓冲 + 头部
SHM_PATH = "/dev/shm/vortex_double_buffer"

# 固定文件名 (与 PC端 voxel_slicer_only_shell.py 的 DEFAULT_REMOTE_FILENAME 一致)
DEFAULT_MODEL_NAME = "current_model"


class VoxelLoader:
    """将 .vox.gz 文件加载到 Vortex 共享内存缓冲区."""

    def __init__(self, shm_path=SHM_PATH):
        self.shm_path = shm_path
        self._shm_fd = None
        self._shm_mm = None
        self._buffer = None

    def open_shm(self):
        """打开共享内存缓冲区."""
        if not os.path.exists(self.shm_path):
            raise FileNotFoundError(
                f"共享内存文件 {self.shm_path} 不存在。\n"
                f"请确保 vortex 驱动正在运行 (sudo ./vortex)。"
            )
        self._shm_fd = os.open(self.shm_path, os.O_RDWR)
        self._shm_mm = mmap.mmap(
            self._shm_fd, BUF_SIZE,
            mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE
        )
        self._buffer = (ctypes.c_uint8 * BUF_SIZE).from_buffer(self._shm_mm)

    def close_shm(self):
        """关闭共享内存."""
        if self._shm_mm:
            self._shm_mm.close()
        if self._shm_fd:
            os.close(self._shm_fd)

    def load_file(self, filepath):
        """从 .vox.gz 文件加载体素并写入共享内存.

        Args:
            filepath: .vox.gz 文件路径 (gzip压缩的 (N,4) uint8点云)

        Returns:
            int: 加载的体素数量
        """
        path = Path(filepath)
        if not path.exists():
            raise FileNotFoundError(f"文件不存在: {filepath}")

        # 读取并解压
        with gzip.open(filepath, 'rb') as f:
            data = f.read()

        points = np.frombuffer(data, dtype=np.uint8).reshape(-1, 4)

        if points.shape[1] != 4:
            raise ValueError(f"无效的点云格式: shape={points.shape}, 期望 (N, 4)")

        # 确保共享内存已打开
        if self._buffer is None:
            self.open_shm()

        # 获取后台页面 (与 pointvision.py / vortex.c 逻辑一致)
        page = 1 - self._buffer[VOXELS_COUNT * 2]
        page_offset = page * VOXELS_COUNT

        # 清空后台缓冲区
        ctypes.memset(
            ctypes.addressof(self._buffer) + page_offset,
            0, VOXELS_COUNT
        )

        # 写入体素点: voxels[y, x, z] = color
        voxels = np.ctypeslib.as_array(
            (ctypes.c_uint8 * VOXELS_COUNT).from_address(
                ctypes.addressof(self._buffer) + page_offset
            )
        ).reshape(VOXELS_Y, VOXELS_X, VOXELS_Z)

        x = points[:, 0]
        y = points[:, 1]
        z = points[:, 2]
        pix = points[:, 3]

        # 过滤越界点
        valid = (x < VOXELS_X) & (y < VOXELS_Y) & (z < VOXELS_Z)
        voxels[y[valid], x[valid], z[valid]] = pix[valid]

        # 翻转页面 (vortex 驱动读取新页面)
        self._buffer[VOXELS_COUNT * 2] = page

        valid_count = valid.sum()
        return valid_count

    def load_latest(self, directory):
        """加载目录中最新的 .vox.gz 文件."""
        dir_path = Path(directory)
        if not dir_path.exists():
            raise FileNotFoundError(f"目录不存在: {directory}")

        files = sorted(dir_path.glob("*.vox.gz"), key=os.path.getmtime, reverse=True)
        if not files:
            raise FileNotFoundError(f"目录 {directory} 中没有 .vox.gz 文件")

        latest = files[0]
        count = self.load_file(str(latest))
        return count, str(latest)


# ═══════════════════════════════════════════════════════════════════════
# 文件轮询监听 (替代 watchdog，零额外依赖)
# ═══════════════════════════════════════════════════════════════════════

def watch_fixed_file(loader, watch_dir, fixed_name, interval=1.0):
    """轮询监听固定文件的变化 (通过 mtime 检测).

    当 SCP 覆盖写入文件时，mtime 会更新，触发重新加载。
    首次传输时文件从无到有也会被检测到。
    """
    target_file = os.path.join(watch_dir, fixed_name + '.vox.gz')
    last_mtime = 0
    last_size = 0

    print(f"固定文件名模式: {target_file}")
    print(f"等待 {fixed_name}.vox.gz 更新... (Ctrl+C 退出)")

    # 启动时加载已有文件
    if os.path.exists(target_file):
        count = loader.load_file(target_file)
        last_mtime = os.path.getmtime(target_file)
        last_size = os.path.getsize(target_file)
        print(f"[启动] 已加载: {fixed_name}.vox.gz ({count:,} 个体素)")

    while True:
        time.sleep(interval)

        if not os.path.exists(target_file):
            continue

        cur_mtime = os.path.getmtime(target_file)
        cur_size = os.path.getsize(target_file)

        # mtime 或文件大小变化 → 文件已更新
        if cur_mtime != last_mtime or cur_size != last_size:
            # SCP 可能还在写入中，等一小段时间确保文件写完
            time.sleep(0.3)
            # 重新获取实际大小（SCP 写完后的大小）
            if os.path.exists(target_file):
                cur_size = os.path.getsize(target_file)

            try:
                count = loader.load_file(target_file)
                last_mtime = os.path.getmtime(target_file)
                last_size = os.path.getsize(target_file)
                print(f"[OK] 已加载: {fixed_name}.vox.gz ({count:,} 个体素)")
            except Exception as e:
                print(f"[ERR] 加载失败: {e}")


def watch_directory(loader, watch_dir, interval=2.0):
    """轮询监听目录中的 .vox.gz 文件变化."""
    print(f"监听目录: {watch_dir}")
    print("等待 .vox.gz 文件... (Ctrl+C 退出)")

    # 记录已知文件和它们的 mtime
    known_files = {}
    for f in Path(watch_dir).glob("*.vox.gz"):
        known_files[str(f)] = os.path.getmtime(f)

    # 启动时加载最新文件
    try:
        count, name = loader.load_latest(watch_dir)
        print(f"[启动] 已加载最新: {os.path.basename(name)} ({count:,} 个体素)")
    except FileNotFoundError:
        print("[启动] 目录中暂无 .vox.gz 文件，等待新文件...")

    while True:
        time.sleep(interval)

        try:
            current_files = {}
            for f in Path(watch_dir).glob("*.vox.gz"):
                fp = str(f)
                current_files[fp] = os.path.getmtime(f)

            # 检查新文件和修改过的文件
            for fp, mtime in current_files.items():
                if fp not in known_files:
                    # 新文件
                    time.sleep(0.3)
                    count = loader.load_file(fp)
                    print(f"[OK] 已加载新文件: {os.path.basename(fp)} ({count:,} 个体素)")
                elif mtime != known_files[fp]:
                    # 文件已修改
                    time.sleep(0.3)
                    count = loader.load_file(fp)
                    print(f"[OK] 已刷新: {os.path.basename(fp)} ({count:,} 个体素)")

            known_files = current_files

        except Exception as e:
            print(f"[ERR] {e}")


# ═══════════════════════════════════════════════════════════════════════
# 入口
# ═══════════════════════════════════════════════════════════════════════

def main():
    parser = argparse.ArgumentParser(
        description="Vortex 体素文件加载器 (零额外依赖)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  %(prog)s model.vox.gz                          # 加载指定文件
  %(prog)s                                       # 加载当前目录最新 .vox.gz
  %(prog)s --watch /home/pi/models/ --fixed      # 固定文件名模式 (推荐)
  %(prog)s --watch /home/pi/models/              # 监听目录，自动加载新文件

与 PC 端 voxel_slicer_only_shell.py 配合:
  树莓派: python3 load_vox.py --watch /home/pi/lumora/models/ --fixed
  PC端:   运行GUI，加载模型，点击"SSH传输" (自动传为 current_model.vox.gz)
        """
    )
    parser.add_argument('file', nargs='?', help='.vox.gz 文件路径')
    parser.add_argument('--watch', '-w', metavar='DIR',
                        help='监听目录，自动加载新文件')
    parser.add_argument('--fixed', '-f', action='store_true',
                        help=f'固定文件名模式，只加载 "{DEFAULT_MODEL_NAME}.vox.gz" (配合PC端固定命名)')
    parser.add_argument('--name', '-n', metavar='NAME',
                        help=f'自定义固定文件名 (默认: {DEFAULT_MODEL_NAME})')
    parser.add_argument('--interval', '-i', type=float, default=1.0, metavar='SEC',
                        help='轮询间隔秒数 (默认: 1.0)')
    args = parser.parse_args()

    loader = VoxelLoader()

    try:
        # ── 固定文件名监听模式 (推荐: 配合PC端SSH传输) ──
        if args.watch and args.fixed:
            fixed_name = args.name or DEFAULT_MODEL_NAME
            loader.open_shm()
            watch_fixed_file(loader, args.watch, fixed_name, interval=args.interval)

        # ── 通用监听模式 ──
        elif args.watch:
            loader.open_shm()
            watch_directory(loader, args.watch, interval=args.interval)

        # ── 加载指定文件 ──
        elif args.file:
            count = loader.load_file(args.file)
            print(f"已加载: {args.file} ({count:,} 个体素)")

        # ── 加载最新文件 ──
        else:
            count, name = loader.load_latest('.')
            print(f"已加载最新: {name} ({count:,} 个体素)")

    except FileNotFoundError as e:
        print(f"错误: {e}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        print("\n退出")
    finally:
        loader.close_shm()


if __name__ == '__main__':
    main()
