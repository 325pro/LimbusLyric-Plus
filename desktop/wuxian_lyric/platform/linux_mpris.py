"""Pure-Python Linux D-Bus MPRIS2 media tracker with timeout resilience and lock-free shutdown."""

from __future__ import annotations

import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from typing import Any
from urllib.parse import unquote, urlparse

from ..logging_util import get_logger
from ..models import PlaybackSnapshot, TrackInfo
from .base import (
    MediaTracker,
    is_browser_app,
    is_video_or_chat_app,
    session_matches_player_filter,
)

try:
    from jeepney import DBusAddress, MessageType, new_method_call
    from jeepney.io.blocking import open_dbus_connection

    _REAL_OPEN_DBUS_CONNECTION = open_dbus_connection
    _HAS_JEEPNEY = True
except Exception:
    DBusAddress = None  # type: ignore[assignment]
    MessageType = None  # type: ignore[assignment]
    new_method_call = None  # type: ignore[assignment]
    open_dbus_connection = None  # type: ignore[assignment]
    _REAL_OPEN_DBUS_CONNECTION = None
    _HAS_JEEPNEY = False

MPRIS_PREFIX = "org.mpris.MediaPlayer2."
MPRIS_OBJECT_PATH = "/org/mpris/MediaPlayer2"
MPRIS_ROOT_IFACE = "org.mpris.MediaPlayer2"
MPRIS_PLAYER_IFACE = "org.mpris.MediaPlayer2.Player"
DBUS_PROPS_IFACE = "org.freedesktop.DBus.Properties"

DEFAULT_POLL_BUDGET_S = 1.2
DEFAULT_PER_CALL_TIMEOUT_S = 0.4
DEFAULT_CONNECT_TIMEOUT_S = 0.8

_DBUS_SIG_RE = re.compile(r"^[ybnqiuxtdogshv\{\}\(\)a]{1,12}$")
_INSTANCE_SUFFIX_RE = re.compile(r"\.instance\d+(?:_\d+)?$", re.IGNORECASE)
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

# (token_substring, friendly_name, source_platform, is_browser)
_KNOWN_MPRIS_PLAYERS: tuple[tuple[str, str, str, bool], ...] = (
    ("splayer", "SPlayer", "splayer", False),
    ("spotify", "Spotify", "spotify", False),
    ("yesplaymusic", "YesPlayMusic", "netease", False),
    ("musicfox", "musicfox", "netease", False),
    ("netease", "网易云音乐", "netease", False),
    ("cloudmusic", "网易云音乐", "netease", False),
    ("orpheus", "网易云音乐", "netease", False),
    ("qqmusic", "QQ音乐", "qq", False),
    ("kgmusic", "酷狗音乐", "kugou", False),
    ("kugou", "酷狗音乐", "kugou", False),
    ("feeluown", "FeelUOwn", "mpris", False),
    ("cider", "Cider", "mpris", False),
    ("lx-music", "LX Music", "mpris", False),
    ("lxmusic", "LX Music", "mpris", False),
    ("strawberry", "Strawberry", "mpris", False),
    ("elisa", "Elisa", "mpris", False),
    ("mpv", "mpv", "mpris", False),
    ("vlc", "VLC", "mpris", False),
    ("rhythmbox", "Rhythmbox", "mpris", False),
    ("audacious", "Audacious", "mpris", False),
    ("amberol", "Amberol", "mpris", False),
    ("firefox", "Firefox", "mpris", True),
    ("librewolf", "Firefox", "mpris", True),
    ("chromium", "Chromium", "mpris", True),
    ("chrome", "Chrome", "mpris", True),
    ("brave", "Brave", "mpris", True),
    ("edge", "Edge", "mpris", True),
    ("vivaldi", "Vivaldi", "mpris", True),
    ("opera", "Opera", "mpris", True),
)


def _unwrap_variant(value: Any) -> Any:
    """Unwrap one or more jeepney D-Bus variant tuples `(signature, payload)`."""
    cur = value
    for _ in range(4):
        if (
            isinstance(cur, tuple)
            and len(cur) == 2
            and isinstance(cur[0], str)
            and _DBUS_SIG_RE.fullmatch(cur[0])
        ):
            cur = cur[1]
            continue
        break
    return cur


