"""Unified version metadata, release channels, and official endpoints."""

from __future__ import annotations

import re
import sys

APP_NAME = "无限歌词"
APP_EN_NAME = "WuxianLyric"
APP_LEGACY_NAME = "LimbusLyric"
APP_ID = "cc.aiwuxian.WuxianLyric"
APP_VERSION = "3.1.3"
CORE_ENGINE_VERSION = "3.1.3"
EDGE_ADDON_STORE_URL = "https://microsoftedge.microsoft.com/addons/detail/ohmjjfhccodhijipojpehdgdeieaelkk"
MICROSOFT_STORE_PRODUCT_ID = "9NK65FKTB0SJ"
AI_PLUGIN_VERSION = "1.5.1"

OFFICIAL_SITE_URL = "https://aiwuxian.cc/app/"
FEEDBACK_PAGE_URL = "https://aiwuxian.cc/app/#/feedback"
FEEDBACK_API_URL = "https://aiwuxian.cc/app/api/feedback"
COMMUNITY_MANIFEST_URL = "https://aiwuxian.cc/app/plugins/community_manifest.json"
COMMUNITY_API_BASE = "https://aiwuxian.cc/app/api/community"
GITHUB_REPO_URL = "https://github.com/325pro/WuxianLyric"
GITHUB_RELEASES_API_URL = "https://api.github.com/repos/325pro/WuxianLyric/releases/latest"
PC_BETA_UPDATE_MANIFEST_URL = "https://aiwuxian.cc/app/beta/pc_beta_version.json"
PC_UPDATE_MANIFEST_URL = "https://aiwuxian.cc/app/pc_version.json"
LINUX_UPDATE_MANIFEST_URL = "https://aiwuxian.cc/app/linux_version.json"


PC_PREVIEW_UPDATE_MANIFEST_URL = "https://aiwuxian.cc/app/beta/pc_preview_version.json"
LINUX_PREVIEW_UPDATE_MANIFEST_URL = "https://aiwuxian.cc/app/beta/linux_preview_version.json"


def preview_manifest_urls() -> tuple[str, ...]:
    if sys.platform.startswith("linux"):
        return (LINUX_PREVIEW_UPDATE_MANIFEST_URL,)
    return (PC_PREVIEW_UPDATE_MANIFEST_URL,)


def update_manifest_urls() -> tuple[str, ...]:
    """Keep Linux on its own channel and check both Windows release streams."""
    if sys.platform.startswith("linux"):
        return (LINUX_UPDATE_MANIFEST_URL,)
    if sys.platform == "win32":
        return (PC_BETA_UPDATE_MANIFEST_URL, PC_UPDATE_MANIFEST_URL)
    return (PC_UPDATE_MANIFEST_URL,)


def update_manifest_url() -> str:
    return update_manifest_urls()[0]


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


def is_prerelease_version(raw: str | None) -> bool:
    key = parse_version_key(raw)
    return key[:3] != (0, 0, 0) and key[3] < 3


def is_newer_version(candidate: str | None, current: str = APP_VERSION) -> bool:
    """Return True iff candidate represents a strictly newer version than current."""
    cand_key = parse_version_key(candidate)
    curr_key = parse_version_key(current)
    if cand_key[:3] == (0, 0, 0):
        return False
    return cand_key > curr_key


RELEASE_ANNOUNCEMENT = {
    "popup_enabled": False,
    "version": APP_VERSION,
    "badge": f"v{APP_VERSION} · 体验与稳定性更新",
    "title": "歌词显示更稳定，播放与升级更灵活",
    "subtitle": "修复部分歌曲歌词异常变小的问题，优化乐友广场播放与版本更新。",
    "highlights": [
        ("歌词字号恢复正常", "跳过不可缩放的点阵字体，避免特殊字符导致整句歌词缩小或消失。"),
        ("长句与双语歌词更易读", "根据显示区域调整随机倾角与 3D 透视，保留手动锁定的角度。"),
        ("巴士乐友广场 v1.5.2", "按 SPlayer 连接状态选择播放器，未连接时立即回退到其他客户端或浏览器。"),
        ("设置页可查看测试版本", "仅在您手动确认后下载、校验并升级。测试版不会在后台自动下载或退出时安装。"),
    ],
}
