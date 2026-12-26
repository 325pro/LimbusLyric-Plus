#!/usr/bin/env python3
"""Standalone Linux VM & Cross-Platform Smoke Verification Tool for WuxianLyric v3.0.0.

Supports BOTH:
  - Headless verification over SSH / CI:
      QT_QPA_PLATFORM=offscreen .venv-linux/bin/python scripts/vm_smoke_check.py
  - Live GUI verification inside Wayland / X11 VMs (Fedora 45 KDE / Ubuntu 24.04):
      .venv-linux/bin/python scripts/vm_smoke_check.py --save-screenshots

Checks performed:
  1. DesktopEnvironmentInfo detection (OS, distro, Wayland/X11, DE, libwuxian_layershell.so).
  2. Pure-Python `jeepney` D-Bus SESSION bus connectivity & live MPRIS2 player discovery.
  3. Non-blocking SPlayer-Next External API reachability probe (127.0.0.1:14558 + bridge 14568).
  4. 5-second live visual overlay smoke test cycling bilingual karaoke lyrics across:
       - Teleprompter (3D artistic overlay + live Display Area guide box)
       - Classic Desktop Lyric Bar
       - Dynamic Island
     with optional PNG screenshot capture to `/tmp/wuxian_vm_check/`.
  5. Crisp human-readable + machine-parseable JSON pass/fail report.
"""

from __future__ import annotations

import argparse
import dataclasses
import importlib
import json
import os
import platform
import socket
import sys
import time
from pathlib import Path
from typing import Any

# Ensure `desktop/` root is importable when script is executed directly
SCRIPT_PATH = Path(__file__).resolve()
DESKTOP_ROOT = SCRIPT_PATH.parent.parent
if str(DESKTOP_ROOT) not in sys.path:
    sys.path.insert(0, str(DESKTOP_ROOT))

from wuxian_lyric.config import default_settings
from wuxian_lyric.models import (
    ActiveLyricFrame,
    DesktopEnvironmentInfo,
    DisplayAreaAnchor,
    DisplayAreaConfig,
    LyricLine,
    LyricWord,
    ThemePalette,
    TrackInfo,
)
from wuxian_lyric.overlays.display_area import DisplayAreaMath
from wuxian_lyric.version import APP_EN_NAME, APP_NAME, APP_VERSION

DEFAULT_SCREENSHOT_DIR = Path("/tmp/wuxian_vm_check")
DEFAULT_SPLAYER_HOST = "127.0.0.1"
DEFAULT_SPLAYER_PORT = 14558
DEFAULT_SPLAYER_BRIDGE_PORT = 14568

_FALLBACK_PALETTE = ThemePalette(
    id="octagram_plum",
    name="八芒星 · 暗夜封面",
    bg_primary="#140D1B",
    bg_surface="#1F152A",
    bg_elevated="#2A1D38",
    border="#533B66",
    accent="#E6A9CC",
    accent_soft="#3A2444",
    text_primary="#F7EEF5",
    text_secondary="#BEA9C7",
    lyric_primary="#F7EEF5",
    lyric_secondary="#D8B6CF",
    lyric_highlight="#F8D8EA",
    lyric_glow="#E6A9CC",
)


def _resolve_default_palette() -> ThemePalette:
    try:
        from wuxian_lyric.ui.theme import THEME_PRESETS

        preset = THEME_PRESETS.get("octagram_plum")
        if isinstance(preset, ThemePalette):
            return preset
    except Exception:
        pass
    return _FALLBACK_PALETTE


def _build_sample_bilingual_lyrics() -> tuple[TrackInfo, list[LyricLine]]:
    """Build deterministic bilingual word-by-word sample lyrics for 5-second visual smoke check."""
    track = TrackInfo(
        title="Through Patches of Violet (VM Smoke Check)",
        artist="Mili · WuxianLyric v3.0.0",
        album="WuxianLyric Cross-Platform QA",
        duration_ms=12000,
        player_name="VM Smoke Simulator",
        player_id="org.mpris.MediaPlayer2.wuxian_smoke",
        source_platform="mpris",
        track_id="smoke_v3_001",
    )

    lines = [
        LyricLine(
            start_ms=0,
            end_ms=1250,
            text="I must be the reason why",
            translation="我一定是那一切的缘由 · 无限歌词 v3.0.0",
            words=(
                LyricWord(0, 220, "I "),
                LyricWord(220, 480, "must "),
                LyricWord(480, 680, "be "),
                LyricWord(680, 880, "the "),
                LyricWord(880, 1080, "reason "),
                LyricWord(1080, 1250, "why"),
            ),
        ),
        LyricLine(
            start_ms=1250,
            end_ms=2500,
            text="You have given up your smiles",
            translation="让你悄然放弃了所有的微笑 · 三形态同开检验",
            words=(
                LyricWord(1250, 1460, "You "),
                LyricWord(1460, 1680, "have "),
                LyricWord(1680, 1950, "given "),
                LyricWord(1950, 2120, "up "),
                LyricWord(2120, 2300, "your "),
                LyricWord(2300, 2500, "smiles"),
            ),
        ),
        LyricLine(
            start_ms=2500,
            end_ms=3750,
            text="星海を越えて響くメロディ",
            translation="跨越星海回响的旋律 · Wayland / X11 透明穿透测试",
            words=(
                LyricWord(2500, 2750, "星海"),
                LyricWord(2750, 2930, "を"),
                LyricWord(2930, 3220, "越えて"),
                LyricWord(3220, 3490, "響く"),
                LyricWord(3490, 3750, "メロディ"),
            ),
        ),
        LyricLine(
            start_ms=3750,
            end_ms=5200,
            text="WuxianLyric Linux + Windows Unified Core",
            translation="无限歌词跨平台统一核心 · 弹幕显示区域实时引导框校验",
            words=(
                LyricWord(3750, 4120, "WuxianLyric "),
                LyricWord(4120, 4380, "Linux + "),
                LyricWord(4380, 4680, "Windows "),
                LyricWord(4680, 4950, "Unified "),
                LyricWord(4950, 5200, "Core"),
            ),
        ),
    ]
    return track, lines


