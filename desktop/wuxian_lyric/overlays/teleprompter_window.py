"""Full-screen 3D artistic teleprompter overlay widget for WuxianLyric v3.0.0.

Cross-platform PySide6 (Qt6) implementation with strict Display Area bounding,
3D perspective/tilt via QTransform, 3-tier font sizing, balanced CJK/Latin
wrapping, 8-entrance / 10-exit LyricMotionEngine animations, karaoke sweep,
climax audio-energy boost, strict single-pass bilingual rendering, live
Display Area preview guide box, and ~0% idle CPU timer management.
"""

from __future__ import annotations

import math
import random
import sys
import time
import unicodedata
import zlib
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from typing import Any, Mapping

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QGuiApplication,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QScreen,
    QTransform,
)
from PySide6.QtWidgets import QWidget

from ..config import DEFAULT_FOCUS_AREA, normalize_focus_rect as _sanitize_focus_rect
from ..gpu_accel import GpuOverlayWindow, resolve_render_interval_ms
from ..lyric_text import _is_non_scalable_font_family, single_line_text
from ..models import (
    ALL_BILINGUAL_MODES,
    ActiveLyricFrame,
    BilingualDisplayMode,
    DisplayAreaConfig,
    EntranceStyle,
    ExitStyle,
    LyricWord,
    ThemePalette,
)
from ..platform.base import OverlayWindowHelper
from .display_area import DisplayAreaMath, PixelBounds, coerce_display_area
from .motion_engine import (
    BlockExitPose,
    GlyphEntrancePose,
    GlyphExitPose,
    LyricMotionEngine,
)

DEFAULT_PALETTE = ThemePalette(
    id="octagram_plum",
    name="八芒梅影",
    bg_primary="#140D1B",
    bg_surface="#1F152A",
    bg_elevated="#2A1D38",
    border="#3D2B52",
    accent="#E6A9CC",
    accent_soft="#4A2E46",
    text_primary="#F7EEF5",
    text_secondary="#BFAAC0",
    lyric_primary="#FFF3EC",
    lyric_secondary="#E8DCEB",
    lyric_highlight="#F4A8D4",
    lyric_glow="#E6A9CC",
)

_FORBIDDEN_LINE_START = frozenset("，。、！？；：）》」』】…,.!?;:%)]}”’·")
_FORBIDDEN_LINE_END = frozenset("（《「『【([{\"“‘")
_PUNCTUATION_CHARS = _FORBIDDEN_LINE_START | _FORBIDDEN_LINE_END | frozenset("-—~～/\\|")

_GUIDE_FADE_WINDOW_MS = 450.0
_ANIM_INTERVAL_MS = 16  # ~60 FPS default; adapts to 8 ms (~120 FPS) on >=110 Hz displays
_PREWARM_QUEUE_MAX = 128
_PREWARM_PER_TICK = 2
_KARAOKE_MAX_EXTRAPOLATE_MS = 250.0
_MAX_VISIBLE_ENTRIES = 10

_ART_STYLES: tuple[str, ...] = ("classic_bus", "classic_bus_3d")
_GLYPH_SPRITE_CACHE_MAX = 1024
_GLYPH_SPRITE_CACHE_MAX_BYTES = 48 * 1024 * 1024  # 48 MiB
_GLOW_MASK_CACHE_MAX = 512
_GLOW_MASK_CACHE_MAX_BYTES = 24 * 1024 * 1024  # 24 MiB
_GLYPH_SUPERSAMPLE_DPR = 2.0
_GLYPH_MAX_PHYS_SIDE = 1024


@dataclass(frozen=True)
class _GlyphSprite:
    pixmap: QPixmap
    offset_x: float
    offset_y: float
    logical_w: float
    logical_h: float
    byte_size: int = 0


_GLYPH_SPRITE_CACHE: OrderedDict[tuple[Any, ...], _GlyphSprite] = OrderedDict()
_GLYPH_SPRITE_CACHE_BYTES: int = 0
_GLOW_MASK_CACHE: OrderedDict[tuple[Any, ...], QImage] = OrderedDict()
_GLOW_MASK_CACHE_BYTES: int = 0


def _clear_sprite_caches() -> None:
    # Plane shadows and extrusions also use _get_glyph_sprite and share its LRU.
    global _GLYPH_SPRITE_CACHE_BYTES, _GLOW_MASK_CACHE_BYTES
    _GLYPH_SPRITE_CACHE.clear()
    _GLOW_MASK_CACHE.clear()
    _GLYPH_SPRITE_CACHE_BYTES = _GLOW_MASK_CACHE_BYTES = 0


def _image_byte_size(img: QImage) -> int:
    return max(0, int(img.width()) * int(img.height()) * 4)


def _sprite_byte_size(sprite: _GlyphSprite) -> int:
    if sprite.byte_size > 0:
        return sprite.byte_size
    return max(0, int(sprite.pixmap.width()) * int(sprite.pixmap.height()) * 4)


