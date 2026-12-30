"""Linux X11 + Wayland (wlr-layer-shell & GNOME graceful fallback) overlay window helper."""

from __future__ import annotations

import ctypes
import ctypes.util
import dataclasses
import os
import sys
import threading
import time
from collections.abc import Callable, Mapping, MutableMapping
from pathlib import Path
from typing import Any

from ..logging_util import get_logger
from ..models import DesktopEnvironmentInfo, ThemePalette
from .base import OverlayWindowHelper

# LayerShellQt::Window::Layer values matching native/wayland_layershell/wuxian_layershell.cpp
LAYER_BACKGROUND = 0
LAYER_BOTTOM = 1
LAYER_TOP = 2
LAYER_OVERLAY = 3

# LayerShellQt::Window::Anchor bitmask matching wuxian_layershell.cpp
ANCHOR_NONE = 0
ANCHOR_TOP = 1
ANCHOR_BOTTOM = 2
ANCHOR_LEFT = 4
ANCHOR_RIGHT = 8
ANCHOR_ALL = ANCHOR_TOP | ANCHOR_BOTTOM | ANCHOR_LEFT | ANCHOR_RIGHT

LAYER_SHELL_COMPOSITORS = frozenset(
    {"KDE", "Hyprland", "Sway", "River", "Labwc", "Niri", "Wayfire"}
)

X11_TILING_WMS = frozenset(
    {"i3", "bspwm", "awesome", "dwm", "qtile", "xmonad", "herbstluftwm"}
)

X11_COMPOSITOR_PROCESSES = frozenset(
    {
        "picom",
        "compton",
        "xcompmgr",
        "kwin_x11",
        "xfwm4",
        "marco",
        "muffin",
        "compiz",
        "fastcompmgr",
    }
)

LINUX_SCREENSHOT_TOOLS = frozenset(
    {
        "flameshot",
        "spectacle",
        "ksnip",
        "gnome-screenshot",
        "grim",
        "slurp",
        "scrot",
        "maim",
        "xfce4-screenshooter",
    }
)

_CACHED_QPA_PLATFORM: str = ""
_LAST_LAYERSHELL_PROBE_ERROR = ""
_ENV_INFO_FIELDS = frozenset(f.name for f in dataclasses.fields(DesktopEnvironmentInfo))


def _build_env_info(**kwargs: Any) -> DesktopEnvironmentInfo:
    """Construct DesktopEnvironmentInfo safely across schema versions."""
    return DesktopEnvironmentInfo(**{k: v for k, v in kwargs.items() if k in _ENV_INFO_FIELDS})


def detect_qpa_platform(env: Mapping[str, str] | None = None) -> str:
    """Detect active Qt QPA platform (e.g. 'wayland', 'xcb', 'offscreen') safely without worker-thread Qt access."""
    global _CACHED_QPA_PLATFORM

    if env is not None:
        return (env.get("QT_QPA_PLATFORM") or "").strip().lower()

    if threading.current_thread() is threading.main_thread():
        try:
            from PySide6.QtGui import QGuiApplication

            app = QGuiApplication.instance()
            if app is not None:
                name = str(app.platformName() or "").strip().lower()
                if name:
                    _CACHED_QPA_PLATFORM = name
                    return name
        except Exception:
            pass

    if _CACHED_QPA_PLATFORM:
        return _CACHED_QPA_PLATFORM
    return (os.environ.get("QT_QPA_PLATFORM") or "").strip().lower()


def _detect_desktop_env(env: Mapping[str, str]) -> str:
    """Identify canonical Linux desktop environment / Wayland compositor / X11 tiling WM name."""
    if env.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return "Hyprland"
    if env.get("SWAYSOCK"):
        return "Sway"
    if env.get("NIRI_SOCKET"):
        return "Niri"
    if env.get("WAYFIRE_CONFIG_FILE"):
        return "Wayfire"
    if env.get("I3SOCK"):
        return "i3"
    if env.get("BSPWM_SOCKET"):
        return "bspwm"

    raw = " ".join(
        p.strip()
        for p in (
            env.get("XDG_CURRENT_DESKTOP", ""),
            env.get("XDG_SESSION_DESKTOP", ""),
            env.get("DESKTOP_SESSION", ""),
        )
        if p and p.strip()
    )
    low = raw.lower()
    if "hyprland" in low:
        return "Hyprland"
    if "sway" in low:
        return "Sway"
    if "kde" in low or "plasma" in low:
        return "KDE"
    if "gnome" in low:
        return "GNOME"
    if "river" in low:
        return "River"
    if "labwc" in low:
        return "Labwc"
    if "niri" in low:
        return "Niri"
    if "wayfire" in low:
        return "Wayfire"
    if "xfce" in low:
        return "XFCE"
    if "cinnamon" in low:
        return "Cinnamon"
    if "mate" in low:
        return "MATE"
    if "lxqt" in low:
        return "LXQt"
    if "budgie" in low:
        return "Budgie"
    if "deepin" in low or "dde" in low:
        return "Deepin"
    for tiling_wm in ("i3", "bspwm", "awesome", "dwm", "qtile", "xmonad", "herbstluftwm"):
        if tiling_wm in low:
            return tiling_wm
    first = (env.get("XDG_CURRENT_DESKTOP") or "").split(":")[0].strip()
    return first or "Linux"


def matches_x11_compositor_process(comm: str, cmdline: str = "") -> bool:
    """Pure matcher checking if a Linux process comm/cmdline belongs to a known X11 compositor."""
    comm_name = os.path.basename((comm or "").strip()).lower()
    if comm_name in X11_COMPOSITOR_PROCESSES:
        return True
    tokens = [t.strip() for t in (cmdline or "").replace("\x00", " ").split() if t.strip()]
    exe_name = os.path.basename(tokens[0]).lower() if tokens else ""
    return exe_name in X11_COMPOSITOR_PROCESSES


