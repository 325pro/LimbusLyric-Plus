"""Main desktop control panel, 6-tab settings workspace, vinyl hero card, and system tray for WuxianLyric v3.0.0."""

from __future__ import annotations

import math
import sys
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAction,
    QColor,
    QCloseEvent,
    QConicalGradient,
    QFont,
    QGuiApplication,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFontComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QSystemTrayIcon,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import config as _config_mod
from ..config import ConfigManager
from ..models import (
    ALL_BILINGUAL_MODES,
    ALL_OVERLAY_MODES,
    ActiveLyricFrame,
    BilingualDisplayMode,
    DesktopEnvironmentInfo,
    DisplayAreaConfig,
    EntranceStyle,
    ExitStyle,
    OverlayModeId,
    PlaybackSnapshot,
    ThemePalette,
    TrackInfo,
)
from ..platform.base import OverlayWindowHelper, SystemIntegration
from ..plugins.community_manager import CommunityPluginStatus
from ..updater.app_updater import UpdateCandidate
from ..version import APP_NAME, APP_VERSION
from . import theme as _theme_mod
from .art_dialogs import (
    ArtPreviewStageWidget,
    AudioEmphasisDialog,
    RandomScopeDialog,
    SingleSongDiyDialog,
    TypographyHierarchyDialog,
)
from .dialogs import load_registered_custom_fonts
from .display_area_widget import DisplayAreaCard, FocusCenterPanel
from .linux_welcome import RetroHelpCard
from .theme import (
    DEFAULT_CUSTOM_COLORS,
    build_app_stylesheet,
    build_octagram_icon,
    build_octagram_pixmap,
    list_theme_presets,
    resolve_palette,
)

TELEPROMPTER_ART_STYLES: tuple[tuple[str, str], ...] = (
    ("classic_bus", "经典巴士斜排（原版立体风）"),
    ("classic_bus_3d", "经典巴士 · 3D 纵深强化"),
)

BILINGUAL_OPTIONS: tuple[tuple[BilingualDisplayMode, str], ...] = (
    ("bilingual", "双语"),
    ("original", "仅正文"),
    ("translation", "仅译文"),
)

DESKTOP_BAR_BACKDROPS: tuple[tuple[str, str], ...] = (
    ("glass", "毛玻璃"),
    ("glow", "柔光"),
    ("transparent", "纯字"),
)

DESKTOP_BAR_MOTIONS: tuple[tuple[str, str], ...] = (
    ("glide", "丝滑游移"),
    ("typewriter", "打字机"),
    ("bounce", "轻弹跃动"),
    ("slide", "横向滑入"),
    ("fade", "柔和淡变"),
    ("random", "随机动效"),
)

ISLAND_STYLES: tuple[tuple[str, str], ...] = (
    ("notch", "顶部刘海（贴顶凹耳）"),
    ("pill", "悬浮胶囊"),
)

ISLAND_MOTIONS: tuple[tuple[str, str], ...] = (
    ("fluid", "灵动流畅"),
    ("dissolve", "柔光溶解"),
    ("slide", "横向滑动"),
    ("spring", "轻弹跃动"),
)

ISLAND_HOVER_MODES: tuple[tuple[str, str], ...] = (
    ("auto_hide", "鼠标移入自动隐藏"),
    ("expand", "展开控条"),
    ("none", "无"),
)

INTRO_DISPLAY_MODES: tuple[tuple[str, str], ...] = (
    ("full", "完整制作信息"),
    ("title_artist", "歌名 + 歌手"),
    ("title_credits", "歌名 + 词曲"),
    ("title", "仅歌曲名"),
    ("body", "直接正文"),
)

PLAYER_CONNECTION_CHOICES: tuple[tuple[str, str], ...] = (
    ("splayer", "SPlayer-Next（超级模式直连）"),
    ("netease", "网易云音乐"),
    ("qq", "QQ音乐"),
    ("kugou", "酷狗音乐"),
    ("spotify", "Spotify"),
    ("generic_music", "通用媒体会话（仅音乐 · 支持网页伴侣）"),
    ("generic_all", "通用媒体会话（含浏览器网页 · 仍屏蔽视频）"),
    ("web_bridge", "网页听歌伴侣（浏览器脚本/扩展直连）"),
)

HOME_LYRIC_SOURCE_CHOICES: tuple[tuple[str, str], ...] = (
    ("netease", "网易云"),
    ("qq", "QQ音乐"),
    ("kugou", "酷狗"),
    ("lrclib", "LRCLIB"),
)

MODE_PREFERENCE_CHOICES: tuple[tuple[str, str], ...] = (
    ("auto", "自动识别（有 SPlayer 自动升级超级模式）"),
    ("super", "强制超级模式（仅直连 SPlayer-Next）"),
    ("normal", "普通模式（系统媒体会话 / 网页听歌伴侣）"),
)

PROVIDER_LABELS: dict[str, str] = {
    "netease": "网易云音乐",
    "qq": "QQ音乐",
    "kugou": "酷狗音乐",
    "lrclib": "LRCLIB（全球开源词库）",
}

EXIT_FLAVOR_DESCRIPTIONS: dict[str, tuple[str, str]] = {
    "fade": ("上浮漂移幅度", "0% 原地纯净淡出 · 100% 轻盈升腾淡散"),
    "per_char": ("星散飘移与残影", "0% 顺序隐退 · 100% 字符散落飘飞并带微弱残影"),
    "wipe_ltr": ("掠光拖影强度", "0% 利落左到右擦除 · 100% 丝滑掠光尾迹"),
    "wipe_rtl": ("掠光拖影强度", "0% 利落右到左擦除 · 100% 丝滑掠光尾迹"),
    "shrink": ("回弹蓄力脉冲", "0% 线性收缩 · 100% 先微弹蓄力再轻巧收束"),
    "hop_drop": ("轻跃高度与微倾", "0% 轻柔坠落 · 100% 灵动轻跃并带随机旋转"),
    "soft_drift": ("失重沉降速度", "0% 缓慢轻沉 · 100% 优雅加速沉入夜幕"),
    "blur_decay": ("散景扩散半径", "0% 温和失焦 · 100% 电影级光斑弥散"),
    "instant": ("退场风味强度", "直接消失模式不附加过渡动画"),
    "random": ("随机退场风味强度", "控制随机选中的各类退场动效表现张力"),
}

CUSTOM_COLOR_FIELDS: tuple[tuple[str, str], ...] = (
    ("bg_primary", "主背景色"),
    ("bg_surface", "卡片表层色"),
    ("accent", "主题强调色"),
    ("text_primary", "主文字色"),
)

DEFAULT_STYLE_PRESETS: dict[str, dict[str, Any]] = {
    "通用": {
        "text_color": "#fffeef",
        "stroke_color": "#d8a523",
        "shadow_color": "#000000",
        "stroke_enabled": True,
        "shadow_enabled": True,
        "glow_enabled": True,
        "glow_color": "#d8a523",
    },
    "心碎": {
        "text_color": "#b223cb",
        "stroke_color": "#991eaf",
        "shadow_color": "#000000",
        "stroke_enabled": True,
        "shadow_enabled": True,
        "glow_enabled": True,
        "glow_color": "#b223cb",
    },
    "指令": {
        "text_color": "#00ffff",
        "stroke_color": "#00aaff",
        "shadow_color": "#000000",
        "stroke_enabled": True,
        "shadow_enabled": True,
        "glow_enabled": True,
        "glow_color": "#00aaff",
    },
}

_X11_TILING_WMS: frozenset[str] = frozenset(
    {"i3", "bspwm", "awesome", "dwm", "qtile", "xmonad", "herbstluftwm"}
)


def _resolve_bundled_asset(name: str) -> Path | None:
    getter = getattr(_theme_mod, "get_asset_path", None)
    if callable(getter):
        try:
            found = getter(name)
            if found is not None and Path(found).is_file():
                return Path(found)
        except Exception:
            pass
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        mp = Path(meipass)
        candidates.extend([mp / "wuxian_lyric" / "assets" / name, mp / "assets" / name])
    candidates.append(Path(__file__).resolve().parent.parent / "assets" / name)
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def _load_default_wallpaper_pixmap() -> QPixmap | None:
    loader = getattr(_theme_mod, "load_default_cover_pixmap", None)
    if callable(loader):
        try:
            pix = loader()
            if isinstance(pix, QPixmap) and not pix.isNull():
                return pix
        except Exception:
            pass
    asset = _resolve_bundled_asset("default_cover.jpg")
    if asset is not None:
        pix = QPixmap(str(asset))
        if not pix.isNull():
            return pix
    return None


