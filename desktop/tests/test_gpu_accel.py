"""GPU policy and offscreen UI regressions. No hardware context required."""

import json
import subprocess
import sys
from unittest.mock import Mock
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace

import pytest
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QImage, QPainter, QPixmapCache

from wuxian_lyric import gpu_accel
from wuxian_lyric.config import ConfigManager
from wuxian_lyric.gpu_accel import (
    GpuCapabilities, build_overlay_surface_format, classify_hardware_gpu,
    get_gpu_runtime_error, is_vintage_hardware_renderer, mark_gpu_runtime_failed, probe_gpu_capabilities,
    reset_gpu_runtime_error, resolve_render_interval_ms, should_enable_gpu_overlay,
)
from wuxian_lyric.models import ActiveLyricFrame, DesktopEnvironmentInfo, LyricLine, TrackInfo
from wuxian_lyric.overlays import desktop_bar_window, overlay_manager, teleprompter_window
from wuxian_lyric.overlays.overlay_manager import OverlayManager
from wuxian_lyric.ui.dialogs import _format_diagnostics_for_feedback
from wuxian_lyric.ui.linux_welcome import LinuxWelcomeDialog
from wuxian_lyric.ui.main_window import MainWindow


def test_renderer_classification_and_format():
    for renderer in ("NVIDIA GeForce", "AMD Radeon", "Intel UHD", "Mesa DRI", "Unknown GPU"):
        assert classify_hardware_gpu("", renderer)
    for renderer in ("llvmpipe (LLVM)", "softpipe", "swrast", "ANGLE (SwiftShader)",
                     "GDI Generic", "Microsoft Basic Render Driver", ""):
        assert not classify_hardware_gpu("Mesa", renderer)
    assert not classify_hardware_gpu("SwiftShader", "OpenGL ES")
    fmt = build_overlay_surface_format()
    assert (fmt.alphaBufferSize(), fmt.stencilBufferSize()) == (8, 8)
    assert (fmt.depthBufferSize(), fmt.samples(), fmt.swapInterval()) == (0, 0, 0)


def test_gpu_policy_and_session_failure():
    caps = GpuCapabilities(opengl_available=True, is_hardware_gpu=True, renderer="hardware",
                           qpa_platform="xcb", alpha_bits=8, stencil_bits=8)
    reset_gpu_runtime_error()
    try:
        assert not should_enable_gpu_overlay("cpu", caps)[0]
        enabled, reason = should_enable_gpu_overlay("gpu", caps, retro_mode=True)
        assert not enabled and "纯 2D 零显存" in reason
        for mode in ("auto", "gpu"):
            assert should_enable_gpu_overlay(mode, caps, x11_compositor_active=True)[0]
            assert not should_enable_gpu_overlay(mode, caps, x11_compositor_active=False)[0]
            for change in (dict(opengl_available=False), dict(is_hardware_gpu=False), dict(alpha_bits=4),
                           dict(qpa_platform="offscreen"), dict(qpa_platform="minimal")):
                enabled, reason = should_enable_gpu_overlay(mode, replace(caps, **change))
                assert not enabled and reason
        mark_gpu_runtime_failed("FBO error")
        assert get_gpu_runtime_error() == "FBO error"
        enabled, reason = should_enable_gpu_overlay("gpu", caps)
        assert not enabled and "FBO error" in reason
    finally:
        reset_gpu_runtime_error()
    assert should_enable_gpu_overlay("auto", caps)[0]


