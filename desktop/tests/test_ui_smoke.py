"""Phase B Suite 4: UI smoke tests (MainWindow, WuxianApplication, dialogs) & offscreen visual audit."""

from __future__ import annotations

import base64
import gzip
import json
import os
import time
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QScrollArea, QVBoxLayout

from wuxian_lyric.app import WuxianApplication, _build_demo_song, _generate_demo_cover_png
from wuxian_lyric.config import ConfigManager
from wuxian_lyric.core.local_lyrics import load_local_lyrics, save_local_lyrics
from wuxian_lyric.logging_util import DailyLogManager
from wuxian_lyric.models import (
    ActiveLyricFrame,
    DesktopEnvironmentInfo,
    DisplayAreaAnchor,
    DisplayAreaConfig,
    PlaybackSnapshot,
    TrackInfo,
)
from wuxian_lyric.overlays.desktop_bar_window import DesktopBarWindow
from wuxian_lyric.overlays.dynamic_island_window import DynamicIslandWindow
from wuxian_lyric.overlays.teleprompter_window import TeleprompterWindow
from wuxian_lyric.platform import PlatformBundle
from wuxian_lyric.platform.base import AudioClimaxMeter, MediaTracker, OverlayWindowHelper
from wuxian_lyric.platform.linux_system import LinuxSystemIntegration
from wuxian_lyric.plugins.community_manager import CommunityPluginStatus
from wuxian_lyric.ui.dialogs import (
    FeedbackDialog,
    ReleaseAnnouncementDialog,
    build_feedback_payload,
    should_show_announcement,
)
from wuxian_lyric.ui.linux_welcome import LinuxWelcomeDialog, should_show_linux_welcome
from wuxian_lyric.ui.main_window import MainWindow
from wuxian_lyric.ui.theme import resolve_palette
from wuxian_lyric.version import APP_VERSION

DEFAULT_ARTIFACT_DIR = Path(
    r"C:\Users\lenovo\.gemini\antigravity\brain\bbb50b9b-1474-4e59-a912-d9129e42698f"
)


def _resolve_screenshot_dir(tmp_path: Path) -> Path:
    override = os.environ.get("WUXIAN_SCREENSHOT_DIR", "").strip()
    if override:
        p = Path(override)
        p.mkdir(parents=True, exist_ok=True)
        return p
    if DEFAULT_ARTIFACT_DIR.parent.exists():
        DEFAULT_ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
        return DEFAULT_ARTIFACT_DIR
    out = tmp_path / "screenshots"
    out.mkdir(parents=True, exist_ok=True)
    return out


class _NoOpMediaTracker(MediaTracker):
    def poll_snapshot(self) -> PlaybackSnapshot | None:
        return None

    def list_players(self) -> list[str]:
        return ["Spotify", "SPlayer-Next"]


class _NoOpOverlayHelper(OverlayWindowHelper):
    def configure_overlay_window(
        self,
        widget: Any,
        *,
        click_through: bool,
        fullscreen_layer: bool = False,
        anchor_top: bool = False,
        exclude_from_capture: bool = False,
        namespace: str = "wuxian-lyric",
    ) -> None:
        pass

    def set_click_through(self, widget: Any, enabled: bool) -> None:
        pass


class _NoOpClimaxMeter(AudioClimaxMeter):
    def sample_energy(self) -> float:
        return 0.0


def _kde_wayland_env() -> DesktopEnvironmentInfo:
    return DesktopEnvironmentInfo(
        os_name="linux",
        distro_name="Arch Linux · KDE Plasma 6",
        session_type="wayland",
        desktop_env="KDE",
        layer_shell_capable=True,
        layer_shell_loaded=True,
        gnome_wayland_limited=False,
        notes="已启用原生 Wayland wlr-layer-shell 透明穿透桥接（KDE）。",
        qpa_platform="wayland",
        layer_shell_lib_loaded=True,
        layer_shell_protocol_active=True,
    )


def _gnome_wayland_env() -> DesktopEnvironmentInfo:
    return DesktopEnvironmentInfo(
        os_name="linux",
        distro_name="Ubuntu 24.04 LTS",
        session_type="wayland",
        desktop_env="GNOME",
        layer_shell_capable=False,
        layer_shell_loaded=False,
        gnome_wayland_limited=True,
        notes="检测到 GNOME Wayland，已自动切换友好兼容模式。",
        qpa_platform="wayland",
        layer_shell_lib_loaded=True,
        layer_shell_protocol_active=False,
    )


def _pump(qapp, rounds: int = 4) -> None:
    for _ in range(rounds):
        qapp.processEvents()


# ===========================================================================
# 1. MainWindow Tests (6 tabs, Community CTAs, Feedback, DisplayAreaCard, Tray)
# ===========================================================================


