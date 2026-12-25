# 无限歌词 WuxianLyric（原巴士提词器 LimbusLyric+）· 全平台免费开源悬浮歌词

> **作者初衷**：「为了让更多人有免费的，更好的体验」

全平台免费开源悬浮歌词工具：包含 **Windows 桌面端三态悬浮歌词与 SPlayer-Next / AI 增强扩展（v2.1.1）**、**Android 原生三态悬浮歌词 App（v1.7.1，Kotlin + Jetpack Compose）**、**可选插件化「无限乐友广场」** 以及 **官方发布与反馈中心网页**。

> 🌐 **官方发布页与安装包下载**：https://aiwuxian.cc/app/

> 📢 **更新说明**：近期集中推进了品牌焕新、多形态上线与实机反馈修复，更新版本比较频繁，给大家带来较多的更新提示敬请谅解！

---

## ✨ 本次重大更新亮点（PC v2.1.1 · Android v1.7.1）

- **PC v2.1.1 / Android v1.7.1 稳定性与三态彻底隔离修复**：PC 端隔离公共主轨选源与紧凑窗口异步译文补取，修复冻结宿主 `H95F5b` 层渲染问题、仅译文历史行残留与译文防串译校验；Android 端根治桌面歌词贴底长短句回弹与末帧微闪，新增双击解锁手势隔离并补齐切屏宽度重置与同曲 seek 优化；双端安装包文件名统一焕新为纯英文 `WuxianLyric_*`；

- **品牌焕新**：巴士提词器正式更名为 **无限歌词（WuxianLyric）**，保留全部原有安装标识、应用包名、本地配置与自动更新通道，老用户可无痛原位升级；
- **PC 三态悬浮歌词自由同开 + 托盘一键切换**：**艺术悬浮提词 / 传统桌面歌词 / 顶部灵动岛歌词**支持任意 1 / 2 / 3 种形态同时开启，右键系统托盘图标即可一键开启/关闭任意形态或快捷解锁；
- **双端三形态独立双语控制**：艺术提词、桌面歌词与灵动岛均可各自独立设定「双语 / 仅正文 / 仅译文」，互不干扰；
- **PC & Android 灵动岛歌词精修**：支持自定义宽高与字号、4 套丝滑转场动效、逐字柔光扫色与专辑封面淡入切换；PC 端默认开启**鼠标移入自动隐藏避让**，Android 端自动对齐屏幕挖孔并引入逐帧防抖渲染；
- **双端传统桌面歌词重塑**：告别超长句省略号，全面升级智能平衡多行换行；PC 端支持毛玻璃/柔光/纯字三套底板与居中缩放调宽；Android 端新增**锁定后双击快捷解锁**；
- **双端自定义暂停自动隐藏**：支持 0–300 秒自由设置（设 `0` 秒即可暂停即隐藏），淡出自动释放全屏置顶、恢复播放无焦点唤醒，三态均兼容截屏自动关词。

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
   - Windows 端「✦ 超级模式」直连与全家桶整合包所搭配的开源音乐播放器。感谢 `SPlayer-Dev` 团队打造出如此精致且扩展性极佳的桌面播放器！
   - *说明：本开源仓库仅包含与之联动的外挂扩展脚本与一键启动工具，不包含 `SPlayer-Next` 的源码或二进制文件；Windows 整合包中仅原样附带其官方发行版与 `AGPL-3.0` 许可证文件。*

本项目严格遵循 **[GNU General Public License v3.0 (GPL-3.0)](LICENSE)** 协议开源。

---

## 📦 仓库结构

| 目录 | 说明 |
| :--- | :--- |
| `android/` | **Android 原生版（v1.7.1）**：Kotlin + Jetpack Compose + 硬件加速全局悬浮窗，涵盖 3D 艺术提词、经典桌面歌词（智能换行 + 锁定双击解锁）与挖孔屏灵动岛三形态、独立双语控制、0–300 秒暂停自动隐藏、四大混合词源、导入字体/底图、应用内一键带日志反馈及同签名原地自动更新。 |
| `pc-extension/` | **Windows 电脑端增强与插件（v2.1.1 / H96 1.20.1）**：含三态同开悬浮引擎（`limbus_overlay_modes.py`）、托盘一键开关与独立双语、SPlayer-Next 毫秒级直连引擎、AI 乐评与无损 `.ttml` 双语歌词回传插件（`limbus-ai-assistant.js`）、截屏自动关词、Inno Setup 打包脚本及整合包一键启动脚本。 |
| `web-portal-react/` | **官方 React 发布、互动预览与乐友广场前端**：实时三态交互预览、双端下载与更新日志、免登录直连反馈页与「无限乐友广场」。 |
| `web-portal/` | **轻量零依赖后端服务**：反馈收集与带日志排障后台（`limbus_feedback_server.py`）与社区广场 API 服务。 |
| `android-community-plugin/` | **Android 可选插件化「无限乐友广场」前端包**：按需下载、SHA-256 校验，默认零后台联网。 |

---

## 🛠 本地构建说明

### 构建 Android APK
需要 JDK 17、Android SDK（API 35）与 Gradle 8.11+：
```bash
cd android
# 在 android/local.properties 中配置 sdk.dir=<你的 Android SDK 路径>
gradle :app:testDebugUnitTest :app:lintVitalRelease :app:assembleRelease
```

### 构建官网前端
```bash
cd web-portal-react
npm install
npx tsc --noEmit
npm run build
```

### 运行 Web 反馈后端
```bash
python3 web-portal/limbus_feedback_server.py
```
首次运行会在数据目录自动生成随机 `admin_token.txt`，不依赖任何第三方库。

---

## 📄 开源协议

本项目基于 **[GPL-3.0](LICENSE)** 协议发布。软件全平台免费提供，欢迎提交 Issue、PR 或通过官网反馈页提出建议！
