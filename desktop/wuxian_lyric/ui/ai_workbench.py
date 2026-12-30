"""Native PySide6 AI review & bilingual lyric workbench and desktop capsule.

Provides the AI 乐评与双语歌词工作台 top-level window, the draggable
desktop floating capsule, and a lightweight controller that polls the
SPlayer bridge stores without holding onto stale bridge instances.
"""

from __future__ import annotations

import html
import logging
import os
import re
import sys
import time
import types
from typing import Any, Callable

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QAction,
    QBrush,
    QColor,
    QCloseEvent,
    QContextMenuEvent,
    QDesktopServices,
    QEnterEvent,
    QGuiApplication,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QTextBlockFormat,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ..core.splayer_ai import local_lyric_status as _fallback_local_lyric_status
from ..models import ThemePalette
from .theme import build_app_stylesheet, resolve_palette

_log = logging.getLogger(__name__)

_ORIGINAL_QT_QUESTION = QMessageBox.question
_ORIGINAL_QT_WARNING = QMessageBox.warning

_OFFSCREEN_PLATFORMS = ("offscreen", "minimal")
_DRAG_THRESHOLD_SQ = 25
_REFRESH_INTERVAL_MS = 600
_GEOMETRY_DEBOUNCE_MS = 300
_FONT_SIZE_MIN = 12
_FONT_SIZE_MAX = 22


# ---------------------------------------------------------------------------
# Small pure helpers
# ---------------------------------------------------------------------------


def _is_offscreen() -> bool:
    env_platform = os.environ.get("QT_QPA_PLATFORM", "").strip().lower()
    if env_platform in _OFFSCREEN_PLATFORMS:
        return True
    try:
        return QGuiApplication.platformName().strip().lower() in _OFFSCREEN_PLATFORMS
    except Exception:
        return False


def _screen_area(point: QPoint | None = None) -> QRect:
    try:
        screen = None
        if point is not None:
            screen = QGuiApplication.screenAt(point)
        if screen is None:
            screen = QGuiApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            if area.isValid():
                return area
    except Exception:
        pass
    return QRect(0, 0, 1280, 800)


def _fit_point(x: int, y: int, width: int, height: int, area: QRect) -> QPoint:
    max_x = max(area.x(), area.right() - max(0, width) + 1)
    max_y = max(area.y(), area.bottom() - max(0, height) + 1)
    return QPoint(max(area.x(), min(int(x), max_x)), max(area.y(), min(int(y), max_y)))


def _hex_color(value: Any, fallback: str = "#140D1B") -> QColor:
    color = QColor(str(value or ""))
    if not color.isValid():
        color = QColor(fallback)
    return color


def _rgba(color_hex: Any, alpha: float) -> str:
    color = _hex_color(color_hex)
    a = max(0.0, min(1.0, float(alpha)))
    return f"rgba({color.red()}, {color.green()}, {color.blue()}, {a:.3f})"


def _blend_hex(base: Any, overlay: Any, ratio: float) -> str:
    t = max(0.0, min(1.0, float(ratio)))
    a = _hex_color(base)
    b = _hex_color(overlay)
    r = round(a.red() + (b.red() - a.red()) * t)
    g = round(a.green() + (b.green() - a.green()) * t)
    bl = round(a.blue() + (b.blue() - a.blue()) * t)
    return f"#{max(0, min(255, r)):02X}{max(0, min(255, g)):02X}{max(0, min(255, bl)):02X}"


def _contrast_text(accent_hex: Any) -> str:
    c = _hex_color(accent_hex)
    lum = (0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()) / 255.0
    return "#160E1D" if lum >= 0.48 else "#FFFFFF"


def _ttml_stamp(value: int) -> str:
    minutes, remainder = divmod(int(value), 60000)
    seconds, millis = divmod(max(0, remainder), 1000)
    return "%02d:%02d.%03d" % (minutes, seconds, millis)


def _review_time_label(row: dict[str, Any]) -> str:
    for key in ("updated_at", "created_at"):
        ts = row.get(key)
        if type(ts) is int and ts > 0:
            try:
                return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts / 1000.0))
            except (OverflowError, OSError, ValueError):
                return ""
    return ""


def _qt_dialog_hook_is_patched(current: Any, original: Any) -> bool:
    if current is original:
        return False
    try:
        if type(current) is type(original):
            return False
    except Exception:
        pass
    return True


def _confirm_dialog(parent: QWidget, title: str, text: str) -> bool:
    """Ask a yes/no question while never hanging unattended offscreen tests."""
    question = QMessageBox.question
    if _is_offscreen() and not _qt_dialog_hook_is_patched(question, _ORIGINAL_QT_QUESTION):
        return True
    try:
        answer = question(
            parent,
            title,
            text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes
    except Exception:
        return False


def _warning_dialog(parent: QWidget, title: str, text: str) -> None:
    warning = QMessageBox.warning
    if _is_offscreen() and not _qt_dialog_hook_is_patched(warning, _ORIGINAL_QT_WARNING):
        return
    try:
        warning(parent, title, text)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Desktop floating capsule
# ---------------------------------------------------------------------------


class AiDesktopBadge(QWidget):
    """Frameless, always-on-top capsule that opens the AI workbench on click."""

    def __init__(self, controller: "AiWorkbenchController") -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool,
        )
        self.controller = controller
        self._overlay_helper = getattr(controller, "overlay_helper", None)
        self._desired_screen_pos = QPoint()
        self.drag_start: QPoint | None = None
        self.drag_origin: QPoint | None = None
        self.dragging: bool = False
        self.count: int = 0
        self._hovered = False
        self._palette: ThemePalette = controller.palette
        self._context_menu: QMenu | None = None

        self.setObjectName("AiDesktopBadge")
        self.setWindowTitle("AI 乐评桌面入口")
        self.setAutoFillBackground(False)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 6)
        layout.setSpacing(0)

        self.label = QLabel(self)
        self.label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.label)

        self.apply_palette(self._palette)
        self.set_count(controller.review_count())
        self._place_initial()
        if self._overlay_helper is not None:
            self._overlay_helper.configure_overlay_window(
                self, click_through=False, fullscreen_layer=False, anchor_top=False, namespace="wuxian-ai-badge",
            )
            self._move_badge(self._desired_screen_pos)

    def text(self) -> str:
        return self.label.text()

    # -- Appearance -----------------------------------------------------
    def apply_palette(self, palette: ThemePalette | None) -> None:
        if palette is None:
            palette = resolve_palette(self.controller.config)
        self._palette = palette
        self.setStyleSheet("")
        if self._context_menu is not None and self._context_menu.isVisible():
            self._context_menu.setStyleSheet(self._context_menu_stylesheet())
        self.label.setStyleSheet(
            "QLabel {"
            f" color: {palette.text_primary};"
            " background: transparent; border: none; padding: 6px 14px;"
            " font-family: \"Microsoft YaHei UI\", \"PingFang SC\", \"Noto Sans CJK SC\", sans-serif;"
            " font-size: 13px;"
            " font-weight: 700;"
            " }"
        )
        self._sync_badge_size()
        self.update()

    def _sync_badge_size(self) -> None:
        self.layout().invalidate()
        hint = self.sizeHint()
        self.setFixedSize(hint)
        if self.isVisible() and not self.dragging:
            pos = self._badge_pos()
            self._move_badge(_fit_point(pos.x(), pos.y(), hint.width(), hint.height(), _screen_area(pos)))

    def paintEvent(self, event: QPaintEvent) -> None:
        hint = self.sizeHint()
        width = min(self.width(), hint.width())
        height = min(self.height(), hint.height(), 48)
        pill_rect = QRectF((self.width() - width) / 2, (self.height() - height) / 2, width, height)
        pill_rect.adjust(5.0, 3.5, -5.0, -5.5)
        if pill_rect.isEmpty():
            return
        radius = min(pill_rect.height() / 2.0, 24.0)
        pill = QPainterPath()
        pill.addRoundedRect(pill_rect, radius, radius)

        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            for spread, offset, alpha in ((2.5, 2.0, 18), (1.25, 1.0, 32)):
                shadow = pill_rect.adjusted(-spread, -spread, spread, spread)
                painter.setBrush(QColor(0, 0, 0, alpha))
                shadow.translate(0.0, offset)
                painter.drawRoundedRect(shadow, radius + spread, radius + spread)

            palette = self._palette
            top = QColor(palette.bg_surface)
            bottom = QColor(palette.bg_primary)
            border = QColor(palette.accent)
            if self._hovered:
                top = top.lighter(120)
                bottom = bottom.lighter(120)
                border = border.lighter(112)
            top.setAlpha(228)
            bottom.setAlpha(242)
            border.setAlpha(245 if self._hovered else 205)

            background = QLinearGradient(pill_rect.topLeft(), pill_rect.bottomLeft())
            background.setColorAt(0.0, top)
            background.setColorAt(1.0, bottom)
            painter.fillPath(pill, QBrush(background))

            highlight = QLinearGradient(pill_rect.topLeft(), pill_rect.bottomLeft())
            highlight.setColorAt(0.0, QColor(255, 255, 255, 22))
            highlight.setColorAt(0.48, QColor(255, 255, 255, 0))
            painter.fillPath(pill, QBrush(highlight))

            pen = QPen(border)
            pen.setWidthF(1.25)
            painter.strokePath(pill, pen)
        finally:
            painter.end()

    def enterEvent(self, event: QEnterEvent) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def set_count(self, count: int) -> None:
        try:
            value = max(0, int(count))
        except (TypeError, ValueError):
            value = 0
        self.count = value
        self.label.setText("✦ AI 乐评" + (" · %d" % value if value > 0 else ""))
        self._sync_badge_size()

    # -- Placement ------------------------------------------------------
    def _badge_pos(self) -> QPoint:
        if getattr(self._overlay_helper, "layer_shell_protocol_active", False):
            return QPoint(self._desired_screen_pos)
        return self.pos()

    def _move_badge(self, point: QPoint) -> None:
        self._desired_screen_pos = QPoint(point)
        self.move(point)
        if getattr(self._overlay_helper, "layer_shell_protocol_active", False):
            screen = self.screen()
            origin = screen.geometry().topLeft() if screen else QPoint()
            top = max(0, point.y() - origin.y())
            left = max(0, point.x() - origin.x())
            self._overlay_helper.apply_wayland_margins(self, top, 0, 0, left)

    def _place_initial(self) -> None:
        saved = self.controller.badge_pos()
        area = _screen_area(QPoint(int(saved[0]), int(saved[1]))) if saved else _screen_area()
        if saved:
            x, y = int(saved[0]), int(saved[1])
        else:
            x = area.right() - self.width() - 24
            y = area.bottom() - self.height() - 92
        self._desired_screen_pos = _fit_point(x, y, self.width(), self.height(), area)
        self.move(self._desired_screen_pos)

    # -- Mouse interaction ---------------------------------------------
    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.drag_start = event.globalPosition().toPoint()
            self.drag_origin = self._badge_pos()
            self.dragging = False
            event.accept()
            return
        super().mousePressEvent(event)

    def _drag_to(self, global_point: QPoint) -> None:
        if self.drag_start is None or self.drag_origin is None:
            return
        offset = global_point - self.drag_start
        if offset.x() * offset.x() + offset.y() * offset.y() > _DRAG_THRESHOLD_SQ:
            self.dragging = True
        if self.dragging:
            self._move_badge(self.drag_origin + offset)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self.drag_start is not None:
            self._drag_to(event.globalPosition().toPoint())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self.drag_start is None:
            super().mouseReleaseEvent(event)
            return
        point = event.globalPosition().toPoint()
        self._drag_to(point)
        self.drag_start = None
        self.drag_origin = None
        if self.dragging:
            area = _screen_area(point)
            pos = self._badge_pos()
            placed = _fit_point(pos.x(), pos.y(), self.width(), self.height(), area)
            self._move_badge(placed)
            self.controller.save_badge_pos(placed.x(), placed.y())
        else:
            self.controller.toggle_workbench()
        self.dragging = False
        event.accept()

    # -- Context menu ---------------------------------------------------
    def _context_menu_stylesheet(self) -> str:
        palette = self._palette
        return f"""
QMenu {{
    background-color: {palette.bg_surface};
    color: {palette.text_primary};
    border: 1px solid {palette.border};
    border-radius: 0px;
    padding: 4px;
}}
QMenu::item {{
    background-color: {palette.bg_elevated};
    color: {palette.text_primary};
    border-radius: 6px;
    padding: 7px 16px;
    margin: 2px;
}}
QMenu::item:selected {{
    background-color: {palette.accent};
    color: {palette.bg_primary};
}}
QMenu::item:disabled {{
    color: {palette.text_secondary};
}}
"""

    def _create_context_menu(self) -> QMenu:
        menu = QMenu(self)
        menu.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        menu.setStyleSheet(self._context_menu_stylesheet())
        menu.setAutoFillBackground(True)
        open_action = menu.addAction("打开 AI 乐评工作台")
        open_action.triggered.connect(lambda _checked=False: self.controller.open_workbench())
        hide_action = menu.addAction("隐藏桌面悬浮入口")
        hide_action.triggered.connect(lambda _checked=False: self.controller.set_badge_visible(False))
        return menu

    def _build_context_menu(self) -> QMenu:
        return self._create_context_menu()

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        menu = self._create_context_menu()
        self._context_menu = menu
        menu.popup(self.mapToGlobal(event.pos()))
        event.accept()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        schedule = getattr(self.controller, "_schedule_topmost", None)
        if callable(schedule):
            try:
                schedule()
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Top-level two-tab workbench window
# ---------------------------------------------------------------------------


