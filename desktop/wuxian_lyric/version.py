"""Unified version metadata, release channels, and official endpoints."""

from __future__ import annotations

import re
import sys

APP_NAME = "无限歌词"
APP_EN_NAME = "WuxianLyric"
APP_LEGACY_NAME = "LimbusLyric"
APP_ID = "cc.aiwuxian.WuxianLyric"
APP_VERSION = "3.0.4"
CORE_ENGINE_VERSION = "3.0.4"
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
    "badge": f"v{APP_VERSION} 立体视觉与硬件加速更新",
    "title": f"无限歌词 WuxianLyric v{APP_VERSION} · 全显卡 OpenGL 2.0 加速 + 经典巴士 3D 纵深环绕 + 丝滑淡入淡出",
    "subtitle": "跨平台实验架构持续快速打磨中 · 欢迎多写反馈，也欢迎去巴士乐友广场逛逛！",
    "highlights": [
        (
            "🚀 通用 GPU 硬件加速（OpenGL 2.0 / ES 2.0，不挑显卡、自动回退）",
            "三形态悬浮窗新增通用 OpenGL 2 硬件加速与帧率上限（自动 / 60 / 30 FPS），低配 CPU 显著降负；自动识别软件光栅器与透明通道能力，极端老卡或异常环境无感自动回退纯 CPU 兼容模式。",
        ),
        (
            "🎬 全新「经典巴士 · 3D 纵深强化」与围绕中心区域 3D 环绕",
            "保留广受好评的经典巴士正立斜排并替换旧整体倾斜卡片：升级强广角真 3D 透视、立体字厚边与浮空阴影；支持像显示区域一样框选「3D 环绕中心区域」（带桌面金色亮框预览与可选避让）；景深层数扩至 16 层（远景层自动 LOD 省性能）并精修景深强度曲线。",
        ),
        (
            "🐧 修复 Arch / CachyOS Wayland 桥接 ABI 冲突 + 全局单实例保护",
            "自包含打包 Wayland AppImage 一致 Qt6 运行时并新增 XWayland 自动回退与 Arch 源码包 PKGBUILD.source；新增跨平台单实例锁与 IPC 唤醒，双击重复启动自动唤起已有主窗，杜绝 14568 端口冲突；三形态暂停超时柔和消隐（0.90s）与恢复播放缓慢浮现（0.65s）。",
        ),
        (
            "💬 欢迎写反馈，也欢迎来「巴士乐友广场」交流",
            f"使用中遇到任何问题或手感建议，欢迎点击顶栏「💬 提交反馈」（自动附带脱敏日志），也欢迎来「✦ 巴士乐友广场」聊聊 v{APP_VERSION} 的 3D 立体与 GPU 加速体验！",
        ),
    ],
}
