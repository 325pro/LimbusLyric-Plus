"""SPlayer-Next loopback API, paired v2 push bridge and opt-in plugin installation."""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import secrets
import socket
import sys
import threading
import time
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import requests

from .. import network
from ..models import LyricLine, LyricWord, ParsedLyric, PlaybackSnapshot, TrackInfo
from ..version import APP_EN_NAME, APP_LEGACY_NAME, APP_VERSION, parse_version_key
from .local_lyrics import _atomic_write
from .lyric_parser import _finish, normalize_text, parse_lyric
from .lyric_providers import LyricProviderEngine, score_candidate
from .splayer_ai import (
    AiCommandCoordinator,
    AiLyricStore,
    AiReviewStore,
    SPlayerAiError,
    SPlayerAiRelay,
)

_HOST = "127.0.0.1"
_PROTOCOL = "limbus-splayer-v2"
_LIMIT = 4 * 1024 * 1024
_ERRORS = (requests.RequestException, OSError, ValueError, TypeError, OverflowError, RecursionError)
_log = logging.getLogger(__name__)


def _local(method, port, path, *, timeout=1.5, **kwargs):
    # Loopback credentials must never be forwarded through environment proxies or redirects.
    response = network.request_with_proxy_fallback(
        method, f"http://{_HOST}:{int(port)}{path}", proxies={"http": "", "all": ""},
        allow_redirects=False, timeout=timeout, **kwargs)
    if not 200 <= response.status_code < 300 or len(response.content) > _LIMIT:
        raise ValueError("Invalid local response")
    return response


def _num(value, default=0):
    try:
        number = float(value)
        return number if math.isfinite(number) else default
    except (TypeError, ValueError, OverflowError):
        return default


def _artist(data):
    artists = data.get("artists") or data.get("artist") or data.get("singer") or []
    if isinstance(artists, str):
        return artists.strip()
    if isinstance(artists, dict):
        artists = [artists]
    if not isinstance(artists, list):
        return ""
    names = [(a.get("name") or a.get("title")) if isinstance(a, dict) else a for a in artists]
    return " / ".join(str(name).strip() for name in names if name)


def _path(data):
    return next((data[key].strip() for key in ("path", "filePath", "file_path", "localPath")
                 if isinstance(data.get(key), str) and data[key].strip()), "")


def _track_key(data):
    if not isinstance(data, dict):
        return ""
    ident = str(data.get("id") or "").strip()
    path = _path(data).replace("\\", "/")
    return "id:" + ident if ident else "path:" + path if path else ""


def parse_now_playing(data: dict) -> PlaybackSnapshot | None:
    raw = data.get("track") if isinstance(data.get("track"), dict) else data
    title = str(raw.get("title") or raw.get("name") or data.get("title") or "").strip()
    if not title:
        return None
    album = raw.get("album") or {}
    if not isinstance(album, dict):
        album = {"name": str(album)}
    cover = next((obj[k].strip() for obj in (album, raw, data)
                  for k in ("cover", "coverUrl", "picUrl", "albumPic", "coverOriginal", "artwork")
                  if isinstance(obj.get(k), str) and obj[k].strip()), "")
    path = _path(raw) or _path(data)
    track = TrackInfo(title=title, artist=_artist(raw) or _artist(data), album=str(album.get("name") or ""),
                      duration_ms=max(0, round(_num(raw.get("duration") or data.get("duration")))),
                      player_name="SPlayer-Next", player_id="splayer", source_platform="splayer",
                      track_id=str(raw.get("id") or data.get("trackId") or path),
                      cover_url=cover, local_audio_path=path)
    state = str(data.get("state") or "").lower()
    playing = state == "playing" if state else bool(data.get("playing") or data.get("isPlaying"))
    speed = _num(data.get("speed", data.get("playbackRate")), 1)
    return PlaybackSnapshot(track, max(0, round(_num(data.get("position", data.get("positionMs"))))),
                            playing, speed if speed > 0 else 1.0, time.monotonic(), True, "splayer")


def parse_splayer_lyrics(data, track: TrackInfo, show_vocalizations: bool = True) -> ParsedLyric:
    if isinstance(data, dict):
        if data.get("lyric_empty"):
            return _finish([], provider="splayer", track_key=track.identity_key)
        data = data.get("lyric", data.get("lines", data.get("lyrics")))
    if isinstance(data, str):
        return parse_lyric(data, provider="splayer", track_key=track.identity_key,
                           show_vocalizations=show_vocalizations)
    rows = []
    for item in data if isinstance(data, list) else ():
        if not isinstance(item, dict):
            continue
        bg = any(str(item.get(k)).lower() in ("true", "1", "yes") for k in
                 ("isBG", "isBg", "isbg", "bg", "background", "is_background"))
        tokens = item.get("words")
        words, fragments = [], []
        for token in tokens if isinstance(tokens, list) else ():
            if isinstance(token, str):
                fragments.append(token)
            elif isinstance(token, dict):
                value = str(token.get("word") or token.get("text") or "")
                fragments.append(value)
                start = _num(token.get("startTime"), -1)
                if value and start >= 0:
                    words.append(LyricWord(round(start), round(_num(token.get("endTime"))), value))
        text = str(item.get("text") or item.get("content") or item.get("lyric") or "").strip()
        joined = "".join(fragments).strip()
        if joined and (not text or normalize_text(text) == normalize_text(joined)):
            text = joined
        else:
            words.clear()
        start = round(_num(item.get("startTime"), words[0].start_ms if words else -1))
        if not text or start < 0:
            continue
        end = round(_num(item.get("endTime"), words[-1].end_ms if words else 0))
        for i, word in enumerate(words[:-1]):
            if word.end_ms <= word.start_ms:
                words[i] = replace(word, end_ms=words[i + 1].start_ms)
        rows.append(LyricLine(start, end, text, str(item.get("translatedLyric") or item.get("translation") or ""),
                              str(item.get("romanLyric") or item.get("romanization") or ""), tuple(words), bg))
    return _finish(rows, provider="splayer", track_key=track.identity_key, show_vocalizations=show_vocalizations)