class AiWorkbenchWindow(QWidget):
    """Two-tab AI review reader and bilingual TTML library workspace."""

    def __init__(self, controller: "AiWorkbenchController") -> None:
        cfg_always_top = controller.always_on_top()
        flags = (
            Qt.WindowType.Window
            | Qt.WindowType.WindowMinMaxButtonsHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        if cfg_always_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        super().__init__(None, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.setObjectName("AiWorkbenchWindow")
        self.setWindowTitle("无限歌词 · AI 乐评与双语工作台")

        self.controller = controller
        self._palette: ThemePalette = controller.palette
        self._always_on_top: bool = bool(cfg_always_top)
        self._font_size: int = controller.font_size()
        self.rows: dict[str, dict[str, Any]] = {}
        self.lyric_rows: dict[str, dict[str, Any]] = {}
        self.selected: dict[str, Any] | None = None
        self.selected_lyric: dict[str, Any] | None = None
        self._command_shown: str | None = None
        self._command_error: tuple[str, str] | None = None
        self._lyric_operation: Any = None
        self._lyric_status: dict[str, Any] | None = None
        self.status_dir: str = ""
        self._last_warning: tuple[str, str] | None = None

        self._build_ui()

        self._geometry_timer = QTimer(self)
        self._geometry_timer.setSingleShot(True)
        self._geometry_timer.setInterval(_GEOMETRY_DEBOUNCE_MS)
        self._geometry_timer.timeout.connect(self.save_geometry)

        self.apply_palette(self._palette)
        self._init_window_geometry()
        self._apply_font()
        self.sync_from_config()
        self.refresh_reviews()
        self.refresh_lyrics(force=True)
        self.refresh_command()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)
        root.addWidget(self._build_navigation())

        self.tabs = QStackedWidget(self)
        self.review_page = self._build_review_page()
        self.lyric_page = self._build_lyric_page()
        self.tabs.addWidget(self.review_page)
        self.tabs.addWidget(self.lyric_page)
        self.ai_lyrics_tab = self.lyric_page
        self.ai_lyrics_page = self.lyric_page
        root.addWidget(self.tabs, 1)

        self.tabs.currentChanged.connect(self._on_tab_changed)

    def _build_navigation(self) -> QFrame:
        nav = QFrame(self)
        nav.setObjectName("AiWorkbenchNav")
        nav_lay = QHBoxLayout(nav)
        nav_lay.setContentsMargins(9, 6, 9, 6)
        nav_lay.setSpacing(6)

        self.page_buttons = QButtonGroup(self)
        self.page_buttons.setExclusive(True)
        labels = ("AI 乐评", "AI 双语歌词")
        for index, label in enumerate(labels):
            button = QPushButton(label, nav)
            button.setProperty("segment", True)
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, i=index: self.set_tab(i))
            self.page_buttons.addButton(button, index)
            nav_lay.addWidget(button)
        self.review_tab_btn = self.page_buttons.button(0)
        self.lyric_tab_btn = self.page_buttons.button(1)
        self.review_tab_btn.setChecked(True)

        nav_lay.addStretch(1)

        self.status_capsule = QLabel("○ SPlayer 插件离线 · 暂无正在播放曲目", nav)
        self.status_capsule.setObjectName("AiStatusCapsule")
        self.status_capsule.setProperty("badge", True)
        self.status_capsule.setTextFormat(Qt.TextFormat.PlainText)
        nav_lay.addWidget(self.status_capsule)
        self.plugin_status_label = self.status_capsule
        return nav

    def _build_review_page(self) -> QWidget:
        page = QWidget(self.tabs)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 6, 4, 4)
        layout.setSpacing(8)

        control_card = QFrame(page)
        control_card.setObjectName("AiCard")
        controls = QVBoxLayout(control_card)
        controls.setContentsMargins(10, 8, 10, 8)
        controls.setSpacing(6)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.generate_review_btn = QPushButton("✦ 立即生成当前歌曲乐评", control_card)
        self.generate_review_btn.setProperty("primary", True)
        self.generate_review_btn.setMinimumHeight(34)
        self.generate_review_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.generate_review_btn.clicked.connect(
            lambda _checked=False: self._request_command("generate_review")
        )
        bar.addWidget(self.generate_review_btn)

        self.review_command_status = QLabel("", control_card)
        self.review_command_status.setProperty("muted", True)
        self.review_command_status.setTextFormat(Qt.TextFormat.PlainText)
        self.review_command_status.setWordWrap(True)
        bar.addWidget(self.review_command_status, 1)
        controls.addLayout(bar)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(12)
        self.always_on_top_cb = QCheckBox("总是置顶", control_card)
        self.auto_popup_cb = QCheckBox("新评价自动弹出", control_card)
        self.desktop_badge_cb = QCheckBox("桌面悬浮入口", control_card)
        for cb in (self.always_on_top_cb, self.auto_popup_cb, self.desktop_badge_cb):
            toolbar.addWidget(cb)
        toolbar.addStretch(1)
        self.font_dec_btn = QPushButton("A-", control_card)
        self.font_inc_btn = QPushButton("A+", control_card)
        self.font_dec_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.font_inc_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.font_dec_btn.clicked.connect(lambda _checked=False: self._change_font(-1))
        self.font_inc_btn.clicked.connect(lambda _checked=False: self._change_font(1))
        toolbar.addWidget(self.font_dec_btn)
        toolbar.addWidget(self.font_inc_btn)
        controls.addLayout(toolbar)
        layout.addWidget(control_card)

        self.always_on_top_cb.toggled.connect(self._on_always_on_top_toggled)
        self.auto_popup_cb.toggled.connect(self._on_auto_popup_toggled)
        self.desktop_badge_cb.toggled.connect(self._on_desktop_badge_toggled)

        # Common aliases matching the v2.1.1 workbench widget names.
        self.on_top = self.always_on_top_cb
        self.auto_popup = self.auto_popup_cb
        self.desktop_badge = self.desktop_badge_cb
        self.review_generate_btn = self.generate_review_btn
        self.review_command_button = self.generate_review_btn
        self.review_status_label = self.review_command_status
        self.review_command_controls = (self.generate_review_btn, self.review_command_status)

        splitter = QSplitter(Qt.Orientation.Horizontal, page)
        left = QFrame(splitter)
        left.setObjectName("AiCard")
        right = QFrame(splitter)
        right.setObjectName("AiCard")
        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setChildrenCollapsible(False)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([290, 590])
        layout.addWidget(splitter, 1)

        history_layout = QVBoxLayout(left)
        history_layout.setContentsMargins(12, 12, 12, 12)
        history_layout.setSpacing(8)
        self.search = QLineEdit(left)
        self.search.setPlaceholderText("搜索歌名 / 歌手 / 乐评内容...")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _query: self.refresh_reviews())
        self.count_label = QLabel("", left)
        self.count_label.setObjectName("AiReviewCount")
        self.count_label.setTextFormat(Qt.TextFormat.PlainText)
        self.history = QListWidget(left)
        self.history.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.history.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.history.currentItemChanged.connect(self._select_review)
        self.delete_button = QPushButton("删除此条", left)
        self.clear_button = QPushButton("清空历史", left)
        self.delete_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.delete_button.clicked.connect(self._delete_review)
        self.clear_button.clicked.connect(self._clear_reviews)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        actions.addWidget(self.delete_button)
        actions.addWidget(self.clear_button)
        history_layout.addWidget(self.search)
        history_layout.addWidget(self.count_label)
        history_layout.addWidget(self.history, 1)
        history_layout.addLayout(actions)
        self.review_history = self.history
        self.review_splitter = splitter
        self.splitter = splitter

        reading_layout = QVBoxLayout(right)
        reading_layout.setContentsMargins(14, 12, 14, 12)
        reading_layout.setSpacing(8)
        self.title = QLabel("暂无乐评", right)
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.title.setWordWrap(True)
        self.title.setObjectName("AiReviewTitle")
        self.meta = QLabel("", right)
        self.meta.setTextFormat(Qt.TextFormat.PlainText)
        self.meta.setWordWrap(True)
        self.meta.setObjectName("AiReviewMeta")
        self.body = QTextBrowser(right)
        self.body.setReadOnly(True)
        self.body.setOpenLinks(False)
        self.body.setOpenExternalLinks(False)
        self.body.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        self.copy_button = QPushButton("复制乐评", right)
        self.hide_button = QPushButton("关闭隐藏", right)
        self.copy_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hide_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy_button.clicked.connect(self._copy_review)
        self.hide_button.clicked.connect(self.close)
        footer = QHBoxLayout()
        footer.addStretch(1)
        footer.addWidget(self.copy_button)
        footer.addWidget(self.hide_button)
        reading_layout.addWidget(self.title)
        reading_layout.addWidget(self.meta)
        reading_layout.addWidget(self.body, 1)
        reading_layout.addLayout(footer)

        self.review_title = self.title
        self.review_meta = self.meta
        self.review_body = self.body
        self.review_count_label = self.count_label
        self.delete_button.setEnabled(False)
        self.copy_button.setEnabled(False)
        return page

    def _build_lyric_page(self) -> QWidget:
        page = QWidget(self.tabs)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 6, 4, 4)
        layout.setSpacing(8)

        control_card = QFrame(page)
        control_card.setObjectName("AiCard")
        controls = QVBoxLayout(control_card)
        controls.setContentsMargins(10, 8, 10, 8)
        controls.setSpacing(6)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.translate_lyric_btn = QPushButton("✦ 立即翻译当前歌曲并回传", control_card)
        self.translate_lyric_btn.setProperty("primary", True)
        self.translate_lyric_btn.setMinimumHeight(34)
        self.translate_lyric_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.translate_lyric_btn.clicked.connect(
            lambda _checked=False: self._request_command("translate_lyric")
        )
        bar.addWidget(self.translate_lyric_btn)

        self.translate_status_label = QLabel("", control_card)
        self.translate_status_label.setProperty("muted", True)
        self.translate_status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.translate_status_label.setWordWrap(True)
        bar.addWidget(self.translate_status_label, 1)
        controls.addLayout(bar)

        options = QHBoxLayout()
        options.setSpacing(8)
        self.library_status_label = QLabel("正在检查 SPlayer-Next 本地歌词库…", control_card)
        self.library_status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.library_status_label.setProperty("muted", True)
        self.library_status_label.setWordWrap(True)
        options.addWidget(self.library_status_label, 1)
        self.copy_dir_btn = QPushButton("复制歌词库路径", control_card)
        self.open_dir_btn = QPushButton("打开歌词目录", control_card)
        self.copy_dir_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_dir_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.auto_save_lyric_cb = QCheckBox("收到 AI 翻译自动回传写入", control_card)
        self.copy_dir_btn.clicked.connect(self.copy_lyric_directory)
        self.open_dir_btn.clicked.connect(self.open_lyric_directory)
        self.auto_save_lyric_cb.toggled.connect(self._on_auto_save_lyric_toggled)
        options.addWidget(self.copy_dir_btn)
        options.addWidget(self.open_dir_btn)
        options.addWidget(self.auto_save_lyric_cb)
        controls.addLayout(options)
        layout.addWidget(control_card)

        self.translate_btn = self.translate_lyric_btn
        self.lyric_translate_btn = self.translate_lyric_btn
        self.lyric_command_status_label = self.translate_status_label
        self.lyric_command_status = self.translate_status_label
        self.lyric_command_controls = (self.translate_lyric_btn, self.translate_status_label)
        self.local_lyric_status_label = self.library_status_label
        self.lyric_status_label = self.library_status_label

        splitter = QSplitter(Qt.Orientation.Horizontal, page)
        left = QFrame(splitter)
        left.setObjectName("AiCard")
        right = QFrame(splitter)
        right.setObjectName("AiCard")
        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setChildrenCollapsible(False)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([290, 590])
        layout.addWidget(splitter, 1)

        history_layout = QVBoxLayout(left)
        history_layout.setContentsMargins(12, 12, 12, 12)
        history_layout.setSpacing(8)
        self.lyric_search = QLineEdit(left)
        self.lyric_search.setPlaceholderText("搜索歌名 / 歌手...")
        self.lyric_search.setClearButtonEnabled(True)
        self.lyric_search.textChanged.connect(lambda _query: self.refresh_lyrics())
        self.lyric_history = QListWidget(left)
        self.lyric_history.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.lyric_history.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.lyric_history.currentItemChanged.connect(self._select_lyric)
        history_layout.addWidget(self.lyric_search)
        history_layout.addWidget(self.lyric_history, 1)
        self.lyrics_list = self.lyric_history
        self.lyric_list = self.lyric_history
        self.lyric_splitter = splitter

        reading_layout = QVBoxLayout(right)
        reading_layout.setContentsMargins(14, 12, 14, 12)
        reading_layout.setSpacing(8)
        self.lyric_heading = QLabel("暂无双语歌词", right)
        self.lyric_heading.setObjectName("AiReviewTitle")
        self.lyric_heading.setTextFormat(Qt.TextFormat.PlainText)
        self.lyric_heading.setWordWrap(True)
        self.preview = QTextBrowser(right)
        self.preview.setOpenLinks(False)
        self.preview.setOpenExternalLinks(False)
        self.preview.setReadOnly(True)
        self.preview.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        self.copy_lyric_btn = QPushButton("复制全文", right)
        self.rewrite_lyric_btn = QPushButton("重新写入播放器", right)
        self.delete_lyric_btn = QPushButton("删除记录与文件", right)
        self.lyric_actions = [
            self.copy_lyric_btn,
            self.rewrite_lyric_btn,
            self.delete_lyric_btn,
        ]
        for action in self.lyric_actions:
            action.setCursor(Qt.CursorShape.PointingHandCursor)
            action.setEnabled(False)
        self.copy_lyric_btn.clicked.connect(self.copy_lyric_preview)
        self.rewrite_lyric_btn.clicked.connect(self.rewrite_selected_lyric)
        self.delete_lyric_btn.clicked.connect(self.delete_selected_lyric)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addStretch(1)
        for action in self.lyric_actions:
            buttons.addWidget(action)
        reading_layout.addWidget(self.lyric_heading)
        reading_layout.addWidget(self.preview, 1)
        reading_layout.addLayout(buttons)

        self.lyric_title = self.lyric_heading
        self.lyric_preview = self.preview
        self.lyric_delete_btn = self.delete_lyric_btn
        self.lyric_rewrite_btn = self.rewrite_lyric_btn
        return page

    # ------------------------------------------------------------------
    # Theme, geometry and font
    # ------------------------------------------------------------------

    def apply_palette(self, palette: ThemePalette | None) -> None:
        if palette is None:
            palette = resolve_palette(self.controller.config)
        self._palette = palette
        subtle = _rgba(palette.text_primary, 0.16)
        input_bg = _rgba(_blend_hex(palette.bg_primary, "#000000", 0.22), 0.90)
        accent_text = _contrast_text(palette.accent)
        extra = f"""
QWidget#AiWorkbenchWindow {{
    background-color: {palette.bg_primary};
}}
QFrame#AiWorkbenchNav {{
    background-color: {_rgba(palette.bg_surface, 0.90)};
    border: 1px solid {subtle};
    border-radius: 13px;
}}
QFrame#AiCard {{
    background-color: {_rgba(palette.bg_surface, 0.95)};
    border: 1px solid {subtle};
    border-radius: 14px;
}}
QPushButton[segment="true"] {{
    background-color: transparent;
    color: {palette.text_secondary};
    border: 1px solid transparent;
    border-radius: 14px;
    padding: 7px 18px;
    font-weight: 600;
}}
QPushButton[segment="true"]:hover {{
    color: {palette.text_primary};
    background-color: {_rgba(palette.text_primary, 0.07)};
}}
QPushButton[segment="true"]:checked {{
    background-color: {_rgba(palette.accent_soft, 0.97)};
    color: {palette.accent};
    border: 1px solid {_rgba(palette.accent, 0.72)};
    font-weight: 700;
}}
QPushButton[primary="true"] {{
    background-color: {palette.accent};
    color: {accent_text};
    border: 1px solid {palette.accent};
    font-weight: 700;
}}
QPushButton[primary="true"]:hover {{
    background-color: {_blend_hex(palette.accent, "#FFFFFF", 0.14)};
    border-color: {_blend_hex(palette.accent, "#FFFFFF", 0.14)};
}}
QPushButton[primary="true"]:disabled {{
    background-color: {_rgba(palette.accent, 0.35)};
    color: {_rgba(accent_text, 0.65)};
    border-color: transparent;
}}
QLabel#AiStatusCapsule {{
    background-color: {_rgba(palette.bg_elevated, 0.90)};
    color: {palette.text_secondary};
    border: 1px solid {_rgba(palette.accent, 0.36)};
    border-radius: 11px;
    padding: 4px 11px;
    font-size: 12px;
    font-weight: 600;
}}
QLabel#AiReviewTitle {{
    font-size: 24px;
    font-weight: 700;
    color: {palette.text_primary};
}}
QLabel#AiReviewMeta {{
    color: {palette.text_secondary};
    background-color: {_rgba(palette.accent_soft, 0.55)};
    border-radius: 9px;
    padding: 4px 9px;
    font-size: 12px;
}}
QLabel#AiReviewCount {{
    color: {palette.text_secondary};
    font-size: 12px;
}}
QTextBrowser {{
    background-color: {input_bg};
    color: {palette.text_primary};
    border: 1px solid {subtle};
    border-radius: 11px;
    padding: 10px;
}}
"""
        self.setStyleSheet(build_app_stylesheet(palette) + extra)
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(self._palette.bg_primary))
        painter.end()

    def _init_window_geometry(self) -> None:
        saved = self.controller.geometry()
        area = _screen_area(QPoint(int(saved[0]), int(saved[1]))) if saved else _screen_area()
        min_w = max(1, min(780, area.width()))
        min_h = max(1, min(520, area.height()))
        self.setMinimumSize(min_w, min_h)
        if saved:
            width = max(min_w, min(int(saved[2]), max(1, area.width())))
            height = max(min_h, min(int(saved[3]), max(1, area.height())))
        else:
            width = min(1040, max(1, area.width()))
            height = min(700, max(1, area.height()))
        self.resize(width, height)
        if saved:
            x, y = int(saved[0]), int(saved[1])
        else:
            x = area.center().x() - self.width() // 2
            y = area.center().y() - self.height() // 2
        self.move(_fit_point(x, y, self.width(), self.height(), area))

    def save_geometry(self) -> None:
        try:
            self._geometry_timer.stop()
        except Exception:
            pass
        try:
            if self.isMaximized() or self.isMinimized():
                return
            self.controller.save_geometry([self.x(), self.y(), self.width(), self.height()])
        except Exception:
            pass

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        if self.isVisible():
            self._geometry_timer.start()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.isVisible():
            self._geometry_timer.start()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not getattr(self, "_syncing_on_show", False):
            self._syncing_on_show = True
            try:
                self.sync_from_config()
            finally:
                self._syncing_on_show = False

    def closeEvent(self, event: QCloseEvent) -> None:
        self.save_geometry()
        event.accept()

    def apply_font_size(self, size: int) -> None:
        try:
            value = max(_FONT_SIZE_MIN, min(_FONT_SIZE_MAX, int(size)))
        except (TypeError, ValueError):
            value = 15
        self._font_size = value
        for browser in (getattr(self, "body", None), getattr(self, "preview", None)):
            if browser is None:
                continue
            try:
                font = browser.document().defaultFont()
                font.setPointSize(value)
                browser.document().setDefaultFont(font)
            except Exception:
                pass

    def _apply_font(self) -> None:
        self.apply_font_size(self.controller.font_size())

    def _change_font(self, delta: int) -> None:
        new_size = max(_FONT_SIZE_MIN, min(_FONT_SIZE_MAX, self.controller.font_size() + int(delta)))
        self.controller.set_font_size(new_size)
        self.apply_font_size(new_size)

    def apply_always_on_top(self, checked: bool) -> None:
        checked = bool(checked)
        cb = getattr(self, "always_on_top_cb", None)
        if cb is not None:
            blocked = cb.blockSignals(True)
            cb.setChecked(checked)
            cb.blockSignals(blocked)
        if bool(self._always_on_top) == checked and bool(
            self.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
        ) == checked:
            self._always_on_top = checked
            return
        was_visible = self.isVisible()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, checked)
        self._always_on_top = checked
        if was_visible:
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            self.show()
        schedule = getattr(self.controller, "_schedule_topmost", None)
        if callable(schedule):
            try:
                schedule()
            except Exception:
                pass

    def sync_from_config(self) -> None:
        values = (
            (self.always_on_top_cb, self.controller.always_on_top()),
            (self.auto_popup_cb, self.controller.auto_popup_enabled()),
            (self.desktop_badge_cb, self.controller.desktop_badge_enabled()),
            (self.auto_save_lyric_cb, self.controller.auto_save_lyric_enabled()),
        )
        for cb, checked in values:
            blocked = cb.blockSignals(True)
            cb.setChecked(bool(checked))
            cb.blockSignals(blocked)
        self.apply_always_on_top(self.controller.always_on_top())
        self.apply_font_size(self.controller.font_size())
        self.refresh_library_status()

    # ------------------------------------------------------------------
    # Tab navigation and visibility
    # ------------------------------------------------------------------

    def set_tab(self, index: int) -> None:
        index = 0 if int(index) <= 0 else 1
        if self.tabs.currentIndex() != index:
            self.tabs.setCurrentIndex(index)
        self._on_tab_changed(index)

    def _on_tab_changed(self, index: int) -> None:
        button = self.page_buttons.button(0 if index <= 0 else 1)
        if button is not None and not button.isChecked():
            blocked = button.blockSignals(True)
            button.setChecked(True)
            button.blockSignals(blocked)
        if index == 1:
            try:
                self.refresh_lyrics(force=False)
                self.refresh_library_status()
                self.refresh_command()
            except Exception:
                pass

    def present(
        self,
        *,
        review_id: str | None = None,
        tab_index: int = 0,
        activate: bool = True,
        lyric_id: str | None = None,
    ) -> None:
        index = 0 if int(tab_index) <= 0 else 1
        self.set_tab(index)
        if review_id is not None:
            self.refresh_reviews(review_id=review_id, ensure_visible=True)
        elif index == 0:
            self.refresh_reviews()
        if index == 1 or lyric_id is not None:
            self.refresh_lyrics(force=True, record_id=lyric_id)
        self.refresh_command()
        try:
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, not bool(activate))
        except Exception:
            pass
        if activate and self.isMinimized():
            self.showNormal()
        else:
            self.show()
        if activate:
            self.raise_()
            self.activateWindow()

    def present_review(self, review_id: str | None = None, activate: bool = True) -> None:
        self.present(review_id=review_id, tab_index=0, activate=activate)

    # ------------------------------------------------------------------
    # Review tab
    # ------------------------------------------------------------------

    def refresh(self, review_id: str | None = None, ensure_visible: bool = False) -> None:
        self.refresh_reviews(review_id=review_id, ensure_visible=ensure_visible)

    def refresh_reviews(self, review_id: str | None = None, ensure_visible: bool = False) -> None:
        query = self.search.text()
        rows = self.controller.reviews(query)
        if ensure_visible and review_id is not None and query and not any(
            row.get("id") == review_id for row in rows
        ):
            blocked = self.search.blockSignals(True)
            self.search.clear()
            self.search.blockSignals(blocked)
            query = ""
            rows = self.controller.reviews("")
        total = self.controller.review_count()
        if query:
            self.count_label.setText("显示 %d / %d 条" % (len(rows), total))
        else:
            self.count_label.setText("%d 条乐评" % len(rows))
        self.clear_button.setEnabled(bool(total) > 0)
        preferred = review_id if review_id is not None else (
            self.selected.get("id") if isinstance(self.selected, dict) else None
        )
        self.rows = {
            str(row.get("id")): row for row in rows if isinstance(row, dict) and row.get("id")
        }
        selected_index = -1
        blocked = self.history.blockSignals(True)
        try:
            self.history.clear()
            for index, row in enumerate(rows):
                row_id = str(row.get("id") or "")
                detail = " · ".join(
                    value
                    for value in (row.get("artist"), _review_time_label(row))
                    if value
                )
                title = str(row.get("title") or "")
                item = QListWidgetItem(title + ("\n" + detail if detail else ""))
                item.setData(Qt.ItemDataRole.UserRole, row_id)
                self.history.addItem(item)
                if preferred == row_id:
                    selected_index = index
            self.history.setCurrentRow(
                selected_index if selected_index >= 0 else (0 if rows else -1)
            )
        finally:
            self.history.blockSignals(blocked)
        self._select_review(self.history.currentItem(), None)

    def _select_review(self, item: QListWidgetItem | None, _previous=None) -> None:
        row = self.rows.get(str(item.data(Qt.ItemDataRole.UserRole))) if item is not None else None
        self._display_review(row)

    def _display_review(self, row: dict[str, Any] | None) -> None:
        self.selected = row
        if row is None:
            self.title.setText("暂无乐评")
            self.meta.setText("")
            self.copy_button.setEnabled(False)
            self.delete_button.setEnabled(False)
            self.body.setPlainText("从 SPlayer-Next 推送乐评后，可在这里阅读和回看。")
            self._apply_font()
            return
        self.title.setText(str(row.get("title") or ""))
        meta_parts = [
            str(value)
            for value in (
                row.get("artist"),
                row.get("album"),
                row.get("model"),
                _review_time_label(row),
            )
            if value
        ]
        self.meta.setText(" · ".join(meta_parts))
        self.copy_button.setEnabled(True)
        self.delete_button.setEnabled(True)
        review_text = str(row.get("review") or "")
        paragraphs = re.split(r"\r?\n[ \t]*\r?\n+", review_text)
        self.body.setHtml(
            "".join(
                '<p style="line-height:1.78; margin-bottom:12px;">'
                + html.escape(paragraph).replace("\n", "<br>")
                + "</p>"
                for paragraph in paragraphs
            )
        )
        try:
            cursor = QTextCursor(self.body.document())
            cursor.select(QTextCursor.SelectionType.Document)
            spacing = QTextBlockFormat()
            try:
                spacing.setLineHeight(
                    178, QTextBlockFormat.LineHeightTypes.ProportionalHeight
                )
            except Exception:
                spacing.setLineHeight(178, 1)
            cursor.mergeBlockFormat(spacing)
        except Exception:
            pass
        self._apply_font()

    def _copy_review(self) -> None:
        if isinstance(self.selected, dict):
            QApplication.clipboard().setText(str(self.selected.get("review") or ""))

    def _delete_review(self) -> None:
        if not isinstance(self.selected, dict):
            return
        result = self.controller.delete_review(self.selected.get("id"))
        if not isinstance(result, dict) or not result.get("ok"):
            self._last_warning = ("AI 乐评", "无法保存历史修改。")
            _warning_dialog(self, "AI 乐评", "无法保存历史修改。")
        else:
            self.refresh_reviews()

    def _clear_reviews(self) -> None:
        if not _confirm_dialog(self, "清空 AI 乐评历史", "确定删除全部 AI 乐评？"):
            return
        result = self.controller.clear_reviews()
        if not isinstance(result, dict) or not result.get("ok"):
            self._last_warning = ("AI 乐评", "无法保存历史修改。")
            _warning_dialog(self, "AI 乐评", "无法保存历史修改。")
        else:
            self.refresh_reviews()

    def _on_always_on_top_toggled(self, checked: bool) -> None:
        self.controller.set_always_on_top(bool(checked))

    def _on_auto_popup_toggled(self, checked: bool) -> None:
        self.controller.set_auto_popup(bool(checked))

    def _on_desktop_badge_toggled(self, checked: bool) -> None:
        self.controller.set_badge_visible(bool(checked))

    # v2.1.1-compatible private aliases
    def _select(self, item, previous=None) -> None:
        self._select_review(item, previous)

    def _display(self, row) -> None:
        self._display_review(row)

    def _copy(self) -> None:
        self._copy_review()

    def _delete(self) -> None:
        self._delete_review()

    def _clear(self) -> None:
        self._clear_reviews()

    def _set_on_top(self, checked: bool) -> None:
        self.controller.set_always_on_top(bool(checked))

    # ------------------------------------------------------------------
    # Bilingual lyric tab
    # ------------------------------------------------------------------

    def refresh_library_status(self, status: dict[str, Any] | None = None) -> None:
        if status is None:
            status = self.controller.local_lyric_status()
        self._lyric_status = status if isinstance(status, dict) else None
        ready = bool(self._lyric_status and self._lyric_status.get("ready"))
        if self._lyric_status:
            chosen = self._lyric_status.get("writable_dir") if ready else self._lyric_status.get("staging_dir")
            self.status_dir = str(chosen or self._lyric_status.get("staging_dir") or "")
        if self._lyric_status is None:
            message = "正在检查 SPlayer-Next 本地歌词库…"
        elif ready:
            message = "歌词库已就绪 · 写入即生效"
        else:
            message = "歌词库待配置 · 请在播放器的「本地歌词」设置中添加目录"
        if self.library_status_label.text() != message:
            self.library_status_label.setText(message)
        self.library_status_label.setToolTip(self.status_dir)

    def refresh_lyrics(self, force: bool = False, record_id: str | None = None) -> None:
        del force
        self.refresh_library_status()
        query = self.lyric_search.text()
        if record_id and query:
            blocked = self.lyric_search.blockSignals(True)
            self.lyric_search.clear()
            self.lyric_search.blockSignals(blocked)
            query = ""
        rows = self.controller.lyrics(query)
        preferred = record_id if record_id is not None else (
            self.selected_lyric.get("id") if isinstance(self.selected_lyric, dict) else None
        )
        self.lyric_rows = {
            str(row.get("id")): row for row in rows if isinstance(row, dict) and row.get("id")
        }
        selected_index = -1
        blocked = self.lyric_history.blockSignals(True)
        try:
            self.lyric_history.clear()
            for index, row in enumerate(rows):
                row_id = str(row.get("id") or "")
                timing = "[逐字 TTML]" if row.get("word_timed") else "[逐行 TTML]"
                mode = "[已入库]" if row.get("mode") == "repo" else "[待添目录]"
                item = QListWidgetItem(
                    "%s\n%s %s %s"
                    % (row.get("title", ""), row.get("artist", ""), timing, mode)
                )
                item.setData(Qt.ItemDataRole.UserRole, row_id)
                self.lyric_history.addItem(item)
                if preferred == row_id:
                    selected_index = index
            self.lyric_history.setCurrentRow(
                selected_index if selected_index >= 0 else (0 if rows else -1)
            )
        finally:
            self.lyric_history.blockSignals(blocked)
        self._select_lyric(self.lyric_history.currentItem(), None)

    def _select_lyric(self, item: QListWidgetItem | None, _previous=None) -> None:
        row = (
            self.lyric_rows.get(str(item.data(Qt.ItemDataRole.UserRole)))
            if item is not None
            else None
        )
        self.selected_lyric = row
        self.lyric_heading.setText(str(row.get("title") or "") if row else "暂无双语歌词")
        for index, action in enumerate(self.lyric_actions):
            action.setEnabled(row is not None and (index == 0 or self._lyric_operation is None))
        rendered: list[str] = []
        for line in (row.get("preview") or []) if row else []:
            if isinstance(line, (list, tuple)) and len(line) == 3 and type(line[0]) is int:
                rendered.append("[%s] %s" % (_ttml_stamp(line[0]), line[1]))
                if line[2]:
                    rendered.append("              %s" % line[2])
        self.preview.setPlainText("\n".join(rendered))
        self._apply_font()

    def select_record(self, item: QListWidgetItem | None, previous=None) -> None:
        self._select_lyric(item, previous)

    def copy_lyric_preview(self) -> None:
        QApplication.clipboard().setText(self.preview.toPlainText())

    def copy_directory(self) -> None:
        self.copy_lyric_directory()

    def copy_lyric_directory(self) -> None:
        if not self.status_dir:
            self.refresh_library_status()
        directory = self.status_dir
        if not directory:
            return
        try:
            os.makedirs(directory, exist_ok=True)
        except OSError:
            pass
        QApplication.clipboard().setText(directory)

    def open_directory(self) -> None:
        self.open_lyric_directory()

    def open_lyric_directory(self) -> None:
        if not self.status_dir:
            self.refresh_library_status()
        directory = self.status_dir
        if not directory:
            self._last_warning = ("AI 双语歌词", "无法打开歌词目录。")
            _warning_dialog(self, "AI 双语歌词", "无法打开歌词目录。")
            return
        try:
            os.makedirs(directory, exist_ok=True)
            if QDesktopServices.openUrl(QUrl.fromLocalFile(directory)):
                return
        except OSError:
            pass
        self._last_warning = ("AI 双语歌词", "无法打开歌词目录。")
        _warning_dialog(self, "AI 双语歌词", "无法打开歌词目录。")

    def rewrite(self) -> None:
        self.rewrite_selected_lyric()

    def rewrite_selected_lyric(self) -> None:
        if not isinstance(self.selected_lyric, dict) or self._lyric_operation is not None:
            return
        result = self.controller.rewrite_lyric(self.selected_lyric.get("id"))
        if not isinstance(result, dict) or not result.get("ok"):
            self._last_warning = ("AI 双语歌词", "无法重新写入，请检查歌词目录或历史索引。")
            _warning_dialog(self, "AI 双语歌词", "无法重新写入，请检查歌词目录或历史索引。")
        else:
            self.refresh_lyrics(force=True)

    def delete(self) -> None:
        self.delete_selected_lyric()

    def delete_selected_lyric(self) -> None:
        if not isinstance(self.selected_lyric, dict) or self._lyric_operation is not None:
            return
        if not _confirm_dialog(
            self, "删除 AI 双语歌词", "确定删除此记录与对应的 TTML 文件？"
        ):
            return
        result = self.controller.delete_lyric(self.selected_lyric.get("id"))
        if not isinstance(result, dict) or not result.get("ok"):
            self._last_warning = ("AI 双语歌词", "删除失败，请检查文件归属、是否被修改或占用。")
            _warning_dialog(self, "AI 双语歌词", "删除失败，请检查文件归属、是否被修改或占用。")
        else:
            self.refresh_lyrics(force=True)

    def _on_auto_save_lyric_toggled(self, checked: bool) -> None:
        self.controller.set_auto_save_lyric(bool(checked))

    # ------------------------------------------------------------------
    # Command bar and status capsule
    # ------------------------------------------------------------------

    def _request_command(self, action: str) -> dict[str, Any]:
        result = self.controller.request_command(action)
        if not isinstance(result, dict):
            result = {"ok": bool(result), "message": ""}
        if not result.get("ok"):
            self._command_error = (
                action,
                str(result.get("message") or "AI 请求失败，请重试。"),
            )
        else:
            self._command_error = None
        self.refresh_command()
        return result

    def refresh_command(self) -> None:
        state = self.controller.command_status()
        command = state.get("command") if isinstance(state, dict) else None
        if not isinstance(command, dict):
            command = {}
        online = bool(state.get("online")) if isinstance(state, dict) else False
        title, artist = self.controller.track_info()
        self._update_status_capsule(online, title, artist)

        phase = command.get("status")
        action = command.get("action")
        processing = phase in ("pending", "claimed", "running")
        active = False
        if processing:
            remaining = command.get("remainingMs", None)
            if remaining is None:
                active = True
            else:
                try:
                    active = int(remaining) > 0
                except (TypeError, ValueError):
                    active = True

        controls = (
            ("generate_review", self.review_command_controls),
            ("translate_lyric", self.lyric_command_controls),
        )
        for current, pair in controls:
            button, status_label = pair
            if button is not None:
                button.setEnabled(not active)
            message = "" if online else "等待 SPlayer-Next AI 插件连接"
            if action == current:
                if active:
                    subject = command.get("trackTitle") or title
                    target = "《%s》" % subject if subject else "当前歌曲"
                    message = (
                        "正在生成%s的 AI 乐评…" if current == "generate_review" else "正在翻译%s的歌词…"
                    ) % target
                elif phase == "done":
                    message = (
                        "已生成最新乐评" if current == "generate_review" else "双语歌词已回传"
                    )
                    if command.get("message"):
                        message += " · " + str(command.get("message"))
                elif phase == "error":
                    message = str(command.get("message") or "AI 请求失败，请重试。")
                elif processing:
                    message = "等待超时，请重试。"
            elif active:
                message = "另一项 AI 请求正在处理…"
            if not active and self._command_error and self._command_error[0] == current:
                message = self._command_error[1]
            if status_label is not None and status_label.text() != message:
                status_label.setText(message)

        record_id = command.get("recordId")
        if phase == "done" and record_id and command.get("id") != self._command_shown:
            self._command_shown = str(command.get("id"))
            if action == "generate_review":
                self.set_tab(0)
                self.refresh_reviews(review_id=str(record_id), ensure_visible=True)
            elif action == "translate_lyric":
                self.set_tab(1)
                self.refresh_lyrics(force=True, record_id=str(record_id))

    def _update_status_capsule(self, online: bool, title: str, artist: str) -> None:
        parts = ["● SPlayer 插件在线" if online else "○ SPlayer 插件离线"]
        if title:
            track = f"{title} - {artist}" if artist else title
            parts.append("正在播放：" + track)
        else:
            parts.append("暂无正在播放曲目")
        text = " · ".join(parts)
        if self.status_capsule.text() != text:
            self.status_capsule.setText(text)
        self.status_capsule.setToolTip(text)


