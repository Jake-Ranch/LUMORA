#!/usr/bin/env python3
"""
voxel_slicer_config.py — LUMORA Studio 全局默认配置文件
=========================================================
所有用户可调参数、默认值、UI 尺寸等集中在此文件。
修改此文件即可改变整个应用的默认行为，无需进入主代码搜索。

用法::

    from voxel_slicer_config import *

    # 或按类别引用:
    from voxel_slicer_config import VOXELS_X, DEFAULT_HOST, GUI_WINDOW_SIZE

设备地址、SSH 用户等环境相关配置优先从环境变量读取::

    LUMORA_HOST       设备地址 (默认 lumora.local)
    LUMORA_PORT       TCP 端口 (默认 22104)
    LUMORA_SSH_USER   SSH 用户 (默认 pi)
    LUMORA_SSH_PASS   SSH 密码 (默认留空 = 使用密钥/ssh-agent)
    LUMORA_REMOTE     Pi 端模型目录 (默认 /home/pi/lumora/models)

本文件不包含任何真实凭据。请勿把你的密码、密钥或私网地址写进这里再提交。
"""

import os
import struct

# ── 项目根目录 ──
_BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# ═══════════════════════════════════════════════════════════════════════════
#  1. 体素网格规格
# ═══════════════════════════════════════════════════════════════════════════

VOXELS_X = 64
VOXELS_Y = 64
VOXELS_Z = 64
VOXELS_X_R = 64    # 树莓派端显示网格 X
VOXELS_Y_R = 64    # 树莓派端显示网格 Y
VOXELS_Z_R = 64    # 树莓派端显示网格 Z

# ═══════════════════════════════════════════════════════════════════════════
#  2. TCP 网络连接 (Vortex 设备)
# ═══════════════════════════════════════════════════════════════════════════

DEFAULT_HOST       = os.environ.get("LUMORA_HOST", "lumora.local")   # 设备地址 (mDNS 或 IP)
DEFAULT_PORT       = int(os.environ.get("LUMORA_PORT", 0x5658))      # TCP 端口 22104
TCP_TIMEOUT        = 10.0                # TCP 发送超时 (秒)
TCP_TEST_TIMEOUT   = 3.0                 # TCP 测试连接超时 (秒)
TCP_CHUNK_SIZE     = 65536               # TCP 分块发送大小 (字节)

# ═══════════════════════════════════════════════════════════════════════════
#  3. SSH/SCP 传输
# ═══════════════════════════════════════════════════════════════════════════

DEFAULT_SSH_HOST       = os.environ.get("LUMORA_HOST", DEFAULT_HOST)
DEFAULT_SSH_PORT       = int(os.environ.get("LUMORA_SSH_PORT", 22))
DEFAULT_SSH_USER       = os.environ.get("LUMORA_SSH_USER", "pi")
# 留空 = 使用 SSH 密钥 / ssh-agent（推荐）。如需密码，用环境变量 LUMORA_SSH_PASS 提供，
# 不要把密码写进本文件，更不要提交到仓库。
DEFAULT_SSH_PASS       = os.environ.get("LUMORA_SSH_PASS", "")
DEFAULT_REMOTE_PATH    = os.environ.get("LUMORA_REMOTE", "/home/pi/lumora/models/")
DEFAULT_REMOTE_FILENAME = "current_model"
# SSHSender 使用的私钥路径（None = 自动尝试 ~/.ssh/ 下的默认密钥）
DEFAULT_SSH_KEY_FILE   = os.environ.get("LUMORA_SSH_KEY") or None
SSH_TIMEOUT            = 10.0             # SSH 操作超时 (秒)
SSH_TEST_TIMEOUT       = 5.0              # SSH 测试连接超时 (秒)

# ═══════════════════════════════════════════════════════════════════════════
#  4. Serial/USB 串口
# ═══════════════════════════════════════════════════════════════════════════

DEFAULT_SERIAL_PORT    = os.environ.get("LUMORA_SERIAL_PORT", "")   # 留空 = 自动选择第一个可用串口
DEFAULT_SERIAL_BAUD    = 1000000          # 1 Mbps (ttyAMA2 硬件 UART 稳定值)
DEFAULT_SERIAL_TIMEOUT = 5.0              # 串口读写超时 (秒)
SERIAL_CHUNK_SIZE      = 4096             # 串口分块发送大小 (字节)
SERIAL_BAUD_OPTIONS    = (115200, 230400, 460800, 921600, 1000000, 1500000, 2000000, 3000000)

# ═══════════════════════════════════════════════════════════════════════════
#  5. 协议常量 (MAGIC 字节 — 与树莓派端 pointvision.py 保持一致)
# ═══════════════════════════════════════════════════════════════════════════

MAGIC       = b'\xff\xff\xff\xff'        # 单帧魔数
MAGIC_ANIM  = b'\xff\xff\xff\xfe'        # 多帧动画魔数
GZIP_COMPRESSLEVEL = 6                   # gzip 压缩级别 (0-9)