def test_measured_gpu_policy_and_explicit_frame_caps(monkeypatch):
    caps = GpuCapabilities(True, True, "Mesa", "hardware", "4.6", "xcb", 8, 8)
    monkeypatch.setattr(gpu_accel, "_runtime_error", "")
    monkeypatch.setattr(gpu_accel, "_benchmark_gl_fbo", lambda ctx: 22.0)
    slow = gpu_accel._measure_performance(None, caps)
    assert slow.gpu_perf_low and slow.bench_ms_per_frame == 22
    enabled, message = should_enable_gpu_overlay("auto", slow)
    assert not enabled and "局部重绘" in message
    enabled, message = should_enable_gpu_overlay("gpu", slow)
    assert enabled and "强行启用" in message
    assert not should_enable_gpu_overlay("gpu", replace(slow, alpha_bits=0))[0]
    monkeypatch.setattr(gpu_accel, "_benchmark_gl_fbo", lambda ctx: 12.0)
    assert not gpu_accel._measure_performance(None, caps).gpu_perf_low
    assert gpu_accel._measure_performance(None, replace(caps, renderer="RV515")).gpu_perf_low
    assert resolve_render_interval_ms(0, screen_hz=144, low_perf_opt=True) == 33
    assert resolve_render_interval_ms(60, low_perf_opt=True) == 16
    assert resolve_render_interval_ms(0, retro_mode=True, low_perf_opt=True) == 120


def test_x11_reset_input_shape_only_for_interactive_windows(qapp, monkeypatch):
    from wuxian_lyric.platform import linux_overlay

    reset = Mock()
    monkeypatch.setattr(linux_overlay, "_reset_x11_input_shape", reset)
    helper = Mock(qpa_platform="xcb")
    helper._session_info = DesktopEnvironmentInfo(os_name="linux", session_type="x11", desktop_env="i3wm")
    helper._can_use_layer_shell.return_value = False
    widget = Mock()
    widget.isVisible.return_value = True
    for click_through in (True, False):
        linux_overlay.LinuxOverlayHelper.configure_overlay_window(helper, widget, click_through=click_through)
        linux_overlay.LinuxOverlayHelper.set_click_through(helper, widget, click_through)
        assert reset.call_count == (0 if click_through else 2)
    reset.assert_called_with(widget)


def test_island_expand_ignores_child_leave_and_recovers_missed_exit(qapp, monkeypatch):
    from PySide6.QtCore import QEvent, QPoint
    from wuxian_lyric.overlays import dynamic_island_window as island

    window = island.DynamicIslandWindow()
    cursor = Mock()
    monkeypatch.setattr(island, "QCursor", cursor)
    try:
        window.hover_mode, window.locked = "expand", False
        window.show()
        cursor.pos.return_value = window.mapToGlobal(window.rect().center())
        window.hover = True
        window.leaveEvent(QEvent(QEvent.Type.Leave))
        assert window.hover
        window.hover = False
        window._expand()
        assert window.hover and window.target == 1.0 and window._hover_watch.isActive()
        cursor.pos.return_value = window.frameGeometry().bottomRight() + QPoint(12, 12)
        window._poll_hover()
        assert not window.hover and window._expand_delay.isActive()
        window._expand_delay.stop()
        window._expand()
        assert window.target == 0.0
    finally:
        window.close()
        window.deleteLater()


def test_startup_does_not_request_shared_gl(monkeypatch):
    gui = Mock()
    gui.instance.return_value = None
    fmt = Mock()
    monkeypatch.setenv("QT_QPA_PLATFORM", "xcb")
    monkeypatch.setattr(gpu_accel, "QGuiApplication", gui)
    monkeypatch.setattr(gpu_accel, "QSurfaceFormat", fmt)
    for mode in ("auto", "gpu", "cpu"):
        gpu_accel.configure_qt_surface_format(mode)
    gui.setAttribute.assert_not_called()
    fmt.setDefaultFormat.assert_not_called()


@pytest.fixture
def xcb_probe(monkeypatch, qapp):
    # Exercise the public probe without creating a real xcb context in the test process.
    class FakeGui:
        @classmethod
        def instance(cls):
            return cls()

        def thread(self):
            return qapp.thread()

        def platformName(self):
            return "xcb"

    monkeypatch.setattr(gpu_accel, "QGuiApplication", FakeGui)
    monkeypatch.delenv("WUXIAN_GPU_PROBE_IN_PROCESS", raising=False)
    monkeypatch.setattr(gpu_accel, "_cached_caps", None)
    monkeypatch.setattr(gpu_accel, "_probe_context_in_process", Mock(side_effect=AssertionError))
    run = Mock()
    monkeypatch.setattr(subprocess, "run", run)
    return run