class SPlayerBridge:
    """Call poll() from a worker or start() for a background poller and push listener."""

    def __init__(self, api_port: int = 14558, bridge_port: int = 14568, *,
                 show_vocalizations: bool = True, mcp_port: int = 14559, access_key: str = "",
                 ai_review_store=None, ai_lyric_store=None, ai_auto_save_lyric=None):
        self.api_port, self.bridge_port = api_port, bridge_port
        self.mcp_port, self.access_key = mcp_port, access_key
        self.show_vocalizations = show_vocalizations
        self.ai_review_store = ai_review_store if ai_review_store is not None else AiReviewStore()
        self.ai_lyric_store = ai_lyric_store if ai_lyric_store is not None else AiLyricStore()
        self._ai_auto_save_lyric = (
            None if ai_auto_save_lyric is None else bool(ai_auto_save_lyric)
        )
        self._ai_relay = SPlayerAiRelay()
        self._ai_commands = AiCommandCoordinator()
        self._playback_commands = AiCommandCoordinator(actions=("play_song", "play_playlist"))
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._server = self._thread = self._http_thread = None
        self._sessions = {}
        self._epoch = 0
        self._key = ""
        self._pending = ""
        self._pending_until = 0.0
        self._snapshot = self._lyric = None
        self._signature = None
        self._track_sig = None
        self._needs_lyric_refresh = False
        self._lyric_refresh_gen = 0
        self._last_poll_lyric_empty = False
        self._retry = 0.0
        self._online = False
        self._mcp_probe_at: float | None = None
        self._mcp_probe_ok = False
        self.lyric_empty = False
        self.lyric_offset_ms = 0
        self.lyric_revision = 0

    @property
    def ai_auto_save_lyric(self) -> bool:
        override = getattr(self, "_ai_auto_save_lyric", None)
        if override is not None:
            return bool(override)
        try:
            from ..config import get_config_dir

            raw = (get_config_dir() / "wuxian_v3_settings.json").read_text(encoding="utf-8-sig")
            data = json.loads(raw)
            ai = data.get("ai_workbench") if isinstance(data, dict) else None
            if isinstance(ai, dict) and type(ai.get("auto_save_lyric")) is bool:
                return ai["auto_save_lyric"]
        except Exception:
            pass
        return True

    @ai_auto_save_lyric.setter
    def ai_auto_save_lyric(self, value) -> None:
        self._ai_auto_save_lyric = bool(value)

    @property
    def is_online(self) -> bool:
        with self._lock:
            return bool(self._online)

    def is_mcp_reachable(self, *, ttl: float = 2.0) -> bool:
        """Cached loopback check for SPlayer's local MCP port (works even if HTTP API 14558 is off)."""
        now = time.monotonic()
        with self._lock:
            if ttl > 0 and self._mcp_probe_at is not None and (now - self._mcp_probe_at) < ttl:
                return bool(self._mcp_probe_ok)
        ok = is_mcp_reachable(mcp_port=self.mcp_port)
        with self._lock:
            self._mcp_probe_at = now
            self._mcp_probe_ok = ok
        return ok

    @property
    def snapshot(self) -> PlaybackSnapshot | None:
        with self._lock:
            return self._snapshot if self._online else None

    @property
    def lyric(self) -> ParsedLyric | None:
        with self._lock:
            return replace(self._lyric, lines=list(self._lyric.lines)) if self._lyric else None

    def _status_unlocked(self) -> dict:
        snap = self._snapshot if self._online else None
        return dict(
            ok=True,
            app=APP_LEGACY_NAME,
            ext_version=APP_VERSION,
            protocol=_PROTOCOL,
            connected=self._online,
            splayer_online=self._online,
            splayer_state=("playing" if snap.is_playing else "paused") if snap else "offline",
            track_switching=bool(self._pending and time.monotonic() < self._pending_until),
            title=snap.track.title if snap else "",
            artist=snap.track.artist if snap else "",
            position_ms=snap.position_ms if snap else 0,
            lyric_empty=self.lyric_empty,
            word_timed=bool(self._lyric and self._lyric.is_word_by_word),
            lyric_revision=self.lyric_revision,
            lyric_offset_ms=self.lyric_offset_ms,
        )

    def get_atomic_state(self) -> tuple[PlaybackSnapshot | None, ParsedLyric | None, int]:
        """Return (snapshot, lyric, lyric_revision) atomically under a single lock."""
        with self._lock:
            snap = self._snapshot if self._online else None
            if snap is None:
                return None, None, self.lyric_revision
            lyric = None
            if self._lyric is not None and (
                not self._lyric.source_track_id
                or self._lyric.source_track_id == snap.track.identity_key
            ):
                lyric = replace(self._lyric, lines=list(self._lyric.lines))
            return snap, lyric, self.lyric_revision

    def get_atomic_poll_state(self) -> tuple[dict, PlaybackSnapshot | None, ParsedLyric | None, int]:
        """Return (status_dict, snapshot, lyric, lyric_revision) atomically under a single lock."""
        with self._lock:
            st = self._status_unlocked()
            snap = self._snapshot if self._online else None
            lyric = None
            if snap is not None and self._lyric is not None and (
                not self._lyric.source_track_id
                or self._lyric.source_track_id == snap.track.identity_key
            ):
                lyric = replace(self._lyric, lines=list(self._lyric.lines))
            return st, snap, lyric, self.lyric_revision

    @staticmethod
    def _lyrics_equal(a: ParsedLyric, b: ParsedLyric) -> bool:
        if (
            a.source_track_id != b.source_track_id
            or a.body_sha256 != b.body_sha256
            or a.is_word_by_word != b.is_word_by_word
            or a.has_translation != b.has_translation
            or a.is_instrumental != b.is_instrumental
            or len(a.lines) != len(b.lines)
        ):
            return False
        for la, lb in zip(a.lines, b.lines):
            if (
                la.start_ms != lb.start_ms
                or la.end_ms != lb.end_ms
                or la.text != lb.text
                or la.translation != lb.translation
                or la.romanization != lb.romanization
                or la.is_background != lb.is_background
                or tuple((w.start_ms, w.end_ms, w.text) for w in la.words)
                != tuple((w.start_ms, w.end_ms, w.text) for w in lb.words)
            ):
                return False
        return True

    def _set_lyric(self, lyric=None, *, empty=False, force_bump=False, expected_refresh_gen=None):
        if expected_refresh_gen is not None and expected_refresh_gen != self._lyric_refresh_gen:
            return
        if expected_refresh_gen is None:
            self._lyric_refresh_gen += 1
        if (
            not force_bump
            and lyric is not None
            and self._lyric is not None
            and self._lyrics_equal(self._lyric, lyric)
        ):
            self._needs_lyric_refresh = False
            self.lyric_empty = False
            self._retry = 0
            return
        if not force_bump and empty and self.lyric_empty:
            self._needs_lyric_refresh = False
            self._retry = time.monotonic() + 10
            return
        self._epoch += 1
        self.lyric_revision += 1
        self._lyric = lyric
        self.lyric_empty = empty
        self._needs_lyric_refresh = False
        self._retry = time.monotonic() + 10 if empty else 0

    def poll_snapshot(self) -> PlaybackSnapshot | None:
        with self._lock:
            epoch = self._epoch
        try:
            data = _local("GET", self.api_port, "/api/now-playing").json()
            if not isinstance(data, dict):
                raise ValueError("Invalid playback state")
            snapshot = parse_now_playing(data)
        except _ERRORS:
            with self._lock:
                if self._epoch == epoch:
                    self._online = False
            return None
        with self._lock:
            if self._epoch != epoch:
                return self.snapshot
            self._online = True
            if not snapshot:
                if self._snapshot:
                    self._set_lyric()
                self._snapshot, self._key = None, ""
                self._track_sig = None
                self._last_poll_lyric_empty = False
                return None
            key = _track_key(data.get("track") or data) or _track_key(data)
            if self._pending and self._pending != key and time.monotonic() < self._pending_until:
                return None
            self._pending = ""
            lyric_empty_flag = bool(data.get("lyric_empty") is True)
            prev_poll_lyric_empty = self._last_poll_lyric_empty
            line_count = data.get("lyricLineCount")
            lyric_avail = data.get("lyricAvailable")
            track_sig = (snapshot.track.identity_key, key, self.show_vocalizations)
            signature = (
                snapshot.track.identity_key,
                key,
                line_count,
                lyric_avail,
                lyric_empty_flag,
                self.show_vocalizations,
            )
            if track_sig != self._track_sig or (not self._snapshot and self._lyric is None):
                self.lyric_offset_ms = 0
                self._set_lyric(empty=lyric_empty_flag, force_bump=True)
            elif self._lyric is not None:
                if lyric_empty_flag and not prev_poll_lyric_empty:
                    # P2-03: Only clear loaded lyrics on a genuine rising edge of lyric_empty!
                    self._set_lyric(None, empty=True, force_bump=True)
                elif not lyric_empty_flag and signature != self._signature:
                    if lyric_avail is True and line_count in (None, 0, len(self._lyric.lines)):
                        # Metadata caught up to already-loaded lyrics: keep self._lyric intact!
                        pass
                    elif (
                        isinstance(line_count, int)
                        and not isinstance(line_count, bool)
                        and line_count > 0
                        and line_count != len(self._lyric.lines)
                    ):
                        # Lyric source changed inside SPlayer: keep old lyrics visible until refresh succeeds!
                        self._lyric_refresh_gen += 1
                        self._needs_lyric_refresh = True
                        self._retry = 0
            elif signature != self._signature:
                if lyric_empty_flag != self.lyric_empty:
                    self._set_lyric(None, empty=lyric_empty_flag, force_bump=True)
                else:
                    self._retry = 0
            self._last_poll_lyric_empty = lyric_empty_flag
            self._track_sig = track_sig
            self._signature, self._key, self._snapshot = signature, key, snapshot
            if "lyricOffsetMs" in data:
                self.lyric_offset_ms = round(_num(data["lyricOffsetMs"]))
            return snapshot

    def poll_lyrics(self, *, force: bool = False) -> ParsedLyric | None:
        with self._lock:
            snapshot = self.snapshot
            if not snapshot or self._pending:
                return None
            if not force and ((self._lyric and not self._needs_lyric_refresh) or time.monotonic() < self._retry):
                return self.lyric
            epoch, key, refresh_gen = self._epoch, self._key, self._lyric_refresh_gen
            self._retry = time.monotonic() + 1
        try:
            data = _local("GET", self.api_port, "/api/lyrics").json()
            if isinstance(data, dict):
                returned = _track_key(data.get("track"))
                returned_id = str(data.get("trackId") or "")
                if ((returned and returned != key) or
                        (returned_id and returned_id != snapshot.track.track_id)):
                    return None
                if data.get("error") == "lyric_empty":
                    data = dict(data, lyric_empty=True)
                elif data.get("loading") or (data.get("error") and not data.get("lyric_empty")):
                    return None
            elif not isinstance(data, (list, str)):
                return None
            result = parse_splayer_lyrics(data, snapshot.track, self.show_vocalizations)
        except _ERRORS:
            return None
        with self._lock:
            if epoch != self._epoch:
                return self.lyric if self._snapshot and self._snapshot.track.identity_key == snapshot.track.identity_key else None
            if refresh_gen != self._lyric_refresh_gen:
                # P1-02: Superseded by a newer refresh request; keep _needs_lyric_refresh intact and retry promptly!
                if self._needs_lyric_refresh:
                    self._retry = 0
                return self.lyric if self._snapshot and self._snapshot.track.identity_key == snapshot.track.identity_key else None
            empty = not result.lines and not result.is_instrumental
            self._set_lyric(None if empty else result, empty=empty, expected_refresh_gen=refresh_gen)
            if isinstance(data, dict) and "lyricOffsetMs" in data:
                self.lyric_offset_ms = round(_num(data["lyricOffsetMs"]))
            return self.lyric if self._snapshot and self._snapshot.track.identity_key == snapshot.track.identity_key else None

    def poll(self) -> PlaybackSnapshot | None:
        if self.poll_snapshot():
            self.poll_lyrics()
        return self.snapshot

    def resolve_lyrics(self, providers: LyricProviderEngine, settings: dict) -> ParsedLyric | None:
        """Called by a worker. An empty API response releases search, a pending request does not."""
        with self._lock:
            if not self.lyric_empty or not self.snapshot:
                return self.lyric if self.snapshot else None
            track, epoch = self._snapshot.track, self._epoch
        result = providers.find(track, settings)
        with self._lock:
            return result if self._epoch == epoch and self.snapshot else None

    def status(self) -> dict:
        with self._lock:
            return self._status_unlocked()

    def _event(self, client, token, data, push):
        seq, event = data.get("sequence"), data.get("event")
        key = data.get("trackKey", "")
        if (type(seq) is not int or seq < 0 or not isinstance(key, str)
                or event not in ("trackChange", "lyricChange", "playStateChange")):
            return 400, {"error": "bad-event"}
        with self._lock:
            session = self._sessions.get(client)
            if not session or not secrets.compare_digest(session[0], token):
                return 401, {"error": "bad-token"}
            if seq <= session[1]:
                return 409, {"error": "stale-event"}
            if push:
                if (not self.snapshot or not key or self._pending or key != self._key
                        or (data.get("track") and _track_key(data["track"]) != key)):
                    self._wake.set()
                    return 409, {"error": "track-not-current"}
                if event != "lyricChange" or not isinstance(data.get("lines"), list):
                    return 400, {"error": "bad-lyrics"}
                track, epoch = self._snapshot.track, self._epoch
            else:
                if event == "trackChange":
                    self._pending = key
                    self._pending_until = time.monotonic() + 2
                    self._snapshot = None
                    self._set_lyric()
                elif event == "lyricChange" and (not key or key == self._key):
                    if self._lyric is not None:
                        self._lyric_refresh_gen += 1
                        self._needs_lyric_refresh = True
                        self._retry = 0
                    else:
                        self._set_lyric()
                session[1] = seq
                self._wake.set()
                return 200, {"ok": True, "sequence": seq}
        result = parse_splayer_lyrics(data, track, self.show_vocalizations)
        with self._lock:
            if session is not self._sessions.get(client) or seq <= session[1]:
                return 409, {"error": "stale-event"}
            if epoch != self._epoch:
                return 409, {"error": "track-not-current"}
            empty = not result.lines and not result.is_instrumental
            self._set_lyric(None if empty else result, empty=empty)
            if "lyricOffsetMs" in data:
                self.lyric_offset_ms = round(_num(data["lyricOffsetMs"]))
            session[1] = seq
            self._wake.set()
            return 200, {"ok": True, "sequence": seq}

    def start(self, interval: float = .25) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop = stop = threading.Event()
            self._wake.clear()
            if self._server is None:
                try:
                    server = ThreadingHTTPServer((_HOST, self.bridge_port), _Handler)
                    server.bridge = self
                    self._server = server
                    self.bridge_port = server.server_port
                    self._http_thread = threading.Thread(
                        target=server.serve_forever, args=(.1,), daemon=True,
                        name="Wuxian-SPlayer-HTTP",
                    )
                    self._http_thread.start()
                except OSError as exc:
                    self._server = None
                    self._http_thread = None
                    _log.warning(
                        "SPlayer push listener failed to bind %s:%s (%s); continuing with polling loop",
                        _HOST, self.bridge_port, exc,
                    )
            server_ready = self._server is not None

            def worker():
                while not stop.is_set():
                    self._wake.clear()
                    try:
                        self.poll()
                    except Exception:
                        _log.exception("SPlayer polling failed")
                    self._wake.wait(max(.05, interval))

            self._thread = threading.Thread(target=worker, name="Wuxian-SPlayer-Poll", daemon=True)
            self._thread.start()
        if server_ready:
            self._ai_relay.open()
            self._ai_commands.open()
            self._playback_commands.open()

    def shutdown(self, *, blocking: bool = True, join_timeout: float = 3.5) -> threading.Thread | None:
        """Stop bridge server and poller. Set blocking=False to tear down cleanly off the GUI thread."""
        with self._lock:
            server, http_thread, poll_thread = self._server, self._http_thread, self._thread
            self._server = self._http_thread = self._thread = None
            self._stop.set()
            self._wake.set()
            self._sessions.clear()
            self._snapshot = None
            self._signature = None
            self._track_sig = None
            self._needs_lyric_refresh = False
            self._lyric_refresh_gen = 0
            self._last_poll_lyric_empty = False
            self._pending = ""
            self._online = False
            self._set_lyric()

        # Wake long-poll waiters and interrupt in-flight relay sockets off the GUI path.
        try:
            self._ai_commands.close()
            self._playback_commands.close()
        except Exception:
            pass
        try:
            self._ai_relay.close()
        except Exception:
            pass

        def _teardown() -> None:
            if server is not None:
                try:
                    server.shutdown()
                except Exception:
                    pass
                try:
                    server.server_close()
                except Exception:
                    pass
            if http_thread is not None and http_thread != threading.current_thread():
                http_thread.join(timeout=min(2.0, join_timeout))
            if poll_thread is not None and poll_thread != threading.current_thread():
                poll_thread.join(timeout=join_timeout)

        if blocking:
            _teardown()
            return None
        bg = threading.Thread(target=_teardown, name="Wuxian-SPlayer-Shutdown", daemon=True)
        bg.start()
        return bg

    def close(self) -> None:
        self.shutdown(blocking=True, join_timeout=3.5)

    def send_command(self, command: str) -> bool:
        if command in ("toggle", "playpause"):
            snap = self.snapshot
            command = "pause" if snap and snap.is_playing else "play"
        if command not in ("play", "pause", "next", "prev"):
            return False
        try:
            _local("POST", self.api_port, "/api/" + command)
            self._wake.set()
            return True
        except _ERRORS:
            return False

    def playback_command_status(self) -> dict:
        return self._playback_commands.status()

    def request_playback_command(self, action: str, force_refresh: bool = False, payload=None) -> dict:
        if self._server is None:
            return {"ok": False, "message": "提词器直连未开启。"}
        return self._playback_commands.request_command(action, force_refresh, payload=payload)

    def wait_playback_command(self, command_id: str, timeout: float = 12.0):
        return self._playback_commands.wait_ai_command(command_id, timeout=timeout)

    def cancel_pending_playback_command(self, command_id: str):
        return self._playback_commands.cancel_pending_ai_command(command_id)

    def _try_playback(self, action: str, payload: dict, timeout: float) -> tuple[str, dict]:
        if self._server is None:
            return "", {}
        for via, status, request, wait, cancel in (
            ("bridge", self.playback_command_status, self.request_playback_command,
             self.wait_playback_command, self.cancel_pending_playback_command),
            ("ai", self.ai_command_status, self.request_ai_command,
             self.wait_ai_command, self.cancel_pending_ai_command),
        ):
            if not status().get("online"):
                continue
            cmd_id = request(action, force_refresh=False, payload=payload).get("id")
            if not cmd_id:
                continue
            result = wait(cmd_id, timeout=timeout) or {}
            if result.get("status") == "pending":
                cancel(cmd_id)
            # A running playlist can already be audible. Never restart it through another route.
            started = action == "play_playlist" and result.get("queuedCount", 0) > 0
            if started or (result.get("status") == "done" and result.get("ok")):
                self._wake.set()
                _log.info("SPlayer %s succeeded via %s", action, via)
                return via, result
            _log.warning("SPlayer %s via %s failed or timed out", action, via)
        return "", {}

    def play_playlist(self, tracks: list[dict], *, timeout: float = 35.0) -> dict:
        songs = []
        for item in tracks:
            if not isinstance(item, dict):
                continue
            title = str(item.get("song_title") or item.get("title") or "").strip()
            if not title:
                continue
            songs.append({
                "title": title[:200], "artist": str(item.get("artist") or "").strip()[:200],
                "platform": _map_splayer_platform(item.get("platform") or ""),
                "neteaseSongId": str(item.get("netease_song_id") or item.get("neteaseSongId") or "")[:20],
                "qqSongmid": str(item.get("qq_songmid") or item.get("qqSongmid") or "")[:64],
            })
            if len(songs) == 20:
                break
        total = len(songs)
        via, result = self._try_playback("play_playlist", {"tracks": songs}, timeout) if songs else ("", {})
        queued = min(total, result.get("queuedCount", 1)) if via else 0
        return {"played": queued > 0, "queued": queued, "total": total, "via": via,
                "message": result.get("message") or (f"已在 SPlayer-Next 播放并入队 {queued}/{total} 首"
                                                   if queued else "直连插件未能播放歌单")}

    def play_track(self, track: TrackInfo | dict | str, artist: str = "", platform_hint: str = "",
                   *, netease_song_id: str = "", qq_songmid: str = "") -> bool:
        if isinstance(track, (str, TrackInfo)) and self._server is not None:
            song = track if isinstance(track, TrackInfo) else TrackInfo(title=track, artist=artist)
            if song.is_valid:
                platform = _map_splayer_platform(platform_hint) or _map_splayer_platform(song.source_platform)
                payload = {
                    "title": song.title.strip()[:200], "artist": (song.artist or artist or "").strip()[:200],
                    "platform": platform,
                }
                if netease_song_id:
                    payload["neteaseSongId"] = str(netease_song_id)
                if qq_songmid:
                    payload["qqSongmid"] = str(qq_songmid)
                via, _ = self._try_playback("play_song", payload, 12.0)
                if via:
                    return True

        success = play_track(track, artist, platform_hint, mcp_port=self.mcp_port, access_key=self.access_key,
                             netease_song_id=netease_song_id, qq_songmid=qq_songmid)
        if success:
            self._wake.set()
        return success

    # -- AI assistant bridge support -------------------------------------------------
    def ai_command_status(self) -> dict:
        return self._ai_commands.status()

    def request_ai_command(self, action: str, force_refresh: bool = False, payload=None) -> dict:
        if action not in AiCommandCoordinator.ACTIONS:
            return {"ok": False, "message": "不支持的 AI 请求。"}
        if self._server is None:
            return {"ok": False, "message": "提词器直连未开启。请先启用 SPlayer-Next 直连。"}
        return self._ai_commands.request_command(action, force_refresh, payload=payload)

    def wait_ai_command(self, command_id: str, timeout: float = 6.0):
        return self._ai_commands.wait_ai_command(command_id, timeout=timeout)

    def cancel_pending_ai_command(self, command_id: str):
        return self._ai_commands.cancel_pending_ai_command(command_id)

    def _apply_ai_review_push(self, client, origin, payload):
        def check_push():
            self._ai_commands.check_command_push(payload, "generate_review", client, origin)

        check_push()
        result = self.ai_review_store.add(payload, before_commit=check_push)
        if not result.get("ok"):
            reason = result.get("reason", "review-storage-failed")
            status = {"invalid-review-payload": 400, "stale-ai-review": 409}.get(reason, 500)
            raise SPlayerAiError(status, reason)
        record = result["record"]
        self._ai_commands.complete_command_push(
            payload, "generate_review", origin,
            record["id"], record["title"], "已生成最新乐评",
        )
        return {
            "ok": True,
            "id": record["id"],
            "revision": result["revision"],
            "count": result["count"],
        }

    def _apply_ai_lyric_save(self, client, origin, payload):
        def check_push():
            self._ai_commands.check_command_push(payload, "translate_lyric", client, origin)

        check_push()
        if payload.get("automatic") is True and not self.ai_auto_save_lyric:
            return {"ok": False, "reason": "auto-save-disabled"}
        result = self.ai_lyric_store.save(payload, overwrite=True, before_commit=check_push)
        if not result.get("ok"):
            reason = result.get("reason", "lyric-write-failed")
            raise SPlayerAiError(400 if reason == "invalid-lyric-payload" else 500, reason)
        record = result.get("record") or {}
        message = "已写入播放器歌词库" if result.get("mode") == "repo" else "已保存至暂存目录"
        self._ai_commands.complete_command_push(
            payload, "translate_lyric", origin,
            record.get("id"), record.get("title", ""), message,
        )
        return result

    def _apply_ai_lyric_push(self, client, origin, payload):
        key = payload.get("trackKey")
        lines = payload.get("lines")
        track_obj = payload.get("track")
        if (
            not isinstance(key, str)
            or not key
            or len(key) > 2048
            or not isinstance(lines, list)
            or not lines
        ):
            raise SPlayerAiError(400, "invalid-lyric-payload")
        if track_obj is not None and (
            not isinstance(track_obj, dict) or _track_key(track_obj) != key
        ):
            raise SPlayerAiError(400, "invalid-lyric-payload")
        with self._lock:
            if self._server is None:
                raise SPlayerAiError(503, "bridge-unavailable")
            if not self._online or not self._key or self._key != key:
                self._wake.set()
                raise SPlayerAiError(409, "track-not-current")
            if self._snapshot is not None:
                track = self._snapshot.track
            else:
                track = TrackInfo(
                    title=str((track_obj or {}).get("title") or key),
                    track_id=key,
                    player_name="SPlayer-Next",
                    player_id="splayer",
                    source_platform="splayer",
                )
            epoch = self._epoch
            show_vocalizations = self.show_vocalizations
        try:
            parsed = parse_splayer_lyrics(
                {"lines": lines, "lyric_empty": False}, track, show_vocalizations
            )
        except _ERRORS as exc:
            raise SPlayerAiError(422, "lyric-ingest-failed") from exc
        if not parsed.lines and not parsed.is_instrumental:
            raise SPlayerAiError(422, "lyric-ingest-failed")
        with self._lock:
            if self._server is None:
                raise SPlayerAiError(503, "bridge-unavailable")
            if epoch != self._epoch or not self._online or self._key != key:
                self._wake.set()
                raise SPlayerAiError(409, "track-not-current")
            self._set_lyric(parsed, force_bump=True)
            if "lyricOffsetMs" in payload:
                self.lyric_offset_ms = round(_num(payload["lyricOffsetMs"]))
            revision = self.lyric_revision
            self._wake.set()
        response = {"ok": True, "lines": len(parsed.lines), "revision": revision}
        if payload.get("saveToPlayer") is True and self.ai_auto_save_lyric:
            response["saved"] = self.ai_lyric_store.save(payload)
        return response


