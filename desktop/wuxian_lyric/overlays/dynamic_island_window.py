"""Apple-grade Dynamic Island overlay window for WuxianLyric v3.0.0 (PySide6).

Ported faithfully from `pc-extension/limbus_overlay_modes.py` to clean Qt6:
- Top pill capsule (or optional top-attached notch) anchored centered with
  ``x_offset`` & ``top_margin``, customizable width (300..1600 px), auto or
  manual height (0 = auto, or 32..160 px), and font size.
- Cached album cover art decode & 0.32s sine crossfade from ``frame.cover_bytes``
  with rounded/circular clipping, balanced by a live 5-bar waveform wing.
- 4 Apple-grade transitions: ``fluid``, ``dissolve``, ``slide``, ``spring``
  with staggered subtitle handoff and rapid-cut pose inheritance.
- Word-by-word soft shimmer highlight sweep with stationary integer-pixel
  alignment and backward-clock anti-jitter smoothing.
- 3 hover modes: ``auto_hide`` (smoothly dodges/fades when cursor approaches
  so browser tabs & titlebars are never blocked), ``expand`` (expands smoothly
  to reveal track metadata, progress bar, and vector playback controls), ``none``.
- Independent bilingual display (``bilingual`` / ``original`` / ``translation``).
"""

from __future__ import annotations

import math
import sys
import time
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetricsF,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import QApplication, QWidget

from ..gpu_accel import GpuOverlayWindow, resolve_render_interval_ms
from ..lyric_text import compact_lyric_text
from ..models import ActiveLyricFrame, BilingualDisplayMode, ThemePalette
from ..platform.base import OverlayWindowHelper
from .desktop_bar_window import (
    VectorToolButton,
    _apply_font_quality,
    _blend_color,
    _clamp01,
    _clamp_point,
    _default_ui_font_family,
    _ease_in_out_sine,
    _ease_out_back,
    _ease_out_cubic,
    _ease_out_quart,
    _resolve_lyric_position_ms,
    compute_word_karaoke_progress,
)

ISLAND_MOTIONS: tuple[str, ...] = ("fluid", "dissolve", "slide", "spring")
ISLAND_HOVER_MODES: tuple[str, ...] = ("auto_hide", "expand", "none")
ISLAND_STYLES: tuple[str, ...] = ("pill", "notch")


def _island_motion_duration(motion: str) -> float:
    return {"fluid": 0.36, "dissolve": 0.32, "slide": 0.36, "spring": 0.42}.get(motion, 0.36)


def _sample_island_motion(motion: str, t: float, travel: float) -> dict[str, float]:
    t = _clamp01(t)
    m = motion if motion in ISLAND_MOTIONS else "fluid"
    if t >= 1.0:
        return {
            "out_alpha": 0.0,
            "out_x": 0.0,
            "out_y": 0.0,
            "out_scale": 1.0,
            "out_blur_halo": 0.0,
            "in_alpha": 1.0,
            "in_x": 0.0,
            "in_y": 0.0,
            "in_scale": 1.0,
            "in_sub_alpha": 1.0,
            "in_sub_x": 0.0,
            "in_sub_y": 0.0,
            "in_sub_scale": 1.0,
        }
    if m == "dissolve":
        out_p = _clamp01(t / 0.55)
        out_e = _ease_in_out_sine(out_p)
        in_p = _clamp01((t - 0.10) / 0.90)
        in_e = _ease_in_out_sine(in_p)
        sub_p = _clamp01((t - 0.14) / 0.86)
        sub_e = _ease_in_out_sine(sub_p)
        return {
            "out_alpha": 1.0 - out_e,
            "out_x": 0.0,
            "out_y": 0.0,
            "out_scale": 1.0 - 0.04 * out_e,
            "out_blur_halo": math.sin(math.pi * out_p) * 0.10,
            "in_alpha": in_e,
            "in_x": 0.0,
            "in_y": 0.0,
            "in_scale": 0.97 + 0.03 * in_e,
            "in_sub_alpha": sub_e,
            "in_sub_x": 0.0,
            "in_sub_y": 0.0,
            "in_sub_scale": 0.97 + 0.03 * sub_e,
        }
    if m == "slide":
        out_p = _clamp01(t / 0.52)
        out_move = _ease_out_cubic(out_p)
        in_p = _clamp01((t - 0.08) / 0.92)
        in_move = _ease_out_quart(in_p)
        sub_p = _clamp01((t - 0.14) / 0.86)
        sub_move = _ease_out_quart(sub_p)
        return {
            "out_alpha": 1.0 - _ease_in_out_sine(out_p),
            "out_x": -36.0 * out_move,
            "out_y": 0.0,
            "out_scale": 1.0 - 0.04 * out_move,
            "out_blur_halo": math.sin(math.pi * out_p) * 0.10,
            "in_alpha": _ease_out_cubic(in_p),
            "in_x": 36.0 * (1.0 - in_move),
            "in_y": 0.0,
            "in_scale": 0.96 + 0.04 * in_move,
            "in_sub_alpha": _ease_out_cubic(sub_p),
            "in_sub_x": 30.0 * (1.0 - sub_move),
            "in_sub_y": 0.0,
            "in_sub_scale": 0.96 + 0.04 * sub_move,
        }
    if m == "spring":
        out_p = _clamp01(t / 0.50)
        out_move = _ease_out_cubic(out_p)
        in_p = _clamp01((t - 0.06) / 0.94)
        in_spring = _ease_out_back(in_p, 1.12)
        sub_p = _clamp01((t - 0.14) / 0.86)
        sub_spring = _ease_out_back(sub_p, 1.05)
        return {
            "out_alpha": 1.0 - _ease_in_out_sine(out_p),
            "out_x": 0.0,
            "out_y": -travel * out_move,
            "out_scale": 1.0 - 0.08 * out_move,
            "out_blur_halo": math.sin(math.pi * out_p) * 0.14,
            "in_alpha": _ease_out_cubic(in_p),
            "in_x": 0.0,
            "in_y": travel * (1.0 - in_spring),
            "in_scale": max(0.85, 0.91 + 0.09 * in_spring),
            "in_sub_alpha": _ease_out_cubic(sub_p),
            "in_sub_x": 0.0,
            "in_sub_y": travel * 0.78 * (1.0 - sub_spring),
            "in_sub_scale": max(0.85, 0.93 + 0.07 * sub_spring),
        }
    # Default: fluid (Apple-grade upward handoff + subtle halo + staggered subtitle)
    out_p = _clamp01(t / 0.52)
    out_move = _ease_out_cubic(out_p)
    in_p = _clamp01((t - 0.08) / 0.92)
    in_move = _ease_out_quart(in_p)
    sub_p = _clamp01((t - 0.14) / 0.86)
    sub_move = _ease_out_quart(sub_p)
    return {
        "out_alpha": 1.0 - _ease_in_out_sine(out_p),
        "out_x": 0.0,
        "out_y": -travel * out_move,
        "out_scale": 1.0 - 0.08 * out_move,
        "out_blur_halo": math.sin(math.pi * out_p) * 0.14,
        "in_alpha": _ease_out_cubic(in_p),
        "in_x": 0.0,
        "in_y": travel * (1.0 - in_move),
        "in_scale": 0.93 + 0.07 * in_move,
        "in_sub_alpha": _ease_out_cubic(sub_p),
        "in_sub_x": 0.0,
        "in_sub_y": travel * 0.78 * (1.0 - sub_move),
        "in_sub_scale": 0.95 + 0.05 * sub_move,
    }


