"""Configuration tests: defaults must be safe to publish.

These guard the open-source hygiene rules:
* no credentials in the repository,
* device address is overridable via environment variables,
* the grid/shared-memory contract matches the firmware.
"""
from __future__ import annotations

import importlib
import os

import pytest


def _fresh_config(**env):
    old = {k: os.environ.get(k) for k in env}
    os.environ.update({k: str(v) for k, v in env.items()})
    try:
        import voxel_slicer_config as cfg
        return importlib.reload(cfg)
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def test_no_hardcoded_credentials():
    import voxel_slicer_config as cfg

    assert cfg.DEFAULT_SSH_PASS == ""
    assert cfg.DEFAULT_SSH_USER == "pi"
    assert "10." not in cfg.DEFAULT_HOST
    assert cfg.DEFAULT_REMOTE_PATH.startswith("/home/pi/")


def test_host_can_be_overridden_by_environment():
    cfg = _fresh_config(LUMORA_HOST="192.0.2.10", LUMORA_PORT=22105)
    assert cfg.DEFAULT_HOST == "192.0.2.10"
    assert cfg.DEFAULT_PORT == 22105
    assert cfg.DEFAULT_SSH_HOST == "192.0.2.10"


def test_grid_and_shared_memory_contract():
    import voxel_slicer_config as cfg

    assert (cfg.VOXELS_X, cfg.VOXELS_Y, cfg.VOXELS_Z) == (64, 64, 64)
    assert cfg.SHM_VOXEL_COUNT == 262_144
    assert cfg.SHM_BUFFER_SIZE == 524_296


def test_default_model_is_bundled():
    from pathlib import Path

    import voxel_slicer_config as cfg

    assert cfg.DEFAULT_MODEL_PATH.endswith(".glb")
    assert Path(cfg.DEFAULT_MODEL_PATH).is_file(), (
        "the repository must ship host/examples/demo_torus.glb")
