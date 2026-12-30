"""Shared dark-glass dialogs: Beginner Tutorial, Feedback, Release Announcement, Lyric Editor, Font Library."""

from __future__ import annotations

import base64
import datetime
import gzip
import inspect
import json
import os
import platform as py_platform
import queue
import re
import shutil
import sys
import threading
import zlib
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import Qt, QTimer, QUrl, Signal, qVersion
from PySide6.QtGui import QColor, QDesktopServices, QFont, QFontDatabase, QGuiApplication, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFontComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..config import ConfigManager, get_data_dir
from ..logging_util import MAX_LOG_B64_BYTES, DailyLogManager, get_logger
from ..models import DesktopEnvironmentInfo, ThemePalette, TrackInfo
from ..network import request_with_proxy_fallback
from ..platform.base import SystemIntegration
from ..version import (
    APP_NAME,
    APP_VERSION,
    EDGE_ADDON_STORE_URL,
    FEEDBACK_API_URL,
    FEEDBACK_PAGE_URL,
    RELEASE_ANNOUNCEMENT,
)
from .theme import (
    DEFAULT_THEME_ID,
    THEME_PRESETS,
    build_app_stylesheet,
    build_octagram_icon,
    build_octagram_pixmap,
)

FEEDBACK_CATEGORIES: tuple[str, ...] = (
    "问题反馈",
    "歌词与同步",
    "显示与悬浮窗",
    "超级模式与插件",
    "功能建议",
    "社区广场",
)

MAX_FEEDBACK_CONTENT_CHARS = 2000
MAX_PLAIN_FEEDBACK_BYTES = 8192
MAX_ATTACHED_FEEDBACK_BYTES = 240 * 1024
MAX_RAW_LOG_UTF8_BYTES = 480 * 1024  # Strictly under server's 512 KiB gunzip cap
MIN_FEEDBACK_CHARS = 4


def _open_url(url: str, system: SystemIntegration | None = None) -> bool:
    if system is not None:
        try:
            if system.open_external_url(url):
                return True
        except Exception:
            pass
    return QDesktopServices.openUrl(QUrl(url))


def _default_env_info(system: SystemIntegration | None = None) -> DesktopEnvironmentInfo:
    if system is not None:
        try:
            return system.environment_info()
        except Exception:
            pass
    is_linux = sys.platform.startswith("linux")
    session = (os.environ.get("XDG_SESSION_TYPE") or ("x11" if is_linux else "win32")).lower()
    de = os.environ.get("XDG_CURRENT_DESKTOP") or ("Linux" if is_linux else "Windows")
    return DesktopEnvironmentInfo(
        os_name="linux" if is_linux else ("windows" if sys.platform == "win32" else sys.platform),
        distro_name=py_platform.platform() if is_linux else f"Windows {py_platform.release()}",
        session_type=session,
        desktop_env=de,
        layer_shell_capable=False,
        layer_shell_loaded=False,
        gnome_wayland_limited=is_linux and session == "wayland" and "gnome" in de.lower(),
    )


def _validate_gzip_log_b64(b64_text: str) -> int:
    """Verify Base64 cap (<=195 KiB) AND bounded gunzip UTF-8 byte cap (<=480 KiB)."""
    if len(b64_text) > MAX_LOG_B64_BYTES:
        raise ValueError("今日日志附件超过大小上限，请点击「重新扫描」或取消附带日志。")
    try:
        packed = base64.b64decode(b64_text, validate=True)
    except Exception as exc:
        raise ValueError("日志附件 Base64 编码无效，请点击「重新扫描」或取消附带日志。") from exc
    try:
        inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
        raw = inflater.decompress(packed, MAX_RAW_LOG_UTF8_BYTES + 1)
    except zlib.error as exc:
        raise ValueError("日志附件压缩格式无效，请点击「重新扫描」或取消附带日志。") from exc
    if not raw or not inflater.eof or inflater.unused_data:
        raise ValueError("日志附件解压后超过 480 KiB 安全上限，请点击「重新扫描」或取消附带日志。")
    if len(raw) > MAX_RAW_LOG_UTF8_BYTES:
        raise ValueError("日志附件解压后超过 480 KiB 安全上限，请点击「重新扫描」或取消附带日志。")
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("日志附件包含无效 UTF-8 编码，请点击「重新扫描」或取消附带日志。") from exc
    return len(raw)