def _build_overlay_helper() -> tuple[Any, DesktopEnvironmentInfo, str]:
    """Instantiate platform overlay helper and detect DesktopEnvironmentInfo cleanly."""
    layer_shell_path = ""
    if sys.platform.startswith("linux"):
        from wuxian_lyric.platform.linux_overlay import (
            LayerShellBridge,
            LinuxOverlayHelper,
            find_layer_shell_library,
        )
        from wuxian_lyric.platform.linux_system import LinuxSystemIntegration

        found_so = find_layer_shell_library()
        layer_shell_path = str(found_so) if found_so is not None else ""
        bridge = LayerShellBridge(found_so)
        helper = LinuxOverlayHelper(bridge=bridge)
        sys_int = LinuxSystemIntegration(layer_shell_loaded=bridge.loaded)
        env_info = sys_int.environment_info()
        return helper, env_info, layer_shell_path

    # Non-Linux fallback (e.g., running smoke check directly on Windows host during dev)
    helper = None
    try:
        win_mod = importlib.import_module("wuxian_lyric.platform.windows_overlay")
        for attr in ("WindowsOverlayHelper", "Win32OverlayHelper"):
            cls = getattr(win_mod, attr, None)
            if cls is not None:
                helper = cls()
                break
    except Exception:
        helper = None

    env_info = DesktopEnvironmentInfo(
        os_name="windows" if sys.platform == "win32" else sys.platform,
        distro_name=platform.platform(),
        session_type="win32" if sys.platform == "win32" else "unknown",
        desktop_env="Windows" if sys.platform == "win32" else platform.system(),
        layer_shell_capable=False,
        layer_shell_loaded=False,
        gnome_wayland_limited=False,
        notes="Non-Linux environment detected; Linux Wayland/MPRIS checks adapted cleanly.",
    )
    return helper, env_info, layer_shell_path


def check_desktop_environment() -> tuple[dict[str, Any], Any]:
    """Check 1: DesktopEnvironmentInfo detection (distro, session, DE, layer-shell .so)."""
    try:
        helper, info, so_path = _build_overlay_helper()
        details: dict[str, Any] = dataclasses.asdict(info)
        details["layer_shell_library_path"] = so_path
        details["env_xdg_session_type"] = os.environ.get("XDG_SESSION_TYPE", "")
        details["env_xdg_current_desktop"] = os.environ.get("XDG_CURRENT_DESKTOP", "")
        details["env_wayland_display"] = os.environ.get("WAYLAND_DISPLAY", "")
        details["env_display"] = os.environ.get("DISPLAY", "")
        details["env_qt_qpa_platform"] = os.environ.get("QT_QPA_PLATFORM", "")

        status = "PASS"
        summary_note = info.notes or f"{info.distro_name or info.os_name} ({info.desktop_env} / {info.session_type})"
        if info.os_name == "linux":
            if info.gnome_wayland_limited:
                status = "WARN"
            elif info.layer_shell_capable and not info.layer_shell_loaded:
                status = "WARN"

        return (
            {
                "name": "desktop_environment",
                "status": status,
                "passed": True,
                "summary": summary_note,
                "details": details,
            },
            helper,
        )
    except Exception as exc:
        return (
            {
                "name": "desktop_environment",
                "status": "FAIL",
                "passed": False,
                "summary": f"Failed to detect DesktopEnvironmentInfo: {exc}",
                "details": {"error": repr(exc)},
            },
            None,
        )


