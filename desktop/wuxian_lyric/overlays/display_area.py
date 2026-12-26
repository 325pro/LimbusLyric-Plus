"""Danmaku-style Display Area geometry, presets, and formatting math.

Faithful Python port of Android v1.7.1 ``DisplayArea.kt`` (``DisplayAreaMath``)
for WuxianLyric v3.0.0 cross-platform desktop overlays.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Mapping, NamedTuple

from ..models import DisplayAreaAnchor, DisplayAreaConfig

MIN_PERCENT: int = 20
MAX_PERCENT: int = 100
MIN_HEIGHT_FRAC: float = 0.20
MIN_WIDTH_FRAC: float = 0.30


class DisplayAreaPreset(NamedTuple):
    """Preset display-area percentage tuple compatible with tuple unpacking and attribute access."""

    percent: int
    label: str
    short_label: str


PRESETS: tuple[DisplayAreaPreset, ...] = (
    DisplayAreaPreset(25, "1/4 屏", "25%"),
    DisplayAreaPreset(50, "半屏", "50%"),
    DisplayAreaPreset(75, "3/4 屏", "75%"),
    DisplayAreaPreset(100, "全屏", "100%"),
)


@dataclass(frozen=True)
class NormalizedArea:
    """Normalized display rectangle in ``[0.0, 1.0]`` coordinates relative to safe screen bounds."""

    left: float
    top: float
    right: float
    bottom: float

    @property
    def width(self) -> float:
        return max(0.0, self.right - self.left)

    @property
    def height(self) -> float:
        return max(0.0, self.bottom - self.top)


@dataclass(frozen=True)
class PixelBounds:
    """Concrete pixel-space bounding rectangle inside which lyrics may be laid out."""

    left: float
    top: float
    right: float
    bottom: float

    @property
    def width(self) -> float:
        return max(0.0, self.right - self.left)

    @property
    def height(self) -> float:
        return max(0.0, self.bottom - self.top)

    @property
    def is_empty(self) -> bool:
        return self.width <= 0.0 or self.height <= 0.0

    @property
    def center_x(self) -> float:
        return (self.left + self.right) * 0.5

    @property
    def center_y(self) -> float:
        return (self.top + self.bottom) * 0.5


def _clamp(value: float, lo: float, hi: float) -> float:
    if value < lo:
        return lo
    if value > hi:
        return hi
    return value


def _clamp_int(value: int, lo: int, hi: int) -> int:
    if value < lo:
        return lo
    if value > hi:
        return hi
    return value


def _round_pct(fraction: float) -> int:
    """Round normalized fraction [0..1] to integer percent matching Kotlin roundToInt()."""
    return int(math.floor(fraction * 100.0 + 0.5))


def _enforce_span(lo: float, hi: float, min_span: float) -> tuple[float, float]:
    span = _clamp(float(min_span), 0.0, 1.0)
    a = _clamp(float(lo), 0.0, 1.0)
    b = _clamp(float(hi), 0.0, 1.0)
    if b - a < span:
        center = (a + b) * 0.5
        a = _clamp(center - span * 0.5, 0.0, 1.0 - span)
        b = min(a + span, 1.0)
        if b - a < span:
            if b < 1.0:
                b = min(math.nextafter(b, math.inf), 1.0)
            if b - a < span and a > 0.0:
                a = max(math.nextafter(a, -math.inf), 0.0)
    return (_clamp(a, 0.0, 1.0), _clamp(b, 0.0, 1.0))


def coerce_display_area(cfg: DisplayAreaConfig | Mapping[str, Any] | None) -> DisplayAreaConfig:
    """Convert a ``DisplayAreaConfig`` or settings dict into a clean ``DisplayAreaConfig``."""
    if isinstance(cfg, DisplayAreaConfig):
        return cfg
    if not isinstance(cfg, Mapping):
        return DisplayAreaConfig()
    raw_anchor = cfg.get("anchor", DisplayAreaAnchor.CENTER)
    if isinstance(raw_anchor, DisplayAreaAnchor):
        anchor = raw_anchor
    else:
        try:
            anchor = DisplayAreaAnchor(str(raw_anchor).strip().lower())
        except ValueError:
            anchor = DisplayAreaAnchor.CENTER
    try:
        percent = _clamp_int(int(cfg.get("percent", 100)), MIN_PERCENT, MAX_PERCENT)
    except (TypeError, ValueError):
        percent = 100

    def _flt(key: str, default: float) -> float:
        try:
            val = float(cfg.get(key, default))
            return val if math.isfinite(val) else default
        except (TypeError, ValueError):
            return default

    return DisplayAreaConfig(
        anchor=anchor,
        percent=percent,
        left=_flt("left", 0.0),
        top=_flt("top", 0.0),
        right=_flt("right", 1.0),
        bottom=_flt("bottom", 1.0),
    )


class DisplayAreaMath:
    """Stateless math utilities for Danmaku-style Display Area resolution and labels."""

    MIN_PERCENT: int = MIN_PERCENT
    MAX_PERCENT: int = MAX_PERCENT
    MIN_HEIGHT_FRAC: float = MIN_HEIGHT_FRAC
    MIN_WIDTH_FRAC: float = MIN_WIDTH_FRAC
    PRESETS: tuple[DisplayAreaPreset, ...] = PRESETS

    @staticmethod
    def sanitize_custom(left: float, top: float, right: float, bottom: float) -> NormalizedArea:
        """Sanitize custom normalized bounds, enforcing finite range and minimum span."""
        raw_left = _clamp(float(left), 0.0, 1.0) if math.isfinite(left) else 0.0
        raw_right = _clamp(float(right), 0.0, 1.0) if math.isfinite(right) else 1.0
        raw_top = _clamp(float(top), 0.0, 1.0) if math.isfinite(top) else 0.0
        raw_bottom = _clamp(float(bottom), 0.0, 1.0) if math.isfinite(bottom) else 1.0

        l, r = _enforce_span(min(raw_left, raw_right), max(raw_left, raw_right), MIN_WIDTH_FRAC)
        t, b = _enforce_span(min(raw_top, raw_bottom), max(raw_top, raw_bottom), MIN_HEIGHT_FRAC)
        return NormalizedArea(left=l, top=t, right=r, bottom=b)

    @staticmethod
    def resolve_normalized(cfg: DisplayAreaConfig | Mapping[str, Any]) -> NormalizedArea:
        """Resolve a ``DisplayAreaConfig`` to a normalized ``[0..1]`` rectangle."""
        area = coerce_display_area(cfg)
        if area.anchor == DisplayAreaAnchor.CUSTOM:
            return DisplayAreaMath.sanitize_custom(area.left, area.top, area.right, area.bottom)
        frac = _clamp_int(int(area.percent), MIN_PERCENT, MAX_PERCENT) / 100.0
        if area.anchor == DisplayAreaAnchor.TOP:
            return NormalizedArea(0.0, 0.0, 1.0, frac)
        if area.anchor == DisplayAreaAnchor.CENTER:
            pad = (1.0 - frac) * 0.5
            return NormalizedArea(0.0, pad, 1.0, 1.0 - pad)
        if area.anchor == DisplayAreaAnchor.BOTTOM:
            return NormalizedArea(0.0, 1.0 - frac, 1.0, 1.0)
        return DisplayAreaMath.sanitize_custom(area.left, area.top, area.right, area.bottom)

    @staticmethod
    def compute_pixel_bounds(
        safe_l: float,
        safe_t: float,
        safe_r: float,
        safe_b: float,
        cfg: DisplayAreaConfig | Mapping[str, Any],
    ) -> PixelBounds:
        """Project normalized display area into pixel bounds within safe screen margins."""
        sl, st, sr, sb = float(safe_l), float(safe_t), float(safe_r), float(safe_b)
        if not (math.isfinite(sl) and math.isfinite(st) and math.isfinite(sr) and math.isfinite(sb)):
            return PixelBounds(0.0, 0.0, 0.0, 0.0)
        if sr <= sl or sb <= st:
            return PixelBounds(sl, st, sl, st)
        norm = DisplayAreaMath.resolve_normalized(cfg)
        w = sr - sl
        h = sb - st
        return PixelBounds(
            left=sl + norm.left * w,
            top=st + norm.top * h,
            right=sl + norm.right * w,
            bottom=st + norm.bottom * h,
        )

    @staticmethod
    def short_badge(cfg: DisplayAreaConfig | Mapping[str, Any]) -> str:
        """Compact UI badge string (e.g. ``'顶部 50%'``, ``'全屏 100%'``, ``'自定义 60%×40%'``)."""
        area = coerce_display_area(cfg)
        if area.anchor == DisplayAreaAnchor.CUSTOM:
            n = DisplayAreaMath.resolve_normalized(area)
            if n.left > 0.005 or n.right < 0.995:
                w_pct = _round_pct(n.right - n.left)
                h_pct = _round_pct(n.bottom - n.top)
                return f"自定义 {w_pct}%×{h_pct}%"
            t_pct = _round_pct(n.top)
            b_pct = _round_pct(n.bottom)
            return f"自定义 {t_pct}%–{b_pct}%"
        pct = _clamp_int(int(area.percent), MIN_PERCENT, MAX_PERCENT)
        if pct >= 100:
            return "全屏 100%"
        return f"{area.anchor.short_label} {pct}%"

    @staticmethod
    def friendly_title(cfg: DisplayAreaConfig | Mapping[str, Any]) -> str:
        """Human-friendly title (e.g. ``'顶部半屏 (50%)'``, ``'全屏 100%'``, ``'自定义范围'``)."""
        area = coerce_display_area(cfg)
        if area.anchor == DisplayAreaAnchor.CUSTOM:
            return "自定义范围"
        pct = _clamp_int(int(area.percent), MIN_PERCENT, MAX_PERCENT)
        if pct >= 100:
            return "全屏 100%"
        anchor = area.anchor.short_label
        if pct == 25:
            return f"{anchor} 1/4 屏 (25%)"
        if pct == 50:
            return f"{anchor}半屏 (50%)"
        if pct == 75:
            return f"{anchor} 3/4 屏 (75%)"
        return f"{anchor} {pct}%"

    @staticmethod
    def summary(cfg: DisplayAreaConfig | Mapping[str, Any]) -> str:
        """Detailed summary including vertical and horizontal percentage spans."""
        area = coerce_display_area(cfg)
        n = DisplayAreaMath.resolve_normalized(area)
        l_pct = _round_pct(n.left)
        r_pct = _round_pct(n.right)
        t_pct = _round_pct(n.top)
        b_pct = _round_pct(n.bottom)
        return f"{DisplayAreaMath.friendly_title(area)} · 纵向 {t_pct}%–{b_pct}% · 横向 {l_pct}%–{r_pct}%"


# Module-level function exports for direct import convenience
sanitize_custom = DisplayAreaMath.sanitize_custom
resolve_normalized = DisplayAreaMath.resolve_normalized
compute_pixel_bounds = DisplayAreaMath.compute_pixel_bounds
short_badge = DisplayAreaMath.short_badge
friendly_title = DisplayAreaMath.friendly_title
summary = DisplayAreaMath.summary

__all__ = [
    "MIN_PERCENT",
    "MAX_PERCENT",
    "MIN_HEIGHT_FRAC",
    "MIN_WIDTH_FRAC",
    "PRESETS",
    "DisplayAreaPreset",
    "NormalizedArea",
    "PixelBounds",
    "DisplayAreaMath",
    "coerce_display_area",
    "sanitize_custom",
    "resolve_normalized",
    "compute_pixel_bounds",
    "short_badge",
    "friendly_title",
    "summary",
]
