"""Shared Qt OpenGL 2 / ES 2 overlay canvas with a raster fallback."""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from typing import Any

from PySide6.QtCore import QRect, Qt, QThread, Signal
from PySide6.QtGui import (
    QGuiApplication, QOffscreenSurface, QOpenGLContext, QPainter, QPaintEngine, QSurfaceFormat,
)
from PySide6.QtWidgets import QWidget

try:
    from PySide6.QtOpenGLWidgets import QOpenGLWidget
except (ImportError, OSError):
    QOpenGLWidget = QWidget  # Keep the CPU windows importable on minimal Qt installations.

GPU_MODES = ("auto", "gpu", "cpu")
MAX_RENDER_FPS_OPTIONS = (0, 60, 30, 20)
_HEADLESS = ("offscreen", "minimal", "minimalegl")
_SOFTWARE_RENDERERS = (
    "llvmpipe", "softpipe", "swrast", "swiftshader", "gdi generic",
    "microsoft basic render driver", "software rasterizer", "software renderer", "osmesa",
)


@dataclass(frozen=True)
class GpuCapabilities:
    opengl_available: bool = False
    is_hardware_gpu: bool = False
    vendor: str = ""
    renderer: str = ""
    gl_version: str = ""
    qpa_platform: str = ""
    alpha_bits: int = 0
    stencil_bits: int = 0
    fallback_reason: str = ""
    bench_ms_per_frame: float = 0.0
    gpu_perf_low: bool = False
    perf_note: str = ""


_PROBE_PREFIX = "WUXIAN_GPU_PROBE_JSON:"
_cached_caps: GpuCapabilities | None = None
_overlay_format_applied = False
_runtime_error = ""


def mark_gpu_runtime_failed(reason: str) -> None:
    global _runtime_error
    if not _runtime_error:
        _runtime_error = str(reason).strip() or "OpenGL 画布初始化失败"


def get_gpu_runtime_error() -> str:
    return _runtime_error


def reset_gpu_runtime_error() -> None:
    global _runtime_error
    _runtime_error = ""


def build_overlay_surface_format() -> QSurfaceFormat:
    fmt = QSurfaceFormat()
    fmt.setVersion(2, 0)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.NoProfile)
    fmt.setAlphaBufferSize(8)
    fmt.setStencilBufferSize(8)
    fmt.setDepthBufferSize(0)
    fmt.setSamples(0)
    fmt.setSwapInterval(0)
    return fmt


def configure_qt_surface_format(gpu_mode: str = "auto") -> None:
    """Compatibility hook. A shared context can abort QApplication startup on broken GLX."""
    # Only install the overlay format after a successful isolated hardware probe.
    return None


def classify_hardware_gpu(vendor: str, renderer: str) -> bool:
    text = f"{vendor or ''} {renderer or ''}".casefold()
    return bool((renderer or "").strip()) and not any(token in text for token in _SOFTWARE_RENDERERS)


def _gl_strings(ctx: QOpenGLContext) -> tuple[str, str, str]:
    gl = ctx.functions()
    gl.initializeOpenGLFunctions()

    def read(token: int) -> str:
        value = gl.glGetString(token) or ""
        return (value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)).strip()

    return read(0x1F00), read(0x1F01), read(0x1F02)  # GL_VENDOR, GL_RENDERER, GL_VERSION


