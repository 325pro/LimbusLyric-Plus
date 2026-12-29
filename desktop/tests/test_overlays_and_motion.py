"""Phase A Suite 2: DisplayAreaMath, LyricMotionEngine, offscreen overlays, and OverlayManager."""

from __future__ import annotations

import math
import time
from typing import Any
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent

from wuxian_lyric.config import ConfigManager
from wuxian_lyric.models import (
    ActiveLyricFrame,
    DisplayAreaAnchor,
    DisplayAreaConfig,
    EntranceStyle,
    ExitStyle,
    LyricLine,
    LyricWord,
    ThemePalette,
    TrackInfo,
)
from wuxian_lyric.overlays.desktop_bar_window import (
    BAR_BACKDROPS,
    BAR_MOTIONS,
    DesktopBarWindow,
    compute_centered_bar_x,
)
from wuxian_lyric.overlays.display_area import DisplayAreaMath, PRESETS
from wuxian_lyric.overlays.dynamic_island_window import (
    ISLAND_MOTIONS,
    DynamicIslandWindow,
)
from wuxian_lyric.overlays.motion_engine import LyricMotionEngine
from wuxian_lyric.overlays.overlay_manager import OverlayManager
from wuxian_lyric.overlays.teleprompter_window import TeleprompterWindow
from wuxian_lyric.platform.base import OverlayWindowHelper


class _StubOverlayHelper(OverlayWindowHelper):
    def __init__(self, *, qpa_platform: str = "", layer_shell_protocol_active: bool = False) -> None:
        self.configured: list[tuple[Any, dict[str, Any]]] = []
        self.click_through_calls: list[tuple[Any, bool]] = []
        self.capture_exclude_calls: list[tuple[Any, bool]] = []
        self.wayland_margin_calls: list[tuple[Any, int, int, int, int]] = []
        self.screenshot_active: bool = False
        self.qpa_platform: str = qpa_platform
        self.layer_shell_protocol_active: bool = layer_shell_protocol_active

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
        self.configured.append(
            (
                widget,
                {
                    "click_through": click_through,
                    "fullscreen_layer": fullscreen_layer,
                    "anchor_top": anchor_top,
                    "exclude_from_capture": exclude_from_capture,
                    "namespace": namespace,
                },
            )
        )

    def set_click_through(self, widget: Any, enabled: bool) -> None:
        self.click_through_calls.append((widget, bool(enabled)))

    def set_exclude_from_capture(self, widget: Any, enabled: bool) -> None:
        self.capture_exclude_calls.append((widget, bool(enabled)))

    def apply_wayland_margins(
        self,
        widget: Any,
        top: int = 0,
        right: int = 0,
        bottom: int = 0,
        left: int = 0,
    ) -> bool:
        self.wayland_margin_calls.append((widget, int(top), int(right), int(bottom), int(left)))
        return True

    def is_screenshot_tool_active(self) -> bool:
        return self.screenshot_active


def _sample_frame(
    mode: str,
    *,
    bilingual_mode: str = "bilingual",
    paused_hidden: bool = False,
    line_index: int = 0,
    text: str = "Fly broken wings",
    translation: str = "展翅飞翔吧残翼",
    next_text: str = "I know you are still with me",
    position_ms: int = 2200,
    lyric_position_ms: int = 0,
    is_playing: bool = True,
) -> ActiveLyricFrame:
    words = (
        LyricWord(1000, 1600, "Fly "),
        LyricWord(1600, 2400, "broken "),
        LyricWord(2400, 3400, "wings"),
    )
    line = LyricLine(1000, 3400, text, translation=translation, words=words)
    nxt = LyricLine(3500, 6500, next_text, translation="我知道你仍与我同在")
    primary = translation if bilingual_mode == "translation" else text
    secondary = translation if bilingual_mode == "bilingual" else ""
    return ActiveLyricFrame(
        mode=mode,  # type: ignore[arg-type]
        track=TrackInfo(title="Fly, My Wings", artist="Mili", duration_ms=200000, source_platform="netease", track_id="mili1"),
        position_ms=position_ms,
        is_playing=is_playing,
        paused_hidden=paused_hidden,
        line_index=line_index,
        current_line=line,
        next_line=nxt,
        primary_text=primary,
        secondary_text=secondary,
        words=() if bilingual_mode == "translation" else words,
        word_progress=0.5,
        bilingual_mode=bilingual_mode,  # type: ignore[arg-type]
        climax_energy=0.35,
        lyric_revision=1,
        lyric_position_ms=lyric_position_ms if lyric_position_ms else position_ms,
    )


# ===========================================================================
# 1. DisplayAreaMath
# ===========================================================================


class TestDisplayAreaMath:
    def test_presets_and_percent_clamp(self) -> None:
        assert [p.percent for p in PRESETS] == [25, 50, 75, 100]
        assert DisplayAreaMath.MIN_PERCENT == 20
        assert DisplayAreaMath.MAX_PERCENT == 100

        low = DisplayAreaMath.resolve_normalized(DisplayAreaConfig(DisplayAreaAnchor.TOP, percent=5))
        assert math.isclose(low.top, 0.0)
        assert math.isclose(low.bottom, 0.20)

        high = DisplayAreaMath.resolve_normalized(DisplayAreaConfig(DisplayAreaAnchor.TOP, percent=250))
        assert math.isclose(high.bottom, 1.0)

    def test_anchors_custom_min_span_badges_and_pixel_bounds(self) -> None:
        top50 = DisplayAreaConfig(DisplayAreaAnchor.TOP, percent=50)
        n_top = DisplayAreaMath.resolve_normalized(top50)
        assert (n_top.left, n_top.top, n_top.right, n_top.bottom) == (0.0, 0.0, 1.0, 0.5)
        assert DisplayAreaMath.short_badge(top50) == "顶部 50%"
        assert "50%" in DisplayAreaMath.friendly_title(top50)

        center50 = DisplayAreaConfig(DisplayAreaAnchor.CENTER, percent=50)
        n_mid = DisplayAreaMath.resolve_normalized(center50)
        assert math.isclose(n_mid.top, 0.25) and math.isclose(n_mid.bottom, 0.75)

        bottom25 = DisplayAreaConfig(DisplayAreaAnchor.BOTTOM, percent=25)
        n_bot = DisplayAreaMath.resolve_normalized(bottom25)
        assert math.isclose(n_bot.top, 0.75) and math.isclose(n_bot.bottom, 1.0)
        assert DisplayAreaMath.short_badge(bottom25) == "底部 25%"

        full = DisplayAreaConfig(DisplayAreaAnchor.CENTER, percent=100)
        assert DisplayAreaMath.short_badge(full) == "全屏 100%"

        # Custom area enforces min 30% W and min 20% H even when collapsed or inverted
        tiny_custom = DisplayAreaConfig(
            anchor=DisplayAreaAnchor.CUSTOM,
            left=0.52,
            right=0.50,
            top=0.45,
            bottom=0.46,
        )
        n_cust = DisplayAreaMath.resolve_normalized(tiny_custom)
        assert n_cust.width >= DisplayAreaMath.MIN_WIDTH_FRAC - 1e-9
        assert n_cust.height >= DisplayAreaMath.MIN_HEIGHT_FRAC - 1e-9
        assert 0.0 <= n_cust.left < n_cust.right <= 1.0
        assert 0.0 <= n_cust.top < n_cust.bottom <= 1.0
        assert DisplayAreaMath.short_badge(tiny_custom).startswith("自定义 ")

        # Pixel bounds projection
        px = DisplayAreaMath.compute_pixel_bounds(100, 50, 1100, 1050, bottom25)
        assert math.isclose(px.left, 100.0)
        assert math.isclose(px.right, 1100.0)
        assert math.isclose(px.top, 800.0)
        assert math.isclose(px.bottom, 1050.0)
        assert not px.is_empty

        # Non-finite or inverted safe bounds produce empty PixelBounds cleanly
        assert DisplayAreaMath.compute_pixel_bounds(float("nan"), 0, 100, 100, full).is_empty
        assert DisplayAreaMath.compute_pixel_bounds(200, 0, 100, 100, full).is_empty


# ===========================================================================
# 2. LyricMotionEngine
# ===========================================================================


class TestLyricMotionEngine:
    def test_all_8_entrance_styles_and_deterministic_random(self) -> None:
        all_entrances = list(EntranceStyle)
        assert len(all_entrances) == 8

        for style in all_entrances:
            resolved = LyricMotionEngine.resolve_entrance(style, seed=42)
            assert resolved != EntranceStyle.RANDOM
            attack = LyricMotionEngine.attack_duration_ms(resolved)
            assert attack > 0
            delay0 = LyricMotionEngine.glyph_delay_ms(resolved, 0, 48)
            delay3 = LyricMotionEngine.glyph_delay_ms(resolved, 3, 48)
            assert delay0 == 0
            if resolved == EntranceStyle.TOKEN:
                assert delay3 == 0
            else:
                assert delay3 > 0

            p_start = LyricMotionEngine.sample_entrance(resolved, 0, attack, density=1.0, is_leading_typing=True)
            p_mid = LyricMotionEngine.sample_entrance(resolved, attack * 0.5, attack, density=1.0, is_leading_typing=True)
            p_end = LyricMotionEngine.sample_entrance(resolved, attack, attack, density=1.0, is_leading_typing=True)
            assert 0.0 <= p_start.alpha <= p_end.alpha <= 1.0
            assert math.isclose(p_end.alpha, 1.0)
            if resolved == EntranceStyle.TYPEWRITER:
                assert p_mid.show_caret is True
                assert p_end.show_caret is False

        # Deterministic seeding for RANDOM entrance
        seq_a = [LyricMotionEngine.resolve_entrance(EntranceStyle.RANDOM, s) for s in range(30)]
        seq_b = [LyricMotionEngine.resolve_entrance(EntranceStyle.RANDOM, s) for s in range(30)]
        assert seq_a == seq_b
        assert len(set(seq_a)) > 1

    def test_all_10_exit_styles_shuffle_ranks_and_flavor_modulation(self) -> None:
        all_exits = list(ExitStyle)
        assert len(all_exits) == 10

        for style in all_exits:
            resolved = LyricMotionEngine.resolve_exit(style, seed=77)
            assert resolved != ExitStyle.RANDOM
            dur = LyricMotionEngine.exit_duration_ms(resolved, base_fade_ms=520)
            if resolved == ExitStyle.INSTANT:
                assert dur == 0
                assert LyricMotionEngine.sample_block_exit(resolved, 0.5).alpha == 0.0
                assert LyricMotionEngine.sample_glyph_exit(resolved, 0.5).alpha == 0.0
                continue
            assert dur >= 120
            if LyricMotionEngine.is_per_glyph_exit(resolved):
                g0 = LyricMotionEngine.sample_glyph_exit(resolved, 0.0, exit_flavor=0.8, order=0.2, geom_x=0.2, glyph_seed=11)
                g1 = LyricMotionEngine.sample_glyph_exit(resolved, 1.0, exit_flavor=0.8, order=0.2, geom_x=0.2, glyph_seed=11)
                assert g0.alpha >= g1.alpha
                assert math.isclose(g1.alpha, 0.0)
            else:
                b0 = LyricMotionEngine.sample_block_exit(resolved, 0.0, exit_flavor=0.8, seed=11)
                b1 = LyricMotionEngine.sample_block_exit(resolved, 1.0, exit_flavor=0.8, seed=11)
                assert b0.alpha >= b1.alpha
                assert math.isclose(b1.alpha, 0.0)

        # Deterministic RANDOM exit seeding
        r1 = [LyricMotionEngine.resolve_exit(ExitStyle.RANDOM, s) for s in range(30)]
        r2 = [LyricMotionEngine.resolve_exit(ExitStyle.RANDOM, s) for s in range(30)]
        assert r1 == r2
        assert len(set(r1)) > 1

        # shuffle_ranks deterministic, normalized [0..1]
        ranks1 = LyricMotionEngine.shuffle_ranks(12, seed=999)
        ranks2 = LyricMotionEngine.shuffle_ranks(12, seed=999)
        assert ranks1 == ranks2
        assert len(ranks1) == 12
        assert math.isclose(min(ranks1), 0.0) and math.isclose(max(ranks1), 1.0)
        assert LyricMotionEngine.shuffle_ranks(0, seed=1) == []
        assert LyricMotionEngine.shuffle_ranks(1, seed=1) == [0.0]

        # exit_flavor modulation clearly changes motion magnitude across flavors 0.0 vs 1.0
        fade_0 = LyricMotionEngine.sample_block_exit(ExitStyle.FADE, 0.5, exit_flavor=0.0)
        fade_1 = LyricMotionEngine.sample_block_exit(ExitStyle.FADE, 0.5, exit_flavor=1.0)
        assert fade_0.dy == 0.0 and fade_1.dy < -10.0

        blur_0 = LyricMotionEngine.sample_block_exit(ExitStyle.BLUR_DECAY, 0.6, exit_flavor=0.0)
        blur_1 = LyricMotionEngine.sample_block_exit(ExitStyle.BLUR_DECAY, 0.6, exit_flavor=1.0)
        assert blur_1.scatter_radius_px > blur_0.scatter_radius_px
        assert blur_1.scale > blur_0.scale

        pc_0 = LyricMotionEngine.sample_glyph_exit(ExitStyle.PER_CHAR, 0.5, exit_flavor=0.0, order=0.3, glyph_seed=5)
        pc_1 = LyricMotionEngine.sample_glyph_exit(ExitStyle.PER_CHAR, 0.5, exit_flavor=1.0, order=0.3, glyph_seed=5)
        assert pc_0.ghost_alpha == 0.0
        assert (abs(pc_1.dx) + abs(pc_1.rot_deg)) > 0.0


# ===========================================================================
# 3. Offscreen PySide6 Overlay Widgets
# ===========================================================================


def test_windows_topmost_repairs_only_real_occlusion_or_lost_style(monkeypatch):
    import os
    from wuxian_lyric.platform import windows_overlay as win

    helper = win.WindowsOverlayHelper()
    api = MagicMock(available=True)
    monkeypatch.setattr(helper, "_api", api)
    monkeypatch.setattr(helper, "is_screenshot_tool_active", lambda: False)
    widget = MagicMock()
    hwnd = 0x100000123
    widget.winId.return_value = hwnd
    widget.isVisible.return_value = True
    api._get_wl.return_value = win.WS_EX_TOPMOST
    user = api.user32
    user.IsWindowVisible.side_effect = lambda h: h != 3
    user.GetForegroundWindow.return_value = 0
    user.GetWindow.side_effect = lambda h, direction: {hwnd: 1, 1: 2, 2: 3, 3: 4, 4: 5}.get(h, 0)
    user.SetWindowPos.return_value = True

    def get_pid(h, out):
        out._obj.value = os.getpid() if h == 1 else os.getpid() + 1
        return 1

    def get_class(h, buf, length):
        buf.value = "Shell_TrayWnd" if h == 2 else "GameWindow"
        return len(buf.value)

    def get_rect(h, out):
        rect = out._obj
        rect.left, rect.top = (200 if h == 5 else 0), 0
        rect.right, rect.bottom = rect.left + 100, (0 if h == 4 else 100)
        return True

    user.GetWindowThreadProcessId.side_effect = get_pid
    user.GetClassNameW.side_effect = get_class
    user.GetWindowRect.side_effect = get_rect
    assert win._is_ignored_zorder_shell_class("SHELL_SECONDARYTRAYWND")
    assert win._is_ignored_zorder_shell_class("#32768")
    assert not helper.ensure_topmost(widget)
    user.SetWindowPos.assert_not_called()

    user.GetForegroundWindow.return_value = 5
    assert helper.ensure_topmost(widget)
    user.SetWindowPos.assert_called_once_with(
        hwnd, win.HWND_TOPMOST, 0, 0, 0, 0,
        win.SWP_NOMOVE | win.SWP_NOSIZE | win.SWP_NOACTIVATE | win.SWP_NOOWNERZORDER,
    )
    user.GetWindow.side_effect = lambda h, direction: 6 if h == hwnd else 0
    assert helper.ensure_topmost(widget)  # overlapping, not foreground
    user.GetWindow.side_effect = lambda h, direction: 0
    api._get_wl.return_value = 0
    assert helper.ensure_topmost(widget)
    monkeypatch.setattr(helper, "is_screenshot_tool_active", lambda: True)
    assert not helper.ensure_topmost(widget, force=True)
    assert user.SetWindowPos.call_count == 3


