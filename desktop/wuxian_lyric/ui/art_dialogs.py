"""Legacy v2.1.1 artistic teleprompter dialogs & live preview widgets in clean PySide6."""

from __future__ import annotations

import colorsys
import copy
import html
import math
import random
from pathlib import Path
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QFontMetricsF,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFontComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..config import ConfigManager
from ..lyric_text import _is_non_scalable_font_family
from ..models import EntranceStyle, ThemePalette, TrackInfo
from .theme import (
    DEFAULT_THEME_ID,
    THEME_PRESETS,
    build_app_stylesheet,
    build_octagram_icon,
)

LINE_SIZE_MIN_PT = 10
LINE_SIZE_MAX_PT = 120
CHAR_SIZE_MIN_PT = 10
CHAR_SIZE_MAX_PT = 160

RANDOM_COLOR_SCOPES: tuple[tuple[str, str], ...] = (
    ("warm", "暖色系（红 / 橙 / 金 / 玫粉）"),
    ("cool", "冷色系（青 / 蓝 / 冰紫 / 靛）"),
    ("vivid", "鲜明彩调（高饱和明亮）"),
    ("preset", "主题预设色板"),
    ("hue_band", "指定色相带（主色相 ± 跨度）"),
    ("custom_hsv", "自定义 HSV 范围"),
    ("full", "完全随机"),
)

_PRESET_COLOR_POOL: tuple[str, ...] = (
    "#FAF3F8",
    "#E6A9CC",
    "#F4A9C7",
    "#8AB4F8",
    "#64E1E8",
    "#F0B86E",
    "#E8647C",
    "#FFF5D6",
    "#C8B6FF",
    "#8CF0BE",
    "#FFD58F",
    "#FF9EBB",
)


def _clamp_int(val: Any, lo: int, hi: int, default: int) -> int:
    try:
        return max(lo, min(hi, int(round(float(val)))))
    except (TypeError, ValueError):
        return default


def _clamp_float(val: Any, lo: float, hi: float, default: float) -> float:
    try:
        f = float(val)
        return max(lo, min(hi, f)) if math.isfinite(f) else default
    except (TypeError, ValueError):
        return default


def _valid_hex(color_str: Any, fallback: str) -> str:
    raw = str(color_str or "").strip()
    if raw:
        c = QColor(raw)
        if c.isValid():
            return c.name().upper()
    return fallback


def _qt6_font_weight(legacy_weight: int, bold: bool = False) -> int:
    """Map legacy Qt5 weight (1..99, default 50) smoothly onto Qt6 weight (100..900)."""
    w = max(1, min(99, int(legacy_weight)))
    qt6_w = max(100, min(900, int(round(100 + (w - 1) * (800.0 / 98.0)))))
    if bold:
        qt6_w = max(700, qt6_w)
    return qt6_w


def _set_swatch_style(button: QPushButton, color_hex: str) -> None:
    clean = _valid_hex(color_hex, "#FAF5FA")
    button.setProperty("color_swatch", True)
    button.setProperty("swatch_color", clean)
    button.setToolTip(clean)
    button.setStyleSheet(
        f"QPushButton {{ background-color: {clean}; border: 1.5px solid rgba(255,255,255,0.48); border-radius: 7px; }}"
        f"QPushButton:hover {{ border: 2px solid #FFFFFF; }}"
    )


def _hsv_to_hex(h_deg: float, s_pct: float, v_pct: float) -> str:
    h = (float(h_deg) % 360.0) / 360.0
    s = max(0.0, min(1.0, float(s_pct) / 100.0))
    v = max(0.0, min(1.0, float(v_pct) / 100.0))
    r, g, b = colorsys.hsv_to_rgb(h, s, v)
    return f"#{round(r * 255):02X}{round(g * 255):02X}{round(b * 255):02X}"


def sample_random_colors(color_cfg: dict[str, Any] | None, count: int = 8) -> list[str]:
    """Pure-Python HSV random color sampler supporting all 7 legacy scopes."""
    cfg = color_cfg if isinstance(color_cfg, dict) else {}
    scope = str(cfg.get("scope") or "warm").strip().lower()
    strict_full = bool(cfg.get("strict_full", False))
    n = max(1, min(32, int(count)))
    rng = random.Random()
    out: list[str] = []

    hue_base = _clamp_int(cfg.get("hue_base", 210), 0, 359, 210)
    hue_span = _clamp_int(cfg.get("hue_span", 20), 5, 180, 20)
    raw_h = cfg.get("custom_hue") or [0, 359]
    raw_s = cfg.get("custom_sat") or [10, 100]
    raw_v = cfg.get("custom_val") or [55, 100]
    h_lo, h_hi = sorted((_clamp_int(raw_h[0], 0, 359, 0), _clamp_int(raw_h[1], 0, 359, 359))) if len(raw_h) >= 2 else (0, 359)
    s_lo, s_hi = sorted((_clamp_int(raw_s[0], 0, 100, 10), _clamp_int(raw_s[1], 0, 100, 100))) if len(raw_s) >= 2 else (10, 100)
    v_lo, v_hi = sorted((_clamp_int(raw_v[0], 0, 100, 55), _clamp_int(raw_v[1], 0, 100, 100))) if len(raw_v) >= 2 else (55, 100)

    for _ in range(n):
        if scope == "preset":
            out.append(rng.choice(_PRESET_COLOR_POOL))
        elif scope == "warm":
            h = rng.choice([rng.uniform(330, 360), rng.uniform(0, 52)]) % 360.0
            out.append(_hsv_to_hex(h, rng.uniform(36, 78), rng.uniform(82, 100)))
        elif scope == "cool":
            h = rng.uniform(172, 286)
            out.append(_hsv_to_hex(h, rng.uniform(34, 76), rng.uniform(80, 100)))
        elif scope == "vivid":
            h = rng.uniform(0, 360)
            out.append(_hsv_to_hex(h, rng.uniform(65, 96), rng.uniform(85, 100)))
        elif scope == "hue_band":
            h = (hue_base + rng.uniform(-hue_span, hue_span)) % 360.0
            out.append(_hsv_to_hex(h, rng.uniform(42, 84), rng.uniform(82, 100)))
        elif scope == "custom_hsv":
            out.append(_hsv_to_hex(rng.uniform(h_lo, h_hi), rng.uniform(s_lo, s_hi), rng.uniform(v_lo, v_hi)))
        elif scope == "full":
            if strict_full:
                out.append(_hsv_to_hex(rng.uniform(0, 360), rng.uniform(0, 100), rng.uniform(0, 100)))
            else:
                out.append(_hsv_to_hex(rng.uniform(0, 360), rng.uniform(15, 92), rng.uniform(62, 100)))
        else:
            h = rng.uniform(0, 360)
            out.append(_hsv_to_hex(h, rng.uniform(35, 78), rng.uniform(82, 100)))
    return out