# ═══════════════════════════════════════════════════════════════════════════
#  6. 文件路径
# ═══════════════════════════════════════════════════════════════════════════

DEFAULT_MODEL_PATH = os.path.join(_BASE_DIR, "examples", "demo_torus.glb")

MODEL_EXTENSIONS = [
    ("所有支持的3D模型", "*.glb *.gltf *.obj *.stl *.ply *.off *.dae *.3ds *.fbx"),
    ("GLB/GLTF", "*.glb *.gltf"),
    ("OBJ", "*.obj"),
    ("STL", "*.stl"),
    ("PLY", "*.ply"),
    ("所有文件", "*.*"),
]

# ═══════════════════════════════════════════════════════════════════════════
#  7. GUI 窗口
# ═══════════════════════════════════════════════════════════════════════════

GUI_WINDOW_TITLE   = "LUMORA Studio — 驻光 · 体素切片与推流"
GUI_WINDOW_SIZE    = (1420, 880)          # (宽, 高)
GUI_WINDOW_MINSIZE = (1100, 700)          # 最小窗口 (宽, 高)
GUI_RESIZABLE      = True                 # 是否允许用户拉伸窗口

# ── 工具栏 ──
GUI_TOOLBAR_TAB_FONT         = ('', 11, 'bold')
GUI_TOOLBAR_TAB_WIDTH        = 9
GUI_TOOLBAR_ACTIVE_BG        = '#4a90d9'
GUI_TOOLBAR_ACTIVE_FG        = 'white'
GUI_TOOLBAR_INACTIVE_BG      = '#d9d9d9'
GUI_TOOLBAR_INACTIVE_FG      = 'black'
GUI_PROGRESS_BAR_LENGTH      = 180
GUI_PROGRESS_LABEL_WIDTH     = 25

# ── 右侧控制面板 ──
GUI_CTRL_PANEL_WIDTH         = 440
GUI_CTRL_CANVAS_WIDTH        = 430

# ── 状态栏 ──
GUI_STATUS_FONT              = ('Consolas', 9)
GUI_STATUS_BG                = '#1e1e1e'
GUI_STATUS_FG                = '#d4d4d4'

# ═══════════════════════════════════════════════════════════════════════════
#  8. 3D 预览 (matplotlib)
# ═══════════════════════════════════════════════════════════════════════════

PREVIEW_FIGSIZE              = (9, 8)    # matplotlib 图形尺寸
PREVIEW_FACECOLOR            = 'white'   # 图形背景色
PREVIEW_SUBPLOT_LEFT         = 0.01
PREVIEW_SUBPLOT_RIGHT        = 0.99
PREVIEW_SUBPLOT_TOP          = 0.97
PREVIEW_SUBPLOT_BOTTOM       = 0.03
PREVIEW_AXES_COLOR           = 'white'
PREVIEW_PANE_EDGECOLOR       = '#1a1a2e'
PREVIEW_AXIS_LABEL_COLOR     = '#333'
PREVIEW_TICK_COLOR           = '#555'
PREVIEW_TICK_FONTSIZE        = 7
PREVIEW_TITLE_COLOR          = '#222'
PREVIEW_TITLE_FONTSIZE       = 11
PREVIEW_AXIS_LABEL_FONTSIZE  = 8
PREVIEW_INITIAL_ELEVATION    = 22       # 初始仰角 (度)
PREVIEW_INITIAL_AZIMUTH      = -55      # 初始方位角 (度)

# ── 各模式预览点上限 ──
PREVIEW_MAX_POINTS_MODEL     = 16000
PREVIEW_MAX_POINTS_TEXT      = 5000
PREVIEW_MAX_POINTS_FACE      = 5000
PREVIEW_MARKER_SIZE_MODEL    = 2
PREVIEW_MARKER_SIZE_TEXT     = 12
PREVIEW_MARKER_SIZE_FACE     = 6
PREVIEW_ALPHA                = 0.8

# ── Face 3D canvas ──
FACE_3D_CANVAS_BG            = '#1a1a22'
FACE_3D_CANVAS_HIGHLIGHT     = '#333'

# ═══════════════════════════════════════════════════════════════════════════
#  9. 3D 模型模式 (Open3D 体素化)
# ═══════════════════════════════════════════════════════════════════════════

# ── 变换参数 (slider 范围 + 默认值) ──
MODEL_SCALE       = (0.05, 10.0,  1.0)    # (min, max, default)
MODEL_MARGIN      = (0.50, 1.0,  0.90)
MODEL_ROT_X       = (-180, 180,  0)      # Roll
MODEL_ROT_Y       = (-180, 180,  0)      # Pitch
MODEL_ROT_Z       = (-180, 180, -45)      # Yaw
MODEL_OFFSET_X    = (-100, 100,   0)
MODEL_OFFSET_Y    = (-100, 100,   0)
MODEL_OFFSET_Z    = (-200, 200,   0)
MODEL_Z_SPACING   = (1, 64, 1.0)   # Z 间距缩放 (0.1=压缩, 1.0=不变, >1=沿Z分散)