def test_isolated_probe_success_and_cache(xcb_probe, monkeypatch):
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    caps = GpuCapabilities(True, True, "Mesa", "hardware", "4.6", "xcb", 8, 8)
    reply = dict(asdict(caps), bench_ms_per_frame=0)
    output = "loader diagnostic\nWUXIAN_GPU_PROBE_JSON:" + json.dumps(reply) + "\n"
    xcb_probe.return_value = subprocess.CompletedProcess([], 0, output, "")
    assert probe_gpu_capabilities() == caps
    assert probe_gpu_capabilities() == caps
    xcb_probe.assert_called_once()
    args, kwargs = xcb_probe.call_args
    assert args[0] == [sys.executable, "-m", "wuxian_lyric", "--probe-gpu"]
    assert kwargs["env"]["QT_QPA_PLATFORM"] == "xcb"
    assert kwargs["env"]["WUXIAN_GPU_PROBE_CHILD"] == "1"
    assert kwargs["timeout"] == 10.0


@pytest.mark.parametrize(("code", "stderr", "reason"), [
    (-6, "qt.glx: Failed to find FBConfig\nCould not initialize GLX\nAborted", "Could not initialize GLX"),
    (-11, "", "信号 11"),
    (1, "", "退出码 1"),
    (0, "", "格式异常"),
])
def test_isolated_probe_failure_uses_cpu(xcb_probe, code, stderr, reason):
    xcb_probe.return_value = subprocess.CompletedProcess([], code, "WUXIAN_GPU_PROBE_JSON:{", stderr)
    caps = probe_gpu_capabilities()
    assert not caps.opengl_available and caps.qpa_platform == "xcb"
    assert reason in caps.fallback_reason
    assert not should_enable_gpu_overlay("gpu", caps)[0]
    assert probe_gpu_capabilities() == caps
    xcb_probe.assert_called_once()


