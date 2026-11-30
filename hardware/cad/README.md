# CAD 文件说明

本目录是 LUMORA 的结构件。`step/` 是参数化交换格式（可再编辑），
`stl/` 是可直接切片的网格。单位统一为 **毫米**。

> 原始 SolidWorks (`.SLDPRT`) 工程文件未包含在仓库中——它们体积大、
> 且依赖商业软件才能打开。需要改结构时，请以 STEP 为起点。

---

## 文件对应表

仓库里的文件名做了 ASCII 化，方便在任何系统/CI 里引用。与原设计稿的对应关系：

### STL（打印用）

| 仓库文件名 | 原文件名 | 说明 |
|-----------|----------|------|
| `shell_main_v2.stl` | 大外壳新.STL | 主外壳，当前版 |
| `shell_main_v1.stl` | 大外壳.STL | 主外壳，旧版 |
| `shell_pi_bay.stl` | 大外壳树莓派部位新.STL | 树莓派仓盖 |
| `shell_cylinder_black.stl` | 圆柱外壳黑.STL | 圆柱外罩 |
| `shell_vented.stl` | 多孔圆柱外壳.STL | 多孔外壳 |
| `shell_vented_cap.stl` | 多孔圆柱外壳盖子.STL | 多孔外壳顶盖 |
| `base_plate.stl` | 底盘.STL | 底板 |
| `bottom_dual_screen.stl` | 底部双屏.STL | 底部双屏安装板 |
| `screen_upper.stl` | 屏幕_上.stl | 上屏支架 |
| `lower_guard.stl` | 下盘护罩.STL | 下盘护罩 |
| `battery_box.stl` | 电池外壳.STL | 电池仓 |
| `touch_pcb_case.stl` | 触控屏控制板盒子.STL | 触摸控制板外壳 |
| `touch_pcb_case_lid.stl` | 触控屏控制板盒子.盖子SLDPRT.STL | 触摸控制板盖 |
| `led_backplate.stl` | led背罩.STL | LED 背板 |
| `hollow_belt.stl` | 中空同步带.STL | 中空同步带 |

### STEP（编辑用）

| 仓库文件名 | 原文件名 |
|-----------|----------|
| `base_plate.step` | 底盘.STEP |
| `base_disc_cnc.step` | 大圆底盘XCNC.STEP |
| `rotor_inner.step` | 内盘.STEP |
| `rotor_outer.step` | 外盘.STEP |
| `screen_bracket.step` | 屏幕角码.STEP |
| `bottom_dual_screen.step` | 底部双屏.STEP |
| `bottom_dual_screen_b.step` | 底部双屏B.STEP |
| `bottom_dual_screen_top_a.step` | 底部双屏顶A.STEP |
| `vertical_plate.step` | 竖板.STEP |
| `glass_standoff.step` | 玻璃罩子短支撑.STEP |
| `motor_shaft_adapter_m3m5.step` | m3电机转m5.STEP |

---

## 坐标系与单位

- 单位：毫米。
- Z 轴向上（打印平台法线）。
- 旋转轴线在装配体中应通过 `rotor_inner` / `rotor_outer` 的几何中心。
- `base_plate` 的底面为 Z = 0，便于组装对齐。

---

## 验证文件

```python
# 检查网格是否闭合、尺寸是否合理（需要 trimesh）
python -c "import trimesh; m=trimesh.load('stl/led_backplate.stl'); \
print(m.bounds, m.is_watertight, len(m.faces))"
```

`screen_upper.stl` 不是水密网格（它是支架片体导出的），这是已知情况，
不影响切片。其余件应当 `is_watertight == True`。

---

## 修改约定

如果你改结构并希望贡献回来：

1. 以 `step/` 为起点修改，保留原始尺寸基准；
2. 同时导出 STEP 和 STL，文件名沿用上表；
3. 在 PR 里说明改了什么、为什么、是否影响动平衡；
4. 硬件修改按 **CERN-OHL-S-2.0**  reciprocal 条款公开（见 [`../LICENSE`](../LICENSE)）。
