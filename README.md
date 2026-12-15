# LimbusLyric 巴士提词器 · 全平台增强版（Windows + Android）

全屏 3D 透视倾角悬浮艺术字歌词提词器：包含 **Windows 桌面增强扩展（SPlayer-Next 超级模式 + AI 乐评/双语歌词回传）**、**Android 原生悬浮提词 App（Kotlin + Jetpack Compose）** 以及 **全平台发布与反馈中心网页**。

> 🌐 **官方发布页与安装包下载**：https://aiwuxian.cc/app/

---

## 🤖 AI 辅助开发声明

本项目的大部分代码、架构重构、Android 原生端重写、AI 乐评与双语歌词插件以及官方发布/反馈网页，均在人工提出需求、体验测试与把关的指导下，**主要基于 AI 辅助开发（AI-Assisted Development）完成**：

- **Google Gemini（Antigravity）**：项目统筹拆解、Android 原生端重写、发布与反馈站搭建及全链路验证；
- **OpenAI GPT / Codex**：Windows 桌面端扩展、渲染与置顶加固、UI 分层重构及插件开发。

我们选择完全公开说明开发方式，并通过 Git `Co-authored-by` 标注 AI 共同作者，方便开发者评估代码风格、提交改进建议，或在此基础上继续二次创作。

---

## 🙏 致谢原项目与开源生态（Upstream Credits）

本项目的诞生离不开以下优秀开源项目，在此致以衷心感谢：

1. **[newnew114514/LimbusLyric](https://github.com/newnew114514/LimbusLyric/releases/latest)**（`GPL-3.0`）
   - 本项目 Windows 桌面端在其基础上进行二次扩展与体验优化，Android 原生端亦受其桌面艺术字视觉风格启发而从零编写。感谢原作者 `newnew114514` 的创意与开源贡献！
2. **[SPlayer-Dev/SPlayer-Next](https://github.com/SPlayer-Dev/SPlayer-Next)**（by `imsyy` / `SPlayer-Dev`，`AGPL-3.0`，官网：https://splayer-next.imsyy.top/）
   - Windows 端「✦ 超级模式」直连与全家桶整合包所搭配的开源音乐播放器。感谢 `SPlayer-Dev` 团队打造出如此精致且扩展性极佳的桌面播放器！
   - *说明：本开源仓库仅包含与之联动的外挂扩展脚本与一键启动工具，不包含 `SPlayer-Next` 的源码或二进制文件；Windows 整合包中仅原样附带其官方发行版与 `AGPL-3.0` 许可证文件。*

本项目严格遵循 **[GNU General Public License v3.0 (GPL-3.0)](LICENSE)** 协议开源。

---

## 📦 仓库结构

| 目录 | 说明 |
| :--- | :--- |
| `android/` | **Android 原生版（v1.3.0）**：Kotlin + Jetpack Compose + 硬件加速全局点击穿透悬浮 Canvas，支持网易云 / QQ音乐 / 酷狗 / 通用媒体会话、四大混合词源排序、按歌时间轴偏移微调与 LRC 手动编辑、3D 空间透视与随机倾角逐字出场、自定义导入 `.ttf/.otf` 字体、应用内自动检查更新与独立支持页。 |
| `pc-extension/` | **Windows 电脑端增强与插件（v1.8.0）**：含 SPlayer-Next 毫秒级直连引擎、「普通模式 vs ✦ 超级模式」分层深色玻璃 UI 与 7 维对比弹窗、AI 乐评与无损 `.ttml` 双语歌词回传插件（`limbus-ai-assistant.js`）、置顶防抢层与 UIA 屏蔽加固、Inno Setup 打包脚本及整合包一键启动脚本。 |
| `web-portal/` | **官方发布与反馈站**：适配手机与电脑的双端下载页、独立更新目录页（`changelog.html`）、免登录 Bug 反馈表单（`feedback.html`）与轻量零依赖 Python 反馈后端（`limbus_feedback_server.py`）。 |

---

## ✨ 主要亮点

### 📱 Android 手机版（纯净无 AI、专为日常听歌打磨）
- **3D 空间透视 + 随机倾斜角度 + 逐字出场**：复刻桌面端电影感斜飞字效，中英文均衡换行不劈断单词，自动适配刘海/状态栏安全区防裁切；
- **四大混合词源**：网易云音乐 / QQ音乐 / 酷狗音乐 / LRCLIB 自由排序兜底或固定单源；
- **用户自助歌词微调**：每首歌独立 ±10 秒时间偏移实时生效 + 深色玻璃 LRC 手动编辑与恢复在线搜词；
- **三层字号层级 + 自定义字体**：支持导入手机本地 `.ttf/.otf` 字体、按歌随机字体与色系、每句最小出场停留；
- **应用内在线自动更新**：自动识别本机签名通道，校验 SHA-256 与签名后一键原地覆盖更新，免重开权限。

### 💻 Windows 电脑版（普通模式 / ✦ 超级模式分层）
- **普通模式**（独立安装默认）：直接兼容网易云 / QQ音乐 / 酷狗 / 通用 SMTC，完整展示歌词源与混合词源；
- **✦ 超级模式**（SPlayer-Next 直连）：自动隐藏歌词源栏保持极简，本机 HTTP 毫秒时钟零漂移、原生逐字双语、桌面毛玻璃 AI 乐评工作台与外语歌 AI 翻译无损 `.ttml` 回传播放器；
- **体验加固**：重型艺术字体丝滑退场、每句最小停留、屏幕边缘防裁切、三层字号层级深色玻璃 UI、置顶防任务栏卡顿与 IPv6 Fake-IP 代理兼容。

---

## 🛠 本地构建说明

### 构建 Android APK
需要 JDK 17、Android SDK（API 35）与 Gradle 8.11+：
```bash
cd android
# 在 android/local.properties 中配置 sdk.dir=<你的 Android SDK 路径>
gradle testDebugUnitTest assembleRelease
```

### 运行 Web 反馈后端
```bash
python3 web-portal/limbus_feedback_server.py
```
首次运行会在数据目录自动生成随机 `admin_token.txt`，不依赖任何第三方库。

---

## 📄 开源协议

本项目基于 **[GPL-3.0](LICENSE)** 协议发布。软件全平台免费提供，欢迎提交 Issue、PR 或通过官网反馈页提出建议！