def _benchmark_gl_fbo(ctx: QOpenGLContext) -> float:
    """Measure complete frames including GPU completion, excluding the warm-up."""
    from PySide6.QtGui import QColor, QPixmap
    from PySide6.QtOpenGL import QOpenGLFramebufferObject, QOpenGLPaintDevice

    deadline = time.perf_counter() + 1.0
    gl = ctx.functions()
    fbo = QOpenGLFramebufferObject(960, 540, QOpenGLFramebufferObject.Attachment.CombinedDepthStencil)
    if not fbo.isValid() or not fbo.bind():
        raise RuntimeError("实测帧缓冲不可用")
    try:
        device = QOpenGLPaintDevice(960, 540)
        tile = QPixmap(64, 64)
        tile.fill(QColor(235, 151, 199, 196))
        if tile.isNull():
            raise RuntimeError("实测贴图分配失败")
        gl.glClearColor(0.0, 0.0, 0.0, 0.0)
        total = 0.0
        for frame in range(4):
            started = time.perf_counter()
            gl.glClear(0x00004000 | 0x00000400)
            painter = QPainter(device)
            try:
                if not painter.isActive() or painter.paintEngine().type() != QPaintEngine.Type.OpenGL2:
                    raise RuntimeError("OpenGL 画笔不可用")
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                painter.setOpacity(0.72)
                for i in range(24):
                    painter.resetTransform()
                    painter.translate(80 + 160 * (i % 6), 68 + 134 * (i // 6))
                    painter.rotate(7 * i + frame)
                    scale = 1.15 + (i % 4) * 0.12
                    painter.scale(scale, scale)
                    painter.drawPixmap(-32, -32, tile)
            finally:
                if painter.isActive():
                    painter.end()
            gl.glFinish()
            finished = time.perf_counter()
            if gl.glGetError():
                raise RuntimeError("实测绘制失败")
            if finished >= deadline:
                raise TimeoutError("实测超过 1 秒")
            if frame:
                total += finished - started
        return total * 1000.0 / 3.0
    finally:
        fbo.release()


def _measure_performance(ctx: QOpenGLContext, caps: GpuCapabilities) -> GpuCapabilities:
    # A driver can block inside glFinish. Only the dedicated CLI child may exit
    # on the watchdog deadline, never the desktop process or in-process tests.
    watchdog = None
    if os.environ.get("WUXIAN_GPU_PROBE_CHILD") == "1" and "--probe-gpu" in sys.argv:
        slow = replace(caps, gpu_perf_low=True, perf_note="离屏实测超时（1 秒）")

        def timeout() -> None:
            try:
                print(_PROBE_PREFIX + json.dumps(asdict(slow)), flush=True)
            finally:
                os._exit(0)

        watchdog = threading.Timer(1.0, timeout)
        watchdog.daemon = True
        watchdog.start()
    try:
        avg = _benchmark_gl_fbo(ctx)
    except Exception as exc:
        return replace(caps, gpu_perf_low=True, perf_note=f"离屏实测未通过（{exc}）")
    finally:
        if watchdog is not None:
            watchdog.cancel()
    low = avg >= 22.0 or (avg >= 12.0 and is_vintage_hardware_renderer(caps.vendor, caps.renderer))
    note = f"实测离屏绘制 {avg:.1f} ms/帧" + ("，低于流畅阈值" if low else "")
    return replace(caps, bench_ms_per_frame=round(avg, 2), gpu_perf_low=low, perf_note=note)


def _probe_context_in_process(qpa: str) -> GpuCapabilities:
    """Native GL calls can abort the process. Normally called only by --probe-gpu."""
    from PySide6.QtOpenGL import QOpenGLFramebufferObject

    previous = QOpenGLContext.currentContext()
    previous_surface = previous.surface() if previous else None
    ctx = QOpenGLContext()
    surface = QOffscreenSurface()
    try:
        ctx.setFormat(build_overlay_surface_format())
        if not ctx.create() or not ctx.isValid():
            raise RuntimeError("无法创建 OpenGL 上下文")
        fmt = ctx.format()
        if fmt.majorVersion() < 2:
            raise RuntimeError("需要 OpenGL 2.0 或 OpenGL ES 2.0")
        surface.setFormat(fmt)
        surface.create()
        if not surface.isValid() or not ctx.makeCurrent(surface):
            raise RuntimeError("无法激活 OpenGL 离屏画布")
        vendor, renderer, version = _gl_strings(ctx)
        hardware = classify_hardware_gpu(vendor, renderer)
        reason = ""
        if not renderer or not version:
            reason = "无法读取 OpenGL 渲染器信息"
        elif not hardware:
            reason = "检测到软件光栅渲染器"
        elif fmt.alphaBufferSize() < 8:
            reason = "透明通道不足 8 位"
        else:
            # Exercise the same stencil-backed FBO path used for transparent overlays.
            fbo = QOpenGLFramebufferObject(16, 16, QOpenGLFramebufferObject.Attachment.CombinedDepthStencil)
            try:
                if not fbo.isValid() or not fbo.bind():
                    raise RuntimeError("无法创建 OpenGL 离屏帧缓冲")
                fbo.release()
            finally:
                del fbo  # Dispose while the context is still current.
        caps = GpuCapabilities(
            opengl_available=bool(renderer and version), is_hardware_gpu=hardware,
            vendor=vendor, renderer=renderer, gl_version=version, qpa_platform=qpa,
            alpha_bits=fmt.alphaBufferSize(), stencil_bits=fmt.stencilBufferSize(), fallback_reason=reason,
        )
        return caps if reason else _measure_performance(ctx, caps)
    finally:
        if QOpenGLContext.currentContext() is ctx:
            ctx.doneCurrent()
        surface.destroy()
        if previous is not None and previous_surface is not None:
            previous.makeCurrent(previous_surface)


def run_gpu_probe_cli() -> int:
    """Run before any settings, single-instance handling or window creation."""
    qpa = os.environ.get("QT_QPA_PLATFORM", "")
    try:
        app = QGuiApplication(sys.argv[:1])
        qpa = app.platformName().lower()
        if qpa in _HEADLESS:
            caps = GpuCapabilities(qpa_platform=qpa, fallback_reason="无头环境不启用显卡加速")
        else:
            caps = _probe_context_in_process(qpa)
    except Exception as exc:
        caps = GpuCapabilities(qpa_platform=qpa, fallback_reason=f"OpenGL 探测失败（{exc}）")
    print(_PROBE_PREFIX + json.dumps(asdict(caps)), flush=True)
    return 0


def _probe_context_subprocess(qpa: str) -> GpuCapabilities:
    cmd = [sys.executable]
    if not getattr(sys, "frozen", False):
        cmd.extend(["-m", "wuxian_lyric"])
    cmd.append("--probe-gpu")
    env = os.environ.copy()
    env.update(QT_QPA_PLATFORM=qpa, WUXIAN_GPU_PROBE_CHILD="1", PYTHONIOENCODING="utf-8")

    def failed(reason: str) -> GpuCapabilities:
        return GpuCapabilities(qpa_platform=qpa, fallback_reason=f"OpenGL 隔离探测失败（{reason}），已回退 CPU")

    try:
        result = subprocess.run(
            cmd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=10.0, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        return failed("探测超时 10 秒")
    except OSError as exc:
        return failed(str(exc)[:160])

    if result.returncode:
        code = result.returncode
        status = f"信号 {-code}" if code < 0 else f"退出码 {code}"
        stderr = result.stderr.strip()
        if "Could not initialize GLX" in stderr:
            detail = "Could not initialize GLX"
        else:
            detail = stderr.splitlines()[-1][:160] if stderr else ""
        return failed(f"{status}，{detail}" if detail else status)

    # Ignore unrelated loader diagnostics, but never enable GL on a malformed reply.
    for line in reversed(result.stdout.splitlines()):
        if not line.startswith(_PROBE_PREFIX):
            continue
        try:
            data = json.loads(line[len(_PROBE_PREFIX):])
            if isinstance(data, dict) and type(data.get("bench_ms_per_frame")) in (float, int):
                ms = float(data["bench_ms_per_frame"])
                if not math.isfinite(ms) or ms < 0:
                    return failed("实测耗时无效")
                data["bench_ms_per_frame"] = ms
            caps = GpuCapabilities(**data)
            if caps.qpa_platform != qpa or any(
                type(value) is not type(getattr(GpuCapabilities, key)) for key, value in data.items()
            ):
                return failed("探测结果与当前环境不匹配")
            return caps
        except (ValueError, TypeError, RecursionError, OverflowError):
            return failed("探测结果格式异常")
    return failed("未收到探测结果")


def set_cached_gpu_capabilities(caps: GpuCapabilities) -> None:
    global _cached_caps
    _cached_caps = caps


def needs_background_gpu_probe(qpa: str) -> bool:
    return (
        qpa not in _HEADLESS and QOpenGLWidget is not QWidget
        and os.environ.get("WUXIAN_GPU_PROBE_IN_PROCESS") != "1"
        and (_cached_caps is None or _cached_caps.qpa_platform != qpa)
    )


def probe_gpu_async(qpa: str, deliver: Callable[[GpuCapabilities], None]) -> None:
    """The worker does only process I/O. deliver is a queued signal emitter."""
    def run() -> None:
        try:
            caps = _probe_context_subprocess(qpa)
        except Exception as exc:
            caps = GpuCapabilities(qpa_platform=qpa, fallback_reason=f"后台探测失败（{exc}）")
        try:
            deliver(caps)
        except RuntimeError:
            pass  # Qt may already have destroyed the receiver at shutdown.

    threading.Thread(target=run, daemon=True, name="wuxian-gpu-probe").start()


def probe_gpu_capabilities(*, force_refresh: bool = False, qpa_override: str | None = None) -> GpuCapabilities:
    global _cached_caps
    override = (qpa_override or "").lower()
    if threading.current_thread() is not threading.main_thread():
        return GpuCapabilities(qpa_platform=override, fallback_reason="仅在界面主线程检测显卡")
    app = QGuiApplication.instance()
    if not isinstance(app, QGuiApplication) or app.thread() != QThread.currentThread():
        return GpuCapabilities(qpa_platform=override, fallback_reason="Qt 图形环境尚未就绪")
    actual = app.platformName().lower()
    qpa = override or actual
    if qpa in _HEADLESS or actual in _HEADLESS:
        return GpuCapabilities(qpa_platform=qpa, fallback_reason=f"{qpa} 无头环境不启用显卡加速")
    if QOpenGLWidget is QWidget:
        return GpuCapabilities(qpa_platform=qpa, fallback_reason="缺少 Qt OpenGLWidgets 模块")
    if not force_refresh and _cached_caps is not None and _cached_caps.qpa_platform == qpa:
        return _cached_caps
    try:
        if os.environ.get("WUXIAN_GPU_PROBE_IN_PROCESS") == "1":
            caps = _probe_context_in_process(qpa)
        else:
            caps = _probe_context_subprocess(qpa)
    except Exception as exc:
        caps = GpuCapabilities(qpa_platform=qpa, fallback_reason=f"OpenGL 探测失败（{exc}）")
    if qpa_override is None:
        _cached_caps = caps
    return caps


def should_enable_gpu_overlay(
    gpu_mode: str, caps: GpuCapabilities | None = None, *, x11_compositor_active: bool | None = None,
    retro_mode: bool = False,
) -> tuple[bool, str]:
    if retro_mode:
        return False, "复古极速模式已启用纯 2D 零显存渲染"
    if gpu_mode == "cpu":
        return False, "已选择纯 CPU 兼容模式"
    if _runtime_error:
        return False, f"OpenGL 运行失败，本次会话已回退 CPU（{_runtime_error}）"
    caps = caps or probe_gpu_capabilities()
    qpa = caps.qpa_platform.lower()
    if qpa in _HEADLESS:
        return False, f"{qpa} 无头环境使用 CPU"
    if qpa in ("xcb", "x11") and x11_compositor_active is False:
        return False, "X11 未启用合成器，已使用 CPU。可启用 picom 后重试"
    if not caps.opengl_available:
        return False, caps.fallback_reason or "当前环境不支持 OpenGL"
    if not caps.is_hardware_gpu:
        return False, caps.fallback_reason or "检测到软件光栅渲染器"
    if caps.alpha_bits < 8:
        return False, "透明通道不足 8 位，已回退 CPU"
    if caps.gpu_perf_low:
        note = caps.perf_note or f"{caps.bench_ms_per_frame:.1f} ms/帧"
        if gpu_mode == "auto":
            return False, f"后台显卡实测性能不足（{note}），已自动启用轻量局部重绘优化（仍可强行启用 GPU）"
        return True, f"已按用户选择强行启用 GPU（{note}）"
    return True, "GPU 硬件加速已启用（OpenGL 2 画笔）"


def is_vintage_hardware_renderer(vendor: str, renderer: str) -> bool:
    """Use a tighter benchmark threshold for low-bandwidth renderers."""
    description = f"{vendor or ''} {renderer or ''}".casefold()
    return any(token in description for token in (
        "gma", "x3100", "945g", "965g", "gm965", "ironlake", "pineview", "poulsbo",
        "rv515", "rv530", "r300", "r400", "r500", "r200", "r100",
        "geforce 6", "geforce 7", "geforce 8", "geforce 9", "nv3", "nv4",
        *_SOFTWARE_RENDERERS,
    ))


def resolve_render_interval_ms(
    max_render_fps: int, *, screen_hz: float = 60.0, retro_mode: bool = False, low_perf_opt: bool = False,
) -> int:
    if retro_mode:
        return 120
    if max_render_fps == 20:
        return 50
    if max_render_fps == 30 or (max_render_fps == 0 and low_perf_opt):
        return 33
    if max_render_fps == 60:
        return 16
    return 8 if screen_hz >= 110.0 else 16


class GpuOverlayCanvas(QOpenGLWidget):
    """Qt owns the context and FBO. Never delete the widget from a GL callback."""

    def __init__(
        self, paint_callback: Callable[[QPainter, QRect], None], on_gl_error: Callable[[str], None],
        stack_on_top: bool = False, parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._paint_callback = paint_callback
        self._on_gl_error = on_gl_error
        self._failed = False
        self._checked_painter = False
        self.setFormat(build_overlay_surface_format())
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        if stack_on_top:
            self.setAttribute(Qt.WidgetAttribute.WA_AlwaysStackOnTop)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def _fail(self, reason: str) -> None:
        if not self._failed:
            self._failed = True
            self._on_gl_error(reason)

    def initializeGL(self) -> None:
        try:
            ctx = self.context()
            if ctx is None or not ctx.isValid():
                raise RuntimeError("OpenGL 上下文无效")
            if ctx.format().alphaBufferSize() < 8:
                raise RuntimeError("画布透明通道不足 8 位")
            vendor, renderer, _ = _gl_strings(ctx)
            if not classify_hardware_gpu(vendor, renderer):
                raise RuntimeError("画布未使用硬件渲染器")
            ctx.functions().glClearColor(0.0, 0.0, 0.0, 0.0)
            self._checked_painter = False
        except Exception as exc:
            self._fail(f"initializeGL: {exc}")

    def paintEvent(self, event: Any) -> None:
        if self._failed:
            return
        try:
            super().paintEvent(event)
            # Qt can reject context creation before it ever calls initializeGL().
            if not self.isValid() and not self.size().isEmpty():
                self._fail("Qt 无法创建 OpenGL 画布")
        except Exception as exc:
            self._fail(f"OpenGL: {exc}")

    def paintGL(self) -> None:
        if self._failed:
            return
        try:
            ctx = self.context()
            if ctx is None or not ctx.isValid():
                raise RuntimeError("OpenGL 上下文已失效")
            gl = ctx.functions()
            if not self._checked_painter and not self.defaultFramebufferObject():
                raise RuntimeError("Qt 未能分配透明帧缓冲")
            gl.glClearColor(0.0, 0.0, 0.0, 0.0)
            gl.glClear(0x00004000 | 0x00000400)  # GL_COLOR_BUFFER_BIT | GL_STENCIL_BUFFER_BIT
            painter = QPainter(self)
            try:
                if not painter.isActive():
                    raise RuntimeError("无法启动 OpenGL 画笔")
                if not self._checked_painter:
                    if painter.paintEngine().type() != QPaintEngine.Type.OpenGL2:
                        raise RuntimeError("Qt 未启用 OpenGL2 绘制引擎")
                self._paint_callback(painter, self.rect())
            finally:
                if painter.isActive():
                    painter.end()
            if not self._checked_painter:
                # Some drivers report FBO failure or context loss without throwing.
                error = gl.glGetError()
                if error in (0x0505, 0x0506, 0x0507):
                    raise RuntimeError(f"OpenGL 首帧绘制失败（0x{error:04x}）")
                self._checked_painter = True
        except Exception as exc:
            self._fail(f"paintGL: {exc}")


class GpuOverlayWindow(QWidget):
    """Shared canvas lifetime, resize handling and timer policy for the three overlays."""

    gpu_failed = Signal(str)
    _defer_failure = Signal(str)
    _stack_gl_on_top = False

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._gl_canvas: GpuOverlayCanvas | None = None
        self._retro_mode = False
        self._low_perf_opt = False
        self._max_render_fps = 0
        self._defer_failure.connect(self._finish_gl_failure, Qt.ConnectionType.QueuedConnection)

    def _on_gl_error(self, reason: str) -> None:
        mark_gpu_runtime_failed(reason)
        self._defer_failure.emit(reason)

    def _finish_gl_failure(self, reason: str) -> None:
        self.set_gpu_acceleration(False)
        self.gpu_failed.emit(reason)

    def set_gpu_acceleration(self, enabled: bool) -> bool:
        global _overlay_format_applied
        enabled = enabled and not self._retro_mode and not get_gpu_runtime_error()
        if enabled == (self._gl_canvas is not None):
            return enabled
        if enabled:
            if not should_enable_gpu_overlay("gpu")[0]:
                return False
            try:
                if not _overlay_format_applied:
                    QSurfaceFormat.setDefaultFormat(build_overlay_surface_format())
                    _overlay_format_applied = True
                canvas = GpuOverlayCanvas(
                    self._paint_surface, self._on_gl_error, stack_on_top=self._stack_gl_on_top, parent=self,
                )
                self._gl_canvas = canvas
                canvas.setGeometry(self.rect())
                if not self._stack_gl_on_top:
                    canvas.lower()
                canvas.show()
            except Exception as exc:
                self._on_gl_error(f"创建画布失败（{exc}）")
                return False
        else:
            canvas, self._gl_canvas = self._gl_canvas, None
            if canvas is not None:
                canvas.hide()
                canvas.deleteLater()
        super().update()
        return self._gl_canvas is not None and not get_gpu_runtime_error()

    def set_retro_mode(self, enabled: bool) -> None:
        if self._retro_mode == enabled:
            return
        self._retro_mode = enabled
        if enabled:
            self.set_gpu_acceleration(False)
            self._anim_timer.stop()
        timer_type = Qt.TimerType.CoarseTimer if enabled else Qt.TimerType.PreciseTimer
        self._anim_timer.setTimerType(timer_type)
        self._sync_anim_timer_interval()
        if self.isVisible():
            self.update()

    def set_low_perf_opt(self, enabled: bool) -> None:
        if self._low_perf_opt != enabled:
            self._low_perf_opt = enabled
            self._sync_anim_timer_interval()

    def set_max_render_fps(self, max_fps: int) -> None:
        self._max_render_fps = max_fps
        self._sync_anim_timer_interval()

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        if self._gl_canvas is not None:
            self._gl_canvas.setGeometry(self.rect())

    def update(self, *args: Any) -> None:
        if self._gl_canvas is not None:
            self._gl_canvas.update()
        else:
            super().update(*args)
