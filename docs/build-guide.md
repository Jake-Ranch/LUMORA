# 从零到第一次点亮

> 这是一条**按顺序执行就能出画面**的路线。每一步都有「检查点」，
> 检查点没通过不要往下走——分层排查比一次接完再猜要快得多。

[← 文档索引](README.md) · [接线](../hardware/wiring.md) · [物料](../hardware/BOM.md) · [校准](calibration.md)

---

## 你会得到什么

| 阶段 | 结果 | 大致耗时 |
|------|------|----------|
| A | 树莓派能 SSH、能编译 | 30 min |
| B | 驱动跑起来，共享内存存在 | 20 min |
| C | 面板上出现测试图案（第一次点亮） | 1–2 h（含接线） |
| D | PC 上发一帧模型，设备显示 | 30 min |
| E | 机械装配完成，能低速旋转 | 1–2 天 |
| F | 校准完成，画面稳定 | 2–4 h |
| G | 外壳、收尾、长期运行测试 | 1 天 |

需要的技能：会 SSH、会 `apt`/`pip`、能看懂接线图。不需要会 C 或 OpenGL。

---

## 准备

**硬件最小集**（先不上电机、不上外壳）：

- Raspberry Pi 4B（4 GB+）+ 5V/5A 电源 + 16 GB SD
- 2 × 64×64 HUB75E 面板 + 16P 排线
- 5V/20A LED 电源
- 杜邦线/端子若干、万用表

**软件**：

- Raspberry Pi OS Bookworm 64-bit（桌面版或 Lite 都行）
- PC：Windows 10/11 或 Linux，Python 3.10–3.12

---

## 阶段 A — 树莓派基础系统

### A1. 烧录与首次启动

1. 用 Raspberry Pi Imager 烧录 **Raspberry Pi OS (64-bit)**。
2. 在 Imager 的高级设置里：
   - 主机名：`lumora`（这样局域网里就是 `lumora.local`）
   - 启用 SSH，设置用户名 `pi` 和密码/公钥
   - 配置 Wi-Fi（可选）
3. 启动后 SSH 登录：

```bash
ssh pi@lumora.local
```

**检查点 A1**：能登录，`uname -m` 输出 `aarch64`。

### A2. 系统依赖

```bash
sudo apt update
sudo apt install -y git cmake build-essential python3-numpy python3-serial
```

**检查点 A2**：`cmake --version` 与 `gcc --version` 都有输出。

---

## 阶段 B — 固件与共享内存

### B1. 取代码

```bash
sudo mkdir -p /opt/lumora
sudo chown -R "$USER":"$USER" /opt/lumora
git clone https://github.com/Jake-Ranch/LUMORA.git /opt/lumora
```

### B2. 编译驱动

```bash
cd /opt/lumora/firmware
cmake -S . -B build -DMULTIVOX_GADGET=vortex -DMULTIVOX_BUILD_SIMULATOR=OFF -DCMAKE_BUILD_TYPE=Release
cmake --build build --target vortex -j4
```

> 没有桌面环境时必须加 `-DMULTIVOX_BUILD_SIMULATOR=OFF`，否则 CMake 会找
> X11/EGL 依赖。

**检查点 B2**：`ls -l build/vortex` 存在，且没有报错。

### B3. 启动驱动

```bash
sudo /opt/lumora/firmware/build/vortex
```

看到它打印转速/帧时间之类的信息，说明旋转同步在工作（没接传感器时会显示
异常值，正常）。**另开一个 SSH 窗口**：

```bash
ls -l /dev/shm/vortex_double_buffer
```

**检查点 B3**：文件存在，大小 **524296** 字节。

> 如果 `shm_open` 失败：`sudo rm /dev/shm/vortex_double_buffer` 后重试。
> 如果 `mmap` 报错：确认是以 root 运行。

---

## 阶段 C — 第一次点亮

### C1. 接线

按 [hardware/wiring.md](../hardware/wiring.md) 接好两块面板：

- Pi 与 LED 电源共地；
- 面板 5V 从独立电源取，不从 Pi 取；
- 先只接面板 0，确认能亮再接面板 1。

### C2. 跑测试图案

```bash
sudo python3 /opt/lumora/pi/tools/test_pattern.py --pattern wheel
```

- 看到彩色圆柱 → **链路通了**。
- 看到网格错位/颜色不对 → 先跑 `--pattern axes` 检查方向与通道。
- 全黑 → 见 [troubleshooting.md](troubleshooting.md)。

