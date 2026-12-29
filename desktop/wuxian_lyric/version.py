"""Unified version metadata, release channels, and official endpoints."""

from __future__ import annotations

import re
import sys

APP_NAME = "无限歌词"
APP_EN_NAME = "WuxianLyric"
APP_LEGACY_NAME = "LimbusLyric"
APP_ID = "cc.aiwuxian.WuxianLyric"
APP_VERSION = "3.0.8"
CORE_ENGINE_VERSION = "3.0.8"
AI_PLUGIN_VERSION = "1.5.1"

OFFICIAL_SITE_URL = "https://aiwuxian.cc/app/"
FEEDBACK_PAGE_URL = "https://aiwuxian.cc/app/#/feedback"
FEEDBACK_API_URL = "https://aiwuxian.cc/app/api/feedback"
COMMUNITY_MANIFEST_URL = "https://aiwuxian.cc/app/plugins/community_manifest.json"
COMMUNITY_API_BASE = "https://aiwuxian.cc/app/api/community"
GITHUB_REPO_URL = "https://github.com/325pro/WuxianLyric"
GITHUB_RELEASES_API_URL = "https://api.github.com/repos/325pro/WuxianLyric/releases/latest"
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
    "badge": f"v{APP_VERSION} AI 乐评工作台与桌面悬浮入口回归 + 游戏严格置顶 + 最长显示 + 社区 v1.4.0",
    "title": f"无限歌词 WuxianLyric v{APP_VERSION} · AI 乐评桌面入口与工作台完整回归、游戏严格置顶与社区 v1.4.0",
    "subtitle": "回归 AI 乐评桌面悬浮入口与双页签工作台（含 SPlayer 完整 AI 桥接协议），玩无边框游戏稳稳置顶不被盖、长间奏不再挂旧词，乐友广场同步上线帖子频道与周/月热榜一键连播！",
    "highlights": [
        (
            "✨ AI 音乐助手桌面悬浮入口 & 双页签工作台完整回归（兼容 v2.1.1 历史记录）",
            "完整恢复桌面右下角可拖拽置顶「✦ AI 乐评」悬浮胶囊入口、顶栏/超级模式/托盘快捷入口，以及 PySide6 原生「AI 乐评」+「AI 双语歌词」双页签工作台；同步补全 14568 桥接端口全部 8 个 AI 协议接口（含 CORS 中继、指令队列、乐评自动弹出与逐字 TTML 双语回传写入），直接兼容读取原有 v2.1.1 乐评与翻译索引。",
        ),
        (
            "🎮 Windows 悬浮窗严格置顶守卫（专治游戏 / 模拟器遮挡歌词）",
            "新增 600ms 轻量 Z 序遮挡守卫与 HWND_TOPMOST 主动保底：游玩无边框全屏游戏或模拟器时自动检测外部窗口压盖并在不抢焦点的前提下按「艺术提词 → 桌面歌词 → 灵动岛」顺序重新拉回顶层，同时智能避让任务栏、开始菜单与截图工具，暂停隐藏零唤醒。",
        ),
        (
            "⏳ 艺术提词新增「同一歌词最大显示时间」（可调 0–120 秒，默认 15 秒）",
            "在「动效与字体 → 艺术提词动效」新增「最长显示」设置（设为 0 即不限制）：按实际播放时长计时（暂停自动冻结），超时按当前退场动效柔缓淡出并锁定当前句防止长间奏或纯音乐段落一直挂字，切句、切歌或拖进度立即恢复显示。",
        ),
        (
            "🛡️ 通用修复显卡性能横幅误显 + ✦ 巴士乐友广场大更新至 v1.4.0",
            "全面修复正常独显/核显在切换标签页或 Ctrl+F 筛选后误翻出隐藏显卡告警横幅的问题；软件内一键更新社区插件至 v1.4.0 即可体验全新「💬 帖子频道」、周/月热榜自动歌单与全端一键连播（PC 接 SPlayer-Next 自动整单入队连播，无 SPlayer 时提供内置底部连播栏；同步修复手机周/月荣耀榜封面缺失）！",
        ),
    ],
}
