"""Windows Win32/DWM overlay helper: click-through, WDA_EXCLUDEFROMCAPTURE, Win11 theme frame, screenshot detection."""

from __future__ import annotations

import ctypes
import os
import sys
import time
from typing import Any

from ..logging_util import get_logger
from ..models import ThemePalette
from .base import OverlayWindowHelper

# Win32 extended window styles
GWL_EXSTYLE = -20
HWND_TOPMOST = -1
GW_HWNDPREV = 3
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
SWP_NOOWNERZORDER = 0x0200
WS_EX_TRANSPARENT = 0x00000020
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000

# SetWindowPos flags
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020

# SetWindowDisplayAffinity flags
WDA_NONE = 0x00000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011

# DWM window attributes (Win10 1903+ / Win11)
DWMWA_USE_IMMERSIVE_DARK_MODE_BEFORE_20H1 = 19
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_BORDER_COLOR = 34
DWMWA_CAPTION_COLOR = 35
DWMWA_TEXT_COLOR = 36

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

WINDOWS_SCREENSHOT_PROCESSES = frozenset(
    {
        "screenclippinghost",
        "snippingtool",
        "qqscreenshot",
        "snipaste",
        "pixpin",
        "sharex",
        "wechat",
    }
)
_WECHAT_CAPTURE_CLASS_TOKENS = ("screenshot", "snapshot", "capture", "snip", "screen")


_IGNORED_ZORDER_CLASSES = frozenset(name.casefold() for name in (
    "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "NotifyIconOverflowWindow",
    "TopLevelWindowForOverflowXamlIsland", "Windows.UI.Core.CoreWindow",
    "Xaml_WindowedPopupClass", "Progman", "WorkerW", "#32768", "tooltips_class32",
))


def _is_ignored_zorder_shell_class(cls: str) -> bool:
    return cls.casefold() in _IGNORED_ZORDER_CLASSES


def hex_to_colorref(hex_color: str) -> int | None:
    """Convert `#RRGGBB` (or `#AARRGGBB`) hex string into Win32 COLORREF (`0x00BBGGRR`)."""
    raw = str(hex_color or "").strip().lstrip("#")
    if len(raw) == 8:
        raw = raw[2:]
    if len(raw) != 6:
        return None
    try:
        r = int(raw[0:2], 16)
        g = int(raw[2:4], 16)
        b = int(raw[4:6], 16)
    except ValueError:
        return None
    return (b << 16) | (g << 8) | r


def is_dark_hex_color(hex_color: str) -> bool:
    """Determine whether a `#RRGGBB` color is visually dark using perceived luminance."""
    raw = str(hex_color or "").strip().lstrip("#")
    if len(raw) == 8:
        raw = raw[2:]
    if len(raw) != 6:
        return True
    try:
        r = int(raw[0:2], 16)
        g = int(raw[2:4], 16)
        b = int(raw[4:6], 16)
    except ValueError:
        return True
    luminance = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return luminance < 140.0


def matches_windows_screenshot_foreground(process_name: str, window_class: str = "") -> bool:
    """Pure matcher for active Windows screenshot capture foreground processes."""
    stem = os.path.basename(str(process_name or "").strip()).lower()
    if stem.endswith(".exe"):
        stem = stem[:-4]
    if stem not in WINDOWS_SCREENSHOT_PROCESSES:
        return False
    if stem == "wechat":
        cls = str(window_class or "").strip().lower()
        # Avoid hiding lyrics whenever the user simply chats in WeChat's main window.
        if cls and not any(tok in cls for tok in _WECHAT_CAPTURE_CLASS_TOKENS):
            return False
    return True


def _get_widget_hwnd(widget: Any) -> int:
    if widget is None:
        return 0
    try:
        return int(widget.winId())
    except Exception:
        return 0