def _load_vinyl_default_pixmap(size: int, palette: ThemePalette) -> QPixmap:
    px = max(32, int(size))
    loader = getattr(_theme_mod, "load_octagram_logo_pixmap", None)
    if callable(loader):
        try:
            pix = loader(px, rounded=False)
            if isinstance(pix, QPixmap) and not pix.isNull():
                return pix
        except TypeError:
            try:
                pix = loader(px)
                if isinstance(pix, QPixmap) and not pix.isNull():
                    return pix
            except Exception:
                pass
        except Exception:
            pass
    asset = _resolve_bundled_asset("app_logo_256.png")
    if asset is not None:
        raw = QPixmap(str(asset))
        if not raw.isNull():
            return raw.scaled(
                px,
                px,
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
    return build_octagram_pixmap(px, palette)


def _format_ms(ms: int) -> str:
    total_sec = max(0, int(ms) // 1000)
    minutes, seconds = divmod(total_sec, 60)
    return f"{minutes:02d}:{seconds:02d}"


def _format_bytes(size: int) -> str:
    if size <= 0:
        return "未知大小"
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} MB"
    if size >= 1024:
        return f"{size / 1024:.0f} KB"
    return f"{size} B"


def _make_card(highlight: bool = False, subcard: bool = False, parent: QWidget | None = None) -> QFrame:
    card = QFrame(parent)
    if subcard:
        card.setObjectName("SubCard")
        card.setProperty("subcard", True)
    elif highlight:
        card.setObjectName("HighlightCard")
        card.setProperty("highlight", True)
    else:
        card.setObjectName("Card")
        card.setProperty("card", True)
    return card


def _make_section_label(text: str, parent: QWidget | None = None) -> QLabel:
    lbl = QLabel(text, parent)
    lbl.setProperty("section_title", True)
    return lbl


def _wrap_scroll_page(content: QWidget, parent: QWidget | None = None) -> QScrollArea:
    scroll = QScrollArea(parent)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll.setWidget(content)
    return scroll


def _set_status_badge(label: QLabel, text: str, status: str = "") -> None:
    label.setText(text)
    label.setProperty("status", status)
    label.setProperty("badge", status == "")
    label.style().unpolish(label)
    label.style().polish(label)


def _populate_bilingual_combo(combo: QComboBox) -> None:
    combo.clear()
    for mode_val, label in BILINGUAL_OPTIONS:
        combo.addItem(label, mode_val)


def _normalize_player_and_mode_pair(
    selected_player: str,
    mode_preference: str,
    *,
    changed_key: str = "",
) -> tuple[str, str]:
    """Keep `(selected_player, mode_preference)` 100% consistent via `config.normalize_player_and_mode_settings`."""
    sel = str(selected_player or "generic_music").strip() or "generic_music"
    pref = str(mode_preference or "auto").strip().lower()
    if pref not in ("auto", "normal", "super"):
        pref = "auto"

    norm_fn = getattr(_config_mod, "normalize_player_and_mode_settings", None)
    if callable(norm_fn):
        cfg_box: dict[str, Any] = {
            "general": {
                "selected_player": sel,
                "mode_preference": pref,
            }
        }
        api_key = "super_mode_preference" if changed_key in ("mode_preference", "super_mode_preference") else changed_key
        out = norm_fn(cfg_box, changed_key=api_key)
        gen = (out.get("general") if isinstance(out, dict) else None) or cfg_box["general"]
        out_sel = str(gen.get("selected_player") or sel).strip() or "generic_music"
        out_pref = str(gen.get("mode_preference") or gen.get("super_mode_preference") or pref).strip().lower()
        if out_pref not in ("auto", "normal", "super"):
            out_pref = "auto"
        return out_sel, out_pref

    sel_low = sel.lower()
    is_specific_non_splayer = sel_low in ("web_bridge", "netease", "qq", "kugou", "spotify") or sel_low.startswith("custom:")
    if changed_key in ("mode_preference", "super_mode_preference"):
        if pref == "super":
            sel = "splayer"
        elif pref in ("normal", "auto") and sel_low == "splayer":
            sel = "generic_music"
    elif changed_key == "selected_player":
        if sel_low == "splayer":
            pref = "super"
        elif is_specific_non_splayer:
            if pref == "super":
                pref = "normal"
        elif sel_low in ("generic_music", "generic_all"):
            if pref == "super":
                pref = "auto"
    else:
        if sel_low == "splayer" and pref != "super":
            pref = "super"
        elif is_specific_non_splayer and pref == "super":
            pref = "normal"
        elif sel_low in ("generic_music", "generic_all") and pref == "super":
            sel = "splayer"
    return sel, pref


def _set_combo_by_data(combo: QComboBox, value: Any, fallback_index: int = 0) -> None:
    idx = combo.findData(value)
    if idx < 0:
        idx = max(0, min(combo.count() - 1, fallback_index))
    if idx >= 0:
        combo.setCurrentIndex(idx)


def _valid_hex(color_str: Any, fallback: str) -> str:
    raw = str(color_str or "").strip()
    if raw:
        c = QColor(raw)
        if c.isValid():
            return c.name().upper()
    c_fb = QColor(fallback)
    return c_fb.name().upper() if c_fb.isValid() else "#FFFFFF"


def _make_color_swatch(tooltip: str, parent: QWidget | None = None) -> QPushButton:
    btn = QPushButton("", parent)
    btn.setObjectName("ColorSwatch")
    btn.setProperty("color_swatch", True)
    btn.setFixedSize(32, 26)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setToolTip(tooltip)
    return btn


def _apply_swatch_style(btn: QPushButton, color_hex: str, fallback: str = "#FFFFFF") -> str:
    clean = _valid_hex(color_hex, fallback)
    btn.setProperty("swatch_hex", clean)
    btn.setFixedSize(32, 26)
    btn.setStyleSheet(
        f"QPushButton#ColorSwatch {{"
        f" background-color: {clean};"
        f" border: 1.5px solid rgba(255, 255, 255, 0.50);"
        f" border-radius: 7px;"
        f" padding: 0px;"
        f" min-width: 32px; max-width: 32px;"
        f" min-height: 26px; max-height: 26px;"
        f"}}"
        f"QPushButton#ColorSwatch:hover {{"
        f" border: 2px solid #FFFFFF;"
        f"}}"
    )
    btn.setToolTip(f"当前颜色：{clean}（点击更改）")
    return clean


def _legacy_weight_to_qt6(weight_1_99: int, bold: bool = False) -> QFont.Weight:
    w = max(1, min(99, int(weight_1_99)))
    qt6_val = max(100, min(900, int(round(100 + (w - 1) * (800.0 / 98.0)))))
    if bold:
        qt6_val = max(700, qt6_val)
    return QFont.Weight(qt6_val)


class VinylCoverWidget(QWidget):
    """Rotating circular vinyl record widget displaying live album cover art or original Octagram emblem."""

    def __init__(self, palette: ThemePalette, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = palette
        self._cover_pixmap: QPixmap | None = None
        self._cover_key: bytes = b""
        self._default_emblem: QPixmap | None = None
        self._default_emblem_px: int = 0
        self._angle_deg: float = 0.0
        self._playing: bool = False

        self.setFixedSize(QSize(132, 132))
        self._spin_timer = QTimer(self)
        self._spin_timer.setInterval(40)  # Smooth 25fps spin only while playing
        self._spin_timer.timeout.connect(self._on_spin_tick)

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self._default_emblem = None
        self._default_emblem_px = 0
        self.update()

    def set_playing(self, playing: bool) -> None:
        playing = bool(playing)
        if self._playing == playing:
            return
        self._playing = playing
        if self._playing and self.isVisible():
            if not self._spin_timer.isActive():
                self._spin_timer.start()
        else:
            self._spin_timer.stop()
        self.update()

    def set_cover_bytes(self, raw_bytes: bytes) -> None:
        if raw_bytes == self._cover_key:
            return
        self._cover_key = raw_bytes
        if not raw_bytes:
            self._cover_pixmap = None
            self.update()
            return
        pix = QPixmap()
        if pix.loadFromData(raw_bytes):
            self._cover_pixmap = pix
        else:
            self._cover_pixmap = None
        self.update()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._playing and not self._spin_timer.isActive():
            self._spin_timer.start()

    def hideEvent(self, event) -> None:
        self._spin_timer.stop()
        super().hideEvent(event)

    def _on_spin_tick(self) -> None:
        if not self._playing or not self.isVisible():
            self._spin_timer.stop()
            return
        self._angle_deg = (self._angle_deg + 0.9) % 360.0
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        w = float(self.width())
        h = float(self.height())
        cx = w * 0.5
        cy = h * 0.5
        outer_r = min(w, h) * 0.48
        pal = self._palette

        # Ambient accent aura when playing
        halo = QRadialGradient(QPointF(cx, cy), outer_r * 1.06)
        glow_col = QColor(pal.accent)
        glow_col.setAlpha(72 if self._playing else 32)
        halo.setColorAt(0.68, glow_col)
        glow_zero = QColor(pal.accent)
        glow_zero.setAlpha(0)
        halo.setColorAt(1.0, glow_zero)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(halo)
        painter.drawEllipse(QPointF(cx, cy), outer_r * 1.04, outer_r * 1.04)

        # Rotate disc body
        painter.save()
        painter.translate(cx, cy)
        painter.rotate(self._angle_deg)

        # Outer vinyl body with glossy specular sheen
        disc_r = outer_r * 0.94
        vinyl_grad = QConicalGradient(0.0, 0.0, 35.0)
        vinyl_grad.setColorAt(0.00, QColor("#120D18"))
        vinyl_grad.setColorAt(0.22, QColor("#281E34"))
        vinyl_grad.setColorAt(0.48, QColor("#0E0914"))
        vinyl_grad.setColorAt(0.75, QColor("#251B30"))
        vinyl_grad.setColorAt(1.00, QColor("#120D18"))
        painter.setBrush(vinyl_grad)
        rim_col = QColor(pal.accent)
        rim_col.setAlpha(125 if self._playing else 75)
        painter.setPen(QPen(rim_col, 1.5))
        painter.drawEllipse(QPointF(0.0, 0.0), disc_r, disc_r)

        # Subtle vinyl grooves
        groove_pen = QPen(QColor(255, 255, 255, 22), 0.9)
        painter.setPen(groove_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for frac in (0.86, 0.79, 0.72):
            painter.drawEllipse(QPointF(0.0, 0.0), disc_r * frac, disc_r * frac)

        # Center album label art or original Octagram emblem
        art_r = disc_r * 0.64
        art_rect = QRectF(-art_r, -art_r, art_r * 2.0, art_r * 2.0)
        clip_path = QPainterPath()
        clip_path.addEllipse(art_rect)
        painter.save()
        painter.setClipPath(clip_path)
        if self._cover_pixmap is not None and not self._cover_pixmap.isNull():
            scaled = self._cover_pixmap.scaled(
                int(math.ceil(art_r * 2.0 * self.devicePixelRatioF())),
                int(math.ceil(art_r * 2.0 * self.devicePixelRatioF())),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            sx = (scaled.width() - scaled.height()) * 0.5
            if sx >= 0:
                src = QRectF(sx, 0.0, float(scaled.height()), float(scaled.height()))
            else:
                sy = (scaled.height() - scaled.width()) * 0.5
                src = QRectF(0.0, sy, float(scaled.width()), float(scaled.width()))
            painter.drawPixmap(art_rect, scaled, src)
        else:
            target_px = max(64, int(math.ceil(art_r * 2.0 * self.devicePixelRatioF())))
            if self._default_emblem is None or self._default_emblem_px != target_px:
                self._default_emblem = _load_vinyl_default_pixmap(target_px, pal)
                self._default_emblem_px = target_px
            emblem = self._default_emblem
            if emblem is not None and not emblem.isNull():
                side = float(min(emblem.width(), emblem.height()))
                sx = (emblem.width() - side) * 0.5
                sy = (emblem.height() - side) * 0.5
                painter.drawPixmap(art_rect, emblem, QRectF(sx, sy, side, side))
        painter.restore()

        # Subtle ring around cover art
        art_ring = QColor(pal.accent)
        art_ring.setAlpha(140)
        painter.setPen(QPen(art_ring, 1.4))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(art_rect)

        # Center vinyl spindle hole
        spindle_r = disc_r * 0.14
        painter.setBrush(QColor(pal.bg_primary))
        painter.setPen(QPen(QColor(pal.border), 1.4))
        painter.drawEllipse(QPointF(0.0, 0.0), spindle_r, spindle_r)
        painter.setBrush(QColor(pal.accent))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QPointF(0.0, 0.0), spindle_r * 0.36, spindle_r * 0.36)

        painter.restore()
        painter.end()


class _PlaybackVectorButton(QPushButton):
    """Crisp monochrome vector-painted playback button (prev / playpause / next) with zero emoji boxes."""

    def __init__(
        self,
        kind: str,
        tooltip: str,
        palette: ThemePalette,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__("", parent)
        self._kind = kind
        self._palette = palette
        self._playing = False
        self._hovered = False
        self._pressed = False
        self.setToolTip(tooltip)
        self.setAccessibleName(tooltip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        if kind == "playpause":
            self.setProperty("primary", True)

    @property
    def is_playing_icon(self) -> bool:
        return self._playing

    def set_playing(self, playing: bool) -> None:
        playing = bool(playing)
        if self._playing != playing:
            self._playing = playing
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
        self._pressed = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._pressed = False
        self.update()
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        pal = self._palette
        rect = QRectF(self.rect()).adjusted(0.75, 0.75, -0.75, -0.75)
        radius = 11.0

        if self._kind == "playpause":
            base = QColor(pal.accent)
            if self._pressed:
                bg = base.darker(118)
            elif self._hovered:
                bg = base.lighter(110)
            else:
                bg = base
            border = QColor(bg)
            lum = 0.299 * base.red() + 0.587 * base.green() + 0.114 * base.blue()
            fg = QColor("#160E1D" if lum >= 122 else "#FFFFFF")
        else:
            base = QColor(pal.bg_elevated)
            if self._pressed:
                bg = base.darker(116)
            elif self._hovered:
                bg = base.lighter(116)
            else:
                bg = base
            border = QColor(pal.accent if self._hovered else pal.text_primary)
            border.setAlpha(128 if self._hovered else 34)
            fg = QColor(pal.accent if self._hovered else pal.text_primary)

        if not self.isEnabled():
            bg.setAlpha(100)
            fg.setAlpha(110)

        p.setBrush(bg)
        p.setPen(QPen(border, 1.0))
        p.drawRoundedRect(rect, radius, radius)

        cx = rect.center().x()
        cy = rect.center().y()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(fg)

        if self._kind == "prev":
            p.drawRoundedRect(QRectF(cx - 6.2, cy - 5.2, 2.2, 10.4), 1.1, 1.1)
            tri = QPainterPath()
            tri.moveTo(cx - 2.8, cy)
            tri.lineTo(cx + 5.4, cy - 5.2)
            tri.lineTo(cx + 5.4, cy + 5.2)
            tri.closeSubpath()
            p.fillPath(tri, fg)
        elif self._kind == "next":
            p.drawRoundedRect(QRectF(cx + 4.0, cy - 5.2, 2.2, 10.4), 1.1, 1.1)
            tri = QPainterPath()
            tri.moveTo(cx + 2.8, cy)
            tri.lineTo(cx - 5.4, cy - 5.2)
            tri.lineTo(cx - 5.4, cy + 5.2)
            tri.closeSubpath()
            p.fillPath(tri, fg)
        elif self._kind == "playpause":
            if self._playing:
                p.drawRoundedRect(QRectF(cx - 4.4, cy - 5.5, 2.9, 11.0), 1.4, 1.4)
                p.drawRoundedRect(QRectF(cx + 1.5, cy - 5.5, 2.9, 11.0), 1.4, 1.4)
            else:
                tri = QPainterPath()
                tri.moveTo(cx - 3.4, cy - 5.8)
                tri.lineTo(cx + 5.8, cy)
                tri.lineTo(cx - 3.4, cy + 5.8)
                tri.closeSubpath()
                p.fillPath(tri, fg)

        p.end()


class MainWindow(QMainWindow):
    """Unified 6-tab Octagram dark-glass desktop control panel & system tray host."""

    # Configuration & overlay signals
    settings_changed = Signal()
    mode_settings_changed = Signal(str)  # mode_id: teleprompter | desktop_bar | dynamic_island
    mode_toggled = Signal(str, bool)
    display_area_preview_requested = Signal(object)  # DisplayAreaConfig
    focus_area_preview_requested = Signal(object, bool)
    theme_changed = Signal(object)  # ThemePalette
    lyric_config_changed = Signal()
    splayer_config_changed = Signal()

    # Wave 1/2 runtime & legacy art signals
    output_pause_toggled = Signal(bool)
    typography_reroll_requested = Signal()
    song_diy_changed = Signal()
    screen_calibrate_requested = Signal()
    panel_topmost_changed = Signal(bool)

    # Playback & lyric editor signals
    prev_requested = Signal()
    play_pause_requested = Signal()
    next_requested = Signal()
    edit_lyrics_requested = Signal()
    restore_online_lyrics_requested = Signal()
    refetch_lyrics_requested = Signal()

    # Dialog & external action signals
    feedback_requested = Signal()
    tutorial_requested = Signal()
    font_library_requested = Signal()
    linux_welcome_requested = Signal()
    release_announcement_requested = Signal()

    # Community plugin signals
    community_open_requested = Signal()
    community_install_requested = Signal()
    community_check_update_requested = Signal()
    community_uninstall_requested = Signal()

    # AI review & bilingual lyric workbench signals
    ai_workbench_requested = Signal()
    ai_badge_toggled = Signal(bool)

    # SPlayer actions
    splayer_reconnect_requested = Signal()
    splayer_export_plugins_requested = Signal()
    splayer_sync_plugins_requested = Signal()
    web_bridge_export_userscript_requested = Signal()
    web_bridge_export_extension_requested = Signal()
    web_bridge_cfg_changed = Signal()
    web_bridge_tutorial_requested = Signal()

    # App updater signals
    app_update_check_requested = Signal()
    app_update_download_install_requested = Signal()
    app_preview_update_download_install_requested = Signal()

    # Lifecycle signal
    quit_requested = Signal()

    def __init__(
        self,
        config: ConfigManager,
        *,
        overlay_helper: OverlayWindowHelper | None = None,
        system: SystemIntegration | None = None,
        env_info: DesktopEnvironmentInfo | None = None,
        palette: ThemePalette | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._config = config
        self._overlay_helper = overlay_helper
        self._system = system
        self._env_info = env_info or (
            system.environment_info()
            if system is not None
            else DesktopEnvironmentInfo(
                os_name="linux" if sys.platform.startswith("linux") else "windows",
                distro_name="Linux" if sys.platform.startswith("linux") else "Windows",
                session_type="x11" if sys.platform.startswith("linux") else "win32",
                desktop_env="Linux" if sys.platform.startswith("linux") else "Windows",
            )
        )
        self._palette: ThemePalette = palette or resolve_palette(config)
        self._syncing: bool = False
        self._last_changed_mode: OverlayModeId | None = None
        self._force_quit: bool = False
        self._linux_screenshot_hint_body: QLabel | None = None
        self._linux_screenshot_hint_text: str = ""
        self._sys_qpa_pill: QLabel | None = None
        self._sys_ls_lib_pill: QLabel | None = None
        self._sys_ls_proto_pill: QLabel | None = None
        self._sys_wm_compositor_pill: QLabel | None = None
        self._sys_wm_hint_box: QFrame | None = None
        self._sys_wm_hint_title: QLabel | None = None
        self._sys_wm_hint_edit: QPlainTextEdit | None = None
        self._sys_wm_hint_copy_btn: QPushButton | None = None
        self._sys_wm_hint_text: str = ""

        # Wallpaper & cached blurred background
        self._wallpaper_pixmap: QPixmap | None = None
        self._wallpaper_path_loaded: str = "__UNLOADED__"
        self._using_default_wallpaper: bool = False
        self._wallpaper_opacity: float = 0.28
        self._wallpaper_blur: int = 0
        self._wallpaper_render_cache_key: tuple[int, int, int, str, bool] | None = None
        self._wallpaper_render_cache_pix: QPixmap | None = None

        self._community_installed: bool = False
        self._community_version: str = ""
        self._community_busy: bool = False
        self._update_candidate: UpdateCandidate | None = None
        self._update_busy: bool = False
        self._latest_track: TrackInfo = TrackInfo()
        self._current_lyric_lines: list[tuple[int, str]] = []
        self._ai_badge_checked: bool = bool(
            self._config.get("ai_workbench", "desktop_badge", default=True)
        )
        self._ai_review_count: int = 0
        self._top_ai_context_menu: QMenu | None = None

        self.setWindowTitle(f"{APP_NAME} · v{APP_VERSION}")
        self.resize(1060, 760)
        self.setMinimumSize(940, 660)
        if bool(self._config.get("general", "panel_topmost", default=False)):
            self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)

        self._build_ui()
        self._setup_tray()
        self.apply_theme(self._palette)
        self.sync_from_config()
        self.refresh_system_integration_status()
        self.update_community_status(
            CommunityPluginStatus(
                installed=False,
                loaded=False,
                version="",
                plugin_dir=Path("."),
                entry_path=Path("."),
                has_session=False,
            )
        )

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def palette_model(self) -> ThemePalette:
        return self._palette

    @property
    def tabs(self) -> QTabWidget:
        return self._tabs

    @property
    def tray_icon(self) -> QSystemTrayIcon | None:
        return self._tray

    @property
    def display_area_card(self) -> DisplayAreaCard:
        return self._display_area_card

    @property
    def last_changed_mode(self) -> OverlayModeId | None:
        return self._last_changed_mode

    # ------------------------------------------------------------------
    # Top-level UI Construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        central = QWidget(self)
        central.setObjectName("MainCentral")
        central.setStyleSheet("QWidget#MainCentral { background: transparent; }")
        self.setCentralWidget(central)

        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        root.addWidget(self._build_top_bar())

        body_wrap = QWidget(central)
        body_wrap.setObjectName("BodyWrap")
        body_wrap.setStyleSheet("QWidget#BodyWrap { background: transparent; }")
        body_lay = QVBoxLayout(body_wrap)
        body_lay.setContentsMargins(16, 12, 16, 14)
        body_lay.setSpacing(10)

        self._tabs = QTabWidget(body_wrap)
        self._tabs.setDocumentMode(False)
        self._tabs.addTab(self._build_tab_play(), "播放")
        self._tabs.addTab(self._build_tab_display(), "形态与显示")
        self._tabs.addTab(self._build_tab_motion_font(), "动效与字体")
        self._tabs.addTab(self._build_tab_lyrics(), "词源与本地")
        self._tabs.addTab(self._build_tab_super(), "超级模式")
        self._tabs.addTab(self._build_tab_settings(), "设置")

        # Sleek current-page live search box on the right of the tab bar (Ctrl+F)
        corner_wrap = QWidget(self._tabs)
        corner_wrap.setObjectName("TabCornerWrap")
        corner_wrap.setStyleSheet("QWidget#TabCornerWrap { background: transparent; }")
        c_lay = QHBoxLayout(corner_wrap)
        c_lay.setContentsMargins(6, 2, 2, 4)
        c_lay.setSpacing(0)

        self._settings_filter = QLineEdit(corner_wrap)
        self._settings_filter.setObjectName("SettingsFilter")
        self._settings_filter.setPlaceholderText("搜索当前页设置… (Ctrl+F)")
        self._settings_filter.setClearButtonEnabled(True)
        self._settings_filter.setFixedWidth(214)
        self._settings_filter.setFixedHeight(30)
        self._settings_filter.textChanged.connect(self._on_filter_text_changed)
        c_lay.addWidget(self._settings_filter)

        self._tabs.setCornerWidget(corner_wrap, Qt.Corner.TopRightCorner)
        self._tabs.currentChanged.connect(self._on_tab_changed)

        self._search_shortcut = QShortcut(QKeySequence("Ctrl+F"), self)
        self._search_shortcut.activated.connect(self._focus_settings_filter)

        body_lay.addWidget(self._tabs, 1)
        root.addWidget(body_wrap, 1)

    def _focus_settings_filter(self) -> None:
        self._settings_filter.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self._settings_filter.selectAll()

    def _on_tab_changed(self, _index: int) -> None:
        if self._settings_filter.text():
            self._settings_filter.blockSignals(True)
            self._settings_filter.clear()
            self._settings_filter.blockSignals(False)
        self._restore_all_tab_cards()

    def _restore_all_tab_cards(self) -> None:
        for tab_idx in range(self._tabs.count()):
            scroll = self._tabs.widget(tab_idx)
            if not isinstance(scroll, QScrollArea):
                continue
            page = scroll.widget()
            if page is None or page.layout() is None:
                continue
            lay = page.layout()
            for i in range(lay.count()):
                w = lay.itemAt(i).widget()
                if w is not None:
                    w.setVisible(self._card_allowed(w))

    def _card_allowed(self, widget: QWidget) -> bool:
        if widget is self._gpu_banner:
            return self._gpu_banner_visible
        if widget is self._update_banner:
            return self._update_banner_visible and not self._update_banner_dismissed
        return True

    def _on_filter_text_changed(self, raw_query: str) -> None:
        query = raw_query.strip().lower()
        scroll = self._tabs.currentWidget()
        if not isinstance(scroll, QScrollArea):
            return
        page = scroll.widget()
        if page is None or page.layout() is None:
            return
        lay = page.layout()
        for i in range(lay.count()):
            w = lay.itemAt(i).widget()
            if w is None:
                continue
            if not self._card_allowed(w):
                w.hide()
                continue
            if not query:
                w.setVisible(True)
                continue
            is_card = (
                bool(w.property("card"))
                or bool(w.property("highlight"))
                or isinstance(w, DisplayAreaCard)
                or w.objectName() in ("Card", "HighlightCard")
            )
            if not is_card:
                continue
            haystack_parts: list[str] = []
            for child in w.findChildren(QLabel):
                haystack_parts.append(child.text())
            for child in w.findChildren(QCheckBox):
                haystack_parts.append(child.text())
            for child in w.findChildren(QPushButton):
                haystack_parts.append(child.text())
                if child.toolTip():
                    haystack_parts.append(child.toolTip())
            for child in w.findChildren(QComboBox):
                haystack_parts.append(child.currentText())
            matched = query in " ".join(haystack_parts).lower()
            w.setVisible(matched)

    def _build_top_bar(self) -> QFrame:
        bar = QFrame(self)
        bar.setObjectName("TopBar")
        bar.setFixedHeight(56)

        lay = QHBoxLayout(bar)
        lay.setContentsMargins(16, 6, 16, 6)
        lay.setSpacing(10)

        # Left brand emblem + title + status pills
        self._top_icon_lbl = QLabel(bar)
        self._top_icon_lbl.setFixedSize(32, 32)
        self._top_icon_lbl.setScaledContents(True)
        lay.addWidget(self._top_icon_lbl, 0, Qt.AlignmentFlag.AlignVCenter)

        brand_lbl = QLabel(f"{APP_NAME} · v{APP_VERSION}", bar)
        brand_lbl.setProperty("subheading", True)
        brand_lbl.setStyleSheet("font-size: 15px; font-weight: 700;")
        lay.addWidget(brand_lbl, 0, Qt.AlignmentFlag.AlignVCenter)

        self._mode_status_pill = QLabel("普通模式", bar)
        self._mode_status_pill.setProperty("badge", True)
        self._mode_status_pill.setFixedHeight(26)
        self._mode_status_pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self._mode_status_pill, 0, Qt.AlignmentFlag.AlignVCenter)

        self._env_pill = QLabel(self._format_env_pill_text(), bar)
        self._env_pill.setProperty("status", "ok" if not self._env_info.gnome_wayland_limited else "warn")
        self._env_pill.setFixedHeight(26)
        self._env_pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self._env_pill, 0, Qt.AlignmentFlag.AlignVCenter)

        lay.addStretch(1)

        # Right CTAs: AI Workbench + Community + Warm Feedback + Beginner Tutorial
        self._top_ai_btn = QPushButton("✦ AI 乐评", bar)
        self._top_ai_btn.setProperty("tonal", True)
        self._top_ai_btn.setFixedHeight(34)
        self._top_ai_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._top_ai_btn.setToolTip(
            "阅读 AI 乐评历史（0 条），右键可显示或隐藏桌面悬浮入口。"
        )
        self._top_ai_btn.clicked.connect(lambda _checked=False: self.ai_workbench_requested.emit())
        self._top_ai_btn.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._top_ai_btn.customContextMenuRequested.connect(self._on_top_ai_context_menu)
        lay.addWidget(self._top_ai_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        self._top_community_btn = QPushButton("✦ 下载社区插件", bar)
        self._top_community_btn.setProperty("primary", True)
        self._top_community_btn.setFixedHeight(34)
        self._top_community_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._top_community_btn.clicked.connect(self._on_community_primary_clicked)
        lay.addWidget(self._top_community_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        self._top_feedback_btn = QPushButton("💬 提交反馈", bar)
        self._top_feedback_btn.setObjectName("WarmFeedbackButton")
        self._top_feedback_btn.setFixedHeight(34)
        self._top_feedback_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._top_feedback_btn.clicked.connect(self.feedback_requested.emit)
        lay.addWidget(self._top_feedback_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        self._top_tutorial_btn = QPushButton("📖 新手教程", bar)
        self._top_tutorial_btn.setFixedHeight(34)
        self._top_tutorial_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._top_tutorial_btn.clicked.connect(self.tutorial_requested.emit)
        lay.addWidget(self._top_tutorial_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        return bar

    def _build_top_ai_menu(self) -> QMenu:
        menu = QMenu(self._top_ai_btn if hasattr(self, "_top_ai_btn") else self)
        open_action = menu.addAction("打开 AI 乐评工作台")
        open_action.triggered.connect(lambda _checked=False: self.ai_workbench_requested.emit())
        toggle_action = menu.addAction("显示或隐藏桌面悬浮入口")
        toggle_action.triggered.connect(
            lambda _checked=False: self._apply_ai_badge_toggle(not self._ai_badge_checked)
        )
        return menu

    def _build_top_ai_context_menu(self) -> QMenu:
        return self._build_top_ai_menu()

    def _on_top_ai_context_menu(self, point) -> None:
        menu = self._build_top_ai_menu()
        self._top_ai_context_menu = menu
        try:
            pos = self._top_ai_btn.mapToGlobal(point)
        except Exception:
            pos = point
        menu.popup(pos)

    def _on_top_ai_clicked(self) -> None:
        self.ai_workbench_requested.emit()

    def _format_env_pill_text(self) -> str:
        env = self._env_info
        if env.os_name == "linux":
            sess = (env.session_type or "X11").upper()
            if sess == "WAYLAND":
                return "Linux Wayland"
            if sess == "X11":
                return "Linux X11"
            return f"Linux {sess}"
        return "Windows"

    # ------------------------------------------------------------------
    # Tab 0: 「播放」
    # ------------------------------------------------------------------

    def _build_tab_play(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(6, 4, 10, 6)
        lay.setSpacing(10)

        self._gpu_banner_dismissed = False
        self._gpu_banner_recommended = False
        self._gpu_banner_visible = False
        self._gpu_banner = _make_card(highlight=True, parent=page)
        gpu_lay = QVBoxLayout(self._gpu_banner)
        gpu_lay.setContentsMargins(12, 8, 12, 8)
        gpu_lay.setSpacing(4)
        self._gpu_banner_text = QLabel()
        self._gpu_banner_text.setTextFormat(Qt.TextFormat.PlainText)
        self._gpu_banner_text.setWordWrap(True)
        gpu_lay.addWidget(self._gpu_banner_text)
        actions = QHBoxLayout()
        self._home_force_gpu_btn = QPushButton("⚡ 仍强行启用 GPU")
        self._home_force_gpu_btn.clicked.connect(self._force_gpu)
        actions.addWidget(self._home_force_gpu_btn)
        self._home_retro_btn = QPushButton("🕹️ 开启复古极速模式")
        self._home_retro_btn.clicked.connect(lambda: self._retro_mode_cb.setChecked(True))
        actions.addWidget(self._home_retro_btn)
        actions.addStretch()
        self._gpu_banner_close = QPushButton("✕")
        self._gpu_banner_close.setToolTip("本次运行不再提示")
        self._gpu_banner_close.setAccessibleName("关闭显卡性能提示")
        self._gpu_banner_close.clicked.connect(self._dismiss_gpu_banner)
        actions.addWidget(self._gpu_banner_close)
        gpu_lay.addLayout(actions)
        self._gpu_banner.hide()
        lay.addWidget(self._gpu_banner)

        self._update_banner_visible = False
        self._update_banner_dismissed = False
        self._update_banner = _make_card(highlight=True, parent=page)
        update_row = QHBoxLayout(self._update_banner)
        update_row.setContentsMargins(16, 10, 12, 10)
        self._update_banner_text = QLabel()
        self._update_banner_text.setTextFormat(Qt.TextFormat.PlainText)
        self._update_banner_text.setWordWrap(True)
        update_row.addWidget(self._update_banner_text, 1)
        self._update_banner_btn = QPushButton("立即静默升级")
        self._update_banner_btn.setProperty("primary", True)
        self._update_banner_btn.setMinimumHeight(34)
        self._update_banner_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._update_banner_btn.clicked.connect(self.app_update_download_install_requested.emit)
        update_row.addWidget(self._update_banner_btn)
        self._update_banner_close = QPushButton("✕")
        self._update_banner_close.setToolTip("本次运行不再显示更新横幅")
        self._update_banner_close.setAccessibleName("关闭更新提示")
        self._update_banner_close.clicked.connect(self._dismiss_update_banner)
        update_row.addWidget(self._update_banner_close)
        self._update_banner.hide()
        lay.addWidget(self._update_banner)

        # 1. Prominent slim top Community Plugin quick card
        self._home_comm_card = _make_card(highlight=True, parent=page)
        c_lay = QHBoxLayout(self._home_comm_card)
        c_lay.setContentsMargins(16, 12, 16, 12)
        c_lay.setSpacing(12)

        c_text = QVBoxLayout()
        c_text.setSpacing(2)
        self._home_comm_title = QLabel("巴士乐友广场（可选社区插件）")
        self._home_comm_title.setProperty("subheading", True)
        self._home_comm_sub = QLabel("纯插件化按需安装，未下载时零后台社区联网，支持官方 SHA-256 校验。")
        self._home_comm_sub.setProperty("muted", True)
        self._home_comm_sub.setWordWrap(True)
        c_text.addWidget(self._home_comm_title)
        c_text.addWidget(self._home_comm_sub)
        c_lay.addLayout(c_text, 1)

        self._home_comm_progress = QProgressBar()
        self._home_comm_progress.setFixedWidth(130)
        self._home_comm_progress.setFixedHeight(14)
        self._home_comm_progress.setVisible(False)
        c_lay.addWidget(self._home_comm_progress)

        self._home_comm_primary_btn = QPushButton("↓ 下载社区插件")
        self._home_comm_primary_btn.setProperty("primary", True)
        self._home_comm_primary_btn.setMinimumHeight(34)
        self._home_comm_primary_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._home_comm_primary_btn.clicked.connect(self._on_community_primary_clicked)
        c_lay.addWidget(self._home_comm_primary_btn)

        self._home_comm_update_btn = QPushButton("检查更新")
        self._home_comm_update_btn.setProperty("tonal", True)
        self._home_comm_update_btn.setMinimumHeight(34)
        self._home_comm_update_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._home_comm_update_btn.setVisible(False)
        self._home_comm_update_btn.clicked.connect(self.community_check_update_requested.emit)
        c_lay.addWidget(self._home_comm_update_btn)

        lay.addWidget(self._home_comm_card)

        # 2. Now-Playing Hero Card with rotating Vinyl Album Cover
        hero = _make_card(parent=page)
        h_lay = QHBoxLayout(hero)
        h_lay.setContentsMargins(20, 18, 20, 18)
        h_lay.setSpacing(20)

        self._vinyl = VinylCoverWidget(self._palette, hero)
        h_lay.addWidget(self._vinyl, 0, Qt.AlignmentFlag.AlignVCenter)

        info_col = QVBoxLayout()
        info_col.setSpacing(8)

        meta_top = QHBoxLayout()
        meta_top.setSpacing(8)
        self._player_badge = QLabel("待机中 · 等待播放器")
        self._player_badge.setProperty("badge", True)
        meta_top.addWidget(self._player_badge)

        self._lyric_source_badge = QLabel("词源就绪")
        self._lyric_source_badge.setProperty("status", "ok")
        self._lyric_source_badge.setVisible(False)
        meta_top.addWidget(self._lyric_source_badge)

        meta_top.addStretch(1)

        self._time_lbl = QLabel("00:00 / 00:00")
        self._time_lbl.setProperty("muted", True)
        meta_top.addWidget(self._time_lbl)
        info_col.addLayout(meta_top)

        self._track_title_lbl = QLabel("尚未检测到正在播放的音乐")
        self._track_title_lbl.setProperty("heading", True)
        self._track_title_lbl.setWordWrap(True)
        info_col.addWidget(self._track_title_lbl)

        self._track_artist_lbl = QLabel("打开任意音乐播放器（支持 MPRIS2 / GSMTC / SPlayer-Next）即可自动识别并浮现双语歌词")
        self._track_artist_lbl.setProperty("muted", True)
        self._track_artist_lbl.setWordWrap(True)
        info_col.addWidget(self._track_artist_lbl)

        # Live lyric preview pill box
        lyric_box = _make_card(subcard=True, parent=hero)
        lb_lay = QVBoxLayout(lyric_box)
        lb_lay.setContentsMargins(14, 10, 14, 10)
        lb_lay.setSpacing(3)
        self._lyric_primary_preview = QLabel("♪ 当前歌词将在此处实时预览")
        self._lyric_primary_preview.setProperty("subheading", True)
        self._lyric_primary_preview.setWordWrap(True)
        self._lyric_secondary_preview = QLabel("支持逐字流光扫色与三形态独立双语显示")
        self._lyric_secondary_preview.setProperty("muted", True)
        self._lyric_secondary_preview.setWordWrap(True)
        lb_lay.addWidget(self._lyric_primary_preview)
        lb_lay.addWidget(self._lyric_secondary_preview)
        info_col.addWidget(lyric_box)

        # Playback controls + Quick Edit + Single-Song DIY + Output Pause + Feedback
        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(8)

        self._prev_btn = _PlaybackVectorButton("prev", "上一曲", self._palette, hero)
        self._prev_btn.setFixedSize(40, 36)
        self._prev_btn.clicked.connect(self.prev_requested.emit)
        ctrl_row.addWidget(self._prev_btn)

        self._play_pause_btn = _PlaybackVectorButton("playpause", "播放 / 暂停", self._palette, hero)
        self._play_pause_btn.setFixedSize(48, 36)
        self._play_pause_btn.clicked.connect(self.play_pause_requested.emit)
        ctrl_row.addWidget(self._play_pause_btn)

        self._next_btn = _PlaybackVectorButton("next", "下一曲", self._palette, hero)
        self._next_btn.setFixedSize(40, 36)
        self._next_btn.clicked.connect(self.next_requested.emit)
        ctrl_row.addWidget(self._next_btn)

        ctrl_row.addSpacing(4)

        edit_btn = QPushButton("✎ 编辑歌词 / ±10s")
        edit_btn.setProperty("tonal", True)
        edit_btn.setFixedHeight(36)
        edit_btn.setToolTip("手动编辑当前歌曲歌词或微调 ±10 秒时间轴偏移")
        edit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        edit_btn.clicked.connect(self.edit_lyrics_requested.emit)
        ctrl_row.addWidget(edit_btn)

        self._home_diy_btn = QPushButton("✦ 单曲 DIY")
        self._home_diy_btn.setProperty("tonal", True)
        self._home_diy_btn.setFixedHeight(36)
        self._home_diy_btn.setToolTip("为当前歌曲单独定制字体、颜色、描边发光与入场动效")
        self._home_diy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._home_diy_btn.clicked.connect(self._open_song_diy_dialog)
        ctrl_row.addWidget(self._home_diy_btn)

        self._output_pause_btn = QPushButton("暂停输出")
        self._output_pause_btn.setProperty("pill", True)
        self._output_pause_btn.setCheckable(True)
        self._output_pause_btn.setFixedHeight(36)
        self._output_pause_btn.setToolTip("临时隐藏全部悬浮歌词输出（不暂停音乐播放）")
        self._output_pause_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._output_pause_btn.toggled.connect(self._on_output_pause_toggled)
        ctrl_row.addWidget(self._output_pause_btn)

        ctrl_row.addStretch(1)

        self._home_feedback_btn = QPushButton("💬 提交反馈")
        self._home_feedback_btn.setObjectName("WarmFeedbackButton")
        self._home_feedback_btn.setFixedHeight(36)
        self._home_feedback_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._home_feedback_btn.clicked.connect(self.feedback_requested.emit)
        ctrl_row.addWidget(self._home_feedback_btn)

        info_col.addLayout(ctrl_row)
        h_lay.addLayout(info_col, 1)

        # 2.5. Strict Player Connection & Lyric Source Card (legacy v2.1.1 parity)
        conn_src_card = _make_card(parent=page)
        cs_lay = QVBoxLayout(conn_src_card)
        cs_lay.setContentsMargins(16, 11, 16, 11)
        cs_lay.setSpacing(8)

        cs_lay.addWidget(_make_section_label("连接与词源 · 严格按所选播放器同步"))

        # Row 1: Strict Player Selector + live status pill
        p_row = QHBoxLayout()
        p_row.setSpacing(10)
        p_lbl = QLabel("播放器：")
        p_lbl.setFixedWidth(58)
        self._home_player_combo = QComboBox()
        for pid, plabel in PLAYER_CONNECTION_CHOICES:
            self._home_player_combo.addItem(plabel, pid)
        self._home_player_combo.setToolTip(
            "通用模式可接收网页伴侣直连。仅音乐模式会过滤普通浏览器会话，B 站与 YouTube 需在网页中手动开启。"
        )
        self._home_player_combo.currentIndexChanged.connect(self._on_home_player_changed)
        p_row.addWidget(p_lbl)
        p_row.addWidget(self._home_player_combo, 1)

        self._home_player_hint = QLabel("仅音乐 · 屏蔽视频/浏览器")
        self._home_player_hint.setProperty("status", "ok")
        self._home_player_hint.setFixedHeight(26)
        self._home_player_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        p_row.addWidget(self._home_player_hint)
        cs_lay.addLayout(p_row)

        # Row 2: Lyric Source + Mixed Toggle + Priority Jump + Instant Refetch
        l_row = QHBoxLayout()
        l_row.setSpacing(10)
        l_lbl = QLabel("歌词源：")
        l_lbl.setFixedWidth(58)
        self._home_lyric_source_combo = QComboBox()
        for sid, slabel in HOME_LYRIC_SOURCE_CHOICES:
            self._home_lyric_source_combo.addItem(slabel, sid)
        self._home_lyric_source_combo.setMinimumWidth(120)
        self._home_lyric_source_combo.setToolTip("关闭「混合词源」后固定使用此处选中的单歌词源")
        self._home_lyric_source_combo.currentIndexChanged.connect(self._on_home_lyric_source_changed)
        l_row.addWidget(l_lbl)
        l_row.addWidget(self._home_lyric_source_combo, 1)

        self._home_mixed_source_cb = QCheckBox("混合词源")
        self._home_mixed_source_cb.setToolTip("按「词源与本地」中的优先级自动依次匹配最佳双语/逐字歌词")
        self._home_mixed_source_cb.toggled.connect(self._on_home_mixed_source_toggled)
        l_row.addWidget(self._home_mixed_source_cb)

        self._home_priority_btn = QPushButton("优先…")
        self._home_priority_btn.setProperty("tonal", True)
        self._home_priority_btn.setFixedHeight(32)
        self._home_priority_btn.setToolTip("前往「词源与本地」调整混合词源优先级顺序")
        self._home_priority_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._home_priority_btn.clicked.connect(lambda: self._tabs.setCurrentIndex(3))
        l_row.addWidget(self._home_priority_btn)

        self._home_refetch_lyric_btn = QPushButton("↻ 重新读取歌词")
        self._home_refetch_lyric_btn.setProperty("tonal", True)
        self._home_refetch_lyric_btn.setFixedHeight(32)
        self._home_refetch_lyric_btn.setToolTip("立即清除当前歌曲词源缓存并重新读取在线歌词")
        self._home_refetch_lyric_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._home_refetch_lyric_btn.clicked.connect(self.refetch_lyrics_requested.emit)
        l_row.addWidget(self._home_refetch_lyric_btn)
        cs_lay.addLayout(l_row)

        web_row = QHBoxLayout()
        web_row.setSpacing(8)
        web_row.addWidget(_make_section_label("🌐 网页听歌伴侣"))
        self._home_web_status_pill = QLabel("等待网页 · 14569")
        self._home_web_status_pill.setTextFormat(Qt.TextFormat.PlainText)
        self._home_web_status_pill.setProperty("status", "warn")
        self._home_web_status_pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._home_web_status_pill.setFixedHeight(26)
        web_row.addWidget(self._home_web_status_pill)
        web_row.addStretch(1)
        for text, role, signal in (
            ("📖 使用教程", "primary", self.web_bridge_tutorial_requested),
            ("📦 导出扩展", "tonal", self.web_bridge_export_extension_requested),
            ("📜 油猴脚本", "tonal", self.web_bridge_export_userscript_requested),
        ):
            button = QPushButton(text)
            button.setProperty(role, True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, action=signal: action.emit())
            web_row.addWidget(button)
        cs_lay.addLayout(web_row)

        # Keep the connection controls above the larger now-playing artwork.
        lay.addWidget(conn_src_card)
        lay.addWidget(hero)

        # 3. Quick 3-Mode Simultaneous Toggle Strip
        strip_card = _make_card(parent=page)
        s_lay = QVBoxLayout(strip_card)
        s_lay.setContentsMargins(18, 14, 18, 16)
        s_lay.setSpacing(12)

        s_head = QHBoxLayout()
        s_title = _make_section_label("三形态快捷总控 · 支持任意 1 / 2 / 3 种同时开启")
        s_hint = QLabel("每个形态的双语设置严格隔离，互不影响")
        s_hint.setProperty("muted", True)
        s_head.addWidget(s_title)
        s_head.addStretch(1)
        s_head.addWidget(s_hint)
        s_lay.addLayout(s_head)

        strip_row = QHBoxLayout()
        strip_row.setSpacing(12)

        self._quick_mode_toggles: dict[OverlayModeId, QPushButton] = {}
        self._quick_mode_bilingual: dict[OverlayModeId, QComboBox] = {}

        mode_specs: tuple[tuple[OverlayModeId, str, str], ...] = (
            ("teleprompter", "3D 艺术提词", "全屏艺术字 · 弹幕显示区域"),
            ("desktop_bar", "传统桌面歌词", "三套底板 · 自由拖拽与锁定"),
            ("dynamic_island", "顶部灵动岛", "贴顶刘海 / 胶囊 · 悬停避让"),
        )
        for mode_id, title, desc in mode_specs:
            tile = _make_card(subcard=True, parent=strip_card)
            t_lay = QVBoxLayout(tile)
            t_lay.setContentsMargins(14, 12, 14, 12)
            t_lay.setSpacing(8)

            top_r = QHBoxLayout()
            t_lbl = QLabel(title)
            t_lbl.setProperty("subheading", True)
            toggle_btn = QPushButton("已开启")
            toggle_btn.setProperty("pill", True)
            toggle_btn.setCheckable(True)
            toggle_btn.setMinimumWidth(72)
            toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            toggle_btn.toggled.connect(lambda checked, m=mode_id: self._on_mode_enabled_changed(m, checked))
            top_r.addWidget(t_lbl, 1)
            top_r.addWidget(toggle_btn)
            t_lay.addLayout(top_r)

            d_lbl = QLabel(desc)
            d_lbl.setProperty("muted", True)
            t_lay.addWidget(d_lbl)

            bi_row = QHBoxLayout()
            bi_lbl = QLabel("双语显示")
            bi_lbl.setProperty("muted", True)
            bi_combo = QComboBox()
            _populate_bilingual_combo(bi_combo)
            bi_combo.currentIndexChanged.connect(
                lambda _idx, m=mode_id, cb=bi_combo: self._on_mode_bilingual_changed(m, str(cb.currentData()))
            )
            bi_row.addWidget(bi_lbl)
            bi_row.addWidget(bi_combo, 1)
            t_lay.addLayout(bi_row)

            self._quick_mode_toggles[mode_id] = toggle_btn
            self._quick_mode_bilingual[mode_id] = bi_combo
            strip_row.addWidget(tile, 1)

        s_lay.addLayout(strip_row)
        lay.addWidget(strip_card)
        lay.addStretch(1)

        return _wrap_scroll_page(page, self)

    # ------------------------------------------------------------------
    # Tab 1: 「形态与显示」 — Clean 6-Card High-Frequency-First Architecture
    # ------------------------------------------------------------------

    def _build_tab_display(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(6, 6, 10, 14)
        lay.setSpacing(14)

        self._detail_mode_checks: dict[OverlayModeId, QCheckBox] = {}
        self._detail_mode_bilingual: dict[OverlayModeId, QComboBox] = {}

        # ==============================================================
        # Card 1: 3D 艺术提词 · 外观与材质
        # ==============================================================
        tp_style_card = _make_card(parent=page)
        ts_lay = QVBoxLayout(tp_style_card)
        ts_lay.setContentsMargins(18, 16, 18, 16)
        ts_lay.setSpacing(11)

        # Header row: enable + bilingual + translation scale + gap + live preview toggle
        tp_head = QHBoxLayout()
        tp_head.setSpacing(10)
        self._tp_enable_cb = QCheckBox("开启 3D 艺术提词")
        self._tp_enable_cb.setProperty("subheading", True)
        self._tp_enable_cb.toggled.connect(lambda c: self._on_mode_enabled_changed("teleprompter", c))
        tp_head.addWidget(self._tp_enable_cb)
        tp_head.addStretch(1)

        tp_head.addWidget(QLabel("双语："))
        self._tp_bi_combo = QComboBox()
        _populate_bilingual_combo(self._tp_bi_combo)
        self._tp_bi_combo.currentIndexChanged.connect(
            lambda _i: self._on_mode_bilingual_changed("teleprompter", str(self._tp_bi_combo.currentData()))
        )
        tp_head.addWidget(self._tp_bi_combo)

        tp_head.addWidget(QLabel("译文字号："))
        self._tp_trans_scale_spin = QSpinBox()
        self._tp_trans_scale_spin.setRange(45, 100)
        self._tp_trans_scale_spin.setSuffix("%")
        self._tp_trans_scale_spin.setFixedWidth(74)
        self._tp_trans_scale_spin.valueChanged.connect(
            lambda v: self._set_cfg_and_emit("overlays", "teleprompter", "translation_scale_pct", int(v))
        )
        tp_head.addWidget(self._tp_trans_scale_spin)

        tp_head.addWidget(QLabel("双语间距："))
        self._tp_trans_gap_spin = QSpinBox()
        self._tp_trans_gap_spin.setRange(0, 40)
        self._tp_trans_gap_spin.setSuffix(" px")
        self._tp_trans_gap_spin.setFixedWidth(76)
        self._tp_trans_gap_spin.valueChanged.connect(
            lambda v: self._set_cfg_and_emit("overlays", "teleprompter", "translation_gap_px", int(v))
        )
        tp_head.addWidget(self._tp_trans_gap_spin)

        self._tp_preview_toggle_btn = QPushButton("◎ 预览")
        self._tp_preview_toggle_btn.setProperty("pill", True)
        self._tp_preview_toggle_btn.setCheckable(True)
        self._tp_preview_toggle_btn.setFixedHeight(30)
        self._tp_preview_toggle_btn.setToolTip("展开或收起 3D 艺术字外观材质实时预览")
        self._tp_preview_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._tp_preview_toggle_btn.toggled.connect(self._on_art_preview_toggled)
        tp_head.addWidget(self._tp_preview_toggle_btn)
        ts_lay.addLayout(tp_head)

        self._detail_mode_checks["teleprompter"] = self._tp_enable_cb
        self._detail_mode_bilingual["teleprompter"] = self._tp_bi_combo

        # Collapsible live ArtPreviewStageWidget (collapsed by default)
        self._art_preview_stage = ArtPreviewStageWidget(self._palette, tp_style_card)
        self._art_preview_stage.setVisible(False)
        ts_lay.addWidget(self._art_preview_stage)

        # Style presets CRUD row
        preset_row = QHBoxLayout()
        preset_row.setSpacing(8)
        preset_row.addWidget(QLabel("外观预设："))
        self._tp_style_preset_combo = QComboBox()
        self._tp_style_preset_combo.setMinimumWidth(140)
        self._tp_style_preset_combo.currentIndexChanged.connect(self._on_style_preset_selected)
        preset_row.addWidget(self._tp_style_preset_combo, 1)

        add_preset_btn = QPushButton("+ 新建")
        add_preset_btn.setProperty("tonal", True)
        add_preset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        add_preset_btn.clicked.connect(self._on_style_preset_new)
        preset_row.addWidget(add_preset_btn)

        upd_preset_btn = QPushButton("更新")
        upd_preset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        upd_preset_btn.clicked.connect(self._on_style_preset_update)
        preset_row.addWidget(upd_preset_btn)

        ren_preset_btn = QPushButton("重命名")
        ren_preset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        ren_preset_btn.clicked.connect(self._on_style_preset_rename)
        preset_row.addWidget(ren_preset_btn)

        del_preset_btn = QPushButton("- 删除")
        del_preset_btn.setProperty("danger", True)
        del_preset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        del_preset_btn.clicked.connect(self._on_style_preset_delete)
        preset_row.addWidget(del_preset_btn)
        ts_lay.addLayout(preset_row)

        # Colors & outlines row
        color_row = QHBoxLayout()
        color_row.setSpacing(10)

        color_row.addWidget(QLabel("文字色："))
        self._tp_text_color_btn = _make_color_swatch("选择歌词主体文字颜色", tp_style_card)
        self._tp_text_color_btn.clicked.connect(
            lambda: self._pick_tp_color("text_color", "选择歌词文字颜色", self._palette.lyric_primary)
        )
        color_row.addWidget(self._tp_text_color_btn)

        self._tp_shadow_cb = QCheckBox("阴影")
        self._tp_shadow_cb.toggled.connect(
            lambda v: self._set_cfg_and_emit("overlays", "teleprompter", "shadow_enabled", bool(v))
        )
        color_row.addWidget(self._tp_shadow_cb)
        self._tp_shadow_color_btn = _make_color_swatch("选择文字阴影颜色", tp_style_card)
        self._tp_shadow_color_btn.clicked.connect(
            lambda: self._pick_tp_color("shadow_color", "选择文字阴影颜色", "#000000")
        )
        color_row.addWidget(self._tp_shadow_color_btn)

        self._tp_stroke_cb = QCheckBox("描边")
        self._tp_stroke_cb.toggled.connect(
            lambda v: self._set_cfg_and_emit("overlays", "teleprompter", "stroke_enabled", bool(v))
        )
        color_row.addWidget(self._tp_stroke_cb)
        self._tp_stroke_color_btn = _make_color_swatch("选择描边颜色", tp_style_card)
        self._tp_stroke_color_btn.clicked.connect(
            lambda: self._pick_tp_color("stroke_color", "选择描边颜色", "#261A30")
        )
        color_row.addWidget(self._tp_stroke_color_btn)

        color_row.addWidget(QLabel("粗细："))
        self._tp_stroke_width_spin = QDoubleSpinBox()
        self._tp_stroke_width_spin.setRange(0.0, 10.0)
        self._tp_stroke_width_spin.setSingleStep(0.1)
        self._tp_stroke_width_spin.setDecimals(1)
        self._tp_stroke_width_spin.setSuffix(" px")
        self._tp_stroke_width_spin.setFixedWidth(80)
        self._tp_stroke_width_spin.valueChanged.connect(
            lambda v: self._set_cfg_and_emit("overlays", "teleprompter", "stroke_width", round(float(v), 2))
        )
        color_row.addWidget(self._tp_stroke_width_spin)

        color_row.addStretch(1)

        self._tp_cover_follow_cb = QCheckBox("歌词颜色跟随封面")
        self._tp_cover_follow_cb.setToolTip("自动从当前专辑封面提取明亮主题色用于艺术提词（单曲 DIY 优先级更高）")
        self._tp_cover_follow_cb.toggled.connect(
            lambda v: self._set_cfg_and_emit("overlays", "teleprompter", "cover_color_follow", bool(v))
        )
        color_row.addWidget(self._tp_cover_follow_cb)
        ts_lay.addLayout(color_row)

        # Soft glow row
        glow_row = QHBoxLayout()
        glow_row.setSpacing(10)
        self._tp_glow_cb = QCheckBox("柔光光晕")
        self._tp_glow_cb.toggled.connect(
            lambda v: self._set_cfg_and_emit("overlays", "teleprompter", "glow_enabled", bool(v))
        )
        glow_row.addWidget(self._tp_glow_cb)

        glow_row.addWidget(QLabel("发光色："))
        self._tp_glow_color_btn = _make_color_swatch("选择柔光光晕颜色", tp_style_card)
        self._tp_glow_color_btn.clicked.connect(
            lambda: self._pick_tp_color("glow_color", "选择柔光光晕颜色", self._palette.lyric_glow)
        )
        glow_row.addWidget(self._tp_glow_color_btn)

        glow_row.addWidget(QLabel("扩散："))
        self._tp_glow_size_slider, self._tp_glow_size_lbl = self._make_inline_slider(
            0, 48, " px", lambda v: self._set_cfg_and_emit("overlays", "teleprompter", "glow_size", int(v))
        )
        glow_row.addWidget(self._tp_glow_size_slider, 1)
        glow_row.addWidget(self._tp_glow_size_lbl)
        glow_row.addSpacing(8)

        glow_row.addWidget(QLabel("强度："))
        self._tp_glow_alpha_slider, self._tp_glow_alpha_lbl = self._make_inline_slider(
            0, 255, "", lambda v: self._set_cfg_and_emit("overlays", "teleprompter", "glow_alpha", int(v))
        )
        glow_row.addWidget(self._tp_glow_alpha_slider, 1)
        glow_row.addWidget(self._tp_glow_alpha_lbl)
        ts_lay.addLayout(glow_row)

        # Opacity, font weight, bold/italic, karaoke row
        look_row = QHBoxLayout()
        look_row.setSpacing(10)
        look_row.addWidget(QLabel("透明度："))
        self._tp_opacity_slider, self._tp_opacity_lbl = self._make_inline_slider(
            10, 100, "%", lambda v: self._set_cfg_and_emit("overlays", "teleprompter", "lyric_opacity", int(v))
        )
        look_row.addWidget(self._tp_opacity_slider, 1)
        look_row.addWidget(self._tp_opacity_lbl)
        look_row.addSpacing(8)

        look_row.addWidget(QLabel("字重："))
        self._tp_weight_slider, self._tp_weight_lbl = self._make_inline_slider(
            1, 99, "", self._on_tp_weight_changed
        )
        look_row.addWidget(self._tp_weight_slider, 1)
        look_row.addWidget(self._tp_weight_lbl)
        look_row.addSpacing(8)

        self._tp_bold_cb = QCheckBox("粗体")
        self._tp_bold_cb.toggled.connect(self._on_tp_bold_toggled)
        self._tp_italic_cb = QCheckBox("斜体")
        self._tp_italic_cb.toggled.connect(self._on_tp_italic_toggled)
        self._tp_karaoke_cb = QCheckBox("逐字卡拉OK流光")
        self._tp_karaoke_cb.toggled.connect(
            lambda v: self._set_cfg_and_emit("overlays", "teleprompter", "karaoke_sweep", bool(v))
        )
        look_row.addWidget(self._tp_bold_cb)
        look_row.addWidget(self._tp_italic_cb)
        look_row.addWidget(self._tp_karaoke_cb)
        ts_lay.addLayout(look_row)

        self._tp_karaoke_hint_lbl = QLabel(
            "经典巴士斜排和 3D 纵深强化都沿用原版逐字浮现节奏。"
            "勾选双色卡拉 OK 后，仅在入场动效为「不拆分整句」时显示流光扫色。"
        )
        self._tp_karaoke_hint_lbl.setProperty("muted", True)
        self._tp_karaoke_hint_lbl.setWordWrap(True)
        ts_lay.addWidget(self._tp_karaoke_hint_lbl)

        lay.addWidget(tp_style_card)

        # ==============================================================
        # Card 2: 3D 艺术提词 · 空间排版与立体透视
        # ==============================================================
        tp_spatial_card = _make_card(parent=page)
        sp_lay = QVBoxLayout(tp_spatial_card)
        sp_lay.setContentsMargins(18, 16, 18, 16)
        sp_lay.setSpacing(11)

        sp_lay.addWidget(_make_section_label("3D 艺术提词 · 空间排版与立体透视"))

        # Row 1A: Style, Exit duration (fade_ms), Edge wrap (clean, zero overflow at 940px!)
        sp_row1a = QHBoxLayout()
        sp_row1a.setSpacing(10)
        sp_row1a.addWidget(QLabel("排版风格："))
        self._tp_art_style_combo = QComboBox()
        self._tp_art_style_combo.setToolTip(
            "原版保留轻微透视与正立斜排。3D 纵深强化在相同排版上增强近大远小、悬浮投影和前后景深。"
            "下方「3D 立体透视」滑块可实时调节水平、垂直透视与宽度补偿。"
        )
        for val, label in TELEPROMPTER_ART_STYLES:
            self._tp_art_style_combo.addItem(label, val)
        self._tp_art_style_combo.currentIndexChanged.connect(self._on_art_style_changed)
        sp_row1a.addWidget(self._tp_art_style_combo, 1)

        sp_row1a.addSpacing(8)
        sp_row1a.addWidget(QLabel("退场时间："))
        self._tp_fade_ms_spin = QSpinBox()
        self._tp_fade_ms_spin.setRange(0, 300000)
        self._tp_fade_ms_spin.setSingleStep(100)
        self._tp_fade_ms_spin.setSuffix(" ms")
        self._tp_fade_ms_spin.setSpecialValueText("0 ms（瞬间）")
        self._tp_fade_ms_spin.setFixedWidth(118)
        self._tp_fade_ms_spin.setToolTip(
            "可自由输入任意退场时长（0–300000 ms，0 = 瞬间退场），与「动效与字体」页实时同步"
        )
        self._tp_fade_ms_spin.valueChanged.connect(self._on_fade_ms_changed)
        sp_row1a.addWidget(self._tp_fade_ms_spin)

        sp_row1a.addSpacing(8)
        self._tp_hwrap_cb = QCheckBox("越界从另一侧回流")
        self._tp_hwrap_cb.toggled.connect(
            lambda v: self._set_cfg_and_emit("overlays", "teleprompter", "horizontal_wrap", bool(v))
        )
        sp_row1a.addWidget(self._tp_hwrap_cb)
        sp_lay.addLayout(sp_row1a)

        # Row 1B: Random tilt toggle + Asymmetric angle range
        sp_row1b = QHBoxLayout()
        sp_row1b.setSpacing(10)
        self._tp_tilt_cb = QCheckBox("随机艺术倾角")
        self._tp_tilt_cb.toggled.connect(
            lambda v: self._set_cfg_and_emit("overlays", "teleprompter", "tilt_enabled", bool(v))
        )
        sp_row1b.addWidget(self._tp_tilt_cb)

        sp_row1b.addSpacing(8)
        sp_row1b.addWidget(QLabel("倾角范围："))
        self._tp_angle_min_spin = QSpinBox()
        self._tp_angle_min_spin.setRange(-90, 90)
        self._tp_angle_min_spin.setSuffix("°")
        self._tp_angle_min_spin.setFixedWidth(78)
        self._tp_angle_min_spin.valueChanged.connect(self._on_angle_min_changed)
        sp_row1b.addWidget(self._tp_angle_min_spin)

        sp_row1b.addWidget(QLabel("~"))
        self._tp_angle_max_spin = QSpinBox()
        self._tp_angle_max_spin.setRange(-90, 90)
        self._tp_angle_max_spin.setSuffix("°")
        self._tp_angle_max_spin.setFixedWidth(78)
        self._tp_angle_max_spin.valueChanged.connect(self._on_angle_max_changed)
        sp_row1b.addWidget(self._tp_angle_max_spin)
        sp_row1b.addStretch(1)
        sp_lay.addLayout(sp_row1b)

        # Row 2: 3D Perspective strengths + Reset default
        sp_row2 = QHBoxLayout()
        sp_row2.setSpacing(10)
        self._tp_perspective_cb = QCheckBox("3D 立体透视")
        self._tp_perspective_cb.toggled.connect(
            lambda v: self._set_cfg_and_emit("overlays", "teleprompter", "perspective_enabled", bool(v))
        )
        sp_row2.addWidget(self._tp_perspective_cb)
        sp_row2.addSpacing(4)

        sp_row2.addWidget(QLabel("透视 X："))
        self._tp_persp_x_slider, self._tp_persp_x_lbl = self._make_inline_slider(
            0, 100, "%", lambda v: self._set_cfg_and_emit("overlays", "teleprompter", "persp_x_strength", int(v))
        )
        sp_row2.addWidget(self._tp_persp_x_slider, 1)
        sp_row2.addWidget(self._tp_persp_x_lbl)
        sp_row2.addSpacing(6)

        sp_row2.addWidget(QLabel("透视 Y："))
        self._tp_persp_y_slider, self._tp_persp_y_lbl = self._make_inline_slider(
            0, 100, "%", lambda v: self._set_cfg_and_emit("overlays", "teleprompter", "persp_y_strength", int(v))
        )
        sp_row2.addWidget(self._tp_persp_y_slider, 1)
        sp_row2.addWidget(self._tp_persp_y_lbl)
        sp_row2.addSpacing(6)

        sp_row2.addWidget(QLabel("水平补偿："))
        self._tp_persp_comp_slider, self._tp_persp_comp_lbl = self._make_inline_slider(
            0, 100, "%", lambda v: self._set_cfg_and_emit("overlays", "teleprompter", "persp_compensation", int(v))
        )
        sp_row2.addWidget(self._tp_persp_comp_slider, 1)
        sp_row2.addWidget(self._tp_persp_comp_lbl)
        sp_row2.addSpacing(6)

        reset_persp_btn = QPushButton("恢复透视默认")
        reset_persp_btn.setProperty("tonal", True)
        reset_persp_btn.setToolTip("恢复为经典默认参数（X=44% / Y=51% / 补偿=16%）")
        reset_persp_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reset_persp_btn.clicked.connect(self._on_reset_perspective_defaults)
        sp_row2.addWidget(reset_persp_btn)
        sp_lay.addLayout(sp_row2)

        # Row 3: Depth recession + Multi-monitor target screen
        sp_row3 = QHBoxLayout()
        sp_row3.setSpacing(10)
        self._tp_depth_cb = QCheckBox("立体景深")
        self._tp_depth_cb.toggled.connect(
            lambda v: self._set_cfg_and_emit("overlays", "teleprompter", "depth_enabled", bool(v))
        )
        sp_row3.addWidget(self._tp_depth_cb)

        sp_row3.addWidget(QLabel("景深强度："))
        self._tp_depth_str_slider, self._tp_depth_str_lbl = self._make_inline_slider(
            0, 100, "%", lambda v: self._set_cfg_and_emit("overlays", "teleprompter", "depth_strength_pct", int(v))
        )
        self._tp_depth_str_slider.setToolTip(
            "精细调节不同景深层的缩放与空气淡出（0% = 无衰减，低中段细腻微调，拉满也保持清晰可读）"
        )
        sp_row3.addWidget(self._tp_depth_str_slider, 1)
        sp_row3.addWidget(self._tp_depth_str_lbl)

        sp_row3.addWidget(QLabel("景深层数："))
        self._tp_depth_layers_spin = QSpinBox()
        self._tp_depth_layers_spin.setRange(2, 16)
        self._tp_depth_layers_spin.setSuffix(" 层")
        self._tp_depth_layers_spin.setFixedWidth(78)
        self._tp_depth_layers_spin.setToolTip(
            "立体景深层数（2–16 层）：仅通过缩放与空气透视分层，几乎不增加额外 GPU/CPU 负担；远景层会自动简化多余阴影以进一步省性能"
        )
        self._tp_depth_layers_spin.valueChanged.connect(
            lambda v: self._set_cfg_and_emit("overlays", "teleprompter", "depth_layers", int(v))
        )
        sp_row3.addWidget(self._tp_depth_layers_spin)

        sp_row3.addSpacing(8)
        sp_row3.addWidget(QLabel("显示屏幕："))
        self._tp_screen_combo = QComboBox()
        self._tp_screen_combo.setMinimumWidth(160)
        self._tp_screen_combo.currentIndexChanged.connect(self._on_target_screen_changed)
        sp_row3.addWidget(self._tp_screen_combo, 1)
        sp_lay.addLayout(sp_row3)

        self._focus_3d_panel = FocusCenterPanel(parent=tp_spatial_card)
        self._focus_3d_panel.hide()
        for signal, key in (
            (self._focus_3d_panel.enabled_changed, "focus_3d_enabled"),
            (self._focus_3d_panel.avoid_changed, "focus_3d_avoid"),
            (self._focus_3d_panel.area_changed, "focus_3d_area"),
        ):
            signal.connect(lambda value, k=key: self._set_cfg_and_emit("overlays", "teleprompter", k, value))
        self._focus_3d_panel.preview_requested.connect(self.focus_area_preview_requested.emit)
        sp_lay.addWidget(self._focus_3d_panel)

        lay.addWidget(tp_spatial_card)

        # ==============================================================
        # Card 3: Compact DisplayAreaCard (250px!) + Screen Guard & Calibration
        # ==============================================================
        self._display_area_card = DisplayAreaCard(
            area=self._config.get_display_area(),
            palette=self._palette,
            overlay_running=bool(self._config.get("overlays", "teleprompter", "enabled", default=True)),
            parent=page,
        )
        self._display_area_card.area_changed.connect(self._on_display_area_changed)
        self._display_area_card.preview_requested.connect(self.display_area_preview_requested.emit)
        self._display_area_card.safe_margin_changed.connect(
            lambda v: self._set_cfg_and_emit("overlays", "teleprompter", "region_safe_pct", int(v))
        )
        self._display_area_card.avoid_taskbar_changed.connect(
            lambda v: self._set_cfg_and_emit("overlays", "teleprompter", "avoid_taskbar", bool(v))
        )
        self._display_area_card.edge_guard_changed.connect(
            lambda v: self._set_cfg_and_emit("overlays", "teleprompter", "edge_guard", bool(v))
        )
        self._display_area_card.calibrate_requested.connect(self.screen_calibrate_requested.emit)
        lay.addWidget(self._display_area_card)

        # ==============================================================
        # Card 4: 传统桌面歌词
        # ==============================================================
        bar_card = _make_card(parent=page)
        b_lay = QVBoxLayout(bar_card)
        b_lay.setContentsMargins(18, 16, 18, 16)
        b_lay.setSpacing(11)

        b_head = QHBoxLayout()
        self._bar_enable_cb = QCheckBox("开启传统桌面歌词")
        self._bar_enable_cb.setProperty("subheading", True)
        self._bar_enable_cb.toggled.connect(lambda c: self._on_mode_enabled_changed("desktop_bar", c))
        b_head.addWidget(self._bar_enable_cb)
        b_head.addStretch(1)
        b_head.addWidget(QLabel("高亮色："))
        self._bar_accent_color_btn = _make_color_swatch("选择桌面歌词逐字高亮颜色", bar_card)
        self._bar_accent_color_btn.clicked.connect(self._on_pick_bar_accent_color)
        b_head.addWidget(self._bar_accent_color_btn)

        reset_bar_pos_btn = QPushButton("↺ 重置位置")
        reset_bar_pos_btn.setProperty("ghost", True)
        reset_bar_pos_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reset_bar_pos_btn.clicked.connect(self._on_reset_bar_position)
        b_head.addWidget(reset_bar_pos_btn)

        b_head.addWidget(QLabel("双语模式："))
        self._bar_bi_combo = QComboBox()
        _populate_bilingual_combo(self._bar_bi_combo)
        self._bar_bi_combo.currentIndexChanged.connect(
            lambda _i: self._on_mode_bilingual_changed("desktop_bar", str(self._bar_bi_combo.currentData()))
        )
        b_head.addWidget(self._bar_bi_combo)
        b_lay.addLayout(b_head)

        self._detail_mode_checks["desktop_bar"] = self._bar_enable_cb
        self._detail_mode_bilingual["desktop_bar"] = self._bar_bi_combo

        bar_checks = QHBoxLayout()
        bar_checks.setSpacing(16)
        self._bar_locked_cb = QCheckBox("锁定歌词栏（开启鼠标穿透）")
        self._bar_locked_cb.toggled.connect(
            lambda v: self._set_cfg_and_emit("overlays", "desktop_bar", "locked", bool(v))
        )
        self._bar_double_tap_cb = QCheckBox("双击解锁（防误触拖拽）")
        self._bar_double_tap_cb.toggled.connect(
            lambda v: self._set_cfg_and_emit("overlays", "desktop_bar", "double_tap_unlock", bool(v))
        )
        self._bar_two_line_cb = QCheckBox("双行歌词模式")
        self._bar_two_line_cb.toggled.connect(
            lambda v: self._set_cfg_and_emit("overlays", "desktop_bar", "two_line", bool(v))
        )
        self._bar_karaoke_cb = QCheckBox("逐字流光")
        self._bar_karaoke_cb.toggled.connect(
            lambda v: self._set_cfg_and_emit("overlays", "desktop_bar", "karaoke_sweep", bool(v))
        )
        self._bar_follow_art_font_cb = QCheckBox("使用艺术字体")
        self._bar_follow_art_font_cb.setToolTip("开启后传统桌面歌词同步使用 3D 艺术提词字体；关闭时保持清晰易读的系统标准字体。")
        self._bar_follow_art_font_cb.toggled.connect(
            lambda v: self._set_cfg_and_emit("overlays", "desktop_bar", "follow_art_font", bool(v))
        )
        for cb in (
            self._bar_locked_cb,
            self._bar_double_tap_cb,
            self._bar_two_line_cb,
            self._bar_karaoke_cb,
            self._bar_follow_art_font_cb,
        ):
            bar_checks.addWidget(cb)
        bar_checks.addStretch(1)
        b_lay.addLayout(bar_checks)

        bar_style_row = QHBoxLayout()
        bar_style_row.setSpacing(12)
        bar_style_row.addWidget(QLabel("底板样式："))
        self._bar_backdrop_combo = QComboBox()
        for val, label in DESKTOP_BAR_BACKDROPS:
            self._bar_backdrop_combo.addItem(label, val)
        self._bar_backdrop_combo.currentIndexChanged.connect(
            lambda _i: self._set_cfg_and_emit(
                "overlays", "desktop_bar", "backdrop", str(self._bar_backdrop_combo.currentData())
            )
        )
        bar_style_row.addWidget(self._bar_backdrop_combo, 1)

        bar_style_row.addWidget(QLabel("转场动效："))
        self._bar_motion_combo = QComboBox()
        for val, label in DESKTOP_BAR_MOTIONS:
            self._bar_motion_combo.addItem(label, val)
        self._bar_motion_combo.currentIndexChanged.connect(
            lambda _i: self._set_cfg_and_emit(
                "overlays", "desktop_bar", "motion", str(self._bar_motion_combo.currentData())
            )
        )
        bar_style_row.addWidget(self._bar_motion_combo, 1)

        bar_style_row.addWidget(QLabel("字号："))
        self._bar_font_spin = QSpinBox()
        self._bar_font_spin.setRange(14, 64)
        self._bar_font_spin.setSuffix(" px")
        self._bar_font_spin.valueChanged.connect(
            lambda v: self._set_cfg_and_emit("overlays", "desktop_bar", "font_size", int(v))
        )
        bar_style_row.addWidget(self._bar_font_spin)
        b_lay.addLayout(bar_style_row)

        bar_w_row, self._bar_width_slider, self._bar_width_spin = self._make_slider_spin_row(
            "居中宽度：",
            320,
            2200,
            " px",
            lambda v: self._set_cfg_and_emit("overlays", "desktop_bar", "width", int(v)),
        )
        bar_h_row, self._bar_height_slider, self._bar_height_spin = self._make_slider_spin_row(
            "歌词栏高度：",
            48,
            280,
            " px",
            lambda v: self._set_cfg_and_emit("overlays", "desktop_bar", "height", int(v)),
        )
        b_lay.addLayout(bar_w_row)
        b_lay.addLayout(bar_h_row)
        lay.addWidget(bar_card)

        # ==============================================================
        # Card 5: 顶部灵动岛
        # ==============================================================
        isl_card = _make_card(parent=page)
        i_lay = QVBoxLayout(isl_card)
        i_lay.setContentsMargins(18, 16, 18, 16)
        i_lay.setSpacing(11)

        i_head = QHBoxLayout()
        self._isl_enable_cb = QCheckBox("开启顶部灵动岛")
        self._isl_enable_cb.setProperty("subheading", True)
        self._isl_enable_cb.toggled.connect(lambda c: self._on_mode_enabled_changed("dynamic_island", c))
        i_head.addWidget(self._isl_enable_cb)
        i_head.addStretch(1)

        reset_isl_btn = QPushButton("↺ 居中复位")
        reset_isl_btn.setProperty("ghost", True)
        reset_isl_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reset_isl_btn.clicked.connect(self._on_reset_island_position)
        i_head.addWidget(reset_isl_btn)

        i_head.addWidget(QLabel("双语模式："))
        self._isl_bi_combo = QComboBox()
        _populate_bilingual_combo(self._isl_bi_combo)
        self._isl_bi_combo.currentIndexChanged.connect(
            lambda _i: self._on_mode_bilingual_changed("dynamic_island", str(self._isl_bi_combo.currentData()))
        )
        i_head.addWidget(self._isl_bi_combo)
        i_lay.addLayout(i_head)

        self._detail_mode_checks["dynamic_island"] = self._isl_enable_cb
        self._detail_mode_bilingual["dynamic_island"] = self._isl_bi_combo

        isl_row1 = QHBoxLayout()
        isl_row1.setSpacing(12)
        isl_row1.addWidget(QLabel("外观样式："))
        self._isl_style_combo = QComboBox()
        for val, label in ISLAND_STYLES:
            self._isl_style_combo.addItem(label, val)
        self._isl_style_combo.currentIndexChanged.connect(
            lambda _i: self._set_cfg_and_emit(
                "overlays", "dynamic_island", "style", str(self._isl_style_combo.currentData())
            )
        )
        isl_row1.addWidget(self._isl_style_combo, 1)

        isl_row1.addWidget(QLabel("切换动效："))
        self._isl_motion_combo = QComboBox()
        for val, label in ISLAND_MOTIONS:
            self._isl_motion_combo.addItem(label, val)
        self._isl_motion_combo.currentIndexChanged.connect(
            lambda _i: self._set_cfg_and_emit(
                "overlays", "dynamic_island", "motion", str(self._isl_motion_combo.currentData())
            )
        )
        isl_row1.addWidget(self._isl_motion_combo, 1)

        isl_row1.addWidget(QLabel("悬停交互："))
        self._isl_hover_combo = QComboBox()
        for val, label in ISLAND_HOVER_MODES:
            self._isl_hover_combo.addItem(label, val)
        self._isl_hover_combo.currentIndexChanged.connect(
            lambda _i: self._set_cfg_and_emit(
                "overlays", "dynamic_island", "hover_mode", str(self._isl_hover_combo.currentData())
            )
        )
        isl_row1.addWidget(self._isl_hover_combo, 1)
        i_lay.addLayout(isl_row1)

        isl_w_row, self._isl_width_slider, self._isl_width_spin = self._make_slider_spin_row(
            "胶囊宽度：",
            300,
            1600,
            " px",
            lambda v: self._set_cfg_and_emit("overlays", "dynamic_island", "width", int(v)),
        )
        i_lay.addLayout(isl_w_row)

        isl_h_row = QHBoxLayout()
        isl_h_row.setSpacing(10)
        isl_h_row.addWidget(QLabel("胶囊高度："))
        self._isl_auto_height_cb = QCheckBox("自动高度")
        self._isl_auto_height_cb.toggled.connect(self._on_island_auto_height_toggled)
        isl_h_row.addWidget(self._isl_auto_height_cb)

        self._isl_height_slider = QSlider(Qt.Orientation.Horizontal)
        self._isl_height_slider.setRange(32, 160)
        self._isl_height_spin = QSpinBox()
        self._isl_height_spin.setRange(32, 160)
        self._isl_height_spin.setSuffix(" px")
        self._isl_height_slider.valueChanged.connect(self._on_island_manual_height_slider)
        self._isl_height_spin.valueChanged.connect(self._on_island_manual_height_spin)
        isl_h_row.addWidget(self._isl_height_slider, 1)
        isl_h_row.addWidget(self._isl_height_spin)
        i_lay.addLayout(isl_h_row)

        isl_extras = QHBoxLayout()
        isl_extras.setSpacing(12)
        self._isl_cover_cb = QCheckBox("显示专辑封面")
        self._isl_cover_cb.toggled.connect(
            lambda v: self._set_cfg_and_emit("overlays", "dynamic_island", "show_cover", bool(v))
        )
        self._isl_karaoke_cb = QCheckBox("逐字流光扫色")
        self._isl_karaoke_cb.toggled.connect(
            lambda v: self._set_cfg_and_emit("overlays", "dynamic_island", "karaoke_sweep", bool(v))
        )
        self._isl_follow_art_font_cb = QCheckBox("使用艺术字体")
        self._isl_follow_art_font_cb.setToolTip("开启后顶部灵动岛同步使用 3D 艺术提词字体；关闭时保持清晰易读的系统标准字体。")
        self._isl_follow_art_font_cb.toggled.connect(
            lambda v: self._set_cfg_and_emit("overlays", "dynamic_island", "follow_art_font", bool(v))
        )
        isl_extras.addWidget(self._isl_cover_cb)
        isl_extras.addWidget(self._isl_karaoke_cb)
        isl_extras.addWidget(self._isl_follow_art_font_cb)

        isl_extras.addWidget(QLabel("顶距："))
        self._isl_top_margin_spin = QSpinBox()
        self._isl_top_margin_spin.setRange(0, 120)
        self._isl_top_margin_spin.setSuffix(" px")
        self._isl_top_margin_spin.valueChanged.connect(
            lambda v: self._set_cfg_and_emit("overlays", "dynamic_island", "top_margin", int(v))
        )
        isl_extras.addWidget(self._isl_top_margin_spin)

        isl_extras.addWidget(QLabel("左右偏移："))
        self._isl_x_offset_spin = QSpinBox()
        self._isl_x_offset_spin.setRange(-800, 800)
        self._isl_x_offset_spin.setSingleStep(10)
        self._isl_x_offset_spin.setSuffix(" px")
        self._isl_x_offset_spin.valueChanged.connect(
            lambda v: self._set_cfg_and_emit("overlays", "dynamic_island", "x_offset", int(v))
        )
        isl_extras.addWidget(self._isl_x_offset_spin)

        isl_extras.addWidget(QLabel("字号："))
        self._isl_font_spin = QSpinBox()
        self._isl_font_spin.setRange(11, 32)
        self._isl_font_spin.setSuffix(" px")
        self._isl_font_spin.valueChanged.connect(
            lambda v: self._set_cfg_and_emit("overlays", "dynamic_island", "font_size", int(v))
        )
        isl_extras.addWidget(self._isl_font_spin)
        isl_extras.addStretch(1)
        i_lay.addLayout(isl_extras)

        lay.addWidget(isl_card)

        # ==============================================================
        # Card 6: 全局贴心避让 · 暂停隐藏与截屏保护
        # ==============================================================
        global_card = _make_card(parent=page)
        g_lay = QVBoxLayout(global_card)
        g_lay.setContentsMargins(18, 16, 18, 16)
        g_lay.setSpacing(10)

        g_lay.addWidget(_make_section_label("全局贴心避让 · 暂停隐藏与截屏保护"))

        pause_top = QHBoxLayout()
        self._pause_hide_cb = QCheckBox("暂停播放后自动隐藏所有悬浮歌词（恢复播放不抢焦点自动唤醒）")
        self._pause_hide_cb.toggled.connect(
            lambda v: self._set_cfg_and_emit("general", "pause_hide_enabled", bool(v))
        )
        pause_top.addWidget(self._pause_hide_cb, 1)
        self._pause_sec_badge = QLabel("45 秒")
        self._pause_sec_badge.setProperty("badge", True)
        pause_top.addWidget(self._pause_sec_badge)
        g_lay.addLayout(pause_top)

        p_row, self._pause_sec_slider, self._pause_sec_spin = self._make_slider_spin_row(
            "暂停等待时长：",
            0,
            300,
            " 秒",
            self._on_pause_seconds_changed,
        )
        g_lay.addLayout(p_row)

        pause_hint = QLabel("提示：设为 0 秒 = 暂停即隐；1–300 秒为暂停后延迟隐藏。")
        pause_hint.setProperty("muted", True)
        g_lay.addWidget(pause_hint)

        is_linux = self._env_info.os_name == "linux"
        self._screenshot_hide_cb = QCheckBox(
            "截屏尽力自动隐藏（Linux 进程轮询尽力保护；推荐配合下方防入镜规则）"
            if is_linux
            else "截屏自动关词 / 排除截屏捕获（Win32 WDA 防歌词误入截图）"
        )
        self._screenshot_hide_cb.toggled.connect(
            lambda v: self._set_cfg_and_emit("general", "screenshot_auto_hide", bool(v))
        )
        g_lay.addWidget(self._screenshot_hide_cb)

        if is_linux:
            linux_note = QLabel(
                "说明：Linux 缺少跨桌面统一的原生防捕获接口，软件内自动关词属于进程轮询尽力隐藏（极快截图工具或 GNOME 内置截图可能漏检）；"
                "在 Hyprland / KWin 下添加下方覆盖全部三形态命名空间的规则可获得完整防入镜保护。"
            )
            linux_note.setProperty("muted", True)
            linux_note.setWordWrap(True)
            g_lay.addWidget(linux_note)

            self._linux_screenshot_hint_text = self._resolve_linux_screenshot_hint()
            if self._linux_screenshot_hint_text:
                hint_box = _make_card(subcard=True, parent=global_card)
                hb_lay = QVBoxLayout(hint_box)
                hb_lay.setContentsMargins(12, 10, 12, 10)
                hb_lay.setSpacing(6)
                hb_head = QHBoxLayout()
                hb_title = QLabel("Linux Wayland（Hyprland / KWin）三形态防截屏规则")
                hb_title.setProperty("subheading", True)
                copy_rule_btn = QPushButton("一键复制防入镜规则")
                copy_rule_btn.setProperty("tonal", True)
                copy_rule_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                copy_rule_btn.clicked.connect(
                    lambda: self._copy_text_with_feedback(self._linux_screenshot_hint_text, copy_rule_btn)
                )
                hb_head.addWidget(hb_title, 1)
                hb_head.addWidget(copy_rule_btn)
                hb_lay.addLayout(hb_head)

                self._linux_screenshot_hint_body = QLabel(self._linux_screenshot_hint_text)
                self._linux_screenshot_hint_body.setProperty("muted", True)
                self._linux_screenshot_hint_body.setWordWrap(True)
                self._linux_screenshot_hint_body.setTextInteractionFlags(
                    Qt.TextInteractionFlag.TextSelectableByMouse
                )
                hb_lay.addWidget(self._linux_screenshot_hint_body)
                g_lay.addWidget(hint_box)

        lay.addWidget(global_card)
        lay.addStretch(1)

        return _wrap_scroll_page(page, self)

    # ------------------------------------------------------------------
    # Tab 2: 「动效与字体」 — Complete Legacy Typography & Motion Workbench
    # ------------------------------------------------------------------

    def _build_tab_motion_font(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(6, 6, 10, 14)
        lay.setSpacing(14)

        # ==============================================================
        # Card 1: 字体与三层字号层级（① 基础 › ② 每行 › ③ 每字）
        # ==============================================================
        typo_card = _make_card(parent=page)
        t_lay = QVBoxLayout(typo_card)
        t_lay.setContentsMargins(18, 16, 18, 16)
        t_lay.setSpacing(12)

        t_lay.addWidget(_make_section_label("字体与三层字号层级（① 基础 › ② 每行 › ③ 每字）"))

        # Row 1: Main Font + Live Inline Sample + Font Library + Named Presets
        font_row = QHBoxLayout()
        font_row.setSpacing(10)
        font_row.addWidget(QLabel("当前主字体："))
        self._quick_font_combo = QFontComboBox()
        self._quick_font_combo.currentFontChanged.connect(self._on_quick_font_changed)
        font_row.addWidget(self._quick_font_combo, 2)

        self._font_sample_lbl = QLabel("Aa 你好")
        self._font_sample_lbl.setProperty("font_sample", True)
        self._font_sample_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._font_sample_lbl.setMinimumWidth(104)
        self._font_sample_lbl.setFixedHeight(34)
        font_row.addWidget(self._font_sample_lbl)

        manage_font_btn = QPushButton("✦ 管理命名艺术字体库")
        manage_font_btn.setProperty("primary", True)
        manage_font_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        manage_font_btn.clicked.connect(self.font_library_requested.emit)
        font_row.addWidget(manage_font_btn)

        self._font_preset_combo = QComboBox()
        self._font_preset_combo.setMinimumWidth(145)
        self._font_preset_combo.setToolTip("快速应用命名排版预设")
        self._font_preset_combo.currentIndexChanged.connect(self._on_font_preset_selected)
        font_row.addWidget(self._font_preset_combo, 1)
        t_lay.addLayout(font_row)

        # Row 2: Base Size, Letter Spacing, Compact Line/Char Scales
        base_row, self._base_font_slider, self._base_font_spin = self._make_slider_spin_row(
            "基础字号：",
            18,
            140,
            " px",
            self._on_base_font_size_changed,
        )
        t_lay.addLayout(base_row)

        spacing_scale_row = QHBoxLayout()
        spacing_scale_row.setSpacing(10)
        spacing_lbl = QLabel("字间距：")
        spacing_lbl.setMinimumWidth(98)
        self._spacing_slider = QSlider(Qt.Orientation.Horizontal)
        self._spacing_slider.setRange(-10, 100)
        self._spacing_spin = QSpinBox()
        self._spacing_spin.setRange(-10, 100)
        self._spacing_spin.setSuffix(" px")
        self._spacing_spin.setFixedWidth(84)

        def _on_sp_sl(val: int) -> None:
            if self._spacing_spin.value() != val:
                self._spacing_spin.blockSignals(True)
                self._spacing_spin.setValue(val)
                self._spacing_spin.blockSignals(False)
            if not self._syncing:
                self._set_cfg_and_emit("overlays", "teleprompter", "letter_spacing", int(val))

        def _on_sp_sp(val: int) -> None:
            if self._spacing_slider.value() != val:
                self._spacing_slider.blockSignals(True)
                self._spacing_slider.setValue(val)
                self._spacing_slider.blockSignals(False)
            if not self._syncing:
                self._set_cfg_and_emit("overlays", "teleprompter", "letter_spacing", int(val))

        self._spacing_slider.valueChanged.connect(_on_sp_sl)
        self._spacing_spin.valueChanged.connect(_on_sp_sp)
        spacing_scale_row.addWidget(spacing_lbl)
        spacing_scale_row.addWidget(self._spacing_slider, 1)
        spacing_scale_row.addWidget(self._spacing_spin)

        spacing_scale_row.addSpacing(8)
        spacing_scale_row.addWidget(QLabel("行缩放："))
        self._line_scale_spin = QDoubleSpinBox()
        self._line_scale_spin.setRange(0.60, 1.80)
        self._line_scale_spin.setSingleStep(0.05)
        self._line_scale_spin.setDecimals(2)
        self._line_scale_spin.setSuffix("×")
        self._line_scale_spin.setFixedWidth(82)
        self._line_scale_spin.valueChanged.connect(
            lambda v: self._set_cfg_and_emit("overlays", "teleprompter", "line_font_scale", round(float(v), 2))
        )
        spacing_scale_row.addWidget(self._line_scale_spin)

        spacing_scale_row.addWidget(QLabel("字缩放："))
        self._char_scale_spin = QDoubleSpinBox()
        self._char_scale_spin.setRange(0.60, 1.80)
        self._char_scale_spin.setSingleStep(0.05)
        self._char_scale_spin.setDecimals(2)
        self._char_scale_spin.setSuffix("×")
        self._char_scale_spin.setFixedWidth(82)
        self._char_scale_spin.valueChanged.connect(
            lambda v: self._set_cfg_and_emit("overlays", "teleprompter", "char_font_scale", round(float(v), 2))
        )
        spacing_scale_row.addWidget(self._char_scale_spin)
        t_lay.addLayout(spacing_scale_row)

        # Three-layer Typography Hierarchy strip (SubCard)
        tier_box = _make_card(subcard=True, parent=typo_card)
        tb_lay = QVBoxLayout(tier_box)
        tb_lay.setContentsMargins(12, 10, 12, 10)
        tb_lay.setSpacing(8)

        tb_top = QHBoxLayout()
        tb_top.setSpacing(10)
        self._typo_chain_lbl = QLabel("① 基础 46px  ›  ② 关闭  ›  ③ 每字 自动起伏")
        self._typo_chain_lbl.setProperty("accent", True)
        self._typo_chain_lbl.setWordWrap(True)
        tb_top.addWidget(self._typo_chain_lbl, 1)

        cfg_tier_btn = QPushButton("配置字号层级…")
        cfg_tier_btn.setProperty("tonal", True)
        cfg_tier_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cfg_tier_btn.clicked.connect(self._open_typography_hierarchy_dialog)
        tb_top.addWidget(cfg_tier_btn)

        reroll_btn = QPushButton("↺ 换一组")
        reroll_btn.setToolTip("立即重掷本曲的行字号与每字随机种子")
        reroll_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reroll_btn.clicked.connect(self.typography_reroll_requested.emit)
        tb_top.addWidget(reroll_btn)
        tb_lay.addLayout(tb_top)

        tb_checks = QHBoxLayout()
        tb_checks.setSpacing(16)
        self._line_size_enable_cb = QCheckBox("② 每行随机字号")
        self._line_size_enable_cb.toggled.connect(self._on_tier_toggle_changed)
        self._char_size_enable_cb = QCheckBox("③ 每字随机字号")
        self._char_size_enable_cb.toggled.connect(self._on_tier_toggle_changed)
        tb_checks.addWidget(self._line_size_enable_cb)
        tb_checks.addWidget(self._char_size_enable_cb)
        tb_checks.addStretch(1)
        tb_lay.addLayout(tb_checks)
        t_lay.addWidget(tier_box)

        # Random style & scope row
        rand_scope_row = QHBoxLayout()
        rand_scope_row.setSpacing(14)
        self._tab2_rand_font_cb = QCheckBox("每首歌随机字体")
        self._tab2_rand_font_cb.toggled.connect(self._on_random_font_toggled)
        self._tab2_rand_palette_cb = QCheckBox("每首歌随机颜色")
        self._tab2_rand_palette_cb.toggled.connect(self._on_random_palette_toggled)
        rand_scope_row.addWidget(self._tab2_rand_font_cb)
        rand_scope_row.addWidget(self._tab2_rand_palette_cb)

        rand_scope_btn = QPushButton("随机范围…")
        rand_scope_btn.setProperty("tonal", True)
        rand_scope_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        rand_scope_btn.clicked.connect(self._open_random_scope_dialog)
        rand_scope_row.addWidget(rand_scope_btn)
        rand_scope_row.addStretch(1)
        t_lay.addLayout(rand_scope_row)

        # Per-script fallback fonts (3 compact inline rows)
        script_grid = QGridLayout()
        script_grid.setSpacing(8)
        self._script_font_checks: dict[str, QCheckBox] = {}
        self._script_font_combos: dict[str, QFontComboBox] = {}
        for row_idx, (en_key, fam_key, label) in enumerate(
            (
                ("font_ja_enabled", "font_ja", "日文独立字体"),
                ("font_ko_enabled", "font_ko", "韩文独立字体"),
                ("font_western_enabled", "font_western", "西文独立字体"),
            )
        ):
            cb = QCheckBox(label)
            combo = QFontComboBox()
            cb.toggled.connect(
                lambda v, ek=en_key, cm=combo: self._on_script_font_enabled(ek, cm, bool(v))
            )
            combo.currentFontChanged.connect(
                lambda f, fk=fam_key: self._on_script_font_family_changed(fk, f)
            )
            script_grid.addWidget(cb, row_idx, 0)
            script_grid.addWidget(combo, row_idx, 1)
            self._script_font_checks[en_key] = cb
            self._script_font_combos[fam_key] = combo
        script_grid.setColumnStretch(1, 1)
        t_lay.addLayout(script_grid)

        lay.addWidget(typo_card)

        # ==============================================================
        # Card 2: 3D 艺术字入场、退场与律动引擎
        # ==============================================================
        motion_card = _make_card(parent=page)
        m_lay = QVBoxLayout(motion_card)
        m_lay.setContentsMargins(18, 16, 18, 16)
        m_lay.setSpacing(12)

        m_lay.addWidget(_make_section_label("3D 艺术字入场、退场与律动引擎"))

        # Row 1: Entrance + Western Entrance
        ent_row = QHBoxLayout()
        ent_row.setSpacing(12)
        ent_row.addWidget(QLabel("字符入场（8 种）："))
        self._entrance_combo = QComboBox()
        for style in EntranceStyle:
            self._entrance_combo.addItem(style.label, style.value)
        self._entrance_combo.currentIndexChanged.connect(
            lambda _i: self._set_cfg_and_emit(
                "overlays", "teleprompter", "entrance_style", str(self._entrance_combo.currentData())
            )
        )
        ent_row.addWidget(self._entrance_combo, 1)

        ent_row.addWidget(QLabel("西文入场："))
        self._western_entrance_combo = QComboBox()
        self._western_entrance_combo.addItem("跟随全局", "inherit")
        for style in EntranceStyle:
            self._western_entrance_combo.addItem(style.label, style.value)
        self._western_entrance_combo.currentIndexChanged.connect(
            lambda _i: self._set_cfg_and_emit(
                "overlays", "teleprompter", "western_entrance_style", str(self._western_entrance_combo.currentData())
            )
        )
        ent_row.addWidget(self._western_entrance_combo, 1)
        m_lay.addLayout(ent_row)

        # Row 2: Exit style (with per-effect exit_profiles persistence) + Rise speed
        exit_row = QHBoxLayout()
        exit_row.setSpacing(12)
        exit_row.addWidget(QLabel("退场动效（10 种）："))
        self._exit_combo = QComboBox()
        for style in ExitStyle:
            self._exit_combo.addItem(style.label, style.value)
        self._exit_combo.currentIndexChanged.connect(self._on_exit_style_changed)
        exit_row.addWidget(self._exit_combo, 1)

        exit_row.addWidget(QLabel("上升速度："))
        self._rise_speed_spin = QSpinBox()
        self._rise_speed_spin.setRange(0, 5)
        self._rise_speed_spin.setToolTip("退场淡出时歌词缓慢上飘速度（0 = 原地）")
        self._rise_speed_spin.valueChanged.connect(
            lambda v: self._set_cfg_and_emit("overlays", "teleprompter", "rise_speed", int(v))
        )
        exit_row.addWidget(self._rise_speed_spin)
        m_lay.addLayout(exit_row)

        # Row 3: Per-effect Fade Time (slider 0..10000 ms for smooth drag, spinbox 0..300000 ms free input)
        fade_row, self._fade_ms_slider, self._fade_ms_spin = self._make_slider_spin_row(
            "退场时间：",
            0,
            10000,
            " ms",
            self._on_fade_ms_changed,
        )
        self._fade_ms_slider.setSingleStep(50)
        self._fade_ms_slider.setPageStep(500)
        self._fade_ms_spin.setRange(0, 300000)
        self._fade_ms_spin.setSingleStep(100)
        self._fade_ms_spin.setSpecialValueText("0 ms（瞬间）")
        self._fade_ms_spin.setMinimumWidth(118)
        self._fade_ms_spin.setToolTip(
            "滑条支持 0–10000 ms 快速调节，输入框可自由输入任意时长（0–300000 ms，0 = 瞬间退场）"
        )
        m_lay.addLayout(fade_row)

        flavor_box = _make_card(subcard=True, parent=motion_card)
        f_lay = QVBoxLayout(flavor_box)
        f_lay.setContentsMargins(12, 9, 12, 9)
        f_lay.setSpacing(4)

        f_head = QHBoxLayout()
        self._exit_flavor_title = QLabel("退场风味强度")
        self._exit_flavor_title.setProperty("subheading", True)
        self._exit_flavor_val_lbl = QLabel("50%")
        self._exit_flavor_val_lbl.setProperty("accent", True)
        f_head.addWidget(self._exit_flavor_title)
        f_head.addStretch(1)
        f_head.addWidget(self._exit_flavor_val_lbl)
        f_lay.addLayout(f_head)

        self._exit_flavor_slider = QSlider(Qt.Orientation.Horizontal)
        self._exit_flavor_slider.setRange(0, 100)
        self._exit_flavor_slider.valueChanged.connect(self._on_exit_flavor_changed)
        f_lay.addWidget(self._exit_flavor_slider)

        self._exit_flavor_desc = QLabel("")
        self._exit_flavor_desc.setProperty("muted", True)
        f_lay.addWidget(self._exit_flavor_desc)
        m_lay.addWidget(flavor_box)

        # Row 4: Shake intensity, Shake speed, Stagger ms, Min stay ms
        rhythm_row = QHBoxLayout()
        rhythm_row.setSpacing(10)
        rhythm_row.addWidget(QLabel("灵动微颤："))
        self._tp_shake_intensity_spin = QSpinBox()
        self._tp_shake_intensity_spin.setRange(0, 15)
        self._tp_shake_intensity_spin.setSuffix(" px")
        self._tp_shake_intensity_spin.setSpecialValueText("0 px（静止）")
        self._tp_shake_intensity_spin.valueChanged.connect(
            lambda v: self._set_cfg_and_emit("overlays", "teleprompter", "shake_intensity", int(v))
        )
        rhythm_row.addWidget(self._tp_shake_intensity_spin)

        rhythm_row.addWidget(QLabel("微颤节拍："))
        self._tp_shake_speed_spin = QSpinBox()
        self._tp_shake_speed_spin.setRange(20, 250)
        self._tp_shake_speed_spin.setSingleStep(5)
        self._tp_shake_speed_spin.setSuffix(" ms")
        self._tp_shake_speed_spin.valueChanged.connect(
            lambda v: self._set_cfg_and_emit("overlays", "teleprompter", "shake_speed", int(v))
        )
        rhythm_row.addWidget(self._tp_shake_speed_spin)

        rhythm_row.addWidget(QLabel("逐字错落："))
        self._stagger_spin = QSpinBox()
        self._stagger_spin.setRange(0, 120)
        self._stagger_spin.setSuffix(" ms")
        self._stagger_spin.valueChanged.connect(
            lambda v: self._set_cfg_and_emit("overlays", "teleprompter", "stagger_ms", int(v))
        )
        rhythm_row.addWidget(self._stagger_spin)

        rhythm_row.addStretch(1)
        m_lay.addLayout(rhythm_row)

        stay_row = QHBoxLayout()
        stay_row.addWidget(QLabel("最短停留："))
        self._min_stay_spin = QSpinBox()
        self._min_stay_spin.setRange(0, 5000)
        self._min_stay_spin.setSingleStep(100)
        self._min_stay_spin.setSuffix(" ms")
        self._min_stay_spin.valueChanged.connect(
            lambda v: self._set_cfg_and_emit("overlays", "teleprompter", "min_stay_ms", int(v))
        )
        stay_row.addWidget(self._min_stay_spin)
        stay_row.addWidget(QLabel("最长显示："))
        self._max_stay_spin = QSpinBox()
        self._max_stay_spin.setRange(0, 120)
        self._max_stay_spin.setSingleStep(1)
        self._max_stay_spin.setSuffix(" 秒")
        self._max_stay_spin.setSpecialValueText("不限制")
        self._max_stay_spin.setToolTip("同一句播放满设定时间后退场，暂停时间不计入。若短于最短停留，则以最短停留为准。")
        self._max_stay_spin.valueChanged.connect(
            lambda v: self._set_cfg_and_emit("overlays", "teleprompter", "max_stay_sec", int(v))
        )
        stay_row.addWidget(self._max_stay_spin)
        stay_row.addStretch(1)
        m_lay.addLayout(stay_row)

        # Row 5: Audio Emphasis / Climax Boost
        audio_row = QHBoxLayout()
        audio_row.setSpacing(10)
        self._tp_climax_cb = QCheckBox("音乐节奏字效 / 高潮律动增强")
        self._tp_climax_cb.toggled.connect(self._on_audio_emphasis_toggled)
        audio_row.addWidget(self._tp_climax_cb)

        audio_row.addWidget(QLabel("最大放大："))
        self._audio_scale_slider, self._audio_scale_lbl = self._make_inline_slider(
            100,
            200,
            "%",
            lambda v: self._set_cfg_and_emit("overlays", "teleprompter", "audio_emphasis_scale_pct", int(v)),
        )
        self._audio_scale_slider.setToolTip("高潮音量触发时的最大缩放倍数（100% = 不放大，120% = 1.2×，200% = 2.0×）")
        audio_row.addWidget(self._audio_scale_slider, 1)
        audio_row.addWidget(self._audio_scale_lbl)

        audio_adv_btn = QPushButton("高级阈值调节…")
        audio_adv_btn.setProperty("tonal", True)
        audio_adv_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        audio_adv_btn.clicked.connect(self._open_audio_emphasis_dialog)
        audio_row.addWidget(audio_adv_btn)
        m_lay.addLayout(audio_row)

        lay.addWidget(motion_card)

        # ==============================================================
        # Card 3: 单曲 DIY 视觉覆盖
        # ==============================================================
        diy_card = _make_card(highlight=True, parent=page)
        d_lay = QHBoxLayout(diy_card)
        d_lay.setContentsMargins(18, 14, 18, 14)
        d_lay.setSpacing(14)

        d_text = QVBoxLayout()
        d_text.setSpacing(3)
        d_text.addWidget(_make_section_label("单曲 DIY 视觉覆盖"))
        self._diy_summary_lbl = QLabel("为喜欢的歌曲单独定制字体、颜色、描边发光与入场动效（优先级高于封面取色与随机样式）。")
        self._diy_summary_lbl.setProperty("muted", True)
        self._diy_summary_lbl.setWordWrap(True)
        d_text.addWidget(self._diy_summary_lbl)
        d_lay.addLayout(d_text, 1)

        open_diy_btn = QPushButton("✦ 打开单曲 DIY 工作台")
        open_diy_btn.setProperty("primary", True)
        open_diy_btn.setMinimumHeight(38)
        open_diy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        open_diy_btn.clicked.connect(self._open_song_diy_dialog)
        d_lay.addWidget(open_diy_btn)

        lay.addWidget(diy_card)
        lay.addStretch(1)

        return _wrap_scroll_page(page, self)

    # ------------------------------------------------------------------
    # Tab 3: 「词源与本地」
    # ------------------------------------------------------------------

    def _build_tab_lyrics(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(6, 6, 10, 12)
        lay.setSpacing(14)

        # 1. Provider mode & priority reorder card
        prov_card = _make_card(parent=page)
        p_lay = QVBoxLayout(prov_card)
        p_lay.setContentsMargins(18, 16, 18, 16)
        p_lay.setSpacing(12)

        p_lay.addWidget(_make_section_label("在线词源策略与优先级排序"))

        mode_row = QHBoxLayout()
        mode_row.setSpacing(12)
        mode_row.addWidget(QLabel("搜词模式："))
        self._provider_mode_combo = QComboBox()
        self._provider_mode_combo.addItem("混合词源（按下方优先级自动兜底）", "mixed")
        self._provider_mode_combo.addItem("单词源模式（仅使用指定词源）", "single")
        self._provider_mode_combo.currentIndexChanged.connect(self._on_provider_mode_changed)
        mode_row.addWidget(self._provider_mode_combo, 1)

        mode_row.addWidget(QLabel("单源选择："))
        self._single_provider_combo = QComboBox()
        for pid in ("netease", "qq", "kugou", "lrclib"):
            self._single_provider_combo.addItem(PROVIDER_LABELS[pid], pid)
        self._single_provider_combo.currentIndexChanged.connect(self._on_single_provider_changed)
        mode_row.addWidget(self._single_provider_combo, 1)
        p_lay.addLayout(mode_row)

        order_row = QHBoxLayout()
        order_row.setSpacing(10)
        self._provider_list = QListWidget()
        self._provider_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._provider_list.setFixedHeight(148)
        order_row.addWidget(self._provider_list, 1)

        order_btns = QVBoxLayout()
        order_btns.setSpacing(8)
        up_btn = QPushButton("↑ 提升优先级")
        up_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        up_btn.clicked.connect(lambda: self._move_provider(-1))
        down_btn = QPushButton("↓ 降低优先级")
        down_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        down_btn.clicked.connect(lambda: self._move_provider(1))
        order_btns.addWidget(up_btn)
        order_btns.addWidget(down_btn)
        order_btns.addStretch(1)
        order_row.addLayout(order_btns)
        p_lay.addLayout(order_row)

        opts_row = QHBoxLayout()
        opts_row.setSpacing(18)
        self._vocal_cb = QCheckBox("显示语气词 / 和声行")
        self._vocal_cb.toggled.connect(self._on_lyric_pref_changed)
        self._wbw_cb = QCheckBox("优先逐字歌词（YRC / QRC / TTML）")
        self._wbw_cb.toggled.connect(self._on_lyric_pref_changed)
        opts_row.addWidget(self._vocal_cb)
        opts_row.addWidget(self._wbw_cb)
        opts_row.addStretch(1)
        p_lay.addLayout(opts_row)

        # Intro metadata display mode & instrumental card hold time
        intro_row = QHBoxLayout()
        intro_row.setSpacing(12)
        intro_row.addWidget(QLabel("片头信息："))
        self._intro_mode_combo = QComboBox()
        for val, label in INTRO_DISPLAY_MODES:
            self._intro_mode_combo.addItem(label, val)
        self._intro_mode_combo.currentIndexChanged.connect(
            lambda _i: self._set_cfg_and_emit(
                "lyrics", "intro_display_mode", str(self._intro_mode_combo.currentData())
            )
        )
        intro_row.addWidget(self._intro_mode_combo, 1)

        intro_row.addWidget(QLabel("纯音乐歌曲卡："))
        self._instrumental_hold_spin = QSpinBox()
        self._instrumental_hold_spin.setRange(3, 60)
        self._instrumental_hold_spin.setSuffix(" 秒")
        self._instrumental_hold_spin.valueChanged.connect(
            lambda v: self._set_cfg_and_emit("lyrics", "instrumental_card_hold_sec", int(v))
        )
        intro_row.addWidget(self._instrumental_hold_spin)
        intro_row.addStretch(1)
        p_lay.addLayout(intro_row)

        # Global offset ms
        off_row, self._global_offset_slider, self._global_offset_spin = self._make_slider_spin_row(
            "全局时间轴偏移：",
            -10000,
            10000,
            " ms",
            self._on_global_offset_changed,
        )
        reset_off_btn = QPushButton("归零")
        reset_off_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reset_off_btn.clicked.connect(lambda: self._global_offset_spin.setValue(0))
        off_row.addWidget(reset_off_btn)
        p_lay.addLayout(off_row)

        lay.addWidget(prov_card)

        # 2. Local lyric repository folders & current track editor card
        local_card = _make_card(parent=page)
        l_lay = QVBoxLayout(local_card)
        l_lay.setContentsMargins(18, 16, 18, 16)
        l_lay.setSpacing(12)

        l_head = QHBoxLayout()
        l_head.addWidget(_make_section_label("本地歌词仓库文件夹与单曲覆盖"), 1)

        add_dir_btn = QPushButton("＋ 添加本地歌词文件夹")
        add_dir_btn.setProperty("tonal", True)
        add_dir_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        add_dir_btn.clicked.connect(self._on_add_local_repo_dir)
        l_head.addWidget(add_dir_btn)

        rm_dir_btn = QPushButton("移除选中")
        rm_dir_btn.setProperty("danger", True)
        rm_dir_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        rm_dir_btn.clicked.connect(self._on_remove_local_repo_dir)
        l_head.addWidget(rm_dir_btn)
        l_lay.addLayout(l_head)

        self._local_dirs_list = QListWidget()
        self._local_dirs_list.setMaximumHeight(110)
        l_lay.addWidget(self._local_dirs_list)

        action_row = QHBoxLayout()
        action_row.setSpacing(10)
        edit_cur_btn = QPushButton("✎ 手动编辑当前歌词（含 ±10s 微调）")
        edit_cur_btn.setProperty("primary", True)
        edit_cur_btn.setMinimumHeight(38)
        edit_cur_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        edit_cur_btn.clicked.connect(self.edit_lyrics_requested.emit)
        action_row.addWidget(edit_cur_btn, 1)

        restore_btn = QPushButton("↺ 恢复在线词源")
        restore_btn.setProperty("danger", True)
        restore_btn.setMinimumHeight(38)
        restore_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        restore_btn.clicked.connect(self.restore_online_lyrics_requested.emit)
        action_row.addWidget(restore_btn)
        l_lay.addLayout(action_row)

        lay.addWidget(local_card)
        lay.addStretch(1)

        return _wrap_scroll_page(page, self)

    # ------------------------------------------------------------------
    # Tab 4: 「超级模式」
    # ------------------------------------------------------------------

    def _build_tab_super(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(6, 6, 10, 12)
        lay.setSpacing(14)

        # 1. Live SPlayer-Next connection card
        conn_card = _make_card(highlight=True, parent=page)
        c_lay = QVBoxLayout(conn_card)
        c_lay.setContentsMargins(18, 16, 18, 16)
        c_lay.setSpacing(12)

        c_head = QHBoxLayout()
        c_head.addWidget(_make_section_label("✦ SPlayer-Next 超级模式实时连接"), 1)
        self._splayer_status_badge = QLabel("等待连接")
        self._splayer_status_badge.setProperty("status", "warn")
        c_head.addWidget(self._splayer_status_badge)
        c_lay.addLayout(c_head)

        self._splayer_detail_lbl = QLabel(
            "正在监听 SPlayer-Next 本地 API（127.0.0.1:14558）与推送桥接（127.0.0.1:14568）。打开 SPlayer 后将自动升级为超级模式。"
        )
        self._splayer_detail_lbl.setProperty("muted", True)
        self._splayer_detail_lbl.setWordWrap(True)
        c_lay.addWidget(self._splayer_detail_lbl)

        port_row = QHBoxLayout()
        port_row.setSpacing(12)
        self._splayer_enable_cb = QCheckBox("启用 SPlayer 超级模式桥接")
        self._splayer_enable_cb.toggled.connect(self._on_splayer_cfg_changed)
        port_row.addWidget(self._splayer_enable_cb)

        port_row.addWidget(QLabel("API 端口："))
        self._splayer_api_port_spin = QSpinBox()
        self._splayer_api_port_spin.setRange(1024, 65535)
        self._splayer_api_port_spin.valueChanged.connect(self._on_splayer_cfg_changed)
        port_row.addWidget(self._splayer_api_port_spin)

        port_row.addWidget(QLabel("桥接端口："))
        self._splayer_bridge_port_spin = QSpinBox()
        self._splayer_bridge_port_spin.setRange(1024, 65535)
        self._splayer_bridge_port_spin.valueChanged.connect(self._on_splayer_cfg_changed)
        port_row.addWidget(self._splayer_bridge_port_spin)

        reconnect_btn = QPushButton("↻ 立即检测")
        reconnect_btn.setProperty("tonal", True)
        reconnect_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reconnect_btn.clicked.connect(self.splayer_reconnect_requested.emit)
        port_row.addWidget(reconnect_btn)
        port_row.addStretch(1)
        c_lay.addLayout(port_row)

        pref_row = QHBoxLayout()
        pref_row.setSpacing(10)
        pref_row.addWidget(QLabel("模式偏好："))
        self._mode_pref_combo = QComboBox()
        for val, label in MODE_PREFERENCE_CHOICES:
            self._mode_pref_combo.addItem(label, val)
        self._mode_pref_combo.currentIndexChanged.connect(self._on_mode_pref_changed)
        pref_row.addWidget(self._mode_pref_combo, 1)
        c_lay.addLayout(pref_row)

        lay.addWidget(conn_card)

        # 2. Normal vs Super Mode comparison card
        cmp_card = _make_card(parent=page)
        cm_lay = QVBoxLayout(cmp_card)
        cm_lay.setContentsMargins(18, 16, 18, 16)
        cm_lay.setSpacing(10)

        cm_lay.addWidget(_make_section_label("普通模式 vs 超级模式对比"))

        cols = QHBoxLayout()
        cols.setSpacing(12)

        normal_box = _make_card(subcard=True, parent=cmp_card)
        n_lay = QVBoxLayout(normal_box)
        n_lay.setContentsMargins(14, 12, 14, 12)
        n_lay.setSpacing(6)
        n_t = QLabel("普通模式（全播放器通用）")
        n_t.setProperty("subheading", True)
        n_b = QLabel(
            "• 自动识别 MPRIS2（Linux）与 GSMTC（Windows）\n"
            "• 兼容网易云、QQ音乐、Spotify、浏览器音乐等\n"
            "• 四大词源自动匹配双语与逐字歌词\n"
            "• 开箱即用，无需给播放器安装任何扩展"
        )
        n_b.setProperty("muted", True)
        n_b.setWordWrap(True)
        n_lay.addWidget(n_t)
        n_lay.addWidget(n_b)
        cols.addWidget(normal_box, 1)

        super_box = _make_card(subcard=True, parent=cmp_card)
        sp_lay = QVBoxLayout(super_box)
        sp_lay.setContentsMargins(14, 12, 14, 12)
        sp_lay.setSpacing(6)
        sp_t = QLabel("✦ 超级模式（SPlayer-Next 专属增强）")
        sp_t.setProperty("accent", True)
        sp_b = QLabel(
            "• 本地 API + 推送桥接毫秒级精准时钟同步\n"
            "• 直取 SPlayer 原生逐字歌词、译文与音译\n"
            "• 高清本地封面传输与切歌零延迟响应\n"
            "• 支持双向选歌播放与本地歌词无损自动回写"
        )
        sp_b.setProperty("muted", True)
        sp_b.setWordWrap(True)
        sp_lay.addWidget(sp_t)
        sp_lay.addWidget(sp_b)
        cols.addWidget(super_box, 1)

        cm_lay.addLayout(cols)
        lay.addWidget(cmp_card)

        # 3. Export SPlayer Bridge & AI Plugin + Auto-writeback Card
        plug_card = _make_card(parent=page)
        pl_lay = QVBoxLayout(plug_card)
        pl_lay.setContentsMargins(18, 16, 18, 16)
        pl_lay.setSpacing(12)

        pl_lay.addWidget(_make_section_label("SPlayer 桥接与 AI 助手插件部署"))
        pl_sub = QLabel("可将无限歌词桥接脚本与 AI 音乐助手导出到任意目录，或直接同步安装到 SPlayer 插件目录。")
        pl_sub.setProperty("muted", True)
        pl_sub.setWordWrap(True)
        pl_lay.addWidget(pl_sub)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        export_btn = QPushButton("导出 SPlayer 桥接与 AI 插件")
        export_btn.setProperty("primary", True)
        export_btn.setMinimumHeight(38)
        export_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        export_btn.clicked.connect(self.splayer_export_plugins_requested.emit)
        btn_row.addWidget(export_btn, 1)

        sync_btn = QPushButton("同步安装到 SPlayer 插件目录")
        sync_btn.setProperty("tonal", True)
        sync_btn.setMinimumHeight(38)
        sync_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        sync_btn.clicked.connect(self.splayer_sync_plugins_requested.emit)
        btn_row.addWidget(sync_btn, 1)
        pl_lay.addLayout(btn_row)

        self._splayer_writeback_cb = QCheckBox("超级模式下自动无损回写歌词到本地音频目录 / 歌词仓库（绝不覆盖已有文件）")
        self._splayer_writeback_cb.toggled.connect(
            lambda v: self._set_cfg_and_emit("splayer", "auto_writeback_lyrics", bool(v))
        )
        pl_lay.addWidget(self._splayer_writeback_cb)

        ai_row = QHBoxLayout()
        ai_row.setSpacing(10)
        self._super_ai_open_btn = QPushButton("✦ 打开 AI 乐评与双语工作台")
        self._super_ai_open_btn.setProperty("tonal", True)
        self._super_ai_open_btn.setMinimumHeight(38)
        self._super_ai_open_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._super_ai_open_btn.clicked.connect(
            lambda _checked=False: self.ai_workbench_requested.emit()
        )
        ai_row.addWidget(self._super_ai_open_btn, 1)

        self._super_ai_badge_cb = QCheckBox("显示桌面悬浮入口（AI 乐评胶囊）")
        self._super_ai_badge_cb.toggled.connect(self._on_super_ai_badge_toggled)
        ai_row.addWidget(self._super_ai_badge_cb)
        pl_lay.addLayout(ai_row)

        lay.addWidget(plug_card)
        lay.addWidget(self._build_web_bridge_card(page))
        lay.addStretch(1)

        return _wrap_scroll_page(page, self)

    def _build_web_bridge_card(self, page: QWidget) -> QWidget:
        card = _make_card(parent=page)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)

        header = QHBoxLayout()
        title = _make_section_label("网页听歌伴侣（Chrome / Edge 扩展 · 油猴脚本）")
        title.setWordWrap(True)
        header.addWidget(title, 1)
        self._web_bridge_status_badge = QLabel("等待连接")
        self._web_bridge_status_badge.setProperty("status", "warn")
        header.addWidget(self._web_bridge_status_badge)
        layout.addLayout(header)

        self._web_bridge_detail_lbl = QLabel()
        self._web_bridge_detail_lbl.setProperty("muted", True)
        self._web_bridge_detail_lbl.setTextFormat(Qt.TextFormat.PlainText)
        self._web_bridge_detail_lbl.setWordWrap(True)
        layout.addWidget(self._web_bridge_detail_lbl)

        controls = QHBoxLayout()
        controls.setSpacing(12)
        self._web_bridge_enable_cb = QCheckBox("启用网页听歌本地桥接")
        self._web_bridge_enable_cb.toggled.connect(self._on_web_bridge_cfg_changed)
        controls.addWidget(self._web_bridge_enable_cb)
        controls.addWidget(QLabel("本地端口："))
        self._web_bridge_port_spin = QSpinBox()
        self._web_bridge_port_spin.setRange(1024, 65535)
        self._web_bridge_port_spin.setKeyboardTracking(False)
        self._web_bridge_port_spin.valueChanged.connect(self._on_web_bridge_cfg_changed)
        controls.addWidget(self._web_bridge_port_spin)
        controls.addStretch(1)
        layout.addLayout(controls)

        guide = QLabel("脚本与扩展任选其一，安装后刷新音乐页。B 站与 YouTube 视频需点击页面右下角的「🎵 无限歌词」开启。")
        guide.setProperty("muted", True)
        guide.setWordWrap(True)
        layout.addWidget(guide)
        actions = QHBoxLayout()
        actions.setSpacing(10)
        for label, role, signal in (
            ("导出油猴脚本 (.user.js)", "primary", self.web_bridge_export_userscript_requested),
            ("导出浏览器扩展目录", "tonal", self.web_bridge_export_extension_requested),
            ("📖 查看图文教程", "tonal", self.web_bridge_tutorial_requested),
        ):
            button = QPushButton(label)
            button.setProperty(role, True)
            button.setMinimumHeight(38)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, export=signal: export.emit())
            actions.addWidget(button, 1)
        layout.addLayout(actions)
        return card

    # ------------------------------------------------------------------
    # Tab 5: 「设置」 (STRICT ORDER: Index 0 = Community Plugin Card!)
    # ------------------------------------------------------------------

    def _build_tab_settings(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(6, 6, 10, 12)
        lay.setSpacing(14)

        # INDEX 0 (VERY TOP!): 扩展插件 · 巴士乐友广场（可选）
        self._settings_comm_card = _make_card(highlight=True, parent=page)
        sc_lay = QVBoxLayout(self._settings_comm_card)
        sc_lay.setContentsMargins(18, 16, 18, 16)
        sc_lay.setSpacing(10)

        sc_head = QHBoxLayout()
        sc_head.addWidget(_make_section_label("扩展插件 · 巴士乐友广场（可选）"), 1)
        self._settings_comm_badge = QLabel("未安装")
        self._settings_comm_badge.setProperty("badge", True)
        sc_head.addWidget(self._settings_comm_badge)
        sc_lay.addLayout(sc_head)

        self._settings_comm_desc = QLabel(
            "纯插件化社区扩展：未安装时不会向社区服务器发送任何后台请求。安装前强制校验 HTTPS 官方源与 SHA-256。"
        )
        self._settings_comm_desc.setProperty("muted", True)
        self._settings_comm_desc.setWordWrap(True)
        sc_lay.addWidget(self._settings_comm_desc)

        self._settings_comm_progress = QProgressBar()
        self._settings_comm_progress.setVisible(False)
        sc_lay.addWidget(self._settings_comm_progress)

        sc_btns = QHBoxLayout()
        sc_btns.setSpacing(10)
        self._settings_comm_primary_btn = QPushButton("↓ 下载社区插件")
        self._settings_comm_primary_btn.setProperty("primary", True)
        self._settings_comm_primary_btn.setMinimumHeight(36)
        self._settings_comm_primary_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._settings_comm_primary_btn.clicked.connect(self._on_community_primary_clicked)
        sc_btns.addWidget(self._settings_comm_primary_btn)

        self._settings_comm_update_btn = QPushButton("检查插件更新")
        self._settings_comm_update_btn.setProperty("tonal", True)
        self._settings_comm_update_btn.setMinimumHeight(36)
        self._settings_comm_update_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._settings_comm_update_btn.setVisible(False)
        self._settings_comm_update_btn.clicked.connect(self.community_check_update_requested.emit)
        sc_btns.addWidget(self._settings_comm_update_btn)

        self._settings_comm_uninstall_btn = QPushButton("卸载插件")
        self._settings_comm_uninstall_btn.setProperty("danger", True)
        self._settings_comm_uninstall_btn.setMinimumHeight(36)
        self._settings_comm_uninstall_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._settings_comm_uninstall_btn.setVisible(False)
        self._settings_comm_uninstall_btn.clicked.connect(self._on_confirm_uninstall_community)
        sc_btns.addWidget(self._settings_comm_uninstall_btn)
        sc_btns.addStretch(1)
        sc_lay.addLayout(sc_btns)

        lay.addWidget(self._settings_comm_card)

        # INDEX 1: Linux Lazy Desktop Integration Card (or Windows Startup Card)
        sys_card = _make_card(parent=page)
        sy_lay = QVBoxLayout(sys_card)
        sy_lay.setContentsMargins(18, 16, 18, 16)
        sy_lay.setSpacing(10)

        is_linux = self._env_info.os_name == "linux"
        sy_head = QHBoxLayout()
        sy_head.addWidget(
            _make_section_label("Linux 懒人桌面集成" if is_linux else "Windows 系统集成与开机自启"),
            1,
        )
        self._sys_env_badge = QLabel(self._format_env_pill_text())
        self._sys_env_badge.setProperty("status", "ok" if not self._env_info.gnome_wayland_limited else "warn")
        sy_head.addWidget(self._sys_env_badge)
        sy_lay.addLayout(sy_head)

        self._sys_env_detail = QLabel(self._format_env_detail_text())
        self._sys_env_detail.setProperty("muted", True)
        self._sys_env_detail.setWordWrap(True)
        sy_lay.addWidget(self._sys_env_detail)

        if is_linux:
            cap_row = QHBoxLayout()
            cap_row.setSpacing(8)
            self._sys_qpa_pill = QLabel("QPA：检测中")
            self._sys_qpa_pill.setProperty("badge", True)
            self._sys_ls_lib_pill = QLabel("Layer-Shell 库：检测中")
            self._sys_ls_lib_pill.setProperty("badge", True)
            self._sys_ls_proto_pill = QLabel("穿透协议：检测中")
            self._sys_ls_proto_pill.setProperty("badge", True)
            self._sys_wm_compositor_pill = QLabel("")
            self._sys_wm_compositor_pill.setProperty("badge", True)
            self._sys_wm_compositor_pill.setVisible(False)
            cap_row.addWidget(self._sys_qpa_pill)
            cap_row.addWidget(self._sys_ls_lib_pill)
            cap_row.addWidget(self._sys_ls_proto_pill)
            cap_row.addWidget(self._sys_wm_compositor_pill)
            cap_row.addStretch(1)
            sy_lay.addLayout(cap_row)

        sy_btns = QHBoxLayout()
        sy_btns.setSpacing(10)

        self._shortcut_install_btn = QPushButton(
            "添加应用菜单与桌面图标" if is_linux else "创建桌面快捷方式"
        )
        self._shortcut_install_btn.setProperty("primary", True)
        self._shortcut_install_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._shortcut_install_btn.clicked.connect(self._on_install_shortcut)
        sy_btns.addWidget(self._shortcut_install_btn)

        self._shortcut_remove_btn = QPushButton("移除快捷方式")
        self._shortcut_remove_btn.setProperty("danger", True)
        self._shortcut_remove_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._shortcut_remove_btn.clicked.connect(self._on_remove_shortcut)
        sy_btns.addWidget(self._shortcut_remove_btn)

        self._autostart_btn = QPushButton("开机自动启动")
        self._autostart_btn.setProperty("tonal", True)
        self._autostart_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._autostart_btn.clicked.connect(self._on_toggle_autostart)
        sy_btns.addWidget(self._autostart_btn)

        if is_linux:
            welcome_btn = QPushButton("打开 Linux 首次引导向导")
            welcome_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            welcome_btn.clicked.connect(self.linux_welcome_requested.emit)
            sy_btns.addWidget(welcome_btn)

        sy_btns.addStretch(1)
        sy_lay.addLayout(sy_btns)

        self._sys_action_feedback = QLabel("")
        self._sys_action_feedback.setProperty("muted", True)
        self._sys_action_feedback.setWordWrap(True)
        self._sys_action_feedback.setVisible(False)
        sy_lay.addWidget(self._sys_action_feedback)

        if is_linux:
            self._sys_wm_hint_box = _make_card(subcard=True, parent=sys_card)
            wm_lay = QVBoxLayout(self._sys_wm_hint_box)
            wm_lay.setContentsMargins(12, 10, 12, 10)
            wm_lay.setSpacing(6)

            wm_head = QHBoxLayout()
            self._sys_wm_hint_title = QLabel("i3wm / picom 透明悬浮推荐配置")
            self._sys_wm_hint_title.setProperty("subheading", True)
            self._sys_wm_hint_copy_btn = QPushButton("复制 i3 / picom 配置")
            self._sys_wm_hint_copy_btn.setProperty("tonal", True)
            self._sys_wm_hint_copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self._sys_wm_hint_copy_btn.clicked.connect(self._on_copy_wm_config_hint)
            wm_head.addWidget(self._sys_wm_hint_title, 1)
            wm_head.addWidget(self._sys_wm_hint_copy_btn)
            wm_lay.addLayout(wm_head)

            self._sys_wm_hint_edit = QPlainTextEdit(self._sys_wm_hint_box)
            self._sys_wm_hint_edit.setReadOnly(True)
            self._sys_wm_hint_edit.setFixedHeight(138)
            mono = QFont("Monospace")
            mono.setStyleHint(QFont.StyleHint.Monospace)
            mono.setPointSize(9)
            self._sys_wm_hint_edit.setFont(mono)
            wm_lay.addWidget(self._sys_wm_hint_edit)

            self._sys_wm_hint_box.setVisible(False)
            sy_lay.addWidget(self._sys_wm_hint_box)

        tray_row = QHBoxLayout()
        tray_row.setSpacing(18)
        self._close_to_tray_cb = QCheckBox("点击关闭按钮时最小化到系统托盘")
        self._close_to_tray_cb.toggled.connect(
            lambda v: self._set_cfg_and_emit("general", "close_to_tray", bool(v))
        )
        self._start_min_cb = QCheckBox("启动时静默最小化到系统托盘")
        self._start_min_cb.toggled.connect(
            lambda v: self._set_cfg_and_emit("general", "start_minimized", bool(v))
        )
        self._panel_topmost_cb = QCheckBox("控制面板置顶")
        self._panel_topmost_cb.toggled.connect(self._on_panel_topmost_toggled)
        tray_row.addWidget(self._close_to_tray_cb)
        tray_row.addWidget(self._start_min_cb)
        tray_row.addWidget(self._panel_topmost_cb)
        tray_row.addStretch(1)
        sy_lay.addLayout(tray_row)

        sy_lay.addSpacing(8)
        gpu_head = QHBoxLayout()
        gpu_head.addWidget(_make_section_label("渲染性能与显卡加速（GPU）"), 1)
        self._gpu_status_badge = QLabel("等待检测")
        self._gpu_status_badge.setProperty("badge", True)
        gpu_head.addWidget(self._gpu_status_badge)
        sy_lay.addLayout(gpu_head)

        self._gpu_mode_combo = QComboBox()
        self._gpu_mode_combo.addItem("自动检测显卡（推荐）", "auto")
        self._gpu_mode_combo.addItem("GPU 硬件加速 (OpenGL)", "gpu")
        self._gpu_mode_combo.addItem("纯 CPU 兼容模式", "cpu")
        self._max_render_fps_combo = QComboBox()
        self._max_render_fps_combo.addItem("自动匹配屏幕刷新率", 0)
        self._max_render_fps_combo.addItem("标准流畅（60 FPS）", 60)
        self._max_render_fps_combo.addItem("低配节能（30 FPS）", 30)
        self._max_render_fps_combo.addItem("极限节能（20 FPS）", 20)
        for label, combo, key in (
            ("渲染加速", self._gpu_mode_combo, "gpu_acceleration"),
            ("动画帧率上限", self._max_render_fps_combo, "max_render_fps"),
        ):
            row = QHBoxLayout()
            caption = QLabel(label)
            caption.setMinimumWidth(110)
            caption.setBuddy(combo)
            row.addWidget(caption)
            row.addWidget(combo, 1)
            sy_lay.addLayout(row)
            combo.currentIndexChanged.connect(
                lambda _index, c=combo, k=key: self._set_cfg_and_emit("general", k, c.currentData())
            )
        self._gpu_status_detail = QLabel("三个悬浮窗共用此设置。硬件加速不可用时自动切回 CPU。")
        self._gpu_status_detail.setTextFormat(Qt.TextFormat.PlainText)
        self._gpu_status_detail.setWordWrap(True)
        self._gpu_status_detail.setProperty("muted", True)
        sy_lay.addWidget(self._gpu_status_detail)

        self._retro_recommended = False
        self._retro_banner = QFrame()
        self._retro_banner.setObjectName("HighlightCard")
        self._retro_banner.setProperty("highlight", True)
        banner_layout = QVBoxLayout(self._retro_banner)
        self._retro_hint = QLabel()
        self._retro_hint.setWordWrap(True)
        banner_layout.addWidget(self._retro_hint, 1)
        self._retro_enable_btn = QPushButton("⚡ 一键开启复古极速模式")
        self._retro_enable_btn.setProperty("primary", True)
        retro_actions = QHBoxLayout()
        self._retro_force_gpu_btn = QPushButton("⚡ 仍强行启用 GPU")
        self._retro_force_gpu_btn.clicked.connect(self._force_gpu)
        retro_actions.addWidget(self._retro_force_gpu_btn)
        retro_actions.addWidget(self._retro_enable_btn)
        retro_actions.addStretch()
        banner_layout.addLayout(retro_actions)
        self._retro_banner.hide()
        sy_lay.addWidget(self._retro_banner)

        self._retro_mode_cb = QCheckBox("🕹️ 复古极速模式（老旧 CPU / GMA X3100 / RV515 / 家电级极限节能）")
        self._retro_mode_cb.setProperty("subheading", True)
        self._retro_mode_cb.toggled.connect(self._on_retro_toggled)
        self._retro_enable_btn.clicked.connect(lambda: self._retro_mode_cb.setChecked(True))
        sy_lay.addWidget(self._retro_mode_cb)
        retro_detail = QLabel(
            "零显存纯 2D 直绘 · 瞬切免动画 · Qt 图片缓存上限 4 MB · 适配小屏与老旧设备。"
            "关闭后无损恢复原画质与 GPU 加速设置。"
        )
        retro_detail.setWordWrap(True)
        sy_lay.addWidget(retro_detail)
        if is_linux:
            self._retro_help_card = RetroHelpCard()
            sy_lay.addWidget(self._retro_help_card)

        lay.addWidget(sys_card)

        # INDEX 2: 外观与主题卡片
        theme_card = _make_card(parent=page)
        th_lay = QVBoxLayout(theme_card)
        th_lay.setContentsMargins(18, 16, 18, 16)
        th_lay.setSpacing(12)

        th_lay.addWidget(_make_section_label("外观与主题 · 暗夜玻璃与自定义配色"))

        preset_row = QHBoxLayout()
        preset_row.setSpacing(10)
        preset_row.addWidget(QLabel("预设主题："))
        self._theme_preset_combo = QComboBox()
        for pal in list_theme_presets():
            self._theme_preset_combo.addItem(pal.name, pal.id)
        self._theme_preset_combo.currentIndexChanged.connect(self._on_theme_preset_changed)
        preset_row.addWidget(self._theme_preset_combo, 1)
        th_lay.addLayout(preset_row)

        color_row = QHBoxLayout()
        color_row.setSpacing(10)
        self._custom_color_buttons: dict[str, QPushButton] = {}
        for key, label in CUSTOM_COLOR_FIELDS:
            btn = QPushButton(label)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setMinimumHeight(34)
            btn.clicked.connect(lambda _c=False, k=key, lbl=label: self._on_pick_custom_color(k, lbl))
            color_row.addWidget(btn, 1)
            self._custom_color_buttons[key] = btn
        th_lay.addLayout(color_row)

        # Wallpaper selection + opacity + frosted blur
        wp_row = QHBoxLayout()
        wp_row.setSpacing(10)
        wp_row.addWidget(QLabel("面板底图："))
        self._wallpaper_lbl = QLabel("默认八芒星封面（可更换自定义底图）")
        self._wallpaper_lbl.setProperty("muted", True)
        wp_row.addWidget(self._wallpaper_lbl, 1)

        choose_wp_btn = QPushButton("选择底图")
        choose_wp_btn.setProperty("tonal", True)
        choose_wp_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        choose_wp_btn.clicked.connect(self._on_choose_wallpaper)
        wp_row.addWidget(choose_wp_btn)

        clear_wp_btn = QPushButton("恢复默认")
        clear_wp_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        clear_wp_btn.clicked.connect(self._on_clear_wallpaper)
        wp_row.addWidget(clear_wp_btn)
        th_lay.addLayout(wp_row)

        wp_op_row, self._wp_opacity_slider, self._wp_opacity_spin = self._make_slider_spin_row(
            "底图透明度：",
            0,
            80,
            " %",
            self._on_wallpaper_opacity_changed,
        )
        th_lay.addLayout(wp_op_row)

        wp_blur_row, self._wp_blur_slider, self._wp_blur_spin = self._make_slider_spin_row(
            "底图磨砂：",
            0,
            100,
            " %",
            self._on_wallpaper_blur_changed,
        )
        th_lay.addLayout(wp_blur_row)

        rand_row = QHBoxLayout()
        rand_row.setSpacing(18)
        self._rand_font_cb = QCheckBox("切歌时按歌随机切换字体预设")
        self._rand_font_cb.toggled.connect(self._on_random_font_toggled)
        self._rand_palette_cb = QCheckBox("切歌时按歌随机切换主题配色")
        self._rand_palette_cb.toggled.connect(self._on_random_palette_toggled)
        rand_row.addWidget(self._rand_font_cb)
        rand_row.addWidget(self._rand_palette_cb)
        rand_row.addStretch(1)
        th_lay.addLayout(rand_row)

        lay.addWidget(theme_card)

        # INDEX 3: 版本更新与公告卡片
        upd_card = _make_card(parent=page)
        u_lay = QVBoxLayout(upd_card)
        u_lay.setContentsMargins(18, 16, 18, 16)
        u_lay.setSpacing(10)

        u_head = QHBoxLayout()
        u_head.addWidget(_make_section_label("版本更新与更新公告"), 1)
        self._ver_badge = QLabel(f"当前版本 · v{APP_VERSION}")
        self._ver_badge.setProperty("badge", True)
        u_head.addWidget(self._ver_badge)
        u_lay.addLayout(u_head)

        self._update_status_lbl = QLabel("支持官方安全通道检查更新，并在安装前强制进行 SHA-256 完整性校验。")
        self._update_status_lbl.setTextFormat(Qt.TextFormat.PlainText)
        self._update_status_lbl.setProperty("muted", True)
        self._update_status_lbl.setWordWrap(True)
        u_lay.addWidget(self._update_status_lbl)

        self._update_progress = QProgressBar()
        self._update_progress.setVisible(False)
        u_lay.addWidget(self._update_progress)

        u_btns = QHBoxLayout()
        u_btns.setSpacing(10)
        self._check_update_btn = QPushButton("检查软件更新")
        self._check_update_btn.setProperty("primary", True)
        self._check_update_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._check_update_btn.clicked.connect(self.app_update_check_requested.emit)
        u_btns.addWidget(self._check_update_btn)

        self._install_update_btn = QPushButton("下载并校验安装新版本")
        self._install_update_btn.setProperty("tonal", True)
        self._install_update_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._install_update_btn.setVisible(False)
        self._install_update_btn.clicked.connect(self.app_update_download_install_requested.emit)
        u_btns.addWidget(self._install_update_btn)

        ann_btn = QPushButton(f"查看 v{APP_VERSION} 更新公告")
        ann_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        ann_btn.clicked.connect(self.release_announcement_requested.emit)
        u_btns.addWidget(ann_btn)
        u_btns.addStretch(1)
        u_lay.addLayout(u_btns)

        preview_head = QHBoxLayout()
        preview_head.addWidget(_make_section_label("🧪 测试版本通道"), 1)
        preview_badge = QLabel("仅手动升级 · 不自动静默更新")
        preview_badge.setProperty("badge", True)
        preview_head.addWidget(preview_badge)
        u_lay.addLayout(preview_head)
        self._preview_update_lbl = QLabel()
        self._preview_update_lbl.setTextFormat(Qt.TextFormat.PlainText)
        self._preview_update_lbl.setWordWrap(True)
        self._preview_update_lbl.setProperty("muted", True)
        u_lay.addWidget(self._preview_update_lbl)
        self._install_preview_btn = QPushButton()
        self._install_preview_btn.setProperty("tonal", True)
        self._install_preview_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._install_preview_btn.clicked.connect(self.app_preview_update_download_install_requested.emit)
        u_lay.addWidget(self._install_preview_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self.set_app_preview_update_result(None)

        u_checks = QGridLayout()
        u_checks.setHorizontalSpacing(18)
        u_checks.setVerticalSpacing(8)
        self._auto_check_upd_cb = QCheckBox("启动时自动检查软件更新")
        self._auto_check_upd_cb.toggled.connect(
            lambda v: self._set_cfg_and_emit("general", "check_update_on_startup", bool(v))
        )
        self._auto_silent_upd_cb = QCheckBox("后台自动下载并在退出时静默更新（含已安装插件）")
        self._auto_silent_upd_cb.toggled.connect(
            lambda v: self._set_cfg_and_emit("general", "auto_silent_update", bool(v))
        )
        self._suppress_ann_cb = QCheckBox("不再自动弹出版本更新公告")
        self._suppress_ann_cb.toggled.connect(
            lambda v: self._set_cfg_and_emit("release_announcement", "suppress", bool(v))
        )
        u_checks.addWidget(self._auto_check_upd_cb, 0, 0)
        u_checks.addWidget(self._suppress_ann_cb, 0, 1)
        u_checks.addWidget(self._auto_silent_upd_cb, 1, 0, 1, 2)
        u_checks.setColumnStretch(2, 1)
        u_lay.addLayout(u_checks)

        lay.addWidget(upd_card)
        lay.addStretch(1)

        return _wrap_scroll_page(page, self)

    # ------------------------------------------------------------------
    # System Tray
    # ------------------------------------------------------------------

    def _setup_tray(self) -> None:
        self._tray_menu = QMenu(self)

        self._tray_show_action = QAction("显示 / 隐藏主控制面板", self._tray_menu)
        self._tray_show_action.triggered.connect(self.toggle_panel_visibility)
        self._tray_menu.addAction(self._tray_show_action)

        self._tray_menu.addSeparator()

        self._tray_mode_actions: dict[OverlayModeId, QAction] = {}
        for mode_id, label in (
            ("teleprompter", "3D 艺术提词"),
            ("desktop_bar", "传统桌面歌词"),
            ("dynamic_island", "顶部灵动岛"),
        ):
            act = QAction(label, self._tray_menu)
            act.setCheckable(True)
            act.triggered.connect(lambda checked, m=mode_id: self._on_mode_enabled_changed(m, checked))
            self._tray_menu.addAction(act)
            self._tray_mode_actions[mode_id] = act

        self._tray_menu.addSeparator()

        self._tray_bar_lock_action = QAction("锁定传统桌面歌词位置", self._tray_menu)
        self._tray_bar_lock_action.setCheckable(True)
        self._tray_bar_lock_action.triggered.connect(
            lambda checked: self._set_cfg_and_emit("overlays", "desktop_bar", "locked", bool(checked))
        )
        self._tray_menu.addAction(self._tray_bar_lock_action)

        self._tray_menu.addSeparator()

        self._tray_community_action = QAction("✦ 打开巴士乐友广场", self._tray_menu)
        self._tray_community_action.setVisible(False)
        self._tray_community_action.triggered.connect(self.community_open_requested.emit)
        self._tray_menu.addAction(self._tray_community_action)

        self._tray_ai_open_action = QAction("✦ 打开 AI 乐评工作台", self._tray_menu)
        self._tray_ai_open_action.triggered.connect(
            lambda _checked=False: self.ai_workbench_requested.emit()
        )
        self._tray_menu.addAction(self._tray_ai_open_action)

        self._tray_ai_badge_action = QAction("显示 AI 桌面悬浮入口", self._tray_menu)
        self._tray_ai_badge_action.setCheckable(True)
        self._tray_ai_badge_action.triggered.connect(self._on_tray_ai_badge_toggled)
        self._tray_menu.addAction(self._tray_ai_badge_action)

        tray_fb_action = QAction("💬 提交反馈", self._tray_menu)
        tray_fb_action.triggered.connect(self.feedback_requested.emit)
        self._tray_menu.addAction(tray_fb_action)

        self._tray_menu.addSeparator()

        tray_quit_action = QAction(f"退出 {APP_NAME}", self._tray_menu)
        tray_quit_action.triggered.connect(self.request_quit)
        self._tray_menu.addAction(tray_quit_action)

        self._tray: QSystemTrayIcon | None = None
        try:
            tray = QSystemTrayIcon(build_octagram_icon(64, self._palette), self)
            tray.setToolTip(f"{APP_NAME} v{APP_VERSION}")
            tray.setContextMenu(self._tray_menu)
            tray.activated.connect(self._on_tray_activated)
            self._tray = tray
            if QSystemTrayIcon.isSystemTrayAvailable():
                tray.show()
        except Exception:
            self._tray = None

    def _refresh_ai_tooltip(self) -> None:
        btn = getattr(self, "_top_ai_btn", None)
        if btn is None:
            return
        state = "桌面悬浮入口已显示" if self._ai_badge_checked else "桌面悬浮入口已隐藏"
        btn.setToolTip(
            f"阅读 AI 乐评历史（{self._ai_review_count} 条），"
            f"右键可显示或隐藏桌面悬浮入口（{state}）。"
        )

    def set_ai_badge_checked(self, checked: bool) -> None:
        """Update super-mode checkbox and tray toggle without emitting feedback loops."""
        value = bool(checked)
        self._ai_badge_checked = value
        for widget in (
            getattr(self, "_super_ai_badge_cb", None),
            getattr(self, "_tray_ai_badge_action", None),
        ):
            if widget is None:
                continue
            try:
                blocked = widget.blockSignals(True)
                widget.setChecked(value)
                widget.blockSignals(blocked)
            except Exception:
                pass
        self._refresh_ai_tooltip()

    def set_ai_review_count(self, count: int) -> None:
        try:
            value = max(0, int(count))
        except (TypeError, ValueError):
            value = 0
        self._ai_review_count = value
        self._refresh_ai_tooltip()

    def _apply_ai_badge_toggle(self, checked: bool) -> None:
        value = bool(checked)
        self._ai_badge_checked = value
        try:
            self._config.set("ai_workbench", "desktop_badge", value, save=True)
        except Exception:
            pass
        self.set_ai_badge_checked(value)
        self.ai_badge_toggled.emit(value)

    def _on_super_ai_badge_toggled(self, checked: bool) -> None:
        if self._syncing:
            return
        self._apply_ai_badge_toggle(checked)

    def _on_tray_ai_badge_toggled(self, checked: bool = False) -> None:
        if self._syncing:
            return
        self._apply_ai_badge_toggle(checked)

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.toggle_panel_visibility()

    def toggle_panel_visibility(self) -> None:
        if self.isVisible() and not self.isMinimized():
            self.hide()
        else:
            self.show_and_raise()

    def show_and_raise(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def request_quit(self) -> None:
        self._force_quit = True
        self.quit_requested.emit()

    def prepare_for_exit(self) -> None:
        self._force_quit = True
        self._vinyl.set_playing(False)
        if self._tray is not None:
            try:
                self._tray.hide()
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Theme & Cached Blurred Wallpaper Painting
    # ------------------------------------------------------------------

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        warm_btn_qss = """
QPushButton#WarmFeedbackButton {
    background-color: rgba(240, 168, 108, 0.22);
    color: #FFD7A8;
    border: 1px solid rgba(244, 182, 120, 0.62);
    border-radius: 11px;
    padding: 6px 13px;
    font-weight: 700;
}
QPushButton#WarmFeedbackButton:hover {
    background-color: rgba(244, 182, 120, 0.34);
    border-color: #FFD7A8;
    color: #FFF4E6;
}
QPushButton#WarmFeedbackButton:pressed {
    background-color: rgba(240, 168, 108, 0.45);
}
"""
        self.setStyleSheet(build_app_stylesheet(palette) + warm_btn_qss)
        icon = build_octagram_icon(64, palette)
        self.setWindowIcon(icon)
        self._top_icon_lbl.setPixmap(build_octagram_pixmap(32, palette))
        self._vinyl.apply_theme(palette)
        self._prev_btn.apply_theme(palette)
        self._play_pause_btn.apply_theme(palette)
        self._next_btn.apply_theme(palette)
        self._display_area_card.apply_theme(palette)
        self._focus_3d_panel.apply_theme(palette)
        self._art_preview_stage.apply_theme(palette)
        self._refresh_art_preview()
        if self._tray is not None:
            self._tray.setIcon(icon)
        if self._overlay_helper is not None:
            try:
                self._overlay_helper.apply_window_theme_frame(self, palette)
            except Exception:
                pass
        self._reload_wallpaper_from_config()
        self.update()

    def _reload_wallpaper_from_config(self) -> None:
        wp_path = str(self._config.get("theme", "wallpaper_path", default="") or "").strip()
        raw_opacity = self._config.get("theme", "wallpaper_opacity", default=0.28)
        self._wallpaper_opacity = max(0.0, min(0.80, float(0.28 if raw_opacity is None else raw_opacity)))
        raw_blur = self._config.get("theme", "wallpaper_blur", default=0)
        new_blur = max(0, min(100, int(0 if raw_blur is None else raw_blur)))
        if new_blur != self._wallpaper_blur:
            self._wallpaper_blur = new_blur
            self._wallpaper_render_cache_key = None
            self._wallpaper_render_cache_pix = None

        if wp_path != self._wallpaper_path_loaded:
            self._wallpaper_path_loaded = wp_path
            self._wallpaper_render_cache_key = None
            self._wallpaper_render_cache_pix = None
            if wp_path and Path(wp_path).is_file():
                pix = QPixmap(wp_path)
                if not pix.isNull():
                    self._wallpaper_pixmap = pix
                    self._using_default_wallpaper = False
                    return
            default_pix = _load_default_wallpaper_pixmap()
            self._wallpaper_pixmap = default_pix
            self._using_default_wallpaper = default_pix is not None

    def _get_rendered_wallpaper_pixmap(self, target_w: int, target_h: int) -> QPixmap | None:
        if self._wallpaper_pixmap is None or target_w <= 0 or target_h <= 0:
            return None
        key = (
            int(target_w),
            int(target_h),
            int(self._wallpaper_blur),
            self._wallpaper_path_loaded,
            self._using_default_wallpaper,
        )
        if self._wallpaper_render_cache_key == key and self._wallpaper_render_cache_pix is not None:
            return self._wallpaper_render_cache_pix

        scaled = self._wallpaper_pixmap.scaled(
            target_w,
            target_h,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        cx = max(0, (scaled.width() - target_w) // 2)
        cy = max(0, (scaled.height() - target_h) // 2)
        cropped = scaled.copy(cx, cy, target_w, target_h)

        blur_pct = self._wallpaper_blur
        if blur_pct > 0:
            # Fast, smooth cached downscale-upscale frosted blur (zero per-paint overhead)
            passes = 2 if blur_pct < 55 else 3
            divisor = 1.0 + (blur_pct / 100.0) * 18.0
            small_w = max(12, int(round(target_w / divisor)))
            small_h = max(12, int(round(target_h / divisor)))
            cur = cropped
            for _ in range(passes):
                tiny = cur.scaled(
                    small_w,
                    small_h,
                    Qt.AspectRatioMode.IgnoreAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                cur = tiny.scaled(
                    target_w,
                    target_h,
                    Qt.AspectRatioMode.IgnoreAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            cropped = cur

        self._wallpaper_render_cache_key = key
        self._wallpaper_render_cache_pix = cropped
        return cropped

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(self._palette.bg_primary))

        if self._wallpaper_pixmap is not None and self._wallpaper_opacity > 0.005:
            rendered = self._get_rendered_wallpaper_pixmap(self.width(), self.height())
            if rendered is not None and not rendered.isNull():
                painter.save()
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
                painter.setOpacity(self._wallpaper_opacity)
                painter.drawPixmap(0, 0, rendered)
                # Subtle dark-plum atmospheric scrim preserving ultra-crisp card legibility
                painter.setOpacity(1.0)
                scrim = QLinearGradient(0.0, 0.0, 0.0, float(self.height()))
                top_veil = QColor(self._palette.bg_primary)
                top_veil.setAlpha(122 if self._using_default_wallpaper else 132)
                bot_veil = QColor(self._palette.bg_primary)
                bot_veil.setAlpha(156 if self._using_default_wallpaper else 148)
                scrim.setColorAt(0.0, top_veil)
                scrim.setColorAt(1.0, bot_veil)
                painter.fillRect(self.rect(), scrim)
                painter.restore()

        painter.end()

    def closeEvent(self, event: QCloseEvent) -> None:
        close_to_tray = bool(self._config.get("general", "close_to_tray", default=True))
        if (
            not self._force_quit
            and close_to_tray
            and self._tray is not None
            and self._tray.isVisible()
        ):
            event.ignore()
            self.hide()
            return
        self.prepare_for_exit()
        self.quit_requested.emit()
        event.accept()

    # ------------------------------------------------------------------
    # Config -> UI Synchronization
    # ------------------------------------------------------------------

    def sync_from_config(self) -> None:
        """Populate every control cleanly from ConfigManager without emitting loops."""
        self._syncing = True
        try:
            snap = self._config.snapshot()
            general = snap.get("general", {}) or {}
            overlays = snap.get("overlays", {}) or {}
            tp = overlays.get("teleprompter", {}) or {}
            bar = overlays.get("desktop_bar", {}) or {}
            isl = overlays.get("dynamic_island", {}) or {}
            lyrics = snap.get("lyrics", {}) or {}
            splayer = snap.get("splayer", {}) or {}
            theme = snap.get("theme", {}) or {}
            font_lib = snap.get("font_library", {}) or {}
            ann = snap.get("release_announcement", {}) or {}

            # 3-Mode toggles & bilingual dropdowns (strictly isolated)
            for mode_id, m_cfg in (("teleprompter", tp), ("desktop_bar", bar), ("dynamic_island", isl)):
                en = bool(m_cfg.get("enabled", False))
                bi = str(m_cfg.get("bilingual_mode", "bilingual"))
                if bi not in ALL_BILINGUAL_MODES:
                    bi = "bilingual"

                q_btn = self._quick_mode_toggles[mode_id]
                q_btn.setChecked(en)
                q_btn.setText("已开启" if en else "已关闭")
                _set_combo_by_data(self._quick_mode_bilingual[mode_id], bi)

                self._detail_mode_checks[mode_id].setChecked(en)
                _set_combo_by_data(self._detail_mode_bilingual[mode_id], bi)

                if mode_id in self._tray_mode_actions:
                    self._tray_mode_actions[mode_id].setChecked(en)

            # Tab 1 Card 1: 3D Teleprompter Appearance & Material
            self._tp_trans_scale_spin.setValue(int(tp.get("translation_scale_pct", 74)))
            self._tp_trans_gap_spin.setValue(int(tp.get("translation_gap_px", 8)))
            self._refresh_style_presets_combo(tp)

            _apply_swatch_style(
                self._tp_text_color_btn, str(tp.get("text_color", "") or ""), self._palette.lyric_primary
            )
            self._tp_shadow_cb.setChecked(bool(tp.get("shadow_enabled", True)))
            _apply_swatch_style(
                self._tp_shadow_color_btn, str(tp.get("shadow_color", "#000000") or "#000000"), "#000000"
            )
            self._tp_stroke_cb.setChecked(bool(tp.get("stroke_enabled", False)))
            _apply_swatch_style(
                self._tp_stroke_color_btn, str(tp.get("stroke_color", "#261A30") or "#261A30"), "#261A30"
            )
            self._tp_stroke_width_spin.setValue(float(tp.get("stroke_width", 2.0)))
            self._tp_cover_follow_cb.setChecked(bool(tp.get("cover_color_follow", False)))

            self._tp_glow_cb.setChecked(bool(tp.get("glow_enabled", True)))
            _apply_swatch_style(
                self._tp_glow_color_btn, str(tp.get("glow_color", "") or ""), self._palette.lyric_glow
            )
            self._set_inline_slider(self._tp_glow_size_slider, self._tp_glow_size_lbl, int(tp.get("glow_size", 14)), " px")
            self._set_inline_slider(self._tp_glow_alpha_slider, self._tp_glow_alpha_lbl, int(tp.get("glow_alpha", 42)), "")

            self._set_inline_slider(
                self._tp_opacity_slider, self._tp_opacity_lbl, int(tp.get("lyric_opacity", 100)), "%"
            )
            self._set_inline_slider(self._tp_weight_slider, self._tp_weight_lbl, int(tp.get("font_weight", 50)), "")
            self._tp_bold_cb.setChecked(bool(tp.get("font_bold", False)))
            self._tp_italic_cb.setChecked(bool(tp.get("font_italic", False)))
            self._tp_karaoke_cb.setChecked(bool(tp.get("karaoke_sweep", True)))

            # Tab 1 Card 2: Spatial Layout & 3D Perspective
            art_style_val = str(tp.get("art_style", "classic_bus") or "classic_bus")
            _set_combo_by_data(self._tp_art_style_combo, art_style_val)
            self._sync_focus_panel(art_style_val, tp)
            self._update_karaoke_context_hint(art_style_val)
            self._tp_tilt_cb.setChecked(bool(tp.get("tilt_enabled", True)))
            ang_min = int(tp.get("angle_min", -30))
            ang_max = int(tp.get("angle_max", 30))
            if ang_min > ang_max:
                ang_min, ang_max = ang_max, ang_min
            self._tp_angle_min_spin.setValue(ang_min)
            self._tp_angle_max_spin.setValue(ang_max)
            self._tp_hwrap_cb.setChecked(bool(tp.get("horizontal_wrap", True)))

            self._tp_perspective_cb.setChecked(bool(tp.get("perspective_enabled", True)))
            self._set_inline_slider(
                self._tp_persp_x_slider, self._tp_persp_x_lbl, int(tp.get("persp_x_strength", 44)), "%"
            )
            self._set_inline_slider(
                self._tp_persp_y_slider, self._tp_persp_y_lbl, int(tp.get("persp_y_strength", 51)), "%"
            )
            self._set_inline_slider(
                self._tp_persp_comp_slider, self._tp_persp_comp_lbl, int(tp.get("persp_compensation", 16)), "%"
            )

            self._tp_depth_cb.setChecked(bool(tp.get("depth_enabled", True)))
            self._set_inline_slider(
                self._tp_depth_str_slider, self._tp_depth_str_lbl, int(tp.get("depth_strength_pct", 25)), "%"
            )
            self._tp_depth_layers_spin.setValue(int(tp.get("depth_layers", 5)))
            self._populate_screen_combo(str(tp.get("target_screen", "__primary__") or "__primary__"))

            # Tab 1 Card 3: DisplayAreaCard + Screen Guard options
            self._display_area_card.set_area(self._config.get_display_area(), emit=False)
            self._display_area_card.set_overlay_running(bool(tp.get("enabled", False)))
            self._display_area_card.set_screen_options(
                safe_margin_pct=int(tp.get("region_safe_pct", 0)),
                avoid_taskbar=bool(tp.get("avoid_taskbar", True)),
                edge_guard=bool(tp.get("edge_guard", True)),
            )

            # Tab 1 Card 4: Desktop Bar options
            bar_locked = bool(bar.get("locked", False))
            self._bar_locked_cb.setChecked(bar_locked)
            self._tray_bar_lock_action.setChecked(bar_locked)
            self._bar_double_tap_cb.setChecked(bool(bar.get("double_tap_unlock", True)))
            self._bar_two_line_cb.setChecked(bool(bar.get("two_line", True)))
            self._bar_karaoke_cb.setChecked(bool(bar.get("karaoke_sweep", True)))
            self._bar_follow_art_font_cb.setChecked(bool(bar.get("follow_art_font", False)))
            _apply_swatch_style(
                self._bar_accent_color_btn, str(bar.get("accent_color", "#E6A9CC") or "#E6A9CC"), self._palette.accent
            )
            _set_combo_by_data(self._bar_backdrop_combo, str(bar.get("backdrop", "glass")))
            _set_combo_by_data(self._bar_motion_combo, str(bar.get("motion", "glide")))
            self._bar_font_spin.setValue(int(bar.get("font_size", 24)))
            self._set_slider_spin(self._bar_width_slider, self._bar_width_spin, int(bar.get("width", 780)))
            self._set_slider_spin(self._bar_height_slider, self._bar_height_spin, int(bar.get("height", 96)))

            # Tab 1 Card 5: Dynamic Island options
            _set_combo_by_data(self._isl_style_combo, str(isl.get("style", "notch")))
            _set_combo_by_data(self._isl_motion_combo, str(isl.get("motion", "fluid")))
            _set_combo_by_data(self._isl_hover_combo, str(isl.get("hover_mode", "auto_hide")))
            self._set_slider_spin(self._isl_width_slider, self._isl_width_spin, int(isl.get("width", 540)))
            isl_h = int(isl.get("height", 0))
            is_auto_h = isl_h <= 0
            self._isl_auto_height_cb.setChecked(is_auto_h)
            self._isl_height_slider.setEnabled(not is_auto_h)
            self._isl_height_spin.setEnabled(not is_auto_h)
            display_h = 54 if is_auto_h else max(32, min(160, isl_h))
            self._set_slider_spin(self._isl_height_slider, self._isl_height_spin, display_h)
            self._isl_cover_cb.setChecked(bool(isl.get("show_cover", True)))
            self._isl_karaoke_cb.setChecked(bool(isl.get("karaoke_sweep", True)))
            self._isl_follow_art_font_cb.setChecked(bool(isl.get("follow_art_font", False)))
            self._isl_top_margin_spin.setValue(int(isl.get("top_margin", 10)))
            self._isl_x_offset_spin.setValue(int(isl.get("x_offset", 0)))
            self._isl_font_spin.setValue(int(isl.get("font_size", 15)))

            # Tab 1 Card 6 + General
            self._pause_hide_cb.setChecked(bool(general.get("pause_hide_enabled", True)))
            p_sec = int(general.get("pause_hide_seconds", 45))
            self._set_slider_spin(self._pause_sec_slider, self._pause_sec_spin, p_sec)
            self._pause_sec_badge.setText("暂停即隐" if p_sec == 0 else f"{p_sec} 秒")
            self._screenshot_hide_cb.setChecked(bool(general.get("screenshot_auto_hide", True)))
            _set_combo_by_data(self._gpu_mode_combo, general.get("gpu_acceleration", "auto"))
            _set_combo_by_data(self._max_render_fps_combo, general.get("max_render_fps", 0))
            self._retro_mode_cb.setChecked(bool(general.get("retro_mode", False)))
            self._close_to_tray_cb.setChecked(bool(general.get("close_to_tray", True)))
            self._start_min_cb.setChecked(bool(general.get("start_minimized", False)))
            self._panel_topmost_cb.setChecked(bool(general.get("panel_topmost", False)))
            self._auto_check_upd_cb.setChecked(bool(general.get("check_update_on_startup", True)))
            self._auto_silent_upd_cb.setChecked(bool(general.get("auto_silent_update", True)))

            # Tab 2: Typography & Motion Workbench
            self._reload_quick_font_combo(str(tp.get("font_family", "") or ""))
            self._refresh_font_presets_combo(font_lib)
            self._set_slider_spin(self._base_font_slider, self._base_font_spin, int(tp.get("base_font_size", 46)))
            self._set_slider_spin(self._spacing_slider, self._spacing_spin, int(tp.get("letter_spacing", 2)))
            self._line_scale_spin.setValue(max(0.60, min(1.80, float(tp.get("line_font_scale", 1.0)))))
            self._char_scale_spin.setValue(max(0.60, min(1.80, float(tp.get("char_font_scale", 1.0)))))
            self._line_size_enable_cb.setChecked(bool(tp.get("line_size_enabled", False)))
            self._char_size_enable_cb.setChecked(bool(tp.get("char_random_enabled", True)))
            self._update_typography_chain_summary(tp)
            self._update_inline_font_sample(tp)

            for en_key, fam_key in (
                ("font_ja_enabled", "font_ja"),
                ("font_ko_enabled", "font_ko"),
                ("font_western_enabled", "font_western"),
            ):
                en_val = bool(tp.get(en_key, False))
                self._script_font_checks[en_key].setChecked(en_val)
                cm = self._script_font_combos[fam_key]
                cm.setEnabled(en_val)
                fam_val = str(tp.get(fam_key, "") or "")
                if fam_val:
                    cm.setCurrentFont(QFont(fam_val))

            _set_combo_by_data(self._entrance_combo, str(tp.get("entrance_style", EntranceStyle.SMART.value)))
            _set_combo_by_data(
                self._western_entrance_combo, str(tp.get("western_entrance_style", "inherit") or "inherit")
            )
            exit_val = str(tp.get("exit_style", ExitStyle.FADE.value))
            _set_combo_by_data(self._exit_combo, exit_val)
            self._rise_speed_spin.setValue(int(tp.get("rise_speed", 1)))

            profiles = tp.get("exit_profiles") if isinstance(tp.get("exit_profiles"), dict) else {}
            prof = profiles.get(exit_val) if isinstance(profiles.get(exit_val), dict) else {}
            fade_ms = max(0, min(300000, int(prof.get("fade_ms", tp.get("fade_ms", 520)))))
            flavor_f = float(prof.get("flavor", tp.get("exit_flavor", 0.5)))
            flavor_pct = round(max(0.0, min(1.0, flavor_f)) * 100)
            self._tp_fade_ms_spin.setValue(fade_ms)
            self._set_slider_spin(self._fade_ms_slider, self._fade_ms_spin, fade_ms)
            self._exit_flavor_slider.setValue(flavor_pct)
            self._update_exit_flavor_labels(exit_val, flavor_pct)

            self._tp_shake_intensity_spin.setValue(int(tp.get("shake_intensity", 4)))
            self._tp_shake_speed_spin.setValue(int(tp.get("shake_speed", 125)))
            self._stagger_spin.setValue(int(tp.get("stagger_ms", 48)))
            self._min_stay_spin.setValue(int(tp.get("min_stay_ms", 1400)))
            self._max_stay_spin.setValue(int(tp.get("max_stay_sec", 15)))

            audio_en = bool(tp.get("audio_emphasis_enabled", False) or tp.get("climax_boost_enabled", False))
            self._tp_climax_cb.setChecked(audio_en)
            audio_scale_val = max(100, min(200, int(tp.get("audio_emphasis_scale_pct", 120))))
            self._set_inline_slider(
                self._audio_scale_slider,
                self._audio_scale_lbl,
                audio_scale_val,
                "%",
            )

            # Tab 0 & Tab 4: Strict Player Connection & Mode Preference (P1-06 normalized)
            selected_player, mode_pref = _normalize_player_and_mode_pair(
                str(general.get("selected_player", "generic_music") or "generic_music"),
                str(general.get("mode_preference", "auto") or "auto"),
                changed_key="",
            )
            self._ensure_home_player_choice(selected_player)
            _set_combo_by_data(self._home_player_combo, selected_player, fallback_index=5)
            self._update_home_player_hint(selected_player)
            _set_combo_by_data(self._mode_pref_combo, mode_pref, fallback_index=0)

            # Tab 3 & Tab 0: Lyrics & Local
            pmode = str(lyrics.get("provider_mode", "mixed"))
            single_pid = str(lyrics.get("single_provider", "netease"))
            _set_combo_by_data(self._provider_mode_combo, pmode)
            self._single_provider_combo.setEnabled(pmode == "single")
            _set_combo_by_data(self._single_provider_combo, single_pid)

            self._home_mixed_source_cb.setChecked(pmode == "mixed")
            self._home_lyric_source_combo.setEnabled(pmode == "single")
            _set_combo_by_data(self._home_lyric_source_combo, single_pid)

            order = list(lyrics.get("provider_order") or ["netease", "qq", "kugou", "lrclib"])
            self._provider_list.clear()
            for idx, pid in enumerate(order, start=1):
                item = QListWidgetItem(f"{idx}. {PROVIDER_LABELS.get(pid, pid)}")
                item.setData(Qt.ItemDataRole.UserRole, pid)
                self._provider_list.addItem(item)

            self._vocal_cb.setChecked(bool(lyrics.get("show_vocalizations", True)))
            self._wbw_cb.setChecked(bool(lyrics.get("prefer_word_by_word", True)))
            _set_combo_by_data(self._intro_mode_combo, str(lyrics.get("intro_display_mode", "full") or "full"))
            self._instrumental_hold_spin.setValue(int(lyrics.get("instrumental_card_hold_sec", 8)))
            self._set_slider_spin(
                self._global_offset_slider, self._global_offset_spin, int(lyrics.get("global_offset_ms", 0))
            )

            self._local_dirs_list.clear()
            for folder in lyrics.get("local_repo_dirs") or []:
                self._local_dirs_list.addItem(str(folder))

            # Tab 4: Super Mode
            self._splayer_enable_cb.setChecked(bool(splayer.get("enabled", True)))
            self._splayer_api_port_spin.setValue(int(splayer.get("api_port", 14558)))
            self._splayer_bridge_port_spin.setValue(int(splayer.get("bridge_port", 14568)))
            self._splayer_writeback_cb.setChecked(bool(splayer.get("auto_writeback_lyrics", False)))
            web = snap.get("web_bridge", {}) or {}
            self._web_bridge_enable_cb.setChecked(bool(web.get("enabled", True)))
            self._web_bridge_port_spin.setValue(int(web.get("port", 14569)))
            self.update_web_bridge_status(getattr(self, "_last_web_status", {}))

            ai_cfg = snap.get("ai_workbench", {}) or {}
            self.set_ai_badge_checked(bool(ai_cfg.get("desktop_badge", True)))

            # Tab 5: Theme, Wallpaper, Blur & Announcement
            _set_combo_by_data(self._theme_preset_combo, str(theme.get("preset_id", "octagram_plum")))
            custom_colors = dict(DEFAULT_CUSTOM_COLORS)
            custom_colors.update(theme.get("custom_colors") or {})
            for key, label in CUSTOM_COLOR_FIELDS:
                col_hex = str(custom_colors.get(key, DEFAULT_CUSTOM_COLORS[key]))
                btn = self._custom_color_buttons[key]
                btn.setText(f"{label}  {col_hex}")
                btn.setStyleSheet(
                    f"QPushButton {{ border-left: 10px solid {col_hex}; text-align: left; padding-left: 10px; }}"
                )

            wp_path = str(theme.get("wallpaper_path", "") or "").strip()
            self._wallpaper_lbl.setText(Path(wp_path).name if wp_path else "默认八芒星封面（可更换自定义底图）")
            self._wallpaper_lbl.setToolTip(wp_path)
            wp_pct = round(max(0.0, min(0.80, float(theme.get("wallpaper_opacity", 0.28)))) * 100)
            self._set_slider_spin(self._wp_opacity_slider, self._wp_opacity_spin, wp_pct)
            wp_blur = max(0, min(100, int(theme.get("wallpaper_blur", 0) or 0)))
            self._set_slider_spin(self._wp_blur_slider, self._wp_blur_spin, wp_blur)

            rand_f = bool(theme.get("random_font_per_song", False))
            rand_c = bool(theme.get("random_palette_per_song", False))
            self._rand_font_cb.setChecked(rand_f)
            self._tab2_rand_font_cb.setChecked(rand_f)
            self._rand_palette_cb.setChecked(rand_c)
            self._tab2_rand_palette_cb.setChecked(rand_c)
            self._suppress_ann_cb.setChecked(bool(ann.get("suppress", False)))

            self._update_diy_summary()
            self._refresh_art_preview()
        finally:
            self._syncing = False

    def _refresh_style_presets_combo(self, tp_cfg: dict[str, Any] | None = None) -> None:
        tp = tp_cfg if tp_cfg is not None else (self._config.get("overlays", "teleprompter", default={}) or {})
        raw_presets = tp.get("style_presets")
        presets = dict(raw_presets) if isinstance(raw_presets, dict) and raw_presets else dict(DEFAULT_STYLE_PRESETS)
        active = str(tp.get("active_style_preset") or "")
        self._tp_style_preset_combo.blockSignals(True)
        self._tp_style_preset_combo.clear()
        for name in presets.keys():
            self._tp_style_preset_combo.addItem(str(name), str(name))
        if active:
            _set_combo_by_data(self._tp_style_preset_combo, active, fallback_index=0)
        self._tp_style_preset_combo.blockSignals(False)

    def _populate_screen_combo(self, target_screen: str) -> None:
        self._tp_screen_combo.blockSignals(True)
        try:
            self._tp_screen_combo.clear()
            self._tp_screen_combo.addItem("跟随主屏幕", "__primary__")
            seen = {"__primary__"}
            screens = QGuiApplication.screens() if QGuiApplication.instance() is not None else []
            for idx, scr in enumerate(screens, start=1):
                name = str(scr.name() or f"Screen-{idx}")
                geo = scr.geometry()
                label = f"{name} ({geo.width()}×{geo.height()})"
                if name not in seen:
                    self._tp_screen_combo.addItem(label, name)
                    seen.add(name)
            if target_screen and target_screen not in seen:
                self._tp_screen_combo.addItem(f"{target_screen}（当前离线）", target_screen)
            _set_combo_by_data(self._tp_screen_combo, target_screen or "__primary__", fallback_index=0)
        finally:
            self._tp_screen_combo.blockSignals(False)

    def _reload_quick_font_combo(self, selected_family: str = "") -> None:
        """Refresh QFontComboBox items so newly registered custom fonts appear immediately."""
        load_registered_custom_fonts(self._config)
        self._quick_font_combo.blockSignals(True)
        try:
            self._quick_font_combo.setFontFilters(self._quick_font_combo.fontFilters())
            if selected_family:
                self._quick_font_combo.setCurrentFont(QFont(selected_family))
        finally:
            self._quick_font_combo.blockSignals(False)

    def _update_inline_font_sample(self, tp_cfg: dict[str, Any] | None = None) -> None:
        tp = tp_cfg if tp_cfg is not None else (self._config.get("overlays", "teleprompter", default={}) or {})
        fam = str(tp.get("font_family") or self._quick_font_combo.currentFont().family() or "")
        bold = bool(tp.get("font_bold", False))
        italic = bool(tp.get("font_italic", False))
        weight = int(tp.get("font_weight", 50))
        f = QFont(fam) if fam else QFont(self.font())
        f.setPointSize(13)
        f.setWeight(_legacy_weight_to_qt6(weight, bold=bold))
        f.setItalic(italic)
        self._font_sample_lbl.setFont(f)

    def _update_typography_chain_summary(self, tp_cfg: dict[str, Any] | None = None) -> None:
        tp = tp_cfg if tp_cfg is not None else (self._config.get("overlays", "teleprompter", default={}) or {})
        base_sz = int(tp.get("base_font_size", 46))
        line_en = bool(tp.get("line_size_enabled", False))
        char_en = bool(tp.get("char_random_enabled", True))
        char_scope = str(tp.get("char_size_scope", "absolute") or "absolute")

        if not line_en:
            layer2 = "② 关闭"
        elif str(tp.get("line_size_mode", "relative")) == "absolute":
            layer2 = f"② 绝对 {int(tp.get('line_size_min_pt', 18))}–{int(tp.get('line_size_max_pt', 40))}pt"
        else:
            layer2 = f"② 相对 ±{int(tp.get('line_size_delta_pct', 25))}%"

        if not char_en:
            layer3 = "③ 关闭"
        elif char_scope == "relative":
            layer3 = f"③ 相对 ±{int(tp.get('char_size_delta_pct', 25))}%"
        else:
            cmin = int(tp.get("char_size_min", 0))
            cmax = int(tp.get("char_size_max", 0))
            if cmin > 0 and cmax >= cmin:
                layer3 = f"③ 每字 {cmin}–{cmax}pt（覆盖上层）"
            else:
                layer3 = "③ 每字 自动起伏"

        self._typo_chain_lbl.setText(f"① 基础 {base_sz}px  ›  {layer2}  ›  {layer3}")

    def _update_diy_summary(self) -> None:
        styles = self._config.get("song_styles", default={}) or {}
        total = len(styles) if isinstance(styles, dict) else 0
        if self._latest_track.is_valid:
            has_cur = isinstance(styles, dict) and bool(styles.get(self._latest_track.identity_key))
            status = "已启用单曲 DIY 覆盖" if has_cur else "当前沿用全局风格"
            self._diy_summary_lbl.setText(
                f"当前曲目：{self._latest_track.title}（{status}） · 曲库共保存 {total} 首单曲 DIY 方案"
            )
        else:
            self._diy_summary_lbl.setText(
                f"为喜欢的歌曲单独定制字体、颜色、描边发光与入场动效 · 曲库已保存 {total} 首单曲 DIY 方案"
            )

    def _refresh_art_preview(self) -> None:
        if not self._art_preview_stage.isVisible():
            return
        tp_cfg = self._config.get("overlays", "teleprompter", default={}) or {}
        self._art_preview_stage.update_preview(tp_cfg, self._palette)

    def _refresh_font_presets_combo(self, font_lib: dict[str, Any] | None = None) -> None:
        lib = font_lib if font_lib is not None else (self._config.get("font_library", default={}) or {})
        presets = lib.get("presets") or {}
        active = str(lib.get("active_preset") or "")
        self._font_preset_combo.blockSignals(True)
        try:
            self._font_preset_combo.clear()
            self._font_preset_combo.addItem("（未选择命名预设）", "")
            for name in presets.keys():
                self._font_preset_combo.addItem(str(name), str(name))
            _set_combo_by_data(self._font_preset_combo, active, fallback_index=0)
        finally:
            self._font_preset_combo.blockSignals(False)

    def refresh_font_library_view(self) -> None:
        self._syncing = True
        try:
            self._refresh_font_presets_combo()
            tp = self._config.get("overlays", "teleprompter", default={}) or {}
            fam = str(tp.get("font_family", "") or "")
            self._reload_quick_font_combo(fam)
            self._set_slider_spin(self._base_font_slider, self._base_font_spin, int(tp.get("base_font_size", 46)))
            self._set_slider_spin(self._spacing_slider, self._spacing_spin, int(tp.get("letter_spacing", 2)))
            self._tp_bold_cb.setChecked(bool(tp.get("font_bold", False)))
            self._tp_italic_cb.setChecked(bool(tp.get("font_italic", False)))
            self._tp_stroke_cb.setChecked(bool(tp.get("stroke_enabled", False)))
            self._bar_font_spin.setValue(int(self._config.get("overlays", "desktop_bar", "font_size", default=24)))
            self._isl_font_spin.setValue(int(self._config.get("overlays", "dynamic_island", "font_size", default=15)))
            self._update_inline_font_sample(tp)
            self._update_typography_chain_summary(tp)
            self._refresh_art_preview()
        finally:
            self._syncing = False

    def set_screen_calibration_info(self, text: str) -> None:
        """Update compact screen calibration status text inside DisplayAreaCard."""
        self._display_area_card.set_calibration_detail(text)

    def set_current_lyric_lines(self, lines: list[tuple[int, str]] | None) -> None:
        """Cache active track's `(original_index, text)` lyric lines for per-line typography overrides."""
        cleaned: list[tuple[int, str]] = []
        for item in lines or []:
            if isinstance(item, (tuple, list)) and len(item) >= 2:
                try:
                    cleaned.append((int(item[0]), str(item[1] or "")))
                except (TypeError, ValueError):
                    continue
        self._current_lyric_lines = cleaned

    # ------------------------------------------------------------------
    # Live Runtime Updates (called by WuxianApplication on Qt main thread)
    # ------------------------------------------------------------------

    def update_now_playing(
        self,
        snapshot: PlaybackSnapshot | None,
        frame: ActiveLyricFrame | None,
        *,
        lyric_provider: str = "",
        is_word_by_word: bool = False,
        cover_bytes: bytes = b"",
    ) -> None:
        if snapshot is None or not snapshot.track.is_valid:
            prev_key = self._latest_track.identity_key
            self._latest_track = TrackInfo()
            self._current_lyric_lines = []
            self._vinyl.set_playing(False)
            self._vinyl.set_cover_bytes(b"")
            self._track_title_lbl.setText("尚未检测到正在播放的音乐")
            self._track_artist_lbl.setText("打开任意音乐播放器（支持 MPRIS2 / GSMTC / SPlayer-Next）即可自动识别并浮现双语歌词")
            self._player_badge.setText("待机中")
            self._lyric_source_badge.setVisible(False)
            self._time_lbl.setText("00:00 / 00:00")
            self._play_pause_btn.set_playing(False)
            self._lyric_primary_preview.setText("♪ 当前歌词将在此处实时预览")
            self._lyric_secondary_preview.setText("支持逐字流光扫色与三形态独立双语显示")
            _set_status_badge(self._mode_status_pill, "普通模式", "")
            if prev_key:
                self._update_diy_summary()
            return

        track = snapshot.track
        track_switched = track.identity_key != self._latest_track.identity_key
        self._latest_track = track
        self._vinyl.set_playing(snapshot.is_playing)
        self._vinyl.set_cover_bytes(cover_bytes)

        self._track_title_lbl.setText(track.title)
        sub_parts = [p for p in (track.artist, track.album) if p]
        self._track_artist_lbl.setText(" · ".join(sub_parts) if sub_parts else "未知艺术家")

        player_label = track.player_name or snapshot.source_backend.upper()
        if snapshot.super_mode:
            self._player_badge.setText(f"♪ {player_label} · 超级模式")
            _set_status_badge(self._mode_status_pill, "✦ 超级模式", "ok")
        else:
            self._player_badge.setText(f"♪ {player_label}")
            _set_status_badge(self._mode_status_pill, "普通模式", "")

        if lyric_provider:
            prov_name = {
                "splayer": "SPlayer 原生",
                "manual": "手动自定义",
                "local": "本地词库",
                "demo": "内置演示",
            }.get(lyric_provider, PROVIDER_LABELS.get(lyric_provider, lyric_provider))
            tag = f"{prov_name} · 逐字" if is_word_by_word else prov_name
            self._lyric_source_badge.setText(tag)
            self._lyric_source_badge.setVisible(True)
        else:
            self._lyric_source_badge.setVisible(False)

        pos_ms = frame.position_ms if frame is not None else snapshot.position_ms
        dur_ms = track.duration_ms
        self._time_lbl.setText(f"{_format_ms(pos_ms)} / {_format_ms(dur_ms)}")
        self._play_pause_btn.set_playing(snapshot.is_playing)

        if frame is not None and frame.primary_text:
            self._lyric_primary_preview.setText(frame.primary_text)
            self._lyric_secondary_preview.setText(
                frame.secondary_text if frame.secondary_text else "（当前行无译文 / 单语模式）"
            )
        elif frame is not None and frame.paused_hidden:
            self._lyric_primary_preview.setText("已暂停并自动隐藏悬浮歌词")
            self._lyric_secondary_preview.setText("恢复播放后将无打扰自动唤醒")
        else:
            self._lyric_primary_preview.setText("♪ 正在等待歌词时间轴…")
            self._lyric_secondary_preview.setText("点击「编辑歌词 / ±10s」可随时手动校准")

        if track_switched:
            self._update_diy_summary()

    def update_web_bridge_status(self, status: dict) -> None:
        self._last_web_status = dict(status)
        port = self._web_bridge_port_spin.value()
        if not self._web_bridge_enable_cb.isChecked():
            label, tone = "已停用", ""
            home = "已关闭"
            detail = "本地桥接已关闭，网页伴侣暂不接收播放信息。"
        elif not status:
            label, tone = "等待连接", "warn"
            home = f"等待网页 · {port}"
            detail = f"正在检查网页桥接端口 {port}。"
        elif not status.get("listening") or status.get("port", port) != port:
            label, tone = "未监听", "warn"
            home = f"未监听 · {port}"
            detail = f"尚未监听 127.0.0.1:{port}。请检查端口是否占用，或更换端口后同步修改浏览器设置。"
        elif not status.get("connected"):
            label, tone = "等待网页连接", "warn"
            home = f"等待网页 · {port}"
            detail = f"正在监听 127.0.0.1:{port}，请在安装伴侣的浏览器中播放音乐。"
        else:
            label, tone = "已连接", "ok"
            site = status.get("player_name") or status.get("site") or "网页"
            song = " — ".join(str(s) for s in (status.get("title"), status.get("artist")) if s)
            state = "播放中" if status.get("is_playing") else "已暂停"
            detail = f"{site} · {state} · {song[:120]} · {status.get('active_tabs', 1)} 个标签页"
            home = f"已连接 · {site}"
            if status.get("blocked_by_lock"):
                label, tone = "已连接 · 播放器已锁定", "warn"
                home = "已连接 · 请切换播放器"
                detail += "。请在首页选择「通用媒体会话」或「网页听歌伴侣」。"
        pill = self._home_web_status_pill
        compact = pill.fontMetrics().elidedText(" ".join(home.split()), Qt.TextElideMode.ElideRight, 194)
        if pill.text() != compact or pill.property("status") != tone:
            _set_status_badge(pill, compact, tone)
        pill.setToolTip(detail)
        if self._web_bridge_status_badge.text() != label:
            _set_status_badge(self._web_bridge_status_badge, label, tone)
        if self._web_bridge_detail_lbl.text() != detail:
            self._web_bridge_detail_lbl.setText(detail)

    def update_splayer_status(self, status: dict[str, Any] | None, *, enabled: bool = True) -> None:
        if not enabled:
            _set_status_badge(self._splayer_status_badge, "已停用", "")
            self._splayer_detail_lbl.setText("SPlayer 超级模式桥接已关闭。普通模式可使用系统媒体识别或网页听歌伴侣。")
            return
        if not status or not status.get("connected"):
            api_p = int(self._config.get("splayer", "api_port", default=14558))
            br_p = int(self._config.get("splayer", "bridge_port", default=14568))
            _set_status_badge(self._splayer_status_badge, "未检测到 SPlayer", "warn")
            self._splayer_detail_lbl.setText(
                f"本地 API 127.0.0.1:{api_p} 暂未响应（桥接端口 {br_p} 就绪）。启动 SPlayer-Next 并开启本地 API 后将自动切换超级模式。"
            )
            return

        state = str(status.get("splayer_state") or "online")
        title = str(status.get("title") or "")
        artist = str(status.get("artist") or "")
        wbw = "逐字流光" if status.get("word_timed") else "标准同步"
        rev = int(status.get("lyric_revision") or 0)
        _set_status_badge(self._splayer_status_badge, "✦ 已连接 · 超级模式", "ok")
        now_txt = f"正在播放：{title} - {artist}" if title else "SPlayer 已在线（待机）"
        self._splayer_detail_lbl.setText(f"{now_txt} · 状态：{state} · 词轴：{wbw} · Revision #{rev}")

    def _sync_gpu_banner(self, *, retro: bool) -> None:
        # Search can narrow the eligible cards, but must never reveal a suppressed warning.
        self._gpu_banner_visible = self._gpu_banner_recommended and not (retro or self._gpu_banner_dismissed)
        if self._gpu_banner_visible and self._tabs.currentIndex() == 0 and self._settings_filter.text():
            self._on_filter_text_changed(self._settings_filter.text())
        else:
            self._gpu_banner.setVisible(self._gpu_banner_visible)

    def _dismiss_gpu_banner(self) -> None:
        self._gpu_banner_dismissed = True
        self._sync_gpu_banner(retro=self._retro_mode_cb.isChecked())

    def _force_gpu(self) -> None:
        _set_combo_by_data(self._gpu_mode_combo, "gpu")

    def _on_retro_toggled(self, enabled: bool) -> None:
        self._sync_gpu_banner(retro=enabled)
        self._gpu_mode_combo.setEnabled(not enabled)
        self._max_render_fps_combo.setEnabled(not enabled)
        self._retro_banner.setVisible(self._retro_recommended and not enabled)
        self._set_cfg_and_emit("general", "retro_mode", enabled)

    def update_gpu_status(self, status: dict[str, Any]) -> None:
        enabled = bool(status.get("enabled"))
        fallback = bool(status.get("fallback_reason"))
        vintage = bool(status.get("is_vintage_gpu"))
        optimized = bool(status.get("auto_optimized"))
        probing = bool(status.get("probing"))
        forced = status.get("mode") == "gpu"
        retro = self._retro_mode_cb.isChecked() or bool(status.get("retro_mode"))
        self._retro_recommended = vintage or optimized or (fallback and status.get("mode") != "cpu")
        renderer = str(status.get("renderer") or "")
        ms = float(status.get("bench_ms_per_frame") or 0)
        measured = f"{ms:.2f} ms/帧" if ms else str(status.get("perf_note") or "暂无实测耗时")
        if optimized:
            hint = "已自动启用 CPU 局部重绘，保留 3D 透视并精简阴影。"
            if not status.get("max_render_fps"):
                hint += "自动帧率已调至 30 FPS。"
        elif vintage:
            hint = "检测到老款显卡或软件渲染器。若播放卡顿，可开启复古极速模式。"
        elif fallback:
            hint = "显卡加速不可用。开启复古极速模式可减轻 CPU 负担。"
        else:
            hint = ""
        self._gpu_banner_text.setText(f"{renderer or '显卡'} · {measured}　{hint}" if hint else "")
        self._gpu_banner_recommended = (optimized or vintage) and not probing
        self._sync_gpu_banner(retro=retro)
        self._retro_hint.setText(hint)
        self._retro_banner.setVisible(self._retro_recommended and not retro and not probing)
        for button in (self._home_force_gpu_btn, self._retro_force_gpu_btn):
            button.setVisible(not forced)
        badge = "GPU · OpenGL" if enabled else ("CPU · 自动回退" if fallback else "CPU · 兼容模式")
        if retro:
            badge = "CPU · 复古极简"
        elif probing:
            badge = "后台测试显卡中…"
        elif forced and enabled:
            badge = "GPU · 强制启用"
        elif optimized:
            badge = "CPU · 自动优化"
        if self._gpu_status_badge.text() != badge:
            _set_status_badge(self._gpu_status_badge, badge, "warn" if fallback else "ok")
        message = str(status.get("message") or status.get("fallback_reason") or "")
        note = str(status.get("perf_note") or "")
        self._gpu_status_detail.setText(" · ".join(filter(None, (renderer, note if note not in message else "", message))))


    def set_community_update_available(self, version: str = "") -> None:
        self._home_comm_update_btn.setText(f"更新至 v{version}" if version else "检查更新")

    def update_community_status(self, status: CommunityPluginStatus) -> None:
        if not status.installed or self._community_version != status.version:
            self.set_community_update_available()
        self._community_installed = bool(status.installed)
        self._community_version = status.version
        self._community_busy = False

        self._home_comm_progress.setVisible(False)
        self._settings_comm_progress.setVisible(False)
        self._top_community_btn.setEnabled(True)
        self._home_comm_primary_btn.setEnabled(True)
        self._settings_comm_primary_btn.setEnabled(True)
        self._home_comm_update_btn.setEnabled(True)
        self._settings_comm_update_btn.setEnabled(True)
        self._settings_comm_uninstall_btn.setEnabled(True)

        if self._community_installed:
            ver_tag = f" v{status.version}" if status.version else ""
            self._top_community_btn.setText("✦ 巴士乐友广场")
            self._home_comm_title.setText(f"✦ 巴士乐友广场{ver_tag} · 已就绪")
            self._home_comm_sub.setText("社区插件已本地沙箱加载，随时进入乐友广场分享正在听的歌。")
            self._home_comm_primary_btn.setText("✦ 打开乐友广场")
            self._home_comm_update_btn.setVisible(True)
            _set_status_badge(self._settings_comm_badge, f"已安装{ver_tag}", "ok")
            self._settings_comm_desc.setText(
                f"插件目录：{status.plugin_dir} · 支持一键升级与完整卸载（升级保留本地登录状态）。"
            )
            self._settings_comm_primary_btn.setText("✦ 打开乐友广场")
            self._settings_comm_update_btn.setVisible(True)
            self._settings_comm_uninstall_btn.setVisible(True)
            self._tray_community_action.setVisible(True)
        else:
            self._top_community_btn.setText("✦ 下载社区插件")
            self._home_comm_title.setText("巴士乐友广场（可选社区插件）")
            self._home_comm_sub.setText(
                status.last_error
                or "纯插件化设计：未下载插件时绝不主动访问社区服务器，按需一键安全安装。"
            )
            self._home_comm_primary_btn.setText("↓ 下载社区插件")
            self._home_comm_update_btn.setVisible(False)
            _set_status_badge(self._settings_comm_badge, "未安装", "")
            self._settings_comm_desc.setText(
                status.last_error
                or "未安装时零后台社区联网。点击下方按钮从官方 HTTPS 通道下载并校验 SHA-256 后自动热加载。"
            )
            self._settings_comm_primary_btn.setText("↓ 下载社区插件")
            self._settings_comm_update_btn.setVisible(False)
            self._settings_comm_uninstall_btn.setVisible(False)
            self._tray_community_action.setVisible(False)

    def set_community_busy(self, message: str, *, received: int = 0, total: int = 0) -> None:
        self._community_busy = True
        self._top_community_btn.setEnabled(False)
        self._home_comm_primary_btn.setEnabled(False)
        self._settings_comm_primary_btn.setEnabled(False)
        self._home_comm_update_btn.setEnabled(False)
        self._settings_comm_update_btn.setEnabled(False)
        self._settings_comm_uninstall_btn.setEnabled(False)

        self._home_comm_sub.setText(message)
        self._settings_comm_desc.setText(message)
        _set_status_badge(self._settings_comm_badge, "处理中", "warn")

        for bar in (self._home_comm_progress, self._settings_comm_progress):
            bar.setVisible(True)
            if total > 0:
                bar.setRange(0, 100)
                bar.setValue(max(0, min(100, round(received * 100 / total))))
            else:
                bar.setRange(0, 0)

    def set_community_message(self, message: str, *, is_error: bool = False) -> None:
        self._home_comm_sub.setText(message)
        self._settings_comm_desc.setText(message)
        if is_error:
            _set_status_badge(self._settings_comm_badge, "操作提示", "err")

    def _dismiss_update_banner(self) -> None:
        self._update_banner_dismissed = True
        self._update_banner_visible = False
        self._update_banner.hide()

    def set_app_update_banner_state(
        self, candidate: UpdateCandidate | None, *, staged: bool = False, progress_text: str = ""
    ) -> None:
        self._update_banner_visible = candidate is not None and not self._update_banner_dismissed
        if candidate is not None:
            text = f"✨ 发现新版本 v{candidate.version}"
            if staged:
                text = f"✓ v{candidate.version} 已就绪，退出软件时将自动静默升级，或点击立即升级"
            elif progress_text:
                text += f" · {progress_text}"
            self._update_banner_text.setText(text)
            self._update_banner_btn.setEnabled(candidate.has_verified_download and not self._update_busy)
            if not self._update_busy and (staged or progress_text):
                self._update_status_lbl.setText(text)
                if staged:
                    self._install_update_btn.setText(f"立即升级至 v{candidate.version}")
        if self._update_banner_visible and self._tabs.currentIndex() == 0 and self._settings_filter.text():
            self._on_filter_text_changed(self._settings_filter.text())
        else:
            self._update_banner.setVisible(self._update_banner_visible)

    def set_app_preview_update_result(self, candidate: UpdateCandidate | None) -> None:
        available = candidate is not None and candidate.has_verified_download
        self._install_preview_btn.setVisible(available)
        self._install_preview_btn.setEnabled(available and not self._update_busy)
        if candidate is None:
            self._preview_update_lbl.setText(
                f"当前暂无高于 v{APP_VERSION} 的测试版本。有新测试版时会在此直接显示，仅在您手动点击后才会下载安装。"
            )
            return
        size_txt = _format_bytes(candidate.size) if candidate.size > 0 else "官方发行包"
        first_line = (candidate.body.strip() or candidate.name or "测试版").splitlines()[0][:100]
        note = "不会自动静默下载，需手动点击升级" if available else "暂无可校验的安装包"
        self._preview_update_lbl.setText(
            f"发现测试版本 v{candidate.version}（{size_txt}）· {first_line}（{note}）"
        )
        self._install_preview_btn.setText(f"↓ 手动下载并升级至测试版 v{candidate.version}")

    def set_app_update_checking(self) -> None:
        self._update_banner_btn.setEnabled(False)
        self._update_busy = True
        self._check_update_btn.setEnabled(False)
        self._install_update_btn.setEnabled(False)
        self._install_preview_btn.setEnabled(False)
        self._update_progress.setVisible(True)
        self._update_progress.setRange(0, 0)
        self._update_status_lbl.setText("正在连接官方更新通道检查新版本…")

    def set_app_update_progress(self, received: int, total: int) -> None:
        self._update_banner_btn.setEnabled(False)
        self._update_busy = True
        self._check_update_btn.setEnabled(False)
        self._install_update_btn.setEnabled(False)
        self._install_preview_btn.setEnabled(False)
        self._update_progress.setVisible(True)
        if total > 0:
            pct = max(0, min(100, round(received * 100 / total)))
            self._update_progress.setRange(0, 100)
            self._update_progress.setValue(pct)
            self._update_status_lbl.setText(
                f"正在下载更新包并实时计算 SHA-256：{pct}%（{_format_bytes(received)} / {_format_bytes(total)}）"
            )
        else:
            self._update_progress.setRange(0, 0)
            self._update_status_lbl.setText(f"正在下载更新包：已接收 {_format_bytes(received)}…")

    def set_app_update_result(
        self,
        candidate: UpdateCandidate | None,
        *,
        error: str = "",
        info_message: str = "",
    ) -> None:
        self._update_busy = False
        self._install_preview_btn.setEnabled(not self._install_preview_btn.isHidden())
        self._update_candidate = candidate
        self._update_banner_btn.setEnabled(candidate is not None and candidate.has_verified_download)
        self._check_update_btn.setEnabled(True)
        self._update_progress.setVisible(False)

        if error:
            self._update_status_lbl.setText(f"⚠ {error}")
            self._install_update_btn.setVisible(candidate is not None and candidate.has_verified_download)
            self._install_update_btn.setEnabled(True)
            return

        if info_message:
            self._update_status_lbl.setText(info_message)
            self._install_update_btn.setVisible(False)
            return

        if candidate is None:
            self._update_status_lbl.setText(f"✓ 当前 v{APP_VERSION} 已是最新官方版本。")
            self._install_update_btn.setVisible(False)
            return

        size_txt = _format_bytes(candidate.size) if candidate.size > 0 else "官方发行包"
        summary = f"发现新版本 v{candidate.version}（{size_txt}）"
        if candidate.body:
            first_line = candidate.body.strip().splitlines()[0][:100]
            summary += f" · {first_line}"
        self._update_status_lbl.setText(summary)
        self._install_update_btn.setVisible(candidate.has_verified_download)
        self._install_update_btn.setEnabled(True)
        self._install_update_btn.setText(f"↓ 下载并校验安装 v{candidate.version}")

    def refresh_system_integration_status(self) -> None:
        if self._system is not None:
            try:
                self._env_info = self._system.environment_info()
            except Exception:
                pass
        self._sys_env_detail.setText(self._format_env_detail_text())
        self._env_pill.setText(self._format_env_pill_text())
        self._sys_env_badge.setText(self._format_env_pill_text())
        self._refresh_linux_runtime_pills()

        if self._linux_screenshot_hint_body is not None:
            self._linux_screenshot_hint_text = self._resolve_linux_screenshot_hint()
            self._linux_screenshot_hint_body.setText(self._linux_screenshot_hint_text)

        shortcut_ok = False
        autostart_ok = False
        if self._system is not None:
            try:
                shortcut_ok = bool(self._system.is_desktop_shortcut_installed())
            except Exception:
                pass
            try:
                autostart_ok = bool(self._system.is_autostart_enabled())
            except Exception:
                pass

        is_linux = self._env_info.os_name == "linux"
        if shortcut_ok:
            self._shortcut_install_btn.setText("✓ 已创建图标（刷新）" if is_linux else "✓ 已创建快捷方式（刷新）")
        else:
            self._shortcut_install_btn.setText("添加应用菜单与桌面图标" if is_linux else "创建桌面快捷方式")
        self._shortcut_remove_btn.setEnabled(shortcut_ok)

        self._autostart_btn.setText("✓ 开机自动启动：已开启" if autostart_ok else "开启开机自动启动")

    def _resolve_linux_screenshot_hint(self) -> str:
        if self._system is not None:
            try:
                hint = str(self._system.screenshot_exclude_hint() or "").strip()
                if hint:
                    return hint
            except Exception:
                pass
        return (
            "Linux 截屏/录屏防入镜规则（按需粘贴）：\n"
            "• Hyprland（~/.config/hypr/hyprland.conf）：\n"
            "  layerrule = noanim, ^(wuxian-teleprompter|wuxian-desktop-bar|wuxian-dynamic-island)$\n"
            "  layerrule = noscreenshare, ^(wuxian-teleprompter|wuxian-desktop-bar|wuxian-dynamic-island)$\n"
            "• KDE Plasma (KWin)：\n"
            "  系统设置 → 窗口管理 → 窗口规则 → 按应用窗口类匹配，并配合本页截屏尽力自动隐藏。"
        )

    def _resolve_linux_runtime_capabilities(self) -> tuple[str, bool, bool]:
        """Return truthful (qpa_platform, layer_shell_lib_loaded, layer_shell_protocol_active)."""
        env = self._env_info
        qpa = str(getattr(env, "qpa_platform", "") or "").strip()
        if not qpa and self._overlay_helper is not None:
            qpa = str(getattr(self._overlay_helper, "qpa_platform", "") or "").strip()
        if not qpa:
            try:
                if QGuiApplication.instance() is not None:
                    qpa = str(QGuiApplication.platformName() or "").strip()
            except Exception:
                qpa = ""
        qpa_low = qpa.lower()

        lib_attr = getattr(env, "layer_shell_lib_loaded", None)
        if lib_attr is None and self._overlay_helper is not None:
            lib_attr = getattr(self._overlay_helper, "layer_shell_lib_loaded", None)
        lib_loaded = bool(env.layer_shell_loaded) if lib_attr is None else bool(lib_attr)

        proto_attr = getattr(env, "layer_shell_protocol_active", None)
        if proto_attr is None and self._overlay_helper is not None:
            proto_attr = getattr(self._overlay_helper, "layer_shell_protocol_active", None)

        if proto_attr is not None:
            proto_active = bool(proto_attr)
        else:
            proto_active = bool(
                env.session_type.lower() == "wayland"
                and qpa_low.startswith("wayland")
                and env.layer_shell_capable
                and lib_loaded
                and not env.gnome_wayland_limited
            )
        if env.gnome_wayland_limited or (qpa_low and not qpa_low.startswith("wayland")):
            proto_active = False

        return qpa or "unknown", lib_loaded, proto_active

    def _resolve_x11_tiling_wm_state(self) -> tuple[bool, bool | None, str]:
        """Return (is_tiling_wm, x11_compositor_active, wm_config_hint) safely."""
        env = self._env_info
        tiling = False
        if self._system is not None and hasattr(self._system, "is_tiling_wm"):
            try:
                tiling = bool(self._system.is_tiling_wm())
            except Exception:
                tiling = False
        elif self._overlay_helper is not None and hasattr(self._overlay_helper, "is_tiling_wm"):
            try:
                tiling = bool(self._overlay_helper.is_tiling_wm())
            except Exception:
                tiling = False
        if not tiling:
            tiling = (env.desktop_env or "").strip().lower() in _X11_TILING_WMS

        compositor_active: bool | None = None
        if self._system is not None and hasattr(self._system, "is_x11_compositor_active"):
            try:
                compositor_active = self._system.is_x11_compositor_active()
            except Exception:
                compositor_active = None
        if compositor_active is None and self._overlay_helper is not None and hasattr(
            self._overlay_helper, "is_x11_compositor_active"
        ):
            try:
                compositor_active = self._overlay_helper.is_x11_compositor_active()
            except Exception:
                compositor_active = None

        hint = ""
        if self._system is not None and hasattr(self._system, "wm_config_hint"):
            try:
                hint = str(self._system.wm_config_hint() or "").strip()
            except Exception:
                hint = ""

        return tiling, compositor_active, hint

    def _on_copy_wm_config_hint(self) -> None:
        if self._sys_wm_hint_copy_btn is not None and self._sys_wm_hint_text:
            self._copy_text_with_feedback(self._sys_wm_hint_text, self._sys_wm_hint_copy_btn)

    def _refresh_linux_runtime_pills(self) -> None:
        if self._sys_qpa_pill is None or self._sys_ls_lib_pill is None or self._sys_ls_proto_pill is None:
            return
        env = self._env_info
        qpa, lib_loaded, proto_active = self._resolve_linux_runtime_capabilities()
        qpa_low = qpa.lower()

        _set_status_badge(
            self._sys_qpa_pill,
            f"QPA：{qpa.upper()}",
            "ok" if qpa_low in ("wayland", "wayland-egl", "xcb") else "warn",
        )
        _set_status_badge(
            self._sys_ls_lib_pill,
            "Layer-Shell 库：已加载" if lib_loaded else "Layer-Shell 库：未加载",
            "ok" if lib_loaded else ("" if env.session_type.lower() == "x11" else "warn"),
        )
        if env.session_type.lower() == "x11" or qpa_low == "xcb":
            _set_status_badge(self._sys_ls_proto_pill, "穿透协议：X11 原生穿透", "ok")
        elif proto_active:
            _set_status_badge(self._sys_ls_proto_pill, "穿透协议：Wayland 原生已激活", "ok")
        elif env.gnome_wayland_limited:
            _set_status_badge(self._sys_ls_proto_pill, "穿透协议：GNOME 兼容降级", "warn")
        elif lib_loaded:
            _set_status_badge(self._sys_ls_proto_pill, "穿透协议：未激活（安全回退）", "warn")
        else:
            _set_status_badge(self._sys_ls_proto_pill, "穿透协议：标准回退层", "warn")

        tiling, compositor_active, wm_hint = self._resolve_x11_tiling_wm_state()
        if self._sys_wm_compositor_pill is not None:
            if tiling:
                de_low = (env.desktop_env or "").strip().lower()
                wm_name = "i3wm" if de_low == "i3" else (env.desktop_env or "X11 平铺 WM")
                if compositor_active is False:
                    _set_status_badge(self._sys_wm_compositor_pill, "未检测到 picom 合成器", "warn")
                elif compositor_active is True:
                    _set_status_badge(self._sys_wm_compositor_pill, f"{wm_name} · 合成器就绪", "ok")
                else:
                    _set_status_badge(self._sys_wm_compositor_pill, f"{wm_name} · 防平铺穿透就绪", "ok")
                self._sys_wm_compositor_pill.setVisible(True)
            else:
                self._sys_wm_compositor_pill.setVisible(False)

        self._sys_wm_hint_text = wm_hint
        if self._sys_wm_hint_box is not None and self._sys_wm_hint_edit is not None:
            has_hint = bool(wm_hint)
            self._sys_wm_hint_box.setVisible(has_hint)
            if has_hint:
                if self._sys_wm_hint_title is not None:
                    de_low = (env.desktop_env or "").strip().lower()
                    wm_title = "i3wm" if de_low == "i3" else (env.desktop_env or "X11 平铺 WM")
                    self._sys_wm_hint_title.setText(f"{wm_title} / picom 透明悬浮推荐配置")
                self._sys_wm_hint_edit.setPlainText(wm_hint)

    def _format_env_detail_text(self) -> str:
        env = self._env_info
        if env.os_name == "linux":
            qpa, lib_loaded, proto_active = self._resolve_linux_runtime_capabilities()
            qpa_label = qpa.upper()
            tiling, compositor_active, _wm_hint = self._resolve_x11_tiling_wm_state()
            if env.session_type.lower() == "x11" or qpa.lower() == "xcb":
                if tiling and compositor_active is False:
                    ls = env.notes or "未检测到 X11 合成器（picom），半透明悬浮层可能显示纯黑底框，运行 picom -b 即可透明"
                elif tiling and env.notes:
                    ls = env.notes
                else:
                    ls = "X11 原生透明与点击穿透就绪"
            elif proto_active:
                ls = "Wayland layer-shell 原生穿透协议已激活"
            elif env.gnome_wayland_limited:
                ls = "GNOME Wayland 温和降级模式（不支持 wlr-layer-shell，推荐灵动岛/桌面歌词或 Xorg）"
            elif lib_loaded:
                ls = f"layer-shell 桥接库已加载，但当前 QPA（{qpa_label}）/合成器未激活原生协议（已安全回退）"
            elif env.layer_shell_capable:
                ls = "桌面支持 layer-shell，但未加载原生桥接库（当前安全回退）"
            else:
                ls = env.notes or "标准窗口叠加模式"
            return (
                f"发行版：{env.distro_name or 'Linux'} · 桌面：{env.desktop_env or '未知'} · "
                f"会话：{(env.session_type or 'auto').upper()} · QPA：{qpa_label} · {ls}"
            )
        return f"系统：{env.distro_name or 'Windows'} · {env.notes or 'Win32 透明点击穿透与防截屏保护就绪'}"

    # ------------------------------------------------------------------
    # Internal UI Helpers & Event Handlers
    # ------------------------------------------------------------------

    def _make_inline_slider(
        self,
        lo: int,
        hi: int,
        suffix: str,
        callback: Callable[[int], None],
    ) -> tuple[QSlider, QLabel]:
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(lo, hi)
        val_lbl = QLabel(f"{lo}{suffix}")
        val_lbl.setProperty("accent", True)
        val_lbl.setMinimumWidth(42)
        val_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        def _on_val(v: int) -> None:
            val_lbl.setText(f"{v}{suffix}")
            if not self._syncing:
                callback(int(v))

        slider.valueChanged.connect(_on_val)
        return slider, val_lbl

    @staticmethod
    def _set_inline_slider(slider: QSlider, lbl: QLabel, value: int, suffix: str) -> None:
        slider.blockSignals(True)
        slider.setValue(value)
        slider.blockSignals(False)
        lbl.setText(f"{value}{suffix}")

    def _make_slider_spin_row(
        self,
        label_text: str,
        lo: int,
        hi: int,
        suffix: str,
        callback: Callable[[int], None],
    ) -> tuple[QHBoxLayout, QSlider, QSpinBox]:
        row = QHBoxLayout()
        row.setSpacing(10)
        lbl = QLabel(label_text)
        lbl.setMinimumWidth(98)
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(lo, hi)
        spin = QSpinBox()
        spin.setRange(lo, hi)
        spin.setSuffix(suffix)
        spin.setMinimumWidth(88)

        def _on_slider(val: int) -> None:
            if spin.value() != val:
                spin.blockSignals(True)
                spin.setValue(val)
                spin.blockSignals(False)
            if not self._syncing:
                callback(int(val))

        def _on_spin(val: int) -> None:
            if slider.value() != val:
                slider.blockSignals(True)
                slider.setValue(val)
                slider.blockSignals(False)
            if not self._syncing:
                callback(int(val))

        slider.valueChanged.connect(_on_slider)
        spin.valueChanged.connect(_on_spin)

        row.addWidget(lbl)
        row.addWidget(slider, 1)
        row.addWidget(spin)
        return row, slider, spin

    @staticmethod
    def _set_slider_spin(slider: QSlider, spin: QSpinBox, value: int) -> None:
        slider.blockSignals(True)
        spin.blockSignals(True)
        slider.setValue(max(slider.minimum(), min(slider.maximum(), int(value))))
        spin.setValue(int(value))
        slider.blockSignals(False)
        spin.blockSignals(False)

    def _emit_settings_changed(self, changed_mode: OverlayModeId | None = None) -> None:
        self._last_changed_mode = changed_mode
        if changed_mode in (None, "teleprompter"):
            self._refresh_art_preview()
        if changed_mode is not None:
            self.mode_settings_changed.emit(changed_mode)
        self.settings_changed.emit()

    def _set_cfg_and_emit(self, *keys_and_value: Any) -> None:
        if self._syncing:
            return
        self._config.set(*keys_and_value, save=True)
        if len(keys_and_value) >= 4 and keys_and_value[:3] == ("overlays", "desktop_bar", "locked"):
            self._syncing = True
            try:
                locked = bool(keys_and_value[3])
                self._bar_locked_cb.setChecked(locked)
                self._tray_bar_lock_action.setChecked(locked)
            finally:
                self._syncing = False
        changed_mode: OverlayModeId | None = None
        if (
            len(keys_and_value) >= 3
            and keys_and_value[0] == "overlays"
            and keys_and_value[1] in ALL_OVERLAY_MODES
        ):
            changed_mode = keys_and_value[1]
        self._emit_settings_changed(changed_mode)

    # ---- Tab 0 handlers ----

    def _on_output_pause_toggled(self, paused: bool) -> None:
        paused = bool(paused)
        self._output_pause_btn.setText("恢复输出" if paused else "暂停输出")
        self.output_pause_toggled.emit(paused)

    def _open_song_diy_dialog(self) -> None:
        dlg = SingleSongDiyDialog(
            self._config,
            self._palette,
            current_track=self._latest_track if self._latest_track.is_valid else None,
            parent=self,
        )

        def _on_diy_changed() -> None:
            self._update_diy_summary()
            self.song_diy_changed.emit()
            self.mode_settings_changed.emit("teleprompter")

        dlg.diy_changed.connect(_on_diy_changed)
        try:
            dlg.exec()
        finally:
            dlg.deleteLater()
        self._update_diy_summary()

    # ---- Mode enable / bilingual ----

    def _on_mode_enabled_changed(self, mode_id: OverlayModeId, enabled: bool) -> None:
        if self._syncing:
            return
        enabled = bool(enabled)
        self._config.set("overlays", mode_id, "enabled", enabled, save=True)
        self._syncing = True
        try:
            q_btn = self._quick_mode_toggles[mode_id]
            q_btn.setChecked(enabled)
            q_btn.setText("已开启" if enabled else "已关闭")
            self._detail_mode_checks[mode_id].setChecked(enabled)
            if mode_id in self._tray_mode_actions:
                self._tray_mode_actions[mode_id].setChecked(enabled)
            if mode_id == "teleprompter":
                self._display_area_card.set_overlay_running(enabled)
        finally:
            self._syncing = False
        self.mode_toggled.emit(mode_id, enabled)
        self._emit_settings_changed(mode_id)

    def _on_mode_bilingual_changed(self, mode_id: OverlayModeId, bilingual_mode: str) -> None:
        if self._syncing or bilingual_mode not in ALL_BILINGUAL_MODES:
            return
        self._config.set("overlays", mode_id, "bilingual_mode", bilingual_mode, save=True)
        self._syncing = True
        try:
            _set_combo_by_data(self._quick_mode_bilingual[mode_id], bilingual_mode)
            _set_combo_by_data(self._detail_mode_bilingual[mode_id], bilingual_mode)
        finally:
            self._syncing = False
        self._emit_settings_changed(mode_id)

    # ---- Tab 1: 3D Teleprompter Appearance & Presets ----

    def _on_art_preview_toggled(self, checked: bool) -> None:
        self._art_preview_stage.setVisible(bool(checked))
        if checked:
            self._refresh_art_preview()

    def _collect_current_style_preset_dict(self) -> dict[str, Any]:
        tp = self._config.get("overlays", "teleprompter", default={}) or {}
        return {
            "text_color": str(tp.get("text_color") or self._palette.lyric_primary),
            "stroke_color": str(tp.get("stroke_color") or "#261A30"),
            "shadow_color": str(tp.get("shadow_color") or "#000000"),
            "stroke_enabled": bool(tp.get("stroke_enabled", False)),
            "shadow_enabled": bool(tp.get("shadow_enabled", True)),
            "glow_enabled": bool(tp.get("glow_enabled", True)),
            "glow_color": str(tp.get("glow_color") or self._palette.lyric_glow),
        }

    def _on_style_preset_selected(self, _idx: int) -> None:
        if self._syncing:
            return
        name = str(self._tp_style_preset_combo.currentData() or "")
        if not name:
            return
        presets = self._config.get("overlays", "teleprompter", "style_presets", default={}) or {}
        data = presets.get(name) if isinstance(presets, dict) else None
        if not isinstance(data, dict):
            return
        for key in (
            "text_color",
            "stroke_color",
            "shadow_color",
            "stroke_enabled",
            "shadow_enabled",
            "glow_enabled",
            "glow_color",
        ):
            if key in data:
                self._config.set("overlays", "teleprompter", key, data[key], save=False)
        self._config.set("overlays", "teleprompter", "active_style_preset", name, save=True)
        self.sync_from_config()
        self._emit_settings_changed("teleprompter")

    def _on_style_preset_new(self) -> None:
        name, ok = QInputDialog.getText(self, "新建外观预设", "请输入新预设名称：")
        clean = name.strip()
        if not ok or not clean:
            return
        presets = dict(self._config.get("overlays", "teleprompter", "style_presets", default={}) or {})
        if clean in presets:
            ret = QMessageBox.question(
                self,
                "预设名称已存在",
                f"预设「{clean}」已存在，是否覆盖？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if ret != QMessageBox.StandardButton.Yes:
                return
        presets[clean] = self._collect_current_style_preset_dict()
        self._config.set("overlays", "teleprompter", "style_presets", presets, save=False)
        self._config.set("overlays", "teleprompter", "active_style_preset", clean, save=True)
        self._refresh_style_presets_combo()

    def _on_style_preset_update(self) -> None:
        name = str(self._tp_style_preset_combo.currentData() or "").strip()
        if not name:
            return
        presets = dict(self._config.get("overlays", "teleprompter", "style_presets", default={}) or {})
        presets[name] = self._collect_current_style_preset_dict()
        self._config.set("overlays", "teleprompter", "style_presets", presets, save=True)

    def _on_style_preset_rename(self) -> None:
        old_name = str(self._tp_style_preset_combo.currentData() or "").strip()
        if not old_name:
            return
        new_name, ok = QInputDialog.getText(self, "重命名外观预设", "新预设名称：", text=old_name)
        clean = new_name.strip()
        if not ok or not clean or clean == old_name:
            return
        presets = dict(self._config.get("overlays", "teleprompter", "style_presets", default={}) or {})
        if old_name not in presets:
            return
        if clean in presets:
            ret = QMessageBox.question(
                self,
                "预设名称已存在",
                f"预设「{clean}」已存在，是否覆盖？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if ret != QMessageBox.StandardButton.Yes:
                return
        presets[clean] = presets.pop(old_name)
        self._config.set("overlays", "teleprompter", "style_presets", presets, save=False)
        self._config.set("overlays", "teleprompter", "active_style_preset", clean, save=True)
        self._refresh_style_presets_combo()

    def _on_style_preset_delete(self) -> None:
        name = str(self._tp_style_preset_combo.currentData() or "").strip()
        presets = dict(self._config.get("overlays", "teleprompter", "style_presets", default={}) or {})
        if not name or name not in presets:
            return
        if len(presets) <= 1:
            QMessageBox.information(self, "保留默认预设", "请至少保留一套外观预设。")
            return
        presets.pop(name, None)
        next_active = next(iter(presets.keys()), "")
        self._config.set("overlays", "teleprompter", "style_presets", presets, save=False)
        self._config.set("overlays", "teleprompter", "active_style_preset", next_active, save=True)
        self._refresh_style_presets_combo()

    def _pick_tp_color(self, cfg_key: str, title: str, fallback: str) -> None:
        cur_hex = _valid_hex(self._config.get("overlays", "teleprompter", cfg_key, default=""), fallback)
        chosen = QColorDialog.getColor(QColor(cur_hex), self, title)
        if not chosen.isValid():
            return
        hex_val = chosen.name().upper()
        self._config.set("overlays", "teleprompter", cfg_key, hex_val, save=True)
        btn_map = {
            "text_color": self._tp_text_color_btn,
            "shadow_color": self._tp_shadow_color_btn,
            "stroke_color": self._tp_stroke_color_btn,
            "glow_color": self._tp_glow_color_btn,
        }
        if cfg_key in btn_map:
            _apply_swatch_style(btn_map[cfg_key], hex_val, fallback)
        self._emit_settings_changed("teleprompter")

    def _on_tp_weight_changed(self, weight: int) -> None:
        self._config.set("overlays", "teleprompter", "font_weight", int(weight), save=True)
        self._update_inline_font_sample()
        self._emit_settings_changed("teleprompter")

    def _on_tp_bold_toggled(self, checked: bool) -> None:
        if self._syncing:
            return
        self._config.set("overlays", "teleprompter", "font_bold", bool(checked), save=True)
        self._update_inline_font_sample()
        self._emit_settings_changed("teleprompter")

    def _on_tp_italic_toggled(self, checked: bool) -> None:
        if self._syncing:
            return
        self._config.set("overlays", "teleprompter", "font_italic", bool(checked), save=True)
        self._update_inline_font_sample()
        self._emit_settings_changed("teleprompter")

    # ---- Tab 1: Spatial Layout & Perspective ----

    def _update_karaoke_context_hint(self, art_style: str | None = None) -> None:
        self._tp_karaoke_cb.setToolTip(self._tp_karaoke_hint_lbl.text())

    def _sync_focus_panel(self, style: str, tp: dict[str, Any]) -> None:
        self._focus_3d_panel.setVisible(style == "classic_bus_3d")
        self._focus_3d_panel.set_state(
            tp.get("focus_3d_enabled", False), tp.get("focus_3d_avoid", True),
            tp.get("focus_3d_area"), self._config.get_display_area(),
        )


    def _on_art_style_changed(self, _index: int) -> None:
        if self._syncing:
            return
        style = str(self._tp_art_style_combo.currentData() or "classic_bus")
        self._update_karaoke_context_hint(style)
        self._sync_focus_panel(style, self._config.get("overlays", "teleprompter", default={}))
        self._set_cfg_and_emit("overlays", "teleprompter", "art_style", style)

    def _on_angle_min_changed(self, val: int) -> None:
        if self._syncing:
            return
        lo = int(val)
        hi = int(self._tp_angle_max_spin.value())
        if lo > hi:
            hi = lo
            self._tp_angle_max_spin.blockSignals(True)
            self._tp_angle_max_spin.setValue(hi)
            self._tp_angle_max_spin.blockSignals(False)
        self._config.set("overlays", "teleprompter", "angle_min", lo, save=False)
        self._config.set("overlays", "teleprompter", "angle_max", hi, save=True)
        self._emit_settings_changed("teleprompter")

    def _on_angle_max_changed(self, val: int) -> None:
        if self._syncing:
            return
        hi = int(val)
        lo = int(self._tp_angle_min_spin.value())
        if hi < lo:
            lo = hi
            self._tp_angle_min_spin.blockSignals(True)
            self._tp_angle_min_spin.setValue(lo)
            self._tp_angle_min_spin.blockSignals(False)
        self._config.set("overlays", "teleprompter", "angle_min", lo, save=False)
        self._config.set("overlays", "teleprompter", "angle_max", hi, save=True)
        self._emit_settings_changed("teleprompter")

    def _on_reset_perspective_defaults(self) -> None:
        self._config.set("overlays", "teleprompter", "persp_x_strength", 44, save=False)
        self._config.set("overlays", "teleprompter", "persp_y_strength", 51, save=False)
        self._config.set("overlays", "teleprompter", "persp_compensation", 16, save=True)
        self._set_inline_slider(self._tp_persp_x_slider, self._tp_persp_x_lbl, 44, "%")
        self._set_inline_slider(self._tp_persp_y_slider, self._tp_persp_y_lbl, 51, "%")
        self._set_inline_slider(self._tp_persp_comp_slider, self._tp_persp_comp_lbl, 16, "%")
        self._emit_settings_changed("teleprompter")

    def _on_target_screen_changed(self, _idx: int) -> None:
        if self._syncing:
            return
        target = str(self._tp_screen_combo.currentData() or "__primary__")
        self._config.set("overlays", "teleprompter", "target_screen", target, save=True)
        self._emit_settings_changed("teleprompter")

    # ---- Tab 1: DisplayArea, Desktop Bar, Dynamic Island ----

    def _on_display_area_changed(self, area: DisplayAreaConfig) -> None:
        if self._syncing:
            return
        self._focus_3d_panel.set_display_area(area)
        self._config.set(
            "overlays",
            "teleprompter",
            "display_area",
            {
                "anchor": area.anchor.value,
                "percent": int(area.percent),
                "left": float(area.left),
                "top": float(area.top),
                "right": float(area.right),
                "bottom": float(area.bottom),
            },
            save=True,
        )
        self._emit_settings_changed("teleprompter")

    def _on_pick_bar_accent_color(self) -> None:
        cur = _valid_hex(
            self._config.get("overlays", "desktop_bar", "accent_color", default="#E6A9CC"),
            self._palette.accent,
        )
        chosen = QColorDialog.getColor(QColor(cur), self, "选择传统桌面歌词高亮色")
        if not chosen.isValid():
            return
        hex_val = chosen.name().upper()
        self._config.set("overlays", "desktop_bar", "accent_color", hex_val, save=True)
        _apply_swatch_style(self._bar_accent_color_btn, hex_val, self._palette.accent)
        self._emit_settings_changed("desktop_bar")

    def _on_reset_bar_position(self) -> None:
        self._config.set("overlays", "desktop_bar", "x", None, save=False)
        self._config.set("overlays", "desktop_bar", "y", None, save=True)
        self._emit_settings_changed("desktop_bar")

    def _on_reset_island_position(self) -> None:
        self._config.set("overlays", "dynamic_island", "x_offset", 0, save=False)
        self._config.set("overlays", "dynamic_island", "top_margin", 10, save=True)
        self._syncing = True
        try:
            self._isl_x_offset_spin.setValue(0)
            self._isl_top_margin_spin.setValue(10)
        finally:
            self._syncing = False
        self._emit_settings_changed("dynamic_island")

    def _on_island_auto_height_toggled(self, checked: bool) -> None:
        if self._syncing:
            return
        self._isl_height_slider.setEnabled(not checked)
        self._isl_height_spin.setEnabled(not checked)
        val = 0 if checked else int(self._isl_height_spin.value())
        self._config.set("overlays", "dynamic_island", "height", val, save=True)
        self._emit_settings_changed("dynamic_island")

    def _on_island_manual_height_slider(self, val: int) -> None:
        if self._isl_height_spin.value() != val:
            self._isl_height_spin.blockSignals(True)
            self._isl_height_spin.setValue(val)
            self._isl_height_spin.blockSignals(False)
        if not self._syncing and not self._isl_auto_height_cb.isChecked():
            self._config.set("overlays", "dynamic_island", "height", int(val), save=True)
            self._emit_settings_changed("dynamic_island")

    def _on_island_manual_height_spin(self, val: int) -> None:
        if self._isl_height_slider.value() != val:
            self._isl_height_slider.blockSignals(True)
            self._isl_height_slider.setValue(val)
            self._isl_height_slider.blockSignals(False)
        if not self._syncing and not self._isl_auto_height_cb.isChecked():
            self._config.set("overlays", "dynamic_island", "height", int(val), save=True)
            self._emit_settings_changed("dynamic_island")

    def _on_pause_seconds_changed(self, sec: int) -> None:
        self._pause_sec_badge.setText("暂停即隐" if sec == 0 else f"{sec} 秒")
        self._config.set("general", "pause_hide_seconds", int(sec), save=True)
        self._emit_settings_changed(None)

    # ---- Tab 2: Typography, Randomization, Motion & Audio Emphasis ----

    def _on_base_font_size_changed(self, val: int) -> None:
        self._config.set("overlays", "teleprompter", "base_font_size", int(val), save=True)
        self._update_typography_chain_summary()
        self._emit_settings_changed("teleprompter")

    def _on_tier_toggle_changed(self, _checked: bool) -> None:
        if self._syncing:
            return
        self._config.set("overlays", "teleprompter", "line_size_enabled", bool(self._line_size_enable_cb.isChecked()), save=False)
        self._config.set("overlays", "teleprompter", "char_random_enabled", bool(self._char_size_enable_cb.isChecked()), save=True)
        self._update_typography_chain_summary()
        self._emit_settings_changed("teleprompter")

    def _open_typography_hierarchy_dialog(self) -> None:
        dlg = TypographyHierarchyDialog(
            self._config,
            self._palette,
            current_track_key=self._latest_track.identity_key if self._latest_track.is_valid else "",
            lyric_lines=list(self._current_lyric_lines),
            parent=self,
        )

        def _on_applied() -> None:
            self.sync_from_config()
            self._emit_settings_changed("teleprompter")

        dlg.settings_applied.connect(_on_applied)
        try:
            dlg.exec()
        finally:
            dlg.deleteLater()
        self.sync_from_config()

    def _on_random_font_toggled(self, checked: bool) -> None:
        if self._syncing:
            return
        val = bool(checked)
        self._config.set("theme", "random_font_per_song", val, save=True)
        self._syncing = True
        try:
            self._rand_font_cb.setChecked(val)
            self._tab2_rand_font_cb.setChecked(val)
        finally:
            self._syncing = False
        self._emit_settings_changed(None)

    def _on_random_palette_toggled(self, checked: bool) -> None:
        if self._syncing:
            return
        val = bool(checked)
        self._config.set("theme", "random_palette_per_song", val, save=True)
        self._syncing = True
        try:
            self._rand_palette_cb.setChecked(val)
            self._tab2_rand_palette_cb.setChecked(val)
        finally:
            self._syncing = False
        self._emit_settings_changed(None)

    def _open_random_scope_dialog(self) -> None:
        dlg = RandomScopeDialog(self._config, self._palette, parent=self)
        dlg.settings_applied.connect(lambda: self._emit_settings_changed(None))
        try:
            dlg.exec()
        finally:
            dlg.deleteLater()

    def _on_script_font_enabled(self, en_key: str, combo: QFontComboBox, checked: bool) -> None:
        combo.setEnabled(checked)
        if self._syncing:
            return
        self._config.set("overlays", "teleprompter", en_key, bool(checked), save=True)
        self._emit_settings_changed("teleprompter")

    def _on_script_font_family_changed(self, fam_key: str, font: QFont) -> None:
        if self._syncing:
            return
        self._config.set("overlays", "teleprompter", fam_key, font.family(), save=True)
        self._emit_settings_changed("teleprompter")

    def _update_exit_flavor_labels(self, exit_style_val: str, pct: int) -> None:
        title, desc = EXIT_FLAVOR_DESCRIPTIONS.get(
            exit_style_val, ("退场风味强度", "微调退场动效的表现幅度")
        )
        self._exit_flavor_title.setText(title)
        self._exit_flavor_desc.setText(desc)
        self._exit_flavor_val_lbl.setText(f"{pct}%")
        self._exit_flavor_slider.setEnabled(exit_style_val != ExitStyle.INSTANT.value)

    def _save_exit_profile(self, style_val: str, fade_ms: int, flavor: float) -> None:
        raw_profiles = self._config.get("overlays", "teleprompter", "exit_profiles", default={}) or {}
        profiles = dict(raw_profiles) if isinstance(raw_profiles, dict) else {}
        profiles[style_val] = {
            "fade_ms": max(0, min(300000, int(fade_ms))),
            "flavor": round(max(0.0, min(1.0, float(flavor))), 2),
        }
        self._config.set("overlays", "teleprompter", "exit_profiles", profiles, save=False)

    def _on_exit_style_changed(self, _index: int) -> None:
        if self._syncing:
            return
        val = str(self._exit_combo.currentData() or ExitStyle.FADE.value)
        self._config.set("overlays", "teleprompter", "exit_style", val, save=False)

        raw_profiles = self._config.get("overlays", "teleprompter", "exit_profiles", default={}) or {}
        prof = raw_profiles.get(val) if isinstance(raw_profiles, dict) else None
        if isinstance(prof, dict):
            fade_ms = max(0, min(300000, int(prof.get("fade_ms", self._fade_ms_spin.value()))))
            flavor_f = max(0.0, min(1.0, float(prof.get("flavor", self._exit_flavor_slider.value() / 100.0))))
            flavor_pct = round(flavor_f * 100)
            self._syncing = True
            try:
                self._set_slider_spin(self._fade_ms_slider, self._fade_ms_spin, fade_ms)
                if hasattr(self, "_tp_fade_ms_spin"):
                    self._tp_fade_ms_spin.blockSignals(True)
                    self._tp_fade_ms_spin.setValue(fade_ms)
                    self._tp_fade_ms_spin.blockSignals(False)
                self._exit_flavor_slider.setValue(flavor_pct)
            finally:
                self._syncing = False
            self._config.set("overlays", "teleprompter", "fade_ms", fade_ms, save=False)
            self._config.set("overlays", "teleprompter", "exit_flavor", round(flavor_f, 2), save=False)
        else:
            flavor_pct = self._exit_flavor_slider.value()

        self._config.save()
        self._update_exit_flavor_labels(val, flavor_pct)
        self._emit_settings_changed("teleprompter")

    def _on_fade_ms_changed(self, ms: int) -> None:
        if self._syncing:
            return
        val = max(0, min(300000, int(ms)))
        self._syncing = True
        try:
            if hasattr(self, "_tp_fade_ms_spin") and self._tp_fade_ms_spin.value() != val:
                self._tp_fade_ms_spin.blockSignals(True)
                self._tp_fade_ms_spin.setValue(val)
                self._tp_fade_ms_spin.blockSignals(False)
            self._set_slider_spin(self._fade_ms_slider, self._fade_ms_spin, val)
        finally:
            self._syncing = False
        style_val = str(self._exit_combo.currentData() or ExitStyle.FADE.value)
        flavor_f = round(self._exit_flavor_slider.value() / 100.0, 2)
        self._config.set("overlays", "teleprompter", "fade_ms", val, save=False)
        self._save_exit_profile(style_val, val, flavor_f)
        self._config.save()
        self._emit_settings_changed("teleprompter")

    def _on_exit_flavor_changed(self, pct: int) -> None:
        style_val = str(self._exit_combo.currentData() or ExitStyle.FADE.value)
        self._update_exit_flavor_labels(style_val, pct)
        if self._syncing:
            return
        flavor_f = round(pct / 100.0, 2)
        fade_ms = int(self._fade_ms_spin.value())
        self._config.set("overlays", "teleprompter", "exit_flavor", flavor_f, save=False)
        self._save_exit_profile(style_val, fade_ms, flavor_f)
        self._config.save()
        self._emit_settings_changed("teleprompter")

    def _on_audio_emphasis_toggled(self, checked: bool) -> None:
        if self._syncing:
            return
        en = bool(checked)
        self._config.set("overlays", "teleprompter", "audio_emphasis_enabled", en, save=False)
        self._config.set("overlays", "teleprompter", "climax_boost_enabled", en, save=True)
        self._emit_settings_changed("teleprompter")

    def _open_audio_emphasis_dialog(self) -> None:
        dlg = AudioEmphasisDialog(self._config, self._palette, parent=self)
        dlg.settings_applied.connect(lambda: self._emit_settings_changed("teleprompter"))
        try:
            dlg.exec()
        finally:
            dlg.deleteLater()

    def _on_quick_font_changed(self, font: QFont) -> None:
        if self._syncing:
            return
        fam = font.family()
        self._config.set("overlays", "teleprompter", "font_family", fam, save=False)
        if bool(self._config.get("overlays", "desktop_bar", "follow_art_font", default=False)):
            self._config.set("overlays", "desktop_bar", "font_family", fam, save=False)
        if bool(self._config.get("overlays", "dynamic_island", "follow_art_font", default=False)):
            self._config.set("overlays", "dynamic_island", "font_family", fam, save=False)
        self._config.save()
        self._update_inline_font_sample()
        self._emit_settings_changed("teleprompter")

    def _on_font_preset_selected(self, _idx: int) -> None:
        if self._syncing:
            return
        name = str(self._font_preset_combo.currentData() or "")
        if not name:
            return
        presets = self._config.get("font_library", "presets", default={}) or {}
        data = presets.get(name)
        if not isinstance(data, dict):
            return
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
        bar_updated = False
        if bool(self._config.get("overlays", "desktop_bar", "follow_art_font", default=False)):
            self._config.set("overlays", "desktop_bar", "font_family", fam, save=False)
            bar_updated = True
            if data.get("desktop_bar_font_size") is not None:
                try:
                    self._config.set("overlays", "desktop_bar", "font_size", int(data["desktop_bar_font_size"]), save=False)
                except (TypeError, ValueError):
                    pass
        island_updated = False
        if bool(self._config.get("overlays", "dynamic_island", "follow_art_font", default=False)):
            self._config.set("overlays", "dynamic_island", "font_family", fam, save=False)
            island_updated = True
            if data.get("dynamic_island_font_size") is not None:
                try:
                    self._config.set("overlays", "dynamic_island", "font_size", int(data["dynamic_island_font_size"]), save=False)
                except (TypeError, ValueError):
                    pass
        self._config.set("font_library", "active_preset", name, save=True)
        self.refresh_font_library_view()
        self._emit_settings_changed(None if (bar_updated or island_updated) else "teleprompter")

    # ---- Tab 0: Strict Player Connection & Lyric Source ----

    def _ensure_home_player_choice(self, selected_player: str) -> None:
        if not selected_player:
            return
        if self._home_player_combo.findData(selected_player) >= 0:
            return
        if selected_player.startswith("custom:"):
            target = selected_player[7:].strip() or selected_player
            self._home_player_combo.blockSignals(True)
            try:
                self._home_player_combo.addItem(f"自定义播放器（{target}）", selected_player)
            finally:
                self._home_player_combo.blockSignals(False)

    def _update_home_player_hint(self, selected_player: str) -> None:
        sel = str(selected_player or "generic_music").strip().lower()
        hint_map: dict[str, tuple[str, str]] = {
            "splayer": ("仅跟 SPlayer-Next", "ok"),
            "web_bridge": ("网页伴侣直连 · 毫秒级同步", "ok"),
            "netease": ("严格锁定 · 屏蔽视频", "ok"),
            "qq": ("严格锁定 · 屏蔽视频", "ok"),
            "kugou": ("严格锁定 · 屏蔽视频", "ok"),
            "spotify": ("严格锁定 · 屏蔽视频", "ok"),
            "generic_music": ("仅音乐 · 支持网页伴侣", "ok"),
            "generic_all": ("含网页音乐 · 仍屏蔽视频", "warn"),
        }
        if sel in hint_map:
            text, status = hint_map[sel]
        elif sel.startswith("custom:"):
            text, status = (f"自定义锁定 · {selected_player[7:].strip() or sel}", "ok")
        else:
            text, status = ("仅音乐 · 屏蔽视频/浏览器", "ok")
        _set_status_badge(self._home_player_hint, text, status)

    def _on_home_player_changed(self, _idx: int) -> None:
        if self._syncing:
            return
        sel = str(self._home_player_combo.currentData() or "generic_music").strip()
        cur_pref = str(self._config.get("general", "mode_preference", default="auto") or "auto")
        new_sel, new_pref = _normalize_player_and_mode_pair(
            sel,
            cur_pref,
            changed_key="selected_player",
        )
        self._config.update_section(
            "general",
            {"selected_player": new_sel, "mode_preference": new_pref},
            save=True,
        )
        self._syncing = True
        try:
            self._ensure_home_player_choice(new_sel)
            _set_combo_by_data(self._home_player_combo, new_sel, fallback_index=5)
            self._update_home_player_hint(new_sel)
            _set_combo_by_data(self._mode_pref_combo, new_pref, fallback_index=0)
        finally:
            self._syncing = False
        self._emit_settings_changed(None)

    def _on_mode_pref_changed(self, _idx: int) -> None:
        if self._syncing:
            return
        pref = str(self._mode_pref_combo.currentData() or "auto").strip()
        cur_sel = str(self._config.get("general", "selected_player", default="generic_music") or "generic_music")
        new_sel, new_pref = _normalize_player_and_mode_pair(
            cur_sel,
            pref,
            changed_key="super_mode_preference",
        )
        self._config.update_section(
            "general",
            {"selected_player": new_sel, "mode_preference": new_pref},
            save=True,
        )
        self._syncing = True
        try:
            self._ensure_home_player_choice(new_sel)
            _set_combo_by_data(self._home_player_combo, new_sel, fallback_index=5)
            self._update_home_player_hint(new_sel)
            _set_combo_by_data(self._mode_pref_combo, new_pref, fallback_index=0)
        finally:
            self._syncing = False
        self._emit_settings_changed(None)

    def _on_home_lyric_source_changed(self, _idx: int) -> None:
        if self._syncing:
            return
        pid = str(self._home_lyric_source_combo.currentData() or "netease")
        self._config.set("lyrics", "single_provider", pid, save=True)
        self._syncing = True
        try:
            _set_combo_by_data(self._single_provider_combo, pid)
        finally:
            self._syncing = False
        self.lyric_config_changed.emit()

    def _on_home_mixed_source_toggled(self, checked: bool) -> None:
        if self._syncing:
            return
        mode = "mixed" if bool(checked) else "single"
        self._config.set("lyrics", "provider_mode", mode, save=True)
        self._syncing = True
        try:
            self._home_lyric_source_combo.setEnabled(mode == "single")
            self._single_provider_combo.setEnabled(mode == "single")
            _set_combo_by_data(self._provider_mode_combo, mode)
        finally:
            self._syncing = False
        self.lyric_config_changed.emit()

    # ---- Tab 3: Lyrics & Local ----

    def _on_provider_mode_changed(self, _idx: int) -> None:
        if self._syncing:
            return
        mode = str(self._provider_mode_combo.currentData() or "mixed")
        self._config.set("lyrics", "provider_mode", mode, save=True)
        self._syncing = True
        try:
            self._single_provider_combo.setEnabled(mode == "single")
            self._home_lyric_source_combo.setEnabled(mode == "single")
            self._home_mixed_source_cb.setChecked(mode == "mixed")
        finally:
            self._syncing = False
        self.lyric_config_changed.emit()

    def _on_single_provider_changed(self, _idx: int) -> None:
        if self._syncing:
            return
        pid = str(self._single_provider_combo.currentData() or "netease")
        self._config.set("lyrics", "single_provider", pid, save=True)
        self._syncing = True
        try:
            _set_combo_by_data(self._home_lyric_source_combo, pid)
        finally:
            self._syncing = False
        self.lyric_config_changed.emit()

    def _move_provider(self, delta: int) -> None:
        row = self._provider_list.currentRow()
        count = self._provider_list.count()
        if row < 0:
            return
        target = row + delta
        if not (0 <= target < count):
            return
        item = self._provider_list.takeItem(row)
        self._provider_list.insertItem(target, item)
        self._provider_list.setCurrentRow(target)

        order: list[str] = []
        for idx in range(count):
            it = self._provider_list.item(idx)
            pid = str(it.data(Qt.ItemDataRole.UserRole) or "")
            if pid:
                order.append(pid)
                it.setText(f"{idx + 1}. {PROVIDER_LABELS.get(pid, pid)}")
        if order:
            self._config.set("lyrics", "provider_order", order, save=True)
            self.lyric_config_changed.emit()

    def _on_lyric_pref_changed(self, _checked: bool) -> None:
        if self._syncing:
            return
        self._config.set("lyrics", "show_vocalizations", bool(self._vocal_cb.isChecked()), save=False)
        self._config.set("lyrics", "prefer_word_by_word", bool(self._wbw_cb.isChecked()), save=True)
        self.lyric_config_changed.emit()

    def _on_global_offset_changed(self, val: int) -> None:
        self._config.set("lyrics", "global_offset_ms", int(val), save=True)
        self._emit_settings_changed(None)

    def _on_add_local_repo_dir(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "选择本地歌词仓库目录", str(Path.home()))
        if not folder:
            return
        dirs = list(self._config.get("lyrics", "local_repo_dirs", default=[]) or [])
        if folder not in dirs:
            dirs.append(folder)
            self._config.set("lyrics", "local_repo_dirs", dirs, save=True)
            self._local_dirs_list.addItem(folder)
            self.lyric_config_changed.emit()

    def _on_remove_local_repo_dir(self) -> None:
        row = self._local_dirs_list.currentRow()
        if row < 0:
            return
        item = self._local_dirs_list.takeItem(row)
        removed = item.text() if item else ""
        dirs = [d for d in (self._config.get("lyrics", "local_repo_dirs", default=[]) or []) if str(d) != removed]
        self._config.set("lyrics", "local_repo_dirs", dirs, save=True)
        self.lyric_config_changed.emit()

    # ---- Tab 4: SPlayer ----

    def _on_web_bridge_cfg_changed(self, *_args: Any) -> None:
        if self._syncing:
            return
        self._config.update_section("web_bridge", {
            "enabled": self._web_bridge_enable_cb.isChecked(),
            "port": self._web_bridge_port_spin.value(),
        })
        self.web_bridge_cfg_changed.emit()
        self.update_web_bridge_status({})

    def _on_splayer_cfg_changed(self, *_args: Any) -> None:
        if self._syncing:
            return
        self._config.set("splayer", "enabled", bool(self._splayer_enable_cb.isChecked()), save=False)
        self._config.set("splayer", "api_port", int(self._splayer_api_port_spin.value()), save=False)
        self._config.set("splayer", "bridge_port", int(self._splayer_bridge_port_spin.value()), save=True)
        self.splayer_config_changed.emit()

    # ---- Tab 5: Community, System, Theme, Wallpaper & Blur ----

    def _on_community_primary_clicked(self) -> None:
        if self._community_busy:
            return
        if self._community_installed:
            self.community_open_requested.emit()
        else:
            self.community_install_requested.emit()

    def _on_confirm_uninstall_community(self) -> None:
        if self._community_busy or not self._community_installed:
            return
        ret = QMessageBox.question(
            self,
            "确认卸载社区插件",
            "确定要卸载「巴士乐友广场」可选插件吗？\n卸载后软件将恢复零社区联网状态，可随时重新下载安装。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ret == QMessageBox.StandardButton.Yes:
            self.community_uninstall_requested.emit()

    def _on_install_shortcut(self) -> None:
        if self._system is None:
            self._show_sys_feedback("当前环境未挂载系统集成模块。")
            return
        ok, msg = self._system.install_desktop_shortcut()
        self._show_sys_feedback(("✓ " if ok else "⚠ ") + msg)
        self.refresh_system_integration_status()

    def _on_remove_shortcut(self) -> None:
        if self._system is None:
            return
        ok, msg = self._system.remove_desktop_shortcut()
        self._show_sys_feedback(("✓ " if ok else "⚠ ") + msg)
        self.refresh_system_integration_status()

    def _on_toggle_autostart(self) -> None:
        if self._system is None:
            self._show_sys_feedback("当前环境未挂载系统集成模块。")
            return
        currently = False
        try:
            currently = bool(self._system.is_autostart_enabled())
        except Exception:
            pass
        ok, msg = self._system.set_autostart(not currently)
        self._show_sys_feedback(("✓ " if ok else "⚠ ") + msg)
        self.refresh_system_integration_status()

    def _on_panel_topmost_toggled(self, checked: bool) -> None:
        if self._syncing:
            return
        val = bool(checked)
        self._config.set("general", "panel_topmost", val, save=True)
        self.panel_topmost_changed.emit(val)

    def _show_sys_feedback(self, msg: str) -> None:
        self._sys_action_feedback.setText(msg)
        self._sys_action_feedback.setVisible(bool(msg))

    def _on_theme_preset_changed(self, _idx: int) -> None:
        if self._syncing:
            return
        pid = str(self._theme_preset_combo.currentData() or "octagram_plum")
        self._config.set("theme", "preset_id", pid, save=True)
        pal = resolve_palette(self._config, pid)
        self.apply_theme(pal)
        self.theme_changed.emit(pal)

    def _on_pick_custom_color(self, key: str, label: str) -> None:
        cur_colors = dict(DEFAULT_CUSTOM_COLORS)
        cur_colors.update(self._config.get("theme", "custom_colors", default={}) or {})
        initial = QColor(str(cur_colors.get(key, DEFAULT_CUSTOM_COLORS[key])))
        chosen = QColorDialog.getColor(initial, self, f"选择{label}")
        if not chosen.isValid():
            return
        hex_val = chosen.name().upper()
        cur_colors[key] = hex_val
        self._config.set("theme", "custom_colors", cur_colors, save=False)
        self._config.set("theme", "preset_id", "custom", save=True)
        self.sync_from_config()
        pal = resolve_palette(self._config, "custom")
        self.apply_theme(pal)
        self.theme_changed.emit(pal)

    def _on_choose_wallpaper(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择主面板底图",
            str(Path.home()),
            "图片文件 (*.png *.jpg *.jpeg *.webp *.bmp);;所有文件 (*)",
        )
        if not path:
            return
        self._config.set("theme", "wallpaper_path", path, save=True)
        self._wallpaper_lbl.setText(Path(path).name)
        self._wallpaper_lbl.setToolTip(path)
        self._reload_wallpaper_from_config()
        self.update()

    def _on_clear_wallpaper(self) -> None:
        self._config.set("theme", "wallpaper_path", "", save=True)
        self._wallpaper_lbl.setText("默认八芒星封面（可更换自定义底图）")
        self._wallpaper_lbl.setToolTip("")
        self._reload_wallpaper_from_config()
        self.update()

    def _on_wallpaper_opacity_changed(self, pct: int) -> None:
        self._config.set("theme", "wallpaper_opacity", round(pct / 100.0, 2), save=True)
        self._reload_wallpaper_from_config()
        self.update()

    def _on_wallpaper_blur_changed(self, pct: int) -> None:
        self._config.set("theme", "wallpaper_blur", max(0, min(100, int(pct))), save=True)
        self._reload_wallpaper_from_config()
        self.update()

    @staticmethod
    def _copy_text_with_feedback(text: str, button: QPushButton) -> None:
        cb = QGuiApplication.clipboard()
        if cb is not None:
            cb.setText(text)
            orig = button.text()
            button.setText("✓ 已复制")
            QTimer.singleShot(1800, lambda: button.setText(orig))