def test_isolated_probe_timeout_uses_cpu(xcb_probe, monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    xcb_probe.side_effect = subprocess.TimeoutExpired("probe", 10.0)
    caps = probe_gpu_capabilities()
    assert not caps.opengl_available and "超时" in caps.fallback_reason
    assert not should_enable_gpu_overlay("auto", caps)[0]
    assert xcb_probe.call_args.args[0] == [sys.executable, "--probe-gpu"]


def test_x11_no_compositor_skips_probe(qapp, isolated_env, monkeypatch):
    config = ConfigManager()
    config.set("general", "gpu_acceleration", "cpu", save=False)
    helper = Mock()
    helper.is_x11_compositor_active.return_value = False
    for name in ("teleprompter", "desktop_bar", "dynamic_island"):
        config.set("overlays", name, "enabled", False, save=False)
    manager = OverlayManager(config, helper)
    try:
        probe = Mock(side_effect=AssertionError("unexpected GL probe"))
        monkeypatch.setattr(overlay_manager, "probe_gpu_capabilities", probe)
        monkeypatch.setattr(overlay_manager, "QGuiApplication", Mock(platformName=lambda: "xcb"))
        for mode in ("auto", "gpu"):
            manager._apply_render_settings({"gpu_acceleration": mode})
            status = manager.gpu_status()
            assert not status["enabled"] and "picom" in status["fallback_reason"]
        probe.assert_not_called()
    finally:
        manager.shutdown()


def test_background_probe_respects_latest_mode_and_notifies_once(qapp, isolated_env, monkeypatch):
    config = ConfigManager()
    for surface in ("teleprompter", "desktop_bar", "dynamic_island"):
        config.set("overlays", surface, "enabled", False, save=False)
    config.set("general", "gpu_acceleration", "auto", save=False)
    reply = GpuCapabilities(True, True, renderer="slow", qpa_platform="xcb", alpha_bits=8,
                            gpu_perf_low=True, bench_ms_per_frame=33.0)
    probe = Mock()
    monkeypatch.setattr(gpu_accel, "_cached_caps", None)
    monkeypatch.setattr(gpu_accel, "_runtime_error", "")
    monkeypatch.setattr(overlay_manager, "QGuiApplication", Mock(platformName=lambda: "xcb"))
    monkeypatch.setattr(overlay_manager, "needs_background_gpu_probe", lambda _: gpu_accel._cached_caps is None)
    monkeypatch.setattr(overlay_manager, "probe_gpu_async", probe)
    monkeypatch.setattr(overlay_manager, "probe_gpu_capabilities", lambda: gpu_accel._cached_caps)
    manager = OverlayManager(config, None)
    notices = []
    manager.gpu_auto_optimized.connect(notices.append)
    try:
        manager.apply_settings()
        probe.assert_called_once()
        assert manager.gpu_status()["probing"] and not manager.gpu_status()["enabled"]
        manager._apply_render_settings({"gpu_acceleration": "cpu"})
        probe.call_args.args[1](reply)
        qapp.processEvents()
        assert gpu_accel._cached_caps == reply
        assert not manager.gpu_status()["auto_optimized"] and not notices
        for _ in range(2):
            manager._apply_render_settings({"gpu_acceleration": "auto"})
            assert manager.active_render_interval_ms() == 33
            qapp.processEvents()
            manager._apply_render_settings({"gpu_acceleration": "gpu"})
            assert manager.gpu_status()["enabled"] and not manager.gpu_status()["auto_optimized"]
        assert len(notices) == 1
    finally:
        manager.shutdown()


def test_headless_and_worker_probe(qapp):
    assert not probe_gpu_capabilities(qpa_override="offscreen").opengl_available
    with ThreadPoolExecutor(max_workers=1) as pool:
        caps = pool.submit(probe_gpu_capabilities, force_refresh=True).result()
    assert not caps.opengl_available and "主线程" in caps.fallback_reason


def test_render_intervals_and_config(isolated_env):
    for hz, expected in ((60, 16), (110, 8), (144, 8)):
        assert [resolve_render_interval_ms(fps, screen_hz=hz) for fps in (0, 60, 30)] == [expected, 16, 33]
    config = ConfigManager()
    assert config.get("general", "gpu_acceleration") == "auto"
    assert config.get("general", "max_render_fps") == 0
    config.set("general", "gpu_acceleration", "gpu")
    config.set("general", "max_render_fps", 30)
    loaded = ConfigManager()
    assert loaded.get("general", "gpu_acceleration") == "gpu"
    assert loaded.get("general", "max_render_fps") == 30
    loaded.set("general", "gpu_acceleration", "invalid")
    assert loaded.get("general", "gpu_acceleration") == "auto"
    for invalid in (120, "30", 30.0, True, None):
        loaded.set("general", "max_render_fps", invalid, save=False)
        assert loaded.get("general", "max_render_fps") == 0


def test_paint_gl_ignores_false_painter_end_without_gl_error(monkeypatch):
    canvas = Mock(_failed=False, _checked_painter=False)
    gl = canvas.context.return_value.functions.return_value
    gl.glGetError.return_value = 0
    painter = Mock()
    painter.isActive.return_value = True
    painter.paintEngine.return_value.type.return_value = gpu_accel.QPaintEngine.Type.OpenGL2
    painter.end.return_value = False
    monkeypatch.setattr(gpu_accel, "QPainter", lambda widget: painter)

    gpu_accel.GpuOverlayCanvas.paintGL(canvas)

    canvas._paint_callback.assert_called_once_with(painter, canvas.rect.return_value)
    painter.end.assert_called_once_with()
    gl.glGetError.assert_called_once_with()
    canvas._fail.assert_not_called()
    assert canvas._checked_painter


def test_retro_policy_and_persistence(isolated_env):
    from wuxian_lyric.app import parse_args

    assert parse_args(["--retro"]).retro
    for hz in (60, 144):
        assert resolve_render_interval_ms(20, screen_hz=hz) == 50
        for fps in (0, 60, 30, 20):
            assert resolve_render_interval_ms(fps, screen_hz=hz, retro_mode=True) == 120
    for renderer in ("Intel GMA X3100", "ATI RV515", "llvmpipe", "Mesa GM965", "GeForce 7600"):
        assert is_vintage_hardware_renderer("", renderer)
    for renderer in ("RTX 5060", "Radeon RX 7800", ""):
        assert not is_vintage_hardware_renderer("", renderer)
    config = ConfigManager()
    assert config.get("general", "retro_mode") is False
    config.set("general", "max_render_fps", 20)
    config.set("general", "retro_mode", 1)
    loaded = ConfigManager()
    assert loaded.get("general", "retro_mode") is True
    assert loaded.get("general", "max_render_fps") == 20
    assert "复古极速模式：已开启" in _format_diagnostics_for_feedback({"retro_mode": True})[1]


def test_retro_cache_limits_and_gpu_restore(qapp, isolated_env, monkeypatch):
    from collections import OrderedDict
    from threading import RLock
    from types import SimpleNamespace
    from wuxian_lyric.app import WuxianApplication

    owner = SimpleNamespace(_state_lock=RLock(), _cover_cache=OrderedDict.fromkeys("abcd", b"img"))
    previous = QPixmapCache.cacheLimit()
    try:
        WuxianApplication._apply_render_cache_limits(owner, True)
        assert QPixmapCache.cacheLimit() == 4096
        assert list(owner._cover_cache) == ["c", "d"] and owner._cover_cache_capacity == 2
        WuxianApplication._apply_render_cache_limits(owner, False)
        assert QPixmapCache.cacheLimit() == 32768 and owner._cover_cache_capacity > 2
    finally:
        QPixmapCache.setCacheLimit(previous)

    config = ConfigManager()
    for mode in ("teleprompter", "desktop_bar", "dynamic_island"):
        config.set("overlays", mode, "enabled", False, save=False)
    config.set("general", "gpu_acceleration", "gpu", save=False)
    config.set("general", "retro_mode", True, save=False)
    probe = Mock(return_value=GpuCapabilities(True, True, renderer="hardware", qpa_platform="xcb", alpha_bits=8))
    monkeypatch.setattr(overlay_manager, "probe_gpu_capabilities", probe)
    manager = OverlayManager(config, None)
    try:
        probe.assert_not_called()
        assert not manager.gpu_status()["enabled"]
        config.set("general", "retro_mode", False, save=False)
        manager.apply_settings()
        probe.assert_called_once()
        assert manager.gpu_status()["enabled"] and manager.gpu_status()["mode"] == "gpu"
    finally:
        manager.shutdown()


def test_retro_static_overlays_and_quality_restore(qapp, isolated_env, monkeypatch):
    config = ConfigManager()
    for name in ("teleprompter", "desktop_bar", "dynamic_island"):
        config.set("overlays", name, "enabled", False, save=False)
    config.set("general", "max_render_fps", 30, save=False)
    config.set("general", "retro_mode", True, save=False)
    original = config.snapshot()["overlays"]
    manager = OverlayManager(config, None)
    try:
        monkeypatch.setitem(teleprompter_window._GLYPH_SPRITE_CACHE, ("plane",), object())
        monkeypatch.setitem(teleprompter_window._GLOW_MASK_CACHE, ("glow",), object())
        tp = manager._ensure_teleprompter()
        bar = manager._ensure_desktop_bar()
        island = manager._ensure_dynamic_island()
        windows = (tp, bar, island)
        assert not teleprompter_window._GLYPH_SPRITE_CACHE and not teleprompter_window._GLOW_MASK_CACHE
        assert teleprompter_window._GLYPH_SPRITE_CACHE_BYTES == teleprompter_window._GLOW_MASK_CACHE_BYTES == 0
        assert manager.active_render_interval_ms() == 120 and manager.gpu_status()["retro_mode"]
        assert all(w._anim_timer.timerType() == Qt.TimerType.CoarseTimer
                   and w._anim_timer.interval() == 120 for w in windows)

        screen = QRect(0, 0, 480, 320)
        monkeypatch.setattr(desktop_bar_window, "_screen_available_bounds", lambda point=None: screen)
        monkeypatch.setattr(island, "_screen_area", lambda: screen)
        bar._place()
        island._measure()
        island._place()
        assert bar.width() <= 464 and island.width() <= 464
        assert island._hover_watch.interval() == 250
        tp.resize(480, 320)
        tp.set_mode_enabled(True)
        tp.apply_config(dict(art_style="classic_bus_3d", perspective_enabled=True, glow_enabled=True,
                             shadow_enabled=True, depth_enabled=True, shake_intensity=5,
                             audio_emphasis_enabled=True, visible_subtitle_count=4, base_font_size=80,
                             char_random_enabled=False, line_size_enabled=False))
        for i in range(4):
            line = LyricLine(i * 5000, (i + 1) * 5000, f"Retro {i}")
            frame = ActiveLyricFrame(
                mode="teleprompter", track=TrackInfo(title="Retro"), position_ms=line.start_ms,
                is_playing=True, paused_hidden=False, line_index=i, current_line=line,
                next_line=LyricLine(line.end_ms, line.end_ms + 5000, "Next"),
                primary_text=line.text, secondary_text="", words=(), word_progress=0.4,
                bilingual_mode="original", climax_energy=1.0,
            )
            tp.update_frame(frame)
        assert len(tp._entries) == 1 and not tp._prewarm_queue
        entry = tp._entries[-1]
        assert not entry.block.enhanced_3d and entry.block.entry_ms == entry.block.exit_ms == 0
        assert entry.block.exit_style == teleprompter_window.ExitStyle.INSTANT
        assert all(g.delay_ms == 0 and 16 <= g.size_px <= 40 for g in entry.block.glyphs)
        assert screen.contains(entry.block.box.toAlignedRect())
        assert tp._entry_dirty_rect(entry) == entry.block.box.adjusted(-28, -28, 28, 28).toAlignedRect()
        bar.update_frame(replace(frame, mode="desktop_bar"))
        island.update_frame(replace(frame, mode="dynamic_island"))
        with monkeypatch.context() as patch:
            for window in windows:
                patch.setattr(window, "isVisible", lambda: True)
            tp._sync_timers()
            bar.pill_width, bar.pill_top, bar.pill_bottom = 0, 0, 0
            bar.hover_target = 1.0
            bar.transition = "promote"
            bar._tick()
            assert bar.transition == "none" and bar.hover_alpha == 1.0
            assert (bar.pill_width, bar.pill_top, bar.pill_bottom) == (
                bar.pill_width_goal, bar.pill_top_goal, bar.pill_bottom_goal,
            )
            assert not bar._anim_timer.isActive()
            island.target = 1.0
            island.compact_width = island.compact_height = 0.0
            island.dual_mix = 1.0
            island.cover_fade = 0.0
            island.trans_active = True
            island._tick()
            assert island.width() <= 464 and island.amount == 1.0
            assert (island.compact_width, island.compact_height, island.dual_mix) == (
                island.width_goal, island.height_goal, island.dual_goal,
            )
            assert island.cover_fade == 1.0 and not island.trans_active
            assert not island._anim_timer.isActive() and island._cur_playing
            assert island.display_progress == island.target_progress
            assert not tp._anim_timer.isActive()
            for window in windows:
                image = QImage(window.size(), QImage.Format.Format_ARGB32_Premultiplied)
                image.fill(Qt.GlobalColor.transparent)
                painter = QPainter(image)
                try:
                    window._paint_surface(painter, window.rect())
                finally:
                    painter.end()
                repaint = Mock()
                patch.setattr(window, "update", repaint)
                line = LyricLine(20000, 25000, "New line")
                changed = replace(window._last_frame, current_line=line, line_index=4, primary_text=line.text,
                                  position_ms=20000, word_progress=0.0)
                window.update_frame(changed)
                repaint.assert_called_once()
                repaint.reset_mock()
                window.update_frame(replace(changed, position_ms=21700, word_progress=0.75))
                repaint.assert_not_called()
                assert not window._anim_timer.isActive()

        config.set("general", "retro_mode", False, save=False)
        manager._apply_render_settings(config.snapshot()["general"])
        assert all(w._anim_timer.timerType() == Qt.TimerType.PreciseTimer
                   and w._anim_timer.interval() == 33 for w in windows)
        assert island._hover_watch.interval() == 50
        assert tp._base_font_size == 80 and tp._entries[-1].block.entry_ms > 0
        assert tp._entries[-1].block.enhanced_3d
        assert tp._glow_enabled and tp._shadow_enabled and tp._depth_enabled
        assert tp._shake_intensity == 5 and tp._audio_emphasis_enabled
        assert config.snapshot()["overlays"] == original
    finally:
        manager.shutdown()


def test_gpu_banner_stays_hidden_after_tab_switch_and_filter(qapp, isolated_env):
    mw = MainWindow(ConfigManager())
    try:
        mw._tabs.setCurrentIndex(0)
        mw.update_gpu_status(dict(
            mode="auto", enabled=True, bench_ms_per_frame=0.21,
            renderer="NVIDIA GeForce RTX 5060 Laptop GPU/PCIe/SSE2",
        ))
        assert not mw._gpu_banner_text.text()
        for optimized in (False, True):
            if optimized:
                mw.update_gpu_status(dict(mode="auto", auto_optimized=True, bench_ms_per_frame=33.0))
                assert not mw._gpu_banner.isHidden()
                mw._gpu_banner_close.click()
            assert mw._gpu_banner.isHidden()
            for index in (1, 0):
                mw._tabs.setCurrentIndex(index)
                assert mw._gpu_banner.isHidden()
            for query in ("显卡", "复古", ""):
                mw._settings_filter.setText(query)
                assert mw._gpu_banner.isHidden()
    finally:
        mw.prepare_for_exit()
        mw.close()
        mw.deleteLater()


def test_retro_controls_and_linux_help(qapp, isolated_env, monkeypatch):
    config = ConfigManager()
    env = DesktopEnvironmentInfo(os_name="linux", session_type="x11", desktop_env="i3wm")
    panel = MainWindow(config, env_info=env)
    welcome = LinuxWelcomeDialog(config=config, env_info=env, qpa_platform="xcb", x11_compositor_active=False)
    try:
        assert panel._max_render_fps_combo.findData(20) >= 0
        panel.update_gpu_status(dict(enabled=True, is_vintage_gpu=True))
        assert not panel._retro_banner.isHidden()
        panel.update_gpu_status(dict(mode="auto", auto_optimized=True, bench_ms_per_frame=33.0, renderer="slow"))
        assert not panel._gpu_banner.isHidden() and "33.00 ms/帧" in panel._gpu_banner_text.text()
        panel._home_force_gpu_btn.click()
        assert config.get("general", "gpu_acceleration") == "gpu"
        panel._gpu_banner_close.click()
        panel.update_gpu_status(dict(enabled=True, mode="gpu", is_vintage_gpu=True))
        assert panel._gpu_banner.isHidden() and panel._gpu_status_badge.text() == "GPU · 强制启用"
        panel._retro_enable_btn.click()
        assert config.get("general", "retro_mode") and panel._retro_banner.isHidden()
        panel.update_gpu_status(dict(mode="gpu", enabled=False, retro_mode=True))
        assert panel._gpu_status_badge.text() == "CPU · 复古极简"
        assert not panel._gpu_mode_combo.isEnabled()
        panel._retro_mode_cb.click()
        panel.update_gpu_status(dict(mode="auto", enabled=False, fallback_reason="GLX"))
        assert not panel._retro_banner.isHidden()
        panel.update_gpu_status(dict(mode="cpu", enabled=False))
        assert panel._retro_banner.isHidden()
        changed = []
        welcome.retro_mode_changed.connect(changed.append)
        welcome._retro_mode_btn.click()
        assert changed == [True] and ConfigManager().get("general", "retro_mode")
        panel.sync_from_config()
        assert panel._retro_mode_cb.isChecked() and not panel._max_render_fps_combo.isEnabled()
        clipboard = Mock()
        monkeypatch.setattr("wuxian_lyric.ui.linux_welcome.QGuiApplication", Mock(clipboard=lambda: clipboard))
        for card in (welcome._retro_card, panel._retro_help_card):
            clipboard.reset_mock()
            card.copy_btn.click()
            commands = clipboard.setText.call_args.args[0]
            for item in ("--retro", "picom --backend xrender -b", "QT_XCB_GL_INTEGRATION=none",
                         "QT_XCB_GL_INTEGRATION=xcb_egl", "--probe-gpu", "APPIMAGE_EXTRACT_AND_RUN=1"):
                assert item in commands
    finally:
        welcome.deleteLater()
        panel.prepare_for_exit()
        panel.close()
        panel.deleteLater()


def test_offscreen_controls_and_lazy_windows(qapp, isolated_env):
    if qapp.platformName() != "offscreen":
        pytest.skip("Only exercises the headless fallback")
    config = ConfigManager()
    for name in ("teleprompter", "desktop_bar", "dynamic_island"):
        config.set("overlays", name, "enabled", False)
    manager = OverlayManager(config, None)
    panel = MainWindow(config)
    try:
        panel.settings_changed.connect(manager.apply_settings)
        panel._gpu_mode_combo.setCurrentIndex(panel._gpu_mode_combo.findData("gpu"))
        panel._max_render_fps_combo.setCurrentIndex(panel._max_render_fps_combo.findData(30))
        status = manager.gpu_status()
        assert status["mode"] == "gpu" and not status["enabled"]
        assert "offscreen" in status["fallback_reason"]
        panel.update_gpu_status(status)
        assert "CPU" in panel._gpu_status_badge.text()
        assert status["render_backend"] in _format_diagnostics_for_feedback(status)[1]

        windows = (manager._ensure_teleprompter(), manager._ensure_desktop_bar(), manager._ensure_dynamic_island())
        assert all(w._gl_canvas is None and w._anim_timer.interval() == 33 for w in windows)
        config.set("general", "gpu_acceleration", "cpu")
        config.set("general", "max_render_fps", 60)
        panel.sync_from_config()
        manager.apply_settings()
        assert panel._gpu_mode_combo.currentData() == "cpu"
        assert panel._max_render_fps_combo.currentData() == 60
        assert all(w._gl_canvas is None and w._anim_timer.interval() == 16 for w in windows)
        assert manager.active_render_interval_ms() == 16

        # A canvas error must be handled outside the paint callback and reach the status badge.
        manager.gpu_status_changed.connect(panel.update_gpu_status)
        panel._gpu_mode_combo.setCurrentIndex(panel._gpu_mode_combo.findData("auto"))
        windows[0]._on_gl_error("FBO error")
        qapp.processEvents()
        assert "FBO error" in panel._gpu_status_detail.text()
        assert all(w._gl_canvas is None for w in windows)
    finally:
        reset_gpu_runtime_error()
        manager.shutdown()
        panel.prepare_for_exit()
        panel.close()
        panel.deleteLater()