class _Win32Api:
    """Lazy-initialized Win32 ctypes bindings with exact 64-bit safe prototypes."""

    def __init__(self) -> None:
        self.available = False
        if sys.platform != "win32":
            return
        try:
            from ctypes import wintypes

            self.user32 = ctypes.WinDLL("user32", use_last_error=True)
            self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            self.dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)

            if hasattr(self.user32, "GetWindowLongPtrW"):
                self._get_wl = self.user32.GetWindowLongPtrW
                self._set_wl = self.user32.SetWindowLongPtrW
                long_ptr = ctypes.c_ssize_t
            else:
                self._get_wl = self.user32.GetWindowLongW
                self._set_wl = self.user32.SetWindowLongW
                long_ptr = ctypes.c_long

            self._get_wl.argtypes = [wintypes.HWND, ctypes.c_int]
            self._get_wl.restype = long_ptr
            self._set_wl.argtypes = [wintypes.HWND, ctypes.c_int, long_ptr]
            self._set_wl.restype = long_ptr

            self.user32.SetWindowPos.argtypes = [
                wintypes.HWND,
                wintypes.HWND,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                wintypes.UINT,
            ]
            self.user32.SetWindowPos.restype = wintypes.BOOL

            self.user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
            self.user32.SetWindowDisplayAffinity.restype = wintypes.BOOL

            self.user32.GetForegroundWindow.argtypes = []
            self.user32.GetForegroundWindow.restype = wintypes.HWND
            self.user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
            self.user32.GetWindow.restype = wintypes.HWND
            self.user32.IsWindowVisible.argtypes = [wintypes.HWND]
            self.user32.IsWindowVisible.restype = wintypes.BOOL
            self.user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
            self.user32.GetWindowRect.restype = wintypes.BOOL

            self.user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
            self.user32.GetWindowThreadProcessId.restype = wintypes.DWORD

            self.user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
            self.user32.GetClassNameW.restype = ctypes.c_int

            self.kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            self.kernel32.OpenProcess.restype = wintypes.HANDLE

            self.kernel32.QueryFullProcessImageNameW.argtypes = [
                wintypes.HANDLE,
                wintypes.DWORD,
                wintypes.LPWSTR,
                ctypes.POINTER(wintypes.DWORD),
            ]
            self.kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL

            self.kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            self.kernel32.CloseHandle.restype = wintypes.BOOL

            self.kernel32.GetLastError.argtypes = []
            self.kernel32.GetLastError.restype = wintypes.DWORD

            self.dwmapi.DwmSetWindowAttribute.argtypes = [
                wintypes.HWND,
                wintypes.DWORD,
                ctypes.c_void_p,
                wintypes.DWORD,
            ]
            self.dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long

            self.available = True
        except Exception as exc:
            get_logger().warning("Win32 API binding init failed: %s", exc)
            self.available = False


