"""Curated dark-glass theme system, QSS generator, and vector Octagram app icon."""

from __future__ import annotations

import math
import os
import struct
import sys
import tempfile
import zlib
from pathlib import Path
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
)

from ..config import ConfigManager, get_config_dir
from ..models import ThemePalette

DEFAULT_THEME_ID = "octagram_plum"

DEFAULT_CUSTOM_COLORS: dict[str, str] = {
    "bg_primary": "#140D1B",
    "bg_surface": "#1F152A",
    "accent": "#E6A9CC",
    "text_primary": "#F7EEF5",
}

_CHECKMARK_ICON_CACHE: str | None = None
_ASSET_BYTES_CACHE: dict[str, bytes] = {}


def get_asset_path(name: str) -> Path | None:
    """Resolve a bundled artwork asset across source tree, PyInstaller _MEIPASS, and Linux AppImage."""
    clean = str(name or "").strip()
    if not clean or "/" in clean or "\\" in clean or ".." in clean:
        return None
    candidates: list[Path] = [
        Path(__file__).resolve().parent.parent / "assets" / clean,
    ]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        mp = Path(str(meipass))
        candidates.extend(
            [
                mp / "wuxian_lyric" / "assets" / clean,
                mp / "assets" / clean,
            ]
        )
    appdir = (os.environ.get("APPDIR") or "").strip()
    if appdir:
        ad = Path(appdir)
        candidates.extend(
            [
                ad / "usr" / "share" / "wuxian-lyric" / "assets" / clean,
                ad / "wuxian_lyric" / "assets" / clean,
                ad / "assets" / clean,
            ]
        )
    try:
        exe_dir = Path(sys.executable).resolve().parent
        candidates.extend(
            [
                exe_dir / "wuxian_lyric" / "assets" / clean,
                exe_dir / "assets" / clean,
            ]
        )
    except OSError:
        pass
    for cand in candidates:
        try:
            if cand.is_file():
                return cand
        except OSError:
            continue
    return None


def _read_asset_bytes(name: str) -> bytes:
    path = get_asset_path(name)
    if path is None:
        return b""
    key = str(path)
    cached = _ASSET_BYTES_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        data = path.read_bytes()
    except OSError:
        return b""
    if data:
        _ASSET_BYTES_CACHE[key] = data
    return data


def build_default_cover_bytes() -> bytes:
    """Return raw bytes of the bundled original Octagram default cover artwork."""
    for name in ("default_cover.jpg", "app_logo_256.png"):
        data = _read_asset_bytes(name)
        if data:
            return data
    return b""


def load_default_cover_pixmap(size: int | None = None) -> QPixmap:
    """Load the bundled original dark Octagram cover (`default_cover.jpg`) as a QPixmap."""
    data = build_default_cover_bytes()
    pm = QPixmap()
    if not data or not pm.loadFromData(data) or pm.isNull():
        return QPixmap()
    if size is not None:
        px = max(16, int(size))
        return pm.scaled(
            px,
            px,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
    return pm


def _dist_point_to_segment(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    dx = bx - ax
    dy = by - ay
    denom = dx * dx + dy * dy
    if denom <= 1e-9:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / denom))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _encode_png_rgba(width: int, height: int, rgba_rows: list[bytes]) -> bytes:
    """Minimal pure-Python RGBA PNG encoder (zero Qt dependency)."""
    def _chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)

    raw = b"".join(b"\x00" + row for row in rgba_rows)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(raw, level=9))
        + _chunk(b"IEND", b"")
    )


def _build_white_checkmark_png_bytes(size: int = 32) -> bytes:
    """Generate a crisp antialiased white checkmark PNG with subtle dark halo for high legibility."""
    s = max(16, int(size))
    scale = s / 32.0
    ax, ay = 6.6 * scale, 16.4 * scale
    bx, by = 13.1 * scale, 22.8 * scale
    cx, cy = 25.4 * scale, 9.6 * scale
    stroke_r = 2.55 * scale
    halo_r = 3.75 * scale
    aa = 1.15 * scale

    rows: list[bytes] = []
    for y in range(s):
        row = bytearray(s * 4)
        py = y + 0.5
        for x in range(s):
            px = x + 0.5
            d = min(
                _dist_point_to_segment(px, py, ax, ay, bx, by),
                _dist_point_to_segment(px, py, bx, by, cx, cy),
            )
            white_cov = max(0.0, min(1.0, (stroke_r + aa * 0.5 - d) / aa))
            halo_cov = max(0.0, min(1.0, (halo_r + aa * 0.5 - d) / aa)) * 0.34
            # Alpha-composite crisp white stroke over subtle dark plum halo (#140D1B)
            out_a = white_cov + halo_cov * (1.0 - white_cov)
            if out_a <= 0.002:
                continue
            r = (255.0 * white_cov + 20.0 * halo_cov * (1.0 - white_cov)) / out_a
            g = (255.0 * white_cov + 13.0 * halo_cov * (1.0 - white_cov)) / out_a
            b = (255.0 * white_cov + 27.0 * halo_cov * (1.0 - white_cov)) / out_a
            off = x * 4
            row[off] = max(0, min(255, round(r)))
            row[off + 1] = max(0, min(255, round(g)))
            row[off + 2] = max(0, min(255, round(b)))
            row[off + 3] = max(0, min(255, round(out_a * 255.0)))
        rows.append(bytes(row))
    return _encode_png_rgba(s, s, rows)