def _probe_x11_compositor_via_xlib(display_name: str | None = None) -> bool | None:
    """Query `_NET_WM_CM_S<screen>` selection owner via libX11.so.6; return None if Xlib unavailable."""
    lib_name = "libX11.so.6"
    lib: ctypes.CDLL | None = None
    try:
        lib = ctypes.CDLL(lib_name)
    except OSError:
        found = ctypes.util.find_library("X11")
        if found:
            try:
                lib = ctypes.CDLL(found)
            except OSError:
                lib = None
    if lib is None:
        return None

    try:
        lib.XOpenDisplay.argtypes = [ctypes.c_char_p]
        lib.XOpenDisplay.restype = ctypes.c_void_p

        lib.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        lib.XInternAtom.restype = ctypes.c_ulong

        lib.XGetSelectionOwner.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        lib.XGetSelectionOwner.restype = ctypes.c_ulong

        lib.XCloseDisplay.argtypes = [ctypes.c_void_p]
        lib.XCloseDisplay.restype = ctypes.c_int

        has_default_screen = hasattr(lib, "XDefaultScreen")
        if has_default_screen:
            lib.XDefaultScreen.argtypes = [ctypes.c_void_p]
            lib.XDefaultScreen.restype = ctypes.c_int
    except Exception:
        return None

    disp_arg = display_name.encode("utf-8") if display_name else None
    dpy = lib.XOpenDisplay(disp_arg)
    if not dpy:
        return None

    try:
        screen_num = 0
        if has_default_screen:
            try:
                screen_num = max(0, int(lib.XDefaultScreen(dpy)))
            except Exception:
                screen_num = 0
        atom_name = f"_NET_WM_CM_S{screen_num}".encode("ascii")
        atom = lib.XInternAtom(dpy, atom_name, 0)
        if not atom:
            return False
        owner = lib.XGetSelectionOwner(dpy, atom)
        return bool(owner)
    except Exception:
        return None
    finally:
        try:
            lib.XCloseDisplay(dpy)
        except Exception:
            pass


def find_layer_shell_qt_plugin_root(
    env: Mapping[str, str] | None = None,
    *,
    executable: str | None = None,
) -> Path | None:
    """Locate a Qt6 plugin root containing `wayland-shell-integration/liblayer-shell.so`."""
    cur_env = os.environ if env is None else env
    candidates: list[Path] = []

    appdir = (cur_env.get("APPDIR") or "").strip()
    if appdir:
        base = Path(appdir)
        candidates.extend(
            [
                base / "usr" / "lib" / "qt6" / "plugins",
                base / "usr" / "lib" / "wuxian-lyric" / "_internal" / "PySide6" / "Qt" / "plugins",
            ]
        )

    try:
        exe_parent = Path(executable or sys.executable).resolve().parent
        candidates.append(exe_parent / "qt6" / "plugins")
        candidates.append(exe_parent / "_internal" / "PySide6" / "Qt" / "plugins")
    except OSError:
        pass

    candidates.extend(
        [
            Path("/usr/lib64/qt6/plugins"),
            Path("/usr/lib/x86_64-linux-gnu/qt6/plugins"),
            Path("/usr/lib/qt6/plugins"),
        ]
    )

    for root in candidates:
        try:
            if (root / "wayland-shell-integration" / "liblayer-shell.so").is_file():
                return root
        except OSError:
            continue
    return None


def configure_preferred_linux_qpa(
    env: MutableMapping[str, str] | None = None,
    *,
    platform: str | None = None,
    layer_shell_lib_finder: Callable[[], Path | None] | None = None,
    layer_shell_probe: Callable[[Path], tuple[bool, str]] | None = None,
    qt_plugin_root_finder: Callable[[Mapping[str, str]], Path | None] | None = None,
) -> str | None:
    """Select XWayland (`xcb`) before QApplication init when Wayland lacks native layer-shell,
    or wire `QT_PLUGIN_PATH` for Qt6's `wayland-shell-integration/liblayer-shell.so` when native
    Wayland layer-shell is available.

    Returns ``"xcb"`` if ``QT_QPA_PLATFORM`` was set, or ``None`` when left untouched.
    """
    target_platform = (sys.platform if platform is None else platform).lower()
    if not target_platform.startswith("linux"):
        return None

    target_env: MutableMapping[str, str] = os.environ if env is None else env
    if (target_env.get("QT_QPA_PLATFORM") or "").strip():
        return None
    if (target_env.get("WUXIAN_FORCE_WAYLAND") or "").strip().lower() in ("1", "true", "yes", "on"):
        return None

    raw_session = (target_env.get("XDG_SESSION_TYPE") or "").strip().lower()
    is_wayland = raw_session == "wayland" or bool((target_env.get("WAYLAND_DISPLAY") or "").strip())
    if not is_wayland:
        return None

    global _LAST_LAYERSHELL_PROBE_ERROR
    _LAST_LAYERSHELL_PROBE_ERROR = ""
    has_lib = False
    if _detect_desktop_env(target_env) in LAYER_SHELL_COMPOSITORS:
        try:
            if layer_shell_lib_finder is None:
                paths = iter_layer_shell_library_candidates()
                probe = layer_shell_probe or probe_layer_shell_library
            else:
                path = layer_shell_lib_finder()
                paths = [path] if path is not None else []
                probe = layer_shell_probe  # Legacy injected finders already decide availability.
            for path in paths:
                try:
                    has_lib, error = probe(path) if probe else (True, "")
                except Exception as exc:
                    error = str(exc)
                if has_lib:
                    _LAST_LAYERSHELL_PROBE_ERROR = ""
                    break
                _LAST_LAYERSHELL_PROBE_ERROR = _prefer_load_error(
                    _LAST_LAYERSHELL_PROBE_ERROR, f"{path}: {error}"
                )
        except Exception as exc:
            _LAST_LAYERSHELL_PROBE_ERROR = str(exc)
        if not has_lib:
            _LAST_LAYERSHELL_PROBE_ERROR = _LAST_LAYERSHELL_PROBE_ERROR or "libwuxian_layershell.so not found"
            get_logger().warning(
                "Wayland layer-shell unavailable: %s (%s)", _LAST_LAYERSHELL_PROBE_ERROR,
                "falling back to XWayland/xcb" if target_env.get("DISPLAY") else "no XWayland DISPLAY",
            )

    if has_lib:
        plugin_finder = (
            qt_plugin_root_finder if qt_plugin_root_finder is not None else find_layer_shell_qt_plugin_root
        )
        try:
            plugin_root = plugin_finder(target_env)
        except Exception:
            plugin_root = None
        if plugin_root is not None:
            root_str = str(plugin_root)
            sep = os.pathsep if (os.name == "nt" and len(root_str) >= 2 and root_str[1] == ":") else ":"
            existing = (target_env.get("QT_PLUGIN_PATH") or "").strip()
            parts = [p for p in existing.split(sep) if p] if existing else []
            if root_str not in parts:
                target_env["QT_PLUGIN_PATH"] = f"{existing}{sep}{root_str}" if existing else root_str
        return None

    has_xwayland = bool((target_env.get("DISPLAY") or "").strip())
    if has_xwayland:
        target_env["QT_QPA_PLATFORM"] = "xcb"
        return "xcb"
    return None


def _normalize_x11_display(display_name: str) -> str:
    raw = str(display_name or "").strip()
    if raw.startswith(":") and "." in raw:
        return raw.split(".", 1)[0]
    return raw


def _proc_environ_matches_display(proc_path: str, expected_display: str) -> bool:
    """Return False only if `/proc/<pid>/environ` is readable, defines `DISPLAY=`, and mismatches."""
    if not expected_display:
        return True
    try:
        raw = Path(proc_path, "environ").read_bytes()
    except OSError:
        return True
    want = _normalize_x11_display(expected_display)
    for item in raw.split(b"\x00"):
        if item.startswith(b"DISPLAY="):
            proc_disp = item[8:].decode("utf-8", errors="ignore").strip()
            if proc_disp:
                return _normalize_x11_display(proc_disp) == want
    return True


