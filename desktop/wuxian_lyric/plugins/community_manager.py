"""Pluggable Community Plaza manager with strict zero-background-traffic & security guarantees.

Security & UX invariants:
1. ZERO background network calls when the Community Plugin is not installed.
   ``is_installed()``, ``installed_version()``, and ``status()`` perform strictly local checks.
2. Manifest and package downloads run ONLY on explicit user action, using
   ``request_with_proxy_fallback`` (ProxyError-only direct retry).
3. Pre-extraction verification enforces HTTPS origin (``aiwuxian.cc``), ``min_host`` check,
   <= 20 MiB zip cap, exact constant-time SHA-256 match, and zip-slip / symlink rejection.
4. Atomic installation preserves user ``session.json`` / ``prefs.json`` and rolls back
   cleanly if the newly extracted plugin fails validation or ``install()``.
5. Hot-loads ``community_plugin.py`` into an isolated module namespace after activating the
   PyQt5 -> PySide6 compatibility shim, and supports clean 1-click uninstall.
"""

from __future__ import annotations

import dataclasses
import hashlib
import hmac
import importlib.util
import io
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import threading
import types
import uuid
import webbrowser
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote, urlparse

from ..config import get_plugins_dir
from ..logging_util import get_logger
from ..models import ThemePalette, TrackInfo
from ..network import request_with_proxy_fallback
from ..version import (
    APP_VERSION,
    COMMUNITY_API_BASE,
    COMMUNITY_MANIFEST_URL,
    parse_version_key,
)
from .qt_compat import build_qt_compat_bundle, install_pyqt5_compat_shim

MAX_MANIFEST_BYTES = 64 * 1024  # 64 KiB
MAX_PLUGIN_ZIP_BYTES = 20 * 1024 * 1024  # 20 MiB hard cap
MAX_PLUGIN_UNCOMPRESSED_BYTES = 2 * MAX_PLUGIN_ZIP_BYTES
MAX_PLUGIN_ZIP_ENTRIES = 128

ALLOWED_PLUGIN_ORIGIN_HOST = "aiwuxian.cc"
ALLOWED_PLUGIN_PATH_PREFIX = "/app/plugins/"
ALLOWED_EXTERNAL_SCHEMES = frozenset(("https", "http", "orpheus", "qqmusic", "kugou", "spotify"))

USER_STATE_FILENAMES: tuple[str, ...] = ("session.json", "prefs.json")
SANDBOX_MODULE_NAME = "wuxian_lyric._sandbox.community_plugin"

_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_WIN_RESERVED_RE = re.compile(r"^(?:con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\.|$)", re.IGNORECASE)
_PLATFORM_LABELS = {
    "netease": "网易云音乐",
    "cloudmusic": "网易云音乐",
    "qq": "QQ音乐",
    "qqmusic": "QQ音乐",
    "kugou": "酷狗音乐",
    "kgmusic": "酷狗音乐",
}


class CommunityPluginError(RuntimeError):
    """Raised when community plugin download, verification, installation, or loading fails."""


@dataclass(frozen=True)
class CommunityPluginManifest:
    """Verified remote metadata for the optional Community Plaza plugin."""

    plugin_id: str
    name: str
    version: str
    min_host: str
    url: str
    sha256: str
    size: int
    api_base: str = COMMUNITY_API_BASE
    updated_at: str = ""


@dataclass(frozen=True)
class CommunityPluginStatus:
    """Purely local snapshot of Community Plugin installation & runtime state."""

    installed: bool
    loaded: bool
    version: str
    plugin_dir: Path
    entry_path: Path
    has_session: bool
    last_error: str = ""


@dataclass(frozen=True)
class StagedPluginInstall:
    """Verified, extracted plugin staged in an isolated temp directory ready for GUI-thread commit."""

    manifest: CommunityPluginManifest
    stage_dir: Path
    metadata: dict[str, Any]

    def cleanup(self) -> None:
        """Delete the temporary staging directory if it has not been swapped into place."""
        if self.stage_dir.exists():
            shutil.rmtree(self.stage_dir, ignore_errors=True)


def _validate_official_https_url(url: str, *, required_prefix: str = ALLOWED_PLUGIN_PATH_PREFIX) -> str:
    """Require strict HTTPS URL pinned to ``aiwuxian.cc`` with no traversal or credentials."""
    raw = str(url or "").strip()
    if not raw:
        raise CommunityPluginError("插件下载地址为空")
    parsed = urlparse(raw)
    if parsed.scheme.lower() != "https":
        raise CommunityPluginError(f"仅允许 HTTPS 官方来源，拒绝协议：{parsed.scheme or 'unknown'}")
    host = (parsed.hostname or "").lower()
    if host != ALLOWED_PLUGIN_ORIGIN_HOST:
        raise CommunityPluginError(f"仅允许官方域名 {ALLOWED_PLUGIN_ORIGIN_HOST}，拒绝来源：{host or 'unknown'}")
    if parsed.username or parsed.password:
        raise CommunityPluginError("插件 URL 不允许包含认证信息")
    if parsed.port not in (None, 443):
        raise CommunityPluginError("插件 URL 端口不受信任")
    path = parsed.path or ""
    if not path.startswith(required_prefix) or ".." in path or "\\" in path:
        raise CommunityPluginError("插件 URL 路径不在官方插件目录下")
    return raw