def _ensure_checkbox_check_icon_url() -> str:
    """Persist and return the POSIX path to the crisp white checkmark PNG for QSS."""
    global _CHECKMARK_ICON_CACHE
    if _CHECKMARK_ICON_CACHE and Path(_CHECKMARK_ICON_CACHE).is_file():
        return Path(_CHECKMARK_ICON_CACHE).as_posix()

    png_bytes = _build_white_checkmark_png_bytes(32)
    candidates = [
        get_config_dir() / "assets" / "checkbox_check_white_v1.png",
        Path(tempfile.gettempdir()) / f"wuxian_lyric_{os.getpid()}" / "checkbox_check_white_v1.png",
    ]
    for target in candidates:
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.is_file() or target.stat().st_size != len(png_bytes):
                fd, tmp_name = tempfile.mkstemp(prefix=".chk_", suffix=".png", dir=str(target.parent))
                try:
                    with os.fdopen(fd, "wb") as fh:
                        fh.write(png_bytes)
                    os.replace(tmp_name, target)
                except Exception:
                    try:
                        os.unlink(tmp_name)
                    except OSError:
                        pass
                    raise
            _CHECKMARK_ICON_CACHE = str(target)
            return target.as_posix()
        except OSError:
            continue
    return ""


def _sanitize_hex(value: Any, fallback: str) -> str:
    raw = str(value or "").strip()
    if not raw:
        return fallback
    if not raw.startswith("#"):
        raw = "#" + raw
    digits = raw[1:]
    if len(digits) == 3 and all(c in "0123456789abcdefABCDEF" for c in digits):
        digits = "".join(c * 2 for c in digits)
    if len(digits) == 6 and all(c in "0123456789abcdefABCDEF" for c in digits):
        return "#" + digits.upper()
    return fallback


def _hex_to_rgb(color_hex: str) -> tuple[int, int, int]:
    clean = _sanitize_hex(color_hex, "#140D1B")[1:]
    return int(clean[0:2], 16), int(clean[2:4], 16), int(clean[4:6], 16)


def _rgb_to_hex(r: int, g: int, b: int) -> str:
    return f"#{max(0, min(255, r)):02X}{max(0, min(255, g)):02X}{max(0, min(255, b)):02X}"


def _blend_hex(base: str, overlay: str, ratio: float) -> str:
    t = max(0.0, min(1.0, float(ratio)))
    r1, g1, b1 = _hex_to_rgb(base)
    r2, g2, b2 = _hex_to_rgb(overlay)
    return _rgb_to_hex(
        round(r1 + (r2 - r1) * t),
        round(g1 + (g2 - g1) * t),
        round(b1 + (b2 - b1) * t),
    )


def _rgba(color_hex: str, alpha: float) -> str:
    r, g, b = _hex_to_rgb(color_hex)
    a = max(0.0, min(1.0, float(alpha)))
    return f"rgba({r}, {g}, {b}, {a:.3f})"


def _relative_luminance(color_hex: str) -> float:
    r, g, b = _hex_to_rgb(color_hex)
    return (0.299 * r + 0.587 * g + 0.114 * b) / 255.0


def build_custom_palette(custom_colors: dict[str, Any] | None = None) -> ThemePalette:
    """Derive a complete cohesive ThemePalette from 4 customizable base colors."""
    src = custom_colors if isinstance(custom_colors, dict) else {}
    bg_primary = _sanitize_hex(src.get("bg_primary"), DEFAULT_CUSTOM_COLORS["bg_primary"])
    bg_surface = _sanitize_hex(src.get("bg_surface"), DEFAULT_CUSTOM_COLORS["bg_surface"])
    accent = _sanitize_hex(src.get("accent"), DEFAULT_CUSTOM_COLORS["accent"])
    text_primary = _sanitize_hex(src.get("text_primary"), DEFAULT_CUSTOM_COLORS["text_primary"])

    bg_elevated = _blend_hex(bg_surface, "#FFFFFF", 0.09)
    border = _blend_hex(bg_surface, accent, 0.34)
    accent_soft = _blend_hex(bg_surface, accent, 0.24)
    text_secondary = _blend_hex(text_primary, bg_surface, 0.26)
    lyric_primary = text_primary
    lyric_secondary = _blend_hex(text_primary, accent, 0.38)
    lyric_highlight = _blend_hex(accent, "#FFFFFF", 0.22)
    lyric_glow = accent

    return ThemePalette(
        id="custom",
        name="自定义配色",
        bg_primary=bg_primary,
        bg_surface=bg_surface,
        bg_elevated=bg_elevated,
        border=border,
        accent=accent,
        accent_soft=accent_soft,
        text_primary=text_primary,
        text_secondary=text_secondary,
        lyric_primary=lyric_primary,
        lyric_secondary=lyric_secondary,
        lyric_highlight=lyric_highlight,
        lyric_glow=lyric_glow,
    )


