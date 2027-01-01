"""Cross-platform verified application updater for Linux (AppImage atomic replace) & Windows."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import uuid
import webbrowser
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urljoin, urlparse

from ..config import get_data_dir
from ..logging_util import get_logger
from ..network import request_with_proxy_fallback
from ..version import (
    APP_VERSION,
    MICROSOFT_STORE_PRODUCT_ID,
    OFFICIAL_SITE_URL,
    is_newer_version,
    is_prerelease_version,
    preview_manifest_urls as default_preview_urls,
    parse_version_key,
    update_manifest_urls,
)

MAX_MANIFEST_BYTES = 256 * 1024  # 256 KiB
MAX_UPDATE_ARTIFACT_BYTES = 512 * 1024 * 1024  # 512 MiB
DOWNLOAD_CHUNK_SIZE = 256 * 1024
MAX_UPDATE_REDIRECTS = 5
_REDIRECT_STATUS_CODES = frozenset((301, 302, 303, 307, 308))

DEFAULT_ALLOWED_UPDATE_HOSTS: frozenset[str] = frozenset(
    (
        "aiwuxian.cc",
        "github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
    )
)

_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,180}$")

# Compositors implementing zwlr_layer_shell_v1 (aligned with platform/linux_overlay.py)
_LAYER_SHELL_COMPOSITORS: frozenset[str] = frozenset(
    {"KDE", "Hyprland", "Sway", "River", "Labwc", "Niri", "Wayfire"}
)
_DEFAULT_WAYLAND_MIN_GLIBC = "2.38"

# Windows CreateProcess flags (safe constants even on Linux)
_WIN_CREATE_NO_WINDOW = 0x08000000
_WIN_CREATE_NEW_PROCESS_GROUP = 0x00000200


def is_windows_store_msix() -> bool:
    """A size probe reports ERROR_INSUFFICIENT_BUFFER only for a packaged process."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        length = ctypes.c_uint32()
        result = ctypes.windll.kernel32.GetCurrentPackageFullName(ctypes.byref(length), None)
        return result == 122 or (result == 0 and length.value > 0)
    except Exception:
        return False


def open_store_update() -> tuple[bool, str]:
    try:
        os.startfile(f"ms-windows-store://pdp/?productid={MICROSOFT_STORE_PRODUCT_ID}")
    except (AttributeError, OSError):
        return False, "无法打开 Microsoft Store，请在商店的库中检查更新。"
    return True, "已打开 Microsoft Store，请在商店中更新无限歌词。"


class UpdateError(RuntimeError):
    """Raised when update checking, download, verification, or installation fails."""


@dataclass(frozen=True)
class UpdateCandidate:
    """Structured release update candidate parsed from official manifest."""

    version: str
    name: str
    body: str
    download_url: str
    sha256: str
    size: int
    html_url: str
    filename: str = ""
    prerelease: bool = False

    @property
    def has_verified_download(self) -> bool:
        return bool(self.download_url and _SHA256_RE.fullmatch(self.sha256 or ""))