def _trim_log_to_caps(preview_text: str, gzip_b64: str) -> tuple[str, str]:
    """Ensure auto-scanned daily log obeys both <=480 KiB UTF-8 and <=195 KiB Base64 caps."""
    if not gzip_b64:
        return preview_text, ""
    try:
        _validate_gzip_log_b64(gzip_b64)
        return preview_text, gzip_b64
    except ValueError:
        pass
    text = str(preview_text or "")
    if not text.strip():
        return "", ""
    raw = text.encode("utf-8", errors="replace")
    if len(raw) > MAX_RAW_LOG_UTF8_BYTES:
        marker = b"\n... [middle truncated to fit 480 KiB UTF-8 cap] ...\n"
        budget = MAX_RAW_LOG_UTF8_BYTES - len(marker)
        head_n = min(48 * 1024, budget // 4)
        tail_n = max(1024, budget - head_n)
        head = raw[:head_n].decode("utf-8", errors="ignore")
        tail = raw[-tail_n:].decode("utf-8", errors="ignore")
        text = head + marker.decode("utf-8") + tail
    encoded = text.encode("utf-8")
    gz = gzip.compress(encoded, compresslevel=9)
    b64 = base64.b64encode(gz).decode("ascii")
    while len(b64) > MAX_LOG_B64_BYTES and len(encoded) > 4096:
        keep = int(len(encoded) * 0.72)
        head_n = min(16 * 1024, keep // 4)
        tail_n = max(1024, keep - head_n)
        text = (
            encoded[:head_n].decode("utf-8", errors="ignore")
            + "\n... [truncated] ...\n"
            + encoded[-tail_n:].decode("utf-8", errors="ignore")
        )
        encoded = text.encode("utf-8")
        gz = gzip.compress(encoded, compresslevel=9)
        b64 = base64.b64encode(gz).decode("ascii")
    return text, b64


def _format_diagnostics_for_feedback(diag: dict[str, Any]) -> tuple[str, str]:
    """Return (short_env_80, readable_detail_block) without any PII or song info."""
    os_name = str(diag.get("os") or diag.get("os_name") or "").strip()
    distro = str(diag.get("distro") or diag.get("distro_name") or diag.get("platform") or "").strip()
    if not os_name:
        os_name = "linux" if (sys.platform.startswith("linux") or "linux" in distro.lower()) else sys.platform
    session = str(diag.get("session_type") or "").strip()
    de = str(diag.get("desktop_env") or "").strip()
    qpa = str(diag.get("qpa_platform") or "").strip()

    ls_str = str(diag.get("layer_shell") or "").strip().lower()
    if "layer_shell_lib_loaded" in diag:
        layer_loaded = bool(diag.get("layer_shell_lib_loaded"))
    elif "layer_shell_loaded" in diag:
        layer_loaded = bool(diag.get("layer_shell_loaded"))
    else:
        layer_loaded = ls_str in ("loaded", "active")

    if "layer_shell_capable" in diag:
        layer_cap = bool(diag.get("layer_shell_capable"))
    else:
        layer_cap = layer_loaded or ls_str == "capable_not_loaded"

    proto_active_raw = diag.get("layer_shell_protocol_active")
    proto_active: bool | None = None if proto_active_raw is None else bool(proto_active_raw)
    gnome_limited = bool(diag.get("gnome_wayland_limited")) or ls_str == "gnome_fallback"

    raw_players = diag.get("players") if "players" in diag else diag.get("active_players")
    if isinstance(raw_players, (list, tuple)):
        player_str = ", ".join(str(p).strip() for p in raw_players if str(p).strip()) or "无活跃播放器"
    else:
        player_str = str(raw_players or "无活跃播放器").strip()

    env_parts = [p for p in (distro or os_name, de, session, qpa if qpa and qpa != session else "", player_str[:22]) if p]
    env_short = " | ".join(env_parts)[:80]

    lines = ["【系统与环境诊断】"]
    arch = str(diag.get("arch") or py_platform.machine()).strip()
    lines.append(f"系统：{distro or os_name} ({arch})")
    if de or session or qpa:
        qpa_suffix = f" · QPA：{qpa}" if qpa else ""
        lines.append(f"桌面环境：{de or '未知'} · 会话：{session or '未知'}{qpa_suffix}")
    is_linux_diag = (
        os_name.lower() == "linux"
        or "linux" in distro.lower()
        or session.lower() in ("wayland", "x11")
    )
    if is_linux_diag:
        if session.lower() == "wayland" and qpa.lower() == "xcb":
            ls_text = "XWayland (xcb) 兼容模式"
        elif session.lower() == "x11" or qpa.lower() == "xcb" or ls_str == "x11_native":
            ls_text = "X11/XCB 原生（无需 layer-shell）"
        elif gnome_limited:
            ls_text = "GNOME Wayland 兼容模式（不支持 wlr-layer-shell）"
        elif proto_active is True:
            ls_text = "动态库已加载 · Wayland 协议已激活"
        elif proto_active is False and layer_loaded:
            ls_text = f"动态库已加载 · 协议未激活（QPA={qpa or 'unknown'}，回退模式）"
        elif layer_loaded and qpa and not qpa.lower().startswith("wayland"):
            ls_text = f"动态库已加载 · 非 Wayland QPA（{qpa}），协议未激活"
        elif layer_loaded:
            ls_text = "动态库已加载"
        elif layer_cap:
            ls_text = "桌面支持但动态库未加载"
        else:
            ls_text = "未启用"
        lines.append(f"Wayland Layer-Shell：{ls_text}")
        error = " ".join(str(diag.get("layer_shell_load_error") or "").split())
        if error:
            # dlopen messages may include a home directory or an AppImage mount path.
            error = re.sub(r"/[^:()\n]*/(?=[^/:\s]+\.so)", "", error)
            lines.append(f"Layer-Shell 加载错误：{error[:512]}")
            if "PRIVATE_API" in error or "ABI" in error:
                lines.append("Qt 私有 ABI 不兼容。Arch/CachyOS 请使用 PKGBUILD.source 原生构建或 XWayland (xcb)。")
        if diag.get("tiling_wm"):
            x11_comp = diag.get("x11_compositor_active")
            comp_str = "已运行" if x11_comp is True else ("未检测到（需 picom）" if x11_comp is False else "未知")
            lines.append(f"X11 平铺窗口管理器：{de or 'tiling'} · 合成器：{comp_str}")
    if diag.get("render_backend"):
        lines.append(f"渲染引擎：{diag['render_backend']}")
    if diag.get("gpu_renderer"):
        lines.append(f"显卡型号：{diag['gpu_renderer']}")
    if diag.get("gpu_gl_version"):
        lines.append(f"OpenGL：{diag['gpu_gl_version']}")
    if "gpu_bench_ms" in diag:
        ms = diag["gpu_bench_ms"]
        measured = f"{ms:.2f} ms/帧" if isinstance(ms, (float, int)) and ms > 0 else "暂无有效结果"
        lines.append(f"显卡离屏实测：{measured}")
    if "gpu_auto_optimized" in diag:
        lines.append(f"显卡性能自动优化：{'已开启' if diag['gpu_auto_optimized'] else '未开启'}")
    if "max_render_fps" in diag:
        fps = diag["max_render_fps"]
        lines.append(f"帧率上限：{str(fps) + ' FPS' if fps else '自动'}")
    if "retro_mode" in diag:
        lines.append(f"复古极速模式：{'已开启' if diag['retro_mode'] else '未开启'}")
    if diag.get("screen"):
        lines.append(f"屏幕：{diag['screen']}")
    py_ver = str(diag.get("python_version") or py_platform.python_version())
    if diag.get("qt_version"):
        lines.append(f"Qt：{diag['qt_version']} · Python：{py_ver}")
    else:
        lines.append(f"Python：{py_ver}")
    lines.append(f"活跃播放器：{player_str}")
    for key in ("mode", "overlay_modes", "splayer_status", "notes"):
        val = diag.get(key)
        if val:
            lines.append(f"{key}：{val}")
    return env_short, "\n".join(lines)


def _compact_json_bytes(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def build_feedback_payload(
    *,
    message: str,
    category: str = "问题反馈",
    contact: str = "",
    diagnostics: dict[str, Any] | None = None,
    log_gzip_b64: str = "",
    log_summary: str = "",
    platform_label: str | None = None,
    version: str = APP_VERSION,
) -> tuple[dict[str, str], bytes]:
    """Build compact UTF-8 JSON matching the official /app/api/feedback server protocol.

    Official server schema (`limbus_feedback_server.py`):
    - Required: `content` (4..2000 chars), `platform` (<=60), `category` (<=40),
      `version` (<=32), `env` (<=80), `contact` (<=80).
    - Optional log bundle: `log_gzip_b64` (<=200 KiB), `log_summary` (<=160).
    - Wire limits: <=8192 UTF-8 bytes without log; <=240 KiB with log.
    """
    user_text = str(message or "").strip()
    if len(user_text) < MIN_FEEDBACK_CHARS:
        raise ValueError("请至少填写 4 个字的描述，方便我们快速定位问题。")
    if len(user_text) > MAX_FEEDBACK_CONTENT_CHARS:
        raise ValueError(f"问题描述过长，请精简至 {MAX_FEEDBACK_CONTENT_CHARS} 字以内。")

    if platform_label is None:
        platform_label = "Linux 桌面版（内置反馈）" if sys.platform.startswith("linux") else "Windows PC（内置反馈）"

    clean_ver = str(version or APP_VERSION).strip().lstrip("vV") or APP_VERSION
    env_short, detail_block = _format_diagnostics_for_feedback(diagnostics or {})

    base_payload: dict[str, str] = {
        "platform": str(platform_label).strip()[:60],
        "category": (str(category or "问题反馈").strip() or "问题反馈")[:40],
        "version": f"v{clean_ver}"[:32],
        "env": env_short[:80],
        "contact": str(contact or "").strip()[:80],
        "content": user_text,
    }

    # Verify user text alone fits inside non-log byte cap
    if len(_compact_json_bytes(base_payload)) > MAX_PLAIN_FEEDBACK_BYTES:
        raise ValueError("问题描述占用的字节数超限，请适当精简后再试。")

    # Append diagnostics block without ever truncating user_text
    final_content = user_text
    if detail_block and len(user_text) + 2 < MAX_FEEDBACK_CONTENT_CHARS:
        avail_chars = MAX_FEEDBACK_CONTENT_CHARS - len(user_text) - 2
        clipped_detail = detail_block[:avail_chars]
        candidate = f"{user_text}\n\n{clipped_detail}".rstrip()
        test_payload = dict(base_payload, content=candidate)
        if len(_compact_json_bytes(test_payload)) <= MAX_PLAIN_FEEDBACK_BYTES:
            final_content = candidate
        else:
            lo, hi = 0, len(clipped_detail)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                part = clipped_detail[:mid]
                cand = f"{user_text}\n\n{part}".rstrip() if part else user_text
                if len(_compact_json_bytes(dict(base_payload, content=cand))) <= MAX_PLAIN_FEEDBACK_BYTES:
                    lo = mid
                else:
                    hi = mid - 1
            best = clipped_detail[:lo]
            final_content = f"{user_text}\n\n{best}".rstrip() if best else user_text

    payload = dict(base_payload, content=final_content)
    b64 = str(log_gzip_b64 or "").strip()
    if b64:
        # 3-layer verification: 1) Base64 <= 195 KiB, 2) gunzipped UTF-8 <= 480 KiB, 3) full JSON <= 240 KiB
        _validate_gzip_log_b64(b64)
        with_log = dict(
            payload,
            log_gzip_b64=b64,
            log_summary=str(log_summary or "").strip()[:160],
        )
        raw_bytes = _compact_json_bytes(with_log)
        if len(raw_bytes) <= MAX_ATTACHED_FEEDBACK_BYTES:
            return with_log, raw_bytes
        # Fallback: drop diagnostics suffix first to keep user text + log
        with_log_user_only = dict(
            base_payload,
            content=user_text,
            log_gzip_b64=b64,
            log_summary=str(log_summary or "").strip()[:160],
        )
        raw_bytes = _compact_json_bytes(with_log_user_only)
        if len(raw_bytes) <= MAX_ATTACHED_FEEDBACK_BYTES:
            return with_log_user_only, raw_bytes
        raise ValueError("日志附件过大，请取消勾选附带日志后重试。")

    plain_bytes = _compact_json_bytes(payload)
    if len(plain_bytes) > MAX_PLAIN_FEEDBACK_BYTES:
        raise ValueError("反馈内容超过 8192 字节上限，请精简后再试。")
    return payload, plain_bytes


def _apply_dialog_chrome(dialog: QDialog, palette: ThemePalette | None, title: str) -> ThemePalette:
    pal = palette or THEME_PRESETS[DEFAULT_THEME_ID]
    dialog.setWindowTitle(title)
    dialog.setWindowIcon(build_octagram_icon(48, pal))
    dialog.setStyleSheet(build_app_stylesheet(pal))
    return pal


def _make_info_card(title: str, body: str, *, highlight: bool = False, parent: QWidget | None = None) -> QFrame:
    card = QFrame(parent)
    card.setObjectName("HighlightCard" if highlight else "Card")
    card.setProperty("highlight" if highlight else "card", True)
    lay = QVBoxLayout(card)
    lay.setContentsMargins(16, 14, 16, 14)
    lay.setSpacing(6)
    t_lbl = QLabel(title)
    t_lbl.setProperty("subheading", True)
    t_lbl.setWordWrap(True)
    b_lbl = QLabel(body)
    b_lbl.setProperty("muted", True)
    b_lbl.setWordWrap(True)
    b_lbl.setTextFormat(Qt.TextFormat.RichText)
    b_lbl.setOpenExternalLinks(True)
    lay.addWidget(t_lbl)
    lay.addWidget(b_lbl)
    return card


def _wrap_scroll(content: QWidget, parent: QWidget | None = None) -> QScrollArea:
    scroll = QScrollArea(parent)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll.setWidget(content)
    return scroll


# ---------------------------------------------------------------------------
# 1. BeginnerTutorialDialog (5-page zero-foundation tutorial)
# ---------------------------------------------------------------------------


class BeginnerTutorialDialog(QDialog):
    """5-page zero-foundation tutorial auto-adapting to Linux vs Windows."""

    feedback_requested = Signal()

    PAGE_TITLES: tuple[str, ...] = (
        "① 普通模式 · 3步上手",
        "② 三形态与显示微调",
        "③ 常见问题急救箱",
        "④ 超级模式插件 · 安装与更新",
        "⑤ 提交反馈直通车",
    )

    def __init__(
        self,
        *,
        system: SystemIntegration | None = None,
        palette: ThemePalette | None = None,
        initial_page: int = 0,
        on_open_feedback: Callable[[], None] | None = None,
        on_open_linux_welcome: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._system = system
        self._env = _default_env_info(system)
        self._is_linux = self._env.os_name == "linux"
        self._on_open_feedback = on_open_feedback
        self._on_open_linux_welcome = on_open_linux_welcome
        self._palette = _apply_dialog_chrome(self, palette, f"新手教程 · {APP_NAME} v{APP_VERSION}")
        self.resize(780, 600)
        self.setMinimumSize(640, 480)

        self._build_ui()
        self.set_page(max(0, min(len(self.PAGE_TITLES) - 1, int(initial_page))))

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(14)

        # Header banner
        header = QHBoxLayout()
        header.setSpacing(12)
        icon_lbl = QLabel()
        icon_lbl.setPixmap(build_octagram_pixmap(42, self._palette))
        header.addWidget(icon_lbl, 0, Qt.AlignmentFlag.AlignVCenter)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        h_lbl = QLabel(f"欢迎使用 {APP_NAME} · 零基础 5 步上手指南")
        h_lbl.setProperty("heading", True)
        env_tag = (
            f"Linux 模式（{self._env.desktop_env or '桌面环境'} · {self._env.session_type.upper() or 'AUTO'}）"
            if self._is_linux
            else "Windows 桌面模式（GSMTC 自动识别）"
        )
        sub_lbl = QLabel(f"当前已自动适配：{env_tag} — 无需懂命令行，跟着点就行。")
        sub_lbl.setProperty("muted", True)
        title_col.addWidget(h_lbl)
        title_col.addWidget(sub_lbl)
        header.addLayout(title_col, 1)

        self._page_badge = QLabel("第 1 / 5 页")
        self._page_badge.setProperty("badge", True)
        header.addWidget(self._page_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(header)

        # Step pill bar
        nav_row = QHBoxLayout()
        nav_row.setSpacing(6)
        self._step_buttons: list[QPushButton] = []
        for idx, title in enumerate(self.PAGE_TITLES):
            btn = QPushButton(title)
            btn.setProperty("pill", True)
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, i=idx: self.set_page(i))
            nav_row.addWidget(btn)
            self._step_buttons.append(btn)
        root.addLayout(nav_row)

        # Stacked content pages
        self._stack = QStackedWidget(self)
        self._stack.addWidget(self._build_page_1_quickstart())
        self._stack.addWidget(self._build_page_2_modes())
        self._stack.addWidget(self._build_page_3_troubleshoot())
        self._stack.addWidget(self._build_page_4_super_and_plugins())
        self._stack.addWidget(self._build_page_5_feedback())
        root.addWidget(self._stack, 1)

        # Bottom navigation
        footer = QHBoxLayout()
        footer.setSpacing(10)
        self._prev_btn = QPushButton("← 上一页")
        self._prev_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._prev_btn.clicked.connect(lambda: self.set_page(self._stack.currentIndex() - 1))
        footer.addWidget(self._prev_btn)
        footer.addStretch(1)

        self._next_btn = QPushButton("下一页 →")
        self._next_btn.setProperty("primary", True)
        self._next_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._next_btn.clicked.connect(self._on_next_or_finish)
        footer.addWidget(self._next_btn)
        root.addLayout(footer)

    def _make_page_container(self) -> tuple[QScrollArea, QVBoxLayout]:
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(2, 4, 10, 8)
        lay.setSpacing(10)
        return _wrap_scroll(body, self), lay

    def _build_page_1_quickstart(self) -> QWidget:
        scroll, lay = self._make_page_container()
        if self._is_linux:
            lay.addWidget(
                _make_info_card(
                    "第 1 步 · 打开你常用的音乐软件（MPRIS2 全自动识别）",
                    "Linux 下无需安装任何系统插件！只要打开支持 MPRIS2 的播放器（如 <b>SPlayer / Spotify / Spotube / YesPlayMusic / Strawberry / Amberol / Rhythmbox / Firefox 或 Chrome 网页音乐</b>）并播放一首歌，无限歌词会自动抓取歌名、歌手与播放进度。",
                    highlight=True,
                )
            )
            lay.addWidget(
                _make_info_card(
                    "第 2 步 · 确认桌面环境与一键快捷方式（零终端）",
                    "• <b>X11 / KDE Plasma 6 / Hyprland / Sway</b>：已原生支持全屏鼠标穿透（Wayland 下自动启用 <code>layer-shell</code>），看剧、写代码、打游戏都不挡点击。<br>"
                    "• <b>i3wm 等 X11 平铺窗口管理器</b>：已自动启用防平铺与跨工作区悬浮，只需确保运行 <code>picom -b</code> 即可开启透明背景。<br>"
                    "• <b>GNOME Wayland</b>：由于 GNOME 合成器限制，3D 全屏穿透可能受限；可改用顶部灵动岛 / 经典桌面歌词，或在登录界面切换至 <b>Xorg</b> 会话。<br>"
                    "• 懒人集成：在「设置」或「Linux 首次欢迎助手」里点一下按钮，即可一键创建应用菜单图标与开机自动启动。",
                )
            )
            lay.addWidget(
                _make_info_card(
                    "第 3 步 · 打开你喜欢的提词形态",
                    "回到主面板，开启 <b>3D 艺术悬浮提词</b>、<b>经典桌面歌词</b> 或 <b>顶部灵动岛</b>（三个形态可以同时开启），几秒内即可看到双语歌词自动浮现！",
                )
            )
            if self._on_open_linux_welcome is not None:
                btn = QPushButton("✦ 打开 Linux 懒人一键集成助手")
                btn.setProperty("tonal", True)
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.clicked.connect(self._on_open_linux_welcome)
                lay.addWidget(btn)
        else:
            lay.addWidget(
                _make_info_card(
                    "第 1 步 · 打开常用音乐播放器并播放歌曲",
                    "Windows 版默认使用系统媒体会话（GSMTC）全自动识别正在播放的音乐，直接支持 <b>网易云音乐、QQ 音乐、汽水音乐、酷狗音乐、Spotify、Apple Music、SPlayer 及浏览器音乐</b>。",
                    highlight=True,
                )
            )
            lay.addWidget(
                _make_info_card(
                    "第 2 步 · 确认播放器已开启「系统媒体控制」",
                    "如果切歌后界面一直停在待机状态，请检查播放器设置中是否开启了「系统媒体控制 / 桌面控制 / SMTC」，或按一下键盘的播放/暂停键触发系统媒体卡片。",
                )
            )
            lay.addWidget(
                _make_info_card(
                    "第 3 步 · 开启你想要的悬浮歌词形态",
                    "在主面板开启 <b>3D 艺术悬浮提词</b>、<b>经典桌面歌词</b> 或 <b>顶部灵动岛</b> 任意一种或多种形态，全屏艺术字支持原生鼠标穿透，完全不打扰日常操作。",
                )
            )
        lay.addStretch(1)
        return scroll

    def _build_page_2_modes(self) -> QWidget:
        scroll, lay = self._make_page_container()
        lay.addWidget(
            _make_info_card(
                "✦ 三形态严格隔离 · 可同时开启 1 / 2 / 3 种",
                "• <b>3D 艺术悬浮提词</b>：8 种入场动效 + 10 种退场动效 + 逐字流光扫色 + 3D 倾角透视。<br>"
                "• <b>经典桌面歌词</b>：三套底板（液态玻璃 / 光晕无框 / 全透明）、6 种转场动效、支持锁定穿透与双击解锁拖拽。<br>"
                "• <b>顶部灵动岛</b>：贴顶胶囊形态，支持封面缩略图、逐字流光与鼠标悬停自动避让 / 展开。<br>"
                "• <b>独立双语开关</b>：三种形态各自独立选择「双语 / 仅原文 / 仅译文」，互不干扰！",
                highlight=True,
            )
        )
        lay.addWidget(
            _make_info_card(
                "◎ 弹幕式显示区域（像 B 站弹幕一样防遮挡）",
                "在 3D 提词设置里找到「显示区域」卡片，一键选择 <b>1/4 屏、半屏、3/4 屏、全屏</b> 或切换到 <b>自定义范围</b> 自由拖拽上下左右边界。拖动滑块时屏幕会亮起 2.4 秒半透明预览框，所见即所得。",
            )
        )
        lay.addWidget(
            _make_info_card(
                "🎨 主题配色、字库与贴心自动隐藏",
                "• 内置 6 套暗夜美学预设（默认「八芒星 · 暗夜封面」）及 4 色自定义配色，可导入本地 <code>.ttf / .otf</code> 字体并保存为命名预设。<br>"
                "• 支持暂停后延迟自动隐藏（0–300 秒）与截屏自动避让保护。",
            )
        )
        lay.addStretch(1)
        return scroll

    def _build_page_3_troubleshoot(self) -> QWidget:
        scroll, lay = self._make_page_container()
        lay.addWidget(
            _make_info_card(
                "Q1：听歌时没显示歌词，或者歌词慢半拍 / 搜错了？",
                "1. 在「词源」设置开启 <b>混合词源</b>（网易云 + QQ + 酷狗 + LRCLIB 自动兜底）。<br>"
                "2. 点击「手动编辑歌词 / 调速」，拖动 <b>±10 秒单曲偏移滑块</b> 实时校准，或直接粘贴自定义双语 LRC；想换回在线词库只需点「恢复在线搜词」。",
                highlight=True,
            )
        )
        if self._is_linux:
            lay.addWidget(
                _make_info_card(
                    "Q2（Linux 专属）：悬浮歌词挡住点击 / Wayland 不置顶 / i3wm 黑底怎么办？",
                    "• <b>KDE Plasma 6 / Hyprland / Sway</b>：确保已编译或携带 <code>libwuxian_layershell.so</code>，应用会自动启用 Wayland layer-shell 原生置顶与穿透。<br>"
                    "• <b>i3wm / X11 平铺 WM（bspwm / awesome / dwm 等）</b>：已自动启用防平铺与跨工作区浮层，不会打乱平铺布局；若透明歌词出现纯黑背景，运行 <code>picom -b</code> 启动合成器即可（设置页与欢迎助手支持一键复制 <code>picom / i3</code> 推荐配置）。<br>"
                    "• <b>老显卡与双核电脑</b>：在设置页开启「复古极速模式」或用 <code>--retro</code> 启动。X11 黑底且未运行合成器时，可用 <code>picom --backend xrender -b</code> 避免 GLX 合成。更多命令见「Linux 老硬件急救」。<br>"
                    "• <b>GNOME Wayland</b>：GNOME 暂不支持 <code>wlr-layer-shell</code> 协议，建议改用顶部灵动岛 / 经典桌面歌词，或在登录界面切换至 <b>Xorg</b> 会话即可满血体验。<br>"
                    "• <b>识别不到网页音乐</b>：安装浏览器 Plasma Integration 或确认 MPRIS D-Bus 会话正常运行。",
                )
            )
        else:
            lay.addWidget(
                _make_info_card(
                    "Q2（Windows 专属）：为什么识别不到网易云 / QQ 音乐？",
                    "部分精简版或老版本播放器默认关闭了系统媒体通知。请在播放器设置里开启「系统媒体传输控制 / SMTC」，或直接使用 <b>SPlayer-Next</b> 开启超级模式获得毫秒级同步。",
                )
            )
        lay.addWidget(
            _make_info_card(
                "Q3：刚关掉代理 / 梯子后，搜词或检查更新突然失败？",
                "无限歌词已内置 <b>ProxyError 自动直连兜底</b>：当本地代理端口关闭导致连接失败时，会自动绕过失效代理直连一次，同时严格避免对表单提交产生重复发送。",
            )
        )
        lay.addStretch(1)
        return scroll

    def _build_page_4_super_and_plugins(self) -> QWidget:
        scroll, lay = self._make_page_container()
        lay.addWidget(
            _make_info_card(
                "⚡ 超级模式（SPlayer-Next 本地桥接）",
                "无需复杂配置！当你启动 <b>SPlayer-Next</b> 并开启本地 API（默认端口 <code>14558</code>）后，无限歌词会自动从普通模式无感升级为 <b>超级模式</b>：<br>"
                "• 毫秒级播放进度同步，逐字卡拉 OK 流光丝滑贴合人声。<br>"
                "• 自动获取高解析度专辑封面与精准歌曲 ID，支持本地歌词自动回写。",
                highlight=True,
            )
        )
        lay.addWidget(
            _make_info_card(
                "🧩 纯插件化「乐友广场」与零后台联网承诺",
                "• <b>零打扰设计</b>：未安装社区插件前，软件不会产生任何后台社区联网请求。<br>"
                "• <b>一键安装与更新</b>：在首页、顶栏或设置页点击「乐友广场」即可按需拉取官方插件包并自动校验完整性，随时一键升级或卸载。<br>"
                "• <b>版本更新</b>：支持从官网通道检查并下载对应 Linux AppImage 或 Windows 安装包。",
            )
        )
        lay.addStretch(1)
        return scroll

    def _build_page_5_feedback(self) -> QWidget:
        scroll, lay = self._make_page_container()
        lay.addWidget(
            _make_info_card(
                "✉ 遇到 Bug 或有好点子？软件内 1 键直达开发者！",
                "不用翻找日志文件夹、也不用手动抄写系统版本！点击下方按钮打开内置反馈窗口：<br>"
                "• 自动扫描当前系统版本、桌面环境（X11/Wayland）、活跃播放器信息。<br>"
                "• 默认附带 <b>今日脱敏运行日志</b>（已自动隐藏用户名路径、Token 与密钥，且绝不包含歌名或歌词内容），发送前可随时预览或取消勾选。",
                highlight=True,
            )
        )

        actions_card = QFrame()
        actions_card.setObjectName("Card")
        actions_card.setProperty("card", True)
        a_lay = QVBoxLayout(actions_card)
        a_lay.setContentsMargins(16, 16, 16, 16)
        a_lay.setSpacing(10)

        open_fb_btn = QPushButton("✉ 立即打开内置反馈（自动附带诊断与今日日志）")
        open_fb_btn.setProperty("primary", True)
        open_fb_btn.setMinimumHeight(42)
        open_fb_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        open_fb_btn.clicked.connect(self._handle_open_feedback)
        a_lay.addWidget(open_fb_btn)

        web_btn = QPushButton("↗ 打开官网反馈页（aiwuxian.cc）")
        web_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        web_btn.clicked.connect(lambda: _open_url(FEEDBACK_PAGE_URL, self._system))
        a_lay.addWidget(web_btn)
        lay.addWidget(actions_card)

        lay.addStretch(1)
        return scroll

    def _handle_open_feedback(self) -> None:
        self.feedback_requested.emit()
        if self._on_open_feedback is not None:
            self._on_open_feedback()
            return
        dlg = FeedbackDialog(system=self._system, palette=self._palette, parent=self)
        dlg.exec()

    def set_page(self, index: int) -> None:
        idx = max(0, min(len(self.PAGE_TITLES) - 1, int(index)))
        self._stack.setCurrentIndex(idx)
        self._page_badge.setText(f"第 {idx + 1} / {len(self.PAGE_TITLES)} 页")
        for i, btn in enumerate(self._step_buttons):
            btn.setChecked(i == idx)
        self._prev_btn.setEnabled(idx > 0)
        self._next_btn.setText("完成并开始使用 ✓" if idx == len(self.PAGE_TITLES) - 1 else "下一页 →")

    def _on_next_or_finish(self) -> None:
        idx = self._stack.currentIndex()
        if idx < len(self.PAGE_TITLES) - 1:
            self.set_page(idx + 1)
        else:
            self.accept()


class WebCompanionTutorialDialog(QDialog):
    """Offline web player guide with theme-aware illustrations and direct exports."""

    def __init__(
        self,
        *,
        palette: ThemePalette | None = None,
        system: SystemIntegration | None = None,
        on_export_extension: Callable[[], None] | None = None,
        on_export_userscript: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._system = system
        self._palette = _apply_dialog_chrome(self, palette, f"网页听歌伴侣 · {APP_NAME}")
        self.resize(800, 650)
        self.setMinimumSize(600, 460)
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        header = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(build_octagram_pixmap(38, self._palette))
        header.addWidget(logo)
        heading = QLabel("网页听歌伴侣 · 三步看歌词")
        heading.setProperty("heading", True)
        header.addWidget(heading, 1)
        badge = QLabel("离线图文教程")
        badge.setProperty("badge", True)
        header.addWidget(badge)
        root.addLayout(header)

        store_btn = QPushButton("🌐 打开 Microsoft Edge 扩展商店一键安装")
        store_btn.setProperty("primary", True)
        store_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        store_btn.clicked.connect(lambda: _open_url(EDGE_ADDON_STORE_URL, self._system))
        root.addWidget(store_btn)

        steps = (
            (
                "第 1 步 · 装伴侣，扩展和油猴脚本二选一",
                "<b>Edge 用户</b>点击上方商店按钮，确认添加即可，无需解压或开启开发者模式。<br>"
                "<b>手动安装</b>可用下方按钮导出，在 Chrome 打开 chrome://extensions，"
                "或在 Edge 打开 edge://extensions。开启「开发者模式」，点击「加载已解压的扩展程序」，"
                "选中 <b>WuxianLyric-WebExtension</b> 文件夹并保留它。<br>"
                "<b>Firefox</b> 用户将导出目录里的 manifest.firefox.json 复制并覆盖为 manifest.json，"
                "在 about:debugging →「此 Firefox」中临时加载，重启浏览器后需重新加载。<br>"
                "<b>油猴脚本</b>可导入 Tampermonkey、Violentmonkey 或 ScriptCat，允许访问 127.0.0.1。"
                "安装好其中一种后，刷新音乐页。",
            ),
            (
                "第 2 步 · 打开音乐网页，播放一首歌",
                "首页播放器选「<b>通用媒体会话</b>」或「<b>网页听歌伴侣</b>」。"
                "如果已锁定 SPlayer-Next，请先切换。网易云音乐、QQ 音乐、酷狗、酷我、汽水、咪咕、千千、"
                "Spotify Web、YouTube Music、Apple Music Web、SoundCloud 和 Bandcamp 等网站会自动同步播放进度，"
                "能读取播放器时钟时精确到毫秒。<br>"
                "其他网站或自建 NAS 音乐库（Navidrome、Jellyfin、SPlayer Web）可点浏览器扩展图标，"
                "选择「<b>接管当前网页</b>」。",
            ),
            (
                "第 3 步 · 只在想看歌词的视频上开启",
                "B 站、YouTube 和抖音视频默认待机。点页面右下角的「<b>🎵 无限歌词</b>」开启，再点一次关闭。"
                "手书或二创视频的标题不是原曲名时，在扩展弹窗的「当前页改搜歌名」里填写原曲歌名和可选歌手，"
                "点击「应用」。油猴用户可右键点击胶囊指定歌名。切换视频后恢复自动识别。",
            ),
        )
        body = QWidget()
        cards = QVBoxLayout(body)
        cards.setContentsMargins(0, 0, 8, 0)
        cards.setSpacing(10)
        for number, (title, text) in enumerate(steps, 1):
            card = QFrame()
            card.setObjectName("HighlightCard" if number == 1 else "Card")
            row = QHBoxLayout(card)
            row.setContentsMargins(14, 13, 14, 13)
            row.setSpacing(16)
            picture = QLabel()
            picture.setPixmap(self._illustration(number))
            row.addWidget(picture, 0, Qt.AlignmentFlag.AlignVCenter)
            column = QVBoxLayout()
            column.setSpacing(6)
            caption = QLabel(title)
            caption.setProperty("subheading", True)
            caption.setWordWrap(True)
            details = QLabel(text)
            details.setTextFormat(Qt.TextFormat.RichText)
            details.setProperty("muted", True)
            details.setWordWrap(True)
            details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            column.addWidget(caption)
            column.addWidget(details)
            row.addLayout(column, 1)
            cards.addWidget(card)
        cards.addStretch(1)
        root.addWidget(_wrap_scroll(body, self), 1)

        exports = QHBoxLayout()
        for name, callback, role in (
            ("📦 导出浏览器扩展", on_export_extension, "primary"),
            ("📜 导出油猴脚本", on_export_userscript, "tonal"),
        ):
            button = QPushButton(name)
            button.setProperty(role, True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setEnabled(callback is not None)
            if callback is not None:
                button.clicked.connect(lambda _checked=False, export=callback: export())
            exports.addWidget(button, 1)
        root.addLayout(exports)
        footer = QHBoxLayout()
        for browser in ("Edge", "Chrome"):
            button = QPushButton(f"复制 {browser} 扩展页")
            address = f"{browser.lower()}://extensions"
            button.setToolTip(address)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, url=address: self._copy_address(url))
            footer.addWidget(button)
        self._copy_hint = QLabel()
        self._copy_hint.setProperty("muted", True)
        footer.addWidget(self._copy_hint, 1)
        close = QPushButton("关闭")
        close.clicked.connect(self.accept)
        close.setDefault(True)
        footer.addWidget(close)
        root.addLayout(footer)

    def _copy_address(self, address: str) -> None:
        QGuiApplication.clipboard().setText(address)
        self._copy_hint.setText("已复制 " + address.split(":")[0].capitalize() + " 地址")

    def _illustration(self, step: int) -> QPixmap:
        """Draw miniature browser views in logical pixels without external assets."""
        pal = self._palette
        image = QPixmap(320, 196)
        image.setDevicePixelRatio(2.0)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)

            def box(x: int, y: int, w: int, h: int, color: str, radius: int = 5) -> None:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(color))
                painter.drawRoundedRect(x, y, w, h, radius, radius)

            def label(x: int, y: int, text: str, color: str) -> None:
                font = painter.font()
                font.setPixelSize(11)
                font.setBold(True)
                painter.setFont(font)
                painter.setPen(QColor(color))
                painter.drawText(x, y, text)

            box(0, 0, 160, 98, pal.border, 12)
            box(1, 1, 158, 96, pal.bg_primary, 11)
            for i, color in enumerate((pal.accent, pal.text_secondary, pal.border)):
                box(11 + i * 9, 10, 5, 5, color, 2)
            box(44, 8, 104, 9, pal.bg_elevated)
            if step == 1:
                label(13, 40, "开发者模式", pal.text_primary)
                box(115, 27, 31, 17, pal.accent, 8)
                box(131, 29, 13, 13, pal.bg_primary, 6)
                box(12, 55, 136, 29, pal.bg_elevated, 8)
                label(19, 74, "＋ 加载已解压的扩展程序", pal.accent)
            elif step == 2:
                label(13, 38, "网页听歌伴侣", pal.text_primary)
                label(111, 38, "已连接", pal.accent)
                for i, height in enumerate((6, 10, 18, 12, 22, 14, 8, 16, 10, 6, 12, 20, 14, 8, 4, 10, 6)):
                    box(14 + 8 * i, 59 - height // 2, 4, height, pal.accent if i < 10 else pal.border, 2)
                box(13, 79, 134, 4, pal.border, 2)
                box(13, 79, 78, 4, pal.accent, 2)
            else:
                box(10, 24, 140, 64, pal.bg_elevated, 7)
                label(20, 43, "▶  视频播放中", pal.text_secondary)
                box(60, 56, 84, 24, pal.accent, 12)
                label(71, 72, "♫ 无限歌词", pal.bg_primary)
        finally:
            painter.end()
        return image


# ---------------------------------------------------------------------------
# 2. FeedbackDialog (Built-in official /app/api/feedback form + daily log)
# ---------------------------------------------------------------------------


class _LogPreviewDialog(QDialog):
    """Read-only modal previewing today's redacted daily diagnostic log."""

    def __init__(
        self,
        log_text: str,
        summary: str,
        palette: ThemePalette | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        _apply_dialog_chrome(self, palette, "今日脱敏运行日志预览")
        self.resize(720, 520)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        head = QHBoxLayout()
        lbl = QLabel(summary or "今日脱敏日志")
        lbl.setProperty("subheading", True)
        lbl.setWordWrap(True)
        head.addWidget(lbl, 1)

        copy_btn = QPushButton("复制日志内容")
        copy_btn.setProperty("tonal", True)
        copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        copy_btn.clicked.connect(lambda: self._copy_text(log_text, copy_btn))
        head.addWidget(copy_btn)
        root.addLayout(head)

        tip = QLabel("已自动脱敏处理：用户目录路径、Token、Cookie 与 API 密钥均已替换为占位符。")
        tip.setProperty("muted", True)
        root.addWidget(tip)

        editor = QPlainTextEdit(self)
        editor.setReadOnly(True)
        editor.setPlainText(log_text or "（今日暂无日志内容）")
        mono = QFont("Cascadia Mono" if sys.platform == "win32" else "Monospace")
        mono.setStyleHint(QFont.StyleHint.Monospace)
        mono.setPointSize(10)
        editor.setFont(mono)
        root.addWidget(editor, 1)

        close_row = QHBoxLayout()
        close_row.addStretch(1)
        close_btn = QPushButton("关闭预览")
        close_btn.setProperty("primary", True)
        close_btn.clicked.connect(self.accept)
        close_row.addWidget(close_btn)
        root.addLayout(close_row)

    @staticmethod
    def _copy_text(text: str, button: QPushButton) -> None:
        cb = QGuiApplication.clipboard()
        if cb is not None:
            cb.setText(text)
            button.setText("✓ 已复制")


class FeedbackDialog(QDialog):
    """Prominent in-app feedback dialog posting to official /app/api/feedback."""

    feedback_submitted = Signal(int, bool)  # feedback_id, attached_log

    def __init__(
        self,
        *,
        system: SystemIntegration | None = None,
        logger: DailyLogManager | None = None,
        active_players_provider: Callable[[], list[str]] | None = None,
        active_players: list[str] | None = None,
        palette: ThemePalette | None = None,
        parent: QWidget | None = None,
        render_backend: str = "",
        gpu_renderer: str = "",
        gpu_gl_version: str = "",
        gpu_bench_ms: float = 0.0,
        gpu_auto_optimized: bool = False,
        max_render_fps: int = 0,
        retro_mode: bool = False,
    ) -> None:
        super().__init__(parent)
        self._system = system
        self._logger = logger or get_logger()
        self._players_provider = active_players_provider
        self._render_backend = render_backend
        self._gpu_diagnostics = {
            "gpu_renderer": gpu_renderer, "gpu_gl_version": gpu_gl_version,
            "gpu_bench_ms": gpu_bench_ms, "gpu_auto_optimized": gpu_auto_optimized,
            "max_render_fps": max_render_fps,
        }
        self._retro_mode = retro_mode
        self._initial_players = list(active_players or [])
        self._palette = _apply_dialog_chrome(self, palette, f"提交反馈 · {APP_NAME} v{APP_VERSION}")
        self.resize(680, 660)
        self.setMinimumSize(560, 520)

        self._diagnostics: dict[str, Any] = {}
        self._diagnostics_detail: str = ""
        self._log_preview_text: str = ""
        self._log_gzip_b64: str = ""
        self._log_summary: str = "正在扫描今日运行日志..."
        self._log_scan_date: str = ""
        self._submitting = False

        self._scan_queue: queue.Queue[dict[str, Any]] = queue.Queue()
        self._submit_queue: queue.Queue[dict[str, Any]] = queue.Queue()

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(80)
        self._poll_timer.timeout.connect(self._drain_queues)
        self._poll_timer.start()

        self._build_ui()
        self.rescan_environment_and_logs()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        # Header
        header = QHBoxLayout()
        header.setSpacing(12)
        icon_lbl = QLabel()
        icon_lbl.setPixmap(build_octagram_pixmap(40, self._palette))
        header.addWidget(icon_lbl)

        h_col = QVBoxLayout()
        h_col.setSpacing(2)
        title_lbl = QLabel("提交反馈与问题报告")
        title_lbl.setProperty("heading", True)
        sub_lbl = QLabel("直连官方反馈通道（支持关梯子直连兜底），自动附带脱敏环境诊断与今日日志。")
        sub_lbl.setProperty("muted", True)
        sub_lbl.setWordWrap(True)
        h_col.addWidget(title_lbl)
        h_col.addWidget(sub_lbl)
        header.addLayout(h_col, 1)
        root.addLayout(header)

        # Scrollable form body
        form_host = QWidget()
        form = QVBoxLayout(form_host)
        form.setContentsMargins(2, 2, 10, 6)
        form.setSpacing(12)

        # Category + Contact row
        top_row = QHBoxLayout()
        top_row.setSpacing(10)

        cat_col = QVBoxLayout()
        cat_col.setSpacing(4)
        cat_col.addWidget(QLabel("反馈类型"))
        self._category_combo = QComboBox()
        for cat in FEEDBACK_CATEGORIES:
            self._category_combo.addItem(cat)
        cat_col.addWidget(self._category_combo)
        top_row.addLayout(cat_col, 1)

        contact_col = QVBoxLayout()
        contact_col.setSpacing(4)
        contact_col.addWidget(QLabel("联系方式（选填）"))
        self._contact_edit = QLineEdit()
        self._contact_edit.setMaxLength(80)
        self._contact_edit.setPlaceholderText("QQ / 邮箱 / GitHub 账号，方便回复进展")
        contact_col.addWidget(self._contact_edit)
        top_row.addLayout(contact_col, 2)
        form.addLayout(top_row)

        # Message editor
        msg_head = QHBoxLayout()
        msg_lbl = QLabel("问题描述或功能建议 *")
        msg_lbl.setProperty("subheading", True)
        self._char_count_lbl = QLabel(f"0 / {MAX_FEEDBACK_CONTENT_CHARS}")
        self._char_count_lbl.setProperty("muted", True)
        msg_head.addWidget(msg_lbl)
        msg_head.addStretch(1)
        msg_head.addWidget(self._char_count_lbl)
        form.addLayout(msg_head)

        self._message_edit = QPlainTextEdit()
        self._message_edit.setMinimumHeight(130)
        self._message_edit.setPlaceholderText(
            "请简述你遇到的问题、复现步骤或建议（至少 4 个字）。\n"
            "例如：在 KDE Plasma 6 Wayland 下开启 3D 提词后，点击穿透正常，但某首歌词没有自动切到译文……"
        )
        self._message_edit.textChanged.connect(self._on_message_changed)
        form.addWidget(self._message_edit)

        # Diagnostics card
        diag_card = QFrame()
        diag_card.setObjectName("Card")
        diag_card.setProperty("card", True)
        d_lay = QVBoxLayout(diag_card)
        d_lay.setContentsMargins(14, 12, 14, 12)
        d_lay.setSpacing(8)

        d_head = QHBoxLayout()
        d_title = QLabel("自动扫描的系统与播放器诊断（不含歌名/隐私）")
        d_title.setProperty("subheading", True)
        d_head.addWidget(d_title, 1)

        self._rescan_btn = QPushButton("↻ 重新扫描")
        self._rescan_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._rescan_btn.clicked.connect(self.rescan_environment_and_logs)
        d_head.addWidget(self._rescan_btn)

        self._copy_diag_btn = QPushButton("复制诊断")
        self._copy_diag_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._copy_diag_btn.clicked.connect(self._copy_diagnostics)
        d_head.addWidget(self._copy_diag_btn)
        d_lay.addLayout(d_head)

        self._diag_preview = QLabel("正在采集系统环境信息...")
        self._diag_preview.setProperty("muted", True)
        self._diag_preview.setWordWrap(True)
        self._diag_preview.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        d_lay.addWidget(self._diag_preview)
        form.addWidget(diag_card)

        # Daily Log attachment card
        log_card = QFrame()
        log_card.setObjectName("HighlightCard")
        log_card.setProperty("highlight", True)
        l_lay = QVBoxLayout(log_card)
        l_lay.setContentsMargins(14, 12, 14, 12)
        l_lay.setSpacing(8)

        l_top = QHBoxLayout()
        self._attach_log_cb = QCheckBox("附带今日脱敏运行日志（推荐，已自动脱敏路径与密钥）")
        self._attach_log_cb.setChecked(True)
        l_top.addWidget(self._attach_log_cb, 1)

        self._view_log_btn = QPushButton("查看今日日志")
        self._view_log_btn.setProperty("tonal", True)
        self._view_log_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._view_log_btn.clicked.connect(self._open_log_preview)
        l_top.addWidget(self._view_log_btn)
        l_lay.addLayout(l_top)

        self._log_summary_lbl = QLabel("正在扫描今日日志...")
        self._log_summary_lbl.setProperty("muted", True)
        self._log_summary_lbl.setWordWrap(True)
        l_lay.addWidget(self._log_summary_lbl)
        form.addWidget(log_card)

        root.addWidget(_wrap_scroll(form_host, self), 1)

        # Status banner
        self._status_lbl = QLabel()
        self._status_lbl.setWordWrap(True)
        self._status_lbl.setVisible(False)
        root.addWidget(self._status_lbl)

        # Footer action bar
        footer = QHBoxLayout()
        footer.setSpacing(10)

        web_btn = QPushButton("↗ 官网反馈页")
        web_btn.setProperty("ghost", True)
        web_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        web_btn.clicked.connect(lambda: _open_url(FEEDBACK_PAGE_URL, self._system))
        footer.addWidget(web_btn)
        footer.addStretch(1)

        cancel_btn = QPushButton("关闭")
        cancel_btn.clicked.connect(self.reject)
        footer.addWidget(cancel_btn)

        self._submit_btn = QPushButton("✦ 提交反馈")
        self._submit_btn.setProperty("primary", True)
        self._submit_btn.setMinimumWidth(128)
        self._submit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._submit_btn.clicked.connect(self._on_submit)
        footer.addWidget(self._submit_btn)
        root.addLayout(footer)

    def _collect_players(self) -> list[str]:
        if self._players_provider is not None:
            try:
                return list(self._players_provider() or [])
            except Exception:
                pass
        return list(self._initial_players)

    def rescan_environment_and_logs(self) -> None:
        """Refresh OS/DE/player diagnostics and today's redacted daily log bundle."""
        self._rescan_btn.setEnabled(False)
        self._rescan_btn.setText("扫描中...")
        self._log_summary_lbl.setText("正在扫描今日脱敏运行日志...")
        players = self._collect_players()

        # Capture ALL Qt/QGuiApplication metrics strictly on the GUI thread before launching worker!
        screen_desc = ""
        qpa_name = ""
        qt_ver = ""
        try:
            qt_ver = str(qVersion() or "")
            qpa_name = str(QGuiApplication.platformName() or "").strip()
            scr = QApplication.primaryScreen()
            if scr is not None:
                geo = scr.geometry()
                dpr = scr.devicePixelRatio()
                screen_desc = f"{geo.width()}×{geo.height()} @{dpr:.2g}x"
        except Exception:
            pass

        def _worker() -> None:
            if self._system is not None:
                try:
                    sig = inspect.signature(self._system.collect_diagnostics)
                    if "screen_info" in sig.parameters or any(
                        p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                    ):
                        diag = dict(
                            self._system.collect_diagnostics(
                                active_players=players,
                                screen_info=screen_desc,
                            )
                            or {}
                        )
                    else:
                        diag = dict(self._system.collect_diagnostics(active_players=players) or {})
                except Exception:
                    diag = {}
            else:
                env = _default_env_info(None)
                diag = {
                    "os": env.os_name,
                    "distro": env.distro_name,
                    "session_type": env.session_type,
                    "desktop_env": env.desktop_env,
                    "qpa_platform": getattr(env, "qpa_platform", "") or qpa_name,
                    "layer_shell_capable": env.layer_shell_capable,
                    "layer_shell_lib_loaded": bool(getattr(env, "layer_shell_lib_loaded", env.layer_shell_loaded)),
                    "layer_shell_loaded": env.layer_shell_loaded,
                    "layer_shell_protocol_active": bool(getattr(env, "layer_shell_protocol_active", False)),
                    "layer_shell_load_error": getattr(env, "layer_shell_load_error", ""),
                    "gnome_wayland_limited": env.gnome_wayland_limited,
                    "players": players,
                }
            if screen_desc and not diag.get("screen"):
                diag["screen"] = screen_desc
            if qpa_name and not diag.get("qpa_platform"):
                diag["qpa_platform"] = qpa_name
            if qt_ver and not diag.get("qt_version"):
                diag["qt_version"] = qt_ver
            if "players" not in diag and "active_players" not in diag:
                diag["players"] = players
            if self._render_backend:
                diag["render_backend"] = self._render_backend
            diag.update(self._gpu_diagnostics)
            diag["retro_mode"] = self._retro_mode

            try:
                preview_text, gzip_b64, summary = self._logger.build_feedback_attachment()
                preview_text, gzip_b64 = _trim_log_to_caps(preview_text, gzip_b64)
            except Exception:
                preview_text, gzip_b64, summary = "", "", "读取今日日志失败，可直接提交反馈或稍后重试。"

            self._scan_queue.put(
                {
                    "diagnostics": diag,
                    "preview_text": preview_text,
                    "gzip_b64": gzip_b64,
                    "summary": summary,
                    "date": datetime.date.today().isoformat(),
                }
            )

        threading.Thread(target=_worker, daemon=True, name="wuxian-feedback-scan").start()

    def _drain_queues(self) -> None:
        while not self._scan_queue.empty():
            try:
                res = self._scan_queue.get_nowait()
            except queue.Empty:
                break
            self._diagnostics = res["diagnostics"]
            _, self._diagnostics_detail = _format_diagnostics_for_feedback(self._diagnostics)
            self._log_preview_text = res["preview_text"]
            self._log_gzip_b64 = res["gzip_b64"]
            self._log_summary = res["summary"]
            self._log_scan_date = res["date"]

            self._diag_preview.setText(self._diagnostics_detail)
            if self._log_gzip_b64:
                kb = len(self._log_gzip_b64) / 1024.0
                self._log_summary_lbl.setText(f"{self._log_summary} · 压缩包 {kb:.1f} KB")
                self._view_log_btn.setEnabled(True)
            else:
                self._log_summary_lbl.setText(f"{self._log_summary}（将仅提交文字与环境诊断）")
                self._view_log_btn.setEnabled(bool(self._log_preview_text))
            self._rescan_btn.setEnabled(True)
            self._rescan_btn.setText("↻ 重新扫描")

        while not self._submit_queue.empty():
            try:
                res = self._submit_queue.get_nowait()
            except queue.Empty:
                break
            self._submitting = False
            self._submit_btn.setEnabled(True)
            self._submit_btn.setText("✦ 提交反馈")
            if res.get("ok"):
                fb_id = int(res.get("id", 0))
                attached = bool(res.get("attached"))
                tag = "（已附带今日脱敏日志）" if attached else ""
                self._show_status(f"✓ 反馈已成功提交！编号 #{fb_id} {tag}，感谢你帮助无限歌词变得更好！", "ok")
                self._message_edit.clear()
                self.feedback_submitted.emit(fb_id, attached)
            else:
                self._show_status(str(res.get("error") or "提交失败，内容已保留，请稍后再试。"), "err")

    def _on_message_changed(self) -> None:
        text = self._message_edit.toPlainText()
        n = len(text.strip())
        self._char_count_lbl.setText(f"{n} / {MAX_FEEDBACK_CONTENT_CHARS}")
        self._char_count_lbl.setProperty("accent", n > MAX_FEEDBACK_CONTENT_CHARS)
        self._char_count_lbl.style().unpolish(self._char_count_lbl)
        self._char_count_lbl.style().polish(self._char_count_lbl)

    def _show_status(self, message: str, level: str) -> None:
        self._status_lbl.setText(message)
        self._status_lbl.setProperty("status", level)
        self._status_lbl.style().unpolish(self._status_lbl)
        self._status_lbl.style().polish(self._status_lbl)
        self._status_lbl.setVisible(True)

    def _copy_diagnostics(self) -> None:
        cb = QGuiApplication.clipboard()
        if cb is not None and self._diagnostics_detail:
            cb.setText(self._diagnostics_detail)
            self._copy_diag_btn.setText("✓ 已复制")
            QTimer.singleShot(1800, lambda: self._copy_diag_btn.setText("复制诊断"))

    def _open_log_preview(self) -> None:
        dlg = _LogPreviewDialog(
            self._log_preview_text,
            self._log_summary,
            palette=self._palette,
            parent=self,
        )
        dlg.exec()

    def _on_submit(self) -> None:
        if self._submitting:
            return
        attach = self._attach_log_cb.isChecked() and bool(self._log_gzip_b64)
        if attach and self._log_scan_date and self._log_scan_date != datetime.date.today().isoformat():
            self._show_status("日期已跨天，请点击「重新扫描」更新今日日志，或取消附带日志后提交。", "warn")
            return
        try:
            payload, body_bytes = build_feedback_payload(
                message=self._message_edit.toPlainText(),
                category=self._category_combo.currentText(),
                contact=self._contact_edit.text(),
                diagnostics=self._diagnostics,
                log_gzip_b64=self._log_gzip_b64 if attach else "",
                log_summary=self._log_summary if attach else "",
            )
        except ValueError as exc:
            self._show_status(str(exc), "warn")
            return

        attached_flag = bool(payload.get("log_gzip_b64"))
        self._submitting = True
        self._submit_btn.setEnabled(False)
        self._submit_btn.setText("提交中...")
        self._show_status("正在发送反馈到官方通道...", "warn")

        def _post_worker() -> None:
            try:
                resp = request_with_proxy_fallback(
                    "POST",
                    FEEDBACK_API_URL,
                    data=body_bytes,
                    headers={"Content-Type": "application/json; charset=utf-8"},
                    timeout=(5.0, 18.0),
                    allow_redirects=False,
                )
                try:
                    data = resp.json()
                except Exception:
                    data = None
                if isinstance(data, dict):
                    if resp.status_code == 200 and data.get("ok") is True and isinstance(data.get("id"), int):
                        self._logger.info("Submitted in-app feedback #%s (attached_log=%s)", data["id"], attached_flag)
                        self._submit_queue.put({"ok": True, "id": data["id"], "attached": attached_flag})
                        return
                    err = str(data.get("error") or "").strip()
                    if err:
                        self._submit_queue.put({"ok": False, "error": err[:300]})
                        return
                self._submit_queue.put(
                    {"ok": False, "error": f"服务器返回异常状态（HTTP {resp.status_code}），内容已保留，请稍后再试。"}
                )
            except Exception as exc:
                self._logger.warning("In-app feedback network failure: %s", type(exc).__name__)
                self._submit_queue.put(
                    {"ok": False, "error": "暂时无法连接官网，内容已保留。请稍后再试，或点击左下角打开官网反馈页。"}
                )

        threading.Thread(target=_post_worker, daemon=True, name="wuxian-feedback-post").start()

    def closeEvent(self, event) -> None:
        self._poll_timer.stop()
        super().closeEvent(event)


# ---------------------------------------------------------------------------
# 3. ReleaseAnnouncementDialog
# ---------------------------------------------------------------------------


def should_show_announcement(
    config: ConfigManager, version: str = APP_VERSION, *, announcement: dict[str, Any] | None = None
) -> bool:
    """Only explicitly enabled, unread announcements may open automatically."""
    ann = announcement if announcement is not None else RELEASE_ANNOUNCEMENT
    if not bool(ann.get("popup_enabled", False)):
        return False
    if config.get("release_announcement", "suppress", default=False):
        return False
    seen = str(config.get("release_announcement", "last_seen_version", default="") or "").strip()
    return seen != str(version or APP_VERSION).strip()


class ReleaseAnnouncementDialog(QDialog):
    """Per-version release announcement modal with 乐友广场 CTA and opt-out checkbox."""

    community_requested = Signal()

    def __init__(
        self,
        config: ConfigManager | None = None,
        *,
        announcement: dict[str, Any] | None = None,
        palette: ThemePalette | None = None,
        on_open_community: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._config = config
        self._announcement = dict(announcement or RELEASE_ANNOUNCEMENT)
        self._on_open_community = on_open_community
        self._version = str(self._announcement.get("version") or APP_VERSION)
        badge = str(self._announcement.get("badge") or f"v{self._version} 更新公告")
        self._palette = _apply_dialog_chrome(self, palette, f"{badge} · {APP_NAME}")
        self.resize(650, 560)
        self.setMinimumSize(520, 440)

        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 18)
        root.setSpacing(14)

        # Hero header
        hero = QFrame()
        hero.setObjectName("HighlightCard")
        hero.setProperty("highlight", True)
        h_lay = QHBoxLayout(hero)
        h_lay.setContentsMargins(18, 16, 18, 16)
        h_lay.setSpacing(14)

        icon_lbl = QLabel()
        icon_lbl.setPixmap(build_octagram_pixmap(54, self._palette))
        h_lay.addWidget(icon_lbl, 0, Qt.AlignmentFlag.AlignTop)

        text_col = QVBoxLayout()
        text_col.setSpacing(5)
        badge_lbl = QLabel(str(self._announcement.get("badge") or f"v{self._version} 更新公告"))
        badge_lbl.setProperty("badge", True)
        badge_lbl.setSizePolicy(badge_lbl.sizePolicy().horizontalPolicy(), badge_lbl.sizePolicy().verticalPolicy())
        badge_row = QHBoxLayout()
        badge_row.addWidget(badge_lbl)
        badge_row.addStretch(1)
        text_col.addLayout(badge_row)

        title_lbl = QLabel(str(self._announcement.get("title") or f"{APP_NAME} v{self._version}"))
        title_lbl.setProperty("heading", True)
        title_lbl.setWordWrap(True)
        text_col.addWidget(title_lbl)

        subtitle = str(self._announcement.get("subtitle") or "")
        if subtitle:
            sub_lbl = QLabel(subtitle)
            sub_lbl.setProperty("muted", True)
            sub_lbl.setWordWrap(True)
            text_col.addWidget(sub_lbl)
        h_lay.addLayout(text_col, 1)
        root.addWidget(hero)

        # Highlights scroll list
        body = QWidget()
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(2, 2, 10, 4)
        body_lay.setSpacing(10)
        for item in self._announcement.get("highlights") or ():
            if isinstance(item, (tuple, list)) and len(item) >= 2:
                body_lay.addWidget(_make_info_card(str(item[0]), str(item[1])))
            elif isinstance(item, dict):
                body_lay.addWidget(_make_info_card(str(item.get("title", "")), str(item.get("body", ""))))
        body_lay.addStretch(1)
        root.addWidget(_wrap_scroll(body, self), 1)

        # Opt-out checkbox synced with config
        self._suppress_cb = QCheckBox("以后不再接收版本更新公告")
        if self._config is not None:
            self._suppress_cb.setChecked(bool(self._config.get("release_announcement", "suppress", default=False)))
        self._suppress_cb.toggled.connect(self._persist_preferences)
        root.addWidget(self._suppress_cb)

        # Footer buttons
        footer = QHBoxLayout()
        footer.setSpacing(10)

        community_btn = QPushButton("✦ 立即进入乐友广场")
        community_btn.setProperty("primary", True)
        community_btn.setMinimumHeight(38)
        community_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        community_btn.clicked.connect(self._on_community_clicked)
        footer.addWidget(community_btn, 1)

        close_btn = QPushButton("我知道了")
        close_btn.setMinimumHeight(38)
        close_btn.setMinimumWidth(110)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self._on_acknowledge)
        footer.addWidget(close_btn)
        root.addLayout(footer)

    def _persist_preferences(self) -> None:
        if self._config is None:
            return
        self._config.set("release_announcement", "suppress", bool(self._suppress_cb.isChecked()), save=False)
        self._config.set("release_announcement", "last_seen_version", self._version, save=True)

    def _on_community_clicked(self) -> None:
        self._persist_preferences()
        self.community_requested.emit()
        if self._on_open_community is not None:
            self._on_open_community()
        self.accept()

    def _on_acknowledge(self) -> None:
        self._persist_preferences()
        self.accept()

    def reject(self) -> None:
        self._persist_preferences()
        super().reject()


# ---------------------------------------------------------------------------
# 4. LyricEditorDialog (Dark manual bilingual LRC editor + ±10s offset)
# ---------------------------------------------------------------------------


SAMPLE_BILINGUAL_LRC = """[00:00.00]八芒星映照夜空
[00:00.00]Eight-pointed stars illuminate the night sky
[00:04.50]旋律在桌面轻轻流淌
[00:04.50]Melodies drift gently across the desktop
"""


def _format_offset_ms(offset_ms: int) -> str:
    if offset_ms == 0:
        return "0.00 秒（标准同步）"
    sec = offset_ms / 1000.0
    direction = "延后显示" if offset_ms > 0 else "提前显示"
    return f"{sec:+.2f} 秒（{direction}）"


class LyricEditorDialog(QDialog):
    """Dark-themed manual bilingual LRC editor + per-song ±10s offset slider."""

    offset_changed = Signal(int)
    lyric_saved = Signal(str, int)
    lyric_saved_detail = Signal(str, int, bool)  # lrc_text, offset_ms, lyric_changed
    restore_online_requested = Signal()

    def __init__(
        self,
        *,
        track: TrackInfo | None = None,
        initial_lrc: str = "",
        initial_offset_ms: int | None = None,
        config: ConfigManager | None = None,
        palette: ThemePalette | None = None,
        on_save: Callable[..., Any] | None = None,
        on_restore_online: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._track = track
        self._config = config
        self._on_save = on_save
        self._on_restore_online = on_restore_online
        self.restored_online: bool = False
        self._initial_lrc_norm: str = str(initial_lrc or "").replace("\r\n", "\n")
        self.lyric_changed: bool = False
        self.saved_lrc: str = str(initial_lrc or "")

        if initial_offset_ms is None and config is not None and track is not None and track.is_valid:
            offset = config.get_track_offset_ms(track.identity_key)
        else:
            offset = int(initial_offset_ms or 0)
        self._offset_ms = max(-10000, min(10000, offset))

        track_label = f"{track.title} - {track.artist}" if (track and track.is_valid) else "当前歌曲"
        self._palette = _apply_dialog_chrome(self, palette, f"手动编辑双语歌词与偏移 · {track_label}")
        self.resize(720, 620)
        self.setMinimumSize(560, 480)

        self._build_ui(initial_lrc)

    def _build_ui(self, initial_lrc: str) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        # Track header
        track_title = self._track.title if (self._track and self._track.is_valid) else "未检测到正在播放的歌曲"
        track_artist = self._track.artist if (self._track and self._track.artist) else "编辑后的内容将作为本曲本地自定义歌词"
        head_lbl = QLabel(f"♪ {track_title}")
        head_lbl.setProperty("heading", True)
        sub_lbl = QLabel(track_artist)
        sub_lbl.setProperty("muted", True)
        root.addWidget(head_lbl)
        root.addWidget(sub_lbl)

        # Per-song ±10s offset card
        offset_card = QFrame()
        offset_card.setObjectName("HighlightCard")
        offset_card.setProperty("highlight", True)
        o_lay = QVBoxLayout(offset_card)
        o_lay.setContentsMargins(16, 12, 16, 12)
        o_lay.setSpacing(8)

        o_head = QHBoxLayout()
        o_title = QLabel("单曲时间轴偏移（±10 秒实时微调）")
        o_title.setProperty("subheading", True)
        self._offset_badge = QLabel(_format_offset_ms(self._offset_ms))
        self._offset_badge.setProperty("badge", True)
        o_head.addWidget(o_title)
        o_head.addStretch(1)
        o_head.addWidget(self._offset_badge)
        o_lay.addLayout(o_head)

        self._offset_slider = QSlider(Qt.Orientation.Horizontal)
        self._offset_slider.setRange(-10000, 10000)
        self._offset_slider.setSingleStep(100)
        self._offset_slider.setPageStep(500)
        self._offset_slider.setValue(self._offset_ms)
        self._offset_slider.valueChanged.connect(self._on_offset_changed)
        o_lay.addWidget(self._offset_slider)

        nudge_row = QHBoxLayout()
        nudge_row.setSpacing(6)
        for label, delta in (
            ("-1.0s", -1000),
            ("-0.5s", -500),
            ("-0.1s", -100),
            ("归零 0s", 0),
            ("+0.1s", 100),
            ("+0.5s", 500),
            ("+1.0s", 1000),
        ):
            btn = QPushButton(label)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            if delta == 0:
                btn.clicked.connect(lambda: self.set_offset_ms(0))
            else:
                btn.clicked.connect(lambda _checked=False, d=delta: self.set_offset_ms(self._offset_ms + d))
            nudge_row.addWidget(btn)
        o_lay.addLayout(nudge_row)
        root.addWidget(offset_card)

        # Editor toolbar
        tool_row = QHBoxLayout()
        tool_row.setSpacing(8)
        e_lbl = QLabel("双语 LRC 歌词文本（相同时间戳连续两行即识别为原文 + 译文）")
        e_lbl.setProperty("muted", True)
        tool_row.addWidget(e_lbl, 1)

        import_btn = QPushButton("导入 .lrc")
        import_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        import_btn.clicked.connect(self._import_lrc_file)
        tool_row.addWidget(import_btn)

        sample_btn = QPushButton("插入样例")
        sample_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        sample_btn.clicked.connect(self._insert_sample)
        tool_row.addWidget(sample_btn)

        clear_btn = QPushButton("清空")
        clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        clear_btn.clicked.connect(lambda: self._editor.clear())
        tool_row.addWidget(clear_btn)
        root.addLayout(tool_row)

        # Dark monospace LRC editor
        self._editor = QPlainTextEdit(self)
        self._editor.setPlainText(initial_lrc or "")
        self._editor.setPlaceholderText(
            "[00:12.34]这里填写原文歌词\n"
            "[00:12.34]这里填写对应译文（可选，时间戳与上一行相同即可）"
        )
        mono = QFont("Cascadia Mono" if sys.platform == "win32" else "Monospace")
        mono.setStyleHint(QFont.StyleHint.Monospace)
        mono.setPointSize(11)
        self._editor.setFont(mono)
        self._editor.textChanged.connect(self._on_editor_text_changed)
        root.addWidget(self._editor, 1)

        # Inline error feedback banner (stays open if save fails)
        self._error_lbl = QLabel()
        self._error_lbl.setProperty("status", "err")
        self._error_lbl.setWordWrap(True)
        self._error_lbl.setVisible(False)
        root.addWidget(self._error_lbl)

        # Action footer
        footer = QHBoxLayout()
        footer.setSpacing(10)

        restore_btn = QPushButton("↺ 恢复在线搜词")
        restore_btn.setProperty("danger", True)
        restore_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        restore_btn.setToolTip("清除本曲的手动歌词覆盖并重新从在线词源检索")
        restore_btn.clicked.connect(self._handle_restore_online)
        footer.addWidget(restore_btn)
        footer.addStretch(1)

        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        footer.addWidget(cancel_btn)

        save_btn = QPushButton("✦ 保存并应用歌词")
        save_btn.setProperty("primary", True)
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.clicked.connect(self._handle_save)
        footer.addWidget(save_btn)
        root.addLayout(footer)

    def offset_ms(self) -> int:
        return self._offset_ms

    def lrc_text(self) -> str:
        return self._editor.toPlainText()

    def set_offset_ms(self, value: int) -> None:
        clamped = max(-10000, min(10000, int(value)))
        self._offset_slider.setValue(clamped)

    def _on_offset_changed(self, value: int) -> None:
        self._offset_ms = max(-10000, min(10000, int(value)))
        self._offset_badge.setText(_format_offset_ms(self._offset_ms))
        self.offset_changed.emit(self._offset_ms)

    def _import_lrc_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "导入本地 LRC 歌词文件",
            str(Path.home()),
            "LRC 歌词文件 (*.lrc *.txt);;所有文件 (*)",
        )
        if not path:
            return
        try:
            text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
            self._editor.setPlainText(text)
        except OSError as exc:
            QMessageBox.warning(self, "读取失败", f"无法读取所选歌词文件：{exc}")

    def _insert_sample(self) -> None:
        cur = self._editor.toPlainText().strip()
        if cur:
            self._editor.appendPlainText("\n" + SAMPLE_BILINGUAL_LRC.strip())
        else:
            self._editor.setPlainText(SAMPLE_BILINGUAL_LRC.strip())

    def _handle_restore_online(self) -> None:
        self.restored_online = True
        if self._config is not None and self._track is not None and self._track.is_valid:
            self._config.set_track_offset_ms(self._track.identity_key, 0)
        self.restore_online_requested.emit()
        if self._on_restore_online is not None:
            self._on_restore_online()
        self.accept()

    def _compute_lyric_changed(self) -> bool:
        current = self._editor.toPlainText().replace("\r\n", "\n")
        return current != self._initial_lrc_norm

    def _on_editor_text_changed(self) -> None:
        self.lyric_changed = self._compute_lyric_changed()
        if not self._error_lbl.isHidden():
            self._error_lbl.setVisible(False)

    def _show_error(self, message: str) -> None:
        self._error_lbl.setText(message)
        self._error_lbl.setProperty("status", "err")
        self._error_lbl.style().unpolish(self._error_lbl)
        self._error_lbl.style().polish(self._error_lbl)
        self._error_lbl.setVisible(True)

    def _invoke_save_callback(self, lrc_text: str, offset_ms: int, lyric_changed: bool) -> tuple[bool, str]:
        if self._on_save is None:
            return True, ""
        try:
            sig = inspect.signature(self._on_save)
            params = list(sig.parameters.values())
            accepts_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)
            accepts_kw = "lyric_changed" in sig.parameters or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in params
            )
            positional_count = sum(
                1
                for p in params
                if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
            )
            if accepts_varargs or positional_count >= 3:
                result = self._on_save(lrc_text, offset_ms, lyric_changed)
            elif accepts_kw:
                result = self._on_save(lrc_text, offset_ms, lyric_changed=lyric_changed)
            else:
                result = self._on_save(lrc_text, offset_ms)
        except Exception as exc:
            return False, str(exc) or "保存歌词失败，请检查内容后重试。"

        if result is None:
            return True, ""
        if isinstance(result, tuple):
            ok = bool(result[0]) if len(result) >= 1 else True
            err = str(result[1]) if len(result) >= 2 and result[1] else ""
            return ok, err
        if isinstance(result, bool):
            return result, ""
        return True, ""

    def _handle_save(self) -> None:
        self.restored_online = False
        self.saved_lrc = self._editor.toPlainText()
        self.lyric_changed = self._compute_lyric_changed()
        ok, err = self._invoke_save_callback(self.saved_lrc, self._offset_ms, self.lyric_changed)
        if not ok:
            self._show_error(err or "未能保存歌词，请检查 LRC 格式或权限后重试。")
            return
        if self._config is not None and self._track is not None and self._track.is_valid:
            self._config.set_track_offset_ms(self._track.identity_key, self._offset_ms)
        self.lyric_saved.emit(self.saved_lrc, self._offset_ms)
        self.lyric_saved_detail.emit(self.saved_lrc, self._offset_ms, self.lyric_changed)
        self.accept()


# ---------------------------------------------------------------------------
# 5. FontLibraryDialog (Named typography preset manager + .ttf/.otf importer)
# ---------------------------------------------------------------------------

_FONT_FILE_EXTENSIONS: frozenset[str] = frozenset({".ttf", ".otf", ".ttc"})
_LOADED_FONT_PATHS: dict[str, list[str]] = {}


def _canonical_font_key(path: Path) -> str:
    try:
        resolved = path.resolve()
    except OSError:
        resolved = path
    return os.path.normcase(str(resolved))


def _register_font_file_cached(path: Path) -> list[str]:
    key = _canonical_font_key(path)
    if key in _LOADED_FONT_PATHS:
        return list(_LOADED_FONT_PATHS[key])
    if not path.is_file():
        return []
    font_id = QFontDatabase.addApplicationFont(str(path))
    if font_id < 0:
        return []
    families = [str(f) for f in QFontDatabase.applicationFontFamilies(font_id) if str(f).strip()]
    _LOADED_FONT_PATHS[key] = families
    return list(families)


def load_registered_custom_fonts(config: ConfigManager) -> list[str]:
    """Load persisted & auto-discovered .ttf/.otf/.ttc fonts into Qt's QFontDatabase (cached)."""
    configured: list[str] = [str(p) for p in (config.get("font_library", "custom_font_files", default=[]) or []) if p]
    seen_keys: set[str] = set()
    merged: list[str] = []

    for raw_path in configured:
        p = Path(raw_path)
        key = _canonical_font_key(p)
        if key not in seen_keys:
            seen_keys.add(key)
            merged.append(raw_path)

    # Auto-scan persistent fonts directories (both user data_dir/fonts and config_dir/fonts)
    scan_dirs: list[Path] = [get_data_dir() / "fonts"]
    cfg_path = getattr(config, "path", None)
    if cfg_path is not None:
        cfg_fonts = Path(cfg_path).parent / "fonts"
        if _canonical_font_key(cfg_fonts) != _canonical_font_key(scan_dirs[0]):
            scan_dirs.append(cfg_fonts)

    discovered_new = False
    for fonts_dir in scan_dirs:
        if not fonts_dir.is_dir():
            continue
        try:
            entries = sorted(fonts_dir.iterdir(), key=lambda x: x.name.lower())
        except OSError:
            continue
        for entry in entries:
            if not entry.is_file() or entry.suffix.lower() not in _FONT_FILE_EXTENSIONS:
                continue
            key = _canonical_font_key(entry)
            if key not in seen_keys:
                seen_keys.add(key)
                merged.append(str(entry))
                discovered_new = True

    if discovered_new:
        config.set("font_library", "custom_font_files", merged, save=True)

    loaded_families: list[str] = []
    seen_families: set[str] = set()
    for raw_path in merged:
        for fam in _register_font_file_cached(Path(raw_path)):
            if fam not in seen_families:
                seen_families.add(fam)
                loaded_families.append(fam)
    return loaded_families


class FontLibraryDialog(QDialog):
    """Named typography preset manager with custom .ttf/.otf font file import."""

    preset_applied = Signal(str, dict)  # preset_name, preset_data
    fonts_changed = Signal()

    def __init__(
        self,
        config: ConfigManager,
        *,
        palette: ThemePalette | None = None,
        on_apply_preset: Callable[[str, dict[str, Any]], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._config = config
        self._on_apply_preset = on_apply_preset
        self._palette = _apply_dialog_chrome(self, palette, f"字体库与排版预设 · {APP_NAME}")
        self.resize(820, 580)
        self.setMinimumSize(680, 480)

        load_registered_custom_fonts(self._config)
        self._build_ui()
        self._load_current_config_into_editor()
        self._refresh_preset_list()
        self._refresh_custom_font_list()
        self._update_preview()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        # Header
        h_lbl = QLabel("字体库与命名排版预设")
        h_lbl.setProperty("heading", True)
        sub_lbl = QLabel("保存多套常用字体、字号与字距方案，一键切换；支持导入本地 .ttf / .otf 字体文件。")
        sub_lbl.setProperty("muted", True)
        root.addWidget(h_lbl)
        root.addWidget(sub_lbl)

        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.setChildrenCollapsible(False)

        # Left column: Saved presets list
        left_panel = QFrame()
        left_panel.setObjectName("Card")
        left_panel.setProperty("card", True)
        l_lay = QVBoxLayout(left_panel)
        l_lay.setContentsMargins(14, 14, 14, 14)
        l_lay.setSpacing(10)

        l_title = QLabel("已保存排版预设")
        l_title.setProperty("subheading", True)
        l_lay.addWidget(l_title)

        self._preset_list = QListWidget()
        self._preset_list.currentItemChanged.connect(self._on_preset_selected)
        self._preset_list.itemDoubleClicked.connect(lambda _item: self._apply_selected_preset())
        l_lay.addWidget(self._preset_list, 1)

        l_btns = QHBoxLayout()
        l_btns.setSpacing(8)
        self._apply_btn = QPushButton("✦ 应用预设")
        self._apply_btn.setProperty("primary", True)
        self._apply_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._apply_btn.clicked.connect(self._apply_selected_preset)
        l_btns.addWidget(self._apply_btn, 1)

        self._delete_btn = QPushButton("删除")
        self._delete_btn.setProperty("danger", True)
        self._delete_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._delete_btn.clicked.connect(self._delete_selected_preset)
        l_btns.addWidget(self._delete_btn)
        l_lay.addLayout(l_btns)
        splitter.addWidget(left_panel)

        # Right column: Live preview + editor + custom fonts
        right_panel = QFrame()
        right_panel.setObjectName("Card")
        right_panel.setProperty("card", True)
        r_lay = QVBoxLayout(right_panel)
        r_lay.setContentsMargins(16, 14, 16, 14)
        r_lay.setSpacing(10)

        # Live preview stage
        preview_card = QFrame()
        preview_card.setObjectName("HighlightCard")
        preview_card.setProperty("highlight", True)
        preview_card.setMinimumHeight(112)
        p_lay = QVBoxLayout(preview_card)
        p_lay.setContentsMargins(16, 14, 16, 14)
        p_lay.setSpacing(4)
        self._preview_primary = QLabel("八芒星映照暗夜 · 无限歌词")
        self._preview_primary.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._preview_primary.setWordWrap(True)
        self._preview_secondary = QLabel("Stars echo softly across the midnight skyline")
        self._preview_secondary.setProperty("accent", True)
        self._preview_secondary.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._preview_secondary.setWordWrap(True)
        p_lay.addWidget(self._preview_primary)
        p_lay.addWidget(self._preview_secondary)
        r_lay.addWidget(preview_card)

        # Preset name
        name_row = QHBoxLayout()
        name_row.addWidget(QLabel("预设名称："))
        self._name_edit = QLineEdit()
        self._name_edit.setPlaceholderText("例如：暗夜映画大字 / 极简细体 / 日漫手写风")
        name_row.addWidget(self._name_edit, 1)
        r_lay.addLayout(name_row)

        # Font selector + import button
        font_row = QHBoxLayout()
        font_row.setSpacing(8)
        font_row.addWidget(QLabel("字体家族："))
        self._font_combo = QFontComboBox()
        self._font_combo.currentFontChanged.connect(lambda _f: self._update_preview())
        font_row.addWidget(self._font_combo, 1)

        import_btn = QPushButton("＋ 导入 .ttf / .otf")
        import_btn.setProperty("tonal", True)
        import_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        import_btn.clicked.connect(self._import_font_file)
        font_row.addWidget(import_btn)
        r_lay.addLayout(font_row)

        # Typography numeric grid
        nums_row1 = QHBoxLayout()
        nums_row1.setSpacing(12)
        nums_row1.addWidget(QLabel("3D 基准字号："))
        self._base_size_spin = QSpinBox()
        self._base_size_spin.setRange(18, 140)
        self._base_size_spin.setSuffix(" px")
        self._base_size_spin.valueChanged.connect(lambda _v: self._update_preview())
        nums_row1.addWidget(self._base_size_spin)

        nums_row1.addWidget(QLabel("字间距："))
        self._spacing_spin = QSpinBox()
        self._spacing_spin.setRange(-4, 100)
        self._spacing_spin.setSuffix(" px")
        self._spacing_spin.valueChanged.connect(lambda _v: self._update_preview())
        nums_row1.addWidget(self._spacing_spin)

        self._bold_cb = QCheckBox("粗体")
        self._bold_cb.toggled.connect(lambda _c: self._update_preview())
        nums_row1.addWidget(self._bold_cb)

        self._italic_cb = QCheckBox("斜体")
        self._italic_cb.toggled.connect(lambda _c: self._update_preview())
        nums_row1.addWidget(self._italic_cb)
        nums_row1.addStretch(1)
        r_lay.addLayout(nums_row1)

        nums_row2 = QHBoxLayout()
        nums_row2.setSpacing(12)
        nums_row2.addWidget(QLabel("桌面歌词字号："))
        self._bar_size_spin = QSpinBox()
        self._bar_size_spin.setRange(14, 64)
        self._bar_size_spin.setSuffix(" px")
        nums_row2.addWidget(self._bar_size_spin)

        nums_row2.addWidget(QLabel("灵动岛字号："))
        self._island_size_spin = QSpinBox()
        self._island_size_spin.setRange(11, 32)
        self._island_size_spin.setSuffix(" px")
        nums_row2.addWidget(self._island_size_spin)
        nums_row2.addStretch(1)
        r_lay.addLayout(nums_row2)

        # Save buttons
        save_row = QHBoxLayout()
        save_row.setSpacing(8)
        save_only_btn = QPushButton("保存为预设")
        save_only_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_only_btn.clicked.connect(lambda: self._save_preset(apply_after=False))
        save_row.addWidget(save_only_btn)

        save_apply_btn = QPushButton("✦ 保存并立即应用")
        save_apply_btn.setProperty("primary", True)
        save_apply_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_apply_btn.clicked.connect(lambda: self._save_preset(apply_after=True))
        save_row.addWidget(save_apply_btn, 1)
        r_lay.addLayout(save_row)

        # Imported custom fonts list
        cf_head = QHBoxLayout()
        cf_lbl = QLabel("已导入的自定义字体文件")
        cf_lbl.setProperty("muted", True)
        cf_head.addWidget(cf_lbl, 1)
        self._remove_font_btn = QPushButton("移除选中字体")
        self._remove_font_btn.setProperty("ghost", True)
        self._remove_font_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._remove_font_btn.clicked.connect(self._remove_selected_custom_font)
        cf_head.addWidget(self._remove_font_btn)
        r_lay.addLayout(cf_head)

        self._custom_font_list = QListWidget()
        self._custom_font_list.setMaximumHeight(96)
        r_lay.addWidget(self._custom_font_list)

        splitter.addWidget(right_panel)
        splitter.setSizes([270, 510])
        root.addWidget(splitter, 1)

        # Footer
        footer = QHBoxLayout()
        self._feedback_lbl = QLabel()
        self._feedback_lbl.setProperty("muted", True)
        footer.addWidget(self._feedback_lbl, 1)

        close_btn = QPushButton("完成")
        close_btn.clicked.connect(self.accept)
        footer.addWidget(close_btn)
        root.addLayout(footer)

    def _load_current_config_into_editor(self) -> None:
        family = str(self._config.get("overlays", "teleprompter", "font_family", default="") or "")
        if family:
            self._font_combo.setCurrentFont(QFont(family))
        self._base_size_spin.setValue(int(self._config.get("overlays", "teleprompter", "base_font_size", default=46)))
        self._spacing_spin.setValue(int(self._config.get("overlays", "teleprompter", "letter_spacing", default=2)))
        self._bold_cb.setChecked(bool(self._config.get("overlays", "teleprompter", "font_bold", default=False)))
        self._italic_cb.setChecked(bool(self._config.get("overlays", "teleprompter", "font_italic", default=False)))
        self._bar_size_spin.setValue(int(self._config.get("overlays", "desktop_bar", "font_size", default=24)))
        self._island_size_spin.setValue(int(self._config.get("overlays", "dynamic_island", "font_size", default=15)))
        active = str(self._config.get("font_library", "active_preset", default="") or "")
        if active:
            self._name_edit.setText(active)

    def _refresh_preset_list(self) -> None:
        self._preset_list.clear()
        presets: dict[str, Any] = self._config.get("font_library", "presets", default={}) or {}
        active = str(self._config.get("font_library", "active_preset", default="") or "")
        for name, data in presets.items():
            if not isinstance(data, dict):
                continue
            fam = data.get("font_family") or "系统默认"
            sz = data.get("base_font_size", 46)
            sp = data.get("letter_spacing", 2)
            style_bits: list[str] = []
            if data.get("bold"):
                style_bits.append("粗体")
            if data.get("italic"):
                style_bits.append("斜体")
            style_tag = f" · {'/'.join(style_bits)}" if style_bits else ""
            mark = " ★ 当前" if name == active else ""
            item = QListWidgetItem(f"{name}{mark}\n{fam} · {sz}px · 字距 {sp}px{style_tag}")
            item.setData(Qt.ItemDataRole.UserRole, name)
            self._preset_list.addItem(item)
        has_items = self._preset_list.count() > 0
        self._apply_btn.setEnabled(has_items)
        self._delete_btn.setEnabled(has_items)

    def _refresh_custom_font_list(self) -> None:
        self._custom_font_list.clear()
        files = self._config.get("font_library", "custom_font_files", default=[]) or []
        for raw_path in files:
            p = Path(str(raw_path))
            exists = "✓" if p.is_file() else "✗ 文件缺失"
            families = _LOADED_FONT_PATHS.get(_canonical_font_key(p)) or []
            if not families and p.is_file():
                families = _register_font_file_cached(p)
            if families:
                fam_display = " / ".join(families[:2])
                label = f"{p.name}  →  {fam_display}  ({exists})"
            else:
                label = f"{p.name}  ({exists})"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, str(raw_path))
            item.setToolTip(str(raw_path))
            self._custom_font_list.addItem(item)
        self._remove_font_btn.setEnabled(self._custom_font_list.count() > 0)

    def _collect_editor_preset(self) -> dict[str, Any]:
        return {
            "font_family": self._font_combo.currentFont().family(),
            "base_font_size": int(self._base_size_spin.value()),
            "letter_spacing": int(self._spacing_spin.value()),
            "bold": bool(self._bold_cb.isChecked()),
            "italic": bool(self._italic_cb.isChecked()),
            "desktop_bar_font_size": int(self._bar_size_spin.value()),
            "dynamic_island_font_size": int(self._island_size_spin.value()),
        }

    def _update_preview(self) -> None:
        fam = self._font_combo.currentFont().family()
        preview_pt = max(13, min(28, round(self._base_size_spin.value() * 0.45)))
        spacing = float(self._spacing_spin.value())

        f1 = QFont(fam, preview_pt)
        f1.setBold(bool(self._bold_cb.isChecked()))
        f1.setItalic(bool(self._italic_cb.isChecked()))
        f1.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, max(-2.0, min(14.0, spacing * 0.6)))
        self._preview_primary.setFont(f1)

        f2 = QFont(fam, max(10, round(preview_pt * 0.60)))
        f2.setItalic(bool(self._italic_cb.isChecked()))
        f2.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, max(-1.0, min(8.0, spacing * 0.35)))
        self._preview_secondary.setFont(f2)

    def _on_preset_selected(self, current: QListWidgetItem | None, _previous: QListWidgetItem | None) -> None:
        if current is None:
            return
        name = str(current.data(Qt.ItemDataRole.UserRole) or "")
        presets = self._config.get("font_library", "presets", default={}) or {}
        data = presets.get(name)
        if not isinstance(data, dict):
            return
        self._name_edit.setText(name)
        if data.get("font_family"):
            self._font_combo.setCurrentFont(QFont(str(data["font_family"])))
        self._base_size_spin.setValue(int(data.get("base_font_size", 46)))
        self._spacing_spin.setValue(int(data.get("letter_spacing", 2)))
        self._bold_cb.setChecked(bool(data.get("bold", False)))
        self._italic_cb.setChecked(bool(data.get("italic", False)))
        self._bar_size_spin.setValue(int(data.get("desktop_bar_font_size", 24)))
        self._island_size_spin.setValue(int(data.get("dynamic_island_font_size", 15)))
        self._update_preview()

    def _save_preset(self, *, apply_after: bool) -> None:
        name = self._name_edit.text().strip()
        if not name:
            fam = self._font_combo.currentFont().family() or "自定义"
            name = f"{fam} · {self._base_size_spin.value()}px"
            self._name_edit.setText(name)
        data = self._collect_editor_preset()
        presets = dict(self._config.get("font_library", "presets", default={}) or {})
        presets[name] = data
        self._config.set("font_library", "presets", presets, save=True)
        if apply_after:
            self._apply_preset_data(name, data)
        else:
            self._refresh_preset_list()
            self._feedback_lbl.setText(f"✓ 已保存预设「{name}」")

    def _apply_selected_preset(self) -> None:
        item = self._preset_list.currentItem()
        if item is None:
            return
        name = str(item.data(Qt.ItemDataRole.UserRole) or "")
        presets = self._config.get("font_library", "presets", default={}) or {}
        data = presets.get(name)
        if isinstance(data, dict):
            self._apply_preset_data(name, data)

    def _apply_preset_data(self, name: str, data: dict[str, Any]) -> None:
        fam = str(data.get("font_family") or "")
        self._config.set("overlays", "teleprompter", "font_family", fam, save=False)
        self._config.set("overlays", "teleprompter", "base_font_size", int(data.get("base_font_size", 46)), save=False)
        self._config.set("overlays", "teleprompter", "letter_spacing", int(data.get("letter_spacing", 2)), save=False)
        if "bold" in data:
            self._config.set("overlays", "teleprompter", "font_bold", bool(data.get("bold", False)), save=False)
        if "italic" in data:
            self._config.set("overlays", "teleprompter", "font_italic", bool(data.get("italic", False)), save=False)
        if "stroke_width" in data and data.get("stroke_width") is not None:
            try:
                self._config.set("overlays", "teleprompter", "stroke_width", float(data["stroke_width"]), save=False)
            except (TypeError, ValueError):
                pass
        if bool(self._config.get("overlays", "desktop_bar", "follow_art_font", default=False)):
            self._config.set("overlays", "desktop_bar", "font_family", fam, save=False)
        self._config.set("overlays", "desktop_bar", "font_size", int(data.get("desktop_bar_font_size", 24)), save=False)
        if bool(self._config.get("overlays", "dynamic_island", "follow_art_font", default=False)):
            self._config.set("overlays", "dynamic_island", "font_family", fam, save=False)
        self._config.set("overlays", "dynamic_island", "font_size", int(data.get("dynamic_island_font_size", 15)), save=False)
        self._config.set("font_library", "active_preset", name, save=True)
        self._refresh_preset_list()
        self._feedback_lbl.setText(f"✦ 已应用排版预设「{name}」")
        self.preset_applied.emit(name, dict(data))
        if self._on_apply_preset is not None:
            self._on_apply_preset(name, dict(data))

    def _delete_selected_preset(self) -> None:
        item = self._preset_list.currentItem()
        if item is None:
            return
        name = str(item.data(Qt.ItemDataRole.UserRole) or "")
        presets = dict(self._config.get("font_library", "presets", default={}) or {})
        if name in presets:
            presets.pop(name, None)
            self._config.set("font_library", "presets", presets, save=False)
            if self._config.get("font_library", "active_preset", default="") == name:
                self._config.set("font_library", "active_preset", "", save=False)
            self._config.save()
            self._refresh_preset_list()
            self._feedback_lbl.setText(f"已删除预设「{name}」")

    def _import_font_file(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "导入本地字体文件（.ttf / .otf）",
            str(Path.home()),
            "字体文件 (*.ttf *.otf *.ttc);;所有文件 (*)",
        )
        if not paths:
            return
        fonts_dir = get_data_dir() / "fonts"
        fonts_dir.mkdir(parents=True, exist_ok=True)
        stored: list[str] = list(self._config.get("font_library", "custom_font_files", default=[]) or [])
        last_family = ""
        imported_count = 0

        for raw in paths:
            src = Path(raw)
            if not src.is_file():
                continue
            dest = fonts_dir / src.name
            target = src
            try:
                if src.resolve() != dest.resolve():
                    shutil.copy2(src, dest)
                target = dest
            except OSError:
                target = src
            families = _register_font_file_cached(target)
            if not families:
                continue
            last_family = families[0]
            target_str = str(target)
            if _canonical_font_key(target) not in {_canonical_font_key(Path(x)) for x in stored}:
                stored.append(target_str)
            imported_count += 1

        if imported_count == 0:
            QMessageBox.warning(self, "字体导入失败", "未能识别所选字体文件，请确认文件为有效的 .ttf 或 .otf 字体。")
            return

        self._config.set("font_library", "custom_font_files", stored, save=True)
        # Refresh QFontComboBox list by recreating/resetting filter
        self._font_combo.setFontFilters(self._font_combo.fontFilters())
        if last_family:
            self._font_combo.setCurrentFont(QFont(last_family))
        self._refresh_custom_font_list()
        self._update_preview()
        self._feedback_lbl.setText(f"✓ 已导入 {imported_count} 个字体文件" + (f"（已切换为 {last_family}）" if last_family else ""))
        self.fonts_changed.emit()

    def _remove_selected_custom_font(self) -> None:
        item = self._custom_font_list.currentItem()
        if item is None:
            return
        target = str(item.data(Qt.ItemDataRole.UserRole) or "")
        stored = [p for p in (self._config.get("font_library", "custom_font_files", default=[]) or []) if str(p) != target]
        self._config.set("font_library", "custom_font_files", stored, save=True)
        self._refresh_custom_font_list()
        self._feedback_lbl.setText("已从字体库列表中移除所选自定义字体。")
        self.fonts_changed.emit()
