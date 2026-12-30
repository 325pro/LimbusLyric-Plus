"""Windows GSMTC (Global System Media Transport Controls) media tracker using optional winsdk/winrt."""

from __future__ import annotations

import asyncio
import datetime
import os
import sys
import threading
import time
from typing import Any
from urllib.parse import urlparse

from ..core.web_bridge import clean_web_track_metadata
from ..logging_util import get_logger
from ..models import PlaybackSnapshot, TrackInfo
from .base import (
    MediaTracker,
    is_browser_app,
    is_video_or_chat_app,
    session_matches_player_filter,
)

_SessionManagerCls: Any = None
_HAS_GSMTC = False

if sys.platform == "win32":
    try:
        from winsdk.windows.media.control import (  # type: ignore[import-not-found]
            GlobalSystemMediaTransportControlsSessionManager as _WinSdkManager,
        )

        _SessionManagerCls = _WinSdkManager
        _HAS_GSMTC = True
    except Exception:
        try:
            from winrt.windows.media.control import (  # type: ignore[import-not-found]
                GlobalSystemMediaTransportControlsSessionManager as _WinRtManager,
            )

            _SessionManagerCls = _WinRtManager
            _HAS_GSMTC = True
        except Exception:
            _SessionManagerCls = None
            _HAS_GSMTC = False

# GSMTC GlobalSystemMediaTransportControlsSessionPlaybackStatus constants
_GSMTC_STATUS_CLOSED = 0
_GSMTC_STATUS_OPENED = 1
_GSMTC_STATUS_CHANGING = 2
_GSMTC_STATUS_STOPPED = 3
_GSMTC_STATUS_PLAYING = 4
_GSMTC_STATUS_PAUSED = 5
_GSMTC_ACTIVE_STATUSES = frozenset({_GSMTC_STATUS_PLAYING, _GSMTC_STATUS_PAUSED})

_SAFE_URI_SCHEMES = frozenset(
    {
        "http",
        "https",
        "spotify",
        "orpheus",
        "cloudmusic",
        "qqmusic",
        "kugou",
        "splayer",
        "cider",
        "file",
    }
)

# (token, friendly_name, source_platform, is_browser)
_KNOWN_WINDOWS_AUMIDS: tuple[tuple[str, str, str, bool], ...] = (
    ("splayer", "SPlayer", "splayer", False),
    ("cloudmusic", "网易云音乐", "netease", False),
    ("netease", "网易云音乐", "netease", False),
    ("orpheus", "网易云音乐", "netease", False),
    ("yesplaymusic", "YesPlayMusic", "netease", False),
    ("qqmusic", "QQ音乐", "qq", False),
    ("kgmusic", "酷狗音乐", "kugou", False),
    ("kugou", "酷狗音乐", "kugou", False),
    ("kuwo", "酷我音乐", "smtc", False),
    ("spotify", "Spotify", "spotify", False),
    ("applemusic", "Apple Music", "smtc", False),
    ("cider", "Cider", "smtc", False),
    ("lx-music", "LX Music", "smtc", False),
    ("foobar2000", "foobar2000", "smtc", False),
    ("aimp", "AIMP", "smtc", False),
    ("musicbee", "MusicBee", "smtc", False),
    ("potplayer", "PotPlayer", "smtc", False),
    ("vlc", "VLC", "smtc", False),
    ("mpv", "mpv", "smtc", False),
    ("msedge", "Microsoft Edge", "smtc", True),
    ("chrome", "Chrome", "smtc", True),
    ("chromium", "Chromium", "smtc", True),
    ("firefox", "Firefox", "smtc", True),
    ("brave", "Brave", "smtc", True),
    ("opera", "Opera", "smtc", True),
)


def map_windows_aumid(aumid: str) -> tuple[str, str, bool]:
    """Map Windows AUMID (`source_app_user_model_id`) to `(friendly_name, source_platform, is_browser)`."""
    raw = str(aumid or "").strip()
    low = raw.lower()
    for token, friendly, platform_id, is_browser in _KNOWN_WINDOWS_AUMIDS:
        if token in low:
            return friendly, platform_id, is_browser
    if not raw:
        return "Windows Media", "smtc", False
    base = raw.split("!")[0]
    base = os.path.basename(base)
    if base.lower().endswith(".exe"):
        base = base[:-4]
    return base or raw, "smtc", False


