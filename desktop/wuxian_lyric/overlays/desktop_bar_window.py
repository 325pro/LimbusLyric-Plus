"""Classic Desktop Lyric Bar overlay window for WuxianLyric v3.0.0 (PySide6).

Ported faithfully from the battle-tested visual craftsmanship of
`pc-extension/limbus_overlay_modes.py` to clean cross-platform Qt6:
- 3 backplates: ``glass`` (frosted dark glass), ``glow`` (soft ambient aura),
  ``transparent`` (pure crisp stroked text).
- 6 silky transition motions: ``glide``, ``typewriter``, ``bounce``, ``slide``,
  ``fade``, ``random`` with integer-pixel alignment and anti-flicker composition.
- Balanced multi-line wrapping (never truncates with ellipsis), two-line mode,
  word-by-word karaoke sweep, independent bilingual display.
- Centered width resizing, custom or auto height, persistent ``(x, y)`` dragging.
- Lock / unlock with strict double-tap unlock gesture isolation so unlocking
  NEVER starts an accidental drag or overwrites the remembered bar position.
- Crisp vector mini playback controls on hover when unlocked.
"""

from __future__ import annotations

import math
import random
import sys
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetricsF,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QApplication, QToolButton, QWidget

from ..gpu_accel import GpuOverlayWindow, resolve_render_interval_ms
from ..lyric_text import compact_lyric_text
from ..models import ActiveLyricFrame, BilingualDisplayMode, LyricWord, ThemePalette
from ..platform.base import OverlayWindowHelper

BAR_BACKDROPS: tuple[str, ...] = ("glass", "glow", "transparent")
BAR_MOTIONS: tuple[str, ...] = ("glide", "typewriter", "bounce", "slide", "fade", "random")

_WRAP_BREAK_PUNCT = set(",.!?;:—–-、，。！？；：·…")
_DRAG_THRESHOLD_PX = 4
_DOUBLE_TAP_WINDOW_SEC = 0.42
_DOUBLE_TAP_MAX_DIST_PX = 16
_UNLOCK_DRAG_GUARD_SEC = 0.38
_UNLOCK_TOAST_DURATION_SEC = 1.15


def _resolve_lyric_position_ms(frame: ActiveLyricFrame) -> int:
    """Return offset-adjusted lyric position for word karaoke sweep with backward-compatible fallback."""
    lyric_pos = getattr(frame, "lyric_position_ms", None)
    if lyric_pos is not None and (lyric_pos != 0 or frame.position_ms == 0):
        return int(lyric_pos)
    return int(frame.position_ms)


def _clamp01(value: float) -> float:
    return 0.0 if value <= 0.0 else (1.0 if value >= 1.0 else float(value))


def _ease_out_quart(t: float) -> float:
    x = _clamp01(t)
    return 1.0 - (1.0 - x) ** 4


def _ease_out_cubic(t: float) -> float:
    x = _clamp01(t)
    return 1.0 - (1.0 - x) ** 3


def _ease_in_out_sine(t: float) -> float:
    x = _clamp01(t)
    return 0.5 * (1.0 - math.cos(x * math.pi))


def _ease_out_back(t: float, overshoot: float = 1.15) -> float:
    x = _clamp01(t) - 1.0
    return 1.0 + (overshoot + 1.0) * (x ** 3) + overshoot * (x ** 2)


def _blend_color(c1: QColor, c2: QColor, frac: float) -> QColor:
    f = _clamp01(frac)
    return QColor(
        round(c1.red() + (c2.red() - c1.red()) * f),
        round(c1.green() + (c2.green() - c1.green()) * f),
        round(c1.blue() + (c2.blue() - c1.blue()) * f),
        round(c1.alpha() + (c2.alpha() - c1.alpha()) * f),
    )


def _lighten_color(color: QColor, amount: float = 0.22) -> QColor:
    return _blend_color(color, QColor(255, 255, 255, color.alpha()), amount)


def _default_ui_font_family() -> str:
    if sys.platform == "win32":
        return "Microsoft YaHei UI"
    app = QApplication.instance()
    if app is not None:
        fam = app.font().family()
        if fam:
            return fam
    return "Noto Sans CJK SC"


def _apply_font_quality(font: QFont) -> None:
    try:
        font.setStyleStrategy(
            QFont.StyleStrategy.PreferAntialias | QFont.StyleStrategy.PreferQuality
        )
    except Exception:
        font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)


def _screen_available_bounds(point: QPoint | None = None) -> QRect:
    screen = QApplication.screenAt(point) if point is not None else None
    if screen is None:
        screen = QApplication.primaryScreen()
    if screen is None:
        return QRect(0, 0, 1920, 1080)
    return screen.availableGeometry()


def _clamp_point(point: QPoint, width: int, height: int, bounds: QRect) -> QPoint:
    max_x = bounds.right() + 1 - width
    max_y = bounds.bottom() + 1 - height
    cx = max(bounds.left(), min(point.x(), max(bounds.left(), max_x)))
    cy = max(bounds.top(), min(point.y(), max(bounds.top(), max_y)))
    return QPoint(cx, cy)


def _event_global_point(event: Any) -> QPoint:
    if hasattr(event, "globalPosition"):
        return event.globalPosition().toPoint()
    return event.globalPos()


def _event_local_point(event: Any) -> QPoint:
    if hasattr(event, "position"):
        return event.position().toPoint()
    return event.pos()


def compute_centered_bar_x(
    old_x: int,
    old_width: int,
    new_width: int,
    old_y: int | None = None,
) -> int:
    """Compute new left coordinate keeping the bar's horizontal center anchored."""
    anchor_pt = QPoint(old_x, old_y) if old_y is not None else None
    area = _screen_available_bounds(anchor_pt)
    eff_old_w = min(area.width(), max(1, int(old_width)))
    eff_new_w = min(area.width(), max(1, int(new_width)))
    new_x = round(old_x + (eff_old_w - eff_new_w) * 0.5)
    max_x = area.right() + 1 - eff_new_w
    return int(max(area.left(), min(new_x, max(area.left(), max_x))))


