# 无限歌词 WuxianLyric v3.0.0 · 跨平台统一桌面端（Linux + Windows）

> **「三形态同开 · 弹幕式显示区域 · 懒人零折腾体验 · 纯插件化乐友广场」**
>
> 🌐 官方发布页与下载：https://aiwuxian.cc/app/  
> 💬 问题反馈直通车：https://aiwuxian.cc/app/#/feedback  
> 📦 源码仓库：https://github.com/325pro/LimbusLyric-Plus  
> 📄 开源协议：GPL-3.0-or-later

---

## 1. v3.0.0 跨平台统一架构（Windows + Linux）

`desktop/` 是无限歌词 **v3.0.0** 全新重写的跨平台桌面统一核心，基于 **Python 3.10+ / PySide6 (Qt6)** 构建，彻底告别历史单平台脚本包袱，实现 **Linux 与 Windows 双端共享核心引擎、体验高度一致**：

### 核心能力一览
- **三形态悬浮歌词严格隔离同开**：
  - **3D 艺术悬浮提词（`teleprompter`）**：完整移植 8 种入场 / 10 种退场动效引擎、逐字柔光扫色、倾斜透视与 **弹幕式显示区域（Display Area）**（支持 `1/4 屏` / `半屏` / `3/4 屏` / `全屏` 预设、顶部/居中/底部锚点与自由范围滑块，调节时实时弹出 2.4 秒半透明范围引导框）。
  - **经典桌面歌词（`desktop_bar`）**：毛玻璃 / 柔光 / 纯字三套底板、6 种转场动效、智能平衡换行与 **锁定后双击快捷解锁**。
  - **顶部灵动岛（`dynamic_island`）**：专辑封面淡入切换、逐字流光扫色、自定义宽高与 **鼠标移入自动隐藏避让**。
  - 三种形态支持任意 **1 / 2 / 3 种同时开启**，各自的「双语 / 仅原文 / 仅译文」设置完全隔离、互不干扰。
- **双模播放器接入（普通模式 + ✦ 超级模式）**：
  - **普通模式**：Linux 通过纯 Python `jeepney` 直连 D-Bus **MPRIS2**（原生支持 Spotify、YesPlayMusic、网易云音乐、QQ音乐、FeelUOwn、Cider、LX Music、Strawberry、Elisa、mpv、VLC、Firefox / Chromium 等）；Windows 使用原生 **GSMTC**。
  - **✦ 超级模式**：自动探测本机 **SPlayer-Next** 外部 API（默认端口 `14558`）与桥接端口（`14568`），实现毫秒级时间轴同步与无损逐字/双语歌词联动。
- **纯插件化「无限乐友广场」**：未安装社区插件时 **零后台社区联网**；内置 PyQt5 → PySide6 轻量兼容层（`plugins/qt_compat.py`），按需下载、HTTPS + SHA-256 严格校验、一键安装与卸载。
- **安全更新与一键带日志反馈**：内置 SHA-256 校验更新器（Linux AppImage 原子替换 / Windows 安装包），以及自动附带今日脱敏日志（`wuxian_YYYY-MM-DD.log`）的免登录反馈弹窗，内置代理断开自动直连兜底（`ProxyError` 单次直连重试）。

### 模块分层结构

```text
desktop/
├── pyproject.toml                       # 统一包元数据与入口 wuxian-lyric
├── native/
│   └── wayland_layershell/              # 可选 C++17 原生桥接（LayerShellQt + wayland-client）
│       ├── CMakeLists.txt               # 编译产出 libwuxian_layershell.so
│       └── wuxian_layershell.cpp        # Wayland LayerOverlay + 零输入区域点击穿透
├── wuxian_lyric/
│   ├── app.py / main_window.py          # 应用主入口、托盘菜单与统一控制面板
│   ├── models.py / config.py            # 强类型模型与原子读写配置（UTF-8 BOM 容错）
│   ├── version.py / network.py          # 版本通道、代理兜底与 SSRF 防护封面下载
│   ├── logging_util.py                  # 按日诊断日志、噪声折叠、脱敏与 GZIP 打包
│   ├── core/                            # 歌词解析（LRC/YRC/QRC/TTML）、播放时钟与词源链
│   ├── overlays/                        # 三形态渲染、Display Area 几何与 8/10 动效引擎
│   ├── platform/                        # OS 隔离层（base.py / linux_mpris / linux_overlay / win32）
│   ├── plugins/                         # 可选乐友广场插件管理 + PyQt5->PySide6 兼容层
│   ├── updater/                         # 跨平台 SHA-256 校验自动更新器
│   └── ui/                              # 主题预设（八芒星暗夜封面等）、引导与弹窗组件
└── scripts/
    ├── vm_bootstrap_linux.sh            # Fedora 45 KDE / Ubuntu 24.04 VM 懒人一键初始化
    └── vm_smoke_check.py                # 实机 / 无头全链路烟雾自检与截图脚本
```