class TestMainWindowSmoke:
    def test_six_tabs_community_cta_feedback_display_area_and_tray_toggles(
        self, qapp, isolated_env: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_desktop = isolated_env["root"] / "Desktop"
        fake_desktop.mkdir()
        monkeypatch.setattr("wuxian_lyric.platform.linux_system._resolve_desktop_dir", lambda: fake_desktop)
        monkeypatch.setattr("wuxian_lyric.platform.linux_system.shutil.which", lambda _name: None)

        cm = ConfigManager(path=isolated_env["config"] / "mw.json")
        sys_int = LinuxSystemIntegration(layer_shell_loaded=True)
        kde_env = _kde_wayland_env()
        monkeypatch.setattr(sys_int, "environment_info", lambda: kde_env)

        mw = MainWindow(
            cm,
            overlay_helper=_NoOpOverlayHelper(),
            system=sys_int,
            env_info=kde_env,
        )
        try:
            # 1. Exactly 6 tabs in required order
            assert mw.tabs.count() == 6
            tab_labels = [mw.tabs.tabText(i) for i in range(6)]
            assert tab_labels == ["播放", "形态与显示", "动效与字体", "词源与本地", "超级模式", "设置"]

            # 2. Tab 5 Index 0 MUST be the pinned Community Plugin card
            settings_scroll = mw.tabs.widget(5)
            assert isinstance(settings_scroll, QScrollArea)
            settings_body = settings_scroll.widget()
            assert settings_body is not None
            settings_layout = settings_body.layout()
            assert isinstance(settings_layout, QVBoxLayout)
            assert settings_layout.itemAt(0).widget() is mw._settings_comm_card

            # 3. Uninstalled vs installed Community CTA states
            assert mw._top_community_btn.text() == "✦ 下载社区插件"
            assert mw._home_comm_primary_btn.text() == "↓ 下载社区插件"
            assert mw._settings_comm_primary_btn.text() == "↓ 下载社区插件"
            assert not mw._settings_comm_uninstall_btn.isVisibleTo(mw)
            assert not mw._tray_community_action.isVisible()

            install_clicks: list[bool] = []
            open_clicks: list[bool] = []
            mw.community_install_requested.connect(lambda: install_clicks.append(True))
            mw.community_open_requested.connect(lambda: open_clicks.append(True))
            mw._top_community_btn.click()
            assert install_clicks == [True] and open_clicks == []

            mw.update_community_status(
                CommunityPluginStatus(
                    installed=True,
                    loaded=True,
                    version="1.3.1",
                    plugin_dir=isolated_env["data"] / "plugins" / "community",
                    entry_path=isolated_env["data"] / "plugins" / "community" / "community_plugin.py",
                    has_session=True,
                )
            )
            assert mw._top_community_btn.text() == "✦ 巴士乐友广场"
            assert mw._home_comm_primary_btn.text() == "✦ 打开乐友广场"
            assert mw._settings_comm_primary_btn.text() == "✦ 打开乐友广场"
            assert not mw._settings_comm_uninstall_btn.isHidden()
            assert mw._tray_community_action.isVisible()

            mw._top_community_btn.click()
            assert open_clicks == [True]

            # 4. Prominent feedback button in TopBar and Tab 0
            fb_clicks: list[bool] = []
            mw.feedback_requested.connect(lambda: fb_clicks.append(True))
            assert mw._top_feedback_btn.objectName() == "WarmFeedbackButton"
            assert mw._home_feedback_btn.objectName() == "WarmFeedbackButton"
            mw._top_feedback_btn.click()
            mw._home_feedback_btn.click()
            assert len(fb_clicks) == 2

            # 5. DisplayAreaCard signal wiring -> persists config & emits preview_requested
            previews: list[DisplayAreaConfig] = []
            settings_hits: list[bool] = []
            mw.display_area_preview_requested.connect(previews.append)
            mw.settings_changed.connect(lambda: settings_hits.append(True))

            mw.display_area_card._anchor_buttons[DisplayAreaAnchor.TOP].click()
            mw.display_area_card._preset_buttons[50].click()
            mw.display_area_card._preview_btn.click()
            _pump(qapp)

            saved_area = cm.get_display_area()
            assert saved_area.anchor == DisplayAreaAnchor.TOP
            assert saved_area.percent == 50
            assert len(previews) >= 1
            assert previews[-1].anchor == DisplayAreaAnchor.TOP
            assert previews[-1].percent == 50
            assert len(settings_hits) >= 1

            # 6. Tray menu 3-mode toggles keep modes strictly independent
            mode_signals: list[tuple[str, bool]] = []
            mw.mode_toggled.connect(lambda m, en: mode_signals.append((m, en)))

            mw._tray_mode_actions["desktop_bar"].trigger()
            mw._tray_mode_actions["dynamic_island"].trigger()
            _pump(qapp)
            assert cm.get("overlays", "teleprompter", "enabled") is True
            assert cm.get("overlays", "desktop_bar", "enabled") is True
            assert cm.get("overlays", "dynamic_island", "enabled") is True
            assert ("desktop_bar", True) in mode_signals
            assert ("dynamic_island", True) in mode_signals

            # Turning off desktop_bar leaves teleprompter & dynamic_island enabled
            mw._tray_mode_actions["desktop_bar"].trigger()
            assert cm.get("overlays", "desktop_bar", "enabled") is False
            assert cm.get("overlays", "teleprompter", "enabled") is True
            assert cm.get("overlays", "dynamic_island", "enabled") is True

            # Visual Polish #1: Monochrome vector playback buttons (zero emoji text) & clean monochrome glyphs
            assert mw._prev_btn.text() == ""
            assert mw._play_pause_btn.text() == ""
            assert mw._next_btn.text() == ""
            assert "◎" in mw.display_area_card._preview_btn.text()
            assert "⌖" not in mw.display_area_card._preview_btn.text()
        finally:
            mw.prepare_for_exit()
            mw.close()

    def test_wave2_ctrl_f_filter_compact_display_area_exit_profiles_presets_topmost_blur(
        self, qapp, isolated_env: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cm = ConfigManager(path=isolated_env["config"] / "mw_wave2.json")
        sys_int = LinuxSystemIntegration(layer_shell_loaded=True)
        kde_env = _kde_wayland_env()
        monkeypatch.setattr(sys_int, "environment_info", lambda: kde_env)

        mw = MainWindow(
            cm,
            overlay_helper=_NoOpOverlayHelper(),
            system=sys_int,
            env_info=kde_env,
        )
        try:
            mw.resize(1080, 760)
            mw.show()
            _pump(qapp)

            # 1. Compact DisplayAreaCard height <= 280px in standard mode
            mw.tabs.setCurrentIndex(1)
            _pump(qapp)
            assert mw.display_area_card.sizeHint().height() <= 280
            assert mw.display_area_card.height() <= 280

            # FocusCenterPanel stays hidden in classic_bus and appears under classic_bus_3d
            assert mw._focus_3d_panel.isHidden()
            idx_3d = mw._tp_art_style_combo.findData("classic_bus_3d")
            assert idx_3d >= 0
            mw._tp_art_style_combo.setCurrentIndex(idx_3d)
            _pump(qapp)
            assert not mw._focus_3d_panel.isHidden()
            focus_previews: list[tuple[dict, bool]] = []
            mw.focus_area_preview_requested.connect(lambda area, avoid: focus_previews.append((area, avoid)))
            mw._focus_3d_panel._enabled_cb.setChecked(True)
            mw._focus_3d_panel._avoid_cb.setChecked(False)
            mw._focus_3d_panel._preset((0.08, 0.22, 0.44, 0.78))
            _pump(qapp)
            assert cm.get("overlays", "teleprompter", "focus_3d_enabled") is True
            assert cm.get("overlays", "teleprompter", "focus_3d_avoid") is False
            assert cm.get("overlays", "teleprompter", "focus_3d_area")["left"] == pytest.approx(0.08, abs=1e-3)
            assert len(focus_previews) >= 1
            # Switch back to classic_bus before remaining filter checks
            mw._tp_art_style_combo.setCurrentIndex(mw._tp_art_style_combo.findData("classic_bus"))
            _pump(qapp)
            assert mw._focus_3d_panel.isHidden()

            # 2. Ctrl+F current-page live filter hides non-matching cards & auto-clears on tab switch
            tab1_scroll = mw.tabs.widget(1)
            assert isinstance(tab1_scroll, QScrollArea)
            tab1_lay = tab1_scroll.widget().layout()
            tab1_cards = [tab1_lay.itemAt(i).widget() for i in range(tab1_lay.count()) if tab1_lay.itemAt(i).widget() is not None]

            mw._settings_filter.setText("灵动岛")
            _pump(qapp)
            hidden_count = sum(1 for w in tab1_cards if w.isHidden())
            visible_count = sum(1 for w in tab1_cards if not w.isHidden())
            assert hidden_count >= 1 and visible_count >= 1

            # Switching tab clears filter and restores every card's visibility
            mw.tabs.setCurrentIndex(2)
            _pump(qapp)
            assert mw._settings_filter.text() == ""
            assert all(not w.isHidden() for w in tab1_cards)

            # 3. Per-effect exit_profiles save & recall when switching exit styles
            blur_idx = mw._exit_combo.findData("blur_decay")
            fade_idx = mw._exit_combo.findData("fade")
            assert blur_idx >= 0 and fade_idx >= 0
            mw._exit_combo.setCurrentIndex(blur_idx)
            mw._fade_ms_spin.setValue(1320)
            mw._exit_flavor_slider.setValue(82)
            _pump(qapp)
            profiles = cm.get("overlays", "teleprompter", "exit_profiles")
            assert profiles["blur_decay"]["fade_ms"] == 1320
            assert profiles["blur_decay"]["flavor"] == pytest.approx(0.82, abs=1e-3)

            mw._exit_combo.setCurrentIndex(fade_idx)
            mw._fade_ms_spin.setValue(640)
            mw._exit_flavor_slider.setValue(35)
            _pump(qapp)

            mw._exit_combo.setCurrentIndex(blur_idx)
            _pump(qapp)
            assert mw._fade_ms_spin.value() == 1320
            assert mw._tp_fade_ms_spin.value() == 1320
            assert mw._exit_flavor_slider.value() == 82

            # Tab 1 exposes 退场时间 (synced bidirectionally with Tab 2) and NO 同屏句数 control;
            # fade_ms accepts free arbitrary values (0 ms instant, ultra-short 50 ms, and long 18000 ms > slider cap).
            assert not hasattr(mw, "_tp_visible_count_spin")
            mw._tp_fade_ms_spin.setValue(960)
            _pump(qapp)
            assert mw._fade_ms_spin.value() == 960
            assert mw._fade_ms_slider.value() == 960
            assert cm.get("overlays", "teleprompter", "fade_ms") == 960
            assert cm.get("overlays", "teleprompter", "exit_profiles")["blur_decay"]["fade_ms"] == 960

            # Free input above slider max (18000 ms) & instant (0 ms) must NOT clamp to 120..2500 or slider cap!
            mw._tp_fade_ms_spin.setValue(18000)
            _pump(qapp)
            assert mw._fade_ms_spin.value() == 18000
            assert mw._fade_ms_slider.value() == 10000
            assert cm.get("overlays", "teleprompter", "fade_ms") == 18000
            assert cm.get("overlays", "teleprompter", "exit_profiles")["blur_decay"]["fade_ms"] == 18000

            mw._fade_ms_spin.setValue(0)
            _pump(qapp)
            assert mw._tp_fade_ms_spin.value() == 0
            assert mw._fade_ms_slider.value() == 0
            assert cm.get("overlays", "teleprompter", "fade_ms") == 0

            # Desktop Bar & Dynamic Island follow_art_font toggles default False and operate independently.

            assert cm.get("overlays", "desktop_bar", "follow_art_font") is False
            assert cm.get("overlays", "dynamic_island", "follow_art_font") is False
            assert mw._bar_follow_art_font_cb.isChecked() is False
            assert mw._isl_follow_art_font_cb.isChecked() is False
            mw._bar_follow_art_font_cb.setChecked(True)
            _pump(qapp)
            assert cm.get("overlays", "desktop_bar", "follow_art_font") is True
            assert cm.get("overlays", "dynamic_island", "follow_art_font") is False

            # 4. Style preset switching applies colors & updates active_style_preset
            cmd_idx = mw._tp_style_preset_combo.findData("指令")
            assert cmd_idx >= 0
            mw._tp_style_preset_combo.setCurrentIndex(cmd_idx)
            _pump(qapp)
            assert cm.get("overlays", "teleprompter", "active_style_preset") == "指令"
            assert cm.get("overlays", "teleprompter", "text_color").lower() == "#00ffff"

            # 5. panel_topmost signal & wallpaper_blur cached rendering
            topmost_events: list[bool] = []
            mw.panel_topmost_changed.connect(topmost_events.append)
            mw._panel_topmost_cb.setChecked(True)
            _pump(qapp)
            assert topmost_events == [True]
            assert cm.get("general", "panel_topmost") is True

            mw._wp_blur_spin.setValue(45)
            _pump(qapp)
            assert cm.get("theme", "wallpaper_blur") == 45
            assert mw._wallpaper_blur == 45
            assert not mw.grab().isNull()

            # 6. P1-02: MainWindow.set_current_lyric_lines feeds active lyrics into TypographyHierarchyDialog
            from wuxian_lyric.ui import art_dialogs as art_mod

            captured_rows: list[str] = []

            def _fake_exec(self_dlg) -> int:
                for r in range(self_dlg._table.rowCount()):
                    it = self_dlg._table.item(r, 1)
                    if it is not None:
                        captured_rows.append(it.text())
                return 0

            monkeypatch.setattr(art_mod.TypographyHierarchyDialog, "exec", _fake_exec)
            mw.set_current_lyric_lines([(0, "第一句原词"), (1, "第二句原词")])
            mw._open_typography_hierarchy_dialog()
            assert captured_rows == ["第一句原词", "第二句原词"]
        finally:
            mw.prepare_for_exit()
            mw.close()

    def test_wave2_art_dialogs_instantiation_and_roundtrip(
        self, qapp, isolated_env: dict[str, Path]
    ) -> None:
        from wuxian_lyric.ui.art_dialogs import (
            AudioEmphasisDialog,
            RandomScopeDialog,
            SingleSongDiyDialog,
            TypographyHierarchyDialog,
        )

        cm = ConfigManager(path=isolated_env["config"] / "art_dialogs.json")
        pal = resolve_palette(cm)
        track = TrackInfo(
            title="八芒星夜行诗",
            artist="无限歌词",
            duration_ms=210000,
            source_platform="netease",
            track_id="octagram-01",
        )

        # 1. TypographyHierarchyDialog round-trip + P2-03 single seed reroll + P1-09 lifecycle + P1-02 dict/scalar preservation
        cm.set(
            "overlays",
            "teleprompter",
            "line_size_overrides",
            {track.identity_key: {"0": {"min_pt": 22, "max_pt": 34}, "1": 28, "99": [19, 31]}},
        )
        typo_dlg = TypographyHierarchyDialog(
            cm,
            pal,
            current_track_key=track.identity_key,
            lyric_lines=[(0, "第一行测试歌词"), (1, "第二行测试歌词")],
        )
        try:
            assert typo_dlg.testAttribute(Qt.WidgetAttribute.WA_DeleteOnClose) is False
            assert typo_dlg._table.item(0, 2).text() == "22"
            assert typo_dlg._table.item(0, 3).text() == "34"
            assert typo_dlg._table.item(1, 2).text() == "28"
            assert typo_dlg._table.item(1, 3).text() == "28"
            applied: list[bool] = []
            rerolls: list[bool] = []
            typo_dlg.settings_applied.connect(lambda: applied.append(True))
            typo_dlg.reroll_requested.connect(lambda: rerolls.append(True))

            typo_dlg._line_on.setChecked(True)
            typo_dlg._line_mode.setCurrentIndex(typo_dlg._line_mode.findData("absolute"))
            typo_dlg._line_dist.setCurrentIndex(typo_dlg._line_dist.findData("center"))
            typo_dlg._line_lo.setValue(22)
            typo_dlg._line_hi.setValue(48)
            typo_dlg._char_on.setChecked(True)
            typo_dlg._char_scope.setCurrentIndex(typo_dlg._char_scope.findData("relative"))
            typo_dlg._char_delta.setValue(35)
            typo_dlg._char_mode.setCurrentIndex(typo_dlg._char_mode.findData("wave"))
            typo_dlg._char_avoid.setChecked(False)

            seed_before = int(cm.get("overlays", "teleprompter", "typography_seed") or 0)
            typo_dlg._trigger_reroll()
            seed_after_reroll = int(cm.get("overlays", "teleprompter", "typography_seed") or 0)
            expected_seed = (seed_before + 1) & 0x7FFFFFFF
            if expected_seed == 0:
                expected_seed = 1
            assert seed_after_reroll == expected_seed
            # P2-03: reroll writes one deterministic seed and emits settings_applied without double-bumping via reroll_requested
            assert rerolls == []
            assert applied == [True]

            typo_dlg._save_and_accept()
            assert applied == [True, True] and rerolls == []
            assert cm.get("overlays", "teleprompter", "typography_seed") == seed_after_reroll
            assert cm.get("overlays", "teleprompter", "line_size_enabled") is True
            assert cm.get("overlays", "teleprompter", "line_size_mode") == "absolute"
            assert cm.get("overlays", "teleprompter", "line_size_min_pt") == 22
            assert cm.get("overlays", "teleprompter", "line_size_max_pt") == 48
            assert cm.get("overlays", "teleprompter", "char_size_scope") == "relative"
            assert cm.get("overlays", "teleprompter", "char_size_delta_pct") == 35
            assert cm.get("overlays", "teleprompter", "char_size_mode") == "wave"
            assert cm.get("overlays", "teleprompter", "char_avoid_adjacent_equal") is False
        finally:
            typo_dlg.close()
            typo_dlg.deleteLater()
        # Unshown line index 99 must remain preserved after saving table (P1-02)
        saved_ov = cm.get("overlays", "teleprompter", "line_size_overrides", default={}).get(track.identity_key, {})
        assert saved_ov.get("99") == [19, 31]

        # 2. RandomScopeDialog round-trip + P1-06 explicit random_font_scope + P1-09 lifecycle
        rand_dlg = RandomScopeDialog(cm, pal)
        try:
            assert rand_dlg.testAttribute(Qt.WidgetAttribute.WA_DeleteOnClose) is False
            r_applied: list[bool] = []
            rand_dlg.settings_applied.connect(lambda: r_applied.append(True))
            rand_dlg._color_scope.setCurrentIndex(rand_dlg._color_scope.findData("hue_band"))
            rand_dlg._hue_base.setValue(180)
            rand_dlg._hue_span.setValue(30)
            rand_dlg._font_scope.setCurrentIndex(1)
            if rand_dlg._font_list.count() > 0:
                rand_dlg._font_list.item(0).setCheckState(Qt.CheckState.Checked)
            rand_dlg._save_and_accept()

            assert r_applied == [True]
            rc = cm.get("theme", "random_color_config")
            assert rc["scope"] == "hue_band" and rc["hue_base"] == 180 and rc["hue_span"] == 30
            assert cm.get("font_library", "random_font_scope") == "picked"
            picked_saved = cm.get("font_library", "random_font_families")
            if rand_dlg._font_list.count() > 0:
                assert len(picked_saved) == 1

            # Switching back to "all" persists scope="all" WITHOUT wiping user's checked font pool
            rand_dlg._font_scope.setCurrentIndex(0)
            rand_dlg._save_and_accept()
            assert cm.get("font_library", "random_font_scope") == "all"
            assert cm.get("font_library", "random_font_families") == picked_saved
        finally:
            rand_dlg.close()
            rand_dlg.deleteLater()

        # 3. AudioEmphasisDialog gap enforcement + round-trip + P1-09 lifecycle
        audio_dlg = AudioEmphasisDialog(cm, pal)
        try:
            assert audio_dlg.testAttribute(Qt.WidgetAttribute.WA_DeleteOnClose) is False
            a_applied: list[bool] = []
            audio_dlg.settings_applied.connect(lambda: a_applied.append(True))
            audio_dlg._trigger_spin.setValue(75)
            audio_dlg._full_spin.setValue(78)  # must auto-enforce >= trigger + 10 = 85
            assert audio_dlg._full_spin.value() == 85
            audio_dlg._delta_spin.setValue(22)
            audio_dlg._save_and_accept()

            assert a_applied == [True]
            assert cm.get("overlays", "teleprompter", "audio_emphasis_trigger_pct") == 75
            assert cm.get("overlays", "teleprompter", "audio_emphasis_full_pct") == 85
            assert cm.get("overlays", "teleprompter", "audio_emphasis_min_delta_pct") == 22
        finally:
            audio_dlg.close()
            audio_dlg.deleteLater()

        # 4. SingleSongDiyDialog save, delete, 5s undo, P1-08 restore-all deletes entry, P1-09 lifecycle
        diy_dlg = SingleSongDiyDialog(cm, pal, current_track=track)
        try:
            assert diy_dlg.testAttribute(Qt.WidgetAttribute.WA_DeleteOnClose) is False
            assert diy_dlg._target_lbl.wordWrap() is True
            diy_hits: list[bool] = []
            diy_dlg.diy_changed.connect(lambda: diy_hits.append(True))
            diy_dlg._bold_cb.setChecked(True)
            diy_dlg._text_color = "#FFD86B"
            diy_dlg._color_overridden = True
            diy_dlg._entrance_combo.setCurrentIndex(diy_dlg._entrance_combo.findData("bounce"))
            diy_dlg._on_save_current()

            saved_style = cm.get_song_style(track.identity_key)
            assert saved_style["text_color"] == "#FFD86B"
            assert saved_style["font_bold"] is True
            assert saved_style["entrance_style"] == "bounce"
            assert len(diy_hits) >= 1

            # Delete -> undo toast appears & entry removed
            assert diy_dlg._song_list.count() == 1
            diy_dlg._song_list.item(0).setSelected(True)
            diy_dlg._on_delete_selected()
            assert cm.get_song_style(track.identity_key) == {}
            assert not diy_dlg._undo_bar.isHidden()

            # Undo restores saved entry cleanly
            diy_dlg._perform_undo()
            assert cm.get_song_style(track.identity_key)["text_color"] == "#FFD86B"
            assert diy_dlg._undo_bar.isHidden()

            # P1-08: restoring every section to global deletes the song_styles entry on save!
            diy_dlg._reset_font_to_global()
            diy_dlg._reset_color_to_global()
            diy_dlg._reset_edges_to_global()
            diy_dlg._reset_motion_to_global()
            diy_dlg._on_save_current()
            assert cm.get_song_style(track.identity_key) == {}
        finally:
            diy_dlg.close()

    def test_slice91_tab0_player_and_lyric_source_bidirectional_sync(
        self, qapp, isolated_env: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cm = ConfigManager(path=isolated_env["config"] / "mw_slice91.json")
        sys_int = LinuxSystemIntegration(layer_shell_loaded=True)
        kde_env = _kde_wayland_env()
        monkeypatch.setattr(sys_int, "environment_info", lambda: kde_env)

        mw = MainWindow(cm, overlay_helper=_NoOpOverlayHelper(), system=sys_int, env_info=kde_env)
        try:
            lyric_cfg_hits: list[bool] = []
            refetch_hits: list[bool] = []
            mw.lyric_config_changed.connect(lambda: lyric_cfg_hits.append(True))
            mw.refetch_lyrics_requested.connect(lambda: refetch_hits.append(True))

            # 1. Tab 0 player combo <-> Tab 4 mode_preference bidirectional sync
            mw._home_player_combo.setCurrentIndex(mw._home_player_combo.findData("splayer"))
            _pump(qapp)
            assert cm.get("general", "selected_player") == "splayer"
            assert mw._mode_pref_combo.currentData() == "super"

            mw._mode_pref_combo.setCurrentIndex(mw._mode_pref_combo.findData("normal"))
            _pump(qapp)
            assert cm.get("general", "selected_player") == "generic_music"
            assert mw._home_player_combo.currentData() == "generic_music"

            mw._home_player_combo.setCurrentIndex(mw._home_player_combo.findData("netease"))
            _pump(qapp)
            assert cm.get("general", "selected_player") == "netease"
            assert mw._mode_pref_combo.currentData() == "normal"

            # 2. Tab 0 lyric source & mixed checkbox <-> Tab 3 combos bidirectional sync
            mw._home_lyric_source_combo.setCurrentIndex(mw._home_lyric_source_combo.findData("qq"))
            mw._home_mixed_source_cb.setChecked(False)
            _pump(qapp)
            assert cm.get("lyrics", "single_provider") == "qq"
            assert cm.get("lyrics", "provider_mode") == "single"
            assert mw._single_provider_combo.currentData() == "qq"
            assert mw._provider_mode_combo.currentData() == "single"
            assert len(lyric_cfg_hits) >= 1

            mw._provider_mode_combo.setCurrentIndex(mw._provider_mode_combo.findData("mixed"))
            mw._single_provider_combo.setCurrentIndex(mw._single_provider_combo.findData("kugou"))
            _pump(qapp)
            assert mw._home_mixed_source_cb.isChecked() is True
            assert mw._home_lyric_source_combo.currentData() == "kugou"

            # 3. Priority button jumps to Tab 3; Refetch button emits refetch_lyrics_requested
            mw.tabs.setCurrentIndex(0)
            mw._home_priority_btn.click()
            assert mw.tabs.currentIndex() == 3

            mw._home_refetch_lyric_btn.click()
            assert refetch_hits == [True]

            # 4. P1-06: locked netease -> Tab 4 switch to "super" promotes Tab 0 to "splayer";
            #    Tab 4 switch back to "auto" releases Tab 0 back to "generic_music"!
            mw._home_player_combo.setCurrentIndex(mw._home_player_combo.findData("netease"))
            _pump(qapp)
            assert cm.get("general", "selected_player") == "netease"

            mw._mode_pref_combo.setCurrentIndex(mw._mode_pref_combo.findData("super"))
            _pump(qapp)
            assert cm.get("general", "selected_player") == "splayer"
            assert mw._home_player_combo.currentData() == "splayer"

            mw._mode_pref_combo.setCurrentIndex(mw._mode_pref_combo.findData("auto"))
            _pump(qapp)
            assert cm.get("general", "selected_player") == "generic_music"
            assert mw._home_player_combo.currentData() == "generic_music"

            # 5. P2-05: Font preset omitting compact-overlay font sizes preserves custom bar/island sizes!
            cm.set("overlays", "desktop_bar", "follow_art_font", True, save=False)
            cm.set("overlays", "desktop_bar", "font_size", 33, save=False)
            cm.set("overlays", "dynamic_island", "follow_art_font", True, save=False)
            cm.set("overlays", "dynamic_island", "font_size", 21, save=False)
            cm.set(
                "font_library",
                "presets",
                {"水墨风": {"font_family": "Microsoft YaHei", "base_font_size": 60, "letter_spacing": 12}},
                save=True,
            )
            mw.refresh_font_library_view()
            idx_preset = mw._font_preset_combo.findData("水墨风")
            assert idx_preset >= 0
            mw._font_preset_combo.setCurrentIndex(idx_preset)
            _pump(qapp)
            assert cm.get("overlays", "desktop_bar", "font_size") == 33
            assert cm.get("overlays", "dynamic_island", "font_size") == 21
            assert cm.get("overlays", "desktop_bar", "font_family") == "Microsoft YaHei"
            assert cm.get("overlays", "dynamic_island", "font_family") == "Microsoft YaHei"
        finally:
            mw.prepare_for_exit()
            mw.close()


# ===========================================================================
# 2. WuxianApplication Startup with Zero Community HTTP Calls
# ===========================================================================


class TestWuxianApplicationStartup:
    def test_startup_zero_community_http_calls_and_demo_dispatch(
        self, qapp, isolated_env: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        http_spy = MagicMock(side_effect=AssertionError("ZERO HTTP calls allowed during startup!"))
        monkeypatch.setattr("wuxian_lyric.network.request_with_proxy_fallback", http_spy)
        monkeypatch.setattr("wuxian_lyric.plugins.community_manager.request_with_proxy_fallback", http_spy)

        cm = ConfigManager(path=isolated_env["config"] / "app.json")
        cm.set("overlays", "teleprompter", "enabled", True)
        cm.set("overlays", "desktop_bar", "enabled", True)
        cm.set("overlays", "dynamic_island", "enabled", True)

        sys_int = LinuxSystemIntegration(layer_shell_loaded=True)
        kde_env = _kde_wayland_env()
        monkeypatch.setattr(sys_int, "environment_info", lambda: kde_env)
        bundle = PlatformBundle(
            media_tracker=_NoOpMediaTracker(),
            overlay_helper=_NoOpOverlayHelper(),
            system=sys_int,
            climax_meter=_NoOpClimaxMeter(),
            env_info=kde_env,
        )

        app_ctrl = WuxianApplication(
            config=cm,
            logger=DailyLogManager(logs_dir=isolated_env["data"] / "logs"),
            platform_bundle=bundle,
            demo_mode=True,
            show_startup_dialogs=False,
            start_workers=True,
        )
        try:
            app_ctrl._on_render_tick()
            _pump(qapp, rounds=5)

            assert http_spy.call_count == 0
            assert app_ctrl.community_manager.is_installed() is False
            assert app_ctrl._render_timer.timerType() == Qt.TimerType.PreciseTimer
            assert app_ctrl.current_track().is_valid is True
            assert len(app_ctrl.current_cover_bytes()) > 0
            assert app_ctrl.overlay_manager.enabled_modes == frozenset(
                {"teleprompter", "desktop_bar", "dynamic_island"}
            )
            assert app_ctrl.main_window._top_community_btn.text() == "✦ 下载社区插件"

            # P1-06 + P1-01: random_palette_per_song writes text_color/glow_color/palette strictly on Teleprompter
            # so global text_color NEVER shadows random color, and Desktop Bar / Dynamic Island stay untouched!
            cm.set("overlays", "teleprompter", "text_color", "#112233", save=False)
            cm.set("overlays", "teleprompter", "glow_color", "#112233", save=False)
            cm.set("theme", "random_palette_per_song", True, save=False)
            cm.set("theme", "random_color_scope", "vivid", save=True)
            bar_pal_before = app_ctrl.overlay_manager.desktop_bar._palette
            ov = app_ctrl._recompute_track_visual_override(reroll_random=True)
            assert ov is not None
            assert ov.get("text_color") and ov["text_color"] != "#112233"
            assert ov.get("glow_color") and ov["glow_color"] != "#112233"
            assert ov.get("palette") is not None
            assert app_ctrl.overlay_manager.teleprompter._text_color == ov["text_color"]
            assert app_ctrl.overlay_manager.desktop_bar._palette == bar_pal_before

            # P0-04 & P2-01: Track-bound LyricEditor restore/save isolation & offset-only no-LRC creation
            song_a = TrackInfo(title="Song Alpha", artist="Artist A", duration_ms=180000, source_platform="netease", track_id="a1")
            song_b = TrackInfo(title="Song Beta", artist="Artist B", duration_ms=190000, source_platform="netease", track_id="b2")
            save_local_lyrics(song_a, "[00:01.00]Manual Alpha\n")
            save_local_lyrics(song_b, "[00:01.00]Manual Beta\n")
            cm.set_track_offset_ms(song_a.identity_key, 500)
            cm.set_track_offset_ms(song_b.identity_key, -700)

            captured_callbacks: dict[str, Any] = {}

            class _FakeEditor:
                def __init__(self, **kwargs: Any) -> None:
                    captured_callbacks.update(kwargs)

                def exec(self) -> int:
                    return 0

            monkeypatch.setattr("wuxian_lyric.app.LyricEditorDialog", _FakeEditor)

            # Active track is Song A when editor opens
            with app_ctrl._state_lock:
                app_ctrl._current_snapshot = PlaybackSnapshot(track=song_a, position_ms=1000, is_playing=True)
                app_ctrl._current_track_key = song_a.identity_key
            app_ctrl.open_lyric_editor()

            # Switch active playback to Song B BEFORE user clicks Restore Online in Song A's editor!
            with app_ctrl._state_lock:
                app_ctrl._current_snapshot = PlaybackSnapshot(track=song_b, position_ms=2000, is_playing=True)
                app_ctrl._current_track_key = song_b.identity_key

            captured_callbacks["on_restore_online"]()
            # Song A's manual override & offset are cleared, while Song B is 100% UNTOUCHED!
            assert load_local_lyrics(song_a) is None
            assert cm.get_track_offset_ms(song_a.identity_key) == 0
            song_b_loaded = load_local_lyrics(song_b)
            assert song_b_loaded is not None and song_b_loaded.lines[0].text == "Manual Beta"
            assert cm.get_track_offset_ms(song_b.identity_key) == -700

            # P2-01: Offset-only edit (lyric_changed=False) updates offset WITHOUT creating a manual LRC file
            song_c = TrackInfo(title="Song Gamma", artist="Artist C", duration_ms=200000, source_platform="netease", track_id="c3")
            assert load_local_lyrics(song_c) is None
            assert app_ctrl.save_manual_lyrics_for_track(song_c, "[00:01.00]Online lyric", 1200, lyric_changed=False) is True
            assert cm.get_track_offset_ms(song_c.identity_key) == 1200
            assert load_local_lyrics(song_c) is None

            # P1-R3: Stale queued _on_playback_cleared(old_gen) MUST NOT wipe a newly active Song B!
            with app_ctrl._state_lock:
                stale_gen = app_ctrl._playback_gen
                app_ctrl._playback_gen += 1
                app_ctrl._current_snapshot = PlaybackSnapshot(track=song_b, position_ms=3000, is_playing=True)
                app_ctrl._current_track_key = song_b.identity_key
            app_ctrl._playback_active_on_overlays = True
            clear_spy = MagicMock(wraps=app_ctrl._clear_playback_surfaces)
            monkeypatch.setattr(app_ctrl, "_clear_playback_surfaces", clear_spy)

            app_ctrl._on_playback_cleared(stale_gen)
            assert clear_spy.call_count == 0
            assert app_ctrl.current_track().identity_key == song_b.identity_key

            # Legitimate clear with matching current gen and None snapshot DOES clear surfaces
            with app_ctrl._state_lock:
                app_ctrl._current_snapshot = None
                app_ctrl._playback_gen += 1
                cur_gen = app_ctrl._playback_gen
            app_ctrl._on_playback_cleared(cur_gen)
            assert clear_spy.call_count == 1
        finally:
            app_ctrl.shutdown()
            _pump(qapp)

    def test_slice89_and_91_app_fast_lines_splayer_strict_lock_and_graceful_fade(
        self, qapp, isolated_env: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from wuxian_lyric.models import LyricLine, ParsedLyric

        class _BrowserVideoTracker(MediaTracker):
            def __init__(self) -> None:
                self.filter_history: list[str] = []
                self.poll_calls: int = 0

            def set_player_filter(self, selected_player: str = "generic_music") -> None:
                self.filter_history.append(selected_player)

            def poll_snapshot(self) -> PlaybackSnapshot | None:
                self.poll_calls += 1
                return PlaybackSnapshot(
                    track=TrackInfo(
                        title="Bilibili Video",
                        artist="Browser",
                        player_name="Microsoft Edge",
                        player_id="msedge.exe",
                        source_platform="smtc",
                    ),
                    position_ms=5000,
                    is_playing=True,
                    sampled_monotonic=time.monotonic(),
                    source_backend="smtc",
                )

            def list_players(self) -> list[str]:
                return []

        cm = ConfigManager(path=isolated_env["config"] / "app_slice89_91.json")
        cm.set("overlays", "teleprompter", "enabled", True, save=False)
        cm.set("overlays", "teleprompter", "min_stay_ms", 1752, save=False)
        cm.set("overlays", "desktop_bar", "enabled", True, save=False)
        cm.set("general", "selected_player", "splayer", save=True)

        tracker = _BrowserVideoTracker()
        sys_int = LinuxSystemIntegration(layer_shell_loaded=True)
        kde_env = _kde_wayland_env()
        monkeypatch.setattr(sys_int, "environment_info", lambda: kde_env)
        bundle = PlatformBundle(
            media_tracker=tracker,
            overlay_helper=_NoOpOverlayHelper(),
            system=sys_int,
            climax_meter=_NoOpClimaxMeter(),
            env_info=kde_env,
        )

        app_ctrl = WuxianApplication(
            config=cm,
            logger=DailyLogManager(logs_dir=isolated_env["data"] / "logs"),
            platform_bundle=bundle,
            demo_mode=False,
            show_startup_dialogs=False,
            start_workers=False,
        )
        try:
            # 1. clock_engine MUST keep min_stay_ms == 0 even when teleprompter.min_stay_ms == 1752!
            assert app_ctrl.clock_engine.min_stay_ms == 0
            assert "splayer" in tracker.filter_history

            # 2. Strict splayer lock: _poll_live_media() NEVER falls back to media_tracker browser video!
            monkeypatch.setattr(app_ctrl.splayer_bridge, "get_atomic_state", lambda: (None, None, 0))
            app_ctrl._poll_live_media(time.monotonic(), poll_players=False)
            assert app_ctrl.current_track().is_valid is False
            assert tracker.poll_calls == 0

            # 3. Fast 400ms consecutive lines NEVER skip any line during _on_render_tick()!
            fast_track = TrackInfo(
                title="Fast Song",
                artist="Tempo",
                duration_ms=120000,
                player_name="SPlayer",
                player_id="splayer",
                source_platform="splayer",
                track_id="fast-400",
            )
            fast_lyric = ParsedLyric(
                lines=[
                    LyricLine(0, 400, "第一句极速"),
                    LyricLine(400, 800, "第二句极速"),
                    LyricLine(800, 1200, "第三句极速"),
                ],
                has_translation=False,
                source_track_id=fast_track.identity_key,
            )
            with app_ctrl._state_lock:
                app_ctrl._current_lyric = fast_lyric
                app_ctrl._current_track_key = fast_track.identity_key
                app_ctrl._lyric_revision = 1
            seen_indices: list[int] = []
            for pos_ms in (100, 500, 900):
                with app_ctrl._state_lock:
                    app_ctrl._current_snapshot = PlaybackSnapshot(
                        track=fast_track,
                        position_ms=pos_ms,
                        is_playing=True,
                        sampled_monotonic=time.monotonic(),
                        super_mode=True,
                        source_backend="splayer",
                    )
                app_ctrl._on_render_tick()
                _pump(qapp, rounds=2)
                tp = app_ctrl.overlay_manager.teleprompter
                assert tp is not None and tp._last_frame is not None
                seen_indices.append(tp._last_frame.line_index)
            assert seen_indices == [0, 1, 2]

            # 4. Manual pause & playback clear trigger graceful fade-out (NOT instant pop-off!)
            tp = app_ctrl.overlay_manager.teleprompter
            bar = app_ctrl.overlay_manager.desktop_bar
            assert tp is not None and bar is not None
            assert tp.isVisible() and bar.isVisible()

            app_ctrl.set_manual_output_paused(True)
            assert tp.is_fading_out is True and bar.is_fading_out is True

            # Resume, then _clear_playback_surfaces triggers graceful fade-out
            app_ctrl.set_manual_output_paused(False)
            app_ctrl._on_render_tick()
            _pump(qapp, rounds=2)
            assert tp.isVisible() and not tp.is_fading_out

            app_ctrl._clear_playback_surfaces()
            assert tp.is_fading_out is True and bar.is_fading_out is True
        finally:
            app_ctrl.shutdown()
            _pump(qapp)

    def test_audit102_p1_04_p1_06_hot_switch_race_guard_and_normal_mode_excludes_splayer(
        self, qapp, isolated_env: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cm = ConfigManager(path=isolated_env["config"] / "app_audit102.json")
        cm.set("general", "selected_player", "generic_music", save=False)
        cm.set("general", "mode_preference", "auto", save=True)

        holder: dict[str, Any] = {"app": None, "switch_mid_poll": False}

        class _RaceTracker(MediaTracker):
            def set_player_filter(self, selected_player: str = "generic_music") -> None:
                pass

            def poll_snapshot(self) -> PlaybackSnapshot | None:
                if holder["switch_mid_poll"] and holder["app"] is not None:
                    # Simulate user hot-switching selected_player while this poll is in flight!
                    holder["switch_mid_poll"] = False
                    cm.set("general", "selected_player", "qq", save=True)
                    holder["app"].on_settings_changed()
                return PlaybackSnapshot(
                    track=TrackInfo(
                        title="Stale NetEase Song",
                        artist="Old Player",
                        player_name="NetEase",
                        player_id="cloudmusic.exe",
                        source_platform="netease",
                        track_id="stale-ne-1",
                    ),
                    position_ms=3000,
                    is_playing=True,
                    sampled_monotonic=time.monotonic(),
                    source_backend="smtc",
                )

            def list_players(self) -> list[str]:
                return []

        sys_int = LinuxSystemIntegration(layer_shell_loaded=True)
        kde_env = _kde_wayland_env()
        monkeypatch.setattr(sys_int, "environment_info", lambda: kde_env)
        bundle = PlatformBundle(
            media_tracker=_RaceTracker(),
            overlay_helper=_NoOpOverlayHelper(),
            system=sys_int,
            climax_meter=_NoOpClimaxMeter(),
            env_info=kde_env,
        )
        app_ctrl = WuxianApplication(
            config=cm,
            logger=DailyLogManager(logs_dir=isolated_env["data"] / "logs"),
            platform_bundle=bundle,
            demo_mode=False,
            show_startup_dialogs=False,
            start_workers=False,
        )
        holder["app"] = app_ctrl
        try:
            # 1. P1-04: stale in-flight poll result after hot-switching selected_player is discarded via _player_selection_gen!
            fetch_spy = MagicMock()
            monkeypatch.setattr(app_ctrl, "_schedule_lyric_fetch", fetch_spy)
            monkeypatch.setattr(app_ctrl.splayer_bridge, "get_atomic_state", lambda: (None, None, 0))
            holder["switch_mid_poll"] = True
            app_ctrl._poll_live_media(time.monotonic(), poll_players=False)
            assert app_ctrl.current_track().is_valid is False
            assert fetch_spy.call_count == 0

            # 2. P1-06: mode_preference="normal" strictly excludes SPlayerBridge even under generic_music!
            cm.set("general", "selected_player", "generic_music", save=False)
            cm.set("general", "mode_preference", "normal", save=True)
            app_ctrl.on_settings_changed()

            splayer_snap = PlaybackSnapshot(
                track=TrackInfo(
                    title="SPlayer Track",
                    artist="SP",
                    player_name="SPlayer",
                    player_id="splayer",
                    source_platform="splayer",
                    track_id="sp-1",
                ),
                position_ms=2000,
                is_playing=True,
                sampled_monotonic=time.monotonic(),
                super_mode=True,
                source_backend="splayer",
            )
            monkeypatch.setattr(app_ctrl.splayer_bridge, "get_atomic_state", lambda: (splayer_snap, None, 1))
            monkeypatch.setattr(app_ctrl.platform.media_tracker, "poll_snapshot", lambda: None)
            app_ctrl._poll_live_media(time.monotonic(), poll_players=False)
            assert app_ctrl.current_track().is_valid is False

            # 3. P1-04 residual: hot-switching selected_player (generic_music -> netease) while a lyric fetch
            #    is in-flight for the continuing NetEase track re-schedules _schedule_lyric_fetch under the new sel_gen!
            cm.set("general", "selected_player", "generic_music", save=False)
            cm.set("general", "mode_preference", "auto", save=True)
            app_ctrl.on_settings_changed()

            ne_track = TrackInfo(
                title="Continuing NetEase Song",
                artist="NE Artist",
                duration_ms=200000,
                player_name="NetEase Cloud Music",
                player_id="cloudmusic.exe",
                source_platform="netease",
                track_id="ne-cont-1",
            )
            ne_snap = PlaybackSnapshot(
                track=ne_track,
                position_ms=4000,
                is_playing=True,
                sampled_monotonic=time.monotonic(),
                source_backend="smtc",
            )
            resumed_fetches: list[tuple[str, int]] = []

            def _capture_reschedule(snap_arg: PlaybackSnapshot, *args: Any, **kwargs: Any) -> None:
                resumed_fetches.append((snap_arg.track.identity_key, app_ctrl._player_selection_gen))

            monkeypatch.setattr(app_ctrl, "_schedule_lyric_fetch", _capture_reschedule)
            with app_ctrl._state_lock:
                app_ctrl._current_snapshot = ne_snap
                app_ctrl._current_track_key = ne_track.identity_key
                app_ctrl._lyric_fetch_inflight_key = ne_track.identity_key
                gen_before = app_ctrl._player_selection_gen

            cm.set("general", "selected_player", "netease", save=True)
            app_ctrl.on_settings_changed()
            assert app_ctrl._player_selection_gen == gen_before + 1
            assert resumed_fetches == [(ne_track.identity_key, gen_before + 1)]
        finally:
            app_ctrl.shutdown()
            _pump(qapp)


# ===========================================================================
# 3. Dialogs: LinuxWelcomeDialog, FeedbackDialog, ReleaseAnnouncementDialog
# ===========================================================================


class TestDialogsLifecycle:
    def test_linux_welcome_dialog_kde_and_gnome_wayland(
        self, qapp, isolated_env: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_desktop = isolated_env["root"] / "Desktop"
        fake_desktop.mkdir()
        monkeypatch.setattr("wuxian_lyric.platform.linux_system._resolve_desktop_dir", lambda: fake_desktop)
        monkeypatch.setattr("wuxian_lyric.platform.linux_system.shutil.which", lambda _name: None)

        cm = ConfigManager(path=isolated_env["config"] / "welcome.json")
        kde_env = _kde_wayland_env()
        gnome_env = _gnome_wayland_env()
        assert should_show_linux_welcome(cm, kde_env) is True

        # 1. KDE Wayland active protocol state: QPA=WAYLAND, lib=loaded, proto=active, NO GNOME warning box
        sys_kde = LinuxSystemIntegration(layer_shell_loaded=True)
        monkeypatch.setattr(sys_kde, "environment_info", lambda: kde_env)
        dlg_kde = LinuxWelcomeDialog(
            config=cm,
            system=sys_kde,
            env_info=kde_env,
            active_players=["Spotify", "SPlayer"],
        )
        try:
            assert not hasattr(dlg_kde, "_gnome_guide_box")
            assert "WAYLAND" in dlg_kde._qpa_badge.text()
            assert "已加载" in dlg_kde._lib_badge.text()
            assert "已激活" in dlg_kde._proto_badge.text()
            assert "已启用" in dlg_kde._layer_badge.text()
            assert "Spotify" in dlg_kde._player_val.text()

            # 1-click shortcut & autostart work against isolated temp XDG dirs
            dlg_kde._shortcut_btn.click()
            assert sys_kde.is_desktop_shortcut_installed() is True
            dlg_kde._autostart_btn.click()
            assert sys_kde.is_autostart_enabled() is True
        finally:
            dlg_kde.close()

        # 1b. P1-08: Split capability state (KDE + .so loaded, but QPA=offscreen / protocol inactive)
        kde_lib_only = DesktopEnvironmentInfo(
            os_name="linux",
            distro_name="Arch Linux",
            session_type="wayland",
            desktop_env="KDE",
            layer_shell_capable=True,
            layer_shell_loaded=False,
            gnome_wayland_limited=False,
            qpa_platform="offscreen",
            layer_shell_lib_loaded=True,
            layer_shell_protocol_active=False,
        )
        dlg_split = LinuxWelcomeDialog(config=cm, env_info=kde_lib_only)
        try:
            assert "OFFSCREEN" in dlg_split._qpa_badge.text()
            assert "已加载" in dlg_split._lib_badge.text()
            assert "未激活" in dlg_split._proto_badge.text()
            assert "仅库就绪" in dlg_split._layer_badge.text()
        finally:
            dlg_split.close()

        # 2. GNOME Wayland state: calm guidance card present and expandable, finishing persists done flag
        sys_gnome = LinuxSystemIntegration(layer_shell_loaded=False)
        monkeypatch.setattr(sys_gnome, "environment_info", lambda: gnome_env)
        dlg_gnome = LinuxWelcomeDialog(
            config=cm,
            system=sys_gnome,
            env_info=gnome_env,
            active_players=["Firefox"],
        )
        try:
            assert hasattr(dlg_gnome, "_gnome_guide_box")
            assert dlg_gnome._gnome_guide_box.isHidden() is True
            assert "GNOME" in dlg_gnome._session_badge.text()
            assert "不支持" in dlg_gnome._proto_badge.text()
            dlg_gnome._finish()
            assert cm.get("general", "linux_first_run_done") is True
            assert should_show_linux_welcome(cm, gnome_env) is False
        finally:
            dlg_gnome.close()

        # 3. X11 i3wm tiling WM states: emerald `合成器就绪` vs amber `未检测到 picom` warning card
        i3_env_ok = DesktopEnvironmentInfo(
            os_name="linux",
            distro_name="Arch Linux · i3wm",
            session_type="x11",
            desktop_env="i3",
            qpa_platform="xcb",
            notes="检测到 i3（X11 平铺窗口管理器）且合成器已就绪。",
        )
        sys_i3_ok = LinuxSystemIntegration(layer_shell_loaded=False)
        monkeypatch.setattr(sys_i3_ok, "environment_info", lambda: i3_env_ok)
        monkeypatch.setattr(sys_i3_ok, "is_tiling_wm", lambda: True)
        monkeypatch.setattr(sys_i3_ok, "is_x11_compositor_active", lambda: True)
        monkeypatch.setattr(sys_i3_ok, "wm_config_hint", lambda: "picom -b\nfor_window [class=\"WuxianLyric\"] floating enable")

        dlg_i3_ok = LinuxWelcomeDialog(config=cm, system=sys_i3_ok, env_info=i3_env_ok, active_players=["Spotify"])
        try:
            assert not dlg_i3_ok._tiling_card.isHidden()
            assert "合成器就绪" in dlg_i3_ok._tiling_badge.text()
            assert dlg_i3_ok._tiling_badge.property("status") == "ok"
        finally:
            dlg_i3_ok.close()

        i3_env_warn = DesktopEnvironmentInfo(
            os_name="linux",
            distro_name="Arch Linux · i3wm",
            session_type="x11",
            desktop_env="i3",
            qpa_platform="xcb",
            notes="检测到 i3（X11 平铺窗口管理器），但未检测到 X11 合成器（如 picom）。",
        )
        sys_i3_warn = LinuxSystemIntegration(layer_shell_loaded=False)
        monkeypatch.setattr(sys_i3_warn, "environment_info", lambda: i3_env_warn)
        monkeypatch.setattr(sys_i3_warn, "is_tiling_wm", lambda: True)
        monkeypatch.setattr(sys_i3_warn, "is_x11_compositor_active", lambda: False)
        monkeypatch.setattr(
            sys_i3_warn,
            "wm_config_hint",
            lambda: (
                "picom -b\n"
                "shadow-exclude = [ \"class_g = 'WuxianLyric'\", \"override_redirect\" ];\n"
                "for_window [class=\"WuxianLyric|wuxian-lyric\"] floating enable\n"
                "exec_always --no-startup-id picom -b"
            ),
        )

        dlg_i3_warn = LinuxWelcomeDialog(config=cm, system=sys_i3_warn, env_info=i3_env_warn, active_players=["Spotify"])
        try:
            assert not dlg_i3_warn._tiling_card.isHidden()
            assert "picom" in dlg_i3_warn._tiling_title_lbl.text().lower() or "picom" in dlg_i3_warn._tiling_badge.text().lower()
            assert dlg_i3_warn._tiling_badge.property("status") == "warn"
            assert not dlg_i3_warn._tiling_hint_box.isHidden()
            assert "picom -b" in dlg_i3_warn._tiling_hint_box.toPlainText()
        finally:
            dlg_i3_warn.close()

    def test_feedback_dialog_payload_wire_format_and_submit(
        self, qapp, isolated_env: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        log_mgr = DailyLogManager(logs_dir=isolated_env["data"] / "logs")
        log_mgr.info("Startup complete on test env")
        log_mgr.warning("Sample diagnostic line for feedback attachment")

        preview, b64, summary = log_mgr.build_feedback_attachment()
        assert preview and b64 and summary

        # Direct wire format checks
        with pytest.raises(ValueError):
            build_feedback_payload(message="短")

        payload, wire_bytes = build_feedback_payload(
            message="KDE Wayland 下测试反馈提交流程是否完整准确。",
            category="显示与悬浮窗",
            contact="qa@example.com",
            diagnostics={
                "os": "linux",
                "distro": "Arch Linux",
                "session_type": "wayland",
                "desktop_env": "KDE",
                "layer_shell_loaded": True,
                "active_players": ["Spotify"],
            },
            log_gzip_b64=b64,
            log_summary=summary,
            platform_label="Linux 桌面版（内置反馈）",
        )
        decoded = json.loads(wire_bytes.decode("utf-8"))
        assert decoded == payload
        assert set(decoded.keys()) >= {
            "platform",
            "category",
            "version",
            "env",
            "contact",
            "content",
            "log_gzip_b64",
            "log_summary",
        }
        assert decoded["version"] == f"v{APP_VERSION}"
        assert len(decoded["env"]) <= 80
        assert len(wire_bytes) <= 240 * 1024
        assert "Startup complete on test env" in gzip.decompress(base64.b64decode(decoded["log_gzip_b64"])).decode("utf-8")

        # Full FeedbackDialog submission test with mocked POST
        posted_bodies: list[bytes] = []

        class _OkResp:
            status_code = 200

            def json(self):
                return {"ok": True, "id": 777}

        def fake_post(method: str, url: str, **kwargs: Any):
            assert method == "POST"
            posted_bodies.append(kwargs["data"])
            return _OkResp()

        monkeypatch.setattr("wuxian_lyric.ui.dialogs.request_with_proxy_fallback", fake_post)

        dlg = FeedbackDialog(
            logger=log_mgr,
            active_players=["Spotify"],
        )
        submitted_events: list[tuple[int, bool]] = []
        dlg.feedback_submitted.connect(lambda fid, att: submitted_events.append((fid, att)))
        try:
            # Wait for background log scan to complete and drain
            deadline = time.monotonic() + 3.0
            while not dlg._log_gzip_b64 and time.monotonic() < deadline:
                dlg._drain_queues()
                qapp.processEvents()
                time.sleep(0.02)

            dlg._message_edit.setPlainText("测试内置一键带日志反馈通道提交。")
            dlg._contact_edit.setText("tester@wuxian.dev")
            dlg._on_submit()

            deadline = time.monotonic() + 3.0
            while not submitted_events and time.monotonic() < deadline:
                dlg._drain_queues()
                qapp.processEvents()
                time.sleep(0.02)

            assert submitted_events == [(777, True)]
            assert len(posted_bodies) == 1
            wire_obj = json.loads(posted_bodies[0].decode("utf-8"))
            assert wire_obj["contact"] == "tester@wuxian.dev"
            assert "log_gzip_b64" in wire_obj
        finally:
            dlg.close()

    def test_release_announcement_dialog_lifecycle(
        self, qapp, isolated_env: dict[str, Path]
    ) -> None:
        cm = ConfigManager(path=isolated_env["config"] / "ann.json")
        announcement = {"popup_enabled": True}
        assert should_show_announcement(cm, APP_VERSION, announcement=announcement) is True

        comm_clicks: list[bool] = []
        dlg = ReleaseAnnouncementDialog(config=cm)
        dlg.community_requested.connect(lambda: comm_clicks.append(True))
        try:
            dlg._on_acknowledge()
            assert cm.get("release_announcement", "last_seen_version") == APP_VERSION
            assert should_show_announcement(cm, APP_VERSION, announcement=announcement) is False
            # Newer version will still show when not suppressed
            assert should_show_announcement(cm, "9.9.9", announcement=announcement) is True

            # Opt-out checkbox suppresses future versions too
            dlg._suppress_cb.setChecked(True)
            assert cm.get("release_announcement", "suppress") is True
            assert should_show_announcement(cm, "9.9.9", announcement=announcement) is False

            dlg._on_community_clicked()
            assert comm_clicks == [True]
        finally:
            dlg.close()


# ===========================================================================
# 4. Crisp Full-Window Offscreen Visual Screenshot Audit
# ===========================================================================


class TestVisualScreenshotAudit:
    def test_capture_five_full_window_audit_screenshots(
        self, qapp, isolated_env: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        out_dir = _resolve_screenshot_dir(tmp_path)
        fake_desktop = isolated_env["root"] / "Desktop"
        fake_desktop.mkdir()
        monkeypatch.setattr("wuxian_lyric.platform.linux_system._resolve_desktop_dir", lambda: fake_desktop)
        monkeypatch.setattr("wuxian_lyric.platform.linux_system.shutil.which", lambda _name: None)

        cm = ConfigManager(path=isolated_env["config"] / "audit.json")
        cm.set("overlays", "teleprompter", "enabled", True)
        cm.set("overlays", "desktop_bar", "enabled", True)
        cm.set("overlays", "dynamic_island", "enabled", True)
        cm.set(
            "overlays",
            "teleprompter",
            "display_area",
            {"anchor": "top", "percent": 50, "left": 0.0, "top": 0.0, "right": 1.0, "bottom": 0.5},
        )

        pal = resolve_palette(cm)
        demo_track, demo_lyric = _build_demo_song()
        demo_cover = _generate_demo_cover_png(pal)
        demo_snap = PlaybackSnapshot(
            track=demo_track,
            position_ms=11_400,
            is_playing=True,
            playback_rate=1.0,
            sampled_monotonic=time.monotonic(),
            super_mode=True,
            source_backend="splayer",
        )
        demo_line = demo_lyric.lines[2]
        demo_next = demo_lyric.lines[3]

        def _make_demo_frame(mode: str, bi: str = "bilingual") -> ActiveLyricFrame:
            return ActiveLyricFrame(
                mode=mode,  # type: ignore[arg-type]
                track=demo_track,
                position_ms=11_800,
                is_playing=True,
                paused_hidden=False,
                line_index=2,
                current_line=demo_line,
                next_line=demo_next,
                primary_text=demo_line.text,
                secondary_text=demo_line.translation if bi == "bilingual" else "",
                words=demo_line.words,
                word_progress=0.58,
                bilingual_mode=bi,  # type: ignore[arg-type]
                climax_energy=0.30,
                cover_bytes=demo_cover,
                lyric_revision=1,
            )

        kde_env = _kde_wayland_env()
        sys_int = LinuxSystemIntegration(layer_shell_loaded=True)
        monkeypatch.setattr(sys_int, "environment_info", lambda: kde_env)

        mw = MainWindow(
            cm,
            overlay_helper=_NoOpOverlayHelper(),
            system=sys_int,
            env_info=kde_env,
            palette=pal,
        )
        try:
            mw.resize(1120, 820)
            mw.update_now_playing(
                demo_snap,
                _make_demo_frame("teleprompter"),
                lyric_provider="demo",
                is_word_by_word=True,
                cover_bytes=demo_cover,
            )
            mw.show()
            _pump(qapp, rounds=6)

            # 1. main_window_play.png (Tab 0 播放页)
            mw.tabs.setCurrentIndex(0)
            _pump(qapp, rounds=6)
            # Regression check: primary CTA inside Tab 0 must render accent pink (#E6A9CC), not transparent
            cta_img = mw._home_comm_primary_btn.grab().toImage()
            cta_px = cta_img.pixelColor(6, cta_img.height() // 2)
            assert cta_px.red() >= 190 and cta_px.green() >= 130 and cta_px.blue() >= 165, (
                f"Primary CTA lost accent fill (possible QSS cascade regression): rgb=({cta_px.red()},{cta_px.green()},{cta_px.blue()})"
            )
            # Visual Polish #1 check: Tab 0 player pill uses crisp monochrome ♪ and vector playback buttons have no emoji text
            assert mw._player_badge.text().startswith("♪ ")
            assert mw._prev_btn.text() == "" and mw._play_pause_btn.text() == "" and mw._next_btn.text() == ""
            p_play = out_dir / "main_window_play.png"
            assert mw.grab().save(str(p_play), "PNG")

            # 2. main_window_display_area.png (Tab 1 形态与显示)
            mw.tabs.setCurrentIndex(1)
            mw.resize(1120, 920)
            _pump(qapp, rounds=6)
            # Visual Polish #2 check: checked QCheckBox renders crisp white checkmark pixels inside indicator
            cb_img = mw._tp_perspective_cb.grab().toImage()
            white_mark_px = sum(
                1
                for x in range(min(22, cb_img.width()))
                for y in range(cb_img.height())
                if cb_img.pixelColor(x, y).red() >= 245
                and cb_img.pixelColor(x, y).green() >= 245
                and cb_img.pixelColor(x, y).blue() >= 245
            )
            assert white_mark_px >= 8, f"Expected crisp white checkmark pixels in checked QCheckBox, got {white_mark_px}"
            p_area = out_dir / "main_window_display_area.png"
            assert mw.grab().save(str(p_area), "PNG")

            # 3. main_window_settings.png (Tab 5 设置页)
            mw.tabs.setCurrentIndex(5)
            mw.resize(1120, 960)
            _pump(qapp, rounds=6)
            p_settings = out_dir / "main_window_settings.png"
            assert mw.grab().save(str(p_settings), "PNG")
        finally:
            mw.prepare_for_exit()
            mw.close()

        # 4. overlays_composite.png (Teleprompter + Display Area guide, Desktop Bar glass, Dynamic Island)
        tp = TeleprompterWindow(window_helper=_NoOpOverlayHelper())
        bar = DesktopBarWindow(overlay_helper=_NoOpOverlayHelper())
        island = DynamicIslandWindow(overlay_helper=_NoOpOverlayHelper())
        try:
            tp.apply_config(
                {
                    "enabled": True,
                    "bilingual_mode": "bilingual",
                    "base_font_size": 44,
                    "entrance_style": "smart",
                    "exit_style": "fade",
                    "karaoke_sweep": True,
                    "glow_enabled": True,
                    "display_area": {"anchor": "top", "percent": 50},
                },
                pal,
            )
            tp.set_overlay_visible(True)
            tp.setGeometry(0, 0, 1080, 440)
            tp.update_frame(_make_demo_frame("teleprompter"))
            # Advance born_ms slightly so entrance animation is fully visible and crisp in still frame
            for entry in tp._entries:
                entry.born_ms -= 1500.0
            tp.set_area_preview(DisplayAreaConfig(DisplayAreaAnchor.TOP, 50), duration_ms=3000)
            _pump(qapp, rounds=6)
            tp_pix = tp.grab()

            bar.apply_config(
                {
                    "enabled": True,
                    "backdrop": "glass",
                    "motion": "glide",
                    "bilingual_mode": "bilingual",
                    "two_line": True,
                    "width": 760,
                    "height": 106,
                    "font_size": 24,
                    "karaoke_sweep": True,
                },
                pal,
            )
            bar.set_overlay_visible(True)
            bar.resize(760, 106)
            bar.update_frame(_make_demo_frame("desktop_bar"))
            bar.changed_at = time.monotonic() - 2.0
            bar.display_progress = 0.58
            bar.target_progress = 0.58
            bar._tick()
            _pump(qapp, rounds=6)
            bar_pix = bar.grab()

            island.apply_config(
                {
                    "enabled": True,
                    "motion": "fluid",
                    "hover_mode": "none",
                    "bilingual_mode": "bilingual",
                    "width": 560,
                    "height": 64,
                    "font_size": 15,
                    "show_cover": True,
                    "karaoke_sweep": True,
                },
                pal,
            )
            island.set_overlay_visible(True)
            island.update_frame(_make_demo_frame("dynamic_island"))
            island.cover_fade = 1.0
            island.display_progress = 0.58
            island.target_progress = 0.58
            island.wave = 0.85
            island._tick()
            _pump(qapp, rounds=6)
            isl_pix = island.grab()

            # Compose all 3 crisp overlays onto a sleek dark desktop showcase canvas (1160 x 800)
            canvas = QPixmap(1160, 800)
            canvas.fill(QColor("#0F0A16"))
            painter = QPainter(canvas)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

            bg = QLinearGradient(0.0, 0.0, 1160.0, 800.0)
            bg.setColorAt(0.0, QColor("#170E22"))
            bg.setColorAt(0.5, QColor("#110B1A"))
            bg.setColorAt(1.0, QColor("#1C1228"))
            painter.fillRect(0, 0, 1160, 800, bg)

            title_font = QFont("Microsoft YaHei UI", 13, QFont.Weight.Bold)
            label_font = QFont("Microsoft YaHei UI", 10, QFont.Weight.DemiBold)

            painter.setFont(title_font)
            painter.setPen(QColor("#F7EEF5"))
            painter.drawText(36, 34, "WuxianLyric v3.0.0 · 三形态悬浮渲染实时总览（3D 艺术提词 + 经典桌面歌词 + 顶部灵动岛）")

            # Panel 1: Dynamic Island at top
            painter.setFont(label_font)
            painter.setPen(QColor("#E6A9CC"))
            painter.drawText(36, 68, "① 顶部灵动岛 DynamicIslandWindow（封面 + 波形 + 逐字流光）")
            isl_box = QRectF(36, 78, 1088, 98)
            painter.setPen(QPen(QColor(230, 169, 204, 70), 1.0))
            painter.setBrush(QColor(26, 18, 36, 190))
            painter.drawRoundedRect(isl_box, 14, 14)
            ix = round(isl_box.center().x() - isl_pix.width() * 0.5)
            iy = round(isl_box.center().y() - isl_pix.height() * 0.5)
            painter.drawPixmap(ix, iy, isl_pix)

            # Panel 2: Teleprompter + Display Area guide in middle
            painter.setPen(QColor("#E6A9CC"))
            painter.drawText(36, 202, "② 3D 艺术悬浮提词 TeleprompterWindow（含 顶部 50% 弹幕式显示区域预览框）")
            tp_box = QRectF(36, 212, 1088, 412)
            painter.setPen(QPen(QColor(230, 169, 204, 70), 1.0))
            painter.setBrush(QColor(18, 12, 27, 230))
            painter.drawRoundedRect(tp_box, 14, 14)
            scaled_tp = tp_pix.scaled(
                1068,
                396,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            tx = round(tp_box.center().x() - scaled_tp.width() * 0.5)
            ty = round(tp_box.center().y() - scaled_tp.height() * 0.5)
            painter.drawPixmap(tx, ty, scaled_tp)

            # Panel 3: Classic Desktop Bar glass at bottom
            painter.setPen(QColor("#E6A9CC"))
            painter.drawText(36, 650, "③ 经典桌面歌词 DesktopBarWindow（毛玻璃底板 + 双语 + 逐字扫色）")
            bar_box = QRectF(36, 660, 1088, 120)
            painter.setPen(QPen(QColor(230, 169, 204, 70), 1.0))
            painter.setBrush(QColor(26, 18, 36, 190))
            painter.drawRoundedRect(bar_box, 14, 14)
            bx = round(bar_box.center().x() - bar_pix.width() * 0.5)
            by = round(bar_box.center().y() - bar_pix.height() * 0.5)
            painter.drawPixmap(bx, by, bar_pix)

            painter.end()
            p_overlays = out_dir / "overlays_composite.png"
            assert canvas.save(str(p_overlays), "PNG")
        finally:
            tp.set_overlay_visible(False)
            bar.set_overlay_visible(False)
            island.set_overlay_visible(False)
            tp.close()
            bar.close()
            island.close()

        # 5. linux_welcome.png (Linux lazy first-run assistant dialog)
        dlg_welcome = LinuxWelcomeDialog(
            config=cm,
            system=sys_int,
            env_info=kde_env,
            active_players=["Spotify", "SPlayer-Next"],
            splayer_connected=True,
            palette=pal,
        )
        try:
            dlg_welcome.resize(740, 760)
            dlg_welcome.show()
            _pump(qapp, rounds=6)
            p_welcome = out_dir / "linux_welcome.png"
            assert dlg_welcome.grab().save(str(p_welcome), "PNG")
        finally:
            dlg_welcome.close()

        # 6. linux_welcome_i3_nopicom.png (X11 i3wm missing picom warning + copyable config snippet)
        i3_nopicom_env = DesktopEnvironmentInfo(
            os_name="linux",
            distro_name="Arch Linux · i3wm",
            session_type="x11",
            desktop_env="i3",
            qpa_platform="xcb",
            notes="检测到 i3（X11 平铺窗口管理器），但未检测到 X11 合成器（如 picom）。",
        )
        sys_i3_audit = LinuxSystemIntegration(layer_shell_loaded=False)
        monkeypatch.setattr(sys_i3_audit, "environment_info", lambda: i3_nopicom_env)
        monkeypatch.setattr(sys_i3_audit, "is_tiling_wm", lambda: True)
        monkeypatch.setattr(sys_i3_audit, "is_x11_compositor_active", lambda: False)
        monkeypatch.setattr(
            sys_i3_audit,
            "wm_config_hint",
            lambda: (
                "# 1) 立即启动轻量合成器启用透明背景：\n"
                "picom -b\n\n"
                "# 2) ~/.config/picom/picom.conf 排除歌词阴影/模糊：\n"
                "shadow-exclude = [ \"class_g = 'WuxianLyric'\", \"override_redirect\" ];\n\n"
                "# 3) ~/.config/i3/config 可选浮动与开机自启 picom：\n"
                "for_window [class=\"WuxianLyric|wuxian-lyric\"] floating enable\n"
                "exec_always --no-startup-id picom -b"
            ),
        )
        dlg_i3_audit = LinuxWelcomeDialog(
            config=cm,
            system=sys_i3_audit,
            env_info=i3_nopicom_env,
            active_players=["Spotify", "SPlayer-Next"],
            palette=pal,
        )
        try:
            dlg_i3_audit.resize(760, 960)
            dlg_i3_audit.show()
            _pump(qapp, rounds=6)
            p_i3 = out_dir / "linux_welcome_i3_nopicom.png"
            assert dlg_i3_audit.grab().save(str(p_i3), "PNG")
        finally:
            dlg_i3_audit.close()

        # Verify all 6 screenshots exist and are non-trivial PNGs
        for fname in (
            "main_window_play.png",
            "main_window_display_area.png",
            "main_window_settings.png",
            "overlays_composite.png",
            "linux_welcome.png",
            "linux_welcome_i3_nopicom.png",
        ):
            fpath = out_dir / fname
            assert fpath.is_file(), f"Missing screenshot {fpath}"
            assert fpath.stat().st_size > 10_000, f"Screenshot too small: {fpath}"
