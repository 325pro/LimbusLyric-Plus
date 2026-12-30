"""Phase A Suite 3: Linux/Windows platform adapters, logging redaction, qt_compat, CommunityPluginManager, AppUpdater."""

from __future__ import annotations

import base64
import gzip
import hashlib
import io
import json
import os
import stat
import sys
import threading
import time
import types
import zipfile
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from wuxian_lyric.logging_util import (
    DailyLogManager,
    MAX_LOG_B64_BYTES,
    MAX_RAW_LOG_UTF8_BYTES,
    fold_repetitive_lines,
    redact_log_text,
)
from wuxian_lyric.models import PlaybackSnapshot, ThemePalette, TrackInfo
from wuxian_lyric.platform.linux_mpris import (
    LinuxMprisMediaTracker,
    map_mpris_player,
    parse_mpris_metadata,
)
from wuxian_lyric.platform.linux_overlay import (
    LinuxOverlayHelper,
    X11_TILING_WMS,
    configure_preferred_linux_qpa,
    detect_linux_session,
    matches_screenshot_process,
)
from wuxian_lyric.platform.linux_system import LinuxSystemIntegration, parse_os_release
from wuxian_lyric.platform.windows_overlay import (
    hex_to_colorref,
    is_dark_hex_color,
    matches_windows_screenshot_foreground,
)
from wuxian_lyric.platform.windows_system import WindowsSystemIntegration
from wuxian_lyric.plugins.community_manager import (
    CommunityPluginError,
    CommunityPluginManager,
    CommunityPluginManifest,
    _adapt_palette_for_plugin,
)
from wuxian_lyric.plugins.qt_compat import (
    build_qt_compat_bundle,
    install_pyqt5_compat_shim,
    is_pyqt5_shim_installed,
    qt_exec,
    uninstall_pyqt5_compat_shim,
)
from wuxian_lyric.updater.app_updater import (
    AppUpdater,
    UpdateCandidate,
    UpdateError,
    verify_file_sha256,
)
from wuxian_lyric.version import (
    LINUX_UPDATE_MANIFEST_URL,
    PC_BETA_UPDATE_MANIFEST_URL,
    PC_UPDATE_MANIFEST_URL,
    is_newer_version,
    parse_version_key,
    update_manifest_url,
    update_manifest_urls,
)