def _probe_x11_compositor_via_proc(display_name: str | None = None) -> bool | None:
    """Fallback `/proc` scan for current user's X11 compositors matching the active DISPLAY."""
    proc_dir = Path("/proc")
    if not proc_dir.is_dir():
        return None
    my_uid: int | None = None
    if hasattr(os, "getuid"):
        try:
            my_uid = int(os.getuid())
        except OSError:
            my_uid = None
    want_display = str(display_name or "").strip()
    try:
        for entry in os.scandir(proc_dir):
            if not entry.name.isdigit():
                continue
            if my_uid is not None:
                try:
                    if entry.stat().st_uid != my_uid:
                        continue
                except OSError:
                    continue
            try:
                comm = Path(entry.path, "comm").read_text(encoding="utf-8", errors="ignore").strip()
            except OSError:
                continue
            if not comm:
                continue
            comm_low = comm.lower()
            matched = False
            if comm_low in X11_COMPOSITOR_PROCESSES:
                matched = True
            elif any(proc.startswith(comm_low) for proc in X11_COMPOSITOR_PROCESSES if len(comm_low) >= 6):
                try:
                    cmdline = Path(entry.path, "cmdline").read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    cmdline = ""
                matched = matches_x11_compositor_process(comm, cmdline)
            if matched and _proc_environ_matches_display(entry.path, want_display):
                return True
        return False
    except OSError:
        return None


def detect_x11_compositor(env: Mapping[str, str] | None = None) -> bool | None:
    """Detect whether an X11 compositor (e.g. picom) is running on the active X11 display.

    Returns ``None`` when not running on Linux X11 (or when ``env`` specifies Wayland/offscreen),
    ``True`` when an active compositor selection owner / process is found, and ``False`` otherwise.
    """
    cur_env = os.environ if env is None else env
    if env is not None:
        qpa = (cur_env.get("QT_QPA_PLATFORM") or "").strip().lower()
    else:
        qpa = detect_qpa_platform(None)

    if qpa and qpa not in ("xcb", "x11"):
        return None

    raw_session = (cur_env.get("XDG_SESSION_TYPE") or "").strip().lower()
    display = (cur_env.get("DISPLAY") or "").strip()
    if raw_session == "wayland" and qpa != "xcb":
        return None
    is_x11 = raw_session == "x11" or qpa == "xcb" or (not raw_session and bool(display) and not cur_env.get("WAYLAND_DISPLAY"))
    if not is_x11 or not display:
        return None
    if not sys.platform.startswith("linux"):
        return None

    xlib_res = _probe_x11_compositor_via_xlib(display if env is not None else None)
    if xlib_res is not None:
        return xlib_res
    return _probe_x11_compositor_via_proc(display)


def detect_linux_session(
    env: Mapping[str, str] | None = None,
    *,
    distro_name: str = "",
    layer_shell_loaded: bool = False,
    layer_shell_lib_loaded: bool | None = None,
    layer_shell_protocol_active: bool | None = None,
    layer_shell_load_error: str | None = None,
    qpa_platform: str | None = None,
    x11_compositor_active: bool | None = None,
) -> DesktopEnvironmentInfo:
    """Detect Linux display server (Wayland/X11), QPA platform, DE, and truthful layer-shell state.

    Separates:
      - ``qpa_platform``: actual Qt platform plugin (e.g. ``wayland``, ``xcb``, ``offscreen``)
      - ``layer_shell_lib_loaded``: whether ``libwuxian_layershell.so`` was loaded
      - ``layer_shell_protocol_active``: whether ``zwlr_layer_shell_v1`` is truly active on Wayland QPA
    """
    cur_env = os.environ if env is None else env
    raw_session = (cur_env.get("XDG_SESSION_TYPE") or "").strip().lower()
    if raw_session in ("wayland", "x11"):
        session_type = raw_session
    elif cur_env.get("WAYLAND_DISPLAY"):
        session_type = "wayland"
    elif cur_env.get("DISPLAY"):
        session_type = "x11"
    else:
        session_type = "unknown"

    if qpa_platform is not None:
        resolved_qpa = str(qpa_platform).strip().lower()
    elif env is not None:
        resolved_qpa = (cur_env.get("QT_QPA_PLATFORM") or "").strip().lower()
    else:
        resolved_qpa = detect_qpa_platform(None)

    desktop_env = _detect_desktop_env(cur_env)
    is_wayland = session_type == "wayland"
    is_tiling_x11 = (session_type == "x11" or resolved_qpa == "xcb") and desktop_env in X11_TILING_WMS
    qpa_is_non_wayland = bool(resolved_qpa) and not resolved_qpa.startswith("wayland")
    layer_shell_capable = is_wayland and desktop_env in LAYER_SHELL_COMPOSITORS
    gnome_wayland_limited = is_wayland and desktop_env == "GNOME"

    lib_loaded = bool(layer_shell_loaded if layer_shell_lib_loaded is None else layer_shell_lib_loaded)

    # Never claim native layer-shell protocol is active on GNOME, X11, offscreen/xcb, or when lib isn't loaded.
    if gnome_wayland_limited or not is_wayland or not layer_shell_capable or qpa_is_non_wayland or not lib_loaded:
        protocol_active = False
    elif layer_shell_protocol_active is not None:
        protocol_active = bool(layer_shell_protocol_active)
    else:
        protocol_active = bool(layer_shell_loaded)

    notes = ""
    if is_wayland and resolved_qpa == "xcb":
        if gnome_wayland_limited:
            notes = (
                "检测到 GNOME Wayland，已自动启用 XWayland (XCB) 兼容置顶模式："
                "顶部灵动岛精确定位、桌面歌词自由拖拽与鼠标穿透已就绪。"
            )
        else:
            notes = (
                "已自动启用 XWayland (XCB) 兼容置顶模式："
                "顶部灵动岛精确定位、桌面歌词自由拖拽与鼠标穿透已就绪。"
            )
    elif gnome_wayland_limited:
        notes = (
            "检测到 GNOME Wayland（Mutter 暂不支持 wlr-layer-shell 协议），"
            "已自动切换为标准透明无边框悬浮模式；如需全局置顶与鼠标穿透，建议使用 X11 会话或 KDE / Hyprland。"
        )
    elif protocol_active:
        qpa_tag = resolved_qpa or "wayland"
        notes = f"已启用原生 Wayland wlr-layer-shell 透明穿透桥接（{desktop_env} · QPA={qpa_tag}）。"
    elif layer_shell_capable and lib_loaded and qpa_is_non_wayland:
        notes = (
            f"{desktop_env} 支持 wlr-layer-shell，已加载桥接库，但当前 Qt 后端为 {resolved_qpa}（非 Wayland QPA），"
            "已自动使用兼容回退模式。"
        )
    elif layer_shell_capable and lib_loaded and not protocol_active:
        notes = (
            f"已加载 libwuxian_layershell.so，但当前会话未激活 zwlr_layer_shell_v1 协议（{desktop_env}），"
            "已自动回退为标准透明窗口。"
        )
    elif layer_shell_capable and not lib_loaded:
        notes = (
            f"{desktop_env} Wayland 支持原生 wlr-layer-shell，当前未检测到 libwuxian_layershell.so"
            "（已自动回退为标准透明窗口）；如需原生 Wayland 穿透，建议使用原生 Wayland 版 AppImage"
            "（WuxianLyric-*-wayland-x86_64.AppImage）或运行 install_lazy.sh 自动匹配安装。"
        )
    elif is_tiling_x11:
        if x11_compositor_active is True:
            notes = (
                f"检测到 {desktop_env}（X11 平铺窗口管理器）且合成器已就绪："
                "已自动启用防平铺覆盖（override_redirect）、跨工作区悬浮、透明渲染与鼠标穿透。"
            )
        elif x11_compositor_active is False:
            notes = (
                f"检测到 {desktop_env}（X11 平铺窗口管理器），但未检测到 X11 合成器（如 picom）："
                "已启用防平铺覆盖，但在运行 `picom -b` 前半透明歌词窗口可能出现纯黑背景。"
            )
        else:
            notes = (
                f"检测到 {desktop_env}（X11 平铺窗口管理器）："
                "已自动启用防平铺覆盖（override_redirect）、跨工作区悬浮与鼠标穿透（请确保已启动 picom 等合成器以启用透明）。"
            )
    elif session_type == "x11" or resolved_qpa == "xcb":
        notes = "X11 会话：支持原生置顶与鼠标点击穿透。"

    if layer_shell_load_error is None:
        layer_shell_load_error = get_last_layer_shell_probe_error() if layer_shell_capable and not lib_loaded else ""
    if layer_shell_load_error and layer_shell_capable:
        if not lib_loaded and resolved_qpa != "xcb":
            notes = "已回退为标准透明窗口。"
        notes += f" Layer-Shell 加载失败（{layer_shell_load_error}）。"
        if "ABI" in layer_shell_load_error or "PRIVATE_API" in layer_shell_load_error:
            notes += "Qt 私有 ABI 不兼容。Arch/CachyOS 可使用 PKGBUILD.source 原生构建，或使用 XWayland (xcb)。"


    return _build_env_info(
        os_name="linux",
        distro_name=distro_name,
        session_type=session_type,
        desktop_env=desktop_env,
        qpa_platform=resolved_qpa,
        layer_shell_capable=layer_shell_capable,
        layer_shell_loaded=protocol_active,
        layer_shell_lib_loaded=lib_loaded,
        layer_shell_protocol_active=protocol_active,
        layer_shell_load_error=layer_shell_load_error,
        gnome_wayland_limited=gnome_wayland_limited,
        notes=notes,
    )


