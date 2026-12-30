"""Pure-Python Linux D-Bus MPRIS2 media tracker with timeout resilience and lock-free shutdown."""

from __future__ import annotations

import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import threading
import time
from typing import Any
from urllib.parse import unquote, urlparse

from ..core.web_bridge import clean_web_track_metadata
from ..logging_util import get_logger
from ..models import PlaybackSnapshot, TrackInfo
from .base import (
    MediaTracker,
    is_browser_app,
    is_video_or_chat_app,
    session_matches_player_filter,
)

_JEEPNEY_IMPORT_ERROR: str = ""
try:
    from jeepney import DBusAddress, MessageType, new_method_call
    from jeepney.io.blocking import open_dbus_connection

    _REAL_OPEN_DBUS_CONNECTION = open_dbus_connection
    _HAS_JEEPNEY = True
except Exception as _jeepney_exc:
    DBusAddress = None  # type: ignore[assignment]
    MessageType = None  # type: ignore[assignment]
    new_method_call = None  # type: ignore[assignment]
    open_dbus_connection = None  # type: ignore[assignment]
    _REAL_OPEN_DBUS_CONNECTION = None
    _HAS_JEEPNEY = False
    _JEEPNEY_IMPORT_ERROR = f"{type(_jeepney_exc).__name__}: {_jeepney_exc}"
    if sys.platform.startswith("linux"):
        try:
            get_logger().warning(
                "MPRIS2 D-Bus tracker disabled: failed to import jeepney (%s)",
                _JEEPNEY_IMPORT_ERROR,
            )
        except Exception:
            pass

MPRIS_PREFIX = "org.mpris.MediaPlayer2."
MPRIS_OBJECT_PATH = "/org/mpris/MediaPlayer2"
MPRIS_ROOT_IFACE = "org.mpris.MediaPlayer2"
MPRIS_PLAYER_IFACE = "org.mpris.MediaPlayer2.Player"
DBUS_PROPS_IFACE = "org.freedesktop.DBus.Properties"

DEFAULT_POLL_BUDGET_S = 1.2
DEFAULT_PER_CALL_TIMEOUT_S = 0.4
DEFAULT_CONNECT_TIMEOUT_S = 0.8
_MAX_THROTTLE_LOG_KEYS = 128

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
    raw_url = str(meta.get("xesam:url") or "").strip()
    local_audio_path = _parse_local_audio_path(raw_url)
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

    friendly_name, source_platform, is_browser = map_mpris_player(bus_name, identity=identity)
    if is_browser:
        title, artist, album = clean_web_track_metadata(title, artist, album, page_url=raw_url)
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


def _fallback_session_bus_spec(
    *,
    getuid_fn: Any = None,
    stat_fn: Any = None,
) -> str:
    """Return `unix:path=/run/user/<uid>/bus` if `/run/user/<uid>/bus` is a Unix socket, else `""`."""
    uid_getter = getuid_fn if getuid_fn is not None else getattr(os, "getuid", None)
    if uid_getter is None:
        return ""
    try:
        uid = int(uid_getter())
    except Exception:
        return ""
    if uid < 0:
        return ""
    sock_path = f"/run/user/{uid}/bus"
    do_stat = os.stat if stat_fn is None else stat_fn
    try:
        st = do_stat(sock_path)
        if stat.S_ISSOCK(st.st_mode):
            return f"unix:path={sock_path}"
    except OSError:
        pass
    return ""


def _resolve_session_bus_addr(
    jbus: Any,
    *,
    getuid_fn: Any = None,
    stat_fn: Any = None,
) -> str:
    """Resolve the D-Bus SESSION bus address, falling back to `/run/user/<uid>/bus` socket."""
    try:
        return jbus.get_bus("SESSION")
    except Exception:
        fallback_spec = _fallback_session_bus_spec(getuid_fn=getuid_fn, stat_fn=stat_fn)
        if fallback_spec:
            return jbus.get_bus(fallback_spec)
        raise


