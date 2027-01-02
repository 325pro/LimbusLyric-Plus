"""Regression cases for bitmap fonts, invalid ink bounds and diagonal lyric layout."""
import importlib.util
import json
import threading
from pathlib import Path
from statistics import median
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QFontDatabase, QFontMetricsF

from wuxian_lyric.app import WuxianApplication, _is_non_scalable_font_family
from wuxian_lyric.lyric_text import compact_lyric_text
from wuxian_lyric.models import LyricWord
from wuxian_lyric.overlays import teleprompter_window as tp
from wuxian_lyric.overlays.display_area import PixelBounds
from wuxian_lyric.config import ConfigManager
from wuxian_lyric.ui.main_window import MainWindow
from wuxian_lyric.updater.app_updater import AppUpdater, UpdateCandidate, UpdateError
from wuxian_lyric.version import (
    APP_VERSION, CORE_ENGINE_VERSION, RELEASE_ANNOUNCEMENT, is_prerelease_version,
    parse_version_key, preview_manifest_urls,
)


@pytest.fixture
def window(qapp):
    widget = tp.TeleprompterWindow()
    widget.resize(1920, 1080)
    widget.apply_config({"base_font_size": 46, "char_random_enabled": False,
                         "random_position": False, "horizontal_wrap": True, "edge_guard": True})
    try:
        yield widget
    finally:
        widget.close()


def test_bitmap_fonts_excluded_from_pool_and_drawing(window, monkeypatch):
    bitmap = ["Fixedsys", "System", "Terminal", "Small Fonts", "Bitmap Test"]
    monkeypatch.setattr(QFontDatabase, "families", staticmethod(lambda *args: bitmap + ["Virtual Face"]))
    monkeypatch.setattr(QFontDatabase, "styles", staticmethod(lambda name: ["Regular"] if name in bitmap else []))
    monkeypatch.setattr(QFontDatabase, "isSmoothlyScalable", staticmethod(lambda name: False))
    config = {"font_library": {"presets": {"Old": {"font_family": "Fixedsys"}}}}
    controller = SimpleNamespace(config=SimpleNamespace(get=lambda key, **kw: config[key]))
    assert WuxianApplication._resolve_random_font_candidates(controller)[0] == ["Virtual Face"]
    assert not _is_non_scalable_font_family("Virtual Face")
    default = window._make_font(52)
    for family in bitmap:
        assert _is_non_scalable_font_family(family)
        assert window._make_font(52, family_override=family) == default


def _effective_heights(block):
    for glyph in block.glyphs:
        if not glyph.is_sub:
            top = block.transform.map(QPointF(glyph.x, glyph.baseline - glyph.ascent))
            bottom = block.transform.map(QPointF(glyph.x, glyph.baseline + glyph.descent))
            yield abs(bottom.y() - top.y())


def test_control_characters_and_invalid_ink_bounds(window, monkeypatch):
    class Metrics(QFontMetricsF):
        def tightBoundingRect(self, text):
            assert not text.isspace() and text != "\u00ad"
            if text == "B":
                return QRectF(100000, 100000, 80, 1)
            return super().tightBoundingRect(text)

    monkeypatch.setattr(tp, "QFontMetricsF", Metrics)
    window.apply_config({"tilt_enabled": False, "perspective_enabled": False})
    text = "\tA\t\n\r\v\f\u00ad\u2028\u2029B\r"
    words = (LyricWord(0, 300, "A"), LyricWord(500, 850, "B"))
    block = window._layout_line(0, text, text + "!", words, PixelBounds(0, 0, 1920, 1080))
    assert len(block.primary_text) == len(text)
    assert compact_lyric_text(text) == "A B"
    assert [g.text for g in block.glyphs if not g.is_sub] == ["A", "B"]
    assert all(g.text != "\u00ad" for g in block.glyphs)
    assert 30 < block.box.width() < 900 and 30 < block.box.height() < 500
    assert min(_effective_heights(block)) > 24


@pytest.mark.parametrize("style", ["classic_bus", "classic_bus_3d"])
@pytest.mark.parametrize("height", [1080, 432])
def test_long_bilingual_lines_remain_readable(window, monkeypatch, style, height):
    window.apply_config({"art_style": style, "tilt_enabled": True, "angle_min": -55,
                         "angle_max": 55, "perspective_enabled": True})
    monkeypatch.setattr(window, "_sample_angle_deg", lambda *a, **kw: -48.0)
    area = PixelBounds(0, 0, 1920, height)
    text = "A long English line with enough words to wrap across the selected display area twice. " * 2
    block = window._layout_line(0, text.strip(), "这是一行用于检查长句和双语排版的翻译文字。", (), area)
    assert -48 < block.angle_deg < 0
    assert block.box.width() <= area.width + 0.01 and block.box.height() <= area.height + 0.01
    assert median(_effective_heights(block)) > 22


