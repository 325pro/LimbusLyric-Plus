"""Windows system integration: DPAPI secret protection, startup shortcuts, diagnostics, and optional WASAPI meter."""

from __future__ import annotations

import array
import base64
import ctypes
import dataclasses
import math
import os
import platform
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

try:
    import winreg  # type: ignore[import-not-found]
except ImportError:
    winreg = None  # type: ignore[assignment]

from ..logging_util import get_logger
from ..models import DesktopEnvironmentInfo
from ..version import APP_EN_NAME, APP_NAME, APP_VERSION
from .base import AudioClimaxMeter, SystemIntegration

CRYPTPROTECT_UI_FORBIDDEN = 0x1
CREATE_NO_WINDOW = 0x08000000
_WIN_RUN_SUBKEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_WIN_RUN_VALUE_NAMES: tuple[str, ...] = ("WuxianLyric", "LimbusLyric")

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


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.c_uint32),
        ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
    ]


def _bytes_to_blob(data: bytes) -> tuple[_DATA_BLOB, Any]:
    if not data:
        return _DATA_BLOB(0, None), None
    buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    ptr = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))
    return _DATA_BLOB(len(data), ptr), buf


def _windows_version_label() -> str:
    if sys.platform != "win32":
        return "Windows"
    try:
        ver = sys.getwindowsversion()
        build = int(getattr(ver, "build", 0))
        major = int(getattr(ver, "major", 10))
        if major >= 10 and build >= 22000:
            return f"Windows 11 (Build {build})"
        if build > 0:
            return f"Windows {platform.release()} (Build {build})"
    except Exception:
        pass
    rel = platform.release()
    return f"Windows {rel}".strip()


_ENV_INFO_FIELDS = frozenset(f.name for f in dataclasses.fields(DesktopEnvironmentInfo))
_CACHED_WIN_QPA_PLATFORM: str = ""


def _build_env_info(**kwargs: Any) -> DesktopEnvironmentInfo:
    return DesktopEnvironmentInfo(**{k: v for k, v in kwargs.items() if k in _ENV_INFO_FIELDS})


def _detect_windows_qpa_platform() -> str:
    global _CACHED_WIN_QPA_PLATFORM
    if threading.current_thread() is threading.main_thread():
        try:
            from PySide6.QtGui import QGuiApplication

            app = QGuiApplication.instance()
            if app is not None:
                name = str(app.platformName() or "").strip().lower()
                if name:
                    _CACHED_WIN_QPA_PLATFORM = name
                    return name
        except Exception:
            pass
    if _CACHED_WIN_QPA_PLATFORM:
        return _CACHED_WIN_QPA_PLATFORM
    env_qpa = (os.environ.get("QT_QPA_PLATFORM") or "").strip().lower()
    return env_qpa or "windows"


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


