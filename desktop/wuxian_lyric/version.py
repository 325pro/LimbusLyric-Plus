"""Unified version metadata, release channels, and official endpoints."""

from __future__ import annotations

import re
import sys

APP_NAME = "无限歌词"
APP_EN_NAME = "WuxianLyric"
APP_LEGACY_NAME = "LimbusLyric"
APP_ID = "cc.aiwuxian.WuxianLyric"
APP_VERSION = "3.0.1"
CORE_ENGINE_VERSION = "3.0.1"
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
    "badge": f"v{APP_VERSION} 跨平台实验重构 · 新手友好升级",
    "title": f"无限歌词 WuxianLyric v{APP_VERSION} · Linux 零门槛升级 + 桌面 3 项实机热修",
    "subtitle": "跨平台新架构仍在持续打磨中 · 欢迎多写反馈，也欢迎去巴士乐友广场逛逛！",
    "highlights": [
        (
            "🐧 Linux 新手零门槛升级（免 FUSE2 / 原生 DEB·RPM / 一行装全家桶）",
            "一键安装脚本与启动器全面自动检测 /dev/fuse 与 libfuse.so.2，无 FUSE2 自动兜底免折腾；新增 --bundle 一行直装 Linux SPlayer-Next AI 整合包（含双应用菜单图标）、--uninstall 一键卸载、以及零终端双击安装的原生 .deb / .rpm 安装包与完整零基础安装说明。",
        ),
        (
            "🛠️ 合入桌面 3 项实机热修，体验更稳更顺手",
            "彻底修复开机无播放时误弹空白黑条灵动岛的问题；同步清理旧版 Windows 注册表 Run 开机自启项，杜绝开机双开；自动迁移 v2 自选艺术字体池并智能过滤工程/符号字体。",
        ),
        (
            "🧪 实验性质跨平台尝试，期待你的每一条反馈！",
            "v3 系列基于全新 Qt6 跨平台核心重构（Linux 正式发布，Windows 作为可选实验版并保留 v2.1.1 正式版）。使用中遇到任何小瑕疵、手感差异或建议，欢迎随时点击主界面「提交反馈」（自动附带今日脱敏日志）！",
        ),
        (
            "💬 顺便来「巴士乐友广场」社区看看吧",
            "听歌试新之余，非常欢迎点击下方按钮或顶栏「✦ 巴士乐友广场」来社区逛逛：推歌分享、换头像佩头衔、看看大家都在听什么，也欢迎和乐友们交流 v3.0.1 的体验（纯插件化按需下载，不装零后台联网）。",
        ),
    ],
}
