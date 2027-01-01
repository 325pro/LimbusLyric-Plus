<div align="center">

<a href="https://aiwuxian.cc/app/">
  <img src="docs/assets/cover-banner.jpg" alt="WuxianLyric — Free & Open-Source Cross-Platform 3D Floating Lyrics & Dynamic Island" width="100%" />
</a>

# WuxianLyric (无限歌词)

**Free & Open-Source Cross-Platform 3D Perspective Floating Lyrics, Dynamic Island & Desktop Overlay**  
*(Formerly LimbusLyric+)*

> *"Built to give everyone a free, better listening experience."*

[![Website & Live Demo](https://img.shields.io/badge/Website%20%26%20Interactive%20Demo-aiwuxian.cc%2Fapp-e3a7b3?style=flat-square&logo=googlechrome&logoColor=white)](https://aiwuxian.cc/app/)
[![Linux](https://img.shields.io/badge/Linux-v3.1.3%20Stable-8fe0b8?style=flat-square&logo=linux&logoColor=white)](https://github.com/325pro/WuxianLyric/releases/tag/v3.1.3)
[![Windows](https://img.shields.io/badge/Windows-v3.1.3%20Stable%20%7C%20Win32%20x86-7fd4ff?style=flat-square&logo=windows&logoColor=white)](https://github.com/325pro/WuxianLyric/releases/tag/v3.1.3)
[![Edge Add-ons](https://img.shields.io/badge/Edge%20Add--ons-Install-087F8C?style=flat-square)](https://microsoftedge.microsoft.com/addons/detail/ohmjjfhccodhijipojpehdgdeieaelkk)
[![Android](https://img.shields.io/badge/Android-v1.7.2%20Native-c5a6ff?style=flat-square&logo=android&logoColor=white)](https://github.com/325pro/WuxianLyric/releases/tag/android-v1.7.2)
[![License](https://img.shields.io/github/license/325pro/WuxianLyric?style=flat-square&color=f4cf8e)](LICENSE)
[![Stars](https://img.shields.io/github/stars/325pro/WuxianLyric?style=flat-square&color=yellow)](https://github.com/325pro/WuxianLyric/stargazers)

[简体中文](README.md) · **English**

[✨ Showcase](#-visual-showcase) · [🚀 Quick Download](#-quick-download) · [💡 Features](#-key-features) · [🐧 Linux & Wayland](#-linux-wayland--x11-support) · [📦 Repository Layout](#-repository-layout) · [🙏 Credits](#-upstream-credits)

</div>

---

## ✨ Visual Showcase

### 🎬 Live Demo (3D Perspective Depth Orbital Zone + Dynamic Island + SPlayer-Next)

https://github.com/user-attachments/assets/00698058-d6c8-4fb4-9311-aee026a018fe

<div align="center">
  <img src="docs/assets/modes-showcase.jpg" alt="WuxianLyric Three Overlay Modes: 3D Perspective Depth Lyrics, Dynamic Island, and Classic Desktop Bar" width="100%" />
</div>

> 🌐 **Try it in your browser before downloading**: Visit **[aiwuxian.cc/app](https://aiwuxian.cc/app/)** to test the interactive live preview of all 3 desktop & mobile lyric modes (including mouse-hover auto-dodge and screenshot-hide simulation).

---

## 🚀 Quick Download

| Platform | Latest Release | Download | Highlights |
| :--- | :--- | :--- | :--- |
| **Linux** | **v3.1.3** (Stable) | [GitHub Releases](https://github.com/325pro/WuxianLyric/releases/tag/v3.1.3) · [Install Guide (CN)](docs/LINUX_INSTALL_GUIDE.md) | Native `.deb` and `.rpm` packages without FUSE2, Wayland tiling WM anti-stretch fix, manual in-app preview channel, Web Companion, and Retro Mode (`--retro`) |
| **Windows** | **v3.1.3 Stable** | [Download](https://aiwuxian.cc/app/#/#pc) · [GitHub Releases](https://github.com/325pro/WuxianLyric/releases/tag/v3.1.3) · [Release notes](https://aiwuxian.cc/app/#/notice#latest-release) | Standalone installer or SPlayer-Next AI bundle with in-app manual preview upgrades. [Preview & Archives](https://aiwuxian.cc/app/#/beta) include preview builds, v2.1.1, and the 209 KB Win32 edition. |
| **Android** | **v1.7.2** (Native) | [GitHub Releases](https://github.com/325pro/WuxianLyric/releases/tag/android-v1.7.2) | Built from scratch with Kotlin + Jetpack Compose; hardware-accelerated overlays, punch-hole Dynamic Island, `MediaSession` sync |

### ⚡ Linux One-Line Installer (SHA-256 Verified)

```bash
# Standalone WuxianLyric overlay (works with Spotify, go-musicfox, YesPlayMusic, NetEase, etc. via MPRIS2)
f=$(mktemp) && code=$(curl -q -fsS --proto '=https' -w '%{http_code}' -o "$f" https://aiwuxian.cc/app/install_lazy.sh) && [ "$code" = 200 ] && bash "$f"; rm -f "$f"

# Full bundle with SPlayer-Next + AI bilingual lyric plugin
f=$(mktemp) && code=$(curl -q -fsS --proto '=https' -w '%{http_code}' -o "$f" https://aiwuxian.cc/app/install_lazy.sh) && [ "$code" = 200 ] && bash "$f" --bundle; rm -f "$f"
```

---

## Recent releases

- **Windows and Linux v3.1.3 silent update (2027-01-01)** — Fixes abnormally tiny lyrics on specific songs (excludes non-scalable Windows bitmap `.fon` fonts, sanitizes control/soft-hyphen characters with Qt 6.12 `tightBoundingRect` sanity guards, and moderates random tilt & Classic Bus 3D perspective in compact areas); merges PR #6 (`@MRWind999`) alongside Community Plugin `v1.5.2` for connection-aware SPlayer-Next routing and instant browser fallback; adds an isolated in-app **Preview Channel** inside Settings → Updates so stable users can view and manually install test releases in-place with SHA-256 verification (never auto-downloaded or installed on exit). [Release notes](https://aiwuxian.cc/app/#/notice#latest-release)
- **Windows and Linux v3.1.2 hotfix (2026-12-30)** — Our sincere apologies for the bugs and rapid consecutive hotfixes over the past two days. Restores first-priority `14568` SPlayer-Next direct plugin playback for Community Plaza one-click listen (plus Community Plugin `v1.5.1` fixing SPlayer MCP playlist search) so it no longer wrongly launches NetEase Cloud Music; fixes Linux Wayland tiling WMs (Hyprland / Niri / Sway) stretching the AI floating capsule and Dynamic Island into half-screen shapes; retains full v2.x config recovery and Windows GSMTC fixes. [Apology & release notes](https://aiwuxian.cc/app/#/notice#latest-release)
- **Windows and Linux v3.1.1 hotfix (2026-12-30)** — We apologize to everyone upgrading from v2.x. We missed settings during migration and left a media dependency out of the Windows package. The upgrade did not delete your original files. Whether you are coming from v2.1.1 or already on v3.1.0, the first launch recovers readable settings file by file, including wallpaper, colors, positions and lyric offsets. This release restores Windows detection for NetEase Cloud Music, QQ Music, Kugou and Spotify, keeps progress across pauses on zero timelines and repairs the old SPlayer launcher. [Recovery guide](https://aiwuxian.cc/app/#/notice#latest-release)
- **Windows and Linux v3.1.0 Stable** now share the Qt6 core. Windows upgrades from v2.1.1 preserve custom fonts, overlay layouts and colors, player bindings, AI settings and local lyrics. This release adds Web Companion, a three-step illustrated guide and fixes for three Chinese lyric providers. [Windows v2.1.1 archive](https://aiwuxian.cc/app/#/beta)
- **Android v1.7.2** adds native playlist playback and automatic updates for the installed community plugin.

## 💡 Key Features

- **🌐 Web Companion for Chrome, Edge, Firefox and userscript managers**
  - **Edge:** [Install Web Companion from Microsoft Edge Add-ons](https://microsoftedge.microsoft.com/addons/detail/ohmjjfhccodhijipojpehdgdeieaelkk). Confirm the installation in Edge. No manual extraction or developer mode is required.
  - For other browsers, open the illustrated guide on the desktop home screen and export the extension or userscript.
  - Select a generic media session or Web Companion as your player, then refresh the music page.
  - On Bilibili, YouTube or Douyin, use the button in the lower right to enable lyrics for the current video. Enter the original song title for fan edits, or use the extension popup to connect a self-hosted music library.

- **🎭 Three Simultaneous Overlay Modes — Independent Bilingual Controls**
  - **3D Perspective Artistic Lyrics**: Inspired by dramatic boss-battle lyric staging (*Limbus Company* aesthetic), featuring wide-angle 3D perspective, soft shadows, up to **16 depth-of-field layers** (with automatic LOD), and **center-zone 3D orbital framing** so lyrics surround your workspace without blocking it.
  - **Dynamic Island Lyrics**: Sleek floating capsule with word-by-word luminous glow, album art fade-in, and 4 smooth transitions. Auto-dodges on mouse hover on Desktop, and aligns seamlessly with camera punch-holes on Android.
  - **Classic Desktop Lyrics Bar**: Smart balanced multi-line wrapping (no ugly `...` truncation), frosted glass / soft glow / pure text styles, and double-tap quick unlock when locked on Android.
  - Run any combination of 1, 2, or all 3 modes together—each with independent *Bilingual / Original Only / Translation Only* toggles.
- **⚡ Universal OpenGL 2.0 Hardware Acceleration**
  - Smooth GPU-accelerated animations (`Auto / 60 / 30 FPS` cap) compatible with integrated and discrete GPUs, with automatic graceful CPU fallback in headless/remote environments.
- **🎧 Broad Music Player & Lyric Source Compatibility**
  - **Linux**: Native **MPRIS2** D-Bus integration (`go-musicfox`, Spotify, YesPlayMusic, NetEase Cloud Music, browsers, etc.) with strict player locking and automatic video player filtering (VLC / mpv / YouTube / Bilibili).
  - **Windows**: Millisecond-accurate **SPlayer-Next** Super Mode direct bridge + AI commentary & lossless `.ttml` bilingual sync, plus NetEase, QQ Music, Kugou, and Windows GSMTC.
  - **Android**: Clean `MediaSession` listener (no app patching required) + 4-source hybrid lyric matching.
- **🛡️ Thoughtful Everyday UX**
  - Customizable pause auto-hide (`0–300s`, smooth sine fade-out/in), automatic hide during screenshots (OBS-friendly), cross-platform single-instance lock with IPC window activation, and optional SHA-256-verified community plugin (zero background community networking when uninstalled).

---

## 🐧 Linux Wayland & X11 Support

WuxianLyric v3.x is written in **Python + PySide6 / Qt6** with a dedicated native C++ **`zwlr_layer_shell_v1`** bridge for Wayland compositors:

- **Native Wayland click-through overlays**: Tested on **KDE Plasma 6**, **Hyprland**, **Sway**, and **Niri** (plus automatic graceful fallback on GNOME Wayland / XWayland).
- **Rolling-release friendly (Arch / CachyOS)**: Self-contained Wayland AppImage ships a matched Qt6 runtime with `readelf` ABI verification, and native source packaging is provided via [`desktop/packaging/linux/PKGBUILD.source`](desktop/packaging/linux/PKGBUILD.source).
- **X11 & Tiling WMs**: Full support for `i3wm`, `bspwm`, XFCE, Cinnamon, and MATE.

---

## 📦 Repository Layout

| Directory | Description |
| :--- | :--- |
| `desktop/` | Cross-platform desktop core (Linux v3.1.3 Stable / Windows v3.1.3 Stable): PySide6/Qt6, strict Windows topmost guard, Teleprompter max line display duration, background-benchmarked OpenGL 2.0 GPU renderer, appliance-grade Retro Mode (`--retro`), 120Hz 3-mode overlays, C++ Wayland `layer-shell` bridge. |
| `legacy-win32/` | Pure-C99 native 32-bit `PE32` edition (`WuxianLyric_Legacy_Win32_x86.exe`, 209 KB, ~3.3 MiB private RAM): zero external runtimes, Windows XP SP3 / Windows 7 32-bit / Wine / 512 MB appliance PCs, Win32 GDI bar & full-screen tilted Artistic Teleprompter (`--art`), SPlayer-Next + classic player title sync + local UTF-8/GBK `.lrc`. |
| `android/` | Native Android app (v1.7.2): Kotlin + Jetpack Compose hardware-accelerated floating overlays, punch-hole Dynamic Island, hybrid lyric sources, in-app log-assisted feedback, and in-place self-updater. |
| `pc-extension/` | Archived Windows v2.1.1 overlay suite, SPlayer-Next Super Mode bridge, AI bilingual `.ttml` assistant (`limbus-ai-assistant.js`), screenshot auto-hide, and Windows installer scripts. |
| `web-portal-react/` | Official React release portal, live interactive 3-mode showcase, and community plaza frontend. |
| `web-portal/` | Lightweight zero-dependency Python backend for log-assisted user feedback and community APIs. |
| `android-community-plugin/` | Optional on-demand Android community frontend bundle (SHA-256 verified). |
| `docs/` | Platform documentation and brand visual assets. |

---

## 🤖 AI-Assisted Development Disclosure

Most of the codebase, cross-platform Qt6 rewrite, native Android implementation, SPlayer-Next AI assistant plugin, and release portal were built via **AI-Assisted Development** under human product direction, real-device testing, and quality control:

- **Google Gemini (Antigravity)**: Architecture planning, native Android rewrite, 3-mode Dynamic Island & animation polish, web portal, and end-to-end verification.
- **OpenAI GPT / Codex**: Windows desktop extensions, overlay rendering & window layering hardening, UI refactoring, and plugin engineering.

We disclose this openly so developers can evaluate the codebase transparently, open issues, or build on top of it.

---

## 🙏 Upstream Credits

1. **[newnew114514/LimbusLyric](https://github.com/newnew114514/LimbusLyric/releases/latest)** (`GPL-3.0`) — The original Windows 3D artistic lyric concept that inspired this project and served as the base for our Windows v2.x extensions.
2. **[SPlayer-Dev/SPlayer-Next](https://github.com/SPlayer-Dev/SPlayer-Next)** (`AGPL-3.0`, by `imsyy` / `SPlayer-Dev`) — The open-source music player paired with our Super Mode direct bridge and optional desktop bundle. *(This repository contains only bridge/extension scripts and launchers, not SPlayer-Next source or binaries.)*

---

## 📄 License

Released under the **[GNU General Public License v3.0 (GPL-3.0)](LICENSE)**.  
Contributions, bug reports, desktop ricing screenshots, and ⭐ Stars are always welcome! See [CHANGELOG.md](CHANGELOG.md) and [CONTRIBUTING.md](CONTRIBUTING.md).