_CORS_ALLOWED_HEADERS = (
    "X-Limbus-Bridge, X-Limbus-Client, X-Limbus-Token, "
    "X-Limbus-Relay-Token, Content-Type"
)
_CORS_ALLOWED_HEADER_NAMES = frozenset(
    {"x-limbus-bridge", "x-limbus-client", "x-limbus-token", "x-limbus-relay-token", "content-type"}
)
_BRIDGE_POST_LIMITS = {
    "/notify": 65536,
    "/push-lyrics": _LIMIT,
    "/push-ai-lyrics": _LIMIT,
    "/push-ai-review": 262144,
    "/save-ai-lyric": _LIMIT,
    "/ai-command/result": 16384,
    "/playback-command/result": 16384,
    "/ai-relay/start": 524288,
    "/ai-relay/cancel": 4096,
}
_OPTIONS_METHODS = {
    "/pair": "GET",
    "/ping": "GET",
    "/status": "GET",
    "/notify": "POST",
    "/push-lyrics": "POST",
    "/push-ai-lyrics": "POST",
    "/push-ai-review": "POST",
    "/save-ai-lyric": "POST",
    "/ai-command/poll": "GET",
    "/ai-command/result": "POST",
    "/playback-command/poll": "GET",
    "/playback-command/result": "POST",
    "/ai-relay/start": "POST",
    "/ai-relay/poll": "GET",
    "/ai-relay/cancel": "POST",
}


