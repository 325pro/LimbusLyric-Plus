"""Unified version metadata, release channels, and official endpoints."""

from __future__ import annotations

import re
import sys

APP_NAME = "无限歌词"
APP_EN_NAME = "WuxianLyric"
APP_LEGACY_NAME = "LimbusLyric"
APP_ID = "cc.aiwuxian.WuxianLyric"
APP_VERSION = "3.1.4-beta1"
CORE_ENGINE_VERSION = "3.1.4-beta1"
EDGE_ADDON_STORE_URL = "https://microsoftedge.microsoft.com/addons/detail/ohmjjfhccodhijipojpehdgdeieaelkk"
MICROSOFT_STORE_PRODUCT_ID = "9NK65FKTB0SJ"
AI_PLUGIN_VERSION = "1.5.3"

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
    "badge": f"v{APP_VERSION} · 测试版",
    "title": "乐友广场单曲与歌单优先通过超级模式播放",
    "subtitle": "在设置页点击「同步安装到 SPlayer 插件目录」更新插件，无需开启 MCP。",
    "highlights": [
        ("提词直连 v1.2.2", "单曲和整张歌单可直接播放，生成 AI 乐评或翻译时也能切歌。"),
        ("AI 助手 v1.5.3", "未更新直连插件时，AI 助手也支持单曲与整单连播。"),
        ("MCP 作为备选", "直连未能起播时再尝试 MCP。使用 SPlayer 时失败会回退到浏览器。"),
    ],
}