def compute_word_karaoke_progress(
    text: str,
    words: tuple[LyricWord, ...],
    position_ms: int,
    fallback_progress: float,
) -> tuple[float, bool]:
    """Compute precise character-cursor progress in [0.0, 1.0] from word timings."""
    if not text:
        return 0.0, False
    if not words:
        return _clamp01(fallback_progress), False

    joined = "".join(w.text for w in words)
    total_chars = len(joined)
    if total_chars <= 0:
        return _clamp01(fallback_progress), False

    # Only use per-word char offsets when word list plausibly corresponds to rendered text
    cleaned_text = " ".join(text.split())
    cleaned_joined = " ".join(joined.split())
    if cleaned_text and cleaned_joined and abs(len(cleaned_text) - len(cleaned_joined)) > max(6, len(cleaned_text) // 2):
        return _clamp01(fallback_progress), False

    done_chars = 0.0
    for idx, word in enumerate(words):
        w_len = len(word.text)
        if w_len <= 0:
            continue
        start = word.start_ms
        end = word.end_ms
        if end <= start:
            # Estimate minimal duration from next word or small default window
            if idx + 1 < len(words) and words[idx + 1].start_ms > start:
                end = words[idx + 1].start_ms
            else:
                end = start + 180
        if position_ms >= end:
            done_chars += w_len
        elif position_ms <= start:
            break
        else:
            frac = _clamp01((position_ms - start) / max(1.0, float(end - start)))
            done_chars += w_len * frac
            break
    return _clamp01(done_chars / float(total_chars)), True


def wrap_desktop_lines(text: str, available: float, measure: Any, max_lines: int = 2) -> list[str]:
    """Balanced multi-line wrapper eliminating ellipsis truncation and orphan tails."""
    cleaned = " ".join(str(text or "").split())
    if not cleaned:
        return []
    room = max(1.0, float(available))
    total_w = float(measure(cleaned))
    if total_w <= room or max_lines <= 1:
        return [cleaned]

    def split_candidates(s: str) -> list[tuple[str, str, bool]]:
        space_pts = [i for i, ch in enumerate(s) if ch == " " and 0 < i < len(s) - 1]
        punct_pts = [
            i + 1
            for i, ch in enumerate(s)
            if ch in _WRAP_BREAK_PUNCT and 0 < i + 1 < len(s) and s[i + 1] != " "
        ]
        if space_pts or punct_pts:
            pts = sorted(set(space_pts + punct_pts))
            pairs: list[tuple[str, str, bool]] = []
            for idx in pts:
                if s[idx] == " ":
                    left, right = s[:idx].rstrip(), s[idx + 1 :].lstrip()
                else:
                    left, right = s[:idx].rstrip(), s[idx:].lstrip()
                if left and right:
                    after_p = (s[idx - 1] in _WRAP_BREAK_PUNCT) if idx > 0 else False
                    pairs.append((left, right, after_p))
            if pairs:
                return pairs
        return [(s[:i], s[i:], s[i - 1] in _WRAP_BREAK_PUNCT) for i in range(1, len(s))]

    def best_two_split(s: str) -> list[str]:
        cands = split_candidates(s)
        if not cands:
            return [s]
        measured = [
            (left, right, after_punct, float(measure(left)), float(measure(right)))
            for left, right, after_punct in cands
        ]
        best_balanced_w = min(max(lw, rw) for _, _, _, lw, rw in measured)

        def trailing_short_word_penalty(left: str) -> float:
            parts = left.split()
            if len(parts) < 2:
                return 0.0
            last = parts[-1]
            if len(last) <= 2 and last.isalpha() and last[-1] not in _WRAP_BREAK_PUNCT:
                return room * 0.28
            return 0.0

        punct_best: tuple[float, list[str]] | None = None
        for left, right, after_punct, lw, rw in measured:
            if not after_punct:
                continue
            max_w = max(lw, rw)
            if max_w > best_balanced_w * 1.25:
                continue
            orphan = room * 0.18 if (len(right.split()) == 1 and len(right) <= 3 and len(left) > 8) else 0.0
            score = max_w + abs(lw - rw) * 0.06 + orphan
            if punct_best is None or score < punct_best[0]:
                punct_best = (score, [left, right])
        if punct_best is not None:
            return punct_best[1]

        best: tuple[float, list[str]] | None = None
        for left, right, after_punct, lw, rw in measured:
            max_w = max(lw, rw)
            imbalance = abs(lw - rw) * 0.06
            orphan = room * 0.18 if (len(right.split()) == 1 and len(right) <= 3 and len(left) > 8) else 0.0
            short_end = trailing_short_word_penalty(left)
            punct_bonus = -room * 0.05 if after_punct else 0.0
            score = max_w + imbalance + orphan + short_end + punct_bonus
            if best is None or score < best[0]:
                best = (score, [left, right])
        return best[1] if best is not None else [s]

    lines = best_two_split(cleaned)
    if max_lines >= 3 and max(float(measure(ln)) for ln in lines) > room * 1.14:
        idx = max(range(len(lines)), key=lambda i: float(measure(lines[i])))
        sub = best_two_split(lines[idx])
        if len(sub) == 2:
            lines = lines[:idx] + sub + lines[idx + 1 :]
    return lines


def _classify_bar_transition(
    old_title: str,
    old_main: str,
    old_sub: str,
    new_title: str,
    new_main: str,
    new_sub: str,
) -> str:
    if not new_main and not new_sub:
        return "none"
    if old_main == new_main and old_sub == new_sub:
        return "none"
    if not old_main and not old_sub:
        return "reveal"
    if old_title == new_title and old_sub and new_main == old_sub and new_main != old_main:
        return "promote"
    return "cross_slide"


def _bar_transition_duration(kind: str, motion: str = "glide", main_len: int = 12) -> float:
    if kind == "none":
        return 0.0
    if motion == "typewriter":
        return max(0.32, min(0.90, 0.16 + max(4, min(24, main_len)) * 0.032))
    if motion == "bounce":
        return 0.44
    if motion == "slide":
        return 0.40
    if motion == "fade":
        return 0.34
    return {"reveal": 0.30, "promote": 0.44, "cross_slide": 0.40}.get(kind, 0.40)


def _sample_bar_motion(
    kind: str,
    motion: str,
    raw_t: float,
    travel_px: float,
    slide_px: float | None = None,
) -> dict[str, float]:
    t = _clamp01(raw_t)
    slide = travel_px * 1.55 if slide_px is None else slide_px
    state: dict[str, float] = {
        "out_main_alpha": 0.0,
        "out_main_y": 0.0,
        "out_main_x": 0.0,
        "out_main_scale": 1.0,
        "out_sub_alpha": 0.0,
        "out_sub_y": 0.0,
        "out_sub_x": 0.0,
        "out_sub_scale": 1.0,
        "in_main_alpha": 1.0,
        "in_main_promo": 1.0,
        "in_main_y": 0.0,
        "in_main_x": 0.0,
        "in_main_scale": 1.0,
        "in_main_reveal": 1.0,
        "in_sub_alpha": 1.0,
        "in_sub_y": 0.0,
        "in_sub_x": 0.0,
        "in_sub_scale": 1.0,
    }
    if kind == "none":
        return state
    if motion == "typewriter":
        has_out = kind != "reveal"
        out_p = _clamp01(t / 0.26)
        out_a = (1.0 - _ease_in_out_sine(out_p)) if has_out else 0.0
        type_start = 0.10 if has_out else 0.0
        reveal = _clamp01((t - type_start) / (1.0 - type_start))
        in_a = 1.0 if not has_out else _ease_out_cubic((t - 0.06) / 0.14)
        sec_e = _ease_out_cubic((t - 0.26) / 0.68)
        state.update(
            out_main_alpha=out_a,
            out_main_y=-_ease_out_cubic(out_p) * travel_px * 0.16 if has_out else 0.0,
            out_sub_alpha=out_a * 0.85 if has_out else 0.0,
            in_main_alpha=in_a,
            in_main_reveal=reveal,
            in_sub_alpha=sec_e,
            in_sub_y=(1.0 - sec_e) * travel_px * 0.22,
            in_sub_scale=0.97 + 0.03 * sec_e,
        )
        return state
    if motion == "fade":
        if kind == "reveal":
            m_e = _ease_in_out_sine(t)
            s_e = _ease_in_out_sine((t - 0.10) / 0.90)
            state.update(
                in_main_alpha=m_e,
                in_main_scale=0.985 + 0.015 * m_e,
                in_sub_alpha=s_e,
                in_sub_scale=0.985 + 0.015 * s_e,
            )
            return state
        out_e = _ease_in_out_sine(t / 0.56)
        m_e = _ease_in_out_sine((t - 0.14) / 0.86)
        s_e = _ease_in_out_sine((t - 0.22) / 0.78)
        state.update(
            out_main_alpha=1.0 - out_e,
            out_main_scale=1.0 - 0.015 * out_e,
            out_sub_alpha=(1.0 - out_e) * 0.92,
            out_sub_scale=1.0 - 0.015 * out_e,
            in_main_alpha=m_e,
            in_main_scale=0.985 + 0.015 * m_e,
            in_sub_alpha=s_e,
            in_sub_scale=0.985 + 0.015 * s_e,
        )
        return state
    if motion == "slide":
        if kind == "reveal":
            m_e = _ease_out_quart(t)
            s_p = _clamp01((t - 0.12) / 0.88)
            s_e = _ease_out_quart(s_p)
            state.update(
                in_main_alpha=_ease_out_cubic(t),
                in_main_x=(1.0 - m_e) * slide,
                in_main_scale=0.975 + 0.025 * m_e,
                in_sub_alpha=_ease_out_cubic(s_p),
                in_sub_x=(1.0 - s_e) * slide * 0.85,
                in_sub_scale=0.975 + 0.025 * s_e,
            )
            return state
        out_p = _clamp01(t / 0.56)
        out_e = _ease_out_cubic(out_p)
        out_a = 1.0 - _ease_in_out_sine(out_p)
        m_p = _clamp01((t - 0.08) / 0.86)
        m_e = _ease_out_quart(m_p)
        s_p = _clamp01((t - 0.16) / 0.84)
        s_e = _ease_out_quart(s_p)
        state.update(
            out_main_alpha=out_a,
            out_main_x=-out_e * slide,
            out_main_scale=1.0 - 0.03 * out_e,
            out_sub_alpha=out_a * 0.90,
            out_sub_x=-out_e * slide * 0.85,
            out_sub_scale=1.0 - 0.03 * out_e,
            in_main_alpha=_ease_out_cubic(m_p),
            in_main_x=(1.0 - m_e) * slide,
            in_main_scale=0.975 + 0.025 * m_e,
            in_sub_alpha=_ease_out_cubic(s_p),
            in_sub_x=(1.0 - s_e) * slide * 0.85,
            in_sub_scale=0.975 + 0.025 * s_e,
        )
        return state
    if motion == "bounce":
        if kind == "reveal":
            m_b = _ease_out_back(t, 1.15)
            s_p = _clamp01((t - 0.12) / 0.88)
            s_b = _ease_out_back(s_p, 1.10)
            state.update(
                in_main_alpha=_ease_out_cubic(t),
                in_main_y=(1.0 - m_b) * travel_px * 0.44,
                in_main_scale=max(0.88, 0.95 + 0.05 * m_b),
                in_sub_alpha=_ease_out_cubic(s_p),
                in_sub_y=(1.0 - s_b) * travel_px * 0.48,
                in_sub_scale=max(0.88, 0.95 + 0.05 * s_b),
            )
            return state
        if kind == "promote":
            out_p = _clamp01(t / 0.56)
            out_m = _ease_out_cubic(out_p)
            promo = _ease_out_back(t, 1.15)
            s_p = _clamp01((t - 0.16) / 0.84)
            s_b = _ease_out_back(s_p, 1.10)
            state.update(
                out_main_alpha=1.0 - _ease_in_out_sine(out_p),
                out_main_y=-out_m * travel_px * 0.70,
                out_main_scale=1.0 - 0.06 * out_m,
                in_main_alpha=1.0,
                in_main_promo=promo,
                in_sub_alpha=_ease_out_cubic(s_p),
                in_sub_y=(1.0 - s_b) * travel_px * 0.55,
                in_sub_scale=max(0.88, 0.95 + 0.05 * s_b),
            )
            return state
        out_p = _clamp01(t / 0.56)
        out_m = _ease_out_cubic(out_p)
        out_a = 1.0 - _ease_in_out_sine(out_p)
        m_p = _clamp01((t - 0.08) / 0.86)
        m_b = _ease_out_back(m_p, 1.15)
        s_p = _clamp01((t - 0.18) / 0.82)
        s_b = _ease_out_back(s_p, 1.10)
        state.update(
            out_main_alpha=out_a,
            out_main_y=-out_m * travel_px * 0.58,
            out_main_scale=1.0 - 0.05 * out_m,
            out_sub_alpha=out_a * 0.90,
            out_sub_y=-out_m * travel_px * 0.52,
            out_sub_scale=1.0 - 0.04 * out_m,
            in_main_alpha=_ease_out_cubic(m_p),
            in_main_y=(1.0 - m_b) * travel_px * 0.56,
            in_main_scale=max(0.88, 0.95 + 0.05 * m_b),
            in_sub_alpha=_ease_out_cubic(s_p),
            in_sub_y=(1.0 - s_b) * travel_px * 0.60,
            in_sub_scale=max(0.88, 0.95 + 0.05 * s_b),
        )
        return state
    # Default: glide
    if kind == "reveal":
        m_e = _ease_out_cubic(t)
        s_e = _ease_out_cubic((t - 0.12) / 0.88)
        state.update(
            in_main_alpha=m_e,
            in_main_y=(1.0 - m_e) * travel_px * 0.42,
            in_main_scale=0.965 + 0.035 * m_e,
            in_sub_alpha=s_e,
            in_sub_y=(1.0 - s_e) * travel_px * 0.48,
            in_sub_scale=0.97 + 0.03 * s_e,
        )
        return state
    if kind == "promote":
        out_p = _clamp01(t / 0.58)
        out_m = _ease_out_cubic(out_p)
        promo = _ease_out_quart(t)
        s_e = _ease_out_cubic((t - 0.16) / 0.84)
        state.update(
            out_main_alpha=1.0 - _ease_in_out_sine(out_p),
            out_main_y=-out_m * travel_px * 0.70,
            out_main_scale=1.0 - 0.06 * out_m,
            in_main_alpha=1.0,
            in_main_promo=promo,
            in_sub_alpha=s_e,
            in_sub_y=(1.0 - s_e) * travel_px * 0.55,
            in_sub_scale=0.95 + 0.05 * s_e,
        )
        return state
    out_p = _clamp01(t / 0.56)
    out_m = _ease_out_cubic(out_p)
    out_a = 1.0 - _ease_in_out_sine(out_p)
    m_p = _clamp01((t - 0.08) / 0.84)
    m_e = _ease_out_quart(m_p)
    s_p = _clamp01((t - 0.18) / 0.82)
    s_e = _ease_out_quart(s_p)
    state.update(
        out_main_alpha=out_a,
        out_main_y=-out_m * travel_px * 0.58,
        out_main_scale=1.0 - 0.05 * out_m,
        out_sub_alpha=out_a * 0.90,
        out_sub_y=-out_m * travel_px * 0.50,
        out_sub_scale=1.0 - 0.04 * out_m,
        in_main_alpha=_ease_out_cubic(m_p),
        in_main_y=(1.0 - m_e) * travel_px * 0.56,
        in_main_scale=0.96 + 0.04 * m_e,
        in_sub_alpha=_ease_out_cubic(s_p),
        in_sub_y=(1.0 - s_e) * travel_px * 0.60,
        in_sub_scale=0.96 + 0.04 * s_e,
    )
    return state


class VectorToolButton(QToolButton):
    """Crisp antialiased vector icon button shared by DesktopBar and DynamicIsland."""

    def __init__(self, kind: str, tip: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.kind = kind
        self.playing = True
        self.accent = QColor("#E6A9CC")
        self._hovered = False
        self._pressed = False
        self._opacity = 1.0
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setToolTip(tip)
        self.setAccessibleName(tip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

    def set_playing(self, playing: bool) -> None:
        playing = bool(playing)
        if self.playing != playing:
            self.playing = playing
            self.update()

    def set_accent(self, color: QColor | str) -> None:
        c = QColor(color)
        if c.isValid() and c != self.accent:
            self.accent = c
            self.update()

    def set_opacity(self, opacity: float) -> None:
        opacity = _clamp01(opacity)
        if abs(self._opacity - opacity) > 0.01:
            self._opacity = opacity
            self.update()

    def enterEvent(self, event: Any) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event: Any) -> None:
        self._hovered = False
        self._pressed = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: Any) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: Any) -> None:
        self._pressed = False
        self.update()
        super().mouseReleaseEvent(event)

    def paintEvent(self, event: Any) -> None:
        p = QPainter(self)
        try:
            p.setRenderHints(
                QPainter.RenderHint.Antialiasing
                | QPainter.RenderHint.SmoothPixmapTransform
            )
            p.setOpacity(self._opacity)
            rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
            radius = min(rect.width(), rect.height()) * 0.5
            if self.kind == "playpause":
                alpha = 166 if self._pressed else (128 if self._hovered else 82)
                fill = QColor(self.accent.red(), self.accent.green(), self.accent.blue(), alpha)
                p.setBrush(fill)
                p.setPen(QPen(QColor(255, 255, 255, 82 if self._hovered else 50), 1.0))
            else:
                alpha = 78 if self._pressed else (54 if self._hovered else 20)
                p.setBrush(QColor(255, 255, 255, alpha))
                p.setPen(QPen(QColor(255, 255, 255, 44 if self._hovered else 20), 1.0))
            p.drawRoundedRect(rect, radius, radius)

            cx, cy = rect.center().x(), rect.center().y()
            fg = QColor("#FFFFFF" if (self._hovered or self.kind == "playpause") else "#EEF0F8")
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(fg)
            if self.kind == "prev":
                p.drawRoundedRect(QRectF(cx - 5.4, cy - 4.4, 2.0, 8.8), 1.0, 1.0)
                tri = QPainterPath()
                tri.moveTo(cx - 2.6, cy)
                tri.lineTo(cx + 4.4, cy - 4.4)
                tri.lineTo(cx + 4.4, cy + 4.4)
                tri.closeSubpath()
                p.fillPath(tri, fg)
            elif self.kind == "next":
                p.drawRoundedRect(QRectF(cx + 3.4, cy - 4.4, 2.0, 8.8), 1.0, 1.0)
                tri = QPainterPath()
                tri.moveTo(cx + 2.6, cy)
                tri.lineTo(cx - 4.4, cy - 4.4)
                tri.lineTo(cx - 4.4, cy + 4.4)
                tri.closeSubpath()
                p.fillPath(tri, fg)
            elif self.kind == "playpause":
                if self.playing:
                    p.drawRoundedRect(QRectF(cx - 3.7, cy - 4.6, 2.5, 9.2), 1.2, 1.2)
                    p.drawRoundedRect(QRectF(cx + 1.2, cy - 4.6, 2.5, 9.2), 1.2, 1.2)
                else:
                    tri = QPainterPath()
                    tri.moveTo(cx - 2.6, cy - 4.7)
                    tri.lineTo(cx + 4.5, cy)
                    tri.lineTo(cx - 2.6, cy + 4.7)
                    tri.closeSubpath()
                    p.fillPath(tri, fg)
            elif self.kind == "lock":
                pen = QPen(
                    fg,
                    1.5,
                    Qt.PenStyle.SolidLine,
                    Qt.PenCapStyle.RoundCap,
                    Qt.PenJoinStyle.RoundJoin,
                )
                p.setPen(pen)
                p.setBrush(Qt.BrushStyle.NoBrush)
                shackle = QPainterPath()
                shackle.moveTo(cx - 2.6, cy - 0.6)
                shackle.lineTo(cx - 2.6, cy - 2.6)
                shackle.arcTo(QRectF(cx - 2.6, cy - 5.2, 5.2, 5.2), 180.0, -180.0)
                shackle.lineTo(cx + 2.6, cy - 0.6)
                p.drawPath(shackle)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(fg)
                p.drawRoundedRect(QRectF(cx - 4.4, cy - 0.8, 8.8, 6.2), 1.8, 1.8)
                p.setBrush(QColor(24, 26, 36, 210))
                p.drawEllipse(QPointF(cx, cy + 2.2), 1.1, 1.1)
            elif self.kind == "panel":
                # Sleek control-panel sliders vector icon (3 horizontal bars + knobs)
                bar_pen = QPen(
                    fg,
                    1.4,
                    Qt.PenStyle.SolidLine,
                    Qt.PenCapStyle.RoundCap,
                )
                p.setPen(bar_pen)
                for dy in (-3.2, 0.0, 3.2):
                    p.drawLine(QPointF(cx - 4.8, cy + dy), QPointF(cx + 4.8, cy + dy))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(fg)
                for kx, dy in ((-1.8, -3.2), (2.0, 0.0), (-0.8, 3.2)):
                    p.drawEllipse(QPointF(cx + kx, cy + dy), 1.65, 1.65)
            elif self.kind == "stop":
                p.drawRoundedRect(QRectF(cx - 3.9, cy - 3.9, 7.8, 7.8), 2.1, 2.1)
        finally:
            p.end()


