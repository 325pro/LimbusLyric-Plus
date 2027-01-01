<div align="center">

<a href="https://aiwuxian.cc/app/">
  <img src="docs/assets/cover-banner.jpg" alt="无限歌词 WuxianLyric — 全平台免费开源 3D 悬浮歌词与灵动岛" width="100%" />
</a>

# 无限歌词 · WuxianLyric

**全平台免费开源 3D 透视悬浮艺术字歌词 & 灵动岛提词器（原巴士提词器 LimbusLyric+）**

> *「为了让更多人有免费的，更好的体验」*

[![Website](https://img.shields.io/badge/官方发布与在线预览-aiwuxian.cc%2Fapp-e3a7b3?style=flat-square&logo=googlechrome&logoColor=white)](https://aiwuxian.cc/app/)
[![Linux](https://img.shields.io/badge/Linux-v3.1.3%20正式版-8fe0b8?style=flat-square&logo=linux&logoColor=white)](https://github.com/325pro/WuxianLyric/releases/tag/v3.1.3)
[![Windows](https://img.shields.io/badge/Windows-v3.1.3%20正式版%20%7C%20x86%20强兼版-7fd4ff?style=flat-square&logo=windows&logoColor=white)](https://github.com/325pro/WuxianLyric/releases/tag/v3.1.3)
[![Edge Add-ons](https://img.shields.io/badge/Edge%20Add--ons-一键安装-087F8C?style=flat-square)](https://microsoftedge.microsoft.com/addons/detail/ohmjjfhccodhijipojpehdgdeieaelkk)
[![Android](https://img.shields.io/badge/Android-v1.7.2%20原生版-c5a6ff?style=flat-square&logo=android&logoColor=white)](https://github.com/325pro/WuxianLyric/releases/tag/android-v1.7.2)
[![License](https://img.shields.io/github/license/325pro/WuxianLyric?style=flat-square&color=f4cf8e)](LICENSE)
[![Stars](https://img.shields.io/github/stars/325pro/WuxianLyric?style=flat-square&color=yellow)](https://github.com/325pro/WuxianLyric/stargazers)

**简体中文** · [English](README_EN.md)

[✨ 视觉预览](#-视觉预览) · [🚀 快速下载](#-快速下载) · [💡 核心特性](#-核心特性) · [🎧 支持平台与播放器](#-支持平台与播放器) · [📦 仓库结构](#-仓库结构) · [🤝 反馈与共建](#-交流反馈与共建)

</div>

---

## ✨ 视觉预览

### 🎬 实机演示（3D 纵深环绕避让 + 顶部灵动岛 + SPlayer-Next 直连）

https://github.com/user-attachments/assets/00698058-d6c8-4fb4-9311-aee026a018fe

<div align="center">
  <img src="docs/assets/modes-showcase.jpg" alt="无限歌词三形态：3D 透视艺术提词 · 顶部灵动岛歌词 · 经典桌面歌词" width="100%" />
</div>

> 🌐 **免下载直接体验**：前往官方发布页 **[aiwuxian.cc/app](https://aiwuxian.cc/app/)** 即可在浏览器内实时体验 **PC 三态同开（含鼠标移入自动避让与截屏隐蔽模拟）** 以及 **手机挖孔屏灵动岛 / 3D 提词 / 经典桌面歌词** 的互动效果！

---

## 🚀 快速下载

| 平台 | 当前版本 | 推荐获取方式 | 亮点与说明 |
| :--- | :--- | :--- | :--- |
| **Windows** | **v3.1.3 正式版** | [官网下载](https://aiwuxian.cc/app/#/#pc) · [GitHub Releases](https://github.com/325pro/WuxianLyric/releases/tag/v3.1.3) · [更新公告](https://aiwuxian.cc/app/#/notice#latest-release) | 独立安装包与 SPlayer-Next AI 整合包。支持软件内直见测试版并手动一键原位升级。[测试与归档](https://aiwuxian.cc/app/#/beta) 提供测试版、v2.1.1 与 209 KB 32 位强兼版。 |
| **Linux** | **v3.1.3**（正式版） | [🐧 Linux 零基础安装说明](docs/LINUX_INSTALL_GUIDE.md)<br>[GitHub Releases](https://github.com/325pro/WuxianLyric/releases/tag/v3.1.3) | 原生 `.deb` / `.rpm` 双击安装（免 FUSE2）、Wayland 平铺 WM 防拉伸、网页听歌伴侣、软件内手动测试通道与复古极速模式（`--retro`） |
| **Android** | **v1.7.2**（原生版） | [官网下载中心](https://aiwuxian.cc/app/) · [GitHub Releases](https://github.com/325pro/WuxianLyric/releases/tag/android-v1.7.2) | Kotlin + Jetpack Compose 原生硬件加速悬浮窗，支持挖孔屏灵动岛、3D 艺术提词、智能换行桌面歌词与应用内同签名自更新 |

### ⚡ Linux 一行懒人安装（全发行版通用 · 自动校验 SHA-256）

```bash
# 推荐：安装完整「无限歌词 + SPlayer-Next AI 全家桶」（自动兜底无 libfuse2 并创建双菜单图标）
f=$(mktemp) && code=$(curl -q -fsS --proto '=https' -w '%{http_code}' -o "$f" https://aiwuxian.cc/app/install_lazy.sh) && [ "$code" = 200 ] && bash "$f" --bundle; rm -f "$f"
```

<details>
<summary><b>展开更多 Linux 命令（仅单提词器 / 卸载）</b></summary>

```bash
# 仅安装「无限歌词」单提词器（配合你现有的 Spotify / go-musicfox / 网易云 / YesPlayMusic 等）
f=$(mktemp) && code=$(curl -q -fsS --proto '=https' -w '%{http_code}' -o "$f" https://aiwuxian.cc/app/install_lazy.sh) && [ "$code" = 200 ] && bash "$f"; rm -f "$f"

# 一键干净卸载（保留设置；彻底清除配置请追加 --purge）
f=$(mktemp) && code=$(curl -q -fsS --proto '=https' -w '%{http_code}' -o "$f" https://aiwuxian.cc/app/install_lazy.sh) && [ "$code" = 200 ] && bash "$f" --uninstall; rm -f "$f"
```

更多 `.deb` / `.rpm` 双击安装、Arch/CachyOS 原生编译与排障指引，请查看 **[🐧 Linux 零基础安装说明](docs/LINUX_INSTALL_GUIDE.md)**。

</details>

---

## 💡 核心特性

- **🌐 网页听歌伴侣（Chrome / Edge / Firefox 扩展 + 油猴脚本）**
  - **Edge 用户**可[从 Microsoft Edge 扩展商店一键安装「网页听歌伴侣」](https://microsoftedge.microsoft.com/addons/detail/ohmjjfhccodhijipojpehdgdeieaelkk)，确认添加即可，无需手动解压或开启开发者模式。
  - 其他浏览器用户可在桌面端首页「连接与词源」打开「使用教程」，导出扩展或油猴脚本，任选一种安装。
  - 安装后，播放器选择「通用媒体会话」或「网页听歌伴侣」，刷新音乐页即可同步。
  - B 站、YouTube 和抖音视频可点右下角「🎵 无限歌词」开启。手书或二创视频可以手动指定原曲名。使用自建音乐库时，点扩展图标选择「接管当前网页」。

- **🎭 三形态悬浮歌词自由同开，互不干扰**
  - **3D 透视艺术提词**：经典巴士正立斜排 3D 纵深强化、立体字厚边与柔焦阴影，最高 **16 层精细景深**（远景自动 LOD 减负）；支持**围绕中心区域 3D 环绕**与独立避让框选，工作/追剧/打游戏不遮挡视线。
  - **顶部 / 挖孔屏灵动岛歌词**：自定义宽高、字号、4 套转场动效、逐字柔光扫色与专辑封面淡入；PC 端默认**鼠标移入自动隐身避让**，Android 端自动对齐前置摄像头挖孔并支持轻点展开播控。
  - **经典桌面歌词**：告别超长句省略号，智能平衡多行换行；PC 端提供毛玻璃 / 柔光 / 纯字三套底板与居中缩放；Android 端支持**锁定后双击快捷解锁**，空白区点击穿透。
  - **独立双语控制**：三种形态可各自独立设为「双语 / 仅正文 / 仅译文」，托盘右键一键开关。
- **⚡ 通用 GPU 硬件加速 & 原生 Linux Wayland**
  - v3.x 跨平台桌面核心支持标准 **OpenGL 2.0 / ES 2.0** 硬件加速（自动 / 60 / 30 FPS 帧率上限），全显卡广泛兼容并在异常环境自动无感回退 CPU。
  - 深度适配 Linux **X11（含 i3wm / bspwm）** 与 **原生 Wayland（`zwlr_layer_shell_v1`，适配 KDE Plasma 6 / Hyprland / Sway / Niri）**，Wayland AppImage 内置自包含一致 Qt6 运行时并附带 Arch/CachyOS `PKGBUILD.source`。
- **🎵 毫秒级直连 & AI 乐评双语扩展**
  - 搭配 **[SPlayer-Next](https://github.com/SPlayer-Dev/SPlayer-Next)** 开启「✦ 超级模式」毫秒级直连，附带 AI 乐评与无损 `.ttml` 双语歌词自动回传插件；同时完整支持系统媒体会话与四大混合词源。
- **🛡️ 细节防打扰与零打扰社区插件**
  - 支持 **0–300 秒自定义暂停自动隐藏**（柔和正弦淡出/浮现，设 `0` 秒即暂停即隐）、**截屏自动关词**（不影响 OBS 独立采集）、**跨平台全局单实例防多开**。
  - 可选插件化 **「无限乐友广场」**：默认未安装时零后台社区联网，按需下载并通过 SHA-256 校验，支持随时一键卸载。

---

## 🎧 支持平台与播放器

| 平台 | 系统 / 桌面环境 | 播放源接入方式 |
| :--- | :--- | :--- |
| **Windows** | Windows 10 / 11 | **SPlayer-Next 超级模式直连**、网易云音乐、QQ音乐、酷狗音乐、系统 GSMTC（Spotify / Apple Music / 浏览器等） |
| **Linux** | Ubuntu / Debian / Mint / Deepin / Fedora / openSUSE / Arch / CachyOS<br>X11（含 i3wm 等平铺 WM）· 原生 Wayland（KDE 6 / Hyprland / Sway / Niri）· GNOME | **SPlayer-Next 超级模式直连**、全量 **MPRIS2** 播放器（`go-musicfox` / Spotify / YesPlayMusic / 网易云 / 浏览器等，支持严格锁定与屏蔽视频播放器） |
| **Android** | Android 8.0+（Kotlin + Jetpack Compose） | 读取系统 `MediaSession`（无需破解音乐软件），适配网易云、QQ音乐、酷狗、Spotify、Apple Music、椒盐音乐等 + 四大混合词源 |

---

## 📋 近期版本亮点

- **`v3.1.3`（2027-01-01 · 静默稳定性更新 & 社区插件 `v1.5.2`）** 彻底修复部分歌曲歌词异常变小或看不见的三类根因（过滤 Windows 不可缩放点阵字体、清洗制表符/换行/软连字符并校验异常紧边界、自适应收敛较矮显示区随机倾角与经典巴士 3D 透视强度）；合入 PR #6（感谢 `@MRWind999`）并同步升级乐友广场插件至 `v1.5.2`，按 SPlayer 连接态分流、未连接秒回退；在「设置 → 版本更新」新增独立「🧪 测试版本通道」，正式版用户可直接查看最新测试版并手动一键校验原位升级（永不自动静默安装测试版）。[更新公告](https://aiwuxian.cc/app/#/notice#latest-release)
- **`v3.1.2`（2026-12-30 · 诚挚致歉与紧急热修）** 向近几天受到频繁热修与 Bug 困扰的每一位乐友诚恳道歉。恢复乐友广场 SPlayer-Next 超级模式 `14568` 直连播歌（无需开 MCP 即可一键收听，同步热更社区插件 `v1.5.1` 修复歌单整单连播）；彻底修复 Linux Wayland 平铺 WM（Hyprland / Niri / Sway）下 AI 乐评胶囊被拉成巨型红圆、顶部灵动岛/桌面条被拉成半屏黑方块的问题；完整保留 `v3.1.1` 老配置自动补迁与 Windows 播放器识别修复。[致歉公告与说明](https://aiwuxian.cc/app/#/notice#latest-release)
- **`v3.1.1`（2026-12-30 · Windows / Linux 紧急热修）** 向从 v2.x 升级的老用户郑重道歉。v3.1.0 漏迁了部分设置，Windows 安装包还遗漏了媒体组件。旧文件未被删除。直接升级或已装 v3.1.0 的用户启动新版后会自动补迁可读取的配置，恢复壁纸、配色、位置和歌词偏移。修复网易云、QQ 音乐、酷狗和 Spotify 检测、网易云暂停归零及旧整合包启动问题。[致歉公告与找回指南](https://aiwuxian.cc/app/#/notice#latest-release)
- **`v3.1.0`（2026-12-30 · Windows 与 Linux 正式版）** Windows 3.x 正式成为稳定主线，与 Linux 共享 Qt6 内核。内置 v2.1.1 无损迁移，继承字体、三态布局与配色、播放器绑定、AI 配置和本地歌词库。新增网页听歌伴侣与首页三步图文教程，修复三大国内词源。[升级指南](https://aiwuxian.cc/app/#/notice#latest-release) · [v2.1.1 归档](https://aiwuxian.cc/app/#/beta)
- **Android v1.7.2** 支持乐友广场原生歌单连播与已安装社区插件自动更新。
- **`v3.0.7`（2026-12-29 · Linux 正式版 & Windows 可选实验版 + 32 位强兼艺术提词升级）**：新增后台独立子进程**真显卡离屏性能实测**与自动轻量化降负（托盘 + 首页横幅通知，支持一键 **「⚡ 仍强行启用 GPU」**）、3D 艺术提词阴影缓存减负 75%；修复 **Linux X11 灵动岛展开鼠标下移即收起** 与 **高分屏 OpenGL2 灵动岛逐字扫光提前截断**；32 位纯 C **「强兼复古版」**（`209 KB`，实机私有内存 `3.31 MiB`）重磅新增全屏斜排 **艺术提词模式（`--art` / 托盘一键切换）**！
- **`v3.0.6`（2026-12-28 · Linux 正式版 & Windows 可选实验版 + 32 位强兼复古版）**：新增家电级 **「🕹️ 复古极速模式（`--retro`）」**（零显存纯 2D 直绘、每句 1 帧瞬切 0 FPS 休眠、4 MB 内存上限、480×320 小屏自适应、单帧提速高达 18.9×）与 Linux 显眼老硬件排障卡片；同步推出仅 **200 KB** 的纯 C 原生 32 位 **「强兼复古版」**（`legacy-win32/`，原生支持 Windows 7 32 位 / XP SP3 / Wine / 512MB 老机与带屏家电工控机）。
- **`v3.0.5`（2026-12-28 · Linux 正式版 & Windows 可选实验版）**：彻底根治 Linux 老显卡（如 ATI RV515）及 Arch 等滚动发行版启动 `Could not initialize GLX -> Aborted` 闪退——移除启动期共享 OpenGL 上下文并改为独立子进程隔离探测（`--probe-gpu`）、X11 无合成器提前短路，并统一清理 AppImage 中会冲突宿主 Mesa/LLVM 的旧版 `libstdc++` / `libX11` / `libxcb-glx` / `libexpat` / `libzstd` 运行库。
- **`v3.0.4`（2026-12-27 · Linux 正式版 & Windows 可选实验版）**：新增通用 OpenGL 2.0 / ES 2.0 硬件加速、全新「经典巴士 · 3D 纵深强化」与围绕中心区域 3D 环绕、修复 Arch / CachyOS Wayland Qt6 私有 API 跨版本加载问题（#1）、新增全局单实例防多开与三形态柔缓暂停自动隐藏。
- **`v2.1.1` / `Android v1.7.1`（2026-12-25 · 稳定正式版）**：品牌焕新为 **无限歌词（WuxianLyric）**，实现三态同开与严格译文隔离；Android 端新增挖孔屏灵动岛、桌面歌词锁定后双击快捷解锁与贴底零回弹渲染。

> 📖 查看全平台完整迭代历史：[**CHANGELOG.md**](CHANGELOG.md) · [**GitHub Releases**](https://github.com/325pro/WuxianLyric/releases)

---

## 📦 仓库结构

| 目录 | 说明 |
| :--- | :--- |
| `desktop/` | **跨平台桌面端统一核心（Linux v3.1.3 正式版 / Windows v3.1.3 正式版）**：Python + PySide6 / Qt6，含后台性能实测 OpenGL 2.0 GPU 加速与自动降负、家电级复古极速模式（`--retro`）、120Hz 三态悬浮引擎、经典巴士 3D 纵深环绕、MPRIS2 / GSMTC / SPlayer-Next 直连、原生 Wayland `zwlr_layer_shell_v1` C++ 桥接与全格式打包脚本。 |
| `legacy-win32/` | **纯 C99 原生 32 位「强兼复古版」（`WuxianLyric_Legacy_Win32_x86.exe`，209 KB）**：零外部运行库、Win32 GDI 单文件 EXE，支持 Windows 7 32 位 / XP SP3 / Wine / 512MB 老机与工控屏，内置经典歌词条与全屏倾斜**艺术提词模式（`--art`）**、SPlayer-Next、千千静听/Winamp/网易云等标题搜词、本地 LRC 与「本机强兼体检」。 |
| `android/` | **Android 原生版（v1.7.2）**：Kotlin + Jetpack Compose 硬件加速悬浮窗、三形态与独立双语、四大混合词源、自定义字体/底图、应用内带日志反馈与同签名原地更新。 |
| `pc-extension/` | **Windows v2.1.1 历史架构与配套插件**：三态同开悬浮引擎、托盘快捷控制、SPlayer-Next 毫秒级直连、AI 乐评与 `.ttml` 双语回传插件（`limbus-ai-assistant.js`）、截屏自动关词与 Inno Setup 打包脚本。 |
| `web-portal-react/` | **官方 React 发布、互动预览与乐友广场前端**：实时三态交互预览、全平台下载中心、免登录反馈页与「无限乐友广场」。 |
| `web-portal/` | **轻量零依赖后端服务**：带脱敏日志收集的反馈排障后端（`limbus_feedback_server.py`）与社区广场 API。 |
| `android-community-plugin/` | **Android 可选插件化「无限乐友广场」前端包**：按需下载、SHA-256 校验，默认零后台联网。 |
| `docs/` | **平台指南与视觉素材**：含 [🐧 Linux 零基础安装说明](docs/LINUX_INSTALL_GUIDE.md) 及仓库视觉资产。 |

<details>
<summary><b>🛠 本地构建说明（Android / 官网前端 / 反馈后端）</b></summary>

#### 构建 Android APK（JDK 17 + Android SDK API 35 + Gradle 8.11+）
```bash
cd android
# 在 android/local.properties 中配置 sdk.dir=<你的 Android SDK 路径>
gradle :app:testDebugUnitTest :app:lintVitalRelease :app:assembleRelease
```

#### 构建官网前端
```bash
cd web-portal-react
npm install
npx tsc --noEmit
npm run build
```

#### 运行零依赖 Web 反馈后端
```bash
python3 web-portal/limbus_feedback_server.py
```
首次运行会在数据目录自动生成随机 `admin_token.txt`，不依赖任何第三方库。

</details>

---

## 🤖 AI 辅助开发声明

本项目的大部分代码、架构重构、Android 原生端重写、AI 乐评与双语歌词插件以及官方发布/反馈网页，均在人工提出需求、实机体验测试与把关的指导下，**主要基于 AI 辅助开发（AI-Assisted Development）完成**：

- **Google Gemini（Antigravity）**：项目统筹拆解、Android 原生端重写、三态灵动岛与动效精修、发布与反馈站搭建及全链路验证；
- **OpenAI GPT / Codex**：Windows 桌面端扩展、渲染与置顶加固、UI 分层重构及插件开发。

我们选择完全公开说明开发方式，方便开发者评估代码风格、提交改进建议，或在此基础上继续二次创作。

---

## 🙏 致谢原项目与开源生态（Upstream Credits）

本项目的诞生离不开以下优秀开源项目，在此致以衷心感谢：

1. **[newnew114514/LimbusLyric](https://github.com/newnew114514/LimbusLyric/releases/latest)**（`GPL-3.0`）
   - 本项目 Windows 桌面端在其基础上进行二次扩展与体验优化，Android 原生端亦受其桌面艺术字视觉风格启发而从零编写。感谢原作者 `newnew114514` 的创意与开源贡献！
2. **[SPlayer-Dev/SPlayer-Next](https://github.com/SPlayer-Dev/SPlayer-Next)**（by `imsyy` / `SPlayer-Dev`，`AGPL-3.0`，官网：https://splayer-next.imsyy.top/）
   - 桌面端「✦ 超级模式」直连与全家桶整合包所搭配的开源音乐播放器。感谢 `SPlayer-Dev` 团队打造出如此精致且扩展性极佳的桌面播放器！
   - *说明：本开源仓库仅包含与之联动的外挂扩展脚本与一键启动工具，不包含 `SPlayer-Next` 的源码或二进制文件；整合包中仅原样附带其官方发行版与 `AGPL-3.0` 许可证文件。*

---

## 🤝 交流、反馈与共建

- **🐛 问题反馈 / ✨ 功能建议**：使用客户端内置「提交反馈」（自动附带脱敏排障日志）或提交 [GitHub Issue](https://github.com/325pro/WuxianLyric/issues/new/choose)
- **💬 桌搭晒图 / 预设交流**：欢迎前往 [GitHub Discussions](https://github.com/325pro/WuxianLyric/discussions) 或软件内可选「无限乐友广场」分享你的配色、字体与桌面效果
- **🤝 参与代码贡献**：请查阅 [CONTRIBUTING.md](CONTRIBUTING.md)

<div align="center">

[![Star History Chart](https://api.star-history.com/svg?repos=325pro/WuxianLyric&type=Date)](https://www.star-history.com/#325pro/WuxianLyric&Date)

</div>

---

## 📄 开源协议

本项目严格遵循 **[GNU General Public License v3.0 (GPL-3.0)](LICENSE)** 开源发布。如果你喜欢 **无限歌词 WuxianLyric**，欢迎点一颗 ⭐ **Star** 支持项目持续维护！
