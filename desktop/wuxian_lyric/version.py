"""Unified version metadata, release channels, and official endpoints."""

from __future__ import annotations

import re
import sys

APP_NAME = "无限歌词"
APP_EN_NAME = "WuxianLyric"
APP_LEGACY_NAME = "LimbusLyric"
APP_ID = "cc.aiwuxian.WuxianLyric"
APP_VERSION = "3.0.3"
CORE_ENGINE_VERSION = "3.0.3"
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
    "badge": f"v{APP_VERSION} 顺滑热修 · 彻底根治切歌重复渲染",
    "title": f"无限歌词 WuxianLyric v{APP_VERSION} · 切歌零重复渲染 + Linux MPRIS2 全量直连",
    "subtitle": "跨平台实验架构持续快速打磨中 · 欢迎多写反馈，也欢迎去巴士乐友广场逛逛！",
    "highlights": [
        (
            "✨ 彻底根治切歌时歌词重复渲染（5 处渲染与同步链全闭环）",
            "修复开启「每首随机字体/配色」时切歌触发旧帧缓存回放与退场旧词变色跳动；拆离 SPlayer-Next 曲目身份与歌词元数据并加入代际锁防并发旧请求覆盖；切歌短窗及超时期间原子冻结状态并屏蔽系统媒体镜像回落；区分「异步加载中」与「确认纯音乐」，连续切歌丝滑零闪回。",
        ),
        (
            "🐧 完整集成 v3.0.2 Linux 全量 MPRIS2 连接修复与新手零门槛体验",
            "稳定直连 go-musicfox / Spotify / YesPlayMusic / 网易云等全量 Linux MPRIS2 播放器，支持极简 i3wm / startx 会话总线兜底；延续原生双击 .deb / .rpm（免 FUSE2）、一行 --bundle 装齐 SPlayer-Next AI 全家桶，以及无播放不弹空白灵动岛、防开机双开、自动迁移 v2 艺术字体库与曲末防重绘热修。",
        ),
        (
            "🧪 实验性质跨平台尝试，期待你的每一条反馈！",
            "v3 系列基于全新 Qt6 跨平台核心重构（Linux 正式发布，Windows 作为可选实验版并保留 v2.1.1 正式版）。使用中遇到任何小瑕疵、手感差异或建议，欢迎随时点击主界面「提交反馈」（自动附带今日脱敏日志）！",
        ),
        (
            "💬 顺便来「巴士乐友广场」社区看看吧",
            "听歌试新之余，非常欢迎点击下方按钮或顶栏「✦ 巴士乐友广场」来社区逛逛：推歌分享、换头像佩头衔、看看大家都在听什么，也欢迎和乐友们交流 v3.0.3 的体验（纯插件化按需下载，不装零后台联网）。",
        ),
    ],
}