class _TopmostKeeper:
    """Lazy, non-invading Windows HWND_TOPMOST reassertion helper."""

    def __init__(self) -> None:
        self._helper = None
        self._failed = False

    def assert_topmost(self, widget: QWidget) -> None:
        if self._failed:
            return
        try:
            if self._helper is None:
                from ..platform.windows_overlay import WindowsOverlayHelper

                self._helper = WindowsOverlayHelper()
            self._helper.ensure_topmost(widget, force=False)
        except Exception:
            self._failed = True


# ---------------------------------------------------------------------------
# Controller
# ---------------------------------------------------------------------------


class AiWorkbenchController(QObject):
    """Coordinates window, desktop badge, config persistence and bridge stores."""

    badge_visibility_changed = Signal(bool)
    review_count_changed = Signal(int)

    def __init__(
        self,
        config_manager: Any,
        bridge_getter: Callable[[], Any],
        palette: ThemePalette | None = None,
        parent: QObject | None = None,
        overlay_helper=None,
    ) -> None:
        super().__init__(parent)
        self.overlay_helper = overlay_helper
        self.config = config_manager
        self.config_manager = config_manager
        self._bridge_getter = bridge_getter
        self._palette: ThemePalette = palette or resolve_palette(config_manager)
        self.window: AiWorkbenchWindow | None = None
        self.badge: AiDesktopBadge | None = None
        self._disposed: bool = False
        self._last_review_revision: int | None = None
        self._last_lyric_revision: int | None = None
        self._last_review_count: int = -1
        self._topmost_keeper: _TopmostKeeper | None = None
        self._topmost_scheduled: bool = False

        self._timer = QTimer(self)
        self._timer.setInterval(_REFRESH_INTERVAL_MS)
        self._timer.timeout.connect(self._on_timer)
        self._timer.start()

    # ------------------------------------------------------------------
    # Properties and config accessors
    # ------------------------------------------------------------------

    @property
    def palette(self) -> ThemePalette:
        return self._palette

    def _cfg(self, key: str, default: Any = None) -> Any:
        try:
            return self.config.get("ai_workbench", key, default=default)
        except Exception:
            return default

    def _cfg_bool(self, key: str, default: bool) -> bool:
        value = self._cfg(key, default)
        return value if type(value) is bool else default

    def _save_cfg(self, **changes: Any) -> None:
        for key, value in changes.items():
            try:
                if self._cfg(key) == value:
                    continue
                self.config.set("ai_workbench", key, value, save=True)
            except Exception as exc:
                _log.warning("Failed to save ai_workbench.%s: %s", key, exc)

    def always_on_top(self) -> bool:
        return self._cfg_bool("always_on_top", True)

    def auto_popup_enabled(self) -> bool:
        return self._cfg_bool("auto_popup", True)

    def desktop_badge_enabled(self) -> bool:
        return self._cfg_bool("desktop_badge", True)

    def auto_save_lyric_enabled(self) -> bool:
        return self._cfg_bool("auto_save_lyric", True)

    def font_size(self) -> int:
        raw = self._cfg("font_size", 15)
        try:
            value = int(raw)
        except (TypeError, ValueError):
            value = 15
        return max(_FONT_SIZE_MIN, min(_FONT_SIZE_MAX, value))

    def geometry(self) -> list[int] | None:
        raw = self._cfg("geometry", None)
        if (
            isinstance(raw, (list, tuple))
            and len(raw) == 4
            and all(type(item) is int and abs(item) <= 65536 for item in raw)
            and min(raw[2:]) > 0
        ):
            return [int(item) for item in raw]
        return None

    def badge_pos(self) -> list[int] | None:
        raw = self._cfg("badge_pos", None)
        if (
            isinstance(raw, (list, tuple))
            and len(raw) == 2
            and all(type(item) is int and abs(item) <= 65536 for item in raw)
        ):
            return [int(item) for item in raw]
        return None

    # ------------------------------------------------------------------
    # Bridge and store access
    # ------------------------------------------------------------------

    def _bridge(self) -> Any:
        try:
            return self._bridge_getter()
        except Exception:
            return None

    def _review_store(self) -> Any:
        bridge = self._bridge()
        return getattr(bridge, "ai_review_store", None) if bridge is not None else None

    def _lyric_store(self) -> Any:
        bridge = self._bridge()
        return getattr(bridge, "ai_lyric_store", None) if bridge is not None else None

    @staticmethod
    def _store_revision(store: Any) -> int:
        if store is None:
            return 0
        try:
            return int(getattr(store, "revision", 0) or 0)
        except Exception:
            return 0

    def reviews(self, query: str = "") -> list[dict[str, Any]]:
        store = self._review_store()
        if store is None:
            return []
        try:
            rows = store.list(query) or []
        except Exception:
            return []
        return [dict(row) for row in rows if isinstance(row, dict)]

    def review_count(self) -> int:
        return len(self.reviews(""))

    def lyrics(self, query: str = "") -> list[dict[str, Any]]:
        store = self._lyric_store()
        if store is None:
            return []
        try:
            rows = store.list(query) or []
        except Exception:
            return []
        return [dict(row) for row in rows if isinstance(row, dict)]

    def delete_review(self, review_id: Any) -> dict[str, Any]:
        store = self._review_store()
        if store is None or not review_id:
            return {"ok": False, "reason": "review-not-found"}
        try:
            result = store.delete(review_id)
        except Exception as exc:
            return {"ok": False, "reason": str(exc)}
        if not isinstance(result, dict):
            result = {"ok": bool(result)}
        if result.get("ok"):
            self.refresh_now()
        return result

    def clear_reviews(self) -> dict[str, Any]:
        store = self._review_store()
        if store is None:
            return {"ok": False, "reason": "review-storage-failed"}
        try:
            result = store.clear()
        except Exception as exc:
            return {"ok": False, "reason": str(exc)}
        if not isinstance(result, dict):
            result = {"ok": bool(result)}
        if result.get("ok"):
            self.refresh_now()
        return result

    def rewrite_lyric(self, lyric_id: Any) -> dict[str, Any]:
        store = self._lyric_store()
        if store is None or not lyric_id:
            return {"ok": False, "reason": "lyric-not-found"}
        try:
            result = store.rewrite(lyric_id)
        except Exception as exc:
            return {"ok": False, "reason": str(exc)}
        if not isinstance(result, dict):
            result = {"ok": bool(result)}
        if result.get("ok"):
            self.refresh_now()
        return result

    def delete_lyric(self, lyric_id: Any) -> dict[str, Any]:
        store = self._lyric_store()
        if store is None or not lyric_id:
            return {"ok": False, "reason": "lyric-not-found"}
        try:
            result = store.delete(lyric_id)
        except Exception as exc:
            return {"ok": False, "reason": str(exc)}
        if not isinstance(result, dict):
            result = {"ok": bool(result)}
        if result.get("ok"):
            self.refresh_now()
        return result

    def local_lyric_status(self) -> dict[str, Any]:
        store = self._lyric_store()
        if store is not None:
            fn = getattr(store, "local_lyric_status", None)
            if callable(fn):
                try:
                    status = fn()
                    if isinstance(status, dict):
                        return status
                except Exception:
                    pass
        try:
            status = _fallback_local_lyric_status()
            if isinstance(status, dict):
                return status
        except Exception:
            pass
        return {
            "enabled": False,
            "repo_dirs": [],
            "writable_dir": "",
            "staging_dir": "",
            "ready": False,
        }

    def track_info(self) -> tuple[str, str]:
        bridge = self._bridge()
        title = ""
        artist = ""
        if bridge is None:
            return title, artist
        status_fn = getattr(bridge, "status", None)
        if callable(status_fn):
            try:
                status = status_fn()
            except Exception:
                status = None
            if isinstance(status, dict):
                title = str(status.get("title") or "").strip()
                artist = str(status.get("artist") or "").strip()
        if not title:
            try:
                snapshot = getattr(bridge, "snapshot", None)
            except Exception:
                snapshot = None
            if callable(snapshot):
                try:
                    snapshot = snapshot()
                except Exception:
                    snapshot = None
            track = getattr(snapshot, "track", None) if snapshot is not None else None
            if track is not None:
                title = str(getattr(track, "title", "") or "").strip()
                artist = str(getattr(track, "artist", "") or "").strip()
        return title, artist

    def command_status(self) -> dict[str, Any]:
        bridge = self._bridge()
        if bridge is not None:
            fn = getattr(bridge, "ai_command_status", None)
            if callable(fn):
                try:
                    status = fn()
                    if isinstance(status, dict):
                        return status
                except Exception:
                    pass
        return {"online": False, "revision": 0, "command": None}

    def request_command(self, action: str, force_refresh: bool = False) -> dict[str, Any]:
        bridge = self._bridge()
        if bridge is None:
            return {"ok": False, "message": "提词器直连未开启。请先启用 SPlayer-Next 直连。"}
        fn = getattr(bridge, "request_ai_command", None)
        if not callable(fn):
            return {"ok": False, "message": "当前播放器桥接不支持 AI 请求。"}
        try:
            if force_refresh:
                try:
                    result = fn(action, True)
                except TypeError:
                    result = fn(action)
            else:
                result = fn(action)
        except Exception as exc:
            return {"ok": False, "message": str(exc) or "AI 请求失败，请重试。"}
        if not isinstance(result, dict):
            result = {"ok": bool(result), "message": ""}
        w = self._live_window()
        if w is not None:
            try:
                w.refresh_command()
            except Exception:
                pass
        return result

    # ------------------------------------------------------------------
    # Config setters used by the workbench window
    # ------------------------------------------------------------------

    def _live_window(self) -> AiWorkbenchWindow | None:
        if self.window is None:
            return None
        try:
            self.window.objectName()
            return self.window
        except RuntimeError:
            self.window = None
            return None

    def _apply_auto_save_to_bridge(self, enabled: bool) -> None:
        bridge = self._bridge()
        if bridge is None:
            return
        try:
            bridge.ai_auto_save_lyric = bool(enabled)
        except Exception:
            pass

    def set_auto_save_lyric(self, enabled: bool) -> None:
        if self._disposed:
            return
        value = bool(enabled)
        self._save_cfg(auto_save_lyric=value)
        self._apply_auto_save_to_bridge(value)
        w = self._live_window()
        if w is not None:
            cb = getattr(w, "auto_save_lyric_cb", None)
            if cb is not None:
                blocked = cb.blockSignals(True)
                cb.setChecked(value)
                cb.blockSignals(blocked)

    def set_always_on_top(self, enabled: bool) -> None:
        if self._disposed:
            return
        value = bool(enabled)
        self._save_cfg(always_on_top=value)
        w = self._live_window()
        if w is not None:
            try:
                w.apply_always_on_top(value)
            except Exception:
                pass
        if value:
            self._schedule_topmost()

    def set_auto_popup(self, enabled: bool) -> None:
        if self._disposed:
            return
        value = bool(enabled)
        self._save_cfg(auto_popup=value)
        w = self._live_window()
        if w is not None:
            cb = getattr(w, "auto_popup_cb", None)
            if cb is not None:
                blocked = cb.blockSignals(True)
                cb.setChecked(value)
                cb.blockSignals(blocked)

    def set_font_size(self, size: int) -> None:
        if self._disposed:
            return
        try:
            value = max(_FONT_SIZE_MIN, min(_FONT_SIZE_MAX, int(size)))
        except (TypeError, ValueError):
            value = 15
        self._save_cfg(font_size=value)
        w = self._live_window()
        if w is not None:
            try:
                w.apply_font_size(value)
            except Exception:
                pass

    def save_geometry(self, geometry: Any) -> None:
        if self._disposed:
            return
        if (
            isinstance(geometry, (list, tuple))
            and len(geometry) == 4
            and all(type(item) is int and abs(item) <= 65536 for item in geometry)
            and min(geometry[2:]) > 0
        ):
            self._save_cfg(geometry=[int(item) for item in geometry])

    def save_badge_pos(self, x: int, y: int) -> None:
        if self._disposed:
            return
        try:
            value = [max(-65536, min(65536, int(x))), max(-65536, min(65536, int(y)))]
        except (TypeError, ValueError):
            return
        self._save_cfg(badge_pos=value)

    # ------------------------------------------------------------------
    # Badge visibility
    # ------------------------------------------------------------------

    def is_badge_visible(self) -> bool:
        if self.badge is None:
            return False
        try:
            return bool(self.badge.isVisible())
        except RuntimeError:
            self.badge = None
            return False

    def _sync_window_badge_checkbox(self, visible: bool) -> None:
        w = self._live_window()
        if w is None:
            return
        cb = getattr(w, "desktop_badge_cb", None)
        if cb is None:
            return
        try:
            blocked = cb.blockSignals(True)
            cb.setChecked(bool(visible))
            cb.blockSignals(blocked)
        except RuntimeError:
            self.window = None

    def _apply_badge_visibility(self, visible: bool, *, persist: bool) -> None:
        if self._disposed:
            return
        visible = bool(visible)
        if persist:
            self._save_cfg(desktop_badge=visible)
        was_visible = self.is_badge_visible()
        if visible:
            if self.badge is None:
                self.badge = AiDesktopBadge(self)
            try:
                self.badge.set_count(self.review_count())
                self.badge.show()
            except RuntimeError:
                self.badge = None
                self.badge = AiDesktopBadge(self)
                self.badge.show()
            self._sync_window_badge_checkbox(True)
            if not was_visible:
                self.badge_visibility_changed.emit(True)
            self._schedule_topmost()
        else:
            if self.badge is not None:
                try:
                    self.badge.hide()
                except RuntimeError:
                    self.badge = None
            self._sync_window_badge_checkbox(False)
            if was_visible:
                self.badge_visibility_changed.emit(False)

    def set_badge_visible(self, visible: bool) -> None:
        if self._disposed:
            return
        self._apply_badge_visibility(bool(visible), persist=True)

    # ------------------------------------------------------------------
    # Window lifecycle
    # ------------------------------------------------------------------

    def _ensure_window(self) -> AiWorkbenchWindow | None:
        if self._disposed:
            return None
        w = self._live_window()
        if w is not None:
            return w
        try:
            self.window = AiWorkbenchWindow(self)
        except Exception as exc:
            _log.warning("Failed to create AI workbench window: %s", exc)
            self.window = None
            return None
        return self.window

    def _present_workbench(
        self,
        *,
        review_id: str | None = None,
        tab_index: int = 0,
        activate: bool = True,
        lyric_id: str | None = None,
    ) -> None:
        if self._disposed:
            return
        w = self._ensure_window()
        if w is None:
            return
        try:
            w.present(
                review_id=review_id,
                tab_index=tab_index,
                activate=activate,
                lyric_id=lyric_id,
            )
        except RuntimeError:
            self.window = None
            w = self._ensure_window()
            if w is not None:
                w.present(
                    review_id=review_id,
                    tab_index=tab_index,
                    activate=activate,
                    lyric_id=lyric_id,
                )
        if self.always_on_top():
            self._schedule_topmost()

    def open_workbench(self, review_id: str | None = None, tab_index: int = 0) -> None:
        self._present_workbench(review_id=review_id, tab_index=tab_index, activate=True)

    def toggle_workbench(self) -> None:
        if self._disposed:
            return
        w = self._live_window()
        if w is not None:
            try:
                if w.isVisible() and not w.isMinimized():
                    w.close()
                    return
            except RuntimeError:
                self.window = None
        self.open_workbench()

    # ------------------------------------------------------------------
    # Polling refresh loop and Windows topmost care
    # ------------------------------------------------------------------

    def _schedule_topmost(self) -> None:
        if self._disposed or self._topmost_scheduled:
            return
        self._topmost_scheduled = True

        def run() -> None:
            self._topmost_scheduled = False
            self._maintain_topmost()

        try:
            QTimer.singleShot(0, run)
        except Exception:
            self._topmost_scheduled = False

    def _maintain_topmost(self) -> None:
        if self._disposed:
            return
        if not sys.platform.startswith("win"):
            return
        if _is_offscreen():
            return
        widgets: list[QWidget] = []
        w = self._live_window()
        if w is not None and self.always_on_top():
            try:
                if w.isVisible():
                    widgets.append(w)
            except RuntimeError:
                self.window = None
        if self.badge is not None:
            try:
                if self.badge.isVisible():
                    widgets.append(self.badge)
            except RuntimeError:
                self.badge = None
        if not widgets:
            return
        if self._topmost_keeper is None:
            self._topmost_keeper = _TopmostKeeper()
        for widget in widgets:
            try:
                self._topmost_keeper.assert_topmost(widget)
            except Exception:
                pass

    def _on_timer(self) -> None:
        if self._disposed:
            return
        try:
            self._refresh_state()
        except Exception as exc:
            _log.warning("AI workbench refresh tick failed: %s", exc)

    def refresh_now(self) -> None:
        if self._disposed:
            return
        try:
            self._refresh_state()
        except Exception as exc:
            _log.warning("AI workbench immediate refresh failed: %s", exc)

    def _refresh_state(self) -> None:
        if self._disposed:
            return
        review_store = self._review_store()
        lyric_store = self._lyric_store()
        review_rev = self._store_revision(review_store)
        lyric_rev = self._store_revision(lyric_store)
        review_changed = review_rev != self._last_review_revision
        lyric_changed = lyric_rev != self._last_lyric_revision

        popup_id = None
        if review_store is not None:
            try:
                raw_popup = review_store.pending_popup_id
            except Exception:
                raw_popup = None
            if isinstance(raw_popup, str) and raw_popup.strip():
                popup_id = raw_popup.strip()

        if review_changed:
            self._last_review_revision = review_rev
            count = self.review_count()
            self._last_review_revision = self._store_revision(review_store)
            if count != self._last_review_count:
                self._last_review_count = count
                if self.badge is not None:
                    try:
                        self.badge.set_count(count)
                    except RuntimeError:
                        self.badge = None
                self.review_count_changed.emit(count)
            w = self._live_window()
            if w is not None:
                try:
                    w.refresh_reviews()
                except RuntimeError:
                    self.window = None

        if lyric_changed:
            self._last_lyric_revision = lyric_rev
            w = self._live_window()
            if w is not None:
                try:
                    w.refresh_lyrics(force=False)
                except RuntimeError:
                    self.window = None
            self._last_lyric_revision = self._store_revision(lyric_store)

        if popup_id is not None and self.auto_popup_enabled():
            self._present_workbench(
                review_id=str(popup_id), tab_index=0, activate=False
            )

        w = self._live_window()
        if w is not None:
            try:
                if w.isVisible():
                    w.refresh_command()
            except RuntimeError:
                self.window = None

        self._maintain_topmost()

    # ------------------------------------------------------------------
    # Public lifecycle
    # ------------------------------------------------------------------

    def start(self) -> None:
        if self._disposed:
            return
        if not self._timer.isActive():
            self._timer.start()
        self.sync_from_config()
        self.refresh_now()

    def sync_from_config(self) -> None:
        if self._disposed:
            return
        auto_save = self.auto_save_lyric_enabled()
        self._apply_auto_save_to_bridge(auto_save)
        w = self._live_window()
        if w is not None:
            try:
                w.sync_from_config()
            except RuntimeError:
                self.window = None
        self._apply_badge_visibility(self.desktop_badge_enabled(), persist=False)

    def apply_palette(self, palette: ThemePalette) -> None:
        if palette is None:
            return
        self._palette = palette
        w = self._live_window()
        if w is not None:
            try:
                w.apply_palette(palette)
            except Exception:
                pass
        if self.badge is not None:
            try:
                self.badge.apply_palette(palette)
            except RuntimeError:
                self.badge = None

    def dispose(self) -> None:
        if self._disposed:
            return
        try:
            self._timer.stop()
        except Exception:
            pass
        window = self.window
        badge = self.badge
        if window is not None:
            try:
                window.save_geometry()
                window.hide()
                window.deleteLater()
            except RuntimeError:
                pass
            except Exception:
                pass
        if badge is not None:
            try:
                badge.hide()
                badge.deleteLater()
            except RuntimeError:
                pass
            except Exception:
                pass
        self._disposed = True
        self.window = None
        self.badge = None


__all__ = [
    "AiDesktopBadge",
    "AiWorkbenchController",
    "AiWorkbenchWindow",
]
