"""Linux system integration: OS/DE detection, lazy .desktop/autostart, libsecret/0600 storage, diagnostics, and PipeWire climax meter."""

from __future__ import annotations

import array
import base64
import hashlib
import hmac
import json
import math
import os
import platform
import secrets
import shutil
import stat
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from ..config import get_config_dir
from ..logging_util import get_logger
from ..models import DesktopEnvironmentInfo
from ..version import APP_EN_NAME, APP_ID, APP_NAME, APP_VERSION
from .base import AudioClimaxMeter, SystemIntegration
from .linux_overlay import (
    X11_TILING_WMS,
    detect_linux_session,
    detect_qpa_platform,
    detect_x11_compositor,
    LayerShellBridge,
    get_last_layer_shell_probe_error,
)

_DESKTOP_FILENAME = "wuxianlyric.desktop"
_SYSTEM_OPT_PREFIX = "/opt/wuxian-lyric/"
_SYSTEM_WRAPPER_BIN = Path("/usr/bin/wuxian-lyric")
_SYSTEM_APPLICATIONS_DESKTOP = Path("/usr/share/applications") / _DESKTOP_FILENAME
_FUSE2_LIB_PATHS: tuple[Path, ...] = (
    Path("/usr/lib/x86_64-linux-gnu/libfuse.so.2"),
    Path("/usr/lib/aarch64-linux-gnu/libfuse.so.2"),
    Path("/usr/lib64/libfuse.so.2"),
    Path("/usr/lib/libfuse.so.2"),
    Path("/lib/x86_64-linux-gnu/libfuse.so.2"),
    Path("/lib64/libfuse.so.2"),
    Path("/lib/libfuse.so.2"),
)