THEME_PRESETS: dict[str, ThemePalette] = {
    "octagram_plum": ThemePalette(
        id="octagram_plum",
        name="八芒星 · 暗夜封面",
        bg_primary="#140D1B",
        bg_surface="#1F152A",
        bg_elevated="#2D203C",
        border="#523A6B",
        accent="#E6A9CC",
        accent_soft="#3D274D",
        text_primary="#FAF5FA",
        text_secondary="#D1C2D9",
        lyric_primary="#FFF8FC",
        lyric_secondary="#E7CCE0",
        lyric_highlight="#F5C7E2",
        lyric_glow="#E6A9CC",
    ),
    "midnight_obsidian": ThemePalette(
        id="midnight_obsidian",
        name="午夜黑曜",
        bg_primary="#0C1018",
        bg_surface="#151B27",
        bg_elevated="#212A3C",
        border="#384764",
        accent="#8AB4F8",
        accent_soft="#20314D",
        text_primary="#F4F7FD",
        text_secondary="#B8C5DB",
        lyric_primary="#F7FAFF",
        lyric_secondary="#CAD8F2",
        lyric_highlight="#B5D1FF",
        lyric_glow="#8AB4F8",
    ),
    "sakura_velvet": ThemePalette(
        id="sakura_velvet",
        name="樱雾丝绒",
        bg_primary="#1A0F16",
        bg_surface="#271722",
        bg_elevated="#382231",
        border="#5E3A52",
        accent="#F4A9C7",
        accent_soft="#48263C",
        text_primary="#FEF5F9",
        text_secondary="#D9BCCB",
        lyric_primary="#FFF8FB",
        lyric_secondary="#ECCAD9",
        lyric_highlight="#FFC7DE",
        lyric_glow="#F4A9C7",
    ),
    "cyber_teal": ThemePalette(
        id="cyber_teal",
        name="青曜流光",
        bg_primary="#0B1519",
        bg_surface="#13232A",
        bg_elevated="#1F3540",
        border="#345869",
        accent="#64E1E8",
        accent_soft="#1B3E48",
        text_primary="#F1FBFC",
        text_secondary="#B3D2D8",
        lyric_primary="#F5FDFE",
        lyric_secondary="#C4E4E8",
        lyric_highlight="#9EF3F7",
        lyric_glow="#64E1E8",
    ),
    "amber_vinyl": ThemePalette(
        id="amber_vinyl",
        name="黑胶琥珀",
        bg_primary="#17120C",
        bg_surface="#241C13",
        bg_elevated="#362A1D",
        border="#5E4933",
        accent="#F0B86E",
        accent_soft="#45321D",
        text_primary="#FDF7EE",
        text_secondary="#D8C9B5",
        lyric_primary="#FFFBF3",
        lyric_secondary="#ECD9BF",
        lyric_highlight="#FFD59C",
        lyric_glow="#F0B86E",
    ),
    "crimson_bus": ThemePalette(
        id="crimson_bus",
        name="猩红巴士",
        bg_primary="#160B0E",
        bg_surface="#241217",
        bg_elevated="#361C24",
        border="#633240",
        accent="#E8647C",
        accent_soft="#4B1F2C",
        text_primary="#FCF3F5",
        text_secondary="#D9BAC1",
        lyric_primary="#FFF7F9",
        lyric_secondary="#EAC6CE",
        lyric_highlight="#FF94A8",
        lyric_glow="#E8647C",
    ),
    "custom": build_custom_palette(DEFAULT_CUSTOM_COLORS),
}


def list_theme_presets() -> list[ThemePalette]:
    """Return curated theme presets in presentation order."""
    return list(THEME_PRESETS.values())


def resolve_palette(config: ConfigManager | None = None, preset_id: str | None = None) -> ThemePalette:
    """Resolve active ThemePalette from config (or explicit preset_id)."""
    pid = preset_id
    if not pid and config is not None:
        pid = str(config.get("theme", "preset_id", default=DEFAULT_THEME_ID) or DEFAULT_THEME_ID)
    pid = (pid or DEFAULT_THEME_ID).strip()
    if pid == "custom":
        custom_colors = (
            config.get("theme", "custom_colors", default=DEFAULT_CUSTOM_COLORS)
            if config is not None
            else DEFAULT_CUSTOM_COLORS
        )
        return build_custom_palette(custom_colors)
    return THEME_PRESETS.get(pid, THEME_PRESETS[DEFAULT_THEME_ID])