def _origin_allowed(origin: str) -> bool:
    if not isinstance(origin, str):
        return False
    origin = origin.strip()
    if not origin:
        return False
    low = origin.lower()
    if low in (
        "null",
        "tauri://localhost",
        "http://tauri.localhost",
        "https://tauri.localhost",
    ):
        return True
    if low.startswith("file://"):
        return True
    try:
        parsed = urlsplit(origin)
        scheme = parsed.scheme.lower()
        if scheme == "app":
            return True
        if scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1"):
            if parsed.username is not None or parsed.password is not None:
                return False
            _ = parsed.port
            return bool(parsed.netloc)
    except ValueError:
        return False
    return False


class _Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(3)
        self._cors_origin = ""

    def log_message(self, *args):
        pass

    def _reply(self, status, body):
        try:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        except (TypeError, ValueError):
            status = 500
            raw = b'{"ok":false,"error":"serialization-failed"}'
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Vary", "Origin")
            if self._cors_origin:
                self.send_header("Access-Control-Allow-Origin", self._cors_origin)
                if self.command == "OPTIONS" and status == 200:
                    self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                    self.send_header("Access-Control-Allow-Headers", _CORS_ALLOWED_HEADERS)
            self.end_headers()
            self.wfile.write(raw)
        except OSError:
            pass

    def _check_source(self):
        self._cors_origin = ""
        host_values = self.headers.get_all("Host", [])
        port = self.server.server_port
        allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if len(host_values) != 1 or host_values[0].strip().lower() not in allowed_hosts:
            return False, "invalid-host"
        origin_values = self.headers.get_all("Origin", [])
        if origin_values:
            if len(origin_values) != 1:
                return False, "invalid-origin"
            origin = origin_values[0].strip()
            if not _origin_allowed(origin):
                return False, "invalid-origin"
            self._cors_origin = origin
        return True, ""

    def _read_json_body(self, limit):
        if self.headers.get("Transfer-Encoding"):
            return 413, {"ok": False, "error": "bad-length"}
        length_raw = (self.headers.get("Content-Length") or "").strip()
        if not re.fullmatch(r"[0-9]+", length_raw):
            return 413, {"ok": False, "error": "bad-length"}
        length = int(length_raw)
        if not 0 < length <= limit:
            return 413, {"ok": False, "error": "bad-length"}
        if self.headers.get_content_type() != "application/json":
            return 415, {"ok": False, "error": "expected-json"}
        try:
            data = self.rfile.read(length)
        except OSError:
            return 400, {"ok": False, "error": "bad-request"}
        if len(data) != length:
            return 400, {"ok": False, "error": "bad-request"}
        try:
            body = json.loads(data.decode("utf-8"))
        except (ValueError, UnicodeError, RecursionError):
            return 400, {"ok": False, "error": "bad-request"}
        if not isinstance(body, dict):
            return 400, {"ok": False, "error": "bad-request"}
        return None, body

    def _dispatch(self):
        bridge = self.server.bridge
        ok, code = self._check_source()
        if not ok:
            return 403, {"ok": False, "error": code}
        path = self.path.partition("?")[0].rstrip("/") or "/"
        query = self.path.partition("?")[2]
        if self.command == "GET" and path == "/ping":
            return 200, {"ok": True, "app": "LimbusLyric", "protocol": _PROTOCOL}
        client = self.headers.get("X-Limbus-Client", "")
        token = self.headers.get("X-Limbus-Token", "")
        if (
            self.headers.get("X-Limbus-Bridge") != _PROTOCOL
            or not re.fullmatch(r"[a-f0-9]{32}", client)
            or not token.isascii()
        ):
            return 403, {"ok": False, "error": "invalid-client"}
        with bridge._lock:
            if bridge._server is not self.server:
                return 503, {"ok": False, "error": "closing"}
            if self.command == "GET" and path == "/pair":
                if len(bridge._sessions) >= 64:
                    bridge._sessions.pop(next(iter(bridge._sessions)))
                new_token = secrets.token_urlsafe(32)
                bridge._sessions[client] = [new_token, -1]
                return 200, dict(
                    ok=True, app=APP_LEGACY_NAME, protocol=_PROTOCOL,
                    client=client, token=new_token,
                )
            session = bridge._sessions.get(client)
            if not session or not secrets.compare_digest(token, session[0]):
                return 401, {"ok": False, "error": "bad-token"}
            if self.command == "GET" and path == "/status":
                return 200, dict(bridge.status(), client=client)

        if self.command == "GET":
            if path == "/ai-relay/poll":
                try:
                    values = parse_qs(query, keep_blank_values=True, max_num_fields=3)
                    ids, waits = values.get("id", []), values.get("wait", ["0"])
                    if (
                        len(ids) != 1
                        or len(waits) != 1
                        or not re.fullmatch(r"(?:[0-9]|1[0-5])", waits[0])
                    ):
                        raise ValueError
                except ValueError:
                    raise SPlayerAiError(400, "invalid-relay-query") from None
                job_token = self.headers.get("X-Limbus-Relay-Token", "")
                return 200, bridge._ai_relay.poll(ids[0], client, job_token, int(waits[0]))
            if path in ("/ai-command/poll", "/playback-command/poll"):
                try:
                    values = parse_qs(query, keep_blank_values=True, max_num_fields=4)
                    waits = values.get("wait", ["0"])
                    if len(waits) != 1 or not re.fullmatch(r"(?:[0-9]|1[0-5])", waits[0]):
                        raise ValueError
                except ValueError:
                    raise SPlayerAiError(400, "invalid-command-wait") from None

                def authorized():
                    with bridge._lock:
                        if bridge._server is not self.server:
                            return False
                        sess = bridge._sessions.get(client)
                        return bool(sess and secrets.compare_digest(token, sess[0]))

                queue = bridge._playback_commands if path == "/playback-command/poll" else bridge._ai_commands
                return 200, queue.poll(
                    client, int(waits[0]), authorized=authorized,
                    origin=self.headers.get("Origin", ""),
                )
            return 404, {"ok": False, "error": "unknown-endpoint"}

        if self.command != "POST" or path not in _BRIDGE_POST_LIMITS:
            return 404, {"ok": False, "error": "unknown-endpoint"}
        error_status, body = self._read_json_body(_BRIDGE_POST_LIMITS.get(path, _LIMIT))
        if error_status is not None:
            return error_status, body
        origin = self.headers.get("Origin", "")
        if path in ("/notify", "/push-lyrics"):
            return bridge._event(client, token, body, path == "/push-lyrics")
        if path == "/push-ai-review":
            return 200, bridge._apply_ai_review_push(client, origin, body)
        if path == "/save-ai-lyric":
            return 200, bridge._apply_ai_lyric_save(client, origin, body)
        if path == "/push-ai-lyrics":
            return 200, bridge._apply_ai_lyric_push(client, origin, body)
        if path == "/playback-command/result":
            return 200, bridge._playback_commands.report_result(body)
        if path == "/ai-command/result":
            return 200, bridge._ai_commands.report_result(body)
        if path == "/ai-relay/start":
            return 200, bridge._ai_relay.start(client, body)
        if path == "/ai-relay/cancel":
            job_token = self.headers.get("X-Limbus-Relay-Token", "")
            return 200, bridge._ai_relay.cancel(
                body.get("id"), client, job_token, ack=body.get("ack") is True
            )
        return 404, {"ok": False, "error": "unknown-endpoint"}

    def do_OPTIONS(self):
        self._cors_origin = ""
        try:
            ok, code = self._check_source()
            if not ok:
                self._reply(403, {"ok": False, "error": code})
                return
            if not self.headers.get_all("Origin", []):
                self._reply(403, {"ok": False, "error": "origin-required"})
                return
            path = self.path.partition("?")[0].rstrip("/") or "/"
            requested_method = (self.headers.get("Access-Control-Request-Method") or "").strip().upper()
            if _OPTIONS_METHODS.get(path) != requested_method:
                self._reply(403, {"ok": False, "error": "invalid-preflight"})
                return
            requested_headers = {
                name.strip().lower()
                for name in (self.headers.get("Access-Control-Request-Headers") or "").split(",")
                if name.strip()
            }
            if not requested_headers <= _CORS_ALLOWED_HEADER_NAMES:
                self._reply(403, {"ok": False, "error": "invalid-preflight"})
                return
            self._reply(200, {"ok": True})
        except Exception:
            _log.exception("SPlayer bridge preflight failed")
            self._reply(500, {"ok": False, "error": "preflight-failed"})

    def do_GET(self):
        try:
            status, body = self._dispatch()
        except SPlayerAiError as exc:
            status, body = exc.status, {"ok": False, "error": exc.error}
        except _ERRORS:
            status, body = 400, {"ok": False, "error": "bad-request"}
        except Exception:
            _log.exception("SPlayer bridge request failed")
            status, body = 500, {"ok": False, "error": "bridge-operation-failed"}
        self._reply(status, body)

    do_POST = do_GET