class DesktopBarWindow(GpuOverlayWindow):
    """Classic Desktop Lyric Bar with 3 backplates, 6 motions, balanced wrap, and double-tap unlock isolation."""

    prev_requested = Signal()
    play_pause_requested = Signal()
    next_requested = Signal()
    lock_toggled = Signal(bool)
    position_changed = Signal(int, int)
    open_panel_requested = Signal()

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
            "locked": False,
            "double_tap_unlock": True,
            "backdrop": "glass",
            "motion": "glide",
            "two_line": True,
            "font_family": "",
            "font_size": 24,
            "width": 780,
            "height": 96,
            "x": None,
            "y": None,
            "accent_color": "#E6A9CC",
            "karaoke_sweep": True,
        }
        self._palette: ThemePalette | None = None
        self._last_frame: ActiveLyricFrame | None = None

        # Lock + drag + double-tap unlock gesture isolation state
        self.locked: bool = False
        self._double_tap_unlock: bool = True
        self.hover: bool = False
        self._desired_screen_pos: QPoint | None = None
        self._drag_origin: QPoint | None = None
        self._drag_start_global: QPoint | None = None
        self._drag_local_start: QPoint | None = None
        self._system_move_active: bool = False
        self._drag_moved: bool = False
        self._suppress_drag_until_release: bool = False
        self._unlock_guard_until: float = 0.0
        self._last_locked_tap_ts: float = 0.0
        self._last_locked_tap_pos: QPoint | None = None
        self._unlock_toast_until: float = 0.0

        # Centered width resize tracking
        self._last_applied_width: int | None = None
        self._last_applied_x: int | None = None

        # Render state
        self.fade: float = 1.0
        self._fade_anim_active: bool = False
        self._fade_from: float = 1.0
        self._fade_target: float = 1.0
        self._fade_started: float = 0.0
        self._fade_dur: float = 0.90
        self._fade_hide_when_done: bool = False
        self.motion: str = "glide"
        self._cur_main: str = ""
        self._cur_sub: str = ""
        self._cur_title: str = ""
        self._cur_artist: str = ""
        self._cur_is_translation: bool = False
        self._cur_line_key: tuple[Any, ...] = ()
        self._cur_playing: bool = False
        self._cur_precise: bool = False

        # Cover pixmap cache
        self._cover_pixmap: QPixmap | None = None
        self._cover_cache_key: tuple[Any, ...] = ()

        # Transition & progress state
        self.prev_main: str = ""
        self.prev_sub: str = ""
        self.prev_progress: float = 0.0
        self.prev_is_translation: bool = False
        self.transition: str = "none"
        self.trans_dur: float = 0.0
        self.changed_at: float = 0.0
        self.phase: float = 1.0
        self.display_progress: float = 0.0
        self._retro_toast_timer = QTimer(self)
        self._retro_toast_timer.setSingleShot(True)
        self._retro_toast_timer.timeout.connect(self._tick)
        self.target_progress: float = 0.0
        self.char_edges: dict[int, float] = {}

        # Hover & glass pill spring geometry
        self.hover_alpha: float = 0.0
        self.hover_target: float = 0.0
        self.pill_width: float = 360.0
        self.pill_from: float = 360.0
        self.pill_width_goal: float = 360.0
        self.pill_started: float = 0.0
        self.pill_top: float = 14.0
        self.pill_top_from: float = 14.0
        self.pill_top_goal: float = 14.0
        self.pill_bottom: float = 92.0
        self.pill_bottom_from: float = 92.0
        self.pill_bottom_goal: float = 92.0
        self.pill_v_started: float = 0.0
        self._pill_v_init: bool = False

        self.prev_upper_cy: float = 48.0
        self.prev_lower_cy: float = 78.0
        self.prev_window_h: int = 0
        self._pending_shrink_after_trans: bool = False
        self.last_frame_ts: float = time.monotonic()

        self.upper_y: float = 24.0
        self.lower_y: float = 60.0
        self.main_h: int = 34
        self.sub_h: int = 24
        self.main_block_h: int = 34
        self.sub_block_h: int = 24
        self.line_gap: int = 8
        self.content_bottom: float = 84.0
        self._main_sublines: int = 1
        self._sub_sublines: int = 1
        self._custom_bar_h: bool = True
        self._toolbar_top: float = 6.0
        self._toolbar_btn_y: int = 8
        self._hover_dims_lyric: bool = False

        self.primary: QFont = self._make_font(24.0, True)
        self.secondary: QFont = self._make_font(17.0, False)

        # 60/120fps adaptive animation timer
        self._anim_timer = QTimer(self)
        self._anim_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._anim_timer.setInterval(16)
        self._anim_timer.timeout.connect(self._tick)

        # Mini vector playback controls
        self._buttons: list[VectorToolButton] = []
        button_specs = (
            ("prev", "上一首"),
            ("playpause", "播放 / 暂停"),
            ("next", "下一首"),
            ("lock", "锁定穿透（防误触）"),
            ("panel", "打开控制面板"),
        )
        for key, tip in button_specs:
            btn = VectorToolButton(key, tip, self)
            btn.clicked.connect(lambda _checked=False, cmd=key: self._on_button_clicked(cmd))
            btn.hide()
            self._buttons.append(btn)

        self._place()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def apply_config(
        self,
        cfg: dict[str, Any],
        palette: ThemePalette | None = None,
    ) -> None:
        """Apply desktop_bar config section and optional theme palette cleanly."""
        merged = dict(self._cfg)
        if cfg:
            merged.update(cfg)
        if palette is not None:
            self._palette = palette

        # Normalize key parameters
        merged["width"] = max(320, min(2200, int(merged.get("width", 780) or 780)))
        raw_h = int(merged.get("height", 96) or 0)
        merged["height"] = 0 if raw_h <= 0 else max(48, min(280, raw_h))
        merged["font_size"] = max(12, min(56, int(merged.get("font_size", 24) or 24)))
        if merged.get("backdrop") not in BAR_BACKDROPS:
            merged["backdrop"] = "glass"
        if merged.get("motion") not in BAR_MOTIONS:
            merged["motion"] = "glide"
        if merged.get("bilingual_mode") not in ("bilingual", "original", "translation"):
            merged["bilingual_mode"] = "bilingual"

        # Centered width resizing: if width changed while saved x stayed the same, keep horizontal center anchored!
        new_w = int(merged["width"])
        cfg_x = merged.get("x")
        cfg_y = merged.get("y")
        if (
            self._last_applied_width is not None
            and new_w != self._last_applied_width
            and cfg_x is not None
            and cfg_x == self._last_applied_x
        ):
            centered_x = compute_centered_bar_x(
                int(cfg_x),
                self._last_applied_width,
                new_w,
                int(cfg_y) if cfg_y is not None else None,
            )
            merged["x"] = centered_x

        old_bilingual = self._cfg.get("bilingual_mode")
        old_two_line = bool(self._cfg.get("two_line", True))
        self._cfg = merged
        self._double_tap_unlock = bool(merged.get("double_tap_unlock", True))
        self._last_applied_width = new_w
        self._last_applied_x = merged.get("x")

        self.set_locked(bool(merged.get("locked", False)))
        self.motion = self._resolve_motion()
        self._buttons[1].set_accent(self._accent_color())

        # Re-project cached frame if bilingual/two-line mode changed
        if self._last_frame is not None and (
            old_bilingual != merged.get("bilingual_mode")
            or old_two_line != bool(merged.get("two_line", True))
        ):
            self._apply_frame_content(self._last_frame, force_reproject=True)

        self._place()
        self._update_pill_goal(snap=not self.isVisible() or not self._cur_main, snap_width=True)
        self._place_controls()
        if self.isVisible():
            self._tick()
        else:
            self.update()

    def set_retro_mode(self, enabled: bool) -> None:
        if self._retro_mode == enabled:
            return
        super().set_retro_mode(enabled)
        self._retro_toast_timer.stop()
        if enabled:
            self.transition = "none"
            self.prev_main = self.prev_sub = ""
            self.trans_dur = 0.0
            self.hover_alpha = self.hover_target
            if self._fade_anim_active and not self.is_fading_out:
                self._fade_anim_active = False
                self.fade = 1.0
        if self._last_frame is not None and not self.is_fading_out:
            self._apply_frame_content(self._last_frame, force_reproject=True)
            if enabled:
                return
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
        """Smoothly ease window opacity down to 0 before clearing and hiding."""
        want_hide = bool(hide_when_done)
        if self.is_fading_out and self._fade_hide_when_done == want_hide:
            return
        dur = 0.0 if self._retro_mode else max(0.0, float(duration_sec))
        self._cur_playing = False
        self._buttons[1].set_playing(False)
        self.hover = False
        self.hover_alpha = 0.0
        self.hover_target = 0.0
        self._place_controls()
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

    @property
    def double_tap_unlock(self) -> bool:
        return self._double_tap_unlock

    @property
    def effective_click_through(self) -> bool:
        """True only when locked AND double-tap unlock is disabled.

        When locked with double-tap unlock enabled, OS mouse events must still
        reach this window so real double-click unlock works; single-click drags
        and hover controls remain disabled inside Qt mouse/enter handlers.
        """
        return bool(self.locked and not self._double_tap_unlock)

    def set_locked(self, locked: bool) -> None:
        """Toggle lock state and update OS click-through respecting double_tap_unlock."""
        locked = bool(locked)
        changed = self.locked != locked
        self.locked = locked
        self._cfg["locked"] = locked
        if locked:
            self.hover = False
            self.hover_alpha = 0.0
            self.hover_target = 0.0
            self._drag_origin = None
            self._drag_start_global = None
            self._drag_local_start = None
            self._system_move_active = False
            self._drag_moved = False
            self._place_controls()

        click_through = self.effective_click_through
        if self._overlay_helper is not None:
            try:
                self._overlay_helper.set_click_through(self, click_through)
            except Exception:
                self._set_input_transparent_fallback(click_through)
        else:
            self._set_input_transparent_fallback(click_through)

        if changed:
            self.update()

    def unlock_without_drag(self) -> None:
        """Unlock bar programmatically (tray/hotkey) with drag isolation guard active."""
        self._suppress_drag_until_release = False
        self._unlock_guard_until = time.monotonic() + _UNLOCK_DRAG_GUARD_SEC
        self._drag_origin = None
        self._drag_start_global = None
        self._drag_local_start = None
        self._system_move_active = False
        self._drag_moved = False
        self.set_locked(False)
        self._unlock_toast_until = time.monotonic() + _UNLOCK_TOAST_DURATION_SEC
        if self.isVisible():
            self._tick()

    def set_overlay_visible(self, visible: bool, *, smooth: bool = False) -> None:
        """Show without activating or hide cleanly (instant hide for screenshot/shutdown)."""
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
                click_through = self.effective_click_through
                if self._overlay_helper is not None:
                    try:
                        self._overlay_helper.set_click_through(self, click_through)
                    except Exception:
                        self._set_input_transparent_fallback(click_through)
                else:
                    self._set_input_transparent_fallback(click_through)
            else:
                self._cancel_fade_out(smooth_restore=True)
            self._tick()
        else:
            self._fade_anim_active = False
            self._fade_hide_when_done = False
            self.fade = 1.0
            self._anim_timer.stop()
            self.hover = False
            self.hover_alpha = 0.0
            self.hover_target = 0.0
            self._drag_origin = None
            self._drag_start_global = None
            self._drag_local_start = None
            self._system_move_active = False
            self._drag_moved = False
            self._place_controls()
            if self.isVisible():
                self.hide()

    def clear_lyrics(self) -> None:
        """Clear displayed lyric text & cached frame while preserving geometry & settings."""
        self._last_frame = None
        self._cur_main = ""
        self._cur_sub = ""
        self._cur_title = ""
        self._cur_artist = ""
        self._cur_is_translation = False
        self._cur_playing = False
        self._cur_line_key = ()
        self._cover_pixmap = None
        self._cover_cache_key = ("none",)
        self.prev_main = ""
        self.prev_sub = ""
        self.transition = "none"
        self.display_progress = 0.0
        self.target_progress = 0.0
        self.char_edges.clear()
        self._buttons[1].set_playing(False)
        self.update()

    def set_fade(self, opacity: float) -> None:
        opacity = _clamp01(opacity)
        if abs(self.fade - opacity) > 1e-4:
            self.fade = opacity
            self.update()

    # ------------------------------------------------------------------
    # Internal styling & content projection
    # ------------------------------------------------------------------

    def _accent_color(self) -> QColor:
        raw = str(self._cfg.get("accent_color") or "").strip()
        c = QColor(raw)
        if c.isValid():
            return c
        if self._palette is not None:
            for attr in ("lyric_highlight", "accent"):
                pc = QColor(getattr(self._palette, attr, ""))
                if pc.isValid():
                    return pc
        return QColor("#E6A9CC")

    def _primary_text_color(self) -> QColor:
        if self._palette is not None:
            c = QColor(self._palette.lyric_primary)
            if c.isValid():
                return c
        return QColor("#F4F5FA")

    def _make_font(self, pt: float, primary: bool = True) -> QFont:
        family = str(self._cfg.get("font_family") or "").strip() or _default_ui_font_family()
        font = QFont(family)
        font.setPointSizeF(max(7.5, float(pt)))
        font.setBold(bool(primary))
        if not primary:
            font.setWeight(QFont.Weight.Normal)
        _apply_font_quality(font)
        return font

    def _effective_dual(self) -> bool:
        return bool(self._cfg.get("two_line", True))

    def _resolve_motion(self) -> str:
        motion = str(self._cfg.get("motion") or "glide")
        if motion == "random":
            return random.choice(BAR_MOTIONS[:-1])
        return motion if motion in BAR_MOTIONS[:-1] else "glide"

    def _set_input_transparent_fallback(self, value: bool) -> None:
        value = bool(value)
        was_visible = self.isVisible()
        if bool(self.windowFlags() & Qt.WindowType.WindowTransparentForInput) != value:
            self.setWindowFlag(Qt.WindowType.WindowTransparentForInput, value)
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            if was_visible:
                self.show()

    def _decode_cover(self, frame: ActiveLyricFrame) -> None:
        raw = frame.cover_bytes
        local_path = frame.track.cover_local_path
        if raw:
            key: tuple[Any, ...] = ("bytes", len(raw), hash(raw))
            if key == self._cover_cache_key:
                return
            pix = QPixmap()
            if pix.loadFromData(raw):
                self._cover_pixmap = pix
                self._cover_cache_key = key
                return
        if local_path:
            key = ("path", local_path)
            if key == self._cover_cache_key:
                return
            if Path(local_path).is_file():
                pix = QPixmap(local_path)
                if not pix.isNull():
                    self._cover_pixmap = pix
                    self._cover_cache_key = key
                    return
        if self._cover_cache_key != ("none",):
            self._cover_pixmap = None
            self._cover_cache_key = ("none",)

    def _project_texts(self, frame: ActiveLyricFrame) -> tuple[str, str, bool]:
        """Resolve (main_text, sub_text, sub_is_translation) honoring desktop_bar's bilingual mode."""
        mode: BilingualDisplayMode = self._cfg.get("bilingual_mode", frame.bilingual_mode)  # type: ignore[assignment]
        dual = self._effective_dual()
        line = frame.current_line
        nxt = frame.next_line

        if line is not None:
            orig = compact_lyric_text(line.text or "")
            trans = compact_lyric_text(line.translation or "")
            next_orig = compact_lyric_text(nxt.text or "") if nxt is not None else ""
            next_trans = compact_lyric_text(nxt.translation or "") if nxt is not None else ""
            if mode == "bilingual":
                main = orig or compact_lyric_text(frame.primary_text or "")
                sub_trans = trans or (
                    compact_lyric_text(frame.secondary_text or "") if frame.bilingual_mode == "bilingual" else ""
                )
                if not dual:
                    return main, "", False
                if sub_trans:
                    return main, sub_trans, True
                return main, next_orig, False
            if mode == "original":
                main = orig or compact_lyric_text(frame.primary_text or "")
                if not dual:
                    return main, "", False
                return main, next_orig, False
            # mode == "translation"
            main = trans or (
                compact_lyric_text(frame.primary_text or "") if frame.bilingual_mode == "translation" else ""
            ) or orig
            if not dual:
                return main, "", False
            next_sub = next_trans or (next_orig if not trans else "")
            return main, next_sub, False

        # No active lyric line: fall back to frame texts or track metadata cleanly
        main = compact_lyric_text(frame.primary_text or "")
        sub = compact_lyric_text(frame.secondary_text or "") if (dual and mode == "bilingual") else ""
        if not main and frame.track.is_valid:
            main = compact_lyric_text(frame.track.title)
            sub = compact_lyric_text(frame.track.artist) if dual else ""
        return main, sub, bool(sub and mode == "bilingual" and frame.current_line is not None)

    def _apply_frame_content(self, frame: ActiveLyricFrame, *, force_reproject: bool) -> None:
        old_main = self._cur_main
        old_sub = self._cur_sub
        old_title = self._cur_title
        old_is_trans = self._cur_is_translation
        old_line_key = self._cur_line_key
        old_playing = self._cur_playing

        old_cover = self._cover_cache_key
        old_artist = self._cur_artist

        self._decode_cover(frame)
        new_main, new_sub, new_is_trans = self._project_texts(frame)
        new_title = frame.track.title.strip()
        new_artist = frame.track.artist.strip()
        new_playing = bool(frame.is_playing)
        new_line_key = (
            frame.track.identity_key,
            frame.lyric_revision,
            frame.line_index,
            new_main,
            new_sub,
        )

        karaoke_on = bool(self._cfg.get("karaoke_sweep", True))
        if self._retro_mode:
            target_prog, precise = float(karaoke_on), False
        elif karaoke_on and new_main:
            mode = self._cfg.get("bilingual_mode", frame.bilingual_mode)
            use_words = frame.words if mode != "translation" else ()
            target_prog, precise = compute_word_karaoke_progress(
                new_main,
                use_words,
                _resolve_lyric_position_ms(frame),
                frame.word_progress,
            )
        else:
            target_prog, precise = 0.0, False

        self._cur_main = new_main
        self._cur_sub = new_sub
        self._cur_title = new_title
        self._cur_artist = new_artist
        self._cur_is_translation = new_is_trans
        self._cur_line_key = new_line_key
        self._cur_playing = new_playing
        self._cur_precise = precise

        if new_playing != old_playing:
            self._buttons[1].set_playing(new_playing)

        if self._retro_mode:
            self.target_progress = self.display_progress = target_prog
            self.transition = "none"
            self.prev_main = self.prev_sub = ""
            self.trans_dur = 0.0
            if (force_reproject or new_line_key != old_line_key or new_is_trans != old_is_trans):
                self.char_edges.clear()
                self._place()
            elif self.isVisible() and (new_playing != old_playing or new_title != old_title
                                       or new_artist != old_artist or old_cover != self._cover_cache_key):
                self.update()
            return

        kind = (
            "none"
            if force_reproject
            else _classify_bar_transition(
                old_title, old_main, old_sub, new_title, new_main, new_sub
            )
        )

        if kind != "none":
            self.prev_upper_cy = self.upper_y + self.main_block_h * 0.5
            self.prev_lower_cy = self.lower_y + self.sub_block_h * 0.5
            self.prev_window_h = self.height()
            self.prev_main = old_main
            self.prev_sub = old_sub
            self.prev_progress = self.display_progress
            self.prev_is_translation = old_is_trans
            self.transition = kind
            self.motion = self._resolve_motion()
            self.trans_dur = _bar_transition_duration(kind, self.motion, len(new_main))
            self.changed_at = time.monotonic()
            self.target_progress = target_prog
            self.display_progress = target_prog
            self.char_edges.clear()

            # Check if wrapped line count changed in auto-height or spacious custom-height mode
            dual = self._effective_dual()
            mb = self._fit_bar_block(new_main, self.primary, max_lines=2) if new_main else None
            sb = self._fit_bar_block(new_sub, self.secondary, max_lines=2) if (dual and new_sub) else None
            m_cnt = len(mb["lines"]) if (mb and mb["lines"]) else 1
            s_cnt = len(sb["lines"]) if (sb and sb["lines"]) else 1
            if m_cnt != self._main_sublines or s_cnt != self._sub_sublines:
                self._place()
            self._update_pill_goal(snap=not self.isVisible())
        else:
            # Anti-jitter filter during active playback on the same line
            back_delta = self.display_progress - target_prog
            if new_playing and 0.0 < back_delta < 0.04 and new_line_key == old_line_key:
                self.target_progress = max(self.target_progress, self.display_progress)
            else:
                self.target_progress = target_prog
                if not old_line_key or target_prog < self.display_progress or new_line_key != old_line_key:
                    self.display_progress = target_prog
                    self.char_edges.clear()
            if force_reproject:
                self.transition = "none"
                self.prev_main = ""
                self.prev_sub = ""
                self._update_pill_goal(snap=not self.isVisible())


        if self.hover and not self.locked:
            self._place_controls()
        if self.isVisible():
            self._tick()

    def _on_button_clicked(self, cmd: str) -> None:
        if cmd == "prev":
            self.prev_requested.emit()
        elif cmd == "playpause":
            self.play_pause_requested.emit()
        elif cmd == "next":
            self.next_requested.emit()
        elif cmd == "lock":
            self.set_locked(True)
            self.lock_toggled.emit(True)
        elif cmd == "panel":
            self.open_panel_requested.emit()

    # ------------------------------------------------------------------
    # Wrapping & geometry layout
    # ------------------------------------------------------------------

    def _can_wrap_bar_lines(self, dual: bool) -> bool:
        custom_h = int(self._cfg.get("height") or 0)
        if custom_h <= 0:
            return True
        has_active_sub = dual and bool(self._cur_sub)
        min_needed = 118 if has_active_sub else 78
        return custom_h >= min_needed

    def _fit_bar_block(self, text: str, font: QFont, max_lines: int = 2) -> dict[str, Any]:
        """Fit lyric line into 1..max_lines balanced lines (or smooth horizontal pan if tightly locked)."""
        cleaned = " ".join(str(text or "").split())
        fm = QFontMetricsF(font)
        if not cleaned:
            lh = math.ceil(fm.height())
            return {
                "lines": [],
                "font": font,
                "fm": fm,
                "widths": [],
                "max_w": 0.0,
                "line_h": lh,
                "sub_gap": 0,
                "block_h": lh,
                "pan": False,
            }
        room = max(60.0, float(self.width()) - 56.0)
        raw_w = fm.horizontalAdvance(cleaned)
        if raw_w <= room:
            lh = math.ceil(fm.height())
            return {
                "lines": [cleaned],
                "font": font,
                "fm": fm,
                "widths": [raw_w],
                "max_w": raw_w,
                "line_h": lh,
                "sub_gap": 0,
                "block_h": lh,
                "pan": False,
            }
        # Slight overflow: proportional font shrink (no horizontal squashing)
        if raw_w <= room / 0.88:
            scale = max(0.88, room / raw_w)
            f2 = self._make_font(font.pointSizeF() * scale, font.bold())
            fm2 = QFontMetricsF(f2)
            w2 = fm2.horizontalAdvance(cleaned)
            lh2 = math.ceil(fm2.height())
            return {
                "lines": [cleaned],
                "font": f2,
                "fm": fm2,
                "widths": [w2],
                "max_w": w2,
                "line_h": lh2,
                "sub_gap": 0,
                "block_h": lh2,
                "pan": False,
            }
        # Wide overflow: wrap into balanced lines whenever vertical space allows
        if max_lines > 1 and self._can_wrap_bar_lines(self._effective_dual()):
            lines = wrap_desktop_lines(cleaned, room, fm.horizontalAdvance, max_lines=max_lines)
            widths = [fm.horizontalAdvance(ln) for ln in lines]
            max_w = max(widths) if widths else 0.0
            used_font, used_fm = font, fm
            if max_w > room:
                scale = max(0.76, room / max_w)
                used_font = self._make_font(font.pointSizeF() * scale, font.bold())
                used_fm = QFontMetricsF(used_font)
                lines = wrap_desktop_lines(cleaned, room, used_fm.horizontalAdvance, max_lines=max_lines)
                widths = [used_fm.horizontalAdvance(ln) for ln in lines]
                max_w = max(widths) if widths else 0.0
                if max_w > room:
                    extra_scale = max(0.62, room / max_w)
                    used_font = self._make_font(used_font.pointSizeF() * extra_scale, font.bold())
                    used_fm = QFontMetricsF(used_font)
                    widths = [used_fm.horizontalAdvance(ln) for ln in lines]
                    max_w = max(widths) if widths else 0.0
            lh = math.ceil(used_fm.height())
            sub_gap = max(2, round(lh * 0.10)) if len(lines) > 1 else 0
            block_h = lh * len(lines) + sub_gap * max(0, len(lines) - 1)
            return {
                "lines": lines,
                "font": used_font,
                "fm": used_fm,
                "widths": widths,
                "max_w": max_w,
                "line_h": lh,
                "sub_gap": sub_gap,
                "block_h": block_h,
                "pan": False,
            }
        # Tightly height-constrained: smooth karaoke-following horizontal pan (never ellipsis)
        lh = math.ceil(fm.height())
        return {
            "lines": [cleaned],
            "font": font,
            "fm": fm,
            "widths": [raw_w],
            "max_w": raw_w,
            "line_h": lh,
            "sub_gap": 0,
            "block_h": lh,
            "pan": True,
        }

    def _is_wayland_qpa(self) -> bool:
        try:
            if str(QApplication.platformName() or "").strip().lower().startswith("wayland"):
                return True
        except Exception:
            pass
        if self._overlay_helper is not None:
            helper_qpa = str(getattr(self._overlay_helper, "qpa_platform", "") or "").strip().lower()
            if helper_qpa.startswith("wayland"):
                return True
        return False

    def _is_wayland_layer_shell(self) -> bool:
        return bool(
            self._overlay_helper is not None
            and getattr(self._overlay_helper, "layer_shell_protocol_active", False)
        )

    def _sync_wayland_margins_for_pos(self, pos: QPoint) -> None:
        if not self._is_wayland_layer_shell() or not hasattr(self._overlay_helper, "apply_wayland_margins"):
            return
        screen = QApplication.screenAt(pos)
        if screen is None:
            screen = self.screen() or QApplication.primaryScreen()
        geom = screen.geometry() if screen is not None else QRect(0, 0, 1920, 1080)
        top_m = max(0, int(pos.y()) - int(geom.y()))
        left_m = max(0, int(pos.x()) - int(geom.x()))
        try:
            self._overlay_helper.apply_wayland_margins(self, top_m, 0, 0, left_m)
        except Exception:
            pass

    def _place(self) -> None:
        cfg = self._cfg
        x, y = cfg.get("x"), cfg.get("y")
        saved = x is not None and y is not None
        area = _screen_available_bounds(QPoint(int(x), int(y)) if saved else None)
        dual = self._effective_dual()
        width_limit = max(1, area.width() - 16) if self._retro_mode else area.width()
        win_w = min(width_limit, max(320, int(cfg.get("width", 780) or 780)))
        if self.width() != win_w:
            initial_h = max(48, int(cfg.get("height") or 96))
            self.setFixedSize(win_w, initial_h)
            self.resize(win_w, initial_h)

        main_pt = float(cfg.get("font_size", 24) or 24)
        sub_pt = max(9.0, round(main_pt * 0.70))
        self.primary = self._make_font(main_pt, True)
        self.secondary = self._make_font(sub_pt, False)
        self.char_edges.clear()

        self.main_h = math.ceil(QFontMetricsF(self.primary).height())
        self.sub_h = math.ceil(QFontMetricsF(self.secondary).height())
        self.line_gap = max(8, round(self.main_h * 0.24))

        custom_h = int(cfg.get("height") or 0)
        cur_main = self._cur_main
        cur_sub = self._cur_sub
        if custom_h <= 0:
            mb = self._fit_bar_block(cur_main, self.primary, max_lines=2) if cur_main else None
            sb = self._fit_bar_block(cur_sub, self.secondary, max_lines=2) if (dual and cur_sub) else None
            self.main_block_h = max(self.main_h, mb["block_h"] if mb else self.main_h)
            self.sub_block_h = max(self.sub_h, sb["block_h"] if sb else self.sub_h)
            self._main_sublines = len(mb["lines"]) if (mb and mb["lines"]) else 1
            self._sub_sublines = len(sb["lines"]) if (sb and sb["lines"]) else 1
        else:
            self.main_block_h = self.main_h
            self.sub_block_h = self.sub_h
            self._main_sublines = 1
            self._sub_sublines = 1

        auto_block = (self.main_block_h + self.line_gap + self.sub_block_h) if dual else self.main_block_h
        auto_height = math.ceil(44.0 + auto_block + 18.0)

        in_trans = (
            self.transition != "none"
            and self.trans_dur > 0.0
            and (time.monotonic() - self.changed_at) < self.trans_dur
        )
        if custom_h <= 0 and in_trans and self.prev_window_h > auto_height:
            target_h = min(area.height(), self.prev_window_h)
            self._pending_shrink_after_trans = True
        else:
            target_h = min(area.height(), custom_h) if custom_h > 0 else min(area.height(), auto_height)
            self._pending_shrink_after_trans = False

        self._custom_bar_h = custom_h > 0
        self._toolbar_top = 6.0
        self._toolbar_btn_y = 10
        self._hover_dims_lyric = False

        if custom_h > 0:
            s = _clamp01((target_h - 48.0) / (116.0 - 48.0))
            safe_top = max(38.0, 6.0 + 32.0 * s) if target_h >= 78 else (6.0 + 28.0 * s)
            bottom_pad = 6.0 + 6.0 * s
            avail_h = max(24.0, target_h - safe_top - bottom_pad)
            if auto_block > avail_h:
                ratio = avail_h / max(1.0, float(auto_block))
                block_h = float(auto_block)
                for _ in range(3):
                    self.primary = self._make_font(max(7.5, main_pt * ratio), True)
                    self.secondary = self._make_font(max(7.5, sub_pt * ratio), False)
                    self.main_h = math.ceil(QFontMetricsF(self.primary).height())
                    self.sub_h = math.ceil(QFontMetricsF(self.secondary).height())
                    self.line_gap = max(3, round(self.main_h * (0.14 + 0.08 * s)))
                    block_h = float((self.main_h + self.line_gap + self.sub_h) if dual else self.main_h)
                    if block_h <= avail_h or ratio <= 0.18:
                        break
                    ratio *= max(0.5, (avail_h - 1.0) / max(1.0, block_h))
            else:
                block_h = float(auto_block)

            self.main_block_h = self.main_h
            self.sub_block_h = self.sub_h
            if cur_main and self._can_wrap_bar_lines(dual):
                mb = self._fit_bar_block(cur_main, self.primary, max_lines=2)
                sb = self._fit_bar_block(cur_sub, self.secondary, max_lines=2) if (dual and cur_sub) else None
                cand_m = max(self.main_h, mb["block_h"]) if mb else self.main_h
                cand_s = max(self.sub_h, sb["block_h"]) if sb else self.sub_h
                cand_total = float((cand_m + self.line_gap + cand_s) if (dual and cur_sub) else cand_m)
                if cand_total <= avail_h:
                    self.main_block_h = cand_m
                    self.sub_block_h = cand_s
                    block_h = cand_total
                    self._main_sublines = len(mb["lines"]) if (mb and mb["lines"]) else 1
                    self._sub_sublines = len(sb["lines"]) if (sb and sb["lines"]) else 1

            extra = max(0.0, avail_h - block_h)
            self.upper_y = safe_top + extra * 0.5
            self.lower_y = self.upper_y + self.main_block_h + self.line_gap
            self.content_bottom = min(
                float(target_h - 2.0),
                (self.lower_y + self.sub_block_h) if dual else (self.upper_y + self.main_block_h),
            )
            self._toolbar_top = 4.0 if target_h < 82 else 6.0
            self._toolbar_btn_y = 6 if target_h < 82 else 9
            self._hover_dims_lyric = (self._toolbar_btn_y + 26.0) > self.upper_y
        else:
            extra_top = max(0.0, float(target_h - auto_height))
            self.upper_y = 44.0 + extra_top
            self.lower_y = self.upper_y + self.main_block_h + self.line_gap
            self.content_bottom = (
                (self.lower_y + self.sub_block_h) if dual else (self.upper_y + self.main_block_h)
            )

        old_win_y = self._desired_screen_pos.y() if self._desired_screen_pos is not None else self.y()
        old_win_h = self.height()
        old_win_w = self.width()
        self.setFixedSize(win_w, target_h)
        self.resize(win_w, target_h)
        point = (
            QPoint(int(x), int(y))
            if saved
            else QPoint(
                area.x() + (area.width() - self.width()) // 2,
                area.bottom() - self.height() - 42,
            )
        )
        placed = _clamp_point(point, self.width(), self.height(), area)
        self._desired_screen_pos = QPoint(placed)
        self.move(placed)
        self._sync_wayland_margins_for_pos(placed)
        self._sync_anim_timer_interval(placed)

        dy_win = float(placed.y() - old_win_y)
        if old_win_h > 0 and dy_win != 0.0:
            if in_trans:
                self.prev_upper_cy -= dy_win
                self.prev_lower_cy -= dy_win
            if self._pill_v_init:
                self.pill_top -= dy_win
                self.pill_top_from -= dy_win
                self.pill_bottom -= dy_win
                self.pill_bottom_from -= dy_win

        self._update_pill_goal(snap=not self.isVisible(), snap_width=(win_w != old_win_w))
        self._place_controls()
        self.update()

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

    def _optical_ink_bounds(self) -> tuple[float, float]:
        fm_m = QFontMetricsF(self.primary)
        top_ink = self.upper_y + max(0.0, fm_m.ascent() - fm_m.capHeight()) * 0.45
        if self._effective_dual():
            fm_s = QFontMetricsF(self.secondary)
            bot_ink = self.lower_y + self.sub_block_h - max(0.0, fm_s.descent() * 0.55)
        else:
            bot_ink = self.upper_y + self.main_block_h - max(0.0, fm_m.descent() * 0.55)
        return top_ink, bot_ink

    def _pill_target_bounds(self) -> tuple[float, float]:
        ink_top, ink_bot = self._optical_ink_bounds()
        top_hover = self._toolbar_top
        if self._custom_bar_h:
            avail_pad = min(ink_top - top_hover, (self.height() - 4.0) - ink_bot)
            sym_pad = max(6.0, min(22.0, avail_pad))
            top_rest = max(top_hover, ink_top - sym_pad)
            bottom = min(float(self.height() - 4.0), max(ink_bot + sym_pad, top_rest + 34.0))
            return top_rest, bottom
        sym_pad = max(12.0, min(18.0, (self.height() - 4.0) - ink_bot))
        top_rest = max(14.0, ink_top - sym_pad)
        bottom = min(float(self.height() - 3.0), ink_bot + sym_pad)
        return top_rest, bottom

    def _update_pill_goal(self, *, snap: bool = False, snap_width: bool = False) -> None:
        snap = snap or self._retro_mode
        goal = max(260.0, float(self.width()) - 8.0)
        now = time.monotonic()
        if snap or snap_width or abs(goal - self.pill_width_goal) < 0.5:
            if snap or snap_width:
                self.pill_width = self.pill_from = self.pill_width_goal = goal
            else:
                self.pill_width_goal = goal
        else:
            self.pill_from = self.pill_width
            self.pill_width_goal = goal
            self.pill_started = now

        top_goal, bot_goal = self._pill_target_bounds()
        if snap or not self._pill_v_init:
            self.pill_top = self.pill_top_from = self.pill_top_goal = top_goal
            self.pill_bottom = self.pill_bottom_from = self.pill_bottom_goal = bot_goal
            self._pill_v_init = True
        elif abs(top_goal - self.pill_top_goal) >= 0.5 or abs(bot_goal - self.pill_bottom_goal) >= 0.5:
            self.pill_top_from = self.pill_top
            self.pill_bottom_from = self.pill_bottom
            self.pill_top_goal = top_goal
            self.pill_bottom_goal = bot_goal
            self.pill_v_started = now

    def _pill_rect(self) -> QRectF:
        pw = max(240.0, min(float(self.width() - 8), self.pill_width))
        px = (self.width() - pw) * 0.5
        top_hover = self._toolbar_top
        if self._pill_v_init:
            top_rest, bottom = self.pill_top, self.pill_bottom
        else:
            top_rest, bottom = self._pill_target_bounds()
        top = top_rest + (top_hover - top_rest) * self.hover_alpha
        bottom = min(float(self.height() - 3.0), max(bottom, top + 32.0))
        return QRectF(px, top, pw, max(32.0, bottom - top))

    def _has_meta(self) -> bool:
        return bool(self._cur_title or self._cur_artist)

    def _place_controls(self) -> None:
        visible = self.hover and not self.locked
        rect = self._pill_rect()
        btn_w, btn_h, gap = 30, 24, 5
        total = len(self._buttons) * btn_w + (len(self._buttons) - 1) * gap
        show_meta = rect.width() >= 400.0 and self._has_meta()
        start_x = (
            round(rect.right() - 12.0 - total)
            if show_meta
            else round(rect.center().x() - total * 0.5)
        )
        y = self._toolbar_btn_y
        opacity = max(0.25, self.hover_alpha) * self.fade if visible else 0.0
        for i, btn in enumerate(self._buttons):
            btn.setGeometry(start_x + i * (btn_w + gap), y, btn_w, btn_h)
            btn.set_opacity(opacity)
            btn.setVisible(visible)

    # ------------------------------------------------------------------
    # Mouse, drag & double-tap unlock gesture isolation
    # ------------------------------------------------------------------

    def _trigger_double_tap_unlock(self) -> None:
        """Unlock bar while strictly suppressing any drag or position overwrite."""
        self._suppress_drag_until_release = True
        self._unlock_guard_until = time.monotonic() + _UNLOCK_DRAG_GUARD_SEC
        self._drag_origin = None
        self._drag_start_global = None
        self._drag_local_start = None
        self._system_move_active = False
        self._drag_moved = False
        self._last_locked_tap_ts = 0.0
        self._last_locked_tap_pos = None
        self.set_locked(False)
        self._unlock_toast_until = time.monotonic() + _UNLOCK_TOAST_DURATION_SEC
        self.lock_toggled.emit(False)
        if self.isVisible():
            self._tick()

    def enterEvent(self, event: Any) -> None:
        if not self.locked:
            self.hover = True
            self.hover_target = 1.0
            self.last_frame_ts = time.monotonic()
            self._update_pill_goal(snap=False)
            self._place_controls()
            self._tick()
        super().enterEvent(event)

    def leaveEvent(self, event: Any) -> None:
        if self._drag_origin is None:
            self.hover = False
            self.hover_target = 0.0
            self.last_frame_ts = time.monotonic()
            self._update_pill_goal(snap=False)
            self._place_controls()
            self._tick()
        super().leaveEvent(event)

    def mouseDoubleClickEvent(self, event: Any) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.locked and self._double_tap_unlock:
            self._trigger_double_tap_unlock()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def mousePressEvent(self, event: Any) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return

        now = time.monotonic()
        gpos = _event_global_point(event)

        if self.locked:
            if self._double_tap_unlock:
                if (
                    self._last_locked_tap_pos is not None
                    and (now - self._last_locked_tap_ts) <= _DOUBLE_TAP_WINDOW_SEC
                    and (gpos - self._last_locked_tap_pos).manhattanLength() <= _DOUBLE_TAP_MAX_DIST_PX
                ):
                    self._trigger_double_tap_unlock()
                    event.accept()
                    return
                self._last_locked_tap_ts = now
                self._last_locked_tap_pos = gpos
            event.accept()
            return

        # Gesture isolation: never start a drag right after double-tap/tray unlock
        if self._suppress_drag_until_release or now < self._unlock_guard_until:
            self._drag_origin = None
            self._drag_start_global = None
            self._drag_local_start = None
            self._system_move_active = False
            self._drag_moved = False
            event.accept()
            return

        cur_pos = (
            self._desired_screen_pos
            if (self._is_wayland_qpa() and self._desired_screen_pos is not None)
            else self.pos()
        )
        self._drag_origin = gpos - cur_pos
        self._drag_start_global = gpos
        self._drag_local_start = _event_local_point(event)
        self._system_move_active = False
        self._drag_moved = False
        event.accept()

    def mouseMoveEvent(self, event: Any) -> None:
        if (
            self.locked
            or self._suppress_drag_until_release
            or time.monotonic() < self._unlock_guard_until
            or self._drag_origin is None
            or self._drag_start_global is None
        ):
            super().mouseMoveEvent(event)
            return

        gpos = _event_global_point(event)
        cur_local = _event_local_point(event)
        if not self._drag_moved:
            if self._is_wayland_qpa() and self._drag_local_start is not None:
                dist = (cur_local - self._drag_local_start).manhattanLength()
            else:
                dist = (gpos - self._drag_start_global).manhattanLength()
            if dist < _DRAG_THRESHOLD_PX:
                return
            self._drag_moved = True

        if self._is_wayland_qpa():
            if self._is_wayland_layer_shell():
                # Case 1: Native Wayland wlr-layer-shell drag via local delta + output margins
                if self._drag_local_start is None:
                    self._drag_local_start = cur_local
                    event.accept()
                    return
                delta = cur_local - self._drag_local_start
                if delta.isNull():
                    event.accept()
                    return
                base_pos = self._desired_screen_pos if self._desired_screen_pos is not None else self.pos()
                target = _clamp_point(
                    base_pos + delta,
                    self.width(),
                    self.height(),
                    _screen_available_bounds(base_pos),
                )
                self._desired_screen_pos = QPoint(target)
                self.move(target)
                self._sync_wayland_margins_for_pos(target)
                event.accept()
                return

            # Case 2: Pure Wayland fallback (without layer-shell) -> delegate to compositor move
            if not self._system_move_active:
                handle = self.windowHandle()
                if handle is not None and hasattr(handle, "startSystemMove"):
                    try:
                        if handle.startSystemMove():
                            self._system_move_active = True
                            event.accept()
                            return
                    except Exception:
                        pass
            event.accept()
            return

        # Case 3: X11 / XWayland (xcb) / Windows — standard global-coordinate drag
        target = _clamp_point(
            gpos - self._drag_origin,
            self.width(),
            self.height(),
            _screen_available_bounds(gpos),
        )
        self._desired_screen_pos = QPoint(target)
        self.move(target)
        event.accept()

    def mouseReleaseEvent(self, event: Any) -> None:
        if self._suppress_drag_until_release:
            # Consume the release of the double-tap unlock gesture without moving/saving
            self._suppress_drag_until_release = False
            self._drag_origin = None
            self._drag_start_global = None
            self._drag_local_start = None
            self._system_move_active = False
            self._drag_moved = False
            event.accept()
            return

        was_dragged = (
            self._drag_moved
            and not self._system_move_active
            and not self.locked
            and time.monotonic() >= self._unlock_guard_until
        )
        self._drag_origin = None
        self._drag_start_global = None
        self._drag_local_start = None
        self._system_move_active = False
        self._drag_moved = False
        if was_dragged:
            if self._is_wayland_qpa() and self._desired_screen_pos is not None:
                nx, ny = self._desired_screen_pos.x(), self._desired_screen_pos.y()
            else:
                nx, ny = self.x(), self.y()
            self._cfg["x"] = nx
            self._cfg["y"] = ny
            self._last_applied_x = nx
            self.position_changed.emit(nx, ny)
        super().mouseReleaseEvent(event)

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        self._tick()

    def hideEvent(self, event: Any) -> None:
        self._anim_timer.stop()
        self._drag_origin = None
        self._drag_start_global = None
        self._drag_local_start = None
        self._system_move_active = False
        self._drag_moved = False
        self._suppress_drag_until_release = False
        self.hover = False
        self.hover_alpha = 0.0
        self.hover_target = 0.0
        self._place_controls()
        super().hideEvent(event)

    # ------------------------------------------------------------------
    # Animation loop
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

        if self._retro_mode:
            self.transition = "none"
            self.display_progress = self.target_progress
            self.hover_alpha = self.hover_target
            self.pill_width = self.pill_width_goal
            self.pill_top = self.pill_top_goal
            self.pill_bottom = self.pill_bottom_goal
            self._place_controls()
            if now < self._unlock_toast_until:
                self._retro_toast_timer.start(math.ceil((self._unlock_toast_until - now) * 1000) + 1)
            self._schedule(False)
            return

        if abs(self.display_progress - self.target_progress) > 0.002:
            self.display_progress += (self.target_progress - self.display_progress) * (
                1.0 - math.exp(-22.0 * dt)
            )
            if abs(self.display_progress - self.target_progress) <= 0.002:
                self.display_progress = self.target_progress
        else:
            self.display_progress = self.target_progress

        if abs(self.hover_alpha - self.hover_target) > 0.005:
            step = (dt / 0.16) if dt > 0.0 else 1.0
            if self.hover_alpha < self.hover_target:
                self.hover_alpha = min(self.hover_target, self.hover_alpha + step)
            else:
                self.hover_alpha = max(self.hover_target, self.hover_alpha - step)
        else:
            self.hover_alpha = self.hover_target

        if abs(self.pill_width - self.pill_width_goal) > 0.5:
            u = max(0.0, now - self.pill_started) * 20.0
            if u >= 8.0:
                self.pill_width = self.pill_width_goal
            else:
                self.pill_width = self.pill_width_goal + (
                    self.pill_from - self.pill_width_goal
                ) * (1.0 + u) * math.exp(-u)
        else:
            self.pill_width = self.pill_width_goal

        if (
            abs(self.pill_top - self.pill_top_goal) > 0.5
            or abs(self.pill_bottom - self.pill_bottom_goal) > 0.5
        ):
            uv = max(0.0, now - self.pill_v_started) * 20.0
            if uv >= 8.0:
                self.pill_top = self.pill_top_goal
                self.pill_bottom = self.pill_bottom_goal
            else:
                decay = (1.0 + uv) * math.exp(-uv)
                self.pill_top = self.pill_top_goal + (self.pill_top_from - self.pill_top_goal) * decay
                self.pill_bottom = (
                    self.pill_bottom_goal + (self.pill_bottom_from - self.pill_bottom_goal) * decay
                )
        else:
            self.pill_top = self.pill_top_goal
            self.pill_bottom = self.pill_bottom_goal

        if self.hover and not self.locked:
            self._place_controls()

        in_trans = (
            self.transition != "none"
            and self.trans_dur > 0.0
            and (now - self.changed_at) < self.trans_dur
        )
        if not in_trans and self.transition != "none":
            self.transition = "none"
            self.prev_main = ""
            self.prev_sub = ""
            if self._pending_shrink_after_trans:
                self._pending_shrink_after_trans = False
                self._place()

        toast_active = now < self._unlock_toast_until
        need_anim = (
            self._fade_anim_active
            or in_trans
            or toast_active
            or abs(self.display_progress - self.target_progress) > 0.002
            or abs(self.hover_alpha - self.hover_target) > 0.005
            or abs(self.pill_width - self.pill_width_goal) > 0.5
            or abs(self.pill_top - self.pill_top_goal) > 0.5
            or abs(self.pill_bottom - self.pill_bottom_goal) > 0.5
        )
        self._schedule(need_anim)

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

    def _draw_glass_card(self, p: QPainter, rect: QRectF, alpha_scale: float = 1.0) -> None:
        if alpha_scale <= 0.005:
            return
        p.save()
        p.setOpacity(self.fade * alpha_scale)
        if self._retro_mode:
            p.setBrush(QColor(14, 15, 22, 232))
            p.setPen(QPen(QColor(255, 255, 255, 52), 1.0))
            p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 19.5, 19.5)
            p.restore()
            return
        hi = self._accent_color()
        path = QPainterPath()
        path.addRoundedRect(rect, 20.0, 20.0)
        bg = QLinearGradient(rect.left(), rect.top(), rect.left(), rect.bottom())
        bg.setColorAt(0.0, QColor(14, 15, 22, round(212 + 20 * self.hover_alpha)))
        bg.setColorAt(1.0, QColor(10, 11, 18, round(228 + 16 * self.hover_alpha)))
        p.fillPath(path, bg)

        p.save()
        p.setClipPath(path)
        glow_r = max(rect.width() * 0.56, 160.0)
        glow = QRadialGradient(rect.center().x(), rect.top() + rect.height() * 0.35, glow_r)
        glow.setColorAt(0.0, QColor(hi.red(), hi.green(), hi.blue(), 28))
        glow.setColorAt(0.65, QColor(hi.red(), hi.green(), hi.blue(), 8))
        glow.setColorAt(1.0, QColor(hi.red(), hi.green(), hi.blue(), 0))
        p.fillRect(rect, glow)

        p.setPen(QPen(QColor(255, 255, 255, round(20 + 18 * self.hover_alpha)), 1.0))
        p.drawLine(
            QPointF(rect.left() + 20.0, rect.top() + 1.0),
            QPointF(rect.right() - 20.0, rect.top() + 1.0),
        )
        if self.hover_alpha > 0.05 and not self.locked and not self._hover_dims_lyric:
            div_y = self._toolbar_btn_y + 29.0
            if div_y < self.upper_y - 2.0:
                p.setPen(QPen(QColor(255, 255, 255, round(20 * self.hover_alpha)), 1.0))
                p.drawLine(QPointF(rect.left() + 14.0, div_y), QPointF(rect.right() - 14.0, div_y))
        p.restore()

        p.setPen(QPen(QColor(255, 255, 255, round(36 + 24 * self.hover_alpha)), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 19.5, 19.5)
        p.restore()

    def _draw_backdrop(self, p: QPainter, rect: QRectF) -> None:
        mode = str(self._cfg.get("backdrop") or "glass")
        if self._retro_mode or mode == "glass":
            self._draw_glass_card(p, rect, 1.0)
            return
        if mode == "glow":
            p.save()
            cx = self.width() * 0.5
            cy = (self.upper_y + self.content_bottom) * 0.5
            rx = min(self.width() * 0.5 - 2.0, max(rect.width() * 0.58, 210.0))
            ry = min(
                max(10.0, cy - 2.0),
                max(10.0, self.height() - cy - 2.0),
                max((self.content_bottom - self.upper_y) * 0.68 + 16.0, 42.0),
            )
            p.translate(cx, cy)
            p.scale(1.0, max(0.1, ry) / max(1.0, rx))
            grad = QRadialGradient(0.0, 0.0, rx)
            grad.setColorAt(0.0, QColor(10, 11, 16, 152))
            grad.setColorAt(0.46, QColor(10, 11, 16, 112))
            grad.setColorAt(0.78, QColor(10, 11, 16, 32))
            grad.setColorAt(1.0, QColor(10, 11, 16, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(grad)
            p.drawEllipse(QPointF(0.0, 0.0), rx, rx)
            p.restore()
        if self.hover_alpha > 0.01 and not self.locked:
            self._draw_glass_card(p, rect, self.hover_alpha)

    def _draw_hover_meta(self, p: QPainter, rect: QRectF) -> None:
        if self.hover_alpha <= 0.02 or self.locked or rect.width() < 400.0 or not self._has_meta():
            return
        meta = " · ".join(filter(None, (self._cur_title, self._cur_artist)))
        if not meta:
            return
        btn_total = len(self._buttons) * 30 + (len(self._buttons) - 1) * 5
        left = rect.left() + 14.0
        max_right = rect.right() - 12.0 - btn_total - 10.0
        if max_right - left < 60.0:
            return
        p.save()
        p.setOpacity(self.fade * self.hover_alpha)
        meta_y = self._toolbar_btn_y + 3.0
        box = QRectF(left, meta_y, 18.0, 18.0)
        shape = QPainterPath()
        shape.addRoundedRect(box, 4.0, 4.0)
        pix = self._cover_pixmap
        hi = self._accent_color()
        if isinstance(pix, QPixmap) and not pix.isNull():
            side = min(pix.width(), pix.height())
            p.save()
            p.setClipPath(shape)
            p.drawPixmap(
                box,
                pix,
                QRectF((pix.width() - side) * 0.5, (pix.height() - side) * 0.5, side, side),
            )
            p.restore()
        else:
            p.fillPath(shape, QColor(34, 36, 48, 220))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(hi)
            p.drawEllipse(box.center(), 4.2, 4.2)
            p.setBrush(QColor("#111219"))
            p.drawEllipse(box.center(), 1.5, 1.5)
        font = QFont(_default_ui_font_family())
        font.setPixelSize(12)
        _apply_font_quality(font)
        fm = QFontMetricsF(font)
        text_x = left + 24.0
        room = max(1.0, max_right - text_x)
        elided = fm.elidedText(meta, Qt.TextElideMode.ElideRight, room)
        p.setFont(font)
        p.setPen(QColor(232, 236, 248, 215))
        p.drawText(QPointF(text_x, meta_y + 9.0 + (fm.ascent() - fm.descent()) * 0.5), elided)
        p.restore()

    def _draw_unlock_toast(self, p: QPainter, rect: QRectF, now: float) -> None:
        if now >= self._unlock_toast_until:
            return
        rem = self._unlock_toast_until - now
        alpha = _clamp01(rem / 0.30) if rem < 0.30 else 1.0
        hi = self._accent_color()
        p.save()
        p.setOpacity(self.fade * alpha)
        p.setPen(QPen(QColor(hi.red(), hi.green(), hi.blue(), round(160 * alpha)), 1.5))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect.adjusted(1.0, 1.0, -1.0, -1.0), 19.0, 19.0)
        p.restore()

    def _draw_retro_text(
        self, p: QPainter, text: str, font: QFont, baseline: float, color: QColor, highlight: bool,
    ) -> None:
        p.setFont(font)
        p.setPen(QColor(0, 0, 0, 190))
        p.drawText(QPointF(1.0, baseline + 1.0), text)
        p.setPen(self._accent_color() if highlight else color)
        p.drawText(QPointF(0.0, baseline), text)

    def _draw_styled_path(self, p: QPainter, path: QPainterPath, stroke_w: float, fill_brush: QBrush) -> None:
        wide_col = QColor(8, 9, 14, 34)
        near_col = QColor(8, 9, 14, 72)
        wide_path = path.translated(0.0, 2.2)
        p.strokePath(
            wide_path,
            QPen(wide_col, stroke_w + 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin),
        )
        p.fillPath(wide_path, wide_col)
        near_path = path.translated(0.0, 1.4)
        p.strokePath(
            near_path,
            QPen(near_col, stroke_w + 1.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin),
        )
        p.fillPath(near_path, near_col)
        p.strokePath(
            path,
            QPen(QColor(10, 11, 16, 175), stroke_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin),
        )
        p.fillPath(path, fill_brush)

    def _main_fill_brush(
        self,
        text: str,
        fm: QFontMetricsF,
        advance: float,
        progress: float,
        base_color: QColor,
        precise: bool = False,
    ) -> QBrush:
        if not bool(self._cfg.get("karaoke_sweep", True)):
            return QBrush(base_color)
        hi = self._accent_color()
        prog = _clamp01(progress)
        if prog <= 0.001:
            return QBrush(base_color)
        if prog >= 0.999:
            grad = QLinearGradient(0.0, 0.0, 0.0, fm.height())
            grad.setColorAt(0.0, _lighten_color(hi, 0.24))
            grad.setColorAt(1.0, hi)
            return QBrush(grad)
        boundary = advance * prog
        if precise and text and 0.0 < prog < 1.0:
            cursor = prog * len(text)
            i = int(cursor)
            cache = self.char_edges if text == self._cur_main else {}
            for j in (i, i + 1):
                if j not in cache:
                    cache[j] = fm.horizontalAdvance(text[:j])
            boundary = cache[i] + (cursor - i) * (cache[i + 1] - cache[i])
        w = 9.0
        edge = -w + (advance + 2.0 * w) * (boundary / max(1.0, advance))
        grad = QLinearGradient(edge - w, 0.0, edge + w, 0.0)
        grad.setColorAt(0.0, _lighten_color(hi, 0.14))
        grad.setColorAt(0.32, _lighten_color(hi, 0.24))
        grad.setColorAt(1.0, base_color)
        return QBrush(grad)

    def _draw_line(
        self,
        p: QPainter,
        text: str,
        font: QFont,
        cy: float,
        *,
        alpha: float = 1.0,
        offset_x: float = 0.0,
        offset_y: float = 0.0,
        scale: float = 1.0,
        main: bool = False,
        progress: float = 0.0,
        base_color: QColor | None = None,
        reveal: float = 1.0,
        precise: bool = False,
    ) -> None:
        if not text or alpha <= 0.005:
            return
        block = self._fit_bar_block(text, font, max_lines=2)
        lines: list[str] = block["lines"]
        if not lines:
            return
        used_font: QFont = block["font"]
        fm: QFontMetricsF = block["fm"]
        widths: list[float] = block["widths"]
        line_h: int = block["line_h"]
        sub_gap: int = block["sub_gap"]
        block_h: int = block["block_h"]
        backdrop = str(self._cfg.get("backdrop") or "glass")
        stroke_w = (1.3 if backdrop == "glass" else 2.0) * (1.0 if main else 0.84)
        base_col = base_color if base_color is not None else (
            self._primary_text_color() if main else QColor("#EBEFF8")
        )
        room = max(60.0, float(self.width()) - 56.0)
        inset = (self.width() - room) * 0.5
        prog = _clamp01(progress)

        p.save()
        p.setOpacity(self.fade * _clamp01(alpha))
        if not self._retro_mode and block["pan"] and len(lines) == 1:
            shown = lines[0]
            advance = widths[0]
            overflow = max(0.0, advance - room)
            boundary = advance * prog
            shift = min(overflow, max(0.0, boundary - room * 0.5))
            p.setClipRect(QRectF(inset, 0.0, room, float(self.height())))
            p.translate(inset - shift + offset_x, cy + offset_y)
            if scale != 1.0:
                p.scale(scale, scale)
            p.translate(0.0, -fm.height() * 0.5)

            path = QPainterPath()
            path.addText(0.0, fm.ascent(), used_font, shown)
            fill_brush = (
                self._main_fill_brush(shown, fm, advance, prog, base_col, precise)
                if main
                else QBrush(base_col)
            )
            self._draw_styled_path(p, path, stroke_w, fill_brush)
            p.restore()

            if overflow > 0.0 and backdrop == "glass":
                mask_w = min(18.0, room * 0.12)
                pill = self._pill_rect()
                bg_col = QColor(12, 13, 20, round(220 * _clamp01(alpha)))
                p.save()
                if shift > 0.5:
                    lg = QLinearGradient(inset, 0.0, inset + mask_w, 0.0)
                    lg.setColorAt(0.0, bg_col)
                    lg.setColorAt(1.0, QColor(12, 13, 20, 0))
                    p.fillRect(
                        QRectF(inset, max(pill.top() + 2.0, cy - line_h * 0.65), mask_w, line_h * 1.3),
                        lg,
                    )
                if overflow - shift > 0.5:
                    rx = inset + room - mask_w
                    rg = QLinearGradient(rx, 0.0, rx + mask_w, 0.0)
                    rg.setColorAt(0.0, QColor(12, 13, 20, 0))
                    rg.setColorAt(1.0, bg_col)
                    p.fillRect(
                        QRectF(rx, max(pill.top() + 2.0, cy - line_h * 0.65), mask_w, line_h * 1.3),
                        rg,
                    )
                p.restore()
            return

        moving = abs(offset_x) > 0.01 or abs(offset_y) > 0.01 or abs(scale - 1.0) > 0.001
        tx = self.width() * 0.5 + offset_x if moving else float(round(self.width() * 0.5))
        ty = cy + offset_y if moving else float(round(cy))
        p.translate(tx, ty)
        if scale != 1.0:
            p.scale(scale, scale)

        total_w = max(1.0, sum(widths))
        total_chars = max(1, sum(len(ln) for ln in lines))
        cursor_chars = _clamp01(reveal) * total_chars if (main and reveal < 0.999) else float(total_chars)
        acc_w = 0.0
        acc_chars = 0
        top_y = -block_h * 0.5

        for idx, (ln, lw) in enumerate(zip(lines, widths)):
            sub_y = top_y + idx * (line_h + sub_gap)
            sub_prog = _clamp01((prog * total_w - acc_w) / max(1.0, lw)) if main else 0.0
            ln_len = len(ln)
            sub_precise = precise and len(lines) == 1

            p.save()
            dx_ln = -lw * 0.5 if moving else float(round(-lw * 0.5))
            dy_ln = sub_y if moving else float(round(sub_y))
            p.translate(dx_ln, dy_ln)
            if self._retro_mode:
                if lw > room:
                    # Fit long lines in the static frame instead of panning through them.
                    p.translate((lw - room) * 0.5, 0.0)
                    p.scale(room / lw, 1.0)
                self._draw_retro_text(p, ln, used_font, fm.ascent(), base_col, main and prog > 0.001)
            elif main and reveal < 0.999:
                rem = cursor_chars - acc_chars
                if rem <= 0.0:
                    p.restore()
                    acc_w += lw
                    acc_chars += ln_len
                    continue
                fill_brush = self._main_fill_brush(ln, fm, lw, sub_prog, base_col, sub_precise)
                if rem >= ln_len:
                    path = QPainterPath()
                    path.addText(0.0, fm.ascent(), used_font, ln)
                    self._draw_styled_path(p, path, stroke_w, fill_brush)
                else:
                    full_count = min(ln_len, int(math.floor(rem)))
                    head_t = rem - full_count
                    if full_count > 0:
                        prefix_path = QPainterPath()
                        prefix_path.addText(0.0, fm.ascent(), used_font, ln[:full_count])
                        self._draw_styled_path(p, prefix_path, stroke_w, fill_brush)
                    prefix_w = fm.horizontalAdvance(ln[:full_count]) if full_count > 0 else 0.0
                    caret_x = prefix_w
                    if full_count < ln_len and head_t > 0.01:
                        ch = ln[full_count]
                        head_a = _ease_out_cubic(head_t)
                        caret_x = prefix_w + fm.horizontalAdvance(ch) * head_a
                        p.save()
                        p.setOpacity(self.fade * _clamp01(alpha) * head_a)
                        ch_path = QPainterPath()
                        ch_path.addText(prefix_w, fm.ascent(), used_font, ch)
                        self._draw_styled_path(p, ch_path, stroke_w, fill_brush)
                        p.restore()
                    caret_alpha = _clamp01((1.0 - reveal) / 0.10) if reveal > 0.90 else 1.0
                    if caret_alpha > 0.02:
                        hi = self._accent_color()
                        hi.setAlpha(round(235 * caret_alpha))
                        caret_h = fm.height() * 0.74
                        caret_y = (fm.height() - caret_h) * 0.5
                        p.setPen(Qt.PenStyle.NoPen)
                        p.setBrush(hi)
                        p.drawRoundedRect(QRectF(caret_x + 1.5, caret_y, 2.5, caret_h), 1.25, 1.25)
            else:
                path = QPainterPath()
                path.addText(0.0, fm.ascent(), used_font, ln)
                fill_brush = (
                    self._main_fill_brush(ln, fm, lw, sub_prog, base_col, sub_precise)
                    if main
                    else QBrush(base_col)
                )
                self._draw_styled_path(p, path, stroke_w, fill_brush)
            p.restore()
            acc_w += lw
            acc_chars += ln_len
        p.restore()

    def _paint(self, p: QPainter) -> None:
        now = time.monotonic()
        rect = self._pill_rect()
        self._draw_backdrop(p, rect)
        self._draw_hover_meta(p, rect)
        self._draw_unlock_toast(p, rect, now)

        cur_main = self._cur_main
        cur_sub = self._cur_sub if self._effective_dual() else ""
        dual = self._effective_dual()
        lyric_vis = (
            (1.0 - 0.35 * self.hover_alpha)
            if (self._hover_dims_lyric and not self.locked)
            else 1.0
        )

        upper_cy = self.upper_y + self.main_block_h * 0.5
        lower_cy = self.lower_y + self.sub_block_h * 0.5
        travel = (lower_cy - upper_cy) if dual else max(28.0, self.main_block_h * 0.90)
        slide_px = min(72.0, max(36.0, travel * 1.4))

        if self.transition != "none" and self.trans_dur > 0.0:
            t = self.phase = _clamp01((now - self.changed_at) / self.trans_dur)
        else:
            t = self.phase = 1.0
        kind = self.transition if t < 1.0 else "none"
        sample = _sample_bar_motion(kind, self.motion, t, travel, slide_px)

        trans_col = QColor(235, 238, 248, 215)
        preview_col = QColor(205, 210, 224, 175)
        cur_sub_col = trans_col if self._cur_is_translation else preview_col
        prev_sub_col = trans_col if self.prev_is_translation else preview_col
        main_base = self._primary_text_color()

        out_upper_cy = self.prev_upper_cy if kind != "none" else upper_cy
        out_lower_cy = self.prev_lower_cy if kind != "none" else lower_cy

        if sample["out_main_alpha"] > 0.005 and self.prev_main:
            self._draw_line(
                p,
                self.prev_main,
                self.primary,
                out_upper_cy,
                alpha=sample["out_main_alpha"] * lyric_vis,
                offset_x=sample["out_main_x"],
                offset_y=sample["out_main_y"],
                scale=sample["out_main_scale"],
                main=True,
                progress=self.prev_progress,
                base_color=main_base,
            )
        if dual and sample["out_sub_alpha"] > 0.005 and self.prev_sub:
            self._draw_line(
                p,
                self.prev_sub,
                self.secondary,
                out_lower_cy,
                alpha=sample["out_sub_alpha"] * lyric_vis,
                offset_x=sample["out_sub_x"],
                offset_y=sample["out_sub_y"],
                scale=sample["out_sub_scale"],
                main=False,
                base_color=prev_sub_col,
            )

        if kind == "promote" and dual:
            promo = sample["in_main_promo"]
            sub_ratio = self.secondary.pointSizeF() / max(1.0, self.primary.pointSizeF())
            cy = out_lower_cy + (upper_cy - out_lower_cy) * promo
            scale = max(0.5, sub_ratio + (1.0 - sub_ratio) * promo)
            color = _blend_color(preview_col, main_base, _clamp01(promo))
            self._draw_line(
                p,
                cur_main,
                self.primary,
                cy,
                alpha=sample["in_main_alpha"] * lyric_vis,
                offset_x=sample["in_main_x"],
                offset_y=sample["in_main_y"],
                scale=scale * sample["in_main_scale"],
                main=True,
                progress=self.display_progress,
                base_color=color,
                reveal=sample["in_main_reveal"],
                precise=self._cur_precise,
            )
        else:
            self._draw_line(
                p,
                cur_main,
                self.primary,
                upper_cy,
                alpha=sample["in_main_alpha"] * lyric_vis,
                offset_x=sample["in_main_x"],
                offset_y=sample["in_main_y"],
                scale=sample["in_main_scale"],
                main=True,
                progress=self.display_progress,
                base_color=main_base,
                reveal=sample["in_main_reveal"],
                precise=self._cur_precise,
            )

        if dual and cur_sub:
            self._draw_line(
                p,
                cur_sub,
                self.secondary,
                lower_cy,
                alpha=sample["in_sub_alpha"] * lyric_vis,
                offset_x=sample["in_sub_x"],
                offset_y=sample["in_sub_y"],
                scale=sample["in_sub_scale"],
                main=False,
                base_color=cur_sub_col,
            )
