"""GPU policy and offscreen UI regressions. No hardware context required."""

from unittest.mock import Mock
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

from wuxian_lyric import gpu_accel
from wuxian_lyric.config import ConfigManager
from wuxian_lyric.gpu_accel import (
    GpuCapabilities, build_overlay_surface_format, classify_hardware_gpu,
    get_gpu_runtime_error, mark_gpu_runtime_failed, probe_gpu_capabilities,
    reset_gpu_runtime_error, resolve_render_interval_ms, should_enable_gpu_overlay,
)
from wuxian_lyric.overlays.overlay_manager import OverlayManager
from wuxian_lyric.ui.dialogs import _format_diagnostics_for_feedback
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