# ── 体素化模式 ──
MODEL_DEFAULT_MODE           = 'shell'  # 'wireframe' | 'shell' | 'solid' | 'vertex'
MODEL_DEFAULT_VOXEL_SIZE     = 1.0          # 体素尺寸 (0.5=密, 3.0=疏)
MODEL_VOXEL_SIZE_RANGE       = (0.5, 3.0)

# ── 线框参数 ──
MODEL_EDGE_SPACING  = (0.2, 2.0, 0.5)      # (min, max, default) 沿边采样间距
MODEL_EDGE_PCT      = (1,   100, 50)        # 保留最长边的百分比

# ── 发送选项 ──
MODEL_FLIP_Z_DEFAULT        = True          # Z轴翻转
MODEL_COMPLEMENT_DEFAULT    = False         # 发送补色 (全位取反, 通常不需要)
MODEL_CHANNEL_ORDER_DEFAULT = "gbr"         # 通道顺序 (如 rgb/gbr/brg/rbg, 小写)

# ── 纯色覆盖 ──
MODEL_SOLID_COLOR_ENABLED   = False         # 是否启用纯色覆盖
MODEL_SOLID_COLOR_R         = 0           # 默认红色通道值
MODEL_SOLID_COLOR_G         = 255           # 默认绿色通道值
MODEL_SOLID_COLOR_B         = 0           # 默认蓝色通道值

# ── 快捷操作 ──
MODEL_AUTO_SEND_ENABLED     = False         # 参数变化后自动切片+发送
MODEL_AUTO_FIT_ENABLED      = True          # 自动适配体素网格大小
MODEL_FAST_AUTO_SLICE       = False         # 快速自动切片: 旋转/平移直接变换点云,不改scale/margin不重切
MODEL_PREVIEW_SEND_ENABLED  = True          # 快速切片+切片预览发送 (触控拖动时实时发送)

# ── 点云数量 ──
MODEL_TARGET_COUNT_MAX      = 1000          # 点云数量滑块最大值
MODEL_TARGET_COUNT_DEFAULT  = 0             # 0 = 全部

# ── 模型信息面板 ──
MODEL_INFO_TEXT_HEIGHT      = 4             # 模型信息文本区行数
MODEL_INFO_TEXT_FONT        = ('Consolas', 9)

# ═══════════════════════════════════════════════════════════════════════════
# 10. 3D 文字模式
# ═══════════════════════════════════════════════════════════════════════════

# ── 文字输入 ──
TEXT_DEFAULT_STRING          = "Hello World"

# ── 字体大小 ──
TEXT_FONT_SIZE       = (8,   56,   20)      # (min, max, default) px

# ── 预设颜色 ──
TEXT_COLOR_PRESETS = [
    ("White",   (255, 255, 255), "#FFF"),
    ("Red",     (255, 0,   0),   "#F00"),
    ("Green",   (0,   255, 0),   "#0F0"),
    ("Blue",    (0,   0,   255), "#00F"),
    ("Yellow",  (255, 255, 0),   "#FF0"),
    ("Cyan",    (0,   255, 255), "#0FF"),
    ("Magenta", (255, 0,   255), "#F0F"),
]
TEXT_DEFAULT_COLOR           = (0, 255, 0)  # 默认颜色 (R,G,B)

# ── 厚度与位置 ──
TEXT_DEPTH          = (1,   20,    4)       # (min, max, default) Y轴层数
TEXT_Y_OFFSET       = (-30, 93,   28)       # (min, max, default) Y轴起始
TEXT_X_OFFSET       = (-32, 32,    0)       # X轴偏移
TEXT_Z_OFFSET       = (-32, 32,   -8)       # Z轴偏移

# ── 主文字旋转 ──
TEXT_ROTATION_RANGE = (-180, 180,  0)       # (min, max, default) Yaw/Roll/Pitch 角度

# ── 滚动控制 ──
TEXT_SCROLL_SPEED   = (0.05, 2.0,  0.3)     # (min, max, default) px/frame
TEXT_SCROLL_TICK_MS = 33                    # 滚动 tick 间隔 (毫秒) — 约 30fps

# ── 循环交织 (Wrap-around) ──
TEXT_WRAP_ENABLED_DEFAULT    = True
TEXT_WRAP_Y_DEFAULT          = 29           # 交织层 Y 位置
TEXT_WRAP_X_OFFSET           = (-32, 32, 0) # X 偏移 (min, max, default)
TEXT_WRAP_Z_OFFSET           = (-32, 32, 18) # Z 偏移 (min, max, default)
TEXT_WRAP_YAW                = (-180, 180, -45) # Yaw 旋转 (min, max, default)
TEXT_WRAP_ROLL               = (-180, 180, 0)   # Roll 旋转 (min, max, default)
TEXT_WRAP_PITCH              = (-180, 180, 0)   # Pitch 旋转 (min, max, default)

# ── 发送选项 ──
TEXT_SWAP_GB_DEFAULT         = True          # G↔B交换
TEXT_FLIP_Z_DEFAULT          = True          # Z轴翻转

