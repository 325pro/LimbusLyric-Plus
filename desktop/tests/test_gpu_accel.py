"""GPU policy and offscreen UI regressions. No hardware context required."""

import json
import subprocess
import sys
from unittest.mock import Mock
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace

import pytest

from wuxian_lyric import gpu_accel
from wuxian_lyric.config import ConfigManager
from wuxian_lyric.gpu_accel import (
    GpuCapabilities, build_overlay_surface_format, classify_hardware_gpu,
    get_gpu_runtime_error, mark_gpu_runtime_failed, probe_gpu_capabilities,
    reset_gpu_runtime_error, resolve_render_interval_ms, should_enable_gpu_overlay,
)
from wuxian_lyric.overlays import overlay_manager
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
    output = "loader diagnostic\nWUXIAN_GPU_PROBE_JSON:" + json.dumps(asdict(caps)) + "\n"
    xcb_probe.return_value = subprocess.CompletedProcess([], 0, output, "")
    assert probe_gpu_capabilities() == caps
    assert probe_gpu_capabilities() == caps
    xcb_probe.assert_called_once()
    args, kwargs = xcb_probe.call_args
    assert args[0] == [sys.executable, "-m", "wuxian_lyric", "--probe-gpu"]
    assert kwargs["env"]["QT_QPA_PLATFORM"] == "xcb"
    assert kwargs["env"]["WUXIAN_GPU_PROBE_CHILD"] == "1"
    assert kwargs["timeout"] == 8.0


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
    xcb_probe.side_effect = subprocess.TimeoutExpired("probe", 8.0)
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
