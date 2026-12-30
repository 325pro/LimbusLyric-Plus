"""Unified version metadata, release channels, and official endpoints."""

from __future__ import annotations

import re
import sys

APP_NAME = "无限歌词"
APP_EN_NAME = "WuxianLyric"
APP_LEGACY_NAME = "LimbusLyric"
APP_ID = "cc.aiwuxian.WuxianLyric"
APP_VERSION = "3.1.2"
CORE_ENGINE_VERSION = "3.1.2"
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
    "badge": f"v{APP_VERSION} · 诚挚致歉与紧急热修",
    "title": f"v{APP_VERSION} · 非常抱歉，这几天的 Bug 和频繁更新给大家添麻烦了",
    "subtitle": "这两天大版本升级连续出现老配置漏迁、网易云识别异常、广场一键收听误拉起网易云，以及 Linux Wayland 下悬浮窗被平铺拉伸的问题，真的很对不起大家，也非常感谢第一时间发反馈和截屏帮我们定位的每一位乐友。",
    "highlights": [
        (
            "向所有受影响的乐友诚挚道歉",
            "把不够稳妥的改动推给大家、还害大家连续升级几次，是我们的测试和把关没做到位。"
            "接下来我们会放慢发版节奏、先把每个平台的实机体验打磨扎实，不再让大家折腾。",
        ),
        (
            "修复乐友广场一键收听误拉起网易云音乐（同步热更插件 v1.5.1）",
            "恢复了第一优先级的 14568 SPlayer 直连插件播歌通道（连着超级模式无需开启 MCP 即可直接播放），"
            "补齐便携整合包与运行中 SPlayer-Next 的 MCP 路径自动探测，并同步修复社区插件 v1.5.1 歌单整单连播漏传平台参数的问题。",
        ),
        (
            "修复 Linux Wayland 平铺 WM 下 AI 胶囊变巨型红圆、灵动岛变巨型方块",
            "为 AI 乐评桌面悬浮胶囊完整接入 Wayland layer-shell 与 X11 防平铺标记，并在 AI 胶囊、顶部灵动岛和桌面条上统一锁定固定尺寸与紧凑绘制边界，"
            "同时修复句柄提前创建导致 layer-shell 绑定失效的问题，彻底兼容 Hyprland / Niri / Sway。",
        ),
        (
            "完整保留 v3.1.1 老配置无损找回与 Windows 播放器检测修复",
            "直接从 v2.x 或 v3.1.0 升级到本版本的用户同样会自动逐文件补迁壁纸、配色、坐标与偏移（原文件从未删除），"
            "并完整包含网易云 / QQ 音乐 / 酷狗等 Windows 媒体会话修复与零时间轴暂停防归零。",
        ),
    ],
}