def _us_to_ms(value: Any) -> int:
    """Convert MPRIS microsecond integer/float timestamp to non-negative milliseconds."""
    raw = _unwrap_variant(value)
    if raw is None or isinstance(raw, bool):
        return 0
    try:
        ms = int(float(raw) // 1000)
        return max(0, ms)
    except (TypeError, ValueError):
        return 0


def _normalize_artist(raw_artist: Any) -> str:
    val = _unwrap_variant(raw_artist)
    if val is None:
        return ""
    if isinstance(val, str):
        return val.strip()
    if isinstance(val, (list, tuple)):
        parts = [str(_unwrap_variant(item)).strip() for item in val]
        return " / ".join(p for p in parts if p)
    return str(val).strip()


def _parse_art_url(raw_url: Any) -> tuple[str, str]:
    """Return `(cover_url, cover_local_path)` from `mpris:artUrl`."""
    url = str(_unwrap_variant(raw_url) or "").strip()
    if not url:
        return "", ""
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    if scheme in ("http", "https"):
        return url, ""
    if scheme == "file":
        path = unquote(parsed.path or "")
        if parsed.netloc and parsed.netloc.lower() != "localhost":
            path = f"//{parsed.netloc}{path}"
        return "", path
    return "", ""


def _parse_local_audio_path(raw_url: Any) -> str:
    url = str(_unwrap_variant(raw_url) or "").strip()
    if not url:
        return ""
    parsed = urlparse(url)
    if parsed.scheme.lower() == "file":
        return unquote(parsed.path or "")
    return ""


def _parse_track_id(raw_track_id: Any) -> str:
    tid = str(_unwrap_variant(raw_track_id) or "").strip()
    if not tid or "NoTrack" in tid:
        return ""
    if ":" in tid:
        tail = tid.rsplit(":", 1)[-1].strip()
        if tail:
            return tail
    if "/" in tid:
        tail = tid.rstrip("/").rsplit("/", 1)[-1].strip()
        if tail and tail.lower() not in ("track", "tracks", "current"):
            return tail
    return tid


def map_mpris_player(bus_name: str, identity: str = "") -> tuple[str, str, bool]:
    """Map an MPRIS2 bus name to `(friendly_name, source_platform, is_browser)`."""
    short = bus_name
    if short.startswith(MPRIS_PREFIX):
        short = short[len(MPRIS_PREFIX) :]
    short_clean = _INSTANCE_SUFFIX_RE.sub("", short).strip(".")
    haystack = f"{short_clean} {identity}".lower()

    for token, friendly, platform_id, is_browser in _KNOWN_MPRIS_PLAYERS:
        if token in haystack:
            return friendly, platform_id, is_browser

    friendly_fallback = identity.strip() or short_clean or bus_name
    return friendly_fallback, "mpris", False


def parse_mpris_metadata(
    bus_name: str,
    props: dict[str, Any],
    *,
    identity: str = "",
    sampled_monotonic: float | None = None,
) -> PlaybackSnapshot:
    """Pure parser converting MPRIS2 Player properties (plain dict or jeepney variants) into PlaybackSnapshot.

    Safe to call on any OS (including Windows unit tests) without an active D-Bus daemon.
    """
    props = props or {}
    unwrapped_top = {str(k): _unwrap_variant(v) for k, v in props.items()}

    raw_meta = unwrapped_top.get("Metadata")
    if isinstance(raw_meta, dict):
        meta = {str(k): _unwrap_variant(v) for k, v in raw_meta.items()}
    elif any(k.startswith(("xesam:", "mpris:")) for k in unwrapped_top):
        meta = unwrapped_top
    else:
        meta = {}

    title = str(meta.get("xesam:title") or "").strip()
    artist = _normalize_artist(meta.get("xesam:artist"))
    album = str(meta.get("xesam:album") or "").strip()
    duration_ms = _us_to_ms(meta.get("mpris:length"))
    cover_url, cover_local_path = _parse_art_url(meta.get("mpris:artUrl"))
    local_audio_path = _parse_local_audio_path(meta.get("xesam:url"))
    track_id = _parse_track_id(meta.get("mpris:trackid"))

    status_raw = str(unwrapped_top.get("PlaybackStatus") or "").strip()
    is_playing = status_raw.lower() == "playing"
    position_ms = _us_to_ms(unwrapped_top.get("Position"))

    rate_raw = unwrapped_top.get("Rate", 1.0)
    try:
        playback_rate = float(rate_raw)
        if playback_rate <= 0.0 or playback_rate > 8.0:
            playback_rate = 1.0
    except (TypeError, ValueError):
        playback_rate = 1.0

    friendly_name, source_platform, _ = map_mpris_player(bus_name, identity=identity)
    track = TrackInfo(
        title=title,
        artist=artist,
        album=album,
        duration_ms=duration_ms,
        player_name=friendly_name,
        player_id=bus_name,
        source_platform=source_platform,
        track_id=track_id,
        cover_url=cover_url,
        cover_local_path=cover_local_path,
        local_audio_path=local_audio_path,
    )

    return PlaybackSnapshot(
        track=track,
        position_ms=position_ms,
        is_playing=is_playing,
        playback_rate=playback_rate,
        sampled_monotonic=time.monotonic() if sampled_monotonic is None else float(sampled_monotonic),
        super_mode=False,
        source_backend="mpris",
    )


def _open_bounded_dbus_connection(timeout_s: float) -> Any:
    """Open a SESSION D-Bus connection with bounded timeouts for BOTH auth AND initial Hello()."""
    timeout = max(0.15, float(timeout_s))

    # Only use jeepney's internal prep_socket + bounded Hello when open_dbus_connection is not monkeypatched.
    if open_dbus_connection is _REAL_OPEN_DBUS_CONNECTION and _REAL_OPEN_DBUS_CONNECTION is not None:
        try:
            import jeepney.bus as _jbus
            import jeepney.bus_messages as _jbm
            import jeepney.io.blocking as _jblk

            if all(hasattr(_jblk, attr) for attr in ("prep_socket", "DBusConnection", "Proxy")):
                addr = _jbus.get_bus("SESSION")
                sock = _jblk.prep_socket(addr, timeout)
                try:
                    base_cls = _jblk.DBusConnection.__mro__[1]
                    if base_cls is not object and hasattr(base_cls, "__init__"):
                        conn = _jblk.DBusConnection.__new__(_jblk.DBusConnection)
                        base_cls.__init__(conn, sock, enable_fds=False)
                        conn.bus_proxy = _jblk.Proxy(_jbm.message_bus, conn)
                        hello_msg = _jbm.message_bus.Hello()
                        reply = conn.send_and_get_reply(hello_msg, timeout=timeout)
                        if (
                            MessageType is not None
                            and reply.header.message_type != MessageType.method_return
                        ) or not reply.body:
                            raise RuntimeError("D-Bus Hello() handshake failed")
                        conn.unique_name = reply.body[0]
                        return conn
                    sock.close()
                except Exception:
                    try:
                        sock.close()
                    except Exception:
                        pass
                    raise
        except TimeoutError:
            raise
        except OSError:
            raise
        except Exception:
            # Fall back cleanly to standard open_dbus_connection if jeepney internals differ.
            pass

    if open_dbus_connection is None:
        raise RuntimeError("jeepney open_dbus_connection unavailable")
    try:
        return open_dbus_connection(bus="SESSION", auth_timeout=timeout)
    except TypeError:
        return open_dbus_connection(bus="SESSION")


def _close_conn_quietly(conn: Any) -> None:
    if conn is None:
        return
    try:
        conn.close()
    except Exception:
        pass


def _shutdown_conn_socket_nonblocking(conn: Any) -> None:
    """Wake any blocked D-Bus socket call from another thread without blocking on I/O locks."""
    if conn is None:
        return
    sock = getattr(conn, "sock", None)
    if sock is not None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except Exception:
            pass


class LinuxMprisMediaTracker(MediaTracker):
    """D-Bus MPRIS2 MediaTracker using pure-Python jeepney with timeout isolation & non-blocking close."""

    def __init__(
        self,
        *,
        poll_budget_s: float = DEFAULT_POLL_BUDGET_S,
        per_call_timeout_s: float = DEFAULT_PER_CALL_TIMEOUT_S,
        connect_timeout_s: float = DEFAULT_CONNECT_TIMEOUT_S,
    ) -> None:
        self._io_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._closing: bool = False
        self._close_event = threading.Event()
        self._conn: Any = None
        self._last_connect_attempt: float = 0.0
        self._connect_backoff_s: float = 2.0
        self._poll_budget_s: float = max(0.25, float(poll_budget_s))
        self._per_call_timeout_s: float = max(0.1, float(per_call_timeout_s))
        self._connect_timeout_s: float = max(0.2, float(connect_timeout_s))
        self._last_active_bus: str = ""
        self._last_accepted_bus_name: str = ""
        self._selected_player: str = "generic_music"
        self._identity_cache: dict[str, str] = {}
        self._bus_media_url_cache: dict[str, str] = {}
        self._discovered_buses: list[str] = []
        self._timeout_log_ts: dict[str, float] = {}
        self._available: bool = sys.platform.startswith("linux") and _HAS_JEEPNEY

    def set_player_filter(self, selected_player: str = "generic_music") -> None:
        normalized = str(selected_player or "generic_music").strip().lower() or "generic_music"
        with self._state_lock:
            if normalized != self._selected_player:
                self._selected_player = normalized
                self._last_active_bus = ""
                self._last_accepted_bus_name = ""

    def _log_timeout_throttled(self, key: str, msg: str, *args: Any) -> None:
        now = time.monotonic()
        last = self._timeout_log_ts.get(key, 0.0)
        if now - last >= 30.0:
            self._timeout_log_ts[key] = now
            get_logger().warning(msg, *args)

    @property
    def is_available(self) -> bool:
        return self._available and not self._closing

    def _get_conn(self) -> Any:
        with self._state_lock:
            return self._conn

    def _ensure_connection(self, max_timeout_s: float | None = None) -> Any:
        if self._closing or not self._available:
            return None
        with self._state_lock:
            if self._conn is not None:
                return self._conn
            now = time.monotonic()
            if now - self._last_connect_attempt < self._connect_backoff_s:
                return None
            self._last_connect_attempt = now

        timeout = self._connect_timeout_s
        if max_timeout_s is not None:
            timeout = max(0.15, min(timeout, float(max_timeout_s)))

        try:
            conn = _open_bounded_dbus_connection(timeout)
        except Exception as exc:
            get_logger().warning("MPRIS2 D-Bus session connection unavailable: %s", exc)
            return None

        if self._closing:
            _close_conn_quietly(conn)
            return None

        with self._state_lock:
            if self._closing:
                _close_conn_quietly(conn)
                return None
            self._conn = conn
            return conn

    def _reset_connection(self, target_conn: Any = None) -> None:
        with self._state_lock:
            conn = self._conn
            if target_conn is None or conn is target_conn:
                self._conn = None
            else:
                conn = target_conn
        _close_conn_quietly(conn)

    def _cleanup_if_closing(self, local_conn: Any) -> None:
        if not self._closing:
            return
        with self._state_lock:
            stored = self._conn
            self._conn = None
        if stored is not None and stored is not local_conn:
            _close_conn_quietly(stored)
        _close_conn_quietly(local_conn)

    def _list_mpris_buses(self, conn: Any, *, timeout: float) -> list[str]:
        dbus_addr = DBusAddress(
            "/org/freedesktop/DBus",
            bus_name="org.freedesktop.DBus",
            interface="org.freedesktop.DBus",
        )
        msg = new_method_call(dbus_addr, "ListNames")
        reply = conn.send_and_get_reply(msg, timeout=max(0.1, float(timeout)))
        if reply.header.message_type != MessageType.method_return or not reply.body:
            return []
        names = reply.body[0]
        buses = sorted(str(n) for n in names if isinstance(n, str) and n.startswith(MPRIS_PREFIX))
        with self._state_lock:
            self._discovered_buses = list(buses)
            stale = [k for k in self._identity_cache if k not in buses]
            for k in stale:
                self._identity_cache.pop(k, None)
            stale_urls = [k for k in self._bus_media_url_cache if k not in buses]
            for k in stale_urls:
                self._bus_media_url_cache.pop(k, None)
        return buses

    def _fetch_identity(self, conn: Any, bus_name: str, *, timeout: float) -> str:
        with self._state_lock:
            if bus_name in self._identity_cache:
                return self._identity_cache[bus_name]
        try:
            addr = DBusAddress(MPRIS_OBJECT_PATH, bus_name=bus_name, interface=DBUS_PROPS_IFACE)
            msg = new_method_call(addr, "Get", "ss", (MPRIS_ROOT_IFACE, "Identity"))
            reply = conn.send_and_get_reply(msg, timeout=max(0.08, float(timeout)))
            if reply.header.message_type == MessageType.method_return and reply.body:
                identity = str(_unwrap_variant(reply.body[0]) or "").strip()
                with self._state_lock:
                    self._identity_cache[bus_name] = identity
                return identity
        except TimeoutError:
            # Don't poison cache with empty string on transient timeout; try again next poll.
            return ""
        except Exception:
            pass
        with self._state_lock:
            self._identity_cache[bus_name] = ""
        return ""

    def _fetch_player_props(self, conn: Any, bus_name: str, *, timeout: float) -> dict[str, Any] | None:
        call_deadline = time.monotonic() + max(0.1, float(timeout))
        addr = DBusAddress(MPRIS_OBJECT_PATH, bus_name=bus_name, interface=DBUS_PROPS_IFACE)
        msg = new_method_call(addr, "GetAll", "s", (MPRIS_PLAYER_IFACE,))
        reply = conn.send_and_get_reply(msg, timeout=max(0.1, float(timeout)))
        if reply.header.message_type != MessageType.method_return or not reply.body:
            return None
        raw = reply.body[0]
        if not isinstance(raw, dict):
            return None
        props = dict(raw)
        # Some MPRIS implementations omit Position from GetAll; fetch explicitly if budget remains.
        if "Position" not in props and not self._closing:
            pos_rem = call_deadline - time.monotonic()
            if pos_rem >= 0.08:
                try:
                    pos_msg = new_method_call(addr, "Get", "ss", (MPRIS_PLAYER_IFACE, "Position"))
                    pos_reply = conn.send_and_get_reply(pos_msg, timeout=min(0.25, pos_rem))
                    if pos_reply.header.message_type == MessageType.method_return and pos_reply.body:
                        props["Position"] = pos_reply.body[0]
                except TimeoutError:
                    pass
                except Exception:
                    pass
        return props

    def _select_best_candidate(
        self, candidates: list[tuple[str, PlaybackSnapshot, bool]]
    ) -> tuple[str, PlaybackSnapshot] | None:
        """Select best snapshot: Playing > Paused, sticky last active player, dedicated player > browser."""
        if not candidates:
            return None

        with self._state_lock:
            sticky_bus = self._last_active_bus

        def _score(item: tuple[str, PlaybackSnapshot, bool]) -> tuple[int, int, int, int]:
            bus, snap, is_browser = item
            is_playing = 1 if snap.is_playing else 0
            has_title = 1 if snap.track.is_valid else 0
            is_sticky = 1 if (bus == sticky_bus) else 0
            is_dedicated = 0 if is_browser else 1
            # Playing always beats Paused; among same status, sticky active wins, then dedicated over browser.
            return (is_playing, has_title, is_sticky, is_dedicated)

        best_bus, best_snap, _ = max(candidates, key=_score)
        if not best_snap.track.is_valid and not best_snap.is_playing:
            return None
        return best_bus, best_snap

    def poll_snapshot(self) -> PlaybackSnapshot | None:
        if self._closing or not self._available:
            return None
        with self._state_lock:
            selected_player = self._selected_player
        if selected_player == "splayer":
            return None
        deadline = time.monotonic() + self._poll_budget_s
        conn: Any = None
        with self._io_lock:
            if self._closing:
                return None
            try:
                conn = self._ensure_connection(max_timeout_s=deadline - time.monotonic())
                if conn is None or self._closing:
                    return None

                rem = deadline - time.monotonic()
                if rem <= 0.05:
                    return None
                try:
                    buses = self._list_mpris_buses(conn, timeout=min(self._per_call_timeout_s, rem))
                except TimeoutError:
                    self._log_timeout_throttled("ListNames", "MPRIS2 ListNames timed out within poll budget")
                    return None
                except OSError:
                    self._reset_connection(conn)
                    conn = None
                    return None
                except Exception:
                    self._reset_connection(conn)
                    conn = None
                    return None

                if not buses or self._closing:
                    return None

                candidates: list[tuple[str, PlaybackSnapshot, bool]] = []
                for bus in buses:
                    if self._closing:
                        return None
                    rem = deadline - time.monotonic()
                    if rem <= 0.05:
                        break
                    try:
                        props = self._fetch_player_props(
                            conn,
                            bus,
                            timeout=min(self._per_call_timeout_s, rem),
                        )
                    except TimeoutError:
                        # Catch TimeoutError BEFORE OSError: skip the hung player without
                        # resetting the shared D-Bus connection or discarding healthy players!
                        self._log_timeout_throttled(bus, "MPRIS2 player timed out, skipping: %s", bus)
                        continue
                    except OSError:
                        self._reset_connection(conn)
                        conn = None
                        break
                    except Exception:
                        continue

                    if not props:
                        continue
                    status_raw = str(_unwrap_variant(props.get("PlaybackStatus")) or "").strip().lower()
                    # Accept ONLY active Playing/Paused states; Stopped/empty/unknown must exit candidate pool.
                    if status_raw not in ("playing", "paused"):
                        continue

                    id_rem = deadline - time.monotonic()
                    identity = ""
                    if id_rem >= 0.08:
                        identity = self._fetch_identity(conn, bus, timeout=min(0.25, id_rem))
                    friendly, source_platform, is_browser = map_mpris_player(bus, identity=identity)
                    raw_meta_val = _unwrap_variant(props.get("Metadata"))
                    raw_url = (
                        str(_unwrap_variant(raw_meta_val.get("xesam:url")) or "").strip()
                        if isinstance(raw_meta_val, dict)
                        else ""
                    )
                    with self._state_lock:
                        self._bus_media_url_cache[bus] = raw_url
                    if not session_matches_player_filter(
                        selected_player,
                        identifier=bus,
                        friendly_name=friendly,
                        source_platform=source_platform,
                        is_browser=is_browser,
                        media_url=raw_url,
                    ):
                        continue
                    snap = parse_mpris_metadata(bus, props, identity=identity)
                    if snap.track.is_valid or snap.is_playing:
                        candidates.append((bus, snap, is_browser))

                chosen = self._select_best_candidate(candidates)
                if chosen is None:
                    with self._state_lock:
                        if self._selected_player == selected_player:
                            self._last_active_bus = ""
                            self._last_accepted_bus_name = ""
                    return None
                chosen_bus, chosen_snap = chosen
                with self._state_lock:
                    if self._selected_player != selected_player:
                        return None
                    self._last_active_bus = chosen_bus
                    self._last_accepted_bus_name = chosen_bus
                return chosen_snap
            finally:
                self._cleanup_if_closing(conn)

    def list_players(self) -> list[str]:
        if self._closing or not self._available:
            return []
        deadline = time.monotonic() + self._poll_budget_s
        conn: Any = None
        with self._io_lock:
            if self._closing:
                return []
            try:
                conn = self._ensure_connection(max_timeout_s=deadline - time.monotonic())
                if conn is None or self._closing:
                    return []
                rem = deadline - time.monotonic()
                if rem <= 0.05:
                    return []
                try:
                    buses = self._list_mpris_buses(conn, timeout=min(self._per_call_timeout_s, rem))
                except TimeoutError:
                    return []
                except Exception:
                    self._reset_connection(conn)
                    conn = None
                    return []

                with self._state_lock:
                    selected_player = self._selected_player
                labels: list[str] = []
                seen: set[str] = set()
                for bus in buses:
                    if self._closing:
                        break
                    id_rem = deadline - time.monotonic()
                    identity = (
                        self._fetch_identity(conn, bus, timeout=min(0.25, id_rem))
                        if id_rem >= 0.08
                        else ""
                    )
                    friendly, _, is_browser = map_mpris_player(bus, identity=identity)
                    is_vid_app = is_video_or_chat_app(bus, friendly)
                    is_br_app = is_browser or is_browser_app(bus, friendly)
                    if is_vid_app:
                        continue
                    if is_br_app and selected_player != "generic_all":
                        continue
                    if friendly and friendly not in seen:
                        seen.add(friendly)
                        labels.append(friendly)
                return labels
            finally:
                self._cleanup_if_closing(conn)

    def _bus_passes_full_filter(
        self,
        conn: Any,
        bus: str,
        selected_player: str,
        *,
        deadline: float,
    ) -> bool:
        rem = deadline - time.monotonic()
        if rem <= 0.05:
            return False
        try:
            props = self._fetch_player_props(conn, bus, timeout=min(self._per_call_timeout_s, rem))
        except Exception:
            return False
        if not props:
            return False
        status_raw = str(_unwrap_variant(props.get("PlaybackStatus")) or "").strip().lower()
        if status_raw not in ("playing", "paused"):
            return False
        id_rem = deadline - time.monotonic()
        identity = self._fetch_identity(conn, bus, timeout=min(0.25, id_rem)) if id_rem >= 0.08 else ""
        friendly, source_platform, is_browser = map_mpris_player(bus, identity=identity)
        raw_meta_val = _unwrap_variant(props.get("Metadata"))
        raw_url = (
            str(_unwrap_variant(raw_meta_val.get("xesam:url")) or "").strip()
            if isinstance(raw_meta_val, dict)
            else ""
        )
        with self._state_lock:
            self._bus_media_url_cache[bus] = raw_url
        return session_matches_player_filter(
            selected_player,
            identifier=bus,
            friendly_name=friendly,
            source_platform=source_platform,
            is_browser=is_browser,
            media_url=raw_url,
        )

    def _target_bus(
        self,
        platform_hint: str = "",
        *,
        conn: Any = None,
        deadline: float | None = None,
    ) -> str:
        with self._state_lock:
            buses = list(self._discovered_buses)
            identities = dict(self._identity_cache)
            url_cache = dict(self._bus_media_url_cache)
            last_bus = self._last_accepted_bus_name or self._last_active_bus
            selected_player = self._selected_player

        hint = (platform_hint or "").strip().lower()
        if hint:
            for bus in buses:
                friendly, platform_id, is_browser = map_mpris_player(bus, identity=identities.get(bus, ""))
                if not session_matches_player_filter(
                    selected_player if selected_player != "splayer" else "generic_music",
                    identifier=bus,
                    friendly_name=friendly,
                    source_platform=platform_id,
                    is_browser=is_browser,
                    media_url=url_cache.get(bus, ""),
                ):
                    continue
                if hint in bus.lower() or hint == platform_id.lower() or hint in friendly.lower():
                    return bus

        if selected_player == "splayer":
            return ""

        # Order candidates with last validated session first, then remaining discovered buses.
        ordered: list[str] = []
        if last_bus and last_bus in buses:
            ordered.append(last_bus)
        for bus in buses:
            if bus not in ordered:
                ordered.append(bus)

        if conn is not None and deadline is not None:
            for bus in ordered:
                if self._closing:
                    return ""
                if self._bus_passes_full_filter(conn, bus, selected_player, deadline=deadline):
                    return bus
            return ""

        for bus in ordered:
            friendly, platform_id, is_browser = map_mpris_player(bus, identity=identities.get(bus, ""))
            if session_matches_player_filter(
                selected_player,
                identifier=bus,
                friendly_name=friendly,
                source_platform=platform_id,
                is_browser=is_browser,
                media_url=url_cache.get(bus, ""),
            ):
                return bus
        return ""

    def send_command(self, command: str) -> bool:
        if self._closing or not self._available:
            return False
        with self._state_lock:
            selected_player = self._selected_player
        if selected_player == "splayer":
            return False
        method_map = {
            "play_pause": "PlayPause",
            "play": "Play",
            "pause": "Pause",
            "next": "Next",
            "previous": "Previous",
        }
        dbus_method = method_map.get((command or "").strip().lower())
        if not dbus_method:
            return False
        deadline = time.monotonic() + self._poll_budget_s
        conn: Any = None
        with self._io_lock:
            if self._closing:
                return False
            try:
                conn = self._ensure_connection(max_timeout_s=deadline - time.monotonic())
                if conn is None or self._closing:
                    return False
                rem = deadline - time.monotonic()
                if rem > 0.08:
                    self._list_mpris_buses(conn, timeout=min(self._per_call_timeout_s, rem))
                bus = self._target_bus(conn=conn, deadline=deadline)
                if not bus:
                    return False
                rem = deadline - time.monotonic()
                if rem <= 0.05:
                    return False
                addr = DBusAddress(MPRIS_OBJECT_PATH, bus_name=bus, interface=MPRIS_PLAYER_IFACE)
                msg = new_method_call(addr, dbus_method)
                reply = conn.send_and_get_reply(msg, timeout=min(0.8, rem))
                return reply.header.message_type == MessageType.method_return
            except TimeoutError:
                self._log_timeout_throttled(f"cmd:{command}", "MPRIS2 send_command(%s) timed out", command)
                return False
            except OSError:
                self._reset_connection(conn)
                conn = None
                return False
            except Exception:
                return False
            finally:
                self._cleanup_if_closing(conn)

    def open_track_uri(self, uri: str, platform_hint: str = "") -> bool:
        clean_uri = str(uri or "").strip()
        if not clean_uri:
            return False
        parsed = urlparse(clean_uri)
        if parsed.scheme.lower() not in _SAFE_URI_SCHEMES:
            return False

        # First attempt MPRIS OpenUri on matching/active player.
        if not self._closing and self._available:
            deadline = time.monotonic() + self._poll_budget_s
            conn: Any = None
            with self._io_lock:
                if not self._closing:
                    try:
                        conn = self._ensure_connection(max_timeout_s=deadline - time.monotonic())
                        if conn is not None and not self._closing:
                            with self._state_lock:
                                has_buses = bool(self._discovered_buses)
                            if not has_buses:
                                rem = deadline - time.monotonic()
                                if rem > 0.08:
                                    self._list_mpris_buses(conn, timeout=min(self._per_call_timeout_s, rem))
                            bus = self._target_bus(platform_hint=platform_hint, conn=conn, deadline=deadline)
                            if bus:
                                rem = deadline - time.monotonic()
                                if rem > 0.08:
                                    addr = DBusAddress(MPRIS_OBJECT_PATH, bus_name=bus, interface=MPRIS_PLAYER_IFACE)
                                    msg = new_method_call(addr, "OpenUri", "s", (clean_uri,))
                                    reply = conn.send_and_get_reply(msg, timeout=min(0.8, rem))
                                    if reply.header.message_type == MessageType.method_return:
                                        return True
                    except TimeoutError:
                        pass
                    except OSError:
                        self._reset_connection(conn)
                        conn = None
                    except Exception:
                        pass
                    finally:
                        self._cleanup_if_closing(conn)

        # Fallback to detached xdg-open on Linux.
        if sys.platform.startswith("linux") and shutil.which("xdg-open"):
            try:
                subprocess.Popen(
                    ["xdg-open", clean_uri],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                return True
            except OSError:
                return False
        return False

    def close(self) -> None:
        """Lock-free / non-blocking shutdown safe to invoke from the Qt GUI thread."""
        self._closing = True
        self._close_event.set()
        with self._state_lock:
            conn = self._conn
            self._conn = None

        # Never wait on _io_lock (which may be held by a slow/hung D-Bus worker poll).
        acquired = self._io_lock.acquire(blocking=False)
        if acquired:
            try:
                _close_conn_quietly(conn)
            finally:
                self._io_lock.release()
        elif conn is not None:
            # Wake blocked worker socket read immediately; worker's finally block closes cleanly.
            _shutdown_conn_socket_nonblocking(conn)


__all__ = [
    "DEFAULT_CONNECT_TIMEOUT_S",
    "DEFAULT_PER_CALL_TIMEOUT_S",
    "DEFAULT_POLL_BUDGET_S",
    "LinuxMprisMediaTracker",
    "map_mpris_player",
    "parse_mpris_metadata",
]