def _pick_preview_char_sizes(
    text: str,
    lo_pt: int,
    hi_pt: int,
    mode: str,
    seed: int,
    avoid_adjacent_equal: bool,
) -> list[int]:
    """Deterministic per-character font size generator for live typography preview."""
    lo, hi = sorted((max(CHAR_SIZE_MIN_PT, int(lo_pt)), min(CHAR_SIZE_MAX_PT, int(hi_pt))))
    if not text:
        return []
    if lo == hi:
        return [lo] * len(text)
    rng = random.Random(int(seed))
    sizes: list[int] = []
    phase = rng.uniform(0.0, math.tau)
    freq = rng.uniform(0.65, 1.25)
    prev = -1
    for i, ch in enumerate(text):
        if ch.isspace():
            sizes.append(round((lo + hi) * 0.5))
            continue
        if mode == "wave":
            wave = 0.5 + 0.5 * math.sin(phase + i * freq)
            jitter = rng.uniform(-0.14, 0.14)
            t = max(0.0, min(1.0, wave + jitter))
            val = round(lo + t * (hi - lo))
        else:
            val = rng.randint(lo, hi)
        if avoid_adjacent_equal and val == prev and hi > lo:
            step = max(2, (hi - lo) // 5)
            cand = val + step if val + step <= hi else val - step
            val = max(lo, min(hi, cand))
            if val == prev:
                val = hi if prev != hi else lo
        sizes.append(val)
        prev = val
    return sizes


def _apply_art_dialog_chrome(dialog: QDialog, palette: ThemePalette | None, title: str) -> ThemePalette:
    pal = palette or THEME_PRESETS[DEFAULT_THEME_ID]
    dialog.setWindowTitle(title)
    dialog.setWindowIcon(build_octagram_icon(48, pal))
    dialog.setStyleSheet(build_app_stylesheet(pal))
    return pal


# ---------------------------------------------------------------------------
# 1. ArtPreviewStageWidget (Live artistic teleprompter preview stage)
# ---------------------------------------------------------------------------


class ArtPreviewStageWidget(QFrame):
    """Compact live preview stage rendering sample bilingual lyrics with actual teleprompter styling."""

    def __init__(
        self,
        palette: ThemePalette | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("SubCard")
        self.setProperty("subcard", True)
        self._palette = palette or THEME_PRESETS[DEFAULT_THEME_ID]
        self._cfg: dict[str, Any] = {}
        self._primary_text = "流光沿着旋律轻轻淌过"
        self._secondary_text = "Luminous phrases drift gently"
        self.setMinimumHeight(106)
        self.setMaximumHeight(132)

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.update()

    def set_sample_text(self, primary: str, secondary: str = "") -> None:
        self._primary_text = str(primary or "流光沿着旋律轻轻淌过")
        self._secondary_text = str(secondary or "")
        self.update()

    def update_preview(self, tp_cfg: dict[str, Any], palette: ThemePalette | None = None) -> None:
        if palette is not None:
            self._palette = palette
        self._cfg = dict(tp_cfg or {})
        self.update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        pal = self._palette
        cfg = self._cfg
        rect = QRectF(self.rect()).adjusted(2.0, 2.0, -2.0, -2.0)

        # Atmospheric dark stage gradient
        bg = QLinearGradient(rect.topLeft(), rect.bottomRight())
        bg.setColorAt(0.0, QColor("#120A1B"))
        bg.setColorAt(0.55, QColor(pal.bg_primary))
        bg.setColorAt(1.0, QColor("#1A1024"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(bg)
        painter.drawRoundedRect(rect, 9.0, 9.0)

        # Resolve typography & color properties
        family = str(cfg.get("font_family") or "").strip()
        raw_size = _clamp_int(cfg.get("base_font_size", 46), 14, 140, 46)
        # Scale proportionally to fit cleanly inside the 110px stage
        stage_px = max(17.0, min(32.0, 14.0 + (raw_size - 18.0) * 0.24))
        bold = bool(cfg.get("font_bold", False))
        italic = bool(cfg.get("font_italic", False))
        weight = _qt6_font_weight(_clamp_int(cfg.get("font_weight", 50), 1, 99, 50), bold=bold)
        letter_spacing = _clamp_float(cfg.get("letter_spacing", 2), -4.0, 40.0, 2.0) * 0.45
        opacity = _clamp_int(cfg.get("lyric_opacity", 100), 10, 100, 100) / 100.0

        text_color = QColor(_valid_hex(cfg.get("text_color"), pal.lyric_primary))
        glow_enabled = bool(cfg.get("glow_enabled", True))
        glow_color = QColor(_valid_hex(cfg.get("glow_color"), pal.lyric_glow))
        glow_alpha = _clamp_int(cfg.get("glow_alpha", 42), 0, 100, 42) / 100.0
        stroke_enabled = bool(cfg.get("stroke_enabled", False))
        stroke_color = QColor(_valid_hex(cfg.get("stroke_color"), "#261A30"))
        stroke_width = _clamp_float(cfg.get("stroke_width", 2.0), 0.0, 10.0, 2.0)
        shadow_enabled = bool(cfg.get("shadow_enabled", True))
        shadow_color = QColor(_valid_hex(cfg.get("shadow_color"), "#000000"))

        tilt_deg = 0.0
        if bool(cfg.get("tilt_enabled", True)):
            a_min = _clamp_float(cfg.get("angle_min", -_clamp_float(cfg.get("tilt_max_deg", 11.0), 0.0, 90.0, 11.0)), -90.0, 90.0, -11.0)
            a_max = _clamp_float(cfg.get("angle_max", _clamp_float(cfg.get("tilt_max_deg", 11.0), 0.0, 90.0, 11.0)), -90.0, 90.0, 11.0)
            mid = (a_min + a_max) * 0.5
            sample_angle = mid if abs(mid) > 0.5 else min(5.0, max(-5.0, (a_max - a_min) * 0.12))
            tilt_deg = max(-6.5, min(6.5, sample_angle))

        font = QFont(family) if family else QFont(self.font())
        font.setPixelSize(round(stage_px))
        font.setWeight(QFont.Weight(weight))
        font.setItalic(italic)
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, letter_spacing)

        # Ensure primary line fits horizontally within stage
        fm = QFontMetricsF(font)
        max_w = max(80.0, rect.width() - 32.0)
        text_w = fm.horizontalAdvance(self._primary_text)
        if text_w > max_w and text_w > 1.0:
            scale = max(0.55, max_w / text_w)
            font.setPixelSize(max(13, round(stage_px * scale)))
            fm = QFontMetricsF(font)
            text_w = fm.horizontalAdvance(self._primary_text)

        painter.save()
        painter.setClipRect(rect.adjusted(4.0, 4.0, -4.0, -4.0))
        painter.setOpacity(opacity)
        cx = rect.center().x()
        cy = rect.center().y() - (7.0 if self._secondary_text else 0.0)
        painter.translate(cx, cy)
        if abs(tilt_deg) > 0.05:
            painter.rotate(tilt_deg)

        baseline_x = -text_w * 0.5
        baseline_y = (fm.ascent() - fm.descent()) * 0.5

        path = QPainterPath()
        path.addText(QPointF(baseline_x, baseline_y), font, self._primary_text)

        # Glow layers
        if glow_enabled and glow_alpha > 0.01:
            for mult, alpha_scale in ((3.2, 0.16), (1.9, 0.28)):
                gc = QColor(glow_color)
                gc.setAlphaF(min(1.0, glow_alpha * alpha_scale * 1.8))
                pen = QPen(gc, max(2.0, mult * 2.2), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPath(path)

        # Drop shadow
        if shadow_enabled:
            sc = QColor(shadow_color)
            sc.setAlpha(185)
            painter.save()
            painter.translate(2.0, 2.5)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(sc)
            painter.drawPath(path)
            painter.restore()

        # Stroke outline
        if stroke_enabled and stroke_width > 0.05:
            pen = QPen(
                stroke_color,
                max(0.8, min(6.0, stroke_width * 1.15)),
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin,
            )
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)

        # Primary fill
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(text_color)
        painter.drawPath(path)

        # Optional secondary translation preview
        if self._secondary_text:
            sub_scale = _clamp_int(cfg.get("translation_scale_pct", 74), 45, 100, 74) / 100.0
            sub_font = QFont(font)
            sub_font.setPixelSize(max(10, min(16, round(font.pixelSize() * sub_scale * 0.72))))
            sub_font.setBold(False)
            sub_fm = QFontMetricsF(sub_font)
            sub_w = sub_fm.horizontalAdvance(self._secondary_text)
            sub_y = baseline_y + fm.descent() + sub_fm.ascent() + 5.0
            sub_col = QColor(text_color)
            sub_col.setAlpha(205)
            painter.setFont(sub_font)
            painter.setPen(sub_col)
            painter.drawText(QPointF(-sub_w * 0.5, sub_y), self._secondary_text)

        painter.restore()
        painter.end()


# ---------------------------------------------------------------------------
# 2. TypographyHierarchyDialog (Legacy 3-layer 字幕字号层级 dialog)
# ---------------------------------------------------------------------------


class TypographyHierarchyDialog(QDialog):
    """3-layer typography hierarchy dialog (① Base -> ② Per-Line Random -> ③ Per-Char Random)."""

    settings_applied = Signal()
    reroll_requested = Signal()

    def __init__(
        self,
        config: ConfigManager,
        palette: ThemePalette | None = None,
        *,
        current_track_key: str = "",
        lyric_lines: list[tuple[int, str]] | None = None,
        initial_tab: int = 0,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._config = config
        self._track_key = str(current_track_key or "").strip()
        self._lyric_lines = list(lyric_lines or [])
        self._palette = _apply_art_dialog_chrome(self, palette, "字幕字号层级 · 3 层排版")
        self.resize(800, 650)
        self.setMinimumSize(680, 520)

        self._current_seed: int = _clamp_int(
            self._config.get("overlays", "teleprompter", "typography_seed", default=0),
            0,
            0x7FFFFFFF,
            0,
        )

        self._build_ui()
        self._load_from_config()
        self._tabs.setCurrentIndex(max(0, min(1, int(initial_tab))))
        self._refresh_state()

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.setStyleSheet(build_app_stylesheet(palette))

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        # Top 3-card chain indicator
        chain_row = QHBoxLayout()
        chain_row.setSpacing(8)
        self._chain_cards: list[QFrame] = []
        self._chain_labels: list[QLabel] = []
        for idx, title in enumerate(("① 基础字号", "② 每行随机", "③ 每字随机")):
            if idx > 0:
                arrow = QLabel("›")
                arrow.setProperty("accent", True)
                arrow.setAlignment(Qt.AlignmentFlag.AlignCenter)
                chain_row.addWidget(arrow)
            card = QFrame()
            card.setObjectName("SubCard")
            card.setProperty("subcard", True)
            c_lay = QVBoxLayout(card)
            c_lay.setContentsMargins(12, 8, 12, 8)
            c_lay.setSpacing(3)
            t_lbl = QLabel(title)
            t_lbl.setProperty("subheading", True)
            v_lbl = QLabel("—")
            v_lbl.setProperty("muted", True)
            v_lbl.setWordWrap(True)
            c_lay.addWidget(t_lbl)
            c_lay.addWidget(v_lbl)
            self._chain_cards.append(card)
            self._chain_labels.append(v_lbl)
            chain_row.addWidget(card, 1)
        root.addLayout(chain_row)

        # Two tabs
        self._tabs = QTabWidget(self)
        self._tabs.addTab(self._build_line_tab(), "每行随机字号")
        self._tabs.addTab(self._build_char_tab(), "每字随机字号")
        root.addWidget(self._tabs, 1)

        # Bottom action row
        footer = QHBoxLayout()
        footer.setSpacing(10)
        reset_btn = QPushButton("恢复默认")
        reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reset_btn.clicked.connect(self._reset_defaults)
        footer.addWidget(reset_btn)
        footer.addStretch(1)

        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        footer.addWidget(cancel_btn)

        save_btn = QPushButton("✦ 保存并应用")
        save_btn.setProperty("primary", True)
        save_btn.setMinimumWidth(120)
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.clicked.connect(self._save_and_accept)
        footer.addWidget(save_btn)
        root.addLayout(footer)

    def _build_line_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(10)

        r1 = QHBoxLayout()
        r1.setSpacing(10)
        self._line_on = QCheckBox("启用每行随机字号")
        self._line_mode = QComboBox()
        self._line_mode.addItem("相对幅度（跟随基础字号）", "relative")
        self._line_mode.addItem("绝对范围（指定 pt）", "absolute")
        self._line_dist = QComboBox()
        self._line_dist.addItem("均匀分布", "uniform")
        self._line_dist.addItem("偏居中分布", "center")
        r1.addWidget(self._line_on)
        r1.addWidget(QLabel("范围模式："))
        r1.addWidget(self._line_mode)
        r1.addWidget(QLabel("随机分布："))
        r1.addWidget(self._line_dist)
        r1.addStretch(1)
        lay.addLayout(r1)

        r2 = QHBoxLayout()
        r2.setSpacing(10)
        self._line_lo = QSpinBox()
        self._line_lo.setRange(LINE_SIZE_MIN_PT, LINE_SIZE_MAX_PT)
        self._line_lo.setSuffix(" pt")
        self._line_hi = QSpinBox()
        self._line_hi.setRange(LINE_SIZE_MIN_PT, LINE_SIZE_MAX_PT)
        self._line_hi.setSuffix(" pt")
        self._line_delta = QSpinBox()
        self._line_delta.setRange(0, 90)
        self._line_delta.setSuffix(" %")
        r2.addWidget(QLabel("绝对范围："))
        r2.addWidget(self._line_lo)
        r2.addWidget(QLabel("至"))
        r2.addWidget(self._line_hi)
        r2.addSpacing(12)
        r2.addWidget(QLabel("相对幅度："))
        r2.addWidget(self._line_delta)
        r2.addStretch(1)
        lay.addLayout(r2)

        hint = QLabel("本曲单行覆盖优先于全局范围；留空的行自动跟随全局每行范围。")
        hint.setProperty("muted", True)
        lay.addWidget(hint)

        self._table = QTableWidget(len(self._lyric_lines), 4)
        self._table.setHorizontalHeaderLabels(["行", "本曲歌词", "最小 pt", "最大 pt"])
        self._table.verticalHeader().setVisible(False)
        self._table.setAlternatingRowColors(True)
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self._table.setColumnWidth(0, 50)
        self._table.setColumnWidth(2, 86)
        self._table.setColumnWidth(3, 86)
        lay.addWidget(self._table, 1)

        if not self._lyric_lines:
            empty_lbl = QLabel("播放并加载有歌词的歌曲后，可在此逐行微调单行最小/最大字号。")
            empty_lbl.setProperty("muted", True)
            lay.addWidget(empty_lbl)

        bulk_row = QHBoxLayout()
        bulk_row.setSpacing(8)
        self._bulk_lo = QSpinBox()
        self._bulk_lo.setRange(LINE_SIZE_MIN_PT, LINE_SIZE_MAX_PT)
        self._bulk_lo.setSuffix(" pt")
        self._bulk_lo.setValue(18)
        self._bulk_hi = QSpinBox()
        self._bulk_hi.setRange(LINE_SIZE_MIN_PT, LINE_SIZE_MAX_PT)
        self._bulk_hi.setSuffix(" pt")
        self._bulk_hi.setValue(40)

        apply_sel_btn = QPushButton("应用到选中行")
        apply_sel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        apply_sel_btn.clicked.connect(lambda: self._apply_bulk_override(clear=False))

        clear_sel_btn = QPushButton("清除选中行")
        clear_sel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        clear_sel_btn.clicked.connect(lambda: self._apply_bulk_override(clear=True))

        reroll_btn = QPushButton("↻ 本曲重掷")
        reroll_btn.setProperty("tonal", True)
        reroll_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reroll_btn.clicked.connect(self._trigger_reroll)

        bulk_row.addWidget(QLabel("批量区间："))
        bulk_row.addWidget(self._bulk_lo)
        bulk_row.addWidget(QLabel("–"))
        bulk_row.addWidget(self._bulk_hi)
        bulk_row.addWidget(apply_sel_btn)
        bulk_row.addWidget(clear_sel_btn)
        bulk_row.addStretch(1)
        bulk_row.addWidget(reroll_btn)
        lay.addLayout(bulk_row)

        for sig in (
            self._line_on.toggled,
            self._line_mode.currentIndexChanged,
            self._line_dist.currentIndexChanged,
            self._line_lo.valueChanged,
            self._line_hi.valueChanged,
            self._line_delta.valueChanged,
            self._table.currentCellChanged,
        ):
            sig.connect(lambda *_a: self._refresh_state())
        return page

    def _build_char_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(10)

        r1 = QHBoxLayout()
        r1.setSpacing(10)
        self._char_on = QCheckBox("启用每字随机字号")
        self._char_scope = QComboBox()
        self._char_scope.addItem("跟随第 2 层行字号相对起伏（叠加）", "relative")
        self._char_scope.addItem("独立绝对范围（覆盖基础与每行）", "absolute")
        r1.addWidget(self._char_on)
        r1.addWidget(QLabel("字号关系："))
        r1.addWidget(self._char_scope, 1)
        lay.addLayout(r1)

        self._char_rel_box = QWidget()
        rel_lay = QHBoxLayout(self._char_rel_box)
        rel_lay.setContentsMargins(0, 0, 0, 0)
        rel_lay.setSpacing(8)
        self._char_delta = QSpinBox()
        self._char_delta.setRange(5, 80)
        self._char_delta.setSuffix(" %")
        rel_lay.addWidget(QLabel("相对起伏幅度："))
        rel_lay.addWidget(self._char_delta)
        rel_lay.addStretch(1)
        lay.addWidget(self._char_rel_box)

        self._char_abs_box = QWidget()
        abs_lay = QHBoxLayout(self._char_abs_box)
        abs_lay.setContentsMargins(0, 0, 0, 0)
        abs_lay.setSpacing(8)
        self._char_lo = QSpinBox()
        self._char_lo.setRange(CHAR_SIZE_MIN_PT, CHAR_SIZE_MAX_PT)
        self._char_lo.setSuffix(" pt")
        self._char_hi = QSpinBox()
        self._char_hi.setRange(CHAR_SIZE_MIN_PT, CHAR_SIZE_MAX_PT)
        self._char_hi.setSuffix(" pt")
        abs_lay.addWidget(QLabel("绝对范围："))
        abs_lay.addWidget(self._char_lo)
        abs_lay.addWidget(QLabel("至"))
        abs_lay.addWidget(self._char_hi)
        abs_lay.addStretch(1)
        lay.addWidget(self._char_abs_box)

        r3 = QHBoxLayout()
        r3.setSpacing(10)
        self._char_mode = QComboBox()
        self._char_mode.addItem("均匀随机", "uniform")
        self._char_mode.addItem("波形起伏", "wave")
        self._char_avoid = QCheckBox("尽量避开相邻同字号")
        reroll_btn = QPushButton("↻ 本曲重掷")
        reroll_btn.setProperty("tonal", True)
        reroll_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reroll_btn.clicked.connect(self._trigger_reroll)
        r3.addWidget(QLabel("随机模式："))
        r3.addWidget(self._char_mode)
        r3.addWidget(self._char_avoid)
        r3.addStretch(1)
        r3.addWidget(reroll_btn)
        lay.addLayout(r3)

        # Live editable rich-text preview box
        preview_card = QFrame()
        preview_card.setObjectName("SubCard")
        preview_card.setProperty("subcard", True)
        p_lay = QVBoxLayout(preview_card)
        p_lay.setContentsMargins(12, 10, 12, 10)
        p_lay.setSpacing(8)

        sample_row = QHBoxLayout()
        sample_row.addWidget(QLabel("实时预览词句："))
        self._sample_edit = QLineEdit("流言蜚语一把烧光")
        self._sample_edit.setMaxLength(32)
        self._sample_edit.setPlaceholderText("输入任意预览歌词")
        sample_row.addWidget(self._sample_edit, 1)
        p_lay.addLayout(sample_row)

        self._char_preview_lbl = QLabel()
        self._char_preview_lbl.setTextFormat(Qt.TextFormat.RichText)
        self._char_preview_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._char_preview_lbl.setWordWrap(True)
        self._char_preview_lbl.setMinimumHeight(110)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(self._char_preview_lbl)
        p_lay.addWidget(scroll, 1)

        self._char_detail_lbl = QLabel()
        self._char_detail_lbl.setProperty("muted", True)
        self._char_detail_lbl.setWordWrap(True)
        p_lay.addWidget(self._char_detail_lbl)
        lay.addWidget(preview_card, 1)

        for sig in (
            self._char_on.toggled,
            self._char_scope.currentIndexChanged,
            self._char_delta.valueChanged,
            self._char_lo.valueChanged,
            self._char_hi.valueChanged,
            self._char_mode.currentIndexChanged,
            self._char_avoid.toggled,
            self._sample_edit.textChanged,
        ):
            sig.connect(lambda *_a: self._refresh_state())
        return page

    def _select_combo(self, combo: QComboBox, data: str) -> None:
        idx = combo.findData(data)
        combo.setCurrentIndex(max(0, idx))

    def _load_from_config(self) -> None:
        tp = self._config.get("overlays", "teleprompter", default={}) or {}
        base_pt = _clamp_int(tp.get("base_font_size", 46), 14, 140, 46)

        self._line_on.setChecked(bool(tp.get("line_size_enabled", False)))
        self._select_combo(self._line_mode, str(tp.get("line_size_mode") or "relative"))
        self._select_combo(self._line_dist, str(tp.get("line_size_distribution") or "uniform"))
        self._line_lo.setValue(_clamp_int(tp.get("line_size_min_pt", 18), LINE_SIZE_MIN_PT, LINE_SIZE_MAX_PT, 18))
        self._line_hi.setValue(_clamp_int(tp.get("line_size_max_pt", 40), LINE_SIZE_MIN_PT, LINE_SIZE_MAX_PT, 40))
        self._line_delta.setValue(_clamp_int(tp.get("line_size_delta_pct", 25), 0, 90, 25))
        self._bulk_lo.setValue(self._line_lo.value())
        self._bulk_hi.setValue(self._line_hi.value())

        # Populate per-line override table for current track (supports list, dict, or scalar legacy formats)
        all_overrides = tp.get("line_size_overrides")
        track_overrides: dict[str, Any] = {}
        if isinstance(all_overrides, dict) and self._track_key:
            raw_ov = all_overrides.get(self._track_key)
            if isinstance(raw_ov, dict):
                track_overrides = raw_ov

        for row, (line_idx, lyric_text) in enumerate(self._lyric_lines):
            raw_entry = track_overrides.get(str(line_idx))
            lo_str, hi_str = self._parse_override_pair(raw_entry)
            for col, text_val in enumerate((str(line_idx + 1), lyric_text, lo_str, hi_str)):
                item = QTableWidgetItem(text_val)
                if col < 2:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                if col == 0:
                    item.setData(Qt.ItemDataRole.UserRole, line_idx)
                    item.setData(Qt.ItemDataRole.UserRole + 1, (lo_str, hi_str))
                self._table.setItem(row, col, item)

        self._char_on.setChecked(bool(tp.get("char_random_enabled", True)))
        self._select_combo(self._char_scope, str(tp.get("char_size_scope") or "absolute"))
        self._char_delta.setValue(_clamp_int(tp.get("char_size_delta_pct", 25), 5, 80, 25))
        c_min = _clamp_int(tp.get("char_size_min", 0), 0, CHAR_SIZE_MAX_PT, 0)
        c_max = _clamp_int(tp.get("char_size_max", 0), 0, CHAR_SIZE_MAX_PT, 0)
        if c_min <= 0 or c_max <= 0:
            c_min = max(CHAR_SIZE_MIN_PT, round(base_pt * 0.72))
            c_max = min(CHAR_SIZE_MAX_PT, round(base_pt * 1.24))
        self._char_lo.setValue(min(c_min, c_max))
        self._char_hi.setValue(max(c_min, c_max))
        self._select_combo(self._char_mode, str(tp.get("char_size_mode") or "uniform"))
        self._char_avoid.setChecked(bool(tp.get("char_avoid_adjacent_equal", True)))

    def _apply_bulk_override(self, *, clear: bool) -> None:
        sel = self._table.selectionModel()
        if sel is None:
            return
        vals = ("", "") if clear else tuple(str(v) for v in sorted((self._bulk_lo.value(), self._bulk_hi.value())))
        for model_idx in sel.selectedRows():
            r = model_idx.row()
            for col, v in ((2, vals[0]), (3, vals[1])):
                it = self._table.item(r, col)
                if it is None:
                    it = QTableWidgetItem(v)
                    self._table.setItem(r, col, it)
                else:
                    it.setText(v)
        self._refresh_state()

    def _trigger_reroll(self) -> None:
        new_seed = (int(self._current_seed) + 1) & 0x7FFFFFFF
        if new_seed == 0:
            new_seed = 1
        self._current_seed = new_seed
        self._config.set("overlays", "teleprompter", "typography_seed", new_seed, save=True)
        self._refresh_state()
        self.settings_applied.emit()

    def _refresh_state(self) -> None:
        base_pt = _clamp_int(self._config.get("overlays", "teleprompter", "base_font_size", default=46), 14, 140, 46)
        line_on = self._line_on.isChecked()
        line_abs = self._line_mode.currentData() == "absolute"
        self._line_lo.setEnabled(line_abs)
        self._line_hi.setEnabled(line_abs)
        self._line_delta.setEnabled(not line_abs)

        char_on = self._char_on.isChecked()
        char_abs = self._char_scope.currentData() == "absolute"
        self._char_rel_box.setVisible(not char_abs)
        self._char_abs_box.setVisible(char_abs)

        covered = char_on and char_abs
        l_lo, l_hi = sorted((self._line_lo.value(), self._line_hi.value()))
        c_lo, c_hi = sorted((self._char_lo.value(), self._char_hi.value()))

        self._chain_labels[0].setText(f"{base_pt} px" + (" · 已被 ③ 覆盖" if covered else " · 基准"))
        if covered:
            self._chain_labels[1].setText("已被 ③ 绝对范围接管")
        elif not line_on:
            self._chain_labels[1].setText("关闭（沿用基础字号）")
        elif line_abs:
            self._chain_labels[1].setText(f"绝对 {l_lo}–{l_hi} pt")
        else:
            self._chain_labels[1].setText(f"相对 ±{self._line_delta.value()}%")

        if not char_on:
            self._chain_labels[2].setText("关闭（整行统一字号）")
        elif char_abs:
            self._chain_labels[2].setText(f"独立绝对 {c_lo}–{c_hi} pt")
        else:
            self._chain_labels[2].setText(f"叠加相对 ±{self._char_delta.value()}%")

        # Dim covered/disabled chain cards visually
        dim_flags = (covered, covered or not line_on, not char_on)
        for card, lbl, is_dim in zip(self._chain_cards, self._chain_labels, dim_flags):
            card.setEnabled(not is_dim)
            lbl.setProperty("accent", not is_dim)
            lbl.setProperty("muted", is_dim)
            lbl.style().unpolish(lbl)
            lbl.style().polish(lbl)

        # Compute live rich-text char preview
        if covered:
            lo_eff, hi_eff = c_lo, c_hi
        else:
            line_pt = base_pt
            if line_on:
                line_pt = round((l_lo + l_hi) * 0.5) if line_abs else base_pt
            if char_on:
                delta = self._char_delta.value() / 100.0
                lo_eff = max(CHAR_SIZE_MIN_PT, round(line_pt * (1.0 - delta)))
                hi_eff = min(CHAR_SIZE_MAX_PT, round(line_pt * (1.0 + delta)))
            else:
                lo_eff = hi_eff = line_pt

        # Clamp visual preview font pt softly so 140pt doesn't overflow the preview widget
        text = self._sample_edit.text() or "流言蜚语一把烧光"
        sizes = (
            _pick_preview_char_sizes(
                text,
                lo_eff,
                hi_eff,
                str(self._char_mode.currentData() or "uniform"),
                self._current_seed,
                self._char_avoid.isChecked(),
            )
            if char_on
            else [lo_eff] * len(text)
        )
        max_sz = max(sizes) if sizes else 24
        vis_scale = min(1.0, 40.0 / max(1.0, float(max_sz)))
        spans = []
        for ch, sz in zip(text, sizes):
            disp_pt = max(10, round(sz * vis_scale))
            escaped = "&nbsp;" if ch.isspace() else html.escape(ch)
            spans.append(f'<span style="font-size:{disp_pt}pt;">{escaped}</span>')
        self._char_preview_lbl.setText("".join(spans))
        self._char_detail_lbl.setText(
            f"预览字号序列（pt）：{' · '.join(str(s) for s in sizes)}  |  有效区间：{lo_eff}–{hi_eff} pt"
        )

    def _reset_defaults(self) -> None:
        self._line_on.setChecked(False)
        self._select_combo(self._line_mode, "relative")
        self._select_combo(self._line_dist, "uniform")
        self._line_lo.setValue(18)
        self._line_hi.setValue(40)
        self._line_delta.setValue(25)
        self._char_on.setChecked(True)
        self._select_combo(self._char_scope, "absolute")
        self._char_delta.setValue(25)
        self._char_lo.setValue(26)
        self._char_hi.setValue(54)
        self._select_combo(self._char_mode, "uniform")
        self._char_avoid.setChecked(True)
        self._refresh_state()

    @staticmethod
    def _parse_override_pair(raw: Any) -> tuple[str, str]:
        """Parse [min, max] list/tuple, {min_pt, max_pt} dict, or scalar pt into (lo_str, hi_str)."""
        if isinstance(raw, (list, tuple)):
            vals = [_clamp_int(v, LINE_SIZE_MIN_PT, LINE_SIZE_MAX_PT, 0) for v in raw[:2] if v is not None and str(v).strip() != ""]
            vals = [v for v in vals if v > 0]
            if len(vals) >= 2:
                return str(min(vals)), str(max(vals))
            if len(vals) == 1:
                return str(vals[0]), str(vals[0])
            return "", ""
        if isinstance(raw, dict):
            if "px" in raw and raw.get("px") is not None:
                try:
                    px_val = float(raw["px"])
                    if math.isfinite(px_val) and px_val > 0:
                        pt_v = _clamp_int(round(px_val * 0.75), LINE_SIZE_MIN_PT, LINE_SIZE_MAX_PT, 0)
                        if pt_v > 0:
                            return str(pt_v), str(pt_v)
                except (TypeError, ValueError):
                    pass
            lo = raw.get("min_pt", raw.get("min"))
            hi = raw.get("max_pt", raw.get("max"))
            if lo is None and hi is None and raw.get("size") is not None:
                try:
                    sz = float(raw["size"])
                    if math.isfinite(sz) and sz > 0:
                        pt_v = _clamp_int(round(sz * 0.75), LINE_SIZE_MIN_PT, LINE_SIZE_MAX_PT, 0)
                        if pt_v > 0:
                            return str(pt_v), str(pt_v)
                except (TypeError, ValueError):
                    pass
            vals = [_clamp_int(v, LINE_SIZE_MIN_PT, LINE_SIZE_MAX_PT, 0) for v in (lo, hi) if v is not None and str(v).strip() != ""]
            vals = [v for v in vals if v > 0]
            if len(vals) >= 2:
                return str(min(vals)), str(max(vals))
            if len(vals) == 1:
                return str(vals[0]), str(vals[0])
            return "", ""
        if isinstance(raw, (int, float)) and not isinstance(raw, bool) and math.isfinite(float(raw)):
            v = _clamp_int(raw, LINE_SIZE_MIN_PT, LINE_SIZE_MAX_PT, 0)
            if v > 0:
                return str(v), str(v)
        return "", ""

    def _collect_table_overrides(self) -> tuple[dict[str, list[int]], set[str]]:
        out: dict[str, list[int]] = {}
        modified_keys: set[str] = set()
        for row in range(self._table.rowCount()):
            idx_item = self._table.item(row, 0)
            lo_item = self._table.item(row, 2)
            hi_item = self._table.item(row, 3)
            if idx_item is None:
                continue
            line_idx = idx_item.data(Qt.ItemDataRole.UserRole)
            initial_pair = idx_item.data(Qt.ItemDataRole.UserRole + 1)
            key = str(line_idx)
            lo_txt = (lo_item.text().strip() if lo_item else "")
            hi_txt = (hi_item.text().strip() if hi_item else "")
            if isinstance(initial_pair, tuple) and (lo_txt, hi_txt) == initial_pair:
                continue
            modified_keys.add(key)
            vals: list[int] = []
            for raw in (lo_txt, hi_txt):
                if raw:
                    try:
                        vals.append(_clamp_int(raw, LINE_SIZE_MIN_PT, LINE_SIZE_MAX_PT, 24))
                    except Exception:
                        pass
            if vals:
                out[key] = [min(vals), max(vals)]
        return out, modified_keys

    def _save_and_accept(self) -> None:
        l_lo, l_hi = sorted((self._line_lo.value(), self._line_hi.value()))
        c_lo, c_hi = sorted((self._char_lo.value(), self._char_hi.value()))

        self._config.set("overlays", "teleprompter", "line_size_enabled", self._line_on.isChecked(), save=False)
        self._config.set("overlays", "teleprompter", "line_size_mode", str(self._line_mode.currentData() or "relative"), save=False)
        self._config.set("overlays", "teleprompter", "line_size_distribution", str(self._line_dist.currentData() or "uniform"), save=False)
        self._config.set("overlays", "teleprompter", "line_size_min_pt", l_lo, save=False)
        self._config.set("overlays", "teleprompter", "line_size_max_pt", l_hi, save=False)
        self._config.set("overlays", "teleprompter", "line_size_delta_pct", int(self._line_delta.value()), save=False)

        if self._track_key and self._lyric_lines:
            all_ov = copy.deepcopy(self._config.get("overlays", "teleprompter", "line_size_overrides", default={}) or {})
            if not isinstance(all_ov, dict):
                all_ov = {}
            existing_track_ov = all_ov.get(self._track_key)
            merged_track_ov = dict(existing_track_ov) if isinstance(existing_track_ov, dict) else {}
            edited_ov, shown_keys = self._collect_table_overrides()
            for key in shown_keys:
                if key in edited_ov:
                    merged_track_ov[key] = edited_ov[key]
                else:
                    merged_track_ov.pop(key, None)
            if merged_track_ov:
                all_ov[self._track_key] = merged_track_ov
            else:
                all_ov.pop(self._track_key, None)
            self._config.set("overlays", "teleprompter", "line_size_overrides", all_ov, save=False)

        self._config.set("overlays", "teleprompter", "char_random_enabled", self._char_on.isChecked(), save=False)
        self._config.set("overlays", "teleprompter", "char_size_scope", str(self._char_scope.currentData() or "absolute"), save=False)
        self._config.set("overlays", "teleprompter", "char_size_delta_pct", int(self._char_delta.value()), save=False)
        self._config.set("overlays", "teleprompter", "char_size_min", c_lo, save=False)
        self._config.set("overlays", "teleprompter", "char_size_max", c_hi, save=False)
        self._config.set("overlays", "teleprompter", "char_size_mode", str(self._char_mode.currentData() or "uniform"), save=False)
        self._config.set("overlays", "teleprompter", "char_avoid_adjacent_equal", self._char_avoid.isChecked(), save=False)
        self._config.set("overlays", "teleprompter", "typography_seed", int(self._current_seed), save=True)

        self.settings_applied.emit()
        self.accept()


# ---------------------------------------------------------------------------
# 3. RandomScopeDialog (Legacy 随机范围 · 颜色与字体)
# ---------------------------------------------------------------------------


class RandomScopeDialog(QDialog):
    """Per-song random color HSV scope & random font pool manager."""

    settings_applied = Signal()

    def __init__(
        self,
        config: ConfigManager,
        palette: ThemePalette | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._config = config
        self._palette = _apply_art_dialog_chrome(self, palette, "随机范围 · 颜色与字体")
        self.resize(720, 640)
        self.setMinimumSize(600, 520)

        self._custom_font_families: set[str] = self._collect_imported_font_families()
        self._build_ui()
        self._load_from_config()
        self._sync_visibility()
        self._refresh_color_preview()
        self._refresh_font_preview()

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.setStyleSheet(build_app_stylesheet(palette))

    def _collect_imported_font_families(self) -> set[str]:
        fams: set[str] = set()
        files = self._config.get("font_library", "custom_font_files", default=[]) or []
        for raw_path in files:
            p = Path(str(raw_path))
            if not p.is_file():
                continue
            fid = QFontDatabase.addApplicationFont(str(p))
            if fid >= 0:
                for f in QFontDatabase.applicationFontFamilies(fid):
                    if f:
                        fams.add(f)
        return fams

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        intro = QLabel("控制「按歌随机配色 / 字体」的抽样范围。每次确认切歌仅抽取一次，单曲循环不会反复变化。")
        intro.setProperty("muted", True)
        intro.setWordWrap(True)
        root.addWidget(intro)

        # Section 1: Random Color Scope
        color_card = QFrame()
        color_card.setObjectName("Card")
        color_card.setProperty("card", True)
        c_lay = QVBoxLayout(color_card)
        c_lay.setContentsMargins(14, 12, 14, 12)
        c_lay.setSpacing(8)

        c_title = QLabel("随机颜色范围")
        c_title.setProperty("section_title", True)
        c_lay.addWidget(c_title)

        scope_row = QHBoxLayout()
        scope_row.addWidget(QLabel("色系模式："))
        self._color_scope = QComboBox()
        for key, label in RANDOM_COLOR_SCOPES:
            self._color_scope.addItem(label, key)
        self._color_scope.currentIndexChanged.connect(lambda *_a: (self._sync_visibility(), self._refresh_color_preview()))
        scope_row.addWidget(self._color_scope, 1)
        c_lay.addLayout(scope_row)

        # Conditional hue_band controls
        self._hue_band_box = QWidget()
        hb_lay = QHBoxLayout(self._hue_band_box)
        hb_lay.setContentsMargins(0, 0, 0, 0)
        hb_lay.setSpacing(8)
        self._hue_base = QSpinBox()
        self._hue_base.setRange(0, 359)
        self._hue_base.setSuffix(" °")
        self._hue_span = QSpinBox()
        self._hue_span.setRange(5, 180)
        self._hue_span.setSuffix(" °")
        hb_lay.addWidget(QLabel("主色相："))
        hb_lay.addWidget(self._hue_base)
        hb_lay.addWidget(QLabel("± 跨度："))
        hb_lay.addWidget(self._hue_span)
        hb_lay.addStretch(1)
        c_lay.addWidget(self._hue_band_box)

        # Conditional custom_hsv controls
        self._custom_hsv_box = QWidget()
        hsv_lay = QHBoxLayout(self._custom_hsv_box)
        hsv_lay.setContentsMargins(0, 0, 0, 0)
        hsv_lay.setSpacing(6)
        self._hsv_spins: dict[str, tuple[QSpinBox, QSpinBox]] = {}
        for key, lbl, lo, hi in (
            ("custom_hue", "色相", 0, 359),
            ("custom_sat", "饱和", 0, 100),
            ("custom_val", "明度", 0, 100),
        ):
            hsv_lay.addWidget(QLabel(lbl))
            sa = QSpinBox()
            sa.setRange(lo, hi)
            sb = QSpinBox()
            sb.setRange(lo, hi)
            hsv_lay.addWidget(sa)
            hsv_lay.addWidget(QLabel("~"))
            hsv_lay.addWidget(sb)
            self._hsv_spins[key] = (sa, sb)
        hsv_lay.addStretch(1)
        c_lay.addWidget(self._custom_hsv_box)

        # Conditional strict_full checkbox
        self._strict_full_cb = QCheckBox("“完全随机”时不做可读性下限（可能出现较暗文字）")
        c_lay.addWidget(self._strict_full_cb)

        # 8 live colored swatches + draw button
        swatch_row = QHBoxLayout()
        swatch_row.setSpacing(6)
        self._color_swatches: list[QLabel] = []
        for _ in range(8):
            chip = QLabel()
            chip.setFixedSize(36, 24)
            chip.setAlignment(Qt.AlignmentFlag.AlignCenter)
            swatch_row.addWidget(chip)
            self._color_swatches.append(chip)
        swatch_row.addStretch(1)
        draw_color_btn = QPushButton("抽 8 个看看")
        draw_color_btn.setProperty("tonal", True)
        draw_color_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        draw_color_btn.clicked.connect(self._refresh_color_preview)
        swatch_row.addWidget(draw_color_btn)
        c_lay.addLayout(swatch_row)
        root.addWidget(color_card)

        # Section 2: Random Font Pool
        font_card = QFrame()
        font_card.setObjectName("Card")
        font_card.setProperty("card", True)
        f_lay = QVBoxLayout(font_card)
        f_lay.setContentsMargins(14, 12, 14, 12)
        f_lay.setSpacing(8)

        f_title = QLabel("随机字体池")
        f_title.setProperty("section_title", True)
        f_lay.addWidget(f_title)

        f_top = QHBoxLayout()
        f_top.setSpacing(8)
        self._font_scope = QComboBox()
        self._font_scope.addItem("全部可用字体", "all")
        self._font_scope.addItem("仅从下方勾选字体池随机", "picked")
        self._font_scope.currentIndexChanged.connect(lambda *_a: (self._sync_visibility(), self._refresh_font_preview()))
        f_top.addWidget(self._font_scope, 1)

        self._font_search = QLineEdit()
        self._font_search.setObjectName("SettingsFilter")
        self._font_search.setPlaceholderText("搜索字体名称...")
        self._font_search.setClearButtonEnabled(True)
        self._font_search.textChanged.connect(self._filter_font_list)
        f_top.addWidget(self._font_search, 1)
        f_lay.addLayout(f_top)

        sel_row = QHBoxLayout()
        sel_row.setSpacing(6)
        sel_imported_btn = QPushButton("全选已导入艺术字体")
        sel_imported_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        sel_imported_btn.clicked.connect(self._select_imported_fonts)
        sel_all_btn = QPushButton("全选")
        sel_all_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        sel_all_btn.clicked.connect(lambda: self._set_all_fonts_checked(True))
        clear_all_btn = QPushButton("清空")
        clear_all_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        clear_all_btn.clicked.connect(lambda: self._set_all_fonts_checked(False))
        self._font_count_lbl = QLabel("已选 0 个")
        self._font_count_lbl.setProperty("muted", True)
        sel_row.addWidget(sel_imported_btn)
        sel_row.addWidget(sel_all_btn)
        sel_row.addWidget(clear_all_btn)
        sel_row.addStretch(1)
        sel_row.addWidget(self._font_count_lbl)
        f_lay.addLayout(sel_row)

        self._font_list = QListWidget()
        self._font_list.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self._font_list.setMinimumHeight(140)
        all_fams = sorted(set(QFontDatabase.families()) | self._custom_font_families, key=str.casefold)
        for fam in all_fams:
            if fam.startswith("@") or (fam not in self._custom_font_families and _is_non_scalable_font_family(fam)):
                continue
            item = QListWidgetItem(fam + ("  [已导入]" if fam in self._custom_font_families else ""))
            item.setData(Qt.ItemDataRole.UserRole, fam)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self._font_list.addItem(item)
        self._font_list.itemChanged.connect(lambda *_a: self._update_font_count())
        f_lay.addWidget(self._font_list, 1)

        self._font_warn_lbl = QLabel("提示：请至少勾选 1 个字体，否则随机字体不会切换")
        self._font_warn_lbl.setProperty("status", "warn")
        self._font_warn_lbl.setWordWrap(True)
        self._font_warn_lbl.setVisible(False)
        f_lay.addWidget(self._font_warn_lbl)

        # 3 live drawn font preview labels
        fp_row = QHBoxLayout()
        fp_row.setSpacing(8)
        self._font_preview_labels: list[QLabel] = []
        for _ in range(3):
            lbl = QLabel("歌词预览")
            lbl.setProperty("font_sample", True)
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setMinimumHeight(34)
            fp_row.addWidget(lbl, 1)
            self._font_preview_labels.append(lbl)
        draw_font_btn = QPushButton("抽 3 个看看")
        draw_font_btn.setProperty("tonal", True)
        draw_font_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        draw_font_btn.clicked.connect(self._refresh_font_preview)
        fp_row.addWidget(draw_font_btn)
        f_lay.addLayout(fp_row)
        root.addWidget(font_card, 1)

        # Footer
        footer = QHBoxLayout()
        footer.setSpacing(10)
        reset_btn = QPushButton("恢复默认")
        reset_btn.clicked.connect(self._reset_defaults)
        footer.addWidget(reset_btn)
        footer.addStretch(1)
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        footer.addWidget(cancel_btn)
        save_btn = QPushButton("✦ 保存")
        save_btn.setProperty("primary", True)
        save_btn.setMinimumWidth(100)
        save_btn.clicked.connect(self._save_and_accept)
        footer.addWidget(save_btn)
        root.addLayout(footer)

    def _load_from_config(self) -> None:
        raw_cfg = self._config.get("theme", "random_color_config", default={}) or {}
        scope = str(raw_cfg.get("scope") or self._config.get("theme", "random_color_scope", default="warm") or "warm").strip().lower()
        idx = self._color_scope.findData(scope)
        self._color_scope.setCurrentIndex(max(0, idx))

        self._hue_base.setValue(_clamp_int(raw_cfg.get("hue_base", 210), 0, 359, 210))
        self._hue_span.setValue(_clamp_int(raw_cfg.get("hue_span", 20), 5, 180, 20))
        defaults = {"custom_hue": (0, 359), "custom_sat": (10, 100), "custom_val": (55, 100)}
        for key, (sa, sb) in self._hsv_spins.items():
            pair = raw_cfg.get(key)
            if isinstance(pair, (list, tuple)) and len(pair) >= 2:
                sa.setValue(int(pair[0]))
                sb.setValue(int(pair[1]))
            else:
                sa.setValue(defaults[key][0])
                sb.setValue(defaults[key][1])
        self._strict_full_cb.setChecked(bool(raw_cfg.get("strict_full", False)))

        chosen = {str(f).strip() for f in (self._config.get("font_library", "random_font_families", default=[]) or []) if str(f).strip()}
        raw_font_scope = str(self._config.get("font_library", "random_font_scope", default="") or "").strip().lower()
        if raw_font_scope in ("all", "picked"):
            font_scope_val = raw_font_scope
        else:
            font_scope_val = "picked" if chosen else "all"
        self._font_scope.setCurrentIndex(max(0, self._font_scope.findData(font_scope_val)))
        self._font_list.blockSignals(True)
        for i in range(self._font_list.count()):
            item = self._font_list.item(i)
            fam = str(item.data(Qt.ItemDataRole.UserRole) or "")
            item.setCheckState(Qt.CheckState.Checked if fam in chosen else Qt.CheckState.Unchecked)
        self._font_list.blockSignals(False)
        self._update_font_count()

    def _sync_visibility(self) -> None:
        c_scope = str(self._color_scope.currentData() or "warm")
        self._hue_band_box.setVisible(c_scope == "hue_band")
        self._custom_hsv_box.setVisible(c_scope == "custom_hsv")
        self._strict_full_cb.setVisible(c_scope == "full")

        picked = self._font_scope.currentData() == "picked"
        self._font_list.setEnabled(picked)
        self._font_search.setEnabled(picked)
        self._update_font_warning()

    def _update_font_warning(self) -> None:
        picked = self._font_scope.currentData() == "picked"
        empty_pool = len(self._checked_font_families()) == 0
        self._font_warn_lbl.setVisible(picked and empty_pool)

    def _current_color_cfg(self) -> dict[str, Any]:
        h_lo, h_hi = sorted((self._hsv_spins["custom_hue"][0].value(), self._hsv_spins["custom_hue"][1].value()))
        s_lo, s_hi = sorted((self._hsv_spins["custom_sat"][0].value(), self._hsv_spins["custom_sat"][1].value()))
        v_lo, v_hi = sorted((self._hsv_spins["custom_val"][0].value(), self._hsv_spins["custom_val"][1].value()))
        return {
            "scope": str(self._color_scope.currentData() or "warm"),
            "hue_base": int(self._hue_base.value()),
            "hue_span": int(self._hue_span.value()),
            "custom_hue": [h_lo, h_hi],
            "custom_sat": [s_lo, s_hi],
            "custom_val": [v_lo, v_hi],
            "strict_full": bool(self._strict_full_cb.isChecked()),
        }

    def _refresh_color_preview(self) -> None:
        colors = sample_random_colors(self._current_color_cfg(), count=len(self._color_swatches))
        for chip, hex_col in zip(self._color_swatches, colors):
            chip.setToolTip(hex_col)
            chip.setStyleSheet(
                f"background-color: {hex_col}; border-radius: 7px; border: 1px solid rgba(255,255,255,0.32);"
            )

    def _checked_font_families(self) -> list[str]:
        out: list[str] = []
        for i in range(self._font_list.count()):
            item = self._font_list.item(i)
            if item.checkState() == Qt.CheckState.Checked:
                fam = str(item.data(Qt.ItemDataRole.UserRole) or "")
                if fam:
                    out.append(fam)
        return out

    def _update_font_count(self) -> None:
        self._font_count_lbl.setText(f"已选 {len(self._checked_font_families())} 个")
        self._update_font_warning()

    def _filter_font_list(self, text: str) -> None:
        needle = str(text or "").strip().lower()
        for i in range(self._font_list.count()):
            item = self._font_list.item(i)
            item.setHidden(bool(needle) and needle not in item.text().lower())

    def _select_imported_fonts(self) -> None:
        self._font_scope.setCurrentIndex(1)
        self._sync_visibility()
        self._font_list.blockSignals(True)
        for i in range(self._font_list.count()):
            item = self._font_list.item(i)
            fam = str(item.data(Qt.ItemDataRole.UserRole) or "")
            item.setCheckState(
                Qt.CheckState.Checked if fam in self._custom_font_families else Qt.CheckState.Unchecked
            )
        self._font_list.blockSignals(False)
        self._update_font_count()
        self._refresh_font_preview()

    def _set_all_fonts_checked(self, checked: bool) -> None:
        if checked:
            self._font_scope.setCurrentIndex(1)
            self._sync_visibility()
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        self._font_list.blockSignals(True)
        for i in range(self._font_list.count()):
            item = self._font_list.item(i)
            if not item.isHidden():
                item.setCheckState(state)
        self._font_list.blockSignals(False)
        self._update_font_count()
        self._refresh_font_preview()

    def _refresh_font_preview(self) -> None:
        if self._font_scope.currentData() == "picked":
            pool = self._checked_font_families()
        else:
            pool = [str(self._font_list.item(i).data(Qt.ItemDataRole.UserRole) or "") for i in range(self._font_list.count())]
            pool = [f for f in pool if f]
        if not pool:
            for lbl in self._font_preview_labels:
                lbl.setText("未选择字体")
            return
        picks = random.sample(pool, min(3, len(pool)))
        while len(picks) < 3:
            picks.append(random.choice(pool))
        for lbl, fam in zip(self._font_preview_labels, picks):
            short = fam if len(fam) <= 14 else fam[:13] + "…"
            lbl.setText(f"{short} · Aa歌词")
            lbl.setToolTip(fam)
            f = QFont(fam, 11)
            lbl.setFont(f)

    def _reset_defaults(self) -> None:
        self._color_scope.setCurrentIndex(0)
        self._hue_base.setValue(210)
        self._hue_span.setValue(20)
        self._hsv_spins["custom_hue"][0].setValue(0)
        self._hsv_spins["custom_hue"][1].setValue(359)
        self._hsv_spins["custom_sat"][0].setValue(10)
        self._hsv_spins["custom_sat"][1].setValue(100)
        self._hsv_spins["custom_val"][0].setValue(55)
        self._hsv_spins["custom_val"][1].setValue(100)
        self._strict_full_cb.setChecked(False)
        self._font_scope.setCurrentIndex(0)
        self._set_all_fonts_checked(False)
        self._sync_visibility()
        self._refresh_color_preview()
        self._refresh_font_preview()

    def _save_and_accept(self) -> None:
        color_cfg = self._current_color_cfg()
        font_scope = str(self._font_scope.currentData() or "all")
        families = self._checked_font_families()
        self._config.set("theme", "random_color_scope", color_cfg["scope"], save=False)
        self._config.set("theme", "random_color_config", color_cfg, save=False)
        self._config.set("font_library", "random_font_scope", font_scope, save=False)
        self._config.set("font_library", "random_font_families", families, save=True)
        self.settings_applied.emit()
        self.accept()


# ---------------------------------------------------------------------------
# 4. AudioEmphasisDialog (Compact audio climax threshold tuner)
# ---------------------------------------------------------------------------


class AudioEmphasisDialog(QDialog):
    """Compact audio emphasis / climax surge sensitivity dialog."""

    settings_applied = Signal()

    def __init__(
        self,
        config: ConfigManager,
        palette: ThemePalette | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._config = config
        self._palette = _apply_art_dialog_chrome(self, palette, "高潮音量强调 · 阈值微调")
        self.setMinimumWidth(420)
        self._build_ui()
        self._load_from_config()

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.setStyleSheet(build_app_stylesheet(palette))

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        desc = QLabel("调节音频能量触发副歌字号放大的灵敏度区间（满值始终至少高于触发阈值 10%）。")
        desc.setProperty("muted", True)
        desc.setWordWrap(True)
        root.addWidget(desc)

        card = QFrame()
        card.setObjectName("Card")
        card.setProperty("card", True)
        c_lay = QVBoxLayout(card)
        c_lay.setContentsMargins(14, 12, 14, 12)
        c_lay.setSpacing(10)

        self._trigger_spin = self._add_row(c_lay, "触发阈值（开始放大）：", 5, 85, 60)
        self._full_spin = self._add_row(c_lay, "满幅阈值（达到最大强调）：", 20, 98, 85)
        self._delta_spin = self._add_row(c_lay, "最小突增量（防平缓误触）：", 0, 40, 15)

        self._trigger_spin.valueChanged.connect(self._enforce_gap)
        self._full_spin.valueChanged.connect(self._enforce_gap)
        root.addWidget(card)

        footer = QHBoxLayout()
        reset_btn = QPushButton("恢复默认")
        reset_btn.clicked.connect(self._reset_defaults)
        footer.addWidget(reset_btn)
        footer.addStretch(1)
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        footer.addWidget(cancel_btn)
        save_btn = QPushButton("✦ 保存")
        save_btn.setProperty("primary", True)
        save_btn.clicked.connect(self._save_and_accept)
        footer.addWidget(save_btn)
        root.addLayout(footer)

    @staticmethod
    def _add_row(parent_lay: QVBoxLayout, label: str, lo: int, hi: int, default: int) -> QSpinBox:
        row = QHBoxLayout()
        row.addWidget(QLabel(label), 1)
        spin = QSpinBox()
        spin.setRange(lo, hi)
        spin.setSuffix(" %")
        spin.setValue(default)
        spin.setFixedWidth(96)
        row.addWidget(spin)
        parent_lay.addLayout(row)
        return spin

    def _enforce_gap(self) -> None:
        trig = self._trigger_spin.value()
        if self._full_spin.value() < trig + 10:
            self._full_spin.blockSignals(True)
            self._full_spin.setValue(min(98, trig + 10))
            self._full_spin.blockSignals(False)

    def _load_from_config(self) -> None:
        tp = self._config.get("overlays", "teleprompter", default={}) or {}
        trig = _clamp_int(tp.get("audio_emphasis_trigger_pct", 60), 5, 85, 60)
        full = _clamp_int(tp.get("audio_emphasis_full_pct", 85), max(20, trig + 10), 98, 85)
        delta = _clamp_int(tp.get("audio_emphasis_min_delta_pct", 15), 0, 40, 15)
        self._trigger_spin.setValue(trig)
        self._full_spin.setValue(full)
        self._delta_spin.setValue(delta)

    def _reset_defaults(self) -> None:
        self._trigger_spin.setValue(60)
        self._full_spin.setValue(85)
        self._delta_spin.setValue(15)

    def _save_and_accept(self) -> None:
        self._enforce_gap()
        self._config.set("overlays", "teleprompter", "audio_emphasis_trigger_pct", self._trigger_spin.value(), save=False)
        self._config.set("overlays", "teleprompter", "audio_emphasis_full_pct", self._full_spin.value(), save=False)
        self._config.set("overlays", "teleprompter", "audio_emphasis_min_delta_pct", self._delta_spin.value(), save=True)
        self.settings_applied.emit()
        self.accept()


# ---------------------------------------------------------------------------
# 5. SingleSongDiyDialog (Legacy 单曲 DIY per-song style manager)
# ---------------------------------------------------------------------------


class SingleSongDiyDialog(QDialog):
    """Per-song DIY style editor with live preview and 5-second undo delete."""

    diy_changed = Signal()

    def __init__(
        self,
        config: ConfigManager,
        palette: ThemePalette | None = None,
        *,
        current_track: TrackInfo | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._config = config
        self._current_track = current_track if (current_track and current_track.is_valid) else None
        self._palette = _apply_art_dialog_chrome(self, palette, "单曲 DIY · 专属视觉定制")
        self.resize(900, 650)
        self.setMinimumSize(740, 540)

        self._active_key: str = self._current_track.identity_key if self._current_track else ""
        self._active_title: str = self._current_track.title if self._current_track else ""
        self._active_artist: str = self._current_track.artist if self._current_track else ""
        self._syncing = False

        # Local working color state
        self._text_color: str = ""
        self._shadow_color: str = "#000000"
        self._stroke_color: str = "#261A30"
        self._glow_color: str = ""

        # Explicit per-section override flags (true inherit / follow global)
        self._override_font: bool = False
        self._override_color: bool = False
        self._override_shadow: bool = False
        self._override_stroke: bool = False
        self._override_glow: bool = False
        self._override_entrance: bool = False
        self._override_western_entrance: bool = False

        # 5-second undo state
        self._deleted_backup: tuple[str, dict[str, Any]] | None = None
        self._undo_timer = QTimer(self)
        self._undo_timer.setSingleShot(True)
        self._undo_timer.setInterval(5000)
        self._undo_timer.timeout.connect(self._expire_undo)

        self._build_ui()
        self._refresh_saved_list()
        self._load_target_into_controls(self._active_key)

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.setStyleSheet(build_app_stylesheet(palette))
        self._preview_stage.apply_theme(palette)

    @property
    def _color_overridden(self) -> bool:
        return self._override_color

    @_color_overridden.setter
    def _color_overridden(self, value: bool) -> None:
        self._override_color = bool(value)

    def _get_song_styles_map(self) -> dict[str, dict[str, Any]]:
        raw = self._config.get("song_styles", default={}) or {}
        return copy.deepcopy(raw) if isinstance(raw, dict) else {}

    def _save_song_style_entry(self, key: str, entry: dict[str, Any]) -> None:
        if hasattr(self._config, "set_song_style"):
            self._config.set_song_style(key, entry)
        else:
            styles = self._get_song_styles_map()
            styles[key] = copy.deepcopy(entry)
            self._config.set("song_styles", styles, save=True)

    def _delete_song_style_entry(self, key: str) -> None:
        if hasattr(self._config, "delete_song_style"):
            self._config.delete_song_style(key)
        else:
            styles = self._get_song_styles_map()
            styles.pop(key, None)
            self._config.set("song_styles", styles, save=True)

    def _global_tp(self) -> dict[str, Any]:
        return dict(self._config.get("overlays", "teleprompter", default={}) or {})

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        # Current track header bar
        top_bar = QFrame()
        top_bar.setObjectName("SubCard")
        top_bar.setProperty("subcard", True)
        tb_lay = QHBoxLayout(top_bar)
        tb_lay.setContentsMargins(12, 8, 12, 8)
        tb_lay.setSpacing(10)

        cur_txt = (
            f"当前播放：{self._current_track.title}"
            + (f" — {self._current_track.artist}" if self._current_track.artist else "")
            if self._current_track
            else "当前播放：尚未载入歌曲（可在左侧选择历史已保存歌曲编辑）"
        )
        self._cur_track_lbl = QLabel(cur_txt)
        self._cur_track_lbl.setProperty("subheading", True)
        self._cur_track_lbl.setWordWrap(True)
        tb_lay.addWidget(self._cur_track_lbl, 1)

        self._edit_cur_btn = QPushButton("编辑当前歌曲")
        self._edit_cur_btn.setProperty("tonal", True)
        self._edit_cur_btn.setEnabled(self._current_track is not None)
        self._edit_cur_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._edit_cur_btn.clicked.connect(self._activate_current_track)
        tb_lay.addWidget(self._edit_cur_btn)
        root.addWidget(top_bar)

        # Undo toast bar (hidden until a delete happens)
        self._undo_bar = QFrame()
        self._undo_bar.setObjectName("HighlightCard")
        self._undo_bar.setProperty("highlight", True)
        u_lay = QHBoxLayout(self._undo_bar)
        u_lay.setContentsMargins(12, 6, 12, 6)
        self._undo_lbl = QLabel("")
        self._undo_btn = QPushButton("↺ 撤销删除（5 秒）")
        self._undo_btn.setProperty("primary", True)
        self._undo_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._undo_btn.clicked.connect(self._perform_undo)
        u_lay.addWidget(self._undo_lbl, 1)
        u_lay.addWidget(self._undo_btn)
        self._undo_bar.setVisible(False)
        root.addWidget(self._undo_bar)

        # Splitter: left saved songs list, right preview + style controls
        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.setChildrenCollapsible(False)

        left_card = QFrame()
        left_card.setObjectName("Card")
        left_card.setProperty("card", True)
        l_lay = QVBoxLayout(left_card)
        l_lay.setContentsMargins(12, 12, 12, 12)
        l_lay.setSpacing(8)

        l_title = QLabel("已保存单曲定制")
        l_title.setProperty("section_title", True)
        l_lay.addWidget(l_title)

        self._search_edit = QLineEdit()
        self._search_edit.setObjectName("SettingsFilter")
        self._search_edit.setPlaceholderText("搜索歌名 / 歌手...")
        self._search_edit.setClearButtonEnabled(True)
        self._search_edit.textChanged.connect(self._refresh_saved_list)
        l_lay.addWidget(self._search_edit)

        self._song_list = QListWidget()
        self._song_list.itemSelectionChanged.connect(self._on_list_selection_changed)
        l_lay.addWidget(self._song_list, 1)

        l_btns = QHBoxLayout()
        l_btns.setSpacing(8)
        self._save_btn = QPushButton("✦ 保存配置")
        self._save_btn.setProperty("primary", True)
        self._save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._save_btn.clicked.connect(self._on_save_current)
        l_btns.addWidget(self._save_btn, 1)

        self._del_btn = QPushButton("删除选中")
        self._del_btn.setProperty("danger", True)
        self._del_btn.setEnabled(False)
        self._del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._del_btn.clicked.connect(self._on_delete_selected)
        l_btns.addWidget(self._del_btn)
        l_lay.addLayout(l_btns)
        splitter.addWidget(left_card)

        # Right panel: live preview + controls
        right_card = QFrame()
        right_card.setObjectName("Card")
        right_card.setProperty("card", True)
        r_lay = QVBoxLayout(right_card)
        r_lay.setContentsMargins(14, 12, 14, 12)
        r_lay.setSpacing(9)

        self._target_lbl = QLabel("编辑目标：—")
        self._target_lbl.setProperty("section_title", True)
        self._target_lbl.setWordWrap(True)
        self._target_lbl.setContentsMargins(0, 0, 0, 2)
        r_lay.addWidget(self._target_lbl)

        self._preview_stage = ArtPreviewStageWidget(self._palette, right_card)
        r_lay.addWidget(self._preview_stage)

        # Font row
        f_row = QHBoxLayout()
        f_row.setSpacing(8)
        f_row.addWidget(QLabel("字体："))
        self._font_combo = QFontComboBox()
        self._font_combo.currentFontChanged.connect(self._on_font_changed)
        f_row.addWidget(self._font_combo, 1)

        self._font_sample = QLabel("Aa 你好")
        self._font_sample.setProperty("font_sample", True)
        self._font_sample.setAlignment(Qt.AlignmentFlag.AlignCenter)
        f_row.addWidget(self._font_sample)

        reset_font_btn = QPushButton("恢复全局字体")
        reset_font_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reset_font_btn.clicked.connect(self._reset_font_to_global)
        f_row.addWidget(reset_font_btn)
        r_lay.addLayout(f_row)

        # Bold/Italic + Text color row
        c_row = QHBoxLayout()
        c_row.setSpacing(10)
        self._bold_cb = QCheckBox("粗体")
        self._italic_cb = QCheckBox("斜体")
        c_row.addWidget(self._bold_cb)
        c_row.addWidget(self._italic_cb)
        c_row.addSpacing(8)
        c_row.addWidget(QLabel("文字颜色："))
        self._text_color_btn = QPushButton()
        self._text_color_btn.setObjectName("ColorSwatch")
        self._text_color_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._text_color_btn.clicked.connect(lambda: self._pick_color("text"))
        c_row.addWidget(self._text_color_btn)
        reset_color_btn = QPushButton("恢复全局颜色")
        reset_color_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reset_color_btn.clicked.connect(self._reset_color_to_global)
        c_row.addWidget(reset_color_btn)
        c_row.addStretch(1)
        r_lay.addLayout(c_row)

        # Shadow + Stroke row
        e_row1 = QHBoxLayout()
        e_row1.setSpacing(10)
        self._shadow_cb = QCheckBox("阴影")
        self._shadow_color_btn = QPushButton()
        self._shadow_color_btn.setObjectName("ColorSwatch")
        self._shadow_color_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._shadow_color_btn.clicked.connect(lambda: self._pick_color("shadow"))

        self._stroke_cb = QCheckBox("描边")
        self._stroke_color_btn = QPushButton()
        self._stroke_color_btn.setObjectName("ColorSwatch")
        self._stroke_color_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._stroke_color_btn.clicked.connect(lambda: self._pick_color("stroke"))
        self._stroke_width_spin = QDoubleSpinBox()
        self._stroke_width_spin.setRange(0.0, 10.0)
        self._stroke_width_spin.setDecimals(1)
        self._stroke_width_spin.setSingleStep(0.5)
        self._stroke_width_spin.setSuffix(" px")
        self._stroke_width_spin.setFixedWidth(80)

        e_row1.addWidget(self._shadow_cb)
        e_row1.addWidget(self._shadow_color_btn)
        e_row1.addSpacing(10)
        e_row1.addWidget(self._stroke_cb)
        e_row1.addWidget(self._stroke_color_btn)
        e_row1.addWidget(self._stroke_width_spin)
        e_row1.addStretch(1)
        r_lay.addLayout(e_row1)

        # Glow + reset edges row
        e_row2 = QHBoxLayout()
        e_row2.setSpacing(10)
        self._glow_cb = QCheckBox("柔光光晕")
        self._glow_color_btn = QPushButton()
        self._glow_color_btn.setObjectName("ColorSwatch")
        self._glow_color_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._glow_color_btn.clicked.connect(lambda: self._pick_color("glow"))
        reset_edges_btn = QPushButton("边缘效果恢复全局")
        reset_edges_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reset_edges_btn.clicked.connect(self._reset_edges_to_global)
        e_row2.addWidget(self._glow_cb)
        e_row2.addWidget(self._glow_color_btn)
        e_row2.addStretch(1)
        e_row2.addWidget(reset_edges_btn)
        r_lay.addLayout(e_row2)

        # Entrance + Western entrance row
        m_row = QHBoxLayout()
        m_row.setSpacing(8)
        m_row.addWidget(QLabel("字符出场："))
        self._entrance_combo = QComboBox()
        self._entrance_combo.addItem("跟随全局", "inherit")
        for st in EntranceStyle:
            self._entrance_combo.addItem(st.label, st.value)
        m_row.addWidget(self._entrance_combo)

        m_row.addWidget(QLabel("西文出场："))
        self._western_combo = QComboBox()
        self._western_combo.addItem("跟随全局", "inherit")
        for st in EntranceStyle:
            self._western_combo.addItem(st.label, st.value)
        m_row.addWidget(self._western_combo)

        reset_motion_btn = QPushButton("动效恢复全局")
        reset_motion_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reset_motion_btn.clicked.connect(self._reset_motion_to_global)
        m_row.addWidget(reset_motion_btn)
        m_row.addStretch(1)
        r_lay.addLayout(m_row)

        r_lay.addStretch(1)
        splitter.addWidget(right_card)
        splitter.setSizes([280, 580])
        root.addWidget(splitter, 1)

        # Footer
        footer = QHBoxLayout()
        self._status_lbl = QLabel()
        self._status_lbl.setProperty("muted", True)
        footer.addWidget(self._status_lbl, 1)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.accept)
        footer.addWidget(close_btn)
        root.addLayout(footer)

        # Wire live preview updates
        for sig in (
            self._bold_cb.toggled,
            self._italic_cb.toggled,
            self._shadow_cb.toggled,
            self._stroke_cb.toggled,
            self._stroke_width_spin.valueChanged,
            self._glow_cb.toggled,
            self._entrance_combo.currentIndexChanged,
            self._western_combo.currentIndexChanged,
        ):
            sig.connect(self._on_style_control_changed)

    def _refresh_saved_list(self) -> None:
        needle = self._search_edit.text().strip().lower()
        styles = self._get_song_styles_map()
        self._song_list.blockSignals(True)
        self._song_list.clear()
        for key, entry in styles.items():
            if not isinstance(entry, dict):
                continue
            title = str(entry.get("_title") or "").strip()
            artist = str(entry.get("_artist") or "").strip()
            display = f"{title} - {artist}" if (title and artist) else (title or key)
            if needle and needle not in display.lower() and needle not in key.lower():
                continue
            item = QListWidgetItem(display)
            item.setData(Qt.ItemDataRole.UserRole, key)
            item.setToolTip(key)
            self._song_list.addItem(item)
            if key == self._active_key:
                item.setSelected(True)
        self._song_list.blockSignals(False)
        self._del_btn.setEnabled(bool(self._song_list.selectedItems()))

    def _activate_current_track(self) -> None:
        if self._current_track is None:
            return
        self._song_list.clearSelection()
        self._active_key = self._current_track.identity_key
        self._active_title = self._current_track.title
        self._active_artist = self._current_track.artist
        self._load_target_into_controls(self._active_key)

    def _on_list_selection_changed(self) -> None:
        items = self._song_list.selectedItems()
        self._del_btn.setEnabled(bool(items))
        if not items:
            return
        key = str(items[0].data(Qt.ItemDataRole.UserRole) or "")
        if key:
            styles = self._get_song_styles_map()
            entry = styles.get(key) or {}
            self._active_key = key
            self._active_title = str(entry.get("_title") or items[0].text())
            self._active_artist = str(entry.get("_artist") or "")
            self._load_target_into_controls(key)

    def _load_target_into_controls(self, key: str) -> None:
        self._syncing = True
        try:
            g = self._global_tp()
            styles = self._get_song_styles_map()
            entry = styles.get(key) if (key and isinstance(styles.get(key), dict)) else {}

            if not key:
                self._target_lbl.setText("编辑目标：尚未选择歌曲")
                self._save_btn.setEnabled(False)
            else:
                label = f"{self._active_title} — {self._active_artist}" if self._active_artist else (self._active_title or key)
                saved_tag = "（已保存 DIY）" if key in styles else "（未保存 · 预览中）"
                self._target_lbl.setText(f"编辑目标：{label} {saved_tag}")
                self._save_btn.setEnabled(True)

            self._override_font = any(k in entry for k in ("font_family", "font_bold", "font_italic"))
            self._override_color = "text_color" in entry
            self._override_shadow = any(k in entry for k in ("shadow_enabled", "shadow_color"))
            self._override_stroke = any(k in entry for k in ("stroke_enabled", "stroke_color", "stroke_width"))
            self._override_glow = any(k in entry for k in ("glow_enabled", "glow_color"))
            ent = str(entry.get("entrance_style") or "inherit")
            west = str(entry.get("western_entrance_style") or "inherit")
            self._override_entrance = ("entrance_style" in entry) and (ent != "inherit")
            self._override_western_entrance = ("western_entrance_style" in entry) and (west != "inherit")

            fam = str(entry.get("font_family") if "font_family" in entry else (g.get("font_family") or ""))
            if fam:
                self._font_combo.setCurrentFont(QFont(fam))
            self._bold_cb.setChecked(bool(entry.get("font_bold", g.get("font_bold", False))))
            self._italic_cb.setChecked(bool(entry.get("font_italic", g.get("font_italic", False))))

            self._text_color = _valid_hex(entry.get("text_color") or g.get("text_color"), self._palette.lyric_primary)
            self._shadow_color = _valid_hex(entry.get("shadow_color") or g.get("shadow_color"), "#000000")
            self._stroke_color = _valid_hex(entry.get("stroke_color") or g.get("stroke_color"), "#261A30")
            self._glow_color = _valid_hex(entry.get("glow_color") or g.get("glow_color"), self._palette.lyric_glow)

            self._shadow_cb.setChecked(bool(entry.get("shadow_enabled", g.get("shadow_enabled", True))))
            self._stroke_cb.setChecked(bool(entry.get("stroke_enabled", g.get("stroke_enabled", False))))
            self._stroke_width_spin.setValue(_clamp_float(entry.get("stroke_width", g.get("stroke_width", 2.0)), 0.0, 10.0, 2.0))
            self._glow_cb.setChecked(bool(entry.get("glow_enabled", g.get("glow_enabled", True))))

            self._entrance_combo.setCurrentIndex(max(0, self._entrance_combo.findData(ent if self._override_entrance else "inherit")))
            self._western_combo.setCurrentIndex(max(0, self._western_combo.findData(west if self._override_western_entrance else "inherit")))

            self._refresh_swatches_and_preview()
        finally:
            self._syncing = False

    def _on_font_changed(self, _font: QFont) -> None:
        if not self._syncing:
            self._override_font = True
            self._refresh_swatches_and_preview()

    def _on_style_control_changed(self, *_args: Any) -> None:
        if self._syncing:
            return
        sender = self.sender()
        if sender in (self._bold_cb, self._italic_cb):
            self._override_font = True
        elif sender is self._shadow_cb:
            self._override_shadow = True
        elif sender in (self._stroke_cb, self._stroke_width_spin):
            self._override_stroke = True
        elif sender is self._glow_cb:
            self._override_glow = True
        elif sender is self._entrance_combo:
            self._override_entrance = str(self._entrance_combo.currentData() or "inherit") != "inherit"
        elif sender is self._western_combo:
            self._override_western_entrance = str(self._western_combo.currentData() or "inherit") != "inherit"
        self._refresh_swatches_and_preview()

    def _pick_color(self, which: str) -> None:
        current = {
            "text": self._text_color,
            "shadow": self._shadow_color,
            "stroke": self._stroke_color,
            "glow": self._glow_color,
        }[which]
        picked = QColorDialog.getColor(QColor(current), self, "选择自定义颜色")
        if not picked.isValid():
            return
        hx = picked.name().upper()
        if which == "text":
            self._text_color = hx
            self._override_color = True
        elif which == "shadow":
            self._shadow_color = hx
            self._override_shadow = True
        elif which == "stroke":
            self._stroke_color = hx
            self._override_stroke = True
        elif which == "glow":
            self._glow_color = hx
            self._override_glow = True
        self._refresh_swatches_and_preview()

    def _reset_font_to_global(self) -> None:
        g = self._global_tp()
        self._syncing = True
        self._override_font = False
        fam = str(g.get("font_family") or "")
        if fam:
            self._font_combo.setCurrentFont(QFont(fam))
        self._bold_cb.setChecked(bool(g.get("font_bold", False)))
        self._italic_cb.setChecked(bool(g.get("font_italic", False)))
        self._syncing = False
        self._refresh_swatches_and_preview()

    def _reset_color_to_global(self) -> None:
        g = self._global_tp()
        self._override_color = False
        self._text_color = _valid_hex(g.get("text_color"), self._palette.lyric_primary)
        self._refresh_swatches_and_preview()

    def _reset_edges_to_global(self) -> None:
        g = self._global_tp()
        self._syncing = True
        self._override_shadow = False
        self._override_stroke = False
        self._override_glow = False
        self._shadow_cb.setChecked(bool(g.get("shadow_enabled", True)))
        self._shadow_color = _valid_hex(g.get("shadow_color"), "#000000")
        self._stroke_cb.setChecked(bool(g.get("stroke_enabled", False)))
        self._stroke_color = _valid_hex(g.get("stroke_color"), "#261A30")
        self._stroke_width_spin.setValue(_clamp_float(g.get("stroke_width", 2.0), 0.0, 10.0, 2.0))
        self._glow_cb.setChecked(bool(g.get("glow_enabled", True)))
        self._glow_color = _valid_hex(g.get("glow_color"), self._palette.lyric_glow)
        self._syncing = False
        self._refresh_swatches_and_preview()

    def _reset_motion_to_global(self) -> None:
        self._syncing = True
        self._override_entrance = False
        self._override_western_entrance = False
        self._entrance_combo.setCurrentIndex(0)
        self._western_combo.setCurrentIndex(0)
        self._syncing = False
        self._refresh_swatches_and_preview()

    def _refresh_swatches_and_preview(self) -> None:
        _set_swatch_style(self._text_color_btn, self._text_color)
        _set_swatch_style(self._shadow_color_btn, self._shadow_color)
        _set_swatch_style(self._stroke_color_btn, self._stroke_color)
        _set_swatch_style(self._glow_color_btn, self._glow_color)

        self._shadow_color_btn.setEnabled(self._shadow_cb.isChecked())
        self._stroke_color_btn.setEnabled(self._stroke_cb.isChecked())
        self._stroke_width_spin.setEnabled(self._stroke_cb.isChecked())
        self._glow_color_btn.setEnabled(self._glow_cb.isChecked())

        sample_font = QFont(self._font_combo.currentFont().family(), 12)
        sample_font.setBold(self._bold_cb.isChecked())
        sample_font.setItalic(self._italic_cb.isChecked())
        self._font_sample.setFont(sample_font)

        merged = self._global_tp()
        merged.update(
            {
                "font_family": self._font_combo.currentFont().family(),
                "font_bold": self._bold_cb.isChecked(),
                "font_italic": self._italic_cb.isChecked(),
                "text_color": self._text_color,
                "shadow_enabled": self._shadow_cb.isChecked(),
                "shadow_color": self._shadow_color,
                "stroke_enabled": self._stroke_cb.isChecked(),
                "stroke_color": self._stroke_color,
                "stroke_width": float(self._stroke_width_spin.value()),
                "glow_enabled": self._glow_cb.isChecked(),
                "glow_color": self._glow_color,
            }
        )
        self._preview_stage.update_preview(merged, self._palette)

    def _build_override_dict(self) -> dict[str, Any]:
        entry: dict[str, Any] = {}
        if self._active_title:
            entry["_title"] = self._active_title
        if self._active_artist:
            entry["_artist"] = self._active_artist
        if self._override_font:
            entry["font_family"] = self._font_combo.currentFont().family()
            entry["font_bold"] = self._bold_cb.isChecked()
            entry["font_italic"] = self._italic_cb.isChecked()
        if self._override_color:
            entry["text_color"] = self._text_color
        if self._override_shadow:
            entry["shadow_enabled"] = self._shadow_cb.isChecked()
            entry["shadow_color"] = self._shadow_color
        if self._override_stroke:
            entry["stroke_enabled"] = self._stroke_cb.isChecked()
            entry["stroke_color"] = self._stroke_color
            entry["stroke_width"] = round(float(self._stroke_width_spin.value()), 1)
        if self._override_glow:
            entry["glow_enabled"] = self._glow_cb.isChecked()
            entry["glow_color"] = self._glow_color
        ent = str(self._entrance_combo.currentData() or "inherit")
        if self._override_entrance and ent != "inherit":
            entry["entrance_style"] = ent
        west = str(self._western_combo.currentData() or "inherit")
        if self._override_western_entrance and west != "inherit":
            entry["western_entrance_style"] = west
        return entry

    def _on_save_current(self) -> None:
        if not self._active_key:
            return
        entry = self._build_override_dict()
        meaningful_keys = [k for k in entry if not k.startswith("_")]
        if not meaningful_keys:
            # Zero overrides remain: delete per-song entry so the song truly follows global style!
            self._delete_song_style_entry(self._active_key)
            self._refresh_saved_list()
            self._load_target_into_controls(self._active_key)
            self._status_lbl.setText("已恢复跟随全局样式")
            self.diy_changed.emit()
            return
        self._save_song_style_entry(self._active_key, entry)
        self._refresh_saved_list()
        self._load_target_into_controls(self._active_key)
        self._status_lbl.setText(f"✓ 已保存单曲 DIY 配置：{self._active_title or self._active_key}")
        self.diy_changed.emit()

    def _on_delete_selected(self) -> None:
        items = self._song_list.selectedItems()
        if not items:
            return
        key = str(items[0].data(Qt.ItemDataRole.UserRole) or "")
        styles = self._get_song_styles_map()
        old_entry = styles.get(key)
        if not isinstance(old_entry, dict):
            return
        self._deleted_backup = (key, copy.deepcopy(old_entry))
        self._delete_song_style_entry(key)
        label = items[0].text()
        self._undo_lbl.setText(f"已删除「{label}」的单曲定制，5 秒内可撤销。")
        self._undo_bar.setVisible(True)
        self._undo_timer.start()
        self._refresh_saved_list()
        if key == self._active_key:
            self._load_target_into_controls(self._active_key)
        self.diy_changed.emit()

    def _perform_undo(self) -> None:
        self._undo_timer.stop()
        self._undo_bar.setVisible(False)
        if self._deleted_backup is None:
            return
        key, entry = self._deleted_backup
        self._deleted_backup = None
        self._save_song_style_entry(key, entry)
        self._active_key = key
        self._refresh_saved_list()
        self._load_target_into_controls(key)
        self._status_lbl.setText("↺ 已撤销删除并恢复单曲 DIY 配置。")
        self.diy_changed.emit()

    def _expire_undo(self) -> None:
        self._deleted_backup = None
        self._undo_bar.setVisible(False)


__all__ = [
    "RANDOM_COLOR_SCOPES",
    "ArtPreviewStageWidget",
    "AudioEmphasisDialog",
    "RandomScopeDialog",
    "SingleSongDiyDialog",
    "TypographyHierarchyDialog",
    "sample_random_colors",
]