def _compute_file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(DOWNLOAD_CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest().lower()


def verify_file_sha256(path: Path, expected_sha256: str) -> bool:
    """Return True iff the file at ``path`` matches ``expected_sha256`` (constant-time)."""
    expected = str(expected_sha256 or "").strip().lower()
    if not _SHA256_RE.fullmatch(expected):
        return False
    return hmac.compare_digest(_compute_file_sha256(path), expected)


def _validate_https_url(url: str, allowed_hosts: frozenset[str]) -> str:
    raw = str(url or "").strip()
    if not raw:
        raise UpdateError("更新下载地址为空")
    parsed = urlparse(raw)
    if parsed.scheme.lower() != "https":
        raise UpdateError(f"更新地址必须使用 HTTPS，拒绝：{parsed.scheme or 'unknown'}")
    host = (parsed.hostname or "").lower()
    if not host or parsed.username or parsed.password:
        raise UpdateError("更新地址格式不合法")
    if parsed.port not in (None, 443):
        raise UpdateError(f"更新地址端口不受信任：{parsed.port}")
    if allowed_hosts and host not in allowed_hosts:
        raise UpdateError(f"更新地址域名不在可信列表中：{host}")
    return raw


def _parse_dotted_version(raw: str | None) -> tuple[int, ...]:
    nums = [int(part) for part in re.findall(r"\d+", str(raw or ""))[:3]]
    return tuple(nums)


def _detect_host_glibc_version() -> tuple[int, ...]:
    try:
        libc_name, libc_ver = platform.libc_ver()
    except Exception:
        return ()
    if "glibc" not in (libc_name or "").lower():
        return ()
    return _parse_dotted_version(libc_ver)


def _detect_layer_shell_compositor(env: Mapping[str, str]) -> str:
    qpa = (env.get("QT_QPA_PLATFORM") or "").strip().lower()
    if qpa.startswith(("xcb", "x11")):
        return ""
    is_wayland = (
        (env.get("XDG_SESSION_TYPE") or "").strip().lower() == "wayland"
        or bool((env.get("WAYLAND_DISPLAY") or "").strip())
        or qpa.startswith("wayland")
    )
    if not is_wayland:
        return ""
    if env.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return "Hyprland"
    if env.get("SWAYSOCK"):
        return "Sway"
    if env.get("NIRI_SOCKET"):
        return "Niri"
    if env.get("WAYFIRE_CONFIG_FILE"):
        return "Wayfire"
    raw = " ".join(
        env.get(k, "")
        for k in ("XDG_CURRENT_DESKTOP", "XDG_SESSION_DESKTOP", "DESKTOP_SESSION")
    ).lower()
    for token, canonical in (
        ("hyprland", "Hyprland"),
        ("sway", "Sway"),
        ("kde", "KDE"),
        ("plasma", "KDE"),
        ("niri", "Niri"),
        ("river", "River"),
        ("labwc", "Labwc"),
        ("wayfire", "Wayfire"),
    ):
        if token in raw and canonical in _LAYER_SHELL_COMPOSITORS:
            return canonical
    return ""


def _detect_running_layer_shell_lib(env: Mapping[str, str]) -> bool:
    for key in ("WUXIAN_LAYERSHELL_LIB", "WUXIAN_LAYERSHELL_SO"):
        raw = str(env.get(key) or "").strip()
        if raw and Path(raw).is_file():
            return True
    appdir = str(env.get("APPDIR") or "").strip()
    if appdir and (Path(appdir) / "usr" / "lib" / "libwuxian_layershell.so").is_file():
        return True
    try:
        from ..platform.linux_overlay import find_layer_shell_library

        return find_layer_shell_library() is not None
    except Exception:
        return False


def _should_prefer_linux_wayland_variant(
    payload: Mapping[str, Any],
    *,
    env: Mapping[str, str] | None = None,
    glibc_version: str | tuple[int, ...] | None = None,
    has_layer_shell_lib: bool | None = None,
    allowed_hosts: frozenset[str] = DEFAULT_ALLOWED_UPDATE_HOSTS,
) -> bool:
    """Return True iff the native Wayland (layer-shell) AppImage variant should be selected."""
    wl_url = str(payload.get("wayland_download_url") or "").strip()
    wl_sha = str(payload.get("wayland_sha256") or "").strip().lower()
    if not wl_url or not _SHA256_RE.fullmatch(wl_sha):
        return False
    try:
        _validate_https_url(wl_url, allowed_hosts)
    except UpdateError:
        return False

    target_env: Mapping[str, str] = os.environ if env is None else env
    req_variant = (target_env.get("WUXIAN_VARIANT") or "").strip().lower()
    if req_variant in ("universal", "x11", "fallback"):
        return False

    min_glibc = _parse_dotted_version(
        str(payload.get("wayland_min_glibc") or _DEFAULT_WAYLAND_MIN_GLIBC)
    ) or (2, 38)
    if glibc_version is None:
        host_glibc = _detect_host_glibc_version()
    elif isinstance(glibc_version, str):
        host_glibc = _parse_dotted_version(glibc_version)
    else:
        host_glibc = tuple(int(x) for x in glibc_version)

    if not host_glibc or host_glibc < min_glibc:
        return False

    if req_variant == "wayland":
        return True

    if _detect_layer_shell_compositor(target_env):
        return True

    lib_present = (
        _detect_running_layer_shell_lib(target_env)
        if has_layer_shell_lib is None
        else bool(has_layer_shell_lib)
    )
    return lib_present


def _sanitize_download_filename(raw_name: str, download_url: str, version: str) -> str:
    name = os.path.basename(str(raw_name or "").strip())
    if not name:
        name = os.path.basename(urlparse(download_url).path.strip("/"))
    if name and _SAFE_FILENAME_RE.fullmatch(name) and ".." not in name:
        return name
    ext = ".AppImage" if sys.platform.startswith("linux") else ".exe"
    clean_ver = re.sub(r"[^0-9A-Za-z._-]", "", version) or "latest"
    return f"WuxianLyric-v{clean_ver}{ext}"


def _has_linux_fuse2_runtime(
    *,
    fuse_dev: Path | None = None,
    lib_paths: tuple[Path, ...] | None = None,
    check_ldconfig: bool = True,
    stat_fn: Callable[[Path], os.stat_result] | None = None,
    access_fn: Callable[[Path, int], bool] | None = None,
) -> bool:
    """Return True iff Linux FUSE2 runtime (char dev /dev/fuse with R+W + libfuse.so.2) is usable."""
    dev = Path("/dev/fuse") if fuse_dev is None else Path(fuse_dev)
    _stat = os.stat if stat_fn is None else stat_fn
    _access = os.access if access_fn is None else access_fn
    try:
        st = _stat(dev)
        if not stat.S_ISCHR(st.st_mode):
            return False
        if not _access(dev, os.R_OK | os.W_OK):
            return False
    except OSError:
        return False

    candidates = (
        (
            Path("/usr/lib/x86_64-linux-gnu/libfuse.so.2"),
            Path("/usr/lib/aarch64-linux-gnu/libfuse.so.2"),
            Path("/usr/lib64/libfuse.so.2"),
            Path("/usr/lib/libfuse.so.2"),
            Path("/lib/x86_64-linux-gnu/libfuse.so.2"),
            Path("/lib64/libfuse.so.2"),
        )
        if lib_paths is None
        else lib_paths
    )
    for candidate in candidates:
        try:
            if candidate.exists():
                return True
        except OSError:
            continue

    if check_ldconfig:
        ldconfig = shutil.which("ldconfig")
        if ldconfig:
            try:
                proc = subprocess.run(
                    [ldconfig, "-p"],
                    capture_output=True,
                    text=True,
                    timeout=1.5,
                    check=False,
                )
                if proc.returncode == 0 and "libfuse.so.2" in (proc.stdout or ""):
                    return True
            except Exception:
                pass
    return False


def _is_linux_system_package_install(executable: str | Path | None = None) -> bool:
    """Return True when running from a system .deb / .rpm install under /opt/wuxian-lyric."""
    if executable is None:
        if not getattr(sys, "frozen", False):
            return False
        raw_exe = sys.executable
    else:
        raw_exe = str(executable)
    if not raw_exe:
        return False
    norm = os.path.normpath(raw_exe).replace("\\", "/")
    return norm == "/opt/wuxian-lyric" or norm.startswith("/opt/wuxian-lyric/")


def _clean_appimage_relaunch_env(base_env: dict[str, str] | None = None) -> dict[str, str]:
    """Strip stale AppImage/PyInstaller mount variables before spawning a new AppImage.

    On Linux systems lacking FUSE2 (/dev/fuse or libfuse.so.2, e.g. Ubuntu 22.04/24.04),
    sets ``APPIMAGE_EXTRACT_AND_RUN=1`` so the relaunched AppImage always starts cleanly.
    """
    env = dict(os.environ if base_env is None else base_env)
    env["WUXIAN_WAIT_PREVIOUS_INSTANCE"] = "1"
    appdir = env.get("APPDIR", "")
    for key in (
        "APPIMAGE",
        "APPDIR",
        "OWD",
        "ARGV0",
        "_MEIPASS",
        "_MEIPASS2",
        "LD_LIBRARY_PATH_ORIG",
    ):
        env.pop(key, None)

    def _strip_mount_paths(val: str) -> str:
        kept = []
        for entry in val.split(":"):
            if not entry:
                continue
            if appdir and entry.startswith(appdir):
                continue
            if "/tmp/.mount_" in entry:
                continue
            kept.append(entry)
        return ":".join(kept)

    for path_var in ("LD_LIBRARY_PATH", "PATH", "QT_PLUGIN_PATH", "QML2_IMPORT_PATH", "PYTHONPATH"):
        if path_var in env:
            cleaned = _strip_mount_paths(env[path_var])
            if cleaned:
                env[path_var] = cleaned
            elif path_var != "PATH":
                env.pop(path_var, None)

    orig_ld = (base_env or os.environ).get("LD_LIBRARY_PATH_ORIG")
    if orig_ld:
        env["LD_LIBRARY_PATH"] = orig_ld

    if sys.platform.startswith("linux") and not _has_linux_fuse2_runtime():
        env["APPIMAGE_EXTRACT_AND_RUN"] = "1"
    return env


def _detect_writable_windows_install_dir(explicit_dir: str | None = None) -> str:
    """Detect whether the current Windows installation directory supports silent in-place update."""
    candidate_dir = str(explicit_dir or "").strip()
    if not candidate_dir:
        if getattr(sys, "frozen", False):
            candidate_dir = str(Path(sys.executable).resolve().parent)
        else:
            return ""
    target = Path(candidate_dir)
    if not target.is_dir():
        return ""
    probe = target / f".wuxian_update_probe_{os.getpid()}.tmp"
    try:
        probe.write_bytes(b"ok")
        probe.unlink(missing_ok=True)
        return str(target)
    except OSError:
        try:
            probe.unlink(missing_ok=True)
        except OSError:
            pass
        return ""


def _open_containing_folder(path: Path) -> bool:
    folder = path.parent if path.is_file() else path
    try:
        if sys.platform.startswith("linux"):
            subprocess.Popen(
                ["xdg-open", str(folder)],
                start_new_session=True,
                close_fds=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True
        if sys.platform == "win32":
            os.startfile(str(folder))  # type: ignore[attr-defined]
            return True
        return bool(webbrowser.open(folder.as_uri()))
    except Exception:
        return False


class AppUpdater:
    """Cross-platform update checker, SHA-256 verified downloader, and safe applier."""

    def __init__(
        self,
        *,
        manifest_url: str | None = None,
        manifest_urls: tuple[str, ...] | None = None,
        preview_manifest_urls: tuple[str, ...] | None = None,
        updates_dir: Path | None = None,
        current_version: str = APP_VERSION,
        allowed_hosts: frozenset[str] = DEFAULT_ALLOWED_UPDATE_HOSTS,
    ) -> None:
        self.manifest_urls = (manifest_url,) if manifest_url is not None else (
            update_manifest_urls() if manifest_urls is None else tuple(manifest_urls)
        )
        if preview_manifest_urls is None:
            preview_manifest_urls = () if manifest_url is not None else default_preview_urls()
        self.preview_manifest_urls = tuple(preview_manifest_urls)
        if not self.manifest_urls:
            raise UpdateError("未配置更新通道")
        self.manifest_url = self.manifest_urls[0]
        self.updates_dir: Path = Path(updates_dir) if updates_dir is not None else (get_data_dir() / "updates")
        self.current_version: str = current_version
        self.allowed_hosts: frozenset[str] = allowed_hosts
        self._log = get_logger()

    # ------------------------------------------------------------------
    # Hop-by-hop redirect-validated HTTPS GET (no automatic redirects)
    # ------------------------------------------------------------------
    def _request_verified_get(
        self,
        url: str,
        *,
        timeout: tuple[float, float],
        error_prefix: str,
    ) -> Any:
        current_url = _validate_https_url(url, self.allowed_hosts)
        for _ in range(MAX_UPDATE_REDIRECTS + 1):
            try:
                resp = request_with_proxy_fallback(
                    "GET",
                    current_url,
                    timeout=timeout,
                    stream=True,
                    allow_redirects=False,
                )
            except Exception as exc:
                raise UpdateError(f"{error_prefix}：{exc}") from exc

            if resp.status_code in _REDIRECT_STATUS_CODES:
                location = str(resp.headers.get("Location") or "").strip()
                resp.close()
                if not location:
                    raise UpdateError(f"{error_prefix}：服务器返回空重定向地址")
                next_url = urljoin(current_url, location)
                current_url = _validate_https_url(next_url, self.allowed_hosts)
                continue

            if getattr(resp, "url", None):
                try:
                    _validate_https_url(str(resp.url), self.allowed_hosts)
                except Exception:
                    resp.close()
                    raise
            return resp

        raise UpdateError(f"{error_prefix}：重定向次数过多")

    # ------------------------------------------------------------------
    # Manifest check
    # ------------------------------------------------------------------
    def fetch_manifest_json(self, manifest_url: str | None = None) -> dict[str, Any]:
        """Fetch one channel without changing the shared updater's default URL."""
        resp = self._request_verified_get(
            self.manifest_url if manifest_url is None else manifest_url,
            timeout=(5.0, 15.0),
            error_prefix="检查更新失败，无法连接服务器",
        )

        try:
            if resp.status_code != 200:
                raise UpdateError(f"检查更新失败（HTTP {resp.status_code}）")
            buf = bytearray()
            for chunk in resp.iter_content(chunk_size=16384):
                if not chunk:
                    continue
                if len(buf) + len(chunk) > MAX_MANIFEST_BYTES:
                    raise UpdateError("更新清单体积异常")
                buf.extend(chunk)
            parsed = json.loads(buf.decode("utf-8-sig"))
            if not isinstance(parsed, dict):
                raise UpdateError("更新清单格式无效")
            return parsed
        except UpdateError:
            raise
        except Exception as exc:
            raise UpdateError(f"更新清单解析失败：{exc}") from exc
        finally:
            resp.close()

    def parse_candidate(self, payload: dict[str, Any]) -> UpdateCandidate | None:
        """Parse manifest dict into an ``UpdateCandidate`` if strictly newer than current version."""
        raw_version = str(payload.get("version") or payload.get("tag_name") or "").strip().lstrip("vV")
        if not raw_version or not is_newer_version(raw_version, self.current_version):
            return None

        use_wayland = sys.platform.startswith("linux") and _should_prefer_linux_wayland_variant(
            payload,
            allowed_hosts=self.allowed_hosts,
        )

        if use_wayland:
            download_url = str(payload.get("wayland_download_url") or "").strip()
            sha256 = str(payload.get("wayland_sha256") or "").strip().lower()
            raw_size = payload.get("wayland_size", 0)
            raw_filename = str(payload.get("wayland_filename") or "").strip()
        else:
            download_url = str(
                payload.get("download_url")
                or payload.get("appimage_url")
                or payload.get("installer_url")
                or ""
            ).strip()
            sha256 = str(
                payload.get("sha256")
                or payload.get("appimage_sha256")
                or payload.get("installer_sha256")
                or ""
            ).strip().lower()
            raw_size = (
                payload.get("size")
                if payload.get("size") is not None
                else (
                    payload.get("appimage_size")
                    if payload.get("appimage_size") is not None
                    else payload.get("installer_size", 0)
                )
            )
            raw_filename = str(
                payload.get("filename")
                or payload.get("appimage_name")
                or payload.get("installer_name")
                or ""
            ).strip()
        try:
            size = max(0, int(raw_size or 0))
        except (TypeError, ValueError):
            size = 0

        filename = _sanitize_download_filename(raw_filename, download_url, raw_version)
        html_url = str(payload.get("html_url") or payload.get("github_url") or OFFICIAL_SITE_URL).strip()
        name = str(payload.get("name") or f"WuxianLyric v{raw_version}").strip()
        body = str(payload.get("body") or "").strip()

        return UpdateCandidate(
            version=raw_version,
            name=name,
            body=body,
            download_url=download_url,
            sha256=sha256,
            size=size,
            html_url=html_url,
            filename=filename,
            prerelease=bool(payload.get("prerelease")) or is_prerelease_version(raw_version),
        )

    def check_for_updates(self) -> UpdateCandidate | None:
        """A reachable channel with no newer release still counts as a successful check."""
        candidate = None
        errors = []
        for url in self.manifest_urls:
            try:
                payload = self.fetch_manifest_json(url) if len(self.manifest_urls) > 1 else self.fetch_manifest_json()
                version = str(payload.get("version") or payload.get("tag_name") or "")
                if parse_version_key(version)[:3] == (0, 0, 0):
                    raise UpdateError("更新清单缺少有效版本号")
                found = self.parse_candidate(payload)
                if found and found.prerelease and not is_prerelease_version(self.current_version):
                    continue
                if found is not None and (candidate is None or
                                          parse_version_key(found.version) > parse_version_key(candidate.version)):
                    candidate = found
            except Exception as exc:
                errors.append(str(exc))
                self._log.warning("Update channel failed: %s (%s)", url, exc)
        if len(errors) == len(self.manifest_urls):
            raise UpdateError("；".join(errors) or "所有更新通道均不可用")
        if candidate is not None:
            self._log.info("Update available: v%s (current v%s)", candidate.version, self.current_version)
        return candidate

    def check_for_preview_updates(self, *, raise_on_error: bool = False) -> UpdateCandidate | None:
        best = None
        errors = []
        for url in self.preview_manifest_urls:
            try:
                found = self.parse_candidate(self.fetch_manifest_json(url))
                if found and (best is None or parse_version_key(found.version) > parse_version_key(best.version)):
                    best = replace(found, prerelease=True)
            except Exception as exc:
                errors.append(str(exc))
                self._log.warning("Preview channel unavailable: %s (%s)", url, exc)
        if raise_on_error and errors and len(errors) == len(self.preview_manifest_urls):
            raise UpdateError("；".join(errors))
        return best

    # ------------------------------------------------------------------
    # Verified artifact download
    # ------------------------------------------------------------------
    def download_update(
        self,
        candidate: UpdateCandidate,
        *,
        progress_cb: Callable[[int, int], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> Path:
        """Download update artifact with progress reporting and mandatory SHA-256 verification."""
        if is_windows_store_msix():
            raise UpdateError("Microsoft Store 版仅可通过商店更新。")
        url = _validate_https_url(candidate.download_url, self.allowed_hosts)
        expected_sha = str(candidate.sha256 or "").strip().lower()
        if not _SHA256_RE.fullmatch(expected_sha):
            raise UpdateError("更新清单缺少有效的 SHA-256 校验值，已拒绝自动下载")
        if candidate.size > MAX_UPDATE_ARTIFACT_BYTES:
            raise UpdateError("更新包大小超出安全上限")

        # Identically named preview packages must never replace a staged stable installer.
        download_dir = self.updates_dir / "preview" if candidate.prerelease else self.updates_dir
        download_dir.mkdir(parents=True, exist_ok=True)
        filename = _sanitize_download_filename(candidate.filename, url, candidate.version)
        final_path = download_dir / filename

        # Fast-path reuse if an already downloaded file matches exact SHA-256.
        if final_path.is_file() and not final_path.is_symlink():
            if verify_file_sha256(final_path, expected_sha):
                total = final_path.stat().st_size
                if candidate.size <= 0 or total == candidate.size:
                    if progress_cb is not None:
                        try:
                            progress_cb(total, total)
                        except Exception:
                            pass
                    return final_path

        resp = self._request_verified_get(
            url,
            timeout=(8.0, 30.0),
            error_prefix="下载更新包失败",
        )

        part_path: Path | None = None
        try:
            if resp.status_code != 200:
                raise UpdateError(f"下载更新包失败（HTTP {resp.status_code}）")

            cl = resp.headers.get("Content-Length")
            total_bytes = int(cl) if cl and cl.isdigit() else candidate.size
            if total_bytes > MAX_UPDATE_ARTIFACT_BYTES:
                raise UpdateError("更新包大小超出安全上限")

            hasher = hashlib.sha256()
            received = 0
            # Exclusive random temp file prevents symlink redirection / pre-existing file clobbering.
            with tempfile.NamedTemporaryFile(
                mode="wb",
                prefix=f".{filename}.",
                suffix=".part",
                dir=str(download_dir),
                delete=False,
            ) as out_fh:
                part_path = Path(out_fh.name)
                for chunk in resp.iter_content(chunk_size=DOWNLOAD_CHUNK_SIZE):
                    if cancel_check is not None and cancel_check():
                        raise UpdateError("已取消更新下载")
                    if not chunk:
                        continue
                    received += len(chunk)
                    if received > MAX_UPDATE_ARTIFACT_BYTES:
                        raise UpdateError("更新包下载体积超过安全上限")
                    out_fh.write(chunk)
                    hasher.update(chunk)
                    if progress_cb is not None:
                        try:
                            progress_cb(received, total_bytes)
                        except Exception:
                            pass
                out_fh.flush()
                os.fsync(out_fh.fileno())

            if candidate.size > 0 and received != candidate.size:
                raise UpdateError(
                    f"更新包大小校验失败（预期 {candidate.size} 字节，实际 {received} 字节）"
                )
            actual_sha = hasher.hexdigest().lower()
            if not hmac.compare_digest(actual_sha, expected_sha):
                raise UpdateError("更新包 SHA-256 校验失败，文件可能已损坏或被篡改")
            if not verify_file_sha256(part_path, expected_sha):
                raise UpdateError("更新包落盘二次 SHA-256 校验失败")

            os.replace(part_path, final_path)
            part_path = None
            self._log.info("Downloaded & verified update artifact: %s (%d bytes)", final_path.name, received)
            return final_path
        except Exception:
            if part_path is not None:
                part_path.unlink(missing_ok=True)
            raise
        finally:
            resp.close()

    # ------------------------------------------------------------------
    # Platform-specific apply & relaunch
    # ------------------------------------------------------------------
    def can_silent_install(self, install_dir: str | None = None) -> bool:
        if sys.platform == "win32":
            return not is_windows_store_msix() and bool(_detect_writable_windows_install_dir(install_dir))
        if sys.platform.startswith("linux"):
            return not _is_linux_system_package_install() and bool(os.environ.get("APPIMAGE", "").strip())
        return False

    def apply_update(
        self,
        downloaded_path: Path,
        candidate: UpdateCandidate | None = None,
        *,
        install_dir: str | None = None,
        launch_after: bool = True,
        open_url_cb: Callable[[str], bool] | None = None,
    ) -> tuple[bool, str]:
        """Apply a verified update artifact on Linux (AppImage atomic replace) or Windows."""
        if is_windows_store_msix():
            return open_store_update() if launch_after else (False, "商店版由 Microsoft Store 自动更新。")
        artifact = Path(downloaded_path)
        if not artifact.is_file() or artifact.is_symlink():
            raise UpdateError("待安装的更新文件不存在或无效")
        if candidate is not None and candidate.sha256:
            if not verify_file_sha256(artifact, candidate.sha256):
                raise UpdateError("安装前二次 SHA-256 校验失败，已终止更新")

        if sys.platform.startswith("linux"):
            return self._apply_linux_update(artifact, candidate, open_url_cb=open_url_cb, launch_after=launch_after)
        if sys.platform == "win32":
            return self._apply_windows_update(artifact, install_dir=install_dir, launch_after=launch_after)

        if not launch_after:
            return False, "当前平台不支持退出时静默升级"

        _open_containing_folder(artifact)
        return True, f"更新文件已保存至：{artifact}"

    def _apply_linux_update(
        self,
        artifact: Path,
        candidate: UpdateCandidate | None,
        *,
        launch_after: bool = True,
        open_url_cb: Callable[[str], bool] | None = None,
    ) -> tuple[bool, str]:
        # P0-01: Check system package install (/opt/wuxian-lyric) BEFORE reading APPIMAGE!
        # Never allow an inherited APPIMAGE env var to trigger in-place replacement of an unrelated binary.
        if _is_linux_system_package_install():
            if not launch_after:
                return False, "系统安装包需要手动升级"
            if artifact.suffix.lower() == ".appimage":
                try:
                    os.chmod(artifact, 0o755)
                except OSError:
                    pass
            opened = _open_containing_folder(artifact)
            if not opened and candidate is not None and candidate.html_url:
                if callable(open_url_cb):
                    open_url_cb(candidate.html_url)
                else:
                    webbrowser.open(candidate.html_url)
            return (
                True,
                f"当前为系统安装包（.deb / .rpm）环境，已下载并校验新版本：\n{artifact}\n"
                "也可前往官网下载最新 .deb / .rpm 安装包双击覆盖升级。",
            )

        appimage_env = os.environ.get("APPIMAGE", "").strip()
        expected_sha = candidate.sha256 if (candidate is not None and candidate.sha256) else ""
        if appimage_env:
            target = Path(appimage_env)
            if target.exists() and not target.is_dir():
                return self._atomic_replace_appimage(
                    artifact, target, expected_sha256=expected_sha, launch_after=launch_after
                )
        if not launch_after:
            return False, "未找到可静默替换的 AppImage"

        # Not running inside an AppImage: mark executable if AppImage and reveal folder / release page.
        if artifact.suffix.lower() == ".appimage":
            try:
                os.chmod(artifact, 0o755)
            except OSError:
                pass
        opened = _open_containing_folder(artifact)
        if not opened and candidate is not None and candidate.html_url:
            if callable(open_url_cb):
                open_url_cb(candidate.html_url)
            else:
                webbrowser.open(candidate.html_url)
        return True, f"新版本已下载并校验完成（当前非 AppImage 运行环境）：\n{artifact}"

    def _atomic_replace_appimage(
        self,
        verified_artifact: Path,
        running_appimage: Path,
        *,
        expected_sha256: str = "",
        launch_after: bool = True,
    ) -> tuple[bool, str]:
        """Stage via exclusive random temp file, re-verify SHA-256, backup to ``.prev.<ts>``,
        atomically swap, wait for old PID exit before launching new process, and rollback on failure.
        """
        if not verified_artifact.is_file() or verified_artifact.is_symlink():
            raise UpdateError("待替换的 AppImage 文件无效")
        expected_sha = str(expected_sha256 or "").strip().lower()
        if expected_sha:
            if not _SHA256_RE.fullmatch(expected_sha):
                raise UpdateError("AppImage 预期 SHA-256 格式无效")
        else:
            expected_sha = _compute_file_sha256(verified_artifact)

        target = running_appimage.resolve() if running_appimage.is_symlink() else running_appimage
        if not target.exists() or target.is_dir():
            raise UpdateError("当前运行的 AppImage 路径无效，无法执行原地替换")

        staged_path: Path | None = None
        ts = int(time.time())
        backup_path = target.with_name(f"{target.name}.prev.{ts}")
        if backup_path.exists():
            backup_path = target.with_name(f"{target.name}.prev.{ts}.{uuid.uuid4().hex[:6]}")
        moved_to_backup = False

        try:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                prefix=f".{target.name}.stage.",
                suffix=".tmp",
                dir=str(target.parent),
                delete=False,
            ) as dst:
                staged_path = Path(dst.name)
                with verified_artifact.open("rb") as src:
                    shutil.copyfileobj(src, dst, length=DOWNLOAD_CHUNK_SIZE)
                dst.flush()
                os.fsync(dst.fileno())

            if not verify_file_sha256(staged_path, expected_sha):
                raise UpdateError("暂存 AppImage 二次 SHA-256 校验失败，已中止替换")

            os.chmod(staged_path, 0o755)
            # Preserve running AppImage as timestamped backup before atomic swap.
            os.replace(target, backup_path)
            moved_to_backup = True
            os.replace(staged_path, target)
            staged_path = None
        except Exception as exc:
            if staged_path is not None:
                staged_path.unlink(missing_ok=True)
            if moved_to_backup and backup_path.exists() and not target.exists():
                try:
                    os.replace(backup_path, target)
                except OSError:
                    pass
            if isinstance(exc, UpdateError):
                raise
            raise UpdateError(f"原地替换 AppImage 失败（请检查写入权限）：{exc}") from exc

        if not launch_after:
            return True, "AppImage 已原位升级，下次启动时生效。"

        relaunch_env = _clean_appimage_relaunch_env()
        old_pid = os.getpid()
        sh_bin = shutil.which("sh") or "/bin/sh"
        if Path(sh_bin).is_file():
            # Wait up to 30 seconds (300 x 0.1s) for old PID to exit cleanly so local
            # ports (e.g. SPlayer bridge) are released before starting the new AppImage.
            # If old PID is STILL alive after waiting, NEVER launch a duplicate instance:
            # abort relaunch and restore .prev backup cleanly.
            # Keep .prev.* backup in place after launch; the new WuxianApplication removes
            # it via AppUpdater.cleanup_successful_update_backups() ONLY once startup succeeds.
            wait_script = (
                'old_pid="$1"; app_bin="$2"; target_bin="$3"; backup_bin="$4"; '
                'i=0; while [ "$i" -lt 300 ] && kill -0 "$old_pid" 2>/dev/null; do '
                'sleep 0.1 2>/dev/null || sleep 1; i=$((i + 1)); done; '
                'if kill -0 "$old_pid" 2>/dev/null; then '
                'if [ -f "$backup_bin" ]; then '
                'mv -f "$backup_bin" "$target_bin" 2>/dev/null || true; '
                'fi; exit 1; '
                'fi; '
                '"$app_bin" >/dev/null 2>&1 & new_pid=$!; '
                'sleep 1.2 2>/dev/null || sleep 1; '
                'if kill -0 "$new_pid" 2>/dev/null; then '
                'exit 0; '
                'fi; '
                'wait "$new_pid"; rc=$?; '
                'if [ "$rc" -ne 0 ] && [ -f "$backup_bin" ]; then '
                'mv -f "$backup_bin" "$target_bin" 2>/dev/null || true; '
                'fi; exit "$rc"'
            )
            relaunch_cmd = [
                sh_bin,
                "-c",
                wait_script,
                "wuxian-relaunch",
                str(old_pid),
                str(running_appimage),
                str(target),
                str(backup_path),
            ]
        else:
            relaunch_cmd = [str(running_appimage)]

        try:
            subprocess.Popen(
                relaunch_cmd,
                cwd=str(running_appimage.parent),
                env=relaunch_env,
                start_new_session=True,
                close_fds=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception as exc:
            # Roll back immediately if spawning the relaunch helper fails.
            if backup_path.exists():
                try:
                    os.replace(backup_path, target)
                except OSError:
                    pass
            raise UpdateError(f"新版本 AppImage 启动失败，已自动回滚至旧版本：{exc}") from exc

        self._log.info("Atomically replaced AppImage at %s (backup=%s) and scheduled relaunch", target, backup_path.name)
        return True, "AppImage 已原地校验替换，旧进程退出后将自动启动新版本…"

    def cleanup_successful_update_backups(self, appimage_path: Path | str | None = None) -> int:
        """Remove ``.prev.<ts>`` sibling backups ONLY after the newly launched AppImage finishes init."""
        # P0-01: System .deb/.rpm installs under /opt/wuxian-lyric must NEVER clean external AppImage backups.
        if _is_linux_system_package_install():
            return 0
        raw = str(appimage_path or os.environ.get("APPIMAGE", "")).strip()
        if not raw:
            return 0
        running = Path(raw)
        try:
            target = running.resolve() if running.is_symlink() else running
        except OSError:
            return 0
        if not target.is_file() or not target.parent.is_dir():
            return 0

        pattern = re.compile(rf"^{re.escape(target.name)}\.prev\.\d+(?:\.[0-9a-zA-Z]+)?$")
        removed = 0
        try:
            entries = list(target.parent.iterdir())
        except OSError:
            return 0
        for entry in entries:
            if not pattern.fullmatch(entry.name):
                continue
            try:
                if entry.is_symlink() or not entry.is_file():
                    continue
                entry.unlink(missing_ok=True)
                removed += 1
            except OSError as exc:
                self._log.warning("Failed to remove old update backup %s: %s", entry.name, exc)
        if removed:
            self._log.info("Cleaned up %d previous AppImage update backup(s) for %s", removed, target.name)
        return removed

    def _apply_windows_update(
        self,
        installer_path: Path,
        *,
        install_dir: str | None = None,
        launch_after: bool = True,
    ) -> tuple[bool, str]:
        if is_windows_store_msix():
            return open_store_update() if launch_after else (False, "商店版由 Microsoft Store 自动更新。")
        if installer_path.suffix.lower() != ".exe":
            raise UpdateError("Windows 自动更新仅支持 .exe 官方安装程序")

        target_dir = _detect_writable_windows_install_dir(install_dir)
        if target_dir:
            cmd = [
                str(installer_path),
                "/SILENT",
                "/SUPPRESSMSGBOXES",
                "/NORESTART",
                "/CLOSEAPPLICATIONS",
                f"/DIR={target_dir}",
                f"/LIMBUSAUTOUPDATE={'1' if launch_after else '0'}",
            ]
            msg = "已启动静默覆盖更新，安装后将自动重启无限歌词…" if launch_after else "已启动退出时静默升级。"
        elif not launch_after:
            # Permissions may have changed since can_silent_install(). Never open a wizard on exit.
            return False, "安装目录不可写，已跳过退出时升级。"
        else:
            cmd = [str(installer_path)]
            if install_dir:
                cmd.append(f"/DIR={install_dir}")
            elif getattr(sys, "frozen", False):
                cmd.append(f"/DIR={Path(sys.executable).resolve().parent}")
            msg = "安装向导已启动，请按提示确认安装位置，无限歌词即将退出…"

        creation_flags = _WIN_CREATE_NO_WINDOW | _WIN_CREATE_NEW_PROCESS_GROUP
        try:
            subprocess.Popen(
                cmd,
                cwd=str(installer_path.parent),
                close_fds=True,
                creationflags=creation_flags,
            )
        except Exception as exc:
            raise UpdateError(f"启动 Windows 更新安装器失败：{exc}") from exc

        self._log.info("Launched verified Windows updater: %s (silent=%s)", installer_path.name, bool(target_dir))
        return True, msg
