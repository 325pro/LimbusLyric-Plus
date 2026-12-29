"""Unified version metadata, release channels, and official endpoints."""

from __future__ import annotations

import re
import sys

APP_NAME = "无限歌词"
APP_EN_NAME = "WuxianLyric"
APP_LEGACY_NAME = "LimbusLyric"
APP_ID = "cc.aiwuxian.WuxianLyric"
APP_VERSION = "3.0.9"
CORE_ENGINE_VERSION = "3.0.9"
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
    "badge": f"v{APP_VERSION} 丝滑无感更新 + AI 胶囊视觉修复 + 乐友广场 v1.5.0 原生整单连播",
    "title": f"无限歌词 WuxianLyric v{APP_VERSION} · 双通道无感静默更新、AI 胶囊精修与社区 v1.5.0",
    "subtitle": "重做乐友广场全端归档歌单与原生播放器整单无感连播，修复 Windows v3.x 更新通道并新增后台预下载退出自动静默更新，同时彻底打磨 AI 乐评胶囊圆角与右键菜单。",
    "highlights": [
        (
            "🎵 巴士乐友广场 v1.5.0（全端无感原生整单连播 + 往期周/月榜自动归档）",
            "彻底移除 30 秒试听条，支持随时切换往期冻结周榜与月榜歌单；SPlayer-Next 修复双鉴权整单入队，QQ 音乐双端多首协议一步直达开播，网易云支持服务端自动云歌单整单直达，全曲库无损并自动联动提词器。",
        ),
        (
            "⚡ Windows v3.x 更新通道修复 + 后台预下载与退出静默升级",
            "修复 Windows v3.x 此前检查更新无法识别新版的问题，新增主页非阻塞更新横幅与「后台自动下载并在退出时静默更新」开关（已安装社区插件同步无感热更，未安装继续保持 100% 零后台社区联网），常规修复更新不再自动弹出更新公告。",
        ),
        (
            "✦ AI 乐评桌面悬浮胶囊圆润重构与右键纯黑菜单修复",
            "改用抗锯齿自绘全圆角胶囊与玻璃高光描边，彻底修复 Windows 11 下右键胶囊弹出菜单显示为纯黑方块的问题，主题配色同步更清晰。",
        ),
    ],
}