def iter_layer_shell_library_candidates() -> list[Path]:
    """Existing bridges in override, local, packaged and system search order."""
    if not sys.platform.startswith("linux"):
        return []

    candidates: list[Path] = []
    # Check WUXIAN_LAYERSHELL_LIB first (takes precedence over WUXIAN_LAYERSHELL_SO if both are set).
    for env_key in ("WUXIAN_LAYERSHELL_LIB", "WUXIAN_LAYERSHELL_SO"):
        env_override = (os.environ.get(env_key) or "").strip()
        if env_override:
            candidates.append(Path(env_override))

    filename = "libwuxian_layershell.so"
    data_home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    candidates.extend([
        Path.home() / ".local" / "lib" / "wuxian-lyric" / filename,
        data_home / "wuxian-lyric" / "lib" / filename,
    ])

    pkg_root = Path(__file__).resolve().parent.parent
    desktop_root = pkg_root.parent
    exe_dir = Path(sys.executable).resolve().parent
    candidates.extend(
        [
            pkg_root / "platform" / "libwuxian_layershell.so",
            pkg_root / "libwuxian_layershell.so",
            desktop_root / "native" / "wayland_layershell" / "build" / "libwuxian_layershell.so",
            desktop_root / "lib" / "libwuxian_layershell.so",
            exe_dir / "libwuxian_layershell.so",
            exe_dir / "lib" / filename,
            exe_dir / "_internal" / "wuxian_lyric" / "platform" / "libwuxian_layershell.so",
            exe_dir / "_internal" / "libwuxian_layershell.so",
        ]
    )

    appdir = (os.environ.get("APPDIR") or "").strip()
    if appdir:
        base = Path(appdir)
        candidates.extend(
            [
                base / "usr" / "lib" / "libwuxian_layershell.so",
                base / "usr" / "lib64" / "libwuxian_layershell.so",
                base / "usr" / "lib" / "x86_64-linux-gnu" / "libwuxian_layershell.so",
                base / "usr" / "lib" / "wuxian-lyric" / "_internal" / "wuxian_lyric" / "platform" / "libwuxian_layershell.so",
                base / "usr" / "lib" / "wuxian-lyric" / "_internal" / "libwuxian_layershell.so",
            ]
        )

    candidates.extend([Path("/usr/lib") / filename, Path("/usr/lib64") / filename])
    try:
        found = ctypes.util.find_library("wuxian_layershell")
    except (OSError, ValueError):
        found = None
    if found:
        candidates.append(Path(found))

    unique: dict[Path, Path] = {}
    for candidate in candidates:
        try:
            if candidate.is_file():
                unique.setdefault(candidate.resolve(), candidate)
            elif found and str(candidate) == found and candidate.name == found:
                unique.setdefault(candidate, candidate)  # ldconfig may only return a SONAME.
        except (OSError, RuntimeError):
            continue
    return list(unique.values())


def find_layer_shell_library() -> Path | None:
    return next(iter(iter_layer_shell_library_candidates()), None)


def get_last_layer_shell_probe_error() -> str:
    return _LAST_LAYERSHELL_PROBE_ERROR


def _prefer_load_error(previous: str, error: str) -> str:
    def priority(message: str) -> int:
        return 3 if "PRIVATE_API" in message else 2 if "ABI" in message else int(bool(message))

    return error if priority(error) > priority(previous) else previous


def _parse_qt_major_minor(version_str: str) -> tuple[int, int] | None:
    parts = version_str.split(".")
    if len(parts) < 2 or not all(p.isdigit() for p in parts[:2]):
        return None
    return int(parts[0]), int(parts[1])