class WindowsSystemIntegration(SystemIntegration):
    """Windows OS integration: DPAPI, Startup shortcut, external URL launcher, and diagnostics."""

    def __init__(self) -> None:
        self._crypt32: Any = None
        self._kernel32: Any = None
        self._init_dpapi()

    def _init_dpapi(self) -> None:
        if sys.platform != "win32":
            return
        try:
            from ctypes import wintypes

            crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

            crypt32.CryptProtectData.argtypes = [
                ctypes.POINTER(_DATA_BLOB),
                wintypes.LPCWSTR,
                ctypes.POINTER(_DATA_BLOB),
                ctypes.c_void_p,
                ctypes.c_void_p,
                wintypes.DWORD,
                ctypes.POINTER(_DATA_BLOB),
            ]
            crypt32.CryptProtectData.restype = wintypes.BOOL

            crypt32.CryptUnprotectData.argtypes = [
                ctypes.POINTER(_DATA_BLOB),
                ctypes.POINTER(wintypes.LPWSTR),
                ctypes.POINTER(_DATA_BLOB),
                ctypes.c_void_p,
                ctypes.c_void_p,
                wintypes.DWORD,
                ctypes.POINTER(_DATA_BLOB),
            ]
            crypt32.CryptUnprotectData.restype = wintypes.BOOL

            kernel32.LocalFree.argtypes = [ctypes.c_void_p]
            kernel32.LocalFree.restype = ctypes.c_void_p

            self._crypt32 = crypt32
            self._kernel32 = kernel32
        except Exception as exc:
            get_logger().warning("Windows DPAPI init failed: %s", exc)
            self._crypt32 = None
            self._kernel32 = None

    def environment_info(self) -> DesktopEnvironmentInfo:
        win_label = _windows_version_label()
        return _build_env_info(
            os_name="windows",
            distro_name=win_label,
            session_type="win32",
            desktop_env="Windows",
            qpa_platform=_detect_windows_qpa_platform(),
            layer_shell_capable=False,
            layer_shell_loaded=False,
            layer_shell_lib_loaded=False,
            layer_shell_protocol_active=False,
            gnome_wayland_limited=False,
            notes="Windows 原生 Win32 透明点击穿透与 WDA 防截屏保护已就绪。",
        )

    def open_external_url(self, url: str) -> bool:
        clean = str(url or "").strip()
        if not clean or sys.platform != "win32":
            return False
        parsed = urlparse(clean)
        if parsed.scheme.lower() not in _SAFE_URL_SCHEMES:
            return False
        try:
            os.startfile(clean)  # type: ignore[attr-defined]
            return True
        except OSError as exc:
            get_logger().warning("os.startfile failed for URL: %s", exc)
            return False

    def protect_secret(self, key: str, plaintext: str) -> str:
        if not plaintext or sys.platform != "win32" or self._crypt32 is None or self._kernel32 is None:
            return ""
        raw = plaintext.encode("utf-8")
        entropy_bytes = f"wuxian-lyric:{key}".encode("utf-8")
        in_blob, _in_buf = _bytes_to_blob(raw)
        ent_blob, _ent_buf = _bytes_to_blob(entropy_bytes)
        out_blob = _DATA_BLOB()

        ok = self._crypt32.CryptProtectData(
            ctypes.byref(in_blob),
            f"{APP_EN_NAME}:{key}",
            ctypes.byref(ent_blob),
            None,
            None,
            CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(out_blob),
        )
        if not ok or not out_blob.pbData:
            return ""
        try:
            protected = ctypes.string_at(out_blob.pbData, out_blob.cbData)
            return "dpapi:" + base64.b64encode(protected).decode("ascii")
        finally:
            self._kernel32.LocalFree(ctypes.cast(out_blob.pbData, ctypes.c_void_p))

    def unprotect_secret(self, key: str, stored: str) -> str:
        token = str(stored or "").strip()
        if (
            not token.startswith("dpapi:")
            or sys.platform != "win32"
            or self._crypt32 is None
            or self._kernel32 is None
        ):
            return ""
        try:
            cipher = base64.b64decode(token[6:].encode("ascii"))
        except Exception:
            return ""
        if not cipher:
            return ""

        entropy_bytes = f"wuxian-lyric:{key}".encode("utf-8")
        in_blob, _in_buf = _bytes_to_blob(cipher)
        ent_blob, _ent_buf = _bytes_to_blob(entropy_bytes)
        out_blob = _DATA_BLOB()

        ok = self._crypt32.CryptUnprotectData(
            ctypes.byref(in_blob),
            None,
            ctypes.byref(ent_blob),
            None,
            None,
            CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(out_blob),
        )
        if not ok or not out_blob.pbData:
            return ""
        try:
            plain = ctypes.string_at(out_blob.pbData, out_blob.cbData)
            return plain.decode("utf-8", errors="replace")
        finally:
            self._kernel32.LocalFree(ctypes.cast(out_blob.pbData, ctypes.c_void_p))

    def _startup_dir(self) -> Path:
        appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"

    def _startup_shortcut_path(self) -> Path:
        return self._startup_dir() / f"{APP_EN_NAME}.lnk"

    def _desktop_shortcut_path(self) -> Path:
        return Path.home() / "Desktop" / f"{APP_NAME}.lnk"

    def _find_installed_entry_point(self) -> Path | None:
        """Locate installed `wuxian-lyric.exe` GUI entry point next to sys.executable or on PATH."""
        py_exe = Path(sys.executable).resolve()
        for cand in (
            py_exe.parent / "wuxian-lyric.exe",
            py_exe.parent / "Scripts" / "wuxian-lyric.exe",
        ):
            try:
                if cand.is_file():
                    return cand
            except OSError:
                continue
        for name in ("wuxian-lyric.exe", "wuxian-lyric"):
            found = shutil.which(name)
            if found:
                p = Path(found).resolve()
                if p.is_file():
                    return p
        return None

    def _resolve_target_and_args(self, executable_path: str | None = None) -> tuple[str, str, str]:
        if executable_path and str(executable_path).strip():
            target = str(Path(executable_path).resolve())
            return target, "", str(Path(target).parent)
        if getattr(sys, "frozen", False):
            target = str(Path(sys.executable).resolve())
            return target, "", str(Path(target).parent)

        entry_point = self._find_installed_entry_point()
        if entry_point is not None:
            return str(entry_point), "", str(entry_point.parent)

        py_exe = Path(sys.executable).resolve()
        pythonw = py_exe.with_name("pythonw.exe")
        target = str(pythonw if pythonw.is_file() else py_exe)
        workdir = str(Path(__file__).resolve().parent.parent.parent)
        return target, "-m wuxian_lyric", workdir

    def _create_windows_lnk(
        self,
        shortcut_path: Path,
        target: str,
        arguments: str,
        workdir: str,
    ) -> tuple[bool, str]:
        if sys.platform != "win32":
            return False, "当前非 Windows 系统"
        shortcut_path.parent.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ)
        env["WUXIAN_LNK_PATH"] = str(shortcut_path)
        env["WUXIAN_LNK_TARGET"] = target
        env["WUXIAN_LNK_ARGS"] = arguments
        env["WUXIAN_LNK_WORKDIR"] = workdir
        env["WUXIAN_LNK_DESC"] = f"{APP_NAME} ({APP_EN_NAME})"

        ps_script = (
            "$ws = New-Object -ComObject WScript.Shell; "
            "$sc = $ws.CreateShortcut($env:WUXIAN_LNK_PATH); "
            "$sc.TargetPath = $env:WUXIAN_LNK_TARGET; "
            "if ($env:WUXIAN_LNK_ARGS) { $sc.Arguments = $env:WUXIAN_LNK_ARGS }; "
            "if ($env:WUXIAN_LNK_WORKDIR) { $sc.WorkingDirectory = $env:WUXIAN_LNK_WORKDIR }; "
            "$sc.Description = $env:WUXIAN_LNK_DESC; "
            "$sc.Save()"
        )
        try:
            proc = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-WindowStyle",
                    "Hidden",
                    "-Command",
                    ps_script,
                ],
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                timeout=8.0,
                creationflags=CREATE_NO_WINDOW,
                check=False,
            )
            if proc.returncode == 0 and shortcut_path.is_file():
                return True, ""
            err = proc.stderr.decode("utf-8", errors="replace").strip()
            return False, err or f"PowerShell exited with code {proc.returncode}"
        except Exception as exc:
            return False, str(exc)

    def _has_run_registry_autostart(self) -> bool:
        """Check HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run for WuxianLyric / LimbusLyric."""
        if winreg is None:
            return False
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _WIN_RUN_SUBKEY, 0, winreg.KEY_READ) as key:
                for name in _WIN_RUN_VALUE_NAMES:
                    try:
                        val, _ = winreg.QueryValueEx(key, name)
                        if val is not None and str(val).strip():
                            return True
                    except FileNotFoundError:
                        continue
                    except OSError:
                        continue
        except (FileNotFoundError, OSError):
            return False
        return False

    def _clear_run_registry_autostart(self) -> tuple[bool, list[str], str]:
        """Remove WuxianLyric / LimbusLyric values from HKCU\\...\\Run; missing entries are ignored."""
        if winreg is None:
            return True, [], ""
        removed: list[str] = []
        errors: list[str] = []
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                _WIN_RUN_SUBKEY,
                0,
                winreg.KEY_SET_VALUE,
            ) as key:
                for name in _WIN_RUN_VALUE_NAMES:
                    try:
                        winreg.DeleteValue(key, name)
                        removed.append(name)
                    except FileNotFoundError:
                        continue
                    except OSError as exc:
                        errors.append(f"{name}: {exc}")
        except FileNotFoundError:
            return True, [], ""
        except OSError as exc:
            return False, removed, str(exc)
        return (len(errors) == 0), removed, "; ".join(errors)

    def is_autostart_enabled(self) -> bool:
        return self._startup_shortcut_path().is_file() or self._has_run_registry_autostart()

    def set_autostart(self, enabled: bool, executable_path: str | None = None) -> tuple[bool, str]:
        lnk = self._startup_shortcut_path()
        if enabled:
            target, args, workdir = self._resolve_target_and_args(executable_path)
            arg_tokens = args.split() if args else []
            startup_args = f"{args} --minimized".strip() if "--minimized" not in arg_tokens else args
            ok, err = self._create_windows_lnk(lnk, target, startup_args, workdir)
            if ok:
                reg_ok, _removed, reg_err = self._clear_run_registry_autostart()
                if not reg_ok:
                    if self._has_run_registry_autostart():
                        rb_err = ""
                        try:
                            if lnk.exists():
                                lnk.unlink()
                            if lnk.exists():
                                rb_err = "快捷方式文件仍存在"
                        except OSError as rb_exc:
                            rb_err = str(rb_exc)
                            get_logger().warning("Rollback of startup shortcut failed: %s", rb_exc)
                        if rb_err:
                            get_logger().warning(
                                "Startup .lnk rollback failed (%s) after Run cleanup failure (%s); duplicate launch risk",
                                rb_err,
                                reg_err,
                            )
                            return (
                                False,
                                f"清理旧注册表自启项失败（{reg_err}），且回滚 Startup 快捷方式失败（{rb_err}），"
                                "当前可能存在重复启动风险，请检查任务管理器启动项",
                            )
                        get_logger().warning(
                            "Rolled back Startup .lnk because legacy Run registry cleanup failed: %s",
                            reg_err,
                        )
                        return (
                            False,
                            f"清理旧注册表自启项失败（{reg_err}），已保留原有自启设置以避免开机重复启动",
                        )
                    get_logger().warning(
                        "Startup shortcut enabled with legacy Run registry cleanup warning: %s",
                        reg_err,
                    )
                    return (
                        True,
                        f"已开启 Windows 开机自启动（Startup 快捷方式；旧注册表清理告警：{reg_err}）",
                    )
                return True, "已开启 Windows 开机自启动（Startup 快捷方式）"
            get_logger().warning("Failed creating Windows startup shortcut: %s", err)
            return False, f"设置开机自启动失败：{err}"

        errors: list[str] = []
        try:
            if lnk.exists():
                lnk.unlink()
        except OSError as exc:
            errors.append(str(exc))

        reg_ok, _removed, reg_err = self._clear_run_registry_autostart()
        if not reg_ok and reg_err:
            errors.append(reg_err)

        if errors:
            return False, f"移除开机自启动失败：{'; '.join(errors)}"
        return True, "已关闭 Windows 开机自启动"

    def is_desktop_shortcut_installed(self) -> bool:
        return self._desktop_shortcut_path().is_file()

    def install_desktop_shortcut(self, executable_path: str | None = None) -> tuple[bool, str]:
        lnk = self._desktop_shortcut_path()
        target, args, workdir = self._resolve_target_and_args(executable_path)
        ok, err = self._create_windows_lnk(lnk, target, args, workdir)
        if ok:
            return True, "已创建 Windows 桌面快捷方式"
        return False, f"创建桌面快捷方式失败：{err}"

    def remove_desktop_shortcut(self) -> tuple[bool, str]:
        lnk = self._desktop_shortcut_path()
        try:
            if lnk.exists():
                lnk.unlink()
            return True, "已移除 Windows 桌面快捷方式"
        except OSError as exc:
            return False, f"移除桌面快捷方式失败：{exc}"

    def collect_diagnostics(
        self,
        active_players: list[str] | None = None,
        screen_info: str = "",
    ) -> dict[str, Any]:
        info = self.environment_info()
        distro = info.distro_name or "Windows"
        qpa = str(getattr(info, "qpa_platform", "") or "windows")
        players = [str(p).strip() for p in (active_players or []) if str(p).strip()]
        clean_screen = str(screen_info or "").strip()
        if not clean_screen:
            clean_screen = _query_qt_screen_info()

        return {
            "platform": distro,
            "os": "windows",
            "distro": distro,
            "app_version": APP_VERSION,
            "session_type": info.session_type,
            "desktop_env": info.desktop_env,
            "qpa_platform": qpa,
            "layer_shell": "not_applicable",
            "layer_shell_capable": False,
            "layer_shell_loaded": False,
            "layer_shell_lib_loaded": False,
            "layer_shell_protocol_active": False,
            "gnome_wayland_limited": False,
            "players": players,
            "active_players": list(players),
            "screen": clean_screen,
            "python_version": platform.python_version(),
            "arch": platform.machine(),
        }

    def screenshot_exclude_hint(self) -> str:
        return (
            "Windows 10 (2004+) / Windows 11 原生支持 WDA_EXCLUDEFROMCAPTURE 防截屏保护，"
            "并自动配合前台截屏工具避让检测，无需手动配置。"
        )


