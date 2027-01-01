"""Unified version metadata, release channels, and official endpoints."""

from __future__ import annotations

import re
import sys

APP_NAME = "无限歌词"
APP_EN_NAME = "WuxianLyric"
APP_LEGACY_NAME = "LimbusLyric"
APP_ID = "cc.aiwuxian.WuxianLyric"
APP_VERSION = "3.1.3-beta1"
CORE_ENGINE_VERSION = "3.1.3-beta1"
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
    "title": "修复部分歌曲歌词突然变小或看不见的问题",
    "subtitle": "感谢反馈。我们修复了随机字体、特殊字符和长句排版导致的字号异常。",
    "highlights": [
        (
            "随机字体按设定字号显示",
            "跳过 Fixedsys、System 等无法缩放的点阵字体。旧配置或单曲设置命中这些字体时自动使用默认字体。",
        ),
        (
            "特殊字符不再撑大歌词边框",
            "处理制表符、换行和软连字符，过滤异常字形尺寸，避免整句歌词和译文被缩成小点。",
        ),
        (
            "长句和双语歌词更易读",
            "显示区域较矮时自动减小随机倾角，保留手动锁定的角度。经典巴士 3D 会按可用空间调整透视强度。",
        ),
        (
            "巴士乐友广场插件 v1.5.2",
            "按 SPlayer-Next 连接状态选择播放方式。未连接时跳过等待，优先使用已安装的播放器，没有可用客户端时立即回退到浏览器。",
        ),
    ],
}