class WindowsOverlayHelper(OverlayWindowHelper):
    """Win32/DWM overlay helper for Windows 10/11."""

    def __init__(self) -> None:
        self._api = _Win32Api()
        self._ss_cache_ts: float = 0.0
        self._ss_cache_val: bool = False
        self._ss_cache_ttl: float = 0.25
        self._last_capture_exclude_ok: bool | None = None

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
        del fullscreen_layer, anchor_top, namespace
        if widget is None:
            return
        try:
            from PySide6.QtCore import Qt

            was_visible = bool(widget.isVisible())
            flags = (
                Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowStaysOnTopHint
                | Qt.WindowType.Tool
                | Qt.WindowType.WindowDoesNotAcceptFocus
            )
            cur_flags = widget.windowFlags() if hasattr(widget, "windowFlags") else None
            if cur_flags != flags:
                widget.setWindowFlags(flags)
            widget.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            widget.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, bool(click_through))
            if was_visible and not widget.isVisible():
                widget.show()
        except Exception:
            pass

        self.set_click_through(widget, click_through)
        self.set_exclude_from_capture(widget, exclude_from_capture)

    def set_click_through(self, widget: Any, enabled: bool) -> None:
        if widget is None:
            return
        pass_through = bool(enabled)
        try:
            from PySide6.QtCore import Qt

            widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, pass_through)
        except Exception:
            pass

        if not self._api.available:
            return
        hwnd = _get_widget_hwnd(widget)
        if not hwnd:
            return
        try:
            ex_style = int(self._api._get_wl(hwnd, GWL_EXSTYLE))
            if pass_through:
                new_style = ex_style | WS_EX_TRANSPARENT | WS_EX_LAYERED
            else:
                # Preserve WS_EX_LAYERED so WA_TranslucentBackground alpha stays intact.
                new_style = ex_style & ~WS_EX_TRANSPARENT
            new_style |= WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
            if new_style != ex_style:
                self._api._set_wl(hwnd, GWL_EXSTYLE, new_style)
                self._api.user32.SetWindowPos(
                    hwnd,
                    0,
                    0,
                    0,
                    0,
                    0,
                    SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED,
                )
        except Exception as exc:
            get_logger().warning("Win32 set_click_through failed: %s", exc)

        # Also covers configure_overlay_window(), which delegates style changes here.
        self.ensure_topmost(widget, force=True)

    def _has_occluding_window(self, hwnd: int) -> bool:
        from ctypes import wintypes

        user32 = self._api.user32
        rect, other = wintypes.RECT(), wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return False
        foreground = user32.GetForegroundWindow()
        own_pid, pid = os.getpid(), wintypes.DWORD()
        cls = ctypes.create_unicode_buffer(256)
        above = hwnd
        for _ in range(64):
            above = user32.GetWindow(above, GW_HWNDPREV)
            if not above or above == hwnd:
                break
            if not user32.IsWindowVisible(above):
                continue
            pid.value = 0
            user32.GetWindowThreadProcessId(above, ctypes.byref(pid))
            if not pid.value or pid.value == own_pid:
                continue
            if not user32.GetWindowRect(above, ctypes.byref(other)):
                continue
            if other.right <= other.left or other.bottom <= other.top:
                continue
            if above != foreground and (
                other.left >= rect.right or other.right <= rect.left
                or other.top >= rect.bottom or other.bottom <= rect.top
            ):
                continue
            if user32.GetClassNameW(above, cls, len(cls)) and _is_ignored_zorder_shell_class(cls.value):
                continue
            return True
        return False

    def ensure_topmost(self, widget: Any, *, force: bool = False) -> bool:
        if not self._api.available or widget is None:
            return False
        try:
            if not widget.isVisible():
                return False
            hwnd = _get_widget_hwnd(widget)
            if not hwnd or not self._api.user32.IsWindowVisible(hwnd) or self.is_screenshot_tool_active():
                return False
            if not force and self._api._get_wl(hwnd, GWL_EXSTYLE) & WS_EX_TOPMOST:
                if not self._has_occluding_window(hwnd):
                    return False
            return bool(self._api.user32.SetWindowPos(
                hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER,
            ))
        except (OSError, RuntimeError, ctypes.ArgumentError):
            return False

    def set_exclude_from_capture(self, widget: Any, enabled: bool) -> None:
        if not self._api.available or widget is None:
            return
        hwnd = _get_widget_hwnd(widget)
        if not hwnd:
            return
        affinity = WDA_EXCLUDEFROMCAPTURE if enabled else WDA_NONE
        try:
            if hasattr(ctypes, "set_last_error"):
                ctypes.set_last_error(0)
            ok = bool(self._api.user32.SetWindowDisplayAffinity(hwnd, affinity))
            self._last_capture_exclude_ok = ok
            if not ok:
                err_code = int(ctypes.get_last_error()) if hasattr(ctypes, "get_last_error") else 0
                if not err_code and hasattr(self._api.kernel32, "GetLastError"):
                    try:
                        err_code = int(self._api.kernel32.GetLastError())
                    except Exception:
                        err_code = 0
                err_detail = ""
                if err_code and hasattr(ctypes, "FormatError"):
                    try:
                        err_detail = f" ({ctypes.FormatError(err_code).strip()})"
                    except Exception:
                        err_detail = ""
                get_logger().warning(
                    "SetWindowDisplayAffinity(hwnd=0x%x, affinity=0x%x) returned 0; GetLastError=%d%s",
                    hwnd,
                    affinity,
                    err_code,
                    err_detail,
                )
        except Exception as exc:
            self._last_capture_exclude_ok = False
            get_logger().warning("SetWindowDisplayAffinity(%s) failed: %s", affinity, exc)

    def apply_window_theme_frame(self, widget: Any, palette: ThemePalette) -> None:
        if not self._api.available or widget is None or palette is None:
            return
        hwnd = _get_widget_hwnd(widget)
        if not hwnd:
            return
        try:
            dark_val = ctypes.c_int(1 if is_dark_hex_color(palette.bg_primary) else 0)
            hr = self._api.dwmapi.DwmSetWindowAttribute(
                hwnd,
                DWMWA_USE_IMMERSIVE_DARK_MODE,
                ctypes.byref(dark_val),
                ctypes.sizeof(dark_val),
            )
            if hr != 0:
                self._api.dwmapi.DwmSetWindowAttribute(
                    hwnd,
                    DWMWA_USE_IMMERSIVE_DARK_MODE_BEFORE_20H1,
                    ctypes.byref(dark_val),
                    ctypes.sizeof(dark_val),
                )

            caption_ref = hex_to_colorref(palette.bg_primary)
            if caption_ref is not None:
                c_val = ctypes.c_uint32(caption_ref)
                self._api.dwmapi.DwmSetWindowAttribute(
                    hwnd, DWMWA_CAPTION_COLOR, ctypes.byref(c_val), ctypes.sizeof(c_val)
                )

            border_ref = hex_to_colorref(palette.border) or hex_to_colorref(palette.accent)
            if border_ref is not None:
                b_val = ctypes.c_uint32(border_ref)
                self._api.dwmapi.DwmSetWindowAttribute(
                    hwnd, DWMWA_BORDER_COLOR, ctypes.byref(b_val), ctypes.sizeof(b_val)
                )

            text_ref = hex_to_colorref(palette.text_primary)
            if text_ref is not None:
                t_val = ctypes.c_uint32(text_ref)
                self._api.dwmapi.DwmSetWindowAttribute(
                    hwnd, DWMWA_TEXT_COLOR, ctypes.byref(t_val), ctypes.sizeof(t_val)
                )
        except Exception as exc:
            get_logger().warning("DwmSetWindowAttribute theme frame sync failed: %s", exc)

    def is_screenshot_tool_active(self) -> bool:
        if not self._api.available:
            return False
        now = time.monotonic()
        if now - self._ss_cache_ts < self._ss_cache_ttl:
            return self._ss_cache_val

        active = False
        try:
            from ctypes import wintypes

            hwnd = self._api.user32.GetForegroundWindow()
            if hwnd:
                pid = wintypes.DWORD(0)
                self._api.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value:
                    proc_name = ""
                    hproc = self._api.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
                    if hproc:
                        try:
                            buf_len = wintypes.DWORD(512)
                            buf = ctypes.create_unicode_buffer(512)
                            if self._api.kernel32.QueryFullProcessImageNameW(
                                hproc, 0, buf, ctypes.byref(buf_len)
                            ):
                                proc_name = buf.value
                        finally:
                            self._api.kernel32.CloseHandle(hproc)
                    if proc_name:
                        cls_buf = ctypes.create_unicode_buffer(128)
                        self._api.user32.GetClassNameW(hwnd, cls_buf, 128)
                        active = matches_windows_screenshot_foreground(proc_name, cls_buf.value)
        except Exception:
            active = False

        self._ss_cache_ts = now
        self._ss_cache_val = active
        return active


__all__ = [
    "DWMWA_BORDER_COLOR",
    "DWMWA_CAPTION_COLOR",
    "DWMWA_TEXT_COLOR",
    "DWMWA_USE_IMMERSIVE_DARK_MODE",
    "DWMWA_USE_IMMERSIVE_DARK_MODE_BEFORE_20H1",
    "WDA_EXCLUDEFROMCAPTURE",
    "WDA_NONE",
    "WINDOWS_SCREENSHOT_PROCESSES",
    "WS_EX_LAYERED",
    "WS_EX_NOACTIVATE",
    "WS_EX_TRANSPARENT",
    "WindowsOverlayHelper",
    "hex_to_colorref",
    "is_dark_hex_color",
    "matches_windows_screenshot_foreground",
]
