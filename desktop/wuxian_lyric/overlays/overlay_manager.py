"""Strict 3-mode OverlayManager coordinator for WuxianLyric v3.0.0 (PySide6).

Coordinates all 3 independent overlay surfaces simultaneously:
- ``TeleprompterWindow`` (full-screen 3D artistic teleprompter + Display Area)
- ``DesktopBarWindow`` (classic draggable/lockable lyric bar)
- ``DynamicIslandWindow`` (top pill capsule with hover auto-hide / expand)

Core invariants:
- Strict 3-mode isolation: any combination of 0, 1, 2, or all 3 modes may be
  enabled simultaneously; toggling or changing bilingual mode on one NEVER
  mutates or clears the others (except switching teleprompter to ``translation``
  clears ONLY teleprompter's history).
- Platform integration via ``OverlayWindowHelper`` (click-through, topmost,
  Wayland layer-shell, and screenshot capture exclusion).
- Global pause auto-hide (smoothly hides / releases topmost when ``paused_hidden``
  and wakes without stealing focus on resume) and screenshot auto-hide temporary
  suppression.
"""

from __future__ import annotations

import copy
import sys
from dataclasses import replace
from typing import Any

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication

from ..config import ConfigManager
from ..gpu_accel import (
    GpuCapabilities, GpuOverlayWindow, get_gpu_runtime_error, probe_gpu_capabilities,
    is_vintage_hardware_renderer, resolve_render_interval_ms, should_enable_gpu_overlay,
    needs_background_gpu_probe, probe_gpu_async, set_cached_gpu_capabilities,
)
from ..logging_util import get_logger
from ..models import (
    ALL_OVERLAY_MODES,
    ActiveLyricFrame,
    DisplayAreaConfig,
    OverlayModeId,
    ThemePalette,
)
from ..platform.base import OverlayWindowHelper
from .desktop_bar_window import DesktopBarWindow, compute_centered_bar_x
from .dynamic_island_window import DynamicIslandWindow
from .teleprompter_window import DEFAULT_PALETTE, TeleprompterWindow

_SCREENSHOT_POLL_MS = 250