def _tracks(result):
    values = [result.get("structuredContent"), result]
    for item in result.get("content", []):
        if isinstance(item, dict) and item.get("type") == "text":
            try:
                values.append(json.loads(item.get("text") or ""))
            except ValueError:
                pass
    for value in values:
        if isinstance(value, dict):
            for node in (value, value.get("data")):
                if isinstance(node, dict):
                    for key in ("tracks", "songs", "list", "items", "results"):
                        if isinstance(node.get(key), list):
                            yield from node[key]
        elif isinstance(value, list):
            yield from value


def _map_splayer_platform(hint: str) -> str:
    raw = str(hint or "").strip().lower()
    if not raw:
        return ""
    if any(tok in raw for tok in ("netease", "网易", "cloudmusic")):
        return "netease"
    if any(tok in raw for tok in ("qq", "tencent")):
        return "qqmusic"
    if any(tok in raw for tok in ("kugou", "酷狗", "kgmusic")):
        return "kugou"
    return ""


def _running_splayer_dirs() -> list[Path]:
    """Read process names, opening only SPlayer-Next with query-limited access."""
    found: list[Path] = []
    if sys.platform != "win32":
        return found
    import ctypes as c
    from ctypes import wintypes as w

    class Entry(c.Structure):
        _fields_ = [
            ("size", w.DWORD), ("usage", w.DWORD), ("pid", w.DWORD),
            ("heap", c.c_size_t), ("module", w.DWORD), ("threads", w.DWORD),
            ("parent", w.DWORD), ("priority", w.LONG), ("flags", w.DWORD),
            ("exe", w.WCHAR * 260),
        ]

    try:
        api = c.WinDLL("kernel32")
        api.CreateToolhelp32Snapshot.restype = w.HANDLE
        api.OpenProcess.restype = w.HANDLE
        api.CloseHandle.argtypes = [w.HANDLE]
        api.Process32FirstW.argtypes = api.Process32NextW.argtypes = [w.HANDLE, c.POINTER(Entry)]
        api.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, c.POINTER(w.DWORD)]
        snapshot = api.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS
        if not snapshot or snapshot == c.c_void_p(-1).value:
            return found
        try:
            entry = Entry()
            entry.size = c.sizeof(entry)
            ok = api.Process32FirstW(snapshot, c.byref(entry))
            while ok:
                name = entry.exe.casefold()
                if name in ("splayer-next.exe", "splayer.exe"):
                    handle = api.OpenProcess(0x1000, False, entry.pid)
                    if handle:
                        try:
                            buf = c.create_unicode_buffer(32768)
                            size = w.DWORD(len(buf))
                            if api.QueryFullProcessImageNameW(handle, 0, buf, c.byref(size)):
                                found.append(Path(buf.value).parent)
                        finally:
                            api.CloseHandle(handle)
                ok = api.Process32NextW(snapshot, c.byref(entry))
        finally:
            api.CloseHandle(snapshot)
    except (AttributeError, OSError):
        pass
    return found


