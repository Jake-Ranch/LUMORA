# 故障排查

> 分层排查：先确认「哪一层坏了」，再修。不要一上来就改代码。
>
> **黄金法则**：用 `pi/tools/test_pattern.py` 绕开 PC 和网络。
> 它能亮 → 问题在 PC/协议；它不亮 → 问题在驱动/硬件。

[← 文档索引](README.md)

---

## 0. 三分钟定位

```bash
# 1. 驱动在跑吗？共享内存在吗？
ls -l /dev/shm/vortex_double_buffer          # 应为 524296 字节
pgrep -a vortex

# 2. 接收器在跑吗？端口开着吗？
pgrep -a lumora_receiver
sudo ss -lntp | grep 22104

# 3. 有日志吗？
journalctl -u lumora-driver -n 50
journalctl -u lumora-receiver -n 50

# 4. 绕开一切，直接写共享内存
sudo python3 /opt/lumora/pi/tools/test_pattern.py --pattern wheel
```

根据结果跳到下面对应的小节。

---

## 1. 硬件与电源

| 现象 | 可能原因 | 验证 | 处理 |
|------|----------|------|------|
| 全黑，但 Pi 正常 | 面板没供电 / OE 接错 / 5V 跌落 | 万用表测面板 VCC | 独立 5V 电源，加 470 µF |
| 一块面板亮，一块不亮 | 排线松动 / 面板坏 | 交换排线 | 换线/换面板 |
| 画面整体很暗 | 位深过高 / 电源电流不足 | 键盘 `b` 降到 1 | 换更大电源 |
| 随机闪黑 | 电机干扰 / 共地不良 | 断开电机再试 | 单点共地、加磁珠 |
| 面板局部不亮 | 排线某一根断 / 虚焊 | 按压排线 | 更换排线 |
| Pi 反复重启 | 从 Pi 取 5V 带面板 | 测 Pi 5V | 面板独立供电 |
| 发热严重 | 通风不足 / 过流 | 测温 | 加风扇/开孔 |

---

## 2. 驱动（firmware）