def _validate_api_base(url: str) -> str:
    raw = str(url or "").strip()
    if not raw:
        return COMMUNITY_API_BASE
    try:
        return _validate_official_https_url(raw, required_prefix="/app/api/community")
    except CommunityPluginError:
        return COMMUNITY_API_BASE


def _validate_plugin_metadata(raw: bytes, *, host_version: str = APP_VERSION) -> dict[str, Any]:
    """Parse and validate ``plugin.json`` metadata against host compatibility."""
    try:
        info = json.loads(raw.decode("utf-8-sig"))
    except Exception as exc:
        raise CommunityPluginError(f"plugin.json 解析失败：{exc}") from exc
    if not isinstance(info, dict):
        raise CommunityPluginError("plugin.json 必须是 JSON 对象")
    if info.get("id") != "community":
        raise CommunityPluginError(f"插件 ID 不匹配：{info.get('id')!r}")
    if info.get("entry") != "community_plugin.py":
        raise CommunityPluginError(f"插件入口文件不受支持：{info.get('entry')!r}")
    version = str(info.get("version") or "").strip()
    if parse_version_key(version)[:3] == (0, 0, 0):
        raise CommunityPluginError(f"插件版本号无效：{version!r}")
    min_host = str(info.get("min_host") or "0.0.0").strip()
    if parse_version_key(min_host) > parse_version_key(host_version):
        raise CommunityPluginError(f"请先升级无限歌词至 v{min_host} 或以上版本，再安装此社区插件")
    return info


def _validate_zip_member_path(info: zipfile.ZipInfo) -> str:
    """Reject zip-slip traversals, absolute paths, symlinks, encryption, and reserved files."""
    if info.flag_bits & 0x1:
        raise CommunityPluginError("插件压缩包不允许包含加密条目")

    mode = stat.S_IFMT(info.external_attr >> 16)
    if mode == stat.S_IFLNK:
        raise CommunityPluginError(f"插件压缩包包含非法符号链接：{info.filename}")
    if mode not in (0, stat.S_IFREG, stat.S_IFDIR):
        raise CommunityPluginError(f"插件压缩包包含非法特殊文件：{info.filename}")
    # Windows reparse point / symlink attribute bit (0x400)
    if info.external_attr & 0x400:
        raise CommunityPluginError(f"插件压缩包包含非法重解析点：{info.filename}")

    raw_name = info.filename
    if not raw_name or "\x00" in raw_name or "\\" in raw_name:
        raise CommunityPluginError(f"插件压缩包路径非法：{raw_name!r}")
    if raw_name.startswith("/") or re.match(r"^[A-Za-z]:", raw_name):
        raise CommunityPluginError(f"插件压缩包不允许绝对路径：{raw_name!r}")
    if ":" in raw_name:
        raise CommunityPluginError(f"插件压缩包包含非法 NTFS 流路径：{raw_name!r}")

    parts = [p for p in raw_name.split("/") if p]
    if not parts:
        raise CommunityPluginError("插件压缩包包含空路径")
    for part in parts:
        if part in (".", ".."):
            raise CommunityPluginError(f"插件压缩包包含目录穿越路径：{raw_name!r}")
        if _WIN_RESERVED_RE.match(part):
            raise CommunityPluginError(f"插件压缩包包含保留设备名：{raw_name!r}")

    normalized = "/".join(parts)
    if normalized.casefold() in {n.casefold() for n in USER_STATE_FILENAMES}:
        raise CommunityPluginError(f"插件压缩包不允许覆盖用户状态文件：{normalized}")
    return normalized


def _adapt_track_for_plugin(raw_track: Any) -> dict[str, Any]:
    """Adapt v3 ``TrackInfo`` or legacy ``dict`` into the plugin's expected track dict."""
    if isinstance(raw_track, TrackInfo):
        plat_raw = (raw_track.source_platform or raw_track.player_name or "").strip()
        plat = _PLATFORM_LABELS.get(plat_raw.lower(), plat_raw)
        return {
            "title": raw_track.title,
            "artist": raw_track.artist,
            "album": raw_track.album,
            "platform": plat,
            "player_name": raw_track.player_name,
            "cover_url": raw_track.cover_url,
            "cover_path": raw_track.cover_local_path,
            "cover_pending": bool(raw_track.cover_url and not raw_track.cover_local_path),
        }
    if isinstance(raw_track, dict):
        return dict(raw_track)
    return {}


def _adapt_palette_for_plugin(raw_palette: Any) -> dict[str, str]:
    """Adapt v3 ``ThemePalette`` dataclass or dict to community plugin's QSS palette keys."""
    if isinstance(raw_palette, dict):
        return {str(k): str(v) for k, v in raw_palette.items() if isinstance(v, str)}
    if isinstance(raw_palette, ThemePalette):
        return {
            "bg": raw_palette.bg_primary,
            "surface": raw_palette.bg_surface,
            "field": raw_palette.bg_primary,
            "button": raw_palette.bg_elevated,
            "hover": raw_palette.border,
            "border": raw_palette.border,
            "text": raw_palette.text_primary,
            "muted": raw_palette.text_secondary,
            "faint": raw_palette.text_secondary,
            "accent": raw_palette.accent,
            "rose": raw_palette.lyric_highlight or raw_palette.accent,
            "pressed": raw_palette.accent,
            "ink": raw_palette.bg_primary,
            "light_ink": raw_palette.bg_primary,
            "dark_ink": raw_palette.bg_primary,
            "thumb": raw_palette.border,
            "track": raw_palette.bg_elevated,
            "nebula": raw_palette.bg_surface,
            "vinyl": raw_palette.bg_primary,
            "halo": raw_palette.lyric_glow,
        }
    if dataclasses.is_dataclass(raw_palette):
        return _adapt_palette_for_plugin(dataclasses.asdict(raw_palette))
    return {}