def _build_glow_mask(
    mask_key: tuple[Any, ...],
    path: QPainterPath,
    offset_x: float,
    offset_y: float,
    mask_w: int,
    mask_h: int,
    glow_size: int,
    dpr: float = 1.0,
) -> QImage:
    """Build or fetch a cached 1x-resolution 2-pass soft airbrush glow alpha mask (6-8x faster)."""
    global _GLOW_MASK_CACHE_BYTES
    cached = _GLOW_MASK_CACHE.get(mask_key)
    if cached is not None:
        _GLOW_MASK_CACHE.move_to_end(mask_key)
        return cached

    img = QImage(mask_w, mask_h, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    try:
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if abs(dpr - 1.0) > 1e-3:
            p.scale(dpr, dpr)
        p.translate(-offset_x, -offset_y)
        # Slightly expand thin calligraphic strokes so the blurred halo stays luminous.
        expand_w = max(1.0, float(glow_size) * 0.34)
        p.strokePath(
            path,
            QPen(
                QColor(255, 255, 255, 255),
                expand_w,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin,
            ),
        )
        p.fillPath(path, QColor(255, 255, 255, 255))
    finally:
        p.end()

    # 2 smooth downscale+upscale passes at 1x logical resolution yield a silky airbrush halo
    # while running ~6-8x faster and using 4x less RAM than 3-pass 2x blur.
    div = max(2.0, min(5.0, 2.0 + float(glow_size) * 0.14))
    small_w = max(2, int(round(mask_w / div)))
    small_h = max(2, int(round(mask_h / div)))
    for _ in range(2):
        down = img.scaled(
            small_w,
            small_h,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        img = down.scaled(
            mask_w,
            mask_h,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )

    if not _GLOW_MASK_CACHE:
        _GLOW_MASK_CACHE_BYTES = 0
    old_img = _GLOW_MASK_CACHE.pop(mask_key, None)
    if old_img is not None:
        _GLOW_MASK_CACHE_BYTES = max(0, _GLOW_MASK_CACHE_BYTES - _image_byte_size(old_img))
    _GLOW_MASK_CACHE[mask_key] = img
    _GLOW_MASK_CACHE_BYTES += _image_byte_size(img)
    while len(_GLOW_MASK_CACHE) > _GLOW_MASK_CACHE_MAX or (
        _GLOW_MASK_CACHE_BYTES > _GLOW_MASK_CACHE_MAX_BYTES and len(_GLOW_MASK_CACHE) > 1
    ):
        _, evicted = _GLOW_MASK_CACHE.popitem(last=False)
        _GLOW_MASK_CACHE_BYTES = max(0, _GLOW_MASK_CACHE_BYTES - _image_byte_size(evicted))
    return img


def _get_glyph_sprite(
    text: str,
    font: QFont,
    *,
    text_color: QColor,
    glow_enabled: bool,
    glow_size: int,
    glow_alpha: int,
    glow_color: QColor,
    stroke_enabled: bool,
    stroke_width: float,
    stroke_color: QColor,
    shadow_enabled: bool,
    shadow_color: QColor,
    dpr_override: float | None = None,
) -> _GlyphSprite | None:
    """Render or retrieve a resolution-keyed vector-path glyph sprite with soft halo, shadow & outline."""
    if not text or text.isspace():
        return None

    eff_glow_on = bool(glow_enabled and glow_size > 0 and glow_alpha > 0)
    eff_stroke_on = bool(stroke_enabled and stroke_width > 0.0)
    eff_shadow_on = bool(shadow_enabled)

    font_family = font.family()
    pixel_size = max(8, font.pixelSize())
    font_weight = int(font.weight())
    font_italic = bool(font.italic())
    q_stroke = round(float(stroke_width), 2) if eff_stroke_on else 0.0

    dpr = _GLYPH_SUPERSAMPLE_DPR if dpr_override is None else max(1.0, dpr_override)
    sprite_key = (
        dpr,
        text,
        font_family,
        pixel_size,
        font_weight,
        font_italic,
        int(text_color.rgba()),
        eff_glow_on,
        int(glow_size) if eff_glow_on else 0,
        int(glow_alpha) if eff_glow_on else 0,
        int(glow_color.rgba()) if eff_glow_on else 0,
        eff_stroke_on,
        q_stroke,
        int(stroke_color.rgba()) if eff_stroke_on else 0,
        eff_shadow_on,
        int(shadow_color.rgba()) if eff_shadow_on else 0,
    )
    cached = _GLYPH_SPRITE_CACHE.get(sprite_key)
    if cached is not None:
        _GLYPH_SPRITE_CACHE.move_to_end(sprite_key)
        return cached

    path = QPainterPath()
    path.addText(0.0, 0.0, font, text)
    brect = path.boundingRect()
    if brect.isEmpty():
        return None

    glow_pad = (float(glow_size) + 6.0) if eff_glow_on else 0.0
    stroke_pad = (q_stroke + 2.5) if eff_stroke_on else 0.0
    shadow_pad = 5.5 if eff_shadow_on else 0.0
    pad = math.ceil(max(glow_pad, stroke_pad, shadow_pad, 2.0))

    offset_x = float(math.floor(brect.left()) - pad)
    offset_y = float(math.floor(brect.top()) - pad)
    logical_w = max(2, int(math.ceil(brect.right()) + pad - offset_x))
    logical_h = max(2, int(math.ceil(brect.bottom()) + pad - offset_y))

    max_side = max(logical_w, logical_h)
    if max_side * dpr > _GLYPH_MAX_PHYS_SIDE:
        dpr = max(1.0, _GLYPH_MAX_PHYS_SIDE / float(max_side))
    phys_w = max(4, int(round(logical_w * dpr)))
    phys_h = max(4, int(round(logical_h * dpr)))

    canvas = QImage(phys_w, phys_h, QImage.Format.Format_ARGB32_Premultiplied)
    canvas.fill(Qt.GlobalColor.transparent)

    cp = QPainter(canvas)
    try:
        cp.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cp.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        # 1. Soft blurred airbrush halo glow built & tinted at 1x logical resolution, then
        #    composited smoothly onto the 2x supersampled canvas (6-8x faster, identical velvety glow).
        if eff_glow_on:
            mask_key = (
                text,
                font_family,
                pixel_size,
                font_weight,
                font_italic,
                int(glow_size),
                logical_w,
                logical_h,
                1.0,
            )
            glow_mask = _build_glow_mask(
                mask_key, path, offset_x, offset_y, logical_w, logical_h, int(glow_size), 1.0
            )
            glow_layer = QImage(logical_w, logical_h, QImage.Format.Format_ARGB32_Premultiplied)
            glow_layer.fill(Qt.GlobalColor.transparent)
            gp = QPainter(glow_layer)
            try:
                gp.fillRect(glow_layer.rect(), _with_alpha(glow_color, int(glow_alpha)))
                gp.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
                gp.drawImage(0, 0, glow_mask)
            finally:
                gp.end()
            cp.drawImage(canvas.rect(), glow_layer)

        cp.scale(dpr, dpr)
        cp.translate(-offset_x, -offset_y)

        # 2. Crisp offset drop shadow.
        if eff_shadow_on:
            cp.save()
            cp.translate(2.5, 2.5)
            shadow_a = min(shadow_color.alpha(), 168)
            cp.fillPath(path, _with_alpha(shadow_color, shadow_a))
            cp.restore()

        # 3. True vector path outline.
        if eff_stroke_on:
            pen = QPen(
                stroke_color,
                q_stroke * 2.0,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin,
            )
            cp.strokePath(path, pen)

        # 4. Crisp filled vector glyph face.
        cp.fillPath(path, text_color)
    finally:
        cp.end()

    global _GLYPH_SPRITE_CACHE_BYTES
    pix = QPixmap.fromImage(canvas)
    pix.setDevicePixelRatio(dpr)
    entry_bytes = max(0, int(phys_w) * int(phys_h) * 4)
    sprite = _GlyphSprite(
        pixmap=pix,
        offset_x=offset_x,
        offset_y=offset_y,
        logical_w=float(logical_w),
        logical_h=float(logical_h),
        byte_size=entry_bytes,
    )
    if not _GLYPH_SPRITE_CACHE:
        _GLYPH_SPRITE_CACHE_BYTES = 0
    old_sprite = _GLYPH_SPRITE_CACHE.pop(sprite_key, None)
    if old_sprite is not None:
        _GLYPH_SPRITE_CACHE_BYTES = max(0, _GLYPH_SPRITE_CACHE_BYTES - _sprite_byte_size(old_sprite))
    _GLYPH_SPRITE_CACHE[sprite_key] = sprite
    _GLYPH_SPRITE_CACHE_BYTES += entry_bytes
    while len(_GLYPH_SPRITE_CACHE) > _GLYPH_SPRITE_CACHE_MAX or (
        _GLYPH_SPRITE_CACHE_BYTES > _GLYPH_SPRITE_CACHE_MAX_BYTES and len(_GLYPH_SPRITE_CACHE) > 1
    ):
        _, evicted = _GLYPH_SPRITE_CACHE.popitem(last=False)
        _GLYPH_SPRITE_CACHE_BYTES = max(0, _GLYPH_SPRITE_CACHE_BYTES - _sprite_byte_size(evicted))
    return sprite


def _is_wayland_qpa() -> bool:
    """Return True when Qt is running on a native Wayland QPA plugin."""
    app = QGuiApplication.instance()
    if app is None:
        return False
    return str(app.platformName() or "").strip().lower().startswith("wayland")


def _resolve_lyric_position_ms(frame: ActiveLyricFrame) -> int:
    """Return offset-adjusted lyric position for word karaoke sweep with backward-compatible fallback."""
    lyric_pos = getattr(frame, "lyric_position_ms", None)
    if lyric_pos is not None and (lyric_pos != 0 or frame.position_ms == 0):
        return int(lyric_pos)
    return int(frame.position_ms)


def _clamp(value: float, lo: float, hi: float) -> float:
    if value < lo:
        return lo
    if value > hi:
        return hi
    return value


def _classic_span_profile(interval_ms: float, char_count: int) -> tuple[str, float]:
    """Port of LimbusLyric v2.1.1 progressive reveal pacing profile."""
    interval = float(interval_ms)
    n = max(1, int(char_count))
    if interval >= 7000.0 or interval <= 0.0:
        return ("sparse", 0.0)
    if n <= 5:
        lead = {1: 0.70, 2: 0.95, 3: 1.10, 4: 1.25, 5: 1.40}.get(n, 1.20)
        hi = min(1350.0, interval * 0.42)
        tail = _clamp(interval * lead / (n + lead), min(110.0, hi), hi)
        return ("short", tail)
    if interval <= 1600.0:
        tail = min(280.0, max(120.0, interval * 0.10), interval * 0.20)
        return ("short", tail)
    if n >= 13 or interval >= 4800.0:
        weight = (
            0.60 * _clamp((n - 10.0) / 10.0, 0.0, 1.0)
            + 0.40 * _clamp((interval - 3200.0) / 3000.0, 0.0, 1.0)
        )
        hi = min(2100.0, interval * 0.44)
        tail = _clamp(max(900.0, interval * (0.33 + 0.07 * weight)), min(900.0, hi), hi)
        return ("long", tail)
    weight = (
        0.55 * _clamp((n - 6.0) / 7.0, 0.0, 1.0)
        + 0.45 * _clamp((interval - 1800.0) / 3000.0, 0.0, 1.0)
    )
    hi = min(1150.0, interval * 0.34)
    tail = _clamp(max(390.0, interval * (0.23 + 0.07 * weight)), min(390.0, hi), hi)
    return ("medium", tail)


def _classic_visual_ms_per_char(interval_ms: float, char_count: int) -> float:
    """Legacy LimbusLyric upper bound on per-character reveal time (185..305 ms/char)."""
    interval = float(interval_ms)
    n = max(1, int(char_count))
    if interval <= 0.0 or interval >= 7000.0:
        return 260.0
    density = _clamp((interval / float(n)) / 420.0, 0.0, 1.0)
    return 185.0 + 120.0 * density


def _classic_char_step_ms(interval_ms: float, char_count: int) -> float:
    """Compute adaptive per-character reveal step (ms) for ordinary LRC / translation lines."""
    interval = float(interval_ms)
    n = max(1, int(char_count))
    if interval <= 0.0 or interval >= 7000.0:
        span = min(3400.0, max(950.0, 700.0 + n * 150.0))
    else:
        _, tail = _classic_span_profile(interval, n)
        span = max(80.0, interval - tail)
    cap_ms = min(320.0, _classic_visual_ms_per_char(interval, n))
    return _clamp(span / float(n), 18.0, cap_ms)


def _stable_seed(text: str) -> int:
    """Deterministic 32-bit seed independent of PYTHONHASHSEED."""
    return zlib.crc32(text.encode("utf-8", errors="replace")) & 0xFFFFFFFF


def _parse_color(value: str, fallback: str) -> QColor:
    c = QColor(str(value or "").strip())
    if c.isValid():
        return c
    fb = QColor(fallback)
    return fb if fb.isValid() else QColor(255, 255, 255)


def _with_alpha(color: QColor, alpha: int) -> QColor:
    out = QColor(color)
    out.setAlpha(max(0, min(255, int(alpha))))
    return out


def _get_extrude_sprite(text: str, font: QFont, shadow_color: QColor) -> _GlyphSprite | None:
    return _get_glyph_sprite(
        text, font, text_color=_with_alpha(shadow_color, 220),
        glow_enabled=False, glow_size=0, glow_alpha=0, glow_color=shadow_color,
        stroke_enabled=False, stroke_width=0.0, stroke_color=shadow_color,
        shadow_enabled=False, shadow_color=shadow_color, dpr_override=1.0,
    )



def _get_plane_sprite(text: str, font: QFont, is_sub: bool, shadow_color: QColor) -> _GlyphSprite | None:
    return _get_glyph_sprite(
        text, font, text_color=_with_alpha(shadow_color, 215),
        glow_enabled=True, glow_size=6 if is_sub else 8, glow_alpha=150, glow_color=shadow_color,
        stroke_enabled=False, stroke_width=0.0, stroke_color=shadow_color,
        shadow_enabled=False, shadow_color=shadow_color, dpr_override=1.0,
    )



def _is_latin_word_char(ch: str) -> bool:
    if not ch:
        return False
    code = ord(ch)
    if code <= 0x024F and ch.isalnum():
        return True
    return ch in ("'", "’", "-")


def _is_predominantly_western(text: str) -> bool:
    """Return True when the text is predominantly Latin/Western letters."""
    latin = 0
    total = 0
    for ch in text or "":
        if ch.isalpha():
            total += 1
            if ord(ch) <= 0x024F:
                latin += 1
    return latin >= 2 and total > 0 and (latin / float(total)) >= 0.60


def _detect_char_script(ch: str) -> str:
    """Classify a leading character as 'ja', 'ko', 'western', or 'default'."""
    if not ch:
        return "default"
    code = ord(ch)
    if (0x3040 <= code <= 0x30FF) or (0x31F0 <= code <= 0x31FF):
        return "ja"
    if (0xAC00 <= code <= 0xD7AF) or (0x1100 <= code <= 0x11FF) or (0x3130 <= code <= 0x318F):
        return "ko"
    if 0x0021 <= code <= 0x024F and (ch.isalnum() or ch in ("'", "’", "-")):
        return "western"
    return "default"


def _placement_overlap_ratio(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    left = max(a[0], b[0])
    top = max(a[1], b[1])
    right = min(a[2], b[2])
    bottom = min(a[3], b[3])
    if right <= left or bottom <= top:
        return 0.0
    inter = (right - left) * (bottom - top)
    area_a = max(1.0, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(1.0, (b[2] - b[0]) * (b[3] - b[1]))
    return inter / max(1.0, min(area_a, area_b))


def _placement_angle_gap(a: float, b: float) -> float:
    gap = abs(float(a) - float(b)) % 180.0
    return min(gap, 180.0 - gap)


def _placement_visible_boxes(
    box: tuple[float, float, float, float],
    area: PixelBounds,
    horizontal_wrap: bool,
) -> list[tuple[float, float, float, float]]:
    boxes = [box]
    if not horizontal_wrap or area.width <= 1.0:
        return boxes
    w = area.width
    if box[0] < area.left:
        boxes.append((box[0] + w, box[1], box[2] + w, box[3]))
    if box[2] > area.right:
        boxes.append((box[0] - w, box[1], box[2] - w, box[3]))
    return boxes


def _invisible_cluster(text: str) -> bool:
    # Preserve joined emoji and other visible clusters containing format controls.
    return all(unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") for ch in text)


def split_graphemes(text: str) -> list[tuple[str, int, int]]:
    """Split text into user-perceived grapheme clusters with ``(cluster, start, end)`` spans."""
    if not text:
        return []
    clusters: list[tuple[str, int, int]] = []
    n = len(text)
    i = 0
    while i < n:
        start = i
        i += 1
        while i < n:
            ch = text[i]
            prev = text[i - 1]
            cat = unicodedata.category(ch)
            code = ord(ch)
            # Combine combining marks, variation selectors, skin-tone modifiers, and ZWJ sequences.
            if (
                cat in ("Mn", "Mc", "Me")
                or (0xFE00 <= code <= 0xFE0F)
                or (0xE0100 <= code <= 0xE01EF)
                or (0x1F3FB <= code <= 0x1F3FF)
                or ch == "\u200d"
                or prev == "\u200d"
            ):
                i += 1
            else:
                break
        clusters.append((text[start:i], start, i))
    return clusters


@dataclass
class _MeasuredGrapheme:
    text: str
    char_start: int
    char_end: int
    size_px: float
    left_bearing: float
    advance: float
    ascent: float
    descent: float
    start_x: float
    font_family: str = ""


def compute_balanced_rows(glyphs: list[_MeasuredGrapheme], width_limit: float) -> list[tuple[int, int]]:
    """Knuth-Plass-style balanced CJK/Latin line wrapping that never splits English words."""
    n = len(glyphs)
    if n == 0:
        return []

    def span_width(start: int, end: int) -> float:
        last = glyphs[end - 1]
        return (last.start_x + last.advance) - glyphs[start].start_x

    full = span_width(0, n)
    limit = max(1.0, float(width_limit))
    if full <= limit:
        end = n
        while end > 0 and glyphs[end - 1].text.isspace():
            end -= 1
        return [(0, end)] if end > 0 else []

    stops: list[int] = [0]
    for i in range(1, n):
        left_ch = glyphs[i - 1].text[0]
        right_ch = glyphs[i].text[0]
        if right_ch.isspace() or right_ch in _FORBIDDEN_LINE_START:
            continue
        if left_ch in _FORBIDDEN_LINE_END:
            continue
        if _is_latin_word_char(left_ch) and _is_latin_word_char(right_ch):
            continue
        stops.append(i)
    stops.append(n)

    row_est = max(1, math.ceil(full / limit))
    target = max(1.0, full / row_est)
    m = len(stops)
    costs = [math.inf] * m
    path = [0] * m
    costs[0] = 0.0

    for j in range(1, m):
        end = stops[j]
        while end > stops[j - 1] and glyphs[end - 1].text.isspace():
            end -= 1
        for k in range(j - 1, -1, -1):
            start = stops[k]
            while start < end and glyphs[start].text.isspace():
                start += 1
            if start >= end:
                continue
            span = span_width(start, end)
            if span > limit and k < j - 1:
                break
            delta = (span - target) / target
            orphan = 2.0 if (end - start <= 2 and n > 4 and span < target * 0.74) else 0.0
            score = costs[k] + delta * delta + orphan + 0.18
            if score < costs[j]:
                costs[j] = score
                path[j] = k

    rows: list[tuple[int, int]] = []
    j = m - 1
    while j > 0:
        k = path[j]
        start = stops[k]
        end = stops[j]
        while start < end and glyphs[start].text.isspace():
            start += 1
        while end > start and glyphs[end - 1].text.isspace():
            end -= 1
        if end > start:
            rows.append((start, end))
        j = k
    rows.reverse()
    return rows


def _map_word_timings(
    primary_text: str,
    words: tuple[LyricWord, ...],
) -> list[tuple[float, float]] | None:
    """Map each character index in ``primary_text`` to an interpolated ``(start_ms, end_ms)`` span."""
    if not primary_text or not words:
        return None
    n = len(primary_text)
    timings: list[tuple[float, float] | None] = [None] * n
    cursor = 0
    matched_chars = 0

    for w in words:
        token = single_line_text(w.text or "")
        if not token:
            continue
        start_ms = float(w.start_ms)
        end_ms = float(max(w.end_ms, w.start_ms + 1))

        pos = primary_text.find(token, cursor)
        if pos < 0:
            stripped = token.strip()
            if stripped:
                pos = primary_text.find(stripped, cursor)
                token = stripped
        if pos < 0:
            continue

        tlen = len(token)
        dur = max(1.0, end_ms - start_ms)
        for offset in range(tlen):
            idx = pos + offset
            if idx >= n:
                break
            f0 = offset / tlen
            f1 = (offset + 1) / tlen
            timings[idx] = (start_ms + f0 * dur, start_ms + f1 * dur)
            matched_chars += 1
        cursor = pos + tlen

    if matched_chars == 0:
        return None

    # Fill any unmatched gap characters smoothly from nearest neighbors.
    first_valid = next((t for t in timings if t is not None), (0.0, 1.0))
    last_span = first_valid
    filled: list[tuple[float, float]] = []
    for t in timings:
        if t is not None:
            last_span = t
            filled.append(t)
        else:
            filled.append(last_span)
    return filled


@dataclass
class _Glyph:
    text: str
    size_px: float
    x: float
    baseline: float
    ascent: float
    descent: float
    center_offset: float
    width: float
    is_sub: bool
    delay_ms: int
    index: int = 0
    primary_index: int = -1
    geom_x: float = 0.5
    shuffle_order: float = 0.0
    glyph_seed: int = 0
    word_start_ms: float | None = None
    word_end_ms: float | None = None
    font_family: str = ""


@dataclass
class _LyricBlock:
    box: QRectF
    transform: QTransform
    glyphs: list[_Glyph]
    primary_count: int
    width: float
    height: float
    seed: int
    enter_style: EntranceStyle
    exit_style: ExitStyle
    attack_ms: int
    exit_ms: int
    entry_ms: int
    primary_text: str
    secondary_text: str
    has_word_timings: bool
    angle_deg: float = 0.0
    exit_flavor: float = 0.5
    word_base_ms: float = -1.0
    enhanced_3d: bool = False
    rot_x_deg: float = 0.0
    rot_y_deg: float = 0.0


@dataclass
class _GlyphShakeState:
    cur_x: float = 0.0
    cur_y: float = 0.0
    target_x: float = 0.0
    target_y: float = 0.0
    next_target_ms: float = 0.0


@dataclass(frozen=True)
class _EntryRenderStyle:
    """Immutable effective paint-style snapshot frozen on retiring entries."""

    font_family: str
    font_bold: bool
    font_italic: bool
    font_weight: int
    lyric_opacity: int
    text_color: str
    secondary_color: str
    highlight_color: str
    glow_enabled: bool
    glow_size: int
    glow_alpha: int
    glow_color: str
    stroke_enabled: bool
    stroke_width: float
    stroke_color: str
    shadow_enabled: bool
    shadow_color: str


@dataclass
class _LineEntry:
    entry_id: int
    line_index: int
    born_ms: float
    block: _LyricBlock
    fade_at_ms: float | None = None
    frozen_position_ms: float = 0.0
    frozen_word_progress: float = 0.0
    words: tuple[LyricWord, ...] = field(default_factory=tuple)
    shake_states: list[_GlyphShakeState] = field(default_factory=list)
    last_shake_ms: float = 0.0
    line_start_ms: float = -1.0
    line_interval_ms: float = 0.0
    max_reveal_ms: float = 0.0
    override_line_index: int = -1
    started_by_seek: bool = False
    seek_reveal_offset_ms: float = 0.0
    frozen_reveal_ms: float | None = None
    pause_accum_ms: float = 0.0
    paused_since_ms: float | None = None
    depth_level: int = 0
    frozen_style: _EntryRenderStyle | None = None
    resume_exit: tuple[ExitStyle, int] | None = None
    last_exit_alpha: float = 1.0


class TeleprompterWindow(GpuOverlayWindow):
    """Full-screen transparent click-through 3D artistic lyric teleprompter overlay."""

    _stack_gl_on_top = True

    def __init__(
        self,
        window_helper: OverlayWindowHelper | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._window_helper = window_helper
        self._palette: ThemePalette = DEFAULT_PALETTE

        # Teleprompter config state (matches config.py default_settings()["overlays"]["teleprompter"])
        self._enabled: bool = True
        self._mode_enabled: bool = True
        self._art_style: str = "classic_bus"
        self._bilingual_mode: BilingualDisplayMode = "bilingual"
        self._last_bilingual_mode: BilingualDisplayMode = "bilingual"
        self._font_family: str = ""
        self._font_bold: bool = False
        self._font_italic: bool = False
        self._font_weight: int = 50
        self._lyric_opacity: int = 100
        self._rise_speed: int = 1
        self._western_entrance_style: str = "inherit"
        self._exit_profiles: dict[str, dict[str, Any]] = {}
        self._translation_scale_pct: int = 74
        self._translation_gap_px: int = 8
        self._base_font_size: float = 46.0
        self._line_font_scale: float = 1.0
        self._char_font_scale: float = 1.0
        self._line_size_enabled: bool = False
        self._line_size_mode: str = "relative"
        self._line_size_min_pt: int = 18
        self._line_size_max_pt: int = 40
        self._line_size_delta_pct: int = 25
        self._line_size_distribution: str = "uniform"
        self._line_size_overrides: dict[str, Any] = {}
        self._char_random_enabled: bool = True
        self._char_size_min: int = 0
        self._char_size_max: int = 0
        self._char_size_scope: str = "absolute"
        self._char_size_delta_pct: int = 25
        self._char_size_mode: str = "uniform"
        self._char_avoid_adjacent_equal: bool = True
        self._typography_seed: int = 0
        self._char_jitter: float = 0.09
        self._letter_spacing: float = 2.0
        self._font_ja_enabled: bool = False
        self._font_ja: str = ""
        self._font_ko_enabled: bool = False
        self._font_ko: str = ""
        self._font_western_enabled: bool = False
        self._font_western: str = ""
        self._tilt_enabled: bool = True
        self._tilt_max_deg: float = 30.0
        self._angle_min: float = -30.0
        self._angle_max: float = 30.0
        self._perspective_enabled: bool = True
        self._perspective_strength: float = 22.0
        self._persp_x_strength: int = 44
        self._persp_y_strength: int = 51
        self._persp_compensation: int = 16
        self._focus_3d_enabled: bool = False
        self._focus_3d_avoid: bool = True
        self._focus_3d_area: tuple[float, float, float, float] = DEFAULT_FOCUS_AREA
        self._shake_intensity: int = 4
        self._shake_speed: int = 125
        self._depth_enabled: bool = True
        self._depth_strength_pct: int = 25
        self._depth_layers: int = 5
        self._visible_subtitle_count: int = 1
        self._entrance_style: EntranceStyle = EntranceStyle.SMART
        self._exit_style: ExitStyle = ExitStyle.FADE
        self._exit_flavor: float = 0.5
        self._stagger_ms: int = 48
        self._min_stay_ms: int = 1400
        self._max_stay_sec: int = 15
        self._min_stay_max_extra_hold: int = 3
        self._fade_ms: int = 520
        self._karaoke_sweep: bool = True
        self._glow_enabled: bool = True
        self._glow_size: int = 14
        self._glow_alpha: int = 42
        self._glow_color: str = ""
        self._stroke_enabled: bool = False
        self._stroke_width: float = 2.0
        self._stroke_color: str = "#261A30"
        self._shadow_enabled: bool = True
        self._shadow_color: str = "#000000"
        self._text_color: str = ""
        self._horizontal_wrap: bool = True
        self._climax_boost_enabled: bool = False
        self._audio_emphasis_enabled: bool = False
        self._audio_emphasis_scale_pct: int = 120
        self._audio_emphasis_trigger_pct: int = 60
        self._audio_emphasis_full_pct: int = 85
        self._audio_emphasis_min_delta_pct: int = 15
        self._audio_energy_baseline: float = 0.0
        self._random_position: bool = True
        self._edge_guard: bool = True
        self._avoid_taskbar: bool = True
        self._region_safe_pct: int = 0
        self._target_screen: str = "__primary__"
        self._bound_screen: QScreen | None = None
        self._screen_signals_connected: bool = False
        self._seed_salt: int = 0
        self._exclude_from_capture: bool = False
        self._display_area: DisplayAreaConfig = DisplayAreaConfig()
        self._placement_recent: list[tuple[float, float, float]] = []

        # Live runtime playback & entry state
        self._overlay_visible: bool = False
        self._hide_after_fade_out: bool = False
        self._surface_fade: float = 1.0
        self._surface_fade_active: bool = False
        self._surface_fade_from: float = 1.0
        self._surface_fade_target: float = 1.0
        self._surface_fade_started_ms: float = 0.0
        self._surface_fade_dur_ms: float = 650.0
        self._fade_out_gen: int = 0
        self._preview_temp_shown: bool = False
        self._guide_only_preview: bool = False
        self._guide_mode: str = "display_area"
        self._guide_area: DisplayAreaConfig = self._display_area
        self._guide_until_ms: float = 0.0
        self._last_guide_pill_rect: QRectF | None = None
        self._prev_dirty_rect: QRect = QRect()
        self._last_painted_dirty_rect: QRect = QRect()
        self._font_cache: dict[tuple[str, int, int, bool], QFont] = {}
        self._prewarm_queue: deque[tuple[str, float, bool, str]] = deque()
        self._prewarm_next_key: tuple[Any, ...] = ()

        self._entries: list[_LineEntry] = []
        self._next_entry_id: int = 1
        self._current_line_index: int = -1
        self._track_key: str = ""
        self._lyric_revision: int = -1
        self._rendered_line_sig: tuple[str, int, str, str] | None = None
        self._max_stay_retired_sig: tuple[str, int, str, str] | None = None
        self._rendered_is_last_line: bool = False
        self._faded_end_line_sig: tuple[str, int, str, str] | None = None
        self._faded_end_finished: bool = False
        self._faded_line_pos_ms: float | None = None
        self._last_rendered_line_end_ms: float = 0.0
        self._last_rendered_track_duration_ms: float = 0.0
        self._last_frame: ActiveLyricFrame | None = None
        self._last_frame_ms: float = 0.0
        self._is_playing: bool = False
        self._position_ms: float = 0.0
        self._word_progress: float = 0.0

        # Smoothed climax surge energy (0.0..1.0)
        self._target_climax: float = 0.0
        self._smooth_climax: float = 0.0

        # Window attributes: frameless, topmost, translucent, non-focusable, click-through
        self.setWindowTitle("WuxianLyric Teleprompter")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        # 60 FPS animation timer (runs ONLY while visible and actively animating)
        self._anim_timer = QTimer(self)
        self._anim_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._anim_timer.setInterval(_ANIM_INTERVAL_MS)
        self._anim_timer.timeout.connect(self._on_anim_tick)

        # Single-shot wake timer for future transitions (min-stay expiration, guide fade start)
        self._wake_timer = QTimer(self)
        self._wake_timer.setSingleShot(True)
        self._wake_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._wake_timer.timeout.connect(self._on_wake_tick)

        self.refresh_screen_geometry()
        self._apply_platform_window_config()

        app = QGuiApplication.instance()
        if app is not None:
            try:
                app.primaryScreenChanged.connect(self._on_screen_topology_changed)
                app.screenAdded.connect(self._on_screen_topology_changed)
                app.screenRemoved.connect(self._on_screen_topology_changed)
                self._screen_signals_connected = True
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def set_mode_enabled(self, enabled: bool) -> None:
        """Record whether Teleprompter mode itself is currently enabled."""
        val = bool(enabled)
        self._enabled = val
        self._mode_enabled = val
        if val:
            self._guide_only_preview = False

    def _is_classic_bus_family(self) -> bool:
        return self._art_style in _ART_STYLES

    def set_low_perf_opt(self, enabled: bool) -> None:
        if enabled == self._low_perf_opt:
            return
        super().set_low_perf_opt(enabled)
        self._prewarm_queue.clear()
        self._prewarm_next_key = ()
        _clear_sprite_caches()
        self._sync_timers()
        self._request_dirty_update(full=True)

    def set_retro_mode(self, enabled: bool) -> None:
        if self._retro_mode == enabled:
            return
        super().set_retro_mode(enabled)
        self._prewarm_queue.clear()
        self._prewarm_next_key = ()
        self._smooth_climax = self._target_climax = 0.0
        if enabled:
            _clear_sprite_caches()
            self._font_cache.clear()
            self._surface_fade_active = False
            self._surface_fade = 1.0
            active = self._active_entry()
            self._entries = [active] if active is not None else []
            if self._hide_after_fade_out:
                self._entries.clear()
                self._finish_fade_out_hide(self._fade_out_gen)
                return
        if self._entries:
            self._enforce_visible_subtitle_stack(self._now_ms())
            self._relayout_existing_entries(include_retiring=True)
            if not enabled:
                for entry in self._entries:
                    entry.max_reveal_ms = max(entry.max_reveal_ms, float(entry.block.entry_ms))
        self._sync_timers()

    def apply_config(
        self,
        tp_cfg: Mapping[str, Any] | dict[str, Any],
        palette: ThemePalette | None = None,
    ) -> None:
        """Apply teleprompter settings dict and theme palette with instant live re-layout."""
        cfg = tp_cfg if isinstance(tp_cfg, Mapping) else {}
        if palette is not None:
            self._palette = palette

        prev_bmode = self._last_bilingual_mode

        if "enabled" in cfg:
            enabled_val = bool(cfg.get("enabled", self._mode_enabled))
            self._enabled = enabled_val
            self._mode_enabled = enabled_val
            if enabled_val:
                self._guide_only_preview = False
        raw_bmode = str(cfg.get("bilingual_mode", self._bilingual_mode)).strip().lower()
        if raw_bmode in ALL_BILINGUAL_MODES:
            self._bilingual_mode = raw_bmode  # type: ignore[assignment]

        raw_style = str(cfg.get("art_style", self._art_style) or "classic_bus").strip().lower()
        if raw_style == "tilted_card":
            raw_style = "classic_bus_3d"
        self._art_style = raw_style if raw_style in _ART_STYLES else "classic_bus"

        self._font_family = str(cfg.get("font_family", self._font_family) or "").strip()
        self._font_bold = bool(cfg.get("font_bold", self._font_bold))
        self._font_italic = bool(cfg.get("font_italic", self._font_italic))
        self._font_weight = max(1, min(99, int(self._float_cfg(cfg, "font_weight", float(self._font_weight)))))
        self._lyric_opacity = max(10, min(100, int(self._float_cfg(cfg, "lyric_opacity", float(self._lyric_opacity)))))
        self._rise_speed = max(0, min(5, int(self._float_cfg(cfg, "rise_speed", float(self._rise_speed)))))
        if "western_entrance_style" in cfg:
            raw_west = str(cfg.get("western_entrance_style") or "inherit").strip().lower()
            if raw_west == "inherit":
                self._western_entrance_style = "inherit"
            else:
                try:
                    self._western_entrance_style = EntranceStyle(raw_west).value
                except ValueError:
                    self._western_entrance_style = "inherit"
        if "exit_profiles" in cfg and isinstance(cfg.get("exit_profiles"), Mapping):
            self._exit_profiles = {
                str(k): dict(v)
                for k, v in cfg["exit_profiles"].items()
                if isinstance(v, Mapping)
            }
        self._translation_scale_pct = max(
            45, min(100, int(self._float_cfg(cfg, "translation_scale_pct", float(self._translation_scale_pct))))
        )
        self._translation_gap_px = max(
            0, min(40, int(self._float_cfg(cfg, "translation_gap_px", float(self._translation_gap_px))))
        )
        self._base_font_size = _clamp(self._float_cfg(cfg, "base_font_size", self._base_font_size), 18.0, 140.0)
        self._line_font_scale = _clamp(self._float_cfg(cfg, "line_font_scale", self._line_font_scale), 0.4, 2.5)
        self._char_font_scale = _clamp(self._float_cfg(cfg, "char_font_scale", self._char_font_scale), 0.4, 2.5)

        self._line_size_enabled = bool(cfg.get("line_size_enabled", self._line_size_enabled))
        raw_lmode = str(cfg.get("line_size_mode", self._line_size_mode) or "relative").strip().lower()
        if raw_lmode in ("relative", "absolute"):
            self._line_size_mode = raw_lmode
        self._line_size_min_pt = max(10, min(120, int(self._float_cfg(cfg, "line_size_min_pt", float(self._line_size_min_pt)))))
        self._line_size_max_pt = max(10, min(120, int(self._float_cfg(cfg, "line_size_max_pt", float(self._line_size_max_pt)))))
        if self._line_size_max_pt < self._line_size_min_pt:
            self._line_size_min_pt, self._line_size_max_pt = self._line_size_max_pt, self._line_size_min_pt
        self._line_size_delta_pct = max(0, min(90, int(self._float_cfg(cfg, "line_size_delta_pct", float(self._line_size_delta_pct)))))
        raw_ldist = str(cfg.get("line_size_distribution", self._line_size_distribution) or "uniform").strip().lower()
        if raw_ldist in ("uniform", "center"):
            self._line_size_distribution = raw_ldist
        if "line_size_overrides" in cfg and isinstance(cfg.get("line_size_overrides"), Mapping):
            self._line_size_overrides = dict(cfg["line_size_overrides"])

        self._char_random_enabled = bool(cfg.get("char_random_enabled", self._char_random_enabled))
        raw_cmin = int(self._float_cfg(cfg, "char_size_min", float(self._char_size_min)))
        raw_cmax = int(self._float_cfg(cfg, "char_size_max", float(self._char_size_max)))
        self._char_size_min = 0 if raw_cmin <= 0 else max(10, min(160, raw_cmin))
        self._char_size_max = 0 if raw_cmax <= 0 else max(10, min(160, raw_cmax))
        if self._char_size_min > 0 and self._char_size_max > 0 and self._char_size_max < self._char_size_min:
            self._char_size_min, self._char_size_max = self._char_size_max, self._char_size_min
        raw_cscope = str(cfg.get("char_size_scope", self._char_size_scope) or "absolute").strip().lower()
        if raw_cscope in ("relative", "absolute"):
            self._char_size_scope = raw_cscope
        self._char_size_delta_pct = max(0, min(80, int(self._float_cfg(cfg, "char_size_delta_pct", float(self._char_size_delta_pct)))))
        raw_cmode = str(cfg.get("char_size_mode", self._char_size_mode) or "uniform").strip().lower()
        if raw_cmode in ("uniform", "wave"):
            self._char_size_mode = raw_cmode
        self._char_avoid_adjacent_equal = bool(cfg.get("char_avoid_adjacent_equal", self._char_avoid_adjacent_equal))
        self._typography_seed = int(self._float_cfg(cfg, "typography_seed", float(self._typography_seed)))
        self._char_jitter = _clamp(self._float_cfg(cfg, "char_jitter", self._char_jitter), 0.0, 0.35)
        self._letter_spacing = _clamp(self._float_cfg(cfg, "letter_spacing", self._letter_spacing), -4.0, 100.0)

        self._font_ja_enabled = bool(cfg.get("font_ja_enabled", self._font_ja_enabled))
        if "font_ja" in cfg:
            self._font_ja = str(cfg.get("font_ja") or "").strip()
        self._font_ko_enabled = bool(cfg.get("font_ko_enabled", self._font_ko_enabled))
        if "font_ko" in cfg:
            self._font_ko = str(cfg.get("font_ko") or "").strip()
        self._font_western_enabled = bool(cfg.get("font_western_enabled", self._font_western_enabled))
        if "font_western" in cfg:
            self._font_western = str(cfg.get("font_western") or "").strip()

        self._tilt_enabled = bool(cfg.get("tilt_enabled", self._tilt_enabled))
        has_angle_bounds = ("angle_min" in cfg) or ("angle_max" in cfg)
        if has_angle_bounds:
            a_min = _clamp(self._float_cfg(cfg, "angle_min", self._angle_min), -90.0, 90.0)
            a_max = _clamp(self._float_cfg(cfg, "angle_max", self._angle_max), -90.0, 90.0)
            if a_min > a_max:
                a_min, a_max = a_max, a_min
            self._angle_min = a_min
            self._angle_max = a_max
            self._tilt_max_deg = max(abs(a_min), abs(a_max))
        elif "tilt_max_deg" in cfg:
            tmd = _clamp(self._float_cfg(cfg, "tilt_max_deg", self._tilt_max_deg), 0.0, 90.0)
            self._tilt_max_deg = tmd
            self._angle_min = -tmd
            self._angle_max = tmd

        self._perspective_enabled = bool(cfg.get("perspective_enabled", self._perspective_enabled))
        self._perspective_strength = _clamp(
            self._float_cfg(cfg, "perspective_strength", self._perspective_strength),
            0.0,
            45.0,
        )
        self._persp_x_strength = max(
            0, min(100, int(self._float_cfg(cfg, "persp_x_strength", float(self._persp_x_strength))))
        )
        self._persp_y_strength = max(
            0, min(100, int(self._float_cfg(cfg, "persp_y_strength", float(self._persp_y_strength))))
        )
        self._persp_compensation = max(
            0, min(100, int(self._float_cfg(cfg, "persp_compensation", float(self._persp_compensation))))
        )
        self._focus_3d_enabled = bool(cfg.get("focus_3d_enabled", self._focus_3d_enabled))
        self._focus_3d_avoid = bool(cfg.get("focus_3d_avoid", self._focus_3d_avoid))
        if "focus_3d_area" in cfg:
            self._focus_3d_area = _sanitize_focus_rect(cfg["focus_3d_area"])
        if self._guide_mode == "focus_3d" and self._art_style != "classic_bus_3d":
            self._guide_until_ms = 0.0
            self._guide_mode = "display_area"
        self._shake_intensity = max(
            0, min(15, int(self._float_cfg(cfg, "shake_intensity", float(self._shake_intensity))))
        )
        self._shake_speed = max(
            20, min(250, int(self._float_cfg(cfg, "shake_speed", float(self._shake_speed))))
        )
        prev_depth_enabled = self._depth_enabled
        prev_depth_layers = self._depth_layers
        self._depth_enabled = bool(cfg.get("depth_enabled", self._depth_enabled))
        self._depth_strength_pct = max(
            0, min(100, int(self._float_cfg(cfg, "depth_strength_pct", float(self._depth_strength_pct))))
        )
        self._depth_layers = max(
            2, min(16, int(self._float_cfg(cfg, "depth_layers", float(self._depth_layers))))
        )
        if not self._depth_enabled:
            for e in self._entries:
                e.depth_level = 0
        elif not prev_depth_enabled:
            for e in self._entries:
                e.depth_level = self._assign_birth_depth(e.block.seed)
        elif self._depth_layers != prev_depth_layers:
            max_lvl = max(0, self._depth_layers - 1)
            for e in self._entries:
                e.depth_level = min(e.depth_level, max_lvl)
        self._visible_subtitle_count = max(
            1, min(5, int(self._float_cfg(cfg, "visible_subtitle_count", float(self._visible_subtitle_count))))
        )

        self._entrance_style = self._coerce_entrance_style(cfg.get("entrance_style", self._entrance_style))
        self._exit_style = self._coerce_exit_style(cfg.get("exit_style", self._exit_style))
        self._exit_flavor = _clamp(self._float_cfg(cfg, "exit_flavor", self._exit_flavor), 0.0, 1.0)
        self._stagger_ms = max(0, min(120, int(self._float_cfg(cfg, "stagger_ms", float(self._stagger_ms)))))
        self._min_stay_ms = max(0, min(10000, int(self._float_cfg(cfg, "min_stay_ms", float(self._min_stay_ms)))))
        max_stay = max(0, min(120, int(self._float_cfg(cfg, "max_stay_sec", float(self._max_stay_sec)))))
        if not max_stay or max_stay > self._max_stay_sec:
            self._max_stay_retired_sig = None
        self._max_stay_sec = max_stay
        self._min_stay_max_extra_hold = max(
            0, min(6, int(self._float_cfg(cfg, "min_stay_max_extra_hold", float(self._min_stay_max_extra_hold))))
        )
        self._fade_ms = max(0, min(300000, int(self._float_cfg(cfg, "fade_ms", float(self._fade_ms)))))

        self._karaoke_sweep = bool(cfg.get("karaoke_sweep", self._karaoke_sweep))
        self._glow_enabled = bool(cfg.get("glow_enabled", self._glow_enabled))
        self._glow_size = max(0, min(48, int(self._float_cfg(cfg, "glow_size", float(self._glow_size)))))
        self._glow_alpha = max(0, min(255, int(self._float_cfg(cfg, "glow_alpha", float(self._glow_alpha)))))
        if "glow_color" in cfg:
            self._glow_color = str(cfg.get("glow_color") or "").strip()
        self._stroke_enabled = bool(cfg.get("stroke_enabled", self._stroke_enabled))
        self._stroke_width = _clamp(self._float_cfg(cfg, "stroke_width", self._stroke_width), 0.0, 12.0)
        if "stroke_color" in cfg:
            self._stroke_color = str(cfg.get("stroke_color") or "#261A30").strip() or "#261A30"
        self._shadow_enabled = bool(cfg.get("shadow_enabled", self._shadow_enabled))
        if "shadow_color" in cfg:
            self._shadow_color = str(cfg.get("shadow_color") or "#000000").strip() or "#000000"
        if "text_color" in cfg:
            self._text_color = str(cfg.get("text_color") or "").strip()
        self._horizontal_wrap = bool(cfg.get("horizontal_wrap", self._horizontal_wrap))
        self._climax_boost_enabled = bool(cfg.get("climax_boost_enabled", self._climax_boost_enabled))
        self._audio_emphasis_enabled = bool(cfg.get("audio_emphasis_enabled", self._audio_emphasis_enabled))
        self._audio_emphasis_scale_pct = max(
            100, min(200, int(self._float_cfg(cfg, "audio_emphasis_scale_pct", float(self._audio_emphasis_scale_pct))))
        )
        self._audio_emphasis_trigger_pct = max(
            5, min(85, int(self._float_cfg(cfg, "audio_emphasis_trigger_pct", float(self._audio_emphasis_trigger_pct))))
        )
        self._audio_emphasis_full_pct = max(
            min(98, self._audio_emphasis_trigger_pct + 10),
            min(98, int(self._float_cfg(cfg, "audio_emphasis_full_pct", float(self._audio_emphasis_full_pct)))),
        )
        self._audio_emphasis_min_delta_pct = max(
            0, min(40, int(self._float_cfg(cfg, "audio_emphasis_min_delta_pct", float(self._audio_emphasis_min_delta_pct))))
        )
        if not (self._climax_boost_enabled or self._audio_emphasis_enabled):
            self._smooth_climax = 0.0
            self._target_climax = 0.0
        self._random_position = bool(cfg.get("random_position", self._random_position))
        self._edge_guard = bool(cfg.get("edge_guard", self._edge_guard))
        prev_avoid_taskbar = self._avoid_taskbar
        prev_target_screen = self._target_screen
        self._avoid_taskbar = bool(cfg.get("avoid_taskbar", self._avoid_taskbar))
        self._region_safe_pct = max(
            0, min(15, int(self._float_cfg(cfg, "region_safe_pct", float(self._region_safe_pct))))
        )
        if "target_screen" in cfg:
            self._target_screen = str(cfg.get("target_screen") or "__primary__").strip() or "__primary__"
        self._seed_salt = int(self._float_cfg(cfg, "seed", float(self._seed_salt)))

        if self._avoid_taskbar != prev_avoid_taskbar or self._target_screen != prev_target_screen:
            self.refresh_screen_geometry()

        if "display_area" in cfg:
            self._display_area = coerce_display_area(cfg.get("display_area"))

        if "exclude_from_capture" in cfg:
            self.set_exclude_from_capture(bool(cfg["exclude_from_capture"]))

        self._font_cache.clear()
        self._prewarm_queue.clear()
        self._prewarm_next_key = ()

        # Strictly clear active lines, retiring history, AND cached _last_frame whenever
        # bilingual_mode changes so stale projected frames are never rebuilt or leaked
        # into retiring history; fresh frames from OverlayManager/PlaybackClockEngine
        # rebuild clean lines immediately.
        if self._bilingual_mode != prev_bmode:
            self._last_bilingual_mode = self._bilingual_mode
            self._entries.clear()
            self._current_line_index = -1
            self._reset_rendered_line_tracking()
            self._last_frame = None
            self._smooth_climax = 0.0
            self._target_climax = 0.0
        elif self._entries and self._mode_enabled:
            self._enforce_visible_subtitle_stack(self._now_ms())
            self._relayout_existing_entries(include_retiring=False)

        if self.isVisible():
            self._request_dirty_update(full=True)
            self._sync_timers()

    @property
    def is_fading_out(self) -> bool:
        """True while executing a graceful fade-out toward automatic window hide."""
        return bool(self._hide_after_fade_out and self.isVisible() and bool(self._entries))

    def _capture_current_render_style(self) -> _EntryRenderStyle:
        """Capture an immutable snapshot of all effective font/color/effect paint settings."""
        eff_text = str(self._text_color or "").strip() or str(self._palette.lyric_primary or "#FFF3EC")
        eff_sec = str(self._palette.lyric_secondary or "#E8DCEB")
        eff_hi = str(self._palette.lyric_highlight or "#F4A8D4")
        eff_glow = str(self._glow_color or "").strip() or str(self._palette.lyric_glow or "#E6A9CC")
        return _EntryRenderStyle(
            font_family=str(self._font_family or ""),
            font_bold=bool(self._font_bold),
            font_italic=bool(self._font_italic),
            font_weight=int(self._font_weight),
            lyric_opacity=int(self._lyric_opacity),
            text_color=eff_text,
            secondary_color=eff_sec,
            highlight_color=eff_hi,
            glow_enabled=bool(self._glow_enabled),
            glow_size=int(self._glow_size),
            glow_alpha=int(self._glow_alpha),
            glow_color=eff_glow,
            stroke_enabled=bool(self._stroke_enabled),
            stroke_width=float(self._stroke_width),
            stroke_color=str(self._stroke_color or "#261A30"),
            shadow_enabled=bool(self._shadow_enabled),
            shadow_color=str(self._shadow_color or "#000000"),
        )

    def prepare_track_switch(self, new_track_key: str) -> None:
        """Smoothly retire active lines of the outgoing track BEFORE new-track styles apply."""
        key = str(new_track_key or "").strip()
        if not key or not self._track_key or key == self._track_key:
            return
        now_ms = self._now_ms()
        prev_pos_ms = self._effective_position_ms(now_ms)
        prev_playing = self._is_playing
        prev_word_progress = self._word_progress
        if self._entries:
            self._retire_all_unfaded(
                now_ms,
                immediate=True,
                freeze_visible=True,
                freeze_pos_ms=prev_pos_ms,
                freeze_playing=prev_playing,
                freeze_word_progress=prev_word_progress,
            )
            # Lock complete outgoing render style onto EVERY outgoing entry (both freshly
            # retired lines and lines that were already fading out before the track switch).
            style_snap = self._capture_current_render_style()
            for entry in self._entries:
                if entry.frozen_style is None:
                    entry.frozen_style = style_snap
                if self._font_family:
                    for g in entry.block.glyphs:
                        if not g.font_family:
                            g.font_family = self._font_family
        self._track_key = key
        self._prewarm_queue.clear()
        self._prewarm_next_key = ()
        self._current_line_index = -1
        self._last_frame = None
        self._reset_rendered_line_tracking()
        self._prune_expired(now_ms)
        if self.isVisible():
            self._sync_timers(now_ms)
            self._request_dirty_update(full=False)

    def _advance_surface_fade(self, now_ms: float) -> None:
        if not self._surface_fade_active:
            return
        t = _clamp((now_ms - self._surface_fade_started_ms) / self._surface_fade_dur_ms, 0.0, 1.0)
        self._surface_fade = self._surface_fade_from + (
            self._surface_fade_target - self._surface_fade_from
        ) * LyricMotionEngine.smoothstep(t)
        if t >= 1.0:
            self._surface_fade = self._surface_fade_target
            self._surface_fade_active = False

    def _start_surface_fade_in(self, now_ms: float, dur_ms: float = 650.0) -> None:
        if self._retro_mode:
            self._surface_fade = 1.0
            self._surface_fade_active = False
            return
        self._surface_fade_from = self._surface_fade if self.isVisible() else 0.0
        self._surface_fade = self._surface_fade_from
        self._surface_fade_target = 1.0
        self._surface_fade_started_ms = now_ms
        self._surface_fade_dur_ms = max(1.0, dur_ms)
        self._surface_fade_active = True


    def graceful_fade_out(self, *, hide_when_done: bool = True) -> None:
        """Smoothly freeze current reveal progress, disarm min_stay_ms, and fade out all visible entries."""
        now_ms = self._now_ms()
        want_hide = bool(hide_when_done)
        prev_pos_ms = self._effective_position_ms(now_ms)
        prev_playing = self._is_playing
        prev_word_prog = self._word_progress
        prev_last_frame = self._last_frame

        # Record fade-out position & whether the song's final line had already finished singing
        # (pause-hide while still inside the singing interval MUST remain resumable!).
        if self._rendered_line_sig is not None and self._rendered_is_last_line:
            line_end = (
                float(prev_last_frame.current_line.end_ms)
                if (
                    prev_last_frame is not None
                    and prev_last_frame.current_line is not None
                    and prev_last_frame.current_line.end_ms > 0
                )
                else self._last_rendered_line_end_ms
            )
            track_dur = (
                float(prev_last_frame.track.duration_ms)
                if (
                    prev_last_frame is not None
                    and prev_last_frame.track is not None
                    and prev_last_frame.track.duration_ms > 0
                )
                else self._last_rendered_track_duration_ms
            )
            raw_pos = float(prev_last_frame.position_ms) if prev_last_frame is not None else prev_pos_ms
            finished_singing = (
                (line_end > 0.0 and prev_pos_ms >= line_end)
                or (track_dur > 0.0 and raw_pos >= max(0.0, track_dur - 300.0))
            )
            self._faded_line_pos_ms = prev_pos_ms
            if finished_singing:
                self._faded_end_line_sig = self._rendered_line_sig
                self._faded_end_finished = True
            elif line_end <= 0.0 and track_dur <= 0.0:
                cur_act = self._active_entry()
                if cur_act is None or cur_act.max_reveal_ms >= float(cur_act.block.entry_ms) * 0.85:
                    self._faded_end_line_sig = self._rendered_line_sig
                    self._faded_end_finished = False
            else:
                self._faded_end_line_sig = None
                self._faded_end_finished = False

        self._is_playing = False
        self._target_climax = 0.0
        self._last_frame = None
        self._current_line_index = -1

        if self._retro_mode:
            had_entries = bool(self._entries)
            self._entries.clear()
            self._hide_after_fade_out = want_hide and (had_entries or self._overlay_visible)
            if self._hide_after_fade_out:
                self._finish_fade_out_hide(self._fade_out_gen)
            elif had_entries:
                self._request_dirty_update()
            return

        has_unfaded = any(e.fade_at_ms is None for e in self._entries)
        has_future_hold = any(e.fade_at_ms is not None and e.fade_at_ms > now_ms for e in self._entries)
        if self._hide_after_fade_out == want_hide and not has_unfaded and not has_future_hold:
            self._prune_expired(now_ms)
            if not self._entries and want_hide:
                self._finish_fade_out_hide(self._fade_out_gen)
            return

        self._fade_out_gen += 1
        cur_gen = self._fade_out_gen
        self._hide_after_fade_out = want_hide
        active = self._active_entry()
        active_id = active.entry_id if active is not None else -1

        # Freeze an interrupted fade-in before starting the per-entry exit clocks.
        self._advance_surface_fade(now_ms)
        self._surface_fade_active = False
        for entry in self._entries:
            is_act = entry.entry_id == active_id
            self._freeze_entry_reveal(
                entry,
                now_ms,
                is_active=is_act,
                eff_pos_ms=prev_pos_ms,
                is_playing_override=prev_playing,
            )
            entry.frozen_position_ms = prev_pos_ms
            entry.frozen_word_progress = max(entry.frozen_word_progress, prev_word_prog)
            if is_act:
                entry.resume_exit = (entry.block.exit_style, entry.block.exit_ms)
                if entry.paused_since_ms is None:
                    entry.paused_since_ms = now_ms
            if entry.block.exit_style == ExitStyle.INSTANT:
                entry.block.exit_style = ExitStyle.FADE
            old_ms = entry.block.exit_ms
            entry.block.exit_ms = max(old_ms, 850)
            if entry.fade_at_ms is not None and entry.fade_at_ms < now_ms and 0 < old_ms < 850:
                # Extending an existing exit must not rewind it to a brighter frame.
                entry.fade_at_ms = now_ms - (now_ms - entry.fade_at_ms) * entry.block.exit_ms / old_ms
            if entry.frozen_style is None:
                entry.frozen_style = self._capture_current_render_style()
            entry.fade_at_ms = min(entry.fade_at_ms, now_ms) if entry.fade_at_ms is not None else now_ms
        self._prune_expired(now_ms)

        if not self._entries or not self.isVisible():
            if want_hide:
                self._finish_fade_out_hide(cur_gen)
            else:
                self._hide_after_fade_out = False
                if self.isVisible():
                    self._request_dirty_update(full=True)
                    self._sync_timers(now_ms)
            return

        self._request_dirty_update(full=False)
        self._sync_timers(now_ms)

    def _finish_fade_out_hide(self, expected_gen: int | None = None) -> None:
        if expected_gen is not None and expected_gen != self._fade_out_gen:
            return
        if not self._hide_after_fade_out:
            return
        now_ms = self._now_ms()
        self._prune_expired(now_ms)
        if self._entries:
            return
        self._surface_fade = 1.0
        self._surface_fade_active = False
        if now_ms < self._guide_until_ms:
            self._hide_after_fade_out = False
            if self.isVisible():
                self._request_dirty_update(full=True)
                self._sync_timers(now_ms)
            return
        self._hide_after_fade_out = False
        self._overlay_visible = False
        self._entries.clear()
        self._prewarm_queue.clear()
        self._prewarm_next_key = ()
        self._prev_dirty_rect = QRect()
        self._current_line_index = -1
        self._last_frame = None
        self._smooth_climax = 0.0
        self._target_climax = 0.0
        self._stop_timers()
        if self.isVisible():
            self.hide()

    def _sync_pause_clocks(self, was_playing: bool, is_playing: bool, now_ms: float) -> None:
        if was_playing == is_playing:
            return
        for entry in self._entries:
            if entry.fade_at_ms is not None:
                continue
            if not is_playing:
                if entry.paused_since_ms is None:
                    entry.paused_since_ms = now_ms
            else:
                if entry.paused_since_ms is not None:
                    entry.pause_accum_ms += max(0.0, now_ms - entry.paused_since_ms)
                    entry.paused_since_ms = None

    def _reset_rendered_line_tracking(self) -> None:
        self._rendered_line_sig = None
        self._max_stay_retired_sig = None
        self._rendered_is_last_line = False
        self._faded_end_line_sig = None
        self._faded_end_finished = False
        self._faded_line_pos_ms = None
        self._last_rendered_line_end_ms = 0.0
        self._last_rendered_track_duration_ms = 0.0

    def _is_suppressed_end_line_replay(
        self,
        frame: ActiveLyricFrame,
        cur_sig: tuple[str, int, str, str],
        eff_lyric_pos_ms: float,
    ) -> bool:
        """Return True when ``cur_sig`` is the song's already-rendered final line and should NOT re-render.

        Carefully distinguishes:
        - true end-of-song (past ``end_ms`` or within the final 300ms tail of ``duration_ms``) -> suppress;
        - pause/resume or transient empty-frame recovery while still actively singing the final line
          (``frame.is_playing`` and ``lyric_pos < end_ms - 150`` and ``position_ms < duration_ms - 300``) -> allow;
        - plain LRC without ``end_ms``/``duration_ms`` -> suppress stalled/non-playing residuals, allow
          genuine forward playback resume.
        """
        if frame.next_line is not None:
            return False
        if self._rendered_line_sig is None or cur_sig != self._rendered_line_sig:
            return False

        line_end_ms = (
            float(frame.current_line.end_ms)
            if (frame.current_line is not None and frame.current_line.end_ms > 0)
            else self._last_rendered_line_end_ms
        )
        track_dur_ms = (
            float(frame.track.duration_ms)
            if (frame.track is not None and frame.track.duration_ms > 0)
            else self._last_rendered_track_duration_ms
        )
        raw_pos_ms = float(frame.position_ms)

        # (1) Already at/past final line end_ms or inside final 300ms track tail -> finished singing!
        if (line_end_ms > 0.0 and eff_lyric_pos_ms >= line_end_ms) or (
            track_dur_ms > 0.0 and raw_pos_ms >= max(0.0, track_dur_ms - 300.0)
        ):
            return True

        # (2) Still clearly inside the active singing interval while playing -> allow resume/recovery!
        if (
            frame.is_playing
            and line_end_ms > 0.0
            and eff_lyric_pos_ms < (line_end_ms - 150.0)
            and (track_dur_ms <= 0.0 or raw_pos_ms < max(0.0, track_dur_ms - 300.0))
        ):
            return False

        _, line_idx, primary_text, secondary_text = cur_sig
        has_retiring_same = any(
            entry.fade_at_ms is not None
            and entry.line_index == line_idx
            and entry.block.primary_text == primary_text
            and entry.block.secondary_text == secondary_text
            for entry in self._entries
        )

        # (3) Plain LRC with neither end_ms nor duration_ms:
        #     resuming playback (frame.is_playing=True) is always allowed so a paused empty frame
        #     can NEVER permanently lock out the final line; suppress only non-playing duplicates
        #     while still retiring in _entries or stalled at the same fade position.
        if line_end_ms <= 0.0 and track_dur_ms <= 0.0:
            if frame.is_playing:
                return False
            if has_retiring_same:
                return True
            if self._faded_end_line_sig is not None and cur_sig == self._faded_end_line_sig:
                if self._faded_line_pos_ms is None or eff_lyric_pos_ms <= (self._faded_line_pos_ms + 250.0):
                    return True
            return False

        # (4) Boundary / non-playing / known duration_ms without end_ms:
        if has_retiring_same:
            if not frame.is_playing:
                return True
            if self._faded_line_pos_ms is not None and eff_lyric_pos_ms <= (self._faded_line_pos_ms + 250.0):
                return True
            if line_end_ms > 0.0 and eff_lyric_pos_ms >= (line_end_ms - 150.0):
                return True
            return False

        if self._faded_end_line_sig is not None and cur_sig == self._faded_end_line_sig:
            if self._faded_end_finished or not frame.is_playing:
                return True
            if self._faded_line_pos_ms is not None and eff_lyric_pos_ms <= (self._faded_line_pos_ms + 250.0):
                return True

        return False

    def update_frame(self, frame: ActiveLyricFrame | None) -> None:
        """Deliver an immutable per-mode ``ActiveLyricFrame`` to the teleprompter."""
        now_ms = self._now_ms()

        if frame is None or frame.paused_hidden:
            if frame is not None:
                self._last_frame = frame
            self._last_frame_ms = now_ms
            self.graceful_fade_out(hide_when_done=True)
            return

        # Capture PRE-SEEK / PRE-FRAME playback state BEFORE mutating self._position_ms / self._is_playing
        # so any outgoing seek/song-change freeze uses the true pre-seek progress, never post-seek!
        prev_pos_ms = self._effective_position_ms(now_ms)
        prev_playing = self._is_playing
        prev_word_progress = self._word_progress

        was_fading_out = self._hide_after_fade_out
        if self._hide_after_fade_out:
            self._fade_out_gen += 1
        self._hide_after_fade_out = False
        self._last_frame = frame
        self._last_frame_ms = now_ms

        self._is_playing = bool(frame.is_playing)
        self._sync_pause_clocks(prev_playing, self._is_playing, now_ms)
        discrete_change = was_fading_out or (prev_playing != self._is_playing)
        was_animating = self._anim_timer.isActive()

        self._position_ms = float(_resolve_lyric_position_ms(frame))
        self._word_progress = _clamp(float(frame.word_progress), 0.0, 1.0)
        raw_energy = _clamp(float(frame.climax_energy), 0.0, 1.0)
        self._audio_energy_baseline += (raw_energy - self._audio_energy_baseline) * 0.08
        if self._retro_mode:
            self._target_climax = 0.0
        elif self._audio_emphasis_enabled:
            trig = float(self._audio_emphasis_trigger_pct) / 100.0
            full = max(trig + 0.10, float(self._audio_emphasis_full_pct) / 100.0)
            min_delta = float(self._audio_emphasis_min_delta_pct) / 100.0
            if raw_energy >= trig and (raw_energy - self._audio_energy_baseline) >= min_delta:
                self._target_climax = _clamp((raw_energy - trig) / max(0.05, full - trig), 0.0, 1.0)
            else:
                self._target_climax = 0.0
        elif self._climax_boost_enabled:
            self._target_climax = raw_energy
        else:
            self._target_climax = 0.0

        # Honor frame's bilingual_mode and clear history immediately on mode switch.
        frame_bmode = frame.bilingual_mode if frame.bilingual_mode in ALL_BILINGUAL_MODES else self._bilingual_mode
        bmode_changed = frame_bmode != self._last_bilingual_mode
        if bmode_changed:
            discrete_change = True
            self._bilingual_mode = frame_bmode
            self._last_bilingual_mode = frame_bmode
            self._entries.clear()
            self._prewarm_queue.clear()
            self._prewarm_next_key = ()
            self._current_line_index = -1
            self._reset_rendered_line_tracking()

        track_key = frame.track.identity_key if frame.track else ""
        track_changed = bool(self._track_key) and track_key != self._track_key
        revision_changed = self._lyric_revision >= 0 and frame.lyric_revision != self._lyric_revision
        if track_changed:
            discrete_change = True
            self._prewarm_queue.clear()
            self._prewarm_next_key = ()
            self._track_key = track_key
            self._lyric_revision = frame.lyric_revision
            self._reset_rendered_line_tracking()
            if self._entries:
                self._retire_all_unfaded(
                    now_ms,
                    immediate=True,
                    freeze_visible=True,
                    freeze_pos_ms=prev_pos_ms,
                    freeze_playing=prev_playing,
                    freeze_word_progress=prev_word_progress,
                )
                style_snap = self._capture_current_render_style()
                for entry in self._entries:
                    if entry.frozen_style is None:
                        entry.frozen_style = style_snap
            self._current_line_index = -1
        else:
            if not self._track_key and track_key:
                self._track_key = track_key
            if revision_changed:
                # Same song lyric_revision bump (e.g. SPlayer refresh / bridge reconnect):
                # keep matching active line in place without retiring or replaying entrance!
                self._lyric_revision = frame.lyric_revision
                self._prewarm_queue.clear()
                self._prewarm_next_key = ()
            elif self._lyric_revision < 0:
                self._lyric_revision = frame.lyric_revision

        line_idx = int(frame.line_index)
        active = self._active_entry()
        frame_seek = bool(getattr(frame, "seek_detected", False))
        # A stopped animation timer must not turn the playback clock into another
        # paint loop. Still present the last tick and paused seeks.
        refresh_static = was_animating or (not self._retro_mode and (
            not self._low_perf_opt or frame_seek or (not self._is_playing and prev_pos_ms != self._position_ms)
        ))
        # Detect backward seeks to an earlier line, or before line 0 (line_idx < 0 ONLY when
        # playback position actually moved backward — NOT on forward end-of-song empty frames!).
        if active is not None and active.line_index >= 0:
            if line_idx >= 0:
                line_rewound = line_idx < active.line_index
            else:
                line_rewound = (
                    (active.line_start_ms >= 0.0 and self._position_ms < active.line_start_ms)
                    or (prev_pos_ms > 0.0 and self._position_ms < prev_pos_ms - 500.0)
                )
        else:
            line_rewound = False
        seek_like = frame_seek or line_rewound
        if seek_like:
            discrete_change = True
            self._reset_rendered_line_tracking()

        primary_text, secondary_text = self._resolve_single_pass_texts(frame, frame_bmode)
        if not primary_text:
            had_active = active is not None
            if seek_like:
                # Real seek into empty/pre-line-0 region: freeze visible prefix at PRE-SEEK position
                # and retire immediately (NEVER snap complete via complete_reveal=True!).
                self._retire_all_unfaded(
                    now_ms,
                    immediate=True,
                    freeze_visible=True,
                    freeze_pos_ms=prev_pos_ms,
                    freeze_playing=prev_playing,
                    freeze_word_progress=prev_word_progress,
                )
            else:
                if self._rendered_line_sig is not None and self._rendered_is_last_line:
                    at_line_end = (
                        self._last_rendered_line_end_ms > 0.0
                        and self._position_ms >= self._last_rendered_line_end_ms
                    )
                    at_track_end = (
                        self._last_rendered_track_duration_ms > 0.0
                        and float(frame.position_ms) >= max(0.0, self._last_rendered_track_duration_ms - 300.0)
                    )
                    no_timing_info = (
                        self._last_rendered_line_end_ms <= 0.0
                        and self._last_rendered_track_duration_ms <= 0.0
                    )
                    self._faded_line_pos_ms = self._position_ms
                    if at_line_end or at_track_end:
                        self._faded_end_line_sig = self._rendered_line_sig
                        self._faded_end_finished = True
                    elif no_timing_info:
                        self._faded_end_line_sig = self._rendered_line_sig
                        self._faded_end_finished = False
                self._retire_all_unfaded(now_ms, complete_reveal=True)
            self._current_line_index = -1
            if self.isVisible():
                self._sync_timers(now_ms)
                if had_active or discrete_change or (refresh_static and not self._anim_timer.isActive()):
                    self._request_dirty_update(full=bmode_changed)
            return

        cur_sig = (track_key, line_idx, primary_text, secondary_text)
        if cur_sig != self._max_stay_retired_sig:
            self._max_stay_retired_sig = None
        text_changed = (
            active is None
            or active.line_index != line_idx
            or active.block.primary_text != primary_text
            or active.block.secondary_text != secondary_text
        )

        if text_changed and active is None and not seek_like and cur_sig == self._max_stay_retired_sig:
            # Repeated playback frames during an interlude must not restart the line.
            pending = len(self._entries)
            self._prune_expired(now_ms)
            if self.isVisible():
                self._sync_timers(now_ms)
                if pending != len(self._entries) or was_animating and not self._anim_timer.isActive():
                    self._request_dirty_update(full=False)
            return

        if text_changed and active is None and not seek_like and self._is_suppressed_end_line_replay(
            frame, cur_sig, self._position_ms
        ):
            # Suppress re-rendering the song's already-rendered final line after end-of-song
            # fade-out / empty frame; let any retiring entry finish fading naturally.
            if was_fading_out and self._entries:
                self._hide_after_fade_out = True
            self._prune_expired(now_ms)
            if self.isVisible():
                self._sync_timers(now_ms)
                if (refresh_static and not self._anim_timer.isActive()):
                    self._request_dirty_update(full=bmode_changed)
            return

        if was_fading_out:
            # Resume the existing glyph layout after the song-end replay guard, not a second copy.
            self._prune_expired(now_ms)
            returning = next((e for e in reversed(self._entries) if e.resume_exit is not None), None)
            if (returning is not None and not seek_like and cur_sig == self._rendered_line_sig
                    and returning.line_index == line_idx and returning.block.primary_text == primary_text
                    and returning.block.secondary_text == secondary_text):
                active = returning
                self._surface_fade *= active.last_exit_alpha
                active.block.exit_style, active.block.exit_ms = active.resume_exit
                active.resume_exit = None
                active.last_exit_alpha = 1.0
                active.fade_at_ms = None
                active.frozen_style = None
                active.max_reveal_ms = max(active.max_reveal_ms, active.frozen_reveal_ms or 0.0)
                active.frozen_reveal_ms = None
                if self._is_playing and active.paused_since_ms is not None:
                    active.pause_accum_ms += max(0.0, now_ms - active.paused_since_ms)
                    active.paused_since_ms = None
                self._current_line_index = line_idx
                self._faded_end_line_sig = None
                self._faded_end_finished = False
                self._faded_line_pos_ms = None
                text_changed = False
            elif not self._entries:
                self._surface_fade = 0.0
            self._start_surface_fade_in(now_ms, 550.0)


        if text_changed:
            discrete_change = True
            resumed_same_line = (
                active is None
                and not seek_like
                and self._rendered_line_sig is not None
                and cur_sig == self._rendered_line_sig
            )
            if resumed_same_line and self._entries:
                # Resuming / recovering a line that was mid-fade: drop its retiring duplicate so two
                # copies of the exact same line never overlap on screen.
                self._entries = [
                    e
                    for e in self._entries
                    if not (
                        e.fade_at_ms is not None
                        and e.line_index == line_idx
                        and e.block.primary_text == primary_text
                        and e.block.secondary_text == secondary_text
                    )
                ]
            if seek_like:
                # Real seek: smoothly freeze currently visible glyphs at PRE-SEEK position and fade out immediately!
                self._retire_all_unfaded(
                    now_ms,
                    immediate=True,
                    freeze_visible=True,
                    freeze_pos_ms=prev_pos_ms,
                    freeze_playing=prev_playing,
                    freeze_word_progress=prev_word_progress,
                )
                active = None
            elif active is not None:
                # Normal forward transition (including fast +2/+3 skips): complete outgoing line so it never
                # fades out half-written, while keeping all existing entries intact!
                active.frozen_position_ms = prev_pos_ms
                active.frozen_word_progress = max(active.frozen_word_progress, 1.0)
                active.max_reveal_ms = max(active.max_reveal_ms, float(active.block.entry_ms))
                active.frozen_reveal_ms = None

            area = self._current_display_bounds(self._display_area)
            if not area.is_empty:
                use_words = frame.words if frame_bmode != "translation" else ()
                line_start_ms, line_interval_ms = self._extract_line_timing(frame)
                ov_line_idx = self._resolve_override_line_index(frame)
                block = self._layout_line(
                    line_index=max(0, line_idx),
                    primary_text=primary_text,
                    secondary_text=secondary_text,
                    words=use_words,
                    area=area,
                    line_start_ms=line_start_ms,
                    line_interval_ms=line_interval_ms,
                    override_line_index=ov_line_idx,
                )
                if not self._is_playing:
                    init_reveal = self._initial_paused_reveal_ms(block, line_start_ms, self._position_ms)
                elif (
                    (seek_like or resumed_same_line)
                    and line_start_ms >= 0.0
                    and (seek_like or self._position_ms > line_start_ms)
                ):
                    anchor_ms = (
                        block.word_base_ms
                        if (block.has_word_timings and block.word_base_ms >= 0.0)
                        else line_start_ms
                    )
                    init_reveal = max(0.0, self._position_ms - anchor_ms)
                else:
                    init_reveal = 0.0
                entry = _LineEntry(
                    entry_id=self._next_entry_id,
                    line_index=line_idx,
                    born_ms=now_ms,
                    block=block,
                    fade_at_ms=None,
                    frozen_position_ms=self._position_ms,
                    frozen_word_progress=self._word_progress,
                    words=use_words,
                    last_shake_ms=now_ms,
                    line_start_ms=line_start_ms,
                    line_interval_ms=line_interval_ms,
                    max_reveal_ms=init_reveal,
                    override_line_index=ov_line_idx,
                    started_by_seek=seek_like,
                    seek_reveal_offset_ms=init_reveal,
                    frozen_reveal_ms=None,
                    pause_accum_ms=0.0,
                    paused_since_ms=(None if self._is_playing else now_ms),
                    depth_level=self._assign_birth_depth(block.seed),
                )
                self._next_entry_id += 1
                self._entries.append(entry)
                self._enforce_visible_subtitle_stack(now_ms)
                self._enqueue_prewarm_for_block(block)
                self._rendered_line_sig = cur_sig
                self._rendered_is_last_line = frame.next_line is None
                self._last_rendered_line_end_ms = (
                    float(frame.current_line.end_ms)
                    if (frame.current_line is not None and frame.current_line.end_ms > 0)
                    else 0.0
                )
                self._last_rendered_track_duration_ms = (
                    float(frame.track.duration_ms)
                    if (frame.track is not None and frame.track.duration_ms > 0)
                    else 0.0
                )
                self._faded_end_line_sig = None
                self._faded_end_finished = False
                self._faded_line_pos_ms = None
            self._current_line_index = line_idx
        elif active is not None:
            # Same line: update live karaoke progress & timings in place without re-layout churn.
            active.frozen_position_ms = self._position_ms
            active.frozen_word_progress = self._word_progress
            self._rendered_line_sig = cur_sig
            self._rendered_is_last_line = frame.next_line is None
            self._last_rendered_line_end_ms = (
                float(frame.current_line.end_ms)
                if (frame.current_line is not None and frame.current_line.end_ms > 0)
                else 0.0
            )
            self._last_rendered_track_duration_ms = (
                float(frame.track.duration_ms)
                if (frame.track is not None and frame.track.duration_ms > 0)
                else 0.0
            )
            prev_line_start_ms = active.line_start_ms
            prev_line_interval_ms = active.line_interval_ms
            if revision_changed:
                new_start_ms, new_interval_ms = self._extract_line_timing(frame)
                active.line_start_ms = new_start_ms
                active.line_interval_ms = new_interval_ms
                if new_start_ms != prev_line_start_ms or new_interval_ms != prev_line_interval_ms:
                    discrete_change = True
            if frame_seek and active.line_start_ms >= 0.0:
                anchor_ms = (
                    active.block.word_base_ms
                    if (active.block.has_word_timings and active.block.word_base_ms >= 0.0)
                    else active.line_start_ms
                )
                pos_rel = max(0.0, self._position_ms - anchor_ms)
                if not self._is_playing:
                    pos_rel = max(float(active.block.attack_ms), pos_rel)
                active.started_by_seek = True
                active.seek_reveal_offset_ms = pos_rel
                active.born_ms = now_ms
                active.pause_accum_ms = 0.0
                active.paused_since_ms = None if self._is_playing else now_ms
                active.max_reveal_ms = pos_rel
            target_words = frame.words if frame_bmode != "translation" else ()
            if frame_bmode != "translation" and target_words != active.words:
                discrete_change = True
                active.words = target_words
                self._apply_word_timings_to_block(
                    active.block,
                    target_words,
                    line_start_ms=active.line_start_ms,
                    line_interval_ms=active.line_interval_ms,
                )
            elif revision_changed and (
                active.line_start_ms != prev_line_start_ms or active.line_interval_ms != prev_line_interval_ms
            ):
                self._apply_word_timings_to_block(
                    active.block,
                    active.words,
                    line_start_ms=active.line_start_ms,
                    line_interval_ms=active.line_interval_ms,
                )

        if frame.next_line is not None and self._entries:
            self._enqueue_prewarm_for_next_line(frame, frame_bmode)

        discrete_change |= self._check_max_stay(now_ms)
        before_prune = len(self._entries)
        self._prune_expired(now_ms)
        if self.isVisible():
            self._sync_timers(now_ms)
            discrete_change |= len(self._entries) != before_prune
            # Single smooth pacer: when _anim_timer is already pacing frames and nothing discrete
            # changed on this tick, skip the redundant repaint to eliminate dual-timer beat stutter!
            if discrete_change or (refresh_static and not self._anim_timer.isActive()):
                self._request_dirty_update(full=bmode_changed)

    def set_area_preview(self, area: DisplayAreaConfig, duration_ms: int = 2400) -> None:
        """Display the live translucent Display Area preview guide box for ``area``."""
        self._guide_mode = "display_area"
        self._guide_area = coerce_display_area(area)
        self._display_area = self._guide_area
        if self._mode_enabled and self._entries:
            self._relayout_existing_entries(include_retiring=True)
        self.show_area_guide(duration_ms=duration_ms)

    def show_area_guide(self, duration_ms: int = 2400) -> None:
        """Show the live translucent Display Area guide box + badge for ``duration_ms`` ms."""
        self._guide_mode = "display_area"
        self._start_area_guide(duration_ms)

    def set_focus_area_preview(self, focus_area: dict, avoid: bool | None = None, duration_ms: int = 2400) -> None:
        self._focus_3d_area = _sanitize_focus_rect(focus_area)
        if avoid is not None:
            self._focus_3d_avoid = bool(avoid)
        self._guide_mode = "focus_3d"
        if self._art_style == "classic_bus_3d" and self._mode_enabled and self._entries:
            self._relayout_existing_entries()
        self._start_area_guide(duration_ms)

    def _start_area_guide(self, duration_ms: int) -> None:
        now_ms = self._now_ms()
        self._fade_out_gen += 1
        self._guide_area = self._display_area
        self._guide_until_ms = now_ms + max(600, int(duration_ms))
        self._guide_only_preview = not self._mode_enabled
        if not self.isVisible():
            self._preview_temp_shown = True
            self._show_native()
        elif self._guide_only_preview:
            self._preview_temp_shown = True
        self._request_dirty_update(full=True)
        self._sync_timers(now_ms)

    def clear_lyrics(self) -> None:
        """Clear all active and retiring lyrics cleanly and pause idle animation timers."""
        had_entries = bool(self._entries)
        self._fade_out_gen += 1
        self._hide_after_fade_out = False
        self._entries.clear()
        self._prewarm_queue.clear()
        self._prewarm_next_key = ()
        self._current_line_index = -1
        self._last_frame = None
        self._track_key = ""
        self._lyric_revision = -1
        self._reset_rendered_line_tracking()
        self._is_playing = False
        self._smooth_climax = 0.0
        self._target_climax = 0.0
        if self.isVisible() and (had_entries or self._now_ms() < self._guide_until_ms):
            self._request_dirty_update(full=True)
        else:
            self._prev_dirty_rect = QRect()
        self._sync_timers()

    def set_overlay_visible(self, visible: bool, *, smooth: bool = False) -> None:
        """Show or hide the full-screen teleprompter overlay cleanly."""
        want_visible = bool(visible)
        self._overlay_visible = want_visible
        if want_visible and smooth and self.is_fading_out:
            # update_frame owns the reversal and invalidates the pending hide callback.
            return
        self._fade_out_gen += 1
        self._hide_after_fade_out = False
        if want_visible:
            if smooth and not self.isVisible():
                self._start_surface_fade_in(self._now_ms(), 650.0)
            self._preview_temp_shown = False
            self._guide_only_preview = False
            self.refresh_screen_geometry()
            self._show_native()
            if (
                self._mode_enabled
                and self._last_frame is not None
                and not self._last_frame.paused_hidden
                and not self._entries
                and self._last_frame.bilingual_mode == self._bilingual_mode
            ):
                lf_track = self._last_frame.track.identity_key if self._last_frame.track else ""
                lf_prim, lf_sec = self._resolve_single_pass_texts(self._last_frame, self._bilingual_mode)
                lf_sig = (lf_track, int(self._last_frame.line_index), lf_prim, lf_sec)
                lf_pos = float(_resolve_lyric_position_ms(self._last_frame))
                if (lf_sig != self._max_stay_retired_sig
                        and not self._is_suppressed_end_line_replay(self._last_frame, lf_sig, lf_pos)):
                    self._rebuild_active_from_frame(self._last_frame, preserve_born_ms=None)
            self._request_dirty_update(full=True)
            self._sync_timers()
        else:
            self._surface_fade = 1.0
            self._surface_fade_active = False
            self._preview_temp_shown = False
            self._guide_only_preview = False
            self._guide_until_ms = 0.0
            self._prewarm_queue.clear()
            self._prewarm_next_key = ()
            self._prev_dirty_rect = QRect()
            self._stop_timers()
            if self.isVisible():
                self.hide()

    def set_exclude_from_capture(self, enabled: bool) -> None:
        """Exclude overlay from screenshots/screen capture when supported by platform helper."""
        self._exclude_from_capture = bool(enabled)
        if self._window_helper is not None:
            try:
                self._window_helper.set_exclude_from_capture(self, self._exclude_from_capture)
            except Exception:
                pass

    def _resolve_target_screen(self) -> QScreen | None:
        target = str(self._target_screen or "__primary__").strip()
        if target and target != "__primary__":
            for scr in QGuiApplication.screens():
                if scr is not None and scr.name() == target:
                    return scr
        return QGuiApplication.primaryScreen() or self.screen()

    def _sync_anim_timer_interval(self, screen: QScreen | None = None) -> None:
        """Apply the animation cap on the current target screen."""
        scr = screen if screen is not None else (self._bound_screen or self.screen() or QGuiApplication.primaryScreen())
        hz = 0.0
        if scr is not None:
            try:
                hz = float(scr.refreshRate() or 0.0)
            except Exception:
                hz = 0.0
        target_ms = resolve_render_interval_ms(
            self._max_render_fps, screen_hz=hz, retro_mode=self._retro_mode, low_perf_opt=self._low_perf_opt,
        )
        if self._anim_timer.interval() != target_ms:
            self._anim_timer.setInterval(target_ms)

    def _on_screen_topology_changed(self, _screen: Any = None) -> None:
        self.refresh_screen_geometry()

    def _on_screen_geometry_changed(self, _geom: Any = None) -> None:
        self.refresh_screen_geometry()

    def _bind_target_screen(self, screen: QScreen | None) -> None:
        if screen is self._bound_screen:
            self._sync_anim_timer_interval(screen)
            return
        old = self._bound_screen
        self._bound_screen = None
        if old is not None:
            for sig_name in ("geometryChanged", "availableGeometryChanged"):
                sig = getattr(old, sig_name, None)
                if sig is not None:
                    try:
                        sig.disconnect(self._on_screen_geometry_changed)
                    except Exception:
                        pass
        self._bound_screen = screen
        if screen is not None:
            for sig_name in ("geometryChanged", "availableGeometryChanged"):
                sig = getattr(screen, sig_name, None)
                if sig is not None:
                    try:
                        sig.connect(self._on_screen_geometry_changed)
                    except Exception:
                        pass
        self._sync_anim_timer_interval(screen)

    def refresh_screen_geometry(self) -> None:
        """Resize overlay cleanly to the target monitor (avoiding taskbar when enabled)."""
        screen = self._resolve_target_screen()
        self._bind_target_screen(screen)
        if screen is not None:
            geom = screen.availableGeometry() if self._avoid_taskbar else screen.geometry()
            if not geom.isValid():
                geom = screen.geometry()
            if geom.isValid() and geom != self.geometry():
                self.setGeometry(geom)
        elif self.width() <= 0 or self.height() <= 0:
            self.setGeometry(0, 0, 1920, 1080)

    # ------------------------------------------------------------------
    # Qt Events
    # ------------------------------------------------------------------

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        self._prev_dirty_rect = QRect()
        if self._entries:
            self._relayout_existing_entries(include_retiring=True)

    def hideEvent(self, event: Any) -> None:
        self._stop_timers()
        super().hideEvent(event)

    def closeEvent(self, event: Any) -> None:
        self._guide_until_ms = 0.0
        self._prewarm_queue.clear()
        self._prewarm_next_key = ()
        self._font_cache.clear()
        self._stop_timers()
        self._bind_target_screen(None)
        if self._screen_signals_connected:
            self._screen_signals_connected = False
            app = QGuiApplication.instance()
            if app is not None:
                for sig_name in ("primaryScreenChanged", "screenAdded", "screenRemoved"):
                    sig = getattr(app, sig_name, None)
                    if sig is not None:
                        try:
                            sig.disconnect(self._on_screen_topology_changed)
                        except Exception:
                            pass
        super().closeEvent(event)

    def paintEvent(self, event: Any) -> None:
        if self._gl_canvas is not None:
            return
        rect = self.rect()
        if not _is_wayland_qpa() and event is not None:
            dirty = event.rect().intersected(rect)
            if not dirty.isEmpty():
                rect = dirty
        painter = QPainter(self)
        try:
            self._paint_surface(painter, rect, clear_with_painter=True)
        finally:
            painter.end()

    def _paint_surface(self, painter: QPainter, clear_rect: QRect, *, clear_with_painter: bool = False) -> None:
        now_ms = self._now_ms()
        self._advance_surface_fade(now_ms)
        self._prune_expired(now_ms)

        guide_remaining = self._guide_until_ms - now_ms
        show_guide = guide_remaining > 0.0
        guide_only = self._guide_only_preview or (not self._mode_enabled)
        draw_lyrics = bool(self._entries) and not guide_only
        should_hide_after_preview = self._should_finish_temp_preview(now_ms)

        painter.save()
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, not self._retro_mode)
            painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, not self._retro_mode)

            # The GL canvas has already cleared its entire FBO. CPU only clears the dirty area.
            if clear_with_painter:
                painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
                painter.fillRect(clear_rect, QColor(0, 0, 0, 0))
                painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)

            if should_hide_after_preview:
                QTimer.singleShot(0, self._finish_temp_preview)
                self._sync_timers(now_ms)
                return

            if not draw_lyrics and not show_guide:
                if (
                    clear_rect == self.rect()
                    or self._last_painted_dirty_rect.isEmpty()
                    or clear_rect.contains(self._last_painted_dirty_rect)
                ):
                    self._last_painted_dirty_rect = QRect()
                self._sync_timers(now_ms)
                return

            # Smooth climax / audio emphasis surge envelope (only when drawing lyrics).
            if not self._retro_mode and draw_lyrics and (self._climax_boost_enabled or self._audio_emphasis_enabled):
                rate = 0.35 if self._target_climax > self._smooth_climax else 0.14
                self._smooth_climax += (self._target_climax - self._smooth_climax) * rate
                if self._smooth_climax < 0.004 and self._target_climax <= 0.004:
                    self._smooth_climax = 0.0
            else:
                self._smooth_climax = 0.0

            # Draw active & retiring lyric blocks using immutable H54 birth depth (zero retirement snap!).
            drawn_dirty = QRect()
            if draw_lyrics:
                active = self._active_entry()
                eff_pos_ms = self._effective_position_ms(now_ms)
                partial_paint = clear_rect != self.rect()
                paint_entries = (
                    sorted(self._entries, key=lambda e: -e.depth_level)
                    if not self._retro_mode and self._depth_enabled and len(self._entries) > 1 else self._entries
                )
                for entry in paint_entries:
                    is_active = active is not None and entry.entry_id == active.entry_id
                    depth_level = entry.depth_level if not self._retro_mode and self._depth_enabled else 0
                    age_ms = max(0.0, now_ms - entry.born_ms)
                    exit_progress = 0.0
                    if entry.fade_at_ms is not None and now_ms >= entry.fade_at_ms:
                        if entry.block.exit_style == ExitStyle.INSTANT or entry.block.exit_ms <= 0:
                            continue
                        exit_progress = _clamp(
                            (now_ms - entry.fade_at_ms) / float(entry.block.exit_ms),
                            0.0,
                            1.0,
                        )
                        if exit_progress >= 1.0:
                            continue
                    if not self._retro_mode and not self._low_perf_opt and self._shake_intensity > 0:
                        self._advance_living_shake(entry, now_ms)
                    elif entry.shake_states:
                        entry.shake_states.clear()
                    reveal_ms = self._compute_entry_reveal_ms(
                        entry,
                        is_active=is_active,
                        age_ms=age_ms,
                        eff_pos_ms=eff_pos_ms,
                        now_ms=now_ms,
                        update_watermark=True,
                    )
                    er = self._entry_dirty_rect(entry)
                    drawn_dirty = er if drawn_dirty.isEmpty() else drawn_dirty.united(er)
                    if partial_paint and not er.intersects(clear_rect):
                        continue
                    self._draw_block(
                        painter=painter,
                        entry=entry,
                        reveal_ms=reveal_ms,
                        exit_progress=exit_progress,
                        is_active=is_active,
                        depth_level=depth_level,
                        playback_pos_ms=eff_pos_ms if is_active else entry.frozen_position_ms,
                        word_progress=self._word_progress if is_active else entry.frozen_word_progress,
                        now_ms=now_ms,
                    )

            # Draw live Display Area preview guide box on top when active.
            if show_guide and self._guide_mode == "focus_3d":
                gr = self._focus_guide_dirty_rect()
                drawn_dirty = gr if drawn_dirty.isEmpty() else drawn_dirty.united(gr)
                guide_alpha = _clamp(guide_remaining / _GUIDE_FADE_WINDOW_MS, 0.0, 1.0)
                self._draw_focus_area_guide(painter, self._focus_rect(self.width(), self.height()), guide_alpha)
            elif show_guide:
                guide_bounds = self._current_display_bounds(self._guide_area)
                if not guide_bounds.is_empty:
                    gr = QRect(
                        int(math.floor(guide_bounds.left - 36.0)),
                        int(math.floor(guide_bounds.top - 36.0)),
                        int(math.ceil(guide_bounds.width + 72.0)),
                        int(math.ceil(guide_bounds.height + 72.0)),
                    )
                    drawn_dirty = gr if drawn_dirty.isEmpty() else drawn_dirty.united(gr)
                    guide_alpha = _clamp(
                        min(guide_remaining, _GUIDE_FADE_WINDOW_MS) / _GUIDE_FADE_WINDOW_MS,
                        0.0,
                        1.0,
                    )
                    self._draw_area_guide(painter, guide_bounds, self._guide_area, guide_alpha)

            if not drawn_dirty.isEmpty():
                self._last_painted_dirty_rect = drawn_dirty.intersected(self.rect())
            elif (
                clear_rect == self.rect()
                or self._last_painted_dirty_rect.isEmpty()
                or clear_rect.contains(self._last_painted_dirty_rect)
            ):
                self._last_painted_dirty_rect = QRect()
        finally:
            painter.restore()

        if self._hide_after_fade_out and not self._entries:
            gen = self._fade_out_gen
            QTimer.singleShot(0, lambda g=gen: self._finish_fade_out_hide(g))
            return

        self._sync_timers(now_ms)

    # ------------------------------------------------------------------
    # Platform & Timer Management (~0% idle CPU)
    # ------------------------------------------------------------------

    def _show_native(self) -> None:
        self.refresh_screen_geometry()
        pre_show_bind = (
            self._window_helper is not None
            and not self.isVisible()
            and (
                sys.platform != "win32"
                or bool(getattr(self._window_helper, "layer_shell_protocol_active", False))
                or _is_wayland_qpa()
            )
        )
        if pre_show_bind:
            self._apply_platform_window_config()
        self.show()
        if not pre_show_bind:
            self._apply_platform_window_config()

    def _apply_platform_window_config(self) -> None:
        if self._window_helper is None:
            return
        try:
            self._window_helper.configure_overlay_window(
                self,
                click_through=True,
                fullscreen_layer=True,
                anchor_top=False,
                exclude_from_capture=self._exclude_from_capture,
                namespace="wuxian-teleprompter",
            )
        except Exception:
            pass

    def _should_finish_temp_preview(self, now_ms: float | None = None) -> bool:
        now = self._now_ms() if now_ms is None else now_ms
        if now < self._guide_until_ms:
            return False
        return (
            not self._mode_enabled
            or self._guide_only_preview
            or (self._preview_temp_shown and not self._overlay_visible)
        )

    def _finish_temp_preview(self) -> None:
        if self._should_finish_temp_preview():
            self._preview_temp_shown = False
            self._guide_only_preview = False
            self._guide_until_ms = 0.0
            self._stop_timers()
            if self.isVisible():
                self.hide()

    def _stop_timers(self) -> None:
        if self._anim_timer.isActive():
            self._anim_timer.stop()
        if self._wake_timer.isActive():
            self._wake_timer.stop()

    def _on_anim_tick(self) -> None:
        if not self.isVisible():
            self._stop_timers()
            return
        now = self._now_ms()
        if self._should_finish_temp_preview(now):
            self._finish_temp_preview()
            return
        if self._check_max_stay(now):
            self._sync_timers(now)
        if self._hide_after_fade_out:
            self._prune_expired(now)
            if not self._entries:
                self._finish_fade_out_hide(self._fade_out_gen)
                return
        if self._prewarm_queue and self._is_playing:
            self._step_prewarm(_PREWARM_PER_TICK)
        self._request_dirty_update(full=False)

    def _on_wake_tick(self) -> None:
        if not self.isVisible():
            self._stop_timers()
            return
        now = self._now_ms()
        if self._should_finish_temp_preview(now):
            self._finish_temp_preview()
            return
        if self._check_max_stay(now):
            self._sync_timers(now)
        if self._hide_after_fade_out:
            self._prune_expired(now)
            if not self._entries:
                self._finish_fade_out_hide(self._fade_out_gen)
                return
        self._request_dirty_update(full=False)

    def _entry_dirty_rect(self, entry: _LineEntry) -> QRect:
        box = entry.block.box
        if self._retro_mode:
            # The lightweight pass only fades in place, with no scatter or rise.
            pad = 28.0
            return box.adjusted(-pad, -pad, pad, pad).toAlignedRect()
        bw = float(box.width())
        bh = float(box.height())
        glow_sz = float(entry.frozen_style.glow_size if entry.frozen_style is not None else self._glow_size)
        motion_density = _clamp(self._base_font_size / 34.0, 0.85, 2.2)
        rise_px = float(self._rise_speed) * 32.0
        emph_x = bw * 0.55 if self._audio_emphasis_enabled else (bw * 0.08 if self._climax_boost_enabled else 0.0)
        emph_y = bh * 0.55 if self._audio_emphasis_enabled else (bh * 0.08 if self._climax_boost_enabled else 0.0)
        pad_x = max(
            150.0,
            bw * 0.14 + rise_px * 0.65 + motion_density * 55.0 + float(self._shake_intensity) * 2.0 + glow_sz * 2.2 + emph_x,
        )
        pad_top = max(
            165.0,
            rise_px * 1.15 + bh * 0.15 + motion_density * 72.0 + glow_sz * 2.2 + emph_y,
        )
        pad_bot = max(
            185.0,
            bh * 0.15 + motion_density * 130.0 + glow_sz * 2.2 + emph_y,
        )
        return QRect(
            int(math.floor(float(box.left()) - pad_x)),
            int(math.floor(float(box.top()) - pad_top)),
            int(math.ceil(bw + pad_x * 2.0)),
            int(math.ceil(bh + pad_top + pad_bot)),
        )

    def _compute_entries_dirty_rect(self) -> QRect:
        bounds = self.rect()
        if bounds.isEmpty():
            return QRect()
        dirty = QRect()
        for entry in self._entries:
            er = self._entry_dirty_rect(entry)
            dirty = er if dirty.isEmpty() else dirty.united(er)
        if self._now_ms() < self._guide_until_ms:
            if self._guide_mode == "focus_3d":
                return dirty.united(self._focus_guide_dirty_rect()).intersected(bounds)
            gb = self._current_display_bounds(self._guide_area)
            if not gb.is_empty:
                gr = QRect(
                    int(math.floor(gb.left - 36.0)),
                    int(math.floor(gb.top - 36.0)),
                    int(math.ceil(gb.width + 72.0)),
                    int(math.ceil(gb.height + 72.0)),
                )
                dirty = gr if dirty.isEmpty() else dirty.united(gr)
        return dirty.intersected(bounds) if not dirty.isEmpty() else QRect()

    def _request_dirty_update(self, *, full: bool = False) -> None:
        if not self.isVisible():
            return
        if self._gl_canvas is not None:
            self._gl_canvas.update()
            return
        if full or _is_wayland_qpa():
            self._prev_dirty_rect = QRect()
            self._last_painted_dirty_rect = QRect()
            self.update()
            return
        cur = self._compute_entries_dirty_rect()
        dirty = QRect()
        for r in (cur, self._prev_dirty_rect, self._last_painted_dirty_rect):
            if not r.isEmpty():
                dirty = r if dirty.isEmpty() else dirty.united(r)
        self._prev_dirty_rect = cur
        if not dirty.isEmpty():
            self.update(dirty)
        else:
            self.update()

    def _enqueue_prewarm_for_block(self, block: _LyricBlock) -> None:
        if self._retro_mode or not block.glyphs:
            return
        seen = {(t, int(round(s)), sub, fam) for (t, s, sub, fam) in self._prewarm_queue}
        for g in block.glyphs:
            if len(self._prewarm_queue) >= _PREWARM_QUEUE_MAX:
                break
            if not g.text or g.text.isspace():
                continue
            key = (g.text, int(round(float(g.size_px))), bool(g.is_sub), str(g.font_family or ""))
            if key in seen:
                continue
            seen.add(key)
            self._prewarm_queue.append((g.text, float(g.size_px), bool(g.is_sub), str(g.font_family or "")))

    def _enqueue_prewarm_for_next_line(
        self,
        frame: ActiveLyricFrame,
        bmode: BilingualDisplayMode,
    ) -> None:
        nxt = frame.next_line
        if self._retro_mode or nxt is None:
            return
        next_key = (
            self._track_key,
            frame.lyric_revision,
            int(nxt.start_ms),
            nxt.text,
            nxt.translation,
            bmode,
            self._font_family,
            int(round(self._base_font_size)),
            self._typography_seed,
        )
        if next_key == self._prewarm_next_key:
            return
        self._prewarm_next_key = next_key

        orig = (nxt.text or "").strip()
        trans = (nxt.translation or "").strip()
        if bmode == "original":
            prim_text, sec_text = orig, ""
        elif bmode == "translation":
            prim_text, sec_text = (trans or orig), ""
        else:
            prim_text = orig
            sec_text = trans if trans and trans != orig else ""
        if not prim_text:
            return

        next_idx = max(0, int(frame.line_index) + 1)
        ov_next_idx = getattr(nxt, "original_index", None)
        if not isinstance(ov_next_idx, int) or isinstance(ov_next_idx, bool) or ov_next_idx < 0:
            ov_next_idx = next_idx
        song_seed = (
            _stable_seed(self._track_key or prim_text)
            + self._seed_salt * 131
            + self._typography_seed * 997
        ) & 0xFFFFFFFF
        next_seed = ((song_seed * 31) + next_idx) & 0xFFFFFFFF

        seen = {(t, int(round(s)), sub, fam) for (t, s, sub, fam) in self._prewarm_queue}
        prim_clusters = split_graphemes(prim_text)
        prim_sizes = self._compute_primary_glyph_sizes(prim_clusters, next_seed, line_index=ov_next_idx)
        for idx, (ctext, _, _) in enumerate(prim_clusters):
            if len(self._prewarm_queue) >= _PREWARM_QUEUE_MAX:
                return
            if not ctext or ctext.isspace():
                continue
            sz = prim_sizes[idx]
            _, fam_ov = self._resolve_script_font(ctext, sz, is_sub=False)
            key = (ctext, int(round(float(sz))), False, fam_ov)
            if key in seen:
                continue
            seen.add(key)
            self._prewarm_queue.append((ctext, float(sz), False, fam_ov))

        if sec_text and len(self._prewarm_queue) < _PREWARM_QUEUE_MAX:
            avg_p = (sum(prim_sizes) / len(prim_sizes)) if prim_sizes else (
                self._base_font_size * self._line_font_scale * self._char_font_scale
            )
            sub_px = _clamp(avg_p * (float(self._translation_scale_pct) / 100.0), 12.0, 120.0)
            for ctext, _, _ in split_graphemes(sec_text):
                if len(self._prewarm_queue) >= _PREWARM_QUEUE_MAX:
                    return
                if not ctext or ctext.isspace():
                    continue
                _, fam_ov = self._resolve_script_font(ctext, sub_px, is_sub=True)
                key = (ctext, int(round(float(sub_px))), True, fam_ov)
                if key in seen:
                    continue
                seen.add(key)
                self._prewarm_queue.append((ctext, float(sub_px), True, fam_ov))

    def _step_prewarm(self, max_items: int = _PREWARM_PER_TICK) -> None:
        """Incrementally warm at most ``max_items`` cold glyph sprites per tick (< 1.5 ms)."""
        if not self._prewarm_queue:
            return
        primary_color = (
            _parse_color(self._text_color, self._palette.lyric_primary)
            if self._text_color
            else _parse_color(self._palette.lyric_primary, "#FFF3EC")
        )
        secondary_color = _parse_color(self._palette.lyric_secondary, "#E8DCEB")
        glow_color = (
            _parse_color(self._glow_color, self._palette.lyric_glow)
            if self._glow_color
            else _parse_color(self._palette.lyric_glow, "#E6A9CC")
        )
        stroke_color = _parse_color(self._stroke_color, "#261A30")
        shadow_color = _parse_color(self._shadow_color, "#000000")

        built = 0
        while self._prewarm_queue and built < max_items:
            text, size_px, is_sub, fam_ov = self._prewarm_queue.popleft()
            if not text or text.isspace():
                continue
            font = self._make_font(size_px, is_sub=is_sub, family_override=fam_ov)
            base_color = secondary_color if is_sub else primary_color
            g_glow_sz = max(0, int(round(self._glow_size * (0.75 if is_sub else 1.0))))
            g_stroke_w = self._stroke_width * (0.75 if is_sub else 1.0)
            eff_glow_on = bool(self._glow_enabled and g_glow_sz > 0 and self._glow_alpha > 0)
            eff_stroke_on = bool(self._stroke_enabled and g_stroke_w > 0.0)
            q_stroke = round(float(g_stroke_w), 2) if eff_stroke_on else 0.0
            probe_key = (
                1.0 if self._low_perf_opt else _GLYPH_SUPERSAMPLE_DPR,
                text,
                font.family(),
                max(8, font.pixelSize()),
                int(font.weight()),
                bool(font.italic()),
                int(base_color.rgba()),
                eff_glow_on,
                int(g_glow_sz) if eff_glow_on else 0,
                int(self._glow_alpha) if eff_glow_on else 0,
                int(glow_color.rgba()) if eff_glow_on else 0,
                eff_stroke_on,
                q_stroke,
                int(stroke_color.rgba()) if eff_stroke_on else 0,
                bool(self._shadow_enabled),
                int(shadow_color.rgba()) if self._shadow_enabled else 0,
            )
            if (not self._low_perf_opt and self._art_style == "classic_bus_3d"
                    and self._shadow_enabled and self._perspective_enabled
                    and (self._persp_x_strength or self._persp_y_strength) and built + 1 < max_items):
                _get_plane_sprite(text, font, is_sub, shadow_color)
                built += 1
            if probe_key in _GLYPH_SPRITE_CACHE:
                continue
            _get_glyph_sprite(
                text,
                font,
                text_color=base_color, dpr_override=1.0 if self._low_perf_opt else None,
                glow_enabled=self._glow_enabled,
                glow_size=g_glow_sz,
                glow_alpha=self._glow_alpha,
                glow_color=glow_color,
                stroke_enabled=self._stroke_enabled,
                stroke_width=g_stroke_w,
                stroke_color=stroke_color,
                shadow_enabled=self._shadow_enabled,
                shadow_color=shadow_color,
            )
            built += 1

    def _sync_timers(self, now_ms: float | None = None) -> None:
        if not self.isVisible():
            self._stop_timers()
            return

        now = self._now_ms() if now_ms is None else now_ms
        if self._should_finish_temp_preview(now):
            self._stop_timers()
            QTimer.singleShot(0, self._finish_temp_preview)
            return

        if self._hide_after_fade_out:
            self._prune_expired(now)
            if not self._entries:
                self._stop_timers()
                gen = self._fade_out_gen
                QTimer.singleShot(0, lambda g=gen: self._finish_fade_out_hide(g))
                return

        needs_anim = False
        next_wake_ms: float | None = None
        guide_only = self._guide_only_preview or (not self._mode_enabled)

        if not guide_only and not self._retro_mode:
            if self._surface_fade_active:
                needs_anim = True
            active_entry = self._active_entry()
            eff_pos_ms = self._effective_position_ms(now)
            for entry in self._entries:
                is_active = active_entry is not None and entry.entry_id == active_entry.entry_id
                age_ms = max(0.0, now - entry.born_ms)
                reveal_ms = self._compute_entry_reveal_ms(
                    entry,
                    is_active=is_active,
                    age_ms=age_ms,
                    eff_pos_ms=eff_pos_ms,
                    now_ms=now,
                    update_watermark=False,
                )
                if entry.frozen_reveal_ms is None and reveal_ms < entry.block.entry_ms:
                    if self._is_playing:
                        needs_anim = True
                fade_at = entry.fade_at_ms
                if fade_at is not None:
                    if now < fade_at:
                        next_wake_ms = fade_at if next_wake_ms is None else min(next_wake_ms, fade_at)
                    elif entry.block.exit_style != ExitStyle.INSTANT and now < fade_at + entry.block.exit_ms:
                        needs_anim = True

            # Keep 60 FPS running while climax / audio emphasis energy is pulsing.
            if (
                (self._climax_boost_enabled or self._audio_emphasis_enabled)
                and self._entries
                and (self._smooth_climax > 0.01 or self._target_climax > 0.01)
            ):
                needs_anim = True

            # Keep 60 FPS running while living micro-shake is active on visible lyrics.
            if not self._low_perf_opt and self._shake_intensity > 0 and self._entries:
                needs_anim = True

            # Drain incremental next-line sprite prewarm queue while playing, then drop to 0% idle.
            if self._prewarm_queue and self._is_playing and self._entries:
                needs_anim = True

            # Keep 60 FPS karaoke sweep smooth for up to 250ms after latest playback frame.
            if (
                self._karaoke_sweep
                and self._is_playing
                and active_entry is not None
                and (not self._low_perf_opt or not self._is_classic_bus_family()
                     or active_entry.block.enter_style == EntranceStyle.TOKEN)
                and (now - self._last_frame_ms) <= _KARAOKE_MAX_EXTRAPOLATE_MS
            ):
                needs_anim = True

        guide_remaining = self._guide_until_ms - now
        if guide_remaining > 0.0:
            if self._retro_mode:
                next_wake_ms = self._guide_until_ms
            elif guide_remaining <= _GUIDE_FADE_WINDOW_MS:
                needs_anim = True
            else:
                fade_start = self._guide_until_ms - _GUIDE_FADE_WINDOW_MS
                next_wake_ms = fade_start if next_wake_ms is None else min(next_wake_ms, fade_start)

        # Static and retro lines need a single wake-up even with all animations stopped.
        if not needs_anim and not guide_only and self._is_playing and self._max_stay_sec:
            for entry in self._entries:
                if entry.fade_at_ms is None:
                    deadline_ms = now + max(1.0, self._remaining_stay_ms(entry, now))
                    next_wake_ms = deadline_ms if next_wake_ms is None else min(next_wake_ms, deadline_ms)

        if needs_anim:
            if self._wake_timer.isActive():
                self._wake_timer.stop()
            if not self._anim_timer.isActive():
                self._anim_timer.start()
        else:
            if self._anim_timer.isActive():
                self._anim_timer.stop()
            if next_wake_ms is not None:
                delay = max(1, int(math.ceil(next_wake_ms - now)))
                self._wake_timer.start(delay)
            elif self._wake_timer.isActive():
                self._wake_timer.stop()

    # ------------------------------------------------------------------
    # Display Area & Layout Engine
    # ------------------------------------------------------------------

    def _current_display_bounds(self, area_cfg: DisplayAreaConfig) -> PixelBounds:
        w = float(max(1, self.width()))
        h = float(max(1, self.height()))

        # refresh_screen_geometry() already accounts for avoid_taskbar (availableGeometry vs
        # geometry). Never double-subtract taskbar insets or hidden edge_guard margins here:
        # apply ONLY explicit region_safe_pct (0..15%) so "全屏 100%" reaches exact 0%–100%.
        safe_frac = _clamp(float(self._region_safe_pct) / 100.0, 0.0, 0.15)
        inset_x = w * safe_frac
        inset_y = h * safe_frac
        safe_l = inset_x
        safe_t = inset_y
        safe_r = max(safe_l + 1.0, w - inset_x)
        safe_b = max(safe_t + 1.0, h - inset_y)
        return DisplayAreaMath.compute_pixel_bounds(safe_l, safe_t, safe_r, safe_b, area_cfg)

    @staticmethod
    def _map_legacy_weight_to_qt6(weight_1_99: int, *, force_bold: bool, is_sub: bool) -> QFont.Weight:
        if force_bold:
            return QFont.Weight.DemiBold if is_sub else QFont.Weight.Bold
        w = max(1, min(99, int(weight_1_99)))
        if w <= 50:
            css = int(round(100.0 + (w - 1) * (300.0 / 49.0)))
        else:
            css = int(round(400.0 + (w - 50) * (500.0 / 49.0)))
        for cutoff, enum_val in (
            (150, QFont.Weight.Thin),
            (250, QFont.Weight.ExtraLight),
            (350, QFont.Weight.Light),
            (450, QFont.Weight.Normal),
            (550, QFont.Weight.Medium),
            (650, QFont.Weight.DemiBold),
            (750, QFont.Weight.Bold),
            (850, QFont.Weight.ExtraBold),
        ):
            if css < cutoff:
                return enum_val
        return QFont.Weight.Black

    def _make_font(
        self,
        size_px: float,
        bold: bool | None = None,
        *,
        is_sub: bool = False,
        family_override: str = "",
        style: _EntryRenderStyle | None = None,
    ) -> QFont:
        base_fam = style.font_family if style is not None else self._font_family
        fam = family_override.strip() if family_override else base_fam
        px = max(10, int(round(size_px)))
        base_bold = style.font_bold if style is not None else self._font_bold
        base_weight = style.font_weight if style is not None else self._font_weight
        base_italic = style.font_italic if style is not None else self._font_italic
        use_bold = base_bold if bold is None else bool(bold)
        weight = self._map_legacy_weight_to_qt6(base_weight, force_bold=use_bold, is_sub=is_sub)
        italic = bool(base_italic)
        key = (fam, px, int(weight), italic)
        cached = self._font_cache.get(key)
        if cached is not None:
            return cached
        if fam and _is_non_scalable_font_family(fam):
            fam = ""
        font = QFont(fam) if fam else QFont()
        font.setPixelSize(px)
        font.setWeight(weight)
        font.setItalic(italic)
        font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        if len(self._font_cache) >= 128:
            self._font_cache.clear()
        self._font_cache[key] = font
        return font

    def _resolve_script_font(self, text: str, size_px: float, *, is_sub: bool = False) -> tuple[QFont, str]:
        """Select per-script fallback font (JA/KO/Western) when enabled and glyph is supported."""
        base_font = self._make_font(size_px, is_sub=is_sub)
        if not text:
            return base_font, ""
        lead = next((ch for ch in text if not ch.isspace()), "")
        if not lead:
            return base_font, ""
        script = _detect_char_script(lead)
        cand_fam = ""
        if script == "ja" and self._font_ja_enabled and self._font_ja:
            cand_fam = self._font_ja
        elif script == "ko" and self._font_ko_enabled and self._font_ko:
            cand_fam = self._font_ko
        elif script == "western" and self._font_western_enabled and self._font_western:
            cand_fam = self._font_western
        if not cand_fam or cand_fam == self._font_family:
            return base_font, ""
        cand_font = self._make_font(size_px, is_sub=is_sub, family_override=cand_fam)
        try:
            fm = QFontMetricsF(cand_font)
            if fm.inFont(lead):
                return cand_font, cand_fam
        except Exception:
            pass
        return base_font, ""

    @staticmethod
    def _compute_screen_perspective(
        w: float,
        h: float,
        cx: float,
        cy: float,
        sw: float,
        sh: float,
        persp_x_strength: int,
        persp_y_strength: int,
        persp_compensation: int,
    ) -> QTransform:
        """Build position-aware screen-space 3D perspective around local block center."""
        if persp_x_strength <= 0 and persp_y_strength <= 0:
            return QTransform()
        half_sw = max(1.0, float(sw) * 0.5)
        half_sh = max(1.0, float(sh) * 0.5)
        rel_x = _clamp((float(cx) - half_sw) / half_sw, -1.0, 1.0)
        rel_y = _clamp((float(cy) - half_sh) / half_sh, -1.0, 1.0)
        persp_x = (float(persp_x_strength) / 1_000_000.0) * rel_x
        persp_y = (float(persp_y_strength) / 1_000_000.0) * rel_y
        scale_x = 1.0 + (float(persp_compensation) / 1000.0) * max(0.0, rel_x)

        half_w = max(1.0, float(w) * 0.5)
        half_h = max(1.0, float(h) * 0.5)
        max_persp = abs(persp_x) * half_w * scale_x + abs(persp_y) * half_h
        if max_persp > 0.45:
            damp = 0.45 / max_persp
            persp_x *= damp
            persp_y *= damp

        p_mat = QTransform(
            scale_x, 0.0, persp_x,
            0.0, 1.0, persp_y,
            0.0, 0.0, 1.0,
        )
        return QTransform.fromTranslate(-half_w, -half_h) * p_mat * QTransform.fromTranslate(half_w, half_h)

    @staticmethod
    def _project_and_fit_transform(
        raw_transform: QTransform,
        w: float,
        h: float,
        area: PixelBounds,
    ) -> tuple[QTransform, float, float]:
        """Compute exact 4-corner projected bounds and fit-clamp strictly inside Display Area."""
        corners = (
            raw_transform.map(QPointF(0.0, 0.0)),
            raw_transform.map(QPointF(w, 0.0)),
            raw_transform.map(QPointF(w, h)),
            raw_transform.map(QPointF(0.0, h)),
        )
        xs = [float(c.x()) for c in corners]
        ys = [float(c.y()) for c in corners]
        if all(math.isfinite(v) for v in xs + ys):
            proj_left = min(xs)
            proj_top = min(ys)
            proj_w = max(xs) - proj_left
            proj_h = max(ys) - proj_top
        else:
            proj_left, proj_top, proj_w, proj_h = 0.0, 0.0, 0.0, 0.0
        if not (math.isfinite(proj_w) and math.isfinite(proj_h) and proj_w > 0.0 and proj_h > 0.0):
            raw_transform = QTransform()
            proj_left, proj_top, proj_w, proj_h = 0.0, 0.0, w, h
        proj_w = max(1.0, proj_w)
        proj_h = max(1.0, proj_h)

        fit = min(1.0, area.width / proj_w, area.height / proj_h)
        post = QTransform()
        post.scale(fit, fit)
        post.translate(-proj_left, -proj_top)
        final_transform = raw_transform * post
        box_w = min(area.width, proj_w * fit)
        box_h = min(area.height, proj_h * fit)
        return final_transform, box_w, box_h

    def _assign_birth_depth(self, seed: int) -> int:
        """Legacy H54 immutable birth depth layer (0 .. depth_layers - 1); never snaps on retirement."""
        if not self._depth_enabled:
            return 0
        layers = max(2, int(self._depth_layers))
        return random.Random((int(seed) ^ 0x483534) & 0xFFFFFFFF).randrange(layers)

    @staticmethod
    def _depth_scale(level: int, depth_layers: int, depth_strength_pct: int) -> float:
        if level <= 0:
            return 1.0
        layers = max(2, int(depth_layers))
        strength = _clamp(float(depth_strength_pct) / 100.0, 0.0, 1.0)
        ratio = min(1.0, float(level) / float(max(1, layers - 1)))
        return max(0.72, 1.0 - ratio * (0.06 + 0.12 * strength))

    @staticmethod
    def _depth_alpha(level: int, depth_layers: int = 5, depth_strength_pct: int | None = None) -> float:
        if level <= 0:
            return 1.0
        if depth_strength_pct is not None:
            strength = _clamp(float(depth_strength_pct) / 100.0, 0.0, 1.0)
            if strength <= 0.0:
                return 1.0
            fine = strength ** 1.25
            ratio = min(1.0, float(level) / float(max(1, int(depth_layers) - 1)))
            return max(0.66, 1.0 - ratio * (0.32 * fine))
        if depth_layers <= 6:
            return max(0.55, 1.0 - 0.045 * float(level))
        ratio = min(1.0, float(level) / float(max(1, depth_layers - 1)))
        return max(0.48, 1.0 - 0.50 * ratio)

    def _advance_living_shake(self, entry: _LineEntry, now_ms: float) -> None:
        intensity = float(self._shake_intensity)
        count = len(entry.block.glyphs)
        if intensity <= 0.0 or count == 0:
            if entry.shake_states:
                entry.shake_states.clear()
            entry.last_shake_ms = now_ms
            return

        cadence_ms = max(20.0, float(self._shake_speed))
        if len(entry.shake_states) != count:
            rng = random.Random((entry.block.seed ^ 0x5A17) & 0xFFFFFFFF)
            entry.shake_states = [
                _GlyphShakeState(
                    cur_x=0.0,
                    cur_y=0.0,
                    target_x=rng.uniform(-intensity, intensity),
                    target_y=rng.uniform(-intensity, intensity),
                    next_target_ms=now_ms + rng.uniform(0.0, cadence_ms),
                )
                for _ in range(count)
            ]
            entry.last_shake_ms = now_ms
            return

        dt_ms = _clamp(now_ms - entry.last_shake_ms, 0.0, 120.0)
        entry.last_shake_ms = now_ms
        if dt_ms <= 0.0:
            return

        alpha = 1.0 - (0.70 ** (dt_ms / cadence_ms))
        for st in entry.shake_states:
            if now_ms >= st.next_target_ms:
                st.target_x = random.uniform(-intensity, intensity)
                st.target_y = random.uniform(-intensity, intensity)
                st.next_target_ms = now_ms + cadence_ms * random.uniform(0.85, 1.15)
            st.cur_x += (st.target_x - st.cur_x) * alpha
            st.cur_y += (st.target_y - st.cur_y) * alpha

    def _sample_angle_deg(self, rng: random.Random, *, prefer_sign: float | None = None) -> float:
        if not self._tilt_enabled:
            return 0.0
        lo = min(self._angle_min, self._angle_max)
        hi = max(self._angle_min, self._angle_max)
        if abs(hi - lo) < 1e-4:
            return lo
        if prefer_sign is not None and lo < 0.0 < hi:
            if prefer_sign >= 0.0:
                return (0.25 + 0.75 * rng.random()) * hi
            return (0.25 + 0.75 * rng.random()) * lo
        val = rng.uniform(lo, hi)
        if lo < 0.0 < hi and max(abs(lo), abs(hi)) >= 5.0 and abs(val) < 2.0:
            val = (2.0 if val >= 0.0 else -2.0)
        return _clamp(val, lo, hi)

    def _resolve_line_transform(self, line_seed: int, line_index: int) -> tuple[float, float, float]:
        rng = random.Random((line_seed ^ (line_index * 7919) ^ 0x4D4F54) & 0xFFFFFFFF)
        # Note: avoid (line_seed ^ line_index) & 1 because line_seed = song_seed*31 + line_index cancels parity!
        sign = 1.0 if (((line_seed >> 4) ^ line_index) & 1) == 0 else -1.0

        tilt_deg = self._sample_angle_deg(rng, prefer_sign=sign)

        rot_x = 0.0
        rot_y = 0.0
        if self._perspective_enabled and self._perspective_strength > 0.0:
            rot_x = (rng.random() - 0.5) * self._perspective_strength
            rot_y = -sign * (0.35 + 0.55 * rng.random()) * self._perspective_strength

        return (tilt_deg, rot_x, rot_y)

    def _compute_classic_bus_3d_perspective(
        self, w: float, h: float, block_cx: float, block_cy: float,
        sw: float, sh: float, line_seed: int, line_index: int,
    ) -> tuple[QTransform, float, float]:
        """Project the upright staircase without a second, whole-line Z rotation."""
        px_norm = _clamp(self._persp_x_strength / 100.0, 0.0, 1.0)
        py_norm = _clamp(self._persp_y_strength / 100.0, 0.0, 1.0)
        if not self._perspective_enabled or (px_norm <= 0.0 and py_norm <= 0.0):
            return QTransform(), 0.0, 0.0

        rel_x = _clamp((block_cx - sw * 0.5) / max(1.0, sw * 0.5), -1.0, 1.0)
        rel_y = _clamp((block_cy - sh * 0.5) / max(1.0, sh * 0.5), -1.0, 1.0)
        rng = random.Random((line_seed ^ (line_index * 7919) ^ 0x33444255) & 0xFFFFFFFF)
        yaw_peak = 52.0 * px_norm ** 0.62
        pitch_peak = 26.0 * py_norm ** 0.65
        alternate = 1.0 if (((line_seed >> 4) ^ line_index) & 1) == 0 else -1.0
        if self._focus_3d_enabled:
            focus = self._focus_rect(sw, sh)
            fl, ft, fr, fb = focus.getCoords()
            fcx, fcy = focus.center().x(), focus.center().y()
            fhw, fhh = focus.width() * 0.5, focus.height() * 0.5
            dx, dy = block_cx - fcx, block_cy - fcy
            nx = _clamp(dx / max(1.0, fcx, sw - fcx), -1.0, 1.0)
            ny = _clamp(dy / max(1.0, fcy, sh - fcy), -1.0, 1.0)
            ex = max(0.0, abs(dx) - fhw) / max(1.0, fl, sw - fr, sw * 0.25)
            ey = max(0.0, abs(dy) - fhh) / max(1.0, ft, sh - fb, sh * 0.25)
            orbit_boost = 0.72 + 0.72 * _clamp(math.hypot(ex, ey) * 0.9 + math.hypot(nx, ny) * 0.45, 0.0, 1.25)
            horiz_sign = math.copysign(1.0, nx) if abs(nx) > 0.04 else alternate
            vert_sign = math.copysign(1.0, ny) if abs(ny) > 0.04 else (1.0 if line_index % 2 == 0 else -1.0)
            rot_y = _clamp(horiz_sign * (0.56 + 0.44 * abs(nx) ** 0.75) * yaw_peak
                           * orbit_boost * rng.uniform(0.92, 1.08), -52.0, 52.0)
            rot_x = _clamp(vert_sign * (0.30 + 0.70 * abs(ny) ** 0.75) * pitch_peak
                           * orbit_boost * rng.uniform(0.92, 1.08), -26.0, 26.0)
        else:
            yaw_sign = math.copysign(1.0, rel_x) if abs(rel_x) >= 0.42 else alternate
            rot_y = _clamp(yaw_sign * yaw_peak * (0.85 + 0.33 * rng.random()), -52.0, 52.0)
            rot_x = _clamp(pitch_peak * (0.55 * rel_y + rng.uniform(-0.55, 0.55)), -26.0, 26.0)

        return self._classic_bus_3d_transform(w, h, rot_x, rot_y)

    def _classic_bus_3d_transform(
        self, w: float, h: float, rot_x: float, rot_y: float,
    ) -> tuple[QTransform, float, float]:
        cx, cy = w * 0.5, h * 0.5
        normal = _clamp(1180.0 / max(w, h, 1.0), 0.18, 2.75)
        corners = (QPointF(), QPointF(w, 0.0), QPointF(w, h), QPointF(0.0, h))
        for _ in range(16):
            cos_y = max(0.72, math.cos(math.radians(rot_y)))
            comp_scale_x = min(1.18, 1.0 + self._persp_compensation / 100.0 * (1.0 / cos_y - 1.0) * 1.4)
            t = QTransform()
            t.translate(cx, cy)
            t.scale(1.0 / normal, 1.0 / normal)
            t.rotate(rot_y, Qt.Axis.YAxis)
            t.rotate(rot_x, Qt.Axis.XAxis)
            t.scale(comp_scale_x, 1.0)
            t.scale(normal, normal)
            t.translate(-cx, -cy)

            # The homogeneous denominator is affine, so its minimum is at a corner.
            for corner in corners:
                denom = t.m13() * corner.x() + t.m23() * corner.y() + t.m33()
                if not math.isfinite(denom) or denom < 0.36:
                    break
                mapped = t.map(corner)
                if not (math.isfinite(mapped.x()) and math.isfinite(mapped.y())):
                    break
            else:
                return t, rot_x, rot_y
            rot_y *= 0.78
            rot_x *= 0.78
        return QTransform(), 0.0, 0.0

    def _resolve_line_base_px(self, line_index: int, line_seed: int) -> float:
        """Layer 1 (base_font_size) -> Layer 2 (per-line random / per-line override)."""
        tier1_px = _clamp(self._base_font_size, 12.0, 220.0)
        line_rng = random.Random((line_seed ^ (self._typography_seed * 997) ^ 0x11AE) & 0xFFFFFFFF)

        # Check current-song per-line override first:
        # supports {track_key: {str(idx): {...}|num}} or {str(idx): {...}|num}.
        override_val: Any = None
        if self._line_size_overrides:
            track_ov = self._line_size_overrides.get(self._track_key)
            if isinstance(track_ov, Mapping):
                override_val = track_ov.get(str(line_index))
                if override_val is None:
                    override_val = track_ov.get(line_index)  # type: ignore[arg-type]
            if override_val is None:
                override_val = self._line_size_overrides.get(str(line_index))
                if override_val is None:
                    override_val = self._line_size_overrides.get(line_index)  # type: ignore[arg-type]

        if isinstance(override_val, (list, tuple)) and len(override_val) >= 1:
            try:
                lo_pt = max(10.0, min(160.0, float(override_val[0])))
                hi_raw = float(override_val[1]) if len(override_val) >= 2 else lo_pt
                hi_pt = max(lo_pt, min(160.0, hi_raw))
                u = line_rng.triangular(0.0, 1.0, 0.5) if self._line_size_distribution == "center" else line_rng.random()
                return _clamp((lo_pt + u * (hi_pt - lo_pt)) * 1.3333333 * self._line_font_scale, 12.0, 220.0)
            except (TypeError, ValueError):
                pass
        elif isinstance(override_val, Mapping):
            try:
                if "size" in override_val or "px" in override_val:
                    raw_px = float(override_val.get("px", override_val.get("size")))
                    return _clamp(raw_px * self._line_font_scale, 12.0, 220.0)
                lo_pt = max(10.0, min(160.0, float(override_val.get("min_pt", override_val.get("min", 24)))))
                hi_pt = max(lo_pt, min(160.0, float(override_val.get("max_pt", override_val.get("max", lo_pt)))))
                u = line_rng.triangular(0.0, 1.0, 0.5) if self._line_size_distribution == "center" else line_rng.random()
                return _clamp((lo_pt + u * (hi_pt - lo_pt)) * 1.3333333 * self._line_font_scale, 12.0, 220.0)
            except (TypeError, ValueError):
                pass
        elif isinstance(override_val, (int, float)) and not isinstance(override_val, bool):
            fixed_pt = max(10.0, min(160.0, float(override_val)))
            return _clamp(fixed_pt * 1.3333333 * self._line_font_scale, 12.0, 220.0)

        if self._line_size_enabled:
            u = line_rng.triangular(0.0, 1.0, 0.5) if self._line_size_distribution == "center" else line_rng.random()
            if self._line_size_mode == "absolute":
                lo_pt = float(max(10, min(120, self._line_size_min_pt)))
                hi_pt = float(max(int(lo_pt), min(120, self._line_size_max_pt)))
                return _clamp((lo_pt + u * (hi_pt - lo_pt)) * 1.3333333 * self._line_font_scale, 12.0, 220.0)
            delta = _clamp(float(self._line_size_delta_pct) / 100.0, 0.0, 0.90)
            factor = (1.0 - delta) + u * (2.0 * delta)
            return _clamp(tier1_px * self._line_font_scale * factor, 12.0, 220.0)

        return _clamp(tier1_px * self._line_font_scale, 12.0, 220.0)

    def _compute_primary_glyph_sizes(
        self,
        clusters: list[tuple[str, int, int]],
        line_seed: int,
        line_index: int = 0,
    ) -> list[float]:
        """Full 3-tier typography sizing: Layer 1 (base) -> Layer 2 (line) -> Layer 3 (char)."""
        count = len(clusters)
        if count == 0:
            return []
        line_px = self._resolve_line_base_px(line_index, line_seed)
        base_px = _clamp(line_px * self._char_font_scale, 12.0, 220.0)
        if not self._char_random_enabled:
            return [base_px] * count

        rng = random.Random((line_seed ^ (self._typography_seed * 997) ^ 0x5EED) & 0xFFFFFFFF)

        # Layer 3A: Absolute pt range (overrides Layer 1 & Layer 2).
        if (
            self._char_size_scope == "absolute"
            and self._char_size_min > 0
            and self._char_size_max >= self._char_size_min
        ):
            lo_pt = self._char_size_min
            hi_pt = self._char_size_max
            phase = rng.random() * math.tau
            sizes: list[float] = []
            prev_pt: int | None = None
            for idx, (text, _, _) in enumerate(clusters):
                if hi_pt > lo_pt:
                    if self._char_size_mode == "wave":
                        t = 0.5 if count <= 1 else idx / float(count - 1)
                        wave_u = 0.5 + 0.5 * math.sin(phase + t * 2.5 * math.pi)
                        u = _clamp(wave_u * 0.78 + rng.random() * 0.22, 0.0, 1.0)
                        chosen_pt = int(round(lo_pt + u * (hi_pt - lo_pt)))
                    else:
                        chosen_pt = rng.randint(lo_pt, hi_pt)
                    if self._char_avoid_adjacent_equal and prev_pt is not None and chosen_pt == prev_pt:
                        for _ in range(4):
                            cand = rng.randint(lo_pt, hi_pt)
                            if cand != prev_pt:
                                chosen_pt = cand
                                break
                else:
                    chosen_pt = lo_pt
                prev_pt = chosen_pt
                px = float(chosen_pt) * 1.3333333 * self._char_font_scale
                if len(text) == 1 and text in _PUNCTUATION_CHARS:
                    px *= 0.92
                sizes.append(_clamp(px, 12.0, 240.0))
            return sizes

        # Layer 3B: Relative modulation around Layer 2 line size.
        if self._char_size_scope == "relative" and self._char_size_delta_pct > 0:
            delta = _clamp(float(self._char_size_delta_pct) / 100.0, 0.0, 0.80)
            phase = rng.random() * math.tau
            sizes = []
            prev_q: int | None = None
            for idx, (text, _, _) in enumerate(clusters):
                if self._char_size_mode == "wave":
                    t = 0.5 if count <= 1 else idx / float(count - 1)
                    wave = math.sin(phase + t * 2.5 * math.pi)
                    factor = 1.0 + delta * (0.72 * wave + (rng.random() - 0.5) * 0.55)
                else:
                    factor = 1.0 + rng.uniform(-delta, delta)
                q = int(round(factor * 20.0))
                if self._char_avoid_adjacent_equal and prev_q is not None and q == prev_q and delta >= 0.05:
                    for _ in range(4):
                        cand_f = 1.0 + rng.uniform(-delta, delta)
                        cand_q = int(round(cand_f * 20.0))
                        if cand_q != prev_q:
                            factor, q = cand_f, cand_q
                            break
                prev_q = q
                if len(text) == 1 and text in _PUNCTUATION_CHARS:
                    factor *= 0.92
                sizes.append(_clamp(base_px * factor, 12.0, 240.0))
            return sizes

        if self._char_jitter <= 1e-4:
            return [base_px] * count

        phase = rng.random() * math.tau
        sizes = []
        for idx, (text, _, _) in enumerate(clusters):
            t = 0.5 if count <= 1 else idx / float(count - 1)
            wave = math.sin(phase + t * 2.5 * math.pi)
            noise = (rng.random() - 0.5) * 0.65
            factor = 1.0 + self._char_jitter * (0.65 * wave + noise)
            if len(text) == 1 and text in _PUNCTUATION_CHARS:
                factor *= 0.92
            sizes.append(_clamp(base_px * factor, 12.0, 240.0))
        return sizes

    def _pick_classic_bus_anchor(
        self,
        *,
        primary_len: float,
        primary_h: float,
        sub_len: float,
        sub_h: float,
        pad: float,
        area: PixelBounds,
        peers: list[_LineEntry],
        song_seed: int,
        line_index: int,
        record_recent: bool = True,
    ) -> tuple[float, float, float]:
        """4x3 stratified full-screen spread ported from legacy LimbusLyric place_randomly."""
        rng = random.Random((song_seed ^ (line_index * 7919) ^ 0x4D4F54) & 0xFFFFFFFF)
        sign = 1.0 if (((song_seed * 31 + line_index) >> 4 ^ line_index) & 1) == 0 else -1.0

        orbit = self._art_style == "classic_bus_3d" and self._focus_3d_enabled
        if not self._random_position and not orbit:
            angle = self._sample_angle_deg(rng, prefer_sign=sign)
            return area.center_x, area.center_y, angle

        sw = max(1.0, area.width)
        sh = max(1.0, area.height)
        x_margin = min(sw * 0.20, max(24.0, sw * 0.035))
        y_margin_t = min(sh * 0.22, max(28.0, sh * 0.055))
        y_margin_b = min(sh * 0.22, max(32.0, sh * 0.065))
        vis_x_lo = area.left + x_margin
        vis_x_hi = max(vis_x_lo, area.right - x_margin)
        vis_y_lo = area.top + y_margin_t
        vis_y_hi = max(vis_y_lo, area.bottom - y_margin_b)

        # Build collision obstacles (active history + fading lines with upward rise sweep).
        obstacles: list[tuple[tuple[float, float, float, float], float, float]] = []
        rise_sweep = float(self._rise_speed) * 28.0
        for peer in peers:
            r = peer.block.box
            shake_pad = min(24.0, float(self._shake_intensity) * 2.0)
            obox = (r.left() - shake_pad, r.top() - shake_pad, r.right() + shake_pad, r.bottom() + shake_pad)
            if peer.fade_at_ms is not None:
                obox = (obox[0], obox[1] - rise_sweep, obox[2], obox[3])
                weight = 0.72
            else:
                weight = 1.0
            obstacles.append((obox, float(peer.block.angle_deg), weight))

        recent = list(self._placement_recent[-18:])
        cols, rows = 4, 3
        recent_cells: dict[tuple[int, int], int] = {}
        for rx, ry, _ra in recent:
            cell = (
                min(cols - 1, max(0, int((rx - area.left) / sw * cols))),
                min(rows - 1, max(0, int((ry - area.top) / sh * rows))),
            )
            recent_cells[cell] = recent_cells.get(cell, 0) + 1
        max_recent_cell = max(recent_cells.values(), default=0)

        usable_w = max(1.0, vis_x_hi - vis_x_lo)
        usable_h = max(1.0, vis_y_hi - vis_y_lo)
        cell_w = usable_w / cols
        cell_h = usable_h / rows

        def random_visual_in_cell(col: int, row: int) -> tuple[float, float]:
            left = vis_x_lo + col * cell_w
            right = vis_x_lo + (col + 1) * cell_w
            top = vis_y_lo + row * cell_h
            bottom = vis_y_lo + (row + 1) * cell_h
            ix = min(cell_w * 0.16, 48.0)
            iy = min(cell_h * 0.16, 36.0)
            if right - left <= ix * 2.0:
                ix = 0.0
            if bottom - top <= iy * 2.0:
                iy = 0.0
            return rng.uniform(left + ix, right - ix), rng.uniform(top + iy, bottom - iy)

        candidates: list[tuple[float, float]] = []
        cells = [(c, r) for r in range(rows) for c in range(cols)]
        crowded = len(obstacles) >= 3
        for _ in range(4 if crowded else 3):
            rng.shuffle(cells)
            for c, r in cells:
                candidates.append(random_visual_in_cell(c, r))
        extra = (40 if crowded else 24) if (obstacles or recent) else 10
        for _ in range(extra):
            candidates.append((rng.uniform(vis_x_lo, vis_x_hi), rng.uniform(vis_y_lo, vis_y_hi)))

        span_len = max(primary_len, sub_len, primary_h)
        extra_sub_h = (sub_h + float(self._translation_gap_px)) if sub_len > 0.0 else 0.0
        guard_pad = max(20.0, min(48.0, primary_h * 0.42))

        fbox = None
        strip_shallow_start = len(candidates)
        if orbit:
            # Focus coordinates are relative to the whole screen, not the lyric display bounds.
            focus = self._focus_rect(self.width(), self.height())
            if self._focus_3d_avoid:
                fbox = focus.getCoords()
            center = focus.center()
            rx = focus.width() * 0.5 + min(sw * 0.23, span_len * 0.5 + pad)
            ry = focus.height() * 0.5 + min(sh * 0.22, (primary_h + extra_sub_h) * 0.5 + pad)
            for step in range(16):
                theta = math.tau * step / 16
                x, y = math.cos(theta), math.sin(theta)
                radius = rng.uniform(1.0, 1.15) / max(abs(x), abs(y))
                candidates.append((
                    _clamp(center.x() + rx * x * radius, vis_x_lo, vis_x_hi),
                    _clamp(center.y() + ry * y * radius, vis_y_lo, vis_y_hi),
                ))
            strip_shallow_start = len(candidates)
            if fbox is not None:
                fl, ft, fr, fb = fbox
                top_h = ft - area.top
                bot_h = area.bottom - fb
                left_w = fl - area.left
                right_w = area.right - fr
                if top_h >= primary_h:
                    ty = _clamp(area.top + top_h * 0.5, vis_y_lo, vis_y_hi)
                    for frac in (0.28, 0.50, 0.72):
                        candidates.append((_clamp(area.left + sw * frac, vis_x_lo, vis_x_hi), ty))
                if bot_h >= primary_h:
                    by = _clamp(fb + bot_h * 0.5, vis_y_lo, vis_y_hi)
                    for frac in (0.28, 0.50, 0.72):
                        candidates.append((_clamp(area.left + sw * frac, vis_x_lo, vis_x_hi), by))
                if left_w >= primary_h * 2.0:
                    lx = _clamp(area.left + left_w * 0.5, vis_x_lo, vis_x_hi)
                    for frac in (0.28, 0.50, 0.72):
                        candidates.append((lx, _clamp(area.top + sh * frac, vis_y_lo, vis_y_hi)))
                if right_w >= primary_h * 2.0:
                    rx_c = _clamp(fr + right_w * 0.5, vis_x_lo, vis_x_hi)
                    for frac in (0.28, 0.50, 0.72):
                        candidates.append((rx_c, _clamp(area.top + sh * frac, vis_y_lo, vis_y_hi)))

        def approx_box(vx: float, vy: float, angle_deg: float) -> tuple[float, float, float, float]:
            rad = math.radians(angle_deg)
            ca, sa = abs(math.cos(rad)), abs(math.sin(rad))
            half_w = (span_len * ca + (primary_h + extra_sub_h) * sa) * 0.5 + pad
            half_h = (span_len * sa + (primary_h + extra_sub_h) * ca) * 0.5 + pad
            return (vx - half_w, vy - half_h, vx + half_w, vy + half_h)

        best_choice: tuple[float, float, float] | None = None
        best_ranked = -1e18

        for idx_c, (vx, vy) in enumerate(candidates):
            pref_s = sign if (idx_c % 3 == 0) else None
            ca = self._sample_angle_deg(rng, prefer_sign=pref_s)
            if idx_c >= strip_shallow_start and self._tilt_enabled and abs(ca) > 7.0:
                lo_a = min(self._angle_min, self._angle_max)
                hi_a = max(self._angle_min, self._angle_max)
                if lo_a <= 6.0 and hi_a >= -6.0:
                    ca = _clamp(ca * 0.30, max(lo_a, -7.0), min(hi_a, 7.0))
            box = approx_box(vx, vy, ca)
            score = rng.random() * 4.0

            cell = (
                min(cols - 1, max(0, int((vx - area.left) / sw * cols))),
                min(rows - 1, max(0, int((vy - area.top) / sh * rows))),
            )
            hits = float(recent_cells.get(cell, 0))
            score -= 34.0 * hits
            if max_recent_cell > 0:
                score += 10.0 * max(0.0, float(max_recent_cell) - hits)

            for rx, ry, ra in recent:
                dist = math.hypot(vx - rx, vy - ry)
                if dist < 160.0:
                    score -= (160.0 - dist) * 0.34
                elif dist < 300.0:
                    score -= (300.0 - dist) * 0.065
                if dist < 250.0 and _placement_angle_gap(ca, ra) < 5.0:
                    score -= 24.0

            worst_overlap = 0.0
            worst_guard = 0.0
            gbox = (box[0] - guard_pad, box[1] - guard_pad, box[2] + guard_pad, box[3] + guard_pad)
            cand_boxes = _placement_visible_boxes(box, area, self._horizontal_wrap)
            cand_gboxes = _placement_visible_boxes(gbox, area, self._horizontal_wrap)

            for obox, oangle, weight in obstacles:
                obs_boxes = _placement_visible_boxes(obox, area, self._horizontal_wrap)
                ogbox = (obox[0] - guard_pad, obox[1] - guard_pad, obox[2] + guard_pad, obox[3] + guard_pad)
                obs_gboxes = _placement_visible_boxes(ogbox, area, self._horizontal_wrap)
                ov = max(_placement_overlap_ratio(a, b) for a in cand_boxes for b in obs_boxes)
                gov = max(_placement_overlap_ratio(a, b) for a in cand_gboxes for b in obs_gboxes)
                worst_overlap = max(worst_overlap, ov)
                worst_guard = max(worst_guard, gov)
                agap = _placement_angle_gap(ca, oangle)
                score -= ov * (390.0 * weight) + gov * (145.0 * weight)
                if ov >= 0.32:
                    score -= 980.0 * weight
                    if agap < 14.0:
                        score -= 720.0 * weight
                elif ov >= 0.16 and agap < 11.0:
                    score -= 320.0 * weight

            outside = (
                max(0.0, area.left - box[0])
                + max(0.0, box[2] - area.right)
                + max(0.0, area.top - box[1])
                + max(0.0, box[3] - area.bottom)
            )
            if self._horizontal_wrap:
                score -= outside * 0.065
            else:
                score -= outside * 0.095

            tier = (
                4 if (worst_overlap <= 0.06 and worst_guard <= 0.32)
                else (3 if worst_overlap <= 0.12 else (2 if worst_overlap <= 0.22 else (1 if worst_overlap <= 0.32 else 0)))
            )
            if worst_guard > 0.58 and worst_overlap > 0.12:
                tier = min(tier, 1)
            if fbox is not None:
                # Account for edge_guard clamping so long lines pushed inward by screen edges still avoid fbox.
                eval_boxes = list(cand_boxes)
                if self._edge_guard:
                    bw = min(area.width, box[2] - box[0])
                    bh = min(area.height, box[3] - box[1])
                    cl = _clamp(vx - bw * 0.5, area.left, max(area.left, area.right - bw))
                    ct = _clamp(vy - bh * 0.5, area.top, max(area.top, area.bottom - bh))
                    eval_boxes.append((cl, ct, cl + bw, ct + bh))
                fov = max((_placement_overlap_ratio(a, fbox) for a in eval_boxes), default=0.0)
                fgov = max((_placement_overlap_ratio(a, fbox) for a in cand_gboxes), default=0.0)
                score -= fov * 1800.0 + fgov * 380.0
                if fov > 0.05:
                    tier = min(tier, 1 if fov < 0.25 else 0)
            ranked = tier * 10000.0 + score
            if ranked > best_ranked:
                best_ranked = ranked
                best_choice = (vx, vy, ca)

        if best_choice is None:
            best_choice = (area.center_x, area.center_y, self._sample_angle_deg(rng, prefer_sign=sign))

        if record_recent:
            self._placement_recent = (recent + [best_choice])[-18:]
        return best_choice

    def _layout_line(
        self,
        line_index: int,
        primary_text: str,
        secondary_text: str,
        words: tuple[LyricWord, ...],
        area: PixelBounds,
        existing_entries: list[_LineEntry] | None = None,
        *,
        line_start_ms: float = -1.0,
        line_interval_ms: float = 0.0,
        override_line_index: int | None = None,
    ) -> _LyricBlock:
        primary_text = single_line_text(primary_text)
        secondary_text = single_line_text(secondary_text)
        ov_line_idx = line_index if override_line_index is None else max(0, int(override_line_index))
        song_seed = (
            _stable_seed(self._track_key or primary_text)
            + self._seed_salt * 131
            + self._typography_seed * 997
        ) & 0xFFFFFFFF
        line_seed = ((song_seed * 31) + line_index) & 0xFFFFFFFF

        raw_enter_style = self._entrance_style
        if self._western_entrance_style != "inherit" and _is_predominantly_western(primary_text):
            raw_enter_style = self._coerce_entrance_style(self._western_entrance_style)
        enter_style = LyricMotionEngine.resolve_entrance(raw_enter_style, line_seed)
        exit_style = ExitStyle.INSTANT if self._retro_mode else LyricMotionEngine.resolve_exit(self._exit_style, line_seed)

        # Per-exit-style profile override (fade_ms & flavor) when configured.
        eff_fade_ms = self._fade_ms
        eff_exit_flavor = self._exit_flavor
        prof = self._exit_profiles.get(self._exit_style.value)
        if not isinstance(prof, Mapping) and self._exit_style != exit_style:
            prof = self._exit_profiles.get(exit_style.value)
        if isinstance(prof, Mapping):
            if "fade_ms" in prof:
                try:
                    eff_fade_ms = max(0, min(300000, int(float(prof["fade_ms"]))))
                except (TypeError, ValueError):
                    pass
            if "flavor" in prof:
                try:
                    flv = float(prof["flavor"])
                    eff_exit_flavor = _clamp(flv / 100.0 if flv > 1.0 else flv, 0.0, 1.0)
                except (TypeError, ValueError):
                    pass

        attack_ms = LyricMotionEngine.attack_duration_ms(enter_style)
        exit_ms = 0 if self._retro_mode else LyricMotionEngine.exit_duration_ms(exit_style, eff_fade_ms)

        primary_clusters = split_graphemes(primary_text)
        primary_sizes = self._compute_primary_glyph_sizes(primary_clusters, line_seed, line_index=ov_line_idx)
        if self._retro_mode and (self.width() < 800 or self.height() < 600):
            # Scale after all per-line and per-glyph overrides, before measuring or wrapping.
            scale = min(1.0, self.width() / 960.0, self.height() / 540.0)
            primary_sizes = [max(16.0, size * scale) for size in primary_sizes]
        avg_primary = (sum(primary_sizes) / len(primary_sizes)) if primary_sizes else (
            self._base_font_size * self._line_font_scale * self._char_font_scale
        )
        secondary_px = _clamp(avg_primary * (float(self._translation_scale_pct) / 100.0), 12.0, 120.0)

        # Generous padding for soft-blur glow, vector outline, drop shadow, living shake & climax pulse.
        pad = max(
            10.0,
            (float(self._glow_size) + 6.0) if (self._glow_enabled and self._glow_size > 0) else 6.0,
            (self._stroke_width * 2.0 + 4.0) if self._stroke_enabled else 0.0,
        ) + float(self._shake_intensity)
        if self._climax_boost_enabled or self._audio_emphasis_enabled:
            pad += 8.0

        if self._retro_mode:
            pad = 10.0
        enhanced_3d = not self._retro_mode and self._art_style == "classic_bus_3d"
        if enhanced_3d:
            pad = max(26.0, pad)
        rot_x = rot_y = 0.0
        char_timings = None if self._retro_mode else _map_word_timings(primary_text, words)
        has_word_timings = char_timings is not None

        peers = self._entries if existing_entries is None else existing_entries

        # Both styles share the same upright glyphs, anchor selection and parallel return lanes.
        if self._is_classic_bus_family():
            def measure_track(
                clusters: list[tuple[str, int, int]],
                sizes: list[float],
                is_sub: bool,
            ) -> tuple[list[tuple[_MeasuredGrapheme, str]], float, float]:
                if not clusters:
                    return [], 0.0, 0.0
                gap = self._letter_spacing * (0.6 if is_sub else 1.0)
                items: list[tuple[_MeasuredGrapheme, str]] = []
                max_h = 0.0
                for idx, (cluster_text, c_start, c_end) in enumerate(clusters):
                    # A standalone control consumes no advance or letter spacing. Keep
                    # original cluster offsets so the following glyph still matches its word.
                    if _invisible_cluster(cluster_text):
                        continue
                    sz = sizes[idx]
                    font, fam_ov = self._resolve_script_font(cluster_text, sz, is_sub=is_sub)
                    fm = QFontMetricsF(font)
                    left_b = 0.0
                    adv = float(fm.horizontalAdvance(cluster_text))
                    asc, desc = float(fm.ascent()), float(fm.descent())
                    if cluster_text.isspace():
                        adv = _clamp(adv, sz * 0.25, sz * 1.5)
                    else:
                        # Qt 6.12 may return an empty ink rectangle at (100000, 100000).
                        tight = fm.tightBoundingRect(cluster_text)
                        coord_limit = max(sz * 6.0, 256.0)
                        size_limit = max(sz * 8.0, 512.0)
                        if (not tight.isEmpty()
                                and all(math.isfinite(v) and abs(v) <= coord_limit for v in tight.getCoords())
                                and tight.width() <= size_limit and tight.height() <= size_limit):
                            left_b = min(0.0, tight.left())
                            adv = max(adv, tight.right()) - left_b
                            asc = max(asc, -tight.top())
                            desc = max(desc, tight.bottom())
                    if not math.isfinite(adv) or adv <= 0.0:
                        adv = max(sz * 0.35, 1.0)
                    max_h = max(max_h, asc + desc)
                    if items:
                        prev = items[-1][0]
                        eff_gap = max(gap, -0.5 * min(prev.advance, adv))
                        start_x = prev.start_x + prev.advance + eff_gap
                    else:
                        start_x = 0.0
                    items.append(
                        (
                            _MeasuredGrapheme(
                                text=cluster_text,
                                char_start=c_start,
                                char_end=c_end,
                                size_px=sz,
                                left_bearing=left_b,
                                advance=adv,
                                ascent=asc,
                                descent=desc,
                                start_x=start_x,
                            ),
                            fam_ov,
                        )
                    )
                if not items:
                    return [], 0.0, 0.0
                last_m = items[-1][0]
                total_len = last_m.start_x + last_m.advance
                return items, total_len, max(max_h, 1.0)

            prim_measured, prim_len, prim_h = measure_track(primary_clusters, primary_sizes, is_sub=False)
            sub_clusters = split_graphemes(secondary_text) if secondary_text.strip() else []
            sub_measured, sub_len, sub_h = measure_track(
                sub_clusters, [secondary_px] * len(sub_clusters), is_sub=True
            )

            # 4x3 stratified full-screen spread anchor & angle selection!
            target_cx, target_cy, angle_deg = self._pick_classic_bus_anchor(
                primary_len=prim_len,
                primary_h=prim_h,
                sub_len=sub_len,
                sub_h=sub_h,
                pad=pad,
                area=area,
                peers=peers,
                song_seed=song_seed,
                line_index=line_index,
                record_recent=(existing_entries is None),
            )
            lo_a, hi_a = sorted((self._angle_min, self._angle_max))
            if self._tilt_enabled and hi_a - lo_a > 1e-4 and abs(angle_deg) > 1.0:
                # Reserve space for both tracks and wrapped lanes before budgeting
                # the vertical rise of the diagonal. Narrow Latin glyphs also need
                # extra separation as the slope increases.
                avail_h = max(1.0, area.height - 2.0 * pad)
                vis_w = max(80.0, area.width - min(pad, 32.0))
                line_h = prim_h + (sub_h + self._translation_gap_px if sub_measured else 0.0)
                lane_h = max(prim_h * 1.18, prim_h + 10.0, line_h * 1.15)
                wrap_span = max(80.0, vis_w - min(vis_w * 0.16, max(prim_h * 1.1, 48.0)))

                def projected_height(degrees: float) -> float:
                    rad = math.radians(abs(degrees))
                    sine, cosine = math.sin(rad), math.cos(rad)
                    span = max(prim_len, sub_len, prim_len * cosine + len(prim_measured) * prim_h * sine * 0.78,
                               sub_len * cosine + len(sub_measured) * sub_h * sine * 0.78)
                    if self._horizontal_wrap and span * cosine > vis_w:
                        wraps = math.ceil((span * cosine - vis_w) / wrap_span)
                        return line_h + (vis_w * sine + wraps * lane_h) / max(cosine, 0.15)
                    return line_h + span * sine

                est_total_h = projected_height(angle_deg)
                if est_total_h > avail_h * 1.05:
                    low, high = 0.0, abs(angle_deg)
                    for _ in range(10):
                        mid = (low + high) * 0.5
                        if projected_height(mid) <= avail_h:
                            low = mid
                        else:
                            high = mid
                    angle_deg = _clamp(math.copysign(max(0.01, low), angle_deg), lo_a, hi_a)

            angle_rad = math.radians(angle_deg)
            cos_a = math.cos(angle_rad)
            sin_a = math.sin(angle_rad)
            perp_x = -sin_a
            perp_y = cos_a

            # Recompute diagonal steps for steep 60°–90° angles so upright narrow glyphs never collide.
            def build_single_line_cursors(items: list[tuple[_MeasuredGrapheme, str]], is_sub: bool) -> list[float]:
                if not items:
                    return []
                gap = self._letter_spacing * (0.6 if is_sub else 1.0)
                cursors: list[float] = [0.0]
                for idx in range(1, len(items)):
                    prev = items[idx - 1][0]
                    cur = items[idx][0]
                    eff_gap = max(gap, -0.5 * min(prev.advance, cur.advance))
                    step = max(
                        prev.advance,
                        abs(cos_a) * prev.advance + abs(sin_a) * (prev.ascent + prev.descent) * 0.78,
                    )
                    cursors.append(cursors[-1] + step + eff_gap)
                return cursors

            prim_cursors = build_single_line_cursors(prim_measured, is_sub=False)
            sub_cursors = build_single_line_cursors(sub_measured, is_sub=True)
            prim_span = (prim_cursors[-1] + prim_measured[-1][0].advance) if prim_measured else 0.0
            sub_span = (sub_cursors[-1] + sub_measured[-1][0].advance) if sub_measured else 0.0
            max_diag_span = max(prim_span, sub_span)

            non_space_primary_count = max(1, sum(not m.text.isspace() for m, _ in prim_measured))
            eff_attack_ms = int(attack_ms)
            if self._stagger_ms <= 0 or enter_style == EntranceStyle.TOKEN:
                classic_step_ms = 0.0
            else:
                stagger_factor = _clamp(float(self._stagger_ms) / 48.0, 0.4, 2.2)
                classic_step_ms = _classic_char_step_ms(line_interval_ms, non_space_primary_count) * stagger_factor

            # Legacy adaptive interval budget & attack compression for fast ordinary LRC lines.
            if char_timings is None and 0.0 < line_interval_ms < 7000.0:
                _, tail = _classic_span_profile(line_interval_ms, non_space_primary_count)
                max_reveal_budget = max(80.0, line_interval_ms - tail)
                attack_cap = max(24, int(max_reveal_budget * 0.35))
                if classic_step_ms <= 65.0 or line_interval_ms <= 1600.0:
                    if classic_step_ms > 0.0:
                        eff_attack_ms = max(24, min(eff_attack_ms, int(round(classic_step_ms * 1.9))))
                    eff_attack_ms = max(24, min(eff_attack_ms, attack_cap))
                if enter_style != EntranceStyle.TOKEN and non_space_primary_count > 1 and classic_step_ms > 0.0:
                    if max_reveal_budget < float(non_space_primary_count) * 10.0:
                        classic_step_ms = 0.0
                        eff_attack_ms = max(20, min(eff_attack_ms, max(20, int(max_reveal_budget * 0.5))))
                    else:
                        if (non_space_primary_count - 1) * classic_step_ms + eff_attack_ms > max_reveal_budget:
                            eff_attack_ms = max(24, min(eff_attack_ms, attack_cap))
                            avail_delays = max(0.0, max_reveal_budget - float(eff_attack_ms))
                            max_step = avail_delays / float(non_space_primary_count - 1)
                            if classic_step_ms > max_step:
                                classic_step_ms = max(10.0, max_step)
                                rem_attack = max(20, int(max_reveal_budget - (non_space_primary_count - 1) * classic_step_ms))
                                eff_attack_ms = max(
                                    20,
                                    min(eff_attack_ms, int(round(classic_step_ms * 1.9)), rem_attack),
                                )
                                if (non_space_primary_count - 1) * classic_step_ms + eff_attack_ms > max_reveal_budget:
                                    classic_step_ms = max(
                                        0.0,
                                        (max_reveal_budget - float(eff_attack_ms))
                                        / float(non_space_primary_count - 1),
                                    )

            # Anchor for word-by-word classic_bus progressive reveal.
            word_base_t: float | None = None
            if char_timings is not None:
                first_w_start: float | None = None
                onsets: list[float] = []
                last_w_end: float = 0.0
                for m, _ in prim_measured:
                    c_start, c_end = m.char_start, m.char_end
                    if not m.text.isspace() and c_start < len(char_timings):
                        ws = char_timings[c_start][0]
                        end_ci = min(len(char_timings) - 1, max(c_start, c_end - 1))
                        we = char_timings[end_ci][1]
                        if first_w_start is None:
                            first_w_start = ws
                        onsets.append(ws)
                        last_w_end = max(last_w_end, we)
                if line_start_ms >= 0.0:
                    word_base_t = line_start_ms
                elif first_w_start is not None:
                    word_base_t = first_w_start
                else:
                    word_base_t = char_timings[0][0]
                if first_w_start is not None and (first_w_start - word_base_t) > 350.0:
                    word_base_t = first_w_start

                # Adapt attack_ms down on dense/fast word-by-word passages so tokens stay crisp.
                pos_gaps = sorted(
                    onsets[i] - onsets[i - 1]
                    for i in range(1, len(onsets))
                    if (onsets[i] - onsets[i - 1]) > 1.0
                )
                total_w_span = max(0.0, last_w_end - first_w_start) if first_w_start is not None else 0.0
                if pos_gaps:
                    median_gap = pos_gaps[len(pos_gaps) // 2]
                    if median_gap < 140.0 or (0.0 < total_w_span < 1200.0):
                        eff_attack_ms = max(24, min(eff_attack_ms, int(round(median_gap * 1.35))))
                elif 0.0 < total_w_span < 1200.0:
                    eff_attack_ms = max(24, min(eff_attack_ms, int(round(total_w_span * 0.35))))

            output: list[_Glyph] = []
            order = 0
            primary_counter = 0
            prev_primary_delay = 0
            primary_max_delay = 0
            last_primary_word_end_rel = 0.0

            prim_center_shift = (max_diag_span - prim_span) * 0.5
            for idx, (m, fam_ov) in enumerate(prim_measured):
                if m.text.isspace():
                    continue
                if char_timings is not None and m.char_start < len(char_timings):
                    end_ci = min(len(char_timings) - 1, max(m.char_start, m.char_end - 1))
                    w_start: float | None = char_timings[m.char_start][0]
                    w_end: float | None = char_timings[end_ci][1]
                else:
                    w_start = None
                    w_end = None

                if enter_style == EntranceStyle.TOKEN:
                    delay = 0
                elif w_start is not None and word_base_t is not None:
                    raw_delay = int(round(max(0.0, w_start - word_base_t)))
                    delay = max(prev_primary_delay, raw_delay)
                    prev_primary_delay = delay
                    if w_end is not None:
                        last_primary_word_end_rel = max(
                            last_primary_word_end_rel, max(0.0, w_end - word_base_t)
                        )
                else:
                    delay = int(round(order * classic_step_ms))
                    prev_primary_delay = delay

                primary_max_delay = max(primary_max_delay, delay)
                cursor = prim_cursors[idx] + prim_center_shift
                gx = cursor * cos_a - m.left_bearing
                gy = cursor * sin_a
                baseline = gy + (m.ascent - m.descent) * 0.5
                output.append(
                    _Glyph(
                        text=m.text,
                        size_px=m.size_px,
                        x=gx,
                        baseline=baseline,
                        ascent=m.ascent,
                        descent=m.descent,
                        center_offset=m.left_bearing + m.advance * 0.5,
                        width=m.advance,
                        is_sub=False,
                        delay_ms=delay,
                        primary_index=primary_counter,
                        word_start_ms=w_start,
                        word_end_ms=w_end,
                        font_family=fam_ov,
                    )
                )
                order += 1
                primary_counter += 1

            # Parallel diagonal translation track offset perpendicularly below primary line.
            classic_budget_ms: float | None = None
            if 0.0 < line_interval_ms < 7000.0:
                _, c_tail = _classic_span_profile(line_interval_ms, non_space_primary_count)
                classic_budget_ms = max(80.0, line_interval_ms - c_tail)

            if sub_measured:
                sub_non_space = max(1, sum(1 for m, _ in sub_measured if not m.text.isspace()))
                if enter_style != EntranceStyle.TOKEN:
                    if char_timings is not None and last_primary_word_end_rel > 0.0:
                        total_primary_span = max(float(primary_max_delay), last_primary_word_end_rel)
                        sub_step_ms = _clamp(total_primary_span / float(sub_non_space), 55.0, 260.0)
                    elif classic_step_ms <= 0.0:
                        sub_step_ms = 0.0
                    else:
                        if primary_max_delay > 0:
                            total_primary_span = float(primary_max_delay) + classic_step_ms
                        else:
                            total_primary_span = float(non_space_primary_count) * classic_step_ms
                        sub_step_ms = _clamp(total_primary_span / float(sub_non_space), 22.0, 560.0)

                    # Compress bilingual sub-line cadence against interval budget on fast lines.
                    if classic_budget_ms is not None and sub_non_space > 1 and sub_step_ms > 0.0:
                        avail_sub = max(0.0, classic_budget_ms - float(eff_attack_ms))
                        max_sub_step = avail_sub / float(sub_non_space - 1)
                        if sub_step_ms > max_sub_step:
                            sub_step_ms = max(0.0, max_sub_step)
                else:
                    sub_step_ms = 0.0

                lane_offset = prim_h * 0.65 + float(self._translation_gap_px) + sub_h * 0.35
                sub_center_shift = (max_diag_span - sub_span) * 0.5
                sub_order = 0
                for idx, (m, fam_ov) in enumerate(sub_measured):
                    if m.text.isspace():
                        continue
                    delay = 0 if enter_style == EntranceStyle.TOKEN else int(round(sub_order * sub_step_ms))
                    sub_order += 1
                    cursor = sub_cursors[idx] + sub_center_shift
                    gx = cursor * cos_a + perp_x * lane_offset - m.left_bearing
                    gy = cursor * sin_a + perp_y * lane_offset
                    baseline = gy + (m.ascent - m.descent) * 0.5
                    output.append(
                        _Glyph(
                            text=m.text,
                            size_px=m.size_px,
                            x=gx,
                            baseline=baseline,
                            ascent=m.ascent,
                            descent=m.descent,
                            center_offset=m.left_bearing + m.advance * 0.5,
                            width=m.advance,
                            is_sub=True,
                            delay_ms=delay,
                            primary_index=-1,
                            font_family=fam_ov,
                        )
                    )

            # Position glyphs around (target_cx, target_cy) in Display Area coordinates, then apply
            # unified multi-cycle staggered parallel diagonal return wrap (NEVER clamping individual
            # cycles onto the same top/bottom edge; unified fit-scale runs afterward on the whole block!).
            did_wrap = False
            if output:
                raw_min_x = min(g.x for g in output)
                raw_max_x = max(g.x + g.width for g in output)
                raw_min_y = min(g.baseline - g.ascent for g in output)
                raw_max_y = max(g.baseline + g.descent for g in output)
                raw_cx = (raw_min_x + raw_max_x) * 0.5
                raw_cy = (raw_min_y + raw_max_y) * 0.5
                move_x = target_cx - raw_cx
                move_y = target_cy - raw_cy
                if self._horizontal_wrap and area.width > 80.0 and area.height > 40.0:
                    inner_pad = min(pad * 0.5, 16.0)
                    vis_l = area.left + inner_pad
                    vis_r = max(vis_l + 40.0, area.right - inner_pad)
                    vis_w = max(80.0, vis_r - vis_l)
                    raw_span_w = raw_max_x - raw_min_x
                    # If the entire diagonal sentence fits inside vis_w, nudge it cleanly
                    # inside [vis_l, vis_r] so we never amputate 1-2 orphan characters;
                    # if it exceeds vis_w, anchor the reading start near vis_l before wrapping.
                    if raw_span_w <= vis_w:
                        if (raw_min_x + move_x) < vis_l:
                            move_x = vis_l - raw_min_x
                        elif (raw_max_x + move_x) > vis_r:
                            move_x = vis_r - raw_max_x
                    elif (raw_min_x + move_x) < vis_l:
                        move_x = (vis_l + 8.0) - raw_min_x
                    for g in output:
                        g.x += move_x
                        g.baseline += move_y

                    base_lane = max(prim_h * 1.18, prim_h + 10.0)
                    lane = (
                        max(base_lane, (prim_h + sub_h + float(self._translation_gap_px)) * 1.15)
                        if sub_measured
                        else base_lane
                    )
                    lane_dir = 1.0 if target_cy <= area.center_y else -1.0
                    guard = min(vis_w * 0.16, max(prim_h * 1.1, 48.0))
                    wrap_span = max(80.0, vis_w - guard)

                    if abs(angle_deg) <= 58.0:
                        # Exact true slope (no artificial clamp) + perpendicular-preserving
                        # vertical lane offset (lane / |cos(theta)|) guarantees exact `lane` px
                        # perpendicular clearance between every wrap lane at all angles <= 58 deg.
                        abs_cos = max(abs(cos_a), 0.15)
                        true_tan = sin_a / (cos_a if abs(cos_a) >= 0.15 else (0.15 if cos_a >= 0.0 else -0.15))
                        vert_lane = lane / abs_cos
                        for g in output:
                            gr = g.x + g.width
                            if gr > vis_r:
                                cycle = 1 + int(math.floor((gr - vis_r) / wrap_span))
                                g.x -= cycle * wrap_span
                                g.baseline += (-cycle * wrap_span * true_tan) + (cycle * vert_lane * lane_dir)
                                did_wrap = True
                    else:
                        # Steep angles (> 58 deg): wrap cleanly along the true ray direction and
                        # offset along the exact perpendicular unit normal (-sin_a, cos_a).
                        vis_h = max(60.0, area.height - inner_pad * 2.0)
                        ray_span = max(80.0, min(vis_h / max(abs(sin_a), 0.5), vis_w / max(abs(cos_a), 0.25)) - guard * 0.5)
                        origin_x0 = output[0].x
                        origin_y0 = output[0].baseline
                        for g in output:
                            along = (g.x - origin_x0) * cos_a + (g.baseline - origin_y0) * sin_a
                            if along > ray_span:
                                cycle = int(math.floor(along / ray_span))
                                g.x += (-cycle * ray_span * cos_a) + (cycle * lane * lane_dir * perp_x)
                                g.baseline += (-cycle * ray_span * sin_a) + (cycle * lane * lane_dir * perp_y)
                                did_wrap = True
                else:
                    for g in output:
                        g.x += move_x
                        g.baseline += move_y

                min_x = min(g.x for g in output)
                max_x = max(g.x + g.width for g in output)
                min_y = min(g.baseline - g.ascent for g in output)
                max_y = max(g.baseline + g.descent for g in output)
                block_cx = (min_x + max_x) * 0.5
                block_cy = (min_y + max_y) * 0.5
                shift_x = -min_x + pad
                shift_y = -min_y + pad
                for g in output:
                    g.x += shift_x
                    g.baseline += shift_y
                w = max(1.0, (max_x - min_x) + pad * 2.0)
                h = max(1.0, (max_y - min_y) + pad * 2.0)
            else:
                block_cx, block_cy = target_cx, target_cy
                w = max(1.0, pad * 2.0)
                h = max(1.0, pad * 2.0)

            total_glyphs = len(output)
            shuffle_orders = LyricMotionEngine.shuffle_ranks(total_glyphs, line_seed)
            if total_glyphs > 0:
                centers = [g.x + g.center_offset for g in output]
                min_c = min(centers)
                max_c = max(centers)
                c_span = max(1.0, max_c - min_c)
                for idx, g in enumerate(output):
                    g.index = idx
                    g.geom_x = 0.5 if total_glyphs <= 1 else _clamp((centers[idx] - min_c) / c_span, 0.0, 1.0)
                    g.shuffle_order = shuffle_orders[idx]
                    g.glyph_seed = ((line_seed * 31) + idx) & 0xFFFFFFFF

            if enhanced_3d:
                raw_transform, rot_x, rot_y = self._compute_classic_bus_3d_perspective(
                    w, h, block_cx, block_cy, float(self.width()), float(self.height()), line_seed, line_index,
                )
                if self._retro_mode or self._edge_guard or did_wrap:
                    base_fit = min(1.0, area.width / max(1.0, w), area.height / max(1.0, h))
                    for _ in range(8):
                        projected = raw_transform.mapRect(QRectF(0.0, 0.0, w, h))
                        proj_fit = min(1.0, area.width / max(1.0, projected.width()),
                                       area.height / max(1.0, projected.height()))
                        if proj_fit >= base_fit * 0.88 or max(abs(rot_x), abs(rot_y)) <= 3.0:
                            break
                        raw_transform, rot_x, rot_y = self._classic_bus_3d_transform(
                            w, h, rot_x * 0.80, rot_y * 0.80,
                        )
            elif not self._retro_mode and self._perspective_enabled and (self._persp_x_strength > 0 or self._persp_y_strength > 0):
                raw_transform = self._compute_screen_perspective(
                    w,
                    h,
                    block_cx,
                    block_cy,
                    float(max(1, self.width())),
                    float(max(1, self.height())),
                    self._persp_x_strength,
                    self._persp_y_strength,
                    self._persp_compensation,
                )
            else:
                raw_transform = QTransform()

            if self._retro_mode or self._edge_guard or did_wrap:
                final_transform, box_w, box_h = self._project_and_fit_transform(raw_transform, w, h, area)
                final_left = _clamp(block_cx - box_w * 0.5, area.left, max(area.left, area.right - box_w))
                final_top = _clamp(block_cy - box_h * 0.5, area.top, max(area.top, area.bottom - box_h))
            else:
                corners = (
                    raw_transform.map(QPointF(0.0, 0.0)),
                    raw_transform.map(QPointF(w, 0.0)),
                    raw_transform.map(QPointF(w, h)),
                    raw_transform.map(QPointF(0.0, h)),
                )
                xs = [float(c.x()) for c in corners]
                ys = [float(c.y()) for c in corners]
                if all(math.isfinite(v) for v in xs + ys):
                    proj_left, proj_top = min(xs), min(ys)
                    box_w = max(1.0, max(xs) - proj_left)
                    box_h = max(1.0, max(ys) - proj_top)
                else:
                    raw_transform = QTransform()
                    proj_left, proj_top, box_w, box_h = 0.0, 0.0, w, h
                post = QTransform.fromTranslate(-proj_left, -proj_top)
                final_transform = raw_transform * post
                final_left = block_cx - box_w * 0.5
                final_top = block_cy - box_h * 0.5

            box = QRectF(final_left, final_top, box_w, box_h)

            if classic_budget_ms is not None and output:
                eff_attack_ms = self._enforce_reveal_budget(
                    output,
                    eff_attack_ms,
                    float(line_interval_ms) if has_word_timings else classic_budget_ms,
                    preserve_word_primary=has_word_timings,
                    sub_budget_ms=classic_budget_ms if has_word_timings else None,
                )

            if self._retro_mode:
                for glyph in output:
                    glyph.delay_ms = 0
                entry_ms = 0
            else:
                entry_ms = max((g.delay_ms for g in output), default=0) + eff_attack_ms
            return _LyricBlock(
                box=box,
                transform=final_transform,
                glyphs=output,
                primary_count=primary_counter,
                width=w,
                height=h,
                seed=line_seed,
                enter_style=enter_style,
                exit_style=exit_style,
                attack_ms=eff_attack_ms,
                exit_ms=exit_ms,
                entry_ms=entry_ms,
                primary_text=primary_text,
                secondary_text=secondary_text,
                has_word_timings=has_word_timings,
                angle_deg=angle_deg,
                exit_flavor=eff_exit_flavor,
                word_base_ms=(float(word_base_t) if word_base_t is not None else -1.0),
                enhanced_3d=enhanced_3d,
                rot_x_deg=rot_x,
                rot_y_deg=rot_y,
            )

        raise ValueError(f"Unsupported art style: {self._art_style}")

    @staticmethod
    def _enforce_reveal_budget(
        glyphs: list[_Glyph],
        attack_ms: int,
        budget_ms: float,
        *,
        preserve_word_primary: bool = False,
        sub_budget_ms: float | None = None,
    ) -> int:
        """Guarantee ``max(g.delay_ms) + eff_attack <= budget_ms`` for tight fast-line budgets."""
        if not glyphs or budget_ms <= 0.0:
            return attack_ms
        eff_attack = int(attack_ms)
        if preserve_word_primary:
            prim_glyphs = [g for g in glyphs if not g.is_sub]
            sub_glyphs = [g for g in glyphs if g.is_sub]
            if prim_glyphs:
                max_prim_d = max(g.delay_ms for g in prim_glyphs)
                if max_prim_d + eff_attack > budget_ms:
                    rem = int(math.floor(budget_ms - float(max_prim_d)))
                    if rem >= 8:
                        eff_attack = max(8, min(eff_attack, rem))
                    else:
                        eff_attack = min(eff_attack, 8) if eff_attack > 8 else max(1, eff_attack)
                        avail_prim = max(0.0, budget_ms - float(eff_attack))
                        if avail_prim <= 0.0 or max_prim_d <= 0:
                            for g in prim_glyphs:
                                g.delay_ms = 0
                        else:
                            scale = avail_prim / float(max_prim_d)
                            cap_d = int(math.floor(avail_prim))
                            for g in prim_glyphs:
                                g.delay_ms = min(cap_d, int(math.floor(g.delay_ms * scale)))
            if sub_glyphs:
                sb = budget_ms if sub_budget_ms is None else min(budget_ms, float(sub_budget_ms))
                max_sub_d = max(g.delay_ms for g in sub_glyphs)
                if max_sub_d + eff_attack > sb:
                    avail_sub = max(0.0, sb - float(eff_attack))
                    if avail_sub <= 0.0 or max_sub_d <= 0:
                        for g in sub_glyphs:
                            g.delay_ms = 0
                    else:
                        scale = avail_sub / float(max_sub_d)
                        cap_d = int(math.floor(avail_sub))
                        for g in sub_glyphs:
                            g.delay_ms = min(cap_d, int(math.floor(g.delay_ms * scale)))
            return eff_attack

        max_d = max(g.delay_ms for g in glyphs)
        if max_d + eff_attack <= budget_ms:
            return eff_attack
        eff_attack = max(16, min(eff_attack, max(16, int(budget_ms * 0.35)), max(16, int(budget_ms))))
        avail_delay = max(0.0, budget_ms - float(eff_attack))
        if max_d > avail_delay:
            if avail_delay <= 0.0 or max_d <= 0:
                for g in glyphs:
                    g.delay_ms = 0
            else:
                scale = avail_delay / float(max_d)
                cap_d = int(math.floor(avail_delay))
                for g in glyphs:
                    g.delay_ms = min(cap_d, int(math.floor(g.delay_ms * scale)))
        return eff_attack

    def _apply_word_timings_to_block(
        self,
        block: _LyricBlock,
        words: tuple[LyricWord, ...],
        *,
        line_start_ms: float = -1.0,
        line_interval_ms: float = 0.0,
    ) -> None:
        if self._retro_mode:
            return
        char_timings = _map_word_timings(block.primary_text, words)
        if char_timings is None:
            for g in block.glyphs:
                g.word_start_ms = None
                g.word_end_ms = None
            block.has_word_timings = False
            block.word_base_ms = -1.0
            base_attack = LyricMotionEngine.attack_duration_ms(block.enter_style)
            prim_glyphs = [g for g in block.glyphs if not g.is_sub]
            sub_glyphs = [g for g in block.glyphs if g.is_sub]
            if block.enter_style == EntranceStyle.TOKEN:
                for g in block.glyphs:
                    g.delay_ms = 0
                block.attack_ms = base_attack
                block.entry_ms = base_attack
            elif self._is_classic_bus_family():
                n_prim = max(1, len(prim_glyphs))
                eff_attack = int(base_attack)
                if self._stagger_ms <= 0:
                    step_ms = 0.0
                else:
                    stagger_factor = _clamp(float(self._stagger_ms) / 48.0, 0.4, 2.2)
                    step_ms = _classic_char_step_ms(line_interval_ms, n_prim) * stagger_factor
                for idx, g in enumerate(prim_glyphs):
                    g.delay_ms = int(round(idx * step_ms))
                if sub_glyphs:
                    prim_max = max((g.delay_ms for g in prim_glyphs), default=0)
                    sub_step = _clamp(max(float(prim_max), 200.0) / float(len(sub_glyphs)), 55.0, 260.0)
                    for idx, sg in enumerate(sub_glyphs):
                        sg.delay_ms = int(round(idx * sub_step))
                if 0.0 < line_interval_ms < 7000.0 and block.glyphs:
                    _, tail = _classic_span_profile(line_interval_ms, n_prim)
                    budget = max(80.0, line_interval_ms - tail)
                    eff_attack = self._enforce_reveal_budget(
                        block.glyphs, eff_attack, budget, preserve_word_primary=False
                    )
                block.attack_ms = eff_attack
                block.entry_ms = max((g.delay_ms for g in block.glyphs), default=0) + eff_attack
            else:
                for idx, g in enumerate(block.glyphs):
                    g.delay_ms = LyricMotionEngine.glyph_delay_ms(block.enter_style, idx, self._stagger_ms)
                eff_attack = int(base_attack)
                if 0.0 < line_interval_ms < 7000.0 and block.glyphs:
                    _, tail = _classic_span_profile(line_interval_ms, max(1, len(prim_glyphs)))
                    budget = max(80.0, line_interval_ms - tail)
                    eff_attack = self._enforce_reveal_budget(
                        block.glyphs, eff_attack, budget, preserve_word_primary=False
                    )
                block.attack_ms = eff_attack
                block.entry_ms = max((g.delay_ms for g in block.glyphs), default=0) + eff_attack
            return
        clusters = split_graphemes(block.primary_text)
        non_space_spans = [(cs, ce) for txt, cs, ce in clusters
                           if not txt.isspace() and not _invisible_cluster(txt)]
        for g in block.glyphs:
            if g.is_sub or g.primary_index < 0 or g.primary_index >= len(non_space_spans):
                continue
            cs, ce = non_space_spans[g.primary_index]
            if cs < len(char_timings):
                end_ci = min(len(char_timings) - 1, max(cs, ce - 1))
                g.word_start_ms = char_timings[cs][0]
                g.word_end_ms = char_timings[end_ci][1]
        block.has_word_timings = True

        if self._is_classic_bus_family() and block.enter_style != EntranceStyle.TOKEN:
            prim_glyphs = [g for g in block.glyphs if not g.is_sub]
            first_w_start = next((g.word_start_ms for g in prim_glyphs if g.word_start_ms is not None), None)
            if first_w_start is not None:
                base_t = line_start_ms if line_start_ms >= 0.0 else first_w_start
                if (first_w_start - base_t) > 350.0:
                    base_t = first_w_start
                block.word_base_ms = float(base_t)
                onsets: list[float] = []
                last_w_end = first_w_start
                prev_delay = 0
                last_end_rel = 0.0
                for g in prim_glyphs:
                    if g.word_start_ms is not None:
                        onsets.append(g.word_start_ms)
                        raw_d = int(round(max(0.0, g.word_start_ms - base_t)))
                        g.delay_ms = max(prev_delay, raw_d)
                        prev_delay = g.delay_ms
                    if g.word_end_ms is not None:
                        last_w_end = max(last_w_end, g.word_end_ms)
                        last_end_rel = max(last_end_rel, max(0.0, g.word_end_ms - base_t))
                pos_gaps = sorted(
                    onsets[i] - onsets[i - 1]
                    for i in range(1, len(onsets))
                    if (onsets[i] - onsets[i - 1]) > 1.0
                )
                total_w_span = max(0.0, last_w_end - first_w_start)
                base_attack = LyricMotionEngine.attack_duration_ms(block.enter_style)
                if pos_gaps:
                    median_gap = pos_gaps[len(pos_gaps) // 2]
                    if median_gap < 140.0 or (0.0 < total_w_span < 1200.0):
                        block.attack_ms = max(24, min(base_attack, int(round(median_gap * 1.35))))
                elif 0.0 < total_w_span < 1200.0:
                    block.attack_ms = max(24, min(base_attack, int(round(total_w_span * 0.35))))
                sub_glyphs = [g for g in block.glyphs if g.is_sub]
                if sub_glyphs:
                    span = max(float(prev_delay), last_end_rel, 200.0)
                    sub_step = _clamp(span / float(len(sub_glyphs)), 55.0, 260.0)
                    if 0.0 < line_interval_ms < 7000.0 and len(sub_glyphs) > 1:
                        _, sub_tail = _classic_span_profile(line_interval_ms, max(1, len(prim_glyphs)))
                        sub_budget = max(80.0, line_interval_ms - sub_tail)
                        avail_sub = max(0.0, sub_budget - float(block.attack_ms))
                        sub_step = min(sub_step, avail_sub / float(len(sub_glyphs) - 1))
                    for idx, sg in enumerate(sub_glyphs):
                        sg.delay_ms = int(round(idx * max(0.0, sub_step)))
                if 0.0 < line_interval_ms < 7000.0 and block.glyphs:
                    _, sub_tail = _classic_span_profile(line_interval_ms, max(1, len(prim_glyphs)))
                    sub_b = max(80.0, line_interval_ms - sub_tail)
                    block.attack_ms = self._enforce_reveal_budget(
                        block.glyphs,
                        block.attack_ms,
                        float(line_interval_ms),
                        preserve_word_primary=True,
                        sub_budget_ms=sub_b,
                    )
                max_delay = max((g.delay_ms for g in block.glyphs), default=0)
                block.entry_ms = max_delay + block.attack_ms

    def _relayout_existing_entries(self, *, include_retiring: bool = False) -> None:
        area = self._current_display_bounds(self._display_area)
        if area.is_empty:
            return
        rebuilt: list[_LineEntry] = []
        for entry in self._entries:
            if not include_retiring and entry.fade_at_ms is not None:
                rebuilt.append(entry)
                continue
            ov_idx = entry.override_line_index if entry.override_line_index >= 0 else max(0, entry.line_index)
            st = entry.frozen_style
            if st is not None:
                saved = (
                    self._font_family,
                    self._font_bold,
                    self._font_italic,
                    self._font_weight,
                    self._glow_enabled,
                    self._glow_size,
                    self._stroke_enabled,
                    self._stroke_width,
                )
                self._font_family = st.font_family
                self._font_bold = st.font_bold
                self._font_italic = st.font_italic
                self._font_weight = st.font_weight
                self._glow_enabled = st.glow_enabled
                self._glow_size = st.glow_size
                self._stroke_enabled = st.stroke_enabled
                self._stroke_width = st.stroke_width
                try:
                    new_block = self._layout_line(
                        line_index=max(0, entry.line_index),
                        primary_text=entry.block.primary_text,
                        secondary_text=entry.block.secondary_text,
                        words=entry.words,
                        area=area,
                        existing_entries=rebuilt,
                        line_start_ms=entry.line_start_ms,
                        line_interval_ms=entry.line_interval_ms,
                        override_line_index=ov_idx,
                    )
                finally:
                    (
                        self._font_family,
                        self._font_bold,
                        self._font_italic,
                        self._font_weight,
                        self._glow_enabled,
                        self._glow_size,
                        self._stroke_enabled,
                        self._stroke_width,
                    ) = saved
            else:
                new_block = self._layout_line(
                    line_index=max(0, entry.line_index),
                    primary_text=entry.block.primary_text,
                    secondary_text=entry.block.secondary_text,
                    words=entry.words,
                    area=area,
                    existing_entries=rebuilt,
                    line_start_ms=entry.line_start_ms,
                    line_interval_ms=entry.line_interval_ms,
                    override_line_index=ov_idx,
                )
            entry.block = new_block
            rebuilt.append(entry)
        self._entries = rebuilt

    def _rebuild_active_from_frame(self, frame: ActiveLyricFrame, preserve_born_ms: float | None) -> None:
        area = self._current_display_bounds(self._display_area)
        if area.is_empty:
            return
        primary_text, secondary_text = self._resolve_single_pass_texts(frame, self._bilingual_mode)
        if not primary_text:
            return
        now_ms = self._now_ms() if preserve_born_ms is None else preserve_born_ms
        use_words = frame.words if self._bilingual_mode != "translation" else ()
        line_start_ms, line_interval_ms = self._extract_line_timing(frame)
        ov_line_idx = self._resolve_override_line_index(frame)
        block = self._layout_line(
            line_index=max(0, int(frame.line_index)),
            primary_text=primary_text,
            secondary_text=secondary_text,
            words=use_words,
            area=area,
            existing_entries=[],
            line_start_ms=line_start_ms,
            line_interval_ms=line_interval_ms,
            override_line_index=ov_line_idx,
        )
        pos_ms = float(_resolve_lyric_position_ms(frame))
        track_key = frame.track.identity_key if frame.track else ""
        cur_sig = (track_key, int(frame.line_index), primary_text, secondary_text)
        resumed_same = self._rendered_line_sig is not None and cur_sig == self._rendered_line_sig
        if not self._is_playing:
            init_reveal = self._initial_paused_reveal_ms(block, line_start_ms, pos_ms)
        elif resumed_same and line_start_ms >= 0.0 and pos_ms > line_start_ms:
            anchor_ms = (
                block.word_base_ms
                if (block.has_word_timings and block.word_base_ms >= 0.0)
                else line_start_ms
            )
            init_reveal = max(0.0, pos_ms - anchor_ms)
        else:
            init_reveal = 0.0
        entry = _LineEntry(
            entry_id=self._next_entry_id,
            line_index=int(frame.line_index),
            born_ms=now_ms,
            block=block,
            fade_at_ms=None,
            frozen_position_ms=pos_ms,
            frozen_word_progress=_clamp(float(frame.word_progress), 0.0, 1.0),
            words=use_words,
            last_shake_ms=now_ms,
            line_start_ms=line_start_ms,
            line_interval_ms=line_interval_ms,
            max_reveal_ms=init_reveal,
            override_line_index=ov_line_idx,
            seek_reveal_offset_ms=init_reveal,
            paused_since_ms=(None if self._is_playing else now_ms),
            depth_level=self._assign_birth_depth(block.seed),
        )
        self._next_entry_id += 1
        self._entries = [entry]
        self._enqueue_prewarm_for_block(block)
        self._rendered_line_sig = cur_sig
        self._rendered_is_last_line = frame.next_line is None
        self._last_rendered_line_end_ms = (
            float(frame.current_line.end_ms)
            if (frame.current_line is not None and frame.current_line.end_ms > 0)
            else 0.0
        )
        self._last_rendered_track_duration_ms = (
            float(frame.track.duration_ms)
            if (frame.track is not None and frame.track.duration_ms > 0)
            else 0.0
        )
        self._faded_end_line_sig = None
        self._faded_end_finished = False
        self._faded_line_pos_ms = None
        self._current_line_index = int(frame.line_index)

    # ------------------------------------------------------------------
    # Rendering Pipeline
    # ------------------------------------------------------------------

    def _draw_soft_glyph(
        self,
        painter: QPainter,
        glyph: _Glyph,
        color: QColor,
        opacity: int,
        dx: float,
        dy: float,
        scale_x: float,
        scale_y: float,
        rot_deg: float,
        sprite: _GlyphSprite | None = None,
        style: _EntryRenderStyle | None = None,
    ) -> None:
        if opacity <= 0:
            return
        pivot_x = glyph.x + glyph.center_offset
        pivot_y = glyph.baseline - glyph.size_px * 0.18
        transformed = (
            abs(dx) > 0.05
            or abs(dy) > 0.05
            or abs(scale_x - 1.0) > 0.001
            or abs(scale_y - 1.0) > 0.001
            or abs(rot_deg) > 0.01
        )
        if transformed:
            painter.save()
            if dx != 0.0 or dy != 0.0:
                painter.translate(dx, dy)
            if abs(rot_deg) > 0.01:
                painter.translate(pivot_x, pivot_y)
                painter.rotate(rot_deg)
                painter.translate(-pivot_x, -pivot_y)
            if abs(scale_x - 1.0) > 0.001 or abs(scale_y - 1.0) > 0.001:
                painter.translate(pivot_x, pivot_y)
                painter.scale(scale_x, scale_y)
                painter.translate(-pivot_x, -pivot_y)

        if sprite is not None:
            prev_op = painter.opacity()
            prev_smooth = painter.testRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.setOpacity(prev_op * (opacity / 255.0))
            if prev_smooth:
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
            try:
                painter.drawPixmap(
                    QPointF(glyph.x + sprite.offset_x, glyph.baseline + sprite.offset_y),
                    sprite.pixmap,
                )
            finally:
                if prev_smooth:
                    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
                painter.setOpacity(prev_op)
        else:
            painter.setFont(
                self._make_font(glyph.size_px, is_sub=glyph.is_sub, family_override=glyph.font_family, style=style)
            )
            painter.setPen(_with_alpha(color, opacity))
            painter.drawText(QPointF(glyph.x, glyph.baseline), glyph.text)

        if transformed:
            painter.restore()

    def _glyph_karaoke_fill(
        self,
        block: _LyricBlock,
        glyph: _Glyph,
        playback_pos_ms: float,
        word_progress: float,
    ) -> float:
        if not self._karaoke_sweep or glyph.is_sub:
            return 0.0
        if block.has_word_timings and glyph.word_start_ms is not None and glyph.word_end_ms is not None:
            if playback_pos_ms <= glyph.word_start_ms:
                return 0.0
            if playback_pos_ms >= glyph.word_end_ms:
                return 1.0
            return _clamp(
                (playback_pos_ms - glyph.word_start_ms) / max(1.0, glyph.word_end_ms - glyph.word_start_ms),
                0.0,
                1.0,
            )
        if block.primary_count <= 0 or glyph.primary_index < 0:
            return 0.0
        cursor = _clamp(word_progress, 0.0, 1.0) * float(block.primary_count)
        return _clamp(cursor - float(glyph.primary_index), 0.0, 1.0)

    @staticmethod
    def _compute_safe_emphasis_transform(
        box: QRectF,
        area: PixelBounds,
        desired_scale: float,
        shake_x: float,
        shake_y: float,
    ) -> tuple[float, float, float]:
        """Dynamically cap emphasis surge scale & shake so lyrics never expand past Display Area edges."""
        if area.is_empty or desired_scale <= 1.0:
            return 1.0, 0.0, 0.0
        box_w = max(1.0, float(box.width()))
        box_h = max(1.0, float(box.height()))
        margin_x = max(0.0, min(float(box.left()) - area.left, area.right - float(box.right())))
        margin_y = max(0.0, min(float(box.top()) - area.top, area.bottom - float(box.bottom())))
        safe_sx = _clamp(shake_x, -margin_x, margin_x)
        safe_sy = _clamp(shake_y, -margin_y, margin_y)
        rem_x = max(0.0, margin_x - abs(safe_sx))
        rem_y = max(0.0, margin_y - abs(safe_sy))
        max_scale_x = 1.0 + (2.0 * rem_x) / box_w
        max_scale_y = 1.0 + (2.0 * rem_y) / box_h
        safe_scale = max(1.0, min(float(desired_scale), max_scale_x, max_scale_y))
        return safe_scale, safe_sx, safe_sy

    def _draw_retro_block(self, painter: QPainter, entry: _LineEntry) -> None:
        """Draw the complete sentence at once with a one-pixel contrast shadow."""
        block, style = entry.block, entry.frozen_style
        primary = _parse_color(style.text_color if style else self._text_color, self._palette.lyric_primary)
        secondary = _parse_color(style.secondary_color if style else self._palette.lyric_secondary, "#E8DCEB")
        opacity = style.lyric_opacity if style else self._lyric_opacity
        shadow = QColor(0, 0, 0, 195)
        painter.save()
        try:
            painter.translate(block.box.left(), block.box.top())
            painter.setTransform(block.transform, True)
            painter.setOpacity(_clamp(opacity / 100.0, 0.1, 1.0))
            for glyph in block.glyphs:
                if not glyph.text.strip():
                    continue
                painter.setFont(self._make_font(
                    glyph.size_px, is_sub=glyph.is_sub, family_override=glyph.font_family, style=style,
                ))
                painter.setPen(shadow)
                painter.drawText(QPointF(glyph.x + 1.0, glyph.baseline + 1.0), glyph.text)
                painter.setPen(secondary if glyph.is_sub else primary)
                painter.drawText(QPointF(glyph.x, glyph.baseline), glyph.text)
        finally:
            painter.restore()

    def _draw_block(
        self,
        painter: QPainter,
        entry: _LineEntry,
        reveal_ms: float,
        exit_progress: float,
        is_active: bool,
        depth_level: int,
        playback_pos_ms: float,
        word_progress: float,
        now_ms: float,
    ) -> None:
        if self._retro_mode:
            self._draw_retro_block(painter, entry)
            return
        block = entry.block
        motion_density = _clamp(self._base_font_size / 34.0, 0.85, 2.2)
        per_glyph_exit = exit_progress > 0.0 and LyricMotionEngine.is_per_glyph_exit(block.exit_style)

        block_pose: BlockExitPose | None = None
        if exit_progress > 0.0 and not per_glyph_exit:
            if block.exit_style == ExitStyle.INSTANT:
                return
            block_pose = LyricMotionEngine.sample_block_exit(
                block.exit_style,
                exit_progress,
                block.exit_flavor,
                block.seed,
                motion_density,
            )
            if entry.resume_exit is not None:
                entry.last_exit_alpha = block_pose.alpha
            if block_pose.alpha <= 0.002:
                return

        st = entry.frozen_style
        if st is not None:
            primary_color = _parse_color(st.text_color, "#FFF3EC")
            secondary_color = _parse_color(st.secondary_color, "#E8DCEB")
            highlight_color = _parse_color(st.highlight_color, "#F4A8D4")
            glow_color = _parse_color(st.glow_color, "#E6A9CC")
            stroke_color = _parse_color(st.stroke_color, "#261A30")
            shadow_color = _parse_color(st.shadow_color, "#000000")
            eff_opacity_pct = st.lyric_opacity
            eff_glow_enabled = st.glow_enabled
            eff_glow_size = st.glow_size
            base_glow_alpha = st.glow_alpha
            eff_stroke_enabled = st.stroke_enabled
            eff_stroke_width = st.stroke_width
            eff_shadow_enabled = st.shadow_enabled
        else:
            primary_color = (
                _parse_color(self._text_color, self._palette.lyric_primary)
                if self._text_color
                else _parse_color(self._palette.lyric_primary, "#FFF3EC")
            )
            secondary_color = _parse_color(self._palette.lyric_secondary, "#E8DCEB")
            highlight_color = _parse_color(self._palette.lyric_highlight, "#F4A8D4")
            glow_color = (
                _parse_color(self._glow_color, self._palette.lyric_glow)
                if self._glow_color
                else _parse_color(self._palette.lyric_glow, "#E6A9CC")
            )
            stroke_color = _parse_color(self._stroke_color, "#261A30")
            shadow_color = _parse_color(self._shadow_color, "#000000")
            eff_opacity_pct = self._lyric_opacity
            eff_glow_enabled = self._glow_enabled
            eff_glow_size = self._glow_size
            base_glow_alpha = self._glow_alpha
            eff_stroke_enabled = self._stroke_enabled
            eff_stroke_width = self._stroke_width
            eff_shadow_enabled = self._shadow_enabled

        master_opacity = _clamp(float(eff_opacity_pct) / 100.0, 0.10, 1.0)
        master_opacity *= self._surface_fade
        if per_glyph_exit and entry.resume_exit is not None:
            entry.last_exit_alpha = 1.0 - LyricMotionEngine.smoothstep(exit_progress)
        depth_scale, depth_alpha = 1.0, master_opacity
        depth_ratio = 0.0
        if self._depth_enabled and depth_level > 0:
            depth_ratio = min(1.0, depth_level / max(1, self._depth_layers - 1))
            strength = _clamp(self._depth_strength_pct / 100.0, 0.0, 1.0)
            if strength > 0.0:
                if block.enhanced_3d:
                    fine = strength ** 1.25
                    depth_scale = max(0.56, 1.0 - depth_ratio * (0.04 + 0.38 * fine))
                    depth_alpha *= max(0.62, 1.0 - depth_ratio * (0.36 * fine))
                else:
                    depth_scale = self._depth_scale(depth_level, self._depth_layers, self._depth_strength_pct)
                    depth_alpha *= self._depth_alpha(depth_level, self._depth_layers, self._depth_strength_pct)

        painter.save()
        try:
            # Optional climax / audio emphasis surge applied in screen space around block.box.center()
            # BEFORE local block.transform so the screen-space headroom computed by
            # _compute_safe_emphasis_transform is exact even under steep tilt or 3D perspective.
            if is_active and (self._climax_boost_enabled or self._audio_emphasis_enabled) and self._smooth_climax > 0.015:
                e = self._smooth_climax
                t_sec = now_ms * 0.001
                shake_x = math.sin(t_sec * 37.0 + block.seed * 0.01) * 2.6 * e
                shake_y = math.cos(t_sec * 43.0 + block.seed * 0.02) * 2.1 * e
                if self._audio_emphasis_enabled:
                    max_boost = _clamp((float(self._audio_emphasis_scale_pct) - 100.0) / 100.0, 0.0, 1.0)
                else:
                    max_boost = 0.065
                desired_scale = 1.0 + max_boost * e
                area = self._current_display_bounds(self._display_area)
                c_scale, safe_sx, safe_sy = self._compute_safe_emphasis_transform(
                    block.box, area, desired_scale, shake_x, shake_y
                )
                if abs(safe_sx) > 0.01 or abs(safe_sy) > 0.01:
                    painter.translate(safe_sx, safe_sy)
                if abs(c_scale - 1.0) > 0.001:
                    bcx = float(block.box.center().x())
                    bcy = float(block.box.center().y())
                    painter.translate(bcx, bcy)
                    painter.scale(c_scale, c_scale)
                    painter.translate(-bcx, -bcy)

            painter.translate(float(block.box.left()), float(block.box.top()))
            painter.setTransform(block.transform, True)

            cx = block.width * 0.5
            cy = block.height * 0.5

            # Upward exit drift driven by legacy rise_speed (0..5).
            if exit_progress > 0.0 and self._rise_speed > 0:
                painter.translate(0.0, -float(self._rise_speed) * 28.0 * exit_progress)

            # Multi-layer 3D depth recession around block center for older history/retiring lines.
            if abs(depth_scale - 1.0) > 0.001:
                painter.translate(cx, cy)
                painter.scale(depth_scale, depth_scale)
                painter.translate(-cx, -cy)

            if block_pose is not None:
                if block_pose.dx != 0.0 or block_pose.dy != 0.0:
                    painter.translate(block_pose.dx, block_pose.dy)
                if abs(block_pose.rot_deg) > 0.01:
                    painter.translate(cx, cy)
                    painter.rotate(block_pose.rot_deg)
                    painter.translate(-cx, -cy)
                if abs(block_pose.scale - 1.0) > 0.001:
                    painter.translate(cx, cy)
                    painter.scale(block_pose.scale, block_pose.scale)
                    painter.translate(-cx, -cy)

            blur_active = (
                block_pose is not None
                and block.exit_style == ExitStyle.BLUR_DECAY
                and block_pose.scatter_radius_px > 0.5
            )
            blur_mix = (
                LyricMotionEngine.smoothstep(_clamp(exit_progress / 0.45, 0.0, 1.0))
                if blur_active
                else 0.0
            )
            core_alpha_factor = (1.0 - 0.55 * blur_mix) if blur_active else 1.0
            glow_boost = (
                1.0
                + (
                    0.35 * self._smooth_climax
                    if (is_active and (self._climax_boost_enabled or self._audio_emphasis_enabled))
                    else 0.0
                )
            )
            eff_glow_alpha = (
                base_glow_alpha
                if glow_boost <= 1.02
                else min(255, int(round(base_glow_alpha * glow_boost / 8.0) * 8))
            )

            # Memoize base glyph sprite ONCE per glyph across blur_decay scatter, per_char ghost & core blit!
            _base_sprite_memo: dict[int, tuple[QFont, _GlyphSprite | None]] = {}

            def _resolve_base_glyph(g_index: int, g_obj: _Glyph) -> tuple[QFont, _GlyphSprite | None]:
                cached_pair = _base_sprite_memo.get(g_index)
                if cached_pair is not None:
                    return cached_pair
                fnt = self._make_font(g_obj.size_px, is_sub=g_obj.is_sub, family_override=g_obj.font_family, style=st)
                g_col = secondary_color if g_obj.is_sub else primary_color
                g_glow_sz = max(0, int(round(eff_glow_size * (0.75 if g_obj.is_sub else 1.0))))
                g_stroke_w = eff_stroke_width * (0.75 if g_obj.is_sub else 1.0)
                spr = _get_glyph_sprite(
                    g_obj.text,
                    fnt,
                    text_color=g_col, dpr_override=1.0 if self._low_perf_opt else None,
                    glow_enabled=eff_glow_enabled,
                    glow_size=g_glow_sz,
                    glow_alpha=eff_glow_alpha,
                    glow_color=glow_color,
                    stroke_enabled=eff_stroke_enabled,
                    stroke_width=g_stroke_w,
                    stroke_color=stroke_color,
                    shadow_enabled=eff_shadow_enabled,
                    shadow_color=shadow_color,
                )
                pair = (fnt, spr)
                _base_sprite_memo[g_index] = pair
                return pair

            # BLUR_DECAY optical scatter passes (cached 2x QPixmap sprite blits; precompute per-glyph once
            # and skip SmoothPixmapTransform on the 22%-alpha defocused halo copies to keep 120Hz smooth!).
            if blur_active and block_pose is not None:
                d = block_pose.scatter_radius_px * 0.72
                scatter_items: list[tuple[_Glyph, QColor, int, float, float, float, _GlyphSprite | None]] = []
                for g_idx, glyph in enumerate(block.glyphs):
                    elapsed = reveal_ms - glyph.delay_ms
                    if elapsed <= 0.0:
                        continue
                    ep = LyricMotionEngine.sample_entrance(
                        block.enter_style,
                        elapsed,
                        block.attack_ms,
                        motion_density,
                        glyph.is_sub,
                        False,
                    )
                    base_max_a = 218.0 if glyph.is_sub else 255.0
                    scatter_a = int(
                        round(ep.alpha * block_pose.alpha * depth_alpha * 0.22 * blur_mix * base_max_a)
                    )
                    if scatter_a <= 0:
                        continue
                    g_col = secondary_color if glyph.is_sub else primary_color
                    _, b_spr = _resolve_base_glyph(g_idx, glyph)
                    scatter_items.append((glyph, g_col, scatter_a, ep.dx, ep.dy, ep.scale, b_spr))
                if scatter_items:
                    prev_smooth = painter.testRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                    if prev_smooth:
                        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
                    try:
                        for ox, oy in ((-d, -d), (d, -d), (-d, d), (d, d)):
                            painter.save()
                            painter.translate(ox, oy)
                            for glyph, g_col, scatter_a, edx, edy, escale, b_spr in scatter_items:
                                self._draw_soft_glyph(
                                    painter,
                                    glyph,
                                    g_col,
                                    scatter_a,
                                    edx,
                                    edy,
                                    escale,
                                    escale,
                                    0.0,
                                    sprite=b_spr,
                                    style=st,
                                )
                            painter.restore()
                    finally:
                        if prev_smooth:
                            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

            classic_family = self._is_classic_bus_family()
            leading_primary_index = -1
            if (
                not classic_family
                and block.enter_style == EntranceStyle.TYPEWRITER
                and exit_progress <= 0.0
            ):
                for g in block.glyphs:
                    if not g.is_sub and (reveal_ms - g.delay_ms) > 0.0:
                        leading_primary_index = g.index

            has_shake = self._shake_intensity > 0 and len(entry.shake_states) == len(block.glyphs)
            progressive_classic = classic_family and block.enter_style != EntranceStyle.TOKEN

            def sample_poses(glyph: _Glyph, elapsed: float) -> tuple[GlyphEntrancePose, GlyphExitPose | None]:
                enter_pose: GlyphEntrancePose = LyricMotionEngine.sample_entrance(
                    block.enter_style,
                    elapsed,
                    block.attack_ms,
                    motion_density,
                    glyph.is_sub,
                    False if classic_family else (glyph.index == leading_primary_index),
                )

                glyph_exit_pose: GlyphExitPose | None = None
                if per_glyph_exit:
                    glyph_exit_pose = LyricMotionEngine.sample_glyph_exit(
                        block.exit_style,
                        exit_progress,
                        block.exit_flavor,
                        glyph.shuffle_order,
                        glyph.geom_x,
                        glyph.glyph_seed,
                        motion_density,
                    )
                return enter_pose, glyph_exit_pose

            if block.enhanced_3d:
                m13, m23, m33 = block.transform.m13(), block.transform.m23(), block.transform.m33()
                w_center = m13 * cx + m23 * cy + m33

            # Render the whole shadow plane first so it never darkens a neighbouring foreground glyph.
            plane_poses: dict[int, tuple[GlyphEntrancePose, GlyphExitPose | None]] | None = None
            if (
                not self._low_perf_opt and block.enhanced_3d and eff_shadow_enabled and depth_ratio < 0.72
                and (abs(block.rot_y_deg) > 1.0 or abs(block.rot_x_deg) > 1.0)
            ):
                plane_poses = {}
                rad_y, rad_x = math.radians(block.rot_y_deg), math.radians(block.rot_x_deg)
                plane_dx = _clamp(-math.sin(rad_y) * 24.0, -20.0, 20.0)
                plane_dy = _clamp(10.0 + math.sin(rad_x) * 16.0, 4.0, 22.0)
                ext_dx = _clamp(-math.sin(rad_y) * 5.0, -4.5, 4.5)
                ext_dy = _clamp(2.2 + math.sin(rad_x) * 3.5, 1.0, 4.5)
                painter.save()
                try:
                    plane_span = max(block.width, block.height, 1.0)
                    plane_scale = max(0.925, 1.0 - min(22.0, plane_span * 0.05) / plane_span)
                    painter.translate(cx + plane_dx, cy + plane_dy)
                    painter.scale(plane_scale, plane_scale)
                    painter.translate(-cx, -cy)
                    for idx, g in enumerate(block.glyphs):
                        elapsed = reveal_ms - g.delay_ms
                        if elapsed <= 0.0:
                            continue
                        ep, xp = plane_poses[idx] = sample_poses(g, elapsed)
                        exit_a = xp.alpha if xp else (block_pose.alpha if block_pose else 1.0)
                        alpha = ep.alpha * exit_a * depth_alpha * core_alpha_factor
                        opacity = round(0.44 * alpha * (220 if g.is_sub else 255))
                        if opacity <= 0:
                            continue
                        font = self._make_font(g.size_px, is_sub=g.is_sub, family_override=g.font_family, style=st)
                        sprite = _get_plane_sprite(g.text, font, g.is_sub, shadow_color)
                        if sprite is None:
                            continue
                        settle = 0.0
                        if elapsed < block.attack_ms:
                            settle = 0.85 * (1.0 - LyricMotionEngine.smoothstep(elapsed / block.attack_ms))
                        shake = entry.shake_states[idx] if has_shake else None
                        dx = ep.dx + (xp.dx if xp else 0.0) + (shake.cur_x if shake else 0.0)
                        dy = ep.dy + (xp.dy if xp else 0.0) + (shake.cur_y if shake else 0.0)
                        size = ep.scale * (xp.scale if xp else 1.0)
                        self._draw_soft_glyph(
                            painter, g, shadow_color, opacity, dx + plane_dx * settle, dy + plane_dy * settle,
                            size, size, xp.rot_deg if xp else 0.0, sprite=sprite, style=st,
                        )
                finally:
                    painter.restore()

            for g_idx, glyph in enumerate(block.glyphs):
                elapsed = reveal_ms - glyph.delay_ms
                if elapsed <= 0.0:
                    continue
                enter_pose, glyph_exit_pose = (
                    plane_poses[g_idx] if plane_poses is not None else sample_poses(glyph, elapsed)
                )

                base_color = secondary_color if glyph.is_sub else primary_color
                base_max_alpha = 220.0 if glyph.is_sub else 255.0
                pivot_x = glyph.x + glyph.center_offset
                pivot_y = glyph.baseline - glyph.size_px * 0.18
                if block.enhanced_3d:
                    w_glyph = m13 * pivot_x + m23 * pivot_y + m33
                    near_ratio = _clamp(w_center / max(0.25, w_glyph), 0.62, 1.48)
                    far_fade = 1.0 - (1.0 - min(1.0, near_ratio)) * 0.45
                    base_max_alpha *= _clamp(far_fade, 0.82, 1.0)

                shake_dx = entry.shake_states[g_idx].cur_x if has_shake else 0.0
                shake_dy = entry.shake_states[g_idx].cur_y if has_shake else 0.0

                karaoke_fill = (
                    0.0
                    if progressive_classic
                    else self._glyph_karaoke_fill(block, glyph, playback_pos_ms, word_progress)
                )
                need_ghost = glyph_exit_pose is not None and glyph_exit_pose.ghost_alpha > 0.01
                base_sprite: _GlyphSprite | None = None
                font: QFont | None = None
                if need_ghost or karaoke_fill < 0.999:
                    font, base_sprite = _resolve_base_glyph(g_idx, glyph)

                # Trailing ghost for PER_CHAR / WIPE_LTR / WIPE_RTL when exit_flavor > 0 (cached sprite blit!).
                if need_ghost and glyph_exit_pose is not None:
                    ghost_opacity = int(
                        round(enter_pose.alpha * glyph_exit_pose.ghost_alpha * depth_alpha * base_max_alpha)
                    )
                    self._draw_soft_glyph(
                        painter,
                        glyph,
                        base_color,
                        ghost_opacity,
                        enter_pose.dx + glyph_exit_pose.dx + glyph_exit_pose.ghost_dx + shake_dx,
                        enter_pose.dy + glyph_exit_pose.dy + glyph_exit_pose.ghost_dy + shake_dy,
                        enter_pose.scale * glyph_exit_pose.ghost_scale_x,
                        enter_pose.scale * glyph_exit_pose.ghost_scale_y,
                        glyph_exit_pose.ghost_rot_deg,
                        sprite=base_sprite,
                        style=st,
                    )

                exit_alpha = (
                    glyph_exit_pose.alpha
                    if glyph_exit_pose is not None
                    else (block_pose.alpha if block_pose is not None else 1.0)
                )
                total_alpha = enter_pose.alpha * exit_alpha * core_alpha_factor * depth_alpha
                opacity = max(0, min(255, int(round(total_alpha * base_max_alpha))))
                if opacity <= 0:
                    continue

                dx = enter_pose.dx + (glyph_exit_pose.dx if glyph_exit_pose is not None else 0.0) + shake_dx
                dy = enter_pose.dy + (glyph_exit_pose.dy if glyph_exit_pose is not None else 0.0) + shake_dy
                scale = enter_pose.scale * (glyph_exit_pose.scale if glyph_exit_pose is not None else 1.0)
                rot_deg = glyph_exit_pose.rot_deg if glyph_exit_pose is not None else 0.0

                if block.enhanced_3d and elapsed < block.attack_ms:
                    scale *= 0.78 + 0.22 * LyricMotionEngine.smoothstep(elapsed / block.attack_ms)
                transformed = (
                    abs(dx) > 0.05
                    or abs(dy) > 0.05
                    or abs(scale - 1.0) > 0.001
                    or abs(rot_deg) > 0.01
                )

                if transformed:
                    painter.save()
                    if dx != 0.0 or dy != 0.0:
                        painter.translate(dx, dy)
                    if abs(rot_deg) > 0.01:
                        painter.translate(pivot_x, pivot_y)
                        painter.rotate(rot_deg)
                        painter.translate(-pivot_x, -pivot_y)
                    if abs(scale - 1.0) > 0.001:
                        painter.translate(pivot_x, pivot_y)
                        painter.scale(scale, scale)
                        painter.translate(-pivot_x, -pivot_y)

                if font is None:
                    font = self._make_font(
                        glyph.size_px, is_sub=glyph.is_sub, family_override=glyph.font_family, style=st
                    )
                glyph_glow_size = max(0, int(round(eff_glow_size * (0.75 if glyph.is_sub else 1.0))))
                glyph_stroke_w = eff_stroke_width * (0.75 if glyph.is_sub else 1.0)

                prev_opacity = painter.opacity()
                painter.setOpacity(prev_opacity * (opacity / 255.0))
                try:
                    if plane_poses is not None and depth_ratio < 0.45:
                        edge = _get_extrude_sprite(glyph.text, font, shadow_color)
                        if edge is not None:
                            face_opacity = painter.opacity()
                            painter.setOpacity(face_opacity * 0.46)
                            painter.drawPixmap(
                                QPointF(glyph.x + edge.offset_x + ext_dx, glyph.baseline + edge.offset_y + ext_dy),
                                edge.pixmap,
                            )
                            painter.setOpacity(face_opacity)
                    if karaoke_fill >= 0.999:
                        hi_sprite = _get_glyph_sprite(
                            glyph.text,
                            font,
                            text_color=highlight_color, dpr_override=1.0 if self._low_perf_opt else None,
                            glow_enabled=eff_glow_enabled,
                            glow_size=glyph_glow_size,
                            glow_alpha=eff_glow_alpha,
                            glow_color=highlight_color,
                            stroke_enabled=eff_stroke_enabled,
                            stroke_width=glyph_stroke_w,
                            stroke_color=stroke_color,
                            shadow_enabled=eff_shadow_enabled,
                            shadow_color=shadow_color,
                        )
                        if hi_sprite is not None:
                            painter.drawPixmap(
                                QPointF(glyph.x + hi_sprite.offset_x, glyph.baseline + hi_sprite.offset_y),
                                hi_sprite.pixmap,
                            )
                        else:
                            painter.setFont(font)
                            painter.setPen(highlight_color)
                            painter.drawText(QPointF(glyph.x, glyph.baseline), glyph.text)
                    elif karaoke_fill <= 0.001:
                        if base_sprite is not None:
                            painter.drawPixmap(
                                QPointF(glyph.x + base_sprite.offset_x, glyph.baseline + base_sprite.offset_y),
                                base_sprite.pixmap,
                            )
                        else:
                            painter.setFont(font)
                            painter.setPen(base_color)
                            painter.drawText(QPointF(glyph.x, glyph.baseline), glyph.text)
                    else:
                        hi_sprite = _get_glyph_sprite(
                            glyph.text,
                            font,
                            text_color=highlight_color, dpr_override=1.0 if self._low_perf_opt else None,
                            glow_enabled=eff_glow_enabled,
                            glow_size=glyph_glow_size,
                            glow_alpha=eff_glow_alpha,
                            glow_color=highlight_color,
                            stroke_enabled=eff_stroke_enabled,
                            stroke_width=glyph_stroke_w,
                            stroke_color=stroke_color,
                            shadow_enabled=eff_shadow_enabled,
                            shadow_color=shadow_color,
                        )
                        if base_sprite is not None and hi_sprite is not None:
                            painter.drawPixmap(
                                QPointF(glyph.x + base_sprite.offset_x, glyph.baseline + base_sprite.offset_y),
                                base_sprite.pixmap,
                            )
                            clip_left = glyph.x + hi_sprite.offset_x
                            clip_right = glyph.x + glyph.width * karaoke_fill
                            clip_w = max(0.0, clip_right - clip_left)
                            if clip_w > 0.0:
                                painter.save()
                                painter.setClipRect(
                                    QRectF(clip_left, glyph.baseline + hi_sprite.offset_y, clip_w, hi_sprite.logical_h)
                                )
                                painter.drawPixmap(
                                    QPointF(glyph.x + hi_sprite.offset_x, glyph.baseline + hi_sprite.offset_y),
                                    hi_sprite.pixmap,
                                )
                                painter.restore()
                        else:
                            painter.setFont(font)
                            pos = QPointF(glyph.x, glyph.baseline)
                            painter.setPen(base_color)
                            painter.drawText(pos, glyph.text)
                            clip_pad = max(2.0, glyph.size_px * 0.12)
                            clip_rect = QRectF(
                                glyph.x - clip_pad,
                                glyph.baseline - glyph.ascent - clip_pad,
                                glyph.width * karaoke_fill + clip_pad,
                                glyph.ascent + glyph.descent + clip_pad * 2.0,
                            )
                            painter.save()
                            painter.setClipRect(clip_rect)
                            painter.setPen(highlight_color)
                            painter.drawText(pos, glyph.text)
                            painter.restore()
                finally:
                    painter.setOpacity(prev_opacity)

                # Typewriter leading caret (disabled in classic_bus so art lyrics never show a text-editor bar).
                if not classic_family and enter_pose.show_caret and exit_progress <= 0.0:
                    caret_x = glyph.x + glyph.center_offset + glyph.width * 0.5 + 3.0
                    caret_top = glyph.baseline - glyph.size_px * 0.82
                    caret_h = glyph.size_px * 0.92
                    caret_w = max(2.0, glyph.size_px * 0.055)
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(_with_alpha(highlight_color if self._karaoke_sweep else base_color, opacity))
                    painter.drawRoundedRect(
                        QRectF(caret_x, caret_top, caret_w, caret_h),
                        caret_w * 0.5,
                        caret_w * 0.5,
                    )
                    painter.setBrush(Qt.BrushStyle.NoBrush)

                if transformed:
                    painter.restore()
        finally:
            painter.restore()

    def _focus_rect(self, sw: float, sh: float) -> QRectF:
        left, top, right, bottom = self._focus_3d_area
        return QRectF(left * sw, top * sh, (right - left) * sw, (bottom - top) * sh)

    def _focus_guide_dirty_rect(self) -> QRect:
        # Include the capsule even when it extends beyond a narrow or off-centre focus box.
        box = self._focus_rect(self.width(), self.height())
        return QRect(0, math.floor(box.top()) - 56, self.width(), math.ceil(box.height()) + 112).intersected(self.rect())

    def _draw_focus_area_guide(self, painter: QPainter, focus_rect: QRectF, alpha: float) -> None:
        if focus_rect.isEmpty() or alpha <= 0.0:
            return
        painter.save()
        try:
            painter.setOpacity(painter.opacity() * alpha)
            gold = QColor("#F5C469")
            box = focus_rect.intersected(QRectF(self.rect()).adjusted(2, 2, -2, -2))
            painter.setPen(QPen(gold, 2.0, Qt.PenStyle.DashLine))
            painter.setBrush(_with_alpha(gold, 22))
            painter.drawRect(box)
            painter.setPen(QPen(gold, 3.5))
            leg = min(25.0, box.width() * 0.24, box.height() * 0.24)
            for corner, sx, sy in ((box.topLeft(), 1, 1), (box.topRight(), -1, 1),
                                   (box.bottomLeft(), 1, -1), (box.bottomRight(), -1, -1)):
                painter.drawLine(corner, corner + QPointF(sx * leg, 0))
                painter.drawLine(corner, corner + QPointF(0, sy * leg))
            center = box.center()
            painter.setPen(QPen(gold, 2.0))
            for delta in (QPointF(leg, 0), QPointF(0, leg)):
                painter.drawLine(center - delta, center + delta)
            painter.drawEllipse(center, 6.0, 6.0)

            l, t, r, b = (round(v * 100) for v in self._focus_3d_area)
            mode = "已开启避让" if self._focus_3d_enabled and self._focus_3d_avoid else "仅作环绕中心"
            label = f"3D 环绕中心区域 · 横向 {l}%–{r}% · 纵向 {t}%–{b}%（{mode}）"
            font = QFont(QGuiApplication.font())
            font.setPixelSize(14)
            font.setWeight(QFont.Weight.Bold)
            fm = QFontMetricsF(font)
            label = fm.elidedText(label, Qt.TextElideMode.ElideRight, max(1.0, self.width() - 48.0))
            width = fm.horizontalAdvance(label) + 28.0
            height = fm.height() + 12.0
            x = _clamp(center.x() - width * 0.5, 6.0, max(6.0, self.width() - width - 6.0))
            y = box.top() - height - 8.0 if box.top() >= height + 14.0 else box.top() + 7.0
            pill = QRectF(x, y, width, height)
            painter.setFont(font)
            painter.setBrush(QColor(33, 26, 20, 235))
            painter.setPen(QPen(gold, 1.2))
            painter.drawRoundedRect(pill, height / 2, height / 2)
            painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, label)
        finally:
            painter.restore()

    def _draw_area_guide(
        self,
        painter: QPainter,
        bounds: PixelBounds,
        area_cfg: DisplayAreaConfig,
        guide_alpha: float,
    ) -> None:
        """Render translucent themed Display Area preview rectangle + corner brackets + badge."""
        alpha = _clamp(guide_alpha, 0.0, 1.0)
        if alpha <= 0.0 or bounds.is_empty:
            return

        area = QRectF(bounds.left, bounds.top, bounds.width, bounds.height)
        accent = _parse_color(self._palette.accent, "#E6A9CC")
        surface = _parse_color(self._palette.bg_surface, "#1F152A")
        ivory = _parse_color(self._palette.text_primary, "#F7EEF5")
        corner_r = min(18.0, min(bounds.width, bounds.height) * 0.25)

        painter.save()
        try:
            # 1. Translucent themed tint inside the active display area.
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(_with_alpha(accent, int(round(30.0 * alpha))))
            painter.drawRoundedRect(area, corner_r, corner_r)

            # 2. Crisp dashed outline inset slightly so it remains sharp inside bounds.
            dash_inset = 1.0
            inset_rect = area.adjusted(dash_inset, dash_inset, -dash_inset, -dash_inset)
            if inset_rect.width() > 2.0 and inset_rect.height() > 2.0:
                dash_w = 1.8
                dash_pen = QPen(_with_alpha(accent, int(round(218.0 * alpha))), dash_w)
                dash_pen.setDashPattern([8.0 / dash_w, 6.0 / dash_w])
                painter.setPen(dash_pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(inset_rect, corner_r, corner_r)

            # 3. Solid L-shaped corner brackets.
            leg = min(20.0, min(bounds.width, bounds.height) * 0.35)
            b_in = 1.5
            bl = bounds.left + b_in
            bt = bounds.top + b_in
            br = bounds.right - b_in
            bb = bounds.bottom - b_in
            if br > bl and bb > bt and leg > 0.0:
                corner_pen = QPen(_with_alpha(ivory, int(round(240.0 * alpha))), 3.0)
                corner_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                corner_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                painter.setPen(corner_pen)
                path = QPainterPath()
                # Top-left
                path.moveTo(bl, bt + leg)
                path.lineTo(bl, bt)
                path.lineTo(bl + leg, bt)
                # Top-right
                path.moveTo(br - leg, bt)
                path.lineTo(br, bt)
                path.lineTo(br, bt + leg)
                # Bottom-left
                path.moveTo(bl, bb - leg)
                path.lineTo(bl, bb)
                path.lineTo(bl + leg, bb)
                # Bottom-right
                path.moveTo(br - leg, bb)
                path.lineTo(br, bb)
                path.lineTo(br, bb - leg)
                painter.drawPath(path)

            # 4. Top-center themed badge pill strictly clamped inside Display Area
            #    so it never obscures centered 3D lyric text during live preview.
            inner_margin = 10.0
            max_pill_w = max(0.0, bounds.width - inner_margin * 2.0)
            max_pill_h = max(0.0, bounds.height - inner_margin * 2.0)
            if max_pill_w < 48.0 or max_pill_h < 22.0:
                return

            pill_pad_h = 18.0
            max_text_w = max(0.0, max_pill_w - pill_pad_h * 2.0)

            friendly = DisplayAreaMath.friendly_title(area_cfg)
            short = DisplayAreaMath.short_badge(area_cfg)
            if self._region_safe_pct > 0:
                label = f"歌词显示区域 · {friendly}（含 {self._region_safe_pct}% 安全边距）"
            else:
                label = f"歌词显示区域 · {friendly}"

            # NEVER use the user's decorative calligraphy font for the guide pill:
            # always use clean system UI sans-serif so the label is razor-sharp and never clipped!
            if sys.platform == "win32":
                badge_font = QFont("Microsoft YaHei UI")
            else:
                app_inst = QGuiApplication.instance()
                ui_fam = app_inst.font().family() if app_inst is not None else ""
                badge_font = QFont(ui_fam) if ui_fam else QFont()
            badge_font.setPixelSize(13)
            badge_font.setWeight(QFont.Weight.Bold)
            fm = QFontMetricsF(badge_font)

            if fm.horizontalAdvance(label) > max_text_w:
                label = f"歌词显示区域 · {friendly}"
            if fm.horizontalAdvance(label) > max_text_w:
                label = friendly
            if fm.horizontalAdvance(label) > max_text_w:
                badge_font.setPixelSize(12)
                fm = QFontMetricsF(badge_font)
            if fm.horizontalAdvance(label) > max_text_w:
                label = short
            if fm.horizontalAdvance(label) > max_text_w and max_text_w > 0.0:
                end = len(label)
                while end > 1 and fm.horizontalAdvance(label[:end] + "…") > max_text_w:
                    end -= 1
                label = (label[:end] + "…") if end > 1 else label[:1]

            text_w = float(fm.horizontalAdvance(label))
            text_h = max(1.0, float(fm.height()))
            pill_w = min(max_pill_w, text_w + pill_pad_h * 2.0)
            pill_h = min(max_pill_h, max(text_h + 14.0, 30.0))
            min_left = bounds.left + inner_margin
            max_left = max(min_left, bounds.right - inner_margin - pill_w)
            pill_left = _clamp(bounds.center_x - pill_w * 0.5, min_left, max_left)
            min_top = bounds.top + inner_margin
            max_top = max(min_top, bounds.bottom - inner_margin - pill_h)
            pill_top = _clamp(bounds.top + 16.0, min_top, max_top)
            pill_rect = QRectF(pill_left, pill_top, pill_w, pill_h)
            self._last_guide_pill_rect = QRectF(pill_rect)

            pill_r = pill_rect.height() * 0.5
            painter.setBrush(_with_alpha(surface, int(round(220.0 * alpha))))
            painter.setPen(QPen(_with_alpha(accent, int(round(165.0 * alpha))), 1.2))
            painter.drawRoundedRect(pill_rect, pill_r, pill_r)

            painter.setFont(badge_font)
            painter.setPen(_with_alpha(ivory, int(round(248.0 * alpha))))
            painter.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, label)
        finally:
            painter.restore()

    # ------------------------------------------------------------------
    # Internal Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _extract_line_timing(frame: ActiveLyricFrame) -> tuple[float, float]:
        """Extract ``(line_start_ms, line_interval_ms)`` from an ``ActiveLyricFrame``."""
        line = frame.current_line
        line_start_ms = float(line.start_ms) if line is not None else -1.0
        nxt = frame.next_line
        if nxt is not None and line_start_ms >= 0.0 and nxt.start_ms > line_start_ms:
            line_interval_ms = float(nxt.start_ms - line_start_ms)
        elif line is not None and line.end_ms > line.start_ms:
            line_interval_ms = float(line.end_ms - line.start_ms)
        else:
            line_interval_ms = 0.0
        return line_start_ms, line_interval_ms

    def _initial_paused_reveal_ms(self, block: _LyricBlock, line_start_ms: float, pos_ms: float) -> float:
        """Seed Frame-0 reveal when attaching to an already-paused track so glyphs are immediately legible."""
        if not self._is_classic_bus_family() or block.enter_style == EntranceStyle.TOKEN:
            return float(block.entry_ms)
        anchor_ms = block.word_base_ms if (block.has_word_timings and block.word_base_ms >= 0.0) else line_start_ms
        if anchor_ms >= 0.0:
            return max(float(block.attack_ms), pos_ms - anchor_ms)
        return float(block.entry_ms)

    @staticmethod
    def _entry_playing_age_ms(entry: _LineEntry, now_ms: float, age_ms: float) -> float:
        """Wall-clock age minus accumulated paused duration so entrances freeze cleanly while paused."""
        if entry.paused_since_ms is not None:
            paused = entry.pause_accum_ms + max(0.0, now_ms - entry.paused_since_ms)
        else:
            paused = entry.pause_accum_ms
        return max(0.0, age_ms - paused)

    def _compute_entry_reveal_ms(
        self,
        entry: _LineEntry,
        *,
        is_active: bool,
        age_ms: float,
        eff_pos_ms: float,
        now_ms: float | None = None,
        update_watermark: bool = True,
        is_playing_override: bool | None = None,
    ) -> float:
        """Compute playback-locked progressive reveal clock (ms) for an entry."""
        if entry.frozen_reveal_ms is not None:
            return entry.frozen_reveal_ms

        now = self._now_ms() if now_ms is None else now_ms
        playing = self._is_playing if is_playing_override is None else bool(is_playing_override)
        playing_age = self._entry_playing_age_ms(entry, now, age_ms)

        if not self._is_classic_bus_family() or entry.block.enter_style == EntranceStyle.TOKEN:
            reveal_ms = max(playing_age, entry.max_reveal_ms) if playing else entry.max_reveal_ms
            if not playing and entry.max_reveal_ms <= 0.0:
                reveal_ms = playing_age
            if update_watermark:
                entry.max_reveal_ms = max(entry.max_reveal_ms, reveal_ms)
            return reveal_ms

        if not is_active:
            if entry.max_reveal_ms >= float(entry.block.entry_ms):
                return entry.max_reveal_ms
            reveal_ms = max(playing_age, entry.max_reveal_ms)
            if update_watermark:
                entry.max_reveal_ms = max(entry.max_reveal_ms, reveal_ms)
            return reveal_ms

        word_anchor = (
            entry.block.word_base_ms if entry.block.word_base_ms >= 0.0 else entry.line_start_ms
        )
        if entry.block.has_word_timings and word_anchor >= 0.0:
            # Word-timed lines stay strictly locked to vocal playback timestamps and freeze when paused.
            if not playing:
                if entry.max_reveal_ms > 0.0:
                    return entry.max_reveal_ms
                pos_rel = max(0.0, eff_pos_ms - word_anchor)
                if update_watermark:
                    entry.max_reveal_ms = pos_rel
                return pos_rel
            pos_rel = max(0.0, eff_pos_ms - word_anchor)
            if pos_rel + 120.0 < entry.max_reveal_ms:
                reveal_ms = pos_rel
                if update_watermark:
                    entry.max_reveal_ms = reveal_ms
            else:
                reveal_ms = max(pos_rel, entry.max_reveal_ms)
                if update_watermark:
                    entry.max_reveal_ms = reveal_ms
            return reveal_ms

        # Ordinary non-word-timed classic_bus line:
        # - Normal forward transition starts cleanly at 0ms of playing time (never skipped by poll jitter!).
        # - Seeked or paused-attach line starts at its seeded offset and advances cleanly once playing.
        if entry.started_by_seek or entry.seek_reveal_offset_ms > 0.0:
            reveal_ms = max(entry.seek_reveal_offset_ms + playing_age, entry.max_reveal_ms)
        else:
            reveal_ms = max(playing_age, entry.max_reveal_ms)
        if update_watermark:
            entry.max_reveal_ms = max(entry.max_reveal_ms, reveal_ms)
        return reveal_ms

    def _freeze_entry_reveal(
        self,
        entry: _LineEntry,
        now_ms: float,
        *,
        is_active: bool,
        eff_pos_ms: float,
        is_playing_override: bool | None = None,
    ) -> None:
        """Freeze an entry's visible reveal watermark so unreached glyphs never pop in during fade-out."""
        if entry.frozen_reveal_ms is not None:
            return
        if entry.max_reveal_ms >= float(entry.block.entry_ms):
            entry.frozen_reveal_ms = float(entry.block.entry_ms)
            return
        age_ms = max(0.0, now_ms - entry.born_ms)
        cur_rev = self._compute_entry_reveal_ms(
            entry,
            is_active=is_active,
            age_ms=age_ms,
            eff_pos_ms=eff_pos_ms,
            now_ms=now_ms,
            update_watermark=True,
            is_playing_override=is_playing_override,
        )
        entry.frozen_reveal_ms = (
            float(entry.block.entry_ms) if cur_rev >= float(entry.block.entry_ms) else cur_rev
        )

    @staticmethod
    def _now_ms() -> float:
        return time.monotonic() * 1000.0

    def _effective_position_ms(self, now_ms: float) -> float:
        if not self._is_playing:
            return self._position_ms
        dt = max(0.0, min(_KARAOKE_MAX_EXTRAPOLATE_MS, now_ms - self._last_frame_ms))
        return self._position_ms + dt

    def _active_entry(self) -> _LineEntry | None:
        for entry in reversed(self._entries):
            if entry.fade_at_ms is None:
                return entry
        return None

    def _remaining_stay_ms(self, entry: _LineEntry, now_ms: float) -> float:
        play_ms = self._entry_playing_age_ms(entry, now_ms, now_ms - entry.born_ms)
        return max(float(self._min_stay_ms), self._max_stay_sec * 1000.0) - play_ms

    def _check_max_stay(self, now_ms: float) -> bool:
        if not self._max_stay_sec or not self._is_playing:
            return False
        active = self._active_entry()
        retired = False
        for entry in self._entries:
            if entry.fade_at_ms is not None or self._remaining_stay_ms(entry, now_ms) > 0.0:
                continue
            if entry is active:
                self._max_stay_retired_sig = self._rendered_line_sig
            self._retire_entry(entry, now_ms, immediate=True, complete_reveal=True)
            retired = True
        return retired

    def _retire_entry(
        self,
        entry: _LineEntry,
        now_ms: float,
        *,
        immediate: bool = False,
        freeze_visible: bool = False,
        complete_reveal: bool = False,
        freeze_pos_ms: float | None = None,
        freeze_playing: bool | None = None,
        freeze_word_progress: float | None = None,
    ) -> None:
        eff_freeze_pos = self._effective_position_ms(now_ms) if freeze_pos_ms is None else float(freeze_pos_ms)
        eff_freeze_prog = self._word_progress if freeze_word_progress is None else float(freeze_word_progress)
        entry.frozen_position_ms = eff_freeze_pos
        entry.frozen_word_progress = max(entry.frozen_word_progress, eff_freeze_prog if freeze_visible else 1.0)
        if complete_reveal:
            entry.max_reveal_ms = max(entry.max_reveal_ms, float(entry.block.entry_ms))
            entry.frozen_reveal_ms = None
        elif freeze_visible:
            active = self._active_entry()
            is_act = active is not None and active.entry_id == entry.entry_id
            self._freeze_entry_reveal(
                entry,
                now_ms,
                is_active=is_act,
                eff_pos_ms=eff_freeze_pos,
                is_playing_override=freeze_playing,
            )
        if entry.block.exit_style == ExitStyle.INSTANT or entry.block.exit_ms <= 0:
            self._entries = [e for e in self._entries if e.entry_id != entry.entry_id]
            return
        if entry.frozen_style is None:
            entry.frozen_style = self._capture_current_render_style()
        if immediate:
            entry.fade_at_ms = min(entry.fade_at_ms, now_ms) if entry.fade_at_ms is not None else now_ms
        elif entry.fade_at_ms is None:
            entry.fade_at_ms = max(now_ms, entry.born_ms + float(self._min_stay_ms))

    def _retire_active_entry(self, now_ms: float) -> None:
        active = self._active_entry()
        if active is not None:
            self._retire_entry(active, now_ms)

    def _retire_all_unfaded(
        self,
        now_ms: float,
        *,
        immediate: bool = False,
        freeze_visible: bool = False,
        complete_reveal: bool = False,
        freeze_pos_ms: float | None = None,
        freeze_playing: bool | None = None,
        freeze_word_progress: float | None = None,
    ) -> None:
        for entry in list(self._entries):
            if entry.fade_at_ms is None:
                self._retire_entry(
                    entry,
                    now_ms,
                    immediate=immediate,
                    freeze_visible=freeze_visible,
                    complete_reveal=complete_reveal,
                    freeze_pos_ms=freeze_pos_ms,
                    freeze_playing=freeze_playing,
                    freeze_word_progress=freeze_word_progress,
                )

    @staticmethod
    def _resolve_override_line_index(frame: ActiveLyricFrame) -> int:
        """Prefer preserved original lyric index (pre-intro-filter) for per-line size overrides."""
        if frame.current_line is not None:
            orig = getattr(frame.current_line, "original_index", None)
            if isinstance(orig, int) and not isinstance(orig, bool) and orig >= 0:
                return orig
        return max(0, int(frame.line_index))

    def _enforce_visible_subtitle_stack(self, now_ms: float) -> None:
        """Keep active, held (`min_stay_max_extra_hold`), and fading lines within bounded caps."""
        limit = max(1, int(self._visible_subtitle_count))
        unfaded = [e for e in self._entries if e.fade_at_ms is None]
        overflow = len(unfaded) - limit
        if overflow > 0:
            for oldest in unfaded[:overflow]:
                self._retire_entry(oldest, now_ms, complete_reveal=True)

        max_extra = max(0, int(self._min_stay_max_extra_hold))
        held_retiring = [e for e in self._entries if e.fade_at_ms is not None and now_ms < e.fade_at_ms]
        held_overflow = len(held_retiring) - max_extra
        if held_overflow > 0:
            drop_ids = {e.entry_id for e in held_retiring[:held_overflow]}
            self._entries = [e for e in self._entries if e.entry_id not in drop_ids]

        max_fading = max(16, max_extra * 4)
        fading_retiring = [e for e in self._entries if e.fade_at_ms is not None and now_ms >= e.fade_at_ms]
        fading_overflow = len(fading_retiring) - max_fading
        if fading_overflow > 0:
            drop_ids = {e.entry_id for e in fading_retiring[:fading_overflow]}
            self._entries = [e for e in self._entries if e.entry_id not in drop_ids]

        # Overall resource safety cap includes active + held + fading (never truncating held lines ahead of fading).
        total_cap = 1 if self._retro_mode else min(40, limit + max_extra + max_fading)
        if len(self._entries) > total_cap:
            excess = len(self._entries) - total_cap
            fading_now = [e for e in self._entries if e.fade_at_ms is not None and now_ms >= e.fade_at_ms]
            drop_ids = {e.entry_id for e in fading_now[:excess]}
            self._entries = [e for e in self._entries if e.entry_id not in drop_ids]
            if len(self._entries) > total_cap:
                del self._entries[: len(self._entries) - total_cap]

    def _prune_expired(self, now_ms: float) -> None:
        if not self._entries:
            return
        kept: list[_LineEntry] = []
        for entry in self._entries:
            if entry.fade_at_ms is not None:
                if entry.block.exit_style == ExitStyle.INSTANT or entry.block.exit_ms <= 0:
                    if now_ms >= entry.fade_at_ms:
                        continue
                elif now_ms >= entry.fade_at_ms + float(entry.block.exit_ms):
                    continue
            kept.append(entry)
        self._entries = kept

    @staticmethod
    def _resolve_single_pass_texts(
        frame: ActiveLyricFrame,
        bmode: BilingualDisplayMode,
    ) -> tuple[str, str]:
        """Resolve ``(primary_text, secondary_text)`` strictly for single-pass rendering."""
        line_orig = single_line_text(frame.current_line.text).strip() if frame.current_line is not None else ""
        line_trans = single_line_text(frame.current_line.translation).strip() if frame.current_line is not None else ""
        f_prim = single_line_text(str(frame.primary_text or "")).strip()
        f_sec = single_line_text(str(frame.secondary_text or "")).strip()

        if bmode == "original":
            primary = f_prim or line_orig
            return (primary, "")

        if bmode == "translation":
            primary = line_trans or f_prim or line_orig
            return (primary, "")

        # bilingual
        primary = f_prim or line_orig
        secondary = f_sec or line_trans
        if secondary == primary:
            secondary = ""
        return (primary, secondary)

    @staticmethod
    def _float_cfg(cfg: Mapping[str, Any], key: str, default: float) -> float:
        raw = cfg.get(key, default)
        try:
            val = float(raw)
            return val if math.isfinite(val) else default
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _coerce_entrance_style(value: Any) -> EntranceStyle:
        if isinstance(value, EntranceStyle):
            return value
        try:
            return EntranceStyle(str(value).strip().lower())
        except ValueError:
            return EntranceStyle.SMART

    @staticmethod
    def _coerce_exit_style(value: Any) -> ExitStyle:
        if isinstance(value, ExitStyle):
            return value
        try:
            return ExitStyle(str(value).strip().lower())
        except ValueError:
            return ExitStyle.FADE


__all__ = [
    "DEFAULT_PALETTE",
    "TeleprompterWindow",
    "split_graphemes",
    "compute_balanced_rows",
]
