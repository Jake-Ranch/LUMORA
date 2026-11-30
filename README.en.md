<div align="center">

<img src="docs/images/hero.png" alt="LUMORA — a 64×64×64 rotary volumetric display" width="100%">

# 驻光 · LUMORA

**Light, held in the air.**

An open-source 64×64×64 colour volumetric display: two LED panels spin inside a
transparent dome, and 360 angular slices integrate in your eye into a floating
3D image.

[![License: Apache-2.0](https://img.shields.io/badge/code-Apache--2.0-blue.svg)](LICENSE)
[![Firmware: MIT](https://img.shields.io/badge/firmware-MIT-yellow.svg)](firmware/LICENSE)
[![Hardware: CERN-OHL-S](https://img.shields.io/badge/hardware-CERN--OHL--S--2.0-green.svg)](hardware/LICENSE)
[![Python](https://img.shields.io/badge/python-3.10%20%7C%203.11%20%7C%203.12-3776AB.svg)](https://python.org)
[![Tests](https://img.shields.io/badge/tests-34%20passed-brightgreen.svg)](#tests)
[![CI](https://github.com/Jake-Ranch/LUMORA/actions/workflows/ci.yml/badge.svg)](https://github.com/Jake-Ranch/LUMORA/actions/workflows/ci.yml)

[中文](README.md) · [Docs](docs/README.md) · [Build guide](docs/build-guide.md) · [Protocol](docs/protocol.md) · [Hardware](hardware/README.md)

</div>

---

## What is this?

Most "3D displays" fake depth on a flat screen. LUMORA uses **persistence of
vision**: 360 slices of a 64³ voxel volume are shown one at a time, each when the
rotating panels reach the matching angle. The result is a real, walk-around-able
volume of light — 262,144 voxels, 256 colours, no glasses.

Everything is open source: mechanics, LED driver firmware, Raspberry Pi runtime,
desktop voxeliser, and the wire protocol.

<div align="center">
<img src="docs/images/architecture.svg" alt="LUMORA architecture" width="92%">
</div>

## What it looks like

### Real photos

<div align="center">
<table>
  <tr>
    <td align="center"><img src="docs/images/real_cactus.jpg" width="300" alt="Cactus"><br><sub>Cactus — depth reads even in one colour</sub></td>
    <td align="center"><img src="docs/images/real_head.jpg" width="300" alt="Head"><br><sub>Head — RGB332 gradients and silhouette</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="docs/images/real_figure.jpg" width="285" alt="Figure"><br><sub>Figure — low-brightness shading</sub></td>
    <td align="center"><img src="docs/images/real_ring.jpg" width="360" alt="Ring"><br><sub>Ring — wide volume, smooth colour sweeps</sub></td>
  </tr>
</table>
<sub>All photos are single long-exposure shots of the actual device (not video composites); camera EXIF/GPS has been stripped.</sub>
</div>

### Prototype test rig

<div align="center">
<img src="docs/images/real_prototype.jpg" alt="Open-frame prototype" width="340">
<br><sub>The rig before the enclosure: turntable, slip ring, drive motor and the exposed panels.<br>
The red voxels are a cup. Every mechanical part is verified in this state before it goes into the shell.</sub>
</div>

### LUMORA Studio

<div align="center">
<img src="docs/images/studio.png" alt="LUMORA Studio" width="88%">
<br>
<sub>Load model → voxelise → preview → push to the device</sub>
</div>

## Sub-projects

| Directory | What it is | Stack | Entry point |
|-----------|------------|-------|-------------|
| **[host/](host/README.md)** | LUMORA Studio — voxelise, preview, stream | Python · Tkinter · Open3D | `python host/main.py` |
| **[pi/](pi/README.md)** | Pi runtime — TCP/serial/file → shared memory | Python · numpy | `sudo python3 pi/lumora_receiver.py` |
| **[firmware/](firmware/README.md)** | Rotary scan driver (multivox fork) | C · CMake · GPIO | `sudo ./firmware/build/vortex` |
| **[hardware/](hardware/README.md)** | Enclosure, BOM, wiring, print settings | STEP · STL | see hardware docs |

A single [protocol specification](docs/protocol.md) ties them together: any
language that can send `(N,4) uint8` voxels + gzip can drive the device.

## Quick start

### Try the software (no hardware)

```bash
git clone https://github.com/Jake-Ranch/LUMORA.git
cd LUMORA/host
python -m venv .venv && . .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

The bundled demo model is voxelised automatically. Preview, slice and export
work entirely offline.

### With a device

```bash
export LUMORA_HOST=lumora.local
python host/main.py        # click "TCP发送" (TCP send)
```

### Build one from scratch

See **[docs/build-guide.md](docs/build-guide.md)**. Minimum bring-up on a Pi:

```bash
sudo apt install -y git cmake build-essential python3-numpy
sudo git clone https://github.com/Jake-Ranch/LUMORA.git /opt/lumora

cd /opt/lumora/firmware
cmake -S . -B build -DMULTIVOX_GADGET=vortex -DMULTIVOX_BUILD_SIMULATOR=OFF
cmake --build build --target vortex -j4

sudo ./build/vortex &
sudo python3 /opt/lumora/pi/tools/test_pattern.py --pattern wheel
```

### Minimal client (20 lines)

```python
import gzip, socket, struct
import numpy as np

pts = np.array([[32, 32, 32, 0b11100000]], np.uint8)   # one red voxel
payload = gzip.compress(pts.tobytes())
with socket.create_connection(("lumora.local", 22104), timeout=5) as s:
    s.sendall(b"\xff\xff\xff\xff" + struct.pack("!I", len(payload)) + payload)
```

## Specifications

| Item | Value |
|------|-------|
| Voxel grid | 64 × 64 × 64 (262,144) |
| Angular resolution | 360 slices / revolution (1°) |
| Colour | RGB332, 256 colours |
| Panels | 2 × HUB75E 64×64, back to back |
| Controller | Raspberry Pi 4B (4 GB+) |
| Driver | memory-mapped GPIO, rotation-synced scan |
| Enclosure | 3D printed PETG + acrylic/glass dome |
| Base shell | 239 × 172 × 78 mm (measured from CAD) |
| Transports | TCP 22104 / USB serial / SSH+SCP |

## How it works

1. **Studio** voxelises a model/text/depth/CT stack into a `(N,4) uint8` cloud.
2. The frame is gzip-compressed and framed with an 8-byte header.
3. **lumora_receiver.py** on the Pi decompresses it and writes the back page of
   a 524,296-byte double buffer, then flips the page.
4. **vortex** (the C driver) reads the front page in sync with a rotation sensor
   and scans 360 angular slices out to the two panels.
5. Your eye integrates them into a volume.

Double buffering is what keeps writes and scanning from tearing. "Latest frame
wins" is a deliberate trade: no ACKs, no retransmits, minimal latency.

More detail: [docs/architecture.md](docs/architecture.md).

## Repository layout

```
LUMORA/
├── host/          # desktop app: core/ engine/ modes/ preview/ tests/
├── pi/            # receiver, test patterns, systemd units, tests
├── firmware/      # C driver (multivox fork, MIT), gadgets, python tools
├── hardware/      # STEP + STL, BOM.md, wiring.md, printing.md
├── docs/          # architecture, protocol, build guide, calibration, FAQ
└── .github/       # CI, issue/PR templates
```

## Docs

| Document | What you get |
|----------|--------------|
| [docs/build-guide.md](docs/build-guide.md) | From flashing the SD card to first light |
| [docs/protocol.md](docs/protocol.md) | Frame format, animation packets, discovery, test vectors |
| [docs/architecture.md](docs/architecture.md) | Layers, threading, coordinate transforms, trade-offs |
| [docs/calibration.md](docs/calibration.md) | Rotation zero, eccentricity, sync, colour, brightness |
| [docs/troubleshooting.md](docs/troubleshooting.md) | Layer-by-layer diagnosis |
| [docs/faq.md](docs/faq.md) | Principle, licensing, commercial use, missing modes |

## Tests

```bash
python -m pytest -q host/tests pi/tests     # 34 tests, no hardware needed
```

CI runs the same suite on Ubuntu (including the POSIX shared-memory tests) and
compiles the firmware driver with the simulator disabled.

## Licence

| Path | Licence |
|------|---------|
| `host/`, `pi/`, `tools/` | Apache License 2.0 |
| `firmware/` | MIT (James Brown + LUMORA contributors) |
| `hardware/` | CERN-OHL-S-2.0 |
| `docs/` | CC BY 4.0 |

See [LICENSE](LICENSE), [NOTICE](NOTICE) and the per-directory licence files.
Open-source licences are not patent grants; do your own compliance/FTO review
before commercial use.

## Credits

LUMORA stands on [multivox](https://github.com/AncientJames/multivox) by James
Brown (MIT) — the rotary scan architecture and the firmware foundation come from
there. Thanks also to Open3D, trimesh, Depth-Anything-V2 and MediaPipe.

<div align="center">
<sub>驻光 · LUMORA — letting light linger in the air.</sub>
</div>
