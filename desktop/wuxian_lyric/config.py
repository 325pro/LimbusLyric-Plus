"""Atomic, UTF-8 BOM tolerant configuration manager with strict 3-mode isolation."""

from __future__ import annotations

import copy
import json
import math
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any

from .models import ALL_BILINGUAL_MODES, DisplayAreaAnchor, DisplayAreaConfig, EntranceStyle, ExitStyle, TrackInfo


def get_config_dir() -> Path:
    """Return platform-standard persistent user config directory."""
    override = os.environ.get("WUXIAN_CONFIG_DIR", "").strip()
    if override:
        p = Path(override)
    elif sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        p = Path(base) / "LimbusLyric"
    else:
        xdg = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
        p = Path(xdg) / "wuxian-lyric"
    p.mkdir(parents=True, exist_ok=True)
    return p


def get_data_dir() -> Path:
    """Return platform-standard persistent user data directory (plugins, lyrics, updates)."""
    override = os.environ.get("WUXIAN_DATA_DIR", "").strip()
    if override:
        p = Path(override)
    elif sys.platform == "win32":
        p = get_config_dir()
    else:
        xdg = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
        p = Path(xdg) / "wuxian-lyric"
    p.mkdir(parents=True, exist_ok=True)
    return p


def get_logs_dir() -> Path:
    p = get_data_dir() / "logs"
    p.mkdir(parents=True, exist_ok=True)
    return p


def get_plugins_dir() -> Path:
    p = get_data_dir() / "plugins"
    p.mkdir(parents=True, exist_ok=True)
    return p


def get_local_lyrics_dir() -> Path:
    p = get_data_dir() / "local_lyrics"
    p.mkdir(parents=True, exist_ok=True)
    return p


FOCUS_AREA_KEYS = ("left", "top", "right", "bottom")
DEFAULT_FOCUS_AREA = (0.32, 0.25, 0.68, 0.75)


def normalize_focus_rect(area: Any) -> tuple[float, float, float, float]:
    """Shared screen-relative bounds for settings, the miniature and the overlay."""
    try:
        if isinstance(area, dict):
            area = tuple(area[k] for k in FOCUS_AREA_KEYS)
        if not isinstance(area, (list, tuple)) or len(area) != 4:
            return DEFAULT_FOCUS_AREA
        values = tuple(float(v) for v in area)
        if not all(math.isfinite(v) for v in values):
            return DEFAULT_FOCUS_AREA
    except (KeyError, TypeError, ValueError, OverflowError):
        return DEFAULT_FOCUS_AREA

    def span(a: float, b: float) -> tuple[float, float]:
        lo, hi = sorted(max(0.0, min(1.0, v)) for v in (a, b))
        if hi - lo < 0.12:
            lo = max(0.0, min(0.88, (lo + hi) * 0.5 - 0.06))
            hi = lo + 0.12
            if hi - lo < 0.12:
                hi = math.nextafter(hi, 1.0)
        return lo, hi

    left, right = span(values[0], values[2])
    top, bottom = span(values[1], values[3])
    return left, top, right, bottom



def default_settings() -> dict[str, Any]:
    """Full unified settings schema matching PC v2.1.1 + Android v1.7.1 + Linux lazy UX."""
    return {
        "schema_version": 3,
        "general": {
            "gpu_acceleration": "auto",
            "retro_mode": False,
            "max_render_fps": 0,
            "mode_preference": "auto",  # auto / normal / super
            "selected_player": "generic_music",  # splayer / web_bridge / netease / qq / kugou / spotify / generic_music / generic_all / custom:<pattern>
            "pause_hide_enabled": True,
            "pause_hide_seconds": 45,  # 0..300 (0 = instant hide)
            "screenshot_auto_hide": True,
            "start_minimized": False,
            "close_to_tray": True,
            "panel_topmost": False,
            "linux_first_run_done": False,
            "check_update_on_startup": True,
            "auto_silent_update": True,
            "legacy_v2_migrated": False,
            "legacy_v2_full_parity_migrated": False,
            "legacy_v2_extended_migrated": False,
            "legacy_v2_player_migrated": False,
            "legacy_v2_font_scope_migrated": False,
            "legacy_v2_ai_workbench_migrated": False,
        },
        "overlays": {
            # Strict 3-mode simultaneous independent toggles & bilingual configs
            "teleprompter": {
                "enabled": True,
                "bilingual_mode": "bilingual",  # bilingual / original / translation
                "art_style": "classic_bus",  # classic_bus / classic_bus_3d
                "font_family": "",
                "font_bold": False,
                "font_italic": False,
                "font_weight": 50,  # 1..99
                "base_font_size": 46,
                "line_font_scale": 1.0,
                "char_font_scale": 1.0,
                "line_size_enabled": False,
                "line_size_mode": "relative",  # relative / absolute
                "line_size_min_pt": 18,
                "line_size_max_pt": 40,
                "line_size_delta_pct": 25,
                "line_size_distribution": "uniform",  # uniform / center
                "line_size_overrides": {},
                "char_random_enabled": True,
                "char_size_min": 0,  # 0 = auto jitter from base_font_size; >0 = explicit pt (10..160)
                "char_size_max": 0,
                "char_size_scope": "absolute",  # relative / absolute
                "char_size_delta_pct": 25,
                "char_size_mode": "uniform",  # uniform / wave
                "char_avoid_adjacent_equal": True,
                "typography_seed": 0,
                "letter_spacing": 2,
                "tilt_enabled": True,
                "tilt_max_deg": 30.0,
                "angle_min": -30,
                "angle_max": 30,
                "lyric_opacity": 100,  # 10..100
                "rise_speed": 1,  # 0..5
                "perspective_enabled": True,
                "persp_x_strength": 44,
                "persp_y_strength": 51,
                "persp_compensation": 16,
                "focus_3d_enabled": False,
                "focus_3d_avoid": True,
                "focus_3d_area": dict(zip(FOCUS_AREA_KEYS, DEFAULT_FOCUS_AREA)),
                "shake_intensity": 4,
                "shake_speed": 125,
                "depth_enabled": True,
                "depth_strength_pct": 25,
                "depth_layers": 5,
                "visible_subtitle_count": 1,
                "entrance_style": EntranceStyle.SMART.value,
                "western_entrance_style": "inherit",  # inherit or EntranceStyle value
                "exit_style": ExitStyle.FADE.value,
                "exit_flavor": 0.5,
                "exit_profiles": {},  # exit_style -> {"fade_ms": int, "flavor": float}
                "stagger_ms": 48,
                "min_stay_ms": 1400,
                "max_stay_sec": 15,
                "min_stay_max_extra_hold": 3,
                "fade_ms": 520,
                "translation_scale_pct": 74,
                "translation_gap_px": 8,
                "karaoke_sweep": True,
                "glow_enabled": True,
                "glow_size": 14,
                "glow_alpha": 42,
                "glow_color": "",
                "stroke_enabled": False,
                "stroke_width": 2.0,
                "stroke_color": "#261A30",
                "shadow_enabled": True,
                "shadow_color": "#000000",
                "text_color": "",
                "horizontal_wrap": True,
                "avoid_taskbar": True,
                "edge_guard": True,
                "region_safe_pct": 0,  # 0..15
                "target_screen": "__primary__",
                "font_ja_enabled": False,
                "font_ja": "",
                "font_ko_enabled": False,
                "font_ko": "",
                "font_western_enabled": False,
                "font_western": "",
                "cover_color_follow": False,
                "climax_boost_enabled": False,
                "audio_emphasis_enabled": False,
                "audio_emphasis_scale_pct": 120,
                "audio_emphasis_trigger_pct": 60,
                "audio_emphasis_full_pct": 85,
                "audio_emphasis_min_delta_pct": 15,
                "style_presets": {
                    "通用": {
                        "text_color": "#fffeef",
                        "stroke_color": "#d8a523",
                        "shadow_color": "#000000",
                        "stroke_enabled": True,
                        "shadow_enabled": True,
                        "glow_enabled": True,
                        "glow_color": "#d8a523",
                    },
                    "心碎": {
                        "text_color": "#b223cb",
                        "stroke_color": "#991eaf",
                        "shadow_color": "#000000",
                        "stroke_enabled": True,
                        "shadow_enabled": True,
                        "glow_enabled": True,
                        "glow_color": "#b223cb",
                    },
                    "指令": {
                        "text_color": "#00ffff",
                        "stroke_color": "#00aaff",
                        "shadow_color": "#000000",
                        "stroke_enabled": True,
                        "shadow_enabled": True,
                        "glow_enabled": True,
                        "glow_color": "#00aaff",
                    },
                },
                "active_style_preset": "通用",
                "display_area": {
                    "anchor": DisplayAreaAnchor.CENTER.value,
                    "percent": 100,
                    "left": 0.0,
                    "top": 0.0,
                    "right": 1.0,
                    "bottom": 1.0,
                },
            },
            "desktop_bar": {
                "enabled": False,
                "bilingual_mode": "bilingual",
                "locked": False,
                "double_tap_unlock": True,
                "backdrop": "glass",  # glass / glow / transparent
                "motion": "glide",  # glide / typewriter / bounce / slide / fade / random
                "two_line": True,
                "follow_art_font": False,
                "font_family": "",
                "font_size": 24,
                "width": 780,
                "height": 96,
                "x": None,
                "y": None,
                "accent_color": "#E6A9CC",
                "karaoke_sweep": True,
            },
            "dynamic_island": {
                "enabled": False,
                "bilingual_mode": "bilingual",
                "style": "notch",  # notch / pill
                "motion": "fluid",  # fluid / dissolve / slide / spring
                "hover_mode": "auto_hide",  # auto_hide / expand / none
                "width": 540,
                "height": 0,  # 0 = auto, or 32..160
                "follow_art_font": False,
                "font_family": "",
                "font_size": 15,
                "top_margin": 10,
                "x_offset": 0,
                "show_cover": True,
                "karaoke_sweep": True,
            },
        },
        "lyrics": {
            "provider_mode": "mixed",  # mixed / single
            "single_provider": "netease",
            "provider_order": ["netease", "qq", "kugou", "lrclib"],
            "show_vocalizations": True,
            "prefer_word_by_word": True,
            "global_offset_ms": 0,
            "track_offsets_ms": {},  # identity_key -> int (-10000..10000)
            "local_repo_dirs": [],
            "intro_display_mode": "full",  # full / title_artist / title_credits / title / body
            "instrumental_card_hold_sec": 8,  # 3..60
        },
        "web_bridge": {"enabled": True, "port": 14569},
        "splayer": {
            "enabled": True,
            "host": "127.0.0.1",
            "api_port": 14558,
            "bridge_port": 14568,
            "auto_writeback_lyrics": False,
        },
        "theme": {
            "preset_id": "octagram_plum",
            "custom_colors": {
                "bg_primary": "#140D1B",
                "bg_surface": "#1F152A",
                "accent": "#E6A9CC",
                "text_primary": "#F7EEF5",
            },
            "wallpaper_path": "",
            "wallpaper_opacity": 0.28,
            "wallpaper_blur": 0,  # 0..100
            "random_font_per_song": False,
            "random_palette_per_song": False,
            "random_color_scope": "warm",  # warm / cool / vivid / preset / hue_band / custom_hsv / full
            "random_color_config": {
                "scope": "warm",
                "hue_base": 210,
                "hue_span": 20,
                "custom_hue": [0, 359],
                "custom_sat": [10, 100],
                "custom_val": [55, 100],
                "strict_full": False,
            },
        },
        "font_library": {
            "active_preset": "",
            "presets": {},  # name -> {font_family, base_font_size, letter_spacing, ...}
            "custom_font_files": [],
            "random_font_scope": "all",  # all / picked
            "random_font_families": [],
        },
        "song_styles": {},  # track.identity_key -> per-song DIY teleprompter visual override dict
        "release_announcement": {
            "last_seen_version": "",
            "suppress": False,
        },
        "community": {
            "auto_check_updates": False,  # zero background traffic until user opts in/installs
        },
        "ai_workbench": {
            "auto_popup": True,
            "always_on_top": True,
            "desktop_badge": True,
            "auto_save_lyric": True,
            "font_size": 15,
            "geometry": None,   # [x, y, w, h] or None
            "badge_pos": None,  # [x, y] or None
        },
    }