---

## 2. Linux 懒人安装方式（零折腾上手）

### 方式一：单文件 AppImage（推荐，全发行版开箱即用）

适合 Fedora、Ubuntu、Debian、openSUSE、Arch 等几乎所有主流 x86_64 发行版，无需配置 Python 或手动装依赖：

1. 前往 **[官方发布页](https://aiwuxian.cc/app/)** 或 **[GitHub Releases](https://github.com/325pro/LimbusLyric-Plus/releases/latest)** 下载 `WuxianLyric-3.0.0-x86_64.AppImage`。
2. 赋予执行权限并直接双击（或终端运行）：
   ```bash
   chmod +x WuxianLyric-3.0.0-x86_64.AppImage
   ./WuxianLyric-3.0.0-x86_64.AppImage
   ```
3. 首次启动会自动弹出 **Linux 懒人欢迎向导**：
   - 点击 **「一键添加到应用菜单与桌面图标」** 即可像原生软件一样在开始菜单与桌面启动；
   - 点击 **「开启开机自动启动」** 即可自动写入 `~/.config/autostart/`；
   - 后续版本更新支持应用内 **AppImage 原子原地更新**。

> **Ubuntu 24.04 提示**：若双击 AppImage 提示缺少 FUSE，请安装 `sudo apt install libfuse2t64`（或使用 `--appimage-extract-and-run` 运行）。

---

### 方式二：一行命令 curl 懒人安装器

希望自动下载最新 AppImage、完成 SHA-256 校验并自动配置桌面快捷方式与命令行启动器的用户，可直接执行：

```bash
curl -fsSL https://aiwuxian.cc/app/install_linux.sh | bash
```

安装完成后可直接在应用菜单搜索 **「无限歌词 WuxianLyric」** 或在终端输入 `wuxian-lyric` 启动。

---

### 方式三：Arch Linux / Manjaro / EndeavourOS（AUR）

Arch 系用户可通过常用 AUR 助手一键安装预编译二进制包 `wuxianlyric-bin`：

```bash
# 使用 yay
yay -S wuxianlyric-bin

# 或使用 paru
paru -S wuxianlyric-bin
```

---

### 方式四：源码开发模式（Python 3.10+）

在 Fedora / Ubuntu 开发机或测试虚拟机中，一行脚本即可完成系统依赖、可选 `libwuxian_layershell.so`、`.venv-linux` 与桌面图标的全部配置：

```bash
cd desktop
bash scripts/vm_bootstrap_linux.sh
```

---

## 3. Linux 桌面环境兼容性矩阵

无限歌词会在启动时自动通过 `DesktopEnvironmentInfo` 检测发行版、显示服务（Wayland / X11）、桌面环境以及 `libwuxian_layershell.so` 状态，并选择最佳悬浮窗口策略：

| 会话类型 / 桌面环境 | 置顶叠加 | 鼠标点击穿透 | 三形态同开 | 截屏自动隐藏 | 实现机制与说明 |
| :--- | :---: | :---: | :---: | :---: | :--- |
| **X11**（KDE / GNOME on Xorg / XFCE / Cinnamon / MATE / LXQt / i3） | ✅ 完整 | ✅ 完整 | ✅ 完整 | ✅ 支持 | Qt6 无边框置顶 + `WindowTransparentForInput`，开箱即用、无需额外原生库 |
| **Wayland · KDE Plasma 6** | ✅ 完整 | ✅ 完整 | ✅ 完整 | ✅ 支持 | 原生 `libwuxian_layershell.so`（`LayerShellQt::Window::LayerOverlay` + `wl_surface` 零输入区域） |
| **Wayland · Hyprland / Sway / River / Labwc / Niri / Wayfire** | ✅ 完整 | ✅ 完整 | ✅ 完整 | ✅ 支持 | 原生 `wlr-layer-shell` 协议，全屏艺术字与顶部灵动岛原生锚定且无焦点抢占 |
| **Wayland · GNOME (Mutter)** | ⚠️ 受限降级 | ⚠️ 受限降级 | ✅ 可显示 | ✅ 支持 | **见下方 GNOME 说明**：自动优雅降级，不会崩溃 |
| **Windows 10 / 11** | ✅ 完整 | ✅ 完整 | ✅ 完整 | ✅ 原生排除 | Win32 `WS_EX_TRANSPARENT` + `SetWindowDisplayAffinity` + GSMTC / SPlayer-Next |

### 关于 GNOME Wayland（Mutter）的特别说明

GNOME 的默认合成器 **Mutter** 出于安全设计暂未实现 `wlr-layer-shell` 协议，因此第三方应用在 GNOME Wayland 会话下无法申请全局 Overlay 层级或完全的底层点击穿透：

1. **自动安全降级**：无限歌词检测到 GNOME Wayland（`gnome_wayland_limited = True`）后，会自动切换为标准透明无边框悬浮模式，并在首次启动的 Linux 欢迎向导中给出清晰提示，绝不会黑屏或闪退。
2. **想要完整全屏艺术字 + 零遮挡鼠标穿透？**
   - **方案 A（最省事）**：在系统登录界面右下角齿轮图标切换为 **「Ubuntu on Xorg / GNOME on Xorg」**，重新登录后即可获得完整 X11 鼠标穿透与全局置顶。
   - **方案 B（原生 Wayland 满血体验）**：使用 **KDE Plasma 6（如 Fedora KDE）** 或 **Hyprland / Sway** 等支持 `wlr-layer-shell` 的 Wayland 桌面环境。

> **提示**：在支持 `wlr-layer-shell` 的 Wayland 桌面下，如果未编译/未找到 `libwuxian_layershell.so`，程序同样会自动安全回退到标准 Qt 透明窗口；运行 `scripts/vm_bootstrap_linux.sh` 会自动检测系统头文件并编译生成 `wuxian_lyric/platform/libwuxian_layershell.so`。

---

## 4. 本地 VirtualBox 虚拟机验证工作流

为确保 Linux 端在 **Wayland (`wlr-layer-shell`)** 与 **GNOME / X11** 两种典型环境中都经过真实桌面验证，我们维护了两台标准 VirtualBox 测试虚拟机：

| 虚拟机名称 | 目标系统与桌面 | 验证重点 | 共享文件夹名 | 本地 SSH 转发端口 |
| :--- | :--- | :--- | :---: | :---: |
| **`WuxianLyric-Fedora-KDE`** | Fedora 45 KDE（Wayland） | `dnf` 依赖、`LayerShellQt6` 原生编译、KDE Plasma 6 穿透叠加、MPRIS2 | `wuxian_repo` | `127.0.0.1:2222` |
| **`WuxianLyric-Ubuntu-2404`** | Ubuntu 24.04 LTS（GNOME Wayland / Xorg） | `apt` 依赖、GNOME 优雅降级弹窗、Xorg 穿透模式、AppImage / 快捷方式 | `wuxian_repo` | `127.0.0.1:2223` |

### 步骤 1：在宿主机通过 SSH 连接或启动 VM

```bash
# 连接 Fedora 45 KDE 虚拟机
ssh -p 2222 <vm_user>@127.0.0.1

# 连接 Ubuntu 24.04 LTS 虚拟机
ssh -p 2223 <vm_user>@127.0.0.1
```

> 若 VirtualBox 自动挂载的共享文件夹位于 `/media/sf_wuxian_repo` 且提示权限不足，请先在 VM 内将当前用户加入 `vboxsf` 组并重新登录：
> ```bash
> sudo usermod -aG vboxsf "$USER"
> ```

### 步骤 2：一键初始化 VM 环境（幂等，可重复执行）

进入共享仓库中的 `desktop/` 目录运行懒人初始化脚本（自动识别 `dnf` / `apt`）：

```bash
cd /media/sf_wuxian_repo/desktop
bash scripts/vm_bootstrap_linux.sh
```

该脚本会自动完成以下 5 件事：
1. 自动读取 `/etc/os-release` 区分 **Fedora (`dnf`)** 与 **Ubuntu (`apt`)** 并安装 Qt6 / Wayland / layer-shell / CMake / Python / PulseAudio / D-Bus / OpenSSH 依赖；
2. 尝试在 `/tmp` 中编译 `native/wayland_layershell` 并输出 `wuxian_lyric/platform/libwuxian_layershell.so`（若某台 VM 缺少可选头文件则友好提示跳过，不中断流程）；
3. 创建 `.venv-linux`（若共享目录禁止符号链接则自动改用 `--copies` 或回退至 `~/.local/share/wuxian-lyric/.venv-linux`），优先使用清华 PyPI 镜像（失败自动回退官方源）安装 `PySide6-Essentials`、`requests`、`jeepney`、`pytest`；
4. 在应用菜单与 VM 桌面生成 **「无限歌词 WuxianLyric」** 图标与启动器，支持在 VM 桌面直接双击运行。

常用可选参数：
- `bash scripts/vm_bootstrap_linux.sh --skip-packages`：已装好系统包时跳过 `dnf`/`apt`，秒速重建或刷新；
- `bash scripts/vm_bootstrap_linux.sh --reinstall-venv`：强制重建 `.venv-linux`；
- `bash scripts/vm_bootstrap_linux.sh --skip-native`：跳过 C++ layer-shell 编译。

### 步骤 3：运行全链路烟雾自检（无头 SSH + 实机 GUI）

#### A. 无头自检（通过 SSH 远程快速验证，无需显示器）

```bash
QT_QPA_PLATFORM=offscreen .venv-linux/bin/python scripts/vm_smoke_check.py
```

#### B. 实机 GUI 5 秒可视化烟雾测试 + 自动截图（在 VM 桌面终端内执行）

```bash
# 会在真实 Wayland / X11 屏幕上循环演示 5 秒双语歌词：
# 3D 艺术提词 + 经典桌面歌词 + 顶部灵动岛 + Display Area 区域引导框
.venv-linux/bin/python scripts/vm_smoke_check.py --save-screenshots
```

若通过 SSH 触发实机桌面上的 GUI 自检，请附带对应会话环境变量：
```bash
# Fedora KDE (Wayland)
WAYLAND_DISPLAY=wayland-0 XDG_RUNTIME_DIR=/run/user/$(id -u) \
  .venv-linux/bin/python scripts/vm_smoke_check.py --save-screenshots

# Ubuntu Xorg (X11)
DISPLAY=:0 XDG_RUNTIME_DIR=/run/user/$(id -u) \
  .venv-linux/bin/python scripts/vm_smoke_check.py --save-screenshots
```

脚本执行完成后会：
- 输出清晰的 **人类可读 PASS / WARN / FAIL 摘要** 与结构化 **JSON 报告**（可通过 `--json-out /tmp/wuxian_vm_check/report.json` 保存）；
- 检测 `DesktopEnvironmentInfo`（发行版、X11/Wayland、DE、`libwuxian_layershell.so` 加载状态）；
- 检测 `jeepney` D-Bus 会话总线连通性并列出当前活跃的 **MPRIS2** 播放器；
- 非阻断式探测本机 **SPlayer-Next** 外部 API 端口（`14558`），未启动 SPlayer 时仅标记为 `not_running` 而不报错；
- 将可视化验收截图保存至 `/tmp/wuxian_vm_check/`，方便从宿主机 `scp` 拉回核验。

### 步骤 4：双击启动完整应用做交互体验测试

在 VM 桌面直接双击 **「无限歌词 WuxianLyric」** 图标（或执行 `~/.local/bin/wuxian-lyric-vm`），即可测试：
- Linux 首次欢迎向导、一键创建桌面图标与开机自启；
- 打开任意 Linux 音乐播放器（如浏览器音乐网页、mpv、Spotify、YesPlayMusic）观察 MPRIS2 自动搜词与三形态同开；
- 拖动「弹幕显示区域」预设与滑块观察屏幕引导框与实时重排。

---

## 5. 常见问题速查

- **Qt 报错 `Could not load the Qt platform plugin "xcb"`（Ubuntu 24.04）**：运行 `sudo apt install libxcb-cursor0 libegl1 libxkbcommon-x11-0`（`vm_bootstrap_linux.sh` 已自动包含）。
- **SSH 会话下 `jeepney` 提示找不到 D-Bus 会话总线**：SSH 登录默认没有图形会话的 `DBUS_SESSION_BUS_ADDRESS`，可设置 `export DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$(id -u)/bus"` 后再测。
- **使用共享目录无法运行 `.venv-linux/bin/python`**：检查输出日志，脚本会自动回退到 `~/.local/share/wuxian-lyric/.venv-linux/bin/python`，使用该路径或 `~/.local/bin/wuxian-lyric-vm` 即可。
- **提交问题与日志**：打开应用内「反馈与诊断」弹窗（默认附带今日脱敏日志），或访问 https://aiwuxian.cc/app/#/feedback 。
