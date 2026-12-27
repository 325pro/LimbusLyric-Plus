"""Compact danmaku-style Display Area configuration card with interactive mini-monitor preview."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPen,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..config import DEFAULT_FOCUS_AREA, FOCUS_AREA_KEYS, normalize_focus_rect
from ..models import DisplayAreaAnchor, DisplayAreaConfig, ThemePalette
from .theme import DEFAULT_THEME_ID, THEME_PRESETS

MIN_PERCENT = 20
MAX_PERCENT = 100
PERCENT_STEP = 5
MIN_WIDTH_FRAC = 0.30
MIN_HEIGHT_FRAC = 0.20

DISPLAY_AREA_PRESETS: tuple[tuple[int, str, str], ...] = (
    (25, "1/4 屏", "25%"),
    (50, "半屏", "50%"),
    (75, "3/4 屏", "75%"),
    (100, "全屏", "100%"),
)


def _enforce_span(lo: float, hi: float, min_span: float) -> tuple[float, float]:
    span = max(0.0, min(1.0, float(min_span)))
    a = max(0.0, min(1.0, float(lo)))
    b = max(0.0, min(1.0, float(hi)))
    if a > b:
        a, b = b, a
    if b - a < span:
        center = (a + b) * 0.5
        a = max(0.0, min(1.0 - span, center - span * 0.5))
        b = min(1.0, a + span)
        if b - a < span:
            a = max(0.0, b - span)
    return max(0.0, min(1.0, a)), max(0.0, min(1.0, b))


def sanitize_custom_area(left: float, top: float, right: float, bottom: float) -> tuple[float, float, float, float]:
    """Clamp and enforce minimum width/height spans on normalized [0, 1] custom bounds."""
    rl = left if math.isfinite(left) else 0.0
    rr = right if math.isfinite(right) else 1.0
    rt = top if math.isfinite(top) else 0.0
    rb = bottom if math.isfinite(bottom) else 1.0
    l, r = _enforce_span(min(rl, rr), max(rl, rr), MIN_WIDTH_FRAC)
    t, b = _enforce_span(min(rt, rb), max(rt, rb), MIN_HEIGHT_FRAC)
    return l, t, r, b


def resolve_normalized_area(area: DisplayAreaConfig) -> tuple[float, float, float, float]:
    """Return normalized (left, top, right, bottom) bounds in [0.0, 1.0]."""
    if area.anchor == DisplayAreaAnchor.CUSTOM:
        return sanitize_custom_area(area.left, area.top, area.right, area.bottom)
    pct = max(MIN_PERCENT, min(MAX_PERCENT, int(area.percent)))
    frac = pct / 100.0
    if area.anchor == DisplayAreaAnchor.TOP:
        return 0.0, 0.0, 1.0, frac
    if area.anchor == DisplayAreaAnchor.BOTTOM:
        return 0.0, 1.0 - frac, 1.0, 1.0
    pad = (1.0 - frac) * 0.5
    return 0.0, pad, 1.0, 1.0 - pad


def format_area_badge(area: DisplayAreaConfig) -> str:
    """Compact pill label matching Android v1.6.3/v1.7.1 DisplayAreaMath.shortBadge."""
    if area.anchor == DisplayAreaAnchor.CUSTOM:
        l, t, r, b = resolve_normalized_area(area)
        if l > 0.005 or r < 0.995:
            return f"自定义 {round((r - l) * 100)}%×{round((b - t) * 100)}%"
        return f"自定义 {round(t * 100)}%–{round(b * 100)}%"
    pct = max(MIN_PERCENT, min(MAX_PERCENT, int(area.percent)))
    if pct >= 100:
        return "全屏 100%"
    return f"{area.anchor.short_label} {pct}%"


def format_area_summary(area: DisplayAreaConfig, safe_margin_pct: int = 0) -> str:
    """Concise single-line effective range summary honestly reflecting safe margin."""
    l, t, r, b = resolve_normalized_area(area)
    m = max(0, min(15, int(safe_margin_pct))) / 100.0
    span = max(0.1, 1.0 - 2.0 * m)
    el = round((m + l * span) * 100)
    er = round((m + r * span) * 100)
    et = round((m + t * span) * 100)
    eb = round((m + b * span) * 100)
    base = f"实际范围：横向 {el}%–{er}% · 纵向 {et}%–{eb}%"
    if m > 0:
        return f"{base}（含 {round(m * 100)}% 安全边距）"
    return base


class _DualRangeSlider(QWidget):
    """Smooth dark-glass two-thumb range slider enforcing a minimum percentage span."""

    range_changed = Signal(int, int)
    interaction_finished = Signal()

    def __init__(
        self,
        *,
        minimum: int = 0,
        maximum: int = 100,
        min_span: int = 20,
        low: int = 0,
        high: int = 100,
        palette: ThemePalette | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._min = int(minimum)
        self._max = int(maximum)
        self._min_span = max(1, int(min_span))
        self._low = max(self._min, min(self._max - self._min_span, int(low)))
        self._high = max(self._low + self._min_span, min(self._max, int(high)))
        self._palette = palette or THEME_PRESETS[DEFAULT_THEME_ID]
        self._active_handle: str | None = None
        self._hover_handle: str | None = None
        self.setMinimumHeight(24)
        self.setMaximumHeight(26)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.update()

    def values(self) -> tuple[int, int]:
        return self._low, self._high

    def set_values(self, low: int, high: int, emit: bool = False) -> None:
        lo = max(self._min, min(self._max, int(low)))
        hi = max(self._min, min(self._max, int(high)))
        if lo > hi:
            lo, hi = hi, lo
        if hi - lo < self._min_span:
            hi = min(self._max, lo + self._min_span)
            lo = max(self._min, hi - self._min_span)
        changed = (lo != self._low) or (hi != self._high)
        self._low, self._high = lo, hi
        self.update()
        if emit and changed:
            self.range_changed.emit(self._low, self._high)

    def _track_bounds(self) -> tuple[float, float]:
        pad = 10.0
        return pad, max(pad + 1.0, self.width() - pad)

    def _value_to_x(self, val: int) -> float:
        left, right = self._track_bounds()
        span = max(1, self._max - self._min)
        return left + ((val - self._min) / span) * (right - left)

    def _x_to_value(self, x: float) -> int:
        left, right = self._track_bounds()
        frac = max(0.0, min(1.0, (x - left) / max(1.0, right - left)))
        return round(self._min + frac * (self._max - self._min))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        x = event.position().x()
        lx = self._value_to_x(self._low)
        hx = self._value_to_x(self._high)
        self._active_handle = "low" if abs(x - lx) <= abs(x - hx) else "high"
        self._update_from_x(x)
        event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        x = event.position().x()
        if self._active_handle is not None:
            self._update_from_x(x)
            event.accept()
            return
        lx = self._value_to_x(self._low)
        hx = self._value_to_x(self._high)
        hover = "low" if abs(x - lx) <= 12 else ("high" if abs(x - hx) <= 12 else None)
        if hover != self._hover_handle:
            self._hover_handle = hover
            self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._active_handle is not None:
            self._active_handle = None
            self.update()
            self.interaction_finished.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event) -> None:
        if self._hover_handle is not None:
            self._hover_handle = None
            self.update()
        super().leaveEvent(event)

    def _update_from_x(self, x: float) -> None:
        v = self._x_to_value(x)
        lo, hi = self._low, self._high
        if self._active_handle == "low":
            lo = min(v, self._max - self._min_span)
            if hi - lo < self._min_span:
                hi = min(self._max, lo + self._min_span)
        elif self._active_handle == "high":
            hi = max(v, self._min + self._min_span)
            if hi - lo < self._min_span:
                lo = max(self._min, hi - self._min_span)
        lo = max(self._min, min(self._max - self._min_span, lo))
        hi = max(lo + self._min_span, min(self._max, hi))
        if lo != self._low or hi != self._high:
            self._low, self._high = lo, hi
            self.update()
            self.range_changed.emit(self._low, self._high)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        left, right = self._track_bounds()
        cy = self.height() * 0.5
        track_h = 5.0

        bg_color = QColor(self._palette.text_primary)
        bg_color.setAlpha(44)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(bg_color)
        painter.drawRoundedRect(QRectF(left, cy - track_h * 0.5, right - left, track_h), 2.5, 2.5)

        lx = self._value_to_x(self._low)
        hx = self._value_to_x(self._high)
        accent = QColor(self._palette.accent)
        painter.setBrush(accent)
        painter.drawRoundedRect(QRectF(lx, cy - track_h * 0.5, max(2.0, hx - lx), track_h), 2.5, 2.5)

        for key, tx in (("low", lx), ("high", hx)):
            active = self._active_handle == key or self._hover_handle == key
            r = 7.0 if active else 6.0
            if active:
                glow = QColor(accent)
                glow.setAlpha(72)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(glow)
                painter.drawEllipse(QPointF(tx, cy), r + 3.0, r + 3.0)
            painter.setBrush(QColor(self._palette.text_primary if not active else self._palette.accent))
            painter.setPen(QPen(QColor(self._palette.accent if not active else self._palette.text_primary), 1.8))
            painter.drawEllipse(QPointF(tx, cy), r, r)
        painter.end()


class _MiniScreenPreview(QWidget):
    """Compact interactive miniature desktop monitor previewing the active safe zone live."""

    clicked = Signal()

    def __init__(
        self,
        area: DisplayAreaConfig | None = None,
        palette: ThemePalette | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._area = area or DisplayAreaConfig()
        self._palette = palette or THEME_PRESETS[DEFAULT_THEME_ID]
        self._safe_margin_pct: int = 0
        self._hovered = False
        self.setFixedSize(QSize(156, 98))
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("点击在屏幕上实时亮框预览当前显示区域")

    def sizeHint(self) -> QSize:
        return QSize(156, 98)

    def set_area(self, area: DisplayAreaConfig) -> None:
        self._area = area
        self.update()

    def set_safe_margin_pct(self, pct: int) -> None:
        clamped = max(0, min(15, int(pct)))
        if clamped != self._safe_margin_pct:
            self._safe_margin_pct = clamped
            self.update()

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.update()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        w = float(self.width())
        h = float(self.height())
        pal = self._palette

        # Compact monitor chassis + minimal desk stand
        stand_h = 7.0
        chassis = QRectF(1.5, 1.5, w - 3.0, h - stand_h - 3.0)
        stand_neck = QRectF(w * 0.5 - 8.0, chassis.bottom() - 0.5, 16.0, 4.5)
        stand_base = QRectF(w * 0.5 - 22.0, chassis.bottom() + 3.0, 44.0, 3.0)

        stand_col = QColor(pal.border)
        stand_col.setAlpha(185)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(stand_col)
        painter.drawRoundedRect(stand_neck, 1.5, 1.5)
        painter.drawRoundedRect(stand_base, 1.5, 1.5)

        chassis_grad = QLinearGradient(chassis.topLeft(), chassis.bottomLeft())
        chassis_grad.setColorAt(0.0, QColor(pal.bg_elevated))
        chassis_grad.setColorAt(1.0, QColor(pal.bg_primary))
        painter.setBrush(chassis_grad)
        border_col = QColor(pal.accent if self._hovered else pal.text_primary)
        border_col.setAlpha(170 if self._hovered else 78)
        painter.setPen(QPen(border_col, 1.25))
        painter.drawRoundedRect(chassis, 9.0, 9.0)

        # Inner screen viewport
        bezel = 4.5
        screen = QRectF(
            chassis.left() + bezel,
            chassis.top() + bezel,
            max(10.0, chassis.width() - bezel * 2.0),
            max(10.0, chassis.height() - bezel * 2.0),
        )
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#09060E"))
        painter.drawRoundedRect(screen, 5.5, 5.5)

        # Subtle taskbar hint
        tb_w = screen.width() * 0.34
        tb_col = QColor(pal.text_primary)
        tb_col.setAlpha(38)
        painter.setBrush(tb_col)
        painter.drawRoundedRect(
            QRectF(screen.center().x() - tb_w * 0.5, screen.bottom() - 4.0, tb_w, 2.2),
            1.1,
            1.1,
        )

        # Base screen area + optional explicit safe margin inset
        outer_safe = QRectF(
            screen.left() + 2.0,
            screen.top() + 2.0,
            max(8.0, screen.width() - 4.0),
            max(8.0, screen.height() - 7.0),
        )
        m_frac = self._safe_margin_pct / 100.0
        mx = outer_safe.width() * m_frac
        my = outer_safe.height() * m_frac
        safe = QRectF(
            outer_safe.left() + mx,
            outer_safe.top() + my,
            max(6.0, outer_safe.width() - 2.0 * mx),
            max(6.0, outer_safe.height() - 2.0 * my),
        )

        if m_frac > 0.0:
            margin_pen = QPen(QColor(pal.text_secondary), 0.9)
            margin_pen.setDashPattern([2.0, 2.5])
            margin_pen.color().setAlpha(110)
            painter.setPen(margin_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(safe, 3.5, 3.5)

        l, t, r, b = resolve_normalized_area(self._area)
        zone = QRectF(
            safe.left() + l * safe.width(),
            safe.top() + t * safe.height(),
            max(6.0, (r - l) * safe.width()),
            max(6.0, (b - t) * safe.height()),
        )
        zone_radius = min(5.5, min(zone.width(), zone.height()) * 0.22)

        accent = QColor(pal.accent)
        fill_top = QColor(accent)
        fill_top.setAlpha(74)
        fill_bot = QColor(pal.accent_soft)
        fill_bot.setAlpha(68)
        zone_grad = QLinearGradient(zone.topLeft(), zone.bottomLeft())
        zone_grad.setColorAt(0.0, fill_top)
        zone_grad.setColorAt(1.0, fill_bot)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(zone_grad)
        painter.drawRoundedRect(zone, zone_radius, zone_radius)

        dash_color = QColor(accent)
        dash_color.setAlpha(232)
        dash_pen = QPen(dash_color, 1.2)
        dash_pen.setDashPattern([3.5, 2.5])
        painter.setPen(dash_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(zone, zone_radius, zone_radius)

        # Corner ticks
        tick = min(6.0, min(zone.width(), zone.height()) * 0.28)
        tick_color = QColor(pal.lyric_primary)
        tick_color.setAlpha(240)
        painter.setPen(QPen(tick_color, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(zone.left(), zone.top() + tick), QPointF(zone.left(), zone.top()))
        painter.drawLine(QPointF(zone.left(), zone.top()), QPointF(zone.left() + tick, zone.top()))
        painter.drawLine(QPointF(zone.right() - tick, zone.top()), QPointF(zone.right(), zone.top()))
        painter.drawLine(QPointF(zone.right(), zone.top()), QPointF(zone.right(), zone.top() + tick))
        painter.drawLine(QPointF(zone.left(), zone.bottom() - tick), QPointF(zone.left(), zone.bottom()))
        painter.drawLine(QPointF(zone.left(), zone.bottom()), QPointF(zone.left() + tick, zone.bottom()))
        painter.drawLine(QPointF(zone.right() - tick, zone.bottom()), QPointF(zone.right(), zone.bottom()))
        painter.drawLine(QPointF(zone.right(), zone.bottom()), QPointF(zone.right(), zone.bottom() - tick))

        # Sample lyric inside active zone
        painter.save()
        painter.setClipRect(zone.adjusted(2.0, 1.5, -2.0, -1.5))
        if zone.width() >= 52.0 and zone.height() >= 18.0:
            main_font = QFont(self.font())
            main_pt = max(6.8, min(9.2, zone.height() * 0.21, zone.width() * 0.085))
            main_font.setPointSizeF(main_pt)
            main_font.setBold(True)
            painter.setFont(main_font)
            text_col = QColor(pal.lyric_primary)
            text_col.setAlpha(242)
            painter.setPen(text_col)
            painter.drawText(zone, Qt.AlignmentFlag.AlignCenter, "流光掠过星海")
        else:
            bar_w = max(6.0, zone.width() * 0.65)
            bar_h = max(2.0, min(3.2, zone.height() * 0.24))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(pal.lyric_primary))
            painter.drawRoundedRect(
                QRectF(zone.center().x() - bar_w * 0.5, zone.center().y() - bar_h * 0.5, bar_w, bar_h),
                bar_h * 0.5,
                bar_h * 0.5,
            )
        painter.restore()
        painter.end()


class DisplayAreaCard(QFrame):
    """Sleek, compact danmaku-style Display Area + Screen Guard card."""

    area_changed = Signal(object)       # DisplayAreaConfig
    preview_requested = Signal(object)  # DisplayAreaConfig
    safe_margin_changed = Signal(int)
    avoid_taskbar_changed = Signal(bool)
    edge_guard_changed = Signal(bool)
    calibrate_requested = Signal()

    def __init__(
        self,
        area: DisplayAreaConfig | None = None,
        palette: ThemePalette | None = None,
        overlay_running: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("HighlightCard")
        self.setProperty("highlight", True)
        self._palette = palette or THEME_PRESETS[DEFAULT_THEME_ID]
        self._area = area or DisplayAreaConfig()
        self._overlay_running = bool(overlay_running)
        self._safe_margin_pct: int = 0
        self._avoid_taskbar: bool = True
        self._edge_guard: bool = True
        self._syncing = False

        self._build_ui()
        self._sync_ui_from_area()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(8)

        # Header row: Title + single live badge + compact preview button
        header = QHBoxLayout()
        header.setSpacing(8)
        title_lbl = QLabel("显示区域 · 字幕可出现范围")
        title_lbl.setProperty("section_title", True)
        header.addWidget(title_lbl)

        self._badge_lbl = QLabel()
        self._badge_lbl.setProperty("badge", True)
        self._badge_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header.addWidget(self._badge_lbl)
        header.addStretch(1)

        self._preview_btn = QPushButton("◎ 亮框预览")
        self._preview_btn.setProperty("tonal", True)
        self._preview_btn.setMinimumHeight(28)
        self._preview_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._preview_btn.setToolTip("在桌面上亮起 2.4 秒半透明安全区预览框")
        self._preview_btn.clicked.connect(self._emit_preview)
        header.addWidget(self._preview_btn)
        root.addLayout(header)

        # Body row (2-column: compact 156x98 monitor on left, compact controls on right)
        body = QHBoxLayout()
        body.setSpacing(12)

        self._mini_preview = _MiniScreenPreview(self._area, self._palette, self)
        self._mini_preview.clicked.connect(self._emit_preview)
        body.addWidget(self._mini_preview, 0, Qt.AlignmentFlag.AlignTop)

        right_col = QVBoxLayout()
        right_col.setSpacing(6)

        # Row 1: 4 single-line preset pills
        preset_row = QHBoxLayout()
        preset_row.setSpacing(6)
        self._preset_buttons: dict[int, QPushButton] = {}
        for pct, label, _short_lbl in DISPLAY_AREA_PRESETS:
            btn = QPushButton(label)
            btn.setProperty("pill", True)
            btn.setCheckable(True)
            btn.setFixedHeight(30)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, p=pct: self._on_preset_clicked(p))
            preset_row.addWidget(btn, 1)
            self._preset_buttons[pct] = btn
        right_col.addLayout(preset_row)

        # Row 2: 4 anchor pills
        anchor_row = QHBoxLayout()
        anchor_row.setSpacing(6)
        self._anchor_buttons: dict[DisplayAreaAnchor, QPushButton] = {}
        for anchor in (
            DisplayAreaAnchor.TOP,
            DisplayAreaAnchor.CENTER,
            DisplayAreaAnchor.BOTTOM,
            DisplayAreaAnchor.CUSTOM,
        ):
            btn = QPushButton(anchor.short_label)
            btn.setProperty("pill", True)
            btn.setCheckable(True)
            btn.setFixedHeight(30)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, a=anchor: self._on_anchor_clicked(a))
            anchor_row.addWidget(btn, 1)
            self._anchor_buttons[anchor] = btn
        right_col.addLayout(anchor_row)

        # Row 3A: compact 20%-100% slider (non-CUSTOM mode)
        self._percent_box = QWidget(self)
        pct_lay = QHBoxLayout(self._percent_box)
        pct_lay.setContentsMargins(0, 0, 0, 0)
        pct_lay.setSpacing(8)
        pct_lbl = QLabel("占比：")
        pct_lbl.setProperty("muted", True)
        self._pct_slider = QSlider(Qt.Orientation.Horizontal)
        self._pct_slider.setRange(MIN_PERCENT, MAX_PERCENT)
        self._pct_slider.setSingleStep(PERCENT_STEP)
        self._pct_slider.setPageStep(10)
        self._pct_slider.valueChanged.connect(self._on_percent_slider_changed)
        self._pct_slider.sliderReleased.connect(self._emit_preview)
        self._pct_value_lbl = QLabel("100%")
        self._pct_value_lbl.setProperty("accent", True)
        self._pct_value_lbl.setMinimumWidth(38)
        self._pct_value_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        pct_lay.addWidget(pct_lbl)
        pct_lay.addWidget(self._pct_slider, 1)
        pct_lay.addWidget(self._pct_value_lbl)
        right_col.addWidget(self._percent_box)

        # Row 3B: compact dual-range sliders (CUSTOM mode only)
        self._custom_box = QWidget(self)
        custom_lay = QVBoxLayout(self._custom_box)
        custom_lay.setContentsMargins(0, 2, 0, 0)
        custom_lay.setSpacing(4)

        v_row = QHBoxLayout()
        v_row.setSpacing(6)
        v_lbl = QLabel("纵向")
        v_lbl.setProperty("muted", True)
        self._v_range_slider = _DualRangeSlider(
            minimum=0,
            maximum=100,
            min_span=int(MIN_HEIGHT_FRAC * 100),
            low=0,
            high=100,
            palette=self._palette,
            parent=self._custom_box,
        )
        self._v_range_slider.range_changed.connect(self._on_custom_vertical_changed)
        self._v_range_slider.interaction_finished.connect(self._emit_preview)
        self._custom_v_badge = QLabel("0%–100%")
        self._custom_v_badge.setProperty("muted", True)
        self._custom_v_badge.setMinimumWidth(64)
        self._custom_v_badge.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        v_row.addWidget(v_lbl)
        v_row.addWidget(self._v_range_slider, 1)
        v_row.addWidget(self._custom_v_badge)
        custom_lay.addLayout(v_row)

        h_row = QHBoxLayout()
        h_row.setSpacing(6)
        h_lbl = QLabel("横向")
        h_lbl.setProperty("muted", True)
        self._h_range_slider = _DualRangeSlider(
            minimum=0,
            maximum=100,
            min_span=int(MIN_WIDTH_FRAC * 100),
            low=0,
            high=100,
            palette=self._palette,
            parent=self._custom_box,
        )
        self._h_range_slider.range_changed.connect(self._on_custom_horizontal_changed)
        self._h_range_slider.interaction_finished.connect(self._emit_preview)
        self._custom_h_badge = QLabel("0%–100%")
        self._custom_h_badge.setProperty("muted", True)
        self._custom_h_badge.setMinimumWidth(64)
        self._custom_h_badge.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        h_row.addWidget(h_lbl)
        h_row.addWidget(self._h_range_slider, 1)
        h_row.addWidget(self._custom_h_badge)
        custom_lay.addLayout(h_row)

        reset_row = QHBoxLayout()
        reset_row.addStretch(1)
        reset_btn = QPushButton("↺ 恢复全屏")
        reset_btn.setProperty("ghost", True)
        reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reset_btn.clicked.connect(self._on_reset_fullscreen)
        reset_row.addWidget(reset_btn)
        custom_lay.addLayout(reset_row)
        right_col.addWidget(self._custom_box)

        # Row 4: single concise effective range line
        self._summary_lbl = QLabel()
        self._summary_lbl.setProperty("muted", True)
        self._summary_lbl.setWordWrap(True)
        right_col.addWidget(self._summary_lbl)

        body.addLayout(right_col, 1)
        root.addLayout(body)

        # Thin separator + Screen Guard & Calibration footer row
        div = QFrame()
        div.setObjectName("Divider")
        root.addWidget(div)

        guard_row = QHBoxLayout()
        guard_row.setSpacing(10)

        margin_lbl = QLabel("安全边距：")
        margin_lbl.setProperty("muted", True)
        self._safe_margin_spin = QSpinBox(self)
        self._safe_margin_spin.setRange(0, 15)
        self._safe_margin_spin.setSuffix(" %")
        self._safe_margin_spin.setFixedWidth(74)
        self._safe_margin_spin.setToolTip("在显示区域四周向内额外收缩的留白百分比（0% = 贴齐全屏边缘）")
        self._safe_margin_spin.valueChanged.connect(self._on_safe_margin_changed)
        guard_row.addWidget(margin_lbl)
        guard_row.addWidget(self._safe_margin_spin)

        self._avoid_taskbar_cb = QCheckBox("避让任务栏", self)
        self._avoid_taskbar_cb.setChecked(self._avoid_taskbar)
        self._avoid_taskbar_cb.setToolTip("开启后仅在桌面可用区显示，避免 Windows 任务栏层级异常或遮挡字幕")
        self._avoid_taskbar_cb.toggled.connect(self._on_avoid_taskbar_toggled)
        guard_row.addWidget(self._avoid_taskbar_cb)

        self._edge_guard_cb = QCheckBox("边缘防裁切", self)
        self._edge_guard_cb.setChecked(self._edge_guard)
        self._edge_guard_cb.setToolTip("自动保护长字幕不被屏幕边缘截断")
        self._edge_guard_cb.toggled.connect(self._on_edge_guard_toggled)
        guard_row.addWidget(self._edge_guard_cb)

        guard_row.addStretch(1)

        self._calibrate_btn = QPushButton("一键校准屏幕", self)
        self._calibrate_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._calibrate_btn.setToolTip("重新读取显示器分辨率、DPI 缩放与工作区，立即同步悬浮窗口范围")
        self._calibrate_btn.clicked.connect(self.calibrate_requested.emit)
        guard_row.addWidget(self._calibrate_btn)
        root.addLayout(guard_row)

        self._calibration_lbl = QLabel("", self)
        self._calibration_lbl.setProperty("muted", True)
        self._calibration_lbl.setWordWrap(True)
        self._calibration_lbl.setVisible(False)
        root.addWidget(self._calibration_lbl)

    def area(self) -> DisplayAreaConfig:
        return self._area

    def set_area(self, area: DisplayAreaConfig, emit: bool = False) -> None:
        self._area = area
        self._sync_ui_from_area()
        if emit:
            self.area_changed.emit(self._area)

    def set_screen_options(
        self,
        *,
        safe_margin_pct: int,
        avoid_taskbar: bool,
        edge_guard: bool,
    ) -> None:
        self._syncing = True
        try:
            self._safe_margin_pct = max(0, min(15, int(safe_margin_pct)))
            self._avoid_taskbar = bool(avoid_taskbar)
            self._edge_guard = bool(edge_guard)
            self._safe_margin_spin.setValue(self._safe_margin_pct)
            self._avoid_taskbar_cb.setChecked(self._avoid_taskbar)
            self._edge_guard_cb.setChecked(self._edge_guard)
            self._mini_preview.set_safe_margin_pct(self._safe_margin_pct)
            self._summary_lbl.setText(format_area_summary(self._area, self._safe_margin_pct))
        finally:
            self._syncing = False

    def set_calibration_detail(self, text: str) -> None:
        clean = str(text or "").strip()
        self._calibration_lbl.setText(clean)
        self._calibration_lbl.setVisible(bool(clean))

    def set_overlay_running(self, running: bool) -> None:
        self._overlay_running = bool(running)
        self._preview_btn.setVisible(True)

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self._mini_preview.apply_theme(palette)
        self._v_range_slider.apply_theme(palette)
        self._h_range_slider.apply_theme(palette)
        self.update()

    def _sync_ui_from_area(self) -> None:
        self._syncing = True
        try:
            area = self._area
            is_custom = area.anchor == DisplayAreaAnchor.CUSTOM
            pct = max(MIN_PERCENT, min(MAX_PERCENT, int(area.percent)))
            l, t, r, b = resolve_normalized_area(area)
            lp, tp, rp, bp = round(l * 100), round(t * 100), round(r * 100), round(b * 100)

            self._mini_preview.set_area(area)
            self._mini_preview.set_safe_margin_pct(self._safe_margin_pct)
            self._badge_lbl.setText(format_area_badge(area))

            self._pct_value_lbl.setText(f"{pct}%")
            self._pct_slider.setValue(pct)
            self._percent_box.setVisible(not is_custom)
            self._custom_box.setVisible(is_custom)

            for p_val, btn in self._preset_buttons.items():
                btn.setChecked((not is_custom) and pct == p_val)

            for anchor, btn in self._anchor_buttons.items():
                btn.setChecked(area.anchor == anchor)

            self._v_range_slider.set_values(tp, bp, emit=False)
            self._h_range_slider.set_values(lp, rp, emit=False)
            self._custom_v_badge.setText(f"{tp}%–{bp}%")
            self._custom_h_badge.setText(f"{lp}%–{rp}%")
            self._summary_lbl.setText(format_area_summary(area, self._safe_margin_pct))
        finally:
            self._syncing = False

    def _commit_area(self, new_area: DisplayAreaConfig, request_preview: bool = True) -> None:
        changed = new_area != self._area
        self._area = new_area
        self._sync_ui_from_area()
        if changed:
            self.area_changed.emit(self._area)
        if request_preview:
            self.preview_requested.emit(self._area)

    def _emit_preview(self) -> None:
        self.preview_requested.emit(self._area)

    def _on_safe_margin_changed(self, value: int) -> None:
        clamped = max(0, min(15, int(value)))
        self._safe_margin_pct = clamped
        self._mini_preview.set_safe_margin_pct(clamped)
        self._summary_lbl.setText(format_area_summary(self._area, self._safe_margin_pct))
        if self._syncing:
            return
        self.safe_margin_changed.emit(clamped)
        self._emit_preview()

    def _on_avoid_taskbar_toggled(self, checked: bool) -> None:
        self._avoid_taskbar = bool(checked)
        if self._syncing:
            return
        self.avoid_taskbar_changed.emit(self._avoid_taskbar)

    def _on_edge_guard_toggled(self, checked: bool) -> None:
        self._edge_guard = bool(checked)
        if self._syncing:
            return
        self.edge_guard_changed.emit(self._edge_guard)

    def _on_preset_clicked(self, preset_percent: int) -> None:
        if self._syncing:
            return
        cur = self._area
        next_anchor = DisplayAreaAnchor.TOP if cur.anchor == DisplayAreaAnchor.CUSTOM else cur.anchor
        self._commit_area(
            DisplayAreaConfig(
                anchor=next_anchor,
                percent=preset_percent,
                left=cur.left,
                top=cur.top,
                right=cur.right,
                bottom=cur.bottom,
            ),
            request_preview=True,
        )

    def _on_percent_slider_changed(self, raw_value: int) -> None:
        if self._syncing:
            return
        snapped = max(MIN_PERCENT, min(MAX_PERCENT, round(raw_value / PERCENT_STEP) * PERCENT_STEP))
        if snapped != raw_value:
            self._syncing = True
            self._pct_slider.setValue(snapped)
            self._syncing = False
        cur = self._area
        if snapped == cur.percent and cur.anchor != DisplayAreaAnchor.CUSTOM:
            return
        next_anchor = DisplayAreaAnchor.TOP if cur.anchor == DisplayAreaAnchor.CUSTOM else cur.anchor
        self._commit_area(
            DisplayAreaConfig(
                anchor=next_anchor,
                percent=snapped,
                left=cur.left,
                top=cur.top,
                right=cur.right,
                bottom=cur.bottom,
            ),
            request_preview=True,
        )

    def _on_anchor_clicked(self, anchor: DisplayAreaAnchor) -> None:
        if self._syncing:
            return
        cur = self._area
        if anchor == cur.anchor:
            self._sync_ui_from_area()
            self._emit_preview()
            return
        if anchor == DisplayAreaAnchor.CUSTOM:
            l, t, r, b = resolve_normalized_area(cur)
            self._commit_area(
                DisplayAreaConfig(
                    anchor=DisplayAreaAnchor.CUSTOM,
                    percent=cur.percent,
                    left=l,
                    top=t,
                    right=r,
                    bottom=b,
                ),
                request_preview=True,
            )
            return
        self._commit_area(
            DisplayAreaConfig(
                anchor=anchor,
                percent=cur.percent,
                left=cur.left,
                top=cur.top,
                right=cur.right,
                bottom=cur.bottom,
            ),
            request_preview=True,
        )

    def _on_custom_vertical_changed(self, top_pct: int, bottom_pct: int) -> None:
        if self._syncing:
            return
        cur = self._area
        cur_l, _t, cur_r, _b = resolve_normalized_area(cur)
        l, t, r, b = sanitize_custom_area(cur_l, top_pct / 100.0, cur_r, bottom_pct / 100.0)
        self._commit_area(
            DisplayAreaConfig(
                anchor=DisplayAreaAnchor.CUSTOM,
                percent=cur.percent,
                left=l,
                top=t,
                right=r,
                bottom=b,
            ),
            request_preview=True,
        )

    def _on_custom_horizontal_changed(self, left_pct: int, right_pct: int) -> None:
        if self._syncing:
            return
        cur = self._area
        _l, cur_t, _r, cur_b = resolve_normalized_area(cur)
        l, t, r, b = sanitize_custom_area(left_pct / 100.0, cur_t, right_pct / 100.0, cur_b)
        self._commit_area(
            DisplayAreaConfig(
                anchor=DisplayAreaAnchor.CUSTOM,
                percent=cur.percent,
                left=l,
                top=t,
                right=r,
                bottom=b,
            ),
            request_preview=True,
        )

    def _on_reset_fullscreen(self) -> None:
        self._commit_area(
            DisplayAreaConfig(
                anchor=DisplayAreaAnchor.CENTER,
                percent=100,
                left=0.0,
                top=0.0,
                right=1.0,
                bottom=1.0,
            ),
            request_preview=True,
        )

def sanitize_focus_area(left: float, top: float, right: float, bottom: float) -> tuple[float, float, float, float]:
    return normalize_focus_rect((left, top, right, bottom))


FOCUS_AREA_PRESETS = (
    ("居中", *DEFAULT_FOCUS_AREA),
    ("偏左", 0.08, 0.22, 0.44, 0.78),
    ("偏右", 0.56, 0.22, 0.92, 0.78),
    ("偏上", 0.28, 0.08, 0.72, 0.46),
    ("偏下", 0.28, 0.54, 0.72, 0.92),
)


class _FocusScreenPreview(QWidget):
    area_changed = Signal(dict)
    interaction_finished = Signal()
    editing = Signal(tuple)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(156, 98)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self._palette = THEME_PRESETS[DEFAULT_THEME_ID]
        self._screen = QRectF(6, 6, 144, 81)
        self._area = DEFAULT_FOCUS_AREA
        self._reference = (0.0, 0.0, 1.0, 1.0)
        self._origin: QPointF | None = None
        self._moving = False

    def set_display_area(self, area: DisplayAreaConfig) -> None:
        self._reference = resolve_normalized_area(area)
        self.update()

    def set_area(self, area: tuple[float, float, float, float]) -> None:
        self._area = area
        self.update()

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.update()

    def _rect(self, area: tuple[float, float, float, float]) -> QRectF:
        s = self._screen
        l, t, r, b = area
        return QRectF(s.left() + l * s.width(), s.top() + t * s.height(),
                      (r - l) * s.width(), (b - t) * s.height())

    def _point(self, pos: QPointF) -> QPointF:
        s = self._screen
        return QPointF(max(0.0, min(1.0, (pos.x() - s.left()) / s.width())),
                       max(0.0, min(1.0, (pos.y() - s.top()) / s.height())))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton or not self._screen.contains(event.position()):
            return super().mousePressEvent(event)
        self._origin = self._point(event.position())
        self._initial = self._area
        self._moving = self._rect(self._area).contains(event.position())
        event.accept()

    def _drag(self, pos: QPointF) -> None:
        if self._origin is None:
            return
        end = self._point(pos)
        if self._moving:
            l, t, r, b = self._initial
            dx = max(-l, min(1.0 - r, end.x() - self._origin.x()))
            dy = max(-t, min(1.0 - b, end.y() - self._origin.y()))
            area = sanitize_focus_area(l + dx, t + dy, r + dx, b + dy)
        else:
            area = sanitize_focus_area(self._origin.x(), self._origin.y(), end.x(), end.y())
        self.set_area(area)
        self.editing.emit(area)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._origin is not None:
            self._drag(event.position())
        else:
            inside = self._rect(self._area).contains(event.position())
            self.setCursor(Qt.CursorShape.SizeAllCursor if inside else Qt.CursorShape.CrossCursor)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._origin is None or event.button() != Qt.MouseButton.LeftButton:
            return super().mouseReleaseEvent(event)
        self._drag(event.position())
        self._origin = None
        self.area_changed.emit(dict(zip(FOCUS_AREA_KEYS, self._area)))
        self.interaction_finished.emit()
        event.accept()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(QPen(QColor(self._palette.border), 1.2))
            p.setBrush(QColor(self._palette.bg_elevated))
            p.drawRoundedRect(QRectF(1, 1, 154, 91), 8, 8)
            p.drawRoundedRect(QRectF(59, 93, 38, 4), 2, 2)
            p.fillRect(self._screen, QColor("#100F19"))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(226, 234, 255, 178), 1.0, Qt.PenStyle.DashLine))
            p.drawRect(self._rect(self._reference))
            p.setClipRect(self._screen)
            box = self._rect(self._area)
            p.setPen(QPen(QColor(245, 196, 105, 110), 1.0))
            for angle in (15, 195):
                p.drawArc(box.adjusted(-11, -6, 11, 6), angle * 16, 130 * 16)
            p.setPen(QPen(QColor("#F5C469"), 1.6))
            p.setBrush(QColor(245, 196, 105, 42))
            p.drawRect(box.adjusted(0.8, 0.8, -0.8, -0.8))
            c = box.center()
            for delta in (QPointF(5, 0), QPointF(0, 5)):
                p.drawLine(c - delta, c + delta)
        finally:
            p.end()


class FocusCenterPanel(QFrame):
    enabled_changed = Signal(bool)
    avoid_changed = Signal(bool)
    area_changed = Signal(dict)
    preview_requested = Signal(dict, bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 0)
        header = QHBoxLayout()
        self._enabled_cb = QCheckBox("围绕中心区域 3D 环绕")
        self._avoid_cb = QCheckBox("避让中心区域")
        self._badge = QLabel()
        self._badge.setProperty("badge", True)
        preview = QPushButton("◎ 亮框预览")
        preview.setProperty("tonal", True)
        preview.clicked.connect(self._preview)
        header.addWidget(self._enabled_cb)
        header.addWidget(self._avoid_cb)
        header.addStretch()
        header.addWidget(self._badge)
        header.addWidget(preview)
        layout.addLayout(header)

        self._body = QWidget()
        layout.addWidget(self._body)
        body = QHBoxLayout(self._body)
        body.setContentsMargins(0, 0, 0, 0)
        self._mini = _FocusScreenPreview()
        body.addWidget(self._mini)
        controls = QVBoxLayout()
        controls.setSpacing(4)
        body.addLayout(controls, 1)
        presets = QHBoxLayout()
        for name, *coords in FOCUS_AREA_PRESETS:
            btn = QPushButton(name)
            btn.setProperty("pill", True)
            btn.clicked.connect(lambda checked=False, area=tuple(coords): self._preset(area))
            presets.addWidget(btn)
        controls.addLayout(presets)
        self._horizontal = _DualRangeSlider(min_span=12)
        self._vertical = _DualRangeSlider(min_span=12)
        self._h_text, self._v_text = QLabel(), QLabel()
        for title, slider, value in (("纵向", self._vertical, self._v_text), ("横向", self._horizontal, self._h_text)):
            row = QHBoxLayout()
            row.addWidget(QLabel(title))
            row.addWidget(slider, 1)
            value.setMinimumWidth(82)
            row.addWidget(value)
            controls.addLayout(row)
            slider.range_changed.connect(self._slide)
            slider.interaction_finished.connect(self._commit)
        hint = QLabel("拖动金框可移动中心区，在框外拖选可重画。虚线为歌词显示区域。")
        hint.setProperty("muted", True)
        hint.setWordWrap(True)
        controls.addWidget(hint)
        self._mini.editing.connect(self._show_area)
        self._mini.area_changed.connect(self.area_changed.emit)
        self._mini.interaction_finished.connect(self._preview)
        self._enabled_cb.toggled.connect(self._toggle)
        self._avoid_cb.toggled.connect(self.avoid_changed.emit)
        self.set_state(False, True, DEFAULT_FOCUS_AREA, DisplayAreaConfig())

    def _toggle(self, enabled: bool) -> None:
        self._body.setVisible(enabled)
        self._avoid_cb.setEnabled(enabled)
        self.enabled_changed.emit(enabled)

    def set_state(self, enabled: bool, avoid: bool, focus_area, display_area: DisplayAreaConfig) -> None:
        for cb, value in ((self._enabled_cb, enabled), (self._avoid_cb, avoid)):
            previous = cb.blockSignals(True)
            cb.setChecked(bool(value))
            cb.blockSignals(previous)
        self._body.setVisible(enabled)
        self._avoid_cb.setEnabled(enabled)
        self.set_display_area(display_area)
        self._show_area(normalize_focus_rect(focus_area))

    def set_display_area(self, area: DisplayAreaConfig) -> None:
        self._mini.set_display_area(area)

    def apply_theme(self, palette: ThemePalette) -> None:
        for control in (self._mini, self._horizontal, self._vertical):
            control.apply_theme(palette)

    def _show_area(self, area: tuple[float, float, float, float]) -> None:
        self._area = dict(zip(FOCUS_AREA_KEYS, area))
        self._mini.set_area(area)
        l, t, r, b = (round(v * 100) for v in area)
        self._horizontal.set_values(l, r)
        self._vertical.set_values(t, b)
        self._h_text.setText(f"{l}%–{r}%")
        self._v_text.setText(f"{t}%–{b}%")
        self._badge.setText(f"中心区 {r-l}%×{b-t}%")

    def _slide(self, low: int, high: int) -> None:
        l, r = self._horizontal.values()
        t, b = self._vertical.values()
        self._show_area(sanitize_focus_area(l / 100, t / 100, r / 100, b / 100))

    def _preset(self, area: tuple[float, float, float, float]) -> None:
        self._show_area(area)
        self._commit()

    def _commit(self) -> None:
        self.area_changed.emit(dict(self._area))
        self._preview()

    def _preview(self) -> None:
        self.preview_requested.emit(dict(self._area), self._avoid_cb.isChecked())