def _has_fuse2_runtime(
    *,
    fuse_device: Path = Path("/dev/fuse"),
    lib_paths: tuple[Path, ...] = _FUSE2_LIB_PATHS,
    ldconfig_runner: Callable[[], str] | None = None,
    stat_fn: Callable[[Any], Any] | None = None,
    access_fn: Callable[[Any, int], bool] | None = None,
) -> bool:
    """Return True if Linux FUSE2 device (`/dev/fuse`) is a readable/writable char device and `libfuse.so.2` exists."""
    do_stat = os.stat if stat_fn is None else stat_fn
    do_access = os.access if access_fn is None else access_fn
    try:
        st = do_stat(fuse_device)
        if not stat.S_ISCHR(st.st_mode):
            return False
        if not do_access(fuse_device, os.R_OK | os.W_OK):
            return False
    except OSError:
        return False

    for candidate in lib_paths:
        try:
            if candidate.is_file():
                return True
        except OSError:
            continue

    try:
        if ldconfig_runner is not None:
            out = str(ldconfig_runner() or "")
        else:
            ldconfig_bin = shutil.which("ldconfig") or (
                "/sbin/ldconfig" if Path("/sbin/ldconfig").is_file() else ""
            )
            if not ldconfig_bin:
                return False
            proc = subprocess.run(
                [ldconfig_bin, "-p"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=1.5,
                check=False,
            )
            if proc.returncode != 0:
                return False
            out = proc.stdout.decode("utf-8", errors="ignore")
        return "libfuse.so.2" in out
    except Exception:
        return False
_SAFE_URL_SCHEMES = frozenset(
    {
        "http",
        "https",
        "mailto",
        "spotify",
        "orpheus",
        "cloudmusic",
        "qqmusic",
        "kugou",
        "splayer",
        "cider",
        "file",
    }
)


def parse_os_release(content: str) -> str:
    """Parse `/etc/os-release` text into a concise distribution label."""
    values: dict[str, str] = {}
    for raw_line in (content or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            val = val[1:-1]
        values[key.strip()] = val.strip()
    pretty = values.get("PRETTY_NAME", "").strip()
    if pretty:
        return pretty
    name = values.get("NAME", "").strip()
    ver = values.get("VERSION_ID", "").strip()
    if name and ver:
        return f"{name} {ver}"
    return name or "Linux"


def _read_linux_distro_name() -> str:
    for candidate in (Path("/etc/os-release"), Path("/usr/lib/os-release")):
        try:
            if candidate.is_file():
                return parse_os_release(candidate.read_text(encoding="utf-8", errors="ignore"))
        except OSError:
            continue
    return "Linux"


def _quote_desktop_exec_arg(arg: str) -> str:
    """Quote a single Exec argument according to the FreeDesktop Desktop Entry spec."""
    needs_quote = any(ch in arg for ch in (' ', '\t', '\n', '"', "'", '\\', ';', '&', '|', '$', '`', '(', ')'))
    if not needs_quote:
        return arg
    escaped = arg.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("`", "\\`")
    return f'"{escaped}"'


def _resolve_desktop_dir() -> Path | None:
    """Locate the user's Desktop directory (honoring XDG user-dirs for localized Linux desktops)."""
    home = Path.home()
    user_dirs = Path(os.environ.get("XDG_CONFIG_HOME") or (home / ".config")) / "user-dirs.dirs"
    try:
        if user_dirs.is_file():
            for line in user_dirs.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = line.strip()
                if line.startswith("XDG_DESKTOP_DIR="):
                    raw = line.split("=", 1)[1].strip().strip('"').strip("'")
                    raw = raw.replace("$HOME", str(home))
                    cand = Path(raw)
                    if cand.is_dir():
                        return cand
    except OSError:
        pass
    default_desktop = home / "Desktop"
    if default_desktop.is_dir():
        return default_desktop
    return None


def _resolve_icon_value() -> str:
    """Resolve best available application icon path or FreeDesktop icon name."""
    pkg_root = Path(__file__).resolve().parent.parent
    appdir = (os.environ.get("APPDIR") or "").strip()
    candidates: list[Path] = []
    if appdir:
        candidates.extend(
            [
                Path(appdir) / "wuxianlyric.png",
                Path(appdir) / "usr" / "share" / "icons" / "hicolor" / "256x256" / "apps" / "wuxianlyric.png",
            ]
        )
    candidates.extend(
        [
            pkg_root / "assets" / "app_logo_256.png",
            pkg_root / "assets" / "icon.png",
            pkg_root.parent / "assets" / "app_logo_256.png",
            pkg_root.parent / "assets" / "icon.png",
            pkg_root.parent.parent / "icon.png",
        ]
    )
    for cand in candidates:
        try:
            if cand.is_file():
                return str(cand)
        except OSError:
            continue
    return "audio-x-generic"


def _query_qt_screen_info() -> str:
    """Query screen geometry strictly on the Qt GUI/main thread; never touch Qt on worker threads."""
    if threading.current_thread() is not threading.main_thread():
        return "unknown"
    try:
        from PySide6.QtGui import QGuiApplication

        app = QGuiApplication.instance()
        if app is None:
            return "headless"
        screen = app.primaryScreen()
        if screen is None:
            return "unknown"
        geom = screen.size()
        dpr = float(screen.devicePixelRatio())
        return f"{geom.width()}x{geom.height()} @{dpr:.2g}x"
    except Exception:
        return "unknown"


def _derive_machine_key() -> bytes:
    """Derive a per-user/per-machine local obfuscation key without storing secrets in code."""
    parts: list[bytes] = [b"wuxian-lyric-v3-secret-fallback"]
    for p in (Path("/etc/machine-id"), Path("/var/lib/dbus/machine-id")):
        try:
            if p.is_file():
                parts.append(p.read_text(encoding="utf-8", errors="ignore").strip().encode("utf-8"))
                break
        except OSError:
            continue
    uid = str(getattr(os, "getuid", lambda: 0)())
    parts.append(uid.encode("utf-8"))
    return hashlib.sha256(b"|".join(parts)).digest()


def _xor_stream(data: bytes, key: bytes, salt: bytes) -> bytes:
    out = bytearray(len(data))
    counter = 0
    pos = 0
    while pos < len(data):
        block = hashlib.sha256(key + salt + counter.to_bytes(4, "big")).digest()
        chunk = data[pos : pos + len(block)]
        for i, b in enumerate(chunk):
            out[pos + i] = b ^ block[i]
        pos += len(chunk)
        counter += 1
    return bytes(out)


class LinuxSystemIntegration(SystemIntegration):
    """Linux system helper implementing lazy desktop shortcuts, autostart, secret storage, and diagnostics."""

    def __init__(
        self,
        *,
        layer_shell_loaded: bool | None = None,
        layer_shell_lib_loaded: bool | None = None,
        layer_shell_protocol_active: bool | None = None,
        qpa_platform: str | None = None,
        x11_compositor_active: bool | None = None,
        overlay_helper: Any = None,
    ) -> None:
        self._layer_shell_loaded_override = layer_shell_loaded
        self._layer_shell_lib_loaded_override = layer_shell_lib_loaded
        self._layer_shell_protocol_active_override = layer_shell_protocol_active
        self._qpa_platform_override = qpa_platform
        self._x11_compositor_active_override = x11_compositor_active
        self._overlay_helper = overlay_helper
        self._secrets_path = get_config_dir() / ".wuxian_secrets.json"
        self._secrets_lock = threading.RLock()
        self._diagnostic_bridge: LayerShellBridge | None = None

    def _resolve_layer_shell_flags(self) -> tuple[bool, bool, str]:
        """Return `(lib_loaded, protocol_active, qpa_platform)` without falsely claiming active protocol."""
        if self._overlay_helper is not None:
            lib_loaded = bool(getattr(self._overlay_helper, "layer_shell_lib_loaded", False))
            protocol_active = bool(getattr(self._overlay_helper, "layer_shell_protocol_active", False))
            qpa = str(getattr(self._overlay_helper, "qpa_platform", "") or "")
            return lib_loaded, protocol_active, qpa

        if self._qpa_platform_override is not None:
            qpa = str(self._qpa_platform_override).strip().lower()
        else:
            qpa = detect_qpa_platform(None)

        if self._layer_shell_lib_loaded_override is not None:
            lib_loaded = bool(self._layer_shell_lib_loaded_override)
        elif self._layer_shell_loaded_override is not None:
            lib_loaded = bool(self._layer_shell_loaded_override)
        else:
            if self._diagnostic_bridge is None:
                self._diagnostic_bridge = LayerShellBridge()
            lib_loaded = self._diagnostic_bridge.loaded

        # Only report protocol_active=True when explicitly verified; mere presence of .so is NOT active protocol.
        if self._layer_shell_protocol_active_override is not None:
            protocol_active = bool(self._layer_shell_protocol_active_override)
        else:
            protocol_active = False

        return lib_loaded, protocol_active, qpa

    def _resolve_x11_compositor_state(self) -> bool | None:
        if self._x11_compositor_active_override is not None:
            return bool(self._x11_compositor_active_override)
        if self._overlay_helper is not None and hasattr(self._overlay_helper, "is_x11_compositor_active"):
            try:
                return self._overlay_helper.is_x11_compositor_active()
            except Exception:
                return None
        return detect_x11_compositor(None)

    def environment_info(self) -> DesktopEnvironmentInfo:
        distro = _read_linux_distro_name()
        lib_loaded, protocol_active, qpa = self._resolve_layer_shell_flags()
        x11_comp = self._resolve_x11_compositor_state()
        return detect_linux_session(
            os.environ,
            distro_name=distro,
            layer_shell_loaded=protocol_active,
            layer_shell_lib_loaded=lib_loaded,
            layer_shell_protocol_active=protocol_active,
            layer_shell_load_error=(
                getattr(self._overlay_helper, "layer_shell_load_error", "")
                or getattr(self._diagnostic_bridge, "load_error", "")
                or (get_last_layer_shell_probe_error() if not lib_loaded else "")
            ),
            qpa_platform=qpa,
            x11_compositor_active=x11_comp,
        )

    def is_tiling_wm(self) -> bool:
        return self.environment_info().desktop_env in X11_TILING_WMS

    def is_x11_compositor_active(self) -> bool | None:
        info = self.environment_info()
        qpa = str(getattr(info, "qpa_platform", "") or "").strip().lower()
        if info.session_type != "x11" and qpa != "xcb":
            return None
        return self._resolve_x11_compositor_state()

    def wm_config_hint(self) -> str:
        info = self.environment_info()
        de = info.desktop_env
        if de not in X11_TILING_WMS:
            return ""
        wm_label = "i3wm" if de == "i3" else f"{de} (X11 平铺窗口管理器)"
        return (
            f"{wm_label} 透明悬浮推荐配置（按需粘贴）：\n"
            "1. 一键启动 X11 合成器（开启透明背景，避免歌词框变纯黑）：\n"
            "   picom -b\n"
            "\n"
            "2. picom.conf 排除阴影与背景模糊（~/.config/picom/picom.conf）：\n"
            "   shadow-exclude = [\n"
            "     \"class_g = 'WuxianLyric'\",\n"
            "     \"class_g = 'wuxian-lyric'\",\n"
            "     \"override_redirect = true\"\n"
            "   ];\n"
            "   blur-background-exclude = [\n"
            "     \"class_g = 'WuxianLyric'\",\n"
            "     \"class_g = 'wuxian-lyric'\",\n"
            "     \"override_redirect = true\"\n"
            "   ];\n"
            "\n"
            "3. i3wm 可选自动浮动与自启合成器（~/.config/i3/config）：\n"
            "   for_window [class=\"WuxianLyric|wuxian-lyric\"] floating enable\n"
            "   exec_always --no-startup-id picom -b"
        )

    def _find_installed_entry_point(self) -> str:
        """Locate installed `wuxian-lyric` GUI/console entry point in current venv or PATH."""
        try:
            venv_ep = Path(sys.executable).resolve().parent / "wuxian-lyric"
            if venv_ep.is_file() and os.access(str(venv_ep), os.X_OK):
                return str(venv_ep)
        except OSError:
            pass
        found = shutil.which("wuxian-lyric")
        if found:
            return os.path.abspath(found) if not os.path.isabs(found) else found
        return ""

    def _is_system_opt_install(self) -> bool:
        """Return True when running as a frozen `.deb`/`.rpm` system install under `/opt/wuxian-lyric/`."""
        if not getattr(sys, "frozen", False):
            return False
        raw_exe = str(sys.executable or "").strip()
        if raw_exe:
            norm_raw = os.path.normpath(raw_exe).replace("\\", "/")
            if norm_raw == "/opt/wuxian-lyric" or norm_raw.startswith(_SYSTEM_OPT_PREFIX):
                return True
        try:
            resolved = str(Path(sys.executable).resolve()).replace("\\", "/")
            return resolved == "/opt/wuxian-lyric" or resolved.startswith(_SYSTEM_OPT_PREFIX)
        except OSError:
            return False

    def _system_wrapper_bin(self) -> Path:
        return _SYSTEM_WRAPPER_BIN

    def _system_applications_desktop_file(self) -> Path:
        return _SYSTEM_APPLICATIONS_DESKTOP

    def _resolve_exec_line(self, executable_path: str | None = None) -> tuple[str, str]:
        """Return `(exec_line, optional_working_dir)` for FreeDesktop `.desktop` entries."""
        if executable_path and str(executable_path).strip():
            return _quote_desktop_exec_arg(str(executable_path).strip()), ""

        # P0-01: System .deb/.rpm installs under /opt/wuxian-lyric/ take precedence over any
        # inherited APPIMAGE environment variable so shortcuts never point to an external AppImage.
        if self._is_system_opt_install():
            wrapper = self._system_wrapper_bin()
            try:
                if wrapper.is_file() and os.access(str(wrapper), os.X_OK):
                    wrapper_str = (
                        wrapper.as_posix()
                        if wrapper == _SYSTEM_WRAPPER_BIN
                        else str(wrapper)
                    )
                    return _quote_desktop_exec_arg(wrapper_str), ""
            except OSError:
                pass
            raw_exe = str(sys.executable or "").strip()
            norm_raw = os.path.normpath(raw_exe).replace("\\", "/") if raw_exe else ""
            if norm_raw.startswith(_SYSTEM_OPT_PREFIX):
                return _quote_desktop_exec_arg(norm_raw), ""
            return _quote_desktop_exec_arg(str(Path(sys.executable).resolve())), ""

        appimage = (os.environ.get("APPIMAGE") or "").strip()
        if appimage:
            abs_ai = os.path.abspath(appimage) if not os.path.isabs(appimage) else appimage
            quoted_ai = _quote_desktop_exec_arg(abs_ai)
            try:
                is_real_file = Path(abs_ai).is_file()
            except OSError:
                is_real_file = False
            if is_real_file and not _has_fuse2_runtime():
                return f"env APPIMAGE_EXTRACT_AND_RUN=1 {quoted_ai}", ""
            return quoted_ai, ""
        if getattr(sys, "frozen", False):
            return _quote_desktop_exec_arg(str(Path(sys.executable).resolve())), ""

        entry_point = self._find_installed_entry_point()
        if entry_point:
            return _quote_desktop_exec_arg(entry_point), ""

        py_abs = str(Path(sys.executable).resolve())
        desktop_root = str(Path(__file__).resolve().parent.parent.parent)
        return f"{_quote_desktop_exec_arg(py_abs)} -m wuxian_lyric", desktop_root

    def _build_desktop_entry(self, executable_path: str | None = None, *, autostart: bool = False) -> str:
        exec_line, workdir = self._resolve_exec_line(executable_path)
        icon = _resolve_icon_value()
        lines = [
            "[Desktop Entry]",
            "Type=Application",
            "Version=1.0",
            f"Name={APP_NAME}",
            f"Name[en]={APP_EN_NAME}",
            "GenericName=Desktop Lyrics Overlay",
            "GenericName[zh_CN]=桌面歌词提词器",
            "Comment=跨平台三形态全屏艺术字 / 桌面歌词 / 灵动岛提词器",
            f"Exec={exec_line}",
            f"Icon={icon}",
            "Terminal=false",
            "Categories=AudioVideo;Audio;Music;Utility;",
            f"StartupWMClass={APP_ID}",
        ]
        if workdir:
            lines.append(f"Path={workdir}")
        if autostart:
            lines.append("X-GNOME-Autostart-enabled=true")
        return "\n".join(lines) + "\n"

    def _applications_desktop_file(self) -> Path:
        xdg_data = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
        return Path(xdg_data) / "applications" / _DESKTOP_FILENAME

    def _autostart_desktop_file(self) -> Path:
        xdg_cfg = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
        return Path(xdg_cfg) / "autostart" / _DESKTOP_FILENAME

    def is_desktop_shortcut_installed(self) -> bool:
        if self._applications_desktop_file().is_file():
            return True
        if self._is_system_opt_install():
            try:
                return self._system_applications_desktop_file().is_file()
            except OSError:
                return False
        return False

    def install_desktop_shortcut(self, executable_path: str | None = None) -> tuple[bool, str]:
        try:
            content = self._build_desktop_entry(executable_path, autostart=False)
            app_file = self._applications_desktop_file()
            app_file.parent.mkdir(parents=True, exist_ok=True)
            app_file.write_text(content, encoding="utf-8")
            try:
                os.chmod(app_file, 0o755)
            except OSError:
                pass

            created_paths = [str(app_file)]
            desktop_dir = _resolve_desktop_dir()
            if desktop_dir is not None:
                desktop_file = desktop_dir / _DESKTOP_FILENAME
                try:
                    desktop_file.write_text(content, encoding="utf-8")
                    os.chmod(desktop_file, 0o755)
                    created_paths.append(str(desktop_file))
                except OSError:
                    pass

            if shutil.which("update-desktop-database"):
                try:
                    subprocess.Popen(
                        ["update-desktop-database", str(app_file.parent)],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        start_new_session=True,
                    )
                except OSError:
                    pass

            if len(created_paths) > 1:
                return True, "已创建应用菜单入口与桌面图标（支持 AppImage 直接启动）"
            return True, "已创建 Linux 应用菜单快捷方式（~/.local/share/applications/wuxianlyric.desktop）"
        except Exception as exc:
            get_logger().warning("Failed to install Linux desktop shortcut: %s", exc)
            return False, f"创建快捷方式失败：{exc}"

    def remove_desktop_shortcut(self) -> tuple[bool, str]:
        removed = 0
        targets = [self._applications_desktop_file()]
        desktop_dir = _resolve_desktop_dir()
        if desktop_dir is not None:
            targets.append(desktop_dir / _DESKTOP_FILENAME)
        for p in targets:
            try:
                if p.exists():
                    p.unlink()
                    removed += 1
            except OSError as exc:
                get_logger().warning("Failed removing desktop file %s: %s", p, exc)
        if removed:
            return True, "已移除桌面图标与应用菜单入口"
        return True, "未检测到已安装的桌面快捷方式"

    def is_autostart_enabled(self) -> bool:
        return self._autostart_desktop_file().is_file()

    def set_autostart(self, enabled: bool, executable_path: str | None = None) -> tuple[bool, str]:
        auto_file = self._autostart_desktop_file()
        try:
            if enabled:
                auto_file.parent.mkdir(parents=True, exist_ok=True)
                content = self._build_desktop_entry(executable_path, autostart=True)
                auto_file.write_text(content, encoding="utf-8")
                try:
                    os.chmod(auto_file, 0o755)
                except OSError:
                    pass
                return True, "已开启 Linux 开机自启动（~/.config/autostart/wuxianlyric.desktop）"
            if auto_file.exists():
                auto_file.unlink()
            return True, "已关闭 Linux 开机自启动"
        except Exception as exc:
            get_logger().warning("Failed toggling Linux autostart=%s: %s", enabled, exc)
            return False, f"设置开机自启动失败：{exc}"

    def open_external_url(self, url: str) -> bool:
        clean = str(url or "").strip()
        if not clean:
            return False
        parsed = urlparse(clean)
        if parsed.scheme.lower() not in _SAFE_URL_SCHEMES:
            return False
        opener = shutil.which("xdg-open")
        if not opener:
            return False
        try:
            subprocess.Popen(
                [opener, clean],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return True
        except OSError as exc:
            get_logger().warning("xdg-open failed for URL: %s", exc)
            return False

    def _read_fallback_secrets(self) -> dict[str, str]:
        if not self._secrets_path.is_file():
            return {}
        try:
            data = json.loads(self._secrets_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _write_fallback_secrets(self, data: dict[str, str]) -> None:
        self._secrets_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._secrets_path.with_suffix(".json.tmp")
        payload = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
        fd = os.open(str(tmp), flags, 0o600)
        try:
            os.write(fd, payload)
        finally:
            os.close(fd)
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, self._secrets_path)
        try:
            os.chmod(self._secrets_path, 0o600)
        except OSError:
            pass

    def _obfuscate(self, key: str, plaintext: str) -> str:
        salt = secrets.token_bytes(16)
        derived = _derive_machine_key()
        raw = plaintext.encode("utf-8")
        cipher = _xor_stream(raw, derived, salt + key.encode("utf-8"))
        mac = hmac.new(derived, salt + key.encode("utf-8") + cipher, hashlib.sha256).digest()[:16]
        return base64.urlsafe_b64encode(salt + mac + cipher).decode("ascii")

    def _deobfuscate(self, key: str, encoded: str) -> str:
        blob = base64.urlsafe_b64decode(encoded.encode("ascii"))
        if len(blob) < 32:
            return ""
        salt, mac, cipher = blob[:16], blob[16:32], blob[32:]
        derived = _derive_machine_key()
        expected = hmac.new(derived, salt + key.encode("utf-8") + cipher, hashlib.sha256).digest()[:16]
        if not hmac.compare_digest(mac, expected):
            return ""
        return _xor_stream(cipher, derived, salt + key.encode("utf-8")).decode("utf-8", errors="replace")

    def protect_secret(self, key: str, plaintext: str) -> str:
        clean_key = str(key or "").strip()
        if not clean_key or not plaintext:
            return ""

        secret_tool = shutil.which("secret-tool") if sys.platform.startswith("linux") else None
        if secret_tool:
            try:
                proc = subprocess.run(
                    [
                        secret_tool,
                        "store",
                        f"--label={APP_EN_NAME} {clean_key}",
                        "application",
                        "wuxian-lyric",
                        "key",
                        clean_key,
                    ],
                    input=plaintext.encode("utf-8"),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=3.0,
                    check=False,
                )
                if proc.returncode == 0:
                    return f"libsecret:{clean_key}"
            except Exception:
                pass

        with self._secrets_lock:
            store = self._read_fallback_secrets()
            store[clean_key] = self._obfuscate(clean_key, plaintext)
            try:
                self._write_fallback_secrets(store)
                return f"file0600:{clean_key}"
            except OSError as exc:
                get_logger().warning("Fallback 0600 secret write failed: %s", exc)
                return ""

    def unprotect_secret(self, key: str, stored: str) -> str:
        clean_key = str(key or "").strip()
        token = str(stored or "").strip()
        if not clean_key or not token:
            return ""

        if token.startswith("libsecret:"):
            target_key = token.split(":", 1)[1] or clean_key
            secret_tool = shutil.which("secret-tool") if sys.platform.startswith("linux") else None
            if not secret_tool:
                return ""
            try:
                proc = subprocess.run(
                    [secret_tool, "lookup", "application", "wuxian-lyric", "key", target_key],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    timeout=3.0,
                    check=False,
                )
                if proc.returncode == 0:
                    return proc.stdout.decode("utf-8", errors="replace").rstrip("\r\n")
            except Exception:
                return ""
            return ""

        if token.startswith("file0600:"):
            target_key = token.split(":", 1)[1] or clean_key
            with self._secrets_lock:
                store = self._read_fallback_secrets()
                enc = store.get(target_key, "")
                if not enc:
                    return ""
                try:
                    return self._deobfuscate(target_key, enc)
                except Exception:
                    return ""

        return ""

    def collect_diagnostics(
        self,
        active_players: list[str] | None = None,
        screen_info: str = "",
    ) -> dict[str, Any]:
        info = self.environment_info()
        distro = info.distro_name or "Linux"
        platform_label = distro if distro.lower().startswith("linux") else f"Linux · {distro}"
        qpa = str(getattr(info, "qpa_platform", "") or "")
        lib_loaded = bool(getattr(info, "layer_shell_lib_loaded", info.layer_shell_loaded))
        proto_active = bool(getattr(info, "layer_shell_protocol_active", info.layer_shell_loaded))

        if proto_active:
            ls_status = "protocol_active"
        elif info.gnome_wayland_limited:
            ls_status = "gnome_fallback"
        elif info.layer_shell_capable and lib_loaded:
            ls_status = "lib_loaded_inactive"
        elif info.layer_shell_capable:
            ls_status = "capable_not_loaded"
        elif info.session_type == "x11":
            ls_status = "x11_native"
        else:
            ls_status = "unavailable"

        players = [str(p).strip() for p in (active_players or []) if str(p).strip()]
        clean_screen = str(screen_info or "").strip()
        if not clean_screen:
            clean_screen = _query_qt_screen_info()
        tiling_wm = info.desktop_env in X11_TILING_WMS
        x11_comp = self._resolve_x11_compositor_state() if (info.session_type == "x11" or qpa == "xcb") else None

        return {
            "platform": platform_label,
            "os": "linux",
            "distro": distro,
            "app_version": APP_VERSION,
            "session_type": info.session_type,
            "desktop_env": info.desktop_env,
            "qpa_platform": qpa,
            "layer_shell": ls_status,
            "layer_shell_capable": bool(info.layer_shell_capable),
            "layer_shell_loaded": bool(info.layer_shell_loaded),
            "layer_shell_lib_loaded": lib_loaded,
            "layer_shell_protocol_active": proto_active,
            "layer_shell_load_error": info.layer_shell_load_error,
            "gnome_wayland_limited": bool(info.gnome_wayland_limited),
            "tiling_wm": tiling_wm,
            "x11_compositor_active": x11_comp,
            "players": players,
            "active_players": list(players),
            "screen": clean_screen,
            "python_version": platform.python_version(),
            "arch": platform.machine(),
        }

    def screenshot_exclude_hint(self) -> str:
        return (
            "说明：Linux 下的「截屏自动隐藏」通过进程轮询实现，属于尽力隐藏（best-effort），"
            "短生命周期截图命令或 GNOME 内置截屏可能来不及隐藏；如需可靠防入镜，请配置合成器规则或截屏前手动隐藏。\n"
            "• Hyprland（~/.config/hypr/hyprland.conf，覆盖全部三个图层命名空间）：\n"
            "  layerrule = noanim, ^(wuxian-teleprompter|wuxian-desktop-bar|wuxian-dynamic-island)$\n"
            "  layerrule = noscreenshare, ^(wuxian-teleprompter|wuxian-desktop-bar|wuxian-dynamic-island)$\n"
            "• KDE Plasma (KWin)：\n"
            "  系统设置 → 窗口管理 → 窗口规则 → 新增规则 → 窗口类匹配 `wuxian-lyric` →\n"
            "  勾选「跳过任务栏 / 跳过切换器 / 置顶」，并在录屏/截屏软件中排除对应窗口。"
        )


class LinuxAudioClimaxMeter(AudioClimaxMeter):
    """Optional PipeWire/PulseAudio monitor energy meter using `pulsectl` + `parec` (lazy & fail-safe)."""

    def __init__(self, *, enabled: bool = True) -> None:
        self._enabled = bool(enabled)
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._proc: subprocess.Popen[bytes] | None = None
        self._started = False
        self._unavailable = not sys.platform.startswith("linux")
        self._energy: float = 0.0
        self._baseline: float = 0.08

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        if not self._enabled:
            self.close()

    def _discover_monitor_source(self) -> str:
        try:
            import pulsectl  # type: ignore[import-not-found]

            with pulsectl.Pulse("wuxian-lyric-meter") as pulse:
                default_sink = (pulse.server_info().default_sink_name or "").strip()
                if default_sink:
                    return f"{default_sink}.monitor"
        except Exception:
            pass
        return "@DEFAULT_MONITOR@"

    def _ensure_started(self) -> None:
        if self._started or self._unavailable or not self._enabled:
            return
        with self._lock:
            if self._started or self._unavailable or not self._enabled:
                return
            parec = shutil.which("parec")
            if not parec:
                self._unavailable = True
                return
            self._stop_event.clear()
            self._started = True
            self._thread = threading.Thread(
                target=self._reader_loop,
                args=(parec,),
                name="WuxianLinuxClimaxMeter",
                daemon=True,
            )
            self._thread.start()

    def _reader_loop(self, parec_bin: str) -> None:
        monitor = self._discover_monitor_source()
        cmd = [
            parec_bin,
            "--format=s16le",
            "--rate=16000",
            "--channels=1",
            "--latency-msec=40",
            f"--device={monitor}",
        ]
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            self._unavailable = True
            return

        with self._lock:
            self._proc = proc

        chunk_bytes = 1024  # 512 int16 samples (~32ms at 16kHz)
        try:
            stdout = proc.stdout
            if stdout is None:
                return
            while not self._stop_event.is_set():
                data = stdout.read(chunk_bytes)
                if not data:
                    break
                usable = len(data) - (len(data) % 2)
                if usable < 2:
                    continue
                samples = array.array("h")
                samples.frombytes(data[:usable])
                if sys.byteorder != "little":
                    samples.byteswap()
                sq_sum = 0.0
                for s in samples:
                    sq_sum += s * s
                rms = math.sqrt(sq_sum / len(samples)) / 32768.0
                # Track slow rolling baseline to isolate chorus/climax surges.
                self._baseline = self._baseline * 0.96 + rms * 0.04
                surge = max(0.0, (rms - self._baseline * 1.15) * 4.2)
                level = min(1.0, max(rms * 1.6, surge))
                self._energy = self._energy * 0.65 + level * 0.35
        except Exception:
            pass
        finally:
            self._terminate_proc()
            self._energy = 0.0
            with self._lock:
                self._started = False

    def _terminate_proc(self) -> None:
        with self._lock:
            proc = self._proc
            self._proc = None
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=0.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def sample_energy(self) -> float:
        if not self._enabled or self._unavailable:
            return 0.0
        self._ensure_started()
        return max(0.0, min(1.0, float(self._energy)))

    def close(self) -> None:
        self._stop_event.set()
        self._terminate_proc()
        t = self._thread
        self._thread = None
        if t is not None and t.is_alive():
            t.join(timeout=0.4)
        self._energy = 0.0
        with self._lock:
            self._started = False


__all__ = [
    "LinuxAudioClimaxMeter",
    "LinuxSystemIntegration",
    "parse_os_release",
]