def test_locked_angle_and_silent_announcement(window):
    window.apply_config({"tilt_enabled": True, "angle_min": 32, "angle_max": 32})
    block = window._layout_line(0, "Long fixed angle sample " * 6, "", (), PixelBounds(0, 0, 1600, 400))
    assert block.angle_deg == 32
    assert RELEASE_ANNOUNCEMENT["popup_enabled"] is False


@pytest.fixture
def community(monkeypatch):
    path = Path(__file__).resolve().parents[2] / "pc-extension/community_plugin_src/community_plugin.py"
    spec = importlib.util.spec_from_file_location("community_beta", path)
    plugin = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(plugin)
    monkeypatch.setattr(plugin, "_running_players", lambda: {"SPlayer-Next"})
    monkeypatch.setattr(plugin, "_protocol_installed", lambda scheme: False)
    monkeypatch.setattr(plugin, "_splayer_mcp_play", Mock(return_value=False))
    monkeypatch.setattr(plugin, "_splayer_mcp_play_playlist", Mock(return_value=(False, 0, 1)))
    return plugin


def test_community_beta_metadata(community):
    manifest = Path(community.__file__).with_name("plugin.json")
    info = json.loads(manifest.read_text(encoding="utf-8"))
    assert info["version"] == "1.5.3" and info["min_host"] == "2.0.0"
    assert community.USER_AGENT == "LimbusLyric-Community-PC/1.5.3"


@pytest.mark.parametrize("pref", ["SPlayer-Next", "跟随当前播放器"])
def test_disconnected_host_skips_splayer(community, monkeypatch, pref):
    config = Mock(return_value={"port": 14559})
    monkeypatch.setattr(community, "_splayer_mcp_config", config)
    play = Mock(return_value=True)
    host = {"is_splayer_connected": lambda: False, "play_in_splayer": play,
            "get_active_player": lambda: "SPlayer-Next"}
    assert community._detect_active_player(host) == ""
    result = community._resolve_listen_target("Song", "Artist", "网易云音乐", pref, host, netease_song_id="123")
    assert not result["played"] and result["url"] == "https://music.163.com/#/song?id=123"
    play.assert_not_called()
    config.assert_not_called()
    community._splayer_mcp_play.assert_not_called()
    host["get_active_player"] = lambda: "QQ音乐"
    assert community._detect_active_player(host) == "QQ音乐"


@pytest.mark.parametrize("played", [True, False])
@pytest.mark.parametrize("callback", ["play_in_splayer", "play_track_seamless"])
def test_connected_host_owns_mcp_retry(community, played, callback):
    play = Mock(return_value=played)
    host = {"is_splayer_connected": lambda: True, callback: play}
    result = community._resolve_listen_target(
        "Song", "Artist", "网易云音乐", "SPlayer-Next", host, netease_song_id="123")
    play.assert_called_once_with("Song", "Artist", "网易云音乐", netease_song_id="123", qq_songmid="")
    community._splayer_mcp_play.assert_not_called()
    assert result["played"] is played
    if not played:
        assert result["url"] == "https://music.163.com/#/song?id=123"


def test_legacy_host_retains_mcp_fallback(community):
    host = {"play_in_splayer": lambda *args: False}
    assert community._host_splayer_connected(host) is None
    community._splayer_mcp_play.return_value = True
    assert community._resolve_listen_target("Song", "Artist", "QQ音乐", "SPlayer-Next", host)["played"]
    community._splayer_mcp_play.assert_called_once()
    host["is_splayer_connected"] = Mock(side_effect=OSError())
    assert community._host_splayer_connected(host) is False