def build_app_stylesheet(palette: ThemePalette) -> str:
    """Build cohesive dark-glass QSS for windows, cards, controls, dialogs, and menus."""
    accent_text = "#160E1D" if _relative_luminance(palette.accent) >= 0.48 else "#FFFFFF"
    accent_hover = _blend_hex(palette.accent, "#FFFFFF", 0.14)
    accent_pressed = _blend_hex(palette.accent, palette.bg_primary, 0.18)
    surface_hover = _blend_hex(palette.bg_elevated, "#FFFFFF", 0.06)
    surface_pressed = _blend_hex(palette.bg_surface, palette.bg_primary, 0.20)
    card_bg = _rgba(palette.bg_surface, 0.96)
    card_highlight_bg = _rgba(_blend_hex(palette.bg_surface, palette.accent, 0.09), 0.97)
    input_bg = _rgba(_blend_hex(palette.bg_primary, "#000000", 0.22), 0.90)
    subtle_border = _rgba(palette.text_primary, 0.16)
    strong_border = _rgba(palette.accent, 0.64)
    pill_checked_bg = _rgba(palette.accent_soft, 0.97)
    danger_bg = "#3D1824"
    danger_border = "#D4526B"
    danger_text = "#FFDCE2"
    scroll_handle = _rgba(palette.text_secondary, 0.40)
    scroll_handle_hover = _rgba(palette.accent, 0.72)
    tooltip_bg = _blend_hex(palette.bg_primary, "#000000", 0.15)
    check_url = _ensure_checkbox_check_icon_url()
    check_image_rule = f'image: url("{check_url}");' if check_url else ""

    return f"""
QWidget {{
    color: {palette.text_primary};
    font-family: "Microsoft YaHei UI", "PingFang SC", "Noto Sans CJK SC", "WenQuanYi Micro Hei", "Inter", sans-serif;
    font-size: 13px;
    selection-background-color: {palette.accent};
    selection-color: {accent_text};
}}

QMainWindow, QDialog {{
    background-color: {palette.bg_primary};
}}

QScrollArea {{
    background: transparent;
    border: none;
}}

QScrollArea > QWidget > QWidget {{
    background: transparent;
}}

QFrame#Card, QFrame[card="true"] {{
    background-color: {card_bg};
    border: 1px solid {subtle_border};
    border-radius: 14px;
}}

QFrame#HighlightCard, QFrame[highlight="true"] {{
    background-color: {card_highlight_bg};
    border: 1px solid {_rgba(palette.accent, 0.46)};
    border-radius: 14px;
}}

QFrame#SubCard, QFrame[subcard="true"] {{
    background-color: {input_bg};
    border: 1px solid {_rgba(palette.text_primary, 0.13)};
    border-radius: 11px;
}}

QFrame#Sidebar {{
    background-color: {_rgba(_blend_hex(palette.bg_primary, palette.bg_surface, 0.45), 0.96)};
    border-right: 1px solid {subtle_border};
}}

QFrame#TopBar {{
    background-color: {_rgba(palette.bg_surface, 0.88)};
    border-bottom: 1px solid {subtle_border};
}}

QFrame#Divider {{
    background-color: {subtle_border};
    max-height: 1px;
    min-height: 1px;
    border: none;
}}

QLabel {{
    background: transparent;
}}

QLabel[heading="true"] {{
    font-size: 17px;
    font-weight: 700;
    color: {palette.text_primary};
}}

QLabel[subheading="true"] {{
    font-size: 14px;
    font-weight: 600;
    color: {palette.text_primary};
}}

QLabel[section_title="true"] {{
    font-size: 13.5px;
    font-weight: 700;
    color: {palette.lyric_highlight};
    padding-bottom: 2px;
}}

QLabel[font_sample="true"] {{
    background-color: {input_bg};
    color: {palette.text_primary};
    border: 1px solid {subtle_border};
    border-radius: 9px;
    padding: 4px 10px;
    min-width: 82px;
    font-size: 14px;
}}

QLabel[muted="true"] {{
    color: {palette.text_secondary};
    font-size: 12px;
}}

QLabel[accent="true"] {{
    color: {palette.accent};
    font-weight: 600;
}}

QLabel[badge="true"] {{
    background-color: {pill_checked_bg};
    color: {palette.accent};
    border: 1px solid {_rgba(palette.accent, 0.45)};
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 11.5px;
    font-weight: 600;
}}

QLabel[status="ok"] {{
    background-color: rgba(34, 120, 82, 0.24);
    color: #8CF0BE;
    border: 1px solid rgba(110, 231, 173, 0.42);
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 11.5px;
    font-weight: 600;
}}

QLabel[status="warn"] {{
    background-color: rgba(176, 114, 34, 0.24);
    color: #FFD58F;
    border: 1px solid rgba(246, 193, 119, 0.45);
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 11.5px;
    font-weight: 600;
}}

QLabel[status="err"] {{
    background-color: rgba(178, 46, 74, 0.25);
    color: #FFB2C0;
    border: 1px solid rgba(235, 111, 134, 0.48);
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 11.5px;
    font-weight: 600;
}}

QPushButton {{
    background-color: {palette.bg_elevated};
    color: {palette.text_primary};
    border: 1px solid {subtle_border};
    border-radius: 11px;
    padding: 7px 14px;
    min-height: 20px;
    font-weight: 500;
}}

QPushButton:hover {{
    background-color: {surface_hover};
    border-color: {_rgba(palette.text_primary, 0.24)};
}}

QPushButton:pressed {{
    background-color: {surface_pressed};
}}

QPushButton:disabled {{
    background-color: {_rgba(palette.bg_elevated, 0.45)};
    color: {_rgba(palette.text_secondary, 0.55)};
    border-color: {_rgba(palette.text_primary, 0.06)};
}}

QPushButton[primary="true"], QPushButton#PrimaryButton {{
    background-color: {palette.accent};
    color: {accent_text};
    border: 1px solid {palette.accent};
    font-weight: 700;
}}

QPushButton[primary="true"]:hover, QPushButton#PrimaryButton:hover {{
    background-color: {accent_hover};
    border-color: {accent_hover};
}}

QPushButton[primary="true"]:pressed, QPushButton#PrimaryButton:pressed {{
    background-color: {accent_pressed};
    border-color: {accent_pressed};
}}

QPushButton[primary="true"]:disabled, QPushButton#PrimaryButton:disabled {{
    background-color: {_rgba(palette.accent, 0.35)};
    color: {_rgba(accent_text, 0.65)};
    border-color: transparent;
}}

QPushButton[tonal="true"] {{
    background-color: {pill_checked_bg};
    color: {palette.accent};
    border: 1px solid {_rgba(palette.accent, 0.42)};
    font-weight: 600;
}}

QPushButton[tonal="true"]:hover {{
    background-color: {_rgba(_blend_hex(palette.accent_soft, palette.accent, 0.16), 0.96)};
    border-color: {strong_border};
}}

QPushButton[ghost="true"] {{
    background-color: transparent;
    color: {palette.text_secondary};
    border: 1px solid transparent;
}}

QPushButton[ghost="true"]:hover {{
    background-color: {_rgba(palette.text_primary, 0.07)};
    color: {palette.text_primary};
}}

QPushButton[danger="true"] {{
    background-color: {danger_bg};
    color: {danger_text};
    border: 1px solid {danger_border};
    font-weight: 600;
}}

QPushButton[danger="true"]:hover {{
    background-color: #4D1D2C;
    border-color: #E86A82;
}}

QPushButton[pill="true"] {{
    background-color: {input_bg};
    color: {palette.text_secondary};
    border: 1px solid {subtle_border};
    border-radius: 11px;
    padding: 6px 12px;
    font-weight: 500;
}}

QPushButton[pill="true"]:hover {{
    color: {palette.text_primary};
    border-color: {_rgba(palette.accent, 0.40)};
}}

QPushButton[pill="true"]:checked {{
    background-color: {pill_checked_bg};
    color: {palette.accent};
    border: 1px solid {_rgba(palette.accent, 0.78)};
    font-weight: 700;
}}

QPushButton#ColorSwatch, QPushButton[color_swatch="true"] {{
    min-width: 30px;
    max-width: 38px;
    min-height: 26px;
    max-height: 28px;
    border-radius: 7px;
    border: 1.5px solid {_rgba(palette.text_primary, 0.45)};
    padding: 0px;
}}

QPushButton#ColorSwatch:hover, QPushButton[color_swatch="true"]:hover {{
    border: 2px solid {palette.accent};
}}

QPushButton#ColorSwatch:disabled, QPushButton[color_swatch="true"]:disabled {{
    border: 1px solid {_rgba(palette.text_primary, 0.16)};
}}

QToolButton {{
    background-color: transparent;
    color: {palette.text_primary};
    border: 1px solid transparent;
    border-radius: 9px;
    padding: 5px 8px;
}}

QToolButton:hover {{
    background-color: {_rgba(palette.text_primary, 0.08)};
}}

QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox, QFontComboBox {{
    background-color: {input_bg};
    color: {palette.text_primary};
    border: 1px solid {subtle_border};
    border-radius: 10px;
    padding: 6px 10px;
    min-height: 20px;
}}

QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus,
QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QFontComboBox:focus {{
    border-color: {palette.accent};
}}

QLineEdit#SettingsFilter {{
    background-color: {input_bg};
    color: {palette.text_primary};
    border: 1px solid {_rgba(palette.accent, 0.34)};
    border-radius: 14px;
    padding: 4px 12px;
    min-height: 22px;
}}

QLineEdit#SettingsFilter:focus {{
    border: 1.5px solid {palette.accent};
    background-color: {_rgba(_blend_hex(palette.bg_primary, palette.bg_surface, 0.35), 0.96)};
}}

QLineEdit:disabled, QPlainTextEdit:disabled, QComboBox:disabled, QSpinBox:disabled {{
    color: {_rgba(palette.text_secondary, 0.55)};
    border-color: {_rgba(palette.text_primary, 0.06)};
}}

QComboBox::drop-down, QFontComboBox::drop-down {{
    border: none;
    width: 24px;
}}

QComboBox QAbstractItemView, QFontComboBox QAbstractItemView {{
    background-color: {palette.bg_surface};
    color: {palette.text_primary};
    border: 1px solid {palette.border};
    border-radius: 10px;
    padding: 4px;
    outline: none;
    selection-background-color: {pill_checked_bg};
    selection-color: {palette.accent};
}}

QSpinBox::up-button, QSpinBox::down-button,
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{
    background: transparent;
    border: none;
    width: 18px;
}}

QCheckBox, QRadioButton {{
    spacing: 8px;
    color: {palette.text_primary};
    background: transparent;
}}

QCheckBox::indicator {{
    width: 17px;
    height: 17px;
    border-radius: 5px;
    border: 1px solid {_rgba(palette.text_secondary, 0.55)};
    background-color: {input_bg};
}}

QCheckBox::indicator:hover {{
    border-color: {palette.accent};
}}

QCheckBox::indicator:checked {{
    background-color: {palette.accent};
    border-color: {palette.accent};
    {check_image_rule}
}}

QCheckBox::indicator:checked:disabled {{
    background-color: {_rgba(palette.accent, 0.45)};
    border-color: {_rgba(palette.accent, 0.45)};
    {check_image_rule}
}}

QRadioButton::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 8px;
    border: 1px solid {_rgba(palette.text_secondary, 0.55)};
    background-color: {input_bg};
}}

QRadioButton::indicator:checked {{
    background-color: {palette.accent};
    border: 3px solid {palette.bg_surface};
}}

QSlider::groove:horizontal {{
    height: 6px;
    background-color: {_rgba(palette.text_primary, 0.16)};
    border-radius: 3px;
}}

QSlider::sub-page:horizontal {{
    background-color: {palette.accent};
    border-radius: 3px;
}}

QSlider::add-page:horizontal {{
    background-color: {_rgba(palette.text_primary, 0.14)};
    border-radius: 3px;
}}

QSlider::handle:horizontal {{
    width: 16px;
    height: 16px;
    margin: -5px 0;
    border-radius: 8px;
    background-color: {palette.text_primary};
    border: 2px solid {palette.accent};
}}

QSlider::handle:horizontal:hover {{
    background-color: {palette.accent};
    border-color: {palette.text_primary};
}}

QTabWidget::pane {{
    border: 1px solid {subtle_border};
    border-radius: 14px;
    background-color: {card_bg};
    padding: 8px;
    top: -1px;
}}

QTabBar::tab {{
    background-color: transparent;
    color: {palette.text_secondary};
    border: none;
    border-bottom: 2px solid transparent;
    border-top-left-radius: 9px;
    border-top-right-radius: 9px;
    padding: 8px 16px;
    margin-right: 4px;
    margin-bottom: 2px;
    font-weight: 500;
}}

QTabBar::tab:hover {{
    color: {palette.text_primary};
    background-color: {_rgba(palette.text_primary, 0.07)};
}}

QTabBar::tab:selected {{
    background-color: {_rgba(palette.accent, 0.14)};
    color: {palette.text_primary};
    border-bottom: 2.5px solid {palette.accent};
    font-weight: 700;
}}

QTableWidget, QTableView {{
    background-color: {input_bg};
    alternate-background-color: {_rgba(palette.bg_surface, 0.65)};
    color: {palette.text_primary};
    border: 1px solid {subtle_border};
    border-radius: 10px;
    gridline-color: {_rgba(palette.text_primary, 0.10)};
    selection-background-color: {pill_checked_bg};
    selection-color: {palette.accent};
}}

QHeaderView::section {{
    background-color: {palette.bg_elevated};
    color: {palette.text_secondary};
    border: none;
    border-bottom: 1px solid {subtle_border};
    border-right: 1px solid {_rgba(palette.text_primary, 0.08)};
    padding: 5px 8px;
    font-weight: 600;
    font-size: 12px;
}}

QListWidget, QTreeWidget {{
    background-color: {input_bg};
    border: 1px solid {subtle_border};
    border-radius: 12px;
    padding: 4px;
    outline: none;
}}

QListWidget::item, QTreeWidget::item {{
    padding: 8px 10px;
    border-radius: 8px;
    margin: 2px 0;
}}

QListWidget::item:hover, QTreeWidget::item:hover {{
    background-color: {_rgba(palette.text_primary, 0.06)};
}}

QListWidget::item:selected, QTreeWidget::item:selected {{
    background-color: {pill_checked_bg};
    color: {palette.accent};
}}

QListWidget::indicator, QTreeWidget::indicator {{
    width: 17px;
    height: 17px;
    border-radius: 5px;
    border: 1.2px solid {_rgba(palette.text_secondary, 0.72)};
    background-color: {input_bg};
}}

QListWidget::indicator:hover, QTreeWidget::indicator:hover {{
    border-color: {palette.accent};
}}

QListWidget::indicator:checked, QTreeWidget::indicator:checked {{
    background-color: {palette.accent};
    border-color: {palette.accent};
    {check_image_rule}
}}

QListWidget::indicator:disabled, QTreeWidget::indicator:disabled {{
    border-color: {_rgba(palette.text_secondary, 0.28)};
    background-color: {_rgba(input_bg, 0.50)};
}}

QListWidget::indicator:checked:disabled, QTreeWidget::indicator:checked:disabled {{
    background-color: {_rgba(palette.accent, 0.42)};
    border-color: {_rgba(palette.accent, 0.42)};
    {check_image_rule}
}}

QGroupBox {{
    border: 1px solid {subtle_border};
    border-radius: 14px;
    margin-top: 14px;
    padding: 12px 10px 10px 10px;
    font-weight: 600;
    color: {palette.text_primary};
}}

QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    padding: 0 8px;
    left: 10px;
    color: {palette.accent};
}}

QProgressBar {{
    background-color: {input_bg};
    border: 1px solid {subtle_border};
    border-radius: 6px;
    text-align: center;
    min-height: 10px;
    color: {palette.text_primary};
    font-size: 11px;
}}

QProgressBar::chunk {{
    background-color: {palette.accent};
    border-radius: 5px;
}}

QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 2px 1px;
}}

QScrollBar::handle:vertical {{
    background-color: {scroll_handle};
    border-radius: 4px;
    min-height: 28px;
}}

QScrollBar::handle:vertical:hover {{
    background-color: {scroll_handle_hover};
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: transparent;
    height: 0px;
}}

QScrollBar:horizontal {{
    background: transparent;
    height: 8px;
    margin: 1px 2px;
}}

QScrollBar::handle:horizontal {{
    background-color: {scroll_handle};
    border-radius: 4px;
    min-width: 28px;
}}

QScrollBar::handle:horizontal:hover {{
    background-color: {scroll_handle_hover};
}}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    background: transparent;
    width: 0px;
}}

QMenu {{
    background-color: {palette.bg_surface};
    color: {palette.text_primary};
    border: 1px solid {palette.border};
    border-radius: 12px;
    padding: 6px;
}}

QMenu::item {{
    padding: 7px 20px 7px 14px;
    border-radius: 8px;
}}

QMenu::item:selected {{
    background-color: {pill_checked_bg};
    color: {palette.accent};
}}

QMenu::separator {{
    height: 1px;
    background-color: {subtle_border};
    margin: 5px 8px;
}}

QToolTip {{
    background-color: {tooltip_bg};
    color: {palette.text_primary};
    border: 1px solid {palette.border};
    border-radius: 8px;
    padding: 6px 10px;
    font-size: 12px;
}}
"""