def _get_message_filters_cls(jblk: Any) -> Any:
    """Resolve jeepney's `MessageFilters` from `jeepney.io.blocking` or `jeepney.io.common`."""
    cls = getattr(jblk, "MessageFilters", None)
    if cls is not None:
        return cls
    try:
        import jeepney.io.common as _jcommon

        return getattr(_jcommon, "MessageFilters", None)
    except Exception:
        return None


def _open_std_dbus_connection(bus: str, timeout: float) -> Any:
    if open_dbus_connection is None:
        raise RuntimeError("jeepney open_dbus_connection unavailable")
    try:
        return open_dbus_connection(bus=bus, auth_timeout=timeout)
    except TypeError:
        return open_dbus_connection(bus=bus)


def _format_dbus_reply_error(reply: Any) -> str:
    """Summarize a non-method_return D-Bus reply (message type, error_name, body)."""
    header = getattr(reply, "header", None)
    msg_type = getattr(header, "message_type", "unknown")
    fields = getattr(header, "fields", None)
    err_name = ""
    if isinstance(fields, dict):
        for k, v in fields.items():
            k_name = getattr(k, "name", str(k))
            if k_name == "error_name":
                err_name = str(v)
                break
    body = getattr(reply, "body", None)
    body_summary = str(body[0]) if isinstance(body, (list, tuple)) and body else ""
    parts = [f"type={msg_type}"]
    if err_name:
        parts.append(f"error={err_name}")
    if body_summary:
        parts.append(f"detail={body_summary[:160]}")
    return ", ".join(parts)


def _connect_bounded_to_addr(
    addr: str,
    timeout: float,
    _jblk: Any,
    _jbm: Any,
    msg_filters_cls: Any,
) -> Any:
    """Connect and complete D-Bus Hello() handshake against a single resolved address with bounded timeout."""
    try:
        # Explicitly pass enable_fds=False and timeout=timeout as keywords:
        # in jeepney >= 0.7 prep_socket's 2nd positional arg is enable_fds, NOT timeout!
        sock = _jblk.prep_socket(addr, enable_fds=False, timeout=timeout)
    except TypeError as exc:
        raise RuntimeError("jeepney bounded D-Bus handshake API unavailable") from exc

    initialized_conn: Any = None
    try:
        base_cls = _jblk.DBusConnection.__mro__[1]
        if base_cls is object or not hasattr(base_cls, "__init__"):
            raise RuntimeError("jeepney bounded D-Bus handshake API unavailable")
        conn = _jblk.DBusConnection.__new__(_jblk.DBusConnection)
        try:
            base_cls.__init__(conn, sock, enable_fds=False)
        except TypeError as exc:
            raise RuntimeError("jeepney bounded D-Bus handshake API unavailable") from exc
        initialized_conn = conn
        # Mirror DBusConnection.__init__ so incoming signals (e.g. NameAcquired)
        # never crash with AttributeError on self._filters.matches(msg_in).
        conn._filters = msg_filters_cls()
        conn.bus_proxy = _jblk.Proxy(_jbm.message_bus, conn)
        hello_msg = _jbm.message_bus.Hello()
        reply = conn.send_and_get_reply(hello_msg, timeout=timeout)
        if (
            MessageType is not None
            and reply.header.message_type != MessageType.method_return
        ) or not reply.body:
            raise RuntimeError(f"D-Bus Hello() handshake failed ({_format_dbus_reply_error(reply)})")
        conn.unique_name = reply.body[0]
        return conn
    except Exception:
        if initialized_conn is not None:
            _close_conn_quietly(initialized_conn)
        else:
            try:
                sock.close()
            except Exception:
                pass
        raise


