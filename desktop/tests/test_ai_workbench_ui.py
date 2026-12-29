"""Qt unit tests for the AI review & bilingual lyric workbench (offscreen-friendly)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QGuiApplication, QMouseEvent
from PySide6.QtWidgets import QApplication

from wuxian_lyric.config import ConfigManager
from wuxian_lyric.core.splayer_ai import AiLyricStore, AiReviewStore
from wuxian_lyric.models import DesktopEnvironmentInfo
from wuxian_lyric.ui.ai_workbench import (
    AiDesktopBadge,
    AiWorkbenchController,
    AiWorkbenchWindow,
    _fit_point,
)
from wuxian_lyric.ui.main_window import MainWindow
from wuxian_lyric.ui.theme import THEME_PRESETS


class _FakeBridge:
    def __init__(self, root: Path) -> None:
        root.mkdir(parents=True, exist_ok=True)
        self.ai_review_store = AiReviewStore(path=root / "ai_reviews.json")
        self.ai_lyric_store = AiLyricStore(
            path=root / "ai_lyrics_index.json",
            staging_dir=root / "splayer_lyrics",
        )
        self.ai_auto_save_lyric = True
        self.calls: list[str] = []
        self.command_status: dict = {"online": True, "revision": 0, "command": None}
        self.track_status: dict = {"connected": True, "title": "Test Song", "artist": "Tester"}

    def request_ai_command(self, action, force_refresh=False, payload=None):
        self.calls.append(action)
        return {"ok": True, "id": "cmd-" + action}

    def ai_command_status(self):
        return dict(self.command_status)

    def status(self):
        return dict(self.track_status)


def _review_payload(
    title: str = "Song A",
    review: str = "第一段乐评。\n\n第二段乐评。",
    *,
    auto_show: bool = False,
) -> dict:
    return {
        "title": title,
        "artist": "Artist A",
        "album": "Album A",
        "review": review,
        "model": "gpt-test",
        "trackKey": "track:" + title,
        "autoShow": auto_show,
    }


def _lyric_payload(track_id: str = "track-1", title: str = "Lyric Song") -> dict:
    return {
        "trackKey": f"id:{track_id}",
        "track": {
            "id": track_id,
            "source": "netease",
            "title": title,
            "artists": [{"name": "Tester"}],
            "album": {"name": "Album"},
            "duration": 180000,
        },
        "targetLang": "zh-CN",
        "lyricOffsetMs": 0,
        "lines": [
            {
                "startTime": 1000,
                "endTime": 4000,
                "text": "Hello world",
                "translatedLyric": "你好世界",
                "words": [
                    {"startTime": 1000, "endTime": 2500, "word": "Hello "},
                    {"startTime": 2500, "endTime": 4000, "word": "world"},
                ],
            },
            {
                "startTime": 5000,
                "endTime": 8000,
                "text": "Second line",
                "translatedLyric": "第二行",
            },
        ],
    }


def _mouse_event(kind, local: QPointF, global_pt: QPointF, button, buttons):
    return QMouseEvent(
        kind,
        local,
        global_pt,
        button,
        buttons,
        Qt.KeyboardModifier.NoModifier,
    )


def _make_controller(isolated_env, cfg_name: str = "ai_workbench.json"):
    config_dir = isolated_env["config"]
    cm = ConfigManager(path=config_dir / cfg_name)
    bridge = _FakeBridge(isolated_env["root"] / (cfg_name + "_stores"))
    controller = AiWorkbenchController(
        cm,
        lambda: bridge,
        palette=THEME_PRESETS["cyber_teal"],
    )
    return cm, bridge, controller


# ===========================================================================
# 1. AiDesktopBadge
# ===========================================================================


class TestAiDesktopBadge:
    def test_badge_creation_count_context_menu_and_position_persistence(
        self, qapp, isolated_env
    ) -> None:
        cm, bridge, controller = _make_controller(isolated_env, "badge.json")
        try:
            controller.start()
            qapp.processEvents()
            badge = controller.badge
            assert isinstance(badge, AiDesktopBadge)
            assert controller.is_badge_visible()

            flags = badge.windowFlags()
            assert bool(flags & Qt.WindowType.FramelessWindowHint)
            assert bool(flags & Qt.WindowType.WindowStaysOnTopHint)
            assert bool(flags & Qt.WindowType.Tool)
            assert badge.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            assert badge.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
            assert not badge.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            assert badge.label.text() == "✦ AI 乐评"

            # Default safe-area docking near bottom-right of primary screen.
            area = QGuiApplication.primaryScreen().availableGeometry()
            expected = _fit_point(
                area.right() - badge.width() - 24,
                area.bottom() - badge.height() - 92,
                badge.width(),
                badge.height(),
                area,
            )
            assert badge.pos() == expected

            # Count update with a new review.
            result = bridge.ai_review_store.add(_review_payload(auto_show=False))
            assert result["ok"]
            counts: list[int] = []
            controller.review_count_changed.connect(counts.append)
            controller.refresh_now()
            qapp.processEvents()
            assert badge.label.text() == "✦ AI 乐评 · 1"
            assert counts and counts[-1] == 1

            # Right-click menu actions and hide toggle.
            menu = badge._create_context_menu()
            menu_style = menu.styleSheet()
            assert (
                "QWidget" not in badge.styleSheet()
                and controller.palette.bg_surface in menu_style
                and controller.palette.text_primary in menu_style
            )
            assert [a.text() for a in menu.actions()] == [
                "打开 AI 乐评工作台",
                "隐藏桌面悬浮入口",
            ]
            visibility_events: list[bool] = []
            controller.badge_visibility_changed.connect(visibility_events.append)
            menu.actions()[1].trigger()
            qapp.processEvents()
            assert not controller.is_badge_visible()
            assert cm.get("ai_workbench", "desktop_badge") is False
            assert visibility_events and visibility_events[-1] is False

            controller.set_badge_visible(True)
            qapp.processEvents()
            assert controller.is_badge_visible()
            assert cm.get("ai_workbench", "desktop_badge") is True
            assert visibility_events[-1] is True
            assert controller.badge.label.text() == "✦ AI 乐评 · 1"

            # Drag past threshold clamps to screen and persists badge_pos.
            badge = controller.badge
            start = badge.pos()
            g_start = QPointF(start.x() + 5, start.y() + 5)
            QApplication.sendEvent(
                badge,
                _mouse_event(
                    QEvent.Type.MouseButtonPress,
                    QPointF(5, 5),
                    g_start,
                    Qt.MouseButton.LeftButton,
                    Qt.MouseButton.LeftButton,
                ),
            )
            g_end = QPointF(start.x() + 5 - 30, start.y() + 5 - 20)
            QApplication.sendEvent(
                badge,
                _mouse_event(
                    QEvent.Type.MouseMove,
                    QPointF(5, 5),
                    g_end,
                    Qt.MouseButton.NoButton,
                    Qt.MouseButton.LeftButton,
                ),
            )
            QApplication.sendEvent(
                badge,
                _mouse_event(
                    QEvent.Type.MouseButtonRelease,
                    QPointF(5, 5),
                    g_end,
                    Qt.MouseButton.LeftButton,
                    Qt.MouseButton.NoButton,
                ),
            )
            qapp.processEvents()
            assert cm.get("ai_workbench", "badge_pos") == [badge.x(), badge.y()]
            assert area.x() <= badge.x() <= area.right() - badge.width() + 1
            assert area.y() <= badge.y() <= area.bottom() - badge.height() + 1

            # Small movement counts as click and toggles the workbench.
            g_click = QPointF(badge.x() + 5, badge.y() + 5)
            QApplication.sendEvent(
                badge,
                _mouse_event(
                    QEvent.Type.MouseButtonPress,
                    QPointF(5, 5),
                    g_click,
                    Qt.MouseButton.LeftButton,
                    Qt.MouseButton.LeftButton,
                ),
            )
            QApplication.sendEvent(
                badge,
                _mouse_event(
                    QEvent.Type.MouseButtonRelease,
                    QPointF(5, 5),
                    QPointF(g_click.x() + 2, g_click.y() + 2),
                    Qt.MouseButton.LeftButton,
                    Qt.MouseButton.NoButton,
                ),
            )
            qapp.processEvents()
            assert controller.window is not None
            assert controller.window.isVisible()
        finally:
            controller.dispose()
            qapp.processEvents()


# ===========================================================================
# 2. AiWorkbenchWindow
# ===========================================================================


class TestAiWorkbenchWindow:
    def test_review_history_search_delete_clear_copy_and_commands(
        self, qapp, isolated_env
    ) -> None:
        cm, bridge, controller = _make_controller(isolated_env, "window_review.json")
        try:
            first = bridge.ai_review_store.add(
                _review_payload("Song A", "Alpha 第一段。\n\nAlpha 第二段。", auto_show=False)
            )
            second = bridge.ai_review_store.add(
                _review_payload("Song B", "Beta review body.", auto_show=False)
            )
            assert first["ok"] and second["ok"]

            controller.open_workbench()
            qapp.processEvents()
            window = controller.window
            assert isinstance(window, AiWorkbenchWindow)
            assert window.isVisible()
            assert window.windowTitle() == "无限歌词 · AI 乐评与双语工作台"
            assert window.testAttribute(Qt.WidgetAttribute.WA_DeleteOnClose) is False
            assert bool(window.windowFlags() & Qt.WindowType.Window)
            assert bool(window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)

            assert [b.text() for b in (window.review_tab_btn, window.lyric_tab_btn)] == [
                "AI 乐评",
                "AI 双语歌词",
            ]
            assert window.generate_review_btn.text() == "✦ 立即生成当前歌曲乐评"
            assert window.translate_lyric_btn.text() == "✦ 立即翻译当前歌曲并回传"
            assert window.always_on_top_cb.text() == "总是置顶"
            assert window.auto_popup_cb.text() == "新评价自动弹出"
            assert window.desktop_badge_cb.text() == "桌面悬浮入口"
            assert window.auto_save_lyric_cb.text() == "收到 AI 翻译自动回传写入"
            assert window.count_label.text() == "2 条乐评"
            assert window.history.count() == 2

            # Search filters list.
            window.search.setText("Song A")
            qapp.processEvents()
            assert window.history.count() == 1
            assert "Song A" in window.history.item(0).text()
            assert "显示 1 / 2 条" in window.count_label.text()
            window.search.clear()
            qapp.processEvents()
            assert window.history.count() == 2

            # Selecting a row renders title, metadata and styled body.
            target_row = next(
                i
                for i in range(window.history.count())
                if "Song A" in window.history.item(i).text()
            )
            window.history.setCurrentRow(target_row)
            qapp.processEvents()
            assert window.title.text() == "Song A"
            assert "Artist A" in window.meta.text()
            assert "Album A" in window.meta.text()
            assert "gpt-test" in window.meta.text()
            assert "Alpha 第一段" in window.body.toPlainText()
            assert window.copy_button.isEnabled()
            assert window.delete_button.isEnabled()

            window.copy_button.click()
            assert QApplication.clipboard().text() == "Alpha 第一段。\n\nAlpha 第二段。"

            # Delete selected review.
            window.delete_button.click()
            qapp.processEvents()
            assert window.history.count() == 1
            assert len(bridge.ai_review_store.list()) == 1
            assert all(row["title"] != "Song A" for row in bridge.ai_review_store.list())

            # Clear remaining history (offscreen confirm auto-accepts).
            window.clear_button.click()
            qapp.processEvents()
            assert window.history.count() == 0
            assert bridge.ai_review_store.list() == []
            assert window.count_label.text() == "0 条乐评"

            # One-click generate / translate requests go through the bridge.
            window.generate_review_btn.click()
            qapp.processEvents()
            assert bridge.calls == ["generate_review"]
            window.set_tab(1)
            qapp.processEvents()
            assert window.tabs.currentIndex() == 1
            window.translate_lyric_btn.click()
            qapp.processEvents()
            assert bridge.calls == ["generate_review", "translate_lyric"]

            # Font size A-/A+ clamps to 12..22 and persists.
            window.review_tab_btn.click()
            qapp.processEvents()
            window.font_inc_btn.click()
            window.font_inc_btn.click()
            assert cm.get("ai_workbench", "font_size") == 17
            assert window.body.document().defaultFont().pointSize() == 17
            window.font_dec_btn.click()
            assert cm.get("ai_workbench", "font_size") == 16

            # Geometry persists on close and window stays alive (hide only).
            window.move(20, 30)
            window.resize(820, 560)
            qapp.processEvents()
            geometry_before = [window.x(), window.y(), window.width(), window.height()]
            window.close()
            qapp.processEvents()
            assert not window.isVisible()
            assert cm.get("ai_workbench", "geometry") == geometry_before
            controller.open_workbench()
            qapp.processEvents()
            assert controller.window is window
        finally:
            controller.dispose()
            qapp.processEvents()

    def test_bilingual_lyric_ttml_listing_preview_rewrite_delete_and_auto_save(
        self, qapp, isolated_env, monkeypatch
    ) -> None:
        staging = isolated_env["root"] / "forced_staging"
        monkeypatch.setattr(
            "wuxian_lyric.core.splayer_ai.local_lyric_status",
            lambda: {
                "enabled": False,
                "repo_dirs": [],
                "writable_dir": "",
                "staging_dir": str(staging),
                "ready": False,
            },
        )
        cm, bridge, controller = _make_controller(isolated_env, "window_lyric.json")
        try:
            saved = bridge.ai_lyric_store.save(_lyric_payload())
            assert saved["ok"]
            lyric_id = saved["record"]["id"]
            lyric_path = Path(saved["record"]["path"])
            assert lyric_path.is_file()

            controller.open_workbench(tab_index=1)
            qapp.processEvents()
            window = controller.window
            assert isinstance(window, AiWorkbenchWindow)
            assert window.tabs.currentIndex() == 1
            assert window.lyric_history.count() == 1
            item_text = window.lyric_history.item(0).text()
            assert "Lyric Song" in item_text
            assert "[逐字 TTML]" in item_text
            assert ("[已入库]" in item_text) or ("[待添目录]" in item_text)
            assert window.lyric_heading.text() == "Lyric Song"
            preview_text = window.preview.toPlainText()
            assert "Hello world" in preview_text
            assert "你好世界" in preview_text
            assert "Second line" in preview_text
            assert "第二行" in preview_text
            assert window.copy_lyric_btn.isEnabled()
            assert window.rewrite_lyric_btn.isEnabled()
            assert window.delete_lyric_btn.isEnabled()

            window.copy_lyric_btn.click()
            assert "Hello world" in QApplication.clipboard().text()
            assert "你好世界" in QApplication.clipboard().text()

            # Search in lyric index.
            window.lyric_search.setText("不存在")
            qapp.processEvents()
            assert window.lyric_history.count() == 0
            window.lyric_search.clear()
            qapp.processEvents()
            assert window.lyric_history.count() == 1

            # Local lyric library status + copy directory path.
            window.refresh_library_status()
            assert window.library_status_label.text()
            window.copy_dir_btn.click()
            assert QApplication.clipboard().text() == window.status_dir

            # Auto-save checkbox syncs config and current bridge.
            window.auto_save_lyric_cb.setChecked(False)
            qapp.processEvents()
            assert cm.get("ai_workbench", "auto_save_lyric") is False
            assert bridge.ai_auto_save_lyric is False
            window.auto_save_lyric_cb.setChecked(True)
            qapp.processEvents()
            assert cm.get("ai_workbench", "auto_save_lyric") is True
            assert bridge.ai_auto_save_lyric is True

            # Rewrite recreates a missing managed TTML file from zlib index.
            lyric_path.unlink()
            window.rewrite_lyric_btn.click()
            qapp.processEvents()
            rows = bridge.ai_lyric_store.list()
            assert len(rows) == 1
            assert rows[0]["id"] == lyric_id
            assert Path(rows[0]["path"]).is_file()

            # Delete removes both index record and managed file.
            window.delete_lyric_btn.click()
            qapp.processEvents()
            assert bridge.ai_lyric_store.list() == []
            assert window.lyric_history.count() == 0
            assert not Path(rows[0]["path"]).exists()
        finally:
            controller.dispose()
            qapp.processEvents()


# ===========================================================================
# 3. AiWorkbenchController
# ===========================================================================


class TestAiWorkbenchController:
    def test_auto_popup_badge_sync_geometry_and_clean_dispose(
        self, qapp, isolated_env
    ) -> None:
        cm, bridge, controller = _make_controller(isolated_env, "controller.json")
        try:
            cm.set("ai_workbench", "auto_popup", True, save=True)
            cm.set("ai_workbench", "desktop_badge", True, save=True)
            controller.start()
            qapp.processEvents()
            assert isinstance(controller.badge, AiDesktopBadge)
            assert controller.is_badge_visible()

            visibility_events: list[bool] = []
            count_events: list[int] = []
            controller.badge_visibility_changed.connect(visibility_events.append)
            controller.review_count_changed.connect(count_events.append)

            # New review with autoShow default True triggers focusless auto-popup.
            result = bridge.ai_review_store.add(_review_payload("Popup Song", auto_show=True))
            assert result["ok"]
            popup_id = result["record"]["id"]
            controller.refresh_now()
            qapp.processEvents()
            window = controller.window
            assert isinstance(window, AiWorkbenchWindow)
            assert window.isVisible()
            assert window.selected is not None
            assert window.selected["id"] == popup_id
            assert window.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating) is True
            assert count_events and count_events[-1] == 1
            assert controller.badge.label.text() == "✦ AI 乐评 · 1"

            # Auto-popup disabled: pending popup id is consumed without showing.
            window.close()
            qapp.processEvents()
            assert not window.isVisible()
            cm.set("ai_workbench", "auto_popup", False, save=True)
            bridge.ai_review_store.add(_review_payload("Popup Song 2", auto_show=True))
            controller.refresh_now()
            qapp.processEvents()
            assert not controller.window.isVisible()
            assert bridge.ai_review_store.pending_popup_id is None
            assert count_events and count_events[-1] == 2
            assert controller.badge.label.text() == "✦ AI 乐评 · 2"

            # Configured popup / appearance sync via controller and window controls.
            controller.window.show()
            qapp.processEvents()
            controller.window.auto_popup_cb.setChecked(True)
            qapp.processEvents()
            assert cm.get("ai_workbench", "auto_popup") is True
            controller.window.always_on_top_cb.setChecked(False)
            qapp.processEvents()
            assert cm.get("ai_workbench", "always_on_top") is False
            assert not bool(
                controller.window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
            )
            controller.window.always_on_top_cb.setChecked(True)
            qapp.processEvents()
            assert bool(controller.window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)

            # Desktop badge checkbox syncs config, visibility and signal.
            controller.window.desktop_badge_cb.setChecked(False)
            qapp.processEvents()
            assert cm.get("ai_workbench", "desktop_badge") is False
            assert not controller.is_badge_visible()
            assert controller.window.desktop_badge_cb.isChecked() is False
            assert visibility_events and visibility_events[-1] is False
            controller.set_badge_visible(True)
            qapp.processEvents()
            assert cm.get("ai_workbench", "desktop_badge") is True
            assert controller.is_badge_visible()
            assert controller.window.desktop_badge_cb.isChecked() is True
            assert visibility_events[-1] is True

            # Debounced move/resize geometry persistence and close hides only.
            window = controller.window
            window.move(24, 36)
            window.resize(820, 560)
            qapp.processEvents()
            expected_geometry = [window.x(), window.y(), window.width(), window.height()]
            window.close()
            qapp.processEvents()
            assert not window.isVisible()
            assert cm.get("ai_workbench", "geometry") == expected_geometry

            # Palette changes apply to both window and badge.
            controller.apply_palette(THEME_PRESETS["amber_vinyl"])
            qapp.processEvents()
            assert controller.palette.id == "amber_vinyl"

            # Dispose stops timer, hides/deletes widgets and clears references.
            controller.dispose()
            assert not controller._timer.isActive()
            assert not window.isVisible()
            qapp.processEvents()
            assert controller.window is None
            assert controller.badge is None
            assert cm.get("ai_workbench", "desktop_badge") is True
        finally:
            controller.dispose()
            qapp.processEvents()


# ===========================================================================
# 4. MainWindow integration
# ===========================================================================


class TestMainWindowAiIntegration:
    def test_top_bar_super_tab_tray_actions_and_sync(self, qapp, isolated_env) -> None:
        cm = ConfigManager(path=isolated_env["config"] / "main_window_ai.json")
        env = DesktopEnvironmentInfo(
            os_name="windows" if sys.platform == "win32" else "linux",
            distro_name="TestOS",
            session_type="win32" if sys.platform == "win32" else "x11",
            desktop_env="TestOS",
            layer_shell_loaded=False,
        )
        mw = MainWindow(cm, env_info=env)
        try:
            # Top bar button placement/style/text/behavior.
            btn = mw._top_ai_btn
            assert btn.text() == "✦ AI 乐评"
            assert btn.maximumHeight() == 34
            assert btn.minimumHeight() == mw._top_community_btn.minimumHeight()
            assert btn.property("tonal") is True
            top_layout = mw._top_ai_btn.parentWidget().layout()
            assert 0 <= top_layout.indexOf(btn) < top_layout.indexOf(mw._top_community_btn)

            requested: list[bool] = []
            toggled: list[bool] = []
            mw.ai_workbench_requested.connect(lambda: requested.append(True))
            mw.ai_badge_toggled.connect(toggled.append)
            btn.click()
            qapp.processEvents()
            assert requested == [True]

            menu = mw._build_top_ai_menu()
            assert [a.text() for a in menu.actions()] == [
                "打开 AI 乐评工作台",
                "显示或隐藏桌面悬浮入口",
            ]
            menu.actions()[0].trigger()
            assert requested == [True, True]

            mw.set_ai_badge_checked(True)
            menu.actions()[1].trigger()
            qapp.processEvents()
            assert toggled == [False]
            assert cm.get("ai_workbench", "desktop_badge") is False

            # set_ai_badge_checked suppresses feedback loops and syncs both controls.
            toggled.clear()
            mw.set_ai_badge_checked(True)
            assert toggled == []
            assert mw._super_ai_badge_cb.isChecked() is True
            assert mw._tray_ai_badge_action.isChecked() is True
            assert cm.get("ai_workbench", "desktop_badge") is False

            # Super mode tab button + checkbox.
            assert mw._super_ai_open_btn.text() == "✦ 打开 AI 乐评与双语工作台"
            assert mw._super_ai_badge_cb.text() == "显示桌面悬浮入口（AI 乐评胶囊）"
            count_before = len(requested)
            mw._super_ai_open_btn.click()
            assert len(requested) == count_before + 1

            mw._super_ai_badge_cb.setChecked(False)
            qapp.processEvents()
            assert toggled and toggled[-1] is False
            assert mw._tray_ai_badge_action.isChecked() is False
            assert cm.get("ai_workbench", "desktop_badge") is False
            mw._super_ai_badge_cb.setChecked(True)
            qapp.processEvents()
            assert toggled[-1] is True
            assert mw._tray_ai_badge_action.isChecked() is True
            assert cm.get("ai_workbench", "desktop_badge") is True

            # Tray menu actions.
            assert mw._tray_ai_open_action.text() == "✦ 打开 AI 乐评工作台"
            assert mw._tray_ai_badge_action.text() == "显示 AI 桌面悬浮入口"
            assert mw._tray_ai_badge_action.isCheckable()
            count_before = len(requested)
            mw._tray_ai_open_action.trigger()
            assert len(requested) == count_before + 1
            mw._tray_ai_badge_action.trigger()
            qapp.processEvents()
            assert toggled[-1] is False
            assert mw._super_ai_badge_cb.isChecked() is False

            # Review count updates tooltip.
            mw.set_ai_review_count(5)
            assert "5" in mw._top_ai_btn.toolTip()

            # Config -> UI sync.
            cm.set("ai_workbench", "desktop_badge", False, save=True)
            mw.sync_from_config()
            assert mw._super_ai_badge_cb.isChecked() is False
            assert mw._tray_ai_badge_action.isChecked() is False
            cm.set("ai_workbench", "desktop_badge", True, save=True)
            mw.sync_from_config()
            assert mw._super_ai_badge_cb.isChecked() is True
            assert mw._tray_ai_badge_action.isChecked() is True
        finally:
            mw.prepare_for_exit()
            mw.close()
            qapp.processEvents()
            mw.deleteLater()
            qapp.processEvents()
