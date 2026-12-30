"""Abstract platform interfaces isolating Linux (X11/Wayland/MPRIS2) and Windows (Win32/GSMTC)."""

from __future__ import annotations

from abc import ABC, abstractmethod
import re
from typing import Any
from urllib.parse import unquote, urlparse

from ..models import DesktopEnvironmentInfo, PlaybackSnapshot, ThemePalette

VIDEO_OR_CHAT_APP_TOKENS: frozenset[str] = frozenset(
    {
        "potplayer",
        "vlc",
        "mpv",
        "bilibili",
        "bili",
        "iqiyi",
        "qiyi",
        "youku",
        "tencentvideo",
        "qqlive",
        "douyin",
        "tiktok",
        "kuaishou",
        "huya",
        "douyu",
        "twitch",
        "netflix",
        "primevideo",
        "disney",
        "zunevideo",
        "windows.media.video",
        "movies",
        "films",
        "mpc-hc",
        "mpc-be",
        "mpc64",
        "kmplayer",
        "gom",
        "iina",
        "kodi",
        "plex",
        "jellyfin",
        "emby",
        "totem",
        "celluloid",
        "haruna",
        "dragon",
        "smplayer",
        "parole",
        "clapper",
        "showtime",
        "obs",
        "handbrake",
        "premiere",
        "davinci",
        "jianying",
        "capcut",
        "wechat",
        "weixin",
        "qq.exe",
        "tim.exe",
        "com.qq.im",
        "tencent-qq",
        "linuxqq",
        "qqnt",
        "telegram",
        "discord",
        "dingtalk",
        "feishu",
        "lark",
        "zoom",
        "teams",
        "movie",
        "videoplayer",
    }
)

BROWSER_APP_TOKENS: frozenset[str] = frozenset(
    {
        "msedge",
        "edge",
        "chrome",
        "chromium",
        "firefox",
        "librewolf",
        "waterfox",
        "zen",
        "brave",
        "opera",
        "vivaldi",
        "safari",
        "arc",
        "360se",
        "360chrome",
        "qqbrowser",
        "sogouexplorer",
        "ucbrowser",
        "maxthon",
        "quark",
        "yandex",
        "thorium",
        "floorp",
    }
)

PLAYER_MATCH_ALIASES: dict[str, tuple[str, ...]] = {
    "splayer": ("splayer",),
    "netease": ("cloudmusic", "netease", "orpheus", "yesplaymusic", "musicfox"),
    "qq": ("qqmusic", "tencent.qqmusic"),
    "kugou": ("kgmusic", "kugou"),
    "spotify": ("spotify",),
}

_BOUNDARY_EXACT_TOKENS = frozenset({"arc", "zen"})
_BOUNDARY_PREFIX_TOKENS = frozenset({"vlc", "mpv", "gom", "obs"})
_VIDEO_FILE_EXTENSIONS: tuple[str, ...] = (
    ".mp4",
    ".mkv",
    ".webm",
    ".avi",
    ".mov",
    ".flv",
    ".m4v",
    ".ts",
    ".wmv",
    ".rmvb",
    ".mpg",
    ".mpeg",
    ".3gp",
    ".ogv",
)
_VIDEO_URL_PATTERNS: tuple[str, ...] = (
    "bilibili.com/video",
    "bilibili.com/bangumi",
    "bilibili.com/cheese",
    "live.bilibili.com/",
    "youtu.be/",
    "douyin.com/",
    "tiktok.com/",
    "iqiyi.com/",
    "youku.com/",
    "v.qq.com/",
    "twitch.tv/",
    "kuaishou.com/",
    "huya.com/",
    "douyu.com/",
    "netflix.com/watch",
    "nicovideo.jp/watch",
)


def _token_matches_haystack(token: str, haystack: str) -> bool:
    if token in _BOUNDARY_EXACT_TOKENS:
        return bool(re.search(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])", haystack))
    if token in _BOUNDARY_PREFIX_TOKENS:
        return bool(re.search(rf"(?<![a-z]){re.escape(token)}", haystack))
    if token == "edge":
        return "microsoftedge" in haystack or bool(re.search(r"(?<![a-z])edge", haystack))
    return token in haystack


