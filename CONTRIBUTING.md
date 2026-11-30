# 贡献指南

先说结论：**任何规模的贡献都欢迎**，包括改一个错别字、报告一个灯不亮的现象、
或者发一张你做的 LUMORA 照片。

[← 回到 README](README.md)

---

## 目录

- [可以贡献什么](#可以贡献什么)
- [开发环境](#开发环境)
- [代码结构](#代码结构)
- [测试与风格](#测试与风格)
- [提交规范](#提交规范)
- [PR 检查清单](#pr-检查清单)
- [硬件贡献](#硬件贡献)
- [协议变更](#协议变更)
- [不要提交什么](#不要提交什么)
- [行为准则](#行为准则)

---

## 可以贡献什么

| 类型 | 例子 | 需要的材料 |
|------|------|-----------|
| Bug 报告 | 「60 rpm 以上画面撕裂」 | 复现步骤、日志、硬件配置 |
| 文档 | 修正命令、补一张接线图 | 直接 PR |
| 新面板配置 | 你的 64×64 面板扫描方式不同 | gadget 头文件 + 实测时序 |
| 新内容源 | 音频可视化、Web 客户端、Unity | 遵守 [协议](docs/protocol.md) |
| 性能优化 | 体素化提速、gzip 替代方案 | 基准数据（前后对比） |
| 翻译 | 英文/日文文档 | 保持链接有效 |
| 硬件改进 | 更好的动平衡结构、散热风道 | STEP + STL，见下文许可 |

不确定从哪开始？看 [Roadmap](README.md#roadmap) 或开一个
[Feature request](https://github.com/Jake-Ranch/LUMORA/issues/new/choose)。

---

## 开发环境

```bash
git clone https://github.com/Jake-Ranch/LUMORA.git
cd LUMORA

# Python 3.10–3.12
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate

pip install -r host/requirements.txt          # 完整依赖（含 Open3D）
pip install -r host/requirements-dev.txt      # pytest + ruff
```

树莓派 / Linux 上的接收器测试：

```bash
sudo apt install -y python3-numpy python3-serial
python -m pytest -q pi/tests
```

固件（需要 Linux + gcc + cmake）：

```bash
cd firmware
cmake -S . -B build -DMULTIVOX_GADGET=vortex -DMULTIVOX_BUILD_SIMULATOR=OFF
cmake --build build --target vortex -j4
```

---

## 代码结构

| 目录 | 职责 | 改动注意 |
|------|------|----------|
| `host/core/` | 协议、颜色、网络发送 | 改协议要同步 `pi/`、`firmware/` 与文档 |
| `host/engine/` | 体素化、动画、深度、医学 | 保持懒加载，不要 import GUI |
| `host/modes/` | 每个模式的 UI 与事件 | 必须实现 `build_panel/get_send_points/cleanup` |
| `host/preview/` | matplotlib / 快速光栅化 | 预览点数上限可配置 |
| `pi/` | 接收器与工具 | 只用标准库 + numpy/pyserial |
| `firmware/` | C 驱动 | 改动必须能编译、且不破坏上游 gadget |
| `hardware/` | CAD 与结构文档 | 见「硬件贡献」 |
| `docs/` | 文档 | 链接用仓库相对路径 |

---

## 测试与风格

提交前必须通过：

```bash
python -m ruff check host pi
python -m pytest -q host/tests pi/tests
```

- 新增功能请同时加测试（`host/tests/` 或 `pi/tests/`）；
- 涉及共享内存/翻页的改动，必须在 Linux 上跑（Windows 会 skip）；
- 固件改动至少保证 `cmake --build build --target vortex` 通过；
- 风格：4 空格缩进、`snake_case` 函数、`PascalCase` 类；
  ruff 目前只强制「正确性」规则（语法、未定义名、控制流），不强制排版。

---

## 提交规范

Commit message 用英文或中文都可以，建议一行说清「改了什么」：

```
fix(pi): release mmap before closing to avoid BufferError
feat(host): add audio-reactive mode
docs: document HUB75 wiring for 1/32 scan panels
```

一个 PR 尽量只做一件事。大改动请先开 issue 讨论，避免白写。

---

## PR 检查清单

- [ ] 关联了 issue（如适用）
- [ ] `ruff check` 与 `pytest` 通过
- [ ] 新增行为有测试或文档
- [ ] 没有提交密码、密钥、私网地址、个人信息
- [ ] 没有提交第三方模型/游戏资源/数据集
- [ ] 如果改了协议，同步更新了 `docs/protocol.md` 与三个实现
- [ ] 如果改了硬件，同步更新了 `hardware/README.md` 的尺寸/文件表

---

## 硬件贡献

- 同时提供 **STEP** 和 **STL**，文件名用 `hardware/cad/README.md` 的约定；
- 说明改了什么、为什么、是否影响动平衡/重心；
- 硬件文件以 **CERN-OHL-S-2.0** 提交（与现有目录一致）；
- 打印参数变化请更新 `hardware/printing.md`；
- 附上实物照片/视频会大大提高合并速度。

---

## 协议变更

协议是三个实现共享的契约，改动门槛最高：

1. 先开 issue 说明动机与兼容性影响；
2. 新字段必须向后兼容（接收端忽略未知字段）；
3. 魔数不复用；
4. 更新 [docs/protocol.md](docs/protocol.md)、`host/core/protocol.py`、
   `pi/lumora_receiver.py` 和测试向量；
5. 破坏性变更需要提升 `version` 并在 CHANGELOG 里标注。

---

## 不要提交什么

- 密码、API key、SSH 私钥、`.env`；
- 真实姓名、电话、住址、学校/公司内网 IP、个人邮箱（用 GitHub noreply）；
- 从网上下载的 3D 模型、贴图、CT 数据、游戏资源；
- 商业软件安装包、破解工具、注册码；
- 体积极大的二进制（> 20 MB 请先讨论）。

仓库的 CI 不做秘密扫描，所以**第一道防线是你自己的 `git diff`**。

---

## 行为准则

参与本项目即表示同意 [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)。
技术分歧可以争论，人身攻击不行。