# ── SSH 批量动画 ──
TEXT_ANIM_FRAMES     = (10,  200,  60)      # (min, max, default) 预计算帧数
TEXT_ANIM_FPS        = (1,    60,  15)      # (min, max, default) FPS

# ── 文字防抖延迟 ──
TEXT_DEBOUNCE_MS             = 500           # 键盘输入防抖 (毫秒)
TEXT_LOG_HEIGHT              = 6             # 状态日志行数

# ═══════════════════════════════════════════════════════════════════════════
# 12. 单目深度模式 (Face Depth)
# ═══════════════════════════════════════════════════════════════════════════

# ── 采集 ──
FACE_SOURCE_DEFAULT        = 'camera'       # 'camera' | 'screen'
FACE_MIRROR_DEFAULT        = True           # 水平镜像
FACE_CROP_DEFAULT          = 'none'         # 'none' | 'upper_body' | 'face'
FACE_MIN_DETECTION_CONFIDENCE = 0.5         # MediaPipe 人脸检测置信度
FACE_CAMERA_MAX_INDEX      = 5              # 搜索摄像头最大索引
FACE_DOWNSCALE_MAX_SIDE    = 800            # 深度估计前降采样最大边 (px)
FACE_BLACK_THRESHOLD       = 15             # 黑色背景过滤: max(R,G,B)≤15的像素不采样
# ── 神经网络模型权重 (项目内置, 离线可用) ──
NN_MODELS_DIR               = os.environ.get("LUMORA_MODELS_DIR",
                                              os.path.join(_BASE_DIR, "models"))  # 可选: 离线模型缓存目录 (HF_HOME)

# ── 发送专属缩放 (仅影响发送到树莓派的坐标, 不影响预览) ──
FACE_SEND_SCALE_DEFAULT     = 1.0           # 1.0=原始大小, >1=拉大间隙, <1=压缩

# ── 体素变换滑块 (name, min, max, default) ──
FACE_SLIDERS = [
    ("Density",  1,   5,   1,   "int"),
    ("Preview", 500, 8000,3000,  "int"),
    ("Refresh",  1,  10,   3,   "int"),
    ("ZDepth",   0, 120,  78,   "int"),
    ("Scale",   0.5, 3, 1, "float"),
    ("SendScl", 0.5, 3.0, 0.9, "float"),
    ("Roll",   -180, 180,  0,  "int"),
    ("Pitch",  -180, 180,  0,  "int"),
    ("Yaw",    -180, 180,  0,  "int"),
    ("TX",     -60,  60,   0,   "int"),
    ("TY",     -60,  60,   -13,   "int"),
    ("TZ",     -60,  60,   7,   "int"),
]

# ── 发送 ──
FACE_TCP_STREAM_DEFAULT     = False
FACE_SERIAL_STREAM_DEFAULT  = True
FACE_FLIP_Z_DEFAULT         = True
FACE_CHANNEL_ORDER_DEFAULT  = "grb"         # 发送通道顺序: rgb/bgr/brg/rbg/grb/gbr
FACE_DENOISE_ENABLED_DEFAULT     = True        # 点云滤波器开关 (默认开启)
FACE_DENOISE_THRESHOLD_DEFAULT   = 0.04        # 去噪阈值: 邻域平均3D距离(归一化), 越小越激进
FACE_DENOISE_THRESHOLD_RANGE     = (0.005, 0.2)

# ── 3D 渲染 (FacePointCloudRenderer) ──
FACE_RENDER_W               = 480           # 内部分辨率宽
FACE_RENDER_H               = 360           # 内部分辨率高
FACE_RENDER_MAX_PTS         = 6000          # 显示点上限
FACE_RENDER_DEFAULT_ZOOM    = 1.2           # 初始缩放
FACE_RENDER_ZOOM_MIN        = 0.3
FACE_RENDER_ZOOM_MAX        = 5.0
FACE_RENDER_SCALE_3D        = 600.0         # 归一化坐标→3D世界单位
FACE_RENDER_FOCAL           = 500.0         # 透视投影焦距
FACE_RENDER_Z_OFFSET        = 200.0         # Z轴偏移
FACE_RENDER_CANVAS_BG       = 13            # 暗色背景 (~#0d0d0d)
FACE_RENDER_GRID_COLOR      = (60, 60, 80)  # 网格线
FACE_RENDER_AXIS_COLOR      = (100,180,100) # 坐标轴 (绿色调)
FACE_RENDER_FACE_CROP_BG    = '#111'        # 人脸预览区背景

# ═══════════════════════════════════════════════════════════════════════════
# 13. 动态模型 (Animation Point Cloud) 模式
# ═══════════════════════════════════════════════════════════════════════════

ANIM_DEFAULT_NUM_FRAMES     = 60            # 提取帧数
ANIM_DEFAULT_SPEED_FPS      = 3             # 播放速度
ANIM_LOOP_MODE              = 'cycle'       # 'cycle' | 'pingpong'
ANIM_LOOP_OPTIONS           = ['cycle', 'pingpong']

