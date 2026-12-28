# 参与贡献 · Contributing to WuxianLyric

感谢你对 **无限歌词 WuxianLyric** 的关注与支持！无论你是报告问题、提出新点子、分享桌面配色预设，还是直接提交代码 PR，都非常欢迎。

---

## 1. 反馈 Bug 或提出建议

- **🐛 提交 Bug**：请使用 [Bug 反馈模板](https://github.com/325pro/LimbusLyric-Plus/issues/new?template=bug_report.yml)，并尽量附上：
  - 操作系统与桌面环境（如 Windows 11 / Arch + Niri Wayland / Android 15 HyperOS）
  - 软件版本号与安装形态（`.deb` / `.rpm` / AppImage / `.exe` / `.apk`）
  - 当前活跃音乐播放器与复现步骤
  - 客户端内置「提交反馈」导出的脱敏日志（会自动过滤敏感目录与凭据）
- **✨ 功能建议与桌搭分享**：欢迎在 [Feature Request](https://github.com/325pro/LimbusLyric-Plus/issues/new?template=feature_request.yml) 或 [GitHub Discussions](https://github.com/325pro/LimbusLyric-Plus/discussions) 中展开交流。

---

## 2. 提交 Pull Request

1. Fork 本仓库并从 `main` 切出清晰命名的分支（如 `feat/wayland-tray-icon` 或 `fix/mpris-reconnect`）。
2. 按需在对应子目录开发并完成自测：
   - **`desktop/`**：跨平台 Python + PySide6 / Qt6 桌面核心（Linux / Windows v3.x）
   - **`android/`**：Kotlin + Jetpack Compose 原生安卓端
   - **`pc-extension/`**：Windows v2.x 增强与 SPlayer-Next 插件
   - **`web-portal-react/` & `web-portal/`**：官方 React 发布站与零依赖反馈后端
3. 提交前请确保：
   - 不包含个人 API Key、令牌、代理配置或本地缓存文件；
   - Commit Message 尽量采用清晰的约定式提交前缀（如 `feat(...)`、`fix(...)`、`docs(...)`、`chore(...)`）；
   - 如涉及 UI 动效或界面改动，请在 PR 中附上截图或简短录屏。

---

## 3. 开源协议说明

本项目采用 **GNU General Public License v3.0 (GPL-3.0)** 协议发布。提交 PR 即表示你同意你的贡献代码在相同 `GPL-3.0` 协议下开源。