def _timespan_to_ms(value: Any) -> int:
    if value is None:
        return 0
    if isinstance(value, datetime.timedelta):
        return max(0, int(value.total_seconds() * 1000))
    duration = getattr(value, "duration", None)
    if duration is not None:
        try:
            return max(0, int(int(duration) // 10_000))
        except (TypeError, ValueError):
            return 0
    return 0


def _status_to_int(status: Any) -> int:
    try:
        return int(status)
    except (TypeError, ValueError):
        val = getattr(status, "value", None)
        try:
            return int(val) if val is not None else 0
        except (TypeError, ValueError):
            return 0


def _safe_playback_type(obj: Any) -> int:
    """WinRT may lazily import Windows.Media when reading this optional enum."""
    try:
        return _status_to_int(getattr(obj, "playback_type", 0))
    except Exception:
        return 0


class WindowsMediaTracker(MediaTracker):
    """Background asyncio helper polling Windows GSMTC sessions cleanly off the UI thread."""

    def __init__(self, *, poll_interval_s: float = 0.35) -> None:
        self._poll_interval_s = max(0.15, float(poll_interval_s))
        self._lock = threading.RLock()
        self._latest_snapshot: PlaybackSnapshot | None = None
        self._players: list[str] = []
        self._last_active_aumid: str = ""
        self._last_accepted_app_id: str = ""
        self._next_session_warning = 0.0
        self._selected_player: str = "generic_music"
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._started = False
        self._available = sys.platform == "win32" and _HAS_GSMTC

    @property
    def is_available(self) -> bool:
        return self._available

    def set_player_filter(self, selected_player: str = "generic_music") -> None:
        normalized = str(selected_player or "generic_music").strip().lower() or "generic_music"
        with self._lock:
            if normalized != self._selected_player:
                self._selected_player = normalized
                self._latest_snapshot = None
                self._last_active_aumid = ""
                self._last_accepted_app_id = ""

    def _ensure_started(self) -> None:
        if not self._available or self._started:
            return
        with self._lock:
            if self._started or not self._available:
                return
            self._stop_event.clear()
            self._started = True
            self._thread = threading.Thread(
                target=self._worker_main,
                name="WuxianWindowsGSMTC",
                daemon=True,
            )
            self._thread.start()

    def _worker_main(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        with self._lock:
            self._loop = loop
        try:
            loop.run_until_complete(self._poll_loop())
        except Exception as exc:
            get_logger().warning("Windows GSMTC worker terminated: %s", exc)
        finally:
            with self._lock:
                self._loop = None
                self._started = False
            try:
                loop.close()
            except Exception:
                pass

    async def _poll_loop(self) -> None:
        manager: Any = None
        while not self._stop_event.is_set():
            try:
                if manager is None:
                    manager = await _SessionManagerCls.request_async()
                if manager is not None:
                    await self._refresh_once(manager)
            except Exception as exc:
                get_logger().warning("GSMTC poll cycle error: %s", exc)
                manager = None
                with self._lock:
                    self._latest_snapshot = None
                await asyncio.sleep(1.5)
                continue
            await asyncio.sleep(self._poll_interval_s)

    async def _refresh_once(self, manager: Any) -> None:
        with self._lock:
            selected_player = self._selected_player

        sessions = list(manager.get_sessions() or [])
        current = manager.get_current_session()
        current_aumid = str(getattr(current, "source_app_user_model_id", "") or "") if current else ""

        players: list[str] = []
        seen_players: set[str] = set()
        candidates: list[tuple[str, PlaybackSnapshot, bool, bool]] = []

        for session in sessions:
            aumid = ""
            try:
                aumid = str(getattr(session, "source_app_user_model_id", "") or "")
                friendly, source_platform, is_browser = map_windows_aumid(aumid)
                is_vid_app = is_video_or_chat_app(aumid, friendly)
                is_br_app = is_browser or is_browser_app(aumid, friendly)
                if not is_vid_app and (selected_player == "generic_all" or not is_br_app):
                    if friendly and friendly not in seen_players:
                        seen_players.add(friendly)
                        players.append(friendly)

                playback_info = session.get_playback_info()
                status_int = _status_to_int(getattr(playback_info, "playback_status", 0))
                # Exclude Stopped (3), Closed (0), Opened (1), Changing (2) from active lyric candidates.
                if status_int not in _GSMTC_ACTIVE_STATUSES:
                    continue
                is_playing = status_int == _GSMTC_STATUS_PLAYING
                info_pb_type = _safe_playback_type(playback_info)

                rate_raw = getattr(playback_info, "playback_rate", None)
                try:
                    playback_rate = float(rate_raw) if rate_raw is not None else 1.0
                    if playback_rate <= 0.0 or playback_rate > 8.0:
                        playback_rate = 1.0
                except (TypeError, ValueError):
                    playback_rate = 1.0

                media_props = await session.try_get_media_properties_async()
                if media_props is None:
                    continue

                # Windows GSMTC MediaPlaybackType: 0=Unknown, 1=Music, 2=Video, 3=Image.
                # Reject if EITHER media_props or playback_info explicitly reports Video/Image.
                props_pb_type = _safe_playback_type(media_props)
                is_video_playback = (props_pb_type in (2, 3)) or (info_pb_type in (2, 3))

                if not session_matches_player_filter(
                    selected_player,
                    identifier=aumid,
                    friendly_name=friendly,
                    source_platform=source_platform,
                    is_browser=is_browser,
                    is_video_playback=is_video_playback,
                ):
                    continue

                title = str(getattr(media_props, "title", "") or "").strip()
                artist = str(getattr(media_props, "artist", "") or "").strip()
                album = str(getattr(media_props, "album_title", "") or "").strip()
                if not title and not is_playing:
                    continue

                timeline = session.get_timeline_properties()
                pos_ms = _timespan_to_ms(getattr(timeline, "position", None))
                duration_ms = _timespan_to_ms(getattr(timeline, "end_time", None))

                # Compensate GSMTC frozen timeline timestamp while actively playing.
                # A missing timeline is interpolated by PlaybackClockEngine alone.
                if is_playing and timeline is not None and (pos_ms > 0 or duration_ms > 0):
                    last_updated = getattr(timeline, "last_updated_time", None)
                    if isinstance(last_updated, datetime.datetime) and last_updated.year >= 2000:
                        now_utc = datetime.datetime.now(datetime.timezone.utc)
                        if last_updated.tzinfo is None:
                            last_updated = last_updated.replace(tzinfo=datetime.timezone.utc)
                        elapsed_s = (now_utc - last_updated).total_seconds()
                        if 0.0 < elapsed_s < 7200.0:
                            pos_ms += int(elapsed_s * 1000.0 * playback_rate)
                            if duration_ms > 0:
                                pos_ms = min(pos_ms, duration_ms)

                if is_browser or is_br_app:
                    title, artist, album = clean_web_track_metadata(title, artist, album)
                track = TrackInfo(
                    title=title,
                    artist=artist,
                    album=album,
                    duration_ms=duration_ms,
                    player_name=friendly,
                    player_id=aumid,
                    source_platform=source_platform,
                )
                snap = PlaybackSnapshot(
                    track=track,
                    position_ms=max(0, pos_ms),
                    is_playing=is_playing,
                    playback_rate=playback_rate,
                    sampled_monotonic=time.monotonic(),
                    super_mode=False,
                    source_backend="gsmtc",
                )
                candidates.append((aumid, snap, is_browser, aumid == current_aumid))
            except Exception as exc:
                now = time.monotonic()
                if now >= self._next_session_warning:
                    self._next_session_warning = now + 30.0
                    get_logger().warning("GSMTC session refresh failed (%s): %s", aumid or "unknown", exc)
                continue

        chosen: PlaybackSnapshot | None = None
        chosen_aumid = ""
        if candidates:
            def _score(item: tuple[str, PlaybackSnapshot, bool, bool]) -> tuple[int, int, int, int, int]:
                aumid, snap, is_browser, is_current = item
                return (
                    1 if snap.is_playing else 0,
                    1 if snap.track.is_valid else 0,
                    1 if (aumid and aumid == self._last_active_aumid) else 0,
                    1 if is_current else 0,
                    0 if is_browser else 1,
                )

            best_aumid, best_snap, _, _ = max(candidates, key=_score)
            if best_snap.track.is_valid or best_snap.is_playing:
                chosen = best_snap
                chosen_aumid = best_aumid

        with self._lock:
            self._players = players
            if self._selected_player == selected_player:
                self._latest_snapshot = chosen
                if chosen_aumid:
                    self._last_active_aumid = chosen_aumid
                    self._last_accepted_app_id = chosen_aumid
                else:
                    self._last_active_aumid = ""
                    self._last_accepted_app_id = ""

    def poll_snapshot(self) -> PlaybackSnapshot | None:
        if not self._available:
            return None
        self._ensure_started()
        with self._lock:
            return self._latest_snapshot

    def list_players(self) -> list[str]:
        if not self._available:
            return []
        self._ensure_started()
        with self._lock:
            return list(self._players)

    async def _session_passes_full_filter(self, session: Any, selected_player: str) -> bool:
        try:
            aumid = str(getattr(session, "source_app_user_model_id", "") or "")
            friendly, source_platform, is_browser = map_windows_aumid(aumid)
            pb_info = session.get_playback_info()
            status_int = _status_to_int(getattr(pb_info, "playback_status", 0)) if pb_info is not None else 0
            if status_int not in _GSMTC_ACTIVE_STATUSES:
                return False
            info_pb_type = _safe_playback_type(pb_info)
            media_props = await session.try_get_media_properties_async()
            if media_props is None:
                return False
            props_pb_type = _safe_playback_type(media_props)
            is_video_playback = (props_pb_type in (2, 3)) or (info_pb_type in (2, 3))
            return session_matches_player_filter(
                selected_player,
                identifier=aumid,
                friendly_name=friendly,
                source_platform=source_platform,
                is_browser=is_browser,
                is_video_playback=is_video_playback,
            )
        except Exception:
            return False

    async def _send_command_async(self, command: str) -> bool:
        with self._lock:
            wanted = self._last_accepted_app_id or self._last_active_aumid
            selected_player = self._selected_player
        if selected_player == "splayer":
            return False
        manager = await _SessionManagerCls.request_async()
        if manager is None:
            return False
        sessions = list(manager.get_sessions() or [])
        target = None

        # Prefer the last validated session only if it is still present and passes full filtering.
        if wanted:
            for s in sessions:
                if str(getattr(s, "source_app_user_model_id", "") or "") == wanted:
                    if await self._session_passes_full_filter(s, selected_player):
                        target = s
                    break

        if target is None:
            cur = manager.get_current_session()
            cur_aumid = str(getattr(cur, "source_app_user_model_id", "") or "") if cur else ""
            if cur is not None and await self._session_passes_full_filter(cur, selected_player):
                target = cur
            else:
                for s in sessions:
                    if cur_aumid and str(getattr(s, "source_app_user_model_id", "") or "") == cur_aumid:
                        continue
                    if await self._session_passes_full_filter(s, selected_player):
                        target = s
                        break
        if target is None:
            return False

        cmd = (command or "").strip().lower()
        if cmd == "play_pause":
            return bool(await target.try_toggle_play_pause_async())
        if cmd == "play":
            return bool(await target.try_play_async())
        if cmd == "pause":
            return bool(await target.try_pause_async())
        if cmd == "next":
            return bool(await target.try_skip_next_async())
        if cmd == "previous":
            return bool(await target.try_skip_previous_async())
        return False

    def send_command(self, command: str) -> bool:
        if not self._available:
            return False
        self._ensure_started()
        with self._lock:
            loop = self._loop
        if loop is None or loop.is_closed():
            return False
        try:
            fut = asyncio.run_coroutine_threadsafe(self._send_command_async(command), loop)
            return bool(fut.result(timeout=1.5))
        except Exception:
            return False

    def open_track_uri(self, uri: str, platform_hint: str = "") -> bool:
        del platform_hint
        clean = str(uri or "").strip()
        if not clean or sys.platform != "win32":
            return False
        parsed = urlparse(clean)
        if parsed.scheme.lower() not in _SAFE_URI_SCHEMES:
            return False
        try:
            os.startfile(clean)  # type: ignore[attr-defined]
            return True
        except OSError:
            return False

    def close(self) -> None:
        self._stop_event.set()
        t = self._thread
        self._thread = None
        if t is not None and t.is_alive():
            t.join(timeout=0.8)


__all__ = [
    "WindowsMediaTracker",
    "map_windows_aumid",
]