_PLATFORM_LISTEN_URLS = {
    "网易云音乐": "https://music.163.com/#/search/m/?s=",
    "netease": "https://music.163.com/#/search/m/?s=",
    "cloudmusic": "https://music.163.com/#/search/m/?s=",
    "QQ音乐": "https://y.qq.com/n/ryqq/search?w=",
    "qq": "https://y.qq.com/n/ryqq/search?w=",
    "qqmusic": "https://y.qq.com/n/ryqq/search?w=",
    "酷狗音乐": "https://www.kugou.com/yy/html/search.html#searchType=song&searchKeyWord=",
    "kugou": "https://www.kugou.com/yy/html/search.html#searchType=song&searchKeyWord=",
    "kgmusic": "https://www.kugou.com/yy/html/search.html#searchType=song&searchKeyWord=",
    "Spotify": "https://open.spotify.com/search/",
    "spotify": "https://open.spotify.com/search/",
    "Apple Music": "https://music.apple.com/search?term=",
    "apple music": "https://music.apple.com/search?term=",
}


def build_listen_url(title: str, artist: str = "", platform: str = "") -> str:
    """Build a safe HTTPS search URL for a recommended track on the target music platform."""
    query = " ".join(part for part in (str(title or "").strip(), str(artist or "").strip()) if part)
    plat_raw = str(platform or "").strip()
    prefix = (
        _PLATFORM_LISTEN_URLS.get(plat_raw)
        or _PLATFORM_LISTEN_URLS.get(plat_raw.lower())
        or _PLATFORM_LISTEN_URLS["网易云音乐"]
    )
    return prefix + quote(query, safe="")


def _default_open_external_url(url: str) -> bool:
    raw = str(url or "").strip()
    if not raw:
        return False
    scheme = urlparse(raw).scheme.lower()
    if scheme not in ALLOWED_EXTERNAL_SCHEMES:
        return False
    try:
        return bool(webbrowser.open(raw))
    except Exception:
        return False


def _copy_user_state(src_dir: Path, dst_dir: Path) -> None:
    """Preserve user session and preference files across upgrades and rollbacks."""
    for filename in USER_STATE_FILENAMES:
        src = src_dir / filename
        if not src.exists() or src.is_symlink() or not src.is_file():
            continue
        dst = dst_dir / filename
        shutil.copy2(src, dst)
        if os.name != "nt":
            try:
                os.chmod(dst, 0o600)
            except OSError:
                pass


