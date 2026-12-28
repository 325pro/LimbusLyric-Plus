"""Unified version metadata, release channels, and official endpoints."""

from __future__ import annotations

import re
import sys

APP_NAME = "无限歌词"
APP_EN_NAME = "WuxianLyric"
APP_LEGACY_NAME = "LimbusLyric"
APP_ID = "cc.aiwuxian.WuxianLyric"
APP_VERSION = "3.0.5"
CORE_ENGINE_VERSION = "3.0.5"
AI_PLUGIN_VERSION = "1.5.1"

OFFICIAL_SITE_URL = "https://aiwuxian.cc/app/"
FEEDBACK_PAGE_URL = "https://aiwuxian.cc/app/#/feedback"
FEEDBACK_API_URL = "https://aiwuxian.cc/app/api/feedback"
COMMUNITY_MANIFEST_URL = "https://aiwuxian.cc/app/plugins/community_manifest.json"
COMMUNITY_API_BASE = "https://aiwuxian.cc/app/api/community"
GITHUB_REPO_URL = "https://github.com/325pro/LimbusLyric-Plus"
GITHUB_RELEASES_API_URL = "https://api.github.com/repos/325pro/LimbusLyric-Plus/releases/latest"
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
    "badge": f"v{APP_VERSION} Linux GLX 防闪退热修与全显卡兼容加固",
    "title": f"无限歌词 WuxianLyric v{APP_VERSION} · Linux 老显卡 / Arch GLX 隔离防闪退 + 全显卡 OpenGL 2.0 加速",
    "subtitle": "跨平台实验架构持续快速打磨中 · 欢迎多写反馈，也欢迎去巴士乐友广场逛逛！",
    "highlights": [
        (
            "🛡️ 彻底修复 Linux 老显卡 / Arch 启动 GLX 闪退（隔离探测 + 宿主库防冲突）",
            "移除启动期共享 OpenGL 上下文并改为独立子进程安全探测（--probe-gpu），遇到老旧显卡（如 ATI RV515 / r300）或无 GLX 环境时绝不触发 Aborted (core dumped)，自动无感回退 CPU；AppImage 同步剔除会劫持宿主 Mesa/GLX 的旧版 C++ 与 X11 运行库。",
        ),
        (
            "🚀 通用 GPU 硬件加速（OpenGL 2.0 / ES 2.0，不挑显卡、自动回退）",
            "三形态悬浮窗支持标准 OpenGL 2 硬件加速与帧率上限（自动 / 60 / 30 FPS），低配 CPU 显著降负；X11 未开启合成器时自动跳过 GL 探测，异常环境零崩溃回退纯 CPU 兼容模式。",
        ),
        (
            "🎬 全新「经典巴士 · 3D 纵深强化」、围绕中心区域 3D 环绕与全形态缓隐",
            "保留广受好评的经典巴士正立斜排并升级广角 3D 透视、立体字厚边与 16 层精细景深；支持自由框选 3D 环绕中心区域（带金色亮框预览与可选避让）；三形态暂停超时柔和消隐与恢复缓慢浮现。",
        ),
        (
            "🐧 完整保留 Arch / CachyOS Wayland 自包含修复与全局单实例保护",
            f"自包含 Wayland AppImage 一致 Qt6 运行时 + PKGBUILD.source + 全局单实例 IPC 唤醒全部保留；遇到任何问题欢迎点击顶栏「💬 提交反馈」（自动附带脱敏日志），也欢迎来「✦ 巴士乐友广场」聊聊 v{APP_VERSION}！",
        ),
    ],
}