def _portable_splayer_settings():
    folders = _running_splayer_dirs()
    base = Path(sys.executable).resolve().parent
    folders.extend((base / "SPlayer-Next", base.parent / "SPlayer-Next"))
    for folder in dict.fromkeys(folders):
        for root in (folder / "UserData", folder):
            yield root / "app-data" / "config" / "settings.json"


def _splayer_settings_candidates() -> list[Path]:
    """Known read-only locations of SPlayer-Next's settings.json across Windows & Linux."""
    out = list(_portable_splayer_settings())
    if sys.platform == "win32":
        appdata = (os.environ.get("APPDATA") or "").strip()
        if appdata:
            out.append(Path(appdata) / "SPlayer-Next" / "app-data" / "config" / "settings.json")
            out.append(Path(appdata) / "SPlayer" / "app-data" / "config" / "settings.json")
            out.append(Path(appdata) / "splayer-next" / "app-data" / "config" / "settings.json")
        localappdata = (os.environ.get("LOCALAPPDATA") or "").strip()
        if localappdata:
            out.append(Path(localappdata) / "SPlayer-Next" / "app-data" / "config" / "settings.json")
            out.append(Path(localappdata) / "SPlayer" / "app-data" / "config" / "settings.json")
        # Last-resort compatibility for the original portable layout.
        out.append(Path(r"D:\S\SPlayer-Next\UserData\app-data\config\settings.json"))
    else:
        xdg_cfg = (os.environ.get("XDG_CONFIG_HOME") or "").strip()
        xdg_data = (os.environ.get("XDG_DATA_HOME") or "").strip()
        home = Path.home()
        roots = [
            Path(xdg_cfg) if xdg_cfg else home / ".config",
            home / ".config",
            Path(xdg_data) if xdg_data else home / ".local" / "share",
            home / ".local" / "share",
        ]
        for root in dict.fromkeys(roots):
            for app_dir in ("SPlayer-Next", "splayer-next", "SPlayer", "splayer"):
                for rel in (
                    Path("app-data") / "config" / "settings.json",
                    Path("config") / "settings.json",
                    Path("settings.json"),
                ):
                    out.append(root / app_dir / rel)
    return list(dict.fromkeys(out))


