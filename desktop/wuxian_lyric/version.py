"""Unified version metadata, release channels, and official endpoints."""

from __future__ import annotations

import re
import sys

APP_NAME = "无限歌词"
APP_EN_NAME = "WuxianLyric"
APP_LEGACY_NAME = "LimbusLyric"
APP_ID = "cc.aiwuxian.WuxianLyric"
APP_VERSION = "3.0.6"
CORE_ENGINE_VERSION = "3.0.6"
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
    "badge": f"v{APP_VERSION} 家电级「复古极速模式」+ 32 位纯 C 强兼复古版",
    "title": f"无限歌词 WuxianLyric v{APP_VERSION} · 家电级复古极速模式 + Linux 老硬件排障 + 32 位纯 C 强兼版",
    "subtitle": "从 RTX 独显 120Hz 3D 环绕，到 Intel GMA X3100 / Win7 32 位 / 512MB 老机都能丝滑听歌！",
    "highlights": [
        (
            "🕹️ 全新家电级「复古极速模式」（--retro / 设置一键开关 · 关闭无损恢复）",
            "专为 Intel GMA X3100、ATI RV515、弱 CPU 与小屏主机打造：零显存纯 2D 直绘、每句 1 帧瞬切（静止 0 FPS 彻底休眠）、4 MB 极低显存/内存上限、跳过封面取色与高潮轮询，并支持 480×320 极小屏自动缩字；老旧设备实测单帧提速高达 18.9 倍。",
        ),
        (
            "🐧 Linux 老硬件显眼排障指引（设置页 + 首次欢迎页 + 官网一键复制命令）",
            "在 Linux 主界面、首次引导与文档中醒目展示老显卡排障方案（--retro 复古启动、picom --backend xrender -b 省显存合成、QT_XCB_GL_INTEGRATION=none 强制 CPU 与 --probe-gpu 自检），遇到老核显或平铺 WM 黑底一键复制即解。",
        ),
        (
            "💾 全新 200 KB 纯 C 32 位「强兼复古版」（XP SP3 / Win7 32 位 / Wine / 512MB 老机）",
            "额外随版本发布独立原生 32 位 x86 单文件 EXE（仅 200 KB、运行私有内存仅 2.7 MB、零 Python/Qt/.NET/Aero 依赖），支持色键透明纯字与实体条、SPlayer/千千静听/Winamp/foobar2000/网易云/QQ音乐/本地 LRC，并内置「本机强兼体检」与 --demo 离线试音曲！",
        ),
        (
            "🚀 完整保留 v3.0.5 全量隔离 GPU 探测与 3D 纵深环绕能力",
            f"现代显卡依然享有隔离探测 OpenGL 2.0 加速、经典巴士 3D 纵深环绕、16 层精细景深、三形态暂停缓隐与 Wayland 自包含运行时；欢迎通过顶栏「💬 提交反馈」或「✦ 巴士乐友广场」分享你在各种奇葩老设备上的点亮战绩！",
        ),
    ],
}