# ── 显示滑块 ──
ANIM_DISP_PTS   = (1000, 100000, 7000)      # (min, max, default) 显示点数
ANIM_RANGE      = (10,   300,    40)        # 范围缩放 (百分比)

# ── 变换 ──
ANIM_TRANSFORM_RANGE = (-300, 300,  0)      # (min, max, default) 平移
ANIM_ROT_RANGE       = (-180, 180,  0)      # (min, max, default) Yaw/Roll
ANIM_PITCH_DEFAULT   = 90                   # Pitch 特殊默认值 → 面对相机

# ── 播放 ──
ANIM_PLAY_TICK_FACTOR       = 1000          # 1000ms / fps = 帧间隔

# ── 发送选项 ──
ANIM_FLIP_Z_DEFAULT         = False         # Z轴翻转 (上下颠倒)

# ── 发送缩放 ──
# 控制体素化时点云坐标在 64³ 显示器上的扩散半径（体素单位）。
# 值越大 → 点云在显示器上占据空间越大（点之间间距越大）；
# 值越小 → 点云越集中紧凑。
# 30 = 默认，max_ext → ±30 体素，映射到 [2, 62] 坐标范围。
ANIM_SEND_SCALE     = (5,   200,  100)       # (min, max, default) 发送到显示器的坐标半径

# ── 防抖 ──
ANIM_DEBOUNCE_MS            = 80            # 滑块变化防抖 (毫秒)

# ═══════════════════════════════════════════════════════════════════════════
# 13B. 医学图像模式 (Medical Image — CT/MRI 切片 → 体素点云)
# ═══════════════════════════════════════════════════════════════════════════

# ── 文件导入 ──
# 图像按 "系列名 (序号).png/jpg" 命名, 序号小的点云放在下层, 序号大的放在上层。
MEDICAL_EXTENSIONS = [
    ("医学图像 (PNG/JPG)", "*.png *.jpg *.jpeg *.bmp *.tif *.tiff"),
    ("PNG", "*.png"),
    ("JPG/JPEG", "*.jpg *.jpeg"),
    ("所有文件", "*.*"),
]

# ── 分割方法 ──
MEDICAL_SEG_METHOD_DEFAULT  = "region"      # 'region'=多带连通域分割(部位) | 'intensity'=强度分级(组织)
MEDICAL_INTENSITY_CLASSES   = (2, 10, 5)    # intensity 模式类别数 (min, max, default)
MEDICAL_N_BANDS             = (2, 8, 4)     # region 模式强度带数 (min, max, default)
MEDICAL_REGION_MIN_SIZE     = 20            # region 模式最小连通区域面积 (像素)
MEDICAL_REGION_OVERLAP      = 0.15          # region 模式跨层匹配重叠阈值 (IoU)
MEDICAL_BG_THRESHOLD        = 8             # 像素灰度 <= 此值视为背景 (跳过)

# ── 点云生成 ──
MEDICAL_MAX_SIDE            = 256           # 每层图像最长边缩放到此值 (用于分割)
MEDICAL_SAMPLE_STEP         = (1, 8, 2)     # 采样步长 (1=每像素, 2=隔行) (min,max,default)
MEDICAL_TARGET_MAX          = 200000        # 目标点数滑块上限
MEDICAL_TARGET_COUNT        = 60000         # 目标点数默认值 (0=全部)
MEDICAL_FLIP_Z_DEFAULT      = False         # Z轴翻转 (序号小的默认在下层)

# ── 轮廓提取 (只保留边缘/去除最外圈) ──
MEDICAL_KEEP_EDGES_DEFAULT  = True          # 只保留每个部位的边缘一圈 (空心, 内部不填充)
MEDICAL_EDGE_WIDTH          = (1, 5, 1)     # 边缘宽度 (像素, 腐蚀层数) (min,max,default)
MEDICAL_REMOVE_OUTER_DEFAULT = True         # 去除最外圈: 删掉覆盖外轮廓最多的整个部位(皮肤/体壁/体外)
MEDICAL_OUTER_LAYERS        = (1, 5, 1)     # 外圈层数: 依次删除最外层部位的数量 (1=只删最外一层)

# ── 切片 Z 间距 (每片之间的 z 轴距离, 体素) ──
MEDICAL_Z_SPACING           = (0.1, 16.0, 1.0)  # 相邻切片 Z 间距 (min,max,default); 越小越紧凑

# ── 区域丢弃阈值 (点数过少的区域直接丢弃, 不出现在右侧区域列表) ──
MEDICAL_MIN_REGION_POINTS   = (0, 10000, 100)  # 点数 < 阈值的区域丢弃 (min,max,default; 默认丢弃 <100 点的小区域)