def check_dbus_and_mpris(*, strict_dbus: bool = False) -> dict[str, Any]:
    """Check 2: Verify jeepney D-Bus session connectivity and list live MPRIS2 players."""
    if not sys.platform.startswith("linux"):
        return {
            "name": "dbus_mpris2",
            "status": "WARN",
            "passed": True,
            "summary": "Skipped D-Bus/MPRIS2 live probe on non-Linux platform.",
            "details": {"platform": sys.platform, "players": [], "bus_names": []},
        }

    # Check jeepney import first
    try:
        import jeepney
        from jeepney import DBusAddress, MessageType, new_method_call
        from jeepney.io.blocking import open_dbus_connection

        jeepney_version = getattr(jeepney, "__version__", "installed")
    except Exception as exc:
        return {
            "name": "dbus_mpris2",
            "status": "FAIL",
            "passed": False,
            "summary": f"jeepney is not importable: {exc}",
            "details": {"error": repr(exc)},
        }

    dbus_addr_env = os.environ.get("DBUS_SESSION_BUS_ADDRESS", "")
    is_headless_qt = os.environ.get("QT_QPA_PLATFORM", "").strip().lower() in ("offscreen", "minimal")
    has_gui_session = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))

    # Raw jeepney SESSION bus probe
    mpris_buses: list[str] = []
    dbus_connected = False
    dbus_error = ""
    try:
        conn = open_dbus_connection(bus="SESSION")
        try:
            addr = DBusAddress(
                "/org/freedesktop/DBus",
                bus_name="org.freedesktop.DBus",
                interface="org.freedesktop.DBus",
            )
            reply = conn.send_and_get_reply(new_method_call(addr, "ListNames"), timeout=2.0)
            if reply.header.message_type == MessageType.method_return and reply.body:
                dbus_connected = True
                all_names = reply.body[0]
                mpris_buses = sorted(
                    str(n) for n in all_names if isinstance(n, str) and n.startswith("org.mpris.MediaPlayer2.")
                )
            else:
                dbus_error = f"Unexpected D-Bus reply type: {reply.header.message_type}"
        finally:
            conn.close()
    except Exception as exc:
        dbus_error = str(exc)

    # Also exercise WuxianLyric's LinuxMprisMediaTracker
    friendly_players: list[str] = []
    active_snapshot: dict[str, Any] | None = None
    tracker_error = ""
    if dbus_connected:
        try:
            from wuxian_lyric.platform.linux_mpris import LinuxMprisMediaTracker

            tracker = LinuxMprisMediaTracker()
            try:
                friendly_players = tracker.list_players()
                snap = tracker.poll_snapshot()
                if snap is not None and snap.track.is_valid:
                    active_snapshot = {
                        "player": snap.track.player_name,
                        "title": snap.track.title,
                        "artist": snap.track.artist,
                        "is_playing": snap.is_playing,
                        "position_ms": snap.position_ms,
                        "duration_ms": snap.track.duration_ms,
                    }
            finally:
                tracker.close()
        except Exception as exc:
            tracker_error = str(exc)

    if dbus_connected and not tracker_error:
        player_desc = ", ".join(friendly_players) if friendly_players else "none currently running"
        return {
            "name": "dbus_mpris2",
            "status": "PASS",
            "passed": True,
            "summary": f"jeepney {jeepney_version} connected to SESSION bus; MPRIS2 players ({len(mpris_buses)}): {player_desc}",
            "details": {
                "jeepney_version": jeepney_version,
                "dbus_connected": True,
                "dbus_session_bus_address": dbus_addr_env or "(default XDG_RUNTIME_DIR/bus)",
                "bus_names": mpris_buses,
                "players": friendly_players,
                "active_snapshot": active_snapshot,
            },
        }

    # In headless SSH sessions without DBUS_SESSION_BUS_ADDRESS, warn unless --strict-dbus
    if not dbus_connected and (is_headless_qt or not has_gui_session) and not strict_dbus:
        uid = getattr(os, "getuid", lambda: 1000)()
        hint = f'export DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/{uid}/bus"'
        return {
            "name": "dbus_mpris2",
            "status": "WARN",
            "passed": True,
            "summary": f"Headless/SSH session has no D-Bus SESSION bus ({dbus_error}). Tip: {hint}",
            "details": {
                "jeepney_version": jeepney_version,
                "dbus_connected": False,
                "dbus_error": dbus_error,
                "hint": hint,
                "bus_names": [],
                "players": [],
            },
        }

    return {
        "name": "dbus_mpris2",
        "status": "FAIL",
        "passed": False,
        "summary": f"D-Bus / MPRIS2 check failed: {dbus_error or tracker_error}",
        "details": {
            "jeepney_version": jeepney_version,
            "dbus_connected": dbus_connected,
            "dbus_error": dbus_error,
            "tracker_error": tracker_error,
            "bus_names": mpris_buses,
            "players": friendly_players,
        },
    }


def _probe_tcp_port(host: str, port: int, timeout: float = 0.6) -> tuple[bool, float, str]:
    t0 = time.perf_counter()
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            return True, round(elapsed_ms, 2), ""
    except OSError as exc:
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return False, round(elapsed_ms, 2), str(exc)