def _open_layer_shell(path: Path) -> tuple[ctypes.CDLL, str]:
    # Load the actual PySide Qt first. RTLD_NOW also checks private symbols before QApplication.
    from PySide6 import QtCore, QtGui  # noqa: F401

    lib = ctypes.CDLL(str(path), mode=getattr(os, "RTLD_NOW", 2))
    lib.wuxian_ls_is_supported.argtypes = []
    lib.wuxian_ls_is_supported.restype = ctypes.c_int
    lib.wuxian_ls_configure_window.argtypes = [ctypes.c_void_p, *([ctypes.c_int] * 4), ctypes.c_char_p]
    lib.wuxian_ls_configure_window.restype = ctypes.c_int
    version = ""
    if hasattr(lib, "wuxian_ls_qt_version"):
        lib.wuxian_ls_qt_version.argtypes = []
        lib.wuxian_ls_qt_version.restype = ctypes.c_char_p
        version = (lib.wuxian_ls_qt_version() or b"").decode("ascii", "replace").strip()
        if not _parse_qt_major_minor(version):
            raise ValueError(f"Invalid Qt ABI version: {version!r}")
    return lib, version


def _qt_abi_error(built: str, runtime: str) -> str:
    if built and _parse_qt_major_minor(built) != _parse_qt_major_minor(runtime):
        return f"Qt ABI mismatch: built={built}, PySide6 runtime={runtime}"
    return ""


def probe_layer_shell_library(path: Path) -> tuple[bool, str]:
    try:
        from PySide6.QtCore import qVersion

        _, version = _open_layer_shell(path)
        error = _qt_abi_error(version, qVersion())
        return not error, error
    except Exception as exc:
        return False, str(exc)


class LayerShellBridge:
    """Safe ctypes wrapper around optional `libwuxian_layershell.so` C ABI."""

    def __init__(self, library_path: Path | None = None) -> None:
        self._lib: ctypes.CDLL | None = None
        self.library_path: Path | None = library_path
        self._loaded: bool = False
        self._has_set_margins: bool = False
        self._has_protocol_active: bool = False
        self.compiled_qt_version: str = ""
        self.runtime_qt_version: str = ""
        self.qt_abi_mismatch: bool = False
        self._abi_incompatible: bool = False
        self._last_protocol_active: bool = False
        self.load_error = ""
        self.attempted_paths: list[Path] = []
        self._try_load()

    def _check_qt_abi(self) -> None:
        from PySide6.QtCore import qVersion

        self.runtime_qt_version = qVersion()
        self.load_error = _qt_abi_error(self.compiled_qt_version, self.runtime_qt_version)
        self.qt_abi_mismatch = self._abi_incompatible = bool(self.load_error)

    def _try_load(self) -> None:
        if not sys.platform.startswith("linux"):
            return
        candidates = iter_layer_shell_library_candidates()
        if self.library_path is not None:
            candidates = [self.library_path, *candidates]
        best_error = ""
        for path in dict.fromkeys(candidates):
            self.attempted_paths.append(path)
            try:
                lib, self.compiled_qt_version = _open_layer_shell(path)
                self._check_qt_abi()
                if self._abi_incompatible:
                    raise ValueError(self.load_error)
                if hasattr(lib, "wuxian_ls_set_click_through"):
                    lib.wuxian_ls_set_click_through.argtypes = [ctypes.c_void_p, ctypes.c_int]
                    lib.wuxian_ls_set_click_through.restype = ctypes.c_int
                self._has_protocol_active = hasattr(lib, "wuxian_ls_protocol_active")
                if self._has_protocol_active:
                    lib.wuxian_ls_protocol_active.argtypes = []
                    lib.wuxian_ls_protocol_active.restype = ctypes.c_int
                self._has_set_margins = hasattr(lib, "wuxian_ls_set_margins")
                if self._has_set_margins:
                    lib.wuxian_ls_set_margins.argtypes = [ctypes.c_void_p, *([ctypes.c_int] * 4)]
                    lib.wuxian_ls_set_margins.restype = ctypes.c_int
            except Exception as exc:
                best_error = _prefer_load_error(best_error, f"{path}: {exc}")
                continue
            self._lib = lib
            self.library_path = path
            self._loaded = True
            if best_error:
                get_logger().info("Using fallback layer-shell bridge %s after %s", path, best_error)
            return
        self.load_error = best_error
        if "PRIVATE_API" in best_error:
            self.qt_abi_mismatch = self._abi_incompatible = True
        if best_error:
            get_logger().warning("Unable to load Wayland layer-shell bridge: %s", best_error)

    @property
    def loaded(self) -> bool:
        return self._loaded and self._lib is not None

    def protocol_active(self) -> bool:
        if not self.loaded or self._lib is None or self._abi_incompatible:
            return False
        if threading.current_thread() is not threading.main_thread():
            return self._last_protocol_active
        try:
            if self._has_protocol_active:
                active = bool(self._lib.wuxian_ls_protocol_active())
            else:
                active = bool(self._lib.wuxian_ls_is_supported())
            self._last_protocol_active = active
            return active
        except Exception:
            self._last_protocol_active = False
            return False

    def is_supported(self) -> bool:
        return self.protocol_active()

    def set_margins(
        self,
        qwindow_ptr: int,
        top: int,
        right: int,
        bottom: int,
        left: int,
    ) -> bool:
        if (
            not self.loaded
            or self._lib is None
            or self._abi_incompatible
            or not self._has_set_margins
            or not qwindow_ptr
        ):
            return False
        try:
            rc = self._lib.wuxian_ls_set_margins(
                ctypes.c_void_p(int(qwindow_ptr)),
                int(top),
                int(right),
                int(bottom),
                int(left),
            )
            return bool(rc)
        except Exception as exc:
            get_logger().warning("wuxian_ls_set_margins failed: %s", exc)
            return False

    def configure_window(
        self,
        qwindow_ptr: int,
        *,
        layer: int,
        anchors: int,
        click_through: bool,
        exclusive_zone: int,
        namespace: str,
    ) -> bool:
        if not self.loaded or self._lib is None or self._abi_incompatible or not qwindow_ptr:
            return False
        try:
            ns_bytes = (namespace or "wuxian-lyric").encode("utf-8", errors="ignore")
            rc = self._lib.wuxian_ls_configure_window(
                ctypes.c_void_p(int(qwindow_ptr)),
                int(layer),
                int(anchors),
                1 if click_through else 0,
                int(exclusive_zone),
                ns_bytes,
            )
            return bool(rc)
        except Exception as exc:
            get_logger().warning("wuxian_ls_configure_window failed: %s", exc)
            return False

    def set_click_through(self, qwindow_ptr: int, enabled: bool) -> bool:
        if not self.loaded or self._lib is None or self._abi_incompatible or not qwindow_ptr:
            return False
        try:
            rc = self._lib.wuxian_ls_set_click_through(
                ctypes.c_void_p(int(qwindow_ptr)),
                1 if enabled else 0,
            )
            return bool(rc)
        except Exception as exc:
            get_logger().warning("wuxian_ls_set_click_through failed: %s", exc)
            return False


