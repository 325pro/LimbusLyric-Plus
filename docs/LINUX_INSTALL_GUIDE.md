# 🐧 无限歌词 WuxianLyric · Linux 零基础安装与使用指南（v3.0.8）

> 🌐 官方发布与下载中心：https://aiwuxian.cc/app/
> 📖 网页版安装指引（支持一键复制全部命令）：https://aiwuxian.cc/app/#/notice#linux-guide
> 🕹️ **老电脑 / 复古显卡（Intel GMA X3100 · ATI RV515 · 老旧双核）直达**：直接跳转下方 **[老硬件 / 复古本专属极速与排障指南](#-老硬件--复古本专属极速与排障指南intel-gma-x3100--ati-rv515--弱-cpu)**！

就算你是第一次使用 Linux、从未碰过终端命令，也可以跟着这份指南在 **1 分钟内** 完成安装并让双语悬浮歌词浮在屏幕上！

---

## 🧭 5 秒选对安装方式

| 你的系统 / 使用需求 | 最推荐的方式 | 为什么推荐？ |
| :--- | :--- | :--- |
| **想一步开 SPlayer 超级模式（推荐）** | **方式一：一行 `--bundle` 全家桶命令** | 自动下载整合包、校验 SHA-256、装好两款插件并建好双应用图标 |
| **Ubuntu / Linux Mint / Debian / Deepin** | **方式二：双击 `.deb` 安装包**（或方式一） | 零终端，像 Windows 一样双击安装，免 `libfuse2` |
| **Fedora / openSUSE** | **方式二：双击 `.rpm` 安装包**（或方式一） | 零终端、免 `libfuse2`，并内置原生 Wayland 点击穿透 |
| **Arch / Manjaro / NixOS / 其他发行版** | **方式一：一行懒人命令** | 自动识别 X11 / 原生 Wayland 与 `libfuse2` 环境 |
| **离线环境 / 想自己掌控目录** | **方式三：`.tar.gz` 整合包** 或 **方式四：`.AppImage`** | 解压即用或单文件随身带 |

---

## 🚀 方式一：一行懒人安装命令（最省心 · 全发行版通用）

### 零基础操作步骤

1. 按快捷键 **`Ctrl + Alt + T`** 打开终端（或在应用菜单搜索「终端 / Terminal / Konsole」）。
2. 复制下方对应的一行命令。
3. 在终端窗口里 **右键 → 粘贴**（或按 **`Ctrl + Shift + V`**），然后按 **回车（Enter）**。
4. 脚本会自动从官网 HTTPS 通道下载、校验 **SHA-256**、自动兜底无 `libfuse2` 环境，并帮你创建应用菜单与桌面图标。

### 1) 安装完整「SPlayer-Next AI 整合包」（推荐，含超级模式与双图标）

```bash
f=$(mktemp) && code=$(curl -q -fsS --proto '=https' -w '%{http_code}' -o "$f" https://aiwuxian.cc/app/install_lazy.sh) && [ "$code" = 200 ] && bash "$f" --bundle; rm -f "$f"
```

### 2) 仅安装「无限歌词」单提词器（配合你现有的网易云 / Spotify / 浏览器等）

```bash
f=$(mktemp) && code=$(curl -q -fsS --proto '=https' -w '%{http_code}' -o "$f" https://aiwuxian.cc/app/install_lazy.sh) && [ "$code" = 200 ] && bash "$f"; rm -f "$f"
```

### 3) 如果终端提示 `未找到 curl`（用系统自带的 `wget` 替代）

```bash
# 安装完整 SPlayer-Next AI 整合包
f=$(mktemp) && wget --no-config --max-redirect=0 --https-only -qO "$f" https://aiwuxian.cc/app/install_lazy.sh && bash "$f" --bundle; rm -f "$f"

# 或仅安装无限歌词单提词器
f=$(mktemp) && wget --no-config --max-redirect=0 --https-only -qO "$f" https://aiwuxian.cc/app/install_lazy.sh && bash "$f"; rm -f "$f"
```

*(也可以先装 `curl`：Ubuntu/Debian 运行 `sudo apt update && sudo apt install -y curl`，Fedora 运行 `sudo dnf install -y curl`，openSUSE 运行 `sudo zypper install -y curl`，Arch 运行 `sudo pacman -S curl`。)*

### 4) 一键干净卸载

```bash
# 卸载程序与菜单图标（默认保留你的设置、字体与本地歌词）
f=$(mktemp) && code=$(curl -q -fsS --proto '=https' -w '%{http_code}' -o "$f" https://aiwuxian.cc/app/install_lazy.sh) && [ "$code" = 200 ] && bash "$f" --uninstall; rm -f "$f"

# 如需连同个人配置、字体与本地歌词彻底清除，额外加上 --purge：
f=$(mktemp) && code=$(curl -q -fsS --proto '=https' -w '%{http_code}' -o "$f" https://aiwuxian.cc/app/install_lazy.sh) && [ "$code" = 200 ] && bash "$f" --uninstall --purge; rm -f "$f"
```

> 💡 **安全说明**：以上单行命令已显式禁用 `.curlrc`/`.wgetrc` 与未授权跳转、强制仅走 HTTPS、显式校验 HTTP 状态码为 `200`，并在脚本完整写入临时文件后才交由 `bash` 执行与自动清理。查看全部参数：
> `f=$(mktemp) && code=$(curl -q -fsS --proto '=https' -w '%{http_code}' -o "$f" https://aiwuxian.cc/app/install_lazy.sh) && [ "$code" = 200 ] && bash "$f" --help; rm -f "$f"`

---

## 📦 方式二：原生双击 `.deb` / `.rpm` 安装（零终端，免 FUSE2）

适合喜欢像 Windows 一样「下载 → 双击 → 点安装」的用户。系统安装包直接部署至 `/opt/wuxian-lyric` 并在 `/usr/bin/wuxian-lyric` 提供包装入口，**完全不依赖 `libfuse2`**，安装后直接从应用菜单找到「无限歌词」打开即可。

### Ubuntu / Linux Mint / Debian / Deepin（`.deb`）

1. 前往 [官网下载中心](https://aiwuxian.cc/app/#/#linux) 下载 `WuxianLyric_v3.0.8_amd64.deb`。
2. 在文件管理器中双击 `.deb` 文件，在弹出的软件中心里点击「安装」。
3. 若系统双击无反应，在安装包所在文件夹右键「在此处打开终端」，运行：

```bash
sudo apt install ./WuxianLyric_v3.0.8_amd64.deb
```

- **卸载**：

```bash
sudo apt remove wuxian-lyric
```

### Fedora（`.rpm`，内置原生 Wayland 穿透）

1. 前往 [官网下载中心](https://aiwuxian.cc/app/#/#linux) 下载 `WuxianLyric-3.0.8-1.x86_64.rpm`。
2. 双击 `.rpm` 文件点击「安装」；或在该目录打开终端运行：

```bash
sudo dnf install ./WuxianLyric-3.0.8-1.x86_64.rpm
```

- **卸载**：

```bash
sudo dnf remove wuxian-lyric
```

### openSUSE（`.rpm`，内置原生 Wayland 穿透）

1. 前往 [官网下载中心](https://aiwuxian.cc/app/#/#linux) 下载 `WuxianLyric-3.0.8-1.x86_64.rpm`。
2. 双击 `.rpm` 文件安装；或在该目录打开终端运行：

```bash
sudo zypper install ./WuxianLyric-3.0.8-1.x86_64.rpm
```

- **卸载**：

```bash
sudo zypper remove wuxian-lyric
```

---

## 🧰 方式三：离线 SPlayer-Next AI 整合包（`.tar.gz`）

整合包内包含 **SPlayer-Next Linux** + **无限歌词通用版 & 原生 Wayland 双版 AppImage** + **桥接与 AI 音乐助手插件**，适合想离线完整体验「✦ 超级模式」的用户：

1. 在官网下载中心展开「更多手动下载」，下载 `WuxianLyric_Linux_SPlayer_AI_v3.0.8.tar.gz`。
2. 右键解压（或终端运行 `tar -xzf WuxianLyric_Linux_SPlayer_AI_v3.0.8.tar.gz`）。
3. 进入解压后的目录，在终端执行：

```bash
./1-一键初始化并启动.sh
```

脚本会自动：
- 根据当前桌面环境自动选配通用版或原生 Wayland 版无限歌词；
- 写入 SPlayer 桥接与 AI 助手插件并开启本地 API（`127.0.0.1:14558`）；
- 生成自动兜底 `libfuse2` 的启动包装脚本并注册「SPlayer-Next（无限歌词整合）」与「无限歌词」双应用菜单图标。

目录内还附带两个维护脚本：
- `./2-修复连接与插件.sh`：升级或误删插件后一键重新修复连接；
- `./3-移除应用菜单图标.sh`：清理整合包注册的应用菜单快捷方式。

> 🛡️ **Electron 沙箱安全提示**：整合包默认保留 SPlayer-Next 的 Electron 沙箱安全保护；若在 **Ubuntu 24.04 AppArmor** 限制下遇到 SPlayer 无法启动，可按需使用环境变量放行启动：
> ```bash
> WUXIAN_SPLAYER_NO_SANDBOX=1 splayer-next-wuxian
> ```

---

## 📎 方式四：单提词器 `.AppImage`（绿色免安装单文件）

在官网下载中心展开「更多手动下载」可按需下载：
- **通用版** `WuxianLyric-v3.0.8-x86_64.AppImage`：兼容 X11 / i3wm / GNOME 与绝大多数发行版；
- **原生 Wayland 增强版** `WuxianLyric-v3.0.8-wayland-x86_64.AppImage`：内置 `zwlr_layer_shell_v1` 透明穿透支持，推荐 KDE Plasma 6 / Hyprland / Sway / Niri（需 `glibc >= 2.38`）。

### 赋予可执行权限并启动

- **图形界面**：右键 `.AppImage` →「属性」→「权限」→ 勾选「允许作为程序执行」，然后双击打开。
- **终端命令**：

```bash
chmod +x WuxianLyric-v3.0.8-*.AppImage
./WuxianLyric-v3.0.8-x86_64.AppImage
```

### Ubuntu 22.04 / 24.04 缺少 `libfuse2` 导致双击没反应？

Ubuntu 22.04+ 默认不再预装 FUSE 2，直接运行裸 `.AppImage` 可能静默退出。有两种解决方式：

1. **无需安装任何库（推荐）**：直接加环境变量启动即可：
   ```bash
   APPIMAGE_EXTRACT_AND_RUN=1 ./WuxianLyric-v3.0.8-x86_64.AppImage
   ```
   > 提示：通过**方式一（一行懒人命令）**或**方式二（`.deb` / `.rpm`）**安装后，以及在软件「设置」页点击「添加应用菜单与桌面图标」，系统已自动做好 FUSE2 兜底，无需手动输入！
2. **或补装 FUSE 2 运行库**：
   - Ubuntu 24.04：`sudo apt install libfuse2t64`
   - Ubuntu 22.04：`sudo apt install libfuse2`

---

## 🕹️ 老硬件 / 复古本专属极速与排障指南（Intel GMA X3100 · ATI RV515 · 弱 CPU）

如果你正在使用 **2006–2012 年的老笔记本、老台式机、上网本、树莓派或极简主机**（例如 ThinkPad T60 / X61 / T61、Intel GMA X3100、ATI RV515 / Mobility Radeon X1400、Core Duo / Core 2 Duo / Atom / Celeron 等），无限歌词内置了专门的 **「🕹️ 复古极速模式」** 与多项零闪退保底机制：

### 1. 一键开启「复古极速模式」（家电级极限节能）
- **图形界面**：打开无限歌词 → **「设置」页**（或首次弹出的 **Linux 欢迎助手**）→ 勾选 **「🕹️ 复古极速模式」**。
- **命令行直启**（老机器推荐直接加 `--retro`）：
  ```bash
  ./WuxianLyric-*.AppImage --retro
  ```
- **开启后做了哪些极致优化（无损覆盖，关闭即秒还原你原本的高画质与 GPU 配置）**：
  - **零显存纯 2D 直绘**：释放应用自身的 OpenGL FBO（零 VRAM 占用、完全不挑老显卡驱动）；
  - **每句仅绘 1 帧瞬切 + 0 FPS 休眠**：取消入场/退场/弹簧/波纹/渐变等逐帧动画，歌词行轮询降为 `120ms`（空闲 `250ms`、主面板 `1.0s`），播放期间几乎 **0% CPU**；
  - **极低内存 + 小屏适配**：立刻清空字形与阴影纹理缓存、将 Qt 图片缓存压至 `4 MB`、封面缓存仅留 `2` 首，并自动适配 `480×320` / `640×480` 等老旧小屏与嵌入式家电屏。

### 2. 老显卡 / X11 常见症状与一键解决命令

| 遇到的现象 | 原因 | 解决方法（直接复制执行） |
| :--- | :--- | :--- |
| **i3wm / X11 下歌词出现黑底，或开 `picom` 后卡顿/花屏** | 无合成器会黑底；默认 GLX 后端的 `picom` 在 GMA X3100 / RV515 上很吃显存 | 改用轻量 **XRender 后端**启动合成器：<br>`picom --backend xrender -b` |
| **老显卡 GLX 报错、闪烁、黑框，或想强制纯 CPU 稳跑** | 老驱动对 8-bit 透明 GLX 支持不完整 | 禁用 Qt X11 GL 插件并开启复古模式：<br>`QT_XCB_GL_INTEGRATION=none ./WuxianLyric-*.AppImage --retro` |
| **GLX 拿不到透明通道，想改试 EGL 硬件加速** | 部分 Mesa `r300` / `crocus` 驱动在 EGL 下透明配置更完整 | 强制切换 XCB EGL 通道启动：<br>`QT_XCB_GL_INTEGRATION=xcb_egl ./WuxianLyric-*.AppImage` |
| **想确认当前显卡是否成功走 OpenGL 2.0 硬件加速** | 可用隔离探测模式直接打印驱动与 FBO 能力 | 运行隔离自检（绝不卡死主程序）：<br>`./WuxianLyric-*.AppImage --probe-gpu` |
| **旧发行版或 Ubuntu 22.04+ 缺 `libfuse2` 双击无反应** | 系统未预装 FUSE 2 | 无需装库直接免 FUSE 运行：<br>`APPIMAGE_EXTRACT_AND_RUN=1 ./WuxianLyric-*.AppImage --retro` |

> 💡 **提示**：v3.0.7 启动后会自动在后台通过独立子进程实测显卡离屏绘制速度（绝不卡死主程序）；若发现老显卡性能不足（如 Intel GMA X3100 / ATI RV515），会自动启用智能轻量化优化并通过托盘与首页横幅通知你，你仍可随时一键 **「⚡ 仍强行启用 GPU」** 或 **「🕹️ 开启复古极速模式」**。

---

## 🖥️ 常见桌面环境贴士与排障 FAQ

### 1. KDE Plasma 6 / Hyprland / Sway / Niri（原生 Wayland）
- 推荐使用 **一行懒人命令**、**`.rpm` 包** 或 **Wayland 增强版 AppImage**，自动启用原生 `zwlr_layer_shell_v1` 全屏透明叠加与点击穿透，不抢前台窗口焦点；若桥接库在特定环境下不可用，v3.0.8 会自动回退至 XWayland 兼容运行而不闪退。
- **Arch / CachyOS 等滚动发行版原生编译推荐**：可直接拉取仓库后运行 `cd desktop/packaging/linux && makepkg -si -p PKGBUILD.source` 直接链接系统当前 Qt6 与 `layer-shell-qt`；或运行 `bash desktop/packaging/linux/rebuild_layershell_local.sh` 仅重建用户级桥接库至 `~/.local/lib/wuxian-lyric/`。
- **Hyprland 防截屏/录屏入镜规则**（写入 `~/.config/hypr/hyprland.conf`，软件「形态与显示」页亦可一键复制）：
  ```conf
  layerrule = noanim, ^(wuxian-teleprompter|wuxian-desktop-bar|wuxian-dynamic-island)$
  layerrule = noscreenshare, ^(wuxian-teleprompter|wuxian-desktop-bar|wuxian-dynamic-island)$
  ```

### 2. GNOME Wayland（Ubuntu / Fedora Workstation 默认桌面）
- GNOME Mutter 暂未实现 `wlr-layer-shell` 协议，程序会自动切换 XWayland 友好兼容模式平稳运行，不会崩溃。
- 如希望获得最佳透明置顶与穿透体验，建议在主界面按需开启「传统桌面歌词」或「顶部灵动岛」，或者在登录界面右下角齿轮选择「Ubuntu on Xorg」。

### 3. X11 与 i3wm / bspwm / awesome 等平铺窗口管理器
- 透明悬浮窗依赖 X11 合成器。如果歌词背后出现纯黑不透明底框，启动 `picom` 即可立刻恢复透明：
  ```bash
  picom -b
  ```
- 软件「设置」页会自动检测平铺 WM 与合成器状态，并提供一键复制 `i3` 浮动规则与 `picom` 防阴影规则。

### 4. 看视频时怎么防止误弹歌词？
- 在主界面「播放」页的「连接与词源」卡片中：
  - 默认选择 **「通用媒体会话（仅音乐 · 屏蔽视频/浏览器）」**，已自动屏蔽 Chrome/Firefox/Edge 与 VLC/mpv/Bilibili 等视频播放器；
  - 也可直接下拉严格锁定你常用的单个播放器（如 `SPlayer-Next`、`网易云音乐`、`QQ音乐`、`Spotify`）。

### 5. Ubuntu 24.04 下整合包中的 SPlayer-Next 打不开怎么办？
- 为保障安全，整合包默认保留 SPlayer-Next 的 Electron 沙箱保护。Ubuntu 24.04 开启了更严格的 AppArmor 非特权用户命名空间限制，可能导致 Electron 沙箱启动失败。
- 可按需显式加上环境变量启动 SPlayer-Next：
  ```bash
  WUXIAN_SPLAYER_NO_SANDBOX=1 splayer-next-wuxian
  # 若是从离线整合包目录首次拉起，也可：
  WUXIAN_SPLAYER_NO_SANDBOX=1 ./1-一键初始化并启动.sh
  ```

### 6. 找不到应用图标或系统托盘不显示？
- **图标未刷新**：运行 `update-desktop-database ~/.local/share/applications` 后重新打开应用菜单。
- **GNOME 托盘图标**：GNOME 桌面需启用 **AppIndicator and KStatusNotifierItem Support** 扩展方可显示右上角托盘图标；未开启时直接从应用菜单再次点击「无限歌词」也可唤回主窗口。

---

## 💬 遇到问题？一键提交反馈

无需折腾翻墙或找日志文件：
1. 点击无限歌词主界面右上角暖色高亮按钮 **「💬 提交反馈」**；
2. 弹窗会自动扫描发行版、会话类型（X11/Wayland）、QPA 与活跃播放器，并默认附带**今日脱敏排障日志**（支持发送前全文预览或取消勾选）；
3. 写下遇到的问题提交，即可直达开发者反馈箱！也可通过 [官网直连反馈页](https://aiwuxian.cc/app/#/feedback) 或 [GitHub Issues](https://github.com/325pro/WuxianLyric/issues) 联系我们。

听歌之余，也欢迎逛逛软件内置插件或网页版 **[✦ 巴士乐友广场](https://aiwuxian.cc/app/#/community)**，分享你在听的好歌与 Linux 桌面截图！