# ── 变换参数 (缩放/旋转/平移, 与 3D模型模式一致的 7 个滑条) ──
MEDICAL_SCALE       = (0.1, 3.0, 1.0)       # 缩放 (min, max, default)
MEDICAL_ROT_X       = (-180, 180, 0)        # Roll  (绕X轴)
MEDICAL_ROT_Y       = (-180, 180, 0)        # Pitch (绕Y轴)
MEDICAL_ROT_Z       = (-180, 180, 0)        # Yaw   (绕Z轴)
MEDICAL_OFFSET_X    = (-64, 64, 0)          # 平移 X (体素)
MEDICAL_OFFSET_Y    = (-64, 64, 0)          # 平移 Y (体素)
MEDICAL_OFFSET_Z    = (-64, 64, 0)          # 平移 Z (体素)
MEDICAL_DEBOUNCE_MS = 80                     # 变换滑条变化 → 重新应用变换延迟 (毫秒)

# ═══════════════════════════════════════════════════════════════════════════
# 13C. 多模型轮播模式 (Multiple Models Carousel — 批量切片 + 轮播)
# ═══════════════════════════════════════════════════════════════════════════

# ── 体素化 (切片, 与 3D 模型模式一致) ──
MULTI_VOXEL_MODE_DEFAULT = 'shell'           # 'shell' | 'solid' | 'wireframe' | 'vertex'
MULTI_VOXEL_SIZE         = (0.5, 3.0, 1.0)   # 体素尺寸 (min, max, default; 0.5=密, 3.0=疏)

# ── 播放 ──
MULTI_DWELL             = (0.1, 30.0, 0.5)   # 每个模型停留时间 (秒) (min, max, default)
MULTI_AUTO_SEND_ON_PLAY = True               # 播放时自动经串口发送当前模型点云

# ── 变换参数 (缩放/旋转/平移, 与 3D模型模式一致的 7 个滑条) ──
MULTI_SCALE       = (0.1, 3.0, 1.0)          # 缩放 (min, max, default)
MULTI_ROT_X       = (-180, 180, 0)           # Roll  (绕X轴)
MULTI_ROT_Y       = (-180, 180, 0)           # Pitch (绕Y轴)
MULTI_ROT_Z       = (-180, 180, 0)           # Yaw   (绕Z轴)
MULTI_OFFSET_X    = (-64, 64, 0)             # 平移 X (体素)
MULTI_OFFSET_Y    = (-64, 64, 0)             # 平移 Y (体素)
MULTI_OFFSET_Z    = (-64, 64, 0)             # 平移 Z (体素)
MULTI_DEBOUNCE_MS = 80                       # 变换滑条变化 → 重新应用变换延迟 (毫秒)

# ── 发送选项 ──
MULTI_FLIP_Z_DEFAULT = True                  # Z轴翻转 (与 3D模型模式一致)

# ═══════════════════════════════════════════════════════════════════════════
# 14. 触控屏 Arcball 控制 (ETM-P64)
# ═══════════════════════════════════════════════════════════════════════════

TOUCH_ENABLED_DEFAULT         = False          # 启动时是否默认启用触控
TOUCH_USE_MOUSE_SIM           = False         # True = 鼠标模拟触控 (无触控硬件时调试)
TOUCH_YAW_SENSITIVITY         = 180.0         # 整屏横扫 = 180° Yaw (>1=更灵敏)
TOUCH_PITCH_SENSITIVITY       = 180.0         # 整屏上下 = 180° tilt (>1=更灵敏)
TOUCH_ROLL_SENSITIVITY        = 0.25          # 双指旋转角度映射倍率 (>1=更灵敏)
TOUCH_TRANSLATE_SENS          = 3.0 / 20000.0 # 整屏滑动 = 3 单位平移 (>1=更灵敏)
TOUCH_SCALE_MIN               = 0.1           # 最小缩放因子
TOUCH_SCALE_MAX               = 5.0           # 最大缩放因子
TOUCH_CALLBACK_THROTTLE_MS    = 33            # 回调节流 (~30 Hz)
TOUCH_PINCH_SENSITIVITY       = 0.25          # 双指缩放灵敏度 (1.0=原始, <1=更不敏感)
TOUCH_Z_SPACING_SENSITIVITY   = 3.0           # 三指上下拉满整屏 → z 间距放大 (1.0 + 此值) 倍
TOUCH_PROTECTION_DEFAULT      = False         # 启动时默认启用触控保护全屏窗口

# ── 触控点角度偏移 (theta offset) ──
# 触控点的 theta 为触控位置占屏幕总宽度的比例计算得到，
# 加上此偏移后为最终的触控点方位角 (度)。
# 0° = 右侧, 90° = 前方, 180° = 左侧, 270° = 后方
TOUCH_THETA_OFFSET            = (0, 360, 135)         # (min, max, default) 角度偏移 (度)