def discover_splayer_mcp_config(
    candidates: list[Path] | None = None,
) -> dict[str, object] | None:
    """Read SPlayer-Next's local MCP port and accessKey without ever logging secrets."""
    fallback = None
    for path in (candidates if candidates is not None else _splayer_settings_candidates()):
        try:
            if not path.is_file():
                continue
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        mcp = None
        for candidate in (
            data.get("mcp"),
            data["ai"].get("mcp") if isinstance(data.get("ai"), dict) else None,
            data["server"].get("mcp") if isinstance(data.get("server"), dict) else None,
            data.get("mcpServer"),
        ):
            if isinstance(candidate, dict):
                mcp = candidate
                break
        if isinstance(mcp, dict):
            try:
                port = int(mcp.get("port", 14559))
            except (TypeError, ValueError, OverflowError):
                continue
            if not 1 <= port <= 65535:
                continue
            access_key = next(
                (
                    str(mcp.get(key) or "").strip()
                    for key in ("accessKey", "access_key", "key", "token", "apiKey")
                    if str(mcp.get(key) or "").strip()
                ),
                "",
            )
            config = {
                "enabled": bool(mcp.get("enabled", True)),
                "port": port,
                "access_key": access_key,
            }
            if mcp.get("enabled") is True:
                return config
            if fallback is None:
                fallback = config
    return fallback


def is_mcp_reachable(mcp_port: int = 14559, *, timeout: float = 0.18) -> bool:
    """Fast loopback TCP check for SPlayer-Next's local MCP listener."""
    try:
        eff_port = int(mcp_port or 14559)
    except (TypeError, ValueError, OverflowError):
        return False
    if eff_port == 14559:
        discovered = discover_splayer_mcp_config()
        if discovered and discovered.get("enabled") is True:
            try:
                eff_port = int(discovered.get("port") or 14559)
            except (TypeError, ValueError, OverflowError):
                return False
    if not 1 <= eff_port <= 65535:
        return False
    try:
        with socket.create_connection((_HOST, eff_port), timeout=max(0.05, float(timeout))):
            return True
    except OSError:
        return False


