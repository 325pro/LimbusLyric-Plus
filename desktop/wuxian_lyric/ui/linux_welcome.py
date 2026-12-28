"""Lazy Linux zero-terminal first-run assistant dialog."""

from __future__ import annotations

import os
import sys
from typing import Callable

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..config import ConfigManager
from ..models import DesktopEnvironmentInfo, ThemePalette
from ..platform.base import SystemIntegration
from ..version import APP_NAME, APP_VERSION
from .theme import (
    DEFAULT_THEME_ID,
    THEME_PRESETS,
    build_app_stylesheet,
    build_octagram_icon,
    build_octagram_pixmap,
)


def should_show_linux_welcome(
    config: ConfigManager,
    env: DesktopEnvironmentInfo | None = None,
) -> bool:
    """Return True when the lazy Linux first-run assistant should appear automatically."""
    is_linux = (env.os_name == "linux") if env is not None else sys.platform.startswith("linux")
    if not is_linux:
        return False
    return not bool(config.get("general", "linux_first_run_done", default=False))


def _fallback_linux_env() -> DesktopEnvironmentInfo:
    session = (os.environ.get("XDG_SESSION_TYPE") or "x11").strip().lower()
    de = (os.environ.get("XDG_CURRENT_DESKTOP") or "Linux Desktop").strip()
    return DesktopEnvironmentInfo(
        os_name="linux" if sys.platform.startswith("linux") else sys.platform,
        distro_name="Linux",
        session_type=session,
        desktop_env=de,
        layer_shell_capable=False,
        layer_shell_loaded=False,
        gnome_wayland_limited=session == "wayland" and "gnome" in de.lower(),
    )


_TILING_WM_NAMES = frozenset({"i3", "bspwm", "awesome", "dwm", "qtile", "xmonad", "herbstluftwm"})


def _default_wm_config_hint(de: str) -> str:
    wm_label = "i3wm" if de == "i3" else f"{de or 'i3wm'} (X11 平铺窗口管理器)"
    return (
        f"{wm_label} 透明悬浮推荐配置（按需粘贴）：\n"
        "1. 一键启动 X11 合成器（开启透明背景，避免歌词框变纯黑）：\n"
        "   picom -b\n"
        "\n"
        "2. picom.conf 排除阴影与背景模糊（~/.config/picom/picom.conf）：\n"
        "   shadow-exclude = [\n"
        "     \"class_g = 'WuxianLyric'\",\n"
        "     \"class_g = 'wuxian-lyric'\",\n"
        "     \"override_redirect = true\"\n"
        "   ];\n"
        "\n"
        "3. i3wm 可选自动浮动与自启合成器（~/.config/i3/config）：\n"
        "   for_window [class=\"WuxianLyric|wuxian-lyric\"] floating enable\n"
        "   exec_always --no-startup-id picom -b"
    )


_RETRO_COMMANDS = (
    ("老 CPU 或核显卡顿，开启复古极速模式", "./WuxianLyric-*.AppImage --retro"),
    ("X11 / i3wm 黑底，未运行合成器时启动 XRender", "picom --backend xrender -b"),
    ("X11 出现 GLX 报错或花屏，改用 CPU", "QT_XCB_GL_INTEGRATION=none ./WuxianLyric-*.AppImage"),
    ("X11 尝试 EGL 硬件加速", "QT_XCB_GL_INTEGRATION=xcb_egl ./WuxianLyric-*.AppImage"),
    ("检查 OpenGL 2.0 与透明通道", "./WuxianLyric-*.AppImage --probe-gpu"),
    ("Ubuntu 等系统缺少 libfuse2", "APPIMAGE_EXTRACT_AND_RUN=1 ./WuxianLyric-*.AppImage"),
)