def check_splayer_bridge(
    host: str = DEFAULT_SPLAYER_HOST,
    api_port: int = DEFAULT_SPLAYER_PORT,
    bridge_port: int = DEFAULT_SPLAYER_BRIDGE_PORT,
) -> dict[str, Any]:
    """Check 3: Non-blocking SPlayer-Next port 14558 reachability check (never fails if offline)."""
    api_open, api_ms, api_err = _probe_tcp_port(host, api_port)
    bridge_open, bridge_ms, bridge_err = _probe_tcp_port(host, bridge_port)

    http_status: int | None = None
    http_note = ""
    if api_open:
        try:
            import requests

            with requests.Session() as sess:
                sess.trust_env = False  # Never route localhost probe through proxy
                resp = sess.get(f"http://{host}:{api_port}/", timeout=(0.4, 0.8))
                http_status = int(resp.status_code)
                http_note = f"HTTP {http_status}"
        except Exception as exc:
            http_note = f"TCP open, HTTP probe note: {exc}"

    if api_open:
        summary = f"SPlayer-Next External API reachable at {host}:{api_port} ({api_ms} ms, {http_note or 'TCP OK'})"
        state = "online"
    else:
        summary = f"SPlayer-Next not running on {host}:{api_port} (optional — normal MPRIS2 mode unaffected)"
        state = "not_running"

    return {
        "name": "splayer_bridge",
        "status": "PASS",
        "passed": True,
        "summary": summary,
        "details": {
            "state": state,
            "optional": True,
            "host": host,
            "api_port": api_port,
            "api_reachable": api_open,
            "api_latency_ms": api_ms,
            "api_http_status": http_status,
            "api_error": "" if api_open else api_err,
            "bridge_port": bridge_port,
            "bridge_reachable": bridge_open,
            "bridge_latency_ms": bridge_ms,
            "bridge_error": "" if bridge_open else bridge_err,
        },
    }


def _try_import_dynamic_island_class() -> tuple[Any | None, str]:
    """Locate real DynamicIslandWindow if present in wuxian_lyric.overlays."""
    candidates = (
        ("wuxian_lyric.overlays.dynamic_island_window", "DynamicIslandWindow"),
        ("wuxian_lyric.overlays.dynamic_island", "DynamicIslandWindow"),
        ("wuxian_lyric.overlays", "DynamicIslandWindow"),
    )
    for mod_name, cls_name in candidates:
        try:
            mod = importlib.import_module(mod_name)
            cls = getattr(mod, cls_name, None)
            if cls is not None:
                return cls, f"{mod_name}.{cls_name}"
        except Exception:
            continue
    return None, ""


def _create_fallback_dynamic_island(overlay_helper: Any, palette: ThemePalette) -> Any:
    """Clean lightweight Qt6 Dynamic Island smoke widget used only if real module is absent."""
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QBrush, QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen
    from PySide6.QtWidgets import QApplication, QWidget

    class _FallbackDynamicIslandWindow(QWidget):
        def __init__(self, helper: Any = None) -> None:
            super().__init__(
                None,
                Qt.WindowType.Tool
                | Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowStaysOnTopHint
                | Qt.WindowType.WindowDoesNotAcceptFocus,
            )
            self._helper = helper
            self._palette = palette
            self._primary = "WuxianLyric Dynamic Island"
            self._secondary = "灵动岛烟雾验证预览"
            self._progress = 0.4
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.resize(540, 62)

        def apply_config(self, cfg: dict[str, Any], pal: ThemePalette | None = None) -> None:
            if pal is not None:
                self._palette = pal
            w = max(320, min(1400, int(cfg.get("width", 540) or 540)))
            h = int(cfg.get("height", 0) or 0)
            h = 62 if h <= 0 else max(36, min(140, h))
            self.resize(w, h)
            screen = QApplication.primaryScreen()
            bounds = screen.availableGeometry() if screen is not None else QRectF(0, 0, 1920, 1080).toRect()
            top_margin = int(cfg.get("top_margin", 10) or 10)
            x = bounds.left() + (bounds.width() - w) // 2 + int(cfg.get("x_offset", 0) or 0)
            y = bounds.top() + max(4, top_margin)
            self.move(x, y)

        def update_frame(self, frame: ActiveLyricFrame) -> None:
            self._primary = frame.primary_text or frame.track.title
            self._secondary = frame.secondary_text
            self._progress = max(0.0, min(1.0, float(frame.word_progress)))
            self.update()

        def set_overlay_visible(self, visible: bool) -> None:
            if visible:
                self.show()
                if self._helper is not None:
                    self._helper.configure_overlay_window(
                        self,
                        click_through=True,
                        fullscreen_layer=False,
                        anchor_top=True,
                        namespace="wuxian-lyric-island",
                    )
            else:
                self.hide()

        def paintEvent(self, _event: Any) -> None:
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            rect = QRectF(2.0, 2.0, self.width() - 4.0, self.height() - 4.0)
            path = QPainterPath()
            path.addRoundedRect(rect, rect.height() * 0.5, rect.height() * 0.5)
            bg = QColor(self._palette.bg_primary)
            bg.setAlpha(232)
            p.fillPath(path, QBrush(bg))
            border = QColor(self._palette.accent)
            border.setAlpha(140)
            p.setPen(QPen(border, 1.4))
            p.drawPath(path)

            # Mini accent pill progress bar at bottom edge
            bar_w = max(8.0, (rect.width() - 56.0) * self._progress)
            grad = QLinearGradient(28.0, 0.0, 28.0 + bar_w, 0.0)
            grad.setColorAt(0.0, QColor(self._palette.accent))
            grad.setColorAt(1.0, QColor(self._palette.lyric_highlight))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(grad)
            p.drawRoundedRect(QRectF(28.0, rect.bottom() - 5.5, bar_w, 2.6), 1.3, 1.3)

            # Text lines
            p.setPen(QColor(self._palette.lyric_primary))
            f1 = QFont()
            f1.setPointSize(11)
            f1.setBold(True)
            p.setFont(f1)
            p.drawText(QRectF(24.0, 8.0, rect.width() - 48.0, 24.0), Qt.AlignmentFlag.AlignCenter, self._primary)

            if self._secondary:
                p.setPen(QColor(self._palette.lyric_secondary))
                f2 = QFont()
                f2.setPointSize(9)
                p.setFont(f2)
                p.drawText(QRectF(24.0, 31.0, rect.width() - 48.0, 20.0), Qt.AlignmentFlag.AlignCenter, self._secondary)

    return _FallbackDynamicIslandWindow(overlay_helper)


