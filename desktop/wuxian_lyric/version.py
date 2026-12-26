"""Unified version metadata, release channels, and official endpoints."""

from __future__ import annotations

import re
import sys

APP_NAME = "无限歌词"
APP_EN_NAME = "WuxianLyric"
APP_LEGACY_NAME = "LimbusLyric"
APP_ID = "cc.aiwuxian.WuxianLyric"
APP_VERSION = "3.0.0"
CORE_ENGINE_VERSION = "3.0.0"
AI_PLUGIN_VERSION = "1.5.1"

OFFICIAL_SITE_URL = "https://aiwuxian.cc/app/"
FEEDBACK_PAGE_URL = "https://aiwuxian.cc/app/#/feedback"
FEEDBACK_API_URL = "https://aiwuxian.cc/app/api/feedback"
COMMUNITY_MANIFEST_URL = "https://aiwuxian.cc/app/plugins/community_manifest.json"
COMMUNITY_API_BASE = "https://aiwuxian.cc/app/api/community"
GITHUB_REPO_URL = "https://github.com/325pro/LimbusLyric-Plus"
GITHUB_RELEASES_API_URL = "https://api.github.com/repos/325pro/LimbusLyric-Plus/releases/latest"
PC_UPDATE_MANIFEST_URL = "https://aiwuxian.cc/app/pc_version.json"
LINUX_UPDATE_MANIFEST_URL = "https://aiwuxian.cc/app/linux_version.json"


def update_manifest_url() -> str:
    """Return the platform-appropriate update manifest URL."""
    return LINUX_UPDATE_MANIFEST_URL if sys.platform.startswith("linux") else PC_UPDATE_MANIFEST_URL


def parse_version_key(raw: str | None) -> tuple[int, int, int, int, int]:
    """Parse semver with optional pre-release tag into a comparable tuple.

    Stable releases sort above pre-releases of the same base version:
    (major, minor, patch, stage_rank, stage_num) where stable stage_rank == 3.
    """
    text = str(raw or "").strip().lstrip("vV")
    m = re.match(r"^(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:[-.]?(alpha|beta|rc)(\d*))?", text, re.IGNORECASE)
    if not m:
        return (0, 0, 0, 0, 0)
    major = int(m.group(1) or 0)
    minor = int(m.group(2) or 0)
    patch = int(m.group(3) or 0)
    stage = (m.group(4) or "").lower()
    stage_num = int(m.group(5) or 0) if stage else 0
    stage_rank = {"alpha": 0, "beta": 1, "rc": 2, "": 3}.get(stage, 3)
    return (major, minor, patch, stage_rank, stage_num)


def is_newer_version(candidate: str | None, current: str = APP_VERSION) -> bool:
    """Return True iff candidate represents a strictly newer version than current."""
    cand_key = parse_version_key(candidate)
    curr_key = parse_version_key(current)
    if cand_key[:3] == (0, 0, 0):
        return False
    return cand_key > curr_key


RELEASE_ANNOUNCEMENT = {
    "version": APP_VERSION,
    "badge": f"v{APP_VERSION} 实验性重构 · 跨平台公告",
    "title": "无限歌词 WuxianLyric v3.0 · 跨平台实验重构版（Linux 正式发布）",
    "subtitle": "这是一次实验性质的全新架构尝试 · 欢迎大家多写反馈，也欢迎去巴士乐友广场逛逛！",
    "highlights": [
        (
            "🧪 这是一次实验性质的尝试，期待你的每一条反馈！",
            "v3.0.0 基于全新 Qt6 跨平台核心从零统一重构（Linux 版作为首个正式版发布，Windows 端作为可选实验版提供，原 v2.1.1 正式版继续保留）。尝鲜中遇到任何 Bug、手感差异或奇思妙想，请随手点一下主界面的「提交反馈」（自动附带今日脱敏排障日志），帮助我们把它越打磨越好！",
        ),
        (
            "💬 顺便来「巴士乐友广场」社区看看吧",
            "听歌试新之余，非常欢迎点击下方按钮或顶栏「✦ 巴士乐友广场」来社区逛逛：推歌分享、换头像佩头衔、看看大家都在听什么，也可以顺便和乐友们聊聊 v3.0.0 的使用体验（纯插件化按需下载，不装零后台联网）。",
        ),
        (
            "🐧 Linux 正式首发（X11 / 原生 Wayland / SPlayer 整合包）",
            "原生支持 X11（含 i3wm 等平铺 WM）、KDE Plasma 6 / Hyprland / Sway / Niri 原生 Wayland layer-shell 穿透与 GNOME 智能兼容；提供单提词器 AppImage（含一键脚本自动选包）与 Linux SPlayer-Next AI 整合包双形态。",
        ),
        (
            "✨ 对齐老版手感 · 三态同开 · 120Hz 顺滑退场",
            "完整继承 3D 艺术字、传统桌面歌词与顶部灵动岛三态同开与独立双语；快歌逐字不卡不跳行、0–300 秒自由退场时间与停止自然渐隐、首页直选目标播放器与词源，看视频绝不误弹歌词。",
        ),
    ],
}