def play_track(track: TrackInfo | dict | str, artist: str = "", platform_hint: str = "",
               *, mcp_port: int = 14559, access_key: str = "",
               netease_song_id: str = "", qq_songmid: str = "") -> bool:
    """Pass a native SPlayer track object directly, or resolve a name through local MCP."""
    eff_port = int(mcp_port or 14559)
    eff_key = str(access_key or "").strip()
    if not eff_key:
        discovered = discover_splayer_mcp_config()
        if discovered:
            if eff_port == 14559:
                eff_port = int(discovered.get("port") or 14559)
            eff_key = str(discovered.get("access_key") or "").strip()

    headers = {"Accept": "application/json, text/event-stream"}
    if eff_key:
        headers["x-mcp-key"] = eff_key
        headers["Authorization"] = f"Bearer {eff_key}"
    request_id = 0

    def rpc(method, params=None):
        nonlocal request_id
        packet = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            request_id += 1
            packet.update(id=request_id, params=params)
        response = _local("POST", eff_port, "/mcp", timeout=8.0, headers=headers, json=packet)
        sid = response.headers.get("mcp-session-id")
        if sid:
            headers["mcp-session-id"] = sid
        if params is None:
            return {}
        text = response.content.decode("utf-8-sig").strip()
        if text.startswith(("event:", "data:", "id:", "retry:", ":")):
            chunks = ("\n".join(line[5:].strip() for line in event.splitlines() if line.startswith("data:"))
                      for event in re.split(r"\r?\n\r?\n", text))
        else:
            chunks = [text]
        for chunk in chunks:
            if chunk and chunk != "[DONE]":
                data = json.loads(chunk)
                if isinstance(data, dict) and data.get("id") == request_id:
                    result = data.get("result")
                    if isinstance(result, dict) and not data.get("error") and not result.get("isError"):
                        return result
        raise ValueError("MCP call failed")

    phase = "initialize"
    try:
        rpc("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                           "clientInfo": {"name": APP_EN_NAME, "version": APP_VERSION}})
        _log.info("SPlayer play_track mcp_reachable=True")
        phase = "search"
        rpc("notifications/initialized")
        if isinstance(track, dict):
            selected = track
        else:
            wanted = track if isinstance(track, TrackInfo) else TrackInfo(title=track, artist=artist)
            if not wanted.is_valid:
                return False
            mapped_hint = _map_splayer_platform(platform_hint) or _map_splayer_platform(wanted.source_platform)
            sources = ["netease", "qqmusic", "kugou"]
            if mapped_hint in sources:
                sources.sort(key=lambda x: x != mapped_hint)
            ids = {"netease": str(netease_song_id or ""), "qqmusic": str(qq_songmid or "")}
            sources.sort(key=lambda source: not ids.get(source))
            title = wanted.title.strip()
            base = re.sub(r"\s*[(（][^()（）]*[)）]\s*$", "", title).strip()
            queries = dict.fromkeys((f"{title} {wanted.artist}".strip(), title, base or title))
            selected, best = None, -1
            for index, source in enumerate(sources):
                expected = ids.get(source)
                for query in queries:
                    args = {"query": query, "platform": source, "limit": 6}
                    try:
                        result = rpc("tools/call", {"name": "search_online_songs", "arguments": args})
                    except (ValueError, requests.RequestException):
                        continue
                    query_best = -1
                    for item in _tracks(result):
                        if not isinstance(item, dict):
                            continue
                        if expected and any(str(item.get(k)) == expected for k in ("id", "songId", "mid", "songmid")):
                            selected, best = item, 1000
                            break
                        score = score_candidate(wanted, item.get("title") or item.get("name") or item.get("songName") or "",
                                                _artist(item), round(_num(item.get("duration"))))
                        query_best = max(query_best, score)
                        if score > best:
                            best, selected = score, item
                    if best == 1000 or query_best >= 60:
                        break
                if best == 1000 or (best >= (95 if wanted.artist else 70)
                                    and not any(ids.get(src) for src in sources[index + 1:])):
                    break
        if not selected:
            _log.warning("SPlayer MCP playback failed: no matching track")
            return False
        phase = "play_track"
        result = rpc("tools/call", {"name": "play_track", "arguments": {"track": selected}})
        details = [result, result.get("structuredContent")]
        for block in result.get("content") or []:
            if isinstance(block, dict) and isinstance(block.get("text"), str):
                try:
                    details.append(json.loads(block["text"]))
                except ValueError:
                    continue
        if any(isinstance(d, dict) and (d.get("success") is False or d.get("ok") is False) for d in details):
            _log.warning("SPlayer MCP play_track rejected by player")
            return False
        _log.info("SPlayer MCP play_track succeeded")
        return True
    except _ERRORS as exc:
        _log.warning("SPlayer MCP %s failed (%s); mcp_reachable=%s",
                     phase, type(exc).__name__, phase != "initialize")
        return False
    finally:
        if headers.get("mcp-session-id"):
            try:
                _local("DELETE", eff_port, "/mcp", timeout=1.5, headers=headers)
            except Exception:
                _log.debug("SPlayer MCP session cleanup unavailable")


_PLUGINS = {"limbus-lyric-bridge.js": "limbus.lyric.bridge",
            "limbus-ai-assistant.js": "limbus.ai.assistant"}
_INSTALL_LOCK = threading.Lock()


def _bundled(source_dir):
    root = Path(__file__).resolve().parents[3]
    dirs = [Path(source_dir)] if source_dir else [
        Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "splayer_plugin",
        root / "desktop" / "splayer_plugin", root / "splayer_plugin", root / "pc-extension" / "plugins"]
    for path in dirs:
        if all((path / name).is_file() for name in _PLUGINS):
            return {name: (path / name).read_bytes() for name in _PLUGINS}
    raise FileNotFoundError("SPlayer plugin bundle missing")


def export_splayer_plugins(directory: str | Path, source_dir=None, *, overwrite=False) -> list[Path]:
    files = _bundled(source_dir)
    paths = []
    for name, blob in files.items():
        path = Path(directory) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if overwrite:
            _atomic_write(path, blob)
        elif not path.exists() or path.read_bytes() != blob:
            with path.open("xb") as stream:
                stream.write(blob)
        paths.append(path)
    return paths


def sync_splayer_plugins(plugins_root: str | Path, source_dir=None, *, force=False) -> list[Path]:
    """Install into SPlayer's scripts/ and manifest.json, preserving unrelated entries and grants."""
    root = Path(plugins_root)
    manifest = root / "manifest.json"
    with _INSTALL_LOCK:
        old = manifest.read_bytes() if manifest.exists() else None
        registry = json.loads(old.decode("utf-8-sig")) if old is not None else {"version": 1, "plugins": {}}
        if not isinstance(registry, dict) or not isinstance(registry.get("plugins"), dict):
            raise ValueError("Invalid SPlayer registry")
        changes = {}
        for name, blob in _bundled(source_dir).items():
            header = blob.decode("utf-8-sig").split("*/", 1)[0]
            tags = dict(re.findall(r"(?m)^\s*\*\s*@(\w+)[ \t]+(.+?)\s*$", header))
            ident = _PLUGINS[name]
            if tags.get("id") != ident or not tags.get("name"):
                raise ValueError("Unexpected plugin identity")
            entry = registry["plugins"].get(ident, {})
            path = root / "scripts" / (ident + ".js")
            before = path.read_bytes() if path.exists() else None
            if not force:
                if parse_version_key(entry.get("version")) > parse_version_key(tags.get("version")):
                    continue
                if before not in (None, blob) and hashlib.sha1(before).hexdigest() != entry.get("hash"):
                    raise FileExistsError(f"Modified plugin: {path}")
                if before == blob and entry.get("hash") == hashlib.sha1(blob).hexdigest():
                    continue
            now = int(time.time() * 1000)
            registry["plugins"][ident] = dict(
                entry, **{k: tags.get(k, "") for k in ("id", "name", "version", "author", "description", "homepage")},
                apiLevel=int(tags.get("apiLevel", 1)), grant=tags.get("grant", "").split(),
                hash=hashlib.sha1(blob).hexdigest(), fileName=path.name,
                installedAt=entry.get("installedAt", now), updatedAt=now)
            changes[path] = (before, blob)
        if changes:
            written = []
            try:
                for path, (before, blob) in changes.items():
                    if (path.read_bytes() if path.exists() else None) != before:
                        raise FileExistsError("Plugin changed during sync")
                    _atomic_write(path, blob)
                    written.append(path)
                if (manifest.read_bytes() if manifest.exists() else None) != old:
                    raise FileExistsError("Plugin registry changed during sync")
                _atomic_write(manifest, json.dumps(registry, ensure_ascii=False, indent=2).encode())
            except OSError:
                for path in written:
                    before, blob = changes[path]
                    if path.exists() and path.read_bytes() == blob:
                        if before is None:
                            path.unlink()
                        else:
                            _atomic_write(path, before)
                raise
        return list(changes)
