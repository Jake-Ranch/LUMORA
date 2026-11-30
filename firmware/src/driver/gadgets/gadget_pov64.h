#ifndef _GADGET_H_
#define _GADGET_H_

// Single 64x64 HUB75E panel on a rotating POV display
// Pin mapping: rpi-rgb-led-matrix "regular" wiring (single chain)
// SPIN_SYNC on GPIO21 (photoelectric sensor at zero point)

#define SYNC_SINGLE_PULSE

#define SPIN_SYNC 21

#define RGB_0_R2 11
#define RGB_0_G2 27
#define RGB_0_B2 7
#define RGB_0_R1 8
#define RGB_0_G1 9
#define RGB_0_B1 10

// Second panel maps to same pins (PANEL_COUNT=2 kept for code compatibility)

// #define RGB_1_R1 12
// #define RGB_1_G1 13
// #define RGB_1_B1 16//
// #define RGB_1_R2 19
// #define RGB_1_G2 20
// #define RGB_1_B2 26//

#define RGB_1_R1 19
#define RGB_1_G1 13
#define RGB_1_B1 20
#define RGB_1_R2 12
#define RGB_1_G2 5
#define RGB_1_B2 6

#define ROW_A 22
#define ROW_B 23
#define ROW_C 24
#define ROW_D 25
#define ROW_E 15

#define RGB_BLANK 18    // OE (Output Enable)
#define RGB_CLOCK 17    // CLK
#define RGB_STROBE 4    // LAT (Strobe/Latch)
#define RGB_BLANK_MASK (1<<RGB_BLANK)
#define RGB_CLOCK_MASK (1<<RGB_CLOCK)
#define RGB_STROBE_MASK (1<<RGB_STROBE)

#define ADDR__EN_MASK (0)

#define RGB_0_MASK ((1<<RGB_0_R1)|(1<<RGB_0_G1)|(1<<RGB_0_B1)|(1<<RGB_0_R2)|(1<<RGB_0_G2)|(1<<RGB_0_B2))
#define RGB_1_MASK ((1<<RGB_1_R1)|(1<<RGB_1_G1)|(1<<RGB_1_B1)|(1<<RGB_1_R2)|(1<<RGB_1_G2)|(1<<RGB_1_B2))
#define RGB_BITS_MASK (RGB_0_MASK | RGB_1_MASK)

#define ROW_MASK ((1<<ROW_A)|(1<<ROW_B)|(1<<ROW_C)|(1<<ROW_D)|(1<<ROW_E))

static const int matrix_init_out[] = {RGB_0_R1, RGB_0_G1, RGB_0_B1, RGB_0_R2, RGB_0_G2, RGB_0_B2, RGB_1_R1, RGB_1_G1, RGB_1_B1, RGB_1_R2, RGB_1_G2, RGB_1_B2, ROW_A, ROW_B, ROW_C, ROW_D, ROW_E, RGB_BLANK, RGB_CLOCK, RGB_STROBE};

#define PANEL_WIDTH  64
#define PANEL_HEIGHT 64
#define PANEL_COUNT 2
#define PANEL_MULTIPLEX 2
#define PANEL_FIELD_HEIGHT (PANEL_HEIGHT / PANEL_MULTIPLEX)

#define PANEL_0_ORDER(c) (c)
#define PANEL_1_ORDER(c) (c)

#define PANEL_0_ECCENTRICITY 0
#define PANEL_1_ECCENTRICITY 10

#define VOXELS_X 64
#define VOXELS_Y 64
#define VOXELS_Z 64

#define VOXEL_Z_STRIDE 1
#define VOXEL_X_STRIDE VOXELS_Z
#define VOXEL_Y_STRIDE (VOXEL_X_STRIDE * VOXELS_X)
#define VOXELS_COUNT (VOXELS_X*VOXELS_Y*VOXELS_Z)

#define ROTATION_ZERO 0

//#define VERTICAL_SCAN
#define CLOCK_WAITS 4

#endif