class CommunityPluginManager:
    """Manages optional download, verification, sandboxed hot-loading, and removal of Community Plaza.

    Calling ``__init__``, ``is_installed()``, ``installed_version()``, or ``status()`` NEVER
    triggers any network activity.
    """

    def __init__(
        self,
        *,
        plugin_dir: Path | None = None,
        manifest_url: str = COMMUNITY_MANIFEST_URL,
        host_version: str = APP_VERSION,
        host_callbacks: dict[str, Callable[..., Any]] | None = None,
        qt_bundle_provider: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self.plugin_dir: Path = Path(plugin_dir) if plugin_dir is not None else (get_plugins_dir() / "community")
        self.manifest_url: str = manifest_url
        self.host_version: str = host_version
        self._qt_bundle_provider = qt_bundle_provider or build_qt_compat_bundle
        self._callbacks: dict[str, Callable[..., Any]] = dict(host_callbacks or {})
        self._lock = threading.RLock()
        self._module: types.ModuleType | None = None
        self._loaded_version: str = ""
        self._entry_open_cb: Callable[[], Any] | None = None
        self._last_error: str = ""
        self._log = get_logger()

    # ------------------------------------------------------------------
    # Purely local status queries (ZERO network I/O)
    # ------------------------------------------------------------------
    @property
    def entry_path(self) -> Path:
        return self.plugin_dir / "community_plugin.py"

    @property
    def metadata_path(self) -> Path:
        return self.plugin_dir / "plugin.json"

    @property
    def session_path(self) -> Path:
        return self.plugin_dir / "session.json"

    def is_installed(self) -> bool:
        """Purely local file check. Never performs network calls."""
        entry = self.entry_path
        meta = self.metadata_path
        try:
            if not self.plugin_dir.is_dir() or self.plugin_dir.is_symlink():
                return False
            if entry.is_symlink() or meta.is_symlink():
                return False
            return entry.is_file() and meta.is_file()
        except OSError:
            return False

    def is_loaded(self) -> bool:
        with self._lock:
            return self._module is not None

    def installed_version(self) -> str:
        """Read installed plugin version from local ``plugin.json`` (no network)."""
        if not self.is_installed():
            return ""
        try:
            info = json.loads(self.metadata_path.read_text(encoding="utf-8-sig"))
            return str(info.get("version") or "").strip() if isinstance(info, dict) else ""
        except Exception:
            return ""

    def status(self) -> CommunityPluginStatus:
        """Return purely local installation & load status."""
        with self._lock:
            installed = self.is_installed()
            return CommunityPluginStatus(
                installed=installed,
                loaded=self._module is not None,
                version=self._loaded_version or (self.installed_version() if installed else ""),
                plugin_dir=self.plugin_dir,
                entry_path=self.entry_path,
                has_session=self.session_path.is_file(),
                last_error=self._last_error,
            )

    def configure_host_callbacks(self, **callbacks: Callable[..., Any]) -> None:
        """Register or update host callbacks wired into the sandboxed plugin."""
        with self._lock:
            for k, v in callbacks.items():
                if callable(v):
                    self._callbacks[k] = v

    # ------------------------------------------------------------------
    # Explicit user-triggered manifest & package download
    # ------------------------------------------------------------------
    def _stream_official_bytes(
        self,
        url: str,
        *,
        max_bytes: int,
        timeout: tuple[float, float],
        progress_cb: Callable[[int, int], None] | None = None,
    ) -> bytes:
        validated = _validate_official_https_url(url)
        try:
            resp = request_with_proxy_fallback(
                "GET",
                validated,
                stream=True,
                allow_redirects=False,
                timeout=timeout,
            )
        except Exception as exc:
            raise CommunityPluginError(f"连接官方插件服务器失败：{exc}") from exc

        try:
            if resp.status_code != 200:
                raise CommunityPluginError(f"官方插件下载失败（HTTP {resp.status_code}）")
            cl = resp.headers.get("Content-Length")
            declared_total = int(cl) if cl and cl.isdigit() else 0
            if declared_total > max_bytes:
                raise CommunityPluginError("插件体积超过安全限制")
            buf = bytearray()
            for chunk in resp.iter_content(chunk_size=65536):
                if not chunk:
                    continue
                if len(buf) + len(chunk) > max_bytes:
                    raise CommunityPluginError("插件下载超过 20 MB 大小限制")
                buf.extend(chunk)
                if progress_cb is not None:
                    try:
                        progress_cb(len(buf), declared_total)
                    except Exception:
                        pass
            return bytes(buf)
        finally:
            resp.close()

    def fetch_manifest(self) -> CommunityPluginManifest:
        """Fetch and validate ``community_manifest.json`` (call ONLY on explicit user click)."""
        raw = self._stream_official_bytes(
            self.manifest_url,
            max_bytes=MAX_MANIFEST_BYTES,
            timeout=(5.0, 15.0),
        )
        try:
            data = json.loads(raw.decode("utf-8-sig"))
        except Exception as exc:
            raise CommunityPluginError(f"插件清单 JSON 解析失败：{exc}") from exc
        if not isinstance(data, dict):
            raise CommunityPluginError("插件清单格式无效")
        item = data.get("pc")
        if not isinstance(item, dict):
            raise CommunityPluginError("插件清单缺少桌面端条目")

        version = str(item.get("version") or "").strip()
        min_host = str(item.get("min_host") or "0.0.0").strip()
        sha256 = str(item.get("sha256") or "").strip().lower()
        size = item.get("size")
        url = _validate_official_https_url(str(item.get("url") or ""))

        if parse_version_key(version)[:3] == (0, 0, 0):
            raise CommunityPluginError(f"插件清单版本号无效：{version!r}")
        if parse_version_key(min_host) > parse_version_key(self.host_version):
            raise CommunityPluginError(f"请先升级无限歌词至 v{min_host} 或以上版本，再安装此社区插件")
        if not isinstance(size, int) or isinstance(size, bool) or not (0 < size <= MAX_PLUGIN_ZIP_BYTES):
            raise CommunityPluginError("插件清单大小字段无效或超过 20 MB 限制")
        if not _SHA256_RE.fullmatch(sha256):
            raise CommunityPluginError("插件清单缺少有效的 SHA-256 校验值")

        return CommunityPluginManifest(
            plugin_id=str(data.get("id") or "community"),
            name=str(data.get("name") or "巴士乐友广场"),
            version=version,
            min_host=min_host,
            url=url,
            sha256=sha256,
            size=size,
            api_base=_validate_api_base(str(data.get("apiBase") or COMMUNITY_API_BASE)),
            updated_at=str(data.get("updatedAt") or ""),
        )

    def check_update(self) -> CommunityPluginManifest | None:
        """Explicitly check whether a newer community plugin release is available."""
        manifest = self.fetch_manifest()
        current = self.installed_version()
        if current and parse_version_key(manifest.version) <= parse_version_key(current):
            return None
        return manifest

    def _verify_and_extract_to_stage(
        self,
        zip_bytes: bytes,
        manifest: CommunityPluginManifest,
        stage_dir: Path,
    ) -> dict[str, Any]:
        """Verify size + SHA-256 + zip-slip safety and extract archive into ``stage_dir``."""
        if not (0 < len(zip_bytes) <= MAX_PLUGIN_ZIP_BYTES):
            raise CommunityPluginError("插件压缩包大小超出允许范围")
        if manifest.size > 0 and len(zip_bytes) != manifest.size:
            raise CommunityPluginError(
                f"插件下载大小不符（预期 {manifest.size} 字节，实际 {len(zip_bytes)} 字节）"
            )
        actual_sha = hashlib.sha256(zip_bytes).hexdigest().lower()
        if not hmac.compare_digest(actual_sha, manifest.sha256.lower()):
            raise CommunityPluginError("插件 SHA-256 校验失败，已拒绝安装")

        stage_root = stage_dir.resolve()
        seen_names: set[str] = set()
        total_uncompressed = 0
        extracted_meta: bytes | None = None
        has_entry = False

        try:
            zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
        except zipfile.BadZipFile as exc:
            raise CommunityPluginError(f"插件压缩包已损坏：{exc}") from exc

        with zf:
            entries = zf.infolist()
            if len(entries) > MAX_PLUGIN_ZIP_ENTRIES:
                raise CommunityPluginError("插件压缩包内文件数量超限")

            for zinfo in entries:
                rel_norm = _validate_zip_member_path(zinfo)
                folded = rel_norm.casefold()
                if folded in seen_names:
                    raise CommunityPluginError(f"插件压缩包包含重复路径：{rel_norm}")
                seen_names.add(folded)

                if zinfo.is_dir():
                    target_dir = (stage_root / rel_norm).resolve()
                    if not target_dir.is_relative_to(stage_root):
                        raise CommunityPluginError(f"检测到目录穿越攻击：{rel_norm}")
                    target_dir.mkdir(parents=True, exist_ok=True)
                    continue

                if zinfo.file_size < 0:
                    raise CommunityPluginError(f"插件条目大小无效：{rel_norm}")
                total_uncompressed += zinfo.file_size
                if total_uncompressed > MAX_PLUGIN_UNCOMPRESSED_BYTES:
                    raise CommunityPluginError("插件解压后体积超过安全上限")

                target = (stage_root / rel_norm).resolve()
                if not target.is_relative_to(stage_root):
                    raise CommunityPluginError(f"检测到目录穿越攻击：{rel_norm}")

                content = zf.read(zinfo)
                if len(content) != zinfo.file_size:
                    raise CommunityPluginError(f"插件条目实际大小与头信息不符：{rel_norm}")

                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)

                if rel_norm == "plugin.json":
                    extracted_meta = content
                elif rel_norm == "community_plugin.py":
                    has_entry = True

        if not has_entry or extracted_meta is None:
            raise CommunityPluginError("插件包缺少 community_plugin.py 或 plugin.json")

        metadata = _validate_plugin_metadata(extracted_meta, host_version=self.host_version)
        if str(metadata.get("version") or "").strip() != manifest.version:
            raise CommunityPluginError("插件包内版本号与官方清单不一致")
        return metadata

    # ------------------------------------------------------------------
    # Thread-safe two-phase install / upgrade
    #   Phase 1 (worker thread): stage_download_and_verify / stage_verified_zip
    #     - NEVER holds self._lock during network I/O or extraction
    #     - NEVER calls self.unload() or touches Qt objects / self.plugin_dir
    #   Phase 2 (GUI thread): commit_staged_install
    #     - Unloads old plugin safely on GUI thread, preserves user state,
    #       swaps directory, loads new plugin, and ONLY deletes backup on
    #       load success (restoring backup + reloading old version on failure)
    # ------------------------------------------------------------------
    def _validate_manifest_invariants(self, target_manifest: CommunityPluginManifest) -> None:
        _validate_official_https_url(target_manifest.url)
        if parse_version_key(target_manifest.min_host) > parse_version_key(self.host_version):
            raise CommunityPluginError(
                f"请先升级无限歌词至 v{target_manifest.min_host} 或以上版本，再安装此社区插件"
            )
        if not (0 < target_manifest.size <= MAX_PLUGIN_ZIP_BYTES):
            raise CommunityPluginError("插件大小超出 20 MB 限制")
        if not _SHA256_RE.fullmatch(target_manifest.sha256):
            raise CommunityPluginError("插件 SHA-256 校验值格式无效")

    def stage_verified_zip(
        self,
        zip_bytes: bytes,
        manifest: CommunityPluginManifest,
    ) -> StagedPluginInstall:
        """Worker-thread safe: verify & extract a plugin archive into a unique staging dir.

        Does NOT hold ``self._lock`` and does NOT call ``self.unload()`` or touch ``self.plugin_dir``.
        """
        self._validate_manifest_invariants(manifest)
        parent = self.plugin_dir.parent
        parent.mkdir(parents=True, exist_ok=True)
        stage_dir = Path(tempfile.mkdtemp(prefix=".community_stage_", dir=str(parent)))
        try:
            metadata = self._verify_and_extract_to_stage(zip_bytes, manifest, stage_dir)
            return StagedPluginInstall(
                manifest=manifest,
                stage_dir=stage_dir,
                metadata=metadata,
            )
        except Exception:
            if stage_dir.exists():
                shutil.rmtree(stage_dir, ignore_errors=True)
            raise

    def stage_download_and_verify(
        self,
        manifest: CommunityPluginManifest | None = None,
        progress_cb: Callable[[int, int], None] | None = None,
    ) -> StagedPluginInstall:
        """Phase 1 (worker-thread safe): download, verify origin/size/SHA-256/zip safety, and stage.

        NEVER acquires the GUI-queried mutex during network I/O and NEVER calls ``self.unload()``.
        """
        target_manifest = manifest or self.fetch_manifest()
        self._validate_manifest_invariants(target_manifest)
        zip_bytes = self._stream_official_bytes(
            target_manifest.url,
            max_bytes=MAX_PLUGIN_ZIP_BYTES,
            timeout=(5.0, 25.0),
            progress_cb=progress_cb,
        )
        return self.stage_verified_zip(zip_bytes, target_manifest)

    def commit_staged_install(
        self,
        staged: StagedPluginInstall,
        host_bridge: dict[str, Any] | None = None,
        *,
        auto_load: bool = True,
    ) -> CommunityPluginStatus:
        """Phase 2 (MUST run on GUI thread): unload old plugin, swap staged dir, load, or rollback.

        Backup of the previous plugin directory is deleted ONLY after ``self.load()`` succeeds.
        If loading the new plugin fails, the previous directory is atomically restored and reloaded.
        """
        stage_dir = Path(staged.stage_dir)
        try:
            with self._lock:
                if not stage_dir.is_dir() or stage_dir.is_symlink():
                    raise CommunityPluginError("待提交的插件暂存目录不存在或无效")
                staged_entry = stage_dir / "community_plugin.py"
                staged_meta = stage_dir / "plugin.json"
                if (
                    not staged_entry.is_file()
                    or staged_entry.is_symlink()
                    or not staged_meta.is_file()
                    or staged_meta.is_symlink()
                ):
                    raise CommunityPluginError("暂存插件目录缺少有效入口或元数据文件")

                parent = self.plugin_dir.parent
                parent.mkdir(parents=True, exist_ok=True)
                backup_dir = parent / f".community_backup_{uuid.uuid4().hex[:8]}"
                had_existing = self.plugin_dir.exists()

                # Unload active module strictly on GUI thread before touching disk files.
                self.unload()

                if had_existing:
                    # Copy user state AFTER unload so any state flushed on dialog close is preserved.
                    _copy_user_state(self.plugin_dir, stage_dir)
                    if backup_dir.exists():
                        shutil.rmtree(backup_dir, ignore_errors=True)
                    os.replace(self.plugin_dir, backup_dir)

                try:
                    os.replace(stage_dir, self.plugin_dir)
                except Exception:
                    if had_existing and backup_dir.exists() and not self.plugin_dir.exists():
                        os.replace(backup_dir, self.plugin_dir)
                        try:
                            self.load(host_bridge=host_bridge)
                        except Exception:
                            pass
                    raise

                if auto_load:
                    try:
                        self.load(host_bridge=host_bridge)
                    except Exception as load_exc:
                        self._log.error("Community plugin load failed after commit, rolling back: %s", load_exc)
                        failed_dir = parent / f".community_failed_{uuid.uuid4().hex[:8]}"
                        if self.plugin_dir.exists():
                            os.replace(self.plugin_dir, failed_dir)
                            shutil.rmtree(failed_dir, ignore_errors=True)
                        if had_existing and backup_dir.exists():
                            os.replace(backup_dir, self.plugin_dir)
                            try:
                                self.load(host_bridge=host_bridge)
                            except Exception as rb_exc:
                                self._log.warning("Community plugin rollback reload failed: %s", rb_exc)
                        self._last_error = str(load_exc)
                        raise CommunityPluginError(f"新版本社区插件加载失败，已自动回滚：{load_exc}") from load_exc

                # Delete backup ONLY after new version loaded cleanly (or explicit non-load sync commit).
                if backup_dir.exists():
                    shutil.rmtree(backup_dir, ignore_errors=True)

                self._last_error = ""
                self._log.info("Community plugin v%s committed at %s", staged.manifest.version, self.plugin_dir)
                return self.status()
        finally:
            staged.cleanup()

    def download_and_install(
        self,
        manifest: CommunityPluginManifest | None = None,
        *,
        progress_cb: Callable[[int, int], None] | None = None,
        auto_load: bool = True,
        host_bridge: dict[str, Any] | None = None,
    ) -> CommunityPluginStatus:
        """Synchronous convenience wrapper running phase 1 (stage) then phase 2 (commit)."""
        staged = self.stage_download_and_verify(manifest=manifest, progress_cb=progress_cb)
        return self.commit_staged_install(staged, host_bridge=host_bridge, auto_load=auto_load)

    def install_verified_zip(
        self,
        zip_bytes: bytes,
        manifest: CommunityPluginManifest,
        *,
        auto_load: bool = True,
        host_bridge: dict[str, Any] | None = None,
    ) -> CommunityPluginStatus:
        """Synchronous convenience wrapper staging a zip in memory then committing atomically."""
        staged = self.stage_verified_zip(zip_bytes, manifest)
        return self.commit_staged_install(staged, host_bridge=host_bridge, auto_load=auto_load)

    # ------------------------------------------------------------------
    # Sandboxed hot-load & host callback wiring
    # ------------------------------------------------------------------
    def _build_host_api(self, host_bridge: dict[str, Any] | None = None) -> dict[str, Any]:
        """Construct the full host bridge dict compatible with both v1.3.1 & v3 plugins."""
        if isinstance(host_bridge, dict):
            for key, value in host_bridge.items():
                if callable(value):
                    self._callbacks[key] = value
        qt_bundle = self._qt_bundle_provider()

        def _get_current_track() -> dict[str, Any]:
            fn = self._callbacks.get("get_current_track")
            if not callable(fn):
                return {}
            try:
                return _adapt_track_for_plugin(fn())
            except Exception:
                return {}

        def _get_current_cover_bytes() -> bytes:
            fn = self._callbacks.get("get_current_cover_bytes")
            if not callable(fn):
                return b""
            try:
                raw = fn()
                return bytes(raw) if isinstance(raw, (bytes, bytearray)) else b""
            except Exception:
                return b""

        def _fetch_current_cover(
            title: str = "",
            artist: str = "",
            album: str = "",
            cover_url: str = "",
        ) -> dict[str, Any] | bytes | None:
            fn = self._callbacks.get("fetch_current_cover")
            if callable(fn):
                try:
                    return fn(title=title, artist=artist, album=album, cover_url=cover_url)
                except TypeError:
                    return fn(title, artist)
                except Exception:
                    return None
            raw = _get_current_cover_bytes()
            return {"cover_bytes": raw} if raw else None

        def _is_splayer_connected() -> bool:
            fn = self._callbacks.get("is_splayer_connected")
            if not callable(fn):
                return False
            try:
                return bool(fn())
            except Exception:
                return False

        def _play_playlist_seamless(tracks: list[dict]) -> dict[str, Any]:
            fn = self._callbacks.get("play_playlist_seamless") or self._callbacks.get("play_playlist_in_splayer")
            if callable(fn):
                try:
                    result = fn(tracks[:20])
                    return result if isinstance(result, dict) else {"played": result is True}
                except Exception:
                    pass
            return {"played": False}

        def _play_track_seamless(title: str, artist: str = "", platform: str = "", *,
                                 netease_song_id: str = "", qq_songmid: str = "") -> bool:
            fn = self._callbacks.get("play_track_seamless") or self._callbacks.get("play_in_splayer")
            if not callable(fn):
                return False
            try:
                if netease_song_id or qq_songmid:
                    try:
                        return bool(fn(title, artist, platform, netease_song_id=netease_song_id, qq_songmid=qq_songmid))
                    except TypeError:
                        pass  # Older hosts only accept positional arguments.
                return bool(fn(title, artist, platform))
            except TypeError:
                try:
                    return bool(fn(title, artist))
                except Exception:
                    return False
            except Exception:
                return False

        def _play_track_or_open_browser(
            title: str, artist: str = "", platform: str = ""
        ) -> dict[str, Any]:
            """Play via SPlayer when connected; otherwise (or on SPlayer failure) fall back to browser."""
            if _is_splayer_connected() and _play_track_seamless(title, artist, platform):
                return {"ok": True, "mode": "splayer", "url": ""}
            url = build_listen_url(title, artist, platform)
            opened = _open_external_url(url)
            return {"ok": bool(opened), "mode": "browser", "url": url}

        def _get_active_player() -> str:
            fn = self._callbacks.get("get_active_player")
            if callable(fn):
                try:
                    return str(fn() or "")
                except Exception:
                    return ""
            track = _get_current_track()
            return str(track.get("player_name") or track.get("platform") or "")

        def _get_theme_palette() -> dict[str, str]:
            fn = self._callbacks.get("get_theme_palette")
            if not callable(fn):
                return {}
            try:
                return _adapt_palette_for_plugin(fn())
            except Exception:
                return {}

        def _open_external_url(url: str) -> bool:
            fn = self._callbacks.get("open_external_url")
            if callable(fn):
                try:
                    return bool(fn(url))
                except Exception:
                    return False
            return _default_open_external_url(url)

        def _protect_secret(key: str, plaintext: str) -> str:
            fn = self._callbacks.get("protect_secret")
            if callable(fn):
                return str(fn(key, plaintext))
            return plaintext

        def _unprotect_secret(key: str, stored: str) -> str:
            fn = self._callbacks.get("unprotect_secret")
            if callable(fn):
                return str(fn(key, stored))
            return stored

        def _add_entry_button(open_callback: Callable[[], Any]) -> None:
            self._entry_open_cb = open_callback
            fn = self._callbacks.get("add_entry_button")
            if callable(fn):
                try:
                    fn(open_callback)
                except Exception as exc:
                    self._log.warning("Host add_entry_button callback failed: %s", exc)

        def _remove_entry_button() -> None:
            self._entry_open_cb = None
            fn = self._callbacks.get("remove_entry_button")
            if callable(fn):
                try:
                    fn()
                except Exception as exc:
                    self._log.warning("Host remove_entry_button callback failed: %s", exc)

        api: dict[str, Any] = {
            "qt": qt_bundle,
            "api_base": COMMUNITY_API_BASE,
            "config_dir": str(self.plugin_dir),
            "add_entry_button": _add_entry_button,
            "remove_entry_button": _remove_entry_button,
            "get_current_track": _get_current_track,
            "get_current_cover_bytes": _get_current_cover_bytes,
            "fetch_current_cover": _fetch_current_cover,
            "play_track_seamless": _play_track_seamless,
            "play_playlist_in_splayer": _play_playlist_seamless,
            "play_playlist_seamless": _play_playlist_seamless,
            "play_in_splayer": _play_track_seamless,
            "play_track_or_open_browser": _play_track_or_open_browser,
            "is_splayer_connected": _is_splayer_connected,
            "build_listen_url": build_listen_url,
            "get_active_player": _get_active_player,
            "get_theme_palette": _get_theme_palette,
            "open_external_url": _open_external_url,
            "protect_secret": _protect_secret,
            "unprotect_secret": _unprotect_secret,
        }
        if isinstance(host_bridge, dict):
            for key, value in host_bridge.items():
                if not callable(value) and key != "qt":
                    api[key] = value
        return api

    def load(self, *, host_bridge: dict[str, Any] | None = None) -> types.ModuleType:
        """Hot-load installed ``community_plugin.py`` in a sandboxed module namespace."""
        with self._lock:
            if self._module is not None:
                return self._module
            if not self.is_installed():
                raise CommunityPluginError("尚未安装乐友广场插件")

            entry = self.entry_path
            meta_file = self.metadata_path
            if entry.is_symlink() or meta_file.is_symlink():
                raise CommunityPluginError("插件文件不能是符号链接")
            metadata = _validate_plugin_metadata(meta_file.read_bytes(), host_version=self.host_version)

            # Force PyQt5 -> PySide6 compatibility shim (incl. PyQt5.QtSvg) so sandboxed
            # plugins never mix native PyQt5 C++ objects with host PySide6 painters/QByteArrays.
            install_pyqt5_compat_shim(force=True)

            spec = importlib.util.spec_from_file_location(SANDBOX_MODULE_NAME, str(entry))
            if spec is None or spec.loader is None:
                raise CommunityPluginError("无法为社区插件创建沙箱模块规范")

            module = importlib.util.module_from_spec(spec)
            module.__package__ = "wuxian_lyric._sandbox"
            # Register transiently in sys.modules under isolated sandbox name so dataclasses/inspect work.
            sys.modules[SANDBOX_MODULE_NAME] = module
            try:
                spec.loader.exec_module(module)
                required = ("install", "uninstall", "open_window")
                if not all(callable(getattr(module, name, None)) for name in required):
                    raise CommunityPluginError("社区插件缺少必需的 install / uninstall / open_window 接口")
                host_api = self._build_host_api(host_bridge=host_bridge)
                module.install(host_api)
            except Exception as exc:
                sys.modules.pop(SANDBOX_MODULE_NAME, None)
                self._module = None
                self._loaded_version = ""
                self._entry_open_cb = None
                self._last_error = str(exc)
                if isinstance(exc, CommunityPluginError):
                    raise
                raise CommunityPluginError(f"加载社区插件失败：{exc}") from exc

            self._module = module
            self._loaded_version = str(metadata.get("version") or "")
            self._last_error = ""
            self._log.info("Community plugin v%s loaded into sandbox", self._loaded_version)
            return module

    def open_plaza(self) -> bool:
        """Open the Community Plaza window if installed (never triggers network install)."""
        with self._lock:
            if not self.is_installed():
                return False
            if self._module is None:
                self.load()
            opened = False
            if callable(self._entry_open_cb):
                self._entry_open_cb()
                opened = True
            elif self._module is not None and callable(getattr(self._module, "open_window", None)):
                self._module.open_window()
                opened = True
            if opened and self._module is not None:
                try:
                    from PySide6.QtWidgets import QApplication

                    app = QApplication.instance()
                    app_icon = app.windowIcon() if app is not None else None
                    win_wrap = getattr(self._module, "_window", None)
                    dlg = getattr(win_wrap, "dialog", None)
                    if dlg is not None and app_icon is not None and not app_icon.isNull():
                        dlg.setWindowIcon(app_icon)
                except Exception:
                    pass
            return opened

    def unload(self) -> None:
        """Gracefully tear down the loaded plugin module and detach its sandbox namespace."""
        with self._lock:
            module, self._module = self._module, None
            self._loaded_version = ""
            try:
                if module is not None and callable(getattr(module, "uninstall", None)):
                    module.uninstall()
            except Exception as exc:
                self._log.warning("Community plugin uninstall() raised: %s", exc)
            finally:
                self._entry_open_cb = None
                sys.modules.pop(SANDBOX_MODULE_NAME, None)
                rm_cb = self._callbacks.get("remove_entry_button")
                if callable(rm_cb):
                    try:
                        rm_cb()
                    except Exception:
                        pass

    def uninstall(self, *, preserve_session: bool = False) -> bool:
        """1-click uninstall: unload plugin and remove plugin files cleanly."""
        with self._lock:
            self.unload()
            if not self.plugin_dir.exists():
                return False
            if preserve_session:
                keep = {name.casefold() for name in USER_STATE_FILENAMES}
                for child in list(self.plugin_dir.iterdir()):
                    if child.name.casefold() in keep and child.is_file() and not child.is_symlink():
                        continue
                    if child.is_dir() and not child.is_symlink():
                        shutil.rmtree(child)
                    else:
                        child.unlink(missing_ok=True)
            else:
                try:
                    self.session_path.unlink(missing_ok=True)
                except OSError:
                    pass
                shutil.rmtree(self.plugin_dir)
            self._last_error = ""
            self._log.info("Community plugin uninstalled (preserve_session=%s)", preserve_session)
            return True