_QQ_MUSIC_SAFE_TOKENS: tuple[str, ...] = ("qqmusic", "qq音乐", "qq music", "tencent.qqmusic")


def _is_qq_or_tim_chat_app(haystack: str) -> bool:
    """Detect QQ / TIM chat clients across Windows & Linux without false-positives on QQ Music."""
    if any(tok in haystack for tok in _QQ_MUSIC_SAFE_TOKENS):
        return False
    if re.search(r"(?<![a-z0-9])(qq|tim)(?![a-z0-9])", haystack):
        return True
    return False


def is_video_or_chat_app(identifier: str, friendly_name: str = "") -> bool:
    """Return True if an AUMID / MPRIS bus name / display name belongs to a video or chat app."""
    haystack = f"{identifier or ''} {friendly_name or ''}".strip().lower()
    if not haystack:
        return False
    if _is_qq_or_tim_chat_app(haystack):
        return True
    return any(_token_matches_haystack(tok, haystack) for tok in VIDEO_OR_CHAT_APP_TOKENS)


def is_browser_app(identifier: str, friendly_name: str = "") -> bool:
    """Return True if an AUMID / MPRIS bus name / display name belongs to a web browser."""
    haystack = f"{identifier or ''} {friendly_name or ''}".strip().lower()
    if not haystack:
        return False
    return any(_token_matches_haystack(tok, haystack) for tok in BROWSER_APP_TOKENS)


def is_video_media_url(url: str) -> bool:
    """Return True if a media URI / path points to a video file or video-only web page."""
    raw = str(url or "").strip()
    if not raw:
        return False
    low = raw.lower()
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower()
    path_low = unquote(parsed.path or raw).strip().lower()
    if any(path_low.endswith(ext) for ext in _VIDEO_FILE_EXTENSIONS):
        return True
    if "youtube.com/watch" in low or "youtube.com/shorts" in low:
        if not host.startswith("music.youtube."):
            return True
    return any(pat in low for pat in _VIDEO_URL_PATTERNS)


def session_matches_player_filter(
    selected_player: str,
    *,
    identifier: str,
    friendly_name: str = "",
    source_platform: str = "",
    is_browser: bool = False,
    is_video_playback: bool = False,
    media_url: str = "",
) -> bool:
    """Strict cross-platform player binding & video/browser gate for GSMTC and MPRIS2 sessions."""
    sel = str(selected_player or "generic_music").strip().lower() or "generic_music"

    if sel == "web_bridge":
        return False

    # Never pop lyrics for video/image playback or video media URLs under ANY selection.
    if is_video_playback or is_video_media_url(media_url):
        return False

    # SPlayer-Next is handled exclusively by SPlayerBridge, never hijacked by GSMTC/MPRIS.
    if sel == "splayer":
        return False

    id_low = str(identifier or "").lower()
    fn_low = str(friendly_name or "").lower()
    sp_low = str(source_platform or "").strip().lower()
    browser_session = bool(is_browser) or is_browser_app(identifier, friendly_name)
    video_or_chat = is_video_or_chat_app(identifier, friendly_name)

    if sel in PLAYER_MATCH_ALIASES:
        if browser_session or video_or_chat:
            return False
        if sp_low == sel:
            return True
        return any(alias in id_low or alias in fn_low for alias in PLAYER_MATCH_ALIASES[sel])

    if sel.startswith("custom:"):
        if video_or_chat:
            return False
        target = sel[7:].strip()
        if not target:
            return False
        return target in id_low or target in fn_low

    if sel == "generic_all":
        return not video_or_chat

    # Default: generic_music (or unrecognized value) — music apps only, block all browsers & video/chat apps.
    return not (browser_session or video_or_chat)


class MediaTracker(ABC):
    """Polls or listens to system media sessions (Linux MPRIS2 / Windows GSMTC)."""

    def set_player_filter(self, selected_player: str = "generic_music") -> None:
        """Configure strict active player binding / video-browser filter."""
        del selected_player

    @abstractmethod
    def poll_snapshot(self) -> PlaybackSnapshot | None:
        """Return current system playback snapshot, or None when idle."""

    def list_players(self) -> list[str]:
        return []

    def send_command(self, command: str) -> bool:
        """Send 'play_pause', 'next', 'previous' to active media player."""
        return False

    def open_track_uri(self, uri: str, platform_hint: str = "") -> bool:
        return False

    def close(self) -> None:
        pass