def _open_bounded_dbus_connection(timeout_s: float) -> Any:
    """Open a SESSION D-Bus connection with bounded timeouts for BOTH auth AND initial Hello()."""
    timeout = max(0.15, float(timeout_s))

    # P1-01: Only call standard open_dbus_connection when it has been monkeypatched (e.g. unit tests).
    # In real runtime (open_dbus_connection is _REAL_OPEN_DBUS_CONNECTION), NEVER fall back to
    # unbounded open_dbus_connection(), which could hang _io_lock indefinitely during Hello().
    if open_dbus_connection is not _REAL_OPEN_DBUS_CONNECTION:
        if open_dbus_connection is None:
            raise RuntimeError("jeepney open_dbus_connection unavailable")
        try:
            return _open_std_dbus_connection("SESSION", timeout)
        except TimeoutError:
            raise
        except Exception:
            fallback_spec = _fallback_session_bus_spec()
            if fallback_spec:
                return _open_std_dbus_connection(fallback_spec, timeout)
            raise

    if _REAL_OPEN_DBUS_CONNECTION is None:
        raise RuntimeError("jeepney open_dbus_connection unavailable")

    try:
        import jeepney.bus as _jbus
        import jeepney.bus_messages as _jbm
        import jeepney.io.blocking as _jblk
    except Exception as exc:
        raise RuntimeError("jeepney bounded D-Bus handshake API unavailable") from exc

    msg_filters_cls = _get_message_filters_cls(_jblk)
    if (
        msg_filters_cls is None
        or not all(hasattr(_jblk, attr) for attr in ("prep_socket", "DBusConnection", "Proxy"))
        or not hasattr(_jbus, "get_bus")
        or not hasattr(_jbm, "message_bus")
    ):
        raise RuntimeError("jeepney bounded D-Bus handshake API unavailable")

    primary_addr = _resolve_session_bus_addr(_jbus)
    try:
        return _connect_bounded_to_addr(primary_addr, timeout, _jblk, _jbm, msg_filters_cls)
    except TimeoutError:
        raise
    except OSError:
        # P2-03: Stale DBUS_SESSION_BUS_ADDRESS (e.g. i3wm/tmux reconnect) may point to a dead socket.
        # Attempt ONE bounded fallback to /run/user/<uid>/bus if it resolves to a distinct socket.
        fallback_spec = _fallback_session_bus_spec()
        if fallback_spec:
            try:
                fb_addr = _jbus.get_bus(fallback_spec)
            except Exception:
                fb_addr = ""
            if fb_addr and fb_addr != primary_addr:
                return _connect_bounded_to_addr(fb_addr, timeout, _jblk, _jbm, msg_filters_cls)
        raise