class WindowsAudioClimaxMeter(AudioClimaxMeter):
    """Optional WASAPI loopback audio energy meter (gracefully returns 0.0 when pyaudiowpatch is absent)."""

    def __init__(self, *, enabled: bool = True) -> None:
        self._enabled = bool(enabled)
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._started = False
        self._unavailable = sys.platform != "win32"
        self._energy: float = 0.0
        self._baseline: float = 0.08

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        if not self._enabled:
            self.close()

    def _ensure_started(self) -> None:
        if self._started or self._unavailable or not self._enabled:
            return
        with self._lock:
            if self._started or self._unavailable or not self._enabled:
                return
            try:
                import pyaudiowpatch  # type: ignore[import-not-found]
            except Exception:
                self._unavailable = True
                return
            self._stop_event.clear()
            self._started = True
            self._thread = threading.Thread(
                target=self._loopback_worker,
                args=(pyaudiowpatch,),
                name="WuxianWinWASAPIMeter",
                daemon=True,
            )
            self._thread.start()

    def _loopback_worker(self, pyaudio_mod: Any) -> None:
        pa = None
        stream = None
        try:
            pa = pyaudio_mod.PyAudio()
            wasapi_info = pa.get_host_api_info_by_type(pyaudio_mod.paWASAPI)
            default_speakers = pa.get_device_info_by_index(wasapi_info["defaultOutputDevice"])
            if not default_speakers.get("isLoopbackDevice"):
                for loopback in pa.get_loopback_device_info_generator():
                    if default_speakers["name"] in loopback["name"]:
                        default_speakers = loopback
                        break
            channels = max(1, int(default_speakers.get("maxInputChannels", 2)))
            rate = max(8000, int(default_speakers.get("defaultSampleRate", 48000)))
            frames_per_buf = max(256, int(rate * 0.032))
            stream = pa.open(
                format=pyaudio_mod.paInt16,
                channels=channels,
                rate=rate,
                frames_per_buffer=frames_per_buf,
                input=True,
                input_device_index=int(default_speakers["index"]),
            )
            while not self._stop_event.is_set():
                data = stream.read(frames_per_buf, exception_on_overflow=False)
                if not data:
                    continue
                samples = array.array("h")
                samples.frombytes(data[: len(data) - (len(data) % 2)])
                if not samples:
                    continue
                sq_sum = 0.0
                for s in samples:
                    sq_sum += s * s
                rms = math.sqrt(sq_sum / len(samples)) / 32768.0
                self._baseline = self._baseline * 0.96 + rms * 0.04
                surge = max(0.0, (rms - self._baseline * 1.15) * 4.2)
                level = min(1.0, max(rms * 1.6, surge))
                self._energy = self._energy * 0.65 + level * 0.35
        except Exception:
            self._unavailable = True
        finally:
            if stream is not None:
                try:
                    stream.stop_stream()
                    stream.close()
                except Exception:
                    pass
            if pa is not None:
                try:
                    pa.terminate()
                except Exception:
                    pass
            self._energy = 0.0
            with self._lock:
                self._started = False

    def sample_energy(self) -> float:
        if not self._enabled or self._unavailable:
            return 0.0
        self._ensure_started()
        return max(0.0, min(1.0, float(self._energy)))

    def close(self) -> None:
        self._stop_event.set()
        t = self._thread
        self._thread = None
        if t is not None and t.is_alive():
            t.join(timeout=0.5)
        self._energy = 0.0
        with self._lock:
            self._started = False


__all__ = [
    "WindowsAudioClimaxMeter",
    "WindowsSystemIntegration",
]
