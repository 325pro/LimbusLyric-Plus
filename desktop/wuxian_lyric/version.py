"""Unified version metadata, release channels, and official endpoints."""

from __future__ import annotations

import re
import sys

APP_NAME = "无限歌词"
APP_EN_NAME = "WuxianLyric"
APP_LEGACY_NAME = "LimbusLyric"
APP_ID = "cc.aiwuxian.WuxianLyric"
APP_VERSION = "3.1.1"
CORE_ENGINE_VERSION = "3.1.1"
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
    "popup_enabled": True,
    "version": APP_VERSION,
    "badge": f"v{APP_VERSION} · 配置自动找回与升级修复",
    "title": f"v{APP_VERSION} · 向从 v2.x 升级的老用户诚挚致歉",
    "subtitle": "升级后看到熟悉的壁纸、配色和位置都变了，难免会担心多年的设置丢了。"
                "是我们在 v3.1.0 中漏迁了部分配置，让大家受惊了。对不起。",
    "highlights": [
        (
            "旧文件仍在，找回设置无需重装",
            "这次迁移没有删除硬盘上的旧数据。v3.1.1 启动时会从原目录自动补迁可读取的配置。"
            "即使其中一个文件损坏，其他正常文件也能继续导入。",
        ),
        (
            "熟悉的外观和同步设置",
            "本次补迁包括壁纸、主题与自定义配色、艺术字颜色与显示区域、桌面条和灵动岛坐标、"
            "单曲与全局偏移。若仍有遗漏，请保留旧文件，通过「提交反馈」告诉我们缺少哪一项。",
        ),
        (
            "修复 Windows 网易云、QQ 音乐、酷狗等桌面播放器检测不到的问题",
            "补齐 winrt.windows.media 依赖，修复读取播放类型失败时 GSMTC 会话被静默丢弃的问题。"
            "网易云桌面版上报全零时间轴时，暂停会保留当前进度，恢复后继续同步，不再跳回 00:00。",
        ),
        (
            "旧整合包也能从原入口启动",
            "Windows 原位安装时会修复旧 SPlayer 整合包的启动路径，仍可使用「1-一键初始化并启动.bat」。",
        ),
        (
            "Edge 扩展与 Microsoft Store 更新",
            "网页听歌伴侣已上架 Microsoft Edge 官方扩展商店，点首页使用教程即可免解压安装。"
            "Microsoft Store 的 MSIX 版现在通过商店更新，无需另装 EXE。",
        ),
    ],
}
