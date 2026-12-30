"""Phase A Suite 1: Core models, ConfigManager, parsers, providers, local lyrics, clock, and SPlayer bridge."""

from __future__ import annotations

import base64
import json
import socket
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
import requests

from wuxian_lyric import network
from wuxian_lyric.app import extract_cover_lyric_color, sample_random_colors
from wuxian_lyric.config import ConfigManager, default_settings
from wuxian_lyric.core.local_lyrics import (
    find_local_lyrics,
    load_local_lyrics,
    restore_online_lyrics,
    save_local_lyrics,
    scan_local_lyrics,
    writeback_splayer_lyrics,
)
from wuxian_lyric.core.lyric_parser import (
    compute_lyric_body_sha256,
    merge_translation_strict,
    parse_lrc,
    parse_lyric,
    parse_ttml,
    serialize_parsed_lyric_to_lrc,
)
from wuxian_lyric.core.lyric_providers import LyricProviderEngine, score_candidate
from wuxian_lyric.core.playback_clock import (
    PlaybackClockEngine,
    filter_lyric_document_for_intro_mode,
)
from wuxian_lyric.core.splayer_bridge import (
    SPlayerBridge,
    parse_now_playing,
    parse_splayer_lyrics,
)
from wuxian_lyric.models import (
    DisplayAreaAnchor,
    LyricLine,
    LyricWord,
    ParsedLyric,
    PlaybackSnapshot,
    TrackInfo,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class _FakeResponse:
    def __init__(
        self,
        *,
        status_code: int = 200,
        json_data: Any = None,
        text: str = "",
        content: bytes = b"",
        headers: dict[str, str] | None = None,
        url: str = "https://example.com",
    ) -> None:
        self.status_code = status_code
        self._json_data = json_data
        self.headers = dict(headers or {})
        self.url = url
        if content:
            self.content = content
            self.text = text or content.decode("utf-8", errors="replace")
        elif json_data is not None:
            raw = json.dumps(json_data, ensure_ascii=False)
            self.text = raw
            self.content = raw.encode("utf-8")
        else:
            self.text = text
            self.content = text.encode("utf-8")

    def json(self) -> Any:
        if self._json_data is not None:
            return self._json_data
        return json.loads(self.text)

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")

    def iter_content(self, chunk_size: int = 16384):
        for i in range(0, len(self.content), chunk_size):
            yield self.content[i : i + chunk_size]

    def close(self) -> None:
        pass


# ===========================================================================
# 1. ConfigManager
# ===========================================================================


class TestConfigManager:
    def test_strict_three_mode_defaults_and_atomic_save(self, tmp_path: Path) -> None:
        cfg_path = tmp_path / "settings.json"
        cm = ConfigManager(path=cfg_path)

        assert cm.get("overlays", "teleprompter", "enabled") is True
        assert cm.get("overlays", "desktop_bar", "enabled") is False
        assert cm.get("overlays", "dynamic_island", "enabled") is False
        for mode in ("teleprompter", "desktop_bar", "dynamic_island"):
            assert cm.get("overlays", mode, "bilingual_mode") == "bilingual"

        # Mutate each mode independently and confirm atomic write leaves no leftover .tmp
        cm.set("overlays", "desktop_bar", "enabled", True)
        cm.set("overlays", "desktop_bar", "bilingual_mode", "original")
        cm.set("overlays", "dynamic_island", "bilingual_mode", "translation")
        assert cfg_path.is_file()
        assert not cfg_path.with_suffix(".json.tmp").exists()

        reloaded = ConfigManager(path=cfg_path)
        assert reloaded.get("overlays", "teleprompter", "bilingual_mode") == "bilingual"
        assert reloaded.get("overlays", "desktop_bar", "bilingual_mode") == "original"
        assert reloaded.get("overlays", "dynamic_island", "bilingual_mode") == "translation"
        assert reloaded.get("overlays", "desktop_bar", "enabled") is True
        assert reloaded.get("overlays", "teleprompter", "enabled") is True

    def test_utf8_bom_load_and_sanitization(self, tmp_path: Path) -> None:
        cfg_path = tmp_path / "bom_settings.json"
        data = {
            "general": {"pause_hide_seconds": 999},
            "overlays": {
                "teleprompter": {"bilingual_mode": "invalid_mode", "base_font_size": 500},
                "desktop_bar": {"width": 100, "height": 10},
                "dynamic_island": {"width": 9999, "height": 10},
            },
        }
        cfg_path.write_bytes(("\ufeff" + json.dumps(data)).encode("utf-8"))

        cm = ConfigManager(path=cfg_path)
        assert not cm.corrupt_detected
        assert cm.get("general", "pause_hide_seconds") == 300
        assert cm.get("overlays", "teleprompter", "bilingual_mode") == "bilingual"
        assert cm.get("overlays", "teleprompter", "base_font_size") == 140
        assert cm.get("overlays", "desktop_bar", "width") == 320
        assert cm.get("overlays", "desktop_bar", "height") == 48
        assert cm.get("overlays", "dynamic_island", "width") == 1600
        assert cm.get("overlays", "dynamic_island", "height") == 32

    def test_corrupt_file_refusal_and_backup_recovery(self, tmp_path: Path) -> None:
        cfg_path = tmp_path / "corrupt.json"
        corrupt_text = "{ broken json :::"
        cfg_path.write_text(corrupt_text, encoding="utf-8")

        cm = ConfigManager(path=cfg_path)
        assert cm.corrupt_detected is True
        assert cm.corrupt_error != ""
        # Defaults loaded in memory, but save() refuses to clobber corrupt file
        assert cm.get("general", "pause_hide_seconds") == 45
        assert cm.save() is False
        assert cfg_path.read_text(encoding="utf-8") == corrupt_text

        # Explicit recovery backs up corrupt file and writes fresh settings
        cm.set("general", "pause_hide_seconds", 60, save=False)
        assert cm.save(force_recover_corrupt=True) is True
        assert cm.corrupt_detected is False
        backups = list(tmp_path.glob("corrupt.corrupt.*.bak"))
        assert len(backups) == 1
        assert backups[0].read_text(encoding="utf-8") == corrupt_text
        assert ConfigManager(path=cfg_path).get("general", "pause_hide_seconds") == 60

    def test_pause_hide_clamping_and_per_song_offset(self, tmp_path: Path) -> None:
        cm = ConfigManager(path=tmp_path / "clamp.json")
        cm.set("general", "pause_hide_seconds", -15)
        assert cm.get("general", "pause_hide_seconds") == 0
        cm.set("general", "pause_hide_seconds", 0)
        assert cm.get("general", "pause_hide_seconds") == 0
        cm.set("general", "pause_hide_seconds", 450)
        assert cm.get("general", "pause_hide_seconds") == 300

        # ±10s per-song offset clamping and cleanup at 0
        key = "netease:123|hello|world"
        cm.set_track_offset_ms(key, 25000)
        assert cm.get_track_offset_ms(key) == 10000
        cm.set_track_offset_ms(key, -25000)
        assert cm.get_track_offset_ms(key) == -10000
        cm.set_track_offset_ms(key, -1250)
        assert cm.get_track_offset_ms(key) == -1250
        cm.set_track_offset_ms(key, 0)
        assert cm.get_track_offset_ms(key) == 0
        assert key not in cm.get("lyrics", "track_offsets_ms")

        # Display area config helper
        cm.set("overlays", "teleprompter", "display_area", {"anchor": "top", "percent": 5})
        area = cm.get_display_area()
        assert area.anchor == DisplayAreaAnchor.TOP
        assert area.percent == 20

    def test_v311_repairs_full_v310_snapshot_once(self, tmp_path: Path) -> None:
        path = tmp_path / "wuxian_v3_settings.json"
        data = default_settings()
        data["general"].pop("legacy_v2_full_parity_migrated")
        for key in data["general"]:
            if key.startswith("legacy_v2_"):
                data["general"][key] = True
        path.write_text(json.dumps(data), encoding="utf-8")
        wallpaper = tmp_path / "backgrounds" / "panel_background.jpg"
        wallpaper.parent.mkdir()
        wallpaper.touch()
        settings = {
            "background_enabled": True, "background_path": "missing.jpg",
            "background_strength": 65, "background_blur": 27,
            "h87_frontend_theme": "custom",
            "ext_custom_palette": {"bg": "#123456", "surface": "#234567", "accent": "#abcdef", "text": "#fedcba"},
            "text_color": "#ff0000", "outline_color": "#112233", "glow_color": "#00ffff",
            "shadow_color": "#334455", "h95f5_region_left": 12, "h95f5_region_bottom": 75,
            "h95f5_region_safe": 8, "startup_minimized": True, "close_to_tray": False, "delay": -300,
            "sync_doctor_corrections": {"old": {"song": "Song", "artist": "Singer", "manual_adjust_ms": 125}},
        }
        (tmp_path / "lyric_config.json").write_text(json.dumps({"settings": settings}), encoding="utf-8")
        ext = {
            "overlay_mode": {"bar_x": -200, "bar_y": 50, "island_offset_x": -12, "island_offset_y": 28},
            "screenshot_auto_hide": {"enabled": False}, "show_vocalizations": {"enabled": False},
            "splayer_direct": {"enabled": False, "host": "localhost", "port": 15000, "bridge_port": 15001},
        }
        (tmp_path / "ext_settings.json").write_text(json.dumps(ext), encoding="utf-8")
        (tmp_path / "mixed_priority.json").write_text('{"priority":["酷狗音乐","QQ音乐"]}', encoding="utf-8")
        cm = ConfigManager(path)
        assert cm.get("general", "legacy_v2_full_parity_migrated") is True
        assert cm.get("theme", "wallpaper_path") == str(wallpaper)
        assert cm.get("theme", "wallpaper_opacity") == 0.65
        assert cm.get("theme", "wallpaper_blur") == 27
        assert cm.get("theme", "preset_id") == "custom"
        assert cm.get("theme", "custom_colors") == {
            "bg_primary": "#123456", "bg_surface": "#234567", "accent": "#abcdef", "text_primary": "#fedcba"}
        art = cm.get("overlays", "teleprompter")
        assert art["text_color"] == "#ff0000" and art["stroke_color"] == "#112233"
        assert art["shadow_color"] == "#334455" and art["glow_color"] == "#00ffff"
        assert art["region_safe_pct"] == 8
        area = cm.get_display_area()
        assert area.anchor == DisplayAreaAnchor.CUSTOM and area.left == .12 and area.bottom == .75
        assert cm.get("overlays", "desktop_bar", "x") == -200
        assert cm.get("overlays", "desktop_bar", "y") == 50
        assert cm.get("overlays", "dynamic_island", "x_offset") == -12
        assert cm.get("overlays", "dynamic_island", "top_margin") == 28
        assert cm.get("general", "start_minimized") and not cm.get("general", "close_to_tray")
        assert not cm.get("general", "screenshot_auto_hide") and not cm.get("lyrics", "show_vocalizations")
        assert cm.get("lyrics", "global_offset_ms") == -300
        assert cm.get_track_offset_ms(TrackInfo(title="Song", artist="Singer").identity_key) == 125
        assert cm.get("lyrics", "provider_order") == ["kugou", "qq", "netease", "lrclib"]
        assert cm.get("splayer", "api_port") == 15000 and cm.get("splayer", "bridge_port") == 15001
        assert cm.get("splayer", "host") == "localhost" and not cm.get("splayer", "enabled")
        cm.set("lyrics", "global_offset_ms", 0)
        again = ConfigManager(path)
        assert not again.migrate_legacy_v2_full_parity_if_present()
        assert again.get("lyrics", "global_offset_ms") == 0

    @pytest.mark.parametrize("broken", ["named_fonts", "lyric_config", "ext_settings"])
    def test_v311_isolates_broken_legacy_files(self, tmp_path: Path, broken: str) -> None:
        files = {
            "named_fonts": [{"name": "Custom", "family": "Example"}],
            "lyric_config": {"settings": {"player": "QQ音乐", "delay": 123, "h12_font_weight": 70}},
            "ext_settings": {"overlay_mode": {"enabled_modes": ["bar"]}, "mixed_source": {"enabled": False}},
        }
        for name, value in files.items():
            (tmp_path / f"{name}.json").write_text("{" if name == broken else json.dumps(value), encoding="utf-8")
        cm = ConfigManager(tmp_path / "settings.json")
        assert cm.get("general", "legacy_v2_migrated")
        if broken != "named_fonts":
            assert cm.get("font_library", "presets", "Custom", "font_family") == "Example"
        if broken != "lyric_config":
            assert cm.get("lyrics", "global_offset_ms") == 123
            assert cm.get("overlays", "teleprompter", "font_weight") == 70
            assert cm.get("general", "selected_player") == "qq"
        if broken != "ext_settings":
            assert cm.get("overlays", "desktop_bar", "enabled")
            assert cm.get("lyrics", "provider_mode") == "single"

    def test_v311_preserves_v3_choices(self, tmp_path: Path) -> None:
        path = tmp_path / "settings.json"
        key = TrackInfo(title="Song").identity_key
        saved = {"theme": {"preset_id": "amber_vinyl", "wallpaper_opacity": 0.8},
                 "general": {"start_minimized": False}, "overlays": {"desktop_bar": {"x": 12}},
                 "lyrics": {"global_offset_ms": 280, "track_offsets_ms": {key: -10}}}
        path.write_text(json.dumps(saved), encoding="utf-8")
        st = {"startup_minimized": True, "h87_frontend_theme": "rose", "background_strength": 42,
              "delay": 700, "sync_doctor_corrections": [{"song": "Song", "manual_adjust_ms": 100}]}
        (tmp_path / "lyric_config.json").write_text(json.dumps({"settings": st}), encoding="utf-8")
        (tmp_path / "ext_settings.json").write_text('{"overlay_mode":{"bar_x":8,"bar_y":9}}', encoding="utf-8")
        cm = ConfigManager(path)
        assert cm.get("theme", "preset_id") == "amber_vinyl" and cm.get("theme", "wallpaper_opacity") == .8
        assert cm.get("general", "start_minimized") is False
        assert cm.get("overlays", "desktop_bar", "x") == 12 and cm.get("overlays", "desktop_bar", "y") is None
        assert cm.get("lyrics", "global_offset_ms") == 280 and cm.get_track_offset_ms(key) == -10

    def test_migrate_legacy_v2_if_present_and_idempotency(self, tmp_path: Path) -> None:
        # 1. Clean fresh directory without legacy files -> no-op, does not write settings.json
        fresh_dir = tmp_path / "fresh_install"
        fresh_dir.mkdir()
        fresh_cfg = fresh_dir / "settings.json"
        cm_fresh = ConfigManager(path=fresh_cfg)
        assert cm_fresh.get("general", "legacy_v2_migrated") is False
        assert cm_fresh.migrate_legacy_v2_if_present() is False
        assert not fresh_cfg.exists()

        # 2. Legacy v2.1.1 directory with fonts/ + named_fonts.json + ext_settings.json + lyric_config.json
        legacy_dir = tmp_path / "legacy_v2"
        fonts_dir = legacy_dir / "fonts"
        fonts_dir.mkdir(parents=True)
        sample_ttf = fonts_dir / "sample.ttf"
        sample_ttf.write_bytes(b"\x00\x01\x00\x00FAKE_TTF_DATA")

        (legacy_dir / "named_fonts.json").write_text(
            json.dumps(
                {
                    "fonts": [
                        {
                            "name": "手写水墨",
                            "family": "汉标西红市首字体",
                            "size": 32,
                            "bold": True,
                            "italic": True,
                            "stroke_width": 2.5,
                            "spacing": 18,
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (legacy_dir / "ext_settings.json").write_text(
            json.dumps(
                {
                    "random_font": {"families": ["汉标西红市首字体", "正楷"]},
                    "random_color": {"scope": "vivid"},
                    "char_size": {"enabled": True, "min_pt": 22, "max_pt": 42},
                    "min_line_stay": {"enabled": True, "min_ms": 1800},
                    "pause_hide": {"enabled": True, "timeout_sec": 30},
                    "overlay_mode": {
                        "enabled_modes": ["art", "bar"],
                        "art_lyric_mode": "bilingual",
                        "bar_backdrop": "glass",
                        "bar_width": 820,
                        "bar_height": 102,
                        "bar_lyric_mode": "original",
                        "island_style": "pill",
                        "island_width": 500,
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (legacy_dir / "lyric_config.json").write_text(
            json.dumps(
                {
                    "settings": {
                        "font_family": "汉标西红市首字体",
                        "font_size": 36,
                        "font_bold": True,
                        "font_italic": False,
                        "spacing": 22,
                        "angle_min": -28,
                        "angle_max": 30,
                        "perspective_enabled": True,
                        "persp_x_strength": 50,
                        "persp_y_strength": 55,
                        "persp_compensation": 20,
                        "shake_intensity": 5,
                        "shake_speed": 110,
                        "h53_depth_enabled": True,
                        "h53_depth_strength_pct": 35,
                        "h53_depth_layers": 4,
                        "visible_subtitle_count": 3,
                        "entrance_effect": "bounce",
                        "h12_exit_effect": "per_char",
                        "glow_enabled": True,
                        "glow_size": 18,
                        "glow_alpha": 64,
                        "outline_enabled": True,
                        "stroke_width": 3.0,
                        "shadow_enabled": True,
                        "horizontal_wrap": True,
                        "random_font_per_song": True,
                        "random_color_per_song": True,
                    }
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        legacy_cfg = legacy_dir / "settings.json"
        cm = ConfigManager(path=legacy_cfg)
        assert legacy_cfg.is_file()
        assert cm.get("general", "legacy_v2_migrated") is True

        # Custom fonts, named presets, and random font pool imported
        custom_files = cm.get("font_library", "custom_font_files")
        assert str(sample_ttf.resolve()) in custom_files
        presets = cm.get("font_library", "presets")
        assert "手写水墨" in presets
        assert presets["手写水墨"]["font_family"] == "汉标西红市首字体"
        assert presets["手写水墨"]["base_font_size"] == int(round(32 * 1.45))
        assert presets["手写水墨"]["bold"] is True
        assert presets["手写水墨"]["italic"] is True
        assert presets["手写水墨"]["stroke_width"] == 2.5
        assert presets["手写水墨"]["letter_spacing"] == 18
        assert cm.get("font_library", "random_font_families") == ["汉标西红市首字体", "正楷"]

        # Theme & general settings imported
        assert cm.get("theme", "random_color_scope") == "vivid"
        assert cm.get("theme", "random_font_per_song") is True
        assert cm.get("theme", "random_palette_per_song") is True
        assert cm.get("general", "pause_hide_seconds") == 30

        # Classic bus artistic teleprompter + overlay modes imported
        tp = cm.get("overlays", "teleprompter")
        assert tp["art_style"] == "classic_bus"
        assert tp["enabled"] is True
        assert tp["font_family"] == "汉标西红市首字体"
        assert tp["base_font_size"] == int(round(36 * 1.45))
        assert tp["font_bold"] is True
        assert tp["letter_spacing"] == 22
        assert tp["tilt_max_deg"] == 30.0
        assert tp["persp_x_strength"] == 50
        assert tp["persp_y_strength"] == 55
        assert tp["persp_compensation"] == 20
        assert tp["shake_intensity"] == 5
        assert tp["shake_speed"] == 110
        assert tp["depth_enabled"] is True
        assert tp["depth_strength_pct"] == 35
        assert tp["depth_layers"] == 4
        assert tp["visible_subtitle_count"] == 3
        assert tp["entrance_style"] == "bounce"
        assert tp["exit_style"] == "per_char"
        assert tp["glow_size"] == 18
        assert tp["glow_alpha"] == 64
        assert tp["stroke_enabled"] is True
        assert tp["stroke_width"] == 3.0
        assert tp["char_size_min"] == 22 and tp["char_size_max"] == 42
        assert tp["min_stay_ms"] == 1800

        assert cm.get("overlays", "desktop_bar", "enabled") is True
        assert cm.get("overlays", "desktop_bar", "width") == 820
        assert cm.get("overlays", "desktop_bar", "height") == 102
        assert cm.get("overlays", "desktop_bar", "bilingual_mode") == "original"
        assert cm.get("overlays", "dynamic_island", "enabled") is False
        assert cm.get("overlays", "dynamic_island", "style") == "pill"

        # 3. Idempotent on reload: user edits survive even while legacy files remain on disk
        cm.set("overlays", "teleprompter", "shake_intensity", 1)
        cm.set("overlays", "teleprompter", "art_style", "classic_bus_3d")
        reloaded = ConfigManager(path=legacy_cfg)
        assert reloaded.get("general", "legacy_v2_migrated") is True
        assert reloaded.migrate_legacy_v2_if_present() is False
        assert reloaded.get("overlays", "teleprompter", "shake_intensity") == 1
        assert reloaded.get("overlays", "teleprompter", "art_style") == "classic_bus_3d"

    def test_migrate_tilted_card_to_classic_bus_3d(self, tmp_path: Path) -> None:
        path = tmp_path / "settings.json"
        path.write_text(json.dumps({"overlays": {"teleprompter": {"art_style": "tilted_card"}}}), encoding="utf-8")
        (tmp_path / "lyric_config.json").write_text('{"settings": {"spacing": 4}}', encoding="utf-8")
        config = ConfigManager(path=path)
        assert config.get("overlays", "teleprompter", "art_style") == "classic_bus_3d"
        config.save()
        assert json.loads(path.read_text(encoding="utf-8"))["overlays"]["teleprompter"]["art_style"] == "classic_bus_3d"
        config.set("overlays", "teleprompter", "art_style", "unknown", save=False)
        assert config.get("overlays", "teleprompter", "art_style") == "classic_bus"

        # Orbital 3D focus region defaults & sanitization (min span 0.12, clamped to [0, 1])
        assert config.get("overlays", "teleprompter", "focus_3d_enabled") is False
        assert config.get("overlays", "teleprompter", "focus_3d_avoid") is True
        config.set(
            "overlays",
            "teleprompter",
            "focus_3d_area",
            {"left": -0.5, "top": 0.95, "right": -0.45, "bottom": 1.3},
            save=False,
        )
        fa = config.get("overlays", "teleprompter", "focus_3d_area")
        assert 0.0 <= fa["left"] < fa["right"] <= 1.0
        assert 0.0 <= fa["top"] < fa["bottom"] <= 1.0
        assert (fa["right"] - fa["left"]) >= 0.119
        assert (fa["bottom"] - fa["top"]) >= 0.119

        # Depth layers support up to 16 tiers cleanly
        config.set("overlays", "teleprompter", "depth_layers", 16, save=False)
        assert config.get("overlays", "teleprompter", "depth_layers") == 16
        config.set("overlays", "teleprompter", "depth_layers", 99, save=False)
        assert config.get("overlays", "teleprompter", "depth_layers") == 16

    def test_migrate_legacy_v2_extended_without_clobbering_v3(self, tmp_path: Path) -> None:
        ext_dir = tmp_path / "legacy_ext"
        ext_dir.mkdir()
        cfg_path = ext_dir / "settings.json"

        # Seed an already-migrated v3 settings file with two custom user v3 choices
        initial_v3 = {
            "general": {"legacy_v2_migrated": True, "legacy_v2_extended_migrated": False},
            "overlays": {"teleprompter": {"lyric_opacity": 77}},
            "lyrics": {"intro_display_mode": "body"},
        }
        cfg_path.write_text(json.dumps(initial_v3, ensure_ascii=False), encoding="utf-8")

        (ext_dir / "lyric_config.json").write_text(
            json.dumps(
                {
                    "settings": {
                        "angle_min": -42,
                        "angle_max": 18,
                        "h12_lyric_opacity": 55,  # must NOT clobber user's 77
                        "h12_font_weight": 75,
                        "rise_speed": 3,
                        "western_entrance_effect": "bounce",
                        "h70_exit_profiles": {"fade": {"speed": 10, "flavor": 65}},
                        "intro_display_mode": "title",  # must NOT clobber user's "body"
                        "background_blur": 35,
                    },
                    "song_styles": {
                        "netease:99|moon|star": {
                            "text": "#FFCC00",
                            "outline_enabled": True,
                            "stroke": "#221133",
                            "stroke_width": 2.5,
                        }
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (ext_dir / "ext_settings.json").write_text(
            json.dumps(
                {
                    "random_color": {
                        "scope": "hue_band",
                        "hue_base": 195,
                        "hue_span": 25,
                        "strict_full": False,
                    },
                    "line_size": {
                        "enabled": True,
                        "mode": "absolute",
                        "min_pt": 20,
                        "max_pt": 44,
                        "distribution": "center",
                    },
                    "char_size": {
                        "scope": "relative",
                        "delta_pct": 30,
                        "mode": "wave",
                        "avoid_adjacent_equal": False,
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        cm = ConfigManager(path=cfg_path)
        assert cm.get("general", "legacy_v2_extended_migrated") is True

        tp = cm.get("overlays", "teleprompter")
        assert tp["angle_min"] == -42 and tp["angle_max"] == 18
        assert tp["font_weight"] == 75
        assert tp["rise_speed"] == 3
        assert tp["western_entrance_style"] == "bounce"
        assert tp["exit_profiles"]["fade"] == {"fade_ms": 1050, "flavor": 0.65}
        assert tp["line_size_enabled"] is True
        assert tp["line_size_mode"] == "absolute"
        assert tp["line_size_min_pt"] == 20 and tp["line_size_max_pt"] == 44
        assert tp["line_size_distribution"] == "center"
        assert tp["char_size_scope"] == "relative"
        assert tp["char_size_delta_pct"] == 30
        assert tp["char_size_mode"] == "wave"
        assert tp["char_avoid_adjacent_equal"] is False

        # Existing non-default v3 customizations MUST NOT be clobbered!
        assert tp["lyric_opacity"] == 77
        assert cm.get("lyrics", "intro_display_mode") == "body"

        # Theme & song_styles imported cleanly
        assert cm.get("theme", "wallpaper_blur") == 35
        rc = cm.get("theme", "random_color_config")
        assert rc["scope"] == "hue_band" and rc["hue_base"] == 195 and rc["hue_span"] == 25
        assert cm.get_song_style("netease:99|moon|star") == {
            "text_color": "#FFCC00",
            "stroke_enabled": True,
            "stroke_color": "#221133",
            "stroke_width": 2.5,
        }

        # CRUD helpers + idempotent reload
        cm.set_song_style("custom:1", {"text_color": "#00FFFF"})
        assert cm.get_song_style("custom:1")["text_color"] == "#00FFFF"
        assert cm.delete_song_style("custom:1") is True
        assert cm.get_song_style("custom:1") == {}

        reloaded = ConfigManager(path=cfg_path)
        assert reloaded.get("general", "legacy_v2_extended_migrated") is True
        assert reloaded.migrate_legacy_v2_extended_if_present() is False
        assert reloaded.get("overlays", "teleprompter", "lyric_opacity") == 77

    def test_gpt_audit_p1_04_p1_05_p1_06_p1_08_config_regressions(self, tmp_path: Path) -> None:
        # P1-04: audio_emphasis_scale_pct strictly monotonic 100..200; legacy delta (60) -> 160
        leg_dir = tmp_path / "p104_leg"
        leg_dir.mkdir()
        (leg_dir / "lyric_config.json").write_text(
            json.dumps({"settings": {"audio_emphasis_scale_pct": 60}}),
            encoding="utf-8",
        )
        cm_leg = ConfigManager(path=leg_dir / "settings.json")
        assert cm_leg.get("overlays", "teleprompter", "audio_emphasis_scale_pct") == 160
        cm_leg.set("overlays", "teleprompter", "audio_emphasis_scale_pct", 250)
        assert cm_leg.get("overlays", "teleprompter", "audio_emphasis_scale_pct") == 200
        cm_leg.set("overlays", "teleprompter", "audio_emphasis_scale_pct", 100)
        assert cm_leg.get("overlays", "teleprompter", "audio_emphasis_scale_pct") == 100

        # P1-05: raw JSON with tilt_max_deg=5 (and no angle_min/angle_max) loads as -5..5, NOT ±30
        p105_path = tmp_path / "p105.json"
        p105_path.write_text(
            json.dumps({"overlays": {"teleprompter": {"tilt_max_deg": 5.0}}}),
            encoding="utf-8",
        )
        cm_ang = ConfigManager(path=p105_path)
        assert cm_ang.get("overlays", "teleprompter", "angle_min") == -5
        assert cm_ang.get("overlays", "teleprompter", "angle_max") == 5
        assert cm_ang.get("overlays", "teleprompter", "tilt_max_deg") == 5.0

        # P1-06: font_library.random_font_scope persists "all" vs "picked" cleanly
        cm_scope = ConfigManager(path=tmp_path / "p106.json")
        assert cm_scope.get("font_library", "random_font_scope") == "all"
        cm_scope.set("font_library", "random_font_families", ["Microsoft YaHei"], save=False)
        cm_scope.set("font_library", "random_font_scope", "picked", save=True)
        reloaded_scope = ConfigManager(path=tmp_path / "p106.json")
        assert reloaded_scope.get("font_library", "random_font_scope") == "picked"
        assert reloaded_scope.get("font_library", "random_font_families") == ["Microsoft YaHei"]

        # P1-08: deleting default preset ("通用") stays deleted after reload (never resurrected!)
        p108_path = tmp_path / "p108.json"
        cm_pre = ConfigManager(path=p108_path)
        presets = cm_pre.get("overlays", "teleprompter", "style_presets")
        assert "通用" in presets
        del presets["通用"]
        cm_pre.set("overlays", "teleprompter", "style_presets", presets, save=True)
        cm_pre_reloaded = ConfigManager(path=p108_path)
        assert "通用" not in cm_pre_reloaded.get("overlays", "teleprompter", "style_presets")
        assert "心碎" in cm_pre_reloaded.get("overlays", "teleprompter", "style_presets")

    def test_slice91_migrate_legacy_v2_player_if_present_and_idempotency(self, tmp_path: Path) -> None:
        # 1. Runs even when legacy_v2_migrated & legacy_v2_extended_migrated are ALREADY True!
        mig_dir = tmp_path / "legacy_player_mig"
        mig_dir.mkdir()
        cfg_path = mig_dir / "settings.json"
        cfg_path.write_text(
            json.dumps(
                {
                    "general": {
                        "legacy_v2_migrated": True,
                        "legacy_v2_extended_migrated": True,
                        "legacy_v2_player_migrated": False,
                    }
                }
            ),
            encoding="utf-8",
        )
        (mig_dir / "lyric_config.json").write_text(
            json.dumps({"settings": {"player": "SPlayer-Next", "source": "网易云"}}, ensure_ascii=False),
            encoding="utf-8",
        )
        (mig_dir / "ext_settings.json").write_text(
            json.dumps(
                {"mixed_source": {"enabled": False, "priority": ["QQ音乐", "酷狗", "网易云"]}},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        cm = ConfigManager(path=cfg_path)
        assert cm.get("general", "legacy_v2_player_migrated") is True
        assert cm.get("general", "selected_player") == "splayer"
        assert cm.get("lyrics", "single_provider") == "netease"
        assert cm.get("lyrics", "provider_mode") == "single"
        assert cm.get("lyrics", "provider_order") == ["qq", "kugou", "netease", "lrclib"]

        # 2. Idempotent on reload: user edits survive while legacy files remain
        cm.set("general", "selected_player", "spotify")
        reloaded = ConfigManager(path=cfg_path)
        assert reloaded.get("general", "legacy_v2_player_migrated") is True
        assert reloaded.migrate_legacy_v2_player_if_present() is False
        assert reloaded.get("general", "selected_player") == "spotify"

        # 3. Explicit non-default v3 user choices are NOT clobbered during first player migration
        keep_dir = tmp_path / "legacy_player_no_clobber"
        keep_dir.mkdir()
        keep_cfg = keep_dir / "settings.json"
        keep_cfg.write_text(
            json.dumps(
                {
                    "general": {
                        "legacy_v2_migrated": True,
                        "legacy_v2_extended_migrated": True,
                        "legacy_v2_player_migrated": False,
                        "selected_player": "qq",
                    },
                    "lyrics": {"single_provider": "kugou", "provider_mode": "single"},
                }
            ),
            encoding="utf-8",
        )
        (keep_dir / "lyric_config.json").write_text(
            json.dumps({"settings": {"player": "SPlayer-Next", "source": "网易云"}}, ensure_ascii=False),
            encoding="utf-8",
        )
        (keep_dir / "ext_settings.json").write_text(
            json.dumps({"mixed_source": {"enabled": True, "priority": ["网易云", "QQ音乐"]}}, ensure_ascii=False),
            encoding="utf-8",
        )

        cm_keep = ConfigManager(path=keep_cfg)
        assert cm_keep.get("general", "legacy_v2_player_migrated") is True
        assert cm_keep.get("general", "selected_player") == "qq"
        assert cm_keep.get("lyrics", "single_provider") == "kugou"
        assert cm_keep.get("lyrics", "provider_mode") == "single"

    def test_audit102_p1_06_p1_07_p2_06_normalization_and_migration_safety(self, tmp_path: Path) -> None:
        from wuxian_lyric.config import normalize_player_and_mode_settings

        # P1-06: full normalize_player_and_mode_settings matrix
        c1 = {"general": {"selected_player": "netease", "mode_preference": "super"}}
        normalize_player_and_mode_settings(c1, changed_key="mode_preference")
        assert c1["general"]["selected_player"] == "splayer"
        assert c1["general"]["mode_preference"] == "super"

        c2 = {"general": {"selected_player": "splayer", "mode_preference": "auto"}}
        normalize_player_and_mode_settings(c2, changed_key="mode_preference")
        assert c2["general"]["selected_player"] == "generic_music"

        c3 = {"general": {"selected_player": "splayer", "mode_preference": "normal"}}
        normalize_player_and_mode_settings(c3, changed_key="mode_preference")
        assert c3["general"]["selected_player"] == "generic_music"

        c4 = {"general": {"selected_player": "netease", "mode_preference": "super"}}
        normalize_player_and_mode_settings(c4, changed_key="selected_player")
        assert c4["general"]["selected_player"] == "netease"
        assert c4["general"]["mode_preference"] == "normal"

        # Load-time contradiction resolution: saved splayer + normal resolves to splayer + super
        contradict_path = tmp_path / "contradict.json"
        contradict_path.write_text(
            json.dumps({"general": {"selected_player": "splayer", "mode_preference": "normal"}}),
            encoding="utf-8",
        )
        cm_con = ConfigManager(path=contradict_path)
        assert cm_con.get("general", "selected_player") == "splayer"
        assert cm_con.get("general", "mode_preference") == "super"

        # P1-07: Explicit v3 defaults in raw JSON MUST NOT be overwritten by legacy files!
        explicit_dir = tmp_path / "p107_explicit_defaults"
        explicit_dir.mkdir()
        explicit_cfg = explicit_dir / "settings.json"
        explicit_cfg.write_text(
            json.dumps(
                {
                    "general": {
                        "selected_player": "generic_music",
                        "legacy_v2_migrated": True,
                        "legacy_v2_extended_migrated": True,
                        "legacy_v2_player_migrated": False,
                    },
                    "lyrics": {
                        "single_provider": "netease",
                        "provider_mode": "mixed",
                    },
                }
            ),
            encoding="utf-8",
        )
        (explicit_dir / "lyric_config.json").write_text(
            json.dumps({"settings": {"player": "SPlayer-Next", "source": "QQ音乐"}}, ensure_ascii=False),
            encoding="utf-8",
        )
        (explicit_dir / "ext_settings.json").write_text(
            json.dumps({"mixed_source": {"enabled": False, "priority": ["酷狗", "QQ音乐"]}}, ensure_ascii=False),
            encoding="utf-8",
        )
        cm_exp = ConfigManager(path=explicit_cfg)
        assert cm_exp.get("general", "selected_player") == "generic_music"
        assert cm_exp.get("lyrics", "single_provider") == "netease"
        assert cm_exp.get("lyrics", "provider_mode") == "mixed"

        # P2-06: Corrupt legacy file does NOT flip legacy_v2_player_migrated -> retries cleanly once fixed!
        retry_dir = tmp_path / "p206_corrupt_retry"
        retry_dir.mkdir()
        retry_cfg = retry_dir / "settings.json"
        retry_cfg.write_text(
            json.dumps(
                {
                    "general": {
                        "legacy_v2_migrated": True,
                        "legacy_v2_extended_migrated": True,
                        "legacy_v2_player_migrated": False,
                    }
                }
            ),
            encoding="utf-8",
        )
        (retry_dir / "lyric_config.json").write_text("{ broken json :::", encoding="utf-8")
        cm_bad = ConfigManager(path=retry_cfg)
        assert cm_bad.get("general", "legacy_v2_player_migrated") is False
        assert cm_bad.get("general", "selected_player") == "generic_music"

        # Next launch after legacy file is valid retries & migrates cleanly
        (retry_dir / "lyric_config.json").write_text(
            json.dumps({"settings": {"player": "SPlayer-Next", "source": "QQ音乐"}}, ensure_ascii=False),
            encoding="utf-8",
        )
        cm_retry = ConfigManager(path=retry_cfg)
        assert cm_retry.get("general", "legacy_v2_player_migrated") is True
        assert cm_retry.get("general", "selected_player") == "splayer"
        assert cm_retry.get("lyrics", "single_provider") == "qq"

        # P1-07 residual: Raw v3 JSON containing ONLY general.mode_preference="normal" (without selected_player)
        # + legacy lyric_config.json player="SPlayer-Next" MUST preserve mode_preference="normal"
        # and MUST NOT migrate selected_player to "splayer"!
        mp_dir = tmp_path / "p107_mode_pref_only"
        mp_dir.mkdir()
        mp_cfg = mp_dir / "settings.json"
        mp_cfg.write_text(
            json.dumps(
                {
                    "general": {
                        "mode_preference": "normal",
                        "legacy_v2_migrated": True,
                        "legacy_v2_extended_migrated": True,
                        "legacy_v2_player_migrated": False,
                    }
                }
            ),
            encoding="utf-8",
        )
        (mp_dir / "lyric_config.json").write_text(
            json.dumps({"settings": {"player": "SPlayer-Next", "source": "网易云"}}, ensure_ascii=False),
            encoding="utf-8",
        )
        cm_mp = ConfigManager(path=mp_cfg)
        assert cm_mp.get("general", "mode_preference") == "normal"
        assert cm_mp.get("general", "selected_player") != "splayer"
        assert cm_mp.get("general", "selected_player") == "generic_music"

        # Real-world upgrade from early v3.0.0: raw v3 JSON had default mode_preference="auto"
        # (without selected_player) + legacy lyric_config.json player="SPlayer-Next" MUST migrate
        # to selected_player="splayer" and mode_preference="super"!
        auto_dir = tmp_path / "p107_auto_upgrade"
        auto_dir.mkdir()
        auto_cfg = auto_dir / "settings.json"
        auto_cfg.write_text(
            json.dumps(
                {
                    "general": {
                        "mode_preference": "auto",
                        "legacy_v2_migrated": True,
                        "legacy_v2_extended_migrated": True,
                        "legacy_v2_player_migrated": False,
                    }
                }
            ),
            encoding="utf-8",
        )
        (auto_dir / "lyric_config.json").write_text(
            json.dumps({"settings": {"player": "SPlayer-Next", "source": "网易云"}}, ensure_ascii=False),
            encoding="utf-8",
        )
        cm_auto = ConfigManager(path=auto_cfg)
        assert cm_auto.get("general", "selected_player") == "splayer"
        assert cm_auto.get("general", "mode_preference") == "super"
        assert cm_auto.get("general", "legacy_v2_player_migrated") is True

    def test_hotfix135_legacy_v2_font_scope_migration_and_idempotency(self, tmp_path: Path) -> None:
        # 1. Clean install without ext_settings.json -> no-op, no disk write
        fresh_dir = tmp_path / "fresh_font_scope"
        fresh_dir.mkdir()
        fresh_cfg = fresh_dir / "settings.json"
        cm_fresh = ConfigManager(path=fresh_cfg)
        assert cm_fresh.get("general", "legacy_v2_font_scope_migrated") is False
        assert not fresh_cfg.exists()

        # 2. Existing v3 settings with default random_font_scope="all" + non-empty random_font_families
        #    and legacy ext_settings.json random_font.scope="picked" -> repairs to "picked" once!
        mig_dir = tmp_path / "repair_font_scope"
        mig_dir.mkdir()
        mig_cfg = mig_dir / "settings.json"
        mig_cfg.write_text(
            json.dumps(
                {
                    "general": {
                        "legacy_v2_migrated": True,
                        "legacy_v2_extended_migrated": True,
                        "legacy_v2_player_migrated": True,
                        "legacy_v2_font_scope_migrated": False,
                    },
                    "font_library": {
                        "random_font_scope": "all",
                        "random_font_families": ["汉标西红市首字体", "正楷"],
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (mig_dir / "ext_settings.json").write_text(
            json.dumps(
                {"random_font": {"scope": "picked", "families": ["汉标西红市首字体", "正楷"]}},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        cm = ConfigManager(path=mig_cfg)
        assert cm.get("general", "legacy_v2_font_scope_migrated") is True
        assert cm.get("font_library", "random_font_scope") == "picked"

        # 3. Once migrated, if the user explicitly switches back to "all", reload NEVER overwrites it
        cm.set("font_library", "random_font_scope", "all")
        reloaded = ConfigManager(path=mig_cfg)
        assert reloaded.get("general", "legacy_v2_font_scope_migrated") is True
        assert reloaded.migrate_legacy_v2_font_scope_if_present() is False
        assert reloaded.get("font_library", "random_font_scope") == "all"

        # 4. Empty random_font_families stays "all" (never strands user in an empty picked pool)
        empty_dir = tmp_path / "empty_pool_scope"
        empty_dir.mkdir()
        empty_cfg = empty_dir / "settings.json"
        empty_cfg.write_text(
            json.dumps(
                {
                    "general": {
                        "legacy_v2_migrated": True,
                        "legacy_v2_extended_migrated": True,
                        "legacy_v2_player_migrated": True,
                        "legacy_v2_font_scope_migrated": False,
                    },
                    "font_library": {"random_font_scope": "all", "random_font_families": []},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (empty_dir / "ext_settings.json").write_text(
            json.dumps({"random_font": {"scope": "picked", "families": []}}, ensure_ascii=False),
            encoding="utf-8",
        )
        cm_empty = ConfigManager(path=empty_cfg)
        assert cm_empty.get("general", "legacy_v2_font_scope_migrated") is True
        assert cm_empty.get("font_library", "random_font_scope") == "all"

        # 5. Corrupt ext_settings.json does NOT flip legacy_v2_font_scope_migrated -> retries cleanly
        corrupt_dir = tmp_path / "corrupt_font_scope"
        corrupt_dir.mkdir()
        corrupt_cfg = corrupt_dir / "settings.json"
        corrupt_cfg.write_text(
            json.dumps(
                {
                    "general": {
                        "legacy_v2_migrated": True,
                        "legacy_v2_extended_migrated": True,
                        "legacy_v2_player_migrated": True,
                        "legacy_v2_font_scope_migrated": False,
                    },
                    "font_library": {
                        "random_font_scope": "all",
                        "random_font_families": ["汉标西红市首字体"],
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (corrupt_dir / "ext_settings.json").write_text("{ broken :::", encoding="utf-8")
        cm_bad = ConfigManager(path=corrupt_cfg)
        assert cm_bad.get("general", "legacy_v2_font_scope_migrated") is False
        assert cm_bad.get("font_library", "random_font_scope") == "all"

        (corrupt_dir / "ext_settings.json").write_text(
            json.dumps({"random_font": {"scope": "picked", "families": ["汉标西红市首字体"]}}, ensure_ascii=False),
            encoding="utf-8",
        )
        cm_fixed = ConfigManager(path=corrupt_cfg)
        assert cm_fixed.get("general", "legacy_v2_font_scope_migrated") is True
        assert cm_fixed.get("font_library", "random_font_scope") == "picked"

        # 6. P1-2: If user already edited v3 random_font_families (differs from legacy ext_settings)
        #    and chose "all", DO NOT force-rewrite random_font_scope back to "picked"!
        edited_dir = tmp_path / "edited_pool_keep_all"
        edited_dir.mkdir()
        edited_cfg = edited_dir / "settings.json"
        edited_cfg.write_text(
            json.dumps(
                {
                    "general": {
                        "legacy_v2_migrated": True,
                        "legacy_v2_extended_migrated": True,
                        "legacy_v2_player_migrated": True,
                        "legacy_v2_font_scope_migrated": False,
                    },
                    "font_library": {
                        "random_font_scope": "all",
                        "random_font_families": ["微软雅黑", "楷体"],
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (edited_dir / "ext_settings.json").write_text(
            json.dumps(
                {"random_font": {"scope": "picked", "families": ["汉标西红市首字体", "正楷"]}},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        cm_edited = ConfigManager(path=edited_cfg)
        assert cm_edited.get("general", "legacy_v2_font_scope_migrated") is True
        assert cm_edited.get("font_library", "random_font_scope") == "all"

        # 7. P2 (#142): Even if legacy_v2_migrated flag is missing, migrate_legacy_v2_if_present()
        #    MUST NOT overwrite explicitly set v3 random_font_scope / random_font_families!
        base_dir = tmp_path / "missing_base_flag_preserve_v3_pool"
        base_dir.mkdir()
        base_cfg = base_dir / "settings.json"
        base_cfg.write_text(
            json.dumps(
                {
                    "general": {
                        "legacy_v2_migrated": False,
                        "legacy_v2_extended_migrated": False,
                        "legacy_v2_player_migrated": True,
                        "legacy_v2_font_scope_migrated": False,
                    },
                    "font_library": {
                        "random_font_scope": "all",
                        "random_font_families": ["微软雅黑", "楷体"],
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (base_dir / "ext_settings.json").write_text(
            json.dumps(
                {"random_font": {"scope": "picked", "families": ["汉标西红市首字体", "正楷"]}},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        cm_base = ConfigManager(path=base_cfg)
        assert cm_base.get("general", "legacy_v2_migrated") is True
        assert cm_base.get("general", "legacy_v2_font_scope_migrated") is True
        assert cm_base.get("font_library", "random_font_scope") == "all"
        assert cm_base.get("font_library", "random_font_families") == ["微软雅黑", "楷体"]


# ===========================================================================
# 2. lyric_parser.py
# ===========================================================================


class TestLyricParser:
    def test_standard_lrc_bilingual_and_offset(self) -> None:
        raw = (
            "\ufeff[offset:+500]\n"
            "[00:01.00]Hello world\n"
            "[00:01.00]你好世界\n"
            "[00:05.50][00:10.00]Chorus line\n"
        )
        parsed = parse_lrc(raw, provider="netease", track_key="k1")
        assert not parsed.is_instrumental
        assert parsed.has_translation
        assert len(parsed.lines) == 3
        assert parsed.lines[0].start_ms == 1500
        assert parsed.lines[0].text == "Hello world"
        assert parsed.lines[0].translation == "你好世界"
        assert parsed.lines[1].start_ms == 6000
        assert parsed.lines[2].start_ms == 10500

    def test_word_by_word_enhanced_lrc(self) -> None:
        raw = "[00:01.000]<00:01.000>Fly <00:01.400>me <00:01.900>to <00:02.500>the <00:03.000>moon<00:03.600>\n"
        parsed = parse_lrc(raw)
        assert parsed.is_word_by_word is True
        assert len(parsed.lines) == 1
        line = parsed.lines[0]
        assert line.text == "Fly me to the moon"
        assert len(line.words) == 5
        assert line.words[0] == LyricWord(1000, 1400, "Fly ")
        assert line.words[-1].text == "moon"
        assert line.words[-1].end_ms == 3600

    def test_yrc_and_qrc_formats(self) -> None:
        yrc = "[1000,3000](1000,1000,0)星(2000,1000,0)空(3000,1000,0)下\n"
        p_yrc = parse_lrc(yrc, provider="netease")
        assert p_yrc.is_word_by_word is True
        assert p_yrc.lines[0].text == "星空下"
        assert [w.text for w in p_yrc.lines[0].words] == ["星", "空", "下"]
        assert p_yrc.lines[0].words[1] == LyricWord(2000, 3000, "空")

        qrc_xml = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<QrcInfos><LyricInfo><Lyric_1 LyricType="1" '
            'LyricContent="[2000,2500]夜(2000,800)色(2800,900)温(3700,800)柔" /></LyricInfo></QrcInfos>'
        )
        p_qrc = parse_lrc(qrc_xml, provider="qq")
        assert p_qrc.is_word_by_word is True
        assert p_qrc.lines[0].text == "夜色温柔"
        assert len(p_qrc.lines[0].words) == 3
        assert p_qrc.lines[0].words[0] == LyricWord(2000, 2800, "夜")

    def test_ttml_vocalizations_on_and_off_and_xxe_rejected(self) -> None:
        ttml = """<?xml version="1.0" encoding="UTF-8"?>
        <tt xmlns="http://www.w3.org/ns/ttml" xmlns:ttm="http://www.w3.org/ns/ttml#metadata">
          <body>
            <div>
              <p begin="00:01.000" end="00:04.000">
                <span begin="00:01.000" end="00:02.000">Dream </span>
                <span begin="00:02.000" end="00:04.000">on</span>
                <span ttm:role="x-bg" begin="00:02.500" end="00:03.800">(ooh-yeah)</span>
                <span ttm:role="x-translation">继续做梦</span>
              </p>
              <p begin="00:05.000" end="00:07.000" ttm:role="x-bg">(ah-ah)</p>
            </div>
          </body>
        </tt>
        """
        with_bg = parse_lyric(ttml, show_vocalizations=True)
        assert with_bg.is_word_by_word is True
        assert any(ln.is_background for ln in with_bg.lines)
        assert len(with_bg.lines) == 3
        lead = next(ln for ln in with_bg.lines if not ln.is_background)
        assert lead.text == "Dream on"
        assert lead.translation == "继续做梦"

        without_bg = parse_ttml(ttml, show_vocalizations=False)
        assert len(without_bg.lines) == 1
        assert all(not ln.is_background for ln in without_bg.lines)
        assert without_bg.lines[0].text == "Dream on"

        # DOCTYPE / ENTITY injection must be rejected
        with pytest.raises(ValueError):
            parse_ttml('<!DOCTYPE tt [<!ENTITY xxe "bad">]><tt></tt>')

    def test_body_sha256_and_merge_translation_strict(self) -> None:
        lrc_a = "[00:01.00]Hello, World!\n[00:05.00]Good night\n"
        lrc_b = "[00:09.99]hello world\n[00:15.00]good night!\n"
        p_a = parse_lrc(lrc_a, provider="netease", track_key="netease:1|hello|artist")
        p_b = parse_lrc(lrc_b, provider="qq", track_key="qq:2|hello|artist")
        # Independent of timestamps & punctuation
        assert compute_lyric_body_sha256(p_a) == compute_lyric_body_sha256(p_b)
        assert compute_lyric_body_sha256(lrc_a) == p_a.body_sha256

        trans = [
            LyricLine(1000, 0, "你好世界"),
            LyricLine(5000, 0, "晚安"),
        ]
        # 1. Valid strict merge succeeds
        merged = merge_translation_strict(p_a, trans, p_a.body_sha256, "netease:1|hello|artist")
        assert merged.has_translation is True
        assert merged.lines[0].translation == "你好世界"
        assert merged.lines[1].translation == "晚安"
        # Copy-on-write: original remains untouched
        assert p_a.lines[0].translation == ""

        # 2. Mismatched SHA-256 rejected
        bad_sha = merge_translation_strict(p_a, trans, "0" * 64, "netease:1|hello|artist")
        assert bad_sha.has_translation is False
        assert bad_sha.lines[0].translation == ""

        # 3. Wrong track key rejected
        bad_track = merge_translation_strict(p_a, trans, p_a.body_sha256, "netease:999|other|artist")
        assert bad_track.has_translation is False
        assert bad_track.lines[0].translation == ""

        # 4. Ambiguous duplicate lines at identical timestamp rejected
        dup_primary = ParsedLyric(
            lines=[
                LyricLine(1000, 3000, "Line A"),
                LyricLine(1000, 3000, "Line B"),
            ],
            provider="netease",
            source_track_id="tk1",
        )
        dup_primary.body_sha256 = compute_lyric_body_sha256(dup_primary)
        dup_merged = merge_translation_strict(
            dup_primary,
            [LyricLine(1000, 0, "模糊译文")],
            dup_primary.body_sha256,
            "tk1",
        )
        assert dup_merged.has_translation is False
        assert dup_merged.lines[0].translation == ""
        assert dup_merged.lines[1].translation == ""


# ===========================================================================
# 3. lyric_providers.py & network.py
# ===========================================================================


class TestProvidersAndNetwork:
    def test_disambiguation_scoring(self) -> None:
        track = TrackInfo(title="Lemon", artist="Kenshi Yonezu", album="STRAY SHEEP", duration_ms=255000)

        exact = score_candidate(track, "Lemon", "Kenshi Yonezu", 255500, "STRAY SHEEP")
        assert exact >= 120

        # Variant mismatch (Live / Remix / Cover / Instrumental) must be rejected
        assert score_candidate(track, "Lemon (Live)", "Kenshi Yonezu", 255000) == -1
        assert score_candidate(track, "Lemon Remix", "Kenshi Yonezu", 255000) == -1
        assert score_candidate(track, "Lemon (纯音乐)", "Kenshi Yonezu", 255000) == -1

        # Wrong artist must be rejected
        assert score_candidate(track, "Lemon", "Taylor Swift", 255000) == -1

        # Duration deviation > max(6s, 2.5%) rejected
        assert score_candidate(track, "Lemon", "Kenshi Yonezu", 200000) == -1

        # Collaborating artist token overlap accepted
        collab_track = TrackInfo(title="Stay", artist="The Kid LAROI / Justin Bieber", duration_ms=141000)
        assert score_candidate(collab_track, "Stay", "Justin Bieber", 141500) >= 90

    def test_l1_isolated_cache_fallback_order_and_single_lock(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: list[str] = []

        def fake_get(url: str, **params: Any) -> Any:
            calls.append(url)
            if "music.163.com" in url:
                # Netease returns empty search result -> force fallback
                return {"result": {"songs": []}}
            if "c.y.qq.com/soso" in url:
                return {
                    "data": {
                        "song": {
                            "list": [
                                {
                                    "songmid": "qqmid1",
                                    "songname": "Nightglow",
                                    "singer": [{"name": "Tanya Chua"}],
                                    "interval": 240,
                                    "albumname": "OST",
                                }
                            ]
                        }
                    }
                }
            if "fcg_query_lyric_new" in url:
                lrc = base64.b64encode(b"[00:01.00]Way I go through with red\n").decode("ascii")
                trans = base64.b64encode(b"[00:01.00]\xe7\xba\xa2\xe8\x89\xb2\xe4\xb9\x8b\xe8\xb7\xaf\n").decode("ascii")
                return {"lyric": lrc, "trans": trans}
            if "kugou.com" in url:
                return {"data": {"info": []}}
            if "lrclib.net" in url:
                return [
                    {
                        "trackName": "Nightglow",
                        "artistName": "Tanya Chua",
                        "duration": 240.0,
                        "syncedLyrics": "[00:02.00]LrcLib fallback line\n",
                    }
                ]
            raise AssertionError(f"Unexpected url: {url}")

        monkeypatch.setattr("wuxian_lyric.core.lyric_providers._get", fake_get)

        engine = LyricProviderEngine()
        t1 = TrackInfo(
            title="Nightglow",
            artist="Tanya Chua",
            duration_ms=240000,
            source_platform="spotify",
            player_id="org.mpris.MediaPlayer2.spotify",
        )
        res = engine.search(
            t1,
            mode="mixed",
            order=["netease", "qq", "kugou", "lrclib"],
            prefer_wbw=False,
        )
        assert res is not None
        assert res.provider == "qq"
        assert res.lines[0].text == "Way I go through with red"
        assert res.lines[0].translation == "红色之路"
        # Netease was tried first, then QQ succeeded and short-circuited kugou/lrclib
        assert any("music.163.com" in u for u in calls)
        assert any("c.y.qq.com" in u for u in calls)
        assert not any("lrclib.net" in u for u in calls)

        # Cached hit for identical key makes ZERO new HTTP calls
        before_count = len(calls)
        cached = engine.search(t1, mode="mixed", order=["netease", "qq", "kugou", "lrclib"], prefer_wbw=False)
        assert len(calls) == before_count
        assert cached is not None and cached.provider == "qq"
        # Mutating returned list must not corrupt L1 cache
        cached.lines.clear()
        cached2 = engine.search(t1, mode="mixed", order=["netease", "qq", "kugou", "lrclib"], prefer_wbw=False)
        assert cached2 is not None and len(cached2.lines) == 1

        # Isolated cache key: changing player_id triggers fresh search
        t_other_player = TrackInfo(
            title="Nightglow",
            artist="Tanya Chua",
            duration_ms=240000,
            source_platform="spotify",
            player_id="org.mpris.MediaPlayer2.firefox",
        )
        engine.search(t_other_player, mode="mixed", order=["netease", "qq", "kugou", "lrclib"], prefer_wbw=False)
        assert len(calls) > before_count

        # Single-provider lock: only queries lrclib, never netease/qq/kugou
        calls.clear()
        single_res = engine.search(t1, mode="single", single_provider="lrclib", prefer_wbw=False)
        assert single_res is not None
        assert single_res.provider == "lrclib"
        assert all("lrclib.net" in u for u in calls)

        # Full 4-provider fallback order: netease (err) -> qq (empty) -> kugou (empty) -> lrclib (hit)
        order_trace: list[str] = []

        def fake_get_4stage(url: str, **params: Any) -> Any:
            if "music.163.com" in url:
                order_trace.append("netease")
                raise requests.ConnectionError("netease down")
            if "c.y.qq.com" in url:
                order_trace.append("qq")
                return {"data": {"song": {"list": []}}}
            if "kugou.com" in url:
                order_trace.append("kugou")
                return {"data": {"info": []}}
            if "lrclib.net" in url:
                order_trace.append("lrclib")
                return [
                    {
                        "trackName": "Deep Sea",
                        "artistName": "Mili",
                        "duration": 180.0,
                        "syncedLyrics": "[00:01.00]Found on 4th provider\n",
                    }
                ]
            raise AssertionError(url)

        monkeypatch.setattr("wuxian_lyric.core.lyric_providers._get", fake_get_4stage)
        t_fall = TrackInfo(title="Deep Sea", artist="Mili", duration_ms=180000)
        res_4 = engine.search(t_fall, mode="mixed", order=["netease", "qq", "kugou", "lrclib"], prefer_wbw=False)
        assert res_4 is not None and res_4.provider == "lrclib"
        assert order_trace == ["netease", "qq", "kugou", "lrclib"]

    def test_proxy_error_fallback_and_post_no_timeout_retry(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # 1. GET retries ONCE with trust_env=False on ProxyError
        attempts: list[tuple[str, bool]] = []

        class _ProxyFallbackSession:
            def __init__(self) -> None:
                self.trust_env = True

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def request(self, method: str, url: str, **kwargs: Any):
                attempts.append((method, self.trust_env))
                if self.trust_env:
                    raise requests.exceptions.ProxyError("dead local proxy")
                return _FakeResponse(status_code=200, text="ok")

        monkeypatch.setattr(network.requests, "Session", _ProxyFallbackSession)
        resp = network.request_with_proxy_fallback("GET", "https://aiwuxian.cc/app/ping")
        assert resp.status_code == 200
        assert attempts == [("GET", True), ("GET", False)]

        # 2. POST must NEVER retry on ReadTimeout
        post_attempts: list[tuple[str, bool]] = []

        class _TimeoutSession:
            def __init__(self) -> None:
                self.trust_env = True

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def request(self, method: str, url: str, **kwargs: Any):
                post_attempts.append((method, self.trust_env))
                raise requests.exceptions.ReadTimeout("server slow")

        monkeypatch.setattr(network.requests, "Session", _TimeoutSession)
        with pytest.raises(requests.exceptions.ReadTimeout):
            network.request_with_proxy_fallback("POST", "https://aiwuxian.cc/app/api/feedback", json={"a": 1})
        assert post_attempts == [("POST", True)]

    def test_ssrf_private_ip_rejection_on_cover_download(self, monkeypatch: pytest.MonkeyPatch) -> None:
        network_called = MagicMock(side_effect=AssertionError("Should never touch network for blocked targets"))
        monkeypatch.setattr(network, "request_with_proxy_fallback", network_called)

        blocked_urls = [
            "http://127.0.0.1/cover.jpg",
            "http://localhost/cover.jpg",
            "http://10.0.0.5/cover.jpg",
            "http://172.16.0.9/cover.jpg",
            "http://192.168.1.20/cover.jpg",
            "http://169.254.169.254/latest/meta-data/",
            "http://[::1]/cover.jpg",
            "file:///etc/passwd",
            "http://user:pass@93.184.216.34/cover.jpg",
        ]
        for bad_url in blocked_urls:
            assert network.fetch_remote_cover_bytes(bad_url) == b"", f"Expected SSRF rejection for {bad_url}"
        assert network_called.call_count == 0

        # Redirect to private IP must also be blocked on revalidation
        monkeypatch.setattr(
            network,
            "_is_public_http_target",
            lambda u: (False, "private") if "127.0.0.1" in u else (True, ""),
        )
        monkeypatch.setattr(
            network,
            "request_with_proxy_fallback",
            lambda *a, **kw: _FakeResponse(status_code=302, headers={"Location": "http://127.0.0.1/secret.jpg"}),
        )
        assert network.fetch_remote_cover_bytes("https://cdn.example.com/a.jpg") == b""

        # Explicit allow_localhost=True permits local loopback cover fetch
        monkeypatch.setattr(
            network,
            "request_with_proxy_fallback",
            lambda *a, **kw: _FakeResponse(status_code=200, content=b"\x89PNGfake"),
        )
        assert network.fetch_remote_cover_bytes("http://127.0.0.1:14558/cover.png", allow_localhost=True) == b"\x89PNGfake"


# ===========================================================================
# 4. local_lyrics.py & playback_clock.py
# ===========================================================================


class TestLocalLyricsAndClock:
    def test_manual_save_load_restore_and_splayer_writeback_safety(
        self, isolated_env: dict[str, Path]
    ) -> None:
        repo_dir = isolated_env["root"] / "music_repo"
        repo_dir.mkdir()
        track = TrackInfo(
            title="Starlight",
            artist="Muse",
            duration_ms=240000,
            source_platform="splayer",
            track_id="sp-42",
        )
        repo_lrc = repo_dir / "Muse - Starlight.lrc"
        repo_lrc.write_text("[00:01.00]From local repo\n", encoding="utf-8")

        # 1. Manual override wins over repo file, and restore_online_lyrics deletes ONLY manual override
        override_path = save_local_lyrics(track, "[00:01.00]Manual edited line\n")
        assert override_path.is_file()
        loaded = load_local_lyrics(track)
        assert loaded is not None and loaded.provider == "manual"
        assert loaded.lines[0].text == "Manual edited line"

        found = find_local_lyrics(track, [repo_dir])
        assert found is not None and found.lines[0].text == "Manual edited line"

        assert restore_online_lyrics(track) is True
        assert restore_online_lyrics(track) is False
        assert repo_lrc.is_file()  # Repo file strictly untouched!
        assert load_local_lyrics(track) is None
        found_repo = find_local_lyrics(track, [repo_dir])
        assert found_repo is not None and found_repo.lines[0].text == "From local repo"
        assert scan_local_lyrics(track, [repo_dir]) == [repo_lrc]

        # 2. SPlayer writeback must NEVER overwrite an unowned user-edited sidecar file
        export_dir = isolated_env["root"] / "splayer_export"
        export_dir.mkdir()
        user_file = export_dir / "Muse - Starlight.lrc"
        user_content = "[00:01.00]My precious hand-tuned lyric\n"
        user_file.write_text(user_content, encoding="utf-8")

        written = writeback_splayer_lyrics(track, "[00:01.00]SPlayer online lyric\n", directory=export_dir)
        assert written != user_file
        assert ".wuxian-1.lrc" in written.name
        assert user_file.read_text(encoding="utf-8") == user_content

        # Repeating identical writeback reuses the registered managed file idempotently
        written_again = writeback_splayer_lyrics(track, "[00:01.00]SPlayer online lyric\n", directory=export_dir)
        assert written_again == written

        # If user edits the managed file afterwards, next writeback creates a new sibling
        written.write_text("[00:01.00]User edited managed file\n", encoding="utf-8")
        written_next = writeback_splayer_lyrics(track, "[00:01.00]SPlayer online lyric\n", directory=export_dir)
        assert written_next != written
        assert written.read_text(encoding="utf-8") == "[00:01.00]User edited managed file\n"

    def test_zero_timeline_keeps_progress_across_pause_and_resume(self) -> None:
        engine = PlaybackClockEngine()

        def sample(stamp: float, playing: bool, title: str = "Song") -> int:
            snapshot = PlaybackSnapshot(
                track=TrackInfo(title=title, duration_ms=0), position_ms=0,
                sampled_monotonic=stamp, is_playing=playing, source_backend="gsmtc",
            )
            return engine.update(snapshot, now=stamp)

        assert sample(100, True) == 0
        assert sample(103, True) == 3000
        assert sample(105, False) == 5000
        assert sample(110, False) == 5000
        assert sample(115, True) == 5000
        assert sample(117, True) == 7000
        assert sample(118, True, "Next") == 0

    def test_playback_clock_interpolation_seek_min_stay_pause_hide_and_isolation(self) -> None:
        now_box = [100.0]
        engine = PlaybackClockEngine(min_stay_ms=1000, pause_hide_enabled=True, pause_hide_seconds=45, clock=lambda: now_box[0])
        track = TrackInfo(title="Song", artist="Singer", duration_ms=120000, source_platform="netease", track_id="1")
        lyric = parse_lrc(
            "[00:01.00]Line one\n[00:01.00]第一句\n"
            "[00:01.50]Line two\n[00:01.50]第二句\n"
            "[00:05.00]Line three\n[00:05.00]第三句\n",
            provider="netease",
            track_key=track.identity_key,
        )

        # Monotonic interpolation at 1.0x rate
        snap0 = PlaybackSnapshot(track=track, position_ms=1000, is_playing=True, playback_rate=1.0, sampled_monotonic=100.0, source_backend="mpris")
        assert engine.update(snap0, now=100.0) == 1000
        now_box[0] = 100.4
        assert engine.position_ms() == 1400

        # Min-stay holds line 0 at t=100.6 (pos=1600ms > 1500ms, but only 600ms stayed < 1000ms)
        now_box[0] = 100.0
        f0 = engine.build_mode_frame("teleprompter", snap0, lyric, b"", {"bilingual_mode": "bilingual", "min_stay_ms": 1000}, 1, 0.2)
        assert f0.line_index == 0
        now_box[0] = 100.6
        f_hold = engine.build_mode_frame("teleprompter", snap0, lyric, b"", {"bilingual_mode": "bilingual", "min_stay_ms": 1000}, 1, 0.2)
        assert f_hold.line_index == 0  # held by min_stay_ms
        now_box[0] = 101.1
        f_advance = engine.build_mode_frame("teleprompter", snap0, lyric, b"", {"bilingual_mode": "bilingual", "min_stay_ms": 1000}, 1, 0.2)
        assert f_advance.line_index == 1

        # Strict 3-mode bilingual frame isolation on the SAME engine & snapshot
        f_tp = engine.build_mode_frame("teleprompter", snap0, lyric, b"", {"bilingual_mode": "bilingual"}, 1, 0.0)
        f_bar = engine.build_mode_frame("desktop_bar", snap0, lyric, b"", {"bilingual_mode": "original"}, 1, 0.0)
        f_isl = engine.build_mode_frame("dynamic_island", snap0, lyric, b"", {"bilingual_mode": "translation"}, 1, 0.0)
        assert (f_tp.primary_text, f_tp.secondary_text) == ("Line two", "第二句")
        assert (f_bar.primary_text, f_bar.secondary_text) == ("Line two", "")
        assert (f_isl.primary_text, f_isl.secondary_text) == ("第二句", "")
        assert f_isl.words == ()

        # Seek reset detects jump and resets cursor immediately
        now_box[0] = 102.0
        snap_seek = PlaybackSnapshot(track=track, position_ms=5200, is_playing=True, sampled_monotonic=102.0, source_backend="mpris")
        engine.update(snap_seek, now=102.0)
        assert engine.seek_detected is True
        f_seek = engine.build_mode_frame("teleprompter", snap_seek, lyric, b"", {"bilingual_mode": "bilingual"}, 1, 0.0)
        assert f_seek.line_index == 2

        # Pause-hide: 0s instant hide vs 45s delayed hide
        now_box[0] = 110.0
        snap_paused = PlaybackSnapshot(track=track, position_ms=5200, is_playing=False, sampled_monotonic=110.0, source_backend="mpris")
        engine.update(snap_paused, now=110.0)
        assert engine.paused_hidden(now=110.0, seconds=0) is True
        assert engine.paused_hidden(now=154.9, seconds=45) is False
        assert engine.paused_hidden(now=155.0, seconds=45) is True

        # Resuming playback immediately clears pause-hide
        now_box[0] = 160.0
        snap_resume = PlaybackSnapshot(track=track, position_ms=5200, is_playing=True, sampled_monotonic=160.0, source_backend="mpris")
        engine.update(snap_resume, now=160.0)
        assert engine.paused_hidden(now=160.0, seconds=0) is False

        # P1-04: ActiveLyricFrame.lyric_position_ms carries offset-adjusted lyric time distinct from raw position_ms
        f_offset = engine.build_mode_frame(
            "teleprompter",
            snap_resume,
            lyric,
            b"",
            {"bilingual_mode": "bilingual", "offset_ms": -1200},
            1,
            0.0,
        )
        assert f_offset.position_ms == 5200
        assert f_offset.lyric_position_ms == 4000

    def test_p0_01_pyproject_readme_p2_01_bilingual_lrc_and_p2_03_module_cli(self) -> None:
        desktop_dir = Path(__file__).resolve().parent.parent
        pyproject = tomllib.loads((desktop_dir / "pyproject.toml").read_text(encoding="utf-8"))
        assert pyproject["project"]["readme"] == "README.md"
        assert (desktop_dir / "README.md").is_file()

        # P2-01: serialize_parsed_lyric_to_lrc preserves merged bilingual translations cleanly
        primary = parse_lrc("[00:01.00]Hello sky\n[00:04.50]Good night\n", provider="netease", track_key="tk")
        merged = merge_translation_strict(
            primary,
            [LyricLine(1000, 0, "你好天空"), LyricLine(4500, 0, "晚安")],
            primary.body_sha256,
            "tk",
        )
        assert merged.has_translation is True
        serialized = serialize_parsed_lyric_to_lrc(merged)
        assert "Hello sky" in serialized and "你好天空" in serialized
        roundtrip = parse_lrc(serialized)
        assert roundtrip.has_translation is True
        assert roundtrip.lines[0].text == "Hello sky"
        assert roundtrip.lines[0].translation == "你好天空"
        assert roundtrip.lines[1].translation == "晚安"

        # P2-03: `python -m wuxian_lyric --help` exits 0 via __main__.py
        proc = subprocess.run(
            [sys.executable, "-m", "wuxian_lyric", "--help"],
            cwd=str(desktop_dir),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        assert "--demo" in proc.stdout

    def test_filter_lyric_document_for_intro_mode_and_random_cover_helpers(self, qapp) -> None:
        from PySide6.QtCore import QBuffer, QIODevice
        from PySide6.QtGui import QColor, QImage

        track = TrackInfo(title="夜航星", artist="不才", duration_ms=240000)
        raw_lines = [
            LyricLine(0, 1500, "夜航星 - 不才"),
            LyricLine(1500, 3000, "作词：林深"),
            LyricLine(3000, 4500, "作曲：星海"),
            LyricLine(4500, 6000, "编曲：云端工作室"),
            LyricLine(6000, 7500, "混音：微光"),
            LyricLine(8000, 12000, "穿过夜空尽头的微光", translation="Through the faint light at night's end"),
            LyricLine(12000, 16000, "我们仍是未熄的星辰"),
        ]
        doc = ParsedLyric(lines=list(raw_lines), has_translation=True, is_word_by_word=False)

        # 1. full keeps all lines without mutating source
        d_full = filter_lyric_document_for_intro_mode(doc, "full", track)
        assert d_full is not None and len(d_full.lines) == len(raw_lines)
        assert len(doc.lines) == len(raw_lines)

        # 2. body skips all leading credits/title lines
        d_body = filter_lyric_document_for_intro_mode(doc, "body", track)
        assert d_body is not None
        assert [ln.text for ln in d_body.lines] == ["穿过夜空尽头的微光", "我们仍是未熄的星辰"]

        # 3. title_credits keeps title + core lyricist/composer, drops arranger/mixing
        d_tc = filter_lyric_document_for_intro_mode(doc, "title_credits", track)
        assert d_tc is not None
        tc_texts = [ln.text for ln in d_tc.lines]
        assert "夜航星 - 不才" in tc_texts and "作词：林深" in tc_texts and "作曲：星海" in tc_texts
        assert not any("编曲" in t or "混音" in t for t in tc_texts)

        # 4. title_artist & title collapse credits into single concise header when lead-in >= 2.5s
        d_ta = filter_lyric_document_for_intro_mode(doc, "title_artist", track)
        assert d_ta is not None
        assert d_ta.lines[0].text == "夜航星 - 不才" and len(d_ta.lines) == 3

        d_t = filter_lyric_document_for_intro_mode(doc, "title", track)
        assert d_t is not None
        assert d_t.lines[0].text == "夜航星" and len(d_t.lines) == 3

        # Short lead-in (< 2.5s before body) skips synthetic header cleanly
        short_doc = ParsedLyric(
            lines=[LyricLine(0, 1000, "作词：林深"), LyricLine(1200, 5000, "第一句正文")],
            has_translation=False,
        )
        d_short = filter_lyric_document_for_intro_mode(short_doc, "title", track)
        assert d_short is not None and [ln.text for ln in d_short.lines] == ["第一句正文"]

        # Safety guard: if ALL lines are credits, never strip the entire song!
        only_credits = ParsedLyric(lines=[LyricLine(0, 2000, "作词：A"), LyricLine(2000, 4000, "作曲：B")])
        d_safe = filter_lyric_document_for_intro_mode(only_credits, "body", track)
        assert d_safe is not None and len(d_safe.lines) == 2

        # 5. sample_random_colors across all 7 scopes + strict_full
        def _rel_lum(hx: str) -> float:
            c = QColor(hx)
            def _lin(u: float) -> float:
                return u / 12.92 if u <= 0.03928 else ((u + 0.055) / 1.055) ** 2.4
            return 0.2126 * _lin(c.redF()) + 0.7152 * _lin(c.greenF()) + 0.0722 * _lin(c.blueF())

        for scope in ("warm", "cool", "vivid", "preset", "hue_band", "custom_hsv", "full"):
            cfg: dict[str, Any] = {
                "scope": scope,
                "hue_base": 200,
                "hue_span": 20,
                "custom_hue": [100, 140],
                "custom_sat": [50, 80],
                "custom_val": [75, 95],
                "strict_full": False,
            }
            cols = sample_random_colors(cfg, count=6)
            assert len(cols) == 6
            for hx in cols:
                assert hx.startswith("#") and len(hx) == 7 and QColor(hx).isValid()
                if scope != "preset":
                    assert _rel_lum(hx) >= 0.42

        strict_cols = sample_random_colors({"scope": "full", "strict_full": True}, count=48)
        assert len(strict_cols) == 48 and all(QColor(hx).isValid() for hx in strict_cols)
        assert min(_rel_lum(hx) for hx in strict_cols) < 0.42

        # 6. extract_cover_lyric_color: vibrant readable luminance >= 0.62 & safe empty handling
        assert extract_cover_lyric_color(b"") == ""
        assert extract_cover_lyric_color(b"not-a-valid-image") == ""

        def _make_solid_png(hex_col: str) -> bytes:
            img = QImage(32, 32, QImage.Format.Format_ARGB32)
            img.fill(QColor(hex_col))
            buf = QBuffer()
            buf.open(QIODevice.OpenModeFlag.WriteOnly)
            img.save(buf, "PNG")
            return bytes(buf.data())

        extracted_vivid = extract_cover_lyric_color(_make_solid_png("#2E5CE6"))
        assert extracted_vivid.startswith("#") and QColor(extracted_vivid).isValid()
        assert _rel_lum(extracted_vivid) >= 0.60

        extracted_dark = extract_cover_lyric_color(_make_solid_png("#1C0B24"))
        assert extracted_dark.startswith("#") and QColor(extracted_dark).isValid()
        assert _rel_lum(extracted_dark) >= 0.60

    def test_gpt_audit_p1_02_p1_07_p2_05_intro_original_index_and_instrumental_card(self) -> None:
        # P1-07: natural lyric lines containing "鼓" / "吉他" / "封面" MUST NEVER be stripped in body mode!
        track = TrackInfo(title="勇气之歌", artist="星旅", duration_ms=200000)
        natural_doc = ParsedLyric(
            lines=[
                LyricLine(0, 2000, "作词：林深"),
                LyricLine(2000, 4000, "作曲：星海"),
                LyricLine(5000, 9000, "鼓起勇气向前走"),
                LyricLine(9000, 13000, "吉他声在风里"),
                LyricLine(13000, 17000, "封面上的回忆"),
            ],
            has_translation=False,
        )
        filtered = filter_lyric_document_for_intro_mode(natural_doc, "body", track)
        assert filtered is not None
        assert [ln.text for ln in filtered.lines] == [
            "鼓起勇气向前走",
            "吉他声在风里",
            "封面上的回忆",
        ]

        # P1-02: original_index preserved through filter_lyric_document_for_intro_mode AND build_mode_frame
        assert [getattr(ln, "original_index", None) for ln in filtered.lines] == [2, 3, 4]
        now_box = [100.0]
        engine = PlaybackClockEngine(min_stay_ms=0, clock=lambda: now_box[0])
        snap = PlaybackSnapshot(track=track, position_ms=5500, is_playing=True, sampled_monotonic=100.0)
        frame = engine.build_mode_frame(
            "teleprompter", snap, filtered, b"", {"bilingual_mode": "original"}, 1, 0.0
        )
        assert frame.line_index == 0
        assert frame.current_line is not None
        assert getattr(frame.current_line, "original_index", None) == 2

        # P2-05: instrumental_card_hold_sec emits track card up to hold limit, then clears
        inst_track = TrackInfo(title="月光奏鸣曲", artist="Beethoven", duration_ms=300000)
        inst_lyric = ParsedLyric(lines=[], is_instrumental=True)
        now_box[0] = 200.0
        snap_in = PlaybackSnapshot(track=inst_track, position_ms=3000, is_playing=True, sampled_monotonic=200.0)
        f_hold = engine.build_mode_frame(
            "teleprompter",
            snap_in,
            inst_lyric,
            b"",
            {"bilingual_mode": "bilingual", "instrumental_card_hold_sec": 8},
            2,
            0.0,
        )
        assert f_hold.primary_text == "月光奏鸣曲"
        assert f_hold.secondary_text == "Beethoven"

        now_box[0] = 207.0
        snap_past = PlaybackSnapshot(track=inst_track, position_ms=9500, is_playing=True, sampled_monotonic=207.0)
        f_after = engine.build_mode_frame(
            "teleprompter",
            snap_past,
            inst_lyric,
            b"",
            {"bilingual_mode": "bilingual", "instrumental_card_hold_sec": 8},
            2,
            0.0,
        )
        assert f_after.primary_text == ""
        assert f_after.current_line is None

    def test_slice89_per_mode_seek_edge_and_forward_jitter_guard(self) -> None:
        track = TrackInfo(title="Seek Song", artist="Clock", duration_ms=180000, track_id="sk-1")
        lyric = ParsedLyric(
            lines=[
                LyricLine(0, 2000, "Line 0"),
                LyricLine(2000, 4000, "Line 1"),
                LyricLine(4000, 6000, "Line 2"),
                LyricLine(10000, 14000, "Line 3"),
            ],
            has_translation=False,
        )
        now_box = [100.0]
        engine = PlaybackClockEngine(min_stay_ms=0, clock=lambda: now_box[0])

        # Initial forward playback at Line 2 (4040ms) across all 3 modes -> seek_detected=False
        snap0 = PlaybackSnapshot(track=track, position_ms=4040, is_playing=True, sampled_monotonic=100.0)
        for m in ("teleprompter", "desktop_bar", "dynamic_island"):
            f0 = engine.build_mode_frame(m, snap0, lyric, b"", {"bilingual_mode": "original"}, 1, 0.0)
            assert f0.line_index == 2 and f0.seek_detected is False

        # Minor negative jitter (-50ms, crossing back below 4000ms without triggering a real seek)
        # MUST keep cursor at Line 2 and NEVER rewind backwards!
        now_box[0] = 100.05
        snap_jit = PlaybackSnapshot(track=track, position_ms=3990, is_playing=True, sampled_monotonic=100.05)
        f_jit = engine.build_mode_frame("teleprompter", snap_jit, lyric, b"", {"bilingual_mode": "original"}, 1, 0.0)
        assert f_jit.seek_detected is False
        assert f_jit.line_index == 2

        # Genuine seek forward to Line 3 (11000ms) -> EXACT 1-frame rising edge per mode!
        now_box[0] = 100.3
        snap_seek = PlaybackSnapshot(track=track, position_ms=11000, is_playing=True, sampled_monotonic=100.3)
        for m in ("teleprompter", "desktop_bar", "dynamic_island"):
            f_edge = engine.build_mode_frame(m, snap_seek, lyric, b"", {"bilingual_mode": "original"}, 1, 0.0)
            assert f_edge.line_index == 3 and f_edge.seek_detected is True
            # Immediate next render on same mode -> rising edge consumed (False)
            f_next = engine.build_mode_frame(m, snap_seek, lyric, b"", {"bilingual_mode": "original"}, 1, 0.0)
            assert f_next.seek_detected is False

    def test_audit102_p2_04_repeated_coarse_timestamp_no_false_seek(self) -> None:
        track = TrackInfo(title="Coarse Clock", artist="Player", duration_ms=180000, track_id="cc-1")
        lyric = ParsedLyric(
            lines=[LyricLine(0, 5000, "Line 0"), LyricLine(5000, 10000, "Line 1")],
            has_translation=False,
        )
        now_box = [100.0]
        engine = PlaybackClockEngine(min_stay_ms=0, clock=lambda: now_box[0])

        snap0 = PlaybackSnapshot(track=track, position_ms=1000, is_playing=True, sampled_monotonic=100.0)
        f0 = engine.build_mode_frame("teleprompter", snap0, lyric, b"", {"bilingual_mode": "original"}, 1, 0.0)
        assert f0.seek_detected is False

        # Identical coarse raw_pos_ms=1000 repeated after 400ms & 800ms drift MUST NOT fire false seek!
        now_box[0] = 100.4
        snap_dup1 = PlaybackSnapshot(track=track, position_ms=1000, is_playing=True, sampled_monotonic=100.4)
        f1 = engine.build_mode_frame("teleprompter", snap_dup1, lyric, b"", {"bilingual_mode": "original"}, 1, 0.0)
        assert f1.seek_detected is False

        now_box[0] = 100.8
        snap_dup2 = PlaybackSnapshot(track=track, position_ms=1000, is_playing=True, sampled_monotonic=100.8)
        f2 = engine.build_mode_frame("teleprompter", snap_dup2, lyric, b"", {"bilingual_mode": "original"}, 1, 0.0)
        assert f2.seek_detected is False

        # Genuine backward seek (< prev_raw - 250 = 750) STILL fires seek_detected=True!
        now_box[0] = 101.0
        snap_bwd = PlaybackSnapshot(track=track, position_ms=500, is_playing=True, sampled_monotonic=101.0)
        f3 = engine.build_mode_frame("teleprompter", snap_bwd, lyric, b"", {"bilingual_mode": "original"}, 1, 0.0)
        assert f3.seek_detected is True

    def test_hotfix168_clock_no_fake_instrumental_card_while_lyric_loading(self) -> None:
        track = TrackInfo(title="Loading Song", artist="Artist", duration_ms=180000, track_id="ld-1")
        now_box = [100.0]
        engine = PlaybackClockEngine(min_stay_ms=0, clock=lambda: now_box[0])
        snap = PlaybackSnapshot(track=track, position_ms=1200, is_playing=True, sampled_monotonic=100.0)

        # lyric=None means async lyric fetch is still in-flight -> MUST NOT flash fake title card!
        f_loading = engine.build_mode_frame(
            "teleprompter",
            snap,
            None,
            b"",
            {"bilingual_mode": "bilingual", "instrumental_card_hold_sec": 8},
            1,
            0.0,
        )
        assert f_loading.primary_text == ""
        assert f_loading.secondary_text == ""
        assert f_loading.current_line is None

        # Once resolution explicitly confirms empty/no-lyric ParsedLyric(lines=[]), render title card!
        confirmed_empty = ParsedLyric(
            lines=[],
            provider="none",
            is_instrumental=False,
            source_track_id=track.identity_key,
        )
        f_empty = engine.build_mode_frame(
            "teleprompter",
            snap,
            confirmed_empty,
            b"",
            {"bilingual_mode": "bilingual", "instrumental_card_hold_sec": 8},
            2,
            0.0,
        )
        assert f_empty.primary_text == "Loading Song"
        assert f_empty.secondary_text == "Artist"
        assert f_empty.current_line is not None


# ===========================================================================
# 5. splayer_bridge.py
# ===========================================================================


class TestSPlayerBridge:
    def test_cover_original_fallback_and_lyric_empty_release(self, monkeypatch: pytest.MonkeyPatch) -> None:
        now_playing_payload = {
            "state": "playing",
            "position": 12340,
            "track": {
                "id": "sp-99",
                "name": "Pass On",
                "artists": [{"name": "Mili"}],
                "album": {"name": "Limbus", "coverOriginal": "https://cdn.example.com/orig.jpg"},
                "duration": 210000,
            },
        }
        snap = parse_now_playing(now_playing_payload)
        assert snap is not None
        assert snap.is_playing is True
        assert snap.super_mode is True
        assert snap.track.cover_url == "https://cdn.example.com/orig.jpg"
        assert snap.track.artist == "Mili"

        # lyric_empty flag in parse_splayer_lyrics
        empty_parsed = parse_splayer_lyrics({"lyric_empty": True}, snap.track)
        assert empty_parsed.lines == []

        # SPlayerBridge polling sets lyric_empty and releases native search in resolve_lyrics
        def fake_local(method: str, port: int, path: str, **kwargs: Any):
            if path == "/api/now-playing":
                return _FakeResponse(json_data=now_playing_payload)
            if path == "/api/lyrics":
                return _FakeResponse(json_data={"trackId": "sp-99", "lyric_empty": True})
            raise AssertionError(path)

        monkeypatch.setattr("wuxian_lyric.core.splayer_bridge._local", fake_local)
        bridge = SPlayerBridge(api_port=14558, bridge_port=0)
        polled = bridge.poll()
        assert polled is not None
        assert bridge.lyric is None
        assert bridge.lyric_empty is True

        providers = LyricProviderEngine()
        fallback_lyric = parse_lrc("[00:01.00]Native fallback line\n", provider="netease", track_key=polled.track.identity_key)
        find_mock = MagicMock(return_value=fallback_lyric)
        monkeypatch.setattr(providers, "find", find_mock)

        resolved = bridge.resolve_lyrics(providers, default_settings())
        assert resolved is not None
        assert resolved.lines[0].text == "Native fallback line"
        find_mock.assert_called_once()

    def test_live_push_lyrics_endpoint_auth_and_sequence(self, monkeypatch: pytest.MonkeyPatch) -> None:
        now_playing_payload = {
            "state": "playing",
            "position": 1000,
            "track": {
                "id": "track-77",
                "title": "Compass",
                "artists": [{"name": "Mili"}],
                "duration": 200000,
            },
        }
        monkeypatch.setattr(
            "wuxian_lyric.core.splayer_bridge._local",
            lambda method, port, path, **kw: _FakeResponse(
                json_data=now_playing_payload if path == "/api/now-playing" else {"trackId": "track-77", "lyric_empty": True}
            ),
        )

        bridge = SPlayerBridge(api_port=14558, bridge_port=0)
        bridge.poll_snapshot()
        bridge.start(interval=5.0)
        try:
            port = bridge.bridge_port
            base = f"http://127.0.0.1:{port}"
            client_id = "a" * 32
            base_headers = {
                "Host": f"127.0.0.1:{port}",
                "X-Limbus-Bridge": "limbus-splayer-v2",
                "X-Limbus-Client": client_id,
            }

            with requests.Session() as sess:
                sess.trust_env = False

                # Missing bridge header -> 403
                bad_hdr = sess.get(f"{base}/pair", timeout=3)
                assert bad_hdr.status_code == 403

                # Valid /pair returns session token
                pair_resp = sess.get(f"{base}/pair", headers=base_headers, timeout=3)
                assert pair_resp.status_code == 200
                token = pair_resp.json()["token"]

                # Bad token on /push-lyrics -> 401
                bad_tok = sess.post(
                    f"{base}/push-lyrics",
                    headers={**base_headers, "X-Limbus-Token": "wrong", "Content-Type": "application/json"},
                    json={"sequence": 1, "event": "lyricChange", "trackKey": "id:track-77", "lines": []},
                    timeout=3,
                )
                assert bad_tok.status_code == 401

                # Valid /push-lyrics populates bridge.lyric and increments lyric_revision
                rev_before = bridge.lyric_revision
                push_payload = {
                    "sequence": 1,
                    "event": "lyricChange",
                    "trackKey": "id:track-77",
                    "lyricOffsetMs": 250,
                    "lines": [
                        {
                            "startTime": 1000,
                            "endTime": 4000,
                            "text": "Hold on tight",
                            "translatedLyric": "抓紧了",
                            "words": [
                                {"startTime": 1000, "endTime": 2000, "word": "Hold "},
                                {"startTime": 2000, "endTime": 3000, "word": "on "},
                                {"startTime": 3000, "endTime": 4000, "word": "tight"},
                            ],
                        }
                    ],
                }
                push_resp = sess.post(
                    f"{base}/push-lyrics",
                    headers={**base_headers, "X-Limbus-Token": token, "Content-Type": "application/json"},
                    json=push_payload,
                    timeout=3,
                )
                assert push_resp.status_code == 200
                assert bridge.lyric is not None
                assert bridge.lyric.is_word_by_word is True
                assert bridge.lyric.lines[0].text == "Hold on tight"
                assert bridge.lyric.lines[0].translation == "抓紧了"
                assert bridge.lyric_empty is False
                assert bridge.lyric_offset_ms == 250
                assert bridge.lyric_revision > rev_before

                # Stale sequence replay rejected with 409
                stale_resp = sess.post(
                    f"{base}/push-lyrics",
                    headers={**base_headers, "X-Limbus-Token": token, "Content-Type": "application/json"},
                    json=push_payload,
                    timeout=3,
                )
                assert stale_resp.status_code == 409

                # P1-10: get_atomic_state() returns consistent (snapshot, lyric, revision) under one lock
                a_snap, a_lyric, a_rev = bridge.get_atomic_state()
                assert a_snap is not None and a_snap.track.title == "Compass"
                assert a_lyric is not None and a_lyric.lines[0].text == "Hold on tight"
                assert a_rev == bridge.lyric_revision
        finally:
            bridge.close()

    def test_p1_10_polling_starts_even_when_push_port_busy(self, monkeypatch: pytest.MonkeyPatch) -> None:
        now_playing_payload = {
            "state": "playing",
            "position": 500,
            "track": {"id": "busy-1", "title": "Port Busy Track", "artists": [{"name": "Tester"}], "duration": 60000},
        }
        monkeypatch.setattr(
            "wuxian_lyric.core.splayer_bridge._local",
            lambda method, port, path, **kw: _FakeResponse(
                json_data=now_playing_payload if path == "/api/now-playing" else {"trackId": "busy-1", "lyric_empty": True}
            ),
        )
        # Occupy an ephemeral loopback TCP port so SPlayerBridge push server bind raises OSError
        blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        blocker.bind(("127.0.0.1", 0))
        blocker.listen(1)
        busy_port = blocker.getsockname()[1]

        bridge = SPlayerBridge(api_port=14558, bridge_port=busy_port)
        try:
            bridge.start(interval=0.05)
            # Polling loop MUST still run and populate snapshot despite busy push port!
            deadline = time.monotonic() + 2.0
            while bridge.snapshot is None and time.monotonic() < deadline:
                time.sleep(0.02)
            assert bridge._server is None
            snap, lyr, rev = bridge.get_atomic_state()
            assert snap is not None and snap.track.title == "Port Busy Track"
            assert lyr is None
            assert rev >= 1
        finally:
            bridge.close()
            blocker.close()

    def test_hotfix168_splayer_bridge_dedup_no_clear_on_metadata_catchup_and_track_switching(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        now_playing_state: dict[str, Any] = {
            "state": "playing",
            "position": 500,
            "lyricLineCount": 0,
            "lyricAvailable": False,
            "lyric_empty": False,
            "track": {
                "id": "track-b",
                "title": "Song B",
                "artists": [{"name": "Mili"}],
                "duration": 180000,
            },
        }
        lyrics_api_state: dict[str, Any] = {
            "trackId": "track-b",
            "lines": [
                {"startTime": 1000, "endTime": 3000, "text": "Line 1", "translatedLyric": "第一句"},
                {"startTime": 3000, "endTime": 6000, "text": "Line 2", "translatedLyric": "第二句"},
            ],
        }

        def fake_local(method: str, port: int, path: str, **kw: Any):
            if path == "/api/now-playing":
                return _FakeResponse(json_data=dict(now_playing_state))
            if path == "/api/lyrics":
                return _FakeResponse(json_data=dict(lyrics_api_state))
            raise AssertionError(path)

        monkeypatch.setattr("wuxian_lyric.core.splayer_bridge._local", fake_local)
        bridge = SPlayerBridge(api_port=14558, bridge_port=0)
        try:
            # Pair a local session directly for _event tests
            client_id = "c" * 32
            token = "tok-168"
            bridge._sessions[client_id] = [token, 0]

            # 1. Poll Song B with lyricLineCount=0, lyricAvailable=False
            snap = bridge.poll_snapshot()
            assert snap is not None and snap.track.track_id == "track-b"
            assert bridge.status()["track_switching"] is False

            # 2. Push 2 lines via /push-lyrics
            push_lines = [
                {"startTime": 1000, "endTime": 3000, "text": "Line 1", "translatedLyric": "第一句"},
                {"startTime": 3000, "endTime": 6000, "text": "Line 2", "translatedLyric": "第二句"},
            ]
            code, _ = bridge._event(
                client_id,
                token,
                {"sequence": 1, "event": "lyricChange", "trackKey": "id:track-b", "lines": push_lines},
                push=True,
            )
            assert code == 200
            assert bridge.lyric is not None and len(bridge.lyric.lines) == 2
            rev_after_push = bridge.lyric_revision

            # 3. Subsequent /api/now-playing metadata catches up: lyricLineCount 0 -> 2, lyricAvailable False -> True
            #    MUST NOT clear bridge.lyric and MUST NOT increment lyric_revision!
            now_playing_state["lyricLineCount"] = 2
            now_playing_state["lyricAvailable"] = True
            bridge.poll_snapshot()
            assert bridge.lyric is not None and len(bridge.lyric.lines) == 2
            assert bridge.lyric_revision == rev_after_push
            assert bridge._needs_lyric_refresh is False

            # 4. /notify lyricChange on same track MUST NOT clear existing self._lyric or bump lyric_revision!
            code, _ = bridge._event(
                client_id,
                token,
                {"sequence": 2, "event": "lyricChange", "trackKey": "id:track-b"},
                push=False,
            )
            assert code == 200
            assert bridge.lyric is not None and len(bridge.lyric.lines) == 2
            assert bridge.lyric_revision == rev_after_push
            assert bridge._needs_lyric_refresh is True

            # 5. Duplicate /push-lyrics with identical lines MUST NOT bump lyric_revision and clears refresh flag!
            code, _ = bridge._event(
                client_id,
                token,
                {"sequence": 3, "event": "lyricChange", "trackKey": "id:track-b", "lines": push_lines},
                push=True,
            )
            assert code == 200
            assert bridge.lyric is not None and len(bridge.lyric.lines) == 2
            assert bridge.lyric_revision == rev_after_push
            assert bridge._needs_lyric_refresh is False

            # 6. Different positive lyricLineCount (2 -> 3) preserves old lyric until poll_lyrics() swaps atomically!
            now_playing_state["lyricLineCount"] = 3
            bridge.poll_snapshot()
            assert bridge.lyric is not None and len(bridge.lyric.lines) == 2
            assert bridge.lyric_revision == rev_after_push
            assert bridge._needs_lyric_refresh is True

            lyrics_api_state["lines"] = [
                {"startTime": 1000, "endTime": 2500, "text": "New 1", "translatedLyric": "新一句"},
                {"startTime": 2500, "endTime": 4500, "text": "New 2", "translatedLyric": "新二句"},
                {"startTime": 4500, "endTime": 7000, "text": "New 3", "translatedLyric": "新三句"},
            ]
            refreshed = bridge.poll_lyrics()
            assert refreshed is not None and len(refreshed.lines) == 3
            assert refreshed.lines[0].text == "New 1"
            assert bridge.lyric_revision == rev_after_push + 1
            assert bridge._needs_lyric_refresh is False

            # 7. Explicit lyric_empty=True on same track STILL clears bridge.lyric (P2-1 preserved!)
            rev_before_empty = bridge.lyric_revision
            now_playing_state["lyric_empty"] = True
            bridge.poll_snapshot()
            assert bridge.lyric is None
            assert bridge.lyric_empty is True
            assert bridge.lyric_revision == rev_before_empty + 1

            # 8. /notify trackChange sets status()["track_switching"] == True until new track arrives
            code, _ = bridge._event(
                client_id,
                token,
                {"sequence": 4, "event": "trackChange", "trackKey": "id:track-c"},
                push=False,
            )
            assert code == 200
            assert bridge.status()["track_switching"] is True
            now_playing_state["lyric_empty"] = False
            now_playing_state["lyricLineCount"] = 0
            now_playing_state["lyricAvailable"] = False
            now_playing_state["track"] = {
                "id": "track-c",
                "title": "Song C",
                "artists": [{"name": "Mili"}],
                "duration": 190000,
            }
            snap_c = bridge.poll_snapshot()
            assert snap_c is not None and snap_c.track.track_id == "track-c"
            assert bridge.status()["track_switching"] is False
        finally:
            bridge.close()

    def test_audit172_p1_01_p1_02_p1_03_p2_03_splayer_bridge_regressions(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import threading

        now_playing_state: dict[str, Any] = {
            "state": "playing",
            "position": 1000,
            "lyricLineCount": 1,
            "lyricAvailable": True,
            "lyric_empty": False,
            "track": {
                "id": "track-172",
                "title": "Audit Track",
                "artists": [{"name": "Mili"}],
                "duration": 180000,
            },
        }
        poll_started = threading.Event()
        release_poll1 = threading.Event()
        lyrics_calls = [0]

        def fake_local(method: str, port: int, path: str, **kw: Any):
            if path == "/api/now-playing":
                return _FakeResponse(json_data=dict(now_playing_state))
            if path == "/api/lyrics":
                lyrics_calls[0] += 1
                if lyrics_calls[0] == 1:
                    poll_started.set()
                    release_poll1.wait(timeout=3.0)
                    return _FakeResponse(
                        json_data={
                            "trackId": "track-172",
                            "lines": [
                                {"startTime": 1000, "endTime": 4000, "text": "Stale Refresh Line"},
                            ],
                        }
                    )
                return _FakeResponse(
                    json_data={
                        "trackId": "track-172",
                        "lines": [
                            {"startTime": 1000, "endTime": 4000, "text": "Newest Refresh Line"},
                        ],
                    }
                )
            raise AssertionError(path)

        monkeypatch.setattr("wuxian_lyric.core.splayer_bridge._local", fake_local)
        bridge = SPlayerBridge(api_port=14558, bridge_port=0)
        try:
            client_id = "d" * 32
            token = "tok-172"
            bridge._sessions[client_id] = [token, 0]

            assert bridge.poll_snapshot() is not None

            # P1-01: Same text/start/end/translation with DIFFERENT per-word timings MUST update lyric & revision!
            words_v1 = [
                {
                    "startTime": 1000,
                    "endTime": 4000,
                    "text": "Hello world",
                    "translatedLyric": "你好世界",
                    "words": [
                        {"startTime": 1000, "endTime": 2000, "word": "Hello "},
                        {"startTime": 2000, "endTime": 4000, "word": "world"},
                    ],
                }
            ]
            words_v2 = [
                {
                    "startTime": 1000,
                    "endTime": 4000,
                    "text": "Hello world",
                    "translatedLyric": "你好世界",
                    "words": [
                        {"startTime": 1000, "endTime": 1500, "word": "Hello "},
                        {"startTime": 1500, "endTime": 4000, "word": "world"},
                    ],
                }
            ]
            code, _ = bridge._event(
                client_id,
                token,
                {"sequence": 1, "event": "lyricChange", "trackKey": "id:track-172", "lines": words_v1},
                push=True,
            )
            assert code == 200
            rev1 = bridge.lyric_revision
            assert bridge.lyric is not None and bridge.lyric.lines[0].words[0].end_ms == 2000

            code, _ = bridge._event(
                client_id,
                token,
                {"sequence": 2, "event": "lyricChange", "trackKey": "id:track-172", "lines": words_v2},
                push=True,
            )
            assert code == 200
            assert bridge.lyric_revision == rev1 + 1, "refined word timings MUST increment lyric_revision"
            assert bridge.lyric is not None and bridge.lyric.lines[0].words[0].end_ms == 1500

            # P1-02: Two consecutive lyricChange events — late poll #1 MUST NOT clear _needs_lyric_refresh or overwrite!
            code, _ = bridge._event(
                client_id,
                token,
                {"sequence": 3, "event": "lyricChange", "trackKey": "id:track-172"},
                push=False,
            )
            assert code == 200 and bridge._needs_lyric_refresh is True

            t1 = threading.Thread(target=bridge.poll_lyrics, daemon=True)
            t1.start()
            assert poll_started.wait(timeout=2.0)

            # Second lyricChange arrives while poll #1 is in flight!
            code, _ = bridge._event(
                client_id,
                token,
                {"sequence": 4, "event": "lyricChange", "trackKey": "id:track-172"},
                push=False,
            )
            assert code == 200 and bridge._needs_lyric_refresh is True

            # Release stale poll #1 -> must NOT clear _needs_lyric_refresh and must NOT write stale line!
            release_poll1.set()
            t1.join(timeout=2.0)
            assert bridge._needs_lyric_refresh is True
            assert bridge.lyric is not None and bridge.lyric.lines[0].text == "Hello world"

            # Next poll #2 succeeds under latest refresh_gen and clears _needs_lyric_refresh!
            refreshed = bridge.poll_lyrics()
            assert refreshed is not None and refreshed.lines[0].text == "Newest Refresh Line"
            assert bridge._needs_lyric_refresh is False

            # P2-03: Stale lyric_empty=True lingering in now-playing after push-lyrics MUST NOT clear loaded lyrics;
            # only a genuine False -> True rising edge clears them!
            now_playing_state["lyric_empty"] = True
            bridge.poll_snapshot()  # rising edge False -> True clears lyric and records _last_poll_lyric_empty=True
            assert bridge.lyric is None and bridge.lyric_empty is True

            # Fresh lyrics arrive via /push-lyrics while now-playing still carries stale lyric_empty=True
            code, _ = bridge._event(
                client_id,
                token,
                {"sequence": 5, "event": "lyricChange", "trackKey": "id:track-172", "lines": words_v2},
                push=True,
            )
            assert code == 200 and bridge.lyric is not None
            rev_pushed = bridge.lyric_revision

            # Stale lyric_empty=True on next poll_snapshot (NOT a rising edge) MUST preserve bridge.lyric!
            bridge.poll_snapshot()
            assert bridge.lyric is not None and bridge.lyric.lines[0].text == "Hello world"
            assert bridge.lyric_revision == rev_pushed

            # Reset to lyric_empty=False, then genuine rising edge lyric_empty=True clears cleanly
            now_playing_state["lyric_empty"] = False
            bridge.poll_snapshot()
            assert bridge.lyric is not None
            now_playing_state["lyric_empty"] = True
            bridge.poll_snapshot()
            assert bridge.lyric is None and bridge.lyric_empty is True

            # P1-03: get_atomic_poll_state() returns consistent (status, snap, lyric, rev) under one lock
            st, snap_a, lyr_a, rev_a = bridge.get_atomic_poll_state()
            assert st["connected"] is True and st["track_switching"] is False
            assert snap_a is not None and snap_a.track.track_id == "track-172"
            assert lyr_a is None and rev_a == bridge.lyric_revision
        finally:
            bridge.close()


# ===========================================================================
# 6. Bug 3 Hotfix (#135): Art Font Filtering, CJK Priority & Manual Override
# ===========================================================================


class TestArtFontSelectionHotfix135:
    def test_hotfix135_autocad_symbol_filter_and_cjk_priority_in_all_scope(
        self, qapp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from PySide6.QtGui import QFontDatabase
        from wuxian_lyric.app import WuxianApplication, _is_symbol_font_family

        # 1. AutoCAD / engineering drafting / symbol fonts blocked; real CJK & art fonts preserved
        for blocked in (
            "GothicI",
            "GothicE",
            "GothicG",
            "RomanS",
            "RomanC",
            "Simplex",
            "Complex",
            "AcadEref",
            "AIGDT",
            "AMGDT",
            "ISOCP",
            "ISOCT",
            "CityBlueprint",
            "CountryBlueprint",
            "Syastro",
            "Symath",
            "TechnicBold",
            "Proxy 1",
            "Monotxt",
            "ItalicC",
            "Wingdings",
        ):
            assert _is_symbol_font_family(blocked) is True, f"expected {blocked!r} to be filtered"

        for allowed in (
            "汉仪尚巍手书W",
            "微软雅黑",
            "SimSun",
            "Century Gothic",
            "Times New Roman",
        ):
            assert _is_symbol_font_family(allowed) is False, f"expected {allowed!r} to be allowed"

        # 2. In random_font_scope == "all", prefer SimplifiedChinese + presets + custom fonts over Latin-only
        monkeypatch.setenv("WUXIAN_CONFIG_DIR", str(tmp_path))
        monkeypatch.setenv("WUXIAN_DATA_DIR", str(tmp_path))
        cfg = ConfigManager(path=tmp_path / "art_font_all.json")
        cfg.set("theme", "random_font_per_song", True, save=False)
        cfg.set("font_library", "random_font_scope", "all", save=False)
        cfg.set(
            "font_library",
            "presets",
            {
                "手写水墨": {"font_family": "汉标西红市首字体", "bold": True},
                "工程预设": {"font_family": "GothicI"},
                "图标预设": {"font_family": "Wingdings"},
                "未安装预设": {"font_family": "NonExistentGhostFont"},
            },
            save=True,
        )

        all_fonts = [
            "Footlight MT",
            "Arial",
            "Calibri",
            "GothicI",
            "RomanS",
            "Proxy 3",
            "微软雅黑",
            "楷体",
            "汉标西红市首字体",
        ]
        cjk_fonts = ["微软雅黑", "楷体", "GothicI"]

        def _fake_families(*args: Any) -> list[str]:
            if args and args[0] == QFontDatabase.WritingSystem.SimplifiedChinese:
                return list(cjk_fonts)
            return list(all_fonts)

        monkeypatch.setattr(QFontDatabase, "families", staticmethod(_fake_families))

        controller = WuxianApplication(
            config=cfg,
            demo_mode=False,
            show_startup_dialogs=False,
            start_workers=False,
        )
        try:
            controller._registered_custom_font_families = ["自定义行楷"]
            candidates, _presets, _pbf = controller._resolve_random_font_candidates()
            assert "Footlight MT" not in candidates
            assert "Arial" not in candidates
            assert "GothicI" not in candidates
            assert "Proxy 3" not in candidates
            # P1-1: benign preset names resolving to CAD/symbol or uninstalled fonts MUST be excluded!
            assert "工程预设" not in candidates
            assert "图标预设" not in candidates
            assert "未安装预设" not in candidates
            assert "NonExistentGhostFont" not in candidates
            assert "微软雅黑" in candidates
            assert "楷体" in candidates
            assert "汉标西红市首字体" in candidates
            assert "自定义行楷" in candidates

            for _ in range(25):
                picked = controller._pick_random_teleprompter_font_override()
                assert picked["font_family"] in {"微软雅黑", "楷体", "汉标西红市首字体", "自定义行楷"}

            # P1-1: Even in picked mode, presets resolving to CAD/symbol OR uninstalled fonts MUST be excluded!
            cfg.set("font_library", "random_font_scope", "picked", save=False)
            cfg.set(
                "font_library",
                "random_font_families",
                ["工程预设", "图标预设", "未安装预设", "NonExistentGhostFont", "楷体"],
                save=True,
            )
            picked_cands, _, _ = controller._resolve_random_font_candidates()
            assert picked_cands == ["楷体"]
            for _ in range(15):
                picked_safe = controller._pick_random_teleprompter_font_override()
                assert picked_safe["font_family"] == "楷体"
            cfg.set("font_library", "random_font_families", ["工程预设", "图标预设", "未安装预设"], save=True)
            assert controller._resolve_random_font_candidates()[0] == []
            assert controller._pick_random_teleprompter_font_override() == {}
            cfg.set("font_library", "random_font_scope", "all", save=True)

            # 3. English CI fallback: when SimplifiedChinese returns [], falls back to non-symbol system fonts
            cjk_fonts.clear()
            fallback_candidates, _p2, _pbf2 = controller._resolve_random_font_candidates()
            assert "Arial" in fallback_candidates
            assert "Footlight MT" in fallback_candidates
            assert "GothicI" not in fallback_candidates
            assert "RomanS" not in fallback_candidates
            assert "Proxy 3" not in fallback_candidates
        finally:
            controller.shutdown()

    def test_hotfix135_manual_font_override_and_pool_membership_validation(
        self, qapp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from PySide6.QtGui import QFontDatabase
        from wuxian_lyric.app import WuxianApplication

        monkeypatch.setenv("WUXIAN_CONFIG_DIR", str(tmp_path))
        monkeypatch.setenv("WUXIAN_DATA_DIR", str(tmp_path))
        cfg = ConfigManager(path=tmp_path / "art_font_override.json")
        cfg.set("theme", "random_font_per_song", True, save=False)
        cfg.set("font_library", "random_font_scope", "all", save=False)
        cfg.set("font_library", "random_font_families", ["汉标西红市首字体", "手写水墨体"], save=False)
        cfg.set("overlays", "teleprompter", "font_family", "微软雅黑", save=True)

        cjk_pool = ["宋体", "黑体", "汉标西红市首字体", "手写水墨体"]
        monkeypatch.setattr(QFontDatabase, "families", staticmethod(lambda *_a: list(cjk_pool)))

        controller = WuxianApplication(
            config=cfg,
            demo_mode=False,
            show_startup_dialogs=False,
            start_workers=False,
        )
        try:
            # Start Song A with a cached random font ("宋体")
            controller._current_track_key = "netease:1|SongA|Artist"
            controller._last_random_track_key = "netease:1|SongA|Artist"
            controller._random_track_font_override = {"font_family": "宋体"}
            ov0 = controller._recompute_track_visual_override(reroll_random=False)
            assert ov0 is not None and ov0.get("font_family") == "宋体"

            # 1. Manual font switch during Song A MUST clear cached random override and honor user's font!
            cfg.set("overlays", "teleprompter", "font_family", "手写水墨体")
            controller.on_settings_changed(changed_mode="teleprompter")
            assert controller._random_track_font_override == {}
            assert not (controller._active_tp_runtime_override or {}).get("font_family")

            # Unrelated setting change (e.g. glow_size) during the SAME Song A must keep respecting manual font!
            cfg.set("overlays", "teleprompter", "glow_size", 20)
            controller.on_settings_changed(changed_mode="teleprompter")
            assert controller._random_track_font_override == {}
            assert not (controller._active_tp_runtime_override or {}).get("font_family")

            # P2-1: Delayed/duplicate track_changed for Song A (same track_key & playback_gen)
            # MUST NOT clear manual font protection or re-roll a random font!
            controller._playback_gen = 5
            controller._handle_ui_event(
                "track_changed",
                {"track_key": "netease:1|SongA|Artist", "playback_gen": 5},
            )
            assert controller._manual_font_override_track_key == "netease:1|SongA|Artist"
            assert controller._random_track_font_override == {}
            assert not (controller._active_tp_runtime_override or {}).get("font_family")

            # P2-1: User changes font BEFORE delayed track_changed drains for a newly-polled track (Song C)
            controller._current_track_key = "netease:3|SongC|Artist"
            controller._playback_gen = 6
            cfg.set("overlays", "teleprompter", "font_family", "汉标西红市首字体")
            controller.on_settings_changed(changed_mode="teleprompter")
            assert controller._manual_font_override_track_key == "netease:3|SongC|Artist"
            assert controller._random_track_font_override == {}
            controller._handle_ui_event(
                "track_changed",
                {"track_key": "netease:3|SongC|Artist", "playback_gen": 6},
            )
            assert controller._manual_font_override_track_key == "netease:3|SongC|Artist"
            assert controller._random_track_font_override == {}

            # P2-1: Stale track_changed (old track_key or superseded playback_gen) is discarded!
            controller._handle_ui_event(
                "track_changed",
                {"track_key": "netease:1|SongA|Artist", "playback_gen": 5},
            )
            controller._handle_ui_event(
                "track_changed",
                {"track_key": "netease:3|SongC|Artist", "playback_gen": 5},
            )
            assert controller._manual_font_override_track_key == "netease:3|SongC|Artist"
            assert controller._random_track_font_override == {}

            # 2. Next song (Song B) resumes normal per-song random font selection!
            controller._current_track_key = "netease:2|SongB|Artist"
            controller._playback_gen = 7
            controller._handle_ui_event(
                "track_changed",
                {"track_key": "netease:2|SongB|Artist", "playback_gen": 7},
            )
            ov_b = controller._active_tp_runtime_override
            assert ov_b is not None and ov_b.get("font_family") in cjk_pool

            # 3. Pool membership check: cached random font ("宋体") becomes out-of-pool when switching
            #    to scope="picked" (["汉标西红市首字体"]) -> immediately re-rolls into the new valid pool!
            controller._random_track_font_override = {"font_family": "宋体"}
            cfg.set("font_library", "random_font_scope", "picked", save=False)
            cfg.set("font_library", "random_font_families", ["汉标西红市首字体"], save=True)
            ov_picked = controller._recompute_track_visual_override(reroll_random=False)
            assert ov_picked is not None
            assert ov_picked.get("font_family") == "汉标西红市首字体"
            assert controller._random_track_font_override.get("font_family") == "汉标西红市首字体"

            # Modifying picked pool to another font immediately re-rolls out-of-pool cached override too!
            cfg.set("font_library", "random_font_families", ["手写水墨体"], save=True)
            ov_picked2 = controller._recompute_track_visual_override(reroll_random=False)
            assert ov_picked2 is not None
            assert ov_picked2.get("font_family") == "手写水墨体"
        finally:
            controller.shutdown()

    def test_hotfix168_app_switch_anti_flap_no_blank_refresh_and_overlay_hook_order(
        self, qapp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import threading
        from wuxian_lyric.app import WuxianApplication

        monkeypatch.setenv("WUXIAN_CONFIG_DIR", str(tmp_path))
        monkeypatch.setenv("WUXIAN_DATA_DIR", str(tmp_path))
        cfg = ConfigManager(path=tmp_path / "hotfix168_app.json")
        cfg.set("general", "selected_player", "generic_music", save=False)
        cfg.set("general", "mode_preference", "auto", save=False)
        cfg.set("splayer", "enabled", True, save=True)

        controller = WuxianApplication(
            config=cfg,
            demo_mode=False,
            show_startup_dialogs=False,
            start_workers=False,
        )
        try:
            # 1. During SPlayer track_switching=True, _poll_live_media MUST NOT fall back to media_tracker
            bridge = MagicMock()
            bridge.status.return_value = {"online": True, "connected": True, "track_switching": True}
            bridge.get_atomic_state.return_value = (None, None, 1)
            bridge.lyric_empty = False
            bridge.resolve_lyrics.return_value = None
            controller.splayer_bridge = bridge

            tracker = MagicMock()
            splayer_mirror_snap = PlaybackSnapshot(
                track=TrackInfo(
                    title="Mirror Song",
                    artist="Mili",
                    player_id="SPlayer.exe",
                    player_name="SPlayer-Next",
                    source_platform="splayer",
                    duration_ms=180000,
                ),
                position_ms=1000,
                is_playing=True,
                sampled_monotonic=time.monotonic(),
                super_mode=False,
                source_backend="gsmtc",
            )
            tracker.poll_snapshot.return_value = splayer_mirror_snap
            tracker.list_players.return_value = []
            controller.platform.media_tracker = tracker

            controller._poll_live_media(time.monotonic(), poll_players=False)
            assert tracker.poll_snapshot.call_count == 0, "must not poll media_tracker during SPlayer track_switching"

            # 2. Even when track_switching=False & SPlayer connected in auto mode, SPlayer GSMTC/MPRIS mirror is dropped
            bridge.status.return_value = {"online": True, "connected": True, "track_switching": False}
            controller._poll_live_media(time.monotonic(), poll_players=False)
            assert controller._current_snapshot is None, "must drop SPlayer GSMTC/MPRIS mirror while SPlayerBridge connected"

            # 3. Same-track SPlayer refresh with resolved=None & lyric_empty=False MUST NOT blank _current_lyric!
            sp_track = TrackInfo(
                title="Compass",
                artist="Mili",
                player_id="splayer",
                player_name="SPlayer-Next",
                source_platform="splayer",
                track_id="sp-168",
                duration_ms=180000,
            )
            sp_snap = PlaybackSnapshot(
                track=sp_track,
                position_ms=2000,
                is_playing=True,
                sampled_monotonic=time.monotonic(),
                super_mode=True,
                source_backend="splayer",
            )
            existing_lyr = ParsedLyric(
                lines=[LyricLine(0, 4000, "Keep Me")],
                provider="splayer",
                source_track_id=sp_track.identity_key,
            )
            resolve_done = threading.Event()
            bridge.resolve_lyrics.side_effect = lambda *_a, **_kw: (resolve_done.set(), None)[1]
            bridge.lyric_empty = False
            bridge.get_atomic_state.return_value = (sp_snap, None, 2)

            with controller._state_lock:
                controller._current_snapshot = sp_snap
                controller._current_track_key = sp_track.identity_key
                controller._current_lyric = existing_lyr
            controller._schedule_lyric_fetch(sp_snap, splayer_lyric=None, splayer_rev=2)
            assert resolve_done.wait(timeout=2.0)
            time.sleep(0.05)
            assert controller._current_lyric is existing_lyr, "same-track SPlayer refresh blanked valid _current_lyric!"

            # 4. Confirmed no-lyric in non-SPlayer mode writes explicit empty ParsedLyric(provider="none")
            ne_track = TrackInfo(
                title="Pure Piano",
                artist="Solo",
                player_id="cloudmusic.exe",
                player_name="网易云音乐",
                source_platform="netease",
                track_id="ne-168",
                duration_ms=180000,
            )
            ne_snap = PlaybackSnapshot(
                track=ne_track,
                position_ms=1000,
                is_playing=True,
                sampled_monotonic=time.monotonic(),
                super_mode=False,
                source_backend="gsmtc",
            )
            find_done = threading.Event()
            controller.lyric_engine = MagicMock()
            controller.lyric_engine.find.side_effect = lambda *_a, **_kw: (find_done.set(), None)[1]
            with controller._state_lock:
                controller._current_snapshot = ne_snap
                controller._current_track_key = ne_track.identity_key
                controller._current_lyric = None
            controller._schedule_lyric_fetch(ne_snap)
            assert find_done.wait(timeout=2.0)
            time.sleep(0.05)
            assert controller._current_lyric is not None
            assert controller._current_lyric.lines == []
            assert controller._current_lyric.provider == "none"
            assert controller._current_lyric.source_track_id == ne_track.identity_key

            # 5. _handle_ui_event("track_changed") invokes overlay_manager.on_track_changed BEFORE _recompute_track_visual_override!
            call_order: list[str] = []
            monkeypatch.setattr(
                controller.overlay_manager,
                "on_track_changed",
                lambda key: call_order.append(f"on_track_changed:{key}"),
                raising=False,
            )
            orig_recompute = controller._recompute_track_visual_override
            monkeypatch.setattr(
                controller,
                "_recompute_track_visual_override",
                lambda **kw: (call_order.append("recompute"), orig_recompute(**kw))[1],
            )
            with controller._state_lock:
                controller._current_track_key = "netease:99|NextSong|Artist"
                controller._playback_gen = 42
            controller._handle_ui_event(
                "track_changed",
                {"track_key": "netease:99|NextSong|Artist", "playback_gen": 42},
            )
            assert call_order[:2] == ["on_track_changed:netease:99|NextSong|Artist", "recompute"]
        finally:
            controller.shutdown()

    def test_audit172_p1_03_p1_04_p2_01_p2_02_app_regressions(
        self, qapp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import threading
        from wuxian_lyric.app import WuxianApplication

        monkeypatch.setenv("WUXIAN_CONFIG_DIR", str(tmp_path))
        monkeypatch.setenv("WUXIAN_DATA_DIR", str(tmp_path))
        cfg = ConfigManager(path=tmp_path / "audit172_app.json")
        cfg.set("general", "selected_player", "generic_music", save=False)
        cfg.set("general", "mode_preference", "auto", save=False)
        cfg.set("general", "pause_hide_enabled", True, save=False)
        cfg.set("general", "pause_hide_seconds", 0, save=False)
        cfg.set("splayer", "enabled", True, save=True)

        controller = WuxianApplication(
            config=cfg,
            demo_mode=False,
            show_startup_dialogs=False,
            start_workers=False,
        )
        try:
            # P1-03 + P2-01: Even with connected=False, track_switching=True blocks media_tracker fallback,
            # freezes old track in _on_render_tick (zero advancing dispatch_frames / pause_hide_seconds=0),
            # and does NOT trigger 1.5s disconnect grace clear!
            old_track = TrackInfo(
                title="Old Song",
                artist="Mili",
                player_id="splayer",
                player_name="SPlayer-Next",
                source_platform="splayer",
                track_id="sp-old",
                duration_ms=180000,
            )
            old_snap = PlaybackSnapshot(
                track=old_track,
                position_ms=5000,
                is_playing=True,
                sampled_monotonic=time.monotonic(),
                super_mode=True,
                source_backend="splayer",
            )
            old_lyric = ParsedLyric(
                lines=[LyricLine(0, 6000, "Old Line 1"), LyricLine(6000, 12000, "Old Line 2")],
                provider="splayer",
                source_track_id=old_track.identity_key,
            )
            with controller._state_lock:
                controller._current_snapshot = old_snap
                controller._current_track_key = old_track.identity_key
                controller._current_lyric = old_lyric
                controller._playback_gen = 10
                controller._rendered_playback_gen = 10

            bridge = MagicMock()
            bridge.get_atomic_poll_state.return_value = (
                {"online": False, "connected": False, "track_switching": True},
                None,
                None,
                1,
            )
            bridge.lyric_empty = False
            bridge.lyric_offset_ms = 0
            controller.splayer_bridge = bridge

            tracker = MagicMock()
            tracker.poll_snapshot.return_value = PlaybackSnapshot(
                track=TrackInfo(
                    title="Old Song",
                    artist="Mili",
                    player_id="SPlayer.exe",
                    player_name="SPlayer-Next",
                    source_platform="splayer",
                    duration_ms=180000,
                ),
                position_ms=5200,
                is_playing=True,
                sampled_monotonic=time.monotonic(),
                super_mode=False,
                source_backend="gsmtc",
            )
            controller.platform.media_tracker = tracker

            t0 = time.monotonic()
            controller._poll_live_media(t0, poll_players=False)
            controller._poll_live_media(t0 + 2.5, poll_players=False)
            assert tracker.poll_snapshot.call_count == 0, "connected=False + track_switching=True must still block media_tracker"
            assert controller._splayer_switch_freezing is True
            assert controller._empty_poll_since is None
            assert controller._current_snapshot is old_snap

            dispatch_mock = MagicMock()
            clear_mock = MagicMock()
            monkeypatch.setattr(controller.overlay_manager, "dispatch_frames", dispatch_mock)
            monkeypatch.setattr(controller.overlay_manager, "clear_playback", clear_mock)
            controller._on_render_tick()
            assert dispatch_mock.call_count == 0, "switch_freezing must NOT dispatch advancing old-track frames"
            assert clear_mock.call_count == 0, "switch_freezing must NOT clear/hide overlays"
            assert controller.clock_engine.paused_hidden(seconds=0) is False

            # Residual P1 (#176): When track_switching times out (True -> False) with still NO valid snapshot,
            # _empty_poll_since starts accumulating for the 1.5s grace window while _splayer_switch_freezing
            # MUST REMAIN True so _on_render_tick() NEVER replays the retired old track during the grace window!
            bridge.get_atomic_poll_state.return_value = (
                {"online": True, "connected": True, "track_switching": False},
                None,
                None,
                1,
            )
            t_timeout = t0 + 3.0
            controller._poll_live_media(t_timeout, poll_players=False)
            assert controller._empty_poll_since == t_timeout
            assert controller._splayer_switch_freezing is True
            controller._on_render_tick()
            assert dispatch_mock.call_count == 0, "must NOT replay retired old track during post-timeout grace window!"

            # Once the 1.5s grace expires cleanly -> clears snapshot AND releases _splayer_switch_freezing!
            controller._poll_live_media(t_timeout + 1.6, poll_players=False)
            assert controller._current_snapshot is None
            assert controller._splayer_switch_freezing is False
            assert controller._switch_freeze_retired_gen == -1

            # Also verify receiving a valid new snapshot directly via _poll_live_media releases _splayer_switch_freezing!
            new_track = TrackInfo(
                title="New Song",
                artist="Mili",
                player_id="splayer",
                player_name="SPlayer-Next",
                source_platform="splayer",
                track_id="sp-new",
                duration_ms=200000,
            )
            new_snap = PlaybackSnapshot(
                track=new_track,
                position_ms=500,
                is_playing=True,
                sampled_monotonic=time.monotonic(),
                super_mode=True,
                source_backend="splayer",
            )
            new_lyric = ParsedLyric(
                lines=[LyricLine(0, 5000, "New Line 1")],
                provider="splayer",
                source_track_id=new_track.identity_key,
            )
            with controller._state_lock:
                controller._current_snapshot = old_snap
                controller._current_track_key = old_track.identity_key
                controller._splayer_switch_freezing = True
                controller._switch_freeze_retired_gen = 10
                controller._empty_poll_since = t_timeout
            bridge.get_atomic_poll_state.return_value = (
                {"online": True, "connected": True, "track_switching": False},
                new_snap,
                new_lyric,
                2,
            )
            controller._poll_live_media(t_timeout + 0.5, poll_players=False)
            assert controller._splayer_switch_freezing is False
            assert controller._switch_freeze_retired_gen == -1
            assert controller._current_snapshot is new_snap
            # Drain queued track_changed to test P1-04 _on_render_tick running BEFORE UI-queue track_changed!
            while not controller._ui_queue.empty():
                controller._ui_queue.get_nowait()

            # P1-04: New track arrives -> _on_render_tick runs BEFORE UI-queue track_changed drains!
            # Must STILL invoke on_track_changed -> _recompute_track_visual_override -> dispatch_frames in exact order,
            # and subsequent delayed track_changed is idempotently skipped!

            events: list[str] = []
            monkeypatch.setattr(
                controller.overlay_manager,
                "on_track_changed",
                lambda key: events.append(f"on_track_changed:{key}"),
                raising=False,
            )
            orig_recompute = controller._recompute_track_visual_override
            monkeypatch.setattr(
                controller,
                "_recompute_track_visual_override",
                lambda **kw: (events.append("recompute"), orig_recompute(**kw))[1],
            )
            monkeypatch.setattr(
                controller.overlay_manager,
                "dispatch_frames",
                lambda frames: events.append(f"dispatch:{frames['teleprompter'].track.identity_key}"),
            )

            with controller._state_lock:
                controller._splayer_switch_freezing = False
                controller._current_snapshot = new_snap
                controller._current_track_key = new_track.identity_key
                controller._current_lyric = new_lyric
                controller._playback_gen = 11

            # Render tick runs BEFORE track_changed arrives in _ui_queue!
            controller._on_render_tick()
            assert events == [
                f"on_track_changed:{new_track.identity_key}",
                "recompute",
                f"dispatch:{new_track.identity_key}",
            ]

            # Late track_changed for playback_gen=11 is idempotently skipped!
            events.clear()
            controller._handle_ui_event(
                "track_changed",
                {"track_key": new_track.identity_key, "playback_gen": 11},
            )
            assert events == []

            # P2-02: Exception during lyric fetch MUST keep _current_lyric = None (no fake empty ParsedLyric!)
            err_track = TrackInfo(
                title="Network Error Song",
                artist="Tester",
                player_id="cloudmusic.exe",
                player_name="网易云音乐",
                source_platform="netease",
                track_id="ne-err",
                duration_ms=180000,
            )
            err_snap = PlaybackSnapshot(
                track=err_track,
                position_ms=1000,
                is_playing=True,
                sampled_monotonic=time.monotonic(),
                super_mode=False,
                source_backend="gsmtc",
            )
            err_done = threading.Event()

            def _raise_net(*_a: Any, **_kw: Any) -> None:
                err_done.set()
                raise RuntimeError("transient network failure")

            controller.lyric_engine = MagicMock()
            controller.lyric_engine.find.side_effect = _raise_net
            with controller._state_lock:
                controller._current_snapshot = err_snap
                controller._current_track_key = err_track.identity_key
                controller._current_lyric = None
            controller._schedule_lyric_fetch(err_snap)
            assert err_done.wait(timeout=2.0)
            time.sleep(0.05)
            assert controller._current_lyric is None, "fetch exception must NOT write fake empty ParsedLyric!"
        finally:
            controller.shutdown()
