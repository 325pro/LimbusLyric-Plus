"""Unified version metadata, release channels, and official endpoints."""

from __future__ import annotations

import re
import sys

APP_NAME = "无限歌词"
APP_EN_NAME = "WuxianLyric"
APP_LEGACY_NAME = "LimbusLyric"
APP_ID = "cc.aiwuxian.WuxianLyric"
APP_VERSION = "3.0.7"
CORE_ENGINE_VERSION = "3.0.7"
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
    "badge": f"v{APP_VERSION} 后台显卡测速自优化 + 灵动岛双修 + 32 位艺术提词",
    "title": f"无限歌词 WuxianLyric v{APP_VERSION} · 后台显卡实测智能降负、灵动岛高分屏/X11 修复与 32 位艺术提词",
    "subtitle": "自动实测显卡真性能、低配静默减负仍可强行启用 GPU；灵动岛悬停与高分屏扫光彻底顺滑！",
    "highlights": [
        (
            "🧠 后台真显卡性能实测 + 智能自优化（可通知 · 可一键强行启用 GPU）",
            "启动时在隔离进程中后台实测显卡离屏 FBO 绘制帧耗时（不阻塞开屏、零闪退）；测出老核显或低速驱动（如 ThinkPad T60 ATI RV515）性能不足时，自动启用脏矩形 CPU、30 FPS 节流与 1× 缓存并通过托盘及首页横幅通知，仍支持一键「⚡ 仍强行启用 GPU」或「🕹️ 开启复古极速模式」。",
        ),
        (
            "✨ 灵动岛双项核心修复（Linux X11 展开不再瞬缩 + 高分屏 OpenGL2 扫光精准到底）",
            "修复 Linux X11 下悬停展开灵动岛后鼠标下移点按播控即收起的 Input Shape 锁死缺陷，同时改用局部逻辑坐标多遍裁剪绘制彻底根治 125%/150%+ 高分屏 OpenGL2 逐字扫光只扫 66% 就跳句的问题。",
        ),
        (
            "🎨 32 位纯 C「强兼复古版」重磅新增全屏艺术提词模式（--art · 仅 209 KB）",
            "32 位 x86 原生单文件 EXE（兼容 Win7 32 位 / XP SP3 / Wine / 512MB 老机）新增经典巴士风全屏倾斜艺术提词模式（托盘一键切换或 --art 启动），纯 Win32 GDI 零浮点库、免 Aero 色键穿透、3 层景深堆叠，实测私有内存仅 3.31 MiB！",
        ),
        (
            "🚀 3D 艺术提词阴影缓存减负 75% + 完整保留家电级复古极速模式",
            "平面阴影与立体厚边精灵全面降为 1× DPR 缓存，显著降低内存与 CPU 占用；反馈弹窗自动附带显卡型号、OpenGL 版本、实测耗时与优化状态，欢迎点击顶栏「💬 提交反馈」或「✦ 巴士乐友广场」分享体验！",
        ),
    ],
}
