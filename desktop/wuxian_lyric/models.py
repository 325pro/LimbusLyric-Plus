"""Core domain models shared across engines, overlays, platform adapters, and UI."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Literal

OverlayModeId = Literal["teleprompter", "desktop_bar", "dynamic_island"]
BilingualDisplayMode = Literal["bilingual", "original", "translation"]

ALL_OVERLAY_MODES: tuple[OverlayModeId, ...] = ("teleprompter", "desktop_bar", "dynamic_island")
ALL_BILINGUAL_MODES: tuple[BilingualDisplayMode, ...] = ("bilingual", "original", "translation")


class EntranceStyle(str, Enum):
    SMART = "smart"
    SOFT = "soft"
    TYPEWRITER = "typewriter"
    RISE = "rise"
    SLIDE = "slide"
    BOUNCE = "bounce"
    TOKEN = "token"
    RANDOM = "random"

    @property
    def label(self) -> str:
        return {
            "smart": "智能平滑",
            "soft": "柔和淡入",
            "typewriter": "打字机",
            "rise": "轻轻上浮",
            "slide": "侧滑淡入",
            "bounce": "轻弹入场",
            "token": "整句齐出",
            "random": "随机入场",
        }[self.value]


class ExitStyle(str, Enum):
    FADE = "fade"
    PER_CHAR = "per_char"
    WIPE_LTR = "wipe_ltr"
    WIPE_RTL = "wipe_rtl"
    SHRINK = "shrink"
    HOP_DROP = "hop_drop"
    SOFT_DRIFT = "soft_drift"
    BLUR_DECAY = "blur_decay"
    INSTANT = "instant"
    RANDOM = "random"

    @property
    def label(self) -> str:
        return {
            "fade": "整行淡出",
            "per_char": "逐字消失",
            "wipe_ltr": "从左到右",
            "wipe_rtl": "从右到左",
            "shrink": "快速收缩",
            "hop_drop": "轻跃下坠",
            "soft_drift": "柔和下沉",
            "blur_decay": "渐进失焦",
            "instant": "直接消失",
            "random": "随机退场",
        }[self.value]


class DisplayAreaAnchor(str, Enum):
    TOP = "top"
    CENTER = "center"
    BOTTOM = "bottom"
    CUSTOM = "custom"

    @property
    def label(self) -> str:
        return {
            "top": "顶部区域",
            "center": "居中区域",
            "bottom": "底部区域",
            "custom": "自定义范围",
        }[self.value]

    @property
    def short_label(self) -> str:
        return {"top": "顶部", "center": "居中", "bottom": "底部", "custom": "自定义"}[self.value]


@dataclass(frozen=True)
class DisplayAreaConfig:
    anchor: DisplayAreaAnchor = DisplayAreaAnchor.CENTER
    percent: int = 100
    left: float = 0.0
    top: float = 0.0
    right: float = 1.0
    bottom: float = 1.0


@dataclass(frozen=True)
class TrackInfo:
    title: str = ""
    artist: str = ""
    album: str = ""
    duration_ms: int = 0
    player_name: str = ""
    player_id: str = ""
    source_platform: str = ""  # netease / qq / kugou / splayer / spotify / mpris / smtc
    track_id: str = ""
    cover_url: str = ""
    cover_local_path: str = ""
    local_audio_path: str = ""

    @property
    def identity_key(self) -> str:
        t = " ".join(self.title.lower().split())
        a = " ".join(self.artist.lower().split())
        if self.source_platform and self.track_id:
            return f"{self.source_platform}:{self.track_id}|{t}|{a}"
        return f"{t}|{a}|{self.duration_ms // 2000}"

    @property
    def is_valid(self) -> bool:
        return bool(self.title.strip())


@dataclass(frozen=True)
class LyricWord:
    start_ms: int
    end_ms: int
    text: str


@dataclass(frozen=True)
class LyricLine:
    start_ms: int
    end_ms: int
    text: str
    translation: str = ""
    romanization: str = ""
    words: tuple[LyricWord, ...] = ()
    is_background: bool = False


@dataclass
class ParsedLyric:
    lines: list[LyricLine] = field(default_factory=list)
    provider: str = ""
    translation_provider: str = ""
    is_word_by_word: bool = False
    is_instrumental: bool = False
    has_translation: bool = False
    body_sha256: str = ""
    raw_lrc: str = ""
    source_track_id: str = ""


@dataclass(frozen=True)
class PlaybackSnapshot:
    track: TrackInfo = field(default_factory=TrackInfo)
    position_ms: int = 0
    is_playing: bool = False
    playback_rate: float = 1.0
    sampled_monotonic: float = 0.0
    super_mode: bool = False
    source_backend: str = "idle"  # splayer / mpris / gsmtc / idle


@dataclass(frozen=True)
class ActiveLyricFrame:
    """Immutable per-mode render frame delivered cleanly to each overlay surface."""

    mode: OverlayModeId
    track: TrackInfo
    position_ms: int
    is_playing: bool
    paused_hidden: bool
    line_index: int
    current_line: LyricLine | None
    next_line: LyricLine | None
    primary_text: str
    secondary_text: str
    words: tuple[LyricWord, ...]
    word_progress: float  # 0.0 .. 1.0 within current line
    bilingual_mode: BilingualDisplayMode
    climax_energy: float = 0.0  # 0.0 .. 1.0 optional audio surge
    cover_bytes: bytes = b""
    lyric_revision: int = 0
    lyric_position_ms: int = 0
    seek_detected: bool = False


@dataclass(frozen=True)
class ThemePalette:
    id: str
    name: str
    bg_primary: str
    bg_surface: str
    bg_elevated: str
    border: str
    accent: str
    accent_soft: str
    text_primary: str
    text_secondary: str
    lyric_primary: str
    lyric_secondary: str
    lyric_highlight: str
    lyric_glow: str


@dataclass(frozen=True)
class DesktopEnvironmentInfo:
    os_name: str  # linux / windows / darwin
    distro_name: str = ""
    session_type: str = ""  # wayland / x11 / win32
    desktop_env: str = ""  # KDE / Hyprland / Sway / GNOME / XFCE / Windows
    layer_shell_capable: bool = False
    layer_shell_loaded: bool = False
    gnome_wayland_limited: bool = False
    notes: str = ""
    qpa_platform: str = ""
    layer_shell_lib_loaded: bool = False
    layer_shell_protocol_active: bool = False
    layer_shell_load_error: str = ""
