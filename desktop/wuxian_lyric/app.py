"""Main runtime controller and CLI entry point for WuxianLyric (无限歌词) v3.0.0."""

from __future__ import annotations

import argparse
import colorsys
import inspect
import os
import queue
import random
import shutil
import signal
import sys
import threading
import time
from collections import OrderedDict
from dataclasses import replace
from pathlib import Path
from typing import Any

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontDatabase, QImage, QLinearGradient, QPainter, QPixmap, QPixmapCache
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from .config import ConfigManager, get_config_dir, normalize_player_and_mode_settings
from . import gpu_accel
from .core import (
    LyricProviderEngine,
    PlaybackClockEngine,
    SPlayerBridge,
    WebCompanionBridge,
    export_splayer_plugins,
    export_web_extension,
    export_web_userscript,
    fetch_fallback_cover_url,
    find_local_lyrics,
    load_local_lyrics,
    parse_lyric,
    restore_online_lyrics,
    save_local_lyrics,
    serialize_parsed_lyric_to_lrc,
    sync_splayer_plugins,
    to_lrc,
    writeback_splayer_lyrics,
)
from .core.playback_clock import filter_lyric_document_for_intro_mode
from .lyric_text import _NON_SCALABLE_FONT_FAMILIES, _is_non_scalable_font_family
from .logging_util import DailyLogManager, get_logger
from .models import (
    ALL_OVERLAY_MODES,
    ActiveLyricFrame,
    LyricLine,
    LyricWord,
    OverlayModeId,
    ParsedLyric,
    PlaybackSnapshot,
    ThemePalette,
    TrackInfo,
)
from .network import fetch_remote_cover_bytes
from .overlays import OverlayManager
from .platform import PlatformBundle, create_platform_bundle
from .plugins import CommunityPluginError, CommunityPluginManager
from .single_instance import SingleInstanceGuard
from .ui import (
    AiWorkbenchController,
    BeginnerTutorialDialog,
    FeedbackDialog,
    FontLibraryDialog,
    LinuxWelcomeDialog,
    LyricEditorDialog,
    MainWindow,
    ReleaseAnnouncementDialog,
    WebCompanionTutorialDialog,
    build_octagram_pixmap,
    list_theme_presets,
    load_registered_custom_fonts,
    resolve_palette,
    should_show_announcement,
    should_show_linux_welcome,
)
from .updater import AppUpdater, UpdateCandidate, UpdateError
from .updater.app_updater import is_windows_store_msix, open_store_update
from .version import APP_EN_NAME, APP_ID, APP_NAME, APP_VERSION, is_newer_version, parse_version_key

_COVER_CACHE_CAPACITY = 24
_MAX_LOCAL_COVER_BYTES = 4 * 1024 * 1024
_IDLE_TICK_MS = 80    # Low-CPU idle tick when paused or no overlays enabled
_RETRO_IDLE_TICK_MS = 250
_UI_SYNC_INTERVAL_SEC = 0.18
_PLAYER_LIST_REFRESH_SEC = 2.0
_EMPTY_PLAYBACK_GRACE_SEC = 1.5  # Grace window for transient MPRIS/GSMTC empty polls


def _build_demo_song() -> tuple[TrackInfo, ParsedLyric]:
    """Create a rich bilingual word-by-word demo track for instant `--demo` visual showcase."""
    track = TrackInfo(
        title="八芒星夜行诗 · Starlight Octagram",
        artist="WuxianLyric Demo Ensemble",
        album="Infinite Melodies v3.0",
        duration_ms=42_000,
        player_name="Wuxian Demo",
        player_id="wuxian-demo",
        source_platform="demo",
        track_id="demo-octagram-v3",
    )

    def _wbw(start_ms: int, end_ms: int, tokens: list[str], translation: str) -> LyricLine:
        total_chars = max(1, sum(len(t) for t in tokens))
        span = max(300, end_ms - start_ms)
        cur = start_ms
        words: list[LyricWord] = []
        for idx, tok in enumerate(tokens):
            w_span = round(span * (len(tok) / total_chars))
            w_end = end_ms if idx == len(tokens) - 1 else min(end_ms, cur + max(60, w_span))
            words.append(LyricWord(start_ms=cur, end_ms=w_end, text=tok))
            cur = w_end
        return LyricLine(
            start_ms=start_ms,
            end_ms=end_ms,
            text="".join(tokens),
            translation=translation,
            words=tuple(words),
        )

    lines = [
        _wbw(0, 4600, ["八", "芒", "星", "点", "亮", "深", "夜", "天", "幕"], "An eight-pointed star lights up the midnight sky"),
        _wbw(4800, 9600, ["流", "光", "沿", "着", "旋", "律", "轻", "轻", "淌", "过"], "Luminous phrases drift gently along the melody"),
        _wbw(9800, 14800, ["三", "种", "形", "态", "同", "步", "绽", "放", "桌", "面"], "Three independent overlays shine simultaneously"),
        _wbw(15000, 20200, ["弹", "幕", "安", "全", "区", "自", "由", "划", "定", "边", "界"], "Danmaku-style display zones keep your screen clear"),
        _wbw(20400, 25600, ["逐", "字", "扫", "色", "贴", "合", "每", "一", "次", "呼", "吸"], "Syllable-by-syllable karaoke glows with every breath"),
        _wbw(25800, 31200, ["无", "论", "Linux", " ", "或", " ", "Windows", " ", "皆", "如", "丝", "顺", "滑"], "Silky native transparency across Linux and Windows"),
        _wbw(31400, 36800, ["双", "语", "隔", "离", "互", "不", "干", "扰", "心", "境"], "Isolated bilingual modes keep every surface serene"),
        _wbw(37000, 41800, ["无", "限", "歌", "词", " · ", "伴", "你", "听", "见", "星", "海"], "WuxianLyric — listening beneath an endless sea of stars"),
    ]
    lyric = ParsedLyric(
        lines=lines,
        provider="demo",
        translation_provider="demo",
        is_word_by_word=True,
        is_instrumental=False,
        has_translation=True,
        body_sha256="demo-octagram-v3-sha256",
        source_track_id=track.identity_key,
    )
    lyric.raw_lrc = to_lrc(lyric, track)
    return track, lyric