def _save_overlay_screenshots(
    screenshot_dir: Path,
    teleprompter: Any,
    desktop_bar: Any,
    dynamic_island: Any,
    palette: ThemePalette,
    is_offscreen: bool,
) -> list[str]:
    """Grab each overlay surface plus a composite desktop preview PNG into screenshot_dir."""
    from PySide6.QtCore import QRect, QRectF, Qt
    from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPixmap
    from PySide6.QtWidgets import QApplication

    screenshot_dir.mkdir(parents=True, exist_ok=True)
    saved: list[str] = []

    tp_pix = teleprompter.grab()
    bar_pix = desktop_bar.grab()
    isl_pix = dynamic_island.grab()

    for filename, pix in (
        ("01_teleprompter_area_guide.png", tp_pix),
        ("02_desktop_bar.png", bar_pix),
        ("03_dynamic_island.png", isl_pix),
    ):
        if not pix.isNull():
            out_path = screenshot_dir / filename
            if pix.save(str(out_path), "PNG"):
                saved.append(str(out_path))

    # Build a dark wallpaper composite preview showing all 3 overlays together (always crisp even offscreen/Wayland!)
    canvas_w = max(1280, tp_pix.width() if not tp_pix.isNull() else 1280)
    canvas_h = max(720, tp_pix.height() if not tp_pix.isNull() else 720)
    composite = QPixmap(canvas_w, canvas_h)
    composite.fill(QColor("#110B18"))
    painter = QPainter(composite)
    try:
        grad = QLinearGradient(0.0, 0.0, float(canvas_w), float(canvas_h))
        grad.setColorAt(0.0, QColor(palette.bg_primary))
        grad.setColorAt(0.55, QColor("#1A1026"))
        grad.setColorAt(1.0, QColor("#0D0A14"))
        painter.fillRect(0, 0, canvas_w, canvas_h, grad)

        if not tp_pix.isNull():
            tx = max(0, (canvas_w - tp_pix.width()) // 2)
            ty = max(0, (canvas_h - tp_pix.height()) // 2)
            painter.drawPixmap(tx, ty, tp_pix)
        if not isl_pix.isNull():
            ix = max(0, (canvas_w - isl_pix.width()) // 2)
            painter.drawPixmap(ix, 14, isl_pix)
        if not bar_pix.isNull():
            bx = max(0, (canvas_w - bar_pix.width()) // 2)
            by = max(0, canvas_h - bar_pix.height() - 36)
            painter.drawPixmap(bx, by, bar_pix)

        painter.setPen(QColor(247, 238, 245, 165))
        badge_font = QFont()
        badge_font.setPointSize(10)
        painter.setFont(badge_font)
        painter.drawText(
            QRectF(16.0, float(canvas_h - 28), float(canvas_w - 32), 22.0),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            f"{APP_EN_NAME} v{APP_VERSION} · VM Smoke Composite ({QApplication.platformName()})",
        )
    finally:
        painter.end()

    comp_path = screenshot_dir / "04_composite_preview.png"
    if composite.save(str(comp_path), "PNG"):
        saved.append(str(comp_path))

    # Best-effort live full-screen capture (works on X11; Wayland compositors may restrict grabWindow(0))
    if not is_offscreen:
        try:
            screen = QApplication.primaryScreen()
            if screen is not None:
                scr_pix = screen.grabWindow(0)
                if not scr_pix.isNull() and scr_pix.width() > 0 and scr_pix.height() > 0:
                    scr_path = screenshot_dir / "05_live_screen_capture.png"
                    if scr_pix.save(str(scr_path), "PNG"):
                        saved.append(str(scr_path))
        except Exception:
            pass

    return saved


def run_overlay_visual_smoke(
    overlay_helper: Any,
    *,
    duration_sec: float = 5.0,
    save_screenshots: bool = False,
    screenshot_dir: Path = DEFAULT_SCREENSHOT_DIR,
) -> dict[str, Any]:
    """Check 4: Run a 5-second live overlay visual smoke test across all 3 overlays + Display Area guide box."""
    try:
        from PySide6.QtCore import QEventLoop, QTimer
        from PySide6.QtWidgets import QApplication
    except Exception as exc:
        return {
            "name": "overlay_visual_smoke",
            "status": "FAIL",
            "passed": False,
            "summary": f"PySide6 QtWidgets unavailable: {exc}",
            "details": {"error": repr(exc)},
        }

    from wuxian_lyric.overlays.desktop_bar_window import DesktopBarWindow
    from wuxian_lyric.overlays.teleprompter_window import TeleprompterWindow

    app = QApplication.instance()
    created_app = False
    if app is None:
        app = QApplication([sys.argv[0]])
        created_app = True

    qt_platform = str(app.platformName() or "")
    is_offscreen = qt_platform.lower() in ("offscreen", "minimal")
    screen = app.primaryScreen()
    screen_desc = (
        f"{screen.size().width()}x{screen.size().height()} @{screen.devicePixelRatio():.2g}x"
        if screen is not None
        else "none"
    )

    palette = _resolve_default_palette()
    defaults = default_settings()
    track, lines = _build_sample_bilingual_lyrics()

    teleprompter = None
    desktop_bar = None
    dynamic_island = None
    island_impl = "fallback_smoke_widget"

    try:
        # 1. Teleprompter + Display Area guide box
        teleprompter = TeleprompterWindow(overlay_helper)
        tp_cfg = dict(defaults["overlays"]["teleprompter"])
        tp_cfg["enabled"] = True
        tp_cfg["bilingual_mode"] = "bilingual"
        tp_cfg["display_area"] = {
            "anchor": DisplayAreaAnchor.TOP.value,
            "percent": 55,
            "left": 0.0,
            "top": 0.0,
            "right": 1.0,
            "bottom": 1.0,
        }
        teleprompter.apply_config(tp_cfg, palette=palette)

        # 2. Classic Desktop Lyric Bar
        desktop_bar = DesktopBarWindow(overlay_helper)
        bar_cfg = dict(defaults["overlays"]["desktop_bar"])
        bar_cfg["enabled"] = True
        bar_cfg["locked"] = False
        bar_cfg["bilingual_mode"] = "bilingual"
        bar_cfg["backdrop"] = "glass"
        desktop_bar.apply_config(bar_cfg, palette=palette)

        # 3. Dynamic Island (real module if present, else clean fallback)
        island_cls, island_source = _try_import_dynamic_island_class()
        if island_cls is not None:
            dynamic_island = island_cls(overlay_helper)
            island_impl = island_source
        else:
            dynamic_island = _create_fallback_dynamic_island(overlay_helper, palette)
            island_impl = "fallback_smoke_widget"

        isl_cfg = dict(defaults["overlays"]["dynamic_island"])
        isl_cfg["enabled"] = True
        isl_cfg["bilingual_mode"] = "bilingual"
        if hasattr(dynamic_island, "apply_config"):
            dynamic_island.apply_config(isl_cfg, palette=palette)

        # Show all 3 overlays simultaneously
        teleprompter.set_overlay_visible(True)
        desktop_bar.set_overlay_visible(True)
        if hasattr(dynamic_island, "set_overlay_visible"):
            dynamic_island.set_overlay_visible(True)
        else:
            dynamic_island.show()

        # Cycle Display Area guide box stages during the 5-second test
        area_stages = [
            DisplayAreaConfig(anchor=DisplayAreaAnchor.TOP, percent=50),
            DisplayAreaConfig(anchor=DisplayAreaAnchor.CENTER, percent=65),
            DisplayAreaConfig(anchor=DisplayAreaAnchor.CUSTOM, percent=100, left=0.12, top=0.18, right=0.88, bottom=0.72),
        ]
        area_badges_shown: list[str] = []
        stage_triggered = -1

        total_ms = max(600, int(round(duration_sec * 1000.0)))
        start_mono = time.monotonic()
        frames_pushed = 0
        screenshots_saved: list[str] = []
        screenshot_taken = False
        screenshot_target_ms = int(total_ms * 0.52)

        loop = QEventLoop()
        tick_timer = QTimer()
        tick_timer.setInterval(33)

        def _push_frame_for_elapsed(elapsed_ms: int) -> None:
            nonlocal frames_pushed, stage_triggered, screenshot_taken, screenshots_saved

            # Map elapsed duration across the 4 bilingual lyric lines
            scaled_pos = int((elapsed_ms / float(max(1, total_ms))) * 5000.0)
            line_idx = 0
            for idx, ln in enumerate(lines):
                if scaled_pos >= ln.start_ms:
                    line_idx = idx
            cur = lines[line_idx]
            nxt = lines[line_idx + 1] if line_idx + 1 < len(lines) else None
            span = max(1, cur.end_ms - cur.start_ms)
            word_prog = max(0.0, min(1.0, (scaled_pos - cur.start_ms) / float(span)))

            # Trigger Display Area guide box transitions
            stage_idx = min(len(area_stages) - 1, int((elapsed_ms / float(max(1, total_ms))) * len(area_stages)))
            if stage_idx != stage_triggered:
                stage_triggered = stage_idx
                area_cfg = area_stages[stage_idx]
                teleprompter.set_area_preview(area_cfg, duration_ms=2600)
                area_badges_shown.append(DisplayAreaMath.short_badge(area_cfg))

            for mode_id, widget in (
                ("teleprompter", teleprompter),
                ("desktop_bar", desktop_bar),
                ("dynamic_island", dynamic_island),
            ):
                frame = ActiveLyricFrame(
                    mode=mode_id,  # type: ignore[arg-type]
                    track=track,
                    position_ms=scaled_pos,
                    is_playing=True,
                    paused_hidden=False,
                    line_index=line_idx,
                    current_line=cur,
                    next_line=nxt,
                    primary_text=cur.text,
                    secondary_text=cur.translation,
                    words=cur.words,
                    word_progress=word_prog,
                    bilingual_mode="bilingual",
                    climax_energy=0.25,
                    cover_bytes=b"",
                    lyric_revision=1,
                )
                if hasattr(widget, "update_frame"):
                    widget.update_frame(frame)

            frames_pushed += 1

            # Capture screenshots mid-run when all 3 overlays & Display Area guide box are visible
            if save_screenshots and not screenshot_taken and elapsed_ms >= screenshot_target_ms:
                screenshot_taken = True
                app.processEvents()
                screenshots_saved = _save_overlay_screenshots(
                    screenshot_dir,
                    teleprompter,
                    desktop_bar,
                    dynamic_island,
                    palette,
                    is_offscreen,
                )

        def _on_tick() -> None:
            elapsed_ms = int((time.monotonic() - start_mono) * 1000.0)
            _push_frame_for_elapsed(elapsed_ms)
            if elapsed_ms >= total_ms:
                tick_timer.stop()
                loop.quit()

        # Kick off frame 0 immediately so even short runs render cleanly
        _push_frame_for_elapsed(0)
        tick_timer.timeout.connect(_on_tick)
        tick_timer.start()
        loop.exec()

        actual_elapsed = round(time.monotonic() - start_mono, 2)
        if save_screenshots and not screenshot_taken:
            app.processEvents()
            screenshots_saved = _save_overlay_screenshots(
                screenshot_dir,
                teleprompter,
                desktop_bar,
                dynamic_island,
                palette,
                is_offscreen,
            )

        status = "PASS"
        summary = (
            f"Rendered {frames_pushed} ticks over {actual_elapsed}s on Qt '{qt_platform}' "
            f"(3 overlays + Display Area guide: {', '.join(area_badges_shown)})"
        )
        if save_screenshots:
            summary += f"; saved {len(screenshots_saved)} screenshot(s) to {screenshot_dir}"

        return {
            "name": "overlay_visual_smoke",
            "status": status,
            "passed": True,
            "summary": summary,
            "details": {
                "qt_platform": qt_platform,
                "headless_offscreen": is_offscreen,
                "screen": screen_desc,
                "duration_requested_sec": duration_sec,
                "duration_actual_sec": actual_elapsed,
                "frames_pushed": frames_pushed,
                "overlays_tested": {
                    "teleprompter": "wuxian_lyric.overlays.teleprompter_window.TeleprompterWindow",
                    "desktop_bar": "wuxian_lyric.overlays.desktop_bar_window.DesktopBarWindow",
                    "dynamic_island": island_impl,
                    "display_area_guide_stages": area_badges_shown,
                },
                "screenshots_saved": screenshots_saved,
            },
        }
    except Exception as exc:
        return {
            "name": "overlay_visual_smoke",
            "status": "FAIL",
            "passed": False,
            "summary": f"Overlay visual smoke test crashed: {exc}",
            "details": {
                "qt_platform": qt_platform,
                "error": repr(exc),
            },
        }
    finally:
        for w in (teleprompter, desktop_bar, dynamic_island):
            if w is not None:
                try:
                    if hasattr(w, "set_overlay_visible"):
                        w.set_overlay_visible(False)
                    w.close()
                except Exception:
                    pass
        if created_app and app is not None:
            try:
                app.processEvents()
            except Exception:
                pass


def _print_human_summary(report: dict[str, Any]) -> None:
    overall = "PASS" if report["passed"] else "FAIL"
    print("=" * 72)
    print(f"  {APP_NAME} {APP_EN_NAME} v{APP_VERSION} — Linux VM Smoke Check [{overall}]")
    print("=" * 72)
    for chk in report["checks"]:
        badge = f"[{chk['status']:4s}]"
        print(f"  {badge} {chk['name']:22s} : {chk['summary']}")
    print("-" * 72)
    env_chk = next((c for c in report["checks"] if c["name"] == "desktop_environment"), None)
    if env_chk and isinstance(env_chk.get("details"), dict):
        d = env_chk["details"]
        print(
            f"  Env  : os={d.get('os_name')} | distro={d.get('distro_name') or 'n/a'} | "
            f"session={d.get('session_type')} | de={d.get('desktop_env')}"
        )
        print(
            f"  Layer: capable={d.get('layer_shell_capable')} | loaded={d.get('layer_shell_loaded')} | "
            f"gnome_limited={d.get('gnome_wayland_limited')} | so={d.get('layer_shell_library_path') or 'none'}"
        )
    print("=" * 72)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=f"{APP_EN_NAME} v{APP_VERSION} Linux VM Verification & Visual Smoke Check"
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=5.0,
        help="Live overlay visual smoke test duration in seconds (default: 5.0)",
    )
    parser.add_argument(
        "--save-screenshots",
        action="store_true",
        help=f"Save overlay preview PNGs to --screenshot-dir (default: {DEFAULT_SCREENSHOT_DIR})",
    )
    parser.add_argument(
        "--screenshot-dir",
        type=Path,
        default=DEFAULT_SCREENSHOT_DIR,
        help=f"Directory to store PNG screenshots (default: {DEFAULT_SCREENSHOT_DIR})",
    )
    parser.add_argument(
        "--skip-visual",
        action="store_true",
        help="Skip the 5-second Qt overlay visual test (run environment + D-Bus + SPlayer checks only)",
    )
    parser.add_argument(
        "--splayer-host",
        default=DEFAULT_SPLAYER_HOST,
        help=f"SPlayer-Next API host (default: {DEFAULT_SPLAYER_HOST})",
    )
    parser.add_argument(
        "--splayer-port",
        type=int,
        default=DEFAULT_SPLAYER_PORT,
        help=f"SPlayer-Next External API port (default: {DEFAULT_SPLAYER_PORT})",
    )
    parser.add_argument(
        "--splayer-bridge-port",
        type=int,
        default=DEFAULT_SPLAYER_BRIDGE_PORT,
        help=f"SPlayer-Next bridge port (default: {DEFAULT_SPLAYER_BRIDGE_PORT})",
    )
    parser.add_argument(
        "--strict-dbus",
        action="store_true",
        help="Treat unavailable D-Bus session bus as FAIL even under headless offscreen mode",
    )
    parser.add_argument(
        "--json-only",
        action="store_true",
        help="Print only the JSON summary report to stdout (ideal for scripts/CI)",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="Optional path to write the JSON report file",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    started_at = time.strftime("%Y-%m-%dT%H:%M:%S%z")

    checks: list[dict[str, Any]] = []

    # 1. DesktopEnvironmentInfo & layer-shell probe
    env_result, overlay_helper = check_desktop_environment()
    checks.append(env_result)

    # 2. jeepney D-Bus SESSION & live MPRIS2 players
    checks.append(check_dbus_and_mpris(strict_dbus=args.strict_dbus))

    # 3. Non-blocking SPlayer-Next port 14558 probe
    checks.append(
        check_splayer_bridge(
            host=args.splayer_host,
            api_port=args.splayer_port,
            bridge_port=args.splayer_bridge_port,
        )
    )

    # 4. 5-second live overlay visual smoke test
    if args.skip_visual:
        checks.append(
            {
                "name": "overlay_visual_smoke",
                "status": "WARN",
                "passed": True,
                "summary": "Skipped by --skip-visual flag.",
                "details": {"skipped": True},
            }
        )
    else:
        checks.append(
            run_overlay_visual_smoke(
                overlay_helper,
                duration_sec=max(0.5, float(args.duration)),
                save_screenshots=bool(args.save_screenshots),
                screenshot_dir=args.screenshot_dir,
            )
        )

    all_passed = all(bool(c.get("passed")) for c in checks)
    report: dict[str, Any] = {
        "app": APP_EN_NAME,
        "version": APP_VERSION,
        "timestamp": started_at,
        "python": sys.version.split()[0],
        "platform": sys.platform,
        "passed": all_passed,
        "summary": {
            "pass": sum(1 for c in checks if c["status"] == "PASS"),
            "warn": sum(1 for c in checks if c["status"] == "WARN"),
            "fail": sum(1 for c in checks if c["status"] == "FAIL"),
        },
        "checks": checks,
    }

    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    elif args.save_screenshots:
        try:
            args.screenshot_dir.mkdir(parents=True, exist_ok=True)
            (args.screenshot_dir / "smoke_report.json").write_text(
                json.dumps(report, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        except OSError:
            pass

    if args.json_only:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        _print_human_summary(report)
        print("\n--- JSON SUMMARY ---")
        print(json.dumps(report, indent=2, ensure_ascii=False))

    return 0 if all_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