class RetroHelpCard(QFrame):
    """Shared Linux troubleshooting instructions for settings and first run."""

    def __init__(self, *, welcome: bool = False) -> None:
        super().__init__()
        self.setObjectName("HighlightCard")
        self.setProperty("highlight", True)
        layout = QVBoxLayout(self)
        layout.setSpacing(8)
        title = QLabel(
            "🕹️ 老电脑 / 复古显卡（GMA X3100 / RV515 / 低配双核）极速优化"
            if welcome else "🕹️ Linux 老硬件急救 · 卡顿、黑底与 GLX 报错"
        )
        title.setWordWrap(True)
        title.setProperty("subheading", True)
        layout.addWidget(title)
        if welcome:
            self.enable_btn = QPushButton("🕹️ 一键开启复古极速模式")
            self.enable_btn.setProperty("primary", True)
            layout.addWidget(self.enable_btn)
        intro = QLabel(
            "零显存纯 2D 直绘、瞬切免动画、4 MB 低内存上限，关闭后无损恢复原画质。X11 黑底可用 XRender 合成。"
            if welcome else "勾选上方复古极速模式，或退出应用后在 AppImage 所在目录按需执行一条命令。"
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        for label, command in _RETRO_COMMANDS[:3] if welcome else _RETRO_COMMANDS:
            tip = QLabel(label)
            tip.setProperty("muted", True)
            tip.setWordWrap(True)
            layout.addWidget(tip)
            code = QLabel(command)
            code.setTextFormat(Qt.TextFormat.PlainText)
            code.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            code.setWordWrap(True)
            layout.addWidget(code)
        self.copy_btn = QPushButton("复制老硬件排障命令")
        self.copy_btn.setProperty("tonal", True)
        self.copy_btn.clicked.connect(self._copy_commands)
        layout.addWidget(self.copy_btn)
        self._reset = QTimer(self)
        self._reset.setSingleShot(True)
        self._reset.timeout.connect(lambda: self.copy_btn.setText("复制老硬件排障命令"))

    def _copy_commands(self) -> None:
        # Keep mutually exclusive launch options inert if pasted into a terminal together.
        text = "# 按需选择一条，去掉行首的 # 再执行。目录中有多个版本时请替换为实际文件名。\n"
        text += "\n\n".join(f"# {label}\n# {command}" for label, command in _RETRO_COMMANDS)
        QGuiApplication.clipboard().setText(text)
        self.copy_btn.setText("✓ 已复制，按需选择一条命令")
        self._reset.start(2200)



class LinuxWelcomeDialog(QDialog):
    """Lazy Linux zero-terminal first-run setup assistant."""

    shortcut_changed = Signal(bool)
    autostart_changed = Signal(bool)
    retro_mode_changed = Signal(bool)

    def __init__(
        self,
        *,
        config: ConfigManager | None = None,
        system: SystemIntegration | None = None,
        env_info: DesktopEnvironmentInfo | None = None,
        active_players: list[str] | None = None,
        active_players_provider: Callable[[], list[str]] | None = None,
        splayer_connected: bool = False,
        qpa_platform: str | None = None,
        layer_shell_lib_loaded: bool | None = None,
        layer_shell_protocol_active: bool | None = None,
        x11_compositor_active: bool | None = None,
        palette: ThemePalette | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._config = config
        self._system = system
        self._players_provider = active_players_provider
        self._players = list(active_players or [])
        self._splayer_connected = bool(splayer_connected)
        self._qpa_override = qpa_platform
        self._lib_loaded_override = layer_shell_lib_loaded
        self._proto_active_override = layer_shell_protocol_active
        self._x11_comp_override = x11_compositor_active
        self._wm_hint_text: str = ""
        self._env = env_info or (system.environment_info() if system is not None else _fallback_linux_env())
        self._palette = palette or THEME_PRESETS[DEFAULT_THEME_ID]

        self.setWindowTitle(f"Linux 快速上手助手 · {APP_NAME} v{APP_VERSION}")
        self.setWindowIcon(build_octagram_icon(48, self._palette))
        self.setStyleSheet(build_app_stylesheet(self._palette))
        self.resize(700, 620)
        self.setMinimumSize(560, 480)

        self._gnome_guide_expanded = False
        self._build_ui()
        self._refresh_live_states()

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

        h_text = QVBoxLayout()
        h_text.setSpacing(4)
        title = QLabel(f"欢迎在 Linux 上使用 {APP_NAME} v{APP_VERSION}")
        title.setProperty("heading", True)
        title.setWordWrap(True)
        sub = QLabel("全程零终端、零手改配置文件：下面已自动探测你的系统环境，点两下就能完成桌面集成。")
        sub.setProperty("muted", True)
        sub.setWordWrap(True)
        h_text.addWidget(title)
        h_text.addWidget(sub)
        h_lay.addLayout(h_text, 1)
        root.addWidget(hero)

        # Scroll body
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(2, 2, 10, 6)
        body_lay.setSpacing(12)

        # Environment cards grid (2x2)
        env_card = QFrame()
        env_card.setObjectName("Card")
        env_card.setProperty("card", True)
        e_lay = QVBoxLayout(env_card)
        e_lay.setContentsMargins(16, 14, 16, 14)
        e_lay.setSpacing(10)

        e_head = QHBoxLayout()
        e_title = QLabel("自动检测到的系统环境")
        e_title.setProperty("subheading", True)
        e_head.addWidget(e_title, 1)

        refresh_btn = QPushButton("↻ 刷新检测")
        refresh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        refresh_btn.clicked.connect(self._refresh_live_states)
        e_head.addWidget(refresh_btn)
        e_lay.addLayout(e_head)

        grid = QGridLayout()
        grid.setSpacing(10)

        self._distro_val, self._distro_badge = self._make_env_tile(grid, 0, 0, "发行版 / 系统")
        self._session_val, self._session_badge = self._make_env_tile(grid, 0, 1, "桌面环境与会话")
        self._layer_val, self._layer_badge = self._make_env_tile(grid, 1, 0, "悬浮窗穿透能力")
        self._player_val, self._player_badge = self._make_env_tile(grid, 1, 1, "音乐播放器探测")
        e_lay.addLayout(grid)

        # Distinct truthful capability status badges: QPA backend / layer-shell .so / live Wayland protocol
        cap_strip = QFrame()
        cap_strip.setObjectName("SubCard")
        cap_strip.setProperty("subcard", True)
        cap_lay = QHBoxLayout(cap_strip)
        cap_lay.setContentsMargins(12, 8, 12, 8)
        cap_lay.setSpacing(8)
        cap_title = QLabel("图形后端与协议实测状态")
        cap_title.setProperty("muted", True)
        cap_lay.addWidget(cap_title)
        cap_lay.addStretch(1)

        self._qpa_badge = QLabel("QPA · 检测中")
        self._qpa_badge.setProperty("badge", True)
        self._lib_badge = QLabel("动态库 · 检测中")
        self._lib_badge.setProperty("badge", True)
        self._proto_badge = QLabel("协议 · 检测中")
        self._proto_badge.setProperty("badge", True)
        cap_lay.addWidget(self._qpa_badge)
        cap_lay.addWidget(self._lib_badge)
        cap_lay.addWidget(self._proto_badge)
        e_lay.addWidget(cap_strip)

        body_lay.addWidget(env_card)

        self._retro_card = RetroHelpCard(welcome=True)
        self._retro_mode_btn = self._retro_card.enable_btn
        self._retro_mode_btn.clicked.connect(self._enable_retro_mode)
        if self._config is None:
            self._retro_mode_btn.setEnabled(False)
        elif self._config.get("general", "retro_mode", default=False):
            self._show_retro_enabled()
        body_lay.addWidget(self._retro_card)

        # X11 tiling WM (i3wm / bspwm / awesome / dwm...) status & picom helper card (dynamically shown)
        self._tiling_card = self._build_tiling_wm_card()
        self._tiling_card.setVisible(False)
        body_lay.addWidget(self._tiling_card)

        # Calm GNOME Wayland guidance card (shown only when gnome_wayland_limited is True)
        if self._env.gnome_wayland_limited:
            body_lay.addWidget(self._build_gnome_card())

        # Big 1-click lazy integration card
        action_card = QFrame()
        action_card.setObjectName("Card")
        action_card.setProperty("card", True)
        a_lay = QVBoxLayout(action_card)
        a_lay.setContentsMargins(16, 14, 16, 14)
        a_lay.setSpacing(10)

        a_title = QLabel("懒人一键桌面集成（无需敲任何命令）")
        a_title.setProperty("subheading", True)
        a_lay.addWidget(a_title)

        # Shortcut row
        s_row = QHBoxLayout()
        s_row.setSpacing(12)
        self._shortcut_btn = QPushButton("✦ 一键添加到应用菜单与桌面图标")
        self._shortcut_btn.setProperty("primary", True)
        self._shortcut_btn.setMinimumHeight(42)
        self._shortcut_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._shortcut_btn.clicked.connect(self._on_install_shortcut)
        s_row.addWidget(self._shortcut_btn, 1)
        a_lay.addLayout(s_row)

        self._shortcut_status_lbl = QLabel("将自动生成符合 FreeDesktop 规范的 .desktop 启动器与八芒星图标。")
        self._shortcut_status_lbl.setProperty("muted", True)
        self._shortcut_status_lbl.setWordWrap(True)
        a_lay.addWidget(self._shortcut_status_lbl)

        # Autostart row
        auto_row = QHBoxLayout()
        auto_row.setSpacing(12)
        self._autostart_btn = QPushButton("⚡ 开启开机自动启动")
        self._autostart_btn.setProperty("tonal", True)
        self._autostart_btn.setMinimumHeight(40)
        self._autostart_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._autostart_btn.clicked.connect(self._on_toggle_autostart)
        auto_row.addWidget(self._autostart_btn, 1)
        a_lay.addLayout(auto_row)

        self._autostart_status_lbl = QLabel("登录后静默驻留系统托盘，打开音乐播放器即刻自动显示歌词。")
        self._autostart_status_lbl.setProperty("muted", True)
        self._autostart_status_lbl.setWordWrap(True)
        a_lay.addWidget(self._autostart_status_lbl)

        body_lay.addWidget(action_card)
        body_lay.addStretch(1)

        scroll.setWidget(body)
        root.addWidget(scroll, 1)

        # Footer: checkbox + start CTA
        footer = QHBoxLayout()
        footer.setSpacing(12)

        self._dont_show_cb = QCheckBox("下次不再自动弹出（可在设置页随时打开）")
        # Default checked on first run so clicking Start won't re-pop every launch
        self._dont_show_cb.setChecked(True)
        footer.addWidget(self._dont_show_cb, 1)

        start_btn = QPushButton("✦ 开始使用无限歌词")
        start_btn.setProperty("primary", True)
        start_btn.setMinimumHeight(40)
        start_btn.setMinimumWidth(160)
        start_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        start_btn.clicked.connect(self._finish)
        footer.addWidget(start_btn)
        root.addLayout(footer)

    def _make_env_tile(self, grid: QGridLayout, row: int, col: int, label: str) -> tuple[QLabel, QLabel]:
        tile = QFrame()
        tile.setObjectName("SubCard")
        tile.setProperty("subcard", True)
        lay = QVBoxLayout(tile)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(4)

        head = QHBoxLayout()
        k_lbl = QLabel(label)
        k_lbl.setProperty("muted", True)
        badge = QLabel("检测中")
        badge.setProperty("badge", True)
        head.addWidget(k_lbl)
        head.addStretch(1)
        head.addWidget(badge)
        lay.addLayout(head)

        val = QLabel("—")
        val.setProperty("subheading", True)
        val.setWordWrap(True)
        lay.addWidget(val)

        grid.addWidget(tile, row, col)
        return val, badge

    def _show_retro_enabled(self) -> None:
        self._retro_mode_btn.setText("✓ 复古极速模式已开启，可在设置页关闭")
        self._retro_mode_btn.setEnabled(False)

    def _enable_retro_mode(self) -> None:
        if self._config is None:
            return
        self._config.set("general", "retro_mode", True, save=True)
        self._show_retro_enabled()
        self.retro_mode_changed.emit(True)

    def _build_tiling_wm_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("HighlightCard")
        card.setProperty("highlight", True)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)

        head = QHBoxLayout()
        self._tiling_title_lbl = QLabel("检测到 X11 平铺窗口管理器")
        self._tiling_title_lbl.setProperty("subheading", True)
        self._tiling_title_lbl.setWordWrap(True)
        self._tiling_badge = QLabel("合成器检测中")
        self._tiling_badge.setProperty("badge", True)
        head.addWidget(self._tiling_title_lbl, 1)
        head.addWidget(self._tiling_badge)
        lay.addLayout(head)

        self._tiling_desc_lbl = QLabel()
        self._tiling_desc_lbl.setProperty("muted", True)
        self._tiling_desc_lbl.setWordWrap(True)
        self._tiling_desc_lbl.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self._tiling_desc_lbl)

        self._tiling_hint_box = QPlainTextEdit()
        self._tiling_hint_box.setReadOnly(True)
        self._tiling_hint_box.setMaximumHeight(124)
        mono = QFont("Monospace")
        mono.setStyleHint(QFont.StyleHint.Monospace)
        mono.setPointSize(9)
        self._tiling_hint_box.setFont(mono)
        self._tiling_hint_box.setVisible(False)
        lay.addWidget(self._tiling_hint_box)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self._copy_wm_hint_btn = QPushButton("✦ 复制 picom / i3 推荐配置")
        self._copy_wm_hint_btn.setProperty("tonal", True)
        self._copy_wm_hint_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._copy_wm_hint_btn.clicked.connect(self._on_copy_wm_hint)
        btn_row.addWidget(self._copy_wm_hint_btn)
        btn_row.addStretch(1)
        lay.addLayout(btn_row)
        return card

    def _on_copy_wm_hint(self) -> None:
        if not self._wm_hint_text:
            return
        cb = QGuiApplication.clipboard()
        if cb is not None:
            cb.setText(self._wm_hint_text)
        self._copy_wm_hint_btn.setText("✓ 已复制 picom / i3 推荐配置")
        QTimer.singleShot(2000, lambda: self._copy_wm_hint_btn.setText("✦ 复制 picom / i3 推荐配置"))

    def _resolve_tiling_wm_status(self) -> tuple[bool, bool | None, str]:
        """Inspect system helpers for X11 tiling WM (i3wm etc.), compositor state, and config hint."""
        de = str(self._env.desktop_env or "").strip()
        de_lower = de.lower()
        is_tiling = False
        comp_active: bool | None = self._x11_comp_override
        wm_hint = ""

        if self._system is not None:
            try:
                is_tiling = bool(getattr(self._system, "is_tiling_wm", lambda: False)())
            except Exception:
                is_tiling = False
            if comp_active is None:
                try:
                    comp_active = getattr(self._system, "is_x11_compositor_active", lambda: None)()
                except Exception:
                    comp_active = None
            try:
                wm_hint = str(getattr(self._system, "wm_config_hint", lambda: "")() or "").strip()
            except Exception:
                wm_hint = ""

        if not is_tiling and de_lower in _TILING_WM_NAMES:
            is_tiling = True
        if is_tiling and not wm_hint:
            wm_hint = _default_wm_config_hint(de_lower)
        return is_tiling, comp_active, wm_hint

    def _build_gnome_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("HighlightCard")
        card.setProperty("highlight", True)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)

        head = QHBoxLayout()
        t_lbl = QLabel("关于 GNOME Wayland 的友好说明")
        t_lbl.setProperty("subheading", True)
        badge = QLabel("温和降级提示")
        badge.setProperty("status", "warn")
        head.addWidget(t_lbl, 1)
        head.addWidget(badge)
        lay.addLayout(head)

        summary = QLabel(
            "检测到你当前使用 <b>GNOME + Wayland</b> 会话。由于 GNOME 合成器暂未开放 "
            "<code>wlr-layer-shell</code> 协议，第三方应用无法直接定位全屏鼠标穿透层。"
            "不必担心，你依然可以直接使用，或按需切换："
        )
        summary.setProperty("muted", True)
        summary.setWordWrap(True)
        summary.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(summary)

        guide_btn = QPushButton("▸ 一键查看 Xorg / GNOME 兼容指引")
        guide_btn.setProperty("tonal", True)
        guide_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        lay.addWidget(guide_btn)

        self._gnome_guide_box = QLabel(
            "<b>方案 A（零改动，立刻可用）：</b>继续留在当前 GNOME Wayland，优先开启<b>顶部灵动岛</b>或<b>经典桌面歌词</b>，体验同样优雅流畅。<br><br>"
            "<b>方案 B（满血 3D 全屏穿透）：</b>注销回到系统登录界面 → 点击密码框右下角的小齿轮图标 ⚙ → 选择「<b>Ubuntu on Xorg</b>」或「<b>GNOME on Xorg</b>」登录，即可开启 100% 原生全屏鼠标穿透。<br><br>"
            "<b>方案 C（Wayland 原生满血）：</b>在 <b>KDE Plasma 6 / Hyprland / Sway</b> 桌面下，无限歌词会自动启用 Wayland layer-shell 原生穿透层。"
        )
        self._gnome_guide_box.setWordWrap(True)
        self._gnome_guide_box.setTextFormat(Qt.TextFormat.RichText)
        self._gnome_guide_box.setVisible(False)
        lay.addWidget(self._gnome_guide_box)

        def _toggle_guide() -> None:
            self._gnome_guide_expanded = not self._gnome_guide_expanded
            self._gnome_guide_box.setVisible(self._gnome_guide_expanded)
            guide_btn.setText(
                "▾ 收起 Xorg / GNOME 兼容指引" if self._gnome_guide_expanded else "▸ 一键查看 Xorg / GNOME 兼容指引"
            )

        guide_btn.clicked.connect(_toggle_guide)
        return card

    def _set_badge(self, label: QLabel, text: str, status: str) -> None:
        label.setText(text)
        label.setProperty("status", status)
        label.setProperty("badge", status == "")
        label.style().unpolish(label)
        label.style().polish(label)

    def _resolve_runtime_layer_status(self) -> tuple[str, bool, bool]:
        """Return truthful (qpa_platform, layer_shell_lib_loaded, layer_shell_protocol_active)."""
        env = self._env
        qpa = str(self._qpa_override or getattr(env, "qpa_platform", "") or "").strip().lower()
        lib_loaded = self._lib_loaded_override
        proto_active = self._proto_active_override

        env_lib = bool(getattr(env, "layer_shell_lib_loaded", False))
        env_proto = bool(getattr(env, "layer_shell_protocol_active", False))

        diag: dict[str, object] = {}
        if self._system is not None:
            if not qpa and hasattr(self._system, "qpa_platform"):
                val = getattr(self._system, "qpa_platform")
                qpa = str(val() if callable(val) else val or "").strip().lower()
            if lib_loaded is None and hasattr(self._system, "layer_shell_lib_loaded"):
                val = getattr(self._system, "layer_shell_lib_loaded")
                lib_loaded = bool(val() if callable(val) else val)
            if proto_active is None and hasattr(self._system, "layer_shell_protocol_active"):
                val = getattr(self._system, "layer_shell_protocol_active")
                proto_active = bool(val() if callable(val) else val)
            if (not qpa or lib_loaded is None or proto_active is None) and hasattr(
                self._system, "collect_diagnostics"
            ):
                try:
                    raw = self._system.collect_diagnostics(active_players=self._players)
                    if isinstance(raw, dict):
                        diag = raw
                except Exception:
                    diag = {}

        if not qpa:
            qpa = str(diag.get("qpa_platform") or "").strip().lower()
        if not qpa:
            try:
                qpa = str(QGuiApplication.platformName() or "").strip().lower()
            except Exception:
                qpa = ""
        if not qpa:
            qpa = (os.environ.get("QT_QPA_PLATFORM") or env.session_type or "unknown").strip().lower()

        if lib_loaded is None:
            if env_lib:
                lib_loaded = True
            elif "layer_shell_lib_loaded" in diag:
                lib_loaded = bool(diag["layer_shell_lib_loaded"])
            elif "layer_shell_loaded" in diag:
                lib_loaded = bool(diag["layer_shell_loaded"])
            else:
                lib_loaded = bool(env.layer_shell_loaded)

        if proto_active is None:
            if env_proto:
                proto_active = True
            elif "layer_shell_protocol_active" in diag:
                proto_active = bool(diag["layer_shell_protocol_active"])
            elif env_lib and not env.layer_shell_loaded:
                # Explicit split state on DesktopEnvironmentInfo: .so loaded, protocol not active
                proto_active = False

        # Never allow false positive active Wayland layer-shell on GNOME, offscreen, or non-wayland QPA
        if env.gnome_wayland_limited or not qpa.startswith("wayland") or not lib_loaded:
            proto_active = False
        elif proto_active is None:
            proto_active = bool(env.layer_shell_capable and env.layer_shell_loaded)

        return qpa, bool(lib_loaded), bool(proto_active)

    def _refresh_live_states(self) -> None:
        if self._system is not None:
            try:
                self._env = self._system.environment_info()
            except Exception:
                pass
        if self._players_provider is not None:
            try:
                self._players = list(self._players_provider() or [])
            except Exception:
                pass

        env = self._env
        qpa, lib_loaded, proto_active = self._resolve_runtime_layer_status()
        is_tiling, comp_active, wm_hint = self._resolve_tiling_wm_status()
        self._wm_hint_text = wm_hint
        qpa_upper = (qpa or "unknown").upper()
        de_clean = (env.desktop_env or "未知桌面").strip()
        wm_short = de_clean or "i3"
        wm_display = "i3wm" if de_clean.lower() == "i3" else de_clean

        self._distro_val.setText(env.distro_name or env.os_name or "Linux")
        self._set_badge(self._distro_badge, "已识别", "ok")

        sess = (env.session_type or "unknown").upper()
        self._session_val.setText(f"{de_clean} · {sess}（QPA: {qpa_upper}）")
        if env.gnome_wayland_limited:
            self._set_badge(self._session_badge, "GNOME 兼容", "warn")
        else:
            self._set_badge(self._session_badge, sess, "ok")

        # 3 distinct truthful capability badges
        if qpa == "xcb" or (qpa.startswith("wayland") and not env.gnome_wayland_limited):
            self._set_badge(self._qpa_badge, f"QPA · {qpa_upper}", "ok")
        else:
            self._set_badge(self._qpa_badge, f"QPA · {qpa_upper}", "warn")

        if env.session_type.lower() == "x11" or qpa == "xcb":
            self._set_badge(self._lib_badge, "库 · X11 无需", "ok")
            self._set_badge(self._proto_badge, "协议 · X11 原生", "ok")
            if is_tiling and comp_active is True:
                self._layer_val.setText("X11 防平铺（override_redirect）+ 跨工作区透明穿透已就绪")
                self._set_badge(self._layer_badge, f"{wm_short} · 合成器就绪", "ok")
            elif is_tiling and comp_active is False:
                self._layer_val.setText("X11 防平铺已开启，但未检测到合成器 picom（悬浮框可能出现黑底）")
                self._set_badge(self._layer_badge, "缺少合成器", "warn")
            else:
                self._layer_val.setText("X11 / XCB 原生透明置顶与点击穿透")
                self._set_badge(self._layer_badge, "完全支持", "ok")
        elif env.gnome_wayland_limited:
            self._set_badge(self._lib_badge, "库 · 已加载" if lib_loaded else "库 · 未加载", "warn")
            self._set_badge(self._proto_badge, "协议 · GNOME 不支持", "warn")
            self._layer_val.setText("GNOME Wayland 兼容模式（不支持 wlr-layer-shell，推荐灵动岛/桌面歌词或 Xorg）")
            self._set_badge(self._layer_badge, "部分受限", "warn")
        elif proto_active:
            self._set_badge(self._lib_badge, "库 · 已加载", "ok")
            self._set_badge(self._proto_badge, "协议 · 已激活", "ok")
            self._layer_val.setText("Wayland layer-shell 动态库已加载且协议已激活，原生穿透就绪")
            self._set_badge(self._layer_badge, "协议已启用", "ok")
        elif lib_loaded and not qpa.startswith("wayland"):
            self._set_badge(self._lib_badge, "库 · 已加载", "ok")
            self._set_badge(self._proto_badge, f"协议 · 未激活 ({qpa_upper})", "warn")
            self._layer_val.setText(f"layer-shell 动态库已就绪，但当前 Qt 后端为 {qpa_upper}，原生 Wayland 协议未激活")
            self._set_badge(self._layer_badge, "仅库就绪", "warn")
        elif lib_loaded:
            self._set_badge(self._lib_badge, "库 · 已加载", "ok")
            self._set_badge(self._proto_badge, "协议 · 未激活", "warn")
            self._layer_val.setText("已加载 layer-shell 库，但当前合成器未激活协议（已自动切换安全回退层）")
            self._set_badge(self._layer_badge, "回退模式", "warn")
        elif env.layer_shell_capable:
            self._set_badge(self._lib_badge, "库 · 未加载", "warn")
            self._set_badge(self._proto_badge, "协议 · 未激活", "warn")
            self._layer_val.setText("桌面支持 layer-shell，但动态桥接库未加载（当前使用安全回退层）")
            self._set_badge(self._layer_badge, "可升级", "warn")
        else:
            self._set_badge(self._lib_badge, "库 · 未加载", "warn")
            self._set_badge(self._proto_badge, "协议 · 未启用", "warn")
            self._layer_val.setText(env.notes or "标准窗口叠加模式")
            self._set_badge(self._layer_badge, "兼容模式", "warn")

        # Update X11 tiling WM (i3wm / picom) card dynamically
        if is_tiling:
            self._tiling_card.setVisible(True)
            self._tiling_hint_box.setPlainText(wm_hint)
            if comp_active is True:
                self._tiling_title_lbl.setText(f"{wm_display} 平铺环境已自动适配")
                self._set_badge(self._tiling_badge, f"{wm_short} · 合成器就绪", "ok")
                self._tiling_desc_lbl.setText(
                    "已检测到运行中的 X11 合成器，且自动启用 <b>防平铺（override_redirect）+ 跨工作区置顶悬浮</b>，"
                    "三形态歌词不会打乱平铺布局，开箱即用。"
                )
                self._tiling_hint_box.setVisible(False)
                self._copy_wm_hint_btn.setVisible(bool(wm_hint))
            elif comp_active is False:
                self._tiling_title_lbl.setText(f"检测到 {wm_display} 未运行合成器 picom")
                self._set_badge(self._tiling_badge, "未检测到 picom", "warn")
                self._tiling_desc_lbl.setText(
                    "已自动开启防平铺与跨工作区置顶，但当前未检测到运行中的 X11 合成器（如 <code>picom</code>），"
                    "透明悬浮歌词可能会显示纯黑背景。启动 <code>picom -b</code> 即可恢复通透背景，也可一键复制下方推荐配置："
                )
                self._tiling_hint_box.setVisible(bool(wm_hint))
                self._copy_wm_hint_btn.setVisible(bool(wm_hint))
            else:
                self._tiling_title_lbl.setText(f"{wm_display} 自动防平铺已就绪")
                self._set_badge(self._tiling_badge, f"{wm_short} · 自动防平铺", "ok")
                self._tiling_desc_lbl.setText(
                    "已自动启用 X11 防平铺与跨工作区浮层。若悬浮歌词背景发黑，请确认已启动 X11 合成器（<code>picom -b</code>）。"
                )
                self._tiling_hint_box.setVisible(False)
                self._copy_wm_hint_btn.setVisible(bool(wm_hint))
        else:
            self._tiling_card.setVisible(False)

        if self._splayer_connected:
            self._player_val.setText("SPlayer-Next 已连接 · 超级模式就绪")
            self._set_badge(self._player_badge, "超级模式", "ok")
        elif self._players:
            shown = "、".join(self._players[:3])
            self._player_val.setText(f"MPRIS2 已发现：{shown}")
            self._set_badge(self._player_badge, f"{len(self._players)} 个播放器", "ok")
        else:
            self._player_val.setText("暂未检测到播放中的音乐软件（打开即可自动识别）")
            self._set_badge(self._player_badge, "待机中", "warn")

        # Integration button states
        shortcut_ok = False
        autostart_ok = False
        if self._system is not None:
            try:
                shortcut_ok = bool(self._system.is_desktop_shortcut_installed())
            except Exception:
                shortcut_ok = False
            try:
                autostart_ok = bool(self._system.is_autostart_enabled())
            except Exception:
                autostart_ok = False

        if shortcut_ok:
            self._shortcut_btn.setText("✓ 已添加到应用菜单与桌面图标（点击刷新）")
        else:
            self._shortcut_btn.setText("✦ 一键添加到应用菜单与桌面图标")

        if autostart_ok:
            self._autostart_btn.setText("✓ 已开启开机自动启动（点击关闭）")
        else:
            self._autostart_btn.setText("⚡ 开启开机自动启动")

    def _on_install_shortcut(self) -> None:
        if self._system is None:
            self._shortcut_status_lbl.setText("当前演示环境未挂载系统集成后端。")
            return
        ok, msg = self._system.install_desktop_shortcut()
        self._shortcut_status_lbl.setText(("✓ " if ok else "⚠ ") + (msg or ("已创建桌面图标" if ok else "创建失败")))
        self.shortcut_changed.emit(bool(ok))
        self._refresh_live_states()

    def _on_toggle_autostart(self) -> None:
        if self._system is None:
            self._autostart_status_lbl.setText("当前演示环境未挂载系统集成后端。")
            return
        currently_enabled = False
        try:
            currently_enabled = bool(self._system.is_autostart_enabled())
        except Exception:
            currently_enabled = False
        target = not currently_enabled
        ok, msg = self._system.set_autostart(target)
        self._autostart_status_lbl.setText(
            ("✓ " if ok else "⚠ ") + (msg or ("已开启开机自动启动" if target else "已关闭开机自动启动"))
        )
        if ok:
            self.autostart_changed.emit(target)
        self._refresh_live_states()

    def _persist_dismiss(self) -> None:
        if self._config is not None:
            self._config.set("general", "linux_first_run_done", bool(self._dont_show_cb.isChecked()), save=True)

    def _finish(self) -> None:
        self._persist_dismiss()
        self.accept()

    def reject(self) -> None:
        self._persist_dismiss()
        super().reject()