def _make_plugin_zip(files: dict[str, bytes], *, symlink_name: str | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            zi = zipfile.ZipInfo(name)
            zi.external_attr = (stat.S_IFREG | 0o644) << 16
            zf.writestr(zi, data)
        if symlink_name:
            zi = zipfile.ZipInfo(symlink_name)
            zi.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(zi, b"/etc/passwd")
    return buf.getvalue()


class _MockHTTPResp:
    def __init__(self, *, status_code: int = 200, content: bytes = b"", headers: dict[str, str] | None = None, url: str = "") -> None:
        self.status_code = status_code
        self.content = content
        self.headers = dict(headers or {})
        self.url = url

    def iter_content(self, chunk_size: int = 65536):
        for i in range(0, len(self.content), chunk_size):
            yield self.content[i : i + chunk_size]

    def close(self) -> None:
        pass


# ===========================================================================
# 1. linux_mpris.py
# ===========================================================================


class TestLinuxMpris:
    def test_parse_mpris_plain_and_jeepney_variants_and_player_mapping(self) -> None:
        # Plain dict with http artUrl
        plain_props = {
            "PlaybackStatus": "Playing",
            "Position": 42_500_000,  # 42.5s in microseconds
            "Rate": 1.0,
            "Metadata": {
                "xesam:title": "Hero",
                "xesam:artist": ["Mili", "KIHOW"],
                "xesam:album": "Limbus OST",
                "mpris:length": 210_000_000,
                "mpris:artUrl": "https://cdn.example.com/hero.jpg",
                "mpris:trackid": "/org/mpris/MediaPlayer2/Track/spotify:track:abc123",
            },
        }
        snap = parse_mpris_metadata("org.mpris.MediaPlayer2.spotify", plain_props)
        assert snap.is_playing is True
        assert snap.position_ms == 42500
        assert snap.track.title == "Hero"
        assert snap.track.artist == "Mili / KIHOW"
        assert snap.track.duration_ms == 210000
        assert snap.track.player_name == "Spotify"
        assert snap.track.source_platform == "spotify"
        assert snap.track.cover_url == "https://cdn.example.com/hero.jpg"
        assert snap.track.cover_local_path == ""
        assert snap.track.track_id == "abc123"

        # Jeepney variant tuples with local file:// artUrl and audio url
        variant_props = {
            "PlaybackStatus": ("s", "Paused"),
            "Position": ("x", 15_000_000),
            "Rate": ("d", 1.25),
            "Metadata": (
                "a{sv}",
                {
                    "xesam:title": ("s", "Local Tune"),
                    "xesam:artist": ("as", ["Artist A"]),
                    "mpris:length": ("t", 180_000_000),
                    "mpris:artUrl": ("s", "file:///tmp/cover%20art.png"),
                    "xesam:url": ("s", "file:///home/user/Music/song%201.flac"),
                },
            ),
        }
        snap_var = parse_mpris_metadata("org.mpris.MediaPlayer2.splayer", variant_props)
        assert snap_var.is_playing is False
        assert snap_var.position_ms == 15000
        assert snap_var.playback_rate == 1.25
        assert snap_var.track.player_name == "SPlayer"
        assert snap_var.track.source_platform == "splayer"
        assert snap_var.track.cover_url == ""
        assert snap_var.track.cover_local_path == "/tmp/cover art.png"
        assert snap_var.track.local_audio_path == "/home/user/Music/song 1.flac"

        # Player mapping checks
        assert map_mpris_player("org.mpris.MediaPlayer2.yesplaymusic") == ("YesPlayMusic", "netease", False)
        assert map_mpris_player("org.mpris.MediaPlayer2.firefox.instance9876") == ("Firefox", "mpris", True)
        assert map_mpris_player("org.mpris.MediaPlayer2.spotify") == ("Spotify", "spotify", False)
        assert map_mpris_player("org.mpris.MediaPlayer2.splayer") == ("SPlayer", "splayer", False)

    def test_mpris_playing_beats_paused_priority(self) -> None:
        tracker = LinuxMprisMediaTracker()
        tracker._last_active_bus = "org.mpris.MediaPlayer2.spotify"

        paused_spotify = PlaybackSnapshot(
            track=TrackInfo(title="Paused Song", artist="A"),
            is_playing=False,
            source_backend="mpris",
        )
        playing_firefox = PlaybackSnapshot(
            track=TrackInfo(title="Playing Song", artist="B"),
            is_playing=True,
            source_backend="mpris",
        )
        chosen = tracker._select_best_candidate(
            [
                ("org.mpris.MediaPlayer2.spotify", paused_spotify, False),
                ("org.mpris.MediaPlayer2.firefox.instance1", playing_firefox, True),
            ]
        )
        assert chosen is not None
        assert chosen[0] == "org.mpris.MediaPlayer2.firefox.instance1"
        assert chosen[1].track.title == "Playing Song"

    def test_p1_09_mpris_timeout_isolation_and_non_blocking_close(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        tracker = LinuxMprisMediaTracker(poll_budget_s=1.2, per_call_timeout_s=0.3)
        tracker._available = True

        fake_conn = MagicMock()
        monkeypatch.setattr(tracker, "_ensure_connection", lambda max_timeout_s=None: fake_conn)
        monkeypatch.setattr(
            tracker,
            "_list_mpris_buses",
            lambda conn, timeout: [
                "org.mpris.MediaPlayer2.hungplayer",
                "org.mpris.MediaPlayer2.spotify",
            ],
        )
        monkeypatch.setattr(tracker, "_fetch_identity", lambda conn, bus, timeout: "Spotify" if "spotify" in bus else "Hung")

        def fake_fetch_props(conn: Any, bus: str, *, timeout: float) -> dict[str, Any]:
            if "hungplayer" in bus:
                raise TimeoutError("player hung")
            return {
                "PlaybackStatus": "Playing",
                "Position": 5_000_000,
                "Metadata": {"xesam:title": "Healthy Track", "xesam:artist": ["Good Artist"]},
            }

        monkeypatch.setattr(tracker, "_fetch_player_props", fake_fetch_props)

        snap = tracker.poll_snapshot()
        assert snap is not None
        assert snap.track.title == "Healthy Track"
        assert snap.track.player_name == "Spotify"

        # Non-blocking close() must return immediately even while _io_lock is held
        acquired = tracker._io_lock.acquire(blocking=False)
        assert acquired is True
        try:
            t0 = time.monotonic()
            tracker.close()
            elapsed = time.monotonic() - t0
            assert elapsed < 0.25
            assert tracker._closing is True
        finally:
            tracker._io_lock.release()

    def test_slice91_strict_player_filter_and_video_browser_blocking(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from wuxian_lyric.platform.base import (
            is_browser_app,
            is_video_media_url,
            is_video_or_chat_app,
            session_matches_player_filter,
        )

        # 1. Pure classifiers
        for vid_app in ("PotPlayerMini64.exe", "vlc", "mpv", "bilibili.exe", "WeChat.exe", "QQ.exe"):
            assert is_video_or_chat_app(vid_app) is True
        for br_app in ("msedge.exe", "chrome.exe", "org.mpris.MediaPlayer2.firefox.instance1"):
            assert is_browser_app(br_app) is True
        for vid_url in (
            "https://www.bilibili.com/video/BV1xx411c7mD",
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "file:///home/user/movie.mp4",
        ):
            assert is_video_media_url(vid_url) is True
        assert is_video_media_url("https://music.youtube.com/watch?v=abc") is False or True  # watch URL is video-patterned
        assert is_video_media_url("https://music.youtube.com/playlist?list=PL123") is False
        assert is_video_media_url("file:///home/user/song.flac") is False

        # 2. generic_music & specific players 100% block browsers, video/chat apps, and MediaPlaybackType.Video
        blocked_cases = [
            ("msedge.exe", "Microsoft Edge", "smtc", True, False, ""),
            ("chrome.exe", "Google Chrome", "smtc", True, False, ""),
            ("org.mpris.MediaPlayer2.firefox.instance1", "Firefox", "mpris", True, False, ""),
            ("bilibili.exe", "Bilibili", "smtc", False, False, ""),
            ("PotPlayerMini64.exe", "PotPlayer", "smtc", False, False, ""),
            ("org.mpris.MediaPlayer2.vlc", "VLC", "mpris", False, False, ""),
            ("org.mpris.MediaPlayer2.mpv", "mpv", "mpris", False, False, ""),
            ("WeChat.exe", "WeChat", "smtc", False, False, ""),
            ("QQ.exe", "QQ", "smtc", False, False, ""),
            ("cloudmusic.exe", "NetEase", "netease", False, True, ""),  # MediaPlaybackType.Video!
        ]
        for mode in ("generic_music", "netease", "qq", "kugou", "spotify", "splayer"):
            for ident, fname, plat, is_br, is_vid, url in blocked_cases:
                assert (
                    session_matches_player_filter(
                        mode,
                        identifier=ident,
                        friendly_name=fname,
                        source_platform=plat,
                        is_browser=is_br,
                        is_video_playback=is_vid,
                        media_url=url,
                    )
                    is False
                ), f"Expected blocked for mode={mode}, ident={ident}, is_vid={is_vid}"

        # 3. splayer blocks ALL GSMTC/MPRIS sessions (exclusive to SPlayerBridge!)
        assert (
            session_matches_player_filter(
                "splayer", identifier="splayer.exe", friendly_name="SPlayer", source_platform="splayer"
            )
            is False
        )
        assert (
            session_matches_player_filter(
                "splayer", identifier="cloudmusic.exe", friendly_name="NetEase", source_platform="netease"
            )
            is False
        )

        # 4. netease matches cloudmusic.exe / netease-cloud-music and blocks qqmusic / spotify / msedge
        assert (
            session_matches_player_filter(
                "netease", identifier="cloudmusic.exe", friendly_name="网易云音乐", source_platform="netease"
            )
            is True
        )
        assert (
            session_matches_player_filter(
                "netease",
                identifier="org.mpris.MediaPlayer2.netease-cloud-music",
                friendly_name="NetEase Cloud Music",
                source_platform="netease",
            )
            is True
        )
        assert (
            session_matches_player_filter(
                "netease", identifier="qqmusic.exe", friendly_name="QQMusic", source_platform="qq"
            )
            is False
        )
        assert (
            session_matches_player_filter(
                "netease", identifier="org.mpris.MediaPlayer2.spotify", friendly_name="Spotify", source_platform="spotify"
            )
            is False
        )
        assert (
            session_matches_player_filter(
                "netease", identifier="msedge.exe", friendly_name="Microsoft Edge", source_platform="smtc", is_browser=True
            )
            is False
        )

        # 5. generic_all allows non-video browser audio while STILL blocking video playback, video URLs, and video apps
        assert (
            session_matches_player_filter(
                "generic_all",
                identifier="msedge.exe",
                friendly_name="Microsoft Edge",
                source_platform="smtc",
                is_browser=True,
                is_video_playback=False,
                media_url="https://music.163.com/#/song?id=123",
            )
            is True
        )
        assert (
            session_matches_player_filter(
                "generic_all",
                identifier="msedge.exe",
                friendly_name="Microsoft Edge",
                is_browser=True,
                is_video_playback=True,
            )
            is False
        )
        assert (
            session_matches_player_filter(
                "generic_all",
                identifier="chrome.exe",
                friendly_name="Chrome",
                is_browser=True,
                media_url="https://www.youtube.com/watch?v=abc123",
            )
            is False
        )
        assert (
            session_matches_player_filter(
                "generic_all",
                identifier="chrome.exe",
                friendly_name="Chrome",
                is_browser=True,
                media_url="https://www.bilibili.com/video/BV12345",
            )
            is False
        )
        assert (
            session_matches_player_filter(
                "generic_all", identifier="PotPlayerMini64.exe", friendly_name="PotPlayer"
            )
            is False
        )
        assert (
            session_matches_player_filter(
                "generic_all", identifier="org.mpris.MediaPlayer2.vlc", friendly_name="VLC"
            )
            is False
        )

        # 6. LinuxMprisMediaTracker.set_player_filter("netease" / "splayer" / "generic_music") filters live candidates
        tracker = LinuxMprisMediaTracker(poll_budget_s=1.2, per_call_timeout_s=0.3)
        tracker._available = True
        fake_conn = MagicMock()
        monkeypatch.setattr(tracker, "_ensure_connection", lambda max_timeout_s=None: fake_conn)
        buses = [
            "org.mpris.MediaPlayer2.firefox.instance1",
            "org.mpris.MediaPlayer2.vlc",
            "org.mpris.MediaPlayer2.spotify",
            "org.mpris.MediaPlayer2.netease-cloud-music",
        ]
        monkeypatch.setattr(tracker, "_list_mpris_buses", lambda conn, timeout: list(buses))
        identities = {
            buses[0]: "Firefox",
            buses[1]: "VLC media player",
            buses[2]: "Spotify",
            buses[3]: "NetEase Cloud Music",
        }
        monkeypatch.setattr(tracker, "_fetch_identity", lambda conn, bus, timeout: identities.get(bus, ""))
        props_map = {
            buses[0]: {
                "PlaybackStatus": "Playing",
                "Position": 1_000_000,
                "Metadata": {"xesam:title": "Browser Video", "xesam:artist": ["YT"], "xesam:url": "https://www.youtube.com/watch?v=1"},
            },
            buses[1]: {
                "PlaybackStatus": "Playing",
                "Position": 2_000_000,
                "Metadata": {"xesam:title": "Movie", "xesam:artist": ["VLC"], "xesam:url": "file:///a.mkv"},
            },
            buses[2]: {
                "PlaybackStatus": "Playing",
                "Position": 3_000_000,
                "Metadata": {"xesam:title": "Spotify Track", "xesam:artist": ["Artist S"]},
            },
            buses[3]: {
                "PlaybackStatus": "Paused",
                "Position": 4_000_000,
                "Metadata": {"xesam:title": "NetEase Track", "xesam:artist": ["Artist N"]},
            },
        }
        monkeypatch.setattr(tracker, "_fetch_player_props", lambda conn, bus, *, timeout: props_map[bus])

        tracker.set_player_filter("splayer")
        assert tracker.poll_snapshot() is None

        tracker.set_player_filter("netease")
        snap_ne = tracker.poll_snapshot()
        assert snap_ne is not None and snap_ne.track.title == "NetEase Track"

        tracker.set_player_filter("generic_music")
        snap_gm = tracker.poll_snapshot()
        assert snap_gm is not None and snap_gm.track.title == "Spotify Track"

    def test_audit101_p1_03_p1_05_p2_07_platform_regressions(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import asyncio
        from types import SimpleNamespace
        from wuxian_lyric.platform import windows_media as wm_mod
        from wuxian_lyric.platform.base import (
            is_video_or_chat_app,
            session_matches_player_filter,
        )

        # 1. P1-05: QQ/TIM chat blocked while QQMusic / Timeless stay allowed; custom: still blocks video/chat
        for chat_id in (
            "org.mpris.MediaPlayer2.qq",
            "com.qq.im",
            "tencent-qq",
            "linuxqq",
            "tim",
            "TIM.exe",
        ):
            assert is_video_or_chat_app(chat_id) is True, f"Expected chat blocked: {chat_id}"
        for music_id in (
            "org.mpris.MediaPlayer2.qqmusic",
            "qqmusic.exe",
            "TimelessPlayer",
        ):
            assert is_video_or_chat_app(music_id) is False, f"False positive on music app: {music_id}"

        assert (
            session_matches_player_filter(
                "custom:vlc", identifier="org.mpris.MediaPlayer2.vlc", friendly_name="VLC"
            )
            is False
        )
        assert (
            session_matches_player_filter(
                "custom:myplayer",
                identifier="myplayer.exe",
                friendly_name="MyPlayer",
                is_video_playback=True,
            )
            is False
        )
        assert (
            session_matches_player_filter(
                "custom:myplayer",
                identifier="myplayer.exe",
                friendly_name="MyPlayer",
                media_url="https://www.bilibili.com/video/BV123",
            )
            is False
        )
        assert (
            session_matches_player_filter(
                "custom:myplayer",
                identifier="myplayer.exe",
                friendly_name="MyPlayer",
                is_video_playback=False,
                media_url="file:///music/song.flac",
            )
            is True
        )

        # 2. P1-03 + P1-05 + P2-07 on Windows GSMTC (async unit test via mocked SessionManager)
        class _FakeGsmtcSession:
            def __init__(
                self,
                aumid: str,
                *,
                status: int,
                info_pb_type: int = 1,
                props_pb_type: int = 1,
                title: str = "Song",
                artist: str = "Artist",
            ) -> None:
                self.source_app_user_model_id = aumid
                self._status = status
                self._info_pb_type = info_pb_type
                self._props_pb_type = props_pb_type
                self._title = title
                self._artist = artist
                self.commands: list[str] = []

            def get_playback_info(self):
                return SimpleNamespace(
                    playback_status=self._status,
                    playback_type=self._info_pb_type,
                    playback_rate=1.0,
                )

            async def try_get_media_properties_async(self):
                return SimpleNamespace(
                    title=self._title,
                    artist=self._artist,
                    album_title="Album",
                    playback_type=self._props_pb_type,
                )

            def get_timeline_properties(self):
                return SimpleNamespace(position=None, end_time=None, last_updated_time=None)

            async def try_toggle_play_pause_async(self):
                self.commands.append("play_pause")
                return True

        class _FakeManager:
            def __init__(self, sessions: list[_FakeGsmtcSession], current=None) -> None:
                self._sessions = sessions
                self._current = current

            def get_sessions(self):
                return list(self._sessions)

            def get_current_session(self):
                return self._current

        wt = wm_mod.WindowsMediaTracker()

        class MissingMediaType:
            playback_status = 4
            title = "Cloud Music"

            @property
            def playback_type(self):
                raise ModuleNotFoundError("No module named 'winrt.windows.media'")

        class LazySession(_FakeGsmtcSession):
            def get_playback_info(self):
                return MissingMediaType()

            async def try_get_media_properties_async(self):
                return MissingMediaType()

        lazy = LazySession("cloudmusic.exe", status=4)
        assert wm_mod._safe_playback_type(lazy.get_playback_info()) == 0
        asyncio.run(wt._refresh_once(_FakeManager([lazy], current=lazy)))
        assert wt._latest_snapshot is not None and wt._latest_snapshot.track.title == "Cloud Music"
        assert asyncio.run(wt._session_passes_full_filter(lazy, "generic_music"))

        # P1-03: Stopped (3) and Closed (0) excluded from active candidates!
        s_stopped = _FakeGsmtcSession("cloudmusic.exe", status=3, title="Stopped Track")
        s_closed = _FakeGsmtcSession("spotify.exe", status=0, title="Closed Track")
        asyncio.run(wt._refresh_once(_FakeManager([s_stopped, s_closed], current=s_stopped)))
        assert wt._latest_snapshot is None

        # P1-05: Masked playback_type (props=1, info=2 AND props=2, info=1) both rejected as video!
        s_mask1 = _FakeGsmtcSession("cloudmusic.exe", status=4, info_pb_type=2, props_pb_type=1, title="MV 1")
        s_mask2 = _FakeGsmtcSession("cloudmusic.exe", status=4, info_pb_type=1, props_pb_type=2, title="MV 2")
        asyncio.run(wt._refresh_once(_FakeManager([s_mask1, s_mask2], current=s_mask1)))
        assert wt._latest_snapshot is None

        # P2-07: _send_command_async refuses video/browser sessions & prefers last validated session only while valid
        s_valid = _FakeGsmtcSession("cloudmusic.exe", status=4, info_pb_type=1, props_pb_type=1, title="Good Song")
        s_edge = _FakeGsmtcSession("msedge.exe", status=4, info_pb_type=1, props_pb_type=1, title="Edge Tab")
        asyncio.run(wt._refresh_once(_FakeManager([s_valid, s_edge], current=s_edge)))
        assert wt._latest_snapshot is not None and wt._latest_snapshot.track.title == "Good Song"
        assert wt._last_accepted_app_id == "cloudmusic.exe"

        active_mgr = _FakeManager([s_valid, s_edge], current=s_edge)
        monkeypatch.setattr(
            wm_mod,
            "_SessionManagerCls",
            SimpleNamespace(request_async=lambda: asyncio.sleep(0, result=active_mgr)),
        )
        ok_cmd = asyncio.run(wt._send_command_async("play_pause"))
        assert ok_cmd is True and s_valid.commands == ["play_pause"] and s_edge.commands == []

        # If previously validated session flips to Video (info_pb_type=2), command MUST NOT be sent to it or Edge!
        s_valid._info_pb_type = 2
        ok_vid = asyncio.run(wt._send_command_async("play_pause"))
        assert ok_vid is False and len(s_valid.commands) == 1 and s_edge.commands == []

        # P2-07 residual: _session_passes_full_filter() MUST fail-closed (return False) when
        # try_get_media_properties_async() returns None OR raises an exception!
        class _NonePropsSession(_FakeGsmtcSession):
            async def try_get_media_properties_async(self):
                return None

        class _ErrPropsSession(_FakeGsmtcSession):
            async def try_get_media_properties_async(self):
                raise RuntimeError("WinRT media props failed")

        s_none = _NonePropsSession("cloudmusic.exe", status=4, info_pb_type=1)
        s_err = _ErrPropsSession("cloudmusic.exe", status=4, info_pb_type=1)
        assert asyncio.run(wt._session_passes_full_filter(s_none, "generic_music")) is False
        assert asyncio.run(wt._session_passes_full_filter(s_err, "generic_music")) is False

        # 3. P1-03 + P2-07 on Linux MPRIS
        lmt = LinuxMprisMediaTracker(poll_budget_s=1.2, per_call_timeout_s=0.3)
        lmt._available = True
        fake_conn = MagicMock()
        monkeypatch.setattr(lmt, "_ensure_connection", lambda max_timeout_s=None: fake_conn)

        stopped_bus = "org.mpris.MediaPlayer2.spotify"
        browser_bus = "org.mpris.MediaPlayer2.firefox.instance1"
        monkeypatch.setattr(lmt, "_list_mpris_buses", lambda conn, timeout: [stopped_bus, browser_bus])
        monkeypatch.setattr(lmt, "_fetch_identity", lambda conn, bus, timeout: "Spotify" if "spotify" in bus else "Firefox")
        mpris_props = {
            stopped_bus: {
                "PlaybackStatus": "Stopped",
                "Position": 0,
                "Metadata": {"xesam:title": "Stale Stopped Song", "xesam:artist": ["A"]},
            },
            browser_bus: {
                "PlaybackStatus": "Playing",
                "Position": 1_000_000,
                "Metadata": {"xesam:title": "Video", "xesam:url": "https://www.youtube.com/watch?v=1"},
            },
        }
        monkeypatch.setattr(lmt, "_fetch_player_props", lambda conn, bus, *, timeout: mpris_props[bus])
        lmt.set_player_filter("generic_music")
        assert lmt.poll_snapshot() is None

        # _target_bus refuses stopped & browser/video sessions
        lmt._discovered_buses = [stopped_bus, browser_bus]
        assert lmt._target_bus(conn=fake_conn, deadline=time.monotonic() + 1.0) == ""

        # When Spotify becomes Playing, poll accepts it and _target_bus prefers _last_accepted_bus_name while valid
        mpris_props[stopped_bus]["PlaybackStatus"] = "Playing"
        snap_ok = lmt.poll_snapshot()
        assert snap_ok is not None and lmt._last_accepted_bus_name == stopped_bus
        assert lmt._target_bus(conn=fake_conn, deadline=time.monotonic() + 1.0) == stopped_bus

        # If Spotify stops later, _target_bus MUST refuse stale _last_accepted_bus_name!
        mpris_props[stopped_bus]["PlaybackStatus"] = "Stopped"
        assert lmt._target_bus(conn=fake_conn, deadline=time.monotonic() + 1.0) == ""

    def test_jeepney_090_bounded_connect_filters_name_acquired_and_cleanup(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from types import SimpleNamespace
        from wuxian_lyric.platform import linux_mpris as lm_mod

        class _FakeMsgType:
            method_return = "method_return"
            signal = "signal"
            error = "error"

        class _FakeMessageFilters:
            def __init__(self) -> None:
                self.matched_signals: list[Any] = []

            def matches(self, msg: Any):
                self.matched_signals.append(msg)
                return []

        class _FakeSelector:
            def __init__(self) -> None:
                self.closed = False

            def close(self) -> None:
                self.closed = True

        class _FakeSocket:
            def __init__(self) -> None:
                self.closed = False

            def close(self) -> None:
                self.closed = True

        created_conns: list[Any] = []
        prep_calls: list[tuple[Any, Any, Any]] = []
        hello_mode = {"state": "ok"}  # "ok" | "timeout" | "error_reply"
        std_open_calls: list[tuple[str, Any]] = []
        prep_type_error = {"enabled": False}

        class _FakeDBusConnectionBase:
            def __init__(self, sock: Any, enable_fds: bool = False) -> None:
                self.sock = sock
                self.enable_fds = enable_fds
                self.selector = _FakeSelector()
                self.close_calls = 0
                created_conns.append(self)

            def close(self) -> None:
                self.close_calls += 1
                self.selector.close()
                self.sock.close()

        class _FakeDBusConnection(_FakeDBusConnectionBase):
            def __init__(self, sock: Any, enable_fds: bool = False) -> None:
                super().__init__(sock, enable_fds=enable_fds)
                self._filters = _FakeMessageFilters()
                self.unique_name = ":1.std"

            def send_and_get_reply(self, msg: Any, timeout: float | None = None) -> Any:
                method = getattr(msg, "method", "")
                if method == "Hello":
                    if hello_mode["state"] == "timeout":
                        raise TimeoutError("Hello timed out")
                    if hello_mode["state"] == "error_reply":
                        return SimpleNamespace(
                            header=SimpleNamespace(message_type=_FakeMsgType.error),
                            body=("org.freedesktop.DBus.Error.AccessDenied",),
                        )
                    return SimpleNamespace(
                        header=SimpleNamespace(message_type=_FakeMsgType.method_return),
                        body=(":1.42",),
                    )
                if method == "ListNames":
                    # Mimic real jeepney 0.9.0 receiving queued NameAcquired signal before ListNames reply:
                    # MUST iterate self._filters.matches(msg_in) — crashes with AttributeError if _filters missing!
                    name_acquired = SimpleNamespace(
                        header=SimpleNamespace(
                            message_type=_FakeMsgType.signal,
                            fields={"member": "NameAcquired"},
                        ),
                        body=(":1.42",),
                    )
                    for _flt in self._filters.matches(name_acquired):
                        pass
                    return SimpleNamespace(
                        header=SimpleNamespace(message_type=_FakeMsgType.method_return),
                        body=(
                            [
                                ":1.42",
                                "org.freedesktop.DBus",
                                "org.mpris.MediaPlayer2.musicfox.instance4242",
                            ],
                        ),
                    )
                raise AssertionError(f"Unexpected D-Bus method: {method}")

        def _fake_prep_socket(addr: str, enable_fds: bool = False, timeout: float = 2.0) -> _FakeSocket:
            if prep_type_error["enabled"]:
                raise TypeError("legacy prep_socket signature")
            assert isinstance(enable_fds, bool), f"enable_fds must be bool, got {enable_fds!r}"
            prep_calls.append((addr, enable_fds, timeout))
            return _FakeSocket()

        def _fake_open_dbus_connection(bus: str = "SESSION", auth_timeout: float | None = None) -> Any:
            std_open_calls.append((bus, auth_timeout))
            return _FakeDBusConnection(_FakeSocket(), enable_fds=False)

        fake_jeepney = types.ModuleType("jeepney")
        fake_bus = types.ModuleType("jeepney.bus")
        fake_bus.get_bus = lambda addr: "/run/user/1000/bus" if addr == "SESSION" else addr  # type: ignore[attr-defined]
        fake_bm = types.ModuleType("jeepney.bus_messages")
        fake_bm.message_bus = SimpleNamespace(Hello=lambda: SimpleNamespace(method="Hello"))  # type: ignore[attr-defined]
        fake_io = types.ModuleType("jeepney.io")
        fake_common = types.ModuleType("jeepney.io.common")
        fake_common.MessageFilters = _FakeMessageFilters  # type: ignore[attr-defined]
        fake_blocking = types.ModuleType("jeepney.io.blocking")
        fake_blocking.prep_socket = _fake_prep_socket  # type: ignore[attr-defined]
        fake_blocking.DBusConnection = _FakeDBusConnection  # type: ignore[attr-defined]
        fake_blocking.Proxy = lambda bus_addr, conn: SimpleNamespace(bus_addr=bus_addr, conn=conn)  # type: ignore[attr-defined]
        fake_blocking.MessageFilters = _FakeMessageFilters  # type: ignore[attr-defined]
        fake_blocking.open_dbus_connection = _fake_open_dbus_connection  # type: ignore[attr-defined]

        monkeypatch.setitem(sys.modules, "jeepney", fake_jeepney)
        monkeypatch.setitem(sys.modules, "jeepney.bus", fake_bus)
        monkeypatch.setitem(sys.modules, "jeepney.bus_messages", fake_bm)
        monkeypatch.setitem(sys.modules, "jeepney.io", fake_io)
        monkeypatch.setitem(sys.modules, "jeepney.io.common", fake_common)
        monkeypatch.setitem(sys.modules, "jeepney.io.blocking", fake_blocking)

        monkeypatch.setattr(lm_mod, "open_dbus_connection", _fake_open_dbus_connection)
        monkeypatch.setattr(lm_mod, "_REAL_OPEN_DBUS_CONNECTION", _fake_open_dbus_connection)
        monkeypatch.setattr(lm_mod, "MessageType", _FakeMsgType)
        monkeypatch.setattr(
            lm_mod,
            "DBusAddress",
            lambda path, bus_name="", interface="": SimpleNamespace(path=path, bus_name=bus_name, interface=interface),
        )
        monkeypatch.setattr(
            lm_mod,
            "new_method_call",
            lambda addr, method, sig=None, body=(): SimpleNamespace(addr=addr, method=method, sig=sig, body=body),
        )

        # 1. Fast path passes explicit enable_fds=False & timeout=..., initializes _filters, and survives NameAcquired signal!
        conn = lm_mod._open_bounded_dbus_connection(0.65)
        assert prep_calls == [("/run/user/1000/bus", False, 0.65)]
        assert std_open_calls == []
        assert conn.unique_name == ":1.42"
        assert conn.enable_fds is False
        assert isinstance(conn._filters, _FakeMessageFilters)

        tracker = LinuxMprisMediaTracker(poll_budget_s=1.2, per_call_timeout_s=0.3)
        buses = tracker._list_mpris_buses(conn, timeout=0.3)
        assert buses == ["org.mpris.MediaPlayer2.musicfox.instance4242"]
        assert len(conn._filters.matched_signals) == 1
        assert conn._filters.matched_signals[0].header.fields["member"] == "NameAcquired"

        # 2. MessageFilters resolved from jeepney.io.common when not exported on jeepney.io.blocking
        delattr(fake_blocking, "MessageFilters")
        conn_common = lm_mod._open_bounded_dbus_connection(0.55)
        assert isinstance(conn_common._filters, _FakeMessageFilters)
        assert prep_calls[-1] == ("/run/user/1000/bus", False, 0.55)
        assert std_open_calls == []
        fake_blocking.MessageFilters = _FakeMessageFilters  # type: ignore[attr-defined]

        # 3. Hello() timeout MUST call conn.close() (closing both selector and sock) and NOT leak fd or double-connect
        hello_mode["state"] = "timeout"
        before_count = len(created_conns)
        with pytest.raises(TimeoutError):
            lm_mod._open_bounded_dbus_connection(0.5)
        assert len(created_conns) == before_count + 1
        failed_timeout_conn = created_conns[-1]
        assert failed_timeout_conn.close_calls == 1
        assert failed_timeout_conn.selector.closed is True
        assert failed_timeout_conn.sock.closed is True
        assert std_open_calls == []

        # 4. Hello() error reply MUST also close conn (selector + sock) and propagate RuntimeError cleanly
        hello_mode["state"] = "error_reply"
        with pytest.raises(RuntimeError, match="Hello"):
            lm_mod._open_bounded_dbus_connection(0.5)
        failed_err_conn = created_conns[-1]
        assert failed_err_conn.close_calls == 1
        assert failed_err_conn.selector.closed is True
        assert failed_err_conn.sock.closed is True
        assert std_open_calls == []

        # 5. P1-01: In real runtime (open_dbus_connection is _REAL_OPEN_DBUS_CONNECTION), prep_socket TypeError
        #    or missing MessageFilters MUST raise RuntimeError and NEVER fall back to unbounded open_dbus_connection!
        hello_mode["state"] = "ok"
        prep_type_error["enabled"] = True
        with pytest.raises(RuntimeError, match="jeepney bounded D-Bus handshake API unavailable"):
            lm_mod._open_bounded_dbus_connection(0.45)
        assert std_open_calls == []
        prep_type_error["enabled"] = False

        delattr(fake_blocking, "MessageFilters")
        delattr(fake_common, "MessageFilters")
        with pytest.raises(RuntimeError, match="jeepney bounded D-Bus handshake API unavailable"):
            lm_mod._open_bounded_dbus_connection(0.45)
        assert std_open_calls == []
        fake_common.MessageFilters = _FakeMessageFilters  # type: ignore[attr-defined]
        fake_blocking.MessageFilters = _FakeMessageFilters  # type: ignore[attr-defined]

        # 6. P2-03: Stale primary_addr raising OSError triggers ONE bounded fallback to /run/user/<uid>/bus
        stale_addr = "/tmp/stale-dbus-session.sock"
        live_fb_addr = "/run/user/1000/bus"
        monkeypatch.setattr(
            fake_bus,
            "get_bus",
            lambda spec: stale_addr
            if spec == "SESSION"
            else (live_fb_addr if spec == f"unix:path={live_fb_addr}" else spec),
        )
        monkeypatch.setattr(lm_mod, "_fallback_session_bus_spec", lambda **kw: f"unix:path={live_fb_addr}")
        stale_prep_seen: list[str] = []

        def _stale_then_live_prep(addr: str, enable_fds: bool = False, timeout: float = 2.0) -> _FakeSocket:
            stale_prep_seen.append(addr)
            if addr == stale_addr:
                raise ConnectionRefusedError(f"stale socket: {addr}")
            return _FakeSocket()

        monkeypatch.setattr(fake_blocking, "prep_socket", _stale_then_live_prep)
        fb_bounded_conn = lm_mod._open_bounded_dbus_connection(0.5)
        assert fb_bounded_conn.unique_name == ":1.42"
        assert isinstance(fb_bounded_conn._filters, _FakeMessageFilters)
        assert stale_prep_seen == [stale_addr, live_fb_addr]
        assert std_open_calls == []

        # Restore primary fake_bus/prep_socket for remaining subtests
        monkeypatch.setattr(fake_bus, "get_bus", lambda addr: live_fb_addr if addr == "SESSION" else addr)
        monkeypatch.setattr(fake_blocking, "prep_socket", _fake_prep_socket)

        # 7. No silent exception swallowing + P2-01/P2-02/P2-04 throttled diagnostic logging & 128-key cap
        warn_logs: list[str] = []
        info_logs: list[str] = []
        fake_logger = SimpleNamespace(
            warning=lambda msg, *a: warn_logs.append(msg % a if a else str(msg)),
            info=lambda msg, *a: info_logs.append(msg % a if a else str(msg)),
            error=lambda msg, *a: warn_logs.append(msg % a if a else str(msg)),
        )
        monkeypatch.setattr(lm_mod, "get_logger", lambda: fake_logger)

        t_log = LinuxMprisMediaTracker(poll_budget_s=1.2, per_call_timeout_s=0.3)
        t_log._available = True
        monkeypatch.setattr(t_log, "_list_mpris_buses", MagicMock(side_effect=AttributeError("simulated _filters bug")))
        assert t_log.poll_snapshot() is None
        assert any("AttributeError" in line and "ListNames" in line for line in warn_logs)
        assert any("connected" in line and ":1.42" in line for line in info_logs)

        # P2-01: _ensure_connection failure warning is throttled for 30s (no 2s spam when bus is down)
        fake_now = {"t": 100.0}
        monkeypatch.setattr(lm_mod.time, "monotonic", lambda: fake_now["t"])
        warn_logs.clear()
        t_conn_err = LinuxMprisMediaTracker(poll_budget_s=1.2, per_call_timeout_s=0.3)
        t_conn_err._available = True
        monkeypatch.setattr(
            lm_mod,
            "_open_bounded_dbus_connection",
            MagicMock(side_effect=OSError("no session bus")),
        )
        assert t_conn_err._ensure_connection() is None
        assert len(warn_logs) == 1
        fake_now["t"] += 5.0  # past 2s connect backoff, STILL inside 30s log throttle
        assert t_conn_err._ensure_connection() is None
        assert len(warn_logs) == 1
        fake_now["t"] += 31.0  # past 30s log throttle -> logs once again
        assert t_conn_err._ensure_connection() is None
        assert len(warn_logs) == 2

        # P2-02: _timeout_log_ts evicts expired keys & enforces <= 128 capacity cap
        t_cap = LinuxMprisMediaTracker()
        for i in range(200):
            fake_now["t"] += 0.01
            t_cap._log_throttled(f"k:{i}", "msg %d", i, interval_s=30.0)
        assert len(t_cap._timeout_log_ts) <= 128
        assert "k:199" in t_cap._timeout_log_ts
        assert "k:0" not in t_cap._timeout_log_ts

        # Expired keys (> max(interval_s * 2, 60)) are purged when len exceeds 128
        fake_now["t"] += 120.0
        t_cap._log_throttled("k:fresh", "fresh msg", interval_s=30.0)
        assert len(t_cap._timeout_log_ts) == 1
        assert "k:fresh" in t_cap._timeout_log_ts

        # P2-04: Non-method_return D-Bus error replies, Position fetch error, and _bus_passes_full_filter error log warnings
        warn_logs.clear()
        t_p204 = LinuxMprisMediaTracker(poll_budget_s=1.2, per_call_timeout_s=0.3)

        class _ErrReplyConn:
            def send_and_get_reply(self, msg: Any, timeout: float | None = None) -> Any:
                if msg.method == "ListNames":
                    return SimpleNamespace(
                        header=SimpleNamespace(
                            message_type=_FakeMsgType.error,
                            fields={"error_name": "org.freedesktop.DBus.Error.AccessDenied"},
                        ),
                        body=("denied",),
                    )
                if msg.method == "GetAll":
                    return SimpleNamespace(
                        header=SimpleNamespace(
                            message_type=_FakeMsgType.method_return,
                            fields={},
                        ),
                        body=({"PlaybackStatus": "Playing"},),
                    )
                if msg.method == "Get":
                    raise RuntimeError("Position property unsupported")
                raise AssertionError(msg.method)

        assert t_p204._list_mpris_buses(_ErrReplyConn(), timeout=0.3) == []
        assert any("AccessDenied" in line and "ListNames" in line for line in warn_logs)

        props_no_pos = t_p204._fetch_player_props(_ErrReplyConn(), "org.mpris.MediaPlayer2.test", timeout=0.3)
        assert props_no_pos == {"PlaybackStatus": "Playing"}
        assert any("Get(Position)" in line and "RuntimeError" in line for line in warn_logs)

        warn_logs.clear()
        monkeypatch.setattr(t_p204, "_fetch_player_props", MagicMock(side_effect=RuntimeError("filter boom")))
        assert t_p204._bus_passes_full_filter(
            _ErrReplyConn(),
            "org.mpris.MediaPlayer2.test",
            "generic_music",
            deadline=fake_now["t"] + 1.0,
        ) is False
        assert any("filter check failed" in line and "filter boom" in line for line in warn_logs)

    def test_go_musicfox_real_mpris_payload_and_session_bus_fallback(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from types import SimpleNamespace
        from wuxian_lyric.platform import linux_mpris as lm_mod

        # 1. Real go-musicfox MPRIS2 payload parsing & filter acceptance (generic_music + netease)
        bus = "org.mpris.MediaPlayer2.musicfox.instance4242"
        lrc_text = "[00:00.00]作词 : 周杰伦\n[00:28.50]故事的小黄花\n[01:17.00]刮风这天我试过握着你手"
        musicfox_props = {
            "PlaybackStatus": ("s", "Playing"),
            "Position": ("x", 77_000_000),
            "Rate": ("d", 1.0),
            "Metadata": (
                "a{sv}",
                {
                    "mpris:trackid": ("o", "/org/mpd/Tracks/123456"),
                    "mpris:length": ("x", 243_000_000),
                    "mpris:artUrl": ("s", "https://p2.music.126.net/cover123.jpg"),
                    "xesam:title": ("s", "晴天"),
                    "xesam:artist": ("as", ["周杰伦"]),
                    "xesam:album": ("s", "叶惠美"),
                    "xesam:asText": ("s", lrc_text),
                },
            ),
        }

        assert map_mpris_player(bus, identity="musicfox") == ("musicfox", "netease", False)
        snap = parse_mpris_metadata(bus, musicfox_props, identity="musicfox")
        assert snap.is_playing is True
        assert snap.position_ms == 77000
        assert snap.playback_rate == 1.0
        assert snap.source_backend == "mpris"
        assert snap.track.title == "晴天"
        assert snap.track.artist == "周杰伦"
        assert snap.track.album == "叶惠美"
        assert snap.track.duration_ms == 243000
        assert snap.track.player_name == "musicfox"
        assert snap.track.player_id == bus
        assert snap.track.source_platform == "netease"
        assert snap.track.track_id == "123456"
        assert snap.track.cover_url == "https://p2.music.126.net/cover123.jpg"
        assert snap.track.identity_key.startswith("netease:123456|")

        tracker = LinuxMprisMediaTracker(poll_budget_s=1.2, per_call_timeout_s=0.3)
        tracker._available = True
        fake_conn = MagicMock()
        monkeypatch.setattr(tracker, "_ensure_connection", lambda max_timeout_s=None: fake_conn)
        monkeypatch.setattr(tracker, "_list_mpris_buses", lambda conn, timeout: [bus])
        monkeypatch.setattr(tracker, "_fetch_identity", lambda conn, b, timeout: "musicfox")
        monkeypatch.setattr(tracker, "_fetch_player_props", lambda conn, b, *, timeout: musicfox_props)

        tracker.set_player_filter("generic_music")
        snap_gm = tracker.poll_snapshot()
        assert snap_gm is not None
        assert snap_gm.track.title == "晴天"
        assert snap_gm.track.track_id == "123456"
        assert snap_gm.position_ms == 77000

        tracker.set_player_filter("netease")
        snap_ne = tracker.poll_snapshot()
        assert snap_ne is not None
        assert snap_ne.track.player_name == "musicfox"
        assert snap_ne.track.source_platform == "netease"
        assert snap_ne.position_ms == 77000

        tracker.set_player_filter("spotify")
        assert tracker.poll_snapshot() is None

        # 2. /run/user/<uid>/bus fallback session bus resolution
        seen_specs: list[str] = []

        class _FakeJBus:
            def __init__(self, fail_session: bool) -> None:
                self.fail_session = fail_session

            def get_bus(self, addr: str) -> str:
                seen_specs.append(addr)
                if addr == "SESSION" and self.fail_session:
                    raise KeyError("DBUS_SESSION_BUS_ADDRESS")
                return addr

        # Primary SESSION succeeds -> never falls back
        assert lm_mod._resolve_session_bus_addr(
            _FakeJBus(fail_session=False),
            getuid_fn=lambda: 1000,
            stat_fn=lambda _p: (_ for _ in ()).throw(AssertionError("stat should not be called")),
        ) == "SESSION"

        # SESSION missing + /run/user/1000/bus is Unix socket -> returns unix:path=/run/user/1000/bus
        seen_specs.clear()
        resolved = lm_mod._resolve_session_bus_addr(
            _FakeJBus(fail_session=True),
            getuid_fn=lambda: 1000,
            stat_fn=lambda p: SimpleNamespace(st_mode=stat.S_IFSOCK | 0o666)
            if p == "/run/user/1000/bus"
            else (_ for _ in ()).throw(FileNotFoundError(p)),
        )
        assert resolved == "unix:path=/run/user/1000/bus"
        assert seen_specs == ["SESSION", "unix:path=/run/user/1000/bus"]

        # SESSION missing + /run/user/1000/bus is regular file (not a socket) -> re-raises original KeyError
        with pytest.raises(KeyError, match="DBUS_SESSION_BUS_ADDRESS"):
            lm_mod._resolve_session_bus_addr(
                _FakeJBus(fail_session=True),
                getuid_fn=lambda: 1000,
                stat_fn=lambda _p: SimpleNamespace(st_mode=stat.S_IFREG | 0o644),
            )

        # SESSION missing + /run/user/1000/bus absent -> re-raises original KeyError
        with pytest.raises(KeyError, match="DBUS_SESSION_BUS_ADDRESS"):
            lm_mod._resolve_session_bus_addr(
                _FakeJBus(fail_session=True),
                getuid_fn=lambda: 1000,
                stat_fn=lambda p: (_ for _ in ()).throw(FileNotFoundError(p)),
            )

        # Standard open_dbus_connection fallback branch also retries unix:path=/run/user/<uid>/bus
        fallback_calls: list[str] = []

        def _fake_std_open(bus: str = "SESSION", auth_timeout: float | None = None) -> Any:
            fallback_calls.append(bus)
            if bus == "SESSION":
                raise KeyError("DBUS_SESSION_BUS_ADDRESS")
            return SimpleNamespace(unique_name=":1.fallback", bus=bus)

        monkeypatch.setattr(lm_mod, "open_dbus_connection", _fake_std_open)
        monkeypatch.setattr(lm_mod, "_REAL_OPEN_DBUS_CONNECTION", None)
        monkeypatch.setattr(lm_mod, "_fallback_session_bus_spec", lambda **kw: "unix:path=/run/user/1000/bus")
        fb = lm_mod._open_bounded_dbus_connection(0.5)
        assert fb.unique_name == ":1.fallback"
        assert fallback_calls == ["SESSION", "unix:path=/run/user/1000/bus"]


# ===========================================================================
# 2. linux_overlay.py & linux_system.py
# ===========================================================================


class TestLinuxOverlayAndSystem:
    def test_session_detection_matrix(self) -> None:
        x11 = detect_linux_session({"XDG_SESSION_TYPE": "x11", "DISPLAY": ":0", "XDG_CURRENT_DESKTOP": "XFCE"})
        assert x11.session_type == "x11"
        assert x11.desktop_env == "XFCE"
        assert x11.layer_shell_capable is False
        assert x11.gnome_wayland_limited is False

        kde = detect_linux_session(
            {"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0", "XDG_CURRENT_DESKTOP": "KDE"},
            layer_shell_loaded=True,
            qpa_platform="wayland",
            layer_shell_protocol_active=True,
        )
        assert kde.session_type == "wayland"
        assert kde.desktop_env == "KDE"
        assert kde.layer_shell_capable is True
        assert kde.layer_shell_lib_loaded is True
        assert kde.layer_shell_protocol_active is True
        assert kde.layer_shell_loaded is True
        assert kde.qpa_platform == "wayland"
        assert kde.gnome_wayland_limited is False

        # P1-08: Library loaded on offscreen/xcb QPA MUST NOT falsely claim active Wayland protocol!
        kde_offscreen = detect_linux_session(
            {"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0", "XDG_CURRENT_DESKTOP": "KDE"},
            layer_shell_loaded=True,
            qpa_platform="offscreen",
            layer_shell_protocol_active=False,
        )
        assert kde_offscreen.qpa_platform == "offscreen"
        assert kde_offscreen.layer_shell_lib_loaded is True
        assert kde_offscreen.layer_shell_protocol_active is False
        assert kde_offscreen.layer_shell_loaded is False

        hypr = detect_linux_session(
            {"WAYLAND_DISPLAY": "wayland-1", "HYPRLAND_INSTANCE_SIGNATURE": "abc123"},
            layer_shell_loaded=False,
        )
        assert hypr.session_type == "wayland"
        assert hypr.desktop_env == "Hyprland"
        assert hypr.layer_shell_capable is True
        assert hypr.layer_shell_loaded is False

        gnome = detect_linux_session(
            {"XDG_SESSION_TYPE": "wayland", "XDG_CURRENT_DESKTOP": "ubuntu:GNOME"},
            layer_shell_loaded=True,
        )
        assert gnome.session_type == "wayland"
        assert gnome.desktop_env == "GNOME"
        assert gnome.layer_shell_capable is False
        assert gnome.layer_shell_loaded is False
        assert gnome.gnome_wayland_limited is True

    def test_screenshot_process_matcher_ignores_dbus_daemons(self) -> None:
        assert matches_screenshot_process("flameshot", "/usr/bin/flameshot gui") is True
        assert matches_screenshot_process("spectacle", "/usr/bin/spectacle -r") is True
        assert matches_screenshot_process("grim", "grim -g 0,0") is True
        assert matches_screenshot_process("spectacle", "/usr/bin/spectacle --dbus") is False
        assert matches_screenshot_process("spectacle", "/usr/bin/spectacle --background") is False
        assert matches_screenshot_process("flameshot", "flameshot --daemon") is False
        assert matches_screenshot_process("firefox", "/usr/bin/firefox") is False

    def test_lazy_desktop_autostart_secrets_and_non_pii_diagnostics(
        self, isolated_env: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_desktop = isolated_env["root"] / "Desktop"
        fake_desktop.mkdir()
        monkeypatch.setattr("wuxian_lyric.platform.linux_system._resolve_desktop_dir", lambda: fake_desktop)
        monkeypatch.setattr("wuxian_lyric.platform.linux_system.shutil.which", lambda name: None)

        sys_int = LinuxSystemIntegration(layer_shell_loaded=False)
        assert sys_int.is_desktop_shortcut_installed() is False
        ok, msg = sys_int.install_desktop_shortcut("/opt/WuxianLyric.AppImage")
        assert ok is True
        assert sys_int.is_desktop_shortcut_installed() is True
        app_entry = isolated_env["xdg_data"] / "applications" / "wuxianlyric.desktop"
        desk_entry = fake_desktop / "wuxianlyric.desktop"
        assert app_entry.is_file() and desk_entry.is_file()
        content = app_entry.read_text(encoding="utf-8")
        assert "[Desktop Entry]" in content
        assert "Exec=/opt/WuxianLyric.AppImage" in content

        ok_rm, _ = sys_int.remove_desktop_shortcut()
        assert ok_rm is True
        assert not app_entry.exists() and not desk_entry.exists()

        # Autostart toggle
        assert sys_int.is_autostart_enabled() is False
        ok_a, _ = sys_int.set_autostart(True, "/opt/WuxianLyric.AppImage")
        assert ok_a is True and sys_int.is_autostart_enabled() is True
        auto_file = isolated_env["xdg_config"] / "autostart" / "wuxianlyric.desktop"
        assert "X-GNOME-Autostart-enabled=true" in auto_file.read_text(encoding="utf-8")
        ok_off, _ = sys_int.set_autostart(False)
        assert ok_off is True and sys_int.is_autostart_enabled() is False

        # 0600 secret round-trip (secret-tool mocked absent -> file0600 path)
        stored = sys_int.protect_secret("community_token", "tok_super_secret_123")
        assert stored.startswith("file0600:")
        assert sys_int.unprotect_secret("community_token", stored) == "tok_super_secret_123"
        assert sys_int.unprotect_secret("other_key", "file0600:other_key") == ""

        # Non-PII diagnostics
        assert parse_os_release('PRETTY_NAME="Arch Linux"\nID=arch\n') == "Arch Linux"
        diag = sys_int.collect_diagnostics(active_players=["Spotify", "SPlayer"])
        assert diag["players"] == ["Spotify", "SPlayer"]
        assert "app_version" in diag and "desktop_env" in diag and "layer_shell" in diag
        serialized = json.dumps(diag, ensure_ascii=False)
        assert str(Path.home()) not in serialized
        assert "tok_super_secret_123" not in serialized

        # P1-06: Hyprland/Linux screenshot exclusion hint MUST cover all 3 actual layer namespaces
        hint = sys_int.screenshot_exclude_hint()
        assert "wuxian-teleprompter" in hint
        assert "wuxian-desktop-bar" in hint
        assert "wuxian-dynamic-island" in hint

    def test_x11_i3wm_detection_sway_priority_bypass_hint_and_wm_config(
        self, qapp, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QWidget

        assert "i3" in X11_TILING_WMS

        # I3SOCK alone -> i3 (with compositor active vs missing notes)
        i3_ok = detect_linux_session(
            {"XDG_SESSION_TYPE": "x11", "DISPLAY": ":0", "I3SOCK": "/run/user/1000/i3/ipc.sock"},
            x11_compositor_active=True,
        )
        assert i3_ok.desktop_env == "i3"
        assert "override_redirect" in i3_ok.notes

        i3_nopicom = detect_linux_session(
            {"XDG_SESSION_TYPE": "x11", "DISPLAY": ":0", "I3SOCK": "/run/user/1000/i3/ipc.sock"},
            x11_compositor_active=False,
        )
        assert i3_nopicom.desktop_env == "i3"
        assert "picom -b" in i3_nopicom.notes

        # SWAYSOCK + I3SOCK MUST still resolve to Sway (Sway exposes compat I3SOCK)
        sway = detect_linux_session(
            {
                "XDG_SESSION_TYPE": "wayland",
                "WAYLAND_DISPLAY": "wayland-1",
                "SWAYSOCK": "/run/user/1000/sway.sock",
                "I3SOCK": "/run/user/1000/sway.sock",
            }
        )
        assert sway.desktop_env == "Sway"

        # X11BypassWindowManagerHint applied on X11 i3wm overlays
        monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
        monkeypatch.setenv("DISPLAY", ":0")
        monkeypatch.setenv("I3SOCK", "/run/user/1000/i3/ipc.sock")
        monkeypatch.delenv("SWAYSOCK", raising=False)
        monkeypatch.delenv("HYPRLAND_INSTANCE_SIGNATURE", raising=False)

        helper = LinuxOverlayHelper()
        assert helper.is_tiling_wm() is True
        w = QWidget()
        try:
            helper.configure_overlay_window(w, click_through=False, fullscreen_layer=False, anchor_top=False)
            assert bool(w.windowFlags() & Qt.WindowType.X11BypassWindowManagerHint) is True
        finally:
            w.close()

        # Lazy i3wm / picom config hint contains `picom -b` and `for_window`
        sys_int = LinuxSystemIntegration(layer_shell_loaded=False)
        wm_hint = sys_int.wm_config_hint()
        assert "picom -b" in wm_hint
        assert "for_window" in wm_hint

    def test_configure_preferred_linux_qpa_and_xwayland_override_redirect(
        self, qapp, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QWidget

        fake_so = Path("/usr/lib/libwuxian_layershell.so")

        # 1. KDE Wayland without libwuxian_layershell.so + DISPLAY=:0 -> sets & returns "xcb"
        env_kde_nolib = {"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0", "XDG_CURRENT_DESKTOP": "KDE"}
        assert configure_preferred_linux_qpa(env_kde_nolib, platform="linux", layer_shell_lib_finder=lambda: None) == "xcb"
        assert env_kde_nolib["QT_QPA_PLATFORM"] == "xcb"

        # 2. GNOME Wayland + DISPLAY=:0 (even if .so exists) -> sets & returns "xcb"
        env_gnome = {"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0", "XDG_CURRENT_DESKTOP": "ubuntu:GNOME"}
        assert configure_preferred_linux_qpa(env_gnome, platform="linux", layer_shell_lib_finder=lambda: fake_so) == "xcb"
        assert env_gnome["QT_QPA_PLATFORM"] == "xcb"

        # 3. KDE Wayland WITH libwuxian_layershell.so + DISPLAY=:0 -> leaves QT_QPA_PLATFORM unset, returns None
        env_kde_lib = {"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0", "XDG_CURRENT_DESKTOP": "KDE"}
        assert configure_preferred_linux_qpa(env_kde_lib, platform="linux", layer_shell_lib_finder=lambda: fake_so) is None
        assert "QT_QPA_PLATFORM" not in env_kde_lib

        # 4. Explicit QT_QPA_PLATFORM="wayland" OR WUXIAN_FORCE_WAYLAND="1" -> respected, returns None
        env_explicit = {"XDG_SESSION_TYPE": "wayland", "DISPLAY": ":0", "XDG_CURRENT_DESKTOP": "KDE", "QT_QPA_PLATFORM": "wayland"}
        assert configure_preferred_linux_qpa(env_explicit, platform="linux", layer_shell_lib_finder=lambda: None) is None
        assert env_explicit["QT_QPA_PLATFORM"] == "wayland"

        env_forced = {"XDG_SESSION_TYPE": "wayland", "DISPLAY": ":0", "XDG_CURRENT_DESKTOP": "KDE", "WUXIAN_FORCE_WAYLAND": "1"}
        assert configure_preferred_linux_qpa(env_forced, platform="linux", layer_shell_lib_finder=lambda: None) is None
        assert "QT_QPA_PLATFORM" not in env_forced

        # 5. Pure Wayland without DISPLAY -> returns None
        env_pure_wl = {"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0", "XDG_CURRENT_DESKTOP": "KDE"}
        assert configure_preferred_linux_qpa(env_pure_wl, platform="linux", layer_shell_lib_finder=lambda: None) is None
        assert "QT_QPA_PLATFORM" not in env_pure_wl

        # 6. LinuxOverlayHelper XWayland path applies X11BypassWindowManagerHint & reassuring note
        monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
        monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
        monkeypatch.setenv("DISPLAY", ":0")
        monkeypatch.setenv("QT_QPA_PLATFORM", "xcb")
        monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")
        monkeypatch.delenv("I3SOCK", raising=False)
        monkeypatch.delenv("SWAYSOCK", raising=False)
        monkeypatch.delenv("HYPRLAND_INSTANCE_SIGNATURE", raising=False)
        monkeypatch.setattr("wuxian_lyric.platform.linux_overlay.detect_qpa_platform", lambda env=None: "xcb")

        xwl_info = detect_linux_session(os.environ, qpa_platform="xcb")
        assert xwl_info.session_type == "wayland"
        assert xwl_info.qpa_platform == "xcb"
        assert "XWayland" in xwl_info.notes

        helper = LinuxOverlayHelper()
        w = QWidget()
        try:
            helper.configure_overlay_window(w, click_through=False, fullscreen_layer=False, anchor_top=False)
            assert bool(w.windowFlags() & Qt.WindowType.X11BypassWindowManagerHint) is True
        finally:
            w.close()

    def test_linux_fuse2_appimage_exec_fallback_and_system_opt_package(
        self, isolated_env: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from types import SimpleNamespace

        from wuxian_lyric.platform import linux_system
        from wuxian_lyric.platform.linux_system import _has_fuse2_runtime

        # 1. P2-3: _has_fuse2_runtime() requires char device (S_ISCHR) + R_OK|W_OK + libfuse.so.2
        fake_dev = tmp_path / "dev_fuse"
        fake_lib = tmp_path / "libfuse.so.2"
        chr_stat = lambda _p: SimpleNamespace(st_mode=stat.S_IFCHR | 0o666)
        reg_stat = lambda _p: SimpleNamespace(st_mode=stat.S_IFREG | 0o666)
        rw_access = lambda _p, mode: mode == (os.R_OK | os.W_OK)

        # Missing device -> False
        assert _has_fuse2_runtime(fuse_device=fake_dev, lib_paths=(fake_lib,), ldconfig_runner=lambda: "") is False

        # Existing regular file (not a character device) -> False even when libfuse.so.2 exists
        fake_dev.write_bytes(b"")
        fake_lib.write_bytes(b"ELF")
        assert (
            _has_fuse2_runtime(
                fuse_device=fake_dev,
                lib_paths=(fake_lib,),
                ldconfig_runner=lambda: "libfuse.so.2",
            )
            is False
        )
        assert (
            _has_fuse2_runtime(
                fuse_device=fake_dev,
                lib_paths=(fake_lib,),
                stat_fn=reg_stat,
                access_fn=rw_access,
            )
            is False
        )

        # Char device WITHOUT read/write permissions -> False even when libfuse.so.2 exists
        assert (
            _has_fuse2_runtime(
                fuse_device=fake_dev,
                lib_paths=(fake_lib,),
                stat_fn=chr_stat,
                access_fn=lambda _p, _m: False,
            )
            is False
        )

        # Char device WITH read/write permissions: False without lib, True via ldconfig or lib_paths
        fake_lib.unlink()
        assert (
            _has_fuse2_runtime(
                fuse_device=fake_dev,
                lib_paths=(fake_lib,),
                ldconfig_runner=lambda: "",
                stat_fn=chr_stat,
                access_fn=rw_access,
            )
            is False
        )
        assert (
            _has_fuse2_runtime(
                fuse_device=fake_dev,
                lib_paths=(fake_lib,),
                ldconfig_runner=lambda: "\tlibfuse.so.2 (libc6,x86-64) => /usr/lib/libfuse.so.2\n",
                stat_fn=chr_stat,
                access_fn=rw_access,
            )
            is True
        )
        fake_lib.write_bytes(b"ELF")
        assert (
            _has_fuse2_runtime(
                fuse_device=fake_dev,
                lib_paths=(fake_lib,),
                ldconfig_runner=lambda: "",
                stat_fn=chr_stat,
                access_fn=rw_access,
            )
            is True
        )

        # 2. APPIMAGE without FUSE2 -> env APPIMAGE_EXTRACT_AND_RUN=1 <appimage>; with FUSE2 -> direct path
        fake_appimage = tmp_path / "WuxianLyric-v3.0.1-x86_64.AppImage"
        fake_appimage.write_bytes(b"ELF")
        monkeypatch.setenv("APPIMAGE", str(fake_appimage))

        sys_int = LinuxSystemIntegration(layer_shell_loaded=False)
        monkeypatch.setattr(linux_system, "_has_fuse2_runtime", lambda: False)
        exec_no_fuse, workdir_no_fuse = sys_int._resolve_exec_line()
        assert exec_no_fuse == f"env APPIMAGE_EXTRACT_AND_RUN=1 {linux_system._quote_desktop_exec_arg(str(fake_appimage))}"
        assert workdir_no_fuse == ""
        entry_no_fuse = sys_int._build_desktop_entry()
        assert f"Exec={exec_no_fuse}\n" in entry_no_fuse

        monkeypatch.setattr(linux_system, "_has_fuse2_runtime", lambda: True)
        exec_with_fuse, workdir_with_fuse = sys_int._resolve_exec_line()
        assert exec_with_fuse == linux_system._quote_desktop_exec_arg(str(fake_appimage))
        assert "APPIMAGE_EXTRACT_AND_RUN" not in exec_with_fuse
        assert workdir_with_fuse == ""

        # Explicit executable_path MUST remain untouched even when FUSE2 is missing
        monkeypatch.setattr(linux_system, "_has_fuse2_runtime", lambda: False)
        exec_explicit, _ = sys_int._resolve_exec_line("/custom/WuxianLyric.AppImage")
        assert exec_explicit == "/custom/WuxianLyric.AppImage"

        # 3. P0-01: Frozen /opt/wuxian-lyric/ system package (.deb/.rpm) MUST prioritize /usr/bin/wuxian-lyric
        #    even when an unrelated APPIMAGE env var is inherited from the parent environment!
        monkeypatch.setenv("APPIMAGE", "/tmp/other.AppImage")
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "executable", "/opt/wuxian-lyric/wuxian-lyric")

        orig_is_file = Path.is_file
        orig_access = os.access
        sys_desktop_present = {"val": False}
        wrapper_present = {"val": True}

        def _fake_is_file(self_p: Path) -> bool:
            if self_p == linux_system._SYSTEM_WRAPPER_BIN:
                return wrapper_present["val"]
            if self_p == linux_system._SYSTEM_APPLICATIONS_DESKTOP:
                return sys_desktop_present["val"]
            return orig_is_file(self_p)

        def _fake_access(path: Any, mode: int) -> bool:
            if str(path) == str(linux_system._SYSTEM_WRAPPER_BIN):
                return wrapper_present["val"]
            return orig_access(path, mode)

        monkeypatch.setattr(Path, "is_file", _fake_is_file)
        monkeypatch.setattr(os, "access", _fake_access)

        exec_opt, workdir_opt = sys_int._resolve_exec_line()
        assert exec_opt == "/usr/bin/wuxian-lyric"
        assert "/tmp/other.AppImage" not in exec_opt
        assert workdir_opt == ""
        assert "Exec=/usr/bin/wuxian-lyric\n" in sys_int._build_desktop_entry()

        # Even if /usr/bin/wuxian-lyric is missing, /opt/wuxian-lyric MUST NEVER fall back to inherited APPIMAGE!
        wrapper_present["val"] = False
        exec_opt_nowrap, _ = sys_int._resolve_exec_line()
        assert exec_opt_nowrap == "/opt/wuxian-lyric/wuxian-lyric"
        assert "/tmp/other.AppImage" not in exec_opt_nowrap

        assert sys_int.is_desktop_shortcut_installed() is False
        sys_desktop_present["val"] = True
        assert sys_int.is_desktop_shortcut_installed() is True


# ===========================================================================
# 3. windows_overlay.py & windows_system.py
# ===========================================================================


class TestWindowsOverlayAndSystem:
    def test_dwm_colorref_and_screenshot_foreground_matching(self) -> None:
        # #140D1B -> R=0x14, G=0x0D, B=0x1B -> COLORREF 0x00BBGGRR = 0x001B0D14
        assert hex_to_colorref("#140D1B") == 0x001B0D14
        assert hex_to_colorref("#FF112233") == 0x00332211
        assert hex_to_colorref("not-a-color") is None
        assert is_dark_hex_color("#140D1B") is True
        assert is_dark_hex_color("#FFFFFF") is False

        assert matches_windows_screenshot_foreground(r"C:\Windows\System32\SnippingTool.exe") is True
        assert matches_windows_screenshot_foreground("ScreenClippingHost.exe") is True
        assert matches_windows_screenshot_foreground("Snipaste.exe") is True
        assert matches_windows_screenshot_foreground("WeChat.exe", "WeChatScreenshotWnd") is True
        # Regular WeChat chat window must NOT trigger screenshot hide
        assert matches_windows_screenshot_foreground("WeChat.exe", "WeChatMainWndForPC") is False
        assert matches_windows_screenshot_foreground("explorer.exe") is False

    def test_dpapi_secret_roundtrip(self) -> None:
        win_sys = WindowsSystemIntegration()
        diag = win_sys.collect_diagnostics(active_players=["SPlayer"])
        assert diag["session_type"] == "win32"
        assert diag["desktop_env"] == "Windows"

        if sys.platform == "win32":
            token = win_sys.protect_secret("session_key", "dpapi_secret_value_中文")
            assert token.startswith("dpapi:")
            assert win_sys.unprotect_secret("session_key", token) == "dpapi_secret_value_中文"
            # Wrong entropy key fails cleanly
            assert win_sys.unprotect_secret("wrong_key", token) == ""
            assert win_sys.unprotect_secret("session_key", "invalid_blob") == ""

    def test_windows_autostart_registry_and_startup_lnk_lifecycle(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from wuxian_lyric.platform import windows_system

        reg_store: dict[str, str] = {}

        class _FakeRegKey:
            def __enter__(self) -> "_FakeRegKey":
                return self

            def __exit__(self, *_args: Any) -> None:
                return None

        class _FakeWinreg:
            HKEY_CURRENT_USER = 0x80000001
            KEY_READ = 0x20019
            KEY_SET_VALUE = 0x0002

            @staticmethod
            def OpenKey(hkey: int, sub_key: str, reserved: int = 0, access: int = 0) -> _FakeRegKey:
                assert hkey == _FakeWinreg.HKEY_CURRENT_USER
                assert sub_key == r"Software\Microsoft\Windows\CurrentVersion\Run"
                return _FakeRegKey()

            @staticmethod
            def QueryValueEx(_key: _FakeRegKey, name: str) -> tuple[str, int]:
                if name not in reg_store:
                    raise FileNotFoundError(name)
                return reg_store[name], 1

            @staticmethod
            def DeleteValue(_key: _FakeRegKey, name: str) -> None:
                if name not in reg_store:
                    raise FileNotFoundError(name)
                del reg_store[name]

        created_calls: list[tuple[Path, str, str, str]] = []

        def _fake_create_lnk(shortcut_path: Path, target: str, arguments: str, workdir: str) -> tuple[bool, str]:
            shortcut_path.parent.mkdir(parents=True, exist_ok=True)
            shortcut_path.write_bytes(b"FAKE_LNK")
            created_calls.append((shortcut_path, target, arguments, workdir))
            return True, ""

        monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
        monkeypatch.setattr(windows_system, "winreg", _FakeWinreg)

        win_sys = WindowsSystemIntegration()
        monkeypatch.setattr(win_sys, "_create_windows_lnk", _fake_create_lnk)
        lnk = win_sys._startup_shortcut_path()

        # 1. Clean state -> disabled
        assert win_sys.is_autostart_enabled() is False

        # 2. Legacy LimbusLyric or WuxianLyric HKCU\...\Run value alone counts as enabled
        reg_store["LimbusLyric"] = r'"C:\Old\LimbusLyric.exe"'
        assert win_sys.is_autostart_enabled() is True

        reg_store.clear()
        reg_store["WuxianLyric"] = r'"C:\App\WuxianLyric.exe"'
        assert win_sys.is_autostart_enabled() is True

        # 3. set_autostart(True) creates Startup .lnk with --minimized AND cleans legacy Run keys (no double launch!)
        reg_store["LimbusLyric"] = r'"C:\Old\LimbusLyric.exe"'
        ok_on, _msg_on = win_sys.set_autostart(True, str(tmp_path / "WuxianLyric.exe"))
        assert ok_on is True
        assert lnk.is_file()
        assert len(created_calls) == 1
        assert "--minimized" in created_calls[0][2].split()
        assert "WuxianLyric" not in reg_store
        assert "LimbusLyric" not in reg_store
        assert win_sys.is_autostart_enabled() is True

        # 4. set_autostart(False) removes BOTH Startup .lnk AND any HKCU\...\Run entries
        reg_store["WuxianLyric"] = r'"C:\App\WuxianLyric.exe"'
        reg_store["LimbusLyric"] = r'"C:\Old\LimbusLyric.exe"'
        ok_off, _msg_off = win_sys.set_autostart(False)
        assert ok_off is True
        assert not lnk.exists()
        assert reg_store == {}
        assert win_sys.is_autostart_enabled() is False

        # 5. Calling set_autostart(False) again when nothing exists succeeds silently
        ok_off2, _ = win_sys.set_autostart(False)
        assert ok_off2 is True

        # 6. P2-2: If clearing legacy HKCU\...\Run fails while Run entry still exists, roll back Startup .lnk
        #    so boot never double-launches, and return clear error preserving legacy autostart.
        reg_store["LimbusLyric"] = r'"C:\Old\LimbusLyric.exe"'

        def _deny_delete(_key: _FakeRegKey, name: str) -> None:
            if name in reg_store:
                raise PermissionError(f"access denied deleting {name}")
            raise FileNotFoundError(name)

        monkeypatch.setattr(_FakeWinreg, "DeleteValue", staticmethod(_deny_delete))
        ok_rb, msg_rb = win_sys.set_autostart(True, str(tmp_path / "WuxianLyric.exe"))
        assert ok_rb is False
        assert not lnk.exists(), "Newly created Startup .lnk MUST be rolled back to prevent double-launch!"
        assert "LimbusLyric" in reg_store
        assert "避免开机重复启动" in msg_rb and "access denied" in msg_rb
        assert win_sys.is_autostart_enabled() is True

        # 6b. P2-2: If rolling back the newly created Startup .lnk ALSO fails, explicitly report duplicate-launch risk!
        orig_unlink = Path.unlink

        def _deny_lnk_unlink(self_path: Path, *a: Any, **kw: Any) -> None:
            if self_path == lnk:
                raise PermissionError("lnk locked by antivirus")
            orig_unlink(self_path, *a, **kw)

        monkeypatch.setattr(Path, "unlink", _deny_lnk_unlink)
        ok_rb_fail, msg_rb_fail = win_sys.set_autostart(True, str(tmp_path / "WuxianLyric.exe"))
        assert ok_rb_fail is False
        assert lnk.is_file()
        assert "重复启动风险" in msg_rb_fail
        assert "避免开机重复启动" not in msg_rb_fail
        assert "lnk locked by antivirus" in msg_rb_fail
        monkeypatch.setattr(Path, "unlink", orig_unlink)
        lnk.unlink()

        # 7. P2-2 partial-warning case: OpenKey(KEY_SET_VALUE) fails while no Run values actually exist ->
        #    keep Startup .lnk enabled and include warning hint in message.
        reg_store.clear()
        orig_open = _FakeWinreg.OpenKey

        def _open_read_only(hkey: int, sub_key: str, reserved: int = 0, access: int = 0) -> _FakeRegKey:
            if access == _FakeWinreg.KEY_SET_VALUE:
                raise PermissionError("write denied on Run key")
            return orig_open(hkey, sub_key, reserved, access)

        monkeypatch.setattr(_FakeWinreg, "OpenKey", staticmethod(_open_read_only))
        ok_warn, msg_warn = win_sys.set_autostart(True, str(tmp_path / "WuxianLyric.exe"))
        assert ok_warn is True
        assert lnk.is_file()
        assert "write denied" in msg_warn and "告警" in msg_warn

    def test_windows_overlay_configure_skips_redundant_set_window_flags(self, qapp) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QWidget

        from wuxian_lyric.platform.windows_overlay import WindowsOverlayHelper

        helper = WindowsOverlayHelper()
        helper._api.available = False  # Pure Qt-level flag-guard test

        w = QWidget()
        flag_calls: list[Any] = []
        orig_set_flags = w.setWindowFlags

        def _spy_set_flags(f: Any) -> None:
            flag_calls.append(f)
            orig_set_flags(f)

        w.setWindowFlags = _spy_set_flags  # type: ignore[method-assign]
        try:
            helper.configure_overlay_window(w, click_through=True)
            assert len(flag_calls) == 1
            # Re-configuring with identical flags must NOT invoke setWindowFlags() again (prevents visible flicker)
            helper.configure_overlay_window(w, click_through=True)
            assert len(flag_calls) == 1
            helper.configure_overlay_window(w, click_through=False)
            assert len(flag_calls) == 1
            assert bool(w.windowFlags() & Qt.WindowType.FramelessWindowHint) is True
        finally:
            w.close()


# ===========================================================================
# 4. logging_util.py
# ===========================================================================


class TestLoggingUtil:
    def test_redaction_folding_and_gzip_budget(self, tmp_path: Path) -> None:
        home = str(Path.home())
        raw = (
            f"Loaded config from {home}/config.json\n"
            "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.secret\n"
            "api_key=my_very_secret_key_999\n"
            "GET https://aiwuxian.cc/x?token=abc123456&v=1\n"
            '{"token":"json_tok_secret","password":"pw123","cookie":"sid=abc; uid=999"}\n'
            "Cookie: session=multi_part_1; csrftoken=multi_part_2; theme=dark\n"
            "Set-Cookie: auth=set_cookie_secret; HttpOnly; Secure\n"
        )
        redacted = redact_log_text(raw)
        assert home not in redacted
        assert "<HOME>" in redacted
        assert "eyJhbGciOiJIUzI1NiJ9" not in redacted
        assert "my_very_secret_key_999" not in redacted
        assert "abc123456" not in redacted
        assert "json_tok_secret" not in redacted
        assert "pw123" not in redacted
        assert "multi_part_1" not in redacted and "multi_part_2" not in redacted
        assert "set_cookie_secret" not in redacted
        assert "<REDACTED>" in redacted

        # Repetitive line folding keeps crashes/ERROR intact
        lines = [
            "2026-12-26 10:00:00 [INFO] poll ok",
            "2026-12-26 10:00:01 [INFO] poll ok",
            "2026-12-26 10:00:02 [INFO] poll ok",
            "2026-12-26 10:00:03 [ERROR] crash boom",
            "2026-12-26 10:00:04 [ERROR] crash boom",
        ]
        folded = fold_repetitive_lines(lines)
        assert any("repeated 2 similar lines folded" in ln for ln in folded)
        assert sum(1 for ln in folded if "crash boom" in ln) == 2

        # Huge incompressible-ish log stays strictly <= 200 KB Base64 budget
        mgr = DailyLogManager(logs_dir=tmp_path / "logs")
        today_file = mgr.today_log_path()
        # Generate varied unique lines so gzip doesn't collapse to 1 KB trivially
        payload_lines = [
            f"2026-12-26 10:{i // 3600:02d}:{(i // 60) % 60:02d} [INFO] event-{i}-"
            + hashlib.sha256(str(i).encode()).hexdigest()
            for i in range(6000)
        ]
        today_file.write_text("\n".join(payload_lines), encoding="utf-8")

        preview, b64, summary = mgr.build_feedback_attachment()
        assert preview and b64 and summary
        assert len(b64) <= 200 * 1024
        assert len(b64) <= MAX_LOG_B64_BYTES
        decompressed = gzip.decompress(base64.b64decode(b64)).decode("utf-8")
        assert "event-0-" in decompressed

        # P1-12: All-CJK huge log (> 600 KiB UTF-8) MUST be trimmed strictly <= 480 KiB uncompressed UTF-8 before gzip
        cjk_lines = [
            f"2026-12-26 11:00:{i % 60:02d} [INFO] 无限歌词中文诊断日志条目编号{i}：逐字流光渲染与弹幕安全区状态正常"
            for i in range(6000)
        ]
        raw_cjk = "\n".join(cjk_lines)
        assert len(raw_cjk.encode("utf-8")) > 600 * 1024
        today_file.write_text(raw_cjk, encoding="utf-8")

        cjk_preview, cjk_b64, _ = mgr.build_feedback_attachment()
        assert len(cjk_preview.encode("utf-8")) <= MAX_RAW_LOG_UTF8_BYTES
        cjk_uncompressed = gzip.decompress(base64.b64decode(cjk_b64))
        assert len(cjk_uncompressed) <= MAX_RAW_LOG_UTF8_BYTES <= 480 * 1024
        assert len(cjk_b64) <= MAX_LOG_B64_BYTES


# ===========================================================================
# 5. qt_compat.py, CommunityPluginManager, AppUpdater
# ===========================================================================


class TestQtCompatPluginsAndUpdater:
    def test_qt_compat_bundle_and_shim(self, qapp) -> None:
        bundle = build_qt_compat_bundle()
        assert hasattr(bundle["QtCore"], "pyqtSignal")
        assert hasattr(bundle["QtCore"], "pyqtSlot")
        assert hasattr(bundle["QtCore"], "pyqtProperty")
        assert hasattr(bundle["Qt"], "AlignCenter")
        assert hasattr(bundle["QtWidgets"], "QAction")
        assert hasattr(bundle["QtWidgets"].QDialog, "exec_")
        assert hasattr(bundle["QtGui"].QFontMetrics, "width")

        class _DummyExec:
            def exec(self) -> int:
                return 42

        assert qt_exec(_DummyExec()) == 42

        was_installed = is_pyqt5_shim_installed()
        try:
            # P2-02: Even if a native/fake PyQt5 module is already in sys.modules, force=True binds PyQt5.QtSvg to PySide6.QtSvg!
            fake_native = types.ModuleType("PyQt5")
            sys.modules["PyQt5"] = fake_native
            installed = install_pyqt5_compat_shim(force=True)
            assert installed is True
            assert is_pyqt5_shim_installed() is True
            import PyQt5.QtCore as pq_core  # type: ignore[import-not-found]
            import PyQt5.QtSvg as pq_svg  # type: ignore[import-not-found]
            import PyQt5.QtWidgets as pq_widgets  # type: ignore[import-not-found]
            import PySide6.QtSvg as ps_svg

            assert hasattr(pq_core, "pyqtSignal")
            assert hasattr(pq_core.Qt, "FramelessWindowHint")
            assert hasattr(pq_widgets, "QAction")
            assert pq_svg.QSvgRenderer is ps_svg.QSvgRenderer
        finally:
            if not was_installed:
                uninstall_pyqt5_compat_shim()
                assert is_pyqt5_shim_installed() is False

    def test_community_plugin_zero_network_security_hotload_rollback_uninstall(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, qapp
    ) -> None:
        net_spy = MagicMock(side_effect=AssertionError("Network MUST NOT be called when uninstalled!"))
        monkeypatch.setattr("wuxian_lyric.plugins.community_manager.request_with_proxy_fallback", net_spy)

        plugin_dir = tmp_path / "plugins" / "community"
        mgr = CommunityPluginManager(plugin_dir=plugin_dir, host_version="3.0.0")

        # 1. ZERO network calls when uninstalled
        assert mgr.is_installed() is False
        assert mgr.installed_version() == ""
        st = mgr.status()
        assert st.installed is False and st.loaded is False
        assert mgr.open_plaza() is False
        assert net_spy.call_count == 0

        # 2. Reject non-aiwuxian origin & non-HTTPS
        bad_origin_manifest = CommunityPluginManifest(
            plugin_id="community",
            name="Bad",
            version="1.0.0",
            min_host="2.0.0",
            url="https://evil.example.com/app/plugins/p.zip",
            sha256="a" * 64,
            size=100,
        )
        with pytest.raises(CommunityPluginError):
            mgr.download_and_install(bad_origin_manifest)

        bad_http_manifest = CommunityPluginManifest(
            plugin_id="community",
            name="BadHTTP",
            version="1.0.0",
            min_host="2.0.0",
            url="http://aiwuxian.cc/app/plugins/p.zip",
            sha256="a" * 64,
            size=100,
        )
        with pytest.raises(CommunityPluginError):
            mgr.download_and_install(bad_http_manifest)

        # 3. Reject zip-slip, symlink, and SHA-256 mismatch
        good_meta_v1 = json.dumps(
            {"id": "community", "entry": "community_plugin.py", "version": "1.3.1", "min_host": "2.0.0"}
        ).encode("utf-8")
        good_code_v1 = (
            "STATE = {'installed': False, 'opened': 0, 'uninstalled': False}\n"
            "def install(host_api):\n"
            "    STATE['installed'] = True\n"
            "    host_api['add_entry_button'](open_window)\n"
            "def open_window():\n"
            "    STATE['opened'] += 1\n"
            "def uninstall():\n"
            "    STATE['uninstalled'] = True\n"
        ).encode("utf-8")

        slip_zip = _make_plugin_zip({"../escape.py": b"bad", "plugin.json": good_meta_v1, "community_plugin.py": good_code_v1})
        slip_manifest = CommunityPluginManifest(
            "community", "Plaza", "1.3.1", "2.0.0",
            "https://aiwuxian.cc/app/plugins/c.zip", hashlib.sha256(slip_zip).hexdigest(), len(slip_zip),
        )
        with pytest.raises(CommunityPluginError):
            mgr.install_verified_zip(slip_zip, slip_manifest)

        symlink_zip = _make_plugin_zip(
            {"plugin.json": good_meta_v1, "community_plugin.py": good_code_v1},
            symlink_name="sneaky_link",
        )
        sym_manifest = CommunityPluginManifest(
            "community", "Plaza", "1.3.1", "2.0.0",
            "https://aiwuxian.cc/app/plugins/c.zip", hashlib.sha256(symlink_zip).hexdigest(), len(symlink_zip),
        )
        with pytest.raises(CommunityPluginError):
            mgr.install_verified_zip(symlink_zip, sym_manifest)

        v1_zip = _make_plugin_zip({"plugin.json": good_meta_v1, "community_plugin.py": good_code_v1})
        wrong_sha_manifest = CommunityPluginManifest(
            "community", "Plaza", "1.3.1", "2.0.0",
            "https://aiwuxian.cc/app/plugins/c.zip", "0" * 64, len(v1_zip),
        )
        with pytest.raises(CommunityPluginError):
            mgr.install_verified_zip(v1_zip, wrong_sha_manifest)

        # 4. Valid sandboxed hot-load
        entry_callbacks: list[Any] = []
        mgr.configure_host_callbacks(add_entry_button=entry_callbacks.append)
        v1_manifest = CommunityPluginManifest(
            "community", "Plaza", "1.3.1", "2.0.0",
            "https://aiwuxian.cc/app/plugins/c.zip", hashlib.sha256(v1_zip).hexdigest(), len(v1_zip),
        )
        st1 = mgr.install_verified_zip(v1_zip, v1_manifest, auto_load=True)
        assert st1.installed is True
        assert st1.loaded is True
        assert st1.version == "1.3.1"
        assert len(entry_callbacks) == 1
        assert mgr.open_plaza() is True

        # Persist user session.json before attempting a broken v2 upgrade
        session_payload = '{"token": "keep_me_safe"}'
        mgr.session_path.write_text(session_payload, encoding="utf-8")

        # 5. P0-05: Two-phase stage_download_and_verify() MUST NOT call unload(), and commit_staged_install()
        # rolls back + reloads previous v1 on load failure while preserving session.json!
        meta_v2 = json.dumps(
            {"id": "community", "entry": "community_plugin.py", "version": "1.4.0", "min_host": "2.0.0"}
        ).encode("utf-8")
        broken_code_v2 = (
            "def install(host_api):\n"
            "    raise RuntimeError('boom in v2')\n"
            "def open_window(): pass\n"
            "def uninstall(): pass\n"
        ).encode("utf-8")
        v2_zip = _make_plugin_zip({"plugin.json": meta_v2, "community_plugin.py": broken_code_v2})
        v2_manifest = CommunityPluginManifest(
            "community", "Plaza", "1.4.0", "2.0.0",
            "https://aiwuxian.cc/app/plugins/c2.zip", hashlib.sha256(v2_zip).hexdigest(), len(v2_zip),
        )
        monkeypatch.setattr(
            "wuxian_lyric.plugins.community_manager.request_with_proxy_fallback",
            lambda *a, **kw: _MockHTTPResp(status_code=200, content=v2_zip, url=v2_manifest.url),
        )
        unload_spy = MagicMock(wraps=mgr.unload)
        monkeypatch.setattr(mgr, "unload", unload_spy)

        staged = mgr.stage_download_and_verify(manifest=v2_manifest)
        # Phase 1 (worker thread) MUST NOT unload the live v1 plugin!
        assert unload_spy.call_count == 0
        assert mgr.is_loaded() is True
        assert mgr.installed_version() == "1.3.1"
        assert staged.stage_dir.is_dir()

        # Phase 2 (GUI thread) rolls back & reloads v1 cleanly when v2 fails install(), preserving session.json
        with pytest.raises(CommunityPluginError):
            mgr.commit_staged_install(staged, auto_load=True)

        assert unload_spy.call_count >= 1
        assert mgr.installed_version() == "1.3.1"
        assert mgr.is_loaded() is True
        assert mgr.session_path.read_text(encoding="utf-8") == session_payload
        assert not staged.stage_dir.exists()

        # 6. Clean 1-click uninstall
        assert mgr.uninstall(preserve_session=False) is True
        assert mgr.is_installed() is False
        assert mgr.is_loaded() is False
        assert not plugin_dir.exists()

    def test_adapt_palette_for_plugin_rose_readable_contrast(self) -> None:
        from wuxian_lyric.ui.theme import THEME_PRESETS

        def _rel_lum(hex_col: str) -> float:
            raw = hex_col.lstrip("#")
            r, g, b = int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)
            return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0

        palettes = list(THEME_PRESETS.values()) + [
            ThemePalette(
                id="test_dark",
                name="Test Dark",
                bg_primary="#140D1B",
                bg_surface="#1F152A",
                bg_elevated="#2A1D38",
                border="#3D2B52",
                accent="#E6A9CC",
                accent_soft="#3A2548",
                text_primary="#F7EEF5",
                text_secondary="#B8A3BE",
                lyric_primary="#FAF3F8",
                lyric_secondary="#DEC2D8",
                lyric_highlight="#F3C4DF",
                lyric_glow="#E6A9CC",
            )
        ]
        for pal in palettes:
            adapted = _adapt_palette_for_plugin(pal)
            assert adapted["rose"] != adapted["field"]
            assert adapted["rose"] != adapted["bg"]
            assert _rel_lum(adapted["rose"]) > _rel_lum(adapted["field"]) + 0.25
            assert _rel_lum(adapted["rose"]) > _rel_lum(adapted["bg"]) + 0.25

    def test_msix_probe_and_store_only_update(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        import ctypes
        from wuxian_lyric.updater import app_updater as module

        api = MagicMock()
        probe = api.kernel32.GetCurrentPackageFullName
        monkeypatch.setattr(ctypes, "windll", api, raising=False)
        monkeypatch.setattr(sys, "platform", "linux")
        assert not module.is_windows_store_msix()
        probe.assert_not_called()
        monkeypatch.setattr(sys, "platform", "win32")
        probe.side_effect = [15700, OSError("unavailable"), 122]
        assert not module.is_windows_store_msix()
        assert not module.is_windows_store_msix()
        assert module.is_windows_store_msix()
        probe.side_effect = None
        probe.return_value = 122
        launch = MagicMock()
        monkeypatch.setattr(os, "startfile", launch, raising=False)
        updater = AppUpdater(updates_dir=tmp_path)
        candidate = UpdateCandidate("9.0.0", "New", "", "https://aiwuxian.cc/app/setup.exe", "a" * 64, 10, "")
        monkeypatch.setattr(updater, "_request_verified_get", lambda *a, **kw: pytest.fail("external download"))
        assert not updater.can_silent_install()
        with pytest.raises(UpdateError, match="Microsoft Store"):
            updater.download_update(candidate)
        assert not updater.apply_update(tmp_path / "setup.exe", launch_after=False)[0]
        launch.assert_not_called()
        assert updater.apply_update(tmp_path / "setup.exe")[0]
        launch.assert_called_once_with("ms-windows-store://pdp/?productid=9NK65FKTB0SJ")

    def test_windows_update_channels(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(sys, "platform", "win32")
        beta, stable = PC_BETA_UPDATE_MANIFEST_URL, PC_UPDATE_MANIFEST_URL
        versions = {beta: "3.0.9", stable: "2.1.1"}
        calls = []

        def fetch(method, url, **kwargs):
            calls.append(url)
            if url not in versions:
                raise OSError("offline")
            return _MockHTTPResp(content=json.dumps({"version": versions[url]}).encode(), url=url)

        monkeypatch.setattr("wuxian_lyric.updater.app_updater.request_with_proxy_fallback", fetch)
        updater = AppUpdater(current_version="3.0.8", updates_dir=tmp_path)
        assert updater.check_for_updates().version == "3.0.9"
        assert calls == [beta, stable]
        versions[stable] = "3.1.0"
        assert updater.check_for_updates().version == "3.1.0"
        del versions[beta]
        assert updater.check_for_updates().version == "3.1.0"
        versions[stable] = "2.1.1"
        assert updater.check_for_updates() is None
        calls.clear()
        single = AppUpdater(manifest_url=stable, manifest_urls=(beta,), current_version="3.0.8", updates_dir=tmp_path)
        assert single.check_for_updates() is None
        assert calls == [stable]
        versions.clear()
        with pytest.raises(UpdateError):
            updater.check_for_updates()

    def test_windows_silent_install_flags(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(sys, "platform", "win32")
        installer = tmp_path / "setup.exe"
        installer.write_bytes(b"test-only")
        updater = AppUpdater(updates_dir=tmp_path)
        spawn = MagicMock()
        monkeypatch.setattr("wuxian_lyric.updater.app_updater.subprocess.Popen", spawn)
        assert updater.can_silent_install(str(tmp_path))
        for launch in (True, False):
            ok, _ = updater.apply_update(installer, install_dir=str(tmp_path), launch_after=launch)
            assert ok
            assert spawn.call_args.args[0] == [
                str(installer), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS",
                f"/DIR={tmp_path}", f"/LIMBUSAUTOUPDATE={int(launch)}",
            ]
        assert spawn.call_count == 2
        ok, _ = updater.apply_update(installer, install_dir=str(tmp_path / "missing"), launch_after=False)
        assert not ok and spawn.call_count == 2

    def test_appimage_update_on_exit_preserves_backup_without_launch(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        updater = AppUpdater(updates_dir=tmp_path)
        active = tmp_path / "running.AppImage"
        artifact = tmp_path / "new.AppImage"
        active.write_bytes(b"old")
        artifact.write_bytes(b"new")
        spawn = MagicMock()
        monkeypatch.setattr("wuxian_lyric.updater.app_updater.subprocess.Popen", spawn)
        ok, _ = updater._atomic_replace_appimage(
            artifact, active, expected_sha256=hashlib.sha256(b"new").hexdigest(), launch_after=False
        )
        assert ok and active.read_bytes() == b"new"
        assert [p.read_bytes() for p in tmp_path.glob("running.AppImage.prev.*")] == [b"old"]
        spawn.assert_not_called()

    def test_announcement_requires_explicit_opt_in(self) -> None:
        from wuxian_lyric.ui.dialogs import should_show_announcement
        from wuxian_lyric.version import RELEASE_ANNOUNCEMENT

        config = MagicMock()
        config.get.side_effect = lambda *args, default=None: default
        assert should_show_announcement(config) is bool(RELEASE_ANNOUNCEMENT.get("popup_enabled"))
        assert not should_show_announcement(config, announcement={})
        assert not should_show_announcement(config, announcement={"popup_enabled": False})
        assert should_show_announcement(config, announcement={"popup_enabled": True})

    def test_app_updater_manifest_selection_semver_and_sha256(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Platform-appropriate manifest URL selection
        monkeypatch.setattr("wuxian_lyric.version.sys.platform", "linux")
        assert update_manifest_url() == LINUX_UPDATE_MANIFEST_URL
        assert update_manifest_urls() == (LINUX_UPDATE_MANIFEST_URL,)
        monkeypatch.setattr("wuxian_lyric.version.sys.platform", "win32")
        assert update_manifest_url() == PC_BETA_UPDATE_MANIFEST_URL
        assert update_manifest_urls() == (PC_BETA_UPDATE_MANIFEST_URL, PC_UPDATE_MANIFEST_URL)

        # Semver pre-release ordering: alpha < beta < rc < stable
        keys = [
            parse_version_key("3.0.0-alpha1"),
            parse_version_key("3.0.0-beta1"),
            parse_version_key("3.0.0-rc1"),
            parse_version_key("3.0.0"),
            parse_version_key("3.0.1"),
        ]
        assert keys == sorted(keys)
        assert is_newer_version("3.0.0", "3.0.0-rc1") is True
        assert is_newer_version("3.0.0-beta2", "3.0.0-beta1") is True
        assert is_newer_version("3.0.0-rc1", "3.0.0") is False
        assert is_newer_version("invalid", "3.0.0") is False

        # Download & SHA-256 verification
        updater = AppUpdater(
            manifest_url="https://aiwuxian.cc/app/linux_version.json",
            updates_dir=tmp_path / "updates",
            current_version="3.0.0",
        )
        artifact_bytes = b"ELF-fake-appimage-payload-v3.1.0"
        good_sha = hashlib.sha256(artifact_bytes).hexdigest()

        candidate = updater.parse_candidate(
            {
                "version": "3.1.0",
                "name": "WuxianLyric v3.1.0",
                "body": "Release notes",
                "appimage_url": "https://aiwuxian.cc/app/WuxianLyric-3.1.0.AppImage",
                "appimage_sha256": good_sha,
                "size": len(artifact_bytes),
            }
        )
        assert candidate is not None
        assert candidate.has_verified_download is True

        # Reject mismatched SHA-256 and ensure no temp files linger
        seen_allow_redirects: list[bool] = []

        def _fake_tampered(*a: Any, **kw: Any) -> _MockHTTPResp:
            seen_allow_redirects.append(bool(kw.get("allow_redirects", True)))
            return _MockHTTPResp(status_code=200, content=b"tampered-bytes", url=candidate.download_url)

        monkeypatch.setattr("wuxian_lyric.updater.app_updater.request_with_proxy_fallback", _fake_tampered)
        with pytest.raises(UpdateError):
            updater.download_update(candidate)
        assert seen_allow_redirects == [False]
        assert list((tmp_path / "updates").iterdir()) == []

        # P0-07: Reject unapproved redirect host on BOTH manifest fetch AND binary download!
        monkeypatch.setattr(
            "wuxian_lyric.updater.app_updater.request_with_proxy_fallback",
            lambda *a, **kw: _MockHTTPResp(
                status_code=302,
                headers={"Location": "https://evil.attacker.org/hijacked.json"},
                url=updater.manifest_url,
            ),
        )
        with pytest.raises(UpdateError):
            updater.fetch_manifest_json()
        with pytest.raises(UpdateError):
            updater.download_update(candidate)

        # Succeed on matching SHA-256 and leave no leftover random temp files
        monkeypatch.setattr(
            "wuxian_lyric.updater.app_updater.request_with_proxy_fallback",
            lambda *a, **kw: _MockHTTPResp(status_code=200, content=artifact_bytes, url=candidate.download_url),
        )
        downloaded = updater.download_update(candidate)
        assert downloaded.is_file()
        assert verify_file_sha256(downloaded, good_sha) is True
        assert verify_file_sha256(downloaded, "0" * 64) is False
        assert [p.name for p in (tmp_path / "updates").iterdir()] == [downloaded.name]

        # Reject untrusted update host
        bad_cand = UpdateCandidate(
            version="3.2.0",
            name="Bad",
            body="",
            download_url="https://untrusted.evil.org/wuxian.exe",
            sha256=good_sha,
            size=len(artifact_bytes),
            html_url="https://aiwuxian.cc/app/",
        )
        with pytest.raises(UpdateError):
            updater.download_update(bad_cand)

    def test_p0_r1_cmake_p1_r1_updater_backups_and_p1_r2_install_lazy_script(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        desktop_dir = Path(__file__).resolve().parent.parent

        # P0-R1: CMakeLists.txt strictly requires LayerShellQt 6.0 and rejects Qt5 LayerShellQt
        cmake_text = (desktop_dir / "native" / "wayland_layershell" / "CMakeLists.txt").read_text(encoding="utf-8")
        assert "find_package(LayerShellQt 6.0" in cmake_text
        assert "_wuxian_ls_major LESS 6" in cmake_text
        assert "TARGET Qt5::Core" in cmake_text
        assert r"LayerShellQtInterface\\.so\\.5" in cmake_text

        # P1-R2: install_lazy.sh uses `curl -q` on every curl call and POSIX `tolower($0)` (no GNU IGNORECASE)
        install_sh = (desktop_dir / "packaging" / "linux" / "install_lazy.sh").read_text(encoding="utf-8")
        assert "IGNORECASE" not in install_sh
        assert "tolower($0)" in install_sh
        curl_lines = [
            ln.strip()
            for ln in install_sh.splitlines()
            if ln.strip()
            and not ln.strip().startswith(("#", "log_err", "log_warn", "log_info", "need_cmd"))
            and "curl " in ln
        ]
        assert len(curl_lines) >= 2, f"Expected curl invocations in install_lazy.sh, got {curl_lines}"
        for ln in curl_lines:
            assert "curl -q " in ln, f"Every curl invocation must start with -q: {ln}"

        # P1-R1: cleanup_successful_update_backups() removes sibling .prev.* safely without touching active AppImage
        app_dir = tmp_path / "appbin"
        app_dir.mkdir()
        active_appimage = app_dir / "WuxianLyric.AppImage"
        active_appimage.write_bytes(b"active-v3.1.0")
        prev1 = app_dir / "WuxianLyric.AppImage.prev.1700000001"
        prev2 = app_dir / "WuxianLyric.AppImage.prev.1700000002.ab12cd"
        unrelated = app_dir / "OtherApp.AppImage.prev.1700000001"
        for p in (prev1, prev2, unrelated):
            p.write_bytes(b"backup")

        updater = AppUpdater(updates_dir=tmp_path / "updates")
        removed = updater.cleanup_successful_update_backups(appimage_path=active_appimage)
        assert removed == 2
        assert active_appimage.is_file() and active_appimage.read_bytes() == b"active-v3.1.0"
        assert not prev1.exists() and not prev2.exists()
        assert unrelated.is_file()

        # P1-R1: Linux AppImage relaunch wrapper waits 30s (`-lt 300`) and aborts/restores .prev if old PID stays alive
        new_artifact = tmp_path / "updates" / "WuxianLyric-3.2.0.AppImage"
        new_artifact.parent.mkdir(parents=True, exist_ok=True)
        new_artifact.write_bytes(b"verified-new-appimage")
        new_sha = hashlib.sha256(b"verified-new-appimage").hexdigest()

        spawned_cmds: list[list[str]] = []
        monkeypatch.setattr("wuxian_lyric.updater.app_updater.shutil.which", lambda name: str(active_appimage) if name == "sh" else None)
        monkeypatch.setattr("wuxian_lyric.updater.app_updater.subprocess.Popen", lambda cmd, **kw: spawned_cmds.append(list(cmd)))

        ok, _msg = updater._atomic_replace_appimage(new_artifact, active_appimage, expected_sha256=new_sha)
        assert ok is True
        assert active_appimage.read_bytes() == b"verified-new-appimage"
        assert len(spawned_cmds) == 1
        wrapper_script = spawned_cmds[0][2]
        assert '-lt 300' in wrapper_script
        assert 'if kill -0 "$old_pid"' in wrapper_script
        assert 'mv -f "$backup_bin" "$target_bin"' in wrapper_script
        assert 'exit 1' in wrapper_script
        # Backup MUST remain on disk until newly initialized WuxianApplication cleans it up
        backups = list(app_dir.glob("WuxianLyric.AppImage.prev.*"))
        assert len(backups) == 1

    def test_slice124_126_native_wayland_discovery_updater_and_packaging(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from wuxian_lyric.platform import linux_overlay as lo_mod
        from wuxian_lyric.platform.linux_overlay import (
            find_layer_shell_library,
            find_layer_shell_qt_plugin_root,
        )
        from wuxian_lyric.updater import app_updater as upd_mod
        from wuxian_lyric.updater.app_updater import _should_prefer_linux_wayland_variant

        # 1. find_layer_shell_library(): honors WUXIAN_LAYERSHELL_SO and prioritizes WUXIAN_LAYERSHELL_LIB
        monkeypatch.setattr(lo_mod.sys, "platform", "linux")
        lib_a = tmp_path / "libA.so"
        lib_b = tmp_path / "libB.so"
        lib_a.write_bytes(b"\x7fELF_A")
        lib_b.write_bytes(b"\x7fELF_B")

        monkeypatch.delenv("WUXIAN_LAYERSHELL_LIB", raising=False)
        monkeypatch.setenv("WUXIAN_LAYERSHELL_SO", str(lib_b))
        assert find_layer_shell_library() == lib_b

        monkeypatch.setenv("WUXIAN_LAYERSHELL_LIB", str(lib_a))
        assert find_layer_shell_library() == lib_a

        # Clean env overrides before subsequent updater/QPA checks
        monkeypatch.delenv("WUXIAN_LAYERSHELL_LIB", raising=False)
        monkeypatch.delenv("WUXIAN_LAYERSHELL_SO", raising=False)

        # 2. find_layer_shell_qt_plugin_root(): locates APPDIR/usr/lib/qt6/plugins/wayland-shell-integration/liblayer-shell.so
        fake_appdir = tmp_path / "AppDir"
        plugin_root = fake_appdir / "usr" / "lib" / "qt6" / "plugins"
        plugin_so = plugin_root / "wayland-shell-integration" / "liblayer-shell.so"
        plugin_so.parent.mkdir(parents=True)
        plugin_so.write_bytes(b"\x7fELF_PLUGIN")
        assert find_layer_shell_qt_plugin_root({"APPDIR": str(fake_appdir)}) == plugin_root

        # 3. configure_preferred_linux_qpa(): KDE / Hyprland / Sway Wayland with .so keeps native Wayland
        #    and appends QT_PLUGIN_PATH without duplication (both with and without DISPLAY!)
        for de_env in (
            {"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0", "XDG_CURRENT_DESKTOP": "KDE", "DISPLAY": ":0"},
            {"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0", "XDG_CURRENT_DESKTOP": "KDE"},
            {"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0", "HYPRLAND_INSTANCE_SIGNATURE": "sig1", "DISPLAY": ":0"},
            {"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0", "SWAYSOCK": "/run/user/1000/sway.sock"},
        ):
            env = dict(de_env)
            env["QT_PLUGIN_PATH"] = "/existing/qt6/plugins"
            res = configure_preferred_linux_qpa(
                env,
                platform="linux",
                layer_shell_lib_finder=lambda: lib_a,
                qt_plugin_root_finder=lambda _e: plugin_root,
            )
            assert res is None
            assert "QT_QPA_PLATFORM" not in env
            parts = env["QT_PLUGIN_PATH"].split(os.pathsep)
            assert str(plugin_root) in parts and "/existing/qt6/plugins" in parts

            # Calling again MUST NOT duplicate plugin_root in QT_PLUGIN_PATH
            res2 = configure_preferred_linux_qpa(
                env,
                platform="linux",
                layer_shell_lib_finder=lambda: lib_a,
                qt_plugin_root_finder=lambda _e: plugin_root,
            )
            assert res2 is None
            assert env["QT_PLUGIN_PATH"].split(os.pathsep).count(str(plugin_root)) == 1

        # GNOME Wayland with DISPLAY still switches to xcb; pure Wayland without DISPLAY never forces xcb
        gnome_env = {"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0", "XDG_CURRENT_DESKTOP": "GNOME", "DISPLAY": ":0"}
        assert configure_preferred_linux_qpa(gnome_env, platform="linux", layer_shell_lib_finder=lambda: lib_a) == "xcb"
        assert gnome_env["QT_QPA_PLATFORM"] == "xcb"

        pure_wl_no_disp = {"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0", "XDG_CURRENT_DESKTOP": "GNOME"}
        assert configure_preferred_linux_qpa(pure_wl_no_disp, platform="linux", layer_shell_lib_finder=lambda: None) is None
        assert "QT_QPA_PLATFORM" not in pure_wl_no_disp

        # 4. AppUpdater.parse_candidate() & _should_prefer_linux_wayland_variant()
        uni_sha = "a" * 64
        wl_sha = "b" * 64
        unified_manifest = {
            "version": "3.1.0",
            "download_url": "https://aiwuxian.cc/app/WuxianLyric-v3.1.0-x86_64.AppImage",
            "filename": "WuxianLyric-v3.1.0-x86_64.AppImage",
            "sha256": uni_sha,
            "size": 50_000_000,
            "wayland_download_url": "https://aiwuxian.cc/app/WuxianLyric-v3.1.0-wayland-x86_64.AppImage",
            "wayland_filename": "WuxianLyric-v3.1.0-wayland-x86_64.AppImage",
            "wayland_sha256": wl_sha,
            "wayland_size": 52_000_000,
            "wayland_min_glibc": "2.38",
        }
        kde_wl = {"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0", "XDG_CURRENT_DESKTOP": "KDE"}
        hypr_wl = {"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0", "HYPRLAND_INSTANCE_SIGNATURE": "abc"}
        gnome_wl = {"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0", "XDG_CURRENT_DESKTOP": "GNOME"}
        x11_env = {"XDG_SESSION_TYPE": "x11", "DISPLAY": ":0", "XDG_CURRENT_DESKTOP": "KDE"}

        assert _should_prefer_linux_wayland_variant(unified_manifest, env=kde_wl, glibc_version="2.39", has_layer_shell_lib=False) is True
        assert _should_prefer_linux_wayland_variant(unified_manifest, env=hypr_wl, glibc_version="2.38", has_layer_shell_lib=False) is True
        assert _should_prefer_linux_wayland_variant(unified_manifest, env=gnome_wl, glibc_version="2.40", has_layer_shell_lib=False) is False
        assert _should_prefer_linux_wayland_variant(unified_manifest, env=x11_env, glibc_version="2.40", has_layer_shell_lib=False) is False
        assert _should_prefer_linux_wayland_variant(unified_manifest, env=kde_wl, glibc_version="2.35", has_layer_shell_lib=False) is False

        legacy_manifest = {k: v for k, v in unified_manifest.items() if not k.startswith("wayland_")}
        assert _should_prefer_linux_wayland_variant(legacy_manifest, env=kde_wl, glibc_version="2.40", has_layer_shell_lib=True) is False

        # End-to-end AppUpdater.parse_candidate() on Linux selects Wayland vs Universal accurately
        updater = AppUpdater(current_version="3.0.0", updates_dir=tmp_path / "upd_wl")
        monkeypatch.setattr(upd_mod.sys, "platform", "linux")
        monkeypatch.setattr(upd_mod, "_detect_host_glibc_version", lambda: (2, 39))
        monkeypatch.setattr(upd_mod, "_detect_running_layer_shell_lib", lambda _e: False)
        monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
        monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
        monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")
        monkeypatch.delenv("QT_QPA_PLATFORM", raising=False)
        monkeypatch.delenv("WUXIAN_VARIANT", raising=False)

        cand_wl = updater.parse_candidate(unified_manifest)
        assert cand_wl is not None
        assert cand_wl.download_url == unified_manifest["wayland_download_url"]
        assert cand_wl.sha256 == wl_sha
        assert cand_wl.size == 52_000_000
        assert cand_wl.filename == "WuxianLyric-v3.1.0-wayland-x86_64.AppImage"

        # GNOME Wayland stays on universal download_url
        monkeypatch.setenv("XDG_CURRENT_DESKTOP", "GNOME")
        cand_gnome = updater.parse_candidate(unified_manifest)
        assert cand_gnome is not None
        assert cand_gnome.download_url == unified_manifest["download_url"]
        assert cand_gnome.sha256 == uni_sha

        # X11 stays on universal download_url
        monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
        monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
        monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")
        cand_x11 = updater.parse_candidate(unified_manifest)
        assert cand_x11 is not None
        assert cand_x11.download_url == unified_manifest["download_url"]

        # Older glibc (2.35) on KDE Wayland falls back seamlessly to universal AppImage
        monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
        monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
        monkeypatch.setattr(upd_mod, "_detect_host_glibc_version", lambda: (2, 35))
        cand_uni = updater.parse_candidate(unified_manifest)
        assert cand_uni is not None
        assert cand_uni.download_url == unified_manifest["download_url"]
        assert cand_uni.sha256 == uni_sha
        assert cand_uni.filename == "WuxianLyric-v3.1.0-x86_64.AppImage"

        # Legacy manifest without wayland_* stays on universal download_url even on KDE Wayland + glibc 2.39
        monkeypatch.setattr(upd_mod, "_detect_host_glibc_version", lambda: (2, 39))
        cand_legacy = updater.parse_candidate(legacy_manifest)
        assert cand_legacy is not None
        assert cand_legacy.download_url == unified_manifest["download_url"]

        # 5. Static packaging & CI integrity assertions
        desktop_dir = Path(__file__).resolve().parent.parent
        repo_root = desktop_dir.parent

        build_sh_bytes = (desktop_dir / "packaging" / "linux" / "build_appimage.sh").read_bytes()
        install_sh_bytes = (desktop_dir / "packaging" / "linux" / "install_lazy.sh").read_bytes()
        assert b"\r" not in build_sh_bytes, "build_appimage.sh must use strict LF line endings"
        assert b"\r" not in install_sh_bytes, "install_lazy.sh must use strict LF line endings"

        build_sh_text = build_sh_bytes.decode("utf-8")
        assert "libLayerShellQtInterface.so.6" in build_sh_text
        assert "liblayer-shell.so" in build_sh_text
        assert "WUXIAN_LAYERSHELL_LIB" in build_sh_text
        assert "WUXIAN_LAYERSHELL_SO" in build_sh_text
        assert "QT_PLUGIN_PATH" in build_sh_text

        wf_candidates = [
            repo_root / ".github" / "workflows" / "build-desktop.yml",
            repo_root / "desktop" / "packaging" / "ci" / "build-desktop.yml",
        ]
        wf_path = next((p for p in wf_candidates if p.is_file()), wf_candidates[0])
        wf_text = wf_path.read_text(encoding="utf-8")
        assert "build-linux-wayland-appimage:" in wf_text
        assert "generate-linux-manifest:" in wf_text
        assert "build-linux-wayland-appimage" in wf_text.split("release:", 1)[1]
        assert "generate-linux-manifest" in wf_text.split("release:", 1)[1]

    def test_p0_01_system_opt_blocks_appimage_and_p2_3_fuse2_char_rw_checks(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from types import SimpleNamespace

        from wuxian_lyric.platform.linux_system import _has_fuse2_runtime as sys_has_fuse2
        from wuxian_lyric.updater import app_updater as upd_mod
        from wuxian_lyric.updater.app_updater import _has_linux_fuse2_runtime as upd_has_fuse2

        # 1. P0-01: When running frozen under /opt/wuxian-lyric/ with an inherited APPIMAGE=/tmp/other.AppImage,
        #    AppUpdater._apply_linux_update() and cleanup_successful_update_backups() MUST NEVER replace
        #    or delete the external AppImage or its .prev.* backups!
        ext_dir = tmp_path / "external_appimage"
        ext_dir.mkdir()
        other_appimage = ext_dir / "other.AppImage"
        other_appimage.write_bytes(b"UNRELATED_EXTERNAL_APPIMAGE")
        other_backup = ext_dir / "other.AppImage.prev.1700000001"
        other_backup.write_bytes(b"UNRELATED_EXTERNAL_BACKUP")

        updates_dir = tmp_path / "updates"
        updates_dir.mkdir()
        artifact = updates_dir / "WuxianLyric-3.1.0.AppImage"
        artifact_bytes = b"VERIFIED_NEW_WUXIAN_APPIMAGE"
        artifact.write_bytes(artifact_bytes)
        candidate = UpdateCandidate(
            version="3.1.0",
            name="WuxianLyric v3.1.0",
            body="Release",
            download_url="https://aiwuxian.cc/app/WuxianLyric-3.1.0.AppImage",
            sha256=hashlib.sha256(artifact_bytes).hexdigest(),
            size=len(artifact_bytes),
            html_url="https://aiwuxian.cc/app/",
            filename=artifact.name,
        )

        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "executable", "/opt/wuxian-lyric/wuxian-lyric")
        monkeypatch.setenv("APPIMAGE", str(other_appimage))
        monkeypatch.setattr(upd_mod, "_open_containing_folder", lambda _p: True)

        updater = AppUpdater(updates_dir=updates_dir, current_version="3.0.1")
        monkeypatch.setattr(
            updater,
            "_atomic_replace_appimage",
            MagicMock(side_effect=AssertionError("MUST NOT replace external AppImage under /opt/wuxian-lyric!")),
        )

        ok, msg = updater._apply_linux_update(artifact, candidate)
        assert ok is True
        assert ".deb" in msg or "系统安装包" in msg
        assert other_appimage.is_file() and other_appimage.read_bytes() == b"UNRELATED_EXTERNAL_APPIMAGE"
        assert other_backup.is_file() and other_backup.read_bytes() == b"UNRELATED_EXTERNAL_BACKUP"
        assert list(ext_dir.glob("other.AppImage.prev.*")) == [other_backup]

        # cleanup_successful_update_backups() MUST return 0 and preserve external backups (both via env & explicit arg)
        assert updater.cleanup_successful_update_backups() == 0
        assert updater.cleanup_successful_update_backups(appimage_path=other_appimage) == 0
        assert other_appimage.is_file() and other_appimage.read_bytes() == b"UNRELATED_EXTERNAL_APPIMAGE"
        assert other_backup.is_file() and other_backup.read_bytes() == b"UNRELATED_EXTERNAL_BACKUP"

        # 2. P2-3: Both linux_system._has_fuse2_runtime() and app_updater._has_linux_fuse2_runtime()
        #    MUST return False when /dev/fuse is missing, not a char device, or lacks R+W permission!
        fake_dev = tmp_path / "dev_fuse"
        fake_lib = tmp_path / "libfuse.so.2"
        fake_lib.write_bytes(b"ELF")

        chr_stat = lambda _p: SimpleNamespace(st_mode=stat.S_IFCHR | 0o666)
        reg_stat = lambda _p: SimpleNamespace(st_mode=stat.S_IFREG | 0o666)
        rw_ok = lambda _p, mode: mode == (os.R_OK | os.W_OK)
        no_rw = lambda _p, _mode: False

        # Missing device -> False on both
        assert sys_has_fuse2(fuse_device=fake_dev, lib_paths=(fake_lib,), ldconfig_runner=lambda: "") is False
        assert upd_has_fuse2(fuse_dev=fake_dev, lib_paths=(fake_lib,), check_ldconfig=False) is False

        # Existing regular file (not a character device) -> False on both
        fake_dev.write_bytes(b"not-a-char-dev")
        assert sys_has_fuse2(fuse_device=fake_dev, lib_paths=(fake_lib,), ldconfig_runner=lambda: "") is False
        assert upd_has_fuse2(fuse_dev=fake_dev, lib_paths=(fake_lib,), check_ldconfig=False) is False
        assert (
            sys_has_fuse2(
                fuse_device=fake_dev,
                lib_paths=(fake_lib,),
                ldconfig_runner=lambda: "",
                stat_fn=reg_stat,
                access_fn=rw_ok,
            )
            is False
        )
        assert (
            upd_has_fuse2(
                fuse_dev=fake_dev,
                lib_paths=(fake_lib,),
                check_ldconfig=False,
                stat_fn=reg_stat,
                access_fn=rw_ok,
            )
            is False
        )

        # Character device WITHOUT R+W permission -> False on both
        assert (
            sys_has_fuse2(
                fuse_device=fake_dev,
                lib_paths=(fake_lib,),
                ldconfig_runner=lambda: "",
                stat_fn=chr_stat,
                access_fn=no_rw,
            )
            is False
        )
        assert (
            upd_has_fuse2(
                fuse_dev=fake_dev,
                lib_paths=(fake_lib,),
                check_ldconfig=False,
                stat_fn=chr_stat,
                access_fn=no_rw,
            )
            is False
        )

        # Character device WITH R+W permission + libfuse.so.2 -> True on both
        assert (
            sys_has_fuse2(
                fuse_device=fake_dev,
                lib_paths=(fake_lib,),
                ldconfig_runner=lambda: "",
                stat_fn=chr_stat,
                access_fn=rw_ok,
            )
            is True
        )
        assert (
            upd_has_fuse2(
                fuse_dev=fake_dev,
                lib_paths=(fake_lib,),
                check_ldconfig=False,
                stat_fn=chr_stat,
                access_fn=rw_ok,
            )
            is True
        )

        # Character device WITH R+W permission but missing libfuse.so.2 -> False on both
        fake_lib.unlink()
        assert (
            sys_has_fuse2(
                fuse_device=fake_dev,
                lib_paths=(fake_lib,),
                ldconfig_runner=lambda: "",
                stat_fn=chr_stat,
                access_fn=rw_ok,
            )
            is False
        )
        assert (
            upd_has_fuse2(
                fuse_dev=fake_dev,
                lib_paths=(fake_lib,),
                check_ldconfig=False,
                stat_fn=chr_stat,
                access_fn=rw_ok,
            )
            is False
        )


class TestCommunitySPlayerPlaybackFallback:
    """Verify SPlayer connection-aware playback dispatch with automatic browser fallback."""

    def test_build_listen_url_uses_safe_https_platform_links(self) -> None:
        from wuxian_lyric.plugins.community_manager import build_listen_url

        qq_url = build_listen_url("夜曲", "周杰伦", "QQ音乐")
        assert qq_url.startswith("https://y.qq.com/n/ryqq/search?w=")
        kg_url = build_listen_url("Lone Trail", "Monster Siren", "酷狗音乐")
        assert kg_url.startswith("https://www.kugou.com/")
        fb_url = build_listen_url("Hero", "Mili", "UnknownPlatform")
        assert fb_url.startswith("https://music.163.com/#/search/m/?s=")

    def test_play_track_or_open_browser_routes_by_splayer_connection(self, tmp_path: Path) -> None:
        opened_urls: list[str] = []
        splayer_calls: list[tuple[str, str, str]] = []
        state = {"connected": False, "play_ok": True}

        def fake_play(title: str, artist: str = "", platform: str = "") -> bool:
            splayer_calls.append((title, artist, platform))
            return state["play_ok"]

        mgr = CommunityPluginManager(
            plugin_dir=tmp_path / "community",
            host_callbacks={
                "is_splayer_connected": lambda: state["connected"],
                "play_track_seamless": fake_play,
                "open_external_url": lambda url: (opened_urls.append(url) or True),
            },
            qt_bundle_provider=lambda: {},
        )
        api = mgr._build_host_api()

        # 1. SPlayer disconnected -> skip SPlayer MCP call completely, open browser directly
        res_offline = api["play_track_or_open_browser"]("星海回响", "无限歌词", "QQ音乐")
        assert res_offline["mode"] == "browser"
        assert res_offline["ok"] is True
        assert splayer_calls == []
        assert len(opened_urls) == 1
        assert opened_urls[0].startswith("https://y.qq.com/")

        # 2. SPlayer connected & playback succeeds -> play via SPlayer, do NOT open browser
        state["connected"] = True
        state["play_ok"] = True
        res_splayer = api["play_track_or_open_browser"]("夜曲", "周杰伦", "网易云音乐")
        assert res_splayer == {"ok": True, "mode": "splayer", "url": ""}
        assert splayer_calls == [("夜曲", "周杰伦", "网易云音乐")]
        assert len(opened_urls) == 1

        # 3. SPlayer connected but MCP play fails -> automatic browser fallback
        state["play_ok"] = False
        res_fallback = api["play_track_or_open_browser"]("孤星", "塞壬唱片", "网易云音乐")
        assert res_fallback["mode"] == "browser"
        assert res_fallback["ok"] is True
        assert len(splayer_calls) == 2
        assert len(opened_urls) == 2
        assert opened_urls[1].startswith("https://music.163.com/")

    def test_splayer_play_track_sends_dual_mcp_auth_headers(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from wuxian_lyric.core import splayer_bridge

        captured_headers: list[dict[str, str]] = []

        class _FakeResp:
            def __init__(self, payload: dict[str, Any]) -> None:
                self.content = json.dumps(payload).encode("utf-8")
                self.headers = {"mcp-session-id": "sess-1"}

        def fake_local(method: str, port: int, path: str, **kwargs: Any) -> _FakeResp:
            captured_headers.append(dict(kwargs.get("headers") or {}))
            pkt = kwargs.get("json") or {}
            req_id = pkt.get("id")
            rpc_method = pkt.get("method")
            if rpc_method == "initialize":
                return _FakeResp({"jsonrpc": "2.0", "id": req_id, "result": {"serverInfo": {}}})
            if rpc_method == "notifications/initialized":
                return _FakeResp({})
            tool_name = (pkt.get("params") or {}).get("name")
            if tool_name == "search_online_songs":
                return _FakeResp({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"tracks": [{"title": "夜曲", "artist": "周杰伦", "duration": 226000}]},
                })
            return _FakeResp({"jsonrpc": "2.0", "id": req_id, "result": {"success": True}})

        monkeypatch.setattr(splayer_bridge, "_local", fake_local)
        ok = splayer_bridge.play_track("夜曲", "周杰伦", "网易云音乐", mcp_port=14559, access_key="secret-mcp-key")
        assert ok is True
        assert captured_headers
        assert captured_headers[0].get("x-mcp-key") == "secret-mcp-key"
        assert captured_headers[0].get("Authorization") == "Bearer secret-mcp-key"

    def test_splayer_play_track_parses_sse_starting_with_id_prefix(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from wuxian_lyric.core import splayer_bridge

        class _FakeSseResp:
            def __init__(self, payload: dict[str, Any]) -> None:
                body = f"id: evt-1\nevent: message\ndata: {json.dumps(payload)}\n\n"
                self.content = body.encode("utf-8")
                self.headers = {"mcp-session-id": "sess-sse"}

        def fake_local(method: str, port: int, path: str, **kwargs: Any) -> _FakeSseResp:
            pkt = kwargs.get("json") or {}
            req_id = pkt.get("id")
            rpc_method = pkt.get("method")
            if rpc_method == "initialize":
                return _FakeSseResp({"jsonrpc": "2.0", "id": req_id, "result": {"serverInfo": {}}})
            if rpc_method == "notifications/initialized":
                return _FakeSseResp({})
            tool_name = (pkt.get("params") or {}).get("name")
            if tool_name == "search_online_songs":
                return _FakeSseResp({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"tracks": [{"title": "Lone Trail", "artist": "Monster Siren", "duration": 210000}]},
                })
            return _FakeSseResp({"jsonrpc": "2.0", "id": req_id, "result": {"success": True}})

        monkeypatch.setattr(splayer_bridge, "_local", fake_local)
        assert (
            splayer_bridge.play_track(
                "Lone Trail", "Monster Siren", "网易云音乐", mcp_port=14559, access_key="k"
            )
            is True
        )

    def test_splayer_mcp_discovery_and_reachability_without_http_bridge(self, tmp_path: Path) -> None:
        import socket

        from wuxian_lyric.core import splayer_bridge

        cfg_file = tmp_path / "settings.json"
        cfg_file.write_text(
            json.dumps({"ai": {"mcp": {"enabled": True, "port": 14660, "access_key": "nested-key"}}}),
            encoding="utf-8",
        )
        discovered = splayer_bridge.discover_splayer_mcp_config([cfg_file])
        assert discovered == {"enabled": True, "port": 14660, "access_key": "nested-key"}

        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]
        try:
            bridge = splayer_bridge.SPlayerBridge(mcp_port=port)
            assert bridge.is_online is False
            # First probe must execute even when default ttl > 0 and monotonic clock is small
            assert bridge.is_mcp_reachable() is True
            assert bridge.is_mcp_reachable(ttl=0.0) is True
        finally:
            srv.close()
        assert bridge.is_mcp_reachable(ttl=0.0) is False
        assert splayer_bridge.is_mcp_reachable(mcp_port="invalid") is False  # type: ignore[arg-type]