class OverlayWindowHelper(ABC):
    """Applies OS-specific transparent, topmost, click-through, and capture-exclude flags."""

    @abstractmethod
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
        """Configure native window attributes before or after show()."""

    @abstractmethod
    def set_click_through(self, widget: Any, enabled: bool) -> None:
        """Dynamically toggle mouse pass-through (used by Desktop Bar lock/unlock)."""

    def ensure_topmost(self, widget: Any, *, force: bool = False) -> bool:
        """Restore native overlay stacking if supported and necessary."""
        return False

    def set_exclude_from_capture(self, widget: Any, enabled: bool) -> None:
        """Exclude window from screenshots/screen capture where supported."""

    def apply_wayland_margins(
        self,
        widget: Any,
        top: int = 0,
        right: int = 0,
        bottom: int = 0,
        left: int = 0,
    ) -> bool:
        """Position a Wayland layer-shell surface via margins; graceful no-op otherwise."""
        del widget, top, right, bottom, left
        return False

    def apply_window_theme_frame(self, widget: Any, palette: ThemePalette) -> None:
        """Apply themed OS titlebar / border colors (e.g., Windows 11 DWM)."""

    def is_screenshot_tool_active(self) -> bool:
        """Best-effort check whether a screenshot tool is actively capturing."""
        return False

    def is_tiling_wm(self) -> bool:
        """Return True when running inside an X11 tiling window manager (e.g., i3, bspwm, dwm)."""
        return False

    def is_x11_compositor_active(self) -> bool | None:
        """Return True/False for X11 compositor presence (e.g. picom), or None when not on X11."""
        return None


class SystemIntegration(ABC):
    """OS-level lazy UX helpers: desktop shortcuts, autostart, URLs, credentials, diagnostics."""

    @abstractmethod
    def environment_info(self) -> DesktopEnvironmentInfo:
        """Return detected OS, distro, display server, DE, and layer-shell capability."""

    @abstractmethod
    def open_external_url(self, url: str) -> bool:
        """Open URL or URI scheme with system default handler."""

    @abstractmethod
    def protect_secret(self, key: str, plaintext: str) -> str:
        """Encrypt or securely store a credential token; return opaque stored string."""

    @abstractmethod
    def unprotect_secret(self, key: str, stored: str) -> str:
        """Recover stored credential token."""

    @abstractmethod
    def collect_diagnostics(
        self,
        active_players: list[str] | None = None,
        screen_info: str = "",
    ) -> dict[str, Any]:
        """Collect non-PII hardware/OS/DE/player diagnostics for built-in feedback.

        Must be safe to call off the Qt GUI thread; pass pre-captured ``screen_info``
        when invoking from a worker thread.
        """

    def is_desktop_shortcut_installed(self) -> bool:
        return False

    def install_desktop_shortcut(self, executable_path: str | None = None) -> tuple[bool, str]:
        return False, "当前系统暂不支持此操作"

    def remove_desktop_shortcut(self) -> tuple[bool, str]:
        return False, "当前系统暂不支持此操作"

    def is_autostart_enabled(self) -> bool:
        return False

    def set_autostart(self, enabled: bool, executable_path: str | None = None) -> tuple[bool, str]:
        return False, "当前系统暂不支持此操作"

    def screenshot_exclude_hint(self) -> str:
        return ""

    def is_tiling_wm(self) -> bool:
        """Return True when running inside an X11 tiling window manager (e.g., i3, bspwm, dwm)."""
        return False

    def is_x11_compositor_active(self) -> bool | None:
        """Return True/False for X11 compositor presence (e.g. picom), or None when not on X11."""
        return None

    def wm_config_hint(self) -> str:
        """Return optional copy-ready window-manager/compositor snippet (e.g. i3wm + picom)."""
        return ""


class AudioClimaxMeter(ABC):
    """Optional real-time audio surge detector (0.0..1.0) for climax lyric shake/boost."""

    def sample_energy(self) -> float:
        return 0.0

    def close(self) -> None:
        pass