def _rgb_rel_luminance(r: float, g: float, b: float) -> float:
    def _lin(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def _hsv_hex_with_min_lum(hue_deg: float, sat: float, val: float, min_lum: float) -> str:
    r0, g0, b0 = colorsys.hsv_to_rgb((hue_deg % 360.0) / 360.0, max(0.0, min(1.0, sat)), max(0.0, min(1.0, val)))
    r, g, b = r0, g0, b0
    if _rgb_rel_luminance(r, g, b) < min_lum:
        lo, hi = 0.0, 0.92
        for _ in range(8):
            mid = (lo + hi) * 0.5
            mr = r0 + (1.0 - r0) * mid
            mg = g0 + (1.0 - g0) * mid
            mb = b0 + (1.0 - b0) * mid
            if _rgb_rel_luminance(mr, mg, mb) < min_lum:
                lo = mid
            else:
                hi = mid
        r = r0 + (1.0 - r0) * hi
        g = g0 + (1.0 - g0) * hi
        b = b0 + (1.0 - b0) * hi
    return f"#{round(r * 255):02X}{round(g * 255):02X}{round(b * 255):02X}"


def _sample_hsv_for_color_config(color_cfg: dict[str, Any] | None) -> tuple[float, float, float, bool]:
    """Sample (hue_deg, sat, val, strict_full) honoring `theme.random_color_config`."""
    cfg = color_cfg if isinstance(color_cfg, dict) else {}
    scope = str(cfg.get("scope") or "warm").strip().lower()
    strict_full = bool(cfg.get("strict_full", False))

    if scope == "warm":
        return random.uniform(-45.0, 58.0) % 360.0, random.uniform(0.45, 0.78), random.uniform(0.94, 1.0), False
    if scope == "cool":
        return random.uniform(168.0, 285.0), random.uniform(0.42, 0.76), random.uniform(0.94, 1.0), False
    if scope == "hue_band":
        base = float(cfg.get("hue_base", 210)) % 360.0
        span = max(0.0, min(180.0, float(cfg.get("hue_span", 20))))
        hue = (base + random.uniform(-span, span)) % 360.0
        return hue, random.uniform(0.42, 0.80), random.uniform(0.92, 1.0), False
    if scope == "custom_hsv":
        ch = cfg.get("custom_hue")
        cs = cfg.get("custom_sat")
        cv = cfg.get("custom_val")
        h0 = float(ch[0]) if isinstance(ch, (list, tuple)) and len(ch) >= 2 else 0.0
        h1 = float(ch[1]) if isinstance(ch, (list, tuple)) and len(ch) >= 2 else 359.0
        s0 = max(0.0, min(100.0, float(cs[0]))) / 100.0 if isinstance(cs, (list, tuple)) and len(cs) >= 2 else 0.10
        s1 = max(0.0, min(100.0, float(cs[1]))) / 100.0 if isinstance(cs, (list, tuple)) and len(cs) >= 2 else 1.0
        v0 = max(0.0, min(100.0, float(cv[0]))) / 100.0 if isinstance(cv, (list, tuple)) and len(cv) >= 2 else 0.55
        v1 = max(0.0, min(100.0, float(cv[1]))) / 100.0 if isinstance(cv, (list, tuple)) and len(cv) >= 2 else 1.0
        if s1 < s0:
            s0, s1 = s1, s0
        if v1 < v0:
            v0, v1 = v1, v0
        if h0 <= h1:
            hue = random.uniform(h0, h1) % 360.0
        else:
            # Wrap-around hue range, e.g. [330, 30]
            span = (360.0 - h0) + h1
            hue = (h0 + random.uniform(0.0, span)) % 360.0
        return hue, random.uniform(s0, s1), random.uniform(v0, v1), False
    if scope == "full":
        val_lo = 0.12 if strict_full else 0.72
        return random.uniform(0.0, 360.0), random.uniform(0.15, 1.0), random.uniform(val_lo, 1.0), strict_full
    # "vivid" or fallback
    return random.uniform(0.0, 360.0), random.uniform(0.55, 0.88), random.uniform(0.94, 1.0), False


def sample_random_colors(color_cfg: dict[str, Any] | None, count: int = 8) -> list[str]:
    """Pure helper returning `count` hex colors sampled from `theme.random_color_config`."""
    n = max(1, min(64, int(count)))
    cfg = color_cfg if isinstance(color_cfg, dict) else {}
    scope = str(cfg.get("scope") or "warm").strip().lower()
    if scope == "preset":
        presets = [p for p in list_theme_presets() if p.id != "custom"]
        pool: list[str] = []
        for p in presets:
            for col in (p.lyric_highlight, p.accent, p.lyric_primary):
                if col and col not in pool:
                    pool.append(col)
        if not pool:
            return ["#E6A9CC"] * n
        return [random.choice(pool) for _ in range(n)]

    out: list[str] = []
    for _ in range(n):
        h, s, v, strict_full = _sample_hsv_for_color_config(cfg)
        min_lum = 0.0 if strict_full else 0.44
        out.append(_hsv_hex_with_min_lum(h, s, v, min_lum=min_lum))
    return out


def extract_cover_lyric_color(cover_bytes: bytes) -> str:
    """Extract a vibrant, readable hex accent color (luminance >= 0.62) from album cover bytes."""
    if not cover_bytes:
        return ""
    img = QImage.fromData(cover_bytes)
    if img.isNull():
        return ""
    small = img.scaled(
        24,
        24,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    ).convertToFormat(QImage.Format.Format_ARGB32)

    buckets: dict[int, list[tuple[float, float, float, float]]] = {}
    fallback_best: tuple[float, float, float, float] | None = None
    for y in range(small.height()):
        for x in range(small.width()):
            c = small.pixelColor(x, y)
            if c.alpha() < 128:
                continue
            r, g, b = c.red() / 255.0, c.green() / 255.0, c.blue() / 255.0
            h, s, v = colorsys.rgb_to_hsv(r, g, b)
            score_fb = (s * 0.65 + v * 0.35) if v > 0.02 else 0.0
            if fallback_best is None or score_fb > fallback_best[0]:
                fallback_best = (score_fb, h * 360.0, s, v)
            # Filter dark or washed-out pixels for primary vibrant bucket vote
            if v < 0.22 or s < 0.16 or (v > 0.96 and s < 0.12):
                continue
            bucket_idx = int((h * 360.0) // 15.0) % 24
            weight = (s ** 1.15) * (0.4 + 0.6 * v)
            buckets.setdefault(bucket_idx, []).append((weight, h * 360.0, s, v))

    if buckets:
        best_bucket = max(buckets.values(), key=lambda items: sum(it[0] for it in items))
        total_w = sum(it[0] for it in best_bucket) or 1.0
        avg_h = sum(it[0] * it[1] for it in best_bucket) / total_w
        avg_s = min(0.82, max(0.32, sum(it[0] * it[2] for it in best_bucket) / total_w))
        avg_v = max(0.92, sum(it[0] * it[3] for it in best_bucket) / total_w)
        return _hsv_hex_with_min_lum(avg_h, avg_s, avg_v, min_lum=0.62)

    if fallback_best is not None:
        _, fh, fs, fv = fallback_best
        return _hsv_hex_with_min_lum(fh, max(0.28, min(0.75, fs)), max(0.92, fv), min_lum=0.62)
    return ""


def _synthesize_random_overlay_palette(
    base: ThemePalette,
    scope: str = "warm",
    *,
    previous_id: str = "",
    color_cfg: dict[str, Any] | None = None,
) -> ThemePalette:
    """Build a vibrant, high-contrast artistic overlay palette honoring `theme.random_color_config`."""
    merged_cfg: dict[str, Any] = dict(color_cfg) if isinstance(color_cfg, dict) else {}
    norm_scope = str(merged_cfg.get("scope") or scope or "warm").strip().lower()
    merged_cfg["scope"] = norm_scope

    if norm_scope == "preset":
        presets = [p for p in list_theme_presets() if p.id != "custom"]
        if len(presets) > 1 and previous_id:
            choices = [p for p in presets if p.id != previous_id]
            if choices:
                return random.choice(choices)
        return random.choice(presets) if presets else base

    hue_deg, sampled_sat, sampled_val, strict_full = _sample_hsv_for_color_config(merged_cfg)
    s_primary = sampled_sat if norm_scope in ("custom_hsv", "full") else min(0.48, max(0.28, sampled_sat * 0.65))
    s_accent = sampled_sat if norm_scope in ("custom_hsv", "full") else min(0.76, max(0.50, sampled_sat))
    v_primary = sampled_val if (strict_full or norm_scope == "custom_hsv") else max(0.96, sampled_val)
    v_accent = sampled_val if (strict_full or norm_scope == "custom_hsv") else max(0.95, sampled_val)

    min_lum_pri = 0.0 if strict_full else 0.58
    min_lum_acc = 0.0 if strict_full else 0.42
    min_lum_sec = 0.0 if strict_full else 0.48
    min_lum_hi = 0.0 if strict_full else 0.46
    min_lum_glow = 0.0 if strict_full else 0.30

    accent_hex = _hsv_hex_with_min_lum(hue_deg, s_accent, v_accent, min_lum=min_lum_acc)
    accent_soft_hex = _hsv_hex_with_min_lum(hue_deg, min(0.60, s_accent * 0.78), 0.36, min_lum=0.05)
    primary_hex = _hsv_hex_with_min_lum(hue_deg, s_primary, v_primary, min_lum=min_lum_pri)
    secondary_hex = _hsv_hex_with_min_lum(
        hue_deg + 18.0,
        min(0.45, max(0.22, s_primary * 0.85)),
        max(0.88, v_primary * 0.96) if not strict_full else v_primary,
        min_lum=min_lum_sec,
    )
    highlight_hex = _hsv_hex_with_min_lum(hue_deg - 8.0, min(0.85, s_accent + 0.06), 1.0 if not strict_full else v_accent, min_lum=min_lum_hi)
    glow_hex = _hsv_hex_with_min_lum(hue_deg, min(0.88, s_accent + 0.14), 0.94 if not strict_full else v_accent, min_lum=min_lum_glow)

    return replace(
        base,
        id=f"random_{norm_scope}_{round(hue_deg)}",
        name=f"随曲配色 ({norm_scope})",
        accent=accent_hex,
        accent_soft=accent_soft_hex,
        lyric_primary=primary_hex,
        lyric_secondary=secondary_hex,
        lyric_highlight=highlight_hex,
        lyric_glow=glow_hex,
    )


_SYMBOL_FONT_PREFIXES: tuple[str, ...] = (
    "wingdings",
    "webdings",
    "symbol",
    "marlett",
    "segoe mdl2",
    "segoe fluent icons",
    "segoe ui symbol",
    "segoe ui emoji",
    "hololens mdl2",
    "bookshelf symbol",
    "ms outlook",
    "ms reference specialty",
    "mt extra",
    "zwadobef",
    "dingbats",
    "noto color emoji",
    "apple color emoji",
    "twemoji",
    "openmoji",
    # AutoCAD / engineering drafting / blueprint symbol fonts
    "acade",
    "aigdt",
    "amgdt",
    "gothice",
    "gothicg",
    "gothici",
    "romanc",
    "romand",
    "romans",
    "romant",
    "scriptc",
    "scripts",
    "simplex",
    "complex",
    "italict",
    "italicc",
    "monotxt",
    "isocp",
    "isoct",
    "cityblueprint",
    "countryblueprint",
    "syastro",
    "symap",
    "symath",
    "symeteo",
    "symusic",
    "technic",
    "proxy ",
)


def _is_symbol_font_family(family: str) -> bool:
    low = family.strip().lower()
    if not low:
        return True
    if low.startswith("@"):
        return True
    return any(low.startswith(pref) or pref in low for pref in _SYMBOL_FONT_PREFIXES)


def _skip_random_font(family: str) -> bool:
    return _is_symbol_font_family(family) or _is_non_scalable_font_family(family)


def _palette_from_accent_hex(base: ThemePalette, accent_hex: str, *, pid: str, name: str) -> ThemePalette:
    return replace(
        base,
        id=pid,
        name=name,
        accent=accent_hex,
        lyric_primary=accent_hex,
        lyric_highlight=accent_hex,
        lyric_glow=accent_hex,
    )


def _generate_demo_cover_png(palette: ThemePalette) -> bytes:
    """Synthesize a crisp 256x256 PNG album cover in memory for `--demo` mode."""
    try:
        pix = QPixmap(256, 256)
        pix.fill(QColor(palette.bg_primary))
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        grad = QLinearGradient(0.0, 0.0, 256.0, 256.0)
        grad.setColorAt(0.0, QColor(palette.bg_elevated))
        grad.setColorAt(0.55, QColor(palette.accent_soft))
        grad.setColorAt(1.0, QColor(palette.bg_primary))
        painter.fillRect(0, 0, 256, 256, grad)
        emblem = build_octagram_pixmap(176, palette)
        painter.drawPixmap(40, 40, emblem)
        painter.end()

        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        pix.save(buf, "PNG")
        buf.close()
        return bytes(ba.data())
    except Exception:
        return b""


class WuxianApplication(QObject):
    """Unified runtime controller orchestrating media, lyrics, overlays, plugins, updater, and UI."""

    # Cross-thread signals marshaled strictly onto the Qt GUI thread
    _community_staged_ready = Signal(object, bool)  # staged_install, open_after
    _community_install_error = Signal(str)
    _playback_cleared_sig = Signal(int)  # generation guard (P1-R3)

    def __init__(
        self,
        *,
        config: ConfigManager | None = None,
        logger: DailyLogManager | None = None,
        platform_bundle: PlatformBundle | None = None,
        demo_mode: bool = False,
        start_minimized: bool = False,
        show_startup_dialogs: bool = True,
        start_workers: bool = True,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.logger: DailyLogManager = logger or get_logger()
        self.config: ConfigManager = config or ConfigManager()
        self.platform: PlatformBundle = platform_bundle or create_platform_bundle()
        self.demo_mode: bool = bool(demo_mode)
        self.start_minimized: bool = bool(
            start_minimized or self.config.get("general", "start_minimized", default=False)
        )
        self._show_startup_dialogs: bool = bool(show_startup_dialogs) and not self.start_minimized

        self._closed: bool = False
        self._state_lock = threading.RLock()
        self._splayer_lifecycle_lock = threading.Lock()
        self._splayer_reconfig_seq: int = 0
        self._stop_event = threading.Event()
        self._media_thread: threading.Thread | None = None
        self._empty_poll_since: float | None = None
        self._playback_gen: int = 0
        self._rendered_playback_gen: int = -1
        self._splayer_switch_freezing: bool = False
        self._switch_freeze_retired_gen: int = -1
        self._playback_active_on_overlays: bool = False
        self._consumed_mode_settings_signal: str | None = None
        self._last_lyric_save_error: str = ""
        self._community_install_busy: bool = False
        self._update_backup_cleanup_scheduled: bool = False
        self._manual_output_paused: bool = False
        self._random_track_font_override: dict[str, Any] = {}
        self._random_track_palette_override: ThemePalette | None = None
        self._last_random_track_key: str = ""
        self._manual_font_override_track_key: str | None = None
        self._last_configured_tp_font: tuple[str, bool, bool, str] = self._read_configured_tp_font()
        self._last_random_font_pool_key: tuple[str, tuple[str, ...]] = self._read_random_font_pool_key()
        self._active_tp_runtime_override: dict[str, Any] | None = None
        self._intro_filter_cache_key: tuple[int, str, str] | None = None
        self._intro_filter_cache_doc: ParsedLyric | None = None
        self._last_synced_lyric_rev: int = -1
        self._cached_cfg_rev: int = -1
        self._cached_cfg_snap: dict[str, Any] | None = None
        self._last_applied_player_filter: str = ""
        self._last_applied_mode_pref: str = ""
        self._player_selection_gen: int = 0
        self._lyric_fetch_inflight_key: str = ""
        self._cover_fetch_inflight_key: str = ""

        # Active palette & registered custom fonts
        self._registered_custom_font_families: list[str] = list(load_registered_custom_fonts(self.config) or [])
        self._active_palette: ThemePalette = resolve_palette(self.config)
        self._track_palette_override: ThemePalette | None = None
        try:
            qapp = QApplication.instance()
            if qapp is not None:
                from .ui.theme import build_octagram_icon

                qapp.setWindowIcon(build_octagram_icon(palette=self._active_palette))
        except Exception:
            pass

        # Core engines (keep clock_engine min_stay_ms=0 so fast lines are NEVER skipped;
        # TeleprompterWindow uses min_stay_ms strictly to delay retirement fade-out!)
        self.lyric_engine = LyricProviderEngine(cache_size=128)
        self.clock_engine = PlaybackClockEngine(
            min_stay_ms=0,
            pause_hide_enabled=bool(self.config.get("general", "pause_hide_enabled", default=True)),
            pause_hide_seconds=float(self.config.get("general", "pause_hide_seconds", default=45)),
        )
        self.splayer_bridge: SPlayerBridge = self._create_splayer_bridge()
        self._web_lifecycle_lock = threading.Lock()
        self._web_bridge_config = self._web_bridge_settings()
        self.web_bridge = self._create_web_bridge()
        self._web_bridge_status_cache = self.web_bridge.status()
        self._sync_media_player_filter()

        # Overlay manager
        self.overlay_manager = OverlayManager(
            self.config,
            self.platform.overlay_helper,
            palette=self._active_palette,
            parent=self,
        )

        # Initialization is local. Only installed plugins get a delayed update check.
        self._community_auto_checked = False
        self._pending_plugin_stage: Any = None
        self.community_manager = CommunityPluginManager(host_version=APP_VERSION)
        self._wire_community_callbacks()

        # App updater
        self.app_updater = AppUpdater(current_version=APP_VERSION)
        self._latest_update_candidate: UpdateCandidate | None = None
        self._latest_preview_candidate: UpdateCandidate | None = None
        self._staged_app_update: tuple[Path, UpdateCandidate] | None = None
        self._auto_staging_version: str = ""
        self._applied_update_on_exit: bool = False
        self._update_check_busy = False
        self._update_install_busy = False
        self._install_after_staging = False
        self._auto_silent_enabled = self._silent_updates_enabled()

        # Runtime playback/lyric/cover state
        self._current_snapshot: PlaybackSnapshot | None = None
        self._current_lyric: ParsedLyric | None = None
        self._current_cover_bytes: bytes = b""
        self._current_track_key: str = ""
        self._lyric_revision: int = 0
        self._last_splayer_lyric_rev: int = -1
        self._active_players: list[str] = []
        self._splayer_status_cache: dict[str, Any] = {}
        self._cover_cache: OrderedDict[str, bytes] = OrderedDict()
        self._cover_cache_capacity = _COVER_CACHE_CAPACITY
        self._lyric_fetch_seq: int = 0
        self._cover_fetch_seq: int = 0
        self._writeback_done_keys: set[str] = set()

        # Demo playback state
        self._demo_track, self._demo_lyric = _build_demo_song()
        self._demo_playing: bool = True
        self._demo_position_ms: int = 0
        self._demo_last_mono: float = time.monotonic()
        self._demo_cover_bytes: bytes = _generate_demo_cover_png(self._active_palette) if self.demo_mode else b""

        # Thread-safe UI task result queue
        self._ui_queue: queue.Queue[tuple[str, dict[str, Any]]] = queue.Queue()
        self._last_ui_sync_mono: float = 0.0
        self._last_splayer_ui_mono: float = 0.0

        # Main Window & System Tray
        self.main_window = MainWindow(
            self.config,
            overlay_helper=self.platform.overlay_helper,
            system=self.platform.system,
            env_info=self.platform.env_info,
            palette=self._active_palette,
        )
        self.ai_workbench = AiWorkbenchController(
            self.config,
            self._current_splayer_bridge,
            overlay_helper=self.platform.overlay_helper,
            palette=self._active_palette,
            parent=self,
        )
        self._connect_signals()
        self._community_staged_ready.connect(
            self._on_community_staged_ready,
            Qt.ConnectionType.QueuedConnection,
        )
        self._community_install_error.connect(
            self._on_community_install_error,
            Qt.ConnectionType.QueuedConnection,
        )
        self._playback_cleared_sig.connect(
            self._on_playback_cleared,
            Qt.ConnectionType.QueuedConnection,
        )

        # Purely local status check (ZERO network traffic!)
        comm_status = self.community_manager.status()
        self.main_window.update_community_status(comm_status)

        # Main render & UI-queue timer
        self._render_timer = QTimer(self)
        self._render_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._render_timer.setInterval(self.overlay_manager.active_render_interval_ms())
        self._render_timer.timeout.connect(self._on_render_tick)
        self.overlay_manager.gpu_status_changed.connect(self._sync_render_settings)
        self.overlay_manager.gpu_auto_optimized.connect(self._on_gpu_auto_optimized)
        self.overlay_manager.settings_applied.connect(self._sync_render_settings)
        self._sync_render_settings()

        if start_workers:
            self.start()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def start(self) -> None:
        """Start background media poller, SPlayer bridge (if enabled), and Qt render clock."""
        if self._closed:
            return
        self.logger.info(
            "Starting %s v%s (os=%s, de=%s, session=%s, demo=%s)",
            APP_EN_NAME,
            APP_VERSION,
            self.platform.env_info.os_name,
            self.platform.env_info.desktop_env,
            self.platform.env_info.session_type,
            self.demo_mode,
        )

        # Pre-seed demo state immediately if --demo is active
        if self.demo_mode:
            with self._state_lock:
                self._demo_last_mono = time.monotonic()
                self._playback_gen += 1
                demo_gen = self._playback_gen
                self._current_track_key = self._demo_track.identity_key
                self._current_lyric = self._demo_lyric
                self._current_cover_bytes = self._demo_cover_bytes
                self._lyric_revision += 1
                self._current_snapshot = PlaybackSnapshot(
                    track=self._demo_track,
                    position_ms=0,
                    is_playing=True,
                    playback_rate=1.0,
                    sampled_monotonic=self._demo_last_mono,
                    super_mode=False,
                    source_backend="demo",
                )
            self._ui_queue.put(
                ("track_changed", {"track_key": self._demo_track.identity_key, "playback_gen": demo_gen})
            )
        else:
            self._start_splayer_bridge_if_enabled()
            self._sync_web_bridge_config(starting=True)

        # Start media arbitration thread
        self._stop_event.clear()
        if self._media_thread is None or not self._media_thread.is_alive():
            self._media_thread = threading.Thread(
                target=self._media_poll_loop,
                name="Wuxian-Media-Poller",
                daemon=True,
            )
            self._media_thread.start()

        # Start Qt main-thread frame clock
        if not self._render_timer.isActive():
            self._render_timer.start()

        # Show or keep minimized in tray
        if bool(self.config.get("general", "panel_topmost", default=False)):
            try:
                self.main_window.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
            except Exception:
                pass
        if self.start_minimized and self.main_window.tray_icon is not None and self.main_window.tray_icon.isVisible():
            self.main_window.hide()
        else:
            self.main_window.show()

        try:
            if hasattr(self, "ai_workbench") and self.ai_workbench is not None:
                self.ai_workbench.start()
        except Exception as exc:
            self.logger.warning("Failed starting AI workbench controller: %s", exc)

        # Clean up previous AppImage update `.prev.*` backups ONLY after full startup init succeeds
        if not self._update_backup_cleanup_scheduled:
            self._update_backup_cleanup_scheduled = True
            QTimer.singleShot(0, self._cleanup_successful_update_backups)

        # Optional first-run & per-version dialogs after event loop begins
        if self._show_startup_dialogs and not self._is_offscreen_platform():
            QTimer.singleShot(380, self._maybe_show_startup_dialogs)

        # Neither background check needs a visible main window or startup dialogs.
        if not self.demo_mode and not self._is_offscreen_platform() and self.community_manager.is_installed():
            QTimer.singleShot(5500, self._check_installed_community_update)
        if (
            not self.demo_mode
            and not self._is_offscreen_platform()
            and bool(self.config.get("general", "check_update_on_startup", default=True))
        ):
            QTimer.singleShot(4200, lambda: self.check_app_updates(silent_if_latest=True))

    def shutdown(self) -> None:
        """Gracefully tear down timers, threads, SPlayer bridge, plugins, overlays, and platform adapters."""
        if self._closed:
            return
        self._closed = True
        self.logger.info("Shutting down %s v%s", APP_EN_NAME, APP_VERSION)

        try:
            self._render_timer.stop()
        except Exception:
            pass

        self._stop_event.set()
        if self._media_thread is not None and self._media_thread.is_alive():
            self._media_thread.join(timeout=1.5)
        self._media_thread = None

        try:
            with self._web_lifecycle_lock:
                self.web_bridge.shutdown(blocking=True, join_timeout=1.5)
                self._web_bridge_status_cache = self.web_bridge.status()
        except Exception as exc:
            self.logger.warning("Web companion shutdown failed: %s", exc)

        try:
            if hasattr(self.splayer_bridge, "shutdown"):
                self.splayer_bridge.shutdown(blocking=True, join_timeout=1.5)
            else:
                self.splayer_bridge.close()
        except Exception:
            pass

        try:
            with self._state_lock:
                pending, self._pending_plugin_stage = self._pending_plugin_stage, None
            if pending is not None:
                pending.cleanup()
        except Exception:
            pass

        try:
            self.community_manager.unload()
        except Exception:
            pass

        try:
            self.overlay_manager.shutdown()
        except Exception:
            pass

        try:
            if hasattr(self, "ai_workbench") and self.ai_workbench is not None:
                self.ai_workbench.dispose()
        except Exception:
            pass

        try:
            self.main_window.prepare_for_exit()
        except Exception:
            pass

        try:
            self.platform.close()
        except Exception:
            pass

        self._apply_staged_on_exit()

    def _apply_staged_on_exit(self) -> None:
        if self._applied_update_on_exit or self._update_install_busy or self._staged_app_update is None:
            return
        try:
            if not self._silent_updates_enabled() or not self.app_updater.can_silent_install():
                return
            artifact, candidate = self._staged_app_update
            if candidate.prerelease:
                return
            self._applied_update_on_exit = True

            def _apply() -> None:
                try:
                    self.app_updater.apply_update(artifact, candidate, launch_after=False)
                except Exception as exc:
                    self.logger.warning("Skipped exit update: %s", exc)

            # Do not block Qt teardown or let Python terminate mid-replacement.
            threading.Thread(target=_apply, name="Wuxian-ExitUpdate", daemon=False).start()
        except Exception as exc:
            self.logger.warning("Could not schedule exit update: %s", exc)

    @property
    def updater(self) -> AppUpdater:
        return self.app_updater

    @updater.setter
    def updater(self, value: AppUpdater) -> None:
        self.app_updater = value

    def _cleanup_successful_update_backups(self) -> int:
        """Remove previous update `.prev.*` backups ONLY after healthy startup initialization."""
        if self._closed:
            return 0
        updater = self.updater
        if not hasattr(updater, "cleanup_successful_update_backups"):
            return 0
        fn = getattr(updater, "cleanup_successful_update_backups")
        if not callable(fn):
            return 0
        try:
            result = fn()
            count = len(result) if isinstance(result, (list, tuple, set)) else int(result or 0)
            if count > 0:
                self.logger.info("Cleaned up %d previous update backup(s) after healthy startup", count)
            return count
        except Exception as exc:
            self.logger.warning("Post-init update backup cleanup skipped: %s", exc)
            return 0

    @staticmethod
    def _is_offscreen_platform() -> bool:
        return os.environ.get("QT_QPA_PLATFORM", "").strip().lower() in ("offscreen", "minimal")

    # ------------------------------------------------------------------
    # Signal & Callback Wiring
    # ------------------------------------------------------------------

    def _connect_signals(self) -> None:
        mw = self.main_window
        om = self.overlay_manager

        if hasattr(mw, "mode_settings_changed"):
            mw.mode_settings_changed.connect(self._on_mode_settings_changed)
        mw.settings_changed.connect(self._on_main_window_settings_changed)
        mw.display_area_preview_requested.connect(om.preview_display_area)
        mw.focus_area_preview_requested.connect(om.preview_focus_area)
        mw.theme_changed.connect(self._on_theme_changed)
        mw.lyric_config_changed.connect(self._on_lyric_config_changed)
        mw.splayer_config_changed.connect(self._on_splayer_config_changed)

        mw.prev_requested.connect(lambda: self.send_playback_command("previous"))
        mw.play_pause_requested.connect(lambda: self.send_playback_command("play_pause"))
        mw.next_requested.connect(lambda: self.send_playback_command("next"))
        mw.edit_lyrics_requested.connect(self.open_lyric_editor)
        mw.restore_online_lyrics_requested.connect(self.restore_current_track_online_lyrics)

        mw.feedback_requested.connect(self.open_feedback_dialog)
        mw.tutorial_requested.connect(self.open_tutorial_dialog)
        mw.font_library_requested.connect(self.open_font_library_dialog)
        mw.linux_welcome_requested.connect(self.open_linux_welcome_dialog)
        mw.release_announcement_requested.connect(self.open_release_announcement_dialog)

        if hasattr(mw, "ai_workbench_requested"):
            mw.ai_workbench_requested.connect(self._open_ai_workbench)
        if hasattr(mw, "ai_badge_toggled"):
            mw.ai_badge_toggled.connect(self._set_ai_badge_visible)
        ai_workbench = getattr(self, "ai_workbench", None)
        if ai_workbench is not None:
            if hasattr(mw, "set_ai_badge_checked"):
                ai_workbench.badge_visibility_changed.connect(mw.set_ai_badge_checked)
            if hasattr(mw, "set_ai_review_count"):
                ai_workbench.review_count_changed.connect(mw.set_ai_review_count)

        mw.community_open_requested.connect(self.open_community_plaza)
        mw.community_install_requested.connect(self.install_community_plugin)
        mw.community_check_update_requested.connect(self.check_community_plugin_update)
        mw.community_uninstall_requested.connect(self.uninstall_community_plugin)

        mw.splayer_reconnect_requested.connect(self._trigger_splayer_reconnect)
        mw.splayer_export_plugins_requested.connect(self._on_export_splayer_plugins)
        mw.web_bridge_export_userscript_requested.connect(self._on_export_web_userscript)
        mw.web_bridge_export_extension_requested.connect(self._on_export_web_extension)
        mw.web_bridge_cfg_changed.connect(self._sync_web_bridge_config)
        mw.web_bridge_tutorial_requested.connect(self.open_web_companion_tutorial)
        mw.splayer_sync_plugins_requested.connect(self._on_sync_splayer_plugins)

        mw.app_update_check_requested.connect(lambda: self.check_app_updates(silent_if_latest=False))
        mw.app_update_download_install_requested.connect(self.download_and_apply_app_update)
        mw.app_preview_update_download_install_requested.connect(self.download_and_apply_preview_update)
        mw.quit_requested.connect(self._quit_app)

        self._sync_splayer_ai_auto_save()

        # Optional Wave 1 MainWindow signals (safe before & after ui-shell lands)
        if hasattr(mw, "output_pause_toggled"):
            mw.output_pause_toggled.connect(self.set_manual_output_paused)
        if hasattr(mw, "typography_reroll_requested"):
            mw.typography_reroll_requested.connect(self._on_typography_reroll_requested)
        if hasattr(mw, "song_diy_changed"):
            mw.song_diy_changed.connect(self._on_song_diy_changed)
        if hasattr(mw, "screen_calibrate_requested"):
            mw.screen_calibrate_requested.connect(self._on_screen_calibrate_requested)
        if hasattr(mw, "panel_topmost_changed"):
            mw.panel_topmost_changed.connect(self._on_panel_topmost_changed)
        if hasattr(mw, "refetch_lyrics_requested"):
            mw.refetch_lyrics_requested.connect(lambda: self.refetch_current_lyrics(force_online=True))

        # OverlayManager interactive signals (DesktopBar / DynamicIsland mini controls)
        om.prev_requested.connect(lambda: self.send_playback_command("previous"))
        om.play_pause_requested.connect(lambda: self.send_playback_command("play_pause"))
        om.next_requested.connect(lambda: self.send_playback_command("next"))
        om.open_panel_requested.connect(mw.show_and_raise)
        om.bar_lock_changed.connect(lambda _locked: mw.sync_from_config())

    def _wire_community_callbacks(self) -> None:
        self.community_manager.configure_host_callbacks(
            get_current_track=self.current_track,
            get_current_cover_bytes=self.current_cover_bytes,
            fetch_current_cover=self._community_fetch_cover,
            play_track_seamless=self._play_track_seamless,
            play_playlist_seamless=self._play_playlist_seamless,
            is_splayer_connected=self.is_splayer_connected,
            get_active_player=self.active_player_name,
            get_theme_palette=lambda: self._effective_palette(),
            open_external_url=self.platform.system.open_external_url,
            protect_secret=self.platform.system.protect_secret,
            unprotect_secret=self.platform.system.unprotect_secret,
            add_entry_button=lambda _cb: self._ui_queue.put(("community_status", {})),
            remove_entry_button=lambda: self._ui_queue.put(("community_status", {})),
        )

    def _web_bridge_settings(self) -> tuple[bool, int]:
        return (
            bool(self.config.get("web_bridge", "enabled", default=True)),
            int(self.config.get("web_bridge", "port", default=14569)),
        )

    def _create_web_bridge(self) -> WebCompanionBridge:
        bridge = WebCompanionBridge(port=self._web_bridge_config[1])
        selected, _ = self._live_player_mode_pair()
        bridge.set_lock_state(selected not in ("web_bridge", "generic_music", "generic_all"), selected)
        return bridge

    def _sync_web_bridge_config(self, *, starting: bool = False) -> None:
        # Also pick up programmatic config changes when no settings UI is open.
        if not starting and self._web_bridge_settings() == self._web_bridge_config:
            return
        with self._web_lifecycle_lock:
            if self._closed or self.demo_mode:
                return
            settings = self._web_bridge_settings()
            if settings != self._web_bridge_config:
                self.web_bridge.shutdown()
                with self._state_lock:
                    self._web_bridge_config = settings
                    self.web_bridge = self._create_web_bridge()
                    self._web_bridge_status_cache = self.web_bridge.status()
            elif not starting:
                return
            if settings[0]:
                try:
                    self.web_bridge.start()
                except OSError as exc:
                    self.logger.warning("Web companion port %s unavailable: %s", settings[1], exc)
                with self._state_lock:
                    self._web_bridge_status_cache = self.web_bridge.status()

    def _create_splayer_bridge(self) -> SPlayerBridge:
        auto_save_lyric = bool(
            self.config.get("ai_workbench", "auto_save_lyric", default=True)
        )
        bridge = SPlayerBridge(
            api_port=int(self.config.get("splayer", "api_port", default=14558)),
            bridge_port=int(self.config.get("splayer", "bridge_port", default=14568)),
            show_vocalizations=bool(self.config.get("lyrics", "show_vocalizations", default=True)),
            ai_auto_save_lyric=auto_save_lyric,
        )
        bridge.ai_auto_save_lyric = auto_save_lyric
        return bridge

    def _current_splayer_bridge(self) -> SPlayerBridge | None:
        return getattr(self, "splayer_bridge", None)

    def _open_ai_workbench(self, review_id=None, tab_index: int = 0) -> None:
        controller = getattr(self, "ai_workbench", None)
        if controller is not None:
            controller.open_workbench(review_id=review_id, tab_index=tab_index)

    def _set_ai_badge_visible(self, visible: bool) -> None:
        controller = getattr(self, "ai_workbench", None)
        if controller is not None:
            controller.set_badge_visible(bool(visible))

    def _start_splayer_bridge_if_enabled(self) -> None:
        if not bool(self.config.get("splayer", "enabled", default=True)):
            return
        try:
            self.splayer_bridge.start(interval=0.25)
        except OSError as exc:
            self.logger.warning(
                "SPlayer bridge port %s busy or unavailable (%s); continuing with polling fallback",
                self.splayer_bridge.bridge_port,
                exc,
            )

    # ------------------------------------------------------------------
    # Thread-Safe Runtime Accessors
    # ------------------------------------------------------------------

    def current_track(self) -> TrackInfo:
        with self._state_lock:
            return self._current_snapshot.track if self._current_snapshot is not None else TrackInfo()

    def current_cover_bytes(self) -> bytes:
        with self._state_lock:
            return self._current_cover_bytes

    def active_players(self) -> list[str]:
        with self._state_lock:
            return list(self._active_players)

    def active_player_name(self) -> str:
        norm_gen = normalize_player_and_mode_settings(
            {
                "selected_player": self.config.get("general", "selected_player", default="generic_music"),
                "mode_preference": self.config.get("general", "mode_preference", default="auto"),
            }
        )
        sel_low = str(norm_gen["selected_player"]).lower()
        mode_pref = str(norm_gen["mode_preference"])
        sp_enabled = bool(self.config.get("splayer", "enabled", default=True))
        strict_splayer = sel_low == "splayer"
        strict_specific_sys = sel_low in ("netease", "qq", "kugou", "spotify") or sel_low.startswith("custom:")
        with self._state_lock:
            if sel_low == "web_bridge":
                if self._current_snapshot is not None and self._current_snapshot.source_backend == "web_bridge":
                    return self._current_snapshot.track.player_name
                return self._web_bridge_status_cache.get("player_name", "")
            if self._current_snapshot is not None and self._current_snapshot.track.player_name:
                return self._current_snapshot.track.player_name
            if strict_splayer:
                return "SPlayer-Next" if sp_enabled and bool(self._splayer_status_cache.get("online")) else ""
            if (
                not strict_specific_sys
                and mode_pref != "normal"
                and sp_enabled
                and (mode_pref == "super" or bool(self._splayer_status_cache.get("online")))
            ):
                return "SPlayer-Next"
            return self._active_players[0] if self._active_players else ""

    def _effective_palette(self) -> ThemePalette:
        return self._track_palette_override or self._active_palette

    def _community_fetch_cover(
        self,
        title: str = "",
        artist: str = "",
        album: str = "",
        cover_url: str = "",
    ) -> dict[str, Any]:
        cur_track = self.current_track()
        cur_bytes = self.current_cover_bytes()
        if cur_bytes and (not title or cur_track.title.lower() == title.lower()):
            return {"cover_bytes": cur_bytes, "cover_url": cur_track.cover_url}
        url = cover_url or ""
        if not url and title:
            url = fetch_fallback_cover_url(TrackInfo(title=title, artist=artist, album=album))
        raw = fetch_remote_cover_bytes(url, allow_localhost=False) if url else b""
        return {"cover_bytes": raw, "cover_url": url}

    def is_splayer_connected(self) -> bool:
        if not bool(self.config.get("splayer", "enabled", default=True)):
            return False
        bridge = self._current_splayer_bridge()
        if bridge is None:
            return False
        if bridge.is_online:
            return True
        if getattr(bridge, "_server", None) is not None:
            for name in ("playback_command_status", "ai_command_status"):
                status = getattr(bridge, name, None)
                if callable(status) and (status() or {}).get("online"):
                    return True
        probe = getattr(bridge, "is_mcp_reachable", None)
        return bool(callable(probe) and probe())

    def _play_playlist_seamless(self, tracks: list[dict]) -> dict[str, Any]:
        bridge = self._current_splayer_bridge()
        if bridge is None or not self.config.get("splayer", "enabled", default=True):
            return {"played": False}
        result = bridge.play_playlist(tracks)
        self.logger.info("Community playlist via=%s queued=%s total=%s",
                         result["via"] or "unavailable", result["queued"], result["total"])
        return result

    def _play_track_seamless(self, title: str, artist: str = "", platform: str = "", *,
                             netease_song_id: str = "", qq_songmid: str = "") -> bool:
        if not self.is_splayer_connected():
            self.logger.info("Community playback skipped: SPlayer disconnected")
            return False
        ok = bool(self.splayer_bridge.play_track(title, artist, platform,
                                                netease_song_id=netease_song_id, qq_songmid=qq_songmid))
        self.logger.info("Community SPlayer playback ok=%s has_track_id=%s", ok, bool(netease_song_id or qq_songmid))
        return ok

    # ------------------------------------------------------------------
    # Background Media Polling & SPlayer Arbitration (~250ms)
    # ------------------------------------------------------------------

    def _media_poll_loop(self) -> None:
        last_players_poll = 0.0
        while not self._stop_event.is_set():
            now = time.monotonic()
            try:
                if self.demo_mode:
                    self._poll_demo_tick(now)
                else:
                    self._sync_web_bridge_config()
                    self._poll_live_media(now, poll_players=(now - last_players_poll >= _PLAYER_LIST_REFRESH_SEC))
                    if now - last_players_poll >= _PLAYER_LIST_REFRESH_SEC:
                        last_players_poll = now
            except Exception as exc:
                self.logger.warning("Media polling iteration failed: %s", exc)
            self._stop_event.wait(0.25)

    def _poll_demo_tick(self, now: float) -> None:
        with self._state_lock:
            if self._demo_playing:
                delta_ms = round((now - self._demo_last_mono) * 1000)
                self._demo_position_ms = (self._demo_position_ms + max(0, delta_ms)) % max(
                    1, self._demo_track.duration_ms
                )
            self._demo_last_mono = now
            self._current_snapshot = PlaybackSnapshot(
                track=self._demo_track,
                position_ms=self._demo_position_ms,
                is_playing=self._demo_playing,
                playback_rate=1.0,
                sampled_monotonic=now,
                super_mode=False,
                source_backend="demo",
            )
            self._active_players = ["Wuxian Demo"]

    def _sync_player_selection_state(
        self,
        selected_player: str | None = None,
        mode_preference: str | None = None,
    ) -> tuple[str, str, int]:
        """Normalize `(selected_player, mode_preference)`, sync MediaTracker, and bump selection gen on change."""
        raw_sel = (
            selected_player
            if selected_player is not None
            else self.config.get("general", "selected_player", default="generic_music")
        )
        raw_mp = (
            mode_preference
            if mode_preference is not None
            else self.config.get("general", "mode_preference", default="auto")
        )
        norm = normalize_player_and_mode_settings(
            {"selected_player": raw_sel, "mode_preference": raw_mp}
        )
        sel = str(norm["selected_player"])
        mp = str(norm["mode_preference"])

        filter_changed = False
        resume_snap: PlaybackSnapshot | None = None
        need_resume_lyric = False
        need_resume_cover = False
        with self._state_lock:
            self.web_bridge.set_lock_state(sel not in ("web_bridge", "generic_music", "generic_all"), sel)
            if sel != self._last_applied_player_filter or mp != self._last_applied_mode_pref:
                filter_changed = sel != self._last_applied_player_filter
                self._last_applied_player_filter = sel
                self._last_applied_mode_pref = mp
                self._player_selection_gen += 1
                # P1-04 residual: if the active track STILL matches the new selection while a
                # lyric/cover fetch was in-flight, re-schedule it under the new selection_gen
                # so discarding the old worker never leaves the continuing track blank.
                cur_snap = getattr(self, "_current_snapshot", None)
                if (
                    cur_snap is not None
                    and cur_snap.track.is_valid
                    and not self.demo_mode
                    and self._snapshot_matches_selected_player(
                        cur_snap, sel, mode_preference=mp
                    )
                ):
                    cur_key = cur_snap.track.identity_key
                    if cur_key and (
                        self._lyric_fetch_inflight_key == cur_key
                        or self._cover_fetch_inflight_key == cur_key
                    ):
                        resume_snap = cur_snap
                        need_resume_lyric = self._lyric_fetch_inflight_key == cur_key
                        need_resume_cover = self._cover_fetch_inflight_key == cur_key
            sel_gen = self._player_selection_gen

        if filter_changed:
            fn = getattr(self.platform.media_tracker, "set_player_filter", None)
            if callable(fn):
                try:
                    fn(sel)
                except Exception as exc:
                    self.logger.warning("Failed applying media player filter %r: %s", sel, exc)

        if resume_snap is not None:
            if need_resume_lyric:
                sp_rev = self._current_splayer_lyric_rev() if resume_snap.super_mode else None
                self._schedule_lyric_fetch(resume_snap, splayer_rev=sp_rev, expected_sel_gen=sel_gen)
            if need_resume_cover:
                self._schedule_cover_fetch(resume_snap, expected_sel_gen=sel_gen)
        return sel, mp, sel_gen

    def _sync_media_player_filter(self, selected_player: str | None = None) -> str:
        """Keep platform MediaTracker synchronized with `general.selected_player`."""
        sel, _mp, _gen = self._sync_player_selection_state(selected_player=selected_player)
        return sel

    @staticmethod
    def _snapshot_matches_selected_player(
        snap: PlaybackSnapshot,
        selected_player: str,
        *,
        mode_preference: str = "auto",
    ) -> bool:
        norm = normalize_player_and_mode_settings(
            {"selected_player": selected_player, "mode_preference": mode_preference}
        )
        sel = str(norm["selected_player"]).lower()
        mp = str(norm["mode_preference"])
        if snap.source_backend == "web_bridge":
            return sel == "web_bridge" or (sel in ("generic_music", "generic_all") and mp != "super")
        if sel == "web_bridge":
            return False
        is_splayer = bool(snap.super_mode or snap.source_backend == "splayer")
        if sel == "splayer":
            return is_splayer
        if sel in ("generic_music", "generic_all"):
            if is_splayer:
                return mp != "normal"
            try:
                from .platform.base import session_matches_player_filter

                return bool(
                    session_matches_player_filter(
                        sel,
                        identifier=snap.track.player_id,
                        friendly_name=snap.track.player_name,
                        source_platform=snap.track.source_platform,
                    )
                )
            except Exception:
                return True
        if is_splayer:
            return False
        try:
            from .platform.base import session_matches_player_filter

            return bool(
                session_matches_player_filter(
                    sel,
                    identifier=snap.track.player_id,
                    friendly_name=snap.track.player_name,
                    source_platform=snap.track.source_platform,
                )
            )
        except Exception:
            aliases = {
                "netease": ("cloudmusic", "netease", "orpheus", "yesplaymusic", "musicfox"),
                "qq": ("qqmusic", "tencent.qqmusic"),
                "kugou": ("kgmusic", "kugou"),
                "spotify": ("spotify",),
            }
            ident = f"{snap.track.player_id} {snap.track.player_name}".lower()
            if sel in aliases:
                return snap.track.source_platform.lower() == sel or any(a in ident for a in aliases[sel])
            if sel.startswith("custom:"):
                target = sel[7:].strip()
                return bool(target) and target in ident
            return False

    def _live_player_mode_pair(self) -> tuple[str, str]:
        norm = normalize_player_and_mode_settings(
            {
                "selected_player": self.config.get("general", "selected_player", default="generic_music"),
                "mode_preference": self.config.get("general", "mode_preference", default="auto"),
            }
        )
        return str(norm["selected_player"]), str(norm["mode_preference"])

    def _poll_live_media(self, now: float, *, poll_players: bool) -> None:
        selected_player, mode_pref, sel_gen = self._sync_player_selection_state()
        sel_low = selected_player.lower()
        strict_web = sel_low == "web_bridge"
        splayer_enabled = not strict_web and bool(self.config.get("splayer", "enabled", default=True))
        web_bridge = self.web_bridge
        allow_web = bool(self.config.get("web_bridge", "enabled", default=True)) and (
            strict_web or (sel_low in ("generic_music", "generic_all") and mode_pref != "super")
        )
        web_snap = web_bridge.poll_snapshot() if allow_web else None
        web_status = web_bridge.status()

        strict_splayer = sel_low == "splayer"
        strict_specific_sys = sel_low in ("netease", "qq", "kugou", "spotify") or sel_low.startswith("custom:")

        splayer_snap: PlaybackSnapshot | None = None
        splayer_lyric: ParsedLyric | None = None
        splayer_rev = 0
        splayer_status: dict[str, Any] = {}

        if splayer_enabled:
            bridge = self.splayer_bridge
            if strict_splayer or (not strict_specific_sys and mode_pref != "normal"):
                poll_state_fn = getattr(bridge, "get_atomic_poll_state", None)
                used_atomic_poll = False
                if callable(poll_state_fn):
                    raw_poll = poll_state_fn()
                    if isinstance(raw_poll, tuple) and len(raw_poll) == 4:
                        splayer_status, splayer_snap, splayer_lyric, splayer_rev = raw_poll
                        used_atomic_poll = True
                if not used_atomic_poll:
                    splayer_status = bridge.status()
                    if hasattr(bridge, "get_atomic_state"):
                        splayer_snap, splayer_lyric, splayer_rev = bridge.get_atomic_state()
                    else:
                        splayer_snap = bridge.snapshot
                        splayer_lyric = bridge.lyric
                        splayer_rev = bridge.lyric_revision
            else:
                splayer_status = bridge.status()

        splayer_connected = bool(splayer_enabled and splayer_status.get("connected"))
        # P1-03: Respect track_switching independently of transient splayer_connected dips!
        splayer_track_switching = bool(splayer_enabled and splayer_status.get("track_switching"))
        splayer_eligible = bool(splayer_enabled and not strict_specific_sys and mode_pref != "normal")
        skip_sys_for_splayer_switch = bool(splayer_eligible and splayer_track_switching)

        sys_snap: PlaybackSnapshot | None = None
        if not strict_web and not strict_splayer and not skip_sys_for_splayer_switch:
            if strict_specific_sys or mode_pref == "normal" or (
                mode_pref != "super" and (splayer_snap is None or not splayer_snap.is_playing)
            ):
                try:
                    sys_snap = self.platform.media_tracker.poll_snapshot()
                except Exception as exc:
                    self.logger.warning("System media poll failed: %s", exc)
                    sys_snap = None
                if sys_snap is not None and not self._snapshot_matches_selected_player(
                    sys_snap, selected_player, mode_preference=mode_pref
                ):
                    sys_snap = None
                if (
                    sys_snap is not None
                    and (splayer_connected or splayer_track_switching)
                    and mode_pref == "auto"
                    and not strict_specific_sys
                    and (
                        str(sys_snap.track.source_platform or "").strip().lower() == "splayer"
                        or "splayer" in str(sys_snap.track.player_id or "").lower()
                        or "splayer" in str(sys_snap.track.player_name or "").lower()
                    )
                ):
                    sys_snap = None

        if poll_players:
            players: list[str] = []
            if not strict_splayer and not strict_web:
                try:
                    players = list(self.platform.media_tracker.list_players() or [])
                except Exception:
                    players = []
            if allow_web:
                for name in web_bridge.list_players():
                    if name not in players:
                        players.append(name)
            if (
                (strict_splayer or (not strict_specific_sys and mode_pref != "normal"))
                and splayer_status.get("connected")
                and "SPlayer-Next" not in players
            ):
                players.insert(0, "SPlayer-Next")
            with self._state_lock:
                if sel_gen != self._player_selection_gen or self._live_player_mode_pair() != (selected_player, mode_pref):
                    return
                if web_bridge is not self.web_bridge:
                    return
                self._active_players = players

        # Only eligible sources were polled. max keeps the first match on ties:
        # playing before paused, then SPlayer > web companion > system media.
        chosen = max(
            (snap for snap in (splayer_snap, web_snap, sys_snap) if snap and snap.track.is_valid),
            key=lambda snap: snap.is_playing, default=None,
        )

        has_valid_chosen = chosen is not None and chosen.track.is_valid
        if not has_valid_chosen:
            cleared_gen: int | None = None
            with self._state_lock:
                # P1-04: Discard stale in-flight poll results if player/mode selection changed mid-poll!
                if sel_gen != self._player_selection_gen or self._live_player_mode_pair() != (selected_player, mode_pref):
                    return
                if web_bridge is not self.web_bridge:
                    return
                self._web_bridge_status_cache = web_status
                self._splayer_status_cache = splayer_status
                if splayer_track_switching and (strict_splayer or splayer_eligible):
                    # P2-01: Freeze old track during SPlayer track-switch gap without advancing
                    # disconnect grace or triggering pause_hide_seconds=0!
                    self._splayer_switch_freezing = True
                    self._empty_poll_since = None
                    return
                if self._current_snapshot is not None or self._current_track_key:
                    mismatched_active = (
                        self._current_snapshot is not None
                        and (
                            self._current_snapshot.source_backend == "web_bridge"
                            or not self._snapshot_matches_selected_player(
                                self._current_snapshot, selected_player, mode_preference=mode_pref
                            )
                        )
                    )
                    if mismatched_active:
                        self._current_snapshot = None
                        self._current_track_key = ""
                        self._current_lyric = None
                        self._current_cover_bytes = b""
                        self._lyric_fetch_seq += 1
                        self._cover_fetch_seq += 1
                        self._lyric_fetch_inflight_key = ""
                        self._cover_fetch_inflight_key = ""
                        self._lyric_revision += 1
                        self._last_splayer_lyric_rev = -1
                        self._empty_poll_since = None
                        self._splayer_switch_freezing = False
                        self._switch_freeze_retired_gen = -1
                        self._playback_gen += 1
                        cleared_gen = self._playback_gen
                    elif self._empty_poll_since is None:
                        self._empty_poll_since = now
                    elif now - self._empty_poll_since >= _EMPTY_PLAYBACK_GRACE_SEC:
                        self._current_snapshot = None
                        self._current_track_key = ""
                        self._current_lyric = None
                        self._current_cover_bytes = b""
                        self._lyric_fetch_seq += 1
                        self._cover_fetch_seq += 1
                        self._lyric_fetch_inflight_key = ""
                        self._cover_fetch_inflight_key = ""
                        self._lyric_revision += 1
                        self._last_splayer_lyric_rev = -1
                        self._empty_poll_since = None
                        self._splayer_switch_freezing = False
                        self._switch_freeze_retired_gen = -1
                        self._playback_gen += 1
                        cleared_gen = self._playback_gen
                else:
                    self._splayer_switch_freezing = False
                    self._switch_freeze_retired_gen = -1
            if cleared_gen is not None:
                self._playback_cleared_sig.emit(cleared_gen)
            return

        track_changed = False
        track_changed_gen = 0
        splayer_lyric_updated = False
        with self._state_lock:
            # P1-04: Discard stale in-flight poll results if player/mode selection changed mid-poll!
            if sel_gen != self._player_selection_gen or self._live_player_mode_pair() != (selected_player, mode_pref):
                return
            if web_bridge is not self.web_bridge:
                return
            self._web_bridge_status_cache = web_status
            was_empty = self._current_snapshot is None or not self._current_track_key
            self._splayer_status_cache = splayer_status
            self._splayer_switch_freezing = False
            self._switch_freeze_retired_gen = -1
            self._empty_poll_since = None
            self._current_snapshot = chosen
            new_key = chosen.track.identity_key
            if was_empty:
                # New non-empty playback session started/resumed: invalidates any queued clear!
                self._playback_gen += 1
            if new_key != self._current_track_key:
                if not was_empty:
                    self._playback_gen += 1
                self._current_track_key = new_key
                self._current_lyric = None
                self._current_cover_bytes = self._cover_cache.get(new_key, b"") if new_key else b""
                self._lyric_revision += 1
                self._last_splayer_lyric_rev = -1
                track_changed = bool(new_key)
                track_changed_gen = self._playback_gen
            elif (
                chosen.super_mode
                and splayer_rev != self._last_splayer_lyric_rev
            ):
                splayer_lyric_updated = True

        if track_changed:
            self._schedule_track_resolution(
                chosen,
                splayer_lyric=splayer_lyric,
                splayer_rev=splayer_rev,
                expected_sel_gen=sel_gen,
            )
            self._ui_queue.put(
                ("track_changed", {"track_key": chosen.track.identity_key, "playback_gen": track_changed_gen})
            )
        elif splayer_lyric_updated:
            self._schedule_lyric_fetch(
                chosen,
                splayer_lyric=splayer_lyric,
                splayer_rev=splayer_rev,
                expected_sel_gen=sel_gen,
            )

    # ------------------------------------------------------------------
    # Async Lyric + Cover Resolution (Worker Threads, Generation-Guarded)
    # ------------------------------------------------------------------

    def _schedule_track_resolution(
        self,
        snapshot: PlaybackSnapshot,
        *,
        splayer_lyric: ParsedLyric | None = None,
        splayer_rev: int | None = None,
        expected_sel_gen: int | None = None,
    ) -> None:
        self._schedule_lyric_fetch(
            snapshot,
            splayer_lyric=splayer_lyric,
            splayer_rev=splayer_rev,
            expected_sel_gen=expected_sel_gen,
        )
        self._schedule_cover_fetch(snapshot, expected_sel_gen=expected_sel_gen)

    def _schedule_lyric_fetch(
        self,
        snapshot: PlaybackSnapshot,
        *,
        splayer_lyric: ParsedLyric | None = None,
        splayer_rev: int | None = None,
        force_online: bool = False,
        expected_sel_gen: int | None = None,
    ) -> None:
        track = snapshot.track
        if not track.is_valid:
            return
        with self._state_lock:
            if expected_sel_gen is not None and expected_sel_gen != self._player_selection_gen:
                return
            sel_gen = self._player_selection_gen
            self._lyric_fetch_seq += 1
            seq = self._lyric_fetch_seq
            self._lyric_fetch_inflight_key = track.identity_key
            if splayer_rev is not None:
                self._last_splayer_lyric_rev = splayer_rev

        settings_snap = self.config.snapshot()
        lyrics_cfg = settings_snap.get("lyrics", {}) or {}
        show_vocals = bool(lyrics_cfg.get("show_vocalizations", True))
        local_dirs = list(lyrics_cfg.get("local_repo_dirs") or [])
        auto_writeback = bool((settings_snap.get("splayer", {}) or {}).get("auto_writeback_lyrics", False))

        def _worker() -> None:
            resolved: ParsedLyric | None = None
            fetch_failed = False
            try:
                # 1. Manual user override ALWAYS wins (unless explicitly restoring online)
                if not force_online:
                    resolved = load_local_lyrics(track, show_vocalizations=show_vocals)

                # 2. Native SPlayer lyrics in Super Mode (atomic state + track/generation guard before writeback)
                if resolved is None and snapshot.super_mode and not force_online:
                    sp_lyr = splayer_lyric
                    if sp_lyr is None:
                        bridge = self.splayer_bridge
                        if hasattr(bridge, "get_atomic_state"):
                            live_snap, live_lyr, _live_rev = bridge.get_atomic_state()
                            if (
                                live_snap is not None
                                and live_snap.track.identity_key == track.identity_key
                            ):
                                sp_lyr = live_lyr
                        else:
                            cand_lyr = bridge.lyric
                            if cand_lyr is not None and (
                                not cand_lyr.source_track_id
                                or cand_lyr.source_track_id == track.identity_key
                            ):
                                sp_lyr = cand_lyr
                    if (
                        sp_lyr is not None
                        and (not sp_lyr.source_track_id or sp_lyr.source_track_id == track.identity_key)
                        and (sp_lyr.lines or sp_lyr.is_instrumental)
                    ):
                        resolved = sp_lyr
                        if auto_writeback and sp_lyr.lines:
                            wb_key = f"{track.identity_key}:{sp_lyr.body_sha256}"
                            with self._state_lock:
                                is_current_task = (
                                    seq == self._lyric_fetch_seq
                                    and sel_gen == self._player_selection_gen
                                    and self._current_track_key == track.identity_key
                                )
                                already_done = wb_key in self._writeback_done_keys
                            if is_current_task and not already_done:
                                try:
                                    writeback_splayer_lyrics(track, sp_lyr, local_repo_dirs=local_dirs)
                                    with self._state_lock:
                                        self._writeback_done_keys.add(wb_key)
                                except Exception as wb_exc:
                                    self.logger.warning("SPlayer auto-writeback skipped: %s", wb_exc)

                # 3. Local audio sibling or configured local lyric repository folders
                if resolved is None and not force_online:
                    resolved = find_local_lyrics(track, local_dirs, show_vocalizations=show_vocals)

                # 4. Online lyric providers with strict translation verification
                if resolved is None:
                    with self._state_lock:
                        if (
                            seq != self._lyric_fetch_seq
                            or sel_gen != self._player_selection_gen
                            or self._current_track_key != track.identity_key
                        ):
                            if seq == self._lyric_fetch_seq and self._lyric_fetch_inflight_key == track.identity_key:
                                self._lyric_fetch_inflight_key = ""
                            return
                    if snapshot.super_mode and not force_online:
                        resolved = self.splayer_bridge.resolve_lyrics(self.lyric_engine, settings_snap)
                    else:
                        resolved = self.lyric_engine.find(track, settings_snap, force=force_online)
                    if (
                        resolved is not None
                        and resolved.source_track_id
                        and resolved.source_track_id != track.identity_key
                    ):
                        resolved = None
            except Exception as exc:
                fetch_failed = True
                self.logger.warning("Lyric resolution failed for %s: %s", track.title, exc)
                resolved = None

            with self._state_lock:
                if seq == self._lyric_fetch_seq and self._lyric_fetch_inflight_key == track.identity_key:
                    self._lyric_fetch_inflight_key = ""
                if (
                    seq != self._lyric_fetch_seq
                    or sel_gen != self._player_selection_gen
                    or self._current_track_key != track.identity_key
                ):
                    return
                if resolved is None:
                    if (
                        splayer_rev is not None
                        and self._current_lyric is not None
                        and self._current_lyric.source_track_id == track.identity_key
                        and not getattr(self.splayer_bridge, "lyric_empty", False)
                    ):
                        return
                    if (
                        not fetch_failed
                        and (
                            not snapshot.super_mode
                            or force_online
                            or bool(getattr(self.splayer_bridge, "lyric_empty", False))
                        )
                    ):
                        resolved = ParsedLyric(
                            lines=[],
                            provider="none",
                            is_instrumental=False,
                            source_track_id=track.identity_key,
                        )
                self._current_lyric = resolved
                self._lyric_revision += 1

        threading.Thread(target=_worker, name="Wuxian-Lyric-Fetch", daemon=True).start()

    def _schedule_cover_fetch(
        self,
        snapshot: PlaybackSnapshot,
        *,
        expected_sel_gen: int | None = None,
    ) -> None:
        track = snapshot.track
        if not track.is_valid:
            return
        with self._state_lock:
            if expected_sel_gen is not None and expected_sel_gen != self._player_selection_gen:
                return
            sel_gen = self._player_selection_gen
            cached = self._cover_cache.get(track.identity_key)
            if cached:
                self._cover_cache.move_to_end(track.identity_key)
                self._current_cover_bytes = cached
                if self._cover_fetch_inflight_key == track.identity_key:
                    self._cover_fetch_inflight_key = ""
                return
            self._cover_fetch_seq += 1
            seq = self._cover_fetch_seq
            self._cover_fetch_inflight_key = track.identity_key

        allow_local = bool(snapshot.super_mode)

        def _worker() -> None:
            raw = b""
            try:
                if track.cover_local_path:
                    p = Path(track.cover_local_path)
                    if p.is_file() and not p.is_symlink() and p.stat().st_size <= _MAX_LOCAL_COVER_BYTES:
                        raw = p.read_bytes()
                if not raw and track.cover_url:
                    raw = fetch_remote_cover_bytes(track.cover_url, allow_localhost=allow_local)
                if not raw:
                    fallback_url = fetch_fallback_cover_url(track)
                    if fallback_url:
                        raw = fetch_remote_cover_bytes(fallback_url, allow_localhost=False)
            except Exception as exc:
                self.logger.warning("Album cover fetch failed: %s", exc)
                raw = b""

            with self._state_lock:
                if seq == self._cover_fetch_seq and self._cover_fetch_inflight_key == track.identity_key:
                    self._cover_fetch_inflight_key = ""
                if not raw:
                    return
                self._cover_cache[track.identity_key] = raw
                self._cover_cache.move_to_end(track.identity_key)
                while len(self._cover_cache) > self._cover_cache_capacity:
                    self._cover_cache.popitem(last=False)
                if (
                    seq == self._cover_fetch_seq
                    and sel_gen == self._player_selection_gen
                    and self._current_track_key == track.identity_key
                ):
                    self._current_cover_bytes = raw
                    self._ui_queue.put(("cover_updated", {"track_key": track.identity_key}))

        threading.Thread(target=_worker, name="Wuxian-Cover-Fetch", daemon=True).start()

    # ------------------------------------------------------------------
    # Qt Main-Thread 60fps/30fps Frame Dispatch & UI Sync
    # ------------------------------------------------------------------

    def _apply_render_cache_limits(self, retro_mode: bool) -> None:
        # Cover workers insert under the same lock, including requests started before the switch.
        with self._state_lock:
            self._cover_cache_capacity = 2 if retro_mode else _COVER_CACHE_CAPACITY
            while len(self._cover_cache) > self._cover_cache_capacity:
                self._cover_cache.popitem(last=False)
        QPixmapCache.setCacheLimit(4096 if retro_mode else 32768)

    def _on_gpu_auto_optimized(self, status: dict[str, Any]) -> None:
        if self._closed or not status.get("auto_optimized"):
            return
        tray = self.main_window.tray_icon
        if tray is not None and tray.isVisible():
            tray.showMessage(
                "已自动优化歌词渲染",
                "后台实测显卡性能偏低，已启用轻量局部重绘。可在播放页或设置中强行启用 GPU。",
                tray.MessageIcon.Information, 6000,
            )

    def _sync_render_settings(self) -> None:
        status = self.overlay_manager.gpu_status()
        retro_mode = status["retro_mode"]
        if getattr(self, "_retro_cache_mode", None) != retro_mode:
            self._apply_render_cache_limits(retro_mode)
            self._retro_cache_mode = retro_mode
        self.main_window.update_gpu_status(status)
        self._render_timer.setTimerType(
            Qt.TimerType.CoarseTimer if status["retro_mode"] else Qt.TimerType.PreciseTimer
        )
        if self._render_timer.interval() in (_IDLE_TICK_MS, _RETRO_IDLE_TICK_MS):
            interval = _RETRO_IDLE_TICK_MS if retro_mode else _IDLE_TICK_MS
        else:
            interval = self.overlay_manager.active_render_interval_ms()
        if self._render_timer.interval() != interval:
            self._render_timer.setInterval(interval)


    def _on_render_tick(self) -> None:
        if self._closed:
            return

        self._drain_ui_queue()

        with self._state_lock:
            snapshot = self._current_snapshot
            lyric = self._current_lyric
            cover_bytes = self._current_cover_bytes
            lyric_rev = self._lyric_revision
            playback_gen = self._playback_gen
            switch_freezing = self._splayer_switch_freezing
            splayer_status = dict(self._splayer_status_cache)

        snap_cfg = self._get_config_snapshot()
        general = snap_cfg.get("general", {}) or {}
        retro_mode = bool(general.get("retro_mode", False))
        overlays_cfg = snap_cfg.get("overlays", {}) or {}
        lyrics_cfg = snap_cfg.get("lyrics", {}) or {}

        # P1-02: keep MainWindow's TypographyHierarchyDialog synced with raw track lyrics
        if lyric_rev != self._last_synced_lyric_rev:
            self._last_synced_lyric_rev = lyric_rev
            self._sync_main_window_lyric_lines(lyric)

        pause_hide_enabled = bool(general.get("pause_hide_enabled", True))
        pause_hide_seconds = float(general.get("pause_hide_seconds", 45))
        global_offset_ms = int(lyrics_cfg.get("global_offset_ms", 0))
        track_offsets = lyrics_cfg.get("track_offsets_ms") or {}

        enabled_modes = self.overlay_manager.enabled_modes
        has_active_playback = snapshot is not None and snapshot.track.is_valid

        # Do not dispatch frames faster than the active overlay timers.
        desired_interval = (
            self.overlay_manager.active_render_interval_ms()
            if has_active_playback and snapshot.is_playing and enabled_modes
            else (_RETRO_IDLE_TICK_MS if retro_mode else _IDLE_TICK_MS)
        )
        if self._render_timer.interval() != desired_interval:
            self._render_timer.setInterval(desired_interval)

        climax_energy = 0.0
        tp_cfg = overlays_cfg.get("teleprompter", {}) or {}
        if (
            has_active_playback
            and not retro_mode
            and snapshot.is_playing
            and not self._manual_output_paused
            and "teleprompter" in enabled_modes
            and (
                bool(tp_cfg.get("climax_boost_enabled", False))
                or bool(tp_cfg.get("audio_emphasis_enabled", False))
            )
        ):
            try:
                climax_energy = float(self.platform.climax_meter.sample_energy())
            except Exception:
                climax_energy = 0.0

        # Apply non-destructive intro display mode projection (raw `_current_lyric` stays intact for editor!)
        projected_lyric = lyric
        if lyric is not None and snapshot is not None and snapshot.track.is_valid:
            intro_mode = str(lyrics_cfg.get("intro_display_mode", "full") or "full").strip().lower()
            if intro_mode != "full":
                cache_key = (lyric_rev, intro_mode, snapshot.track.identity_key)
                if self._intro_filter_cache_key != cache_key:
                    self._intro_filter_cache_doc = filter_lyric_document_for_intro_mode(
                        lyric,
                        intro_mode,
                        snapshot.track,
                    )
                    self._intro_filter_cache_key = cache_key
                projected_lyric = self._intro_filter_cache_doc

        frames: dict[OverlayModeId, ActiveLyricFrame] = {}
        if has_active_playback and snapshot is not None:
            if switch_freezing:
                # P2-01: While waiting for SPlayer's next track during a track switch, stop
                # extrapolating old-track lines and smoothly retire outgoing active lines once.
                if self._switch_freeze_retired_gen != playback_gen:
                    self._switch_freeze_retired_gen = playback_gen
                    tp_win = getattr(self.overlay_manager, "_teleprompter", None)
                    prep_fn = getattr(tp_win, "prepare_track_switch", None) if tp_win is not None else None
                    if callable(prep_fn):
                        try:
                            prep_fn(f"__splayer_switch__:{playback_gen}")
                        except Exception as exc:
                            self.logger.warning("Teleprompter switch-freeze retire failed: %s", exc)
            else:
                # P1-04: Synchronously run track-switch cleanup & new-track random style BEFORE
                # building/dispatching the first frame of a new `playback_gen`!
                if playback_gen != self._rendered_playback_gen:
                    self._prepare_overlays_for_track_change(snapshot.track.identity_key, playback_gen)

                identity = snapshot.track.identity_key
                track_offset = int(track_offsets.get(identity, 0))
                splayer_offset = int(self.splayer_bridge.lyric_offset_ms) if snapshot.super_mode else 0
                combined_offset = global_offset_ms + track_offset + splayer_offset

                instrumental_hold_sec = int(lyrics_cfg.get("instrumental_card_hold_sec", 8))

                for mode_id in ALL_OVERLAY_MODES:
                    m_cfg = overlays_cfg.get(mode_id, {}) or {}
                    frame_cfg = {
                        "bilingual_mode": m_cfg.get("bilingual_mode", "bilingual"),
                        "min_stay_ms": 0,
                        "offset_ms": combined_offset,
                        "pause_hide_enabled": pause_hide_enabled,
                        "pause_hide_seconds": pause_hide_seconds,
                        "instrumental_card_hold_sec": instrumental_hold_sec,
                    }
                    frames[mode_id] = self.clock_engine.build_mode_frame(
                        mode_id,
                        snapshot,
                        projected_lyric,
                        cover_bytes,
                        frame_cfg,
                        lyric_rev,
                        climax_energy,
                    )

                if not self._manual_output_paused:
                    self._playback_active_on_overlays = True
                    self.overlay_manager.dispatch_frames(frames)
                elif self._playback_active_on_overlays:
                    self._hide_overlays_for_manual_pause()
        elif self._playback_active_on_overlays:
            self._on_playback_cleared(playback_gen)

        # Throttled MainWindow hero card & SPlayer status refresh
        now = time.monotonic()
        ui_interval = 1.0 if retro_mode else _UI_SYNC_INTERVAL_SEC
        if not switch_freezing and now - self._last_ui_sync_mono >= ui_interval:
            self._last_ui_sync_mono = now
            hero_frame = (
                frames.get("teleprompter")
                or frames.get("desktop_bar")
                or frames.get("dynamic_island")
            )
            self.main_window.update_now_playing(
                snapshot,
                hero_frame,
                lyric_provider=lyric.provider if lyric is not None else "",
                is_word_by_word=bool(lyric is not None and lyric.is_word_by_word),
                cover_bytes=cover_bytes,
            )

        if now - self._last_splayer_ui_mono >= 1.0:
            self._last_splayer_ui_mono = now
            sp_enabled = bool(self.config.get("splayer", "enabled", default=True))
            self.main_window.update_splayer_status(splayer_status, enabled=sp_enabled)
            with self._state_lock:
                web_status = dict(self._web_bridge_status_cache)
            self.main_window.update_web_bridge_status(web_status)

    def _get_config_snapshot(self) -> dict[str, Any]:
        """P2-06: revision-cached config snapshot avoiding 60fps deep-copy overhead."""
        rev = getattr(self.config, "revision", None)
        if rev is not None and rev == self._cached_cfg_rev and self._cached_cfg_snap is not None:
            return self._cached_cfg_snap
        snap = self.config.snapshot()
        if rev is not None:
            self._cached_cfg_rev = rev
            self._cached_cfg_snap = snap
        return snap

    def _sync_main_window_lyric_lines(self, lyric: ParsedLyric | None) -> None:
        """P1-02: publish raw (index, text) rows to MainWindow for TypographyHierarchyDialog."""
        fn = getattr(self.main_window, "set_current_lyric_lines", None)
        if not callable(fn):
            return
        rows = [(i, ln.text) for i, ln in enumerate(lyric.lines)] if (lyric is not None and lyric.lines) else []
        try:
            fn(rows)
        except Exception as exc:
            self.logger.warning("Failed updating MainWindow lyric lines: %s", exc)

    def _call_overlay_clear_playback(self, *, graceful: bool = True) -> None:
        clear_fn = getattr(self.overlay_manager, "clear_playback", None)
        if callable(clear_fn):
            try:
                sig = inspect.signature(clear_fn)
                if "graceful" in sig.parameters or any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                ):
                    clear_fn(graceful=graceful)
                else:
                    clear_fn()
            except (TypeError, ValueError):
                clear_fn()
        else:
            self.overlay_manager.clear_all_lyrics()

    def _clear_playback_surfaces(self) -> None:
        """Reset GUI-owned playback clock, overlay windows, and hero card without touching shared track state."""
        self._playback_active_on_overlays = False
        self._last_synced_lyric_rev = -1
        self._sync_main_window_lyric_lines(None)
        self.clock_engine.clear_playback()
        self._call_overlay_clear_playback(graceful=True)
        self.main_window.update_now_playing(
            None,
            None,
            lyric_provider="",
            is_word_by_word=False,
            cover_bytes=b"",
        )

    def _on_playback_cleared(self, generation: int) -> None:
        """Generation-guarded GUI-thread clear so a queued clear NEVER wipes a freshly resumed track (P1-R3)."""
        if self._closed:
            return
        with self._state_lock:
            if generation != self._playback_gen or self._current_snapshot is not None:
                return
        self._clear_playback_surfaces()

    def clear_playback(self) -> None:
        """Explicitly clear playback state, reset clock cursors, and clear/hide all overlays."""
        with self._state_lock:
            self._current_snapshot = None
            self._current_track_key = ""
            self._current_lyric = None
            self._current_cover_bytes = b""
            self._lyric_fetch_seq += 1
            self._cover_fetch_seq += 1
            self._lyric_fetch_inflight_key = ""
            self._cover_fetch_inflight_key = ""
            self._lyric_revision += 1
            self._last_splayer_lyric_rev = -1
            self._empty_poll_since = None
            self._splayer_switch_freezing = False
            self._playback_gen += 1
        self._switch_freeze_retired_gen = -1
        self._clear_playback_surfaces()

    def _prepare_overlays_for_track_change(self, track_key: str, playback_gen: int) -> None:
        """Synchronously clear stale frames, retire outgoing lines, and apply new-track styles (P1-04)."""
        if not track_key or playback_gen == self._rendered_playback_gen:
            return
        self._rendered_playback_gen = playback_gen
        on_track_fn = getattr(self.overlay_manager, "on_track_changed", None) or getattr(
            self.overlay_manager, "discard_stale_track_frames", None
        )
        if callable(on_track_fn):
            try:
                on_track_fn(track_key)
            except Exception as exc:
                self.logger.warning("Overlay track switch hook failed: %s", exc)
        preserve_manual = bool(self._manual_font_override_track_key == track_key)
        if preserve_manual and self._last_random_track_key == track_key:
            return
        self._recompute_track_visual_override(
            reroll_random=not preserve_manual or (self._last_random_track_key != track_key),
            preserve_manual_font=preserve_manual,
        )

    def _drain_ui_queue(self) -> None:
        while not self._ui_queue.empty():
            try:
                event_type, payload = self._ui_queue.get_nowait()
            except queue.Empty:
                break
            self._handle_ui_event(event_type, payload)

    def _handle_ui_event(self, event_type: str, payload: dict[str, Any]) -> None:
        if event_type == "track_changed":
            with self._state_lock:
                cur_key = self._current_track_key
                cur_gen = self._playback_gen
            ev_key = str(payload.get("track_key") or "") if isinstance(payload, dict) else ""
            ev_gen = payload.get("playback_gen") if isinstance(payload, dict) else None
            if ev_key and ev_key != cur_key:
                return
            if ev_gen is not None and int(ev_gen) != cur_gen:
                return
            target_gen = int(ev_gen) if ev_gen is not None else cur_gen
            if target_gen == self._rendered_playback_gen:
                return
            self._prepare_overlays_for_track_change(cur_key, target_gen)
        elif event_type == "cover_updated":
            with self._state_lock:
                cur_key = self._current_track_key
                cur_gen = self._playback_gen
            ev_key = str(payload.get("track_key") or "") if isinstance(payload, dict) else ""
            if ev_key and ev_key != cur_key:
                return
            if cur_key and cur_gen != self._rendered_playback_gen:
                self._prepare_overlays_for_track_change(cur_key, cur_gen)
                return
            self._recompute_track_visual_override(reroll_random=False)
        elif event_type == "playback_cleared":
            gen = payload.get("generation")
            if gen is not None:
                self._on_playback_cleared(int(gen))
            else:
                with self._state_lock:
                    cur_gen = self._playback_gen
                self._on_playback_cleared(cur_gen)
        elif event_type == "community_status":
            self.main_window.update_community_status(self.community_manager.status())
        elif event_type == "community_progress":
            self.main_window.set_community_busy(
                str(payload.get("message") or "正在下载社区插件…"),
                received=int(payload.get("received") or 0),
                total=int(payload.get("total") or 0),
            )
        elif event_type == "community_installed":
            # Legacy single-phase fallback: load sandboxed Qt plugin strictly on the GUI main thread!
            self._community_install_busy = False
            try:
                self.community_manager.load()
                status = self.community_manager.status()
                self.main_window.update_community_status(status)
                if payload.get("open_after"):
                    self.open_community_plaza()
            except Exception as exc:
                self.logger.error("Community plugin post-install load failed: %s", exc)
                self.main_window.update_community_status(self.community_manager.status())
                self.main_window.set_community_message(f"社区插件加载失败：{exc}", is_error=True)
        elif event_type == "community_error":
            self._community_install_busy = False
            self.main_window.update_community_status(self.community_manager.status())
            self.main_window.set_community_message(str(payload.get("error") or "操作失败"), is_error=True)
        elif event_type == "community_auto_update":
            self._finish_community_auto_update(payload["manifest"])
        elif event_type == "community_update_checked":
            self.main_window.update_community_status(self.community_manager.status())
            manifest = payload.get("manifest")
            if manifest is None:
                self.main_window.set_community_update_available()
                self.main_window.set_community_message("✓ 巴士乐友广场插件已是最新版本。")
            else:
                ret = QMessageBox.question(
                    self.main_window,
                    "发现社区插件更新",
                    f"检测到「{manifest.name}」新版本 v{manifest.version}，是否立即下载升级？（本地登录状态将自动保留）",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.Yes,
                )
                if ret == QMessageBox.StandardButton.Yes:
                    self.install_community_plugin(manifest=manifest, open_after=False)
        elif event_type == "app_update_progress":
            self.main_window.set_app_update_progress(
                int(payload.get("received") or 0),
                int(payload.get("total") or 0),
            )
        elif event_type == "app_update_checked":
            self._update_check_busy = False
            candidate = payload.get("candidate")
            self._latest_preview_candidate = payload.get("preview_candidate")
            self.main_window.set_app_preview_update_result(self._latest_preview_candidate)
            error = str(payload.get("error") or "")
            if error:
                self.main_window.set_app_update_result(self._latest_update_candidate, error=error)
                return
            if candidate != self._latest_update_candidate:
                self._staged_app_update = None
            self._latest_update_candidate = candidate
            if candidate is not None or not payload.get("silent_if_latest"):
                self.main_window.set_app_update_result(candidate)
            self._refresh_update_banner()
            self._stage_app_update_if_enabled()
        elif event_type == "app_update_staged":
            candidate = payload["candidate"]
            if self._auto_staging_version != candidate.version:
                return
            self._auto_staging_version = ""
            install_now, self._install_after_staging = self._install_after_staging, False
            if self._closed or candidate != self._latest_update_candidate:
                return
            artifact = payload.get("artifact")
            if artifact is not None:
                self._staged_app_update = (Path(artifact), candidate)
            if self._update_install_busy:
                return
            if install_now and artifact is not None:
                self.download_and_apply_app_update()
            else:
                self.main_window.set_app_update_result(candidate)
                self._refresh_update_banner()
        elif event_type == "app_update_applied":
            ok = bool(payload.get("ok"))
            msg = str(payload.get("message") or "")
            should_exit = bool(payload.get("should_exit"))
            self._update_install_busy = False
            preview = bool(payload.get("preview"))
            if preview:
                if ok:
                    self._latest_preview_candidate = None
                self.main_window.set_app_preview_update_result(self._latest_preview_candidate)
            else:
                self._staged_app_update = None
                if ok:
                    self._latest_update_candidate = None
            if ok:
                self._applied_update_on_exit = should_exit
            self.main_window.set_app_update_result(
                self._latest_update_candidate, info_message=msg if ok else "", error="" if ok else msg
            )
            if not preview:
                self._refresh_update_banner()
            if ok and should_exit:
                # Never block relaunch shutdown with a modal QMessageBox (P1-R1):
                # display a non-blocking status notification and exit promptly.
                status_msg = msg or "更新已就绪，正在退出旧版本以启动新版本…"
                try:
                    sb = self.main_window.statusBar()
                    if sb is not None:
                        sb.showMessage(status_msg, 4000)
                except Exception:
                    pass
                try:
                    tray = getattr(self.main_window, "tray_icon", None)
                    if tray is not None and tray.isVisible():
                        tray.showMessage("版本更新", status_msg, tray.MessageIcon.Information, 3000)
                except Exception:
                    pass
                QTimer.singleShot(120, self.quit)
            elif ok and msg:
                self.main_window.statusBar().showMessage(msg, 6000)

    @property
    def manual_output_paused(self) -> bool:
        return self._manual_output_paused

    def _hide_overlays_for_manual_pause(self) -> None:
        self._playback_active_on_overlays = False
        fade_fn = getattr(self.overlay_manager, "graceful_fade_out_all", None)
        if callable(fade_fn):
            fade_fn()
            return
        self._call_overlay_clear_playback(graceful=True)

    def set_manual_output_paused(self, paused: bool) -> None:
        """Manually pause or resume floating overlay output without stopping media tracking."""
        new_state = bool(paused)
        if new_state == self._manual_output_paused:
            return
        self._manual_output_paused = new_state
        if new_state:
            self._hide_overlays_for_manual_pause()
        else:
            self.overlay_manager.apply_settings()

    def _read_configured_tp_font(self, snap: dict[str, Any] | None = None) -> tuple[str, bool, bool, str]:
        data = snap if isinstance(snap, dict) else self.config.snapshot()
        tp = (data.get("overlays") or {}).get("teleprompter") or {}
        fl = data.get("font_library") or {}
        return (
            str(tp.get("font_family") or "").strip(),
            bool(tp.get("font_bold", False)),
            bool(tp.get("font_italic", False)),
            str(fl.get("active_preset") or "").strip(),
        )

    def _read_random_font_pool_key(self, snap: dict[str, Any] | None = None) -> tuple[str, tuple[str, ...]]:
        data = snap if isinstance(snap, dict) else self.config.snapshot()
        fl = data.get("font_library") or {}
        scope = str(fl.get("random_font_scope", "all") or "all").strip().lower()
        raw_fams = fl.get("random_font_families") or []
        fams = tuple(str(f).strip() for f in raw_fams if isinstance(f, str) and str(f).strip())
        return scope, fams

    def _resolve_random_font_candidates(
        self,
    ) -> tuple[list[str], dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
        font_lib = self.config.get("font_library", default={}) or {}
        if not isinstance(font_lib, dict):
            font_lib = {}
        presets = font_lib.get("presets") or {}
        if not isinstance(presets, dict):
            presets = {}
        preset_by_family: dict[str, dict[str, Any]] = {}
        for pname, pdata in presets.items():
            if isinstance(pdata, dict):
                preset_by_family[str(pname)] = pdata
                pfam = str(pdata.get("font_family") or "").strip()
                if pfam:
                    preset_by_family.setdefault(pfam, pdata)

        font_scope = str(font_lib.get("random_font_scope", "all") or "all").strip().lower()
        raw_families = font_lib.get("random_font_families") or []
        picked_pool = [str(f).strip() for f in raw_families if isinstance(f, str) and str(f).strip()]

        # Query each family at most once per pool, including aliases and CJK duplicates.
        excluded: dict[str, bool] = {}

        def skip(family: str) -> bool:
            if family not in excluded:
                excluded[family] = _skip_random_font(family)
            return excluded[family]

        try:
            installed_list = [f for f in QFontDatabase.families() if not skip(f)]
            installed_families = set(installed_list)
        except Exception:
            installed_list = []
            installed_families = set()

        try:
            cjk_list = [
                f
                for f in QFontDatabase.families(QFontDatabase.WritingSystem.SimplifiedChinese)
                if not skip(f)
            ]
        except Exception:
            cjk_list = []

        custom_fams = [
            f
            for f in getattr(self, "_registered_custom_font_families", ())
            if isinstance(f, str) and f.strip() and not skip(f)
        ]
        custom_fams_set = set(custom_fams)
        available_families = installed_families | custom_fams_set | set(cjk_list)

        candidates: list[str] = []
        if font_scope == "picked":
            # P1-06 & P1-1: strictly honor picked pool while rejecting symbol/CAD fonts and
            # presets/families resolving to uninstalled fonts when available_families is populated.
            if not picked_pool:
                return [], presets, preset_by_family
            seen_picked: set[str] = set()
            for fam in picked_pool:
                if not fam or fam in seen_picked:
                    continue
                matched = presets.get(fam) if isinstance(presets.get(fam), dict) else preset_by_family.get(fam)
                resolved_family = (
                    str(matched.get("font_family") or "").strip() or fam
                    if isinstance(matched, dict)
                    else fam
                )
                if not resolved_family or skip(resolved_family):
                    continue
                if available_families and resolved_family not in available_families:
                    continue
                seen_picked.add(fam)
                candidates.append(fam)
            return candidates, presets, preset_by_family

        # Scope "all": prioritize Simplified Chinese system fonts + user presets + registered custom
        # fonts so Chinese lyrics do not fall back to generic YaHei from Latin-only/CAD fonts.
        # Falls back to all non-symbol system fonts only when no CJK system fonts exist (e.g. EN CI).
        sys_pool = cjk_list if cjk_list else installed_list

        seen: set[str] = set()
        for fam in list(preset_by_family.keys()) + custom_fams + sys_pool:
            f_clean = str(fam).strip()
            if not f_clean or f_clean in seen:
                continue
            matched = presets.get(f_clean) if isinstance(presets.get(f_clean), dict) else preset_by_family.get(f_clean)
            resolved_family = (
                str(matched.get("font_family") or "").strip() or f_clean
                if isinstance(matched, dict)
                else f_clean
            )
            if not resolved_family or skip(resolved_family):
                continue
            if resolved_family not in available_families:
                continue
            seen.add(f_clean)
            candidates.append(f_clean)
        return candidates, presets, preset_by_family

    def _is_font_override_in_current_pool(self, override: dict[str, Any]) -> bool:
        fam = str(override.get("font_family") or "").strip()
        if not fam or _skip_random_font(fam):
            return False
        candidates, presets, preset_by_family = self._resolve_random_font_candidates()
        if not candidates:
            return False
        valid_families: set[str] = set()
        for cand in candidates:
            matched = presets.get(cand) if isinstance(presets.get(cand), dict) else preset_by_family.get(cand)
            resolved = (
                str(matched.get("font_family") or "").strip() or cand
                if isinstance(matched, dict)
                else cand
            )
            if resolved and not _skip_random_font(resolved):
                valid_families.add(resolved)
                if not _skip_random_font(cand):
                    valid_families.add(cand)
        return fam in valid_families

    def _pick_random_teleprompter_font_override(self) -> dict[str, Any]:
        candidates, presets, preset_by_family = self._resolve_random_font_candidates()
        if not candidates:
            return {}

        valid_entries: list[tuple[str, dict[str, Any] | None, str]] = []
        for cand in candidates:
            matched = presets.get(cand) if isinstance(presets.get(cand), dict) else preset_by_family.get(cand)
            resolved = (
                str(matched.get("font_family") or "").strip() or cand
                if isinstance(matched, dict)
                else cand
            )
            if not resolved or _skip_random_font(resolved):
                continue
            valid_entries.append((cand, matched if isinstance(matched, dict) else None, resolved))
        if not valid_entries:
            return {}

        current_fam = str(
            self._random_track_font_override.get("font_family")
            or self.config.get("overlays", "teleprompter", "font_family", default="")
            or ""
        ).strip()
        pick_pool = (
            [entry for entry in valid_entries if entry[2] != current_fam]
            if len(valid_entries) > 1 and current_fam
            else valid_entries
        )
        _chosen_cand, matched_preset, chosen_family = random.choice(pick_pool or valid_entries)
        result: dict[str, Any] = {"font_family": chosen_family}
        if isinstance(matched_preset, dict):
            if "bold" in matched_preset:
                result["font_bold"] = bool(matched_preset["bold"])
            if "italic" in matched_preset:
                result["font_italic"] = bool(matched_preset["italic"])
        return result

    def _recompute_track_visual_override(
        self,
        *,
        reroll_random: bool = False,
        apply: bool = True,
        preserve_manual_font: bool = False,
    ) -> dict[str, Any] | None:
        """Compute effective per-track Teleprompter visual override with strict precedence:

        Single-Song DIY (`song_styles[track.identity_key]`)
          > Cover-Color Follow (`overlays.teleprompter.cover_color_follow`)
          > Random Per-Song (`theme.random_palette_per_song` / `theme.random_font_per_song`)
          > Global Style (`config.json`).

        P1-01 STRICT 3-MODE ISOLATION:
        NEVER calls shared `overlay_manager.set_palette(...)`! Passes teleprompter-only
        `text_color`, `glow_color`, and optional `palette` strictly inside
        `overlay_manager.set_teleprompter_runtime_override(...)` so Desktop Bar and
        Dynamic Island remain 100% untouched.
        """
        with self._state_lock:
            track_key = self._current_track_key
            cover_bytes = self._current_cover_bytes

        snap = self._get_config_snapshot()
        theme_cfg = snap.get("theme", {}) or {}
        tp_cfg = (snap.get("overlays", {}) or {}).get("teleprompter", {}) or {}

        tp_override: dict[str, Any] = {}
        effective_palette: ThemePalette | None = None

        # Tier 3: Random Per-Song (font + color)
        track_switched = track_key != self._last_random_track_key
        if bool(theme_cfg.get("random_palette_per_song", False)):
            if reroll_random or track_switched or self._random_track_palette_override is None:
                scope = str(theme_cfg.get("random_color_scope", "warm") or "warm")
                rc_cfg = dict(theme_cfg.get("random_color_config") or {})
                rc_cfg["scope"] = str(rc_cfg.get("scope") or scope).strip().lower() or scope
                prev_id = (
                    self._random_track_palette_override.id
                    if self._random_track_palette_override is not None
                    else ""
                )
                if rc_cfg["scope"] == "preset":
                    self._random_track_palette_override = _synthesize_random_overlay_palette(
                        self._active_palette,
                        "preset",
                        previous_id=prev_id,
                        color_cfg=rc_cfg,
                    )
                else:
                    sampled_hex = sample_random_colors(rc_cfg, count=1)[0]
                    self._random_track_palette_override = _palette_from_accent_hex(
                        self._active_palette,
                        sampled_hex,
                        pid=f"random_{rc_cfg['scope']}_{sampled_hex.lstrip('#')}",
                        name=f"随曲配色 ({rc_cfg['scope']})",
                    )
            effective_palette = self._random_track_palette_override
            if effective_palette is not None:
                # P1-06: explicitly set text_color & glow_color so global colors never shadow random color
                tp_override["text_color"] = effective_palette.lyric_primary
                tp_override["glow_color"] = effective_palette.lyric_glow
                tp_override["palette"] = effective_palette
        else:
            self._random_track_palette_override = None

        cur_tp_font = self._read_configured_tp_font(snap)
        cur_font_pool_key = self._read_random_font_pool_key(snap)
        manual_font_changed = cur_tp_font != self._last_configured_tp_font
        pool_changed = cur_font_pool_key != self._last_random_font_pool_key
        self._last_configured_tp_font = cur_tp_font
        self._last_random_font_pool_key = cur_font_pool_key

        if manual_font_changed and not reroll_random:
            self._random_track_font_override = {}
            self._manual_font_override_track_key = track_key
        elif track_switched or reroll_random:
            if not (preserve_manual_font and self._manual_font_override_track_key == track_key):
                self._manual_font_override_track_key = None
        elif pool_changed:
            self._manual_font_override_track_key = None

        if bool(theme_cfg.get("random_font_per_song", False)):
            manual_holds_this_track = (
                self._manual_font_override_track_key is not None
                and self._manual_font_override_track_key == track_key
            )
            if manual_holds_this_track:
                self._random_track_font_override = {}
            else:
                need_pick = reroll_random or track_switched or not self._random_track_font_override
                if not need_pick and not self._is_font_override_in_current_pool(self._random_track_font_override):
                    need_pick = True
                if need_pick:
                    self._random_track_font_override = self._pick_random_teleprompter_font_override()
            tp_override.update(self._random_track_font_override)
        else:
            self._random_track_font_override = {}
            self._manual_font_override_track_key = None

        self._last_random_track_key = track_key

        # Tier 2: Cover-Color Follow (overrides Random Per-Song color when cover art is present)
        if (not (snap.get("general") or {}).get("retro_mode")
                and tp_cfg.get("cover_color_follow") and cover_bytes):
            cover_hex = extract_cover_lyric_color(cover_bytes)
            if cover_hex:
                cover_pal = _palette_from_accent_hex(
                    effective_palette or self._active_palette,
                    cover_hex,
                    pid=f"cover_follow_{cover_hex.lstrip('#')}",
                    name="封面取色",
                )
                effective_palette = cover_pal
                tp_override["text_color"] = cover_hex
                tp_override["glow_color"] = cover_hex
                tp_override["palette"] = cover_pal

        # Tier 1: Single-Song DIY (HIGHEST precedence — beats Cover Follow & Random Per-Song)
        diy = self.config.get_song_style(track_key) if track_key else {}
        if diy:
            diy_norm = ConfigManager._normalize_legacy_style_dict(diy)
            for k, v in diy.items():
                if k not in diy_norm and v is not None and v != "":
                    diy_norm[k] = v
            tp_override.update(diy_norm)
            if "text_color" in diy_norm or "glow_color" in diy_norm:
                base_pal = effective_palette or self._active_palette
                diy_text = str(diy_norm.get("text_color") or base_pal.lyric_primary)
                diy_glow = str(diy_norm.get("glow_color") or base_pal.lyric_glow)
                effective_palette = replace(
                    base_pal,
                    lyric_primary=diy_text,
                    lyric_highlight=diy_text,
                    lyric_glow=diy_glow,
                )
                tp_override["palette"] = effective_palette

        self._track_palette_override = (
            effective_palette
            if (effective_palette is not None and effective_palette != self._active_palette)
            else None
        )

        final_override = tp_override if tp_override else None
        override_changed = final_override != self._active_tp_runtime_override
        self._active_tp_runtime_override = final_override

        set_override_fn = getattr(self.overlay_manager, "set_teleprompter_runtime_override", None)
        if callable(set_override_fn):
            if override_changed or reroll_random:
                set_override_fn(final_override)
        elif override_changed:
            if final_override:
                for key in ("font_family", "font_bold", "font_italic"):
                    if key in final_override:
                        self.config.set("overlays", "teleprompter", key, final_override[key], save=False)
            if apply:
                self._apply_overlay_settings(changed_mode="teleprompter")
        return final_override

    def _apply_per_song_randomization(self) -> None:
        self._recompute_track_visual_override(reroll_random=True)

    def _on_typography_reroll_requested(self) -> None:
        """P2-03: bump ONLY typography_seed and refresh teleprompter without rerolling random color/font."""
        cur_seed = int(self.config.get("overlays", "teleprompter", "typography_seed", default=0) or 0)
        next_seed = (cur_seed + 1) & 0x7FFFFFFF
        if next_seed == 0:
            next_seed = 1
        self.config.set("overlays", "teleprompter", "typography_seed", next_seed, save=True)
        self._apply_overlay_settings(changed_mode="teleprompter")

    def _on_song_diy_changed(self) -> None:
        self._recompute_track_visual_override(reroll_random=False)

    def _on_screen_calibrate_requested(self) -> None:
        cal_fn = getattr(self.overlay_manager, "get_screen_calibration_info", None)
        info: dict[str, Any] = {}
        if callable(cal_fn):
            try:
                info = dict(cal_fn() or {})
            except Exception as exc:
                self.logger.warning("Screen calibration failed: %s", exc)
        if info:
            # P2-01: OverlayManager.get_screen_calibration_info() returns `screen_name`
            name = str(info.get("screen_name") or info.get("name") or "主屏幕")
            geom = info.get("geometry") or info.get("geom") or ()
            w = int(geom[2]) if isinstance(geom, (list, tuple)) and len(geom) >= 4 else int(info.get("width") or 0)
            h = int(geom[3]) if isinstance(geom, (list, tuple)) and len(geom) >= 4 else int(info.get("height") or 0)
            scale = int(info.get("scale_pct") or 100)
            hz = float(info.get("hz") or 60.0)
            detail = f"{name} · {w}×{h} ({scale}% · {hz:.0f}Hz)" if (w and h) else name
            if hasattr(self.main_window, "set_screen_calibration_info"):
                self.main_window.set_screen_calibration_info(detail)
            elif hasattr(self.main_window, "display_area_card") and hasattr(
                self.main_window.display_area_card, "set_calibration_detail"
            ):
                self.main_window.display_area_card.set_calibration_detail(detail)

    def _on_panel_topmost_changed(self, enabled: bool) -> None:
        topmost = bool(enabled)
        self.config.set("general", "panel_topmost", topmost, save=True)
        try:
            was_visible = self.main_window.isVisible()
            self.main_window.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, topmost)
            if was_visible:
                self.main_window.show()
        except Exception as exc:
            self.logger.warning("Failed to update panel topmost flag: %s", exc)

    # ------------------------------------------------------------------
    # Settings, Playback Commands & Dialog Actions
    # ------------------------------------------------------------------

    def _apply_overlay_settings(self, changed_mode: str | None = None) -> None:
        apply_fn = self.overlay_manager.apply_settings
        if changed_mode in ALL_OVERLAY_MODES:
            try:
                sig = inspect.signature(apply_fn)
                if "changed_mode" in sig.parameters:
                    apply_fn(changed_mode=changed_mode)
                    return
            except (TypeError, ValueError):
                pass
        apply_fn()

    def _on_mode_settings_changed(self, mode_id: str) -> None:
        mode = mode_id if mode_id in ALL_OVERLAY_MODES else None
        self._consumed_mode_settings_signal = mode
        self.on_settings_changed(changed_mode=mode)

    def _on_main_window_settings_changed(self) -> None:
        enabled = self._silent_updates_enabled()
        if self._auto_silent_enabled != enabled:
            self._auto_silent_enabled = enabled
            self._refresh_update_banner()
            if enabled:
                self._stage_app_update_if_enabled()
        changed_mode = getattr(self.main_window, "last_changed_mode", None)
        if (
            self._consumed_mode_settings_signal is not None
            and changed_mode == self._consumed_mode_settings_signal
        ):
            self._consumed_mode_settings_signal = None
            return
        self._consumed_mode_settings_signal = None
        self.on_settings_changed(changed_mode=changed_mode)

    def _sync_splayer_ai_auto_save(self) -> None:
        try:
            bridge = getattr(self, "splayer_bridge", None)
            if bridge is not None:
                bridge.ai_auto_save_lyric = bool(
                    self.config.get("ai_workbench", "auto_save_lyric", default=True)
                )
        except Exception:
            pass

    def on_settings_changed(self, changed_mode: str | None = None) -> None:
        self._sync_splayer_ai_auto_save()
        if changed_mode in (None, "teleprompter"):
            self.clock_engine.min_stay_ms = 0
            self._recompute_track_visual_override(reroll_random=False, apply=False)
        if changed_mode is None:
            self.clock_engine.pause_hide_enabled = bool(
                self.config.get("general", "pause_hide_enabled", default=True)
            )
            self.clock_engine.pause_hide_seconds = float(
                self.config.get("general", "pause_hide_seconds", default=45)
            )
            self._intro_filter_cache_key = None

            new_filter, new_mode_pref, _sel_gen = self._sync_player_selection_state()
            need_clear = False
            with self._state_lock:
                if (
                    self._current_snapshot is not None
                    and not self.demo_mode
                    and not self._snapshot_matches_selected_player(
                        self._current_snapshot, new_filter, mode_preference=new_mode_pref
                    )
                ):
                    self._current_snapshot = None
                    self._current_track_key = ""
                    self._current_lyric = None
                    self._current_cover_bytes = b""
                    self._lyric_fetch_seq += 1
                    self._cover_fetch_seq += 1
                    self._lyric_fetch_inflight_key = ""
                    self._cover_fetch_inflight_key = ""
                    self._lyric_revision += 1
                    self._last_splayer_lyric_rev = -1
                    self._empty_poll_since = None
                    self._splayer_switch_freezing = False
                    self._switch_freeze_retired_gen = -1
                    self._playback_gen += 1
                    need_clear = True
            if need_clear:
                self._clear_playback_surfaces()
        self._apply_overlay_settings(changed_mode=changed_mode)

    def _on_theme_changed(self, palette: ThemePalette) -> None:
        self._active_palette = palette
        self._track_palette_override = None
        self._random_track_palette_override = None
        self.overlay_manager.set_palette(palette)
        try:
            if hasattr(self, "ai_workbench") and self.ai_workbench is not None:
                self.ai_workbench.apply_palette(palette)
        except Exception as exc:
            self.logger.warning("Failed applying palette to AI workbench: %s", exc)
        self._recompute_track_visual_override(reroll_random=False, apply=True)
        if self.demo_mode:
            self._demo_cover_bytes = _generate_demo_cover_png(palette)
            with self._state_lock:
                self._current_cover_bytes = self._demo_cover_bytes

    def _current_splayer_lyric_rev(self) -> int:
        bridge = self.splayer_bridge
        if hasattr(bridge, "get_atomic_state"):
            try:
                _sp_snap, _sp_lyr, sp_rev = bridge.get_atomic_state()
                return int(sp_rev)
            except Exception:
                pass
        try:
            return int(getattr(bridge, "lyric_revision", 0))
        except Exception:
            return 0

    def refetch_current_lyrics(self, *, force_online: bool = True) -> None:
        """Clear cached online lyrics and immediately refetch lyrics for the active track."""
        self._intro_filter_cache_key = None
        self.lyric_engine.clear_cache()
        with self._state_lock:
            snap = self._current_snapshot
            if snap is None or not snap.track.is_valid or self.demo_mode:
                return
        sp_rev = self._current_splayer_lyric_rev() if snap.super_mode else None
        self._schedule_lyric_fetch(snap, splayer_rev=sp_rev, force_online=bool(force_online))

    def _on_lyric_config_changed(self) -> None:
        self._intro_filter_cache_key = None
        self.lyric_engine.clear_cache()
        self.splayer_bridge.show_vocalizations = bool(
            self.config.get("lyrics", "show_vocalizations", default=True)
        )
        with self._state_lock:
            snap = self._current_snapshot
            self._last_splayer_lyric_rev = -1
        if snap is not None and snap.track.is_valid and not self.demo_mode:
            sp_rev = self._current_splayer_lyric_rev() if snap.super_mode else None
            self._schedule_lyric_fetch(snap, splayer_rev=sp_rev, force_online=False)

    def _on_splayer_config_changed(self) -> None:
        old_bridge = self.splayer_bridge
        new_bridge = self._create_splayer_bridge()
        self.splayer_bridge = new_bridge
        try:
            new_bridge.ai_auto_save_lyric = bool(
                self.config.get("ai_workbench", "auto_save_lyric", default=True)
            )
        except Exception:
            pass
        should_start = (
            not self.demo_mode
            and not self._closed
            and bool(self.config.get("splayer", "enabled", default=True))
        )
        with self._state_lock:
            self._splayer_reconfig_seq += 1
            seq = self._splayer_reconfig_seq

        def _reconfigure() -> None:
            with self._splayer_lifecycle_lock:
                try:
                    if hasattr(old_bridge, "shutdown"):
                        old_bridge.shutdown(blocking=True, join_timeout=3.5)
                    else:
                        old_bridge.close()
                except Exception as exc:
                    self.logger.warning("SPlayer bridge shutdown during reconfig failed: %s", exc)

                with self._state_lock:
                    still_latest = (not self._closed) and (seq == self._splayer_reconfig_seq)
                if should_start and still_latest:
                    try:
                        new_bridge.start(interval=0.25)
                    except OSError as exc:
                        self.logger.warning(
                            "SPlayer bridge port %s busy or unavailable (%s); continuing with polling fallback",
                            new_bridge.bridge_port,
                            exc,
                        )

        threading.Thread(target=_reconfigure, name="Wuxian-SPlayer-Reconfig", daemon=True).start()

    def _trigger_splayer_reconnect(self) -> None:
        if self.demo_mode:
            return

        def _worker() -> None:
            try:
                self.splayer_bridge.poll()
                st = self.splayer_bridge.status()
                with self._state_lock:
                    self._splayer_status_cache = st
            except Exception as exc:
                self.logger.warning("Manual SPlayer reconnect probe failed: %s", exc)

        threading.Thread(target=_worker, name="Wuxian-SPlayer-Probe", daemon=True).start()

    def send_playback_command(self, command: str) -> None:
        if self.demo_mode:
            with self._state_lock:
                now = time.monotonic()
                if command == "play_pause":
                    self._demo_playing = not self._demo_playing
                    self._demo_last_mono = now
                elif command == "previous":
                    self._demo_position_ms = max(0, self._demo_position_ms - 5000)
                    self._demo_last_mono = now
                elif command == "next":
                    self._demo_position_ms = (self._demo_position_ms + 5000) % max(1, self._demo_track.duration_ms)
                    self._demo_last_mono = now
            return

        with self._state_lock:
            snap = self._current_snapshot

        def _worker() -> None:
            try:
                sel, mode_pref = self._live_player_mode_pair()
                sel_low = sel.lower()
                if sel_low == "web_bridge" or (snap is not None and snap.source_backend == "web_bridge"):
                    self.web_bridge.send_command(command)
                    return
                allow_splayer = sel_low == "splayer" or (
                    sel_low in ("generic_music", "generic_all") and mode_pref != "normal"
                )
                if sel_low == "splayer" or (allow_splayer and snap is not None and snap.super_mode):
                    sp_cmd = {"play_pause": "toggle", "previous": "prev", "next": "next"}.get(command, command)
                    if self.splayer_bridge.send_command(sp_cmd) or sel_low == "splayer":
                        return
                self.platform.media_tracker.send_command(command)
            except Exception as exc:
                self.logger.warning("Playback command %r failed: %s", command, exc)

        threading.Thread(target=_worker, name="Wuxian-Media-Cmd", daemon=True).start()

    def open_lyric_editor(self) -> None:
        with self._state_lock:
            snap = self._current_snapshot
            lyric = self._current_lyric
        track = snap.track if snap is not None else TrackInfo()
        initial_lrc = ""
        if lyric is not None:
            if lyric.has_translation:
                initial_lrc = serialize_parsed_lyric_to_lrc(lyric)
            else:
                initial_lrc = lyric.raw_lrc or serialize_parsed_lyric_to_lrc(lyric)

        # Strictly capture `track` at editor open time (P0-04): NEVER re-read current active track!
        def _on_save(
            lrc_text: str,
            offset_ms: int,
            lyric_changed: bool | None = None,
        ) -> tuple[bool, str]:
            changed = (
                lrc_text.replace("\r\n", "\n") != initial_lrc.replace("\r\n", "\n")
                if lyric_changed is None
                else bool(lyric_changed)
            )
            ok = self.save_manual_lyrics_for_track(
                track,
                lrc_text,
                offset_ms,
                lyric_changed=changed,
            )
            if not ok:
                return False, (self._last_lyric_save_error or "未能保存手动歌词，请检查 LRC 格式。")
            return True, ""

        def _on_restore() -> None:
            self.restore_online_lyrics_for_track(track)

        dlg = LyricEditorDialog(
            track=track if track.is_valid else None,
            initial_lrc=initial_lrc,
            config=self.config,
            palette=self._active_palette,
            on_save=_on_save,
            on_restore_online=_on_restore,
            parent=self.main_window,
        )
        dlg.exec()

    def save_manual_lyrics_for_track(
        self,
        track: TrackInfo,
        lrc_text: str,
        offset_ms: int,
        lyric_changed: bool = True,
    ) -> bool:
        """Persist per-track offset and (only if lyric text changed) manual LRC for `track`.

        Returns True on success, False on validation/IO failure so the editor stays open.
        """
        self._last_lyric_save_error = ""
        if not track.is_valid:
            self._last_lyric_save_error = "当前未检测到有效曲目，无法保存歌词。"
            return False

        target_key = track.identity_key
        if lyric_changed:
            cleaned = (lrc_text or "").strip()
            if not cleaned:
                self._last_lyric_save_error = "歌词文本为空；如需恢复在线搜词请点击「恢复在线搜词」。"
                return False
            try:
                show_vocals = bool(self.config.get("lyrics", "show_vocalizations", default=True))
                parsed = parse_lyric(
                    cleaned,
                    provider="manual",
                    track_key=target_key,
                    show_vocalizations=show_vocals,
                )
                if not parsed.lines and not parsed.is_instrumental:
                    raise ValueError("未检测到有效时间戳歌词行（示例：[00:12.34]歌词内容）")
                save_local_lyrics(track, cleaned)
            except (ValueError, OSError) as exc:
                self._last_lyric_save_error = str(exc)
                return False

            self.config.set_track_offset_ms(target_key, offset_ms)
            with self._state_lock:
                if self._current_track_key == target_key:
                    # Invalidate any in-flight online lyric fetches so they cannot overwrite saved lyrics
                    self._lyric_fetch_seq += 1
                    self._current_lyric = parsed
                    self._lyric_revision += 1
            return True

        # Only offset changed: never create or overwrite manual LRC override!
        self.config.set_track_offset_ms(target_key, offset_ms)
        return True

    def restore_online_lyrics_for_track(self, track: TrackInfo) -> None:
        """Remove manual override and reset offset strictly for `track`.

        Only triggers online re-fetch if `track` is still the currently playing track.
        """
        if not track.is_valid:
            return
        target_key = track.identity_key
        restore_online_lyrics(track)
        self.config.set_track_offset_ms(target_key, 0)
        self.lyric_engine.clear_cache()

        snap_to_refetch: PlaybackSnapshot | None = None
        with self._state_lock:
            if self._current_track_key == target_key:
                self._lyric_fetch_seq += 1
                self._current_lyric = None
                self._lyric_revision += 1
                if (
                    self._current_snapshot is not None
                    and self._current_snapshot.track.identity_key == target_key
                ):
                    snap_to_refetch = self._current_snapshot

        if snap_to_refetch is not None and not self.demo_mode:
            self._schedule_lyric_fetch(snap_to_refetch, force_online=True)

    def restore_current_track_online_lyrics(self) -> None:
        with self._state_lock:
            snap = self._current_snapshot
        if snap is None or not snap.track.is_valid:
            return
        self.restore_online_lyrics_for_track(snap.track)

    def open_feedback_dialog(self) -> None:
        gpu = self.overlay_manager.gpu_status()
        dlg = FeedbackDialog(
            system=self.platform.system,
            logger=self.logger,
            active_players_provider=self.active_players,
            render_backend=gpu["render_backend"],
            gpu_renderer=gpu["renderer"],
            gpu_gl_version=gpu["gl_version"],
            gpu_bench_ms=gpu["bench_ms_per_frame"],
            gpu_auto_optimized=gpu["auto_optimized"],
            max_render_fps=gpu["max_render_fps"],
            retro_mode=bool(self.config.get("general", "retro_mode", default=False)),
            palette=self._active_palette,
            parent=self.main_window,
        )
        dlg.exec()

    def open_web_companion_tutorial(self) -> None:
        dialog = WebCompanionTutorialDialog(
            palette=self._active_palette,
            system=self.platform.system,
            on_export_extension=self._on_export_web_extension,
            on_export_userscript=self._on_export_web_userscript,
            parent=self.main_window,
        )
        dialog.exec()

    def open_tutorial_dialog(self) -> None:
        dlg = BeginnerTutorialDialog(
            system=self.platform.system,
            palette=self._active_palette,
            on_open_feedback=self.open_feedback_dialog,
            on_open_linux_welcome=self.open_linux_welcome_dialog,
            parent=self.main_window,
        )
        dlg.exec()

    def open_font_library_dialog(self) -> None:
        dlg = FontLibraryDialog(
            self.config,
            palette=self._active_palette,
            on_apply_preset=lambda _name, _data: self._on_font_library_updated(preset_applied=True),
            parent=self.main_window,
        )
        dlg.fonts_changed.connect(lambda: self._on_font_library_updated(preset_applied=False))
        dlg.exec()
        self.main_window.refresh_font_library_view()

    def _on_font_library_updated(self, *, preset_applied: bool = False) -> None:
        self._registered_custom_font_families = list(load_registered_custom_fonts(self.config) or [])
        if preset_applied:
            with self._state_lock:
                cur_key = self._current_track_key
            self._random_track_font_override = {}
            self._manual_font_override_track_key = cur_key
        self.main_window.refresh_font_library_view()
        self.on_settings_changed(changed_mode="teleprompter")
        self.overlay_manager.apply_settings()

    def open_linux_welcome_dialog(self) -> None:
        sp_connected = bool(self._splayer_status_cache.get("connected"))
        dlg = LinuxWelcomeDialog(
            config=self.config,
            system=self.platform.system,
            env_info=self.platform.env_info,
            active_players_provider=self.active_players,
            splayer_connected=sp_connected,
            palette=self._active_palette,
            parent=self.main_window,
        )
        dlg.shortcut_changed.connect(lambda _ok: self.main_window.refresh_system_integration_status())
        dlg.autostart_changed.connect(lambda _en: self.main_window.refresh_system_integration_status())

        def sync_retro_mode(_enabled: bool) -> None:
            self.main_window.sync_from_config()
            self.on_settings_changed()

        dlg.retro_mode_changed.connect(sync_retro_mode)
        dlg.exec()
        self.main_window.refresh_system_integration_status()

    def open_release_announcement_dialog(self) -> None:
        dlg = ReleaseAnnouncementDialog(
            self.config,
            palette=self._active_palette,
            on_open_community=self._on_announcement_community_cta,
            parent=self.main_window,
        )
        dlg.exec()
        self.main_window.sync_from_config()

    def _on_announcement_community_cta(self) -> None:
        if self.community_manager.is_installed():
            self.open_community_plaza()
        else:
            self.main_window.tabs.setCurrentIndex(5)
            self.install_community_plugin()

    def _maybe_show_startup_dialogs(self) -> None:
        if self._closed:
            return
        if should_show_linux_welcome(self.config, self.platform.env_info):
            self.open_linux_welcome_dialog()
        if not self._closed and should_show_announcement(self.config, APP_VERSION):
            self.open_release_announcement_dialog()

    # ------------------------------------------------------------------
    # SPlayer Plugin Export / Sync
    # ------------------------------------------------------------------

    def _on_export_web_userscript(self) -> None:
        parent = QApplication.activeModalWidget() or self.main_window
        filename, _ = QFileDialog.getSaveFileName(
            parent, "导出网页听歌伴侣油猴脚本",
            str(Path.home() / "wuxian-web-bridge.user.js"), "油猴脚本 (*.user.js)",
        )
        if not filename:
            return
        try:
            target = Path(filename)
            if not filename.lower().endswith(".user.js"):
                target = target.with_name(target.name.removesuffix(".js") + ".user.js")
                if target.exists() and QMessageBox.question(
                    parent, "覆盖脚本", f"文件已存在，是否覆盖？\n{target}",
                ) != QMessageBox.StandardButton.Yes:
                    return
            path = export_web_userscript(target)
            QMessageBox.information(
                parent, "导出成功",
                f"已导出到 {path}\n\n请使用 Tampermonkey、Violentmonkey 或 ScriptCat 导入脚本，然后刷新音乐页。",
            )
        except Exception as exc:
            QMessageBox.warning(parent, "导出失败", f"无法导出油猴脚本：{exc}")

    def _on_export_web_extension(self) -> None:
        parent = QApplication.activeModalWidget() or self.main_window
        directory = QFileDialog.getExistingDirectory(parent, "选择浏览器扩展导出目录", str(Path.home()))
        if not directory:
            return
        try:
            target = Path(directory)
            if target.name != "WuxianLyric-WebExtension":
                target /= "WuxianLyric-WebExtension"
            if target.is_dir() and any(target.iterdir()) and QMessageBox.question(
                parent, "更新扩展目录", f"目录已存在，是否覆盖同名扩展文件？\n{target}",
            ) != QMessageBox.StandardButton.Yes:
                return
            path = export_web_extension(target)
            QMessageBox.information(
                parent, "导出成功",
                f"已导出到 {path}\n\n打开 chrome://extensions 或 edge://extensions，开启「开发者模式」，"
                "点击「加载已解压的扩展程序」，选择 WuxianLyric-WebExtension 文件夹。加载后请保留该目录并刷新音乐页。",
            )
        except Exception as exc:
            QMessageBox.warning(parent, "导出失败", f"无法导出浏览器扩展：{exc}")

    def _on_export_splayer_plugins(self) -> None:
        dest = QFileDialog.getExistingDirectory(
            self.main_window,
            "选择 SPlayer 桥接与 AI 插件导出目录",
            str(Path.home()),
        )
        if not dest:
            return
        try:
            paths = export_splayer_plugins(dest, overwrite=True)
            names = "\n".join(f"• {p.name}" for p in paths)
            QMessageBox.information(
                self.main_window,
                "导出成功",
                f"已导出 SPlayer 插件文件至：\n{dest}\n\n{names}",
            )
        except Exception as exc:
            QMessageBox.warning(self.main_window, "导出失败", f"导出 SPlayer 插件时发生错误：{exc}")

    def _on_sync_splayer_plugins(self) -> None:
        dest = QFileDialog.getExistingDirectory(
            self.main_window,
            "选择 SPlayer-Next 插件根目录（包含 manifest.json）",
            str(Path.home()),
        )
        if not dest:
            return
        try:
            updated = sync_splayer_plugins(dest, force=False)
            if updated:
                msg = f"已同步更新 {len(updated)} 个 SPlayer 插件脚本，重启 SPlayer 即可生效。"
            else:
                msg = "SPlayer 插件已是最新版本，无需覆盖。"
            QMessageBox.information(self.main_window, "同步完成", msg)
        except Exception as exc:
            QMessageBox.warning(self.main_window, "同步失败", f"同步 SPlayer 插件失败：{exc}")

    # ------------------------------------------------------------------
    # Community plugin updates (automatic checks only for an existing installation)
    # ------------------------------------------------------------------

    def _check_installed_community_update(self) -> None:
        manager = self.community_manager
        if self._closed or self._community_auto_checked or self._community_install_busy or not manager.is_installed():
            return
        self._community_auto_checked = True

        def _worker() -> None:
            if self._closed or not manager.is_installed():
                return
            try:
                manifest = manager.check_update()
            except Exception as exc:
                self.logger.warning("Community background check skipped: %s", exc)
                return
            if manifest is None or self._closed or not manager.is_installed():
                return
            staged = None
            if self._silent_updates_enabled() and not self._community_install_busy:
                try:
                    staged = manager.stage_download_and_verify(manifest)
                except Exception as exc:
                    self.logger.warning("Community background staging skipped: %s", exc)
            with self._state_lock:
                if not self._closed:
                    self._pending_plugin_stage = staged
                    self._ui_queue.put(("community_auto_update", {"manifest": manifest}))
                    return
            if staged is not None:
                staged.cleanup()

        threading.Thread(target=_worker, name="Wuxian-Community-AutoUpdate", daemon=True).start()

    def _finish_community_auto_update(self, manifest: Any) -> None:
        # Only the GUI thread may inspect the live window or unload Qt plugin code.
        with self._state_lock:
            staged, self._pending_plugin_stage = self._pending_plugin_stage, None
        manager = self.community_manager
        try:
            if self._closed or self._community_install_busy or not manager.is_installed():
                return
            if not is_newer_version(manifest.version, manager.installed_version()):
                return
            self.main_window.set_community_update_available(manifest.version)
            window = getattr(getattr(manager, "_module", None), "_window", None)
            if staged is None or not self._silent_updates_enabled() or (
                window is not None and not getattr(window, "closed", False)
            ):
                return
            ready, staged = staged, None  # commit cleans its stage on both success and rollback
            status = manager.commit_staged_install(ready)
            self.main_window.update_community_status(status or manager.status())
            self.main_window.statusBar().showMessage(f"乐友广场插件已静默更新至 v{manifest.version}", 5000)
        except Exception as exc:
            self.logger.warning("Community hot update skipped: %s", exc)
        finally:
            if staged is not None:
                staged.cleanup()

    def open_community_plaza(self) -> None:
        try:
            if not self.community_manager.is_installed():
                self.install_community_plugin(open_after=True)
                return
            self.community_manager.open_plaza()
            self.main_window.update_community_status(self.community_manager.status())
        except Exception as exc:
            self.logger.error("Failed opening Community Plaza: %s", exc)
            self.main_window.set_community_message(f"打开乐友广场失败：{exc}", is_error=True)

    def install_community_plugin(self, *, manifest: Any = None, open_after: bool = True) -> None:
        if self._community_install_busy:
            return
        self._community_install_busy = True
        self.main_window.set_community_busy("正在连接官方插件服务器获取安全清单…")

        def _worker() -> None:
            try:
                def _progress(received: int, total: int) -> None:
                    self._ui_queue.put(
                        (
                            "community_progress",
                            {
                                "message": "正在下载并校验巴士乐友广场插件…",
                                "received": received,
                                "total": total,
                            },
                        )
                    )

                stage_fn = getattr(self.community_manager, "stage_download_and_verify", None)
                commit_fn = getattr(self.community_manager, "commit_staged_install", None)
                if callable(stage_fn) and callable(commit_fn):
                    # Two-phase P0-05 safe install: download/verify/extract on worker thread ONLY
                    # (ZERO Qt calls, ZERO unload() on worker thread), then emit Qt signal to GUI thread.
                    sig = inspect.signature(stage_fn)
                    call_kwargs: dict[str, Any] = {}
                    if "manifest" in sig.parameters:
                        call_kwargs["manifest"] = manifest
                    if "progress_cb" in sig.parameters:
                        call_kwargs["progress_cb"] = _progress
                    staged = stage_fn(**call_kwargs)
                    self._community_staged_ready.emit(staged, bool(open_after))
                else:
                    # Fallback if an older/mocked CommunityPluginManager is used
                    self.community_manager.download_and_install(
                        manifest=manifest,
                        progress_cb=_progress,
                        auto_load=False,
                    )
                    self._ui_queue.put(("community_installed", {"open_after": open_after}))
            except (CommunityPluginError, Exception) as exc:
                self.logger.warning("Community plugin install failed: %s", exc)
                self._community_install_error.emit(str(exc))

        threading.Thread(target=_worker, name="Wuxian-Community-Install", daemon=True).start()

    def _on_community_staged_ready(self, staged: Any, open_after: bool) -> None:
        """Phase 2 (GUI thread ONLY): safely unload old plugin, swap files, load new, or roll back."""
        self._community_install_busy = False
        if self._closed:
            cleanup_fn = getattr(staged, "cleanup", None)
            if callable(cleanup_fn):
                try:
                    cleanup_fn()
                except Exception:
                    pass
            else:
                stage_dir = getattr(staged, "stage_dir", None)
                if stage_dir:
                    try:
                        p = Path(stage_dir)
                        if p.is_dir() and not p.is_symlink():
                            shutil.rmtree(p, ignore_errors=True)
                    except Exception:
                        pass
            return
        try:
            commit_fn = self.community_manager.commit_staged_install
            sig = inspect.signature(commit_fn)
            if "host_bridge" in sig.parameters:
                status = commit_fn(staged, host_bridge=None)
            else:
                status = commit_fn(staged)
            self.main_window.update_community_status(status or self.community_manager.status())
            if open_after:
                self.open_community_plaza()
        except Exception as exc:
            self.logger.error("Community plugin staged commit failed: %s", exc)
            self.main_window.update_community_status(self.community_manager.status())
            self.main_window.set_community_message(f"社区插件安装失败：{exc}", is_error=True)

    def _on_community_install_error(self, error_msg: str) -> None:
        self._community_install_busy = False
        if self._closed:
            return
        self.main_window.update_community_status(self.community_manager.status())
        self.main_window.set_community_message(error_msg or "操作失败", is_error=True)

    def check_community_plugin_update(self) -> None:
        if self._closed or not self.community_manager.is_installed():
            return
        self.main_window.set_community_busy("正在检查社区插件更新…")

        def _worker() -> None:
            try:
                if not self.community_manager.is_installed():
                    return
                manifest = self.community_manager.check_update()
                if self.community_manager.is_installed():
                    self._ui_queue.put(("community_update_checked", {"manifest": manifest}))
            except Exception as exc:
                self._ui_queue.put(("community_error", {"error": str(exc)}))

        threading.Thread(target=_worker, name="Wuxian-Community-Update", daemon=True).start()

    def uninstall_community_plugin(self) -> None:
        try:
            self.community_manager.uninstall(preserve_session=False)
            self.main_window.update_community_status(self.community_manager.status())
            self.main_window.set_community_message("已卸载巴士乐友广场插件，恢复零后台社区联网。")
        except Exception as exc:
            self.main_window.set_community_message(f"卸载社区插件失败：{exc}", is_error=True)

    # ------------------------------------------------------------------
    # AppUpdater Actions
    # ------------------------------------------------------------------

    def _silent_updates_enabled(self) -> bool:
        return bool(self.config.get("general", "auto_silent_update", default=True))

    def _staged_artifact(self, candidate: UpdateCandidate) -> Path | None:
        staged = self._staged_app_update
        if staged and staged[1] == candidate and staged[0].is_file() and not staged[0].is_symlink():
            return staged[0]
        return None

    def _refresh_update_banner(self) -> None:
        candidate = self._latest_update_candidate
        if candidate and candidate.prerelease:
            candidate = None
        staged = False
        progress = ""
        if candidate is not None:
            if self._staged_artifact(candidate) is not None:
                staged = self._silent_updates_enabled() and self.app_updater.can_silent_install()
                if not staged:
                    progress = "已下载并校验，请点击立即升级"
            elif self._auto_staging_version == candidate.version:
                progress = "下载校验完成后将立即升级…" if self._install_after_staging else "正在后台静默下载校验…"
        self.main_window.set_app_update_banner_state(candidate, staged=staged, progress_text=progress)

    def _stage_app_update_if_enabled(self) -> None:
        candidate = self._latest_update_candidate
        if (self._closed or self._update_install_busy or self._update_check_busy or self._auto_staging_version
                or not candidate or candidate.prerelease or not candidate.has_verified_download
                or not self._silent_updates_enabled()
                or is_windows_store_msix() or self._staged_artifact(candidate) is not None):
            return
        self._auto_staging_version = candidate.version
        self._refresh_update_banner()

        def _worker() -> None:
            artifact = None
            try:
                artifact = self.app_updater.download_update(candidate)
            except Exception as exc:
                self.logger.warning("Background update download failed: %s", exc)
            self._ui_queue.put(("app_update_staged", {"candidate": candidate, "artifact": artifact}))

        threading.Thread(target=_worker, name="Wuxian-App-Stage", daemon=True).start()

    def check_app_updates(self, *, silent_if_latest: bool = False) -> None:
        if self._closed or self._update_check_busy or self._update_install_busy or self._applied_update_on_exit:
            return
        if self._auto_staging_version:
            self._refresh_update_banner()
            return
        self._update_check_busy = True
        if not silent_if_latest:
            self.main_window.set_app_update_checking()

        def _worker() -> None:
            candidate = preview_candidate = None
            error = ""
            try:
                candidate = self.app_updater.check_for_updates()
            except Exception as exc:
                error = str(exc)
            try:
                check_preview = getattr(self.app_updater, "check_for_preview_updates", None)
                if callable(check_preview):
                    preview_candidate = check_preview()
                if candidate and preview_candidate and (
                    parse_version_key(preview_candidate.version) <= parse_version_key(candidate.version)
                ):
                    preview_candidate = None
            except Exception as exc:
                self.logger.warning("Preview check unavailable: %s", exc)
                preview_candidate = None
            self._ui_queue.put(("app_update_checked", {
                "candidate": candidate, "preview_candidate": preview_candidate,
                "error": error, "silent_if_latest": silent_if_latest,
            }))

        threading.Thread(target=_worker, name="Wuxian-App-UpdateCheck", daemon=True).start()

    def download_and_apply_app_update(self) -> None:
        if self._closed or self._update_install_busy or self._applied_update_on_exit or self._update_check_busy:
            return
        if is_windows_store_msix():
            _, message = open_store_update()
            self.main_window.statusBar().showMessage(message, 8000)
            return
        candidate = self._latest_update_candidate
        if candidate is None:
            self.check_app_updates(silent_if_latest=False)
            return
        if not candidate.has_verified_download:
            return
        if self._auto_staging_version == candidate.version:
            self._install_after_staging = True
            self.main_window.set_app_update_progress(0, 0)
            self.main_window.set_app_update_banner_state(candidate, progress_text="下载校验完成后将立即升级…")
            return
        self._start_update_install(candidate, preview=False)

    def download_and_apply_preview_update(self) -> None:
        if self._closed or self._update_install_busy or self._applied_update_on_exit or self._update_check_busy:
            return
        if is_windows_store_msix():
            _, message = open_store_update()
            self.main_window.statusBar().showMessage(message, 8000)
            return
        candidate = self._latest_preview_candidate
        if candidate is None or not candidate.has_verified_download:
            return
        answer = QMessageBox.question(
            self.main_window, "手动升级至测试版本",
            f"下载测试版 v{candidate.version} 并在 SHA-256 校验通过后原位升级吗？\n\n"
            "本地配置与歌词将保留。测试版不会自动静默下载安装。"
            "后续发布更高版本的正式版时，您可以正常升级回正式版。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if (answer == QMessageBox.StandardButton.Yes and not self._closed
                and not self._update_install_busy and not self._update_check_busy
                and not self._applied_update_on_exit and candidate == self._latest_preview_candidate):
            self._start_update_install(candidate, preview=True)

    def _start_update_install(self, candidate: UpdateCandidate, *, preview: bool) -> None:
        staged = None if preview else self._staged_artifact(candidate)
        self._update_install_busy = True
        self.main_window.set_app_update_progress(0, candidate.size)
        if not preview:
            self.main_window.set_app_update_banner_state(
                candidate, progress_text="正在校验并安装…" if staged else "正在下载更新…"
            )

        def _worker() -> None:
            try:
                def _progress(received: int, total: int) -> None:
                    self._ui_queue.put(
                        ("app_update_progress", {"received": received, "total": total})
                    )

                artifact = staged or self.app_updater.download_update(candidate, progress_cb=_progress)
                if self._closed:
                    return
                # apply_update always revalidates the artifact against this exact candidate.
                ok, msg = self.app_updater.apply_update(
                    artifact, candidate, launch_after=True, open_url_cb=self.platform.system.open_external_url
                )
                relaunching = ok and (sys.platform == "win32" or (
                    sys.platform.startswith("linux") and self.app_updater.can_silent_install()
                    and Path(os.environ.get("APPIMAGE", "")).is_file()
                ))
                self._ui_queue.put(
                    ("app_update_applied", {"preview": preview, "ok": ok, "message": msg, "should_exit": relaunching})
                )
            except (UpdateError, Exception) as exc:
                self.logger.warning("App update download/apply failed: %s", exc)
                self._ui_queue.put(
                    ("app_update_applied", {"preview": preview, "ok": False, "message": str(exc), "should_exit": False})
                )

        name = "Wuxian-Preview-Download" if preview else "Wuxian-App-UpdateDownload"
        threading.Thread(target=_worker, name=name, daemon=True).start()

    def quit(self) -> None:
        """Public exit helper shutting down cleanly and exiting the Qt event loop."""
        self._quit_app()

    def _quit_app(self) -> None:
        self.shutdown()
        app = QApplication.instance()
        if app is not None:
            app.quit()


# Compatibility alias used by controller-oriented integrations/tests.
WuxianAppController = WuxianApplication


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="wuxian-lyric",
        description=f"{APP_NAME} ({APP_EN_NAME}) v{APP_VERSION} — 跨平台三形态桌面歌词提词器",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="启动内置双语逐字演示曲目，无需播放器即可实时预览三形态悬浮歌词",
    )
    parser.add_argument(
        "--minimized",
        "--autostart",
        dest="minimized",
        action="store_true",
        help="启动时静默最小化到系统托盘",
    )
    parser.add_argument(
        "--no-dialogs",
        action="store_true",
        help="跳过首次引导与更新公告弹窗",
    )
    parser.add_argument(
        "--allow-multiple",
        action="store_true",
        help="允许同时运行多个实例（仅用于调试）",
    )
    parser.add_argument(
        "--retro", action="store_true", help="启动时启用复古极速模式，专为老旧 CPU/核显硬件优化",
    )
    parser.add_argument("--probe-gpu", action="store_true", help=argparse.SUPPRESS)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Primary desktop application entry point."""
    args = parse_args(argv)
    if args.probe_gpu:
        return gpu_accel.run_gpu_probe_cli()

    logger = get_logger()
    logger.install_exception_hook()

    existing_app = QApplication.instance()
    if existing_app is None:
        try:
            from .platform.linux_overlay import configure_preferred_linux_qpa

            chosen_qpa = configure_preferred_linux_qpa()
            if chosen_qpa:
                logger.info("Configured preferred Linux QPA platform: %s", chosen_qpa)
        except Exception as exc:
            logger.warning("Preferred Linux QPA auto-selection skipped: %s", exc)

    qt_app = existing_app if isinstance(existing_app, QApplication) else QApplication(sys.argv[:1])
    qt_app.setApplicationName(APP_EN_NAME)
    qt_app.setApplicationDisplayName(APP_NAME)
    qt_app.setApplicationVersion(APP_VERSION)
    try:
        qt_app.setDesktopFileName(APP_ID)
    except Exception:
        pass
    qt_app.setQuitOnLastWindowClosed(False)

    guard: SingleInstanceGuard | None = None
    controller: WuxianApplication | None = None
    sig_timer = QTimer()
    try:
        if not args.allow_multiple and os.environ.get("WUXIAN_ALLOW_MULTI_INSTANCE") != "1":
            guard = SingleInstanceGuard(config_dir=get_config_dir(), parent=qt_app)
            if not guard.acquire_or_notify(
                payload={"action": "activate", "minimized": bool(args.minimized), "demo": bool(args.demo), "retro": args.retro}
            ):
                logger.info("Single-instance check declined this launch. Exiting before starting desktop services.")
                return 0

        config = ConfigManager()
        if args.retro:
            config.set("general", "retro_mode", True)
        controller = WuxianApplication(
            config=config,
            logger=logger,
            demo_mode=bool(args.demo),
            start_minimized=bool(args.minimized),
            show_startup_dialogs=not bool(args.no_dialogs),
            start_workers=True,
        )
        qt_app.aboutToQuit.connect(controller.shutdown)
        if guard is not None:
            def _activate(payload: dict[str, Any]) -> None:
                if payload.get("retro") and not controller.config.get("general", "retro_mode"):
                    controller.config.set("general", "retro_mode", True)
                    controller.main_window.sync_from_config()
                    controller.on_settings_changed()
                if not payload.get("minimized", False):
                    controller.main_window.show_and_raise()

            guard.activate_requested.connect(_activate)
            # Release only after shutdown has stopped the local SPlayer bridge.
            qt_app.aboutToQuit.connect(guard.release)

        def _handle_signal(_signum: int, _frame: Any) -> None:
            controller._quit_app()

        for sig_name in ("SIGINT", "SIGTERM"):
            sig = getattr(signal, sig_name, None)
            if sig is not None:
                try:
                    signal.signal(sig, _handle_signal)
                except Exception:
                    pass

        # Lightweight wakeup timer so Python signal handlers fire promptly on Ctrl+C
        sig_timer.setInterval(300)
        sig_timer.timeout.connect(lambda: None)
        sig_timer.start()
        return int(qt_app.exec())
    finally:
        try:
            sig_timer.stop()
            if controller is not None:
                controller.shutdown()
        finally:
            if guard is not None:
                guard.release()


if __name__ == "__main__":
    raise SystemExit(main())