def _draw_vector_octagram_pixmap(size: int = 64, palette: ThemePalette | None = None) -> QPixmap:
    """Fallback vector Octagram (八芒星) emblem rendered via QPainter when asset file is missing."""
    pal = palette or THEME_PRESETS[DEFAULT_THEME_ID]
    px = max(16, int(size))
    pixmap = QPixmap(px, px)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    margin = max(1.0, px * 0.045)
    rect = QRectF(margin, margin, px - margin * 2.0, px - margin * 2.0)
    radius = px * 0.24

    # Dark-glass squircle chassis
    bg_grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
    bg_grad.setColorAt(0.0, QColor(pal.bg_elevated))
    bg_grad.setColorAt(0.55, QColor(pal.bg_surface))
    bg_grad.setColorAt(1.0, QColor(pal.bg_primary))

    chassis_path = QPainterPath()
    chassis_path.addRoundedRect(rect, radius, radius)
    painter.fillPath(chassis_path, bg_grad)

    # Ambient halo behind star
    cx = px * 0.5
    cy = px * 0.5
    halo = QRadialGradient(QPointF(cx, cy), px * 0.42)
    accent_color = QColor(pal.accent)
    halo_inner = QColor(accent_color)
    halo_inner.setAlpha(96)
    halo_outer = QColor(accent_color)
    halo_outer.setAlpha(0)
    halo.setColorAt(0.0, halo_inner)
    halo.setColorAt(1.0, halo_outer)
    painter.save()
    painter.setClipPath(chassis_path)
    painter.fillRect(rect, halo)
    painter.restore()

    # Subtle luminous rim
    rim_color = QColor(pal.accent)
    rim_color.setAlpha(135)
    painter.setPen(QPen(rim_color, max(1.0, px * 0.028)))
    painter.drawPath(chassis_path)

    # 8-pointed Octagram (alternating cardinal & diagonal peaks)
    outer_r = px * 0.34
    mid_r = px * 0.275
    inner_r = px * 0.125
    pts: list[QPointF] = []
    for i in range(16):
        angle = -math.pi / 2.0 + i * (math.pi / 8.0)
        if i % 2 == 1:
            r = inner_r
        elif i % 4 == 0:
            r = outer_r
        else:
            r = mid_r
        pts.append(QPointF(cx + math.cos(angle) * r, cy + math.sin(angle) * r))

    star_poly = QPolygonF(pts)
    star_grad = QLinearGradient(QPointF(cx, cy - outer_r), QPointF(cx, cy + outer_r))
    star_grad.setColorAt(0.0, QColor(pal.lyric_primary))
    star_grad.setColorAt(0.55, QColor(pal.lyric_highlight))
    star_grad.setColorAt(1.0, QColor(pal.accent))

    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(star_grad)
    painter.drawPolygon(star_poly)

    # Crisp subtle star outline
    edge_color = QColor(pal.lyric_primary)
    edge_color.setAlpha(190)
    painter.setPen(QPen(edge_color, max(0.75, px * 0.015), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPolygon(star_poly)

    # Inner bright core sparkle
    core_r = px * 0.055
    core_color = QColor(pal.bg_primary)
    core_color.setAlpha(165)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(core_color)
    painter.drawEllipse(QPointF(cx, cy), core_r * 1.15, core_r * 1.15)
    painter.setBrush(QColor(pal.lyric_primary))
    painter.drawEllipse(QPointF(cx, cy), core_r * 0.62, core_r * 0.62)

    painter.end()
    return pixmap


def load_octagram_logo_pixmap(
    size: int = 64,
    rounded: bool = True,
    palette: ThemePalette | None = None,
) -> QPixmap:
    """Load the original bundled `app_logo_256.png` Octagram artwork at `size` px.

    Falls back cleanly to the vector Octagram drawing only if the asset file is missing.
    """
    px = max(16, int(size))
    raw_bytes = _read_asset_bytes("app_logo_256.png") or _read_asset_bytes("default_cover.jpg")
    src = QPixmap()
    if not raw_bytes or not src.loadFromData(raw_bytes) or src.isNull():
        return _draw_vector_octagram_pixmap(px, palette)

    scaled = src.scaled(
        px,
        px,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    if scaled.width() != px or scaled.height() != px:
        sx = max(0, (scaled.width() - px) // 2)
        sy = max(0, (scaled.height() - px) // 2)
        scaled = scaled.copy(sx, sy, px, px)

    if not rounded:
        return scaled

    out = QPixmap(px, px)
    out.fill(Qt.GlobalColor.transparent)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    inset = 0.75 if px >= 32 else 0.5
    rect = QRectF(inset, inset, px - inset * 2.0, px - inset * 2.0)
    radius = px * 0.22
    clip = QPainterPath()
    clip.addRoundedRect(rect, radius, radius)

    painter.save()
    painter.setClipPath(clip)
    painter.drawPixmap(0, 0, scaled)
    painter.restore()

    if px >= 24:
        pal = palette or THEME_PRESETS[DEFAULT_THEME_ID]
        rim = QColor(pal.accent)
        rim.setAlpha(112)
        painter.setPen(QPen(rim, max(1.0, px * 0.022)))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(clip)

    painter.end()
    return out


def build_octagram_pixmap(size: int = 64, palette: ThemePalette | None = None) -> QPixmap:
    """Return the Octagram app emblem, preferring the original bundled artwork with vector fallback."""
    return load_octagram_logo_pixmap(size=size, rounded=True, palette=palette)


def build_octagram_icon(size: int = 64, palette: ThemePalette | None = None) -> QIcon:
    """Build a multi-resolution QIcon for window titlebars and system trays."""
    icon = QIcon()
    target = max(16, int(size))
    sizes = sorted({16, 24, 32, 48, 64, 128, target})
    for s in sizes:
        icon.addPixmap(build_octagram_pixmap(s, palette))
    return icon