def _normalize_selected_player_value(value: Any) -> str:
    """Sanitize `general.selected_player` to a supported preset or `custom:<pattern>`."""
    raw = str(value or "").strip()
    if not raw:
        return "generic_music"
    low = raw.lower()
    if low in ("splayer", "web_bridge", "netease", "qq", "kugou", "spotify", "generic_music", "generic_all"):
        return low
    if low.startswith("custom:"):
        pattern = raw[7:].strip()
        if pattern:
            return f"custom:{pattern}"
    return "generic_music"


def normalize_player_and_mode_settings(
    cfg: dict[str, Any],
    *,
    changed_key: str = "",
) -> dict[str, Any]:
    """Deterministically keep `general.selected_player` and `general.mode_preference` consistent.

    Accepts either a full settings dict (`{"general": {...}}`) or a flat `general` dict,
    mutates it in place, and returns it. Recognizes `"mode_preference"` and alias
    `"super_mode_preference"` transparently.
    """
    if not isinstance(cfg, dict):
        return cfg
    gen = cfg["general"] if isinstance(cfg.get("general"), dict) else cfg
    if not isinstance(gen, dict):
        return cfg

    ck = str(changed_key or "").strip().lower()
    sel = _normalize_selected_player_value(gen.get("selected_player", "generic_music"))

    has_super_alias = "super_mode_preference" in gen
    if ck == "super_mode_preference" and has_super_alias:
        raw_mp = gen.get("super_mode_preference")
    elif "mode_preference" in gen:
        raw_mp = gen.get("mode_preference")
    elif has_super_alias:
        raw_mp = gen.get("super_mode_preference")
    else:
        raw_mp = "auto"

    mode_pref = str(raw_mp or "auto").strip().lower()
    if mode_pref not in ("auto", "normal", "super"):
        mode_pref = "auto"

    is_specific_non_splayer = (
        sel in ("web_bridge", "netease", "qq", "kugou", "spotify") or sel.startswith("custom:")
    )
    is_generic = sel in ("generic_music", "generic_all")

    if ck in ("mode_preference", "super_mode_preference"):
        if mode_pref == "super":
            sel = "splayer"
        elif mode_pref in ("normal", "auto"):
            if sel == "splayer":
                sel = "generic_music"
    elif ck == "selected_player":
        if sel == "splayer":
            mode_pref = "super"
        elif is_specific_non_splayer:
            if mode_pref == "super":
                mode_pref = "normal"
        elif is_generic:
            if mode_pref == "super":
                mode_pref = "auto"
    else:
        if sel == "splayer" and mode_pref != "super":
            mode_pref = "super"
        elif is_specific_non_splayer:
            if mode_pref == "super":
                mode_pref = "normal"
        elif is_generic and mode_pref == "super":
            sel = "splayer"

    gen["selected_player"] = sel
    gen["mode_preference"] = mode_pref
    if has_super_alias:
        gen["super_mode_preference"] = mode_pref
    return cfg