def _get_qwindow_cpp_pointer(widget: Any, *, create_if_missing: bool = True) -> int:
    """Extract raw `QWindow*` C++ pointer via `shiboken6.Shiboken.getCppPointer` before initial map."""
    try:
        import shiboken6  # type: ignore[import-not-found]
    except Exception:
        return 0
    handle = None
    try:
        handle = widget.windowHandle()
        if handle is None and create_if_missing:
            # Prefer createWinId() so the native QWindow exists BEFORE show() maps the surface.
            if hasattr(widget, "createWinId"):
                widget.createWinId()
                handle = widget.windowHandle()
            if handle is None and hasattr(widget, "winId"):
                widget.winId()
                handle = widget.windowHandle()
    except Exception:
        return 0
    if handle is None:
        return 0
    try:
        ptrs = shiboken6.Shiboken.getCppPointer(handle)
        if ptrs:
            return int(ptrs[0])
    except Exception:
        return 0
    return 0


def _compute_widget_screen_margins(widget: Any) -> tuple[int, int, int, int]:
    """Compute `(top, right, bottom, left)` offsets relative to the widget's target screen."""
    try:
        screen = widget.screen() if hasattr(widget, "screen") else None
        if screen is None:
            from PySide6.QtGui import QGuiApplication

            app = QGuiApplication.instance()
            screen = app.primaryScreen() if app is not None else None
        geom = screen.geometry() if screen is not None else None
        sx = int(geom.x()) if geom is not None else 0
        sy = int(geom.y()) if geom is not None else 0
        desired = getattr(widget, "_desired_screen_pos", None)
        if desired is not None and hasattr(desired, "x") and hasattr(desired, "y"):
            wx = int(desired.x())
            wy = int(desired.y())
        else:
            wx = int(widget.x())
            wy = int(widget.y())
        top = max(0, wy - sy)
        left = max(0, wx - sx)
        return top, 0, 0, left
    except Exception:
        return 0, 0, 0, 0


def _install_wayland_move_margin_filter(widget: Any, helper: LinuxOverlayHelper) -> None:
    """Install a lightweight Qt Move event filter once per widget so QWidget.move() syncs Wayland margins."""
    if getattr(widget, "_wuxian_wl_move_filter", None) is not None:
        return
    try:
        from PySide6.QtCore import QEvent, QObject
    except Exception:
        return

    class _WaylandMoveMarginFilter(QObject):
        def __init__(self, target_widget: Any, owner_helper: LinuxOverlayHelper) -> None:
            super().__init__(target_widget)
            self._widget = target_widget
            self._helper = owner_helper
            self._last_top_left: tuple[int, int] | None = None

        def eventFilter(self, watched: Any, event: Any) -> bool:  # noqa: N802
            if watched is self._widget and event.type() == QEvent.Type.Move:
                if self._helper.layer_shell_protocol_active:
                    top, right, bottom, left = _compute_widget_screen_margins(self._widget)
                    key = (top, left)
                    if key != self._last_top_left:
                        self._last_top_left = key
                        self._helper.apply_wayland_margins(self._widget, top, right, bottom, left)
            return False

    try:
        flt = _WaylandMoveMarginFilter(widget, helper)
        widget.installEventFilter(flt)
        widget._wuxian_wl_move_filter = flt
    except Exception:
        pass


def matches_screenshot_process(comm: str, cmdline: str = "") -> bool:
    """Pure matcher checking if a Linux process comm/cmdline belongs to an active screenshot capture tool."""
    comm_name = os.path.basename((comm or "").strip()).lower()
    tokens = [t.strip() for t in (cmdline or "").replace("\x00", " ").split() if t.strip()]
    exe_name = os.path.basename(tokens[0]).lower() if tokens else ""

    matched = ""
    if comm_name in LINUX_SCREENSHOT_TOOLS:
        matched = comm_name
    elif exe_name in LINUX_SCREENSHOT_TOOLS:
        matched = exe_name
    else:
        return False

    # Ignore idle background daemons (e.g., KDE Plasma `spectacle --dbus` / `--background`).
    lower_args = {t.lower() for t in tokens[1:]}
    if lower_args & {"--dbus", "--background", "--daemon", "-d"}:
        return False
    return bool(matched)


def _reset_x11_input_shape(widget: Any) -> bool:
    """Restore the server's resize-aware default instead of Qt's fixed input rectangle."""
    if not sys.platform.startswith("linux") or threading.current_thread() is not threading.main_thread():
        return False
    try:
        if detect_qpa_platform() not in ("xcb", "x11") or not widget or not widget.winId():
            return False
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QGuiApplication

        # Qt and Xlib use separate connections. Finish pending XCB flag/mask changes first.
        QGuiApplication.sync()
        if widget.windowFlags() & Qt.WindowType.WindowTransparentForInput:
            return False
        wid = int(widget.winId())
        if not wid:
            return False
        x11 = ctypes.CDLL("libX11.so.6")
        ext = ctypes.CDLL("libXext.so.6")
        display, xid, integer = ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int
        x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x11.XOpenDisplay.restype = display
        for fn in (x11.XFlush, x11.XCloseDisplay):
            fn.argtypes = [display]
            fn.restype = integer
        ext.XShapeQueryVersion.argtypes = [display, ctypes.POINTER(integer), ctypes.POINTER(integer)]
        ext.XShapeQueryVersion.restype = integer
        ext.XShapeCombineMask.argtypes = [display, xid, integer, integer, integer, xid, integer]
        ext.XShapeCombineMask.restype = None
        dpy = x11.XOpenDisplay(None)
        if not dpy:
            return False
        try:
            major, minor = integer(), integer()
            if not ext.XShapeQueryVersion(dpy, ctypes.byref(major), ctypes.byref(minor)):
                return False
            if (major.value, minor.value) < (1, 1):
                return False
            ext.XShapeCombineMask(dpy, wid, 2, 0, 0, 0, 0)  # ShapeInput, None, ShapeSet
            x11.XFlush(dpy)
            return True
        finally:
            x11.XCloseDisplay(dpy)
    except Exception:
        return False