def test_windows_topmost_guard_order_and_sleep(qapp, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from wuxian_lyric.overlays import overlay_manager

    monkeypatch.setattr(overlay_manager, "sys", SimpleNamespace(platform="win32"))
    config = ConfigManager(path=tmp_path / "stack.json")
    modes = ("teleprompter", "desktop_bar", "dynamic_island")
    for mode in modes:
        config.set("overlays", mode, "enabled", True)
    helper = _StubOverlayHelper()
    helper.ensure_topmost = MagicMock(return_value=False)
    manager = OverlayManager(config, helper)
    try:
        timer = manager._topmost_guard_timer
        assert timer.interval() == 600 and not timer.isActive()
        frames = {mode: _sample_frame(mode) for mode in modes}
        manager.dispatch_frames(frames)
        assert timer.isActive()
        helper.ensure_topmost.reset_mock()
        helper.ensure_topmost.side_effect = [True, False, False]
        manager._enforce_windows_topmost()
        assert [(c.args[0], c.kwargs["force"]) for c in helper.ensure_topmost.call_args_list] == [
            (manager.teleprompter, False), (manager.desktop_bar, True), (manager.dynamic_island, True),
        ]
        helper.ensure_topmost.side_effect = None
        manager.set_screenshot_suppressed(True)
        assert not timer.isActive()
        manager.set_screenshot_suppressed(False)
        assert timer.isActive()
        manager.dispatch_frames({mode: _sample_frame(mode, paused_hidden=True) for mode in modes})
        assert not timer.isActive()
    finally:
        manager.close()
    assert not timer.isActive()


class TestOffscreenOverlays:
    @pytest.mark.parametrize("tick", ["frame", "anim", "retro_wake"])
    def test_max_stay_excludes_pause_and_suppresses_interlude_replay(self, qapp, monkeypatch, tick):
        from dataclasses import replace

        tp = TeleprompterWindow(window_helper=_StubOverlayHelper())
        now = 10000.0
        monkeypatch.setattr(tp, "_now_ms", lambda: now)
        try:
            tp.set_retro_mode(tick == "retro_wake")
            tp.set_low_perf_opt(tick == "anim")
            tp.apply_config({"enabled": True, "min_stay_ms": 1500, "max_stay_sec": 1,
                             "exit_style": "fade", "fade_ms": 500})
            tp.set_overlay_visible(True)
            frame = _sample_frame("teleprompter")
            tp.update_frame(frame)
            entry = tp._active_entry()
            assert entry is not None
            now += 500
            tp.update_frame(replace(frame, is_playing=False))
            now += 30000
            tp.update_frame(frame)
            assert tp._active_entry() is entry
            if tick == "retro_wake":
                assert tp._wake_timer.isActive() and not tp._anim_timer.isActive()
                assert tp._wake_timer.interval() == 1000
            now += 1000
            if tick == "frame":
                tp.update_frame(frame)
            elif tick == "anim":
                tp._on_anim_tick()
            else:
                tp._on_wake_tick()
            assert tp._active_entry() is None
            assert tp._max_stay_retired_sig == tp._rendered_line_sig is not None
            if tick != "retro_wake":
                assert entry.fade_at_ms == now
            tp.update_frame(frame)
            now += 3000
            tp.update_frame(replace(frame, lyric_revision=2))
            tp.set_overlay_visible(False)
            tp.set_overlay_visible(True)
            assert not tp._entries

            tp.update_frame(replace(frame, seek_detected=True))
            assert tp._active_entry() is not None
            now += 2000
            tp.update_frame(frame)
            assert tp._active_entry() is None
            tp.apply_config({"max_stay_sec": 0})
            tp.update_frame(frame)
            now += 130000
            tp.update_frame(frame)
            assert tp._active_entry() is not None
            tp.apply_config({"max_stay_sec": 1})
            tp.update_frame(frame)
            assert tp._active_entry() is None
            tp.update_frame(_sample_frame("teleprompter", line_index=1, text="下一句"))
            assert tp._active_entry().line_index == 1
        finally:
            tp.set_overlay_visible(False)
            tp.close()

    def test_teleprompter_offscreen_render_and_guide(self, qapp) -> None:
        helper = _StubOverlayHelper()
        tp = TeleprompterWindow(window_helper=helper)
        try:
            tp.apply_config(
                {
                    "enabled": True,
                    "bilingual_mode": "bilingual",
                    "entrance_style": "bounce",
                    "exit_style": "hop_drop",
                    "display_area": {"anchor": "top", "percent": 50},
                    "climax_boost_enabled": True,
                }
            )
            tp.set_overlay_visible(True)
            tp.update_frame(_sample_frame("teleprompter", bilingual_mode="bilingual"))
            tp.set_area_preview(DisplayAreaConfig(DisplayAreaAnchor.TOP, 50), duration_ms=1200)
            qapp.processEvents()

            pix = tp.grab()
            assert not pix.isNull()
            assert pix.width() > 0 and pix.height() > 0

            # Switching to translation clears previous bilingual entries cleanly
            tp.apply_config({"bilingual_mode": "translation"})
            tp.update_frame(_sample_frame("teleprompter", bilingual_mode="translation"))
            qapp.processEvents()
            assert len(tp._entries) == 1
            assert tp._entries[0].block.secondary_text == ""
        finally:
            tp.set_overlay_visible(False)
            tp.close()

    def test_desktop_bar_backplates_motions_centered_resize_and_double_tap_isolation(self, qapp) -> None:
        helper = _StubOverlayHelper()
        bar = DesktopBarWindow(overlay_helper=helper)
        try:
            bar.set_overlay_visible(True)
            # Test all 3 backplates and all 6 motions render cleanly offscreen
            for idx, backdrop in enumerate(BAR_BACKDROPS):
                bar.apply_config({"backdrop": backdrop, "motion": BAR_MOTIONS[idx], "width": 760, "height": 96})
                bar.update_frame(_sample_frame("desktop_bar", line_index=idx, text=f"Line {idx}"))
                qapp.processEvents()
                assert not bar.grab().isNull()
            for idx, motion in enumerate(BAR_MOTIONS):
                bar.apply_config({"motion": motion})
                bar.update_frame(_sample_frame("desktop_bar", line_index=10 + idx, text=f"Motion {motion}"))
                qapp.processEvents()
                assert not bar.grab().isNull()

            # Centered width resize keeps horizontal center invariant (using widths within 800px offscreen bounds)
            new_x = compute_centered_bar_x(200, 360, 560, 100)
            assert (200 + 360 / 2) == (new_x + 560 / 2)

            bar.apply_config({"width": 360, "height": 96, "x": 200, "y": 100})
            qapp.processEvents()
            old_center = bar.x() + bar.width() / 2
            # Change width only while passing the same saved x -> must recenter around old_center
            bar.apply_config({"width": 560, "height": 96, "x": 200, "y": 100})
            qapp.processEvents()
            assert abs((bar.x() + bar.width() / 2) - old_center) <= 1.0

            # Double-tap unlock gesture isolation: NEVER starts drag or overwrites saved position
            saved_x, saved_y = 240, 160
            bar.apply_config({"x": saved_x, "y": saved_y, "locked": True, "double_tap_unlock": True})
            qapp.processEvents()
            assert bar.locked is True
            # P1-03: locked + double_tap_unlock=True keeps OS double-clicks deliverable!
            assert bar.effective_click_through is False

            # P1-03: locked + double_tap_unlock=False enables full OS click-through
            bar.apply_config({"x": saved_x, "y": saved_y, "locked": True, "double_tap_unlock": False})
            assert bar.effective_click_through is True
            bar.apply_config({"x": saved_x, "y": saved_y, "locked": True, "double_tap_unlock": True})
            assert bar.effective_click_through is False

            lock_events: list[bool] = []
            pos_events: list[tuple[int, int]] = []
            bar.lock_toggled.connect(lock_events.append)
            bar.position_changed.connect(lambda x, y: pos_events.append((x, y)))

            local_pt = QPointF(40.0, 40.0)
            global_pt = QPointF(float(saved_x + 40), float(saved_y + 40))

            dbl_ev = QMouseEvent(
                QEvent.Type.MouseButtonDblClick,
                local_pt,
                global_pt,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            bar.mouseDoubleClickEvent(dbl_ev)
            assert bar.locked is False
            assert lock_events == [False]

            # Immediately moving and releasing mouse after unlock must be suppressed
            move_ev = QMouseEvent(
                QEvent.Type.MouseMove,
                QPointF(180.0, 140.0),
                QPointF(float(saved_x + 180), float(saved_y + 140)),
                Qt.MouseButton.NoButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            bar.mouseMoveEvent(move_ev)
            rel_ev = QMouseEvent(
                QEvent.Type.MouseButtonRelease,
                QPointF(180.0, 140.0),
                QPointF(float(saved_x + 180), float(saved_y + 140)),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
            )
            bar.mouseReleaseEvent(rel_ev)

            assert pos_events == []
            assert bar._cfg["x"] == saved_x and bar._cfg["y"] == saved_y
        finally:
            bar.set_overlay_visible(False)
            bar.close()

    def test_dynamic_island_clamping_transitions_and_hover_auto_hide(
        self, qapp, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        helper = _StubOverlayHelper()
        island = DynamicIslandWindow(overlay_helper=helper)
        try:
            # Clamping checks: width 300..1600, height 0 or 32..160
            island.apply_config({"width": 50, "height": 10})
            assert island._cfg["width"] == 300
            assert island._cfg["height"] == 32

            island.apply_config({"width": 5000, "height": 999})
            assert island._cfg["width"] == 1600
            assert island._cfg["height"] == 160

            island.apply_config({"width": 540, "height": 0, "hover_mode": "auto_hide"})
            assert island._cfg["height"] == 0

            island.set_overlay_visible(True)
            for idx, motion in enumerate(ISLAND_MOTIONS):
                island.apply_config({"motion": motion})
                island.update_frame(_sample_frame("dynamic_island", line_index=idx, text=f"Island {motion}"))
                qapp.processEvents()
                assert not island.grab().isNull()

            # Hover auto_hide dodge when cursor enters anchor_rect, and restore when cursor leaves
            inside_pt = island.anchor_rect.center()
            outside_pt = QPoint(island.anchor_rect.right() + 200, island.anchor_rect.bottom() + 200)
            monkeypatch.setattr("wuxian_lyric.overlays.dynamic_island_window.QCursor.pos", lambda: inside_pt)
            island._poll_hover()
            assert island.dodge_target == 1.0

            # Fast-forward dodge timer past DODGE_SEC so island hides itself cleanly
            island.dodge_started = time.monotonic() - (island.DODGE_SEC + 0.1)
            island._tick()
            assert island.hover_hidden is True
            assert not island.isVisible()

            # Moving cursor away restores visibility cleanly
            restored: list[bool] = []
            island.can_restore = lambda: True
            island.on_restore = lambda: (restored.append(True), island.show())
            monkeypatch.setattr("wuxian_lyric.overlays.dynamic_island_window.QCursor.pos", lambda: outside_pt)
            island._poll_hover()
            assert island.hover_hidden is False
            assert restored == [True]
            assert island.isVisible()
        finally:
            island.set_overlay_visible(False)
            island.close()

    def test_wayland_layershell_island_margins_and_bar_drag_with_zero_pos(
        self, qapp, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wl_helper = _StubOverlayHelper(qpa_platform="wayland", layer_shell_protocol_active=True)

        # 1. DynamicIslandWindow tracks _desired_screen_pos and directly syncs Wayland margins
        island = DynamicIslandWindow(overlay_helper=wl_helper)
        try:
            island.apply_config({"style": "notch", "width": 480, "top_margin": 12, "x_offset": 0})
            qapp.processEvents()
            assert island._desired_screen_pos is not None
            assert island._desired_screen_pos.y() == 0  # notch style docks at top=0
            assert len(wl_helper.wayland_margin_calls) >= 1
            _, top_m, right_m, bot_m, left_m = wl_helper.wayland_margin_calls[-1]
            assert top_m == 0 and right_m == 0 and bot_m == 0
            assert left_m == island._desired_screen_pos.x()

            # Switching to pill + x_offset updates _desired_screen_pos & top/left margins cleanly
            wl_helper.wayland_margin_calls.clear()
            island.apply_config({"style": "pill", "width": 440, "top_margin": 18, "x_offset": 20})
            qapp.processEvents()
            assert island._desired_screen_pos.y() == 18
            assert len(wl_helper.wayland_margin_calls) >= 1
            _, top_m2, _, _, left_m2 = wl_helper.wayland_margin_calls[-1]
            assert top_m2 == 18
            assert left_m2 == island._desired_screen_pos.x()
        finally:
            island.set_overlay_visible(False)
            island.close()

        # 2. DesktopBarWindow Wayland layer-shell drag works even when Qt Wayland reports pos() == (0, 0)
        wl_helper.wayland_margin_calls.clear()
        bar = DesktopBarWindow(overlay_helper=wl_helper)
        try:
            bar.apply_config({"width": 400, "height": 96, "x": 150, "y": 220, "locked": False, "double_tap_unlock": True})
            bar.set_overlay_visible(True)
            qapp.processEvents()
            assert bar._desired_screen_pos == QPoint(150, 220)

            # Simulate Qt Wayland QPA always reading back pos() == (0, 0)
            monkeypatch.setattr(bar, "pos", lambda: QPoint(0, 0))
            monkeypatch.setattr(bar, "x", lambda: 0)
            monkeypatch.setattr(bar, "y", lambda: 0)

            pos_events: list[tuple[int, int]] = []
            bar.position_changed.connect(lambda x, y: pos_events.append((x, y)))

            wl_helper.wayland_margin_calls.clear()
            press_ev = QMouseEvent(
                QEvent.Type.MouseButtonPress,
                QPointF(50.0, 40.0),
                QPointF(50.0, 40.0),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            bar.mousePressEvent(press_ev)

            move_ev = QMouseEvent(
                QEvent.Type.MouseMove,
                QPointF(110.0, 90.0),  # delta = (+60, +50)
                QPointF(110.0, 90.0),
                Qt.MouseButton.NoButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            bar.mouseMoveEvent(move_ev)

            assert bar._desired_screen_pos == QPoint(210, 270)
            assert len(wl_helper.wayland_margin_calls) >= 1
            _, m_top, _, _, m_left = wl_helper.wayland_margin_calls[-1]
            assert (m_left, m_top) == (210, 270)

            rel_ev = QMouseEvent(
                QEvent.Type.MouseButtonRelease,
                QPointF(110.0, 90.0),
                QPointF(110.0, 90.0),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
            )
            bar.mouseReleaseEvent(rel_ev)

            # Persisted coordinates MUST be _desired_screen_pos (210, 270), NEVER (0, 0)!
            assert pos_events == [(210, 270)]
            assert (bar._cfg["x"], bar._cfg["y"]) == (210, 270)

            # Locked double-tap unlock on Wayland still strictly suppresses accidental drag!
            bar.apply_config({"locked": True, "double_tap_unlock": True})
            pos_events.clear()
            wl_helper.wayland_margin_calls.clear()
            dbl_ev = QMouseEvent(
                QEvent.Type.MouseButtonDblClick,
                QPointF(50.0, 40.0),
                QPointF(50.0, 40.0),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            bar.mouseDoubleClickEvent(dbl_ev)
            assert bar.locked is False

            bar.mouseMoveEvent(move_ev)
            bar.mouseReleaseEvent(rel_ev)
            assert pos_events == []
            assert (bar._cfg["x"], bar._cfg["y"]) == (210, 270)
            assert bar._desired_screen_pos == QPoint(210, 270)
        finally:
            bar.set_overlay_visible(False)
            bar.close()

    def test_teleprompter_classic_bus_diagonal_shake_sprite_cache_depth_and_3d(self, qapp) -> None:
        from wuxian_lyric.overlays import teleprompter_window as tp_mod

        tp_mod._GLYPH_SPRITE_CACHE.clear()
        tp_mod._GLOW_MASK_CACHE.clear()

        helper = _StubOverlayHelper()
        tp = TeleprompterWindow(window_helper=helper)
        try:
            tp.apply_config(
                {
                    "art_style": "classic_bus",
                    "bilingual_mode": "bilingual",
                    "base_font_size": 44,
                    "letter_spacing": 18,
                    "tilt_enabled": True,
                    "tilt_max_deg": 30.0,
                    "perspective_enabled": True,
                    "persp_x_strength": 44,
                    "persp_y_strength": 51,
                    "persp_compensation": 16,
                    "shake_intensity": 5,
                    "shake_speed": 125,
                    "depth_enabled": True,
                    "depth_strength_pct": 25,
                    "depth_layers": 5,
                    "visible_subtitle_count": 2,
                    "glow_enabled": True,
                    "glow_size": 14,
                    "glow_alpha": 42,
                    "entrance_style": "fade",
                    "exit_style": "fade",
                }
            )
            tp.set_overlay_visible(True)

            # Two concurrent lines stay un-faded when visible_subtitle_count == 2
            tp.update_frame(_sample_frame("teleprompter", line_index=0, text="星海漫游在黎明边缘", translation="Drifting across the edge of dawn"))
            tp.update_frame(_sample_frame("teleprompter", line_index=1, text="此刻旋律向天空倾斜", translation="The melody tilts into the sky"))
            qapp.processEvents()
            assert len(tp._entries) == 2
            assert all(e.fade_at_ms is None for e in tp._entries)

            # Upright diagonal staircase check: primary glyph baselines step diagonally,
            # while the block's QTransform applies subtle screen-space 3D perspective (m13/m23)
            # without whole-block Z-rotation shear (upright glyphs!).
            blk = tp._entries[-1].block
            assert not blk.enhanced_3d and blk.rot_x_deg == blk.rot_y_deg == 0.0
            prim_glyphs = [g for g in blk.glyphs if not g.is_sub]
            assert len(prim_glyphs) >= 4
            baselines = [g.baseline for g in prim_glyphs]
            assert (max(baselines) - min(baselines)) > 20.0
            assert abs(blk.transform.m12()) < 0.05 and abs(blk.transform.m21()) < 0.05
            assert abs(blk.transform.m13()) > 0.0 or abs(blk.transform.m23()) > 0.0

            # Depth-layer scaling formula & alpha recession across history stack (including 16-layer smooth scale)
            assert tp._depth_scale(0, 5, 25) == 1.0
            d1 = tp._depth_scale(1, 5, 25)
            d2 = tp._depth_scale(2, 5, 25)
            assert 0.72 <= d2 < d1 < 1.0
            assert tp._depth_scale(10, 5, 25) >= 0.72
            assert tp._depth_alpha(0) == 1.0 and 0.55 <= tp._depth_alpha(1) < 1.0
            assert 0.48 <= tp._depth_alpha(15, 16) < tp._depth_alpha(8, 16) < tp._depth_alpha(1, 16) < 1.0
            # Fine strength-driven alpha: 0% has zero fade, 25%/50%/100% stay legible (>= 0.66)
            assert tp._depth_alpha(15, 16, 0) == 1.0
            assert 0.90 <= tp._depth_alpha(15, 16, 25) < 1.0
            assert 0.66 <= tp._depth_alpha(15, 16, 100) < tp._depth_alpha(15, 16, 50) < tp._depth_alpha(15, 16, 25)

            # Advance entry timestamps past entrance delay so glyphs paint at full opacity
            # and populate both soft-glow mask cache and 2x vector glyph sprite cache.
            for e in tp._entries:
                e.born_ms -= 1500.0
            pix_bus = tp.grab()
            assert not pix_bus.isNull()
            assert len(tp_mod._GLYPH_SPRITE_CACHE) > 0
            assert len(tp_mod._GLOW_MASK_CACHE) > 0

            # Living micro-shake advances per-glyph offsets cleanly within [-shake_intensity, +shake_intensity]
            active_entry = tp._entries[-1]
            active_entry.shake_states.clear()
            tp._advance_living_shake(active_entry, 1000.0)
            assert len(active_entry.shake_states) == len(active_entry.block.glyphs)
            tp._advance_living_shake(active_entry, 1060.0)
            assert any(abs(st.cur_x) > 1e-4 or abs(st.cur_y) > 1e-4 for st in active_entry.shake_states)
            assert all(abs(st.cur_x) <= 5.001 and abs(st.cur_y) <= 5.001 for st in active_entry.shake_states)

            # Adding a 3rd line schedules fade_at_ms on the oldest overflow line while keeping 2 active
            tp.update_frame(_sample_frame("teleprompter", line_index=2, text="第三句歌词跃入画面", translation="Third lyric enters"))
            unfaded = [e for e in tp._entries if e.fade_at_ms is None]
            fading = [e for e in tp._entries if e.fade_at_ms is not None]
            assert len(unfaded) == 2
            assert len(fading) >= 1

            # The old style name now selects the same staircase with a stronger camera.
            tp.apply_config({
                "art_style": "tilted_card", "angle_min": 14, "angle_max": 14,
                "random_position": False, "shadow_enabled": True,
            })
            assert tp._art_style == "classic_bus_3d"
            tp.update_frame(_sample_frame("teleprompter", line_index=3, text="星光穿过城市的夜空", translation="Across the night sky"))
            qapp.processEvents()
            entry = tp._entries[-1]
            enhanced = entry.block
            assert enhanced.enhanced_3d is True and 22.0 < abs(enhanced.rot_y_deg) <= 52.0
            baselines = [g.baseline for g in enhanced.glyphs if not g.is_sub]
            assert max(baselines) - min(baselines) > 20.0
            assert any(g.is_sub for g in enhanced.glyphs)
            t, w, h = enhanced.transform, enhanced.width, enhanced.height
            heights = []
            for x in (0.0, w):
                for y in (0.0, h):
                    assert t.m13() * x + t.m23() * y + t.m33() >= 0.36
                    point = t.map(QPointF(x, y))
                    assert math.isfinite(point.x()) and math.isfinite(point.y())
                edge = t.map(QPointF(x, h)) - t.map(QPointF(x, 0.0))
                heights.append(math.hypot(edge.x(), edge.y()))
            assert max(heights) / min(heights) > 1.45
            entry.born_ms -= 1800.0
            entry.max_reveal_ms = float(enhanced.entry_ms)
            assert not tp.grab().isNull()

            # Live config changes update the current line without waiting for a new frame.
            tp.apply_config({"art_style": "classic_bus_3d", "perspective_enabled": False})
            flat = entry.block
            assert flat.enhanced_3d and flat.rot_x_deg == flat.rot_y_deg == 0.0
            assert flat.transform.m13() == flat.transform.m23() == 0.0
            assert not tp.grab().isNull()
        finally:
            tp.set_overlay_visible(False)
            tp.close()

    def test_classic_bus_3d_camera_direction_and_safety(self, qapp) -> None:
        tp = TeleprompterWindow()
        try:
            tp.apply_config({"art_style": "classic_bus_3d", "perspective_enabled": True})
            camera = tp._compute_classic_bus_3d_perspective
            center = (860.0, 200.0, 960.0, 540.0, 1920.0, 1080.0)
            t, pitch, yaw = camera(*center, 32, 0)
            assert yaw > 0 and camera(*center, 33, 1)[2] < 0
            assert (t, pitch, yaw) == camera(*center, 32, 0)
            tp.apply_config({"persp_x_strength": 100, "persp_y_strength": 100, "persp_compensation": 100})
            for cx, sign in ((120.0, -1), (1800.0, 1)):
                t, pitch, yaw = camera(16000.0, 5000.0, cx, 60.0, 1920.0, 1080.0, 32, 0)
                assert 0 < sign * yaw <= 52 and abs(pitch) <= 26
                for x in (0.0, 16000.0):
                    for y in (0.0, 5000.0):
                        assert t.m13() * x + t.m23() * y + t.m33() >= 0.36
                        point = t.map(QPointF(x, y))
                        assert math.isfinite(point.x()) and math.isfinite(point.y())
            tp.apply_config({"persp_x_strength": 0, "persp_y_strength": 0})
            t, pitch, yaw = camera(*center, 32, 0)
            assert t.isIdentity() and pitch == yaw == 0.0

            # Orbital focus-center mode wraps 3D yaw/pitch around the chosen region & optionally avoids it.
            tp.setGeometry(0, 0, 1600, 900)
            tp.apply_config(
                {
                    "art_style": "classic_bus_3d",
                    "perspective_enabled": True,
                    "persp_x_strength": 44,
                    "persp_y_strength": 51,
                    "focus_3d_enabled": True,
                    "focus_3d_avoid": True,
                    "focus_3d_area": {"left": 0.35, "top": 0.25, "right": 0.65, "bottom": 0.75},
                    "random_position": True,
                    "visible_subtitle_count": 3,
                }
            )
            _, p_tl, y_tl = camera(600.0, 140.0, 220.0, 120.0, 1600.0, 900.0, 10, 0)
            _, p_tr, y_tr = camera(600.0, 140.0, 1380.0, 120.0, 1600.0, 900.0, 10, 0)
            _, p_bl, y_bl = camera(600.0, 140.0, 220.0, 780.0, 1600.0, 900.0, 10, 0)
            _, p_br, y_br = camera(600.0, 140.0, 1380.0, 780.0, 1600.0, 900.0, 10, 0)
            assert y_tl < 0 < y_tr and y_bl < 0 < y_br
            assert p_tl < 0 < p_bl and p_tr < 0 < p_br

            tp.set_overlay_visible(True)
            tp.set_focus_area_preview({"left": 0.35, "top": 0.25, "right": 0.65, "bottom": 0.75}, avoid=True)
            tp.update_frame(_sample_frame("teleprompter", line_index=0, text="星海环绕中心区域", translation="Orbiting center"))
            qapp.processEvents()
            assert not tp.grab().isNull()
            tp.set_overlay_visible(False)
        finally:
            tp.close()


    def test_desktop_bar_hover_does_not_dim_lyric_at_96_and_102(self, qapp) -> None:
        helper = _StubOverlayHelper()
        bar = DesktopBarWindow(overlay_helper=helper)
        try:
            frame = _sample_frame(
                "desktop_bar",
                line_index=0,
                text="此刻星河倾泻在桌面之上",
                translation="Starlight pours across the desktop",
                bilingual_mode="bilingual",
            )
            for h in (96, 102):
                bar.apply_config(
                    {
                        "width": 780,
                        "height": h,
                        "backdrop": "glass",
                        "two_line": True,
                        "locked": False,
                        "bilingual_mode": "bilingual",
                    }
                )
                bar.set_overlay_visible(True)
                bar.update_frame(frame)
                bar.transition = "none"
                qapp.processEvents()

                # Toolbar stays strictly above lyric band -> _hover_dims_lyric MUST be False
                assert bar._hover_dims_lyric is False
                assert (bar._toolbar_btn_y + 26.0) <= bar.upper_y

                # Compare lyric region peak luminance between resting and hover=True, hover_alpha=1.0
                bar.hover = False
                bar.hover_alpha = 0.0
                bar.hover_target = 0.0
                bar._place_controls()
                qapp.processEvents()
                img_rest = bar.grab().toImage()

                bar.hover = True
                bar.hover_alpha = 1.0
                bar.hover_target = 1.0
                bar._place_controls()
                qapp.processEvents()
                assert all(btn.isVisible() for btn in bar._buttons)
                img_hover = bar.grab().toImage()

                lyric_top = int(bar.upper_y)
                max_rest = 0
                max_hover = 0
                for y in range(lyric_top, img_hover.height() - 2, 2):
                    for x in range(60, img_hover.width() - 60, 4):
                        c_r = img_rest.pixelColor(x, y)
                        c_h = img_hover.pixelColor(x, y)
                        lum_r = (c_r.red() * 3 + c_r.green() * 6 + c_r.blue()) // 10
                        lum_h = (c_h.red() * 3 + c_h.green() * 6 + c_h.blue()) // 10
                        if lum_r > max_rest:
                            max_rest = lum_r
                        if lum_h > max_hover:
                            max_hover = lum_h

                assert max_rest >= 180
                assert max_hover >= 180
                assert abs(max_hover - max_rest) <= 12

            # Sanity check: ultra-compact height where toolbar overlaps lyrics still engages dimming
            bar.apply_config({"width": 780, "height": 52, "backdrop": "glass", "two_line": True, "locked": False})
            qapp.processEvents()
            assert bar._hover_dims_lyric is True
        finally:
            bar.set_overlay_visible(False)
            bar.close()

    def test_teleprompter_fullscreen_bounds_guide_font_single_line_classic_bus_and_legacy_controls(
        self, qapp, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from PySide6.QtGui import QFont as RealQFont
        from PySide6.QtGui import QImage, QPainter
        from wuxian_lyric.overlays import teleprompter_window as tp_mod

        helper = _StubOverlayHelper()
        tp = TeleprompterWindow(window_helper=helper)
        try:
            tp.set_overlay_visible(True)
            tp.setGeometry(0, 0, 1280, 720)
            tp.resize(1280, 720)

            # 1. Fullscreen 100% bounds: region_safe_pct=0 reaches exact (0..1280, 0..720),
            #    region_safe_pct=3 insets exactly 3% on each side!
            full_area = DisplayAreaConfig(DisplayAreaAnchor.CENTER, 100)
            tp.apply_config({"display_area": {"anchor": "center", "percent": 100}, "region_safe_pct": 0})
            b0 = tp._current_display_bounds(full_area)
            assert (b0.left, b0.top, b0.right, b0.bottom) == (0.0, 0.0, 1280.0, 720.0)

            tp.apply_config({"region_safe_pct": 3})
            b3 = tp._current_display_bounds(full_area)
            assert b3.left == pytest.approx(1280.0 * 0.03)
            assert b3.top == pytest.approx(720.0 * 0.03)
            assert b3.right == pytest.approx(1280.0 * 0.97)
            assert b3.bottom == pytest.approx(720.0 * 0.97)

            # 2. Guide badge MUST use system UI font (NEVER decorative self._font_family) & never clip!
            deco_font = "DecorativeCalligraphyNeverForGuidePill"
            tp.apply_config({"font_family": deco_font, "region_safe_pct": 0})
            seen_families: list[str] = []

            class _TrackingQFont(RealQFont):
                def __init__(self, *args, **kwargs):
                    if args and isinstance(args[0], str):
                        seen_families.append(args[0])
                    super().__init__(*args, **kwargs)

            monkeypatch.setattr(tp_mod, "QFont", _TrackingQFont)
            img = QImage(1280, 720, QImage.Format.Format_ARGB32_Premultiplied)
            img.fill(Qt.GlobalColor.transparent)
            p = QPainter(img)
            try:
                tp._draw_area_guide(p, b0, full_area, 1.0)
            finally:
                p.end()
            monkeypatch.setattr(tp_mod, "QFont", RealQFont)

            assert deco_font not in seen_families
            assert tp._last_guide_pill_rect.height() >= 30.0
            assert tp._last_guide_pill_rect.left() >= b0.left and tp._last_guide_pill_rect.right() <= b0.right
            assert tp._last_guide_pill_rect.top() >= b0.top and tp._last_guide_pill_rect.bottom() <= b0.bottom

            # 3. Classic single-line sweeping diagonal: a 14-char Chinese sentence at 30° stays on
            #    ONE monotonic sweeping diagonal (NOT prematurely chopped into multi-row stacks!).
            tp.apply_config(
                {
                    "art_style": "classic_bus",
                    "font_family": "Microsoft YaHei",
                    "base_font_size": 42,
                    "letter_spacing": 8,
                    "tilt_enabled": True,
                    "angle_min": 30,
                    "angle_max": 30,
                    "horizontal_wrap": True,
                    "bilingual_mode": "original",
                    "entrance_style": "fade",
                    "exit_style": "blur_decay",
                    "exit_profiles": {"blur_decay": {"fade_ms": 1350, "flavor": 0.85}},
                    "lyric_opacity": 40,
                    "font_weight": 80,
                    "font_bold": False,
                    "rise_speed": 4,
                    "char_random_enabled": True,
                    "char_size_scope": "absolute",
                    "char_size_min": 22,
                    "char_size_max": 52,
                    "typography_seed": 111,
                }
            )
            tp.setGeometry(0, 0, 1280, 720)
            sentence_14 = "十四字长句在斜向舞台优雅展开"
            assert len(sentence_14) == 14
            tp.update_frame(_sample_frame("teleprompter", line_index=0, text=sentence_14, bilingual_mode="original"))
            qapp.processEvents()

            blk = tp._entries[-1].block
            prims = [g for g in blk.glyphs if not g.is_sub]
            assert len(prims) == 14
            # Single sweeping diagonal -> strictly monotonically advancing x and monotonically increasing baseline (+30°)
            xs = [g.x for g in prims]
            ys = [g.baseline for g in prims]
            assert all(xs[i + 1] > xs[i] for i in range(len(xs) - 1))
            assert all(ys[i + 1] > ys[i] for i in range(len(ys) - 1))

            # 4. Asymmetric angle_min/max (15..25°), lyric_opacity, font_weight, rise_speed, exit_profiles
            assert blk.exit_ms == LyricMotionEngine.exit_duration_ms(ExitStyle.BLUR_DECAY, 1350)
            assert blk.exit_flavor == pytest.approx(0.85, abs=1e-4)
            assert tp._lyric_opacity == 40
            assert tp._rise_speed == 4

            bold_w = tp._make_font(40.0).weight()
            tp.apply_config({"font_weight": 20, "font_bold": False})
            thin_w = tp._make_font(40.0).weight()
            assert bold_w > thin_w

            tp.apply_config({"angle_min": 15, "angle_max": 25})
            for idx in range(5):
                tilt_deg, _, _ = tp._resolve_line_transform(12345 + idx, idx)
                assert 15.0 <= tilt_deg <= 25.0

            # 5. typography_seed reroll produces distinct per-character size sequence
            sizes_seed_111 = [round(g.size_px, 2) for g in prims]
            tp.apply_config({"typography_seed": 222})
            tp.update_frame(_sample_frame("teleprompter", line_index=1, text=sentence_14, bilingual_mode="original"))
            qapp.processEvents()
            prims_222 = [g for g in tp._entries[-1].block.glyphs if not g.is_sub]
            sizes_seed_222 = [round(g.size_px, 2) for g in prims_222]
            assert sizes_seed_111 != sizes_seed_222
            assert not tp.grab().isNull()
        finally:
            tp.set_overlay_visible(False)
            tp.close()

    def test_gpt_audit_p1_02_p1_03_p1_04_p2_05_teleprompter_regressions(self, qapp) -> None:
        from PySide6.QtCore import QRectF

        helper = _StubOverlayHelper()
        tp = TeleprompterWindow(window_helper=helper)
        try:
            tp.set_overlay_visible(True)
            tp.setGeometry(0, 0, 1280, 720)
            tp.resize(1280, 720)

            # P1-02: line_size_overrides list [min_pt, max_pt] + preserved original_index after intro filtering
            frame_ov = _sample_frame("teleprompter", line_index=0, text="单行覆写测试", bilingual_mode="original")
            assert frame_ov.current_line is not None
            object.__setattr__(frame_ov.current_line, "original_index", 5)
            track_key = frame_ov.track.identity_key

            tp.apply_config(
                {
                    "art_style": "classic_bus",
                    "base_font_size": 30,
                    "char_random_enabled": False,
                    "line_size_enabled": True,
                    "line_size_overrides": {track_key: {"5": [72, 72]}},
                    "display_area": {"anchor": "center", "percent": 100},
                    "bilingual_mode": "original",
                }
            )
            tp.setGeometry(0, 0, 1280, 720)
            tp.update_frame(frame_ov)
            qapp.processEvents()
            assert tp._entries[-1].override_line_index == 5
            avg_px = sum(g.size_px for g in tp._entries[-1].block.glyphs) / len(tp._entries[-1].block.glyphs)
            assert avg_px >= 85.0  # 72pt * 1.333 ~= 96px, far above base 30px!

            # P1-03: 3+ cycle classic_bus wrap in a 30%-height Display Area keeps distinct non-collapsing lanes
            area_30_cfg = DisplayAreaConfig(DisplayAreaAnchor.CENTER, 30)
            tp.apply_config(
                {
                    "art_style": "classic_bus",
                    "base_font_size": 46,
                    "letter_spacing": 14,
                    "char_random_enabled": False,
                    "line_size_enabled": False,
                    "tilt_enabled": True,
                    "angle_min": 20,
                    "angle_max": 20,
                    "horizontal_wrap": True,
                    "region_safe_pct": 0,
                    "display_area": {"anchor": "center", "percent": 30},
                    "bilingual_mode": "original",
                    "visible_subtitle_count": 1,
                }
            )
            tp.setGeometry(0, 0, 1280, 720)
            area_30 = tp._current_display_bounds(area_30_cfg)
            long_text = "星海航道在斜向回流舞台上跨越三轮平行阶梯依然清晰分明绝不塌陷挤压在同边缘"
            tp.update_frame(_sample_frame("teleprompter", line_index=1, text=long_text, bilingual_mode="original"))
            qapp.processEvents()
            wrap_blk = tp._entries[-1].block
            # Strictly inside 30%-height Display Area
            assert wrap_blk.box.left() >= area_30.left - 1.0
            assert wrap_blk.box.right() <= area_30.right + 1.0
            assert wrap_blk.box.top() >= area_30.top - 1.0
            assert wrap_blk.box.bottom() <= area_30.bottom + 1.0
            # Detect wrap cycle starts (where glyph x resets leftward) and verify distinct non-collapsing lanes
            prims = [g for g in wrap_blk.glyphs if not g.is_sub]
            cycle_starts = [0] + [i for i in range(1, len(prims)) if prims[i].x < prims[i - 1].x - 20.0]
            assert len(cycle_starts) >= 3
            lane_ys = [prims[idx].baseline for idx in cycle_starts]
            assert all((lane_ys[i + 1] - lane_ys[i]) > 15.0 for i in range(len(lane_ys) - 1))

            # P1-04: monotonic audio_emphasis_scale_pct in 100..200 + dynamic edge-safe surge clamp
            tp.apply_config({"audio_emphasis_enabled": True, "audio_emphasis_scale_pct": 50})
            assert tp._audio_emphasis_scale_pct == 100
            tp.apply_config({"audio_emphasis_scale_pct": 200})
            assert tp._audio_emphasis_scale_pct == 200

            # Box touching area edge -> surge scale MUST clamp to 1.00 (never expand outside area!)
            edge_box = QRectF(area_30.left, area_30.top, 400.0, area_30.height)
            c_edge, sx_edge, sy_edge = tp._compute_safe_emphasis_transform(edge_box, area_30, 2.0, 5.0, 5.0)
            assert c_edge == pytest.approx(1.0) and sx_edge == 0.0 and sy_edge == 0.0

            # Box centered with 20px vertical margin -> surge scale expands safely without overflowing area
            mid_box = QRectF(area_30.left + 200.0, area_30.top + 20.0, 300.0, area_30.height - 40.0)
            c_mid, _, _ = tp._compute_safe_emphasis_transform(mid_box, area_30, 2.0, 0.0, 0.0)
            assert 1.0 < c_mid < 2.0
            assert mid_box.height() * c_mid <= area_30.height + 0.5

            # P2-05: min_stay_max_extra_hold caps retiring stack beyond visible_subtitle_count
            tp.clear_lyrics()
            tp.apply_config(
                {
                    "visible_subtitle_count": 1,
                    "min_stay_ms": 5000,
                    "min_stay_max_extra_hold": 1,
                    "exit_style": "fade",
                }
            )
            for idx in range(5):
                tp.update_frame(_sample_frame("teleprompter", line_index=10 + idx, text=f"队列句{idx}", bilingual_mode="original"))
            assert len(tp._entries) <= 2  # 1 active + at most 1 extra retiring held entry!
            assert tp._entries[-1].line_index == 14

            # Arbitrary user fade_ms (0 ms, 40 ms, 18000 ms) must never be capped at 120..2500 ms,
            # and actively fading lines with long fade_ms are retained cleanly without abrupt 3-line snap-deletion!
            assert LyricMotionEngine.exit_duration_ms(ExitStyle.FADE, 0) == 0
            assert LyricMotionEngine.exit_duration_ms(ExitStyle.FADE, 40) == 40
            assert LyricMotionEngine.exit_duration_ms(ExitStyle.FADE, 18000) == 18000
            assert LyricMotionEngine.exit_duration_ms(ExitStyle.BLUR_DECAY, 10000) == 13500
            tp.clear_lyrics()
            tp.apply_config(
                {
                    "visible_subtitle_count": 1,
                    "min_stay_ms": 0,
                    "min_stay_max_extra_hold": 3,
                    "exit_style": "fade",
                    "exit_profiles": {},
                    "fade_ms": 18000,
                }
            )
            for idx in range(6):
                tp.update_frame(_sample_frame("teleprompter", line_index=20 + idx, text=f"长退场句{idx}", bilingual_mode="original"))
            assert len(tp._entries) == 6
            assert tp._entries[-1].block.exit_ms == 18000
        finally:
            tp.set_overlay_visible(False)
            tp.close()

    def test_slice89_fast_lyrics_seek_freeze_paused_attach_and_graceful_fade_out(self, qapp) -> None:
        helper = _StubOverlayHelper()
        tp = TeleprompterWindow(window_helper=helper)
        try:
            tp.set_overlay_visible(True)
            tp.setGeometry(0, 0, 1280, 720)
            tp.resize(1280, 720)
            tp.apply_config(
                {
                    "art_style": "classic_bus",
                    "bilingual_mode": "original",
                    "base_font_size": 42,
                    "entrance_style": "fade",
                    "exit_style": "fade",
                    "stagger_ms": 48,
                    "min_stay_ms": 1800,
                    "visible_subtitle_count": 2,
                }
            )

            # 1. Fast 15-char / 650ms classic_bus line finishes entrance within budget (step < 65ms, adapted attack < 220ms)
            fast_text = "十五个汉字快速滑过舞台边缘的星"
            assert len(fast_text) == 15
            track = TrackInfo(title="Fast Track", artist="Runner", duration_ms=180000, track_id="fast-1")
            fast_line0 = LyricLine(1000, 1650, fast_text)
            fast_line1 = LyricLine(1650, 2300, "第二句极速衔接")
            fast_line2 = LyricLine(2300, 3000, "第三句跳跃到达")

            f_fast0 = ActiveLyricFrame(
                mode="teleprompter",
                track=track,
                position_ms=1050,
                lyric_position_ms=1050,
                is_playing=True,
                paused_hidden=False,
                line_index=0,
                current_line=fast_line0,
                next_line=fast_line1,
                primary_text=fast_line0.text,
                secondary_text="",
                words=(),
                word_progress=0.1,
                bilingual_mode="original",
                climax_energy=0.0,
                cover_bytes=b"",
                lyric_revision=1,
            )
            tp.update_frame(f_fast0)
            qapp.processEvents()
            blk0 = tp._entries[-1].block
            prims0 = [g for g in blk0.glyphs if not g.is_sub]
            assert len(prims0) == 15
            assert blk0.entry_ms <= 650
            assert blk0.attack_ms < 220
            steps = [prims0[i + 1].delay_ms - prims0[i].delay_ms for i in range(len(prims0) - 1)]
            assert max(steps) < 65

            # +2 forward jump NEVER wipes _entries and completes outgoing line reveal
            f_fast2 = ActiveLyricFrame(
                mode="teleprompter",
                track=track,
                position_ms=2350,
                lyric_position_ms=2350,
                is_playing=True,
                paused_hidden=False,
                line_index=2,
                current_line=fast_line2,
                next_line=None,
                primary_text=fast_line2.text,
                secondary_text="",
                words=(),
                word_progress=0.1,
                bilingual_mode="original",
                climax_energy=0.0,
                cover_bytes=b"",
                lyric_revision=1,
            )
            tp.update_frame(f_fast2)
            assert len(tp._entries) == 2
            assert tp._entries[0].max_reveal_ms >= float(tp._entries[0].block.entry_ms)

            # 2. Real seek_detected=True freezes visible prefix & retires immediately without wiping entries
            tp.clear_lyrics()
            tp.update_frame(f_fast0)
            tp._entries[0].born_ms = tp._now_ms() - 150.0  # partial reveal (~150ms)
            seek_line = LyricLine(25000, 29000, "拖动进度条后的全新段落")
            f_seek = ActiveLyricFrame(
                mode="teleprompter",
                track=track,
                position_ms=25600,
                lyric_position_ms=25600,
                is_playing=True,
                paused_hidden=False,
                line_index=8,
                current_line=seek_line,
                next_line=None,
                primary_text=seek_line.text,
                secondary_text="",
                words=(),
                word_progress=0.15,
                bilingual_mode="original",
                climax_energy=0.0,
                cover_bytes=b"",
                lyric_revision=1,
                seek_detected=True,
            )
            tp.update_frame(f_seek)
            assert len(tp._entries) == 2
            old_entry, new_entry = tp._entries[0], tp._entries[1]
            assert old_entry.frozen_reveal_ms is not None
            assert old_entry.fade_at_ms is not None and old_entry.fade_at_ms <= tp._now_ms() + 10.0
            assert new_entry.started_by_seek is True

            # 3. Paused-attach (is_playing=False) on Frame 0 produces non-zero visible reveal immediately & resumes cleanly
            tp.clear_lyrics()
            paused_line = LyricLine(10000, 15000, "暂停附着首帧立即可见")
            f_paused = ActiveLyricFrame(
                mode="teleprompter",
                track=track,
                position_ms=10500,
                lyric_position_ms=10500,
                is_playing=False,
                paused_hidden=False,
                line_index=3,
                current_line=paused_line,
                next_line=None,
                primary_text=paused_line.text,
                secondary_text="",
                words=(),
                word_progress=0.1,
                bilingual_mode="original",
                climax_energy=0.0,
                cover_bytes=b"",
                lyric_revision=1,
            )
            tp.update_frame(f_paused)
            assert len(tp._entries) == 1
            p_entry = tp._entries[0]
            rev_paused = tp._compute_entry_reveal_ms(
                p_entry, is_active=True, age_ms=0.0, eff_pos_ms=10500.0, update_watermark=False
            )
            assert rev_paused > 0.0

            # Resuming Play advances reveal cleanly past paused offset
            f_resumed = ActiveLyricFrame(
                mode="teleprompter",
                track=track,
                position_ms=10800,
                lyric_position_ms=10800,
                is_playing=True,
                paused_hidden=False,
                line_index=3,
                current_line=paused_line,
                next_line=None,
                primary_text=paused_line.text,
                secondary_text="",
                words=(),
                word_progress=0.16,
                bilingual_mode="original",
                climax_energy=0.0,
                cover_bytes=b"",
                lyric_revision=1,
            )
            tp.update_frame(f_resumed)
            p_entry.born_ms -= 400.0
            rev_resumed = tp._compute_entry_reveal_ms(
                p_entry, is_active=True, age_ms=400.0, eff_pos_ms=10800.0, update_watermark=False
            )
            assert rev_resumed > rev_paused

            # 4. graceful_fade_out() disarms min_stay_ms and auto-hides TeleprompterWindow once _entries finishes exiting
            tp.apply_config({"min_stay_ms": 5000})
            tp.graceful_fade_out(hide_when_done=True)
            assert tp.is_fading_out is True
            assert tp.isVisible() is True
            assert tp._entries[0].fade_at_ms is not None and tp._entries[0].fade_at_ms <= tp._now_ms() + 10.0

            for e in tp._entries:
                e.fade_at_ms = tp._now_ms() - (e.block.exit_ms + 50.0)
            tp._on_anim_tick()
            tp.grab()
            qapp.processEvents()
            assert tp.isVisible() is False
            assert tp._entries == []
        finally:
            tp.set_overlay_visible(False)
            tp.close()

    def test_audit100_p1_01_p1_02_p2_01_p2_02_p2_03_regressions(self, qapp) -> None:
        helper = _StubOverlayHelper()
        tp = TeleprompterWindow(window_helper=helper)
        track = TrackInfo(title="Audit Track", artist="QA", duration_ms=240000, track_id="aud-1")
        try:
            tp.set_overlay_visible(True)
            tp.setGeometry(0, 0, 1280, 720)
            tp.resize(1280, 720)
            tp.apply_config(
                {
                    "art_style": "classic_bus",
                    "bilingual_mode": "original",
                    "base_font_size": 42,
                    "entrance_style": "fade",
                    "exit_style": "fade",
                    "fade_ms": 600,
                    "min_stay_ms": 1800,
                    "visible_subtitle_count": 2,
                }
            )

            # P1-01: Pre-seek position freeze on forward seek (+30s), backward seek, AND backward seek before line 0
            wbw_words = (
                LyricWord(10000, 11000, "星"),
                LyricWord(11000, 12000, "海"),
                LyricWord(12000, 13000, "漫"),
                LyricWord(13000, 14000, "游"),
            )
            wbw_line = LyricLine(10000, 14000, "星海漫游", words=wbw_words)
            f_mid = ActiveLyricFrame(
                mode="teleprompter",
                track=track,
                position_ms=11500,
                lyric_position_ms=11500,
                is_playing=True,
                paused_hidden=False,
                line_index=2,
                current_line=wbw_line,
                next_line=None,
                primary_text=wbw_line.text,
                secondary_text="",
                words=wbw_words,
                word_progress=0.375,
                bilingual_mode="original",
                climax_energy=0.0,
                cover_bytes=b"",
                lyric_revision=1,
            )

            # (a) Forward seek +30s MUST freeze at ~1500ms pre-seek reveal (NEVER snap to full / 31500ms!)
            tp.update_frame(f_mid)
            fwd_line = LyricLine(41000, 45000, "三十秒后的新歌词")
            f_fwd = ActiveLyricFrame(
                mode="teleprompter",
                track=track,
                position_ms=41500,
                lyric_position_ms=41500,
                is_playing=True,
                paused_hidden=False,
                line_index=10,
                current_line=fwd_line,
                next_line=None,
                primary_text=fwd_line.text,
                secondary_text="",
                words=(),
                word_progress=0.1,
                bilingual_mode="original",
                climax_energy=0.0,
                cover_bytes=b"",
                lyric_revision=1,
                seek_detected=True,
            )
            tp.update_frame(f_fwd)
            assert len(tp._entries) == 2
            old_fwd = tp._entries[0]
            assert old_fwd.frozen_reveal_ms is not None
            assert 1400.0 <= old_fwd.frozen_reveal_ms <= 2000.0
            assert old_fwd.fade_at_ms is not None and old_fwd.fade_at_ms <= tp._now_ms() + 10.0

            # (b) Backward seek MUST freeze pre-seek prefix (~1500ms), NEVER wipe to 0.0!
            tp.clear_lyrics()
            tp.update_frame(f_mid)
            bwd_line = LyricLine(2000, 5000, "回到前面的段落")
            f_bwd = ActiveLyricFrame(
                mode="teleprompter",
                track=track,
                position_ms=2200,
                lyric_position_ms=2200,
                is_playing=True,
                paused_hidden=False,
                line_index=0,
                current_line=bwd_line,
                next_line=None,
                primary_text=bwd_line.text,
                secondary_text="",
                words=(),
                word_progress=0.05,
                bilingual_mode="original",
                climax_energy=0.0,
                cover_bytes=b"",
                lyric_revision=1,
                seek_detected=True,
            )
            tp.update_frame(f_bwd)
            old_bwd = tp._entries[0]
            assert old_bwd.frozen_reveal_ms is not None
            assert 1400.0 <= old_bwd.frozen_reveal_ms <= 2000.0

            # (c) Backward seek BEFORE line 0 (line_index=-1 / empty text) freezes pre-seek prefix & retires immediately
            tp.clear_lyrics()
            tp.update_frame(f_mid)
            f_pre0 = ActiveLyricFrame(
                mode="teleprompter",
                track=track,
                position_ms=200,
                lyric_position_ms=200,
                is_playing=True,
                paused_hidden=False,
                line_index=-1,
                current_line=None,
                next_line=wbw_line,
                primary_text="",
                secondary_text="",
                words=(),
                word_progress=0.0,
                bilingual_mode="original",
                climax_energy=0.0,
                cover_bytes=b"",
                lyric_revision=1,
                seek_detected=True,
            )
            tp.update_frame(f_pre0)
            assert len(tp._entries) == 1
            old_pre0 = tp._entries[0]
            assert old_pre0.frozen_reveal_ms is not None
            assert 1400.0 <= old_pre0.frozen_reveal_ms <= 2000.0
            assert old_pre0.fade_at_ms is not None and old_pre0.fade_at_ms <= tp._now_ms() + 10.0

            # P1-02: Fast bilingual lines in both classic styles, including 3D typewriter.
            p20 = "二十个汉字极速飞跃星海舞台之上闪耀光芒呀"
            s20 = "Twenty chars zooming across stage"
            assert len(p20) == 20
            fast_words = tuple(
                LyricWord(1000 + i * 18, 1000 + (i + 1) * 18, ch) for i, ch in enumerate(p20)
            )
            fast_next = LyricLine(1400, 1900, "下一句")

            for label, art_style, ent_style, words_arg in (
                ("classic_ordinary", "classic_bus", "fade", ()),
                ("classic_wbw", "classic_bus", "fade", fast_words),
                ("classic_bus_3d_typewriter", "classic_bus_3d", "typewriter", ()),
            ):
                tp.clear_lyrics()
                tp.apply_config(
                    {
                        "art_style": art_style,
                        "bilingual_mode": "bilingual",
                        "entrance_style": ent_style,
                        "exit_style": "fade",
                        "fade_ms": 0,
                        "stagger_ms": 48,
                    }
                )
                fast_line = LyricLine(1000, 1400, p20, translation=s20, words=words_arg)
                f_fast = ActiveLyricFrame(
                    mode="teleprompter",
                    track=track,
                    position_ms=1020,
                    lyric_position_ms=1020,
                    is_playing=True,
                    paused_hidden=False,
                    line_index=0,
                    current_line=fast_line,
                    next_line=fast_next,
                    primary_text=p20,
                    secondary_text=s20,
                    words=words_arg,
                    word_progress=0.05,
                    bilingual_mode="bilingual",
                    climax_energy=0.0,
                    cover_bytes=b"",
                    lyric_revision=2,
                )
                tp.update_frame(f_fast)
                blk = tp._entries[-1].block
                assert any(g.is_sub for g in blk.glyphs) and any(not g.is_sub for g in blk.glyphs)
                max_finish = max(g.delay_ms for g in blk.glyphs) + blk.attack_ms
                assert max_finish <= 400, f"{label}: max_finish={max_finish} > 400"
                assert blk.entry_ms <= 400, f"{label}: entry_ms={blk.entry_ms} > 400"

            # P1-02 residual: 400ms / 20-char uniform 20ms word-timed line keeps exact primary delays [0, 20, ..., 380]
            # with attack_ms <= 20, max(delay_ms) + attack_ms <= 400, and block.entry_ms <= 400!
            uniform_words = tuple(
                LyricWord(1000 + i * 20, 1000 + (i + 1) * 20, ch) for i, ch in enumerate(p20)
            )
            tp.clear_lyrics()
            tp.apply_config(
                {
                    "art_style": "classic_bus",
                    "bilingual_mode": "original",
                    "entrance_style": "fade",
                    "exit_style": "fade",
                    "fade_ms": 0,
                    "stagger_ms": 48,
                }
            )
            u_line = LyricLine(1000, 1400, p20, words=uniform_words)
            tp.update_frame(
                ActiveLyricFrame(
                    mode="teleprompter",
                    track=track,
                    position_ms=1010,
                    lyric_position_ms=1010,
                    is_playing=True,
                    paused_hidden=False,
                    line_index=0,
                    current_line=u_line,
                    next_line=fast_next,
                    primary_text=p20,
                    secondary_text="",
                    words=uniform_words,
                    word_progress=0.025,
                    bilingual_mode="original",
                    climax_energy=0.0,
                    cover_bytes=b"",
                    lyric_revision=4,
                )
            )
            u_blk = tp._entries[-1].block
            u_prims = [g for g in u_blk.glyphs if not g.is_sub]
            assert [g.delay_ms for g in u_prims] == [i * 20 for i in range(20)]
            assert u_blk.attack_ms <= 20
            assert max(g.delay_ms for g in u_blk.glyphs) + u_blk.attack_ms <= 400
            assert u_blk.entry_ms <= 400

            # P2-01: Stale queued _finish_fade_out_hide(stale_gen) cancelled if playback resumes before callback fires
            tp.clear_lyrics()
            tp.apply_config({"art_style": "classic_bus", "bilingual_mode": "original", "fade_ms": 500})
            tp.set_overlay_visible(True)
            tp.update_frame(f_mid)
            tp.graceful_fade_out(hide_when_done=True)
            stale_gen = tp._fade_out_gen
            for e in tp._entries:
                e.fade_at_ms = tp._now_ms() - (e.block.exit_ms + 50.0)
            # Playback resumes BEFORE the queued singleShot(0, _finish_fade_out_hide(stale_gen)) runs
            tp.update_frame(f_fwd)
            tp._finish_fade_out_hide(stale_gen)
            assert tp.isVisible() is True
            assert len(tp._entries) >= 1

            # P2-03: Fast 400ms lines + fade_ms=30000 + min_stay_ms=1752 preserves held lines & bounds total <= 40
            tp.clear_lyrics()
            tp.apply_config(
                {
                    "art_style": "classic_bus",
                    "bilingual_mode": "original",
                    "fade_ms": 30000,
                    "min_stay_ms": 1752,
                    "min_stay_max_extra_hold": 3,
                    "visible_subtitle_count": 2,
                    "exit_style": "fade",
                }
            )
            for idx in range(12):
                ln = LyricLine(idx * 400, (idx + 1) * 400, f"高速长退场歌词第{idx}行")
                tp.update_frame(
                    ActiveLyricFrame(
                        mode="teleprompter",
                        track=track,
                        position_ms=idx * 400 + 50,
                        lyric_position_ms=idx * 400 + 50,
                        is_playing=True,
                        paused_hidden=False,
                        line_index=idx,
                        current_line=ln,
                        next_line=None,
                        primary_text=ln.text,
                        secondary_text="",
                        words=(),
                        word_progress=0.1,
                        bilingual_mode="original",
                        climax_energy=0.0,
                        cover_bytes=b"",
                        lyric_revision=3,
                    )
                )
            now_chk = tp._now_ms()
            unfaded_cnt = sum(1 for e in tp._entries if e.fade_at_ms is None)
            held_cnt = sum(1 for e in tp._entries if e.fade_at_ms is not None and e.fade_at_ms > now_chk)
            assert unfaded_cnt == 2
            assert held_cnt == 3
            assert len(tp._entries) == 5

            # Pushing 50 more fast lines keeps total entries strictly bounded <= 40
            for idx in range(12, 62):
                ln = LyricLine(idx * 400, (idx + 1) * 400, f"连续压测句{idx}")
                tp.update_frame(
                    ActiveLyricFrame(
                        mode="teleprompter",
                        track=track,
                        position_ms=idx * 400 + 50,
                        lyric_position_ms=idx * 400 + 50,
                        is_playing=True,
                        paused_hidden=False,
                        line_index=idx,
                        current_line=ln,
                        next_line=None,
                        primary_text=ln.text,
                        secondary_text="",
                        words=(),
                        word_progress=0.1,
                        bilingual_mode="original",
                        climax_energy=0.0,
                        cover_bytes=b"",
                        lyric_revision=3,
                    )
                )
            assert len(tp._entries) <= 40
        finally:
            tp.set_overlay_visible(False)
            tp.close()

        # P2-02: Desktop Bar & Dynamic Island cancelling fade-out on rapid consecutive update_frame()
        # MUST NOT reset _fade_started on subsequent frames once already fading toward 1.0!
        bar = DesktopBarWindow(overlay_helper=_StubOverlayHelper())
        isl = DynamicIslandWindow(overlay_helper=_StubOverlayHelper())
        try:
            for mode_id, surface in (("desktop_bar", bar), ("dynamic_island", isl)):
                surface.set_overlay_visible(True)
                frame_live = _sample_frame(mode_id, bilingual_mode="bilingual")
                surface.update_frame(frame_live)
                qapp.processEvents()
                surface.graceful_fade_out(hide_when_done=True, duration_sec=0.5)
                surface.fade = 0.5
                assert surface.is_fading_out is True

                # First active frame cancels fade-out and starts fade-in toward 1.0
                surface.update_frame(frame_live)
                assert surface.is_fading_out is False
                assert surface._fade_anim_active is True and surface._fade_target >= 0.99
                surface._fade_started -= 0.08
                recorded_start = surface._fade_started

                # Rapid second active frame MUST NOT reset _fade_started!
                surface.update_frame(frame_live)
                assert abs(surface._fade_started - recorded_start) < 1e-6
        finally:
            bar.set_overlay_visible(False)
            bar.close()
            isl.set_overlay_visible(False)
            isl.close()

    def test_slice118_exit_stutter_and_240hz_perf_fixes(
        self, qapp, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        from PySide6.QtCore import QRect
        from wuxian_lyric.overlays import desktop_bar_window as bar_mod
        from wuxian_lyric.overlays import dynamic_island_window as isl_mod
        from wuxian_lyric.overlays import teleprompter_window as tp_mod

        track = TrackInfo(title="Perf Track", artist="240Hz", duration_ms=200000, track_id="perf-240")
        tp = TeleprompterWindow(window_helper=_StubOverlayHelper())
        bar = DesktopBarWindow(overlay_helper=_StubOverlayHelper())
        isl = DynamicIslandWindow(overlay_helper=_StubOverlayHelper())
        try:
            tp.set_overlay_visible(True)
            tp.setGeometry(0, 0, 2560, 1600)
            tp.resize(2560, 1600)

            # 1. Immutable H54 birth depth: depth_level assigned at birth never snaps on new-line / retirement,
            #    and clamps cleanly when depth_layers shrinks or depth_enabled toggles False.
            tp.apply_config(
                {
                    "art_style": "classic_bus",
                    "bilingual_mode": "original",
                    "depth_enabled": True,
                    "depth_layers": 6,
                    "visible_subtitle_count": 2,
                    "exit_style": "per_char",
                    "exit_flavor": 0.2,
                    "fade_ms": 2445,
                    "shake_intensity": 4,
                    "glow_enabled": True,
                    "glow_size": 17,
                }
            )
            lines = [
                LyricLine(0, 4000, "第一句沉浸星海"),
                LyricLine(4000, 8000, "第二句顺滑入场"),
                LyricLine(8000, 12000, "第三句退场无顿挫"),
            ]

            def _mk_frame(idx: int, pos_ms: int, nxt: LyricLine | None = None) -> ActiveLyricFrame:
                ln = lines[idx]
                return ActiveLyricFrame(
                    mode="teleprompter",
                    track=track,
                    position_ms=pos_ms,
                    lyric_position_ms=pos_ms,
                    is_playing=True,
                    paused_hidden=False,
                    line_index=idx,
                    current_line=ln,
                    next_line=nxt,
                    primary_text=ln.text,
                    secondary_text="",
                    words=(),
                    word_progress=0.2,
                    bilingual_mode="original",
                    climax_energy=0.0,
                    cover_bytes=b"",
                    lyric_revision=1,
                )

            tp.update_frame(_mk_frame(0, 200, lines[1]))
            e0 = tp._entries[0]
            d0_birth = e0.depth_level
            assert 0 <= d0_birth < 6

            tp.update_frame(_mk_frame(1, 4200, lines[2]))
            e1 = tp._entries[1]
            d1_birth = e1.depth_level
            assert e0.depth_level == d0_birth  # unchanged when 2nd line arrives

            tp.update_frame(_mk_frame(2, 8200, None))
            assert e0.fade_at_ms is not None  # 1st line retired
            assert e0.depth_level == d0_birth  # ZERO retirement snap!
            assert e1.depth_level == d1_birth

            tp.apply_config({"depth_layers": 2})
            assert all(0 <= e.depth_level < 2 for e in tp._entries)
            tp.apply_config({"depth_enabled": False})
            assert all(e.depth_level == 0 for e in tp._entries)

            # 2. Adaptive 120Hz timer (8ms >= 110Hz, 16ms at 60Hz) across all 3 overlay surfaces + single pacer
            scr_240 = SimpleNamespace(refreshRate=lambda: 240.0)
            scr_60 = SimpleNamespace(refreshRate=lambda: 60.0)

            tp._sync_anim_timer_interval(scr_240)
            assert tp._anim_timer.interval() == 8
            tp._sync_anim_timer_interval(scr_60)
            assert tp._anim_timer.interval() == 16

            monkeypatch.setattr(bar_mod.QApplication, "screenAt", staticmethod(lambda _pt: scr_240))
            bar._sync_anim_timer_interval(QPoint(0, 0))
            assert bar._anim_timer.interval() == 8
            monkeypatch.setattr(bar_mod.QApplication, "screenAt", staticmethod(lambda _pt: scr_60))
            bar._sync_anim_timer_interval(QPoint(0, 0))
            assert bar._anim_timer.interval() == 16

            monkeypatch.setattr(isl_mod.QApplication, "screenAt", staticmethod(lambda _pt: scr_240))
            isl._sync_anim_timer_interval(QPoint(0, 0))
            assert isl._anim_timer.interval() == 8
            monkeypatch.setattr(isl_mod.QApplication, "screenAt", staticmethod(lambda _pt: scr_60))
            isl._sync_anim_timer_interval(QPoint(0, 0))
            assert isl._anim_timer.interval() == 16

            # Single pacer: steady-state same-line update_frame while _anim_timer is active skips redundant update()
            tp._anim_timer.start()
            assert tp._anim_timer.isActive() is True
            upd_spy = MagicMock(wraps=tp._request_dirty_update)
            monkeypatch.setattr(tp, "_request_dirty_update", upd_spy)
            tp.update_frame(_mk_frame(2, 8280, None))
            assert upd_spy.call_count == 0
            monkeypatch.undo()

            # 3. Sprite-blitted _draw_soft_glyph() & _font_cache during per_char & blur_decay exits
            for exit_kind in ("per_char", "blur_decay"):
                tp_mod._GLYPH_SPRITE_CACHE.clear()
                tp._font_cache.clear()
                tp.clear_lyrics()
                tp.apply_config(
                    {
                        "art_style": "classic_bus",
                        "bilingual_mode": "original",
                        "exit_style": exit_kind,
                        "exit_flavor": 0.25,
                        "fade_ms": 1000,
                        "glow_enabled": True,
                        "glow_size": 14,
                    }
                )
                tp.setGeometry(0, 0, 1280, 720)
                tp.update_frame(_mk_frame(0, 500, None))
                now_ms = tp._now_ms()
                tp._entries[0].born_ms = now_ms - 3000.0
                tp._entries[0].max_reveal_ms = 3000.0
                tp._entries[0].fade_at_ms = now_ms - 300.0  # active mid-exit with ghosts / 4-pass scatter!
                pix = tp.grab()
                assert not pix.isNull()
                assert len(tp_mod._GLYPH_SPRITE_CACHE) > 0
                assert len(tp._font_cache) > 0

            # 4. Incremental next_line prewarming (<= 2 glyphs/tick) draining cleanly to 0% idle CPU
            tp_mod._GLYPH_SPRITE_CACHE.clear()
            tp._prewarm_queue.clear()
            tp._prewarm_next_key = ()
            tp.clear_lyrics()
            tp.apply_config(
                {
                    "art_style": "classic_bus",
                    "bilingual_mode": "original",
                    "shake_intensity": 0,
                    "climax_boost_enabled": False,
                    "audio_emphasis_enabled": False,
                    "karaoke_sweep": False,
                    "entrance_style": "fade",
                    "exit_style": "fade",
                }
            )
            nxt_line = LyricLine(5000, 9000, "预热下一行歌词字符")
            tp.update_frame(_mk_frame(0, 100, nxt_line))
            q_before = len(tp._prewarm_queue)
            assert q_before >= len(nxt_line.text)

            tp._on_anim_tick()
            drained_1 = q_before - len(tp._prewarm_queue)
            assert 1 <= drained_1 <= 2

            for _ in range(100):
                if not tp._prewarm_queue:
                    break
                tp._on_anim_tick()
            assert len(tp._prewarm_queue) == 0

            # Once active entry finishes revealing and prewarm queue is empty, _anim_timer stops (0% idle CPU!)
            now_idle = tp._now_ms()
            for e in tp._entries:
                e.born_ms = now_idle - (e.block.entry_ms + 500.0)
                e.max_reveal_ms = float(e.block.entry_ms + 500.0)
            tp._sync_timers(now_idle)
            assert tp._anim_timer.isActive() is False

            # 5. Dirty-region repaint: single line < 2560x1600, unions _prev_dirty_rect on vanish, partial paint clean
            tp.clear_lyrics()
            tp.setGeometry(0, 0, 2560, 1600)
            tp.resize(2560, 1600)
            tp.update_frame(_mk_frame(0, 200, None))
            dirty_sub = tp._compute_entries_dirty_rect()
            assert not dirty_sub.isEmpty()
            assert (dirty_sub.width() * dirty_sub.height()) < (2560 * 1600)

            tp._request_dirty_update(full=False)
            assert tp._prev_dirty_rect == dirty_sub

            # When entries vanish, _request_dirty_update unions with _prev_dirty_rect so vanished lyrics are cleared
            update_rects: list[QRect] = []
            orig_update = tp.update

            def _capture_update(*args):
                if args and isinstance(args[0], QRect):
                    update_rects.append(QRect(args[0]))
                return orig_update(*args)

            monkeypatch.setattr(tp, "update", _capture_update)
            tp._entries.clear()
            tp._request_dirty_update(full=False)
            assert update_rects and update_rects[-1] == dirty_sub
            assert tp._prev_dirty_rect.isEmpty()
            monkeypatch.undo()

            # Partial-rect paintEvent executes cleanly without error
            tp.update_frame(_mk_frame(1, 4200, None))
            partial_pix = tp.grab(QRect(0, 0, 240, 180))
            assert not partial_pix.isNull() and partial_pix.width() == 240 and partial_pix.height() == 180
        finally:
            tp.set_overlay_visible(False)
            tp.close()
            bar.set_overlay_visible(False)
            bar.close()
            isl.set_overlay_visible(False)
            isl.close()

    def test_slice151_end_of_song_last_line_no_replay(
        self, qapp, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from types import SimpleNamespace
        from PySide6.QtCore import QRectF
        from wuxian_lyric.core import splayer_bridge as sp_mod
        from wuxian_lyric.core.splayer_bridge import SPlayerBridge
        from wuxian_lyric.models import ParsedLyric

        helper = _StubOverlayHelper()
        tp = TeleprompterWindow(window_helper=helper)
        isl = DynamicIslandWindow(overlay_helper=helper)

        song_a = TrackInfo(title="EndSong", artist="Mili", duration_ms=180_000, track_id="end-a")
        song_b = TrackInfo(title="NextSong", artist="Mili", duration_ms=190_000, track_id="end-b")
        mid_line = LyricLine(start_ms=80_000, end_ms=85_000, text="中段测试歌词行", translation="Mid-song lyric")
        last_line = LyricLine(start_ms=170_000, end_ms=176_000, text="曲末最后一句歌词", translation="Final line of song")
        song_b_line0 = LyricLine(start_ms=1_000, end_ms=5_000, text="下一首新歌开篇", translation="Next track opening")

        def _mk(
            mode: str,
            track: TrackInfo,
            line_idx: int,
            cur: LyricLine | None,
            nxt: LyricLine | None,
            pos_ms: int,
            *,
            rev: int = 1,
            playing: bool = True,
            paused_hidden: bool = False,
            seek_detected: bool = False,
            words: tuple[LyricWord, ...] = (),
            bmode: str = "bilingual",
        ) -> ActiveLyricFrame:
            prim = cur.text if cur is not None else ""
            sec = (cur.translation if (cur is not None and bmode == "bilingual") else "")
            return ActiveLyricFrame(
                mode=mode,
                track=track,
                position_ms=pos_ms,
                lyric_position_ms=pos_ms,
                is_playing=playing,
                paused_hidden=paused_hidden,
                line_index=line_idx,
                current_line=cur,
                next_line=nxt,
                primary_text=prim,
                secondary_text=sec,
                words=words,
                word_progress=0.5,
                bilingual_mode=bmode,
                climax_energy=0.0,
                cover_bytes=b"",
                lyric_revision=rev,
                seek_detected=seek_detected,
            )

        try:
            tp.set_overlay_visible(True)
            tp.setGeometry(0, 0, 1280, 720)
            tp.resize(1280, 720)
            tp.apply_config(
                {
                    "art_style": "classic_bus",
                    "bilingual_mode": "bilingual",
                    "entrance_style": "fade",
                    "exit_style": "fade",
                    "fade_ms": 800,
                    "min_stay_ms": 1200,
                }
            )
            isl.apply_config({"bilingual_mode": "bilingual", "karaoke_sweep": True})
            isl.set_overlay_visible(True)

            # 1. Same-song lyric_revision increment MUST NOT replay Teleprompter entrance or DynamicIsland transition!
            tp.update_frame(_mk("teleprompter", song_a, 9, last_line, None, 171_000, rev=1))
            isl.update_frame(_mk("dynamic_island", song_a, 9, last_line, None, 171_000, rev=1))
            qapp.processEvents()
            assert len(tp._entries) == 1
            orig_entry_id = tp._entries[0].entry_id
            isl.trans_active = False
            isl.age = 2.5

            wbw_words = (
                LyricWord(170_000, 171_000, "曲末"),
                LyricWord(171_000, 173_000, "最后"),
                LyricWord(173_000, 176_000, "一句歌词"),
            )
            tp.update_frame(_mk("teleprompter", song_a, 9, last_line, None, 171_500, rev=2, words=wbw_words))
            isl.update_frame(_mk("dynamic_island", song_a, 9, last_line, None, 171_500, rev=2, words=wbw_words))
            qapp.processEvents()
            assert len(tp._entries) == 1
            assert tp._entries[0].entry_id == orig_entry_id
            assert tp._entries[0].fade_at_ms is None
            assert tp._entries[0].words == wbw_words
            assert tp._entries[0].block.has_word_timings is True
            assert isl.trans_active is False
            assert isl.age >= 2.5

            # P1-03: Same-song revision_changed switching from WBW -> plain LRC (words=()) refreshes
            #        line_start_ms / line_interval_ms and clears stale word timings IN PLACE (no re-layout / replay)!
            resynced_last = LyricLine(start_ms=170_200, end_ms=176_800, text="曲末最后一句歌词", translation="Final line of song")
            orig_born_ms = tp._entries[0].born_ms
            orig_box = QRectF(tp._entries[0].block.box)
            tp.update_frame(_mk("teleprompter", song_a, 9, resynced_last, None, 171_800, rev=3, words=()))
            assert len(tp._entries) == 1
            act_plain = tp._entries[0]
            assert act_plain.entry_id == orig_entry_id
            assert act_plain.born_ms == orig_born_ms
            assert act_plain.block.box == orig_box
            assert act_plain.line_start_ms == 170_200.0
            assert act_plain.line_interval_ms == 6_600.0
            assert act_plain.words == ()
            assert act_plain.block.has_word_timings is False
            assert act_plain.block.word_base_ms == -1.0
            assert all(g.word_start_ms is None and g.word_end_ms is None for g in act_plain.block.glyphs)

            # 2a. End-of-song graceful_fade_out (pause_hide_seconds=0) + mid-fade residual frame MUST NOT spawn 2nd entry!
            tp.update_frame(_mk("teleprompter", song_a, 9, last_line, None, 176_500, rev=3, playing=False, paused_hidden=True))
            assert len(tp._entries) == 1 and tp._entries[0].fade_at_ms is not None
            tp.update_frame(_mk("teleprompter", song_a, 9, last_line, None, 176_500, rev=3, playing=True, paused_hidden=False))
            assert len(tp._entries) == 1
            assert tp._entries[0].entry_id == orig_entry_id
            assert tp._entries[0].fade_at_ms is not None

            # 2b. After fade completes (_entries empty & hidden), residual end-of-song frame + set_overlay_visible(True)
            #     MUST NOT re-render the last line!
            tp._entries[0].fade_at_ms = tp._now_ms() - (tp._entries[0].block.exit_ms + 50.0)
            tp._on_anim_tick()
            qapp.processEvents()
            assert tp._entries == [] and not tp.isVisible()

            tp.set_overlay_visible(True)
            tp.update_frame(_mk("teleprompter", song_a, 9, last_line, None, 179_000, rev=3, playing=True, paused_hidden=False))
            assert tp._entries == []
            tp.set_overlay_visible(True)
            assert tp._entries == []

            # P1-02 (a): Pause & resume INSIDE final 1500ms while still actively singing (< end_ms - 150 & < dur - 300)
            #            MUST recover cleanly (with progress reveal), whereas residual past end_ms stays suppressed!
            late_track = TrackInfo(title="LateSing", artist="Mili", duration_ms=180_000, track_id="late-1")
            late_last = LyricLine(start_ms=176_000, end_ms=179_500, text="尾声依然在唱最后一句")
            tp.update_frame(_mk("teleprompter", late_track, 8, late_last, None, 178_800, rev=1, bmode="original"))
            assert tp._active_entry() is not None
            # User pauses at 178_800 (only 1200ms before track end, yet 700ms before line end_ms!)
            tp.update_frame(_mk("teleprompter", late_track, 8, late_last, None, 178_800, rev=1, playing=False, paused_hidden=True, bmode="original"))
            assert tp._active_entry() is None
            # User resumes playing at 178_850 -> MUST resume cleanly without retyping from glyph 0!
            tp.set_overlay_visible(True)
            tp.update_frame(_mk("teleprompter", late_track, 8, late_last, None, 178_850, rev=1, playing=True, paused_hidden=False, bmode="original"))
            late_resumed = tp._active_entry()
            assert late_resumed is not None and late_resumed.block.primary_text == late_last.text
            assert late_resumed.max_reveal_ms >= 2800.0
            assert len(tp._entries) == 1  # retiring duplicate cleaned up!

            # Once singing finishes (>= end_ms), pause + residual frame MUST be suppressed!
            tp.update_frame(_mk("teleprompter", late_track, 8, late_last, None, 179_600, rev=1, playing=False, paused_hidden=True, bmode="original"))
            tp._entries[0].fade_at_ms = tp._now_ms() - (tp._entries[0].block.exit_ms + 50.0)
            tp._on_anim_tick()
            qapp.processEvents()
            assert tp._entries == []
            tp.set_overlay_visible(True)
            tp.update_frame(_mk("teleprompter", late_track, 8, late_last, None, 179_650, rev=1, playing=True, paused_hidden=False, bmode="original"))
            assert tp._entries == []

            # P1-02 (b): Transient empty-lyric frame mid-singing of final line MUST NOT permanently block recovery!
            flash_track = TrackInfo(title="FlashEmpty", artist="Mili", duration_ms=180_000, track_id="flash-1")
            flash_last = LyricLine(start_ms=170_000, end_ms=176_000, text="闪过空帧后仍正常恢复")
            tp.update_frame(_mk("teleprompter", flash_track, 7, flash_last, None, 172_000, rev=1, bmode="original"))
            assert tp._active_entry() is not None
            # Transient empty frame while still playing at 172_050 (< end_ms - 150)
            tp.update_frame(_mk("teleprompter", flash_track, -1, None, None, 172_050, rev=1, playing=True, bmode="original"))
            # Immediately recovers on next frame at 172_100 -> MUST display along current progress!
            tp.update_frame(_mk("teleprompter", flash_track, 7, flash_last, None, 172_100, rev=1, playing=True, bmode="original"))
            flash_rec = tp._active_entry()
            assert flash_rec is not None and flash_rec.block.primary_text == flash_last.text
            assert flash_rec.max_reveal_ms >= 2000.0
            assert len(tp._entries) == 1

            # 2c. Plain LRC last line without end_ms or duration_ms:
            #     empty frame during pause MUST NOT set permanent finished flag!
            #     Non-playing stalled residual is suppressed, while resuming playback (is_playing=True)
            #     at the SAME or later timestamp MUST render and recover cleanly!
            tp.clear_lyrics()
            no_dur_track = TrackInfo(title="NoDur", artist="Mili", duration_ms=0, track_id="nodur-1")
            no_end_last = LyricLine(start_ms=90_000, end_ms=0, text="无时长尾句")
            tp.update_frame(_mk("teleprompter", no_dur_track, 4, no_end_last, None, 90_500, rev=1, bmode="original"))
            assert len(tp._entries) == 1
            no_dur_id = tp._entries[0].entry_id
            # Empty lyric frame arrives during pause (playing=False, no end_ms/duration_ms proof)
            tp.update_frame(_mk("teleprompter", no_dur_track, -1, None, None, 95_000, rev=1, playing=False, bmode="original"))
            assert tp._faded_end_finished is False
            tp._entries[0].fade_at_ms = tp._now_ms() - (tp._entries[0].block.exit_ms + 50.0)
            tp._prune_expired(tp._now_ms())
            assert tp._entries == []
            # Non-playing stalled residual frame (playing=False, 95_200 <= 95_000 + 250) -> suppressed!
            tp.update_frame(_mk("teleprompter", no_dur_track, 4, no_end_last, None, 95_200, rev=1, playing=False, bmode="original"))
            assert tp._entries == []
            # Resuming playback (playing=True, even at the exact same timestamp 95_200!) -> MUST recover!
            tp.update_frame(_mk("teleprompter", no_dur_track, 4, no_end_last, None, 95_200, rev=1, playing=True, bmode="original"))
            assert tp._active_entry() is not None and tp._active_entry().block.primary_text == no_end_last.text
            assert tp._active_entry().max_reveal_ms >= 5100.0
            # Retire & clear again before testing seek_detected=True
            tp.update_frame(_mk("teleprompter", no_dur_track, -1, None, None, 97_000, rev=1, playing=False, bmode="original"))
            tp._entries[0].fade_at_ms = tp._now_ms() - (tp._entries[0].block.exit_ms + 50.0)
            tp._prune_expired(tp._now_ms())
            assert tp._entries == []
            no_dur_id = tp._next_entry_id - 1

            # 3. Positive UX: seeking back to the last line (seek_detected=True) DOES re-render normally!
            tp.update_frame(_mk("teleprompter", no_dur_track, 4, no_end_last, None, 90_200, rev=1, seek_detected=True, bmode="original"))
            assert len(tp._entries) == 1 and tp._entries[0].entry_id != no_dur_id

            # 4. Positive UX: switching to a new song DOES render normally!
            tp.update_frame(_mk("teleprompter", song_b, 0, song_b_line0, None, 1_100, rev=1))
            active_b = tp._active_entry()
            assert active_b is not None and active_b.block.primary_text == song_b_line0.text

            # 5. Positive UX: mid-song pause (next_line is not None) -> fade out -> resume DOES restore
            #    with init_reveal >= (position_ms - line_start_ms) so already-sung glyphs don't retype from 0!
            tp.update_frame(_mk("teleprompter", song_a, 4, mid_line, last_line, 80_200, rev=1))
            assert tp._active_entry() is not None
            tp.update_frame(_mk("teleprompter", song_a, 4, mid_line, last_line, 82_400, rev=1, playing=False, paused_hidden=True))
            for e in tp._entries:
                e.fade_at_ms = tp._now_ms() - (e.block.exit_ms + 50.0)
            tp._on_anim_tick()
            qapp.processEvents()
            assert tp._entries == []

            tp.set_overlay_visible(True)
            tp.update_frame(_mk("teleprompter", song_a, 4, mid_line, last_line, 82_400, rev=1, playing=True, paused_hidden=False))
            resumed = tp._active_entry()
            assert resumed is not None
            assert resumed.block.primary_text == mid_line.text
            assert resumed.max_reveal_ms >= 2300.0

            # 6. SPlayerBridge.poll_snapshot() keeps existing _lyric and lyric_revision when signature matches,
            #    AND invalidates cache & sets lyric_empty when ONLY lyric_empty flips (P2-1)!
            payload = {
                "state": "playing",
                "position": 175_000,
                "lyricAvailable": True,
                "lyricLineCount": 10,
                "lyric_empty": False,
                "track": {"id": "sp-151", "name": "EndSong", "artist": "Mili", "duration": 180_000},
            }
            monkeypatch.setattr(
                sp_mod,
                "_local",
                lambda method, port, path, **kw: SimpleNamespace(json=lambda: payload),
            )
            bridge = SPlayerBridge(api_port=14558, bridge_port=0)
            snap1 = bridge.poll_snapshot()
            assert snap1 is not None
            bridge._lyric = ParsedLyric(lines=[last_line], provider="splayer", source_track_id=snap1.track.identity_key)
            rev_before = bridge.lyric_revision
            # Simulate transient cleared _snapshot with matching signature & cached _lyric -> preserved!
            bridge._snapshot = None
            snap2 = bridge.poll_snapshot()
            assert snap2 is not None
            assert bridge.lyric is not None and len(bridge.lyric.lines) == 1
            assert bridge.lyric_revision == rev_before
            # P2-1: Flip ONLY lyric_empty False -> True -> MUST invalidate cache & release multi-source search!
            payload["lyric_empty"] = True
            snap3 = bridge.poll_snapshot()
            assert snap3 is not None
            assert bridge.lyric is None
            assert bridge.lyric_empty is True
            assert bridge.lyric_revision > rev_before
        finally:
            tp.set_overlay_visible(False)
            tp.close()
            isl.set_overlay_visible(False)
            isl.close()


# ===========================================================================
# 4. OverlayManager (3-mode simultaneous isolation, pause-hide, screenshot suppression)
# ===========================================================================


class TestOverlayManager:
    def test_simultaneous_three_modes_bilingual_isolation_pause_and_screenshot_suppression(
        self, qapp, tmp_path
    ) -> None:
        cm = ConfigManager(path=tmp_path / "mgr.json")
        cm.set("overlays", "teleprompter", "enabled", True)
        cm.set("overlays", "desktop_bar", "enabled", True)
        cm.set("overlays", "dynamic_island", "enabled", True)
        cm.set("overlays", "teleprompter", "bilingual_mode", "bilingual")
        cm.set("overlays", "desktop_bar", "bilingual_mode", "original")
        cm.set("overlays", "dynamic_island", "bilingual_mode", "translation")

        helper = _StubOverlayHelper()
        mgr = OverlayManager(cm, helper)
        try:
            assert mgr.enabled_modes == frozenset({"teleprompter", "desktop_bar", "dynamic_island"})
            # Cold start (Bug 1 fix): all 3 enabled overlays are instantiated & preconfigured,
            # but MUST remain strictly hidden until a real non-paused playback frame arrives!
            assert mgr.teleprompter is not None and not mgr.teleprompter.isVisible()
            assert mgr.desktop_bar is not None and not mgr.desktop_bar.isVisible()
            assert mgr.dynamic_island is not None and not mgr.dynamic_island.isVisible()

            # Repeated apply_settings() & screenshot suppression toggles during cold-start idle MUST keep all 3 hidden
            mgr.apply_settings()
            mgr.set_screenshot_suppressed(True)
            mgr.set_screenshot_suppressed(False)
            qapp.processEvents()
            assert not mgr.teleprompter.isVisible()
            assert not mgr.desktop_bar.isVisible()
            assert not mgr.dynamic_island.isVisible()

            # preview_display_area() bright guide box still works on cold start & survives config save, then auto-hides
            mgr.preview_display_area(DisplayAreaConfig(DisplayAreaAnchor.TOP, 50), duration_ms=800)
            qapp.processEvents()
            assert mgr.teleprompter.isVisible()
            assert not mgr.desktop_bar.isVisible()
            assert not mgr.dynamic_island.isVisible()
            mgr.teleprompter._guide_until_ms = mgr.teleprompter._now_ms() - 50.0
            mgr.teleprompter._finish_temp_preview()
            qapp.processEvents()
            assert not mgr.teleprompter.isVisible()

            # First frame arriving in paused_hidden=True MUST stay hidden without flickering
            cold_paused_frames = {
                "teleprompter": _sample_frame("teleprompter", bilingual_mode="bilingual", paused_hidden=True),
                "desktop_bar": _sample_frame("desktop_bar", bilingual_mode="original", paused_hidden=True),
                "dynamic_island": _sample_frame("dynamic_island", bilingual_mode="translation", paused_hidden=True),
            }
            mgr.dispatch_frames(cold_paused_frames)
            qapp.processEvents()
            assert mgr.is_paused_hidden is True
            assert not mgr.teleprompter.isVisible()
            assert not mgr.desktop_bar.isVisible()
            assert not mgr.dynamic_island.isVisible()

            # Only when real non-paused playback frames arrive do all 3 enabled surfaces appear simultaneously
            frames = {
                "teleprompter": _sample_frame("teleprompter", bilingual_mode="bilingual"),
                "desktop_bar": _sample_frame("desktop_bar", bilingual_mode="original"),
                "dynamic_island": _sample_frame("dynamic_island", bilingual_mode="translation"),
            }
            mgr.dispatch_frames(frames)
            qapp.processEvents()
            assert mgr.teleprompter.isVisible()
            assert mgr.desktop_bar.isVisible()
            assert mgr.dynamic_island.isVisible()

            assert mgr.teleprompter._entries and mgr.teleprompter._entries[-1].block.secondary_text == "展翅飞翔吧残翼"
            assert mgr.desktop_bar._cur_main == "Fly broken wings"
            assert mgr.desktop_bar._cur_is_translation is False
            assert mgr.dynamic_island._cur_text == "展翅飞翔吧残翼"
            assert mgr.dynamic_island._cur_translation == ""

            # Advance to line 1 so teleprompter holds retiring bilingual line 0 + active line 1
            mgr.dispatch_frames(
                {
                    "teleprompter": _sample_frame("teleprompter", bilingual_mode="bilingual", line_index=1, text="Second line", translation="第二句译文"),
                }
            )
            qapp.processEvents()
            assert len(mgr.teleprompter._entries) == 2

            # Switching teleprompter to translation clears ONLY teleprompter's bilingual history & _last_frame (P1-01),
            # leaving desktop_bar & dynamic_island completely intact
            cm.set("overlays", "teleprompter", "bilingual_mode", "translation")
            mgr.apply_settings(changed_mode="teleprompter")
            qapp.processEvents()
            assert mgr.teleprompter._entries == []
            assert mgr.teleprompter._last_frame is None
            assert mgr.desktop_bar._cur_main == "Fly broken wings"
            assert mgr.dynamic_island._cur_text == "展翅飞翔吧残翼"

            # P1-01: Per-mode apply_settings(changed_mode="desktop_bar") does NOT call apply_config on untouched modes
            tp_spy = MagicMock(wraps=mgr.teleprompter.apply_config)
            isl_spy = MagicMock(wraps=mgr.dynamic_island.apply_config)
            bar_spy = MagicMock(wraps=mgr.desktop_bar.apply_config)
            mgr.teleprompter.apply_config = tp_spy  # type: ignore[method-assign]
            mgr.dynamic_island.apply_config = isl_spy  # type: ignore[method-assign]
            mgr.desktop_bar.apply_config = bar_spy  # type: ignore[method-assign]

            cm.set("overlays", "desktop_bar", "backdrop", "glow")
            mgr.apply_settings(changed_mode="desktop_bar")
            assert bar_spy.call_count == 1
            assert tp_spy.call_count == 0
            assert isl_spy.call_count == 0

            # P1-04: Dynamic Island uses lyric_position_ms for karaoke sweep while keeping raw position_ms for progress bar
            offset_isl_frame = _sample_frame(
                "dynamic_island",
                bilingual_mode="bilingual",
                position_ms=10_000,
                lyric_position_ms=2_000,
            )
            mgr.dynamic_island.apply_config({"bilingual_mode": "bilingual", "karaoke_sweep": True})
            mgr.dynamic_island.update_frame(offset_isl_frame)
            assert mgr.dynamic_island._cur_position_ms == 10_000
            assert 0.1 < mgr.dynamic_island.target_progress < 0.9

            # Restore fresh frames before pause/screenshot tests
            mgr.dispatch_frames(
                {
                    "teleprompter": _sample_frame("teleprompter", bilingual_mode="translation"),
                    "desktop_bar": _sample_frame("desktop_bar", bilingual_mode="original"),
                    "dynamic_island": _sample_frame("dynamic_island", bilingual_mode="translation"),
                }
            )
            qapp.processEvents()

            def _drain_all_fades() -> None:
                now_tp = mgr.teleprompter._now_ms()
                for e in mgr.teleprompter._entries:
                    e.fade_at_ms = now_tp - (e.block.exit_ms + 50.0)
                mgr.teleprompter._on_anim_tick()
                if mgr.teleprompter.isVisible():
                    mgr.teleprompter.grab()
                mgr.desktop_bar._fade_started = time.monotonic() - (mgr.desktop_bar._fade_dur + 0.1)
                mgr.desktop_bar._tick()
                mgr.dynamic_island._fade_started = time.monotonic() - (mgr.dynamic_island._fade_dur + 0.1)
                mgr.dynamic_island._tick()
                qapp.processEvents()

            # Pause-hide gracefully fades out all three modes, then hides cleanly once fade completes
            paused_frames = {
                m: _sample_frame(m, bilingual_mode=cm.get("overlays", m, "bilingual_mode"), paused_hidden=True)
                for m in ("teleprompter", "desktop_bar", "dynamic_island")
            }
            mgr.dispatch_frames(paused_frames)
            qapp.processEvents()
            assert mgr.is_paused_hidden is True
            assert mgr.teleprompter.is_fading_out is True
            assert mgr.desktop_bar.is_fading_out is True
            assert mgr.dynamic_island.is_fading_out is True

            _drain_all_fades()
            assert not mgr.teleprompter.isVisible()
            assert not mgr.desktop_bar.isVisible()
            assert not mgr.dynamic_island.isVisible()

            resumed_frames = {
                m: _sample_frame(m, bilingual_mode=cm.get("overlays", m, "bilingual_mode"), paused_hidden=False)
                for m in ("teleprompter", "desktop_bar", "dynamic_island")
            }
            mgr.dispatch_frames(resumed_frames)
            qapp.processEvents()
            assert mgr.is_paused_hidden is False
            assert mgr.teleprompter.isVisible()
            assert mgr.desktop_bar.isVisible()
            assert mgr.dynamic_island.isVisible()
            # Unpausing from pause-hide smoothly fades IN all 3 overlays instead of snapping to 1.0
            assert mgr.teleprompter._surface_fade_active is True and mgr.teleprompter._surface_fade_target == 1.0
            assert mgr.desktop_bar._fade_anim_active is True and mgr.desktop_bar._fade_target == 1.0
            assert mgr.dynamic_island._fade_anim_active is True and mgr.dynamic_island._fade_target == 1.0

            # Manual screenshot suppression MUST hide all overlays INSTANTLY (zero delay) and restore on release
            mgr.set_screenshot_suppressed(True)
            assert mgr.is_screenshot_suppressed is True
            assert not mgr.teleprompter.isVisible()
            assert not mgr.desktop_bar.isVisible()
            assert not mgr.dynamic_island.isVisible()

            mgr.set_screenshot_suppressed(False)
            assert mgr.is_screenshot_suppressed is False
            assert mgr.teleprompter.isVisible()
            assert mgr.desktop_bar.isVisible()
            assert mgr.dynamic_island.isVisible()

            # Automatic screenshot tool detection via helper poll also suppresses overlays INSTANTLY
            helper.screenshot_active = True
            mgr._poll_screenshot_tool()
            assert mgr.is_screenshot_suppressed is True
            assert not mgr.teleprompter.isVisible()
            assert not mgr.desktop_bar.isVisible()
            assert not mgr.dynamic_island.isVisible()

            helper.screenshot_active = False
            mgr._poll_screenshot_tool()
            assert mgr.is_screenshot_suppressed is False
            assert mgr.desktop_bar.isVisible()

            # P1-02 + #89: clear_playback(graceful=True) clears _last_frames, fades out visible surfaces,
            # auto-hides after fade completes, and screenshot toggle NEVER resurrects them!
            mgr.clear_playback(graceful=True)
            assert mgr._last_frames == {}
            assert mgr.teleprompter.is_fading_out is True
            assert mgr.desktop_bar.is_fading_out is True
            assert mgr.dynamic_island.is_fading_out is True
            _drain_all_fades()
            assert not mgr.teleprompter.isVisible()
            assert not mgr.desktop_bar.isVisible()
            assert not mgr.dynamic_island.isVisible()

            mgr.set_screenshot_suppressed(True)
            mgr.set_screenshot_suppressed(False)
            assert not mgr.teleprompter.isVisible()
            assert not mgr.desktop_bar.isVisible()
            assert not mgr.dynamic_island.isVisible()

            # clear_playback(graceful=False) hides all 3 surfaces instantaneously
            mgr.dispatch_frames(resumed_frames)
            qapp.processEvents()
            assert mgr.teleprompter.isVisible() and mgr.desktop_bar.isVisible() and mgr.dynamic_island.isVisible()
            mgr.clear_playback(graceful=False)
            assert mgr._last_frames == {}
            assert not mgr.teleprompter.isVisible()
            assert not mgr.desktop_bar.isVisible()
            assert not mgr.dynamic_island.isVisible()

            # P1-05: Disabled Teleprompter preview_display_area() renders guide-only and hides unconditionally when expired
            mgr.toggle_mode("teleprompter", False)
            mgr.preview_display_area(DisplayAreaConfig(DisplayAreaAnchor.TOP, 50), duration_ms=800)
            qapp.processEvents()
            assert mgr.teleprompter._mode_enabled is False
            assert mgr.teleprompter._guide_only_preview is True
            assert mgr.teleprompter.isVisible()
            # Expire guide timer and trigger cleanup -> must hide unconditionally
            mgr.teleprompter._guide_until_ms = mgr.teleprompter._now_ms() - 50.0
            mgr.teleprompter._finish_temp_preview()
            qapp.processEvents()
            assert not mgr.teleprompter.isVisible()
        finally:
            mgr.shutdown()
            qapp.processEvents()

    def test_teleprompter_runtime_override_isolation_and_screen_calibration(self, qapp, tmp_path) -> None:
        from unittest.mock import MagicMock

        cm = ConfigManager(path=tmp_path / "ov_mgr.json")
        cm.set("overlays", "teleprompter", "enabled", True)
        cm.set("overlays", "desktop_bar", "enabled", True)
        cm.set("overlays", "dynamic_island", "enabled", True)
        cm.set("overlays", "teleprompter", "text_color", "#FAF3F8")

        helper = _StubOverlayHelper()
        mgr = OverlayManager(cm, helper)
        try:
            assert mgr.teleprompter is not None
            assert mgr.desktop_bar is not None
            assert mgr.dynamic_island is not None

            bar_spy = MagicMock(wraps=mgr.desktop_bar.apply_config)
            island_spy = MagicMock(wraps=mgr.dynamic_island.apply_config)
            mgr.desktop_bar.apply_config = bar_spy  # type: ignore[method-assign]
            mgr.dynamic_island.apply_config = island_spy  # type: ignore[method-assign]

            # P1-01: runtime override with teleprompter-only palette & text_color affects ONLY Teleprompter
            orig_global_pal = mgr._palette
            orig_bar_pal = mgr.desktop_bar._palette
            orig_island_pal = mgr.dynamic_island._palette
            alt_pal = ThemePalette(
                id="tp_only_random",
                name="TP Only Random",
                bg_primary="#140D1B",
                bg_surface="#1F152A",
                bg_elevated="#2A1D38",
                border="#3D2B52",
                accent="#00FFCC",
                accent_soft="#20403A",
                text_primary="#F7EEF5",
                text_secondary="#B8A3BE",
                lyric_primary="#00FFCC",
                lyric_secondary="#B8FFF0",
                lyric_highlight="#00FFCC",
                lyric_glow="#00FFCC",
            )
            mgr.set_teleprompter_runtime_override(
                {"palette": alt_pal, "text_color": "#00FFCC", "angle_min": -18, "angle_max": 18}
            )
            assert mgr.teleprompter._palette == alt_pal
            assert mgr.teleprompter._text_color == "#00FFCC"
            assert mgr.teleprompter._angle_min == -18
            assert mgr.teleprompter._angle_max == 18
            assert mgr._palette == orig_global_pal
            assert mgr.desktop_bar._palette == orig_bar_pal
            assert mgr.dynamic_island._palette == orig_island_pal
            assert bar_spy.call_count == 0
            assert island_spy.call_count == 0
            assert cm.get("overlays", "teleprompter", "text_color") == "#FAF3F8"

            # Clearing override reverts cleanly to global saved value without touching Bar/Island
            mgr.set_teleprompter_runtime_override(None)
            assert mgr.teleprompter._palette == orig_global_pal
            assert mgr.teleprompter._text_color == "#FAF3F8"
            assert bar_spy.call_count == 0
            assert island_spy.call_count == 0

            # Multi-monitor enumeration & screen calibration info
            screens = mgr.list_available_screens()
            assert screens and screens[0] == ("__primary__", "跟随主屏幕")
            info = mgr.get_screen_calibration_info()
            assert info["width"] > 0 and info["height"] > 0
            assert info["scale_pct"] >= 50 and info["hz"] > 0 and info["screen_count"] >= 1
        finally:
            mgr.shutdown()
            qapp.processEvents()

    def test_slice125_wayland_shm_full_clear_and_preshow_layershell_bind(
        self, qapp, tmp_path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from PySide6.QtCore import QRect
        from wuxian_lyric.overlays import overlay_manager as om_mod
        from wuxian_lyric.overlays import teleprompter_window as tp_mod

        # 1. Wayland SHM full-clear guard: when _is_wayland_qpa() is True, _request_dirty_update()
        #    calls full 0-arg self.update() (never partial QRect), and paintEvent renders cleanly.
        tp = TeleprompterWindow(window_helper=_StubOverlayHelper())
        try:
            tp.set_overlay_visible(True)
            tp.setGeometry(0, 0, 1280, 720)
            tp.resize(1280, 720)
            tp.update_frame(_sample_frame("teleprompter", bilingual_mode="bilingual"))
            qapp.processEvents()

            monkeypatch.setattr(tp_mod, "_is_wayland_qpa", lambda: True)
            update_calls: list[tuple[Any, ...]] = []
            orig_update = tp.update

            def _record_update(*args):
                update_calls.append(args)
                return orig_update(*args)

            monkeypatch.setattr(tp, "update", _record_update)
            tp._request_dirty_update(full=False)
            assert len(update_calls) == 1
            assert update_calls[0] == ()  # full surface update(), NOT partial QRect!
            monkeypatch.setattr(tp, "update", orig_update)

            # Both partial-rect grab and full grab render cleanly on Wayland QPA without error
            assert not tp.grab(QRect(0, 0, 200, 150)).isNull()
            assert not tp.grab().isNull()

            # 2. Pre-show layer-shell bind order on TeleprompterWindow._show_native() (Linux/Wayland)
            tp.hide()
            tp_events: list[str] = []
            orig_cfg = tp._apply_platform_window_config
            orig_show = tp.show
            monkeypatch.setattr(tp_mod.sys, "platform", "linux")
            monkeypatch.setattr(tp, "_apply_platform_window_config", lambda: (tp_events.append("configure"), orig_cfg()))
            monkeypatch.setattr(tp, "show", lambda: (tp_events.append("show"), orig_show()))
            tp._show_native()
            assert "configure" in tp_events and "show" in tp_events
            assert tp_events.index("configure") < tp_events.index("show")
        finally:
            tp.set_overlay_visible(False)
            tp.close()

        # 3. Pre-show layer-shell bind order on OverlayManager._show_surface_window() for Bar & Island
        cm = ConfigManager(path=tmp_path / "wl_preshow.json")
        cm.set("overlays", "teleprompter", "enabled", False)
        cm.set("overlays", "desktop_bar", "enabled", False)
        cm.set("overlays", "dynamic_island", "enabled", False)
        helper = _StubOverlayHelper(qpa_platform="wayland", layer_shell_protocol_active=True)
        mgr = OverlayManager(cm, helper)
        try:
            monkeypatch.setattr(om_mod.sys, "platform", "linux")
            bar = mgr._ensure_desktop_bar()
            isl = mgr._ensure_dynamic_island()
            bar.hide()
            isl.hide()

            for surface, ns, anchor_top in (
                (bar, "wuxian-desktop-bar", False),
                (isl, "wuxian-dynamic-island", True),
            ):
                events: list[str] = []
                orig_surf_cfg = mgr._configure_surface_window
                orig_vis = surface.set_overlay_visible

                def _rec_cfg(w, **kw):
                    if w is surface:
                        events.append("configure")
                        try:
                            w._wuxian_ls_bound = True
                        except Exception:
                            pass
                    return orig_surf_cfg(w, **kw)

                def _rec_vis(v: bool):
                    if v:
                        events.append("show")
                    return orig_vis(v)

                monkeypatch.setattr(mgr, "_configure_surface_window", _rec_cfg)
                monkeypatch.setattr(surface, "set_overlay_visible", _rec_vis)
                mgr._show_surface_window(
                    surface,
                    click_through=False,
                    anchor_top=anchor_top,
                    namespace=ns,
                )
                assert events == ["configure", "show"], f"Expected pre-show bind order for {ns}, got {events}"
                monkeypatch.setattr(mgr, "_configure_surface_window", orig_surf_cfg)
                monkeypatch.setattr(surface, "set_overlay_visible", orig_vis)
        finally:
            mgr.shutdown()
            qapp.processEvents()

    def test_slice169_track_switch_random_style_no_replay_and_retiring_layout_preserved(
        self, qapp, tmp_path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QFont
        from wuxian_lyric.overlays import teleprompter_window as tp_mod

        cm = ConfigManager(path=tmp_path / "track_sw_169.json")
        cm.set("overlays", "teleprompter", "enabled", True)
        cm.set("overlays", "teleprompter", "fade_ms", 1800)
        cm.set("overlays", "teleprompter", "min_stay_ms", 0)
        cm.set("overlays", "teleprompter", "visible_subtitle_count", 1)
        cm.set("overlays", "teleprompter", "art_style", "classic_bus")
        cm.set("overlays", "teleprompter", "bilingual_mode", "original")
        cm.set("overlays", "teleprompter", "font_family", "FontA")
        cm.set("overlays", "teleprompter", "font_bold", True)
        cm.set("overlays", "teleprompter", "font_italic", True)
        cm.set("overlays", "teleprompter", "font_weight", 80)
        cm.set("overlays", "teleprompter", "lyric_opacity", 92)
        cm.set("overlays", "teleprompter", "text_color", "#FF2244")
        cm.set("overlays", "teleprompter", "glow_color", "#FF6688")
        cm.set("overlays", "desktop_bar", "enabled", True)
        cm.set("overlays", "dynamic_island", "enabled", True)

        helper = _StubOverlayHelper()
        mgr = OverlayManager(cm, helper)
        song_a = TrackInfo(title="TrackA", artist="Mili", duration_ms=200_000, track_id="sw-a")
        song_b = TrackInfo(title="TrackB", artist="Mili", duration_ms=210_000, track_id="sw-b")
        line_a9 = LyricLine(start_ms=164_000, end_ms=170_000, text="甲乙丙")
        line_a10 = LyricLine(start_ms=170_000, end_ms=178_000, text="丁戊己")
        line_b0 = LyricLine(start_ms=1_000, end_ms=5_000, text="庚辛壬")

        def _mk_f(mode: str, track: TrackInfo, idx: int, line: LyricLine, pos_ms: int) -> ActiveLyricFrame:
            return ActiveLyricFrame(
                mode=mode,
                track=track,
                position_ms=pos_ms,
                lyric_position_ms=pos_ms,
                is_playing=True,
                paused_hidden=False,
                line_index=idx,
                current_line=line,
                next_line=None,
                primary_text=line.text,
                secondary_text="",
                words=(),
                word_progress=0.4,
                bilingual_mode="original",
                climax_energy=0.0,
                cover_bytes=b"",
                lyric_revision=1,
            )

        try:
            tp = mgr.teleprompter
            bar = mgr.desktop_bar
            isl = mgr.dynamic_island
            assert tp is not None and bar is not None and isl is not None
            tp.setGeometry(0, 0, 1280, 720)
            tp.resize(1280, 720)

            # 1. Song A renders line 9, then advances to line 10 so line 9 is already fading out BEFORE track switch!
            mgr.dispatch_frames(
                {
                    "teleprompter": _mk_f("teleprompter", song_a, 9, line_a9, 165_000),
                    "desktop_bar": _mk_f("desktop_bar", song_a, 9, line_a9, 165_000),
                    "dynamic_island": _mk_f("dynamic_island", song_a, 9, line_a9, 165_000),
                }
            )
            mgr.dispatch_frames(
                {
                    "teleprompter": _mk_f("teleprompter", song_a, 10, line_a10, 172_000),
                    "desktop_bar": _mk_f("desktop_bar", song_a, 10, line_a10, 172_000),
                    "dynamic_island": _mk_f("dynamic_island", song_a, 10, line_a10, 172_000),
                }
            )
            qapp.processEvents()
            assert tp.isVisible() and bar.isVisible() and isl.isVisible()
            assert len(tp._entries) == 2
            entry_a9, entry_a10 = tp._entries[0], tp._entries[1]
            assert entry_a9.fade_at_ms is not None and entry_a9.frozen_style is not None
            assert entry_a10.fade_at_ms is None and entry_a10.frozen_style is None
            # Also verify prepare_track_switch backfills frozen_style on already-retiring entries if None
            entry_a9.frozen_style = None
            # Line 10 has been playing & fully revealed for 3s prior to switching tracks
            entry_a10.born_ms = tp._now_ms() - 3000.0
            entry_a10.max_reveal_ms = 3000.0

            orig_a10_id = entry_a10.entry_id
            orig_a10_block = entry_a10.block
            orig_a10_box = QRectF(entry_a10.block.box)
            orig_a10_angle = entry_a10.block.angle_deg

            # Already-visible style update on Bar/Island/TP must NOT replay cached frames!
            tp_upd_spy = MagicMock(wraps=tp.update_frame)
            bar_upd_spy = MagicMock(wraps=bar.update_frame)
            isl_upd_spy = MagicMock(wraps=isl.update_frame)
            tp.update_frame = tp_upd_spy  # type: ignore[method-assign]
            bar.update_frame = bar_upd_spy  # type: ignore[method-assign]
            isl.update_frame = isl_upd_spy  # type: ignore[method-assign]

            cm.set("overlays", "desktop_bar", "backdrop", "glow")
            mgr.apply_settings(changed_mode="desktop_bar")
            assert bar_upd_spy.call_count == 0
            assert tp_upd_spy.call_count == 0
            assert isl_upd_spy.call_count == 0

            # Track switches from Song A -> Song B:
            # on_track_changed() discards stale Song A frames, retires Song A active lines,
            # and freezes complete Song A render style onto BOTH retiring entries!
            assert mgr.discard_stale_track_frames == mgr.on_track_changed
            mgr.on_track_changed(song_b.identity_key)
            assert mgr._last_frames == {}
            assert len(tp._entries) == 2
            for retiring_a in tp._entries:
                assert retiring_a.fade_at_ms is not None
                st_a = retiring_a.frozen_style
                assert st_a is not None
                assert st_a.font_family == "FontA"
                assert st_a.font_bold is True and st_a.font_italic is True and st_a.font_weight == 80
                assert st_a.lyric_opacity == 92
                assert st_a.text_color.lower() == "#ff2244"
                assert st_a.glow_color.lower() == "#ff6688"

            # Apply Song B random font/weight/italic & color override -> MUST NOT replay Song A cached frame
            # and MUST NOT relayout/teleport Song A's retiring entries!
            mgr.set_teleprompter_runtime_override(
                {
                    "font_family": "FontB",
                    "font_bold": False,
                    "font_italic": False,
                    "font_weight": 35,
                    "lyric_opacity": 100,
                    "text_color": "#00EEAA",
                    "glow_color": "#22FFCC",
                    "angle_min": -12,
                    "angle_max": 12,
                }
            )
            qapp.processEvents()
            assert tp_upd_spy.call_count == 0
            assert len(tp._entries) == 2
            assert tp._entries[1].entry_id == orig_a10_id
            assert tp._entries[1].block is orig_a10_block
            assert tp._entries[1].block.box == orig_a10_box
            assert tp._entries[1].block.angle_deg == orig_a10_angle

            # 2. Song B line 0 arrives -> creates EXACTLY ONE Song B entry (with new style),
            #    while BOTH Song A retiring entries keep Song A's exact paint style during actual draw!
            mgr.dispatch_frames(
                {
                    "teleprompter": _mk_f("teleprompter", song_b, 0, line_b0, 1_100),
                    "desktop_bar": _mk_f("desktop_bar", song_b, 0, line_b0, 1_100),
                    "dynamic_island": _mk_f("dynamic_island", song_b, 0, line_b0, 1_100),
                }
            )
            qapp.processEvents()
            assert len(tp._entries) == 3
            a_entries = [e for e in tp._entries if e.block.primary_text in (line_a9.text, line_a10.text)]
            b_entries = [e for e in tp._entries if e.block.primary_text == line_b0.text]
            assert len(a_entries) == 2 and a_entries[1].entry_id == orig_a10_id and a_entries[1].block is orig_a10_block
            assert len(b_entries) == 1 and b_entries[0].fade_at_ms is None and b_entries[0].frozen_style is None
            assert tp._font_family == "FontB" and tp._text_color == "#00EEAA"

            # Actual paint verification: spy _get_glyph_sprite during tp.grab() with all 3 lines visible!
            now_paint = tp._now_ms()
            for e in tp._entries:
                e.born_ms = now_paint - 3000.0
                e.max_reveal_ms = 3000.0
                if e in a_entries:
                    e.fade_at_ms = now_paint - 200.0  # actively mid-fade (exit_progress ~ 0.11)
            drawn_calls: dict[str, list[tuple[str, int, bool, str, str]]] = {}
            orig_sprite_fn = tp_mod._get_glyph_sprite

            def _spy_sprite(text: str, font: QFont, **kwargs):
                drawn_calls.setdefault(text, []).append(
                    (
                        font.family(),
                        int(font.weight()),
                        bool(font.italic()),
                        kwargs["text_color"].name().lower(),
                        kwargs["glow_color"].name().lower(),
                    )
                )
                return orig_sprite_fn(text, font, **kwargs)

            monkeypatch.setattr(tp_mod, "_get_glyph_sprite", _spy_sprite)
            pix = tp.grab()
            assert not pix.isNull()
            monkeypatch.undo()

            # Every glyph of Song A (both pre-switch line 9 and switch-time line 10) MUST paint with Song A style!
            for ch in line_a9.text + line_a10.text:
                assert ch in drawn_calls, f"Expected retiring Song A glyph {ch!r} to be drawn"
                for fam, wt, ital, tcol, gcol in drawn_calls[ch]:
                    assert fam == "FontA"
                    assert wt >= int(QFont.Weight.Bold)
                    assert ital is True
                    assert tcol == "#ff2244"
                    assert gcol == "#ff6688"

            # Every glyph of Song B MUST paint with Song B style!
            for ch in line_b0.text:
                assert ch in drawn_calls, f"Expected active Song B glyph {ch!r} to be drawn"
                for fam, wt, ital, tcol, gcol in drawn_calls[ch]:
                    assert fam == "FontB"
                    assert wt < int(QFont.Weight.Bold)
                    assert ital is False
                    assert tcol == "#00eeaa"
                    assert gcol == "#22ffcc"

            # 3. set_area_preview() and resizeEvent() still relayout retiring entries (include_retiring=True)
            #    while preserving Song B's active window font settings cleanly!
            tp.set_area_preview(DisplayAreaConfig(DisplayAreaAnchor.TOP, 40), duration_ms=800)
            assert tp._entries[1].block is not orig_a10_block
            assert tp._font_family == "FontB" and tp._font_bold is False and tp._font_italic is False and tp._font_weight == 35
            block_after_preview = tp._entries[1].block
            tp.resize(1600, 900)
            qapp.processEvents()
            assert tp._entries[1].block is not block_after_preview
            assert tp._font_family == "FontB" and tp._font_bold is False and tp._font_italic is False and tp._font_weight == 35
        finally:
            mgr.shutdown()
            qapp.processEvents()
