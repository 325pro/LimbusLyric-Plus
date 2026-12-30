"""Unified version metadata, release channels, and official endpoints."""

from __future__ import annotations

import re
import sys

APP_NAME = "无限歌词"
APP_EN_NAME = "WuxianLyric"
APP_LEGACY_NAME = "LimbusLyric"
APP_ID = "cc.aiwuxian.WuxianLyric"
APP_VERSION = "3.1.0"
CORE_ENGINE_VERSION = "3.1.0"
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
    "popup_enabled": True,
    "version": APP_VERSION,
    "badge": f"v{APP_VERSION} 重大版本更新 · 网页听歌伴侣 + 词源全面修复",
    "title": f"无限歌词 WuxianLyric v{APP_VERSION} · 全平台网页听歌伴侣上线 & 三大国内词源复活",
    "subtitle": "全新双形态浏览器伴侣（Chrome/Edge/Firefox 扩展 + 油猴脚本）支持主流与自建网页音乐毫秒同步；同步根治代理/旧接口导致的国内词源中文翻译丢失问题。",
    "highlights": [
        (
            "🌐 浏览器扩展与油猴脚本",
            "支持 Chrome、Edge、Firefox 扩展和油猴脚本。主流音乐网站自动联动，"
            "自建音乐库可通过扩展接管当前网页。B 站、YouTube 和抖音视频按需开启。",
        ),
        (
            "📖 首页直接看教程、查连接、导出伴侣",
            "首页显示网页连接状态和站点。离线图文教程内可直接导出文件、复制浏览器扩展页地址。"
            "遇到手书或二创视频，还可以指定原曲歌名和歌手。",
        ),
        (
            "🎵 Windows 与 Linux 统一清洗网页标题",
            "网页伴侣和系统浏览器会话会过滤站点后缀、画质标签和无效歌手信息，"
            "修复 B 站「发现《歌名》」被误识别为歌手「发现」的问题。",
        ),
        (
            "🎶 修复三大国内词源失效导致的外语歌中文翻译缺失",
            "修复网易云走代理时的 405、QQ 音乐旧搜索接口的 500 和酷狗旧域名证书错误。"
            "国内词源优先直连，连接失败时回退到系统代理。网易云和 QQ 音乐网页支持按曲目 ID 直接取词。",
        ),
    ],
}