class LinuxOverlayHelper(OverlayWindowHelper):
    """Cross-compositor Linux overlay helper supporting X11, Wayland layer-shell, and GNOME fallback."""

    def __init__(self, *, bridge: LayerShellBridge | None = None) -> None:
        self._bridge = bridge if bridge is not None else LayerShellBridge()
        self._cached_qpa: str = detect_qpa_platform(None)
        self._cached_protocol_active: bool = False
        self._x11_comp_cache_ts: float = 0.0
        self._x11_comp_cache_val: bool | None = None
        self._x11_comp_cache_ttl: float = 1.0
        self._refresh_runtime_state()
        self._proc_cache_ts: float = 0.0
        self._proc_cache_val: bool = False
        self._proc_cache_ttl: float = 0.35

    def _refresh_runtime_state(self) -> DesktopEnvironmentInfo:
        if threading.current_thread() is threading.main_thread():
            qpa = detect_qpa_platform(None)
            if qpa:
                self._cached_qpa = qpa
            base = detect_linux_session(
                os.environ,
                layer_shell_lib_loaded=self._bridge.loaded,
                layer_shell_protocol_active=False,
                layer_shell_load_error=self.layer_shell_load_error,
                qpa_platform=self._cached_qpa,
            )
            qpa_ok = not self._cached_qpa or self._cached_qpa.startswith("wayland")
            if base.layer_shell_capable and self._bridge.loaded and qpa_ok and not base.gnome_wayland_limited:
                self._cached_protocol_active = bool(self._bridge.protocol_active())
            else:
                self._cached_protocol_active = False

        x11_comp = self.is_x11_compositor_active()
        self._session_info = detect_linux_session(
            os.environ,
            layer_shell_loaded=self._cached_protocol_active,
            layer_shell_lib_loaded=self._bridge.loaded,
            layer_shell_protocol_active=self._cached_protocol_active,
            layer_shell_load_error=self.layer_shell_load_error,
            qpa_platform=self._cached_qpa,
            x11_compositor_active=x11_comp,
        )
        return self._session_info

    def is_tiling_wm(self) -> bool:
        """Return True when the active Linux desktop is an X11 tiling window manager (e.g., i3)."""
        return _detect_desktop_env(os.environ) in X11_TILING_WMS

    def is_x11_compositor_active(self, *, refresh: bool = False) -> bool | None:
        """Return True/False for live X11 compositor presence (picom, etc.), or None outside X11."""
        now = time.monotonic()
        if not refresh and self._x11_comp_cache_ts > 0.0 and (now - self._x11_comp_cache_ts) < self._x11_comp_cache_ttl:
            return self._x11_comp_cache_val
        val = detect_x11_compositor(None)
        self._x11_comp_cache_ts = now
        self._x11_comp_cache_val = val
        return val

    @property
    def qpa_platform(self) -> str:
        if threading.current_thread() is threading.main_thread():
            qpa = detect_qpa_platform(None)
            if qpa:
                self._cached_qpa = qpa
        return self._cached_qpa

    @property
    def layer_shell_load_error(self) -> str:
        if self._bridge.loaded:
            return ""
        return _prefer_load_error(get_last_layer_shell_probe_error(), getattr(self._bridge, "load_error", ""))


    @property
    def layer_shell_lib_loaded(self) -> bool:
        return bool(self._bridge.loaded)

    @property
    def layer_shell_protocol_active(self) -> bool:
        return self._can_use_layer_shell()

    @property
    def session_info(self) -> DesktopEnvironmentInfo:
        return self._refresh_runtime_state()

    @property
    def layer_shell_loaded(self) -> bool:
        """Truthful effective layer-shell active state (never True on GNOME/offscreen/xcb or failed bind)."""
        return self._can_use_layer_shell()

    def _can_use_layer_shell(self) -> bool:
        if threading.current_thread() is threading.main_thread():
            self._refresh_runtime_state()
        return bool(self._cached_protocol_active and self._bridge.loaded)

    def apply_wayland_margins(
        self,
        widget: Any,
        top: int = 0,
        right: int = 0,
        bottom: int = 0,
        left: int = 0,
    ) -> bool:
        """Position a Wayland layer-shell surface via margins; graceful no-op when layer-shell is inactive."""
        if widget is None or not self._can_use_layer_shell():
            return False
        ptr = _get_qwindow_cpp_pointer(widget, create_if_missing=True)
        if not ptr:
            return False
        return self._bridge.set_margins(ptr, int(top), int(right), int(bottom), int(left))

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
        del exclude_from_capture  # Wayland/X11 exclusion is handled via compositor rules & screenshot auto-hide.
        try:
            from PySide6.QtCore import Qt
            from PySide6.QtGui import QRegion
        except Exception:
            return

        if widget is None:
            return

        use_layer_shell = self._can_use_layer_shell()
        was_visible = bool(getattr(widget, "isVisible", lambda: False)())
        is_xwayland = (
            (not use_layer_shell)
            and (self._session_info.session_type == "wayland")
            and (self.qpa_platform == "xcb")
        )
        is_x11_session = (not use_layer_shell) and (
            self._session_info.session_type == "x11" or self.qpa_platform == "xcb"
        )
        is_tiling = self._session_info.desktop_env in X11_TILING_WMS
        use_x11_bypass = is_x11_session and (
            fullscreen_layer or anchor_top or click_through or is_tiling or is_xwayland
            or namespace == "wuxian-ai-badge"
        )

        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        if click_through:
            flags |= Qt.WindowType.WindowTransparentForInput
        if use_x11_bypass:
            # Prevents i3wm and other X11 tiling WMs from tiling, decorating, or locking overlays
            # to a single workspace while keeping drag/double-tap unlock and raise_() stacking intact.
            flags |= Qt.WindowType.X11BypassWindowManagerHint

        already_ls_bound = bool(getattr(widget, "_wuxian_ls_bound", False))
        try:
            # Ensure initial Wayland layer-shell role is bound BEFORE the native surface is mapped
            # so Qt6 never maps a regular xdg_toplevel surface first.
            if use_layer_shell and not already_ls_bound:
                if was_visible:
                    widget.hide()
                existing_handle = widget.windowHandle() if hasattr(widget, "windowHandle") else None
                if existing_handle is not None and hasattr(existing_handle, "destroy"):
                    try:
                        existing_handle.destroy()
                    except Exception:
                        pass

            cur_flags = widget.windowFlags() if hasattr(widget, "windowFlags") else None
            if cur_flags != flags or (use_layer_shell and not already_ls_bound):
                widget.setWindowFlags(flags)
            widget.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            widget.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, bool(click_through))
        except Exception as exc:
            get_logger().warning("Failed applying baseline Qt overlay flags on Linux: %s", exc)
            return

        if use_layer_shell:
            ptr = _get_qwindow_cpp_pointer(widget, create_if_missing=True)
            if ptr:
                # Target the widget's QScreen cleanly for multi-monitor LayerShellQt ScreenFromQWindow.
                try:
                    handle = widget.windowHandle() if hasattr(widget, "windowHandle") else None
                    target_screen = widget.screen() if hasattr(widget, "screen") else None
                    if handle is not None and target_screen is not None and hasattr(handle, "setScreen"):
                        handle.setScreen(target_screen)
                except Exception:
                    pass
                if fullscreen_layer:
                    layer = LAYER_OVERLAY
                    anchors = ANCHOR_ALL
                    exclusive_zone = -1
                elif anchor_top:
                    layer = LAYER_OVERLAY
                    anchors = ANCHOR_TOP | ANCHOR_LEFT
                    exclusive_zone = -1
                else:
                    layer = LAYER_TOP
                    anchors = ANCHOR_TOP | ANCHOR_LEFT
                    exclusive_zone = 0

                ok = self._bridge.configure_window(
                    ptr,
                    layer=layer,
                    anchors=anchors,
                    click_through=bool(click_through),
                    exclusive_zone=exclusive_zone,
                    namespace=namespace or "wuxian-lyric",
                )
                if ok:
                    try:
                        widget._wuxian_ls_bound = True
                    except Exception:
                        pass
                    if fullscreen_layer:
                        self._bridge.set_margins(ptr, 0, 0, 0, 0)
                    else:
                        top, right, bottom, left = _compute_widget_screen_margins(widget)
                        self._bridge.set_margins(ptr, top, right, bottom, left)
                        _install_wayland_move_margin_filter(widget, self)
                    if was_visible and not widget.isVisible():
                        widget.show()
                    return

        # X11 or GNOME Wayland / fallback path.
        try:
            handle = widget.windowHandle()
            if handle is not None:
                handle.setFlag(Qt.WindowType.WindowTransparentForInput, bool(click_through))
                handle.setMask(QRegion())
            if hasattr(widget, "clearMask"):
                widget.clearMask()
            if was_visible and not widget.isVisible():
                widget.show()
            if not click_through and self.qpa_platform in ("xcb", "x11"):
                _reset_x11_input_shape(widget)
            if use_x11_bypass and widget.isVisible() and hasattr(widget, "raise_"):
                widget.raise_()
        except Exception as exc:
            get_logger().warning("Failed applying Linux fallback overlay config: %s", exc)

    def set_click_through(self, widget: Any, enabled: bool) -> None:
        try:
            from PySide6.QtCore import Qt
            from PySide6.QtGui import QRegion
        except Exception:
            return

        if widget is None:
            return

        pass_through = bool(enabled)
        try:
            widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, pass_through)
        except Exception:
            pass

        if self._can_use_layer_shell():
            ptr = _get_qwindow_cpp_pointer(widget, create_if_missing=True)
            if ptr and self._bridge.set_click_through(ptr, pass_through):
                return

        # X11 / GNOME Wayland fallback toggle without leaving widget stuck hidden.
        try:
            was_visible = bool(widget.isVisible())
            handle = widget.windowHandle()
            if handle is not None:
                handle.setFlag(Qt.WindowType.WindowTransparentForInput, pass_through)
                handle.setMask(QRegion())
            widget.setWindowFlag(Qt.WindowType.WindowTransparentForInput, pass_through)
            if hasattr(widget, "clearMask"):
                widget.clearMask()
            if was_visible and not widget.isVisible():
                widget.show()
            if not pass_through and self.qpa_platform in ("xcb", "x11"):
                _reset_x11_input_shape(widget)
            is_xwayland = (self._session_info.session_type == "wayland") and (self.qpa_platform == "xcb")
            if (self.is_tiling_wm() or is_xwayland) and widget.isVisible() and hasattr(widget, "raise_"):
                widget.raise_()
        except Exception as exc:
            get_logger().warning("Failed toggling Linux click-through=%s: %s", pass_through, exc)

    def set_exclude_from_capture(self, widget: Any, enabled: bool) -> None:
        # On Linux compositors, capture exclusion is configured via compositor layer/window rules
        # (see LinuxSystemIntegration.screenshot_exclude_hint) plus best-effort screenshot_auto_hide polling.
        del widget, enabled

    def apply_window_theme_frame(self, widget: Any, palette: ThemePalette) -> None:
        del widget, palette

    def is_screenshot_tool_active(self) -> bool:
        if not sys.platform.startswith("linux"):
            return False
        now = time.monotonic()
        if now - self._proc_cache_ts < self._proc_cache_ttl:
            return self._proc_cache_val

        active = False
        proc_dir = Path("/proc")
        if proc_dir.is_dir():
            try:
                for entry in os.scandir(proc_dir):
                    if not entry.name.isdigit():
                        continue
                    try:
                        comm = Path(entry.path, "comm").read_text(encoding="utf-8", errors="ignore").strip()
                    except OSError:
                        continue
                    if not comm:
                        continue
                    comm_low = comm.lower()
                    # Fast path: only inspect cmdline if comm is a candidate or truncated 15-char match
                    # (note: Linux /proc/<pid>/comm is truncated to 15 chars, e.g., xfce4-screensho, gnome-screensho).
                    if (
                        comm_low in LINUX_SCREENSHOT_TOOLS
                        or any(tool.startswith(comm_low) for tool in LINUX_SCREENSHOT_TOOLS if len(comm_low) >= 8)
                    ):
                        try:
                            cmdline = Path(entry.path, "cmdline").read_text(encoding="utf-8", errors="ignore")
                        except OSError:
                            cmdline = ""
                        if matches_screenshot_process(comm, cmdline):
                            active = True
                            break
            except OSError:
                active = False

        self._proc_cache_ts = now
        self._proc_cache_val = active
        return active