**检查点 C2**：`--pattern wheel` 有稳定画面，`--pattern axes` 能分辨
红=X、绿=Y、蓝=Z 三条轴。

### C3. 开机自启（可选）

```bash
sudo cp /opt/lumora/pi/systemd/lumora-*.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now lumora-driver
```

**检查点 C3**：`systemctl status lumora-driver` 是 `active (running)`。

---

## 阶段 D — PC 端发第一帧

### D1. 安装 Studio

```bash
git clone https://github.com/Jake-Ranch/LUMORA.git
cd LUMORA/host
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate
pip install -r requirements.txt
```

### D2. 启动并连接

```bash
# Linux/macOS
export LUMORA_HOST=lumora.local
# Windows PowerShell
# $env:LUMORA_HOST = "lumora.local"

python main.py
```

1. 等待默认模型体素化完成（左下角出现 `model | 7,157 voxels`）。
2. 右侧「TCP 设置」确认主机是 `lumora.local`、端口 `22104`。
3. 点「**测试**」→ 状态变绿。
4. 点「**TCP发送**」→ 设备上出现环面纽结。

**检查点 D2**：设备显示与 PC 预览形状一致。若上下颠倒，勾选「Z轴翻转」。

### D3. 接收器自启（可选）

```bash
sudo systemctl enable --now lumora-receiver
journalctl -u lumora-receiver -f     # 看每帧日志
```

---

## 阶段 E — 机械装配

按 [hardware/README.md](../hardware/README.md) 的装配顺序：

1. 底座：底板 → 电机座 → 步进 → 中空同步带 → 空心主轴 → 轴承
2. 滑环：定子固定，转子随轴；手动转 20 圈确认无刮擦
3. 转盘：内盘 → 外盘 → 两块面板 → 遮光板
4. 配重：低速空载试转，逐步升速
5. 上电顺序：底座电源 → 面板 5V → Pi → 电机

> 电气部分先在地面「摊开」跑通，再装进壳里。装进去以后排查会难十倍。

**检查点 E**：低速（< 60 rpm）旋转 10 分钟，无异响、无松动、画面不撕裂。

---

## 阶段 F — 旋转与校准

按 [calibration.md](calibration.md) 依次调：

1. 旋转零点（画面整体错位）
2. 偏心距（画面被拉宽/压扁）
3. 同步占空比（沿旋转方向抖动）
4. 颜色通道顺序（红蓝互换）
5. 亮度/位深（闪烁、灰阶断层）

**检查点 F**：`wheel` 图案在 100+ rpm 下稳定、无明显重影；模型轮廓清晰。

---

## 阶段 G — 收尾

- 装外壳、透明罩，内壁做防反光；
- 线束全部扎带固定，旋转件上不留悬空线；
- 连续跑 2 小时，摸电机、面板、电源温度；
- 记录最终参数（转速、`ROTATION_ZERO`、偏心距、通道顺序）到
  `hardware/BOM.md` 或你自己的笔记里。

---

## 验收清单

- [ ] `/dev/shm/vortex_double_buffer` = 524,296 B
- [ ] `test_pattern.py --pattern wheel` 稳定
- [ ] `--pattern axes` 方向正确（红=X、绿=Y、蓝=Z）
- [ ] Studio 能 TCP 发送，延迟 < 100 ms
- [ ] 图像上下、左右方向正确
- [ ] 100 rpm 下无撕裂、无抖动
- [ ] 连续运行 2 小时无过热、无重启
- [ ] 断电重启后驱动与接收器自动拉起

---

## 常见坑

| 坑 | 说明 |
|----|------|
| 用 Pi 5 | 固件按 Pi 4B 的 `BCM_BASE` 写死，Pi 5 不兼容 |
| 从 Pi 的 5V 给面板供电 | 电压跌落导致 Pi 复位，画面闪黑 |
| 面板排线接反 | 可能烧 IO；接之前用万用表确认 VCC/GND |
| 忘记 `sudo` | 驱动打不开 `/dev/gpiomem`，接收器写不了共享内存 |
| 同时跑两个内容源 | 两个进程抢翻页，画面跳动；只保留一个 |
| 先装壳后调试 | 拆装成本高，先桌面跑通 |
| 忽略动平衡 | 高速时共振，螺丝松脱，面板飞出的风险 |