def _deep_merge(defaults: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(defaults)
    for k, v in incoming.items():
        if k in out and isinstance(out[k], dict) and isinstance(v, dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


class ConfigManager:
    """Thread-safe atomic settings persistence with UTF-8 BOM tolerance and corruption safety."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (get_config_dir() / "wuxian_v3_settings.json")
        self._lock = threading.RLock()
        self._data: dict[str, Any] = default_settings()
        self._revision: int = 0
        self.corrupt_detected: bool = False
        self.corrupt_error: str = ""
        self.load()

    @property
    def revision(self) -> int:
        """Monotonic revision counter incremented on every config load or mutation."""
        with self._lock:
            return self._revision

    def load(self) -> dict[str, Any]:
        with self._lock:
            self.corrupt_detected = False
            self.corrupt_error = ""
            raw_parsed: dict[str, Any] = {}
            if not self.path.exists():
                self._data = default_settings()
            else:
                try:
                    raw = self.path.read_text(encoding="utf-8-sig")
                    parsed = json.loads(raw)
                    if not isinstance(parsed, dict):
                        raise ValueError("Settings root must be a JSON object")
                    raw_parsed = parsed
                    self._data = _deep_merge(default_settings(), parsed)

                    # Inspect raw teleprompter section BEFORE sanitization for P1-05 & P1-08
                    raw_overlays = parsed.get("overlays")
                    raw_tp = raw_overlays.get("teleprompter") if isinstance(raw_overlays, dict) else None
                    if isinstance(raw_tp, dict):
                        tp = self._data["overlays"]["teleprompter"]
                        # P1-08: preserve exact saved style_presets (never resurrect deleted/renamed defaults)
                        if isinstance(raw_tp.get("style_presets"), dict):
                            tp["style_presets"] = copy.deepcopy(raw_tp["style_presets"])
                        # P1-05: raw-JSON bidirectional sync between tilt_max_deg and angle_min/angle_max
                        has_raw_tilt = "tilt_max_deg" in raw_tp
                        has_raw_angles = ("angle_min" in raw_tp) or ("angle_max" in raw_tp)
                        if has_raw_tilt and not has_raw_angles:
                            t_val = self._clamp_float(raw_tp.get("tilt_max_deg", 30.0), 0.0, 90.0, 30.0)
                            a = int(round(abs(t_val)))
                            tp["angle_min"] = -a
                            tp["angle_max"] = a
                            tp["tilt_max_deg"] = t_val
                        elif has_raw_angles:
                            a_min = self._clamp_int(tp.get("angle_min", -30), -90, 90, -30)
                            a_max = self._clamp_int(tp.get("angle_max", 30), -90, 90, 30)
                            if a_min > a_max:
                                a_max = a_min
                            tp["angle_min"] = a_min
                            tp["angle_max"] = a_max
                            tp["tilt_max_deg"] = float(max(abs(a_min), abs(a_max)))

                    raw_gen = parsed.get("general")
                    load_pm_changed = ""
                    if isinstance(raw_gen, dict):
                        has_raw_sp = "selected_player" in raw_gen
                        has_raw_mp = ("mode_preference" in raw_gen) or ("super_mode_preference" in raw_gen)
                        if has_raw_sp and not has_raw_mp:
                            load_pm_changed = "selected_player"
                        elif has_raw_mp and not has_raw_sp:
                            load_pm_changed = "mode_preference"

                    self._sanitize_in_place(player_mode_changed_key=load_pm_changed)
                except Exception as exc:
                    # Refuse to silently overwrite user's corrupt file; keep defaults in memory.
                    self.corrupt_detected = True
                    self.corrupt_error = str(exc)
                    self._data = default_settings()
            self._revision += 1
            if not self.corrupt_detected and not self._data["general"].get("legacy_v2_migrated", False):
                self.migrate_legacy_v2_if_present(raw_parsed=raw_parsed)
            if not self.corrupt_detected and not self._data["general"].get("legacy_v2_extended_migrated", False):
                self.migrate_legacy_v2_extended_if_present(raw_parsed=raw_parsed)
            if not self.corrupt_detected and not self._data["general"].get("legacy_v2_player_migrated", False):
                self.migrate_legacy_v2_player_if_present(raw_parsed=raw_parsed)
            if not self.corrupt_detected and not self._data["general"].get("legacy_v2_font_scope_migrated", False):
                self.migrate_legacy_v2_font_scope_if_present()
            if not self.corrupt_detected and not self._data["general"].get("legacy_v2_ai_workbench_migrated", False):
                self.migrate_legacy_ai_workbench_if_present(raw_parsed=raw_parsed)
            if not self.corrupt_detected and not self._data["general"].get("legacy_v2_full_parity_migrated"):
                self.migrate_legacy_v2_full_parity_if_present(raw_parsed)
            return copy.deepcopy(self._data)

    @classmethod
    def _normalize_audio_emphasis_scale_pct(cls, value: Any, default: int = 120) -> int:
        """Unify audio_emphasis_scale_pct to 100..200 (converting legacy 15..99 delta once)."""
        try:
            f = float(value)
            if not math.isfinite(f):
                return default
            n = int(round(f))
        except (TypeError, ValueError):
            return default
        if 15 <= n <= 99:
            return min(200, 100 + n)
        return max(100, min(200, n))

    @staticmethod
    def _clamp_int(value: Any, lo: int, hi: int, default: int) -> int:
        try:
            f = float(value)
            if not math.isfinite(f):
                return default
            return max(lo, min(hi, int(round(f))))
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _clamp_float(value: Any, lo: float, hi: float, default: float) -> float:
        try:
            f = float(value)
            if not math.isfinite(f):
                return default
            return max(lo, min(hi, f))
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _scale_legacy_pt(size: Any, default: int = 46) -> int:
        try:
            f = float(size)
            if not math.isfinite(f) or f <= 0:
                return default
        except (TypeError, ValueError):
            return default
        scaled = int(round(f * 1.45)) if f <= 45.0 else int(round(f))
        return max(18, min(140, scaled))

    @staticmethod
    def _read_json_dict_status(path: Path) -> tuple[str, dict[str, Any] | None]:
        """Distinguish missing file vs valid JSON object vs unreadable/corrupt file."""
        if not path.is_file():
            return "missing", None
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(data, list) and path.name in ("named_fonts.json", "mixed_priority.json"):
                data = {"fonts" if path.name == "named_fonts.json" else "priority": data}
            return ("ok", data) if isinstance(data, dict) else ("error", None)
        except Exception:
            return "error", None

    @classmethod
    def _read_json_dict(cls, path: Path) -> dict[str, Any] | None:
        _status, data = cls._read_json_dict_status(path)
        return data

    def migrate_legacy_v2_if_present(self, *, raw_parsed: dict[str, Any] | None = None) -> bool:
        """One-time migration of legacy Windows v2.1.1 fonts & artistic settings inside `self.path.parent`."""
        with self._lock:
            if self.corrupt_detected or self._data["general"].get("legacy_v2_migrated", False):
                return False
            root = self.path.parent
            fonts_dir = root / "fonts"
            font_exts = {".ttf", ".otf", ".ttc"}
            discovered_fonts: list[Path] = []
            if fonts_dir.is_dir():
                try:
                    discovered_fonts = sorted(
                        p for p in fonts_dir.iterdir()
                        if p.is_file() and p.suffix.lower() in font_exts
                    )
                except OSError:
                    discovered_fonts = []

            named_fonts_path = root / "named_fonts.json"
            ext_settings_path = root / "ext_settings.json"
            lyric_config_path = root / "lyric_config.json"

            named_data = self._read_json_dict(named_fonts_path)
            ext_data = self._read_json_dict(ext_settings_path)
            lc_data = self._read_json_dict(lyric_config_path)
            if named_data is None and ext_data is None and lc_data is None:
                if not discovered_fonts or any(p.exists() for p in (named_fonts_path, ext_settings_path, lyric_config_path)):
                    return False

            gen = self._data["general"]
            overlays = self._data["overlays"]
            tp = overlays["teleprompter"]
            db = overlays["desktop_bar"]
            di = overlays["dynamic_island"]
            theme = self._data["theme"]
            font_lib = self._data["font_library"]

            # A previous all-or-nothing import may have failed before the user edited v3.
            defaults = default_settings()
            baseline = defaults["overlays"]
            groups = ((gen, defaults["general"]), (theme, defaults["theme"]),
                      (tp, baseline["teleprompter"]), (db, baseline["desktop_bar"]),
                      (di, baseline["dynamic_island"]))
            preserved = [(group, {k: v for k, v in group.items() if v != initial.get(k)})
                         for group, initial in groups]
            keep_modes = any(overlays[k]["enabled"] != baseline[k]["enabled"] for k in baseline)

            # 1. Import discovered custom font files from `fonts/`
            existing_files = list(font_lib.get("custom_font_files") or [])
            seen_files = {os.path.normcase(str(Path(p))) for p in existing_files if p}
            for fp in discovered_fonts:
                resolved = str(fp.resolve())
                norm = os.path.normcase(resolved)
                if norm not in seen_files:
                    existing_files.append(resolved)
                    seen_files.add(norm)
            font_lib["custom_font_files"] = existing_files

            # 2. Import `named_fonts.json` into `font_library.presets` (without overwriting existing)
            if named_data is not None:
                presets = font_lib.get("presets")
                if not isinstance(presets, dict):
                    presets = {}
                    font_lib["presets"] = presets
                fonts_list = named_data.get("fonts")
                if isinstance(fonts_list, list):
                    for item in fonts_list:
                        if not isinstance(item, dict):
                            continue
                        name = str(item.get("name") or "").strip()
                        if not name or name in presets:
                            continue
                        family = str(item.get("family") or item.get("font_family") or "").strip()
                        presets[name] = {
                            "font_family": family,
                            "base_font_size": self._scale_legacy_pt(item.get("size", 32), default=46),
                            "bold": bool(item.get("bold", False)),
                            "italic": bool(item.get("italic", False)),
                            "stroke_width": self._clamp_float(item.get("stroke_width", 0.0), 0.0, 12.0, 0.0),
                            "letter_spacing": self._clamp_int(item.get("spacing", 2), -4, 100, 2),
                        }

            # 3. Import `ext_settings.json`
            raw_dict = raw_parsed if isinstance(raw_parsed, dict) else {}
            raw_font_lib = raw_dict.get("font_library") if isinstance(raw_dict.get("font_library"), dict) else {}
            raw_has_font_scope = "random_font_scope" in raw_font_lib
            raw_has_font_families = "random_font_families" in raw_font_lib

            if ext_data is not None:
                rf = ext_data.get("random_font")
                if isinstance(rf, dict):
                    if isinstance(rf.get("scope"), str) and not raw_has_font_scope:
                        font_lib["random_font_scope"] = "picked" if rf["scope"].strip().lower() == "picked" else "all"
                    if isinstance(rf.get("families"), list) and not raw_has_font_families:
                        fams = [str(f).strip() for f in rf["families"] if isinstance(f, str) and str(f).strip()]
                        font_lib["random_font_families"] = list(dict.fromkeys(fams))

                rc = ext_data.get("random_color")
                if isinstance(rc, dict) and isinstance(rc.get("scope"), str):
                    scope = rc["scope"].strip().lower()
                    if scope in ("warm", "cool", "vivid", "preset"):
                        theme["random_color_scope"] = scope

                cs = ext_data.get("char_size")
                if isinstance(cs, dict):
                    if "enabled" in cs:
                        tp["char_random_enabled"] = bool(cs["enabled"])
                    if "min_pt" in cs:
                        tp["char_size_min"] = self._clamp_int(cs["min_pt"], 0, 160, 0)
                    if "max_pt" in cs:
                        tp["char_size_max"] = self._clamp_int(cs["max_pt"], 0, 160, 0)

                mls = ext_data.get("min_line_stay")
                if isinstance(mls, dict):
                    if mls.get("enabled") is False:
                        tp["min_stay_ms"] = 0
                    elif "min_ms" in mls:
                        tp["min_stay_ms"] = self._clamp_int(mls["min_ms"], 0, 10000, 1400)

                ph = ext_data.get("pause_hide")
                if isinstance(ph, dict):
                    if "enabled" in ph:
                        gen["pause_hide_enabled"] = bool(ph["enabled"])
                    if "timeout_sec" in ph:
                        gen["pause_hide_seconds"] = self._clamp_int(ph["timeout_sec"], 0, 300, 45)

                om = ext_data.get("overlay_mode")
                if isinstance(om, dict):
                    raw_enabled = om.get("enabled_modes")
                    if isinstance(raw_enabled, list) and raw_enabled:
                        alias = {"art": "teleprompter", "bar": "desktop_bar", "island": "dynamic_island"}
                        norm_modes = {
                            alias.get(str(m).strip(), str(m).strip())
                            for m in raw_enabled
                            if isinstance(m, str)
                        }
                        valid_modes = norm_modes & {"teleprompter", "desktop_bar", "dynamic_island"}
                        if valid_modes and not keep_modes:
                            for m_id in ("teleprompter", "desktop_bar", "dynamic_island"):
                                overlays[m_id]["enabled"] = m_id in valid_modes

                    if om.get("art_lyric_mode") in ALL_BILINGUAL_MODES:
                        tp["bilingual_mode"] = om["art_lyric_mode"]

                    # Desktop bar migration
                    if isinstance(om.get("bar_backdrop"), str) and om["bar_backdrop"] in ("glass", "glow", "transparent"):
                        db["backdrop"] = om["bar_backdrop"]
                    if "bar_font_pt" in om:
                        pt = self._clamp_int(om["bar_font_pt"], 0, 64, 0)
                        if pt > 0:
                            db["font_size"] = max(12, pt)
                    if "bar_width" in om:
                        bw = self._clamp_int(om["bar_width"], 0, 2200, 0)
                        if bw > 0:
                            db["width"] = bw
                    if "bar_height" in om:
                        bh = self._clamp_int(om["bar_height"], 0, 280, 0)
                        if bh > 0:
                            db["height"] = bh
                    if isinstance(om.get("bar_motion"), str) and om["bar_motion"] in (
                        "glide", "typewriter", "bounce", "slide", "fade", "random"
                    ):
                        db["motion"] = om["bar_motion"]
                    if "bar_dual_line" in om:
                        db["two_line"] = bool(om["bar_dual_line"])
                    if om.get("bar_lyric_mode") in ALL_BILINGUAL_MODES:
                        db["bilingual_mode"] = om["bar_lyric_mode"]
                    if isinstance(om.get("bar_highlight_color"), str) and om["bar_highlight_color"].strip():
                        db["accent_color"] = om["bar_highlight_color"].strip()
                    if "bar_locked" in om:
                        db["locked"] = bool(om["bar_locked"])
                    if "bar_follow_font" in om:
                        db["follow_art_font"] = bool(om["bar_follow_font"])

                    # Dynamic island migration
                    if isinstance(om.get("island_style"), str) and om["island_style"] in ("notch", "pill"):
                        di["style"] = om["island_style"]
                    if "island_follow_font" in om:
                        di["follow_art_font"] = bool(om["island_follow_font"])
                    if "island_width" in om:
                        iw = self._clamp_int(om["island_width"], 0, 1600, 0)
                        if iw > 0:
                            di["width"] = iw
                    if "island_height" in om:
                        di["height"] = self._clamp_int(om["island_height"], 0, 160, 0)
                    if "island_font_pt" in om:
                        ipt = self._clamp_int(om["island_font_pt"], 0, 42, 0)
                        if ipt > 0:
                            di["font_size"] = max(10, ipt)
                    if isinstance(om.get("island_motion"), str) and om["island_motion"] in (
                        "fluid", "dissolve", "slide", "spring"
                    ):
                        di["motion"] = om["island_motion"]
                    if isinstance(om.get("island_hover_mode"), str) and om["island_hover_mode"] in (
                        "auto_hide", "expand", "none"
                    ):
                        di["hover_mode"] = om["island_hover_mode"]
                    if om.get("island_lyric_mode") in ALL_BILINGUAL_MODES:
                        di["bilingual_mode"] = om["island_lyric_mode"]

            # 4. Import `lyric_config.json` (`settings` dict)
            if lc_data is not None:
                st = lc_data.get("settings")
                if isinstance(st, dict):
                    if isinstance(st.get("font_family"), str) and st["font_family"].strip():
                        tp["font_family"] = st["font_family"].strip()
                    if "font_bold" in st:
                        tp["font_bold"] = bool(st["font_bold"])
                    if "font_italic" in st:
                        tp["font_italic"] = bool(st["font_italic"])
                    if "spacing" in st:
                        tp["letter_spacing"] = self._clamp_int(st["spacing"], -4, 100, 2)
                    raw_tp_v3 = (
                        (raw_parsed.get("overlays") or {}).get("teleprompter")
                        if isinstance(raw_parsed, dict) and isinstance(raw_parsed.get("overlays"), dict)
                        else None
                    )
                    has_explicit_v3_angles = isinstance(raw_tp_v3, dict) and any(
                        k in raw_tp_v3 for k in ("tilt_max_deg", "angle_min", "angle_max")
                    )
                    if not has_explicit_v3_angles and ("angle_min" in st or "angle_max" in st):
                        a_min = self._clamp_int(st.get("angle_min", -30), -90, 90, -30)
                        a_max = self._clamp_int(st.get("angle_max", 30), -90, 90, 30)
                        if a_min > a_max:
                            a_min, a_max = a_max, a_min
                        tp["angle_min"] = a_min
                        tp["angle_max"] = a_max
                        tp["tilt_max_deg"] = float(max(abs(a_min), abs(a_max)))
                    if "perspective_enabled" in st:
                        tp["perspective_enabled"] = bool(st["perspective_enabled"])
                    if "persp_x_strength" in st:
                        tp["persp_x_strength"] = self._clamp_int(st["persp_x_strength"], 0, 100, 44)
                    if "persp_y_strength" in st:
                        tp["persp_y_strength"] = self._clamp_int(st["persp_y_strength"], 0, 100, 51)
                    if "persp_compensation" in st:
                        tp["persp_compensation"] = self._clamp_int(st["persp_compensation"], 0, 100, 16)
                    if "shake_intensity" in st:
                        tp["shake_intensity"] = self._clamp_int(st["shake_intensity"], 0, 15, 4)
                    if "shake_speed" in st:
                        tp["shake_speed"] = self._clamp_int(st["shake_speed"], 20, 250, 125)
                    if "h53_depth_enabled" in st:
                        tp["depth_enabled"] = bool(st["h53_depth_enabled"])
                    if "h53_depth_strength_pct" in st:
                        tp["depth_strength_pct"] = self._clamp_int(st["h53_depth_strength_pct"], 0, 100, 25)
                    if "h53_depth_layers" in st:
                        tp["depth_layers"] = self._clamp_int(st["h53_depth_layers"], 2, 16, 5)
                    if "visible_subtitle_count" in st:
                        tp["visible_subtitle_count"] = self._clamp_int(st["visible_subtitle_count"], 1, 5, 1)

                    valid_entrances = {e.value for e in EntranceStyle}
                    if isinstance(st.get("entrance_effect"), str) and st["entrance_effect"] in valid_entrances:
                        tp["entrance_style"] = st["entrance_effect"]

                    valid_exits = {e.value for e in ExitStyle}
                    if isinstance(st.get("h12_exit_effect"), str) and st["h12_exit_effect"] in valid_exits:
                        tp["exit_style"] = st["h12_exit_effect"]

                    if "glow_enabled" in st:
                        tp["glow_enabled"] = bool(st["glow_enabled"])
                    if "glow_size" in st:
                        tp["glow_size"] = self._clamp_int(st["glow_size"], 0, 48, 14)
                    if "glow_alpha" in st:
                        tp["glow_alpha"] = self._clamp_int(st["glow_alpha"], 0, 255, 42)
                    if "outline_enabled" in st:
                        tp["stroke_enabled"] = bool(st["outline_enabled"])
                    if "stroke_width" in st:
                        tp["stroke_width"] = self._clamp_float(st["stroke_width"], 0.0, 12.0, 2.0)
                    if "shadow_enabled" in st:
                        tp["shadow_enabled"] = bool(st["shadow_enabled"])
                    if "horizontal_wrap" in st:
                        tp["horizontal_wrap"] = bool(st["horizontal_wrap"])
                    if "random_font_per_song" in st:
                        theme["random_font_per_song"] = bool(st["random_font_per_song"])
                    if "random_color_per_song" in st:
                        theme["random_palette_per_song"] = bool(st["random_color_per_song"])
                    if "font_size" in st:
                        tp["base_font_size"] = self._scale_legacy_pt(st["font_size"], default=46)

            for group, values in preserved:
                group.update(values)
            gen["legacy_v2_migrated"] = True
            self._sanitize_in_place()
            self._revision += 1
            self.save()
            return True

    @classmethod
    def _normalize_legacy_style_dict(cls, raw: dict[str, Any]) -> dict[str, Any]:
        """Map legacy v2.1.1 short style keys (text/stroke/shadow/glow/outline_enabled) to v3 keys."""
        out: dict[str, Any] = {}
        key_map = {
            "text": "text_color",
            "text_color": "text_color",
            "stroke": "stroke_color",
            "stroke_color": "stroke_color",
            "outline_color": "stroke_color",
            "shadow": "shadow_color",
            "shadow_color": "shadow_color",
            "glow": "glow_color",
            "glow_color": "glow_color",
            "font_family": "font_family",
            "family": "font_family",
            "entrance_effect": "entrance_style",
            "entrance_style": "entrance_style",
            "western_entrance_effect": "western_entrance_style",
            "western_entrance_style": "western_entrance_style",
            "exit_style": "exit_style",
            "h12_exit_effect": "exit_style",
        }
        bool_map = {
            "outline_enabled": "stroke_enabled",
            "stroke_enabled": "stroke_enabled",
            "shadow_enabled": "shadow_enabled",
            "glow_enabled": "glow_enabled",
            "bold": "font_bold",
            "font_bold": "font_bold",
            "italic": "font_italic",
            "font_italic": "font_italic",
        }
        for k, v in raw.items():
            if k in key_map and isinstance(v, str) and v.strip():
                out[key_map[k]] = v.strip()
            elif k in bool_map and v is not None:
                out[bool_map[k]] = bool(v)
            elif k == "stroke_width" and v is not None:
                out["stroke_width"] = cls._clamp_float(v, 0.0, 12.0, 2.0)
        return out

    def migrate_legacy_v2_extended_if_present(
        self,
        *,
        raw_parsed: dict[str, Any] | None = None,
    ) -> bool:
        """Idempotent one-time migration of extended legacy v2.1.1 fields inside `self.path.parent`.

        Runs even if `legacy_v2_migrated` was already True, importing ONLY newly added fields
        without clobbering user's existing v3 customizations.
        """
        with self._lock:
            if self.corrupt_detected or self._data["general"].get("legacy_v2_extended_migrated", False):
                return False
            root = self.path.parent
            lyric_config_path = root / "lyric_config.json"
            ext_settings_path = root / "ext_settings.json"
            lc_data = self._read_json_dict(lyric_config_path)
            ext_data = self._read_json_dict(ext_settings_path)
            if lc_data is None and ext_data is None:
                return False

            defaults = default_settings()
            gen = self._data["general"]
            tp = self._data["overlays"]["teleprompter"]
            tp_def = defaults["overlays"]["teleprompter"]
            lyr = self._data["lyrics"]
            lyr_def = defaults["lyrics"]
            theme = self._data["theme"]
            theme_def = defaults["theme"]
            font_lib = self._data["font_library"]
            font_lib_def = defaults["font_library"]

            raw_dict = raw_parsed if isinstance(raw_parsed, dict) else {}
            raw_overlays = raw_dict.get("overlays")
            raw_tp = raw_overlays.get("teleprompter") if isinstance(raw_overlays, dict) else {}
            if not isinstance(raw_tp, dict):
                raw_tp = {}
            raw_font_lib = raw_dict.get("font_library")
            if not isinstance(raw_font_lib, dict):
                raw_font_lib = {}

            raw_has_explicit_angles = bool({"tilt_max_deg", "angle_min", "angle_max"} & set(raw_tp.keys()))
            raw_styles = raw_tp.get("style_presets")
            raw_has_explicit_presets = isinstance(raw_styles, dict) and raw_styles != tp_def["style_presets"]
            raw_has_explicit_font_scope = "random_font_scope" in raw_font_lib

            def _set_if_default(target: dict[str, Any], default_dict: dict[str, Any], key: str, value: Any) -> None:
                if target.get(key) == default_dict.get(key):
                    target[key] = value

            if lc_data is not None:
                st = lc_data.get("settings")
                if isinstance(st, dict):
                    if ("angle_min" in st or "angle_max" in st) and not raw_has_explicit_angles:
                        a_min = self._clamp_int(st.get("angle_min", -30), -90, 90, -30)
                        a_max = self._clamp_int(st.get("angle_max", 30), -90, 90, 30)
                        if a_min > a_max:
                            a_min, a_max = a_max, a_min
                        if tp.get("angle_min") == tp_def["angle_min"] and tp.get("angle_max") == tp_def["angle_max"]:
                            tp["angle_min"] = a_min
                            tp["angle_max"] = a_max
                            tp["tilt_max_deg"] = float(max(abs(a_min), abs(a_max)))
                    if "h12_lyric_opacity" in st:
                        _set_if_default(tp, tp_def, "lyric_opacity", self._clamp_int(st["h12_lyric_opacity"], 10, 100, 100))
                    if "h12_font_weight" in st:
                        _set_if_default(tp, tp_def, "font_weight", self._clamp_int(st["h12_font_weight"], 1, 99, 50))
                    if "rise_speed" in st:
                        _set_if_default(tp, tp_def, "rise_speed", self._clamp_int(st["rise_speed"], 0, 5, 1))
                    if isinstance(st.get("western_entrance_effect"), str):
                        we = st["western_entrance_effect"].strip()
                        valid_we = {"inherit"} | {e.value for e in EntranceStyle}
                        if we in valid_we:
                            _set_if_default(tp, tp_def, "western_entrance_style", we)
                    if "h95f5_translation_scale_pct" in st:
                        _set_if_default(
                            tp, tp_def, "translation_scale_pct",
                            self._clamp_int(st["h95f5_translation_scale_pct"], 45, 100, 74),
                        )
                    if "h95f5_translation_gap_px" in st:
                        _set_if_default(
                            tp, tp_def, "translation_gap_px",
                            self._clamp_int(st["h95f5_translation_gap_px"], 0, 40, 8),
                        )
                    for leg_en, leg_fam, v3_en, v3_fam in (
                        ("h51_font_ja_enabled", "h51_font_ja", "font_ja_enabled", "font_ja"),
                        ("h51_font_ko_enabled", "h51_font_ko", "font_ko_enabled", "font_ko"),
                        ("h51_font_western_enabled", "h51_font_western", "font_western_enabled", "font_western"),
                    ):
                        if leg_en in st:
                            _set_if_default(tp, tp_def, v3_en, bool(st[leg_en]))
                        if isinstance(st.get(leg_fam), str) and st[leg_fam].strip():
                            _set_if_default(tp, tp_def, v3_fam, st[leg_fam].strip())
                    if isinstance(st.get("h51_screen_name"), str) and st["h51_screen_name"].strip():
                        _set_if_default(tp, tp_def, "target_screen", st["h51_screen_name"].strip())
                    if "h12_cover_follow" in st:
                        _set_if_default(tp, tp_def, "cover_color_follow", bool(st["h12_cover_follow"]))
                    if "audio_emphasis_enabled" in st:
                        _set_if_default(tp, tp_def, "audio_emphasis_enabled", bool(st["audio_emphasis_enabled"]))
                    if "audio_emphasis_typographic_scale_pct" in st or "audio_emphasis_scale_pct" in st:
                        raw_sc = st.get("audio_emphasis_typographic_scale_pct", st.get("audio_emphasis_scale_pct", 120))
                        _set_if_default(
                            tp, tp_def, "audio_emphasis_scale_pct",
                            self._normalize_audio_emphasis_scale_pct(raw_sc, default=120),
                        )
                    if "audio_emphasis_trigger_threshold_pct" in st or "audio_emphasis_trigger_pct" in st:
                        raw_tr = st.get("audio_emphasis_trigger_threshold_pct", st.get("audio_emphasis_trigger_pct", 60))
                        _set_if_default(tp, tp_def, "audio_emphasis_trigger_pct", self._clamp_int(raw_tr, 5, 85, 60))
                    if "audio_emphasis_full_threshold_pct" in st or "audio_emphasis_full_pct" in st:
                        raw_fu = st.get("audio_emphasis_full_threshold_pct", st.get("audio_emphasis_full_pct", 85))
                        _set_if_default(tp, tp_def, "audio_emphasis_full_pct", self._clamp_int(raw_fu, 20, 98, 85))
                    if "audio_emphasis_min_delta_pct" in st:
                        _set_if_default(
                            tp, tp_def, "audio_emphasis_min_delta_pct",
                            self._clamp_int(st["audio_emphasis_min_delta_pct"], 0, 40, 15),
                        )
                    if isinstance(st.get("intro_display_mode"), str):
                        idm = st["intro_display_mode"].strip().lower()
                        if idm in ("full", "title_artist", "title_credits", "title", "body"):
                            _set_if_default(lyr, lyr_def, "intro_display_mode", idm)
                    if "instrumental_card_hold_sec" in st:
                        _set_if_default(
                            lyr, lyr_def, "instrumental_card_hold_sec",
                            self._clamp_int(st["instrumental_card_hold_sec"], 3, 60, 8),
                        )
                    if "panel_topmost" in st:
                        _set_if_default(gen, defaults["general"], "panel_topmost", bool(st["panel_topmost"]))
                    if isinstance(st.get("selected_preset"), str) and st["selected_preset"].strip():
                        _set_if_default(tp, tp_def, "active_style_preset", st["selected_preset"].strip())

                    raw_ep = st.get("h70_exit_profiles")
                    if isinstance(raw_ep, dict):
                        valid_exits = {e.value for e in ExitStyle}
                        ep_target = tp.setdefault("exit_profiles", {})
                        if not isinstance(ep_target, dict):
                            ep_target = {}
                            tp["exit_profiles"] = ep_target
                        for style_key, prof in raw_ep.items():
                            if style_key not in valid_exits or not isinstance(prof, dict) or style_key in ep_target:
                                continue
                            speed = self._clamp_float(prof.get("speed", 12), 1.0, 15.0, 12.0)
                            fade_ms = max(120, min(2500, int(round(2600.0 - speed * 155.0))))
                            flav_raw = self._clamp_float(prof.get("flavor", 50.0), 0.0, 100.0, 50.0)
                            flavor = flav_raw / 100.0 if flav_raw > 1.0 else flav_raw
                            ep_target[style_key] = {"fade_ms": fade_ms, "flavor": round(max(0.0, min(1.0, flavor)), 3)}

                raw_presets = lc_data.get("presets")
                if isinstance(raw_presets, dict) and not raw_has_explicit_presets:
                    sp_target = tp.setdefault("style_presets", {})
                    if not isinstance(sp_target, dict):
                        sp_target = {}
                        tp["style_presets"] = sp_target
                    default_presets = tp_def["style_presets"]
                    for pname, pval in raw_presets.items():
                        name = str(pname or "").strip()
                        if not name or not isinstance(pval, dict):
                            continue
                        norm = self._normalize_legacy_style_dict(pval)
                        if not norm:
                            continue
                        # Import new legacy presets AND overwrite untouched defaults if legacy customized them
                        if name not in sp_target or sp_target.get(name) == default_presets.get(name):
                            base_p = copy.deepcopy(default_presets.get(name, {}))
                            base_p.update(norm)
                            sp_target[name] = base_p

                raw_song_styles = lc_data.get("song_styles")
                if isinstance(raw_song_styles, dict):
                    ss_target = self._data.setdefault("song_styles", {})
                    if not isinstance(ss_target, dict):
                        ss_target = {}
                        self._data["song_styles"] = ss_target
                    for skey, sval in raw_song_styles.items():
                        key = str(skey or "").strip()
                        if not key or not isinstance(sval, dict) or key in ss_target:
                            continue
                        norm = self._normalize_legacy_style_dict(sval)
                        if norm:
                            ss_target[key] = norm

            if ext_data is not None:
                rf = ext_data.get("random_font")
                if isinstance(rf, dict) and isinstance(rf.get("scope"), str) and not raw_has_explicit_font_scope:
                    mapped_scope = "picked" if rf["scope"].strip().lower() == "picked" else "all"
                    _set_if_default(font_lib, font_lib_def, "random_font_scope", mapped_scope)

                rc = ext_data.get("random_color")
                if isinstance(rc, dict) and theme.get("random_color_config") == theme_def["random_color_config"]:
                    merged_rc = copy.deepcopy(theme_def["random_color_config"])
                    for k in ("scope", "hue_base", "hue_span", "custom_hue", "custom_sat", "custom_val", "strict_full"):
                        if k in rc:
                            merged_rc[k] = copy.deepcopy(rc[k])
                    theme["random_color_config"] = merged_rc
                    if isinstance(merged_rc.get("scope"), str):
                        sc = merged_rc["scope"].strip().lower()
                        if sc in ("warm", "cool", "vivid", "preset", "hue_band", "custom_hsv", "full"):
                            theme["random_color_scope"] = sc

                ls = ext_data.get("line_size")
                if isinstance(ls, dict):
                    if "enabled" in ls:
                        _set_if_default(tp, tp_def, "line_size_enabled", bool(ls["enabled"]))
                    if isinstance(ls.get("mode"), str) and ls["mode"] in ("relative", "absolute"):
                        _set_if_default(tp, tp_def, "line_size_mode", ls["mode"])
                    if "min_pt" in ls:
                        _set_if_default(tp, tp_def, "line_size_min_pt", self._clamp_int(ls["min_pt"], 10, 120, 18))
                    if "max_pt" in ls:
                        _set_if_default(tp, tp_def, "line_size_max_pt", self._clamp_int(ls["max_pt"], 10, 120, 40))
                    if "delta_pct" in ls:
                        _set_if_default(tp, tp_def, "line_size_delta_pct", self._clamp_int(ls["delta_pct"], 0, 90, 25))
                    if isinstance(ls.get("distribution"), str) and ls["distribution"] in ("uniform", "center"):
                        _set_if_default(tp, tp_def, "line_size_distribution", ls["distribution"])
                    if isinstance(ls.get("tracks"), dict) and ls["tracks"] and not tp.get("line_size_overrides"):
                        tp["line_size_overrides"] = copy.deepcopy(ls["tracks"])

                cs = ext_data.get("char_size")
                if isinstance(cs, dict):
                    if isinstance(cs.get("scope"), str) and cs["scope"] in ("relative", "absolute"):
                        _set_if_default(tp, tp_def, "char_size_scope", cs["scope"])
                    if "delta_pct" in cs:
                        _set_if_default(tp, tp_def, "char_size_delta_pct", self._clamp_int(cs["delta_pct"], 5, 80, 25))
                    if isinstance(cs.get("mode"), str) and cs["mode"] in ("uniform", "wave"):
                        _set_if_default(tp, tp_def, "char_size_mode", cs["mode"])
                    if "avoid_adjacent_equal" in cs:
                        _set_if_default(tp, tp_def, "char_avoid_adjacent_equal", bool(cs["avoid_adjacent_equal"]))

                mls = ext_data.get("min_line_stay")
                if isinstance(mls, dict) and "max_extra_hold" in mls:
                    _set_if_default(
                        tp, tp_def, "min_stay_max_extra_hold",
                        self._clamp_int(mls["max_extra_hold"], 0, 6, 3),
                    )

                sg = ext_data.get("screen_guard")
                if isinstance(sg, dict):
                    if "enabled" in sg:
                        _set_if_default(tp, tp_def, "edge_guard", bool(sg["enabled"]))
                    if "avoid_taskbar" in sg:
                        _set_if_default(tp, tp_def, "avoid_taskbar", bool(sg["avoid_taskbar"]))

            gen["legacy_v2_extended_migrated"] = True
            self._sanitize_in_place()
            self._revision += 1
            self.save()
            return True

    @staticmethod
    def _normalize_selected_player(value: Any) -> str:
        """Sanitize `general.selected_player` to a supported preset or `custom:<pattern>`."""
        return _normalize_selected_player_value(value)

    @staticmethod
    def _map_legacy_player_name(raw_player: Any) -> str | None:
        raw = str(raw_player or "").strip()
        if not raw:
            return None
        low = raw.lower()
        mapping = {
            "splayer-next": "splayer",
            "splayer": "splayer",
            "网易云音乐": "netease",
            "网易云": "netease",
            "netease": "netease",
            "qq音乐": "qq",
            "qq": "qq",
            "酷狗音乐": "kugou",
            "酷狗": "kugou",
            "kugou": "kugou",
            "spotify": "spotify",
            "通用媒体会话（smtc）": "generic_music",
            "通用媒体会话(smtc)": "generic_music",
            "smtc": "generic_music",
            "generic_music": "generic_music",
            "generic_all": "generic_all",
        }
        if low in mapping:
            return mapping[low]
        if raw in mapping:
            return mapping[raw]
        if low.startswith("custom:"):
            pattern = raw[7:].strip()
            if pattern:
                return f"custom:{pattern}"
        return None

    @staticmethod
    def _map_legacy_lyric_provider(raw_source: Any) -> str | None:
        raw = str(raw_source or "").strip()
        if not raw:
            return None
        low = raw.lower()
        mapping = {
            "网易云": "netease",
            "网易云音乐": "netease",
            "netease": "netease",
            "qq音乐": "qq",
            "qq": "qq",
            "酷狗": "kugou",
            "酷狗音乐": "kugou",
            "kugou": "kugou",
            "lrclib": "lrclib",
        }
        return mapping.get(low) or mapping.get(raw)

    def migrate_legacy_v2_player_if_present(
        self,
        *,
        raw_parsed: dict[str, Any] | None = None,
        raw_data: dict[str, Any] | None = None,
    ) -> bool:
        """Idempotent one-time migration of legacy v2.1.1 player selection & lyric source settings.

        Runs even if `legacy_v2_migrated` and `legacy_v2_extended_migrated` are already True.
        No-op without disk writes when neither `lyric_config.json` nor `ext_settings.json` exists.
        Preserves any key explicitly saved in `wuxian_v3_settings.json` (even when equal to default),
        and imports each readable file independently.
        """
        with self._lock:
            if self.corrupt_detected or self._data["general"].get("legacy_v2_player_migrated", False):
                return False
            root = self.path.parent
            lyric_config_path = root / "lyric_config.json"
            ext_settings_path = root / "ext_settings.json"

            lc_data = self._read_json_dict(lyric_config_path)
            ext_data = self._read_json_dict(ext_settings_path)
            if lc_data is None and ext_data is None:
                return False

            defaults = default_settings()
            gen = self._data["general"]
            lyr = self._data["lyrics"]
            lyr_def = defaults["lyrics"]

            effective_raw = raw_parsed if isinstance(raw_parsed, dict) else raw_data
            if not isinstance(effective_raw, dict) and self.path.is_file():
                effective_raw = self._read_json_dict(self.path)
            raw_dict = effective_raw if isinstance(effective_raw, dict) else {}
            raw_gen = raw_dict.get("general") if isinstance(raw_dict.get("general"), dict) else {}
            raw_lyr = raw_dict.get("lyrics") if isinstance(raw_dict.get("lyrics"), dict) else {}

            # P1-07: Strict key-presence guard — NEVER overwrite explicitly saved v3 settings,
            # even when their value happens to equal the default.
            raw_has_selected_player = "selected_player" in raw_gen
            raw_has_mode_pref = ("mode_preference" in raw_gen) or ("super_mode_preference" in raw_gen)
            raw_mode_pref_val = str(
                raw_gen.get("mode_preference", raw_gen.get("super_mode_preference", "")) or ""
            ).strip().lower()
            raw_has_single_provider = "single_provider" in raw_lyr
            raw_has_provider_mode = "provider_mode" in raw_lyr
            raw_has_provider_order = "provider_order" in raw_lyr

            can_migrate_player = (
                not raw_has_selected_player
                and gen.get("selected_player", "generic_music") == "generic_music"
            )

            migrated_player = False

            if lc_data is not None:
                st = lc_data.get("settings")
                if isinstance(st, dict):
                    if can_migrate_player and "player" in st:
                        mapped_player = self._map_legacy_player_name(st.get("player"))
                        # P1-07 residual: never let legacy SPlayer override explicit v3 mode_preference="normal"
                        # (nor let non-SPlayer override explicit v3 mode_preference="super").
                        if mapped_player and not (
                            raw_has_mode_pref and raw_mode_pref_val == "normal" and mapped_player == "splayer"
                        ) and not (
                            raw_has_mode_pref and raw_mode_pref_val == "super" and mapped_player != "splayer"
                        ):
                            gen["selected_player"] = mapped_player
                            migrated_player = True
                    if (
                        "source" in st
                        and not raw_has_single_provider
                        and lyr.get("single_provider") == lyr_def["single_provider"]
                    ):
                        mapped_source = self._map_legacy_lyric_provider(st.get("source"))
                        if mapped_source:
                            lyr["single_provider"] = mapped_source

            if ext_data is not None:
                ms = ext_data.get("mixed_source")
                if isinstance(ms, dict):
                    if (
                        "enabled" in ms
                        and not raw_has_provider_mode
                        and lyr.get("provider_mode") == lyr_def["provider_mode"]
                    ):
                        lyr["provider_mode"] = "mixed" if bool(ms["enabled"]) else "single"
                    raw_prio = ms.get("priority")
                    if (
                        isinstance(raw_prio, list)
                        and not raw_has_provider_order
                        and lyr.get("provider_order") == lyr_def["provider_order"]
                    ):
                        mapped_order: list[str] = []
                        for item in raw_prio:
                            pid = self._map_legacy_lyric_provider(item)
                            if pid and pid not in mapped_order:
                                mapped_order.append(pid)
                        if mapped_order:
                            for default_pid in lyr_def["provider_order"]:
                                if default_pid not in mapped_order:
                                    mapped_order.append(default_pid)
                            lyr["provider_order"] = mapped_order

            if (
                raw_has_mode_pref
                and not raw_has_selected_player
                and raw_mode_pref_val in ("normal", "super")
            ):
                pm_changed_key = "mode_preference"
            elif migrated_player:
                pm_changed_key = "selected_player"
            else:
                pm_changed_key = ""
            gen["legacy_v2_player_migrated"] = True
            self._sanitize_in_place(player_mode_changed_key=pm_changed_key)
            self._revision += 1
            self.save()
            return True

    def migrate_legacy_v2_full_parity_if_present(self, raw_parsed: dict[str, Any] | None = None) -> bool:
        """Fill gaps left by v3.1.0, independently of the older migration flags."""
        with self._lock:
            gen = self._data["general"]
            if self.corrupt_detected or gen.get("legacy_v2_full_parity_migrated"):
                return False
            root = self.path.parent
            legacy = self._read_json_dict(root / "lyric_config.json")
            ext = self._read_json_dict(root / "ext_settings.json")
            priority = self._read_json_dict(root / "mixed_priority.json")
            if legacy is None and ext is None and priority is None:
                return False

            def mapping(value: Any) -> dict:
                return value if isinstance(value, dict) else {}

            legacy, ext = mapping(legacy), mapping(ext)
            st = mapping(legacy.get("settings"))
            defaults = default_settings()
            # The new migration marker did not exist in complete v3.1.0 snapshots.
            defaults["general"].pop("legacy_v2_full_parity_migrated")
            raw = raw_parsed if raw_parsed is not None else self._read_json_dict(self.path) or {}

            def fill(section: str, key: str, value: Any) -> None:
                target, baseline, saved = self._data, defaults, raw
                for part in section.split("."):
                    target = mapping(target.get(part))
                    baseline = baseline[part]
                    saved = mapping(saved.get(part))
                # v3.1.0 serialized full sections including untouched defaults.
                # In sparse sections a present key is an explicit choice.
                sparse = not baseline.keys() <= saved.keys()
                if sparse and key in saved and saved[key] not in (None, ""):
                    return
                if value is not None and target.get(key) in (baseline[key], None, ""):
                    target[key] = value

            def number(value: Any, lo: int, hi: int) -> int | None:
                if isinstance(value, str) and re.fullmatch(r"[+-]?\d{1,9}", value.strip()):
                    value = int(value)
                return value if type(value) is int and lo <= value <= hi else None

            def color(value: Any) -> str | None:
                if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?", value.strip()):
                    return value.strip()
                return None

            if st.get("background_enabled", True):
                path = st.get("background_path")
                wallpaper = None
                if isinstance(path, str) and path.strip() and "\0" not in path:
                    wallpaper = root / path.strip()
                if st.get("background_enabled") and not (wallpaper and wallpaper.is_file()):
                    wallpaper = root / "backgrounds" / "panel_background.jpg"
                if wallpaper and wallpaper.is_file():
                    fill("theme", "wallpaper_path", str(wallpaper))
            if "background_strength" in st:
                fill("theme", "wallpaper_opacity", self._clamp_float(st["background_strength"], 0, 100, 28) / 100)
            if "background_blur" in st:
                fill("theme", "wallpaper_blur", self._clamp_int(st["background_blur"], 0, 100, 0))

            palette = mapping(st.get("ext_custom_palette", ext.get("ext_custom_palette")))
            for old, new in (("bg", "bg_primary"), ("surface", "bg_surface"),
                             ("accent", "accent"), ("text", "text_primary")):
                fill("theme.custom_colors", new, color(palette.get(old)))
            presets = {
                "custom": "custom", "starlight": "midnight_obsidian", "midnight": "midnight_obsidian",
                "dark": "midnight_obsidian", "sakura": "sakura_velvet", "rose": "sakura_velvet",
                "cyber": "cyber_teal", "teal": "cyber_teal", "amber": "amber_vinyl", "gold": "amber_vinyl",
                "crimson": "crimson_bus", "bus": "crimson_bus", "octagram": "octagram_plum", "plum": "octagram_plum",
            }
            theme = st.get("h87_frontend_theme", ext.get("h87_frontend_theme"))
            fill("theme", "preset_id", presets.get(str(theme).strip().lower()))

            art = "overlays.teleprompter"
            for key in ("text_color", "shadow_color", "glow_color"):
                fill(art, key, color(st.get(key)))
            fill(art, "stroke_color", color(st.get("stroke_color")) or color(st.get("outline_color")))
            bounds = {side: self._clamp_float(st.get("h95f5_region_" + side, end), 0, 100, end) / 100
                      for side, end in (("left", 0), ("top", 0), ("right", 100), ("bottom", 100))}
            if (bounds["left"] < bounds["right"] and bounds["top"] < bounds["bottom"]
                    and bounds != dict(left=0, top=0, right=1, bottom=1)):
                fill(art, "display_area", dict(bounds, anchor=DisplayAreaAnchor.CUSTOM.value, percent=100))
            if "h95f5_region_safe" in st:
                fill(art, "region_safe_pct", self._clamp_int(st["h95f5_region_safe"], 0, 15, 0))

            mode = mapping(ext.get("overlay_mode"))
            bar = self._data["overlays"]["desktop_bar"]
            x, y = (number(mode.get(k), -100000, 100000) for k in ("bar_x", "bar_y"))
            if bar.get("x") is None and bar.get("y") is None and x is not None and y is not None:
                bar.update(x=x, y=y)
            fill("overlays.dynamic_island", "x_offset", number(mode.get("island_offset_x"), -100000, 100000))
            fill("overlays.dynamic_island", "top_margin", number(mode.get("island_offset_y"), 1, 100000))

            direct = mapping(ext.get("splayer_direct"))
            for section, key, value in (
                ("general", "start_minimized", st.get("startup_minimized")),
                ("general", "close_to_tray", st.get("close_to_tray")),
                ("general", "screenshot_auto_hide", mapping(ext.get("screenshot_auto_hide")).get("enabled")),
                ("lyrics", "show_vocalizations", mapping(ext.get("show_vocalizations")).get("enabled")),
                ("splayer", "enabled", direct.get("enabled")),
            ):
                if type(value) is bool:
                    fill(section, key, value)
            fill("lyrics", "global_offset_ms", number(st.get("delay", legacy.get("delay")), -10000, 10000))
            corrections = st.get("sync_doctor_corrections")
            if corrections is None:
                corrections = legacy.get("sync_doctor_corrections", ext.get("sync_doctor_corrections"))
            offsets = self._data["lyrics"]["track_offsets_ms"]
            rows = corrections if isinstance(corrections, list) else mapping(corrections).values()
            for row in rows:
                if not isinstance(row, dict) or not isinstance(offsets, dict):
                    continue
                song, artist = row.get("song") or row.get("title"), row.get("artist") or ""
                delta = number(row.get("manual_adjust_ms"), -10000, 10000)
                if delta and isinstance(song, str) and song.strip() and isinstance(artist, str):
                    offsets.setdefault(TrackInfo(title=song, artist=artist).identity_key, delta)

            host = direct.get("host")
            if isinstance(host, str) and re.fullmatch(r"[\w.:-]+", host.strip()):
                fill("splayer", "host", host.strip())
            fill("splayer", "api_port", number(direct.get("port"), 1, 65535))
            fill("splayer", "bridge_port", number(direct.get("bridge_port"), 1, 65535))
            order = mapping(priority).get("priority", mapping(priority).get("order"))
            if isinstance(order, list):
                mapped = [self._map_legacy_lyric_provider(item) for item in order]
                fill("lyrics", "provider_order", list(dict.fromkeys(
                    [pid for pid in mapped if pid] + defaults["lyrics"]["provider_order"])))

            gen["legacy_v2_full_parity_migrated"] = True
            self._sanitize_in_place()
            self._revision += 1
            return self.save()

    def migrate_legacy_v2_font_scope_if_present(self) -> bool:
        """One-time idempotent repair of `font_library.random_font_scope` from legacy `ext_settings.json`.

        Recovers `scope="picked"` for users whose v3 settings previously saved default `"all"`
        alongside migrated `random_font_families`, without ever overwriting a later user switch
        back to `"all"`.
        """
        with self._lock:
            if self.corrupt_detected or self._data["general"].get("legacy_v2_font_scope_migrated", False):
                return False
            ext_settings_path = self.path.parent / "ext_settings.json"
            ext_status, ext_data = self._read_json_dict_status(ext_settings_path)
            if ext_status != "ok" or ext_data is None:
                return False

            rf = ext_data.get("random_font")
            font_lib = self._data["font_library"]
            if isinstance(rf, dict):
                legacy_scope = str(rf.get("scope") or "").strip().lower()
                raw_legacy_fams = rf.get("families")
                legacy_fams = (
                    list(dict.fromkeys(str(f).strip() for f in raw_legacy_fams if isinstance(f, str) and str(f).strip()))
                    if isinstance(raw_legacy_fams, list)
                    else []
                )
                raw_cur_fams = font_lib.get("random_font_families")
                cur_fams = (
                    list(dict.fromkeys(str(f).strip() for f in raw_cur_fams if isinstance(f, str) and str(f).strip()))
                    if isinstance(raw_cur_fams, list)
                    else []
                )
                if (
                    legacy_scope == "picked"
                    and font_lib.get("random_font_scope") == "all"
                    and len(legacy_fams) > 0
                    and len(cur_fams) > 0
                    and (cur_fams == legacy_fams or set(cur_fams) == set(legacy_fams))
                ):
                    font_lib["random_font_scope"] = "picked"

            self._data["general"]["legacy_v2_font_scope_migrated"] = True
            self._sanitize_in_place()
            self._revision += 1
            self.save()
            return True

    def migrate_legacy_ai_workbench_if_present(
        self, *, raw_parsed: dict[str, Any] | None = None
    ) -> bool:
        """One-time import of v2.1.1 ``ext_settings.json`` ``splayer_ai_review`` fields."""
        with self._lock:
            if self.corrupt_detected or self._data["general"].get("legacy_v2_ai_workbench_migrated", False):
                return False
            ext_settings_path = self.path.parent / "ext_settings.json"
            ext_status, ext_data = self._read_json_dict_status(ext_settings_path)
            if ext_status != "ok" or not isinstance(ext_data, dict):
                return False
            legacy = ext_data.get("splayer_ai_review")
            if not isinstance(legacy, dict):
                return False
            if raw_parsed is None:
                raw_parsed = self._read_json_dict(self.path) or {}
            raw_ai = raw_parsed.get("ai_workbench") if isinstance(raw_parsed, dict) else None
            explicit_keys = set(raw_ai.keys()) if isinstance(raw_ai, dict) else set()
            defaults = default_settings()
            ai = self._data.setdefault("ai_workbench", copy.deepcopy(defaults["ai_workbench"]))
            ai_def = defaults["ai_workbench"]
            if not isinstance(ai, dict):
                ai = copy.deepcopy(ai_def)
                self._data["ai_workbench"] = ai
            for key in ("auto_popup", "always_on_top", "desktop_badge", "auto_save_lyric"):
                if key in legacy and key not in explicit_keys and ai.get(key) == ai_def.get(key):
                    ai[key] = bool(legacy[key])
            if (
                "font_size" in legacy
                and "font_size" not in explicit_keys
                and ai.get("font_size") == ai_def.get("font_size")
            ):
                if type(legacy["font_size"]) is int:
                    ai["font_size"] = min(22, max(12, legacy["font_size"]))
            for key, length in (("geometry", 4), ("badge_pos", 2)):
                value = legacy.get(key)
                if key in explicit_keys or ai.get(key) != ai_def.get(key):
                    continue
                if (
                    isinstance(value, (list, tuple))
                    and len(value) == length
                    and all(type(item) is int and abs(item) <= 65536 for item in value)
                ):
                    cleaned = list(value)
                    if key == "geometry" and min(cleaned[2:]) <= 0:
                        cleaned = None
                    ai[key] = cleaned
            self._data["general"]["legacy_v2_ai_workbench_migrated"] = True
            self._sanitize_in_place()
            self._revision += 1
            self.save()
            return True

    def _sanitize_in_place(self, *, player_mode_changed_key: str = "") -> None:
        gen = self._data["general"]
        normalize_player_and_mode_settings(self._data, changed_key=player_mode_changed_key)
        web = self._data.get("web_bridge")
        if not isinstance(web, dict):
            web = self._data["web_bridge"] = {}
        web["enabled"] = bool(web.get("enabled", True))
        web["port"] = self._clamp_int(web.get("port"), 1024, 65535, 14569)
        if gen.get("gpu_acceleration") not in ("auto", "gpu", "cpu"):
            gen["gpu_acceleration"] = "auto"
        gen["retro_mode"] = bool(gen.get("retro_mode", False))
        fps = gen.get("max_render_fps")
        if type(fps) is not int or fps not in (0, 60, 30, 20):
            gen["max_render_fps"] = 0
        gen["pause_hide_seconds"] = self._clamp_int(gen.get("pause_hide_seconds", 45), 0, 300, 45)
        gen["panel_topmost"] = bool(gen.get("panel_topmost", False))
        gen["legacy_v2_migrated"] = bool(gen.get("legacy_v2_migrated", False))
        gen["legacy_v2_full_parity_migrated"] = bool(gen.get("legacy_v2_full_parity_migrated", False))
        gen["legacy_v2_extended_migrated"] = bool(gen.get("legacy_v2_extended_migrated", False))
        gen["legacy_v2_player_migrated"] = bool(gen.get("legacy_v2_player_migrated", False))
        gen["legacy_v2_font_scope_migrated"] = bool(gen.get("legacy_v2_font_scope_migrated", False))
        gen["legacy_v2_ai_workbench_migrated"] = bool(gen.get("legacy_v2_ai_workbench_migrated", False))
        for mode_id in ("teleprompter", "desktop_bar", "dynamic_island"):
            cfg = self._data["overlays"][mode_id]
            if cfg.get("bilingual_mode") not in ALL_BILINGUAL_MODES:
                cfg["bilingual_mode"] = "bilingual"

        tp = self._data["overlays"]["teleprompter"]
        if tp.get("art_style") == "tilted_card":
            tp["art_style"] = "classic_bus_3d"
        elif tp.get("art_style") not in ("classic_bus", "classic_bus_3d"):
            tp["art_style"] = "classic_bus"
        tp["font_bold"] = bool(tp.get("font_bold", False))
        tp["font_italic"] = bool(tp.get("font_italic", False))
        tp["font_weight"] = self._clamp_int(tp.get("font_weight", 50), 1, 99, 50)
        tp["base_font_size"] = self._clamp_int(tp.get("base_font_size", 46), 18, 140, 46)
        tp["letter_spacing"] = self._clamp_int(tp.get("letter_spacing", 2), -4, 100, 2)
        tp["tilt_max_deg"] = self._clamp_float(tp.get("tilt_max_deg", 30.0), 0.0, 90.0, 30.0)
        a_min = self._clamp_int(tp.get("angle_min", -30), -90, 90, -30)
        a_max = self._clamp_int(tp.get("angle_max", 30), -90, 90, 30)
        if a_min > a_max:
            a_max = a_min
        tp["angle_min"] = a_min
        tp["angle_max"] = a_max
        tp["lyric_opacity"] = self._clamp_int(tp.get("lyric_opacity", 100), 10, 100, 100)
        tp["rise_speed"] = self._clamp_int(tp.get("rise_speed", 1), 0, 5, 1)

        # 3-tier typography
        tp["line_size_enabled"] = bool(tp.get("line_size_enabled", False))
        if tp.get("line_size_mode") not in ("relative", "absolute"):
            tp["line_size_mode"] = "relative"
        ls_min = self._clamp_int(tp.get("line_size_min_pt", 18), 10, 120, 18)
        ls_max = self._clamp_int(tp.get("line_size_max_pt", 40), 10, 120, 40)
        if ls_max < ls_min:
            ls_max = ls_min
        tp["line_size_min_pt"] = ls_min
        tp["line_size_max_pt"] = ls_max
        tp["line_size_delta_pct"] = self._clamp_int(tp.get("line_size_delta_pct", 25), 0, 90, 25)
        if tp.get("line_size_distribution") not in ("uniform", "center"):
            tp["line_size_distribution"] = "uniform"
        if not isinstance(tp.get("line_size_overrides"), dict):
            tp["line_size_overrides"] = {}

        tp["char_random_enabled"] = bool(tp.get("char_random_enabled", True))
        c_min = self._clamp_int(tp.get("char_size_min", 0), 0, 160, 0)
        c_max = self._clamp_int(tp.get("char_size_max", 0), 0, 160, 0)
        c_min = 0 if c_min == 0 else max(10, c_min)
        c_max = 0 if c_max == 0 else max(10, c_max)
        if c_min > 0 and c_max > 0 and c_max < c_min:
            c_max = c_min
        tp["char_size_min"] = c_min
        tp["char_size_max"] = c_max
        if tp.get("char_size_scope") not in ("relative", "absolute"):
            tp["char_size_scope"] = "absolute"
        tp["char_size_delta_pct"] = self._clamp_int(tp.get("char_size_delta_pct", 25), 5, 80, 25)
        if tp.get("char_size_mode") not in ("uniform", "wave"):
            tp["char_size_mode"] = "uniform"
        tp["char_avoid_adjacent_equal"] = bool(tp.get("char_avoid_adjacent_equal", True))
        tp["typography_seed"] = self._clamp_int(tp.get("typography_seed", 0), 0, 0x7FFFFFFF, 0)

        tp["persp_x_strength"] = self._clamp_int(tp.get("persp_x_strength", 44), 0, 100, 44)
        tp["persp_y_strength"] = self._clamp_int(tp.get("persp_y_strength", 51), 0, 100, 51)
        tp["persp_compensation"] = self._clamp_int(tp.get("persp_compensation", 16), 0, 100, 16)
        tp["focus_3d_enabled"] = bool(tp.get("focus_3d_enabled", False))
        tp["focus_3d_avoid"] = bool(tp.get("focus_3d_avoid", True))
        tp["focus_3d_area"] = dict(zip(FOCUS_AREA_KEYS, normalize_focus_rect(tp.get("focus_3d_area"))))
        tp["shake_intensity"] = self._clamp_int(tp.get("shake_intensity", 4), 0, 15, 4)
        tp["shake_speed"] = self._clamp_int(tp.get("shake_speed", 125), 20, 250, 125)
        tp["depth_enabled"] = bool(tp.get("depth_enabled", True))
        tp["depth_strength_pct"] = self._clamp_int(tp.get("depth_strength_pct", 25), 0, 100, 25)
        tp["depth_layers"] = self._clamp_int(tp.get("depth_layers", 5), 2, 16, 5)
        tp["visible_subtitle_count"] = self._clamp_int(tp.get("visible_subtitle_count", 1), 1, 5, 1)
        tp["min_stay_ms"] = self._clamp_int(tp.get("min_stay_ms", 1400), 0, 10000, 1400)
        tp["max_stay_sec"] = self._clamp_int(tp.get("max_stay_sec", 15), 0, 120, 15)
        tp["min_stay_max_extra_hold"] = self._clamp_int(tp.get("min_stay_max_extra_hold", 3), 0, 6, 3)
        tp["fade_ms"] = self._clamp_int(tp.get("fade_ms", 520), 0, 300000, 520)

        valid_entrances = {e.value for e in EntranceStyle}
        if tp.get("western_entrance_style") not in ({"inherit"} | valid_entrances):
            tp["western_entrance_style"] = "inherit"
        valid_exits = {e.value for e in ExitStyle}
        raw_ep = tp.get("exit_profiles")
        clean_ep: dict[str, dict[str, Any]] = {}
        if isinstance(raw_ep, dict):
            for ek, ev in raw_ep.items():
                if ek in valid_exits and isinstance(ev, dict):
                    clean_ep[ek] = {
                        "fade_ms": self._clamp_int(ev.get("fade_ms", 520), 0, 300000, 520),
                        "flavor": round(self._clamp_float(ev.get("flavor", 0.5), 0.0, 1.0, 0.5), 3),
                    }
        tp["exit_profiles"] = clean_ep

        tp["translation_scale_pct"] = self._clamp_int(tp.get("translation_scale_pct", 74), 45, 100, 74)
        tp["translation_gap_px"] = self._clamp_int(tp.get("translation_gap_px", 8), 0, 40, 8)
        tp["glow_size"] = self._clamp_int(tp.get("glow_size", 14), 0, 48, 14)
        tp["glow_alpha"] = self._clamp_int(tp.get("glow_alpha", 42), 0, 255, 42)
        tp["glow_color"] = str(tp.get("glow_color") or "").strip()
        tp["stroke_enabled"] = bool(tp.get("stroke_enabled", False))
        tp["stroke_width"] = self._clamp_float(tp.get("stroke_width", 2.0), 0.0, 12.0, 2.0)
        tp["stroke_color"] = str(tp.get("stroke_color") or "#261A30").strip() or "#261A30"
        tp["shadow_enabled"] = bool(tp.get("shadow_enabled", True))
        tp["shadow_color"] = str(tp.get("shadow_color") or "#000000").strip() or "#000000"
        tp["text_color"] = str(tp.get("text_color") or "").strip()
        tp["horizontal_wrap"] = bool(tp.get("horizontal_wrap", True))
        tp["avoid_taskbar"] = bool(tp.get("avoid_taskbar", True))
        tp["edge_guard"] = bool(tp.get("edge_guard", True))
        tp["region_safe_pct"] = self._clamp_int(tp.get("region_safe_pct", 0), 0, 15, 0)
        tp["target_screen"] = str(tp.get("target_screen") or "__primary__").strip() or "__primary__"
        tp["font_ja_enabled"] = bool(tp.get("font_ja_enabled", False))
        tp["font_ja"] = str(tp.get("font_ja") or "").strip()
        tp["font_ko_enabled"] = bool(tp.get("font_ko_enabled", False))
        tp["font_ko"] = str(tp.get("font_ko") or "").strip()
        tp["font_western_enabled"] = bool(tp.get("font_western_enabled", False))
        tp["font_western"] = str(tp.get("font_western") or "").strip()
        tp["cover_color_follow"] = bool(tp.get("cover_color_follow", False))
        tp["audio_emphasis_enabled"] = bool(tp.get("audio_emphasis_enabled", False))
        tp["audio_emphasis_scale_pct"] = self._normalize_audio_emphasis_scale_pct(
            tp.get("audio_emphasis_scale_pct", 120),
            default=120,
        )
        ae_trig = self._clamp_int(tp.get("audio_emphasis_trigger_pct", 60), 5, 85, 60)
        ae_full = self._clamp_int(tp.get("audio_emphasis_full_pct", 85), 20, 98, 85)
        if ae_full <= ae_trig:
            ae_full = min(98, ae_trig + 5)
        tp["audio_emphasis_trigger_pct"] = ae_trig
        tp["audio_emphasis_full_pct"] = ae_full
        tp["audio_emphasis_min_delta_pct"] = self._clamp_int(tp.get("audio_emphasis_min_delta_pct", 15), 0, 40, 15)
        # P1-08: only seed default presets if style_presets isn't a dict; preserve user deletions/renames
        if not isinstance(tp.get("style_presets"), dict):
            tp["style_presets"] = copy.deepcopy(default_settings()["overlays"]["teleprompter"]["style_presets"])
        tp["active_style_preset"] = str(tp.get("active_style_preset") or "通用").strip() or "通用"

        db = self._data["overlays"]["desktop_bar"]
        db["width"] = self._clamp_int(db.get("width", 780), 320, 2200, 780)
        db["height"] = self._clamp_int(db.get("height", 96), 48, 280, 96)
        db["font_size"] = self._clamp_int(db.get("font_size", 24), 12, 64, 24)
        db["follow_art_font"] = bool(db.get("follow_art_font", False))
        if db.get("backdrop") not in ("glass", "glow", "transparent"):
            db["backdrop"] = "glass"

        di = self._data["overlays"]["dynamic_island"]
        if di.get("style") not in ("notch", "pill"):
            di["style"] = "notch"
        di["width"] = self._clamp_int(di.get("width", 540), 300, 1600, 540)
        h = self._clamp_int(di.get("height", 0), 0, 160, 0)
        di["height"] = 0 if h == 0 else max(32, min(160, h))
        di["font_size"] = self._clamp_int(di.get("font_size", 15), 10, 42, 15)
        di["follow_art_font"] = bool(di.get("follow_art_font", False))

        lyr = self._data["lyrics"]
        if lyr.get("provider_mode") not in ("mixed", "single"):
            lyr["provider_mode"] = "mixed"
        sp = str(lyr.get("single_provider") or "").strip()
        lyr["single_provider"] = sp or "netease"
        raw_order = lyr.get("provider_order")
        if isinstance(raw_order, list):
            clean_order = list(dict.fromkeys(str(p).strip() for p in raw_order if isinstance(p, str) and str(p).strip()))
            lyr["provider_order"] = clean_order or ["netease", "qq", "kugou", "lrclib"]
        else:
            lyr["provider_order"] = ["netease", "qq", "kugou", "lrclib"]
        if lyr.get("intro_display_mode") not in ("full", "title_artist", "title_credits", "title", "body"):
            lyr["intro_display_mode"] = "full"
        lyr["instrumental_card_hold_sec"] = self._clamp_int(lyr.get("instrumental_card_hold_sec", 8), 3, 60, 8)

        theme = self._data["theme"]
        theme["wallpaper_blur"] = self._clamp_int(theme.get("wallpaper_blur", 0), 0, 100, 0)
        valid_scopes = ("warm", "cool", "vivid", "preset", "hue_band", "custom_hsv", "full")
        if theme.get("random_color_scope") not in valid_scopes:
            theme["random_color_scope"] = "warm"

        raw_rc = theme.get("random_color_config")
        rc_def = default_settings()["theme"]["random_color_config"]
        if not isinstance(raw_rc, dict):
            raw_rc = copy.deepcopy(rc_def)
        rc_scope = str(raw_rc.get("scope") or theme["random_color_scope"]).strip().lower()
        if rc_scope not in valid_scopes:
            rc_scope = theme["random_color_scope"]

        def _clamp_pair(raw_pair: Any, lo: int, hi: int, default_pair: list[int], *, allow_wrap: bool = False) -> list[int]:
            if isinstance(raw_pair, (list, tuple)) and len(raw_pair) >= 2:
                a = self._clamp_int(raw_pair[0], lo, hi, default_pair[0])
                b = self._clamp_int(raw_pair[1], lo, hi, default_pair[1])
                if not allow_wrap and b < a:
                    b = a
                return [a, b]
            return list(default_pair)

        theme["random_color_config"] = {
            "scope": rc_scope,
            "hue_base": self._clamp_int(raw_rc.get("hue_base", 210), 0, 359, 210),
            "hue_span": self._clamp_int(raw_rc.get("hue_span", 20), 0, 180, 20),
            "custom_hue": _clamp_pair(raw_rc.get("custom_hue"), 0, 359, [0, 359], allow_wrap=True),
            "custom_sat": _clamp_pair(raw_rc.get("custom_sat"), 0, 100, [10, 100]),
            "custom_val": _clamp_pair(raw_rc.get("custom_val"), 0, 100, [55, 100]),
            "strict_full": bool(raw_rc.get("strict_full", False)),
        }

        font_lib = self._data["font_library"]
        if font_lib.get("random_font_scope") not in ("all", "picked"):
            font_lib["random_font_scope"] = "all"
        raw_rf = font_lib.get("random_font_families")
        if isinstance(raw_rf, list):
            font_lib["random_font_families"] = list(
                dict.fromkeys(str(f).strip() for f in raw_rf if isinstance(f, str) and str(f).strip())
            )
        else:
            font_lib["random_font_families"] = []
        raw_cf = font_lib.get("custom_font_files")
        if isinstance(raw_cf, list):
            font_lib["custom_font_files"] = list(
                dict.fromkeys(str(f).strip() for f in raw_cf if isinstance(f, str) and str(f).strip())
            )
        else:
            font_lib["custom_font_files"] = []

        if not isinstance(self._data.get("song_styles"), dict):
            self._data["song_styles"] = {}

        ai_defaults = default_settings()["ai_workbench"]
        ai = self._data.get("ai_workbench")
        if not isinstance(ai, dict):
            ai = copy.deepcopy(ai_defaults)
            self._data["ai_workbench"] = ai
        for key in ("auto_popup", "always_on_top", "desktop_badge", "auto_save_lyric"):
            value = ai.get(key)
            ai[key] = value if type(value) is bool else ai_defaults[key]
        ai["font_size"] = self._clamp_int(ai.get("font_size", 15), 12, 22, 15)
        raw_geom = ai.get("geometry")
        if (
            isinstance(raw_geom, (list, tuple))
            and len(raw_geom) == 4
            and all(type(item) is int and abs(item) <= 65536 for item in raw_geom)
            and min(raw_geom[2:]) > 0
        ):
            ai["geometry"] = list(raw_geom)
        else:
            ai["geometry"] = None
        raw_badge = ai.get("badge_pos")
        if (
            isinstance(raw_badge, (list, tuple))
            and len(raw_badge) == 2
            and all(type(item) is int and abs(item) <= 65536 for item in raw_badge)
        ):
            ai["badge_pos"] = list(raw_badge)
        else:
            ai["badge_pos"] = None

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._data)

    def get(self, *keys: str, default: Any = None) -> Any:
        with self._lock:
            cur: Any = self._data
            for k in keys:
                if not isinstance(cur, dict) or k not in cur:
                    return copy.deepcopy(default)
                cur = cur[k]
            return copy.deepcopy(cur)

    def set(self, *keys_and_value: Any, save: bool = True) -> None:
        if len(keys_and_value) < 2:
            raise ValueError("Need at least one key and a value")
        *keys, value = keys_and_value
        with self._lock:
            cur = self._data
            for k in keys[:-1]:
                if k not in cur or not isinstance(cur[k], dict):
                    cur[k] = {}
                cur = cur[k]
            cur[keys[-1]] = copy.deepcopy(value)
            # Keep tilt_max_deg <-> (angle_min, angle_max) synchronized cleanly
            key_tuple = tuple(keys)
            if key_tuple == ("overlays", "teleprompter", "tilt_max_deg"):
                t_val = self._clamp_float(value, 0.0, 90.0, 30.0)
                tp = self._data["overlays"]["teleprompter"]
                tp["angle_min"] = -int(round(t_val))
                tp["angle_max"] = int(round(t_val))
            elif key_tuple in (
                ("overlays", "teleprompter", "angle_min"),
                ("overlays", "teleprompter", "angle_max"),
            ):
                tp = self._data["overlays"]["teleprompter"]
                a_min = self._clamp_int(tp.get("angle_min", -30), -90, 90, -30)
                a_max = self._clamp_int(tp.get("angle_max", 30), -90, 90, 30)
                if a_min > a_max:
                    if key_tuple[-1] == "angle_min":
                        a_max = a_min
                    else:
                        a_min = a_max
                    tp["angle_min"] = a_min
                    tp["angle_max"] = a_max
                tp["tilt_max_deg"] = float(max(abs(a_min), abs(a_max)))
            elif key_tuple == ("theme", "random_color_scope"):
                rc = self._data["theme"].setdefault("random_color_config", {})
                if isinstance(rc, dict):
                    rc["scope"] = value
            elif key_tuple == ("theme", "random_color_config") and isinstance(value, dict):
                sc = str(value.get("scope") or "").strip().lower()
                if sc:
                    self._data["theme"]["random_color_scope"] = sc
            pm_changed_key = ""
            if key_tuple == ("general", "selected_player"):
                pm_changed_key = "selected_player"
            elif key_tuple == ("general", "mode_preference"):
                pm_changed_key = "mode_preference"
            elif key_tuple == ("general", "super_mode_preference"):
                self._data["general"]["mode_preference"] = copy.deepcopy(value)
                pm_changed_key = "super_mode_preference"
            self._sanitize_in_place(player_mode_changed_key=pm_changed_key)
            self._revision += 1
            if save:
                self.save()

    def update_section(self, section: str, patch: dict[str, Any], save: bool = True) -> None:
        with self._lock:
            base = self._data.get(section)
            if not isinstance(base, dict):
                base = {}
            self._data[section] = _deep_merge(base, patch)
            pm_changed_key = ""
            if section == "general" and isinstance(patch, dict):
                has_sp = "selected_player" in patch
                has_mp = ("mode_preference" in patch) or ("super_mode_preference" in patch)
                if has_sp and not has_mp:
                    pm_changed_key = "selected_player"
                elif has_mp and not has_sp:
                    pm_changed_key = (
                        "super_mode_preference"
                        if ("super_mode_preference" in patch and "mode_preference" not in patch)
                        else "mode_preference"
                    )
            if section == "overlays" and isinstance(patch.get("teleprompter"), dict):
                tp_patch = patch["teleprompter"]
                tp = self._data["overlays"]["teleprompter"]
                if isinstance(tp_patch.get("style_presets"), dict):
                    tp["style_presets"] = copy.deepcopy(tp_patch["style_presets"])
                if "tilt_max_deg" in tp_patch and "angle_min" not in tp_patch and "angle_max" not in tp_patch:
                    t_val = self._clamp_float(tp["tilt_max_deg"], 0.0, 90.0, 30.0)
                    tp["angle_min"] = -int(round(t_val))
                    tp["angle_max"] = int(round(t_val))
                elif ("angle_min" in tp_patch or "angle_max" in tp_patch) and "tilt_max_deg" not in tp_patch:
                    a_min = self._clamp_int(tp.get("angle_min", -30), -90, 90, -30)
                    a_max = self._clamp_int(tp.get("angle_max", 30), -90, 90, 30)
                    tp["tilt_max_deg"] = float(max(abs(a_min), abs(a_max)))
            self._sanitize_in_place(player_mode_changed_key=pm_changed_key)
            self._revision += 1
            if save:
                self.save()

    def save(self, force_recover_corrupt: bool = False) -> bool:
        with self._lock:
            if self.corrupt_detected and not force_recover_corrupt:
                return False
            if self.corrupt_detected and force_recover_corrupt and self.path.exists():
                backup = self.path.with_suffix(f".corrupt.{int(time.time())}.bak")
                try:
                    self.path.replace(backup)
                except OSError:
                    pass
                self.corrupt_detected = False
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".json.tmp")
            payload = json.dumps(self._data, indent=2, ensure_ascii=False)
            tmp.write_text(payload, encoding="utf-8")
            os.replace(tmp, self.path)
            return True

    def get_display_area(self) -> DisplayAreaConfig:
        raw = self.get("overlays", "teleprompter", "display_area", default={}) or {}
        try:
            anchor = DisplayAreaAnchor(raw.get("anchor", "center"))
        except ValueError:
            anchor = DisplayAreaAnchor.CENTER
        return DisplayAreaConfig(
            anchor=anchor,
            percent=max(20, min(100, int(raw.get("percent", 100)))),
            left=float(raw.get("left", 0.0)),
            top=float(raw.get("top", 0.0)),
            right=float(raw.get("right", 1.0)),
            bottom=float(raw.get("bottom", 1.0)),
        )

    def get_track_offset_ms(self, identity_key: str) -> int:
        if not identity_key:
            return 0
        offsets = self.get("lyrics", "track_offsets_ms", default={}) or {}
        val = int(offsets.get(identity_key, 0))
        return max(-10000, min(10000, val))

    def set_track_offset_ms(self, identity_key: str, offset_ms: int) -> None:
        if not identity_key:
            return
        clamped = max(-10000, min(10000, int(offset_ms)))
        with self._lock:
            offsets = self._data["lyrics"].setdefault("track_offsets_ms", {})
            if clamped == 0:
                offsets.pop(identity_key, None)
            else:
                offsets[identity_key] = clamped
            self._revision += 1
            self.save()

    def get_song_style(self, identity_key: str) -> dict[str, Any]:
        """Return a copy of the single-song DIY teleprompter style override for `identity_key`."""
        key = str(identity_key or "").strip()
        if not key:
            return {}
        with self._lock:
            styles = self._data.get("song_styles")
            if not isinstance(styles, dict):
                return {}
            entry = styles.get(key)
            return copy.deepcopy(entry) if isinstance(entry, dict) else {}

    def set_song_style(
        self,
        identity_key: str,
        style_dict: dict[str, Any],
        *,
        save: bool = True,
    ) -> None:
        """Persist or clear a single-song DIY teleprompter override for `identity_key`."""
        key = str(identity_key or "").strip()
        if not key or not isinstance(style_dict, dict):
            return
        with self._lock:
            styles = self._data.setdefault("song_styles", {})
            if not isinstance(styles, dict):
                styles = {}
                self._data["song_styles"] = styles
            cleaned = {k: copy.deepcopy(v) for k, v in style_dict.items() if v is not None and v != ""}
            if not cleaned:
                styles.pop(key, None)
            else:
                styles[key] = cleaned
            self._revision += 1
            if save:
                self.save()

    def delete_song_style(self, identity_key: str, *, save: bool = True) -> bool:
        """Remove the single-song DIY override for `identity_key`. Returns True if removed."""
        key = str(identity_key or "").strip()
        if not key:
            return False
        with self._lock:
            styles = self._data.get("song_styles")
            if not isinstance(styles, dict) or key not in styles:
                return False
            styles.pop(key, None)
            self._revision += 1
            if save:
                self.save()
            return True