def apply_wayland_margins(
    widget: Any,
    top: int = 0,
    right: int = 0,
    bottom: int = 0,
    left: int = 0,
    *,
    helper: LinuxOverlayHelper | None = None,
) -> bool:
    """Apply Wayland layer-shell margins to ``widget``; graceful no-op when layer-shell is not active."""
    if helper is not None:
        return helper.apply_wayland_margins(widget, top, right, bottom, left)
    attached = getattr(widget, "_overlay_helper", None) or getattr(widget, "_window_helper", None)
    if isinstance(attached, LinuxOverlayHelper):
        return attached.apply_wayland_margins(widget, top, right, bottom, left)
    return False


__all__ = [
    "ANCHOR_ALL",
    "ANCHOR_BOTTOM",
    "ANCHOR_LEFT",
    "ANCHOR_NONE",
    "ANCHOR_RIGHT",
    "ANCHOR_TOP",
    "LAYER_BACKGROUND",
    "LAYER_BOTTOM",
    "LAYER_OVERLAY",
    "LAYER_SHELL_COMPOSITORS",
    "LAYER_TOP",
    "LINUX_SCREENSHOT_TOOLS",
    "X11_COMPOSITOR_PROCESSES",
    "X11_TILING_WMS",
    "LayerShellBridge",
    "LinuxOverlayHelper",
    "apply_wayland_margins",
    "configure_preferred_linux_qpa",
    "detect_linux_session",
    "detect_qpa_platform",
    "detect_x11_compositor",
    "find_layer_shell_library",
    "iter_layer_shell_library_candidates",
    "probe_layer_shell_library",
    "get_last_layer_shell_probe_error",
    "find_layer_shell_qt_plugin_root",
    "matches_screenshot_process",
    "matches_x11_compositor_process",
]