def _close_conn_quietly(conn: Any) -> None:
    if conn is None:
        return
    try:
        conn.close()
    except Exception:
        sel = getattr(conn, "selector", None)
        if sel is not None:
            try:
                sel.close()
            except Exception:
                pass
        sock = getattr(conn, "sock", None)
        if sock is not None:
            try:
                sock.close()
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
        self._ever_connected: bool = False
        self._last_logged_buses: tuple[str, ...] | None = None
        self._last_logged_active_state: tuple[str, str, str] | None = None
        self._available: bool = sys.platform.startswith("linux") and _HAS_JEEPNEY

    def set_player_filter(self, selected_player: str = "generic_music") -> None:
        normalized = str(selected_player or "generic_music").strip().lower() or "generic_music"
        with self._state_lock:
            if normalized != self._selected_player:
                self._selected_player = normalized
                self._last_active_bus = ""
                self._last_accepted_bus_name = ""

    def _log_throttled(self, key: str, msg: str, *args: Any, interval_s: float = 30.0) -> None:
        now = time.monotonic()
        with self._state_lock:
            last = self._timeout_log_ts.get(key)
            if last is not None and (now - last) < interval_s:
                return
            self._timeout_log_ts[key] = now
            if len(self._timeout_log_ts) > _MAX_THROTTLE_LOG_KEYS:
                expire_after = max(float(interval_s) * 2.0, 60.0)
                expired = [k for k, ts in self._timeout_log_ts.items() if (now - ts) > expire_after]
                for k in expired:
                    self._timeout_log_ts.pop(k, None)
                if len(self._timeout_log_ts) > _MAX_THROTTLE_LOG_KEYS:
                    overflow = len(self._timeout_log_ts) - _MAX_THROTTLE_LOG_KEYS
                    oldest = sorted(self._timeout_log_ts.items(), key=lambda kv: kv[1])[:overflow]
                    for k, _ in oldest:
                        self._timeout_log_ts.pop(k, None)
        get_logger().warning(msg, *args)

    def _log_timeout_throttled(self, key: str, msg: str, *args: Any) -> None:
        self._log_throttled(key, msg, *args, interval_s=30.0)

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
            self._log_throttled(
                "connect:unavailable",
                "MPRIS2 D-Bus session connection unavailable: %s",
                exc,
            )
            return None

        if self._closing:
            _close_conn_quietly(conn)
            return None

        with self._state_lock:
            if self._closing:
                _close_conn_quietly(conn)
                return None
            is_reconnect = self._ever_connected
            self._ever_connected = True
            self._conn = conn
        unique_name = str(getattr(conn, "unique_name", "") or "unknown")
        get_logger().info(
            "MPRIS2 D-Bus session %s (unique_name=%s)",
            "reconnected" if is_reconnect else "connected",
            unique_name,
        )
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
            self._log_throttled(
                "ListNames:bad_reply",
                "MPRIS2 ListNames returned unexpected D-Bus reply (%s)",
                _format_dbus_reply_error(reply),
            )
            return []
        names = reply.body[0]
        buses = sorted({str(n) for n in names if isinstance(n, str) and n.startswith(MPRIS_PREFIX)})
        buses_tuple = tuple(buses)
        with self._state_lock:
            buses_changed = self._last_logged_buses != buses_tuple
            if buses_changed:
                self._last_logged_buses = buses_tuple
            self._discovered_buses = list(buses)
            stale = [k for k in self._identity_cache if k not in buses]
            for k in stale:
                self._identity_cache.pop(k, None)
            stale_urls = [k for k in self._bus_media_url_cache if k not in buses]
            for k in stale_urls:
                self._bus_media_url_cache.pop(k, None)
        if buses_changed:
            get_logger().info("MPRIS2 buses changed (%d): %s", len(buses), list(buses))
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
            self._log_throttled(
                f"props_bad_reply:{bus_name}",
                "MPRIS2 GetAll(%s) returned unexpected D-Bus reply (%s)",
                bus_name,
                _format_dbus_reply_error(reply),
            )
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
                    else:
                        self._log_throttled(
                            f"pos_bad_reply:{bus_name}",
                            "MPRIS2 Get(Position) for %s returned unexpected reply (%s)",
                            bus_name,
                            _format_dbus_reply_error(pos_reply),
                        )
                except TimeoutError:
                    self._log_throttled(
                        f"pos_timeout:{bus_name}",
                        "MPRIS2 Get(Position) timed out for %s",
                        bus_name,
                    )
                except Exception as exc:
                    self._log_throttled(
                        f"pos_error:{bus_name}",
                        "MPRIS2 Get(Position) failed for %s (%s: %s)",
                        bus_name,
                        type(exc).__name__,
                        exc,
                    )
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
                    self._log_throttled("ListNames:timeout", "MPRIS2 ListNames timed out within poll budget")
                    return None
                except OSError as exc:
                    self._log_throttled(
                        "ListNames:oserror",
                        "MPRIS2 ListNames I/O error, resetting D-Bus connection: %s",
                        exc,
                    )
                    self._reset_connection(conn)
                    conn = None
                    return None
                except Exception as exc:
                    self._log_throttled(
                        "ListNames:error",
                        "MPRIS2 ListNames failed (%s: %s), resetting D-Bus connection",
                        type(exc).__name__,
                        exc,
                    )
                    self._reset_connection(conn)
                    conn = None
                    return None

                if not buses or self._closing:
                    cleared_active = False
                    with self._state_lock:
                        if self._selected_player == selected_player:
                            self._last_active_bus = ""
                            self._last_accepted_bus_name = ""
                            if self._last_logged_active_state is not None:
                                self._last_logged_active_state = None
                                cleared_active = True
                    if cleared_active and not self._closing:
                        get_logger().info("MPRIS2 active player cleared (no MPRIS buses available)")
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
                        self._log_throttled(f"props_timeout:{bus}", "MPRIS2 player timed out, skipping: %s", bus)
                        continue
                    except OSError as exc:
                        self._log_throttled(
                            f"props_oserror:{bus}",
                            "MPRIS2 player %s I/O error, resetting D-Bus connection: %s",
                            bus,
                            exc,
                        )
                        self._reset_connection(conn)
                        conn = None
                        break
                    except Exception as exc:
                        self._log_throttled(
                            f"props_error:{bus}",
                            "MPRIS2 player %s query failed (%s: %s), skipping",
                            bus,
                            type(exc).__name__,
                            exc,
                        )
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
                    cleared_active = False
                    with self._state_lock:
                        if self._selected_player == selected_player:
                            self._last_active_bus = ""
                            self._last_accepted_bus_name = ""
                            if self._last_logged_active_state is not None:
                                self._last_logged_active_state = None
                                cleared_active = True
                    if cleared_active:
                        get_logger().info("MPRIS2 active player cleared (no active matching player)")
                    return None
                chosen_bus, chosen_snap = chosen
                active_sig = (
                    chosen_snap.track.player_name,
                    chosen_bus,
                    "Playing" if chosen_snap.is_playing else "Paused",
                )
                active_changed = False
                with self._state_lock:
                    if self._selected_player != selected_player:
                        return None
                    self._last_active_bus = chosen_bus
                    self._last_accepted_bus_name = chosen_bus
                    if self._last_logged_active_state != active_sig:
                        self._last_logged_active_state = active_sig
                        active_changed = True
                if active_changed:
                    get_logger().info(
                        "MPRIS2 active player: %s (bus=%s, status=%s)",
                        active_sig[0],
                        active_sig[1],
                        active_sig[2],
                    )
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
                    self._log_throttled("list_players:timeout", "MPRIS2 list_players ListNames timed out")
                    return []
                except OSError as exc:
                    self._log_throttled(
                        "list_players:oserror",
                        "MPRIS2 list_players I/O error, resetting D-Bus connection: %s",
                        exc,
                    )
                    self._reset_connection(conn)
                    conn = None
                    return []
                except Exception as exc:
                    self._log_throttled(
                        "list_players:error",
                        "MPRIS2 list_players failed (%s: %s), resetting D-Bus connection",
                        type(exc).__name__,
                        exc,
                    )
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
        except TimeoutError:
            self._log_throttled(
                f"filter_timeout:{bus}",
                "MPRIS2 filter check timed out for %s",
                bus,
            )
            return False
        except Exception as exc:
            self._log_throttled(
                f"filter_error:{bus}",
                "MPRIS2 filter check failed for %s (%s: %s)",
                bus,
                type(exc).__name__,
                exc,
            )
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
                self._log_throttled(f"cmd:{command}", "MPRIS2 send_command(%s) timed out", command)
                return False
            except OSError as exc:
                self._log_throttled(
                    f"cmd_oserror:{command}",
                    "MPRIS2 send_command(%s) I/O error, resetting D-Bus connection: %s",
                    command,
                    exc,
                )
                self._reset_connection(conn)
                conn = None
                return False
            except Exception as exc:
                self._log_throttled(
                    f"cmd_error:{command}",
                    "MPRIS2 send_command(%s) failed (%s: %s)",
                    command,
                    type(exc).__name__,
                    exc,
                )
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