| 现象 | 可能原因 | 处理 |
|------|----------|------|
| `shm_open` 失败 | 残留共享内存 | `sudo rm /dev/shm/vortex_double_buffer` |
| `mmap` 失败 | 权限/尺寸 | 以 root 运行；确认是 524,296 B |
| 启动即退出 | GPIO 被占用 / 非 Pi 4B | 关掉其他 GPIO 程序；确认型号 |
| 提示找不到 `gadget.h` | 没传 `-DMULTIVOX_GADGET` | 重新 cmake，默认 `vortex` |
| 编译报 X11/EGL 缺失 | 无桌面 | 加 `-DMULTIVOX_BUILD_SIMULATOR=OFF` |
| 画面沿旋转方向抖动 | 同步不稳 | 见 [calibration.md](calibration.md#3-同步与转速) |
| 画面整体转了一个角度 | 零点 | 键盘 `0`，固化 `ROTATION_ZERO` |
| 圆变椭圆 | 偏心距 | 见 [calibration](calibration.md#2-偏心距与几何) |
| 上下颠倒 | z 方向 | Studio 勾「Z轴翻转」；或改 gadget 扫描方向 |
| 运行几秒后卡死 | 内存/栈越界（改了代码） | 用 `-fsanitize=address` 重编 |

---

## 3. 接收器（pi/lumora_receiver.py）

| 现象 | 可能原因 | 处理 |
|------|----------|------|
| `共享内存文件不存在` | 驱动没起 | 先启动 `vortex` |
| TCP 连不上 | 防火墙 / IP / 端口占用 | `sudo ss -lntp \| grep 22104`；`ufw allow 22104` |
| `Client connected` 后立刻断开 | 客户端发的不是本协议 | 用 `protocol.md` 的测试向量对比 |
| 有 `Frame` 日志但屏幕不变 | 写了前台页 / 驱动没读 | 确认只写 `1 - page`；重启驱动 |
| `gzip` 解压失败 | 发了未压缩数据 | 客户端必须 gzip |
| `Abnormal payload length` | 魔数错位 | 检查是否在帧中间插入了日志/换行 |
| 串口一直重连 | 波特率不符 / 端口被占 | 对齐 3 Mbps；`sudo lsof /dev/ttyUSB0` |
| 退出时 `BufferError` | 旧版本释放顺序 | 升级到当前版本（已修复） |
| 帧率低 | 点数过多 / 串口慢 | 降密度；改用 TCP |

---

## 4. PC 端（Studio）

| 现象 | 可能原因 | 处理 |
|------|----------|------|
| `No module named open3d` | 没装依赖 | `pip install -r requirements.txt` |
| 启动即崩，无输出 | Tk/显示环境 | 用 `python main.py` 在终端看 traceback |
| 预览是空白/白底 | matplotlib 后端/字体 | 换 `TkAgg` 后端；装中文字体 |
| 加载大模型卡死 | 模型面数过高 | 先在 Blender 里减面，或调大 `Voxel Size` |
| 拖动滑条很卡 | 每次都重新采样 | 开「快速切片」，或降低预览点数 |
| TCP 发送超时 | 设备没起接收器 | 先 `测试`，看接收器日志 |
| SSH 认证失败 | 空密码 + 没配密钥 | `ssh-copy-id pi@lumora.local` |
| 串口 `拒绝访问` | 端口被占用 | 关掉串口助手/其他实例 |
| 人脸模式报错 | 没装 face 依赖/模型 | `pip install -r requirements-face.txt`；首次需联网 |
| 触控没反应 | 没装 WinUSB 驱动 | 用 Zadig 给 VID_3356&PID_3003 装 WinUSB |

---

## 5. 画面内容问题

| 现象 | 可能原因 | 处理 |
|------|----------|------|
| 模型比例不对 | 单位/auto-fit | 关「自动适配」，手动调 Scale/Margin |
| 模型是空心的 | 用了 Shell 模式 | 改 Solid；或接受外壳（显示上更省点） |
| 只有一半 | z 被裁掉 | 调 Z 间距/偏移；检查模型是否超出 64³ |
| 颜色全灰 | 模型无顶点色/无贴图 | 用带材质/纹理的模型；或纯色覆盖 |
| 颜色偏暗 | 暗通道提升不够 | 调 `COLOR_DARK_THRESHOLD`/`BOOST` |
| 文字缺笔画 | 字体太大/像素阈值高 | 减小字号；降低 `TEXT_VOXELIZER_PIXEL_THRESHOLD` |
| 动画不动 | 模型无骨骼/TRS 动画 | 确认是带动画的 GLB；看加载日志 |
| 医学切片错层 | 文件名序号不连续 | 统一命名为 `系列 (序号).png` |

---

## 6. systemd / 开机自启

| 现象 | 可能原因 | 处理 |
|------|----------|------|
| `lumora-driver` 起不来 | 路径不对 / 无执行权限 | `systemctl status` 看 `ExecStart`；`chmod +x` |
| 接收器在驱动前启动 | 缺 `Requires=` | 用仓库里的 service 文件 |
| 开机后画面是黑的 | 没有内容源 | 自启只拉起驱动+接收器，需要 Studio 或测试图案 |
| 服务反复重启 | 驱动抢不到 GPIO | 检查是否有其他服务占用 |

---

## 7. 收集诊断信息（提 issue 时请附上）

```bash
uname -a
cat /etc/os-release | head -3
ls -l /dev/shm/vortex_double_buffer
python3 -c "import numpy,serial;print(numpy.__version__, serial.__version__)"
journalctl -u lumora-driver -n 100 --no-pager
journalctl -u lumora-receiver -n 100 --no-pager
```

再加上：

- 你用的是哪块面板（型号、扫描方式）；
- 是否接了滑环、是否在转；
- 现象的视频/照片（能看清接缝/颜色最好）。

**不要**在 issue 里贴你的密码、私钥、公网 IP 或家庭网络拓扑。