# ── 触控同步开关 (每个滑条独立控制触控是否可修改) ──
TOUCH_SYNC_SCALE_DEFAULT    = True    # 触控同步 → scale 滑条
TOUCH_SYNC_ROT_X_DEFAULT    = True    # 触控同步 → rot_x (Roll) 滑条 — 单指tilt分量
TOUCH_SYNC_ROT_Y_DEFAULT    = True    # 触控同步 → rot_y (Pitch) 滑条
TOUCH_SYNC_ROT_Z_DEFAULT    = True    # 触控同步 → rot_z (Yaw) 滑条
TOUCH_SYNC_OFF_X_DEFAULT    = False   # 触控同步 → off_x 滑条
TOUCH_SYNC_OFF_Y_DEFAULT    = False   # 触控同步 → off_y 滑条
TOUCH_SYNC_OFF_Z_DEFAULT    = True    # 触控同步 → off_z 滑条
TOUCH_SYNC_Z_SPACING_DEFAULT = True   # 触控同步 → z_spacing 滑条 (三指手势)

# ═══════════════════════════════════════════════════════════════════════════
# 14B. 体素化引擎 (Open3DVoxelizer / TextVoxelizer)
# ═══════════════════════════════════════════════════════════════════════════

# ── Open3D 体素化 ──
VOXELIZER_VOXEL_SIZE_MIN    = 0.5           # 最小体素尺寸
VOXELIZER_VOXEL_SIZE_MAX    = 3.0           # 最大体素尺寸
VOXELIZER_SURFACE_SAMPLES_MIN = 5000        # 表面采样最少点数
VOXELIZER_SURFACE_SAMPLES_MAX = 500000      # 表面采样最多点数
VOXELIZER_SURFACE_BASE      = 200000        # 表面采样基数 (除以 voxel_size²)
VOXELIZER_DEFAULT_COLOR     = 180           # 默认顶点色 (uint8 灰)

# ── 线框 ──
VOXELIZER_WIREFRAME_MIN_SAMPLES = 500       # 线框最低采样点数
VOXELIZER_WIREFRAME_TINY_EDGE_RATIO = 0.02  # 极短边判定: < 中位数 * 此值
VOXELIZER_WIREFRAME_EDGE_SPACING_MIN = 0.1  # 最小边间距

# ── 实体填充 ──
VOXELIZER_SOLID_FILL_DEPTH_THRESHOLD = 3    # 填充时地表/深层分界线

# ── 顶点模式 ──
VOXELIZER_VERTEX_VOXEL_SIZE_MERGE = 1.0     # 顶点去重阈值 (> 1.0 时合并)

# ── 透明检测 ──
VOXELIZER_ALPHA_THRESHOLD    = 128          # alpha < 此值 → 透明部件跳过

# ── 动画 ──
VOXELIZER_ANIM_DEFAULT_FPS   = 15.0         # 动画体素化默认 FPS

# ── 文字体素化 ──
TEXT_VOXELIZER_PIXEL_THRESHOLD = 64         # 位图像素亮度阈值 (> 此值视为文字)

# ═══════════════════════════════════════════════════════════════════════════
# 15. 颜色处理
# ═══════════════════════════════════════════════════════════════════════════

# ── 暗色提亮 ──
COLOR_DARK_THRESHOLD         = 32           # R/G/B 低于此值视为暗色
COLOR_DARK_BOOST             = 32           # 暗色提升到的最小值

# ── RGB332 ──
RGB332_BLACK_REPLACE         = 0x04         # 纯黑体素替换为此值 (避免 invisible)

# ═══════════════════════════════════════════════════════════════════════════
# 16. 防抖 + 定时
# ═══════════════════════════════════════════════════════════════════════════

DEBOUNCE_MODEL_MS            = 500           # 模型参数变化 → 重体素化延迟 (毫秒)
DEBOUNCE_TEXT_MS             = 500           # 文字输入 → 重渲染延迟 (毫秒)
AUTO_LOAD_DELAY_MS           = 200           # 加载完成 → 自动体素化延迟 (毫秒)
AUTO_SEND_DELAY_MS           = 300           # 体素化完成 → 自动发送延迟 (毫秒)

# ═══════════════════════════════════════════════════════════════════════════
# 17. 树莓派共享内存布局
# ═══════════════════════════════════════════════════════════════════════════

# /dev/shm/vortex_double_buffer 布局:
#   [page0: 64*64*64 bytes] [page1: 64*64*64 bytes] [active_page: 8 bytes]
SHM_VOXEL_COUNT   = VOXELS_X * VOXELS_Y * VOXELS_Z    # 单页体素数 = 262144
SHM_BUFFER_SIZE   = SHM_VOXEL_COUNT * 2 + 8           # 总大小 = 524296

# ═══════════════════════════════════════════════════════════════════════════
# 18. 字体 (Matplotlib / PIL)
# ═══════════════════════════════════════════════════════════════════════════

# ── Matplotlib 中文字体候选列表 ──
MPL_CHINESE_FONT_CANDIDATES = [
    'Microsoft YaHei', 'SimHei', 'KaiTi', 'FangSong',
    'SimSun', 'NSimSun', 'STSong', 'STKaiti', 'Noto Sans CJK SC',
]