def test_linux_nested_mcp_config(community, monkeypatch, tmp_path):
    monkeypatch.setattr(community, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(community, "_portable_splayer_settings", lambda: [])
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    for name in ("APPDATA", "LOCALAPPDATA"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    earlier = tmp_path / "cfg/SPlayer/settings.json"
    earlier.parent.mkdir(parents=True)
    earlier.write_text(json.dumps({"mcp": {"port": 14560}}), encoding="utf-8")
    current = tmp_path / "data/splayer/config/settings.json"
    current.parent.mkdir(parents=True)
    settings = {"mcp": {"enabled": False}, "ai": {"mcp": {
        "enabled": True, "port": 14561, "access_key": "test-key"}}}
    current.write_text(json.dumps(settings), encoding="utf-8")
    assert community._splayer_mcp_config() == {"port": 14561, "access_key": "test-key"}


@pytest.mark.parametrize("pref", ["SPlayer-Next", "跟随当前播放器"])
def test_playlist_skips_disconnected_splayer(community, pref):
    plan = community._playlist_target(
        {"netease_playlist_id": "123"}, [{"song_title": "Song"}], pref, "SPlayer-Next",
        threading.Event(), splayer_connected=False)
    assert plan["url"] == "https://music.163.com/#/playlist?id=123"
    community._splayer_mcp_play_playlist.assert_not_called()


def test_beta_version_order_and_announcement():
    assert APP_VERSION == CORE_ENGINE_VERSION
    assert parse_version_key("3.1.3") > parse_version_key("3.1.3-beta1") > parse_version_key("3.1.2")
    assert RELEASE_ANNOUNCEMENT["popup_enabled"] is False


@pytest.mark.parametrize("platform, filename", [
    ("win32", "pc_preview_version.json"), ("linux", "linux_preview_version.json"),
])
def test_preview_manifest_urls(monkeypatch, platform, filename):
    monkeypatch.setattr("wuxian_lyric.version.sys.platform", platform)
    assert preview_manifest_urls() == ("https://aiwuxian.cc/app/beta/" + filename,)


def test_preview_detection():
    for raw in ("3.1.4-alpha1", "3.1.4-beta1", "3.1.4-rc1"):
        assert is_prerelease_version(raw)
    for raw in ("3.1.3", "0.0.0-beta1", None):
        assert not is_prerelease_version(raw)


def test_preview_isolation_and_offline_fallback(tmp_path, monkeypatch):
    updater = AppUpdater(current_version="3.1.3", updates_dir=tmp_path,
                         manifest_urls=("stable", "legacy"), preview_manifest_urls=("preview",))
    manifests = {
        "stable": {"version": "3.1.5", "prerelease": True},
        "legacy": {"version": "3.1.4-beta2"},
        "preview": {"version": "3.1.4-beta1"},
    }
    monkeypatch.setattr(updater, "fetch_manifest_json", manifests.__getitem__)
    assert updater.check_for_updates() is None
    found = updater.check_for_preview_updates()
    assert found.prerelease and found.version == "3.1.4-beta1"
    manifests["preview"] = {"version": "3.1.4"}
    assert updater.check_for_preview_updates().prerelease
    for exc in (UpdateError("HTTP 404"), OSError("offline")):
        monkeypatch.setattr(updater, "fetch_manifest_json", Mock(side_effect=exc))
        assert updater.check_for_preview_updates() is None
        with pytest.raises(UpdateError):
            updater.check_for_preview_updates(raise_on_error=True)
    assert AppUpdater(manifest_url="stable", updates_dir=tmp_path).preview_manifest_urls == ()


@pytest.fixture
def preview_candidate():
    return UpdateCandidate("3.1.4-beta1", "测试版", "更新说明", "https://aiwuxian.cc/app/test.exe",
                           "a" * 64, 1024, "", prerelease=True)


def test_preview_button_is_manual_only(qapp, isolated_env, preview_candidate):
    mw = MainWindow(ConfigManager(path=isolated_env["config"] / "preview.json"))
    try:
        mw.set_app_preview_update_result(None)
        assert mw._install_preview_btn.isHidden()
        mw.set_app_preview_update_result(preview_candidate)
        assert not mw._install_preview_btn.isHidden()
        assert "3.1.4-beta1" in mw._install_preview_btn.text()
        assert not mw._update_banner_visible and mw._update_banner.isHidden()
        mw.set_app_update_checking()
        assert not mw._install_preview_btn.isEnabled()
        mw.set_app_update_result(None)
        assert mw._install_preview_btn.isEnabled()
        mw.set_app_update_progress(1, 2)
        assert not mw._install_preview_btn.isEnabled()
        mw.set_app_update_result(None, error="offline")
        assert mw._install_preview_btn.isEnabled()
    finally:
        mw.deleteLater()


def test_preview_never_stages_or_installs_on_exit(monkeypatch, preview_candidate, tmp_path):
    controller = SimpleNamespace(
        _latest_update_candidate=None, _latest_preview_candidate=preview_candidate,
        _closed=False, _update_install_busy=False, _update_check_busy=False,
        _auto_staging_version="", _applied_update_on_exit=False, _silent_updates_enabled=lambda: True,
        _staged_app_update=None, app_updater=Mock(), main_window=Mock(),
    )
    thread = Mock()
    monkeypatch.setattr("wuxian_lyric.app.threading.Thread", thread)
    WuxianApplication._stage_app_update_if_enabled(controller)
    # A mislabeled channel or stale staged entry must not bypass the manual-only rule.
    controller._latest_update_candidate = preview_candidate
    WuxianApplication._stage_app_update_if_enabled(controller)
    WuxianApplication._refresh_update_banner(controller)
    assert controller.main_window.set_app_update_banner_state.call_args.args[0] is None
    controller._staged_app_update = (tmp_path / "preview.exe", preview_candidate)
    WuxianApplication._apply_staged_on_exit(controller)
    thread.assert_not_called()
    controller.app_updater.download_update.assert_not_called()
    controller.app_updater.apply_update.assert_not_called()