class DynamicIslandWindow(GpuOverlayWindow):
    """Top Dynamic Island capsule with 4 Apple-grade transitions, cover fade-in, and hover dodge/expand."""

    prev_requested = Signal()
    play_pause_requested = Signal()
    next_requested = Signal()
    open_panel_requested = Signal()

    DODGE_SEC = 0.26
    COVER_FADE_SEC = 0.32

    def __init__(
        self,
        overlay_helper: OverlayWindowHelper | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(
            parent,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self._overlay_helper = overlay_helper
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self._cfg: dict[str, Any] = {
            "enabled": False,
            "bilingual_mode": "bilingual",
            "motion": "fluid",
            "hover_mode": "auto_hide",
            "style": "notch",
            "locked": False,
            "width": 540,
            "height": 0,
            "font_family": "",
            "font_size": 15,
            "top_margin": 10,
            "x_offset": 0,
            "show_cover": True,
            "karaoke_sweep": True,
        }
        self._palette: ThemePalette | None = None
        self._last_frame: ActiveLyricFrame | None = None
        self.screen_point: QPoint | None = None
        self._desired_screen_pos: QPoint | None = None
        self._target_size = QSize(540, 40)

        # Hover dodge & expand state
        self.locked: bool = False
        self.hover: bool = False
        self.hover_mode: str = "auto_hide"
        self.hover_hidden: bool = False
        self._hover_hiding: bool = False
        self.dodge: float = 0.0
        self.dodge_from: float = 0.0
        self.dodge_target: float = 0.0
        self.dodge_started: float = 0.0
        self.anchor_rect: QRect = QRect()
        self.can_restore: Callable[[], bool] | None = None
        self.on_restore: Callable[[], None] | None = None

        self.fade: float = 1.0
        self._fade_anim_active: bool = False
        self._fade_from: float = 1.0
        self._fade_target: float = 1.0
        self._fade_started: float = 0.0
        self._fade_dur: float = 0.90
        self._fade_hide_when_done: bool = False
        self.amount: float = 0.0
        self.origin: float = 0.0
        self.target: float = 0.0
        self.started: float = 0.0

        # Typography & capsule geometry
        self.font_px: int = 15
        self.sub_px: int = 11
        self.eff_font_px: int = 15
        self.eff_sub_px: int = 11
        self.cover_size: int = 24
        self.wing_pad: int = 12
        self.inset: int = 58
        self.notch: bool = True
        self.primary: QFont = self._make_font(15, True)
        self.secondary: QFont = self._make_font(11, False)
        self.char_edges: dict[int, float] = {}

        self.compact_width: float = 540.0
        self.width_from: float = 540.0
        self.width_goal: float = 540.0
        self.width_started: float = 0.0
        self.compact_height: float = 40.0
        self.height_from: float = 40.0
        self.height_goal: float = 40.0
        self.height_started: float = 0.0
        self.dual_mix: float = 0.0
        self.dual_from: float = 0.0
        self.dual_goal: float = 0.0
        self.dual_started: float = 0.0
        self._snap_next_measure: bool = False

        # Playback / lyric state
        self._cur_text: str = ""
        self._cur_translation: str = ""
        self._cur_title: str = ""
        self._cur_artist: str = ""
        self._cur_duration_ms: int = 0
        self._cur_position_ms: int = 0
        self._cur_playing: bool = False
        self._cur_precise: bool = False
        self._cur_track_key: str = ""
        self._cur_line_key: tuple[Any, ...] = ()

        # Cover pixmap & crossfade cache (with lazy bundled Octagram fallback)
        self._cover_pixmap: QPixmap | None = None
        self._cover_cache_key: tuple[Any, ...] = ()
        self._default_cover_pix: QPixmap | None = None
        self._default_cover_loaded: bool = False
        self.prev_cover: QPixmap | None = None
        self.cover_fade: float = 1.0
        self.cover_fade_started: float = 0.0

        # Dual-track transition & 60fps sweep state
        self.island_motion: str = "fluid"
        self.trans_active: bool = False
        self.trans_dur: float = 0.0
        self.trans_started: float = 0.0
        self.prev_text: str = ""
        self.prev_translation: str = ""
        self.prev_progress: float = 1.0
        self.prev_precise: bool = False
        self.prev_font: QFont | None = None
        self.prev_sub_font: QFont | None = None
        self.prev_char_edges: dict[int, float] = {}
        self.prev_out_alpha_scale: float = 1.0
        self.prev_out_x0: float = 0.0
        self.prev_out_y0: float = 0.0
        self.display_progress: float = 1.0
        self.target_progress: float = 1.0
        self.wave: float = 0.0

        self.age: float = 0.0
        self.timed: bool = False
        self.last_frame_ts: float = time.monotonic()

        # Timers
        self._anim_timer = QTimer(self)
        self._anim_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._anim_timer.setInterval(16)
        self._anim_timer.timeout.connect(self._tick)

        self._hover_watch = QTimer(self)
        self._hover_watch.setInterval(50)
        self._hover_watch.timeout.connect(self._poll_hover)

        self._expand_delay = QTimer(self)
        self._expand_delay.setSingleShot(True)
        self._expand_delay.timeout.connect(self._expand)

        # Expanded hover vector mini controls
        self._buttons: list[VectorToolButton] = []
        for key, tip in (
            ("prev", "上一首"),
            ("playpause", "播放 / 暂停"),
            ("next", "下一首"),
            ("panel", "打开控制面板"),
        ):
            btn = VectorToolButton(key, tip, self)
            btn.clicked.connect(lambda _checked=False, cmd=key: self._on_button_clicked(cmd))
            btn.hide()
            self._buttons.append(btn)
        self._buttons[1].set_accent(self._accent_color())

        self._measure(snap_height=True)
        self._place()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def apply_config(
        self,
        cfg: dict[str, Any],
        palette: ThemePalette | None = None,
        screen_point: QPoint | None = None,
    ) -> None:
        """Apply dynamic_island config section and optional theme palette."""
        old_cfg = dict(self._cfg)
        merged = dict(self._cfg)
        if cfg:
            merged.update(cfg)
        if palette is not None:
            self._palette = palette
        if screen_point is not None:
            self.screen_point = screen_point

        merged["width"] = max(300, min(1600, int(merged.get("width", 540) or 540)))
        raw_h = int(merged.get("height", 0) or 0)
        merged["height"] = 0 if raw_h <= 0 else max(32, min(160, raw_h))
        merged["font_size"] = max(11, min(36, int(merged.get("font_size", 15) or 15)))
        merged["top_margin"] = max(0, min(300, int(merged.get("top_margin", 10) or 0)))
        merged["x_offset"] = max(-1200, min(1200, int(merged.get("x_offset", 0) or 0)))
        if merged.get("motion") not in ISLAND_MOTIONS:
            merged["motion"] = "fluid"
        if merged.get("hover_mode") not in ISLAND_HOVER_MODES:
            merged["hover_mode"] = "auto_hide"
        raw_style = str(merged.get("style") or "notch").strip().lower()
        merged["style"] = raw_style if raw_style in ISLAND_STYLES else "notch"
        if merged.get("bilingual_mode") not in ("bilingual", "original", "translation"):
            merged["bilingual_mode"] = "bilingual"

        style_changed = old_cfg.get("style") != merged.get("style")
        self._cfg = merged
        self.notch = merged["style"] == "notch"
        self.locked = bool(merged.get("locked", False))
        if self.locked:
            self.hover = False
        self.hover_mode = str(merged["hover_mode"])
        self.island_motion = str(merged["motion"])
        self._buttons[1].set_accent(self._accent_color())

        if (
            style_changed
            or old_cfg.get("bilingual_mode") != merged.get("bilingual_mode")
            or old_cfg.get("font_size") != merged.get("font_size")
            or old_cfg.get("height") != merged.get("height")
            or old_cfg.get("font_family") != merged.get("font_family")
            or old_cfg.get("show_cover") != merged.get("show_cover")
        ):
            self._snap_next_measure = True

        # Click-through whenever locked, auto_hide, or none (never steals browser tab clicks!)
        click_through = self.locked or self.hover_mode != "expand"
        self._apply_click_through(click_through)

        if not self._can_expand():
            self._collapse()
        if self.hover_mode != "auto_hide":
            self.suspend_auto_hide()

        # Re-project cached frame when bilingual mode changed
        if self._last_frame is not None and old_cfg.get("bilingual_mode") != merged.get("bilingual_mode"):
            self._apply_frame_content(self._last_frame, force_reproject=True)

        self._measure(snap_height=True, snap_width=style_changed)
        self._place()
        self._sync_hover_watch()
        if self.isVisible():
            self._tick()
            self.update()
        else:
            self.update()

    def set_retro_mode(self, enabled: bool) -> None:
        if self._retro_mode == enabled:
            return
        super().set_retro_mode(enabled)
        self._hover_watch.setInterval(250 if enabled else 50)
        if enabled:
            self.trans_active = False
            self.trans_dur = 0.0
            self.prev_text = self.prev_translation = ""
            self.prev_char_edges.clear()
            self.cover_fade = 1.0
            self.prev_cover = None
        if self._last_frame is not None and not self.is_fading_out:
            self._apply_frame_content(self._last_frame, force_reproject=True)
        else:
            self._measure(snap_height=True, snap_width=True)
            self._place()
            if self.isVisible():
                self._tick()

    def update_frame(self, frame: ActiveLyricFrame | None) -> None:
        """Consume an immutable ActiveLyricFrame from OverlayManager."""
        if frame is None or frame.paused_hidden:
            self.graceful_fade_out(hide_when_done=True)
            return
        self._cancel_fade_out(smooth_restore=True)
        self._last_frame = frame
        self._apply_frame_content(frame, force_reproject=False)

    @property
    def is_fading_out(self) -> bool:
        return bool(self._fade_anim_active and self._fade_target <= 0.001)

    def _cancel_fade_out(self, *, smooth_restore: bool = True) -> None:
        if self._fade_anim_active and self._fade_target >= 0.99 and not self._fade_hide_when_done:
            return
        if self.is_fading_out or self.fade < 0.995:
            self._fade_hide_when_done = False
            if smooth_restore and self.isVisible():
                self._fade_from = self.fade
                self._fade_target = 1.0
                self._fade_started = time.monotonic()
                self._fade_dur = max(0.35, 0.65 * (1.0 - self.fade))
                self._fade_anim_active = True
            else:
                self._fade_anim_active = False
                self.fade = 1.0

    def graceful_fade_out(self, *, hide_when_done: bool = True, duration_sec: float = 0.90) -> None:
        """Smoothly ease capsule opacity down to 0 before clearing and hiding."""
        want_hide = bool(hide_when_done)
        if self.is_fading_out and self._fade_hide_when_done == want_hide:
            return
        dur = 0.0 if self._retro_mode else max(0.0, float(duration_sec))
        self._cur_playing = False
        self._buttons[1].set_playing(False)
        self._collapse()
        fading_in = self._fade_anim_active and self._fade_target > 0.01
        if not self.isVisible() or dur <= 0.01 or (self.fade <= 0.01 and not fading_in):
            self._fade_anim_active = False
            self._fade_hide_when_done = False
            self.clear_lyrics()
            if want_hide:
                self.set_overlay_visible(False)
            else:
                self.fade = 0.0
                self.update()
            return
        self._fade_from = self.fade
        self._fade_target = 0.0
        self._fade_started = time.monotonic()
        self._fade_dur = max(0.18, dur * max(self.fade, 0.20)) if fading_in and self.fade < 0.99 else dur
        self._fade_hide_when_done = want_hide
        self._fade_anim_active = True
        self._tick()

    def suspend_auto_hide(self) -> None:
        self._hover_watch.stop()
        self.hover_hidden = False
        self.dodge = self.dodge_from = self.dodge_target = 0.0

    def set_overlay_visible(self, visible: bool, *, smooth: bool = False) -> None:
        """Show without stealing focus or hide cleanly (instant hide for screenshot/shutdown)."""
        smooth = smooth and not self._retro_mode
        visible = bool(visible)
        if visible:
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            if not self.isVisible():
                self._fade_hide_when_done = False
                self._fade_anim_active = smooth
                if smooth:
                    self.fade = self._fade_from = 0.0
                    self._fade_target = 1.0
                    self._fade_started = time.monotonic()
                    self._fade_dur = 0.65
                else:
                    self.fade = 1.0
                self.show()
                click_through = self.locked or self.hover_mode != "expand"
                self._apply_click_through(click_through)
            else:
                self._cancel_fade_out(smooth_restore=True)
            self._sync_hover_watch()
            self._tick()
        else:
            self._fade_anim_active = False
            self._fade_hide_when_done = False
            self.fade = 1.0
            self.suspend_auto_hide()
            self._anim_timer.stop()
            self._collapse()
            if self.isVisible():
                self.hide()

    def clear_lyrics(self) -> None:
        self._last_frame = None
        self._cur_text = ""
        self._cur_translation = ""
        self._cur_title = ""
        self._cur_artist = ""
        self._cur_duration_ms = 0
        self._cur_position_ms = 0
        self._cur_playing = False
        self._cur_track_key = ""
        self._cur_line_key = ()
        self._cover_pixmap = None
        self._cover_cache_key = ("none",)
        self.prev_cover = None
        self.cover_fade = 1.0
        self.trans_active = False
        self.prev_text = ""
        self.prev_translation = ""
        self.display_progress = 1.0
        self.target_progress = 1.0
        self.char_edges.clear()
        self._buttons[1].set_playing(False)
        self._measure(snap_height=False)
        self._place()
        self.update()

    def set_fade(self, opacity: float) -> None:
        opacity = _clamp01(opacity)
        if abs(self.fade - opacity) > 1e-4:
            self.fade = opacity
            self.update()

    # ------------------------------------------------------------------
    # Internal styling, cover decode & frame projection
    # ------------------------------------------------------------------

    def _accent_color(self) -> QColor:
        if self._palette is not None:
            for attr in ("lyric_highlight", "accent"):
                c = QColor(getattr(self._palette, attr, ""))
                if c.isValid():
                    return c
        return QColor("#E6A9CC")

    def _make_font(self, px: int | float, bold: bool = False) -> QFont:
        family = str(self._cfg.get("font_family") or "").strip() or _default_ui_font_family()
        font = QFont(family)
        font.setPixelSize(max(9, int(round(px))))
        font.setBold(bool(bold))
        if not bold:
            font.setWeight(QFont.Weight.Normal)
        _apply_font_quality(font)
        return font

    def _screen_area(self) -> QRect:
        screen = QApplication.screenAt(self.screen_point) if self.screen_point is not None else None
        if screen is None:
            screen = QApplication.primaryScreen()
        if screen is None:
            return QRect(0, 0, 1920, 1080)
        return screen.geometry()

    def _apply_click_through(self, value: bool) -> None:
        value = bool(value)
        if self._overlay_helper is not None:
            try:
                self._overlay_helper.set_click_through(self, value)
                return
            except Exception:
                pass
        was_visible = self.isVisible()
        if bool(self.windowFlags() & Qt.WindowType.WindowTransparentForInput) != value:
            self.setWindowFlag(Qt.WindowType.WindowTransparentForInput, value)
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            if was_visible:
                self.show()

    def _can_expand(self) -> bool:
        return self.hover_mode == "expand" and not self.locked

    def _sync_hover_watch(self) -> None:
        watch_expand = self._can_expand() and self.isVisible() and (
            self.hover or self.amount > 0.01 or self.target > 0.01
        )
        if watch_expand or (self.hover_mode == "auto_hide" and (self.isVisible() or self.hover_hidden)):
            if not self._hover_watch.isActive():
                self._hover_watch.start()
        else:
            self._hover_watch.stop()

    def _on_button_clicked(self, cmd: str) -> None:
        if cmd == "prev":
            self.prev_requested.emit()
        elif cmd == "playpause":
            self.play_pause_requested.emit()
        elif cmd == "next":
            self.next_requested.emit()
        elif cmd == "panel":
            self.open_panel_requested.emit()

    def _update_cover(self, frame: ActiveLyricFrame, now: float) -> None:
        old_pix = self._cover_pixmap
        old_key = self._cover_cache_key
        raw = frame.cover_bytes
        local_path = frame.track.cover_local_path
        new_pix: QPixmap | None = None
        new_key: tuple[Any, ...] = ("none",)

        if raw:
            cand_key: tuple[Any, ...] = ("bytes", len(raw), hash(raw))
            if cand_key == old_key:
                return
            pix = QPixmap()
            if pix.loadFromData(raw):
                new_pix = pix
                new_key = cand_key
        elif local_path:
            cand_key = ("path", local_path)
            if cand_key == old_key:
                return
            if Path(local_path).is_file():
                pix = QPixmap(local_path)
                if not pix.isNull():
                    new_pix = pix
                    new_key = cand_key

        if new_key == old_key:
            return
        self.prev_cover = old_pix if not self._retro_mode and old_pix is not None and not old_pix.isNull() else None
        self._cover_pixmap = new_pix
        self._cover_cache_key = new_key
        if not self._retro_mode and self.isVisible() and (self.prev_cover is not None or new_pix is not None):
            self.cover_fade = 0.0
            self.cover_fade_started = now
        else:
            self.cover_fade = 1.0

    def _project_texts(self, frame: ActiveLyricFrame) -> tuple[str, str]:
        """Resolve (main_text, sub_translation) honoring dynamic_island's bilingual mode."""
        mode: BilingualDisplayMode = self._cfg.get("bilingual_mode", frame.bilingual_mode)  # type: ignore[assignment]
        custom_h = int(self._cfg.get("height") or 0)
        allow_sub = not (0 < custom_h < 46)
        line = frame.current_line

        if line is not None:
            orig = compact_lyric_text(line.text or "")
            trans = compact_lyric_text(line.translation or "")
            if mode == "bilingual":
                main = orig or compact_lyric_text(frame.primary_text or "")
                sub = (
                    trans
                    or (compact_lyric_text(frame.secondary_text or "") if frame.bilingual_mode == "bilingual" else "")
                )
                if main:
                    return main, (sub if allow_sub else "")
            elif mode == "original":
                main = orig or compact_lyric_text(frame.primary_text or "")
                if main:
                    return main, ""
            else:
                # mode == "translation"
                main = (
                    trans
                    or (compact_lyric_text(frame.primary_text or "") if frame.bilingual_mode == "translation" else "")
                    or orig
                )
                if main:
                    return main, ""

        main = compact_lyric_text(frame.primary_text or "")
        sub = compact_lyric_text(frame.secondary_text or "") if (mode == "bilingual" and allow_sub) else ""
        if not main and frame.track.is_valid:
            main = compact_lyric_text(frame.track.title)
            sub = compact_lyric_text(frame.track.artist) if (mode == "bilingual" and allow_sub) else ""
        return main, sub

    def _apply_frame_content(self, frame: ActiveLyricFrame, *, force_reproject: bool) -> None:
        now = time.monotonic()
        old_text = self._cur_text
        old_trans = self._cur_translation
        old_track_key = self._cur_track_key
        old_key = self._cur_line_key
        old_playing = self._cur_playing
        old_cover = self._cover_cache_key
        old_meta = (self._cur_title, self._cur_artist, self._cur_duration_ms)

        self._update_cover(frame, now)
        new_text, new_trans = self._project_texts(frame)
        new_track_key = frame.track.identity_key if frame.track is not None else ""
        new_key = (
            new_track_key,
            frame.line_index,
            new_text,
            new_trans,
        )
        new_playing = bool(frame.is_playing)
        track_changed = bool(old_track_key) and new_track_key != old_track_key
        is_no_lrc_or_empty = (frame.current_line is None) or (not (frame.primary_text or "").strip())

        karaoke_on = not self._retro_mode and bool(self._cfg.get("karaoke_sweep", True))
        if karaoke_on and new_text and frame.current_line is not None and not is_no_lrc_or_empty:
            mode = self._cfg.get("bilingual_mode", frame.bilingual_mode)
            use_words = frame.words if mode != "translation" else ()
            target_prog, precise = compute_word_karaoke_progress(
                new_text,
                use_words,
                _resolve_lyric_position_ms(frame),
                frame.word_progress,
            )
        else:
            target_prog, precise = 1.0, False

        line_changed = (
            not force_reproject
            and bool(old_key)
            and (track_changed or new_key != old_key or new_text != old_text or new_trans != old_trans)
        )

        if track_changed or (self._retro_mode and line_changed) or (not new_text and not new_trans):
            # Hard-clear outgoing Song A text immediately on track switch (especially into NO-LRC /
            # instrumental / empty tracks) so previous song lyrics can NEVER linger in prev_text.
            self.trans_active = False
            self.trans_dur = 0.0
            self.prev_text = ""
            self.prev_translation = ""
            self.prev_char_edges = {}
            self.prev_out_alpha_scale = 1.0
            self.prev_out_x0 = 0.0
            self.prev_out_y0 = 0.0
            self.char_edges.clear()
            if track_changed:
                self._snap_next_measure = True
        elif line_changed and (old_text or old_trans):
            # Inherit currently fading-in pose on rapid back-to-back cuts within the same song
            if self.trans_active and self.trans_dur > 0.0:
                cur_t = _clamp01((now - self.trans_started) / self.trans_dur)
                cur_travel = min(16.0, max(32.0, float(self.compact_height)) * 0.34)
                cur_m = _sample_island_motion(self.island_motion, cur_t, cur_travel)
                self.prev_out_alpha_scale = max(0.15, cur_m["in_alpha"])
                self.prev_out_x0 = cur_m["in_x"]
                self.prev_out_y0 = cur_m["in_y"]
            else:
                self.prev_out_alpha_scale = 1.0
                self.prev_out_x0 = 0.0
                self.prev_out_y0 = 0.0

            self.prev_text = old_text
            self.prev_translation = old_trans
            frozen = 1.0 if self.target_progress >= 0.92 else max(self.display_progress, self.target_progress)
            self.prev_progress = _clamp01(frozen)
            self.prev_precise = self._cur_precise
            self.prev_font = QFont(self.primary)
            self.prev_sub_font = QFont(self.secondary)
            self.prev_char_edges = dict(self.char_edges)
            self.trans_active = self.isVisible()
            self.trans_dur = _island_motion_duration(self.island_motion)
            self.trans_started = now

        if track_changed or line_changed or not old_key or force_reproject:
            self.target_progress = target_prog
            self.display_progress = target_prog
            if track_changed or line_changed:
                self.age = 0.0
                self.timed = False
        else:
            back_delta = self.display_progress - target_prog
            if new_playing and 0.0 < back_delta < 0.04:
                self.target_progress = max(self.target_progress, self.display_progress)
            else:
                self.target_progress = target_prog
                if target_prog < self.display_progress:
                    self.display_progress = target_prog

        need_measure = track_changed or (new_text != old_text) or (new_trans != old_trans) or force_reproject
        self._cur_text = new_text
        self._cur_translation = new_trans
        self._cur_title = frame.track.title.strip()
        self._cur_artist = frame.track.artist.strip()
        self._cur_duration_ms = max(0, int(frame.track.duration_ms))
        self._cur_position_ms = max(0, int(frame.position_ms))
        self._cur_playing = new_playing
        self._cur_precise = precise
        self._cur_track_key = new_track_key
        self._cur_line_key = new_key

        if new_playing != old_playing:
            self._buttons[1].set_playing(new_playing)

        if need_measure:
            snap_h = (not self.isVisible()) or self._snap_next_measure
            self._snap_next_measure = False
            self._measure(snap_height=snap_h)
            self._place()
        else:
            self._snap_next_measure = False

        if self._retro_mode:
            self.display_progress = self.target_progress
            if (not need_measure and old_key == new_key and old_playing == new_playing
                    and old_cover == self._cover_cache_key
                    and old_meta == (self._cur_title, self._cur_artist, self._cur_duration_ms)):
                return
        if self.isVisible():
            self._tick()

    # ------------------------------------------------------------------
    # Geometry & measurement
    # ------------------------------------------------------------------

    def _auto_compact_height(self) -> int:
        if self._cur_translation:
            return max(52, self.font_px + self.sub_px + 24)
        return max(38, self.font_px + 22)

    def _compact_height_goal(self) -> float:
        custom = int(self._cfg.get("height") or 0)
        return float(custom) if custom > 0 else float(self._auto_compact_height())

    def _sync_wing_geometry(self, compact_h: float, dual_mix: float | None = None) -> None:
        h = max(32.0, float(compact_h))
        dm = self.dual_mix if dual_mix is None else _clamp01(dual_mix)
        cover_ratio = 0.64 + (0.54 - 0.64) * dm
        self.cover_size = max(18, min(58, round(h * cover_ratio)))
        self.wing_pad = max(10, round(self.cover_size * 0.44))
        self.inset = round(self.cover_size + self.wing_pad + 16) + (14 if self.notch else 0)

    def _sync_metrics_for_height(self, height_goal: float) -> None:
        h = max(32.0, float(height_goal))
        self._sync_wing_geometry(self.compact_height, self.dual_mix)
        avail = max(20.0, h - 10.0)
        if self._cur_translation:
            sub_ratio = 0.72 if h >= 72.0 else 0.70
            sub_target = max(10, round(self.font_px * sub_ratio))
            gap = max(4, round(self.font_px * (0.30 if h >= 72.0 else 0.24)))
            needed = self.font_px + sub_target + gap + 10.0
            scale = min(1.0, avail / max(1.0, needed))
            eff_main = max(11, round(self.font_px * scale))
            eff_sub = max(9, round(sub_target * scale))
        else:
            needed = self.font_px + 8.0
            scale = min(1.0, avail / max(1.0, needed))
            eff_main = max(11, round(self.font_px * scale))
            eff_sub = self.sub_px
        self.eff_font_px = eff_main
        self.eff_sub_px = eff_sub
        self.primary = self._make_font(eff_main, True)
        self.secondary = self._make_font(eff_sub, False)
        self.char_edges.clear()

    def _measure(self, snap_height: bool = False, snap_width: bool = False) -> None:
        self.notch = str(self._cfg.get("style") or "notch") == "notch"
        self.font_px = max(11, min(36, int(self._cfg.get("font_size", 15) or 15)))
        self.sub_px = max(10, round(self.font_px * 0.72))
        h_goal = self._compact_height_goal()
        d_goal = 1.0 if self._cur_translation else 0.0
        now = time.monotonic()

        if self._retro_mode or snap_height or not self.isVisible():
            self.compact_height = self.height_from = self.height_goal = h_goal
            self.dual_mix = self.dual_from = self.dual_goal = d_goal
        else:
            if h_goal != self.height_goal:
                self.height_from = self.compact_height
                self.height_goal = h_goal
                self.height_started = now
            if d_goal != self.dual_goal:
                self.dual_from = self.dual_mix
                self.dual_goal = d_goal
                self.dual_started = now

        self._sync_metrics_for_height(self.height_goal)
        area = self._screen_area()
        screen_limit = max(1, area.width() - 16) if self._retro_mode else max(360, area.width() - 80)
        main_w = QFontMetricsF(self.primary).horizontalAdvance(self._cur_text)
        sub_w = QFontMetricsF(self.secondary).horizontalAdvance(self._cur_translation)
        goal_cover = max(18, min(58, round(self.height_goal * (0.54 if self._cur_translation else 0.64))))
        goal_inset = round(goal_cover + max(10, round(goal_cover * 0.44)) + 16) + (14 if self.notch else 0)
        min_w = int(self._cfg.get("width", 540) or 540)
        goal = float(min(screen_limit, max(min_w, math.ceil(max(main_w, sub_w)) + goal_inset * 2)))
        if self._retro_mode or snap_width or not self.isVisible():
            self.compact_width = self.width_from = self.width_goal = goal
            self.width_started = now
        elif goal != self.width_goal:
            self.width_from = self.compact_width
            self.width_goal = goal
            self.width_started = now
            self.compact_width = self.width_from

    def _place_controls(self, visible: bool, y: int) -> None:
        btn_w, btn_h, gap = 34, 24, 6
        total = len(self._buttons) * btn_w + (len(self._buttons) - 1) * gap
        start_x = round((self.width() - total) * 0.5)
        for i, btn in enumerate(self._buttons):
            btn.setGeometry(start_x + i * (btn_w + gap), y, btn_w, btn_h)
            btn.set_opacity(self.fade)
            btn.setVisible(visible and not self.locked)

    def _place(self) -> None:
        area = self._screen_area()
        screen_limit = max(1, area.width() - 16) if self._retro_mode else max(360, area.width() - 80)
        limit = min(area.width(), screen_limit)
        base = min(float(limit), self.compact_width)
        wide = min(float(limit), max(460.0, base))
        width = round(base + (wide - base) * self.amount)
        compact_h = max(32.0, float(self.compact_height))
        expanded_h = max(136, round(compact_h) + 74)
        height = round(compact_h + (expanded_h - compact_h) * self.amount)
        if self._retro_mode:
            height = min(height, area.height())
        top_margin = int(self._cfg.get("top_margin", 10) or 0)
        x_offset = int(self._cfg.get("x_offset", 0) or 0)
        top = 0 if self.notch else top_margin
        point = QPoint(area.x() + (area.width() - width) // 2 + x_offset, area.y() + top)
        self._target_size = QSize(width, height)
        self.setFixedSize(width, height)
        self.resize(width, height)
        placed = _clamp_point(point, width, height, area)
        self._desired_screen_pos = QPoint(placed)
        self.move(placed)
        self.anchor_rect = QRect(placed, self._target_size)
        self._sync_anim_timer_interval(placed)
        if (
            self._overlay_helper is not None
            and bool(getattr(self._overlay_helper, "layer_shell_protocol_active", False))
            and hasattr(self._overlay_helper, "apply_wayland_margins")
        ):
            top_m = max(0, placed.y() - area.y())
            left_m = max(0, placed.x() - area.x())
            try:
                self._overlay_helper.apply_wayland_margins(self, top_m, 0, 0, left_m)
            except Exception:
                pass
        self._place_controls(self.amount >= 0.96, height - 34)

    def _sync_anim_timer_interval(self, point: QPoint | None = None) -> None:
        screen = QApplication.screenAt(point) if point is not None else self.screen()
        if screen is None:
            screen = QApplication.primaryScreen()
        hz = float(screen.refreshRate() or 0.0) if screen is not None else 0.0
        target_ms = resolve_render_interval_ms(
            self._max_render_fps, screen_hz=hz, retro_mode=self._retro_mode, low_perf_opt=self._low_perf_opt,
        )
        if self._anim_timer.interval() != target_ms:
            self._anim_timer.setInterval(target_ms)

    # ------------------------------------------------------------------
    # Hover expand & auto-hide dodge
    # ------------------------------------------------------------------

    def enterEvent(self, event: Any) -> None:
        if self._can_expand():
            self.hover = True
            self._expand_delay.start(160)
            self._sync_hover_watch()
        super().enterEvent(event)

    def leaveEvent(self, event: Any) -> None:
        self.hover = self._can_expand() and self._cursor_inside()
        if self._can_expand() and not self.hover:
            self._expand_delay.start(240)
        self._sync_hover_watch()
        super().leaveEvent(event)

    def _cursor_inside(self) -> bool:
        return self.isVisible() and self.rect().contains(self.mapFromGlobal(QCursor.pos()))

    def _expand(self) -> None:
        if not self.hover and self._can_expand() and self._cursor_inside():
            self.hover = True
        self.origin = self.amount
        self.target = float(self.hover and self._can_expand())
        self._sync_hover_watch()
        self.started = time.monotonic()
        self._tick()

    def _collapse(self) -> None:
        self._expand_delay.stop()
        self.amount = self.origin = self.target = 0.0
        self.hover = False
        self._place_controls(False, 0)

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        self._sync_hover_watch()
        self._tick()

    def hideEvent(self, event: Any) -> None:
        super().hideEvent(event)
        self._anim_timer.stop()
        self._collapse()
        self.trans_active = False
        self.prev_text = ""
        self.prev_translation = ""
        self.prev_cover = None
        self.cover_fade = 1.0
        if not self._hover_hiding:
            self.suspend_auto_hide()
        self._place()

    def _poll_hover(self) -> None:
        if self._can_expand():
            if self.isVisible() and not self.frameGeometry().adjusted(-4, -4, 4, 4).contains(QCursor.pos()):
                if self.hover or (self.target > 0.01 and not self._expand_delay.isActive()):
                    self.hover = False
                    self._expand_delay.start(240)
            self._sync_hover_watch()
            return
        if self.hover_mode != "auto_hide":
            self.suspend_auto_hide()
            return
        if not self.isVisible() and not self.hover_hidden:
            self._hover_watch.stop()
            return
        rect = self.anchor_rect
        if not rect.isValid():
            return
        pos = QCursor.pos()
        if self.hover_hidden or self.dodge_target >= 1.0:
            inside = rect.adjusted(-8, -8, 8, 8).contains(pos)
        else:
            inside = rect.contains(pos)

        if inside:
            if not self.hover_hidden and self.dodge_target < 1.0:
                self.dodge_from = self.dodge
                self.dodge_target = 1.0
                self.dodge_started = time.monotonic()
                self._tick()
        else:
            if self.hover_hidden:
                if callable(self.can_restore) and not self.can_restore():
                    self.suspend_auto_hide()
                    return
                self.hover_hidden = False
                self.dodge_from = 1.0
                self.dodge = 1.0
                self.dodge_target = 0.0
                self.dodge_started = time.monotonic()
                if callable(self.on_restore):
                    self.on_restore()
                else:
                    self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
                    self.show()
                self._tick()
            elif self.dodge_target > 0.0:
                self.dodge_from = self.dodge
                self.dodge_target = 0.0
                self.dodge_started = time.monotonic()
                self._tick()

    # ------------------------------------------------------------------
    # Animation tick
    # ------------------------------------------------------------------

    def _schedule(self, animate: bool) -> None:
        if animate and self.isVisible():
            if not self._anim_timer.isActive():
                self._anim_timer.start()
        else:
            self._anim_timer.stop()
        self.update()

    def _tick(self) -> None:
        now = time.monotonic()
        dt = min(0.1, max(0.0, now - self.last_frame_ts))
        self.last_frame_ts = now

        if self._fade_anim_active:
            t_fade = 1.0 if self._retro_mode else _clamp01((now - self._fade_started) / max(0.01, self._fade_dur))
            eased_fade = _ease_in_out_sine(t_fade)
            self.fade = self._fade_from + (self._fade_target - self._fade_from) * eased_fade
            if t_fade >= 1.0:
                self.fade = self._fade_target
                self._fade_anim_active = False
                if self._fade_target <= 0.001 and self._fade_hide_when_done:
                    self._fade_hide_when_done = False
                    self.clear_lyrics()
                    self.set_overlay_visible(False)
                    return

        playing = self._cur_playing

        if self.target_progress < 1.0:
            self.timed = True
        if playing:
            self.age += dt
        if self._retro_mode:
            self.wave = float(playing)
            self.display_progress = self.target_progress
            self.cover_fade = 1.0
            self.prev_cover = None
            self.trans_active = False
            self.trans_dur = 0.0
            self.prev_text = self.prev_translation = ""
        else:
            self.wave += (float(playing) - self.wave) * (1.0 - math.exp(-14.0 * dt))

        if abs(self.display_progress - self.target_progress) > 0.002:
            self.display_progress += (self.target_progress - self.display_progress) * (
                1.0 - math.exp(-20.0 * dt)
            )
            if abs(self.display_progress - self.target_progress) <= 0.002:
                self.display_progress = self.target_progress
        else:
            self.display_progress = self.target_progress

        if self.trans_active and self.trans_dur > 0.0:
            if (now - self.trans_started) >= self.trans_dur:
                self.trans_active = False
                self.prev_text = ""
                self.prev_translation = ""

        if self.cover_fade < 1.0:
            self.cover_fade = _clamp01((now - self.cover_fade_started) / self.COVER_FADE_SEC)
            if self.cover_fade >= 1.0:
                self.prev_cover = None

        if self.dodge != self.dodge_target:
            t = 1.0 if self._retro_mode else min(1.0, max(0.0, now - self.dodge_started) / self.DODGE_SEC)
            eased = _ease_in_out_sine(t)
            self.dodge = (
                self.dodge_target
                if t >= 1.0
                else self.dodge_from + (self.dodge_target - self.dodge_from) * eased
            )
            if self.dodge >= 1.0 and self.dodge_target >= 1.0 and self.isVisible():
                self._anim_timer.stop()
                self.hover_hidden = True
                self._hover_hiding = True
                try:
                    self.hide()
                finally:
                    self._hover_hiding = False
                return

        if (
            self.amount != self.target
            or self.compact_width != self.width_goal
            or self.compact_height != self.height_goal
            or self.dual_mix != self.dual_goal
        ):
            for name, start, origin, target in (
                ("amount", self.started, self.origin, self.target),
                ("compact_width", self.width_started, self.width_from, self.width_goal),
                ("compact_height", self.height_started, self.height_from, self.height_goal),
                ("dual_mix", self.dual_started, self.dual_from, self.dual_goal),
            ):
                if self._retro_mode:
                    setattr(self, name, target)
                    continue
                u = max(0.0, now - start) * 22.0
                value = target if u >= 8.0 else target + (origin - target) * (1.0 + u) * math.exp(-u)
                setattr(self, name, value)
            self._sync_wing_geometry(self.compact_height, self.dual_mix)
            self._place()

        self._schedule(
            self._fade_anim_active
            or self.trans_active
            or self.cover_fade < 1.0
            or self.amount != self.target
            or self.compact_width != self.width_goal
            or self.compact_height != self.height_goal
            or self.dual_mix != self.dual_goal
            or self.dodge != self.dodge_target
            or abs(self.display_progress - self.target_progress) > 0.002
            or (not self._retro_mode and (playing or self.wave > 0.005))
        )

    # ------------------------------------------------------------------
    # Painting
    # ------------------------------------------------------------------

    def paintEvent(self, event: Any) -> None:
        if self._gl_canvas is not None:
            return
        painter = QPainter(self)
        try:
            self._paint_surface(painter, self.rect())
        finally:
            painter.end()

    def _paint_surface(self, painter: QPainter, rect: QRect) -> None:
        painter.setRenderHints(
            QPainter.RenderHint.Antialiasing
            | QPainter.RenderHint.TextAntialiasing
            | QPainter.RenderHint.SmoothPixmapTransform
        )
        painter.setOpacity(self.fade)
        self._paint(painter)

    def _outline(self) -> QPainterPath:
        size = self.size().boundedTo(self._target_size)
        w, h = float(size.width()), float(size.height())
        path = QPainterPath()
        if not self.notch:
            radius = min(h * 0.5, 44.0)
            path.addRoundedRect(QRectF(0.0, 0.0, w, h), radius, radius)
            return path
        ear = min(16.0, max(8.0, h * 0.36))
        max_r = min(44.0, max(16.0, h * 0.36))
        r = min(max_r, max(10.0, h - ear), max(10.0, (w - 2.0 * ear) * 0.5))
        path.moveTo(0.0, 0.0)
        path.lineTo(w, 0.0)
        path.arcTo(QRectF(w - ear, 0.0, 2.0 * ear, 2.0 * ear), 90.0, 90.0)
        path.lineTo(w - ear, h - r)
        path.arcTo(QRectF(w - ear - 2.0 * r, h - 2.0 * r, 2.0 * r, 2.0 * r), 0.0, -90.0)
        path.lineTo(ear + r, h)
        path.arcTo(QRectF(ear, h - 2.0 * r, 2.0 * r, 2.0 * r), -90.0, -90.0)
        path.lineTo(ear, ear)
        path.arcTo(QRectF(-ear, 0.0, 2.0 * ear, 2.0 * ear), 0.0, 90.0)
        path.closeSubpath()
        return path

    def _waveform(self, p: QPainter, x: float, y: float, accent: QColor, scale: float = 1.0) -> None:
        p.save()
        p.translate(x, y)
        if scale != 1.0:
            p.scale(scale, scale)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(accent)
        if self._retro_mode:
            for i, height in enumerate((6, 13, 19, 10, 15)):
                p.drawRect(QRectF((i - 2) * 6 - 1.5, -height * 0.5, 3, height))
            p.restore()
            return
        now = time.monotonic()
        slim = scale < 0.78
        bar_step = 7.8 if slim else 7.0
        bar_w = 3.4 if slim else 4.0
        for i in range(5):
            amp = (3.6 if slim else 4.0) + self.wave * (
                (12.5 if slim else 15.0)
                + (7.5 if slim else 10.0) * math.sin(now * (6.0 + i * 0.7) + i * 1.8)
            )
            p.drawRoundedRect(
                QRectF((i - 2) * bar_step - bar_w * 0.5, -amp * 0.5, bar_w, amp),
                bar_w * 0.5,
                bar_w * 0.5,
            )
        note = QPainterPath()
        note.moveTo(-2.0, 6.0)
        note.lineTo(-2.0, -9.0)
        note.lineTo(8.0, -12.0)
        note.lineTo(8.0, -7.0)
        note.lineTo(1.0, -5.0)
        note.lineTo(1.0, 6.0)
        note.closeSubpath()
        note.setFillRule(Qt.FillRule.WindingFill)
        note.addEllipse(QRectF(-9.0, 3.0, 10.0, 8.0))
        p.strokePath(
            note,
            QPen(
                QColor("#000000"),
                3.2 if slim else 1.8,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin,
            ),
        )
        p.fillPath(note, QColor("#FFFFFF"))
        p.restore()

    def _default_cover_pixmap(self) -> QPixmap | None:
        """Lazily load and cache the bundled original Octagram artwork (app_logo_256.png)."""
        if self._default_cover_loaded:
            return self._default_cover_pix
        self._default_cover_loaded = True
        candidates: list[Path] = []
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            base = Path(meipass)
            candidates.append(base / "wuxian_lyric" / "assets" / "app_logo_256.png")
            candidates.append(base / "assets" / "app_logo_256.png")
        candidates.append(Path(__file__).resolve().parent.parent / "assets" / "app_logo_256.png")
        for path in candidates:
            try:
                if path.is_file():
                    pix = QPixmap(str(path))
                    if not pix.isNull():
                        self._default_cover_pix = pix
                        return pix
            except Exception:
                continue
        self._default_cover_pix = None
        return None

    def _draw_cover_pix(
        self,
        p: QPainter,
        box: QRectF,
        shape: QPainterPath,
        pix: QPixmap | None,
        accent: QColor,
        opacity: float = 1.0,
    ) -> None:
        if opacity <= 0.005:
            return
        size = box.width()
        p.save()
        p.setOpacity(p.opacity() * opacity)
        has_song_cover = isinstance(pix, QPixmap) and not pix.isNull()
        effective_pix = pix if has_song_cover else self._default_cover_pixmap()
        if isinstance(effective_pix, QPixmap) and not effective_pix.isNull():
            side = min(effective_pix.width(), effective_pix.height())
            p.setClipPath(shape)
            p.drawPixmap(
                box,
                effective_pix,
                QRectF((effective_pix.width() - side) * 0.5, (effective_pix.height() - side) * 0.5, side, side),
            )
            if not has_song_cover:
                p.setClipping(False)
                p.setPen(QPen(QColor(255, 255, 255, 34), 0.9))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawPath(shape)
        else:
            p.setPen(QColor(255, 255, 255, 45))
            p.setBrush(QColor("#211f28"))
            p.drawEllipse(box)
            p.setBrush(Qt.BrushStyle.NoBrush)
            for r in (0.34, 0.42):
                p.drawEllipse(box.center(), size * r, size * r)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(accent)
            p.drawEllipse(box.center(), size * 0.19, size * 0.19)
            p.setBrush(QColor("#000000"))
            p.drawEllipse(box.center(), 1.6, 1.6)
        p.restore()

    def _cover(self, p: QPainter, box: QRectF, accent: QColor, radius: float = 7.0) -> None:
        shape = QPainterPath()
        shape.addRoundedRect(box, radius, radius)
        cur = self._cover_pixmap
        if self.cover_fade < 1.0 and (self.prev_cover is not None or cur is not None):
            eased = _ease_in_out_sine(self.cover_fade)
            if self.prev_cover is not None:
                self._draw_cover_pix(p, box, shape, self.prev_cover, accent, 1.0 - eased)
            self._draw_cover_pix(p, box, shape, cur, accent, eased)
        else:
            self._draw_cover_pix(p, box, shape, cur, accent, 1.0)

    def _draw_text(
        self,
        p: QPainter,
        value: str,
        font: QFont,
        cy: float,
        color: QColor,
        *,
        lyric: bool = False,
        progress: float | None = None,
        precise: bool | None = None,
        alpha: float = 1.0,
        offset_x: float = 0.0,
        offset_y: float = 0.0,
        scale: float = 1.0,
        halo: float = 0.0,
        char_edges: dict[int, float] | None = None,
        clip_top: float = 0.0,
        clip_bottom: float | None = None,
        accent: QColor | None = None,
    ) -> tuple[bool, bool, bool] | None:
        room = self.width() - 2 * self.inset
        if not value or room <= 0 or alpha <= 0.005:
            return None
        fm = QFontMetricsF(font)
        advance = fm.horizontalAdvance(value)
        prog = self.display_progress if progress is None else _clamp01(progress)
        is_precise = self._cur_precise if precise is None else bool(precise)
        edges = self.char_edges if char_edges is None else char_edges
        boundary = advance * prog
        if lyric and is_precise and 0.0 < prog < 1.0:
            cursor = prog * len(value)
            i = int(cursor)
            for j in (i, i + 1):
                if j not in edges:
                    edges[j] = fm.horizontalAdvance(value[:j])
            boundary = edges[i] + (cursor - i) * (edges[i + 1] - edges[i])

        overflow = max(0.0, advance - room)
        shift = 0.0
        if self._retro_mode and overflow > 0.0:
            # A static line must fit without a time-driven marquee.
            x = float(self.inset)
        elif overflow > 0.0:
            if prog < 1.0 or self.timed:
                shift = min(overflow, max(0.0, boundary - room * 0.5))
            else:
                phase = max(0.0, self.age - 0.6) * 36.0 / max(50.0, overflow)
                shift = overflow * (0.5 - 0.5 * math.cos(phase * math.pi * 0.5))
            x = self.inset - shift
        else:
            x = (self.width() - advance) * 0.5

        c_bottom = float(self.height()) if clip_bottom is None else clip_bottom
        clip_rect = QRectF(float(self.inset), clip_top, float(room), max(1.0, c_bottom - clip_top))
        p.save()
        p.setClipRect(clip_rect)
        base_op = p.opacity()
        p.setOpacity(base_op * _clamp01(alpha))
        moving = (
            abs(offset_x) > 0.01
            or abs(offset_y) > 0.01
            or abs(scale - 1.0) > 0.001
            or overflow > 0.0
        )
        if self._retro_mode and overflow > 0.0:
            p.translate(x, 0.0)
            p.scale(room / advance, 1.0)
            draw_x = 0.0
            baseline_y = float(round(cy + (fm.ascent() - fm.descent()) * 0.5))
            overflow = 0.0
        elif moving:
            p.translate(self.width() * 0.5 + offset_x, cy + offset_y)
            if scale != 1.0:
                p.scale(scale, scale)
            p.translate(-self.width() * 0.5, -cy)
            draw_x = x
            baseline_y = cy + (fm.ascent() - fm.descent()) * 0.5
        else:
            draw_x = float(round(x))
            baseline_y = float(round(cy + (fm.ascent() - fm.descent()) * 0.5))

        p.setFont(font)
        if not self._retro_mode and halo > 0.005 and alpha > 0.05:
            p.save()
            p.setOpacity(base_op * _clamp01(halo * alpha * 0.65))
            p.setPen(QColor(210, 214, 224, 140))
            for dx, dy in ((-0.7, 0.0), (0.7, 0.0)):
                p.drawText(QPointF(draw_x + dx, baseline_y + dy), value)
            p.restore()

        if not self._retro_mode and lyric and bool(self._cfg.get("karaoke_sweep", True)) and prog < 1.0:
            # Keep the sweep in local logical coordinates. GL2 gradient text pens
            # can place the edge in device pixels instead on fractional-DPI screens.
            origin = QPointF(draw_x, baseline_y)
            p.setPen(QColor("#6E6E78"))
            p.drawText(origin, value)
            text_top = baseline_y - fm.ascent() - 4.0
            text_h = fm.ascent() + fm.descent() + 8.0
            if boundary > 0.0:
                white = QColor("#FFFFFF")
                shimmer_tint = _blend_color(white, accent, 0.28) if accent is not None else QColor("#F5F6FF")
                p.setClipRect(
                    QRectF(draw_x - 2.0, text_top, min(advance + 4.0, boundary + 8.0), text_h),
                    Qt.ClipOperation.IntersectClip,
                )
                p.setPen(shimmer_tint)
                p.drawText(origin, value)
                if boundary > 4.0:
                    p.setClipRect(
                        QRectF(draw_x - 2.0, text_top, boundary - 2.0, text_h),
                        Qt.ClipOperation.IntersectClip,
                    )
                    p.setPen(white)
                    p.drawText(origin, value)
        else:
            p.setPen(color)
            p.drawText(QPointF(draw_x, baseline_y), value)
        p.restore()

        sliding = abs(offset_x) > 0.5
        return (
            (overflow > 0.0 or sliding),
            (shift > 0.5 or offset_x < -0.5),
            ((overflow - shift) > 0.5 or offset_x > 0.5),
        )

    def _paint(self, p: QPainter) -> None:
        size = self.size().boundedTo(self._target_size)
        w, h = size.width(), size.height()
        if self.dodge > 0.0:
            p.translate(0.0, -h * self.dodge)
            p.setOpacity(self.fade * max(0.0, 1.0 - self.dodge))

        accent = self._accent_color()
        outline = self._outline()
        p.fillPath(outline, QColor("#000000"))
        # Subtle hairline rim on floating pill capsule for crisp contrast on dark wallpapers
        if not self.notch:
            p.save()
            p.setPen(QPen(QColor(255, 255, 255, 26), 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            radius = min(h * 0.5, 44.0)
            p.drawRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), radius, radius)
            p.restore()

        t = self.amount
        expanded_cy = (h - 30.0) * 0.5
        cy = h * 0.5 + t * (expanded_cy - h * 0.5)
        cover_size = self.cover_size
        half = cover_size * 0.5
        wing_x = self.inset - (half + self.wing_pad)
        wave_scale = max(0.58, min(1.45, cover_size / 36.0))
        self._waveform(p, wing_x, cy, accent, wave_scale)

        if bool(self._cfg.get("show_cover", True)):
            cover_r = max(4.5, min(10.0, round(cover_size * 0.22, 1)))
            self._cover(p, QRectF(w - wing_x - half, cy - half, cover_size, cover_size), accent, cover_r)

        compact_h = max(32.0, float(self.compact_height))
        travel = min(16.0, compact_h * 0.34)
        if self.trans_active and self.trans_dur > 0.0:
            trans_t = _clamp01((time.monotonic() - self.trans_started) / self.trans_dur)
        else:
            trans_t = 1.0
        motion = _sample_island_motion(self.island_motion, trans_t, travel)
        clip_top = max(2.0, (h - compact_h) * 0.5 - 2.0) if t > 0.01 else 2.0
        clip_bottom = min(h - 2.0, (h - 54.0) if t > 0.5 else (h - 2.0))

        def line_centers(has_sub: bool, main_px: int, sub_px: int) -> tuple[float, float]:
            if has_sub:
                gap = max(4, min(12, round(main_px * (0.30 if compact_h >= 72.0 else 0.24))))
                return cy - (sub_px + gap) * 0.5, cy + (main_px + gap) * 0.5
            return cy, cy

        def ink_split(main_font: QFont, sub_font: QFont, m_cy: float, s_cy: float) -> float:
            fm_m = QFontMetricsF(main_font)
            fm_s = QFontMetricsF(sub_font)
            main_ink_bot = m_cy + (fm_m.ascent() - fm_m.descent()) * 0.5 + fm_m.descent()
            sub_ink_top = s_cy + (fm_s.ascent() - fm_s.descent()) * 0.5 - fm_s.ascent()
            return (main_ink_bot + sub_ink_top) * 0.5

        dual_out = bool(self.prev_translation)
        dual_in = bool(self._cur_translation)
        m_cy, s_cy = line_centers(dual_in, self.eff_font_px, self.eff_sub_px)
        in_split = ink_split(self.primary, self.secondary, m_cy, s_cy) if dual_in else clip_bottom
        fade_left = False
        fade_right = False

        # Outgoing lyric & translation
        if motion["out_alpha"] > 0.005 and (self.prev_text or self.prev_translation):
            pf = self.prev_font or self.primary
            psf = self.prev_sub_font or self.secondary
            om_cy, os_cy = line_centers(dual_out, pf.pixelSize(), psf.pixelSize())
            out_split = ink_split(pf, psf, om_cy, os_cy) if dual_out else clip_bottom
            out_main_clip_bot = out_split if dual_out else clip_bottom
            out_sub_clip_top = out_split if dual_out else clip_top
            out_a = motion["out_alpha"] * self.prev_out_alpha_scale
            out_x = motion["out_x"] + self.prev_out_x0 * motion["out_alpha"]
            out_y = motion["out_y"] + self.prev_out_y0 * motion["out_alpha"]
            if self.prev_text:
                res = self._draw_text(
                    p,
                    self.prev_text,
                    pf,
                    om_cy,
                    QColor("#FFFFFF"),
                    lyric=True,
                    progress=self.prev_progress,
                    precise=self.prev_precise,
                    alpha=out_a,
                    offset_x=out_x,
                    offset_y=out_y,
                    scale=motion["out_scale"],
                    halo=motion["out_blur_halo"],
                    char_edges=self.prev_char_edges,
                    clip_top=clip_top,
                    clip_bottom=out_main_clip_bot,
                    accent=accent,
                )
                if res and res[0]:
                    fade_left = fade_left or res[1]
                    fade_right = fade_right or res[2]
            if self.prev_translation:
                res = self._draw_text(
                    p,
                    self.prev_translation,
                    psf,
                    os_cy,
                    QColor("#A8A8B2"),
                    lyric=False,
                    alpha=out_a * out_a,
                    offset_x=out_x * 0.85,
                    offset_y=out_y * 0.65,
                    scale=motion["out_scale"],
                    clip_top=out_sub_clip_top,
                    clip_bottom=clip_bottom,
                )
                if res and res[0]:
                    fade_left = fade_left or res[1]
                    fade_right = fade_right or res[2]

        # Incoming lyric & translation
        in_main_clip_bot = (in_split + 2.0) if (dual_in and trans_t < 1.0) else clip_bottom
        in_sub_clip_top = (in_split - 1.0) if (dual_in and trans_t < 1.0) else clip_top
        res = self._draw_text(
            p,
            self._cur_text,
            self.primary,
            m_cy,
            QColor("#FFFFFF"),
            lyric=True,
            alpha=motion["in_alpha"],
            offset_x=motion["in_x"],
            offset_y=motion["in_y"],
            scale=motion["in_scale"],
            clip_top=clip_top,
            clip_bottom=in_main_clip_bot,
            accent=accent,
        )
        if res and res[0]:
            fade_left = fade_left or res[1]
            fade_right = fade_right or res[2]
        if self._cur_translation:
            res = self._draw_text(
                p,
                self._cur_translation,
                self.secondary,
                s_cy,
                QColor("#A8A8B2"),
                lyric=False,
                alpha=motion["in_sub_alpha"],
                offset_x=motion["in_sub_x"],
                offset_y=motion["in_sub_y"],
                scale=motion["in_sub_scale"],
                clip_top=in_sub_clip_top,
                clip_bottom=clip_bottom,
            )
            if res and res[0]:
                fade_left = fade_left or res[1]
                fade_right = fade_right or res[2]

        # Vertical feather masks during fluid/spring transitions
        room = w - 2 * self.inset
        env = math.sin(math.pi * trans_t) if trans_t < 1.0 else 0.0
        if env > 0.01 and room > 0 and self.island_motion in ("fluid", "spring"):
            v_fade = min(8.0, compact_h * 0.14)
            p.save()
            p.setClipRect(QRectF(float(self.inset), clip_top, float(room), max(1.0, clip_bottom - clip_top)))
            tg = QLinearGradient(0.0, clip_top, 0.0, clip_top + v_fade)
            tg.setColorAt(0.0, QColor(0, 0, 0, round(255 * env)))
            tg.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.fillRect(QRectF(float(self.inset), clip_top, float(room), v_fade), tg)
            bg = QLinearGradient(0.0, clip_bottom - v_fade, 0.0, clip_bottom)
            bg.setColorAt(0.0, QColor(0, 0, 0, 0))
            bg.setColorAt(1.0, QColor(0, 0, 0, round(255 * env)))
            p.fillRect(QRectF(float(self.inset), clip_bottom - v_fade, float(room), v_fade), bg)
            if dual_out or dual_in:
                mid_fade = 4.0
                sg = QLinearGradient(0.0, in_split, 0.0, in_split + mid_fade)
                sg.setColorAt(0.0, QColor(0, 0, 0, round(180 * env)))
                sg.setColorAt(1.0, QColor(0, 0, 0, 0))
                p.fillRect(QRectF(float(self.inset), in_split, float(room), mid_fade), sg)
            p.restore()

        # Horizontal feather masks when long lyrics pan or slide
        if (fade_left or fade_right) and room > 0:
            mask_w = min(14.0, room * 0.22)
            band_h = max(1.0, clip_bottom - clip_top)
            p.save()
            p.setClipRect(QRectF(float(self.inset), clip_top, float(room), band_h))
            if fade_left:
                lg = QLinearGradient(float(self.inset), 0.0, float(self.inset) + mask_w, 0.0)
                lg.setColorAt(0.0, QColor(0, 0, 0, 255))
                lg.setColorAt(1.0, QColor(0, 0, 0, 0))
                p.fillRect(QRectF(float(self.inset), clip_top, mask_w, band_h), lg)
            if fade_right:
                rx = float(self.inset + room) - mask_w
                rg = QLinearGradient(rx, 0.0, rx + mask_w, 0.0)
                rg.setColorAt(0.0, QColor(0, 0, 0, 0))
                rg.setColorAt(1.0, QColor(0, 0, 0, 255))
                p.fillRect(QRectF(rx, clip_top, mask_w, band_h), rg)
            p.restore()

        # Expanded hover music card: track metadata + progress bar
        if t > 0.84:
            p.setOpacity(self.fade * max(0.0, 1.0 - self.dodge) * (t - 0.84) / 0.16)
            meta = " · ".join(filter(None, (self._cur_title, self._cur_artist)))
            if meta:
                meta_font = self._make_font(12, False)
                elided = QFontMetricsF(meta_font).elidedText(
                    meta,
                    Qt.TextElideMode.ElideRight,
                    float(max(1, w - 2 * self.inset)),
                )
                self._draw_text(p, elided, meta_font, 16.0, accent, progress=1.0, alpha=1.0)
            ratio = (
                min(1.0, self._cur_position_ms / float(self._cur_duration_ms))
                if self._cur_duration_ms > 0
                else 0.0
            )
            margin = 40.0 if self.notch else 38.0
            bar_w = max(10.0, w - margin * 2.0)
            p.fillRect(QRectF(margin, h - 49.0, bar_w, 3.0), QColor(255, 255, 255, 44))
            p.fillRect(QRectF(margin, h - 49.0, bar_w * ratio, 3.0), accent)