# ── PIL 中文字体候选列表 ──
PIL_FONT_DIRS = []  # 动态填充
PIL_FONT_CANDIDATES = [
    "msyh.ttc", "msyhbd.ttc",       # 微软雅黑
    "simhei.ttf",                    # 黑体
    "simsun.ttc",                    # 宋体
    "STKAITI.TTF",                  # 华文楷体
    "NotoSansCJK-Regular.ttc",
    "wqy-microhei.ttc",
    "Arial.ttf", "arial.ttf",
    "DejaVuSans.ttf",
]

# ═══════════════════════════════════════════════════════════════════════════
# 19. 依赖检测标志 (运行时设置)
# ═══════════════════════════════════════════════════════════════════════════

# 这些值在运行时由主文件根据实际导入情况设置
# 配置文件仅提供占位符，方便外部代码引用
HAS_TRIMESH     = False
HAS_O3D         = False
HAS_MPL         = False
HAS_SSH         = False
HAS_SERIAL      = False
HAS_ANIM_VIEWER = False

# ═══════════════════════════════════════════════════════════════════════════
# 便捷函数：获取滑块默认值
# ═══════════════════════════════════════════════════════════════════════════

def get_slider_defaults_model():
    """返回模型模式所有滑块的 (key, default_value) 字典."""
    return {
        'scale':     MODEL_SCALE[2],
        'margin':    MODEL_MARGIN[2],
        'rot_x':     MODEL_ROT_X[2],
        'rot_y':     MODEL_ROT_Y[2],
        'rot_z':     MODEL_ROT_Z[2],
        'off_x':     MODEL_OFFSET_X[2],
        'off_y':     MODEL_OFFSET_Y[2],
        'off_z':     MODEL_OFFSET_Z[2],
        'voxel_size': MODEL_DEFAULT_VOXEL_SIZE,
        'edge_sp':   MODEL_EDGE_SPACING[2],
        'edge_pct':  MODEL_EDGE_PCT[2],
        'z_spacing': MODEL_Z_SPACING[2],
    }

def get_slider_defaults_anim():
    """返回动画模式所有滑块的 (key, default_value) 字典."""
    return {
        'anim_tx':    ANIM_TRANSFORM_RANGE[2],
        'anim_ty':    ANIM_TRANSFORM_RANGE[2],
        'anim_tz':    ANIM_TRANSFORM_RANGE[2],
        'anim_yaw':   ANIM_ROT_RANGE[2],
        'anim_pitch': ANIM_PITCH_DEFAULT,
        'anim_roll':  ANIM_ROT_RANGE[2],
        'anim_disp':  ANIM_DISP_PTS[2],
        'anim_range': ANIM_RANGE[2],
        'anim_scale': ANIM_SEND_SCALE[2],
    }

def get_slider_defaults_face():
    """返回人脸深度模式所有滑块的 (name, default_value) 字典."""
    return {s[0].lower(): s[3] for s in FACE_SLIDERS}


def get_slider_defaults_multi():
    """返回多模型轮播模式所有滑块的 (key, default_value) 字典."""
    return {
        'multi_scale':      MULTI_SCALE[2],
        'multi_rot_x':      MULTI_ROT_X[2],
        'multi_rot_y':      MULTI_ROT_Y[2],
        'multi_rot_z':      MULTI_ROT_Z[2],
        'multi_off_x':      MULTI_OFFSET_X[2],
        'multi_off_y':      MULTI_OFFSET_Y[2],
        'multi_off_z':      MULTI_OFFSET_Z[2],
        'multi_voxel_size': MULTI_VOXEL_SIZE[2],
        'multi_dwell':      MULTI_DWELL[2],
    }


# ═══════════════════════════════════════════════════════════════════════════
# 打印当前配置 (调试用)
# ═══════════════════════════════════════════════════════════════════════════

def print_config():
    """打印所有配置项的当前值."""
    print("=" * 60)
    print("LUMORA Studio Configuration")
    print("=" * 60)
    print(f"Grid:    {VOXELS_X}x{VOXELS_Y}x{VOXELS_Z}")
    print(f"TCP:     {DEFAULT_HOST}:{DEFAULT_PORT}")
    print(f"SSH:     {DEFAULT_SSH_USER}@{DEFAULT_SSH_HOST}:{DEFAULT_SSH_PORT}")
    print(f"Serial:  {DEFAULT_SERIAL_PORT} @ {DEFAULT_SERIAL_BAUD}bps")
    print(f"Window:  {GUI_WINDOW_SIZE[0]}x{GUI_WINDOW_SIZE[1]}")
    print(f"Model:   mode={MODEL_DEFAULT_MODE}, voxel_size={MODEL_DEFAULT_VOXEL_SIZE}")
    print(f"Text:    '{TEXT_DEFAULT_STRING}', size={TEXT_FONT_SIZE[2]}px, speed={TEXT_SCROLL_SPEED[2]}")
    print(f"Face:    source={FACE_SOURCE_DEFAULT}, crop={FACE_CROP_DEFAULT}")
    print(f"Anim:    fps={ANIM_DEFAULT_SPEED_FPS}, loop={ANIM_LOOP_MODE}")
    print("=" * 60)


if __name__ == '__main__':
    print_config()
