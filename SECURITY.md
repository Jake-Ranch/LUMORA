# 安全策略

## 支持的版本

| 版本 | 安全更新 |
|------|----------|
| 1.0.x | ✅ |
| < 1.0 | ❌（未公开） |

## 报告漏洞

**不要**在公开 issue 里披露可利用的细节。请使用 GitHub 的私密报告：

> Security → Advisories → **Report a vulnerability**
> <https://github.com/Jake-Ranch/LUMORA/security/advisories/new>

请附上：

- 受影响的组件（`host/` / `pi/` / `firmware/`）与版本/commit；
- 复现步骤或 PoC；
- 影响评估（任意代码执行 / 拒绝服务 / 信息泄露）；
- 你希望公开的时间（默认 90 天）。

我们会在 7 天内确认收到，并在修复后于 CHANGELOG 与 advisory 中致谢
（除非你要求匿名）。

---

## 威胁模型

LUMORA 是一台**局域网内的展示设备**，不是面向公网的服务。设计上的假设：

| 假设 | 含义 |
|------|------|
| 网络可信 | 22104 端口**没有认证、没有加密**，任何能连上的人都能改显示内容 |
| 设备物理可控 | 接收器和驱动都以 root 运行，能 SSH 登录的人已拥有设备 |
| 内容源可信 | Studio 加载的模型/图片由用户自己提供，不做沙箱 |

### 已知的、按设计接受的风险

1. **协议无认证**：局域网内的任何人可以向 22104 发送帧，覆盖当前显示。
   不要把端口映射到公网；需要远程时用 VPN。
2. **接收器以 root 运行**：因为要写驱动创建的 `/dev/shm` 文件。
   这是权限模型的简化，不建议在同一台机器上跑其他不可信服务。
3. **SSH 密码可选**：Studio 默认留空（走密钥/agent）。如果你在
   `LUMORA_SSH_PASS` 里放密码，它会以环境变量形式存在于进程环境，
   同机其他进程可能读到。优先用密钥。
4. **模型解析**：trimesh/Open3D 解析不可信文件时存在历史 CVE 风险。
   只加载你信任的模型。

### 不在范围内

- 物理安全（旋转、电源、锂电池）——见 [hardware/README.md](hardware/README.md#安全须知)；
- 第三方依赖本身的漏洞——请直接报告给上游，我们会在依赖升级时跟进；
- 社会工程、物理接触攻击。

---

## 加固建议

```bash
# 只允许局域网访问 22104
sudo ufw allow from 192.168.0.0/16 to any port 22104 proto tcp

# 用密钥登录，禁用密码
# /etc/ssh/sshd_config: PasswordAuthentication no

# 给接收器单独的系统用户（进阶）
# 需要把 /dev/shm/vortex_double_buffer 的属主改给该用户
```

不要把 `.env`、`LUMORA_SSH_PASS`、私钥提交到仓库。仓库本身不含任何凭据。
