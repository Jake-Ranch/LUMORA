#ifndef _GADGET_H_
#define _GADGET_H_

// Single 256x128 HUB75 panel on a rotating POV display
// 64-scan (1:64 multiplex) with shift-register row addressing
// Pin mapping: reuses pov64 RGB_0 pins, repurposes freed ROW pins for shift register
// SPIN_SYNC on GPIO21 (photoelectric sensor at zero point)

#define SYNC_SINGLE_PULSE

#define SPIN_SYNC 21

// ── Single panel RGB data pins (reuse pov64 RGB_0) ──
#define RGB_0_R1 8
#define RGB_0_G1 9
#define RGB_0_B1 10
#define RGB_0_R2 11
#define RGB_0_G2 27
#define RGB_0_B2 7

// ── Shift register row addressing (repurpose freed ROW_A/B/C) ──
// 64-scan panels use shift registers, not ABCDE lines.
// Three-wire interface: CLK, DAT, EN.
#define ADDR_CLK 22     // shift register clock  (was ROW_A)
#define ADDR_DAT 23     // shift register data   (was ROW_B)
#define ADDR__EN 24     // shift register enable (was ROW_C)

// ── HUB75 control ──
#define RGB_BLANK 18    // OE (Output Enable)
#define RGB_CLOCK 17    // CLK
#define RGB_STROBE 4    // LAT (Strobe/Latch)
#define RGB_BLANK_MASK (1<<RGB_BLANK)
#define RGB_CLOCK_MASK (1<<RGB_CLOCK)
#define RGB_STROBE_MASK (1<<RGB_STROBE)

#define ADDR__EN_MASK (1<<ADDR__EN)

// ── RGB bit masks (single panel only) ──
#define RGB_0_MASK ((1<<RGB_0_R1)|(1<<RGB_0_G1)|(1<<RGB_0_B1)|(1<<RGB_0_R2)|(1<<RGB_0_G2)|(1<<RGB_0_B2))
#define RGB_BITS_MASK RGB_0_MASK

// ── GPIO init list (single panel, no RGB_1, shift-register pins added) ──
static const int matrix_init_out[] = {
    RGB_0_R1, RGB_0_G1, RGB_0_B1, RGB_0_R2, RGB_0_G2, RGB_0_B2,
    ADDR_CLK, ADDR_DAT, ADDR__EN,
    RGB_BLANK, RGB_CLOCK, RGB_STROBE
};

// ── Panel geometry ──
#define PANEL_WIDTH  256
#define PANEL_HEIGHT 128
#define PANEL_COUNT  1
#define PANEL_MULTIPLEX 2           // 128 / 64 = 2 rows driven simultaneously
#define PANEL_FIELD_HEIGHT (PANEL_HEIGHT / PANEL_MULTIPLEX)  // = 64

// Column ordering (passthrough — no serpentine remapping)
#define PANEL_0_ORDER(c) (c)
// Fallback for PANEL_1 (required by vortex.c compilation, dead code when PANEL_COUNT=1)
#define PANEL_1_ORDER(c) (c)

// ── Dummy RGB_1 pin defines (required by vortex.c compilation, dead code) ──
#define RGB_1_R1 0
#define RGB_1_G1 0
#define RGB_1_B1 0
#define RGB_1_R2 0
#define RGB_1_G2 0
#define RGB_1_B2 0

// ── Voxel grid ──
// XY = cross-section of the rotational volume (keep at 64 to limit memory)
// Z  = vertical axis, matches panel height
#define VOXELS_X 64
#define VOXELS_Y 64
#define VOXELS_Z 128

#define VOXEL_Z_STRIDE 1
#define VOXEL_X_STRIDE VOXELS_Z       // = 128
#define VOXEL_Y_STRIDE (VOXEL_X_STRIDE * VOXELS_X)  // = 128 * 64 = 8192
#define VOXELS_COUNT (VOXELS_X * VOXELS_Y * VOXELS_Z)  // = 524,288

// ── Eccentricity ──
// Single panel mounted exactly on rotation axis
#define PANEL_0_ECCENTRICITY 0

// ── Rotation calibration (to be experimentally determined) ──
#define ROTATION_ZERO 0

// ── Scan mode ──
// #define VERTICAL_SCAN
#define CLOCK_WAITS 2   // Faster than default 4: compensates for 4× wider panel

#endif