class OverlayManager(QObject):
    """Coordinates TeleprompterWindow, DesktopBarWindow, and DynamicIslandWindow."""

    prev_requested = Signal()
    play_pause_requested = Signal()
    next_requested = Signal()
    open_panel_requested = Signal()
    mode_changed = Signal(str, bool)
    bar_lock_changed = Signal(bool)
    bar_position_changed = Signal(int, int)
    settings_applied = Signal()
    gpu_status_changed = Signal(dict)
    gpu_auto_optimized = Signal(dict)
    _gpu_probe_done = Signal(object)

    def __init__(
        self,
        config: ConfigManager,
        overlay_helper: OverlayWindowHelper,
        palette: ThemePalette | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._config = config
        self._overlay_helper = overlay_helper
        self._palette: ThemePalette = palette or DEFAULT_PALETTE
        self._logger = get_logger()

        self._closed: bool = False
        self._teleprompter: TeleprompterWindow | None = None
        self._desktop_bar: DesktopBarWindow | None = None
        self._dynamic_island: DynamicIslandWindow | None = None
        self._gpu_mode = "auto"
        self._gpu_enabled = False
        self._gpu_caps = GpuCapabilities()
        self._gpu_message = ""
        self._gpu_probe_pending = False
        self._probing = False
        self._low_perf_opt = False
        self._optimization_notified = False
        self._gpu_probe_done.connect(self._on_gpu_probe_done, Qt.ConnectionType.QueuedConnection)
        self._retro_mode = False
        self._max_render_fps = 0

        self._enabled_modes: set[OverlayModeId] = set()
        self._last_bilingual: dict[OverlayModeId, str] = {}
        self._last_frames: dict[OverlayModeId, ActiveLyricFrame] = {}
        self._last_applied_mode_cfg: dict[OverlayModeId, tuple[Any, ...]] = {}
        self._tp_runtime_override: dict[str, Any] = {}
        self._playback_cleared: bool = True
        self._manually_faded_out: bool = False

        # Desktop bar centered-resize state
        self._last_bar_width: int | None = None
        self._last_bar_x: int | None = None

        # Pause auto-hide & screenshot suppression state
        self._pause_hide_enabled: bool = True
        self._paused_hidden: bool = False
        self._mode_paused_hidden: dict[OverlayModeId, bool] = {
            "teleprompter": False,
            "desktop_bar": False,
            "dynamic_island": False,
        }
        self._screenshot_auto_hide_enabled: bool = True
        self._manual_screenshot_suppressed: bool = False
        self._auto_screenshot_suppressed: bool = False

        # Background poll timer for OS screenshot tool detection
        self._topmost_guard_timer = QTimer(self) if sys.platform == "win32" else None
        if self._topmost_guard_timer is not None:
            self._topmost_guard_timer.setInterval(600)
            self._topmost_guard_timer.timeout.connect(self._enforce_windows_topmost)

        self._screenshot_poll_timer = QTimer(self)
        self._screenshot_poll_timer.setInterval(_SCREENSHOT_POLL_MS)
        self._screenshot_poll_timer.timeout.connect(self._poll_screenshot_tool)

        self.apply_settings()

    # ------------------------------------------------------------------
    # Read-only properties
    # ------------------------------------------------------------------

    @property
    def teleprompter(self) -> TeleprompterWindow | None:
        return self._teleprompter

    @property
    def desktop_bar(self) -> DesktopBarWindow | None:
        return self._desktop_bar

    @property
    def dynamic_island(self) -> DynamicIslandWindow | None:
        return self._dynamic_island

    @property
    def enabled_modes(self) -> frozenset[OverlayModeId]:
        return frozenset(self._enabled_modes)

    @property
    def is_bar_locked(self) -> bool:
        return bool(self._config.get("overlays", "desktop_bar", "locked", default=False))

    @property
    def is_paused_hidden(self) -> bool:
        return self._paused_hidden

    @property
    def is_screenshot_suppressed(self) -> bool:
        return self._manual_screenshot_suppressed or self._auto_screenshot_suppressed

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def set_palette(self, palette: ThemePalette) -> None:
        """Update active theme palette and push to active overlay surfaces."""
        self._palette = palette
        self.apply_settings(palette=palette)

    def _effective_art_font_family(self, overlays: dict[str, Any]) -> str:
        """Resolve the currently active artistic font family (runtime override > global teleprompter)."""
        if self._tp_runtime_override:
            ov_fam = str(self._tp_runtime_override.get("font_family") or "").strip()
            if ov_fam:
                return ov_fam
        tp_raw = overlays.get("teleprompter", {}) or {}
        return str(tp_raw.get("font_family") or "").strip()

    def _resolve_tp_override_payload(
        self,
        tp_cfg: dict[str, Any],
    ) -> tuple[dict[str, Any], ThemePalette]:
        """Merge non-persistent Teleprompter runtime overrides without mutating global palette/config."""
        tp_effective = copy.deepcopy(tp_cfg)
        tp_palette = self._palette
        if self._tp_runtime_override:
            ov = copy.deepcopy(self._tp_runtime_override)
            raw_pal = ov.pop("palette", None)
            if isinstance(raw_pal, ThemePalette):
                tp_palette = raw_pal
            tp_effective.update(ov)
            if "tilt_max_deg" in ov and ("angle_min" not in ov and "angle_max" not in ov):
                try:
                    tmd = max(0.0, min(90.0, abs(float(ov["tilt_max_deg"]))))
                    tp_effective["angle_min"] = -tmd
                    tp_effective["angle_max"] = tmd
                except (TypeError, ValueError):
                    pass
            elif ("angle_min" in ov or "angle_max" in ov) and "tilt_max_deg" not in ov:
                try:
                    a_min = float(tp_effective.get("angle_min", -30.0))
                    a_max = float(tp_effective.get("angle_max", 30.0))
                    tp_effective["tilt_max_deg"] = max(abs(a_min), abs(a_max))
                except (TypeError, ValueError):
                    pass
        return tp_effective, tp_palette

    def set_teleprompter_runtime_override(self, override: dict[str, Any] | None) -> None:
        """Apply a non-persistent runtime visual override ONLY to TeleprompterWindow.

        Supports optional ``"palette": ThemePalette`` alongside ``text_color``,
        ``glow_color``, ``font_family``, etc. Used for Single-Song DIY, Cover-Color
        Follow, and Random-Per-Song without mutating saved global ``config.json``
        or disturbing Desktop Bar / Dynamic Island.
        """
        if self._closed:
            return
        new_ov = copy.deepcopy(override) if isinstance(override, dict) and override else {}
        if new_ov == self._tp_runtime_override:
            return
        self._tp_runtime_override = new_ov
        self.apply_settings(changed_mode="teleprompter")

    def on_track_changed(self, new_track_key: str) -> None:
        """Discard stale cached frames from the previous track and prepare smooth Teleprompter retirement.

        Must be called BEFORE per-track runtime overrides (random font/palette) trigger
        ``apply_settings()`` so outgoing track lines retire with their original style and
        stale cached frames from the outgoing track are never replayed.
        """
        if self._closed:
            return
        key = str(new_track_key or "").strip()
        stale_modes = [
            mode_id
            for mode_id, cached in list(self._last_frames.items())
            if cached is None
            or cached.track is None
            or str(cached.track.identity_key or "") != key
        ]
        for mode_id in stale_modes:
            self._last_frames.pop(mode_id, None)
        if self._teleprompter is not None and key:
            self._teleprompter.prepare_track_switch(key)

    discard_stale_track_frames = on_track_changed

    def list_available_screens(self) -> list[tuple[str, str]]:
        """Return monitor selector entries ``[(id, label), ...]`` for multi-monitor settings."""
        entries: list[tuple[str, str]] = [("__primary__", "跟随主屏幕")]
        screens = list(QGuiApplication.screens() or [])
        primary = QGuiApplication.primaryScreen()
        for idx, scr in enumerate(screens):
            if scr is None:
                continue
            name = str(scr.name() or f"Screen-{idx + 1}")
            g = scr.geometry()
            tag = " · 主屏" if scr is primary else ""
            entries.append((name, f"{name} ({g.width()}×{g.height()}{tag})"))
        return entries

    def get_screen_calibration_info(self) -> dict[str, Any]:
        """Refresh Teleprompter screen geometry and return detailed active monitor metrics."""
        if self._teleprompter is not None and not self._closed:
            self._teleprompter.refresh_screen_geometry()
            if self._teleprompter.isVisible():
                self._teleprompter.update()

        target_name = str(
            self._config.get("overlays", "teleprompter", "target_screen", default="__primary__")
            or "__primary__"
        ).strip()
        screens = [s for s in (QGuiApplication.screens() or []) if s is not None]
        primary = QGuiApplication.primaryScreen()
        chosen = None
        if target_name and target_name != "__primary__":
            chosen = next((s for s in screens if s.name() == target_name), None)
        if chosen is None:
            chosen = (
                self._teleprompter.screen()
                if (self._teleprompter is not None and self._teleprompter.screen() is not None)
                else primary
            )
        if chosen is None and screens:
            chosen = screens[0]

        if chosen is None:
            return {
                "screen_name": "",
                "geometry": (0, 0, 1920, 1080),
                "available_geometry": (0, 0, 1920, 1080),
                "width": 1920,
                "height": 1080,
                "available_width": 1920,
                "available_height": 1080,
                "dpr": 1.0,
                "scale_pct": 100,
                "hz": 60.0,
                "screen_count": 0,
            }

        g = chosen.geometry()
        ag = chosen.availableGeometry()
        dpr = float(chosen.devicePixelRatio() or 1.0)
        hz = float(chosen.refreshRate() or 60.0)
        return {
            "screen_name": str(chosen.name() or ""),
            "geometry": (int(g.x()), int(g.y()), int(g.width()), int(g.height())),
            "available_geometry": (int(ag.x()), int(ag.y()), int(ag.width()), int(ag.height())),
            "width": int(g.width()),
            "height": int(g.height()),
            "available_width": int(ag.width()),
            "available_height": int(ag.height()),
            "dpr": dpr,
            "scale_pct": int(round(dpr * 100.0)),
            "hz": hz,
            "screen_count": len(screens),
        }

    def gpu_status(self) -> dict[str, Any]:
        enabled = self._gpu_enabled and not get_gpu_runtime_error()
        message = self._gpu_message
        if get_gpu_runtime_error():
            _, message = should_enable_gpu_overlay(self._gpu_mode, self._gpu_caps, retro_mode=self._retro_mode)
        backend = "GPU · OpenGL2 QPainter" if enabled else "CPU · Raster QPainter"
        return {
            "mode": self._gpu_mode, "enabled": enabled, "max_render_fps": self._max_render_fps,
            "retro_mode": self._retro_mode,
            "bench_ms_per_frame": self._gpu_caps.bench_ms_per_frame,
            "gpu_perf_low": self._gpu_caps.gpu_perf_low,
            "perf_note": self._gpu_caps.perf_note,
            "auto_optimized": self._low_perf_opt,
            "probing": self._probing,
            "is_vintage_gpu": is_vintage_hardware_renderer(self._gpu_caps.vendor, self._gpu_caps.renderer),
            "renderer": self._gpu_caps.renderer, "vendor": self._gpu_caps.vendor,
            "gl_version": self._gpu_caps.gl_version, "render_backend": backend,
            "fallback_reason": "" if self._probing or self._retro_mode or enabled or self._gpu_mode == "cpu" else message,
            "message": message,
        }

    def active_render_interval_ms(self) -> int:
        # Match the fastest active overlay, including a high-refresh secondary display.
        if not self._max_render_fps and not self._retro_mode and not self._low_perf_opt:
            for window in (self._teleprompter, self._desktop_bar, self._dynamic_island):
                if window is not None and window.isVisible() and window._anim_timer.interval() == 8:
                    return 8
        return resolve_render_interval_ms(
            self._max_render_fps, retro_mode=self._retro_mode, low_perf_opt=self._low_perf_opt,
        )

    def _init_rendering(self, window: GpuOverlayWindow) -> None:
        if self._topmost_guard_timer is not None:
            window.installEventFilter(self)
        window.gpu_failed.connect(self._on_gpu_failure)
        window.set_max_render_fps(self._max_render_fps)
        window.set_retro_mode(self._retro_mode)
        window.set_low_perf_opt(self._low_perf_opt)
        window.set_gpu_acceleration(self._gpu_enabled)

    def _on_gpu_failure(self, reason: str) -> None:
        if self._closed:
            return
        self._logger.warning("OpenGL overlay failed, switching all overlays to CPU: %s", reason)
        self._gpu_enabled = False
        _, self._gpu_message = should_enable_gpu_overlay(self._gpu_mode, self._gpu_caps, retro_mode=self._retro_mode)
        for window in (self._teleprompter, self._desktop_bar, self._dynamic_island):
            if window is not None:
                window.set_gpu_acceleration(False)
        self.gpu_status_changed.emit(self.gpu_status())

    def _on_gpu_probe_done(self, caps: GpuCapabilities) -> None:
        if self._closed:
            return
        self._gpu_probe_pending = False
        set_cached_gpu_capabilities(caps)
        self._gpu_caps = caps
        # Use the latest choices, including a switch to CPU/retro while testing.
        self._apply_render_settings({
            "gpu_acceleration": self._gpu_mode, "max_render_fps": self._max_render_fps,
            "retro_mode": self._retro_mode,
        })
        status = self.gpu_status()
        self._logger.info(
            "GPU renderer=%s gl_version=%s bench_ms_per_frame=%.2f gpu_perf_low=%s render_backend=%s max_render_fps=%s",
            caps.renderer, caps.gl_version, caps.bench_ms_per_frame, caps.gpu_perf_low,
            status["render_backend"], self._max_render_fps,
        )
        self.gpu_status_changed.emit(status)

    def _notify_auto_optimization(self) -> None:
        if not self._closed and self._low_perf_opt and not self._optimization_notified:
            self._optimization_notified = True
            self.gpu_auto_optimized.emit(self.gpu_status())

    def _apply_render_settings(self, general: dict[str, Any]) -> None:
        mode = general.get("gpu_acceleration", "auto")
        fps = general.get("max_render_fps", 0)
        retro_mode = bool(general.get("retro_mode", False))
        compositor = None
        self._probing = False
        if not retro_mode and mode != "cpu" and not get_gpu_runtime_error():
            qpa = QGuiApplication.platformName().lower()
            if qpa in ("xcb", "x11"):
                detect = getattr(self._overlay_helper, "is_x11_compositor_active", None)
                if callable(detect):
                    try:
                        compositor = detect()
                    except Exception as exc:
                        self._logger.warning("X11 compositor probe failed: %s", exc)
                        compositor = False
            # Without an X11 compositor transparent GL overlays cannot work.
            if compositor is False:
                self._gpu_caps = GpuCapabilities(qpa_platform=qpa)
            elif needs_background_gpu_probe(qpa):
                self._probing = True
                self._gpu_caps = GpuCapabilities(qpa_platform=qpa, fallback_reason="后台测试显卡中…")
                if not self._gpu_probe_pending:
                    self._gpu_probe_pending = True
                    try:
                        probe_gpu_async(qpa, self._gpu_probe_done.emit)
                    except RuntimeError as exc:
                        self._gpu_probe_pending = self._probing = False
                        self._gpu_caps = GpuCapabilities(qpa_platform=qpa, fallback_reason=f"无法启动显卡检测（{exc}）")
            else:
                self._gpu_caps = probe_gpu_capabilities()
        enabled, message = should_enable_gpu_overlay(
            mode, self._gpu_caps, x11_compositor_active=compositor, retro_mode=retro_mode,
        )
        low_perf = mode == "auto" and not retro_mode and self._gpu_caps.gpu_perf_low
        low_perf_changed = low_perf != self._low_perf_opt
        self._low_perf_opt = low_perf
        if low_perf_changed and low_perf and not self._optimization_notified:
            # Initial settings can run before the application has connected the tray.
            QTimer.singleShot(0, self._notify_auto_optimization)
        retro_changed = retro_mode != self._retro_mode
        self._retro_mode = retro_mode
        fps_changed = fps != self._max_render_fps
        backend_changed = enabled != self._gpu_enabled
        self._gpu_mode, self._max_render_fps = mode, fps
        self._gpu_enabled, self._gpu_message = enabled, message
        for window in (self._teleprompter, self._desktop_bar, self._dynamic_island):
            if window is None:
                continue
            if fps_changed:
                window.set_max_render_fps(fps)
            if retro_changed:
                window.set_retro_mode(retro_mode)
            if low_perf_changed:
                window.set_low_perf_opt(low_perf)
            if backend_changed:
                window.set_gpu_acceleration(enabled)
                # Adding the first GL child may recreate the native top-level handle.
                if enabled and window.isVisible():
                    if window is self._teleprompter:
                        window._apply_platform_window_config()
                    elif window is self._desktop_bar:
                        self._configure_surface_window(window, click_through=window.effective_click_through,
                                                       anchor_top=False, namespace="wuxian-desktop-bar")
                    else:
                        cfg = self._config.get("overlays", "dynamic_island", default={})
                        click_through = bool(cfg.get("locked")) or cfg.get("hover_mode", "auto_hide") != "expand"
                        self._configure_surface_window(window, click_through=click_through,
                                                       anchor_top=True, namespace="wuxian-dynamic-island")
                    self._apply_capture_exclusion(window)


    def apply_settings(
        self,
        palette: ThemePalette | None = None,
        changed_mode: OverlayModeId | str | None = None,
    ) -> None:
        """Synchronize overlay windows with ConfigManager under strict per-mode isolation.

        When ``changed_mode`` names a single overlay mode (and global theme/pause/
        screenshot settings did not change), only that mode is evaluated. Even when
        ``changed_mode`` is omitted, per-mode applied config snapshots guarantee that
        changing one mode's settings never calls ``apply_config()`` on untouched modes.
        """
        if self._closed:
            return
        prev_palette = self._palette
        if palette is not None:
            self._palette = palette
        palette_changed = self._palette != prev_palette

        snap = self._config.snapshot()
        general = snap.get("general", {}) or {}
        overlays = snap.get("overlays", {}) or {}

        prev_screenshot_hide = self._screenshot_auto_hide_enabled
        self._pause_hide_enabled = bool(general.get("pause_hide_enabled", True))
        self._screenshot_auto_hide_enabled = bool(general.get("screenshot_auto_hide", True))
        screenshot_setting_changed = self._screenshot_auto_hide_enabled != prev_screenshot_hide
        self._apply_render_settings(general)

        pause_unhid = False
        if not self._pause_hide_enabled and (
            self._paused_hidden or any(self._mode_paused_hidden.values())
        ):
            self._paused_hidden = False
            for mode_id in ALL_OVERLAY_MODES:
                self._mode_paused_hidden[mode_id] = False
                cached = self._last_frames.get(mode_id)
                if cached is not None and cached.paused_hidden:
                    self._last_frames[mode_id] = replace(cached, paused_hidden=False)
            pause_unhid = True

        scoped_mode: OverlayModeId | None = (
            changed_mode if changed_mode in ALL_OVERLAY_MODES else None  # type: ignore[assignment]
        )
        if (
            scoped_mode is not None
            and not palette_changed
            and not pause_unhid
            and not screenshot_setting_changed
        ):
            modes_list: list[OverlayModeId] = [scoped_mode]
            if scoped_mode == "teleprompter":
                # Only propagate art-font updates to Bar/Island when the user explicitly opted into follow_art_font.
                if bool((overlays.get("desktop_bar") or {}).get("follow_art_font", False)):
                    modes_list.append("desktop_bar")
                if bool((overlays.get("dynamic_island") or {}).get("follow_art_font", False)):
                    modes_list.append("dynamic_island")
            target_modes: tuple[OverlayModeId, ...] = tuple(modes_list)
        else:
            target_modes = ALL_OVERLAY_MODES

        art_font_family = self._effective_art_font_family(overlays)

        # 1. Teleprompter (strictly isolated)
        if "teleprompter" in target_modes:
            tp_cfg = copy.deepcopy(overlays.get("teleprompter", {}) or {})
            tp_enabled = bool(tp_cfg.get("enabled", False))
            was_tp_enabled = "teleprompter" in self._enabled_modes
            prev_tp_bi = self._last_bilingual.get("teleprompter")
            new_tp_bi = str(tp_cfg.get("bilingual_mode", "bilingual"))

            if tp_enabled:
                self._enabled_modes.add("teleprompter")
                tp_effective, tp_palette = self._resolve_tp_override_payload(tp_cfg)
                tp_snapshot = (tp_effective, tp_palette)
                tp_needs_apply = (
                    self._teleprompter is None
                    or not was_tp_enabled
                    or self._last_applied_mode_cfg.get("teleprompter") != tp_snapshot
                )
                if tp_needs_apply:
                    tp = self._ensure_teleprompter()
                    was_visible = tp.isVisible()
                    tp_payload = copy.deepcopy(tp_effective)
                    tp_payload["enabled"] = True
                    tp_payload["exclude_from_capture"] = self._screenshot_auto_hide_enabled
                    tp.set_mode_enabled(True)
                    tp.apply_config(tp_payload, tp_palette)
                    self._last_applied_mode_cfg["teleprompter"] = tp_snapshot

                    tp_bi_changed = prev_tp_bi is not None and prev_tp_bi != new_tp_bi
                    if tp_bi_changed:
                        # Any bilingual mode switch clears ONLY teleprompter's history & stale frame
                        tp.clear_lyrics()
                        self._last_frames.pop("teleprompter", None)

                    self._apply_capture_exclusion(tp)
                    should_show_tp = (
                        not self._playback_cleared
                        and not self._manually_faded_out
                        and not self.is_screenshot_suppressed
                        and not self._is_mode_paused_hidden("teleprompter")
                    )
                    if should_show_tp:
                        self._show_overlay(tp, smooth=pause_unhid)
                        cached = self._last_frames.get("teleprompter")
                        if (
                            (pause_unhid or not was_visible or not was_tp_enabled)
                            and cached is not None
                            and not cached.paused_hidden
                            and cached.bilingual_mode == new_tp_bi
                            and not tp_bi_changed
                        ):
                            tp.update_frame(cached)
                    else:
                        active_temp_guide = (
                            bool(getattr(tp, "_preview_temp_shown", False))
                            and tp._now_ms() < float(getattr(tp, "_guide_until_ms", 0.0))
                        )
                        if self.is_screenshot_suppressed or (not tp.is_fading_out and not active_temp_guide):
                            tp.set_overlay_visible(False)
                elif self._teleprompter is not None:
                    if screenshot_setting_changed:
                        self._teleprompter.set_exclude_from_capture(self._screenshot_auto_hide_enabled)
                        self._apply_capture_exclusion(self._teleprompter)
                    if pause_unhid:
                        should_show_tp = (
                            not self._playback_cleared
                            and not self.is_screenshot_suppressed
                            and not self._is_mode_paused_hidden("teleprompter")
                        )
                        if should_show_tp:
                            self._show_overlay(self._teleprompter, smooth=True)
                            cached = self._last_frames.get("teleprompter")
                            if (
                                cached is not None
                                and not cached.paused_hidden
                                and cached.bilingual_mode == new_tp_bi
                            ):
                                self._teleprompter.update_frame(cached)
                self._last_bilingual["teleprompter"] = new_tp_bi
            else:
                self._enabled_modes.discard("teleprompter")
                self._last_applied_mode_cfg.pop("teleprompter", None)
                self._last_bilingual["teleprompter"] = new_tp_bi
                if self._teleprompter is not None:
                    self._teleprompter.set_mode_enabled(False)
                    if was_tp_enabled or (
                        self._teleprompter.isVisible() and not self._teleprompter._guide_only_preview
                    ):
                        self._teleprompter.set_overlay_visible(False)

        # 2. Classic Desktop Bar (strictly isolated)
        if "desktop_bar" in target_modes:
            bar_cfg = copy.deepcopy(overlays.get("desktop_bar", {}) or {})
            bar_cfg["font_family"] = art_font_family if bool(bar_cfg.get("follow_art_font", False)) else ""
            bar_enabled = bool(bar_cfg.get("enabled", False))
            was_bar_enabled = "desktop_bar" in self._enabled_modes
            prev_bar_bi = self._last_bilingual.get("desktop_bar")
            new_bar_bi = str(bar_cfg.get("bilingual_mode", "bilingual"))

            # Centered DesktopBar width resizing: keep horizontal center anchored when width changes
            bar_width = int(bar_cfg.get("width", 780) or 780)
            bar_x = bar_cfg.get("x")
            bar_y = bar_cfg.get("y")
            if (
                self._last_bar_width is not None
                and bar_width != self._last_bar_width
                and bar_x is not None
                and bar_x == self._last_bar_x
            ):
                centered_x = compute_centered_bar_x(
                    int(bar_x),
                    self._last_bar_width,
                    bar_width,
                    int(bar_y) if bar_y is not None else None,
                )
                bar_cfg["x"] = centered_x
                bar_x = centered_x
                self._config.set("overlays", "desktop_bar", "x", centered_x, save=True)
            self._last_bar_width = bar_width
            self._last_bar_x = bar_x

            if bar_enabled:
                self._enabled_modes.add("desktop_bar")
                bar_snapshot = (bar_cfg, self._palette)
                bar_needs_apply = (
                    self._desktop_bar is None
                    or not was_bar_enabled
                    or self._last_applied_mode_cfg.get("desktop_bar") != bar_snapshot
                )
                if bar_needs_apply:
                    bar = self._ensure_desktop_bar()
                    was_visible = bar.isVisible()
                    bar.apply_config(copy.deepcopy(bar_cfg), self._palette)
                    self._last_applied_mode_cfg["desktop_bar"] = bar_snapshot

                    bar_bi_changed = prev_bar_bi is not None and prev_bar_bi != new_bar_bi
                    if bar_bi_changed:
                        self._last_frames.pop("desktop_bar", None)

                    bar_click_through = bar.effective_click_through
                    self._configure_surface_window(
                        bar,
                        click_through=bar_click_through,
                        anchor_top=False,
                        namespace="wuxian-desktop-bar",
                    )
                    should_show_bar = (
                        not self._playback_cleared
                        and not self._manually_faded_out
                        and not self.is_screenshot_suppressed
                        and not self._is_mode_paused_hidden("desktop_bar")
                    )
                    if should_show_bar:
                        self._show_surface_window(
                            bar,
                            click_through=bar_click_through,
                            anchor_top=False,
                            namespace="wuxian-desktop-bar",
                            smooth=pause_unhid,
                            already_configured=True,
                            was_visible=was_visible,
                        )
                        cached = self._last_frames.get("desktop_bar")
                        if (
                            (not was_visible or not was_bar_enabled)
                            and cached is not None
                            and not bar_bi_changed
                            and cached.bilingual_mode == new_bar_bi
                        ):
                            bar.update_frame(cached)
                    else:
                        if self.is_screenshot_suppressed or not bar.is_fading_out:
                            bar.set_overlay_visible(False)
                elif self._desktop_bar is not None:
                    if screenshot_setting_changed:
                        self._apply_capture_exclusion(self._desktop_bar)
                    if pause_unhid:
                        should_show_bar = (
                            not self._playback_cleared
                            and not self.is_screenshot_suppressed
                            and not self._is_mode_paused_hidden("desktop_bar")
                        )
                        if should_show_bar:
                            was_visible = self._desktop_bar.isVisible()
                            self._show_surface_window(
                                self._desktop_bar,
                                click_through=self._desktop_bar.effective_click_through,
                                anchor_top=False,
                                namespace="wuxian-desktop-bar",
                                smooth=True,
                            )
                            cached = self._last_frames.get("desktop_bar")
                            if not was_visible and cached is not None and cached.bilingual_mode == new_bar_bi:
                                self._desktop_bar.update_frame(cached)
                self._last_bilingual["desktop_bar"] = new_bar_bi
            else:
                self._enabled_modes.discard("desktop_bar")
                self._last_applied_mode_cfg.pop("desktop_bar", None)
                self._last_bilingual["desktop_bar"] = new_bar_bi
                if self._desktop_bar is not None and (was_bar_enabled or self._desktop_bar.isVisible()):
                    self._desktop_bar.set_overlay_visible(False)

        # 3. Dynamic Island (strictly isolated)
        if "dynamic_island" in target_modes:
            isl_cfg = copy.deepcopy(overlays.get("dynamic_island", {}) or {})
            isl_cfg["font_family"] = art_font_family if bool(isl_cfg.get("follow_art_font", False)) else ""
            isl_enabled = bool(isl_cfg.get("enabled", False))
            was_isl_enabled = "dynamic_island" in self._enabled_modes
            prev_isl_bi = self._last_bilingual.get("dynamic_island")
            new_isl_bi = str(isl_cfg.get("bilingual_mode", "bilingual"))

            if isl_enabled:
                self._enabled_modes.add("dynamic_island")
                isl_snapshot = (isl_cfg, self._palette)
                isl_needs_apply = (
                    self._dynamic_island is None
                    or not was_isl_enabled
                    or self._last_applied_mode_cfg.get("dynamic_island") != isl_snapshot
                )
                if isl_needs_apply:
                    island = self._ensure_dynamic_island()
                    was_visible = island.isVisible()
                    island.apply_config(copy.deepcopy(isl_cfg), self._palette)
                    self._last_applied_mode_cfg["dynamic_island"] = isl_snapshot

                    isl_bi_changed = prev_isl_bi is not None and prev_isl_bi != new_isl_bi
                    if isl_bi_changed:
                        self._last_frames.pop("dynamic_island", None)

                    isl_click_through = bool(isl_cfg.get("locked", False)) or str(
                        isl_cfg.get("hover_mode", "auto_hide")
                    ) != "expand"
                    self._configure_surface_window(
                        island,
                        click_through=isl_click_through,
                        anchor_top=True,
                        namespace="wuxian-dynamic-island",
                    )
                    should_show_isl = (
                        not self._playback_cleared
                        and not self._manually_faded_out
                        and not self.is_screenshot_suppressed
                        and not self._is_mode_paused_hidden("dynamic_island")
                    )
                    if should_show_isl:
                        if not island.hover_hidden:
                            self._show_surface_window(
                                island,
                                click_through=isl_click_through,
                                anchor_top=True,
                                namespace="wuxian-dynamic-island",
                                smooth=pause_unhid,
                                already_configured=True,
                                was_visible=was_visible,
                            )
                        cached = self._last_frames.get("dynamic_island")
                        if (
                            (not was_visible or not was_isl_enabled)
                            and cached is not None
                            and not isl_bi_changed
                            and cached.bilingual_mode == new_isl_bi
                        ):
                            island.update_frame(cached)
                    else:
                        if self.is_screenshot_suppressed or not island.is_fading_out:
                            island.set_overlay_visible(False)
                elif self._dynamic_island is not None:
                    if screenshot_setting_changed:
                        self._apply_capture_exclusion(self._dynamic_island)
                    if pause_unhid:
                        should_show_isl = (
                            not self._playback_cleared
                            and not self.is_screenshot_suppressed
                            and not self._is_mode_paused_hidden("dynamic_island")
                        )
                        if should_show_isl and not self._dynamic_island.hover_hidden:
                            was_visible = self._dynamic_island.isVisible()
                            isl_ct = self._dynamic_island.locked or self._dynamic_island.hover_mode != "expand"
                            self._show_surface_window(
                                self._dynamic_island,
                                click_through=isl_ct,
                                anchor_top=True,
                                namespace="wuxian-dynamic-island",
                                smooth=True,
                            )
                            cached = self._last_frames.get("dynamic_island")
                            if not was_visible and cached is not None and cached.bilingual_mode == new_isl_bi:
                                self._dynamic_island.update_frame(cached)
                self._last_bilingual["dynamic_island"] = new_isl_bi
            else:
                self._enabled_modes.discard("dynamic_island")
                self._last_applied_mode_cfg.pop("dynamic_island", None)
                self._last_bilingual["dynamic_island"] = new_isl_bi
                if self._dynamic_island is not None and (was_isl_enabled or self._dynamic_island.isVisible()):
                    self._dynamic_island.set_overlay_visible(False)

        self._sync_screenshot_poll_timer()
        self._ensure_overlay_z_order()
        self.settings_applied.emit()

    def dispatch_frames(self, frames: dict[OverlayModeId, ActiveLyricFrame]) -> None:
        """Deliver per-mode immutable frames to every enabled overlay simultaneously."""
        if self._closed or not frames:
            return

        guard_changed = self._playback_cleared or self._manually_faded_out
        valid_received = False
        has_active_frame = False
        for mode_id, frame in frames.items():
            if mode_id not in ALL_OVERLAY_MODES:
                continue
            valid_received = True
            self._last_frames[mode_id] = frame
            effective_paused = bool(frame.paused_hidden) and self._pause_hide_enabled
            guard_changed |= self._mode_paused_hidden[mode_id] != effective_paused
            self._mode_paused_hidden[mode_id] = effective_paused
            if not effective_paused:
                has_active_frame = True

        if not valid_received:
            return
        if has_active_frame:
            self._playback_cleared = False
            self._manually_faded_out = False

        if self._enabled_modes:
            self._paused_hidden = all(
                self._mode_paused_hidden.get(m, False) for m in self._enabled_modes
            )
        else:
            self._paused_hidden = False

        suppressed = self.is_screenshot_suppressed

        if guard_changed:
            self._sync_topmost_guard()

        # Teleprompter
        if "teleprompter" in self._enabled_modes and "teleprompter" in frames:
            tp = self._ensure_teleprompter()
            frame = frames["teleprompter"]
            if suppressed:
                tp.set_overlay_visible(False)
            elif self._mode_paused_hidden["teleprompter"]:
                tp.graceful_fade_out(hide_when_done=True)
            else:
                if not tp.isVisible():
                    self._show_overlay(tp, smooth=True)
                    self._apply_capture_exclusion(tp)
                    self._ensure_overlay_z_order()
                tp.update_frame(frame)

        # Classic Desktop Bar
        if "desktop_bar" in self._enabled_modes and "desktop_bar" in frames:
            bar = self._ensure_desktop_bar()
            frame = frames["desktop_bar"]
            if suppressed:
                bar.set_overlay_visible(False)
            elif self._mode_paused_hidden["desktop_bar"]:
                bar.graceful_fade_out(hide_when_done=True)
            else:
                bar.update_frame(frame)
                if not bar.isVisible() or bar.is_fading_out:
                    self._show_surface_window(
                        bar,
                        click_through=bar.effective_click_through,
                        anchor_top=False,
                        namespace="wuxian-desktop-bar",
                        smooth=True,
                    )

        # Dynamic Island
        if "dynamic_island" in self._enabled_modes and "dynamic_island" in frames:
            island = self._ensure_dynamic_island()
            frame = frames["dynamic_island"]
            if suppressed:
                island.set_overlay_visible(False)
            elif self._mode_paused_hidden["dynamic_island"]:
                island.graceful_fade_out(hide_when_done=True)
            else:
                island.update_frame(frame)
                # Respect hover_hidden when user cursor is parked over the top capsule
                if (not island.isVisible() or island.is_fading_out) and not island.hover_hidden:
                    isl_ct = island.locked or island.hover_mode != "expand"
                    self._show_surface_window(
                        island,
                        click_through=isl_ct,
                        anchor_top=True,
                        namespace="wuxian-dynamic-island",
                        smooth=True,
                    )

    def clear_playback(self, *, graceful: bool = True) -> None:
        """Clear cached frames, reset playback/pause-hide state, and fade out or hide overlays cleanly.

        When ``graceful=True`` (default), visible overlays smoothly execute their
        exit fade-out before clearing and hiding; when ``graceful=False`` or
        screenshot-suppressed, all overlays clear and hide immediately.
        Prevents vanished media players from leaving stuck lyrics on screen and
        prevents screenshot-resume or hover-restore from resurrecting vanished tracks.
        """
        if self._closed:
            return
        self._playback_cleared = True
        self._sync_topmost_guard()
        self._last_frames.clear()
        self._paused_hidden = False
        for mode_id in ALL_OVERLAY_MODES:
            self._mode_paused_hidden[mode_id] = False

        use_graceful = bool(graceful) and not self.is_screenshot_suppressed
        for surface in (self._teleprompter, self._desktop_bar, self._dynamic_island):
            if surface is None:
                continue
            if use_graceful and surface.isVisible() and hasattr(surface, "graceful_fade_out"):
                try:
                    surface.graceful_fade_out(hide_when_done=True)
                    continue
                except Exception:
                    pass
            try:
                surface.clear_lyrics()
            except Exception:
                pass
            try:
                surface.set_overlay_visible(False)
            except Exception:
                pass

    def graceful_fade_out_all(self) -> None:
        """Gracefully fade out all visible overlay surfaces (e.g. manual output pause) without altering enabled modes."""
        if self._closed:
            return
        self._manually_faded_out = True
        self._sync_topmost_guard()
        suppressed = self.is_screenshot_suppressed
        for surface in (self._teleprompter, self._desktop_bar, self._dynamic_island):
            if surface is None:
                continue
            if not suppressed and surface.isVisible() and hasattr(surface, "graceful_fade_out"):
                try:
                    surface.graceful_fade_out(hide_when_done=True)
                    continue
                except Exception:
                    pass
            try:
                surface.set_overlay_visible(False)
            except Exception:
                pass

    def toggle_mode(self, mode_id: OverlayModeId, enabled: bool | None = None) -> bool:
        """Toggle or set a single overlay mode without altering any other mode."""
        if mode_id not in ALL_OVERLAY_MODES:
            raise ValueError(f"Unknown overlay mode: {mode_id!r}")
        current = bool(self._config.get("overlays", mode_id, "enabled", default=False))
        target = (not current) if enabled is None else bool(enabled)
        self._config.set("overlays", mode_id, "enabled", target, save=True)
        self.apply_settings(changed_mode=mode_id)
        self.mode_changed.emit(mode_id, target)
        return target

    def toggle_bar_lock(self, locked: bool | None = None) -> bool:
        """Toggle or set DesktopBar lock state with drag-safe unlock."""
        current = bool(self._config.get("overlays", "desktop_bar", "locked", default=False))
        target = (not current) if locked is None else bool(locked)
        self._config.set("overlays", "desktop_bar", "locked", target, save=True)
        if self._desktop_bar is not None and not target:
            # Ensure tray/shortcut unlock never triggers an accidental drag
            self._desktop_bar.unlock_without_drag()
        self.apply_settings(changed_mode="desktop_bar")
        self.bar_lock_changed.emit(target)
        return target

    def _prepare_area_preview(self) -> TeleprompterWindow | None:
        if self._closed:
            return None
        tp_just_created = self._teleprompter is None
        tp = self._ensure_teleprompter()
        tp_enabled = "teleprompter" in self._enabled_modes
        tp_cfg = copy.deepcopy(self._config.get("overlays", "teleprompter", default={}) or {})
        tp_effective, tp_palette = self._resolve_tp_override_payload(tp_cfg)
        tp_payload = copy.deepcopy(tp_effective)
        tp_payload["enabled"] = tp_enabled
        tp_payload["exclude_from_capture"] = self._screenshot_auto_hide_enabled
        tp_snapshot = (tp_effective, tp_palette)

        if tp_just_created or not tp_enabled or self._last_applied_mode_cfg.get("teleprompter") != tp_snapshot:
            tp.set_mode_enabled(tp_enabled)
            tp.apply_config(tp_payload, tp_palette)
            if tp_enabled:
                self._last_applied_mode_cfg["teleprompter"] = tp_snapshot
        else:
            tp.set_mode_enabled(tp_enabled)

        self._apply_capture_exclusion(tp)
        return None if self.is_screenshot_suppressed else tp

    def preview_focus_area(self, focus_area: dict, avoid: bool = True, duration_ms: int = 2400) -> None:
        tp = self._prepare_area_preview()
        if tp is not None:
            tp.set_focus_area_preview(focus_area, avoid=avoid, duration_ms=max(600, int(duration_ms)))

    def preview_display_area(self, area: DisplayAreaConfig, duration_ms: int = 2400) -> None:
        tp = self._prepare_area_preview()
        if tp is not None:
            tp.set_area_preview(area, duration_ms=max(600, int(duration_ms)))

    def set_screenshot_suppressed(self, suppressed: bool) -> None:
        """Temporarily suppress or restore all active overlays during screenshot capture."""
        suppressed = bool(suppressed)
        if self._manual_screenshot_suppressed == suppressed:
            return
        self._manual_screenshot_suppressed = suppressed
        self._sync_visibility_for_suppression()

    def close(self) -> None:
        self.shutdown()

    def shutdown(self) -> None:
        """Gracefully stop timers and dispose all overlay windows."""
        if self._closed:
            return
        self._closed = True
        if self._topmost_guard_timer is not None:
            self._topmost_guard_timer.stop()
        self._screenshot_poll_timer.stop()

        for surface in (self._teleprompter, self._desktop_bar, self._dynamic_island):
            if surface is None:
                continue
            try:
                surface.set_overlay_visible(False)
            except Exception:
                pass
            try:
                surface.close()
                surface.deleteLater()
            except Exception:
                pass

        self._teleprompter = None
        self._desktop_bar = None
        self._dynamic_island = None
        self._enabled_modes.clear()
        self._last_frames.clear()
        self._last_applied_mode_cfg.clear()
        self._tp_runtime_override.clear()
        self._playback_cleared = True
        self._manually_faded_out = False

    # ------------------------------------------------------------------
    # Internal window lifecycle & platform helper wiring
    # ------------------------------------------------------------------

    def _ensure_teleprompter(self) -> TeleprompterWindow:
        if self._teleprompter is None:
            self._teleprompter = TeleprompterWindow(self._overlay_helper)
            self._init_rendering(self._teleprompter)
        return self._teleprompter

    def _ensure_desktop_bar(self) -> DesktopBarWindow:
        if self._desktop_bar is None:
            bar = DesktopBarWindow(self._overlay_helper)
            bar.prev_requested.connect(self.prev_requested.emit)
            bar.play_pause_requested.connect(self.play_pause_requested.emit)
            bar.next_requested.connect(self.next_requested.emit)
            bar.open_panel_requested.connect(self.open_panel_requested.emit)
            bar.lock_toggled.connect(self._on_bar_lock_toggled)
            bar.position_changed.connect(self._on_bar_position_changed)
            self._desktop_bar = bar
            self._init_rendering(bar)
        return self._desktop_bar

    def _ensure_dynamic_island(self) -> DynamicIslandWindow:
        if self._dynamic_island is None:
            island = DynamicIslandWindow(self._overlay_helper)
            island.prev_requested.connect(self.prev_requested.emit)
            island.play_pause_requested.connect(self.play_pause_requested.emit)
            island.next_requested.connect(self.next_requested.emit)
            island.open_panel_requested.connect(self.open_panel_requested.emit)
            island.can_restore = self._can_restore_island
            island.on_restore = self._restore_island_hover
            self._dynamic_island = island
            self._init_rendering(island)
        return self._dynamic_island

    def _configure_surface_window(
        self,
        widget: Any,
        *,
        click_through: bool,
        anchor_top: bool,
        namespace: str,
    ) -> None:
        if self._overlay_helper is None:
            return
        try:
            self._overlay_helper.configure_overlay_window(
                widget,
                click_through=click_through,
                fullscreen_layer=False,
                anchor_top=anchor_top,
                exclude_from_capture=self._screenshot_auto_hide_enabled,
                namespace=namespace,
            )
            try:
                widget._wuxian_surface_configured = True
            except Exception:
                pass
        except Exception as exc:
            self._logger.warning("Overlay helper configure failed (%s): %s", namespace, exc)

    @staticmethod
    def _show_overlay(widget: Any, *, smooth: bool) -> None:
        try:
            widget.set_overlay_visible(True, smooth=smooth)
        except TypeError:
            widget.set_overlay_visible(True)


    def _show_surface_window(
        self,
        widget: Any,
        *,
        click_through: bool,
        anchor_top: bool,
        namespace: str,
        use_overlay_visible: bool = True,
        already_configured: bool = False,
        was_visible: bool | None = None,
        smooth: bool = False,
    ) -> None:
        """Bind platform role BEFORE first show() (critical for Wayland zwlr_layer_shell_v1)
        and re-apply post-show platform configuration on Windows / non-layer-shell compositors."""
        prev_visible = bool(widget.isVisible()) if was_visible is None else bool(was_visible)
        if not already_configured and (
            not prev_visible or not bool(getattr(widget, "_wuxian_surface_configured", False))
        ):
            self._configure_surface_window(
                widget,
                click_through=click_through,
                anchor_top=anchor_top,
                namespace=namespace,
            )
        if use_overlay_visible:
            self._show_overlay(widget, smooth=smooth)
        elif not widget.isVisible():
            widget.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            widget.show()
        if not prev_visible and (
            sys.platform == "win32" or not bool(getattr(widget, "_wuxian_ls_bound", False))
        ):
            self._configure_surface_window(
                widget,
                click_through=click_through,
                anchor_top=anchor_top,
                namespace=namespace,
            )
        self._apply_capture_exclusion(widget)
        if not prev_visible:
            self._enforce_windows_topmost(force=True)

    def _apply_capture_exclusion(self, widget: Any) -> None:
        if self._overlay_helper is None:
            return
        try:
            self._overlay_helper.set_exclude_from_capture(widget, self._screenshot_auto_hide_enabled)
        except Exception:
            pass

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        # Includes autonomous island hover hides and the end of a graceful fade.
        if event.type() in (QEvent.Type.Show, QEvent.Type.Hide):
            self._sync_topmost_guard()
        return super().eventFilter(watched, event)

    def _sync_topmost_guard(self) -> list[GpuOverlayWindow]:
        timer = self._topmost_guard_timer
        if timer is None:
            return []
        visible = []
        if (not self._closed and not self._paused_hidden and not self.is_screenshot_suppressed
                and not self._playback_cleared and not self._manually_faded_out
                and callable(getattr(self._overlay_helper, "ensure_topmost", None))):
            for mode, surface in (("teleprompter", self._teleprompter),
                                  ("desktop_bar", self._desktop_bar),
                                  ("dynamic_island", self._dynamic_island)):
                if (mode in self._enabled_modes and not self._is_mode_paused_hidden(mode)
                        and surface is not None and surface.isVisible()):
                    visible.append(surface)
        if visible and not timer.isActive():
            timer.start()
        elif not visible and timer.isActive():
            timer.stop()
        return visible

    def _enforce_windows_topmost(self, *, force: bool = False) -> None:
        for surface in self._sync_topmost_guard():
            # Native checks ignore our own PID. Lift higher siblings after a repair.
            if self._overlay_helper.ensure_topmost(surface, force=force):
                force = True

    def _ensure_overlay_z_order(self) -> None:
        """Keep interactive DesktopBar & DynamicIsland stacked cleanly above full-screen Teleprompter."""
        if self._topmost_guard_timer is not None:
            self._enforce_windows_topmost(force=True)
            return
        if self._closed or self._teleprompter is None or not self._teleprompter.isVisible():
            return
        for surface in (self._desktop_bar, self._dynamic_island):
            if surface is not None and surface.isVisible() and hasattr(surface, "raise_"):
                try:
                    surface.raise_()
                except Exception:
                    pass

    def _is_mode_paused_hidden(self, mode_id: OverlayModeId) -> bool:
        return self._pause_hide_enabled and self._mode_paused_hidden.get(mode_id, False)

    def _on_bar_lock_toggled(self, locked: bool) -> None:
        if self._closed:
            return
        locked = bool(locked)
        self._config.set("overlays", "desktop_bar", "locked", locked, save=True)
        cached = self._last_applied_mode_cfg.get("desktop_bar")
        if cached is not None:
            cfg_copy, pal = cached
            cfg_copy["locked"] = locked
            self._last_applied_mode_cfg["desktop_bar"] = (cfg_copy, pal)
        if self._desktop_bar is not None:
            self._configure_surface_window(
                self._desktop_bar,
                click_through=self._desktop_bar.effective_click_through,
                anchor_top=False,
                namespace="wuxian-desktop-bar",
            )
        self._enforce_windows_topmost(force=True)
        self.bar_lock_changed.emit(locked)

    def _on_bar_position_changed(self, x: int, y: int) -> None:
        if self._closed:
            return
        self._last_bar_x = int(x)
        self._config.set("overlays", "desktop_bar", "x", int(x), save=False)
        self._config.set("overlays", "desktop_bar", "y", int(y), save=True)
        cached = self._last_applied_mode_cfg.get("desktop_bar")
        if cached is not None:
            cfg_copy, pal = cached
            cfg_copy["x"] = int(x)
            cfg_copy["y"] = int(y)
            self._last_applied_mode_cfg["desktop_bar"] = (cfg_copy, pal)
        self.bar_position_changed.emit(int(x), int(y))

    def _can_restore_island(self) -> bool:
        if self._closed or self._playback_cleared or self._manually_faded_out:
            return False
        if "dynamic_island" not in self._enabled_modes:
            return False
        if self.is_screenshot_suppressed:
            return False
        if self._is_mode_paused_hidden("dynamic_island"):
            return False
        return self._dynamic_island is not None

    def _restore_island_hover(self) -> None:
        if not self._can_restore_island() or self._dynamic_island is None:
            return
        island = self._dynamic_island
        cached = self._last_frames.get("dynamic_island")
        if cached is not None:
            island.update_frame(cached)
        island.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        if not island.isVisible():
            isl_ct = island.locked or island.hover_mode != "expand"
            self._show_surface_window(
                island,
                click_through=isl_ct,
                anchor_top=True,
                namespace="wuxian-dynamic-island",
                use_overlay_visible=False,
            )

    def _sync_screenshot_poll_timer(self) -> None:
        should_poll = (
            not self._closed
            and self._screenshot_auto_hide_enabled
            and bool(self._enabled_modes)
            and self._overlay_helper is not None
        )
        if should_poll:
            if not self._screenshot_poll_timer.isActive():
                self._screenshot_poll_timer.start()
        else:
            self._screenshot_poll_timer.stop()
            if self._auto_screenshot_suppressed:
                self._auto_screenshot_suppressed = False
                self._sync_visibility_for_suppression()

    def _poll_screenshot_tool(self) -> None:
        if self._closed or self._overlay_helper is None:
            self._screenshot_poll_timer.stop()
            return
        try:
            active = bool(self._overlay_helper.is_screenshot_tool_active())
        except Exception:
            active = False
        if active != self._auto_screenshot_suppressed:
            self._auto_screenshot_suppressed = active
            self._sync_visibility_for_suppression()

    def _sync_visibility_for_suppression(self) -> None:
        if self._closed:
            return
        suppressed = self.is_screenshot_suppressed
        if suppressed:
            self._sync_topmost_guard()
            if self._teleprompter is not None:
                self._teleprompter.set_overlay_visible(False)
            if self._desktop_bar is not None:
                self._desktop_bar.set_overlay_visible(False)
            if self._dynamic_island is not None:
                self._dynamic_island.set_overlay_visible(False)
            return

        # Do not resurrect overlays after playback has been cleared or manually paused
        if self._playback_cleared or self._manually_faded_out:
            return

        # Restore enabled surfaces cleanly without stealing focus
        if "teleprompter" in self._enabled_modes and not self._is_mode_paused_hidden("teleprompter"):
            tp = self._ensure_teleprompter()
            tp.set_overlay_visible(True)
            self._apply_capture_exclusion(tp)
            cached = self._last_frames.get("teleprompter")
            if cached is not None and not cached.paused_hidden:
                tp.update_frame(cached)
            self._enforce_windows_topmost(force=True)

        if "desktop_bar" in self._enabled_modes and not self._is_mode_paused_hidden("desktop_bar"):
            bar = self._ensure_desktop_bar()
            cached = self._last_frames.get("desktop_bar")
            if cached is not None:
                bar.update_frame(cached)
            self._show_surface_window(
                bar,
                click_through=bar.effective_click_through,
                anchor_top=False,
                namespace="wuxian-desktop-bar",
            )

        if "dynamic_island" in self._enabled_modes and not self._is_mode_paused_hidden("dynamic_island"):
            island = self._ensure_dynamic_island()
            cached = self._last_frames.get("dynamic_island")
            if cached is not None:
                island.update_frame(cached)
            if not island.hover_hidden:
                isl_ct = island.locked or island.hover_mode != "expand"
                self._show_surface_window(
                    island,
                    click_through=isl_ct,
                    anchor_top=True,
                    namespace="wuxian-dynamic-island",
                )
