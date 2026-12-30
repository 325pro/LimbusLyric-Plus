"""Comprehensive unit & integration tests for Web Companion Bridge, metadata cleaning, arbitration, and exports."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
import requests

from wuxian_lyric.config import ConfigManager, normalize_player_and_mode_settings
from wuxian_lyric.core.web_bridge import (
    WebCompanionBridge,
    clean_web_track_metadata,
    export_web_extension,
    export_web_userscript,
    resolve_web_companion_dir,
)
from wuxian_lyric.platform.base import session_matches_player_filter
from wuxian_lyric.platform.linux_mpris import parse_mpris_metadata

_HEADERS = {
    "Content-Type": "application/json",
    "X-Wuxian-Web-Bridge": "wuxian-web-v1",
}


def _url(bridge: WebCompanionBridge, action: str) -> str:
    return f"http://127.0.0.1:{bridge.port}/api/web/{action}"


class TestCleanWebTrackMetadata:
    def test_netease_web_dirty_title_and_domain_artist(self):
        title, artist, album = clean_web_track_metadata(
            "晴天 - 周杰伦 - 单曲 - 网易云音乐",
            "music.163.com",
            "music.163.com",
            site="netease",
            page_url="https://music.163.com/#/song?id=186016",
        )
        assert title == "晴天"
        assert artist == "周杰伦"
        assert album == ""

    def test_qq_music_long_suffix(self):
        title, artist, album = clean_web_track_metadata(
            "七里香 - 周杰伦 - QQ音乐-千万正版音乐海量无损曲库新歌热歌天天畅听的高品质音乐平台",
            "y.qq.com",
        )
        assert title == "七里香"
        assert artist == "周杰伦"
        assert album == ""

    def test_bilibili_video_brackets_and_tags(self):
        title, artist, _ = clean_web_track_metadata(
            "【官方MV】周杰伦《夜曲》【4K】【Hi-Res】_哔哩哔哩_bilibili",
            "",
            site="bilibili",
        )
        assert title == "夜曲"
        assert artist == "周杰伦"

        title2, artist2, _ = clean_web_track_metadata(
            "我 们 是 不 死 族 ！！【植物大战僵尸/高燃手书】_哔哩哔哩_bilibili",
            "",
            site="bilibili",
        )
        assert title2 == "我们是不死族 ！！"
        assert artist2 == ""

        title3, artist3, _ = clean_web_track_metadata("【周杰伦】晴天", "", site="bilibili")
        assert title3 == "晴天"
        assert artist3 == "周杰伦"

        title4, artist4, _ = clean_web_track_metadata("发现《異常なし》", "", site="bilibili")
        assert title4 == "異常なし"
        assert artist4 == ""

        title5, artist5, _ = clean_web_track_metadata("发现音乐《晴天》", "发现", site="bilibili")
        assert title5 == "晴天"
        assert artist5 == ""

    def test_youtube_official_video_artist_dash_title(self):
        title, artist, _ = clean_web_track_metadata(
            "YOASOBI - アイドル (Official Music Video) - YouTube",
            "YouTube",
            site="youtube",
        )
        assert title == "アイドル"
        assert artist == "YOASOBI"

    def test_spotify_song_by_suffix(self):
        title, artist, _ = clean_web_track_metadata(
            "Blinding Lights - song and lyrics by The Weeknd | Spotify",
            "open.spotify.com",
            site="spotify",
        )
        assert title == "Blinding Lights"
        assert artist == "The Weeknd"

    def test_qishui_migu_bandcamp_cleaning(self):
        title, artist, _ = clean_web_track_metadata("孤勇者 - 陈奕迅 - 汽水音乐", "music.douyin.com")
        assert title == "孤勇者"
        assert artist == "陈奕迅"

        title2, artist2, _ = clean_web_track_metadata("稻香 - 周杰伦 - 咪咕音乐", "music.migu.cn")
        assert title2 == "稻香"
        assert artist2 == "周杰伦"

    def test_never_strips_title_to_empty(self):
        title, artist, _ = clean_web_track_metadata("[Lyrics]", "Chrome")
        assert title == "[Lyrics]"
        assert artist == ""

    def test_linux_mpris_browser_session_cleans_metadata(self):
        snap = parse_mpris_metadata(
            "org.mpris.MediaPlayer2.chromium.instance1234",
            {
                "PlaybackStatus": "Playing",
                "Position": 12_000_000,
                "Metadata": {
                    "xesam:title": "晴天 - 周杰伦 - 单曲 - 网易云音乐",
                    "xesam:artist": ["music.163.com"],
                    "xesam:album": "网易云音乐",
                    "mpris:length": 269_000_000,
                    "xesam:url": "https://music.163.com/#/song?id=186016",
                },
            },
            identity="Chromium",
        )
        assert snap.track.title == "晴天"
        assert snap.track.artist == "周杰伦"
        assert snap.track.album == ""


class TestWebCompanionBridgeProtocol:
    @pytest.fixture
    def bridge(self):
        b = WebCompanionBridge(port=0, ttl_seconds=0.8)
        b.start()
        try:
            yield b
        finally:
            b.close()

    def test_ping_and_status(self, bridge: WebCompanionBridge):
        r = requests.get(_url(bridge, "ping"), timeout=2)
        assert r.status_code == 200
        data = r.json()
        assert data["ok"] is True
        assert data["protocol"] == "wuxian-web-v1"
        assert data["port"] == bridge.port

        # Missing custom header must be rejected on status
        r_no_hdr = requests.get(_url(bridge, "status"), timeout=2)
        assert r_no_hdr.status_code == 403

        r_st = requests.get(_url(bridge, "status"), headers={"X-Wuxian-Web-Bridge": "wuxian-web-v1"}, timeout=2)
        assert r_st.status_code == 200
        st = r_st.json()
        assert st["listening"] is True
        assert st["connected"] is False
        assert st["blocked_by_lock"] is False

        bridge.set_lock_state(True, "splayer")
        r_locked = requests.get(_url(bridge, "status"), headers={"X-Wuxian-Web-Bridge": "wuxian-web-v1"}, timeout=2)
        assert r_locked.json()["blocked_by_lock"] is True
        assert r_locked.json()["selected_player"] == "splayer"
        bridge.set_lock_state(False, "web_bridge")

    def test_cors_pna_and_lan_origin_security(self, bridge: WebCompanionBridge):
        for origin in (
            "https://music.163.com",
            "chrome-extension://abcdefghijklmnop",
            "moz-extension://12345678-1234-1234-1234-123456789abc",
            "http://192.168.1.50:4533",
            "http://10.0.0.8:8096",
            "http://172.16.5.2:4533",
            "http://nas.local:4533",
        ):
            r = requests.options(
                _url(bridge, "state"),
                headers={"Origin": origin, "Access-Control-Request-Method": "POST"},
                timeout=2,
            )
            assert r.status_code == 204, f"Origin rejected unexpectedly: {origin}"
            assert r.headers.get("Access-Control-Allow-Origin") == origin
            assert r.headers.get("Access-Control-Allow-Private-Network") == "true"

        # Untrusted public plain-HTTP origins and null origin must be rejected
        for bad_origin in ("http://evil.example.com", "http://172.32.0.1:8080", "null", "file://"):
            r = requests.options(
                _url(bridge, "state"),
                headers={"Origin": bad_origin, "Access-Control-Request-Method": "POST"},
                timeout=2,
            )
            assert r.status_code == 403, f"Bad origin should be rejected: {bad_origin}"

    def test_oversized_and_bad_content_type_rejected(self, bridge: WebCompanionBridge):
        r_type = requests.post(
            _url(bridge, "state"),
            headers={"Content-Type": "text/plain", "X-Wuxian-Web-Bridge": "wuxian-web-v1"},
            data="not json",
            timeout=2,
        )
        assert r_type.status_code == 415

        big_payload = json.dumps({"tab_id": "a" * 32, "title": "x" * (300 * 1024)})
        r_big = requests.post(_url(bridge, "state"), headers=_HEADERS, data=big_payload.encode(), timeout=2)
        assert r_big.status_code == 413

    def test_multi_tab_arbitration_commands_close_and_ttl(self, bridge: WebCompanionBridge):
        tab_a = "a" * 32
        tab_b = "b" * 32

        r1 = requests.post(
            _url(bridge, "state"),
            headers=_HEADERS,
            json={
                "tab_id": tab_a,
                "site": "netease",
                "title": "晴天 - 周杰伦 - 单曲 - 网易云音乐",
                "artist": "music.163.com",
                "duration_ms": 269000,
                "position_ms": 42000,
                "is_playing": False,
                "cover_url": "https://p1.music.126.net/demo.jpg",
            },
            timeout=2,
        )
        assert r1.status_code == 200
        snap = bridge.poll_snapshot()
        assert snap is not None
        assert snap.track.title == "晴天"
        assert snap.track.artist == "周杰伦"
        assert snap.track.source_platform == "netease"
        assert snap.source_backend == "web_bridge"

        # Playing tab B must beat paused tab A
        r2 = requests.post(
            _url(bridge, "state"),
            headers=_HEADERS,
            json={
                "tab_id": tab_b,
                "site": "spotify",
                "title": "Nightcall",
                "artist": "Kavinsky",
                "duration_ms": 258000,
                "position_ms": 15000,
                "is_playing": True,
            },
            timeout=2,
        )
        assert r2.status_code == 200
        snap2 = bridge.poll_snapshot()
        assert snap2 is not None
        assert snap2.track.title == "Nightcall"
        assert snap2.is_playing is True

        # Queue reverse playback commands -> delivered to active tab B on next heartbeat
        assert bridge.send_command("toggle") is True
        assert bridge.send_command("next") is True
        r3 = requests.post(
            _url(bridge, "state"),
            headers=_HEADERS,
            json={
                "tab_id": tab_b,
                "site": "spotify",
                "title": "Nightcall",
                "artist": "Kavinsky",
                "duration_ms": 258000,
                "position_ms": 15500,
                "is_playing": True,
            },
            timeout=2,
        )
        assert r3.json()["commands"] == ["play_pause", "next"]

        # Closing tab B falls back cleanly to tab A
        r_close = requests.post(_url(bridge, "close"), headers=_HEADERS, json={"tab_id": tab_b}, timeout=2)
        assert r_close.status_code == 200
        snap3 = bridge.poll_snapshot()
        assert snap3 is not None
        assert snap3.track.title == "晴天"

        # After TTL expires with no heartbeat, snapshot clears
        time.sleep(0.95)
        assert bridge.poll_snapshot() is None
        assert bridge.send_command("play") is False


class TestConfigFilterAndCompanionExports:
    def test_config_and_filter_support_web_bridge(self, tmp_path: Path):
        cfg = ConfigManager(tmp_path / "settings.json")
        assert cfg.get("web_bridge", "enabled") is True
        assert cfg.get("web_bridge", "port") == 14569

        norm = normalize_player_and_mode_settings(
            {"selected_player": "web_bridge", "mode_preference": "super"},
            changed_key="selected_player",
        )
        assert norm["selected_player"] == "web_bridge"
        assert norm["mode_preference"] == "normal"

        assert session_matches_player_filter("web_bridge", identifier="cloudmusic.exe", friendly_name="网易云音乐") is False

    def test_companion_bundle_and_exports_valid(self, tmp_path: Path):
        comp_dir = resolve_web_companion_dir()
        assert (comp_dir / "wuxian-web-bridge.user.js").is_file()
        assert (comp_dir / "browser-extension" / "manifest.json").is_file()

        # Verify default manifest.json is clean Chromium MV3 (no background.scripts error!)
        manifest = json.loads((comp_dir / "browser-extension" / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["manifest_version"] == 3
        assert manifest["background"] == {"service_worker": "background.js"}
        assert "activeTab" in manifest["permissions"]
        assert "scripting" in manifest["permissions"]
        assert "*://www.youtube.com/*" in manifest["content_scripts"][0]["matches"]
        assert "*://www.bilibili.com/*" in manifest["content_scripts"][0]["matches"]

        # Verify userscript export
        us_out = export_web_userscript(tmp_path / "exports")
        assert us_out.is_file()
        us_text = us_out.read_text(encoding="utf-8")
        assert "@run-at       document-start" in us_text
        assert "AbortSignal.timeout" not in us_text
        assert "GM.xmlHttpRequest" in us_text

        # Verify extension export generates Chromium manifest.json + Firefox manifest.firefox.json + page_probe.js
        ext_out = export_web_extension(tmp_path / "ext_export")
        assert (ext_out / "manifest.json").is_file()
        assert (ext_out / "manifest.firefox.json").is_file()
        assert (ext_out / "background.js").is_file()
        assert (ext_out / "content.js").is_file()
        assert (ext_out / "page_probe.js").is_file()
        assert (ext_out / "icons" / "icon128.png").is_file()
        assert any("page_probe.js" in r.get("resources", []) for r in manifest.get("web_accessible_resources", []))
        ff_manifest = json.loads((ext_out / "manifest.firefox.json").read_text(encoding="utf-8"))
        assert ff_manifest["background"] == {"scripts": ["background.js"]}
        assert ff_manifest["browser_specific_settings"]["gecko"]["id"] == "web-companion@wuxianlyric.aiwuxian.cc"
        assert "AbortSignal.timeout" not in (ext_out / "background.js").read_text(encoding="utf-8")
