"""Loopback-only web playback companion, independent of the SPlayer API."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import IPv4Address, IPv4Network
import json
import math
from pathlib import Path
import re
import shutil
import sys
import threading
import time
from urllib.parse import urlsplit

from ..logging_util import get_logger
from ..models import PlaybackSnapshot, TrackInfo
from ..version import APP_EN_NAME, APP_VERSION
from .local_lyrics import _atomic_write


_PROTOCOL = "wuxian-web-v1"
_PREFIX = "/api/web/"
_MAX_BODY = 256 * 1024
_SITES = {
    "netease": ("网易云音乐", "music.163.com", "cloudmusic", "163", "netease music"),
    "qq": ("QQ音乐", "y.qq.com", "qqmusic", "qq music", "music.qq.com"),
    "kugou": ("酷狗音乐", "kugou.com", "酷狗"),
    "kuwo": ("酷我音乐", "kuwo.cn", "酷我"),
    "spotify": ("Spotify", "spotify.com"),
    "youtube_music": ("YouTube Music", "music.youtube.com", "ytmusic", "youtube-music"),
    "youtube": ("YouTube", "youtube.com", "youtu.be"),
    "bilibili": ("哔哩哔哩", "bilibili.com", "b站"),
    "apple": ("Apple Music", "music.apple.com", "applemusic"),
    "soundcloud": ("SoundCloud", "soundcloud.com"),
    "qishui": ("汽水音乐", "music.douyin.com", "qishui.douyin.com"),
    "migu": ("咪咕音乐", "music.migu.cn"),
    "qianqian": ("千千音乐", "music.91q.com"),
    "bandcamp": ("Bandcamp", "bandcamp.com"),
    "deezer": ("Deezer", "deezer.com"),
    "tidal": ("TIDAL", "tidal.com"),
    "douyin": ("抖音", "抖音网页版", "douyin.com"),
}
_FAKE = {"chrome", "google chrome", "edge", "microsoft edge", "firefox", "mozilla firefox",
         "safari", "chromium", "opera", "brave", "bilibili",
         "发现", "发现音乐", "bgm", "听歌识曲", "使用音乐", "原声", "发现bgm"}
_FAKE.update(name.casefold() for aliases in _SITES.values() for name in aliases)
_DOMAIN = re.compile(
    r"(?:(?:[\w-]+\.)+(?:[a-z]{2,63}|xn--[\w-]+|[^\W\d_]{2,})|localhost|(?:\d{1,3}\.){3}\d{1,3})"
    r"\.?(?::\d+)?(?:[/?#].*)?", re.I,
)
_TAG = re.compile(
    r"[\[【(（]\s*(?:官方\s*(?:MV|音频|视频)|Official\s+(?:Music\s+Video|Video|Audio|MV)|"
    r"[48]K|Hi[- ]?Res|无损(?:音质)?|歌词版|纯享版?|Lyrics?)\s*[\]】)）]", re.I,
)
_SUFFIX = re.compile(
    r"(?:[-–—_|｜]\s*(?:单曲\s*[-–—_|｜]\s*)?(?:哔哩哔哩_)?"
    r"(?P<service>网易云音乐|QQ\s*音乐(?:\s*[-–—_|｜·,，:：].*)?|酷狗音乐|酷我音乐|"
    r"Spotify|YouTube(?: Music)?|bilibili|哔哩哔哩|Apple Music|SoundCloud|"
    r"汽水音乐|咪咕音乐|千千音乐|Bandcamp|Deezer|Tidal|抖音(?:网页版)?|Douyin)"
    r"|(?:[-–—_|｜]\s*)?(?:高清|高音质)?(?:在线试听|免费下载))\s*$", re.I,
)
_PAIR = {"(": ")", "（": "）", "[": "]", "【": "】", "《": "》", "{": "}"}


def _site_key(site: str, page_url: str) -> str:
    key = site.strip().casefold()
    try:
        host = urlsplit(page_url).hostname or ""
    except ValueError:
        host = ""
    for value in (key, host):
        for code, aliases in _SITES.items():
            if value == code or any(value == name.casefold() or ("." in name and value.endswith("." + name))
                                    for name in aliases):
                return code
    return key or "web"


def _credit(value: str) -> str:
    value = " ".join(value.split())
    if (value.casefold() in _FAKE or _DOMAIN.fullmatch(value)
            or re.match(r"^(?:[a-z][a-z0-9+.-]*://|//|data:|blob:|mailto:|about:)", value, re.I)):
        return ""
    return value


def _split_dash(text: str) -> tuple[str, str] | None:
    """Only split a spaced separator outside brackets. Leave hyphenated names intact."""
    stack = []
    for i, char in enumerate(text):
        if char in _PAIR:
            stack.append(_PAIR[char])
        elif stack and char == stack[-1]:
            stack.pop()
        elif not stack and char in "-–—" and 0 < i < len(text) - 1:
            if text[i - 1].isspace() and text[i + 1].isspace():
                return text[:i].strip(), text[i + 1:].strip()
    return None


_VIDEO_EDGE = re.compile(r"^(?:【([^【】]+)】|\[([^\[\]]+)\])|(?:【[^【】]*】|\[[^\[\]]*\])$")
_VIDEO_LABEL = re.compile(r"手书|二创|混剪|翻唱|字幕|高燃|剪辑|动画|自制|官方|歌词|纯享|[248]K|FPS|MV|AMV|PV|[/／]", re.I)


def _clean_video_title(text: str) -> str:
    # A plain leading 【name】 may be the only artist credit. Keep it for the parser below.
    while True:
        tags = list(_VIDEO_EDGE.finditer(text))
        if not tags:
            break
        tag = tags[-1]
        leading = tag[1]
        if leading and not _VIDEO_LABEL.search(leading):
            break
        rest = (text[:tag.start()] + text[tag.end():]).strip()
        if not any(char.isalnum() for char in rest):
            break
        text = rest
    return re.sub(r"(?<![\u3400-\u9fff])[\u3400-\u9fff](?: +[\u3400-\u9fff])+(?![\u3400-\u9fff])",
                  lambda match: match[0].replace(" ", ""), text)


def clean_web_track_metadata(title: str, artist: str = "", album: str = "", site: str = "",
                             page_url: str = "") -> tuple[str, str, str]:
    original = (title or "").strip()
    key = _site_key(site or "", page_url or "")
    if key == "web" and artist:
        inferred = _site_key(artist, artist)
        if inferred in _SITES:
            key = inferred
    artist, album = _credit(artist or ""), _credit(album or "")
    text = " ".join(_TAG.sub(" ", original).split())
    while match := _SUFFIX.search(text):
        if key not in _SITES and match["service"]:
            key = "qq" if match["service"].lower().startswith("qq") else _site_key(match["service"], "")
        text = text[:match.start()].rstrip()

    if key in ("bilibili", "youtube", "douyin"):
        text = _clean_video_title(text)
    if _TAG.search(original):
        text = re.sub(r"^(?:[-–—_|｜]\s+)+|(?:\s+[-–—_|｜])+$", "", text).strip()
    # Bilibili's music discovery button wraps the title even when a real artist is supplied.
    discovery = re.fullmatch(r"(?:发现(?:音乐|\s*BGM)?|背景音乐|BGM)\s*[:：·]?\s*《([^《》]+)》", text, re.I)
    if discovery:
        return discovery[1].strip() or original, artist, album
    if not artist:
        wrapped = (re.fullmatch(r"([^《》]+?)\s*《([^《》]+)》", text)
                   or re.fullmatch(r"【([^【】]+)】\s*(.+)", text))
        if wrapped:
            artist, text = _credit(wrapped[1]), wrapped[2].strip()
        elif pair := _split_dash(text):
            # Music catalog page titles typically put the song first. Video titles
            # and generic media sessions usually put the performer first.
            if key in ("netease", "qq", "kugou", "kuwo", "spotify", "qishui", "migu", "qianqian"):
                text, credit = pair
                if key == "spotify":
                    credit = re.sub(r"^song (?:and lyrics )?by\s+", "", credit, flags=re.I)
            else:
                credit, text = pair
            artist = _credit(credit)
    elif pair := _split_dash(text):
        if pair[0].casefold() == artist.casefold():
            text = pair[1]
        elif pair[1].casefold() == artist.casefold():
            text = pair[0]
    return text.strip() or original, artist, album


def _http_url(value: str) -> str:
    try:
        parts = urlsplit(value)
        if (parts.scheme in ("http", "https") and parts.hostname and parts.username is None
                and parts.port != 0 and not re.search(r"[\s\\]", value)):
            return value
    except ValueError:
        pass
    return ""


def _string(data: dict, key: str, limit: int = 512) -> str:
    value = data.get(key)
    if not isinstance(value, str):
        return ""
    value = value.strip()
    if len(value) > limit or "\0" in value:
        raise ValueError(key)
    value.encode("utf-8")  # Reject unpaired JSON surrogates before passing strings to Qt.
    return value


def _number(value, default=0.0) -> float:
    try:
        result = float(value)
        return result if math.isfinite(result) else default
    except (ValueError, TypeError, OverflowError):
        return default


def _snapshot(data: dict, tab_id: str, now: float) -> tuple[str, PlaybackSnapshot]:
    url = _string(data, "page_url", 8192)
    site = _string(data, "site", 128)
    key = _site_key(site, url)
    site = site or key
    label = _string(data, "site_name", 128) or _SITES.get(key, (site if site != "web" else "浏览器",))[0]
    title, artist = _string(data, "title", 2048), _string(data, "artist")
    album = _string(data, "album")
    # Never let a page's original ID override the user's explicit search terms.
    track_id = ""
    if data.get("title_override") is not True:
        track_id = _string(data, "track_id", 128)
        title, artist, album = clean_web_track_metadata(title, artist, album, site, url)
    if not title:
        raise ValueError("title")
    duration = int(max(0, min(2_147_483_647, _number(data.get("duration_ms")))))
    position = int(max(0, min(duration or 2_147_483_647, _number(data.get("position_ms")))))
    rate = _number(data.get("playback_rate"), 1.0)
    track = TrackInfo(
        title=title, artist=artist, album=album, duration_ms=duration, track_id=track_id,
        player_name=f"网页 · {label}", player_id=f"web:{site}:{tab_id}",
        source_platform=key if key in ("netease", "qq", "kugou", "spotify") else "web",
        cover_url=_http_url(_string(data, "cover_url", 8192)),
    )
    return site, PlaybackSnapshot(
        track=track, position_ms=position, is_playing=data.get("is_playing") is True,
        playback_rate=rate if 0 < rate <= 16 else 1.0, sampled_monotonic=now,
        super_mode=False, source_backend="web_bridge",
    )


@dataclass
class _Tab:
    site: str
    snapshot: PlaybackSnapshot
    commands: deque[tuple[float, str]] = field(default_factory=lambda: deque(maxlen=4))


class WebCompanionBridge:
    def __init__(self, port: int = 14569, ttl_seconds: float = 6.0):
        self.port = int(port)
        self.ttl_seconds = float(ttl_seconds)
        self._lock = threading.Lock()
        self._blocked_by_lock = False
        self._selected_player = ""
        self._tabs: dict[str, _Tab] = {}
        self._active = ""
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        with self._lock:
            if self._server is not None:
                return
            server = _WebServer(("127.0.0.1", self.port), _WebHandler)
            server.bridge = self
            self.port = server.server_port  # port=0 requests an ephemeral port.
            thread = threading.Thread(
                target=server.serve_forever, kwargs={"poll_interval": .1},
                name="Wuxian-Web-Bridge", daemon=True,
            )
            try:
                thread.start()
            except RuntimeError:
                server.server_close()
                raise
            self._server, self._thread = server, thread

    def shutdown(self, blocking: bool = True, join_timeout: float = 2.0) -> None:
        with self._lock:
            server, thread = self._server, self._thread
            self._server = self._thread = None
            self._tabs.clear()
            self._active = ""
        if server is None:
            return

        def stop():
            try:
                server.shutdown()
            finally:
                server.server_close()
            if thread:
                thread.join(timeout=join_timeout)

        if blocking:
            stop()
        else:
            threading.Thread(target=stop, name="Wuxian-Web-Stop", daemon=True).start()

    def close(self) -> None:
        self.shutdown()

    def set_lock_state(self, blocked: bool, selected_player: str = "") -> None:
        with self._lock:
            self._blocked_by_lock = bool(blocked)
            self._selected_player = selected_player

    def lock_state(self) -> dict:
        with self._lock:
            return {"blocked_by_lock": self._blocked_by_lock, "selected_player": self._selected_player}

    def _select(self, now: float) -> _Tab | None:
        """Expire stale heartbeats and select the active tab under self._lock."""
        for tab_id, tab in list(self._tabs.items()):
            if now - tab.snapshot.sampled_monotonic > self.ttl_seconds:
                del self._tabs[tab_id]
        previous = self._active
        self._active = max(
            self._tabs, default="",
            key=lambda key: (self._tabs[key].snapshot.is_playing, key == self._active,
                             self._tabs[key].snapshot.sampled_monotonic),
        )
        active = self._tabs.get(self._active)
        if self._active != previous:
            get_logger().info("Web companion active tab: %r -> %r (site=%r)",
                              previous[:8], self._active[:8], active.site if active else "")
        return active

    def _receive(self, server: ThreadingHTTPServer, data: dict, closing: bool) -> list[str]:
        tab_id = _string(data, "tab_id", 160)
        if not tab_id:
            raise ValueError("tab_id")
        closing = closing or data.get("closed") is True
        with self._lock:
            if server is not self._server:
                raise ValueError("closed bridge")
            now = time.monotonic()
            self._select(now)
            if closing:
                self._tabs.pop(tab_id, None)
                self._select(now)
                return []
            site, snap = _snapshot(data, tab_id, now)
            tab = self._tabs.get(tab_id)
            if tab is None:
                if len(self._tabs) >= 128:
                    raise ValueError("too many tabs")
                tab = self._tabs[tab_id] = _Tab(site, snap)
            else:
                tab.site = site
                tab.snapshot = snap
            self._select(now)
            commands = [cmd for stamp, cmd in tab.commands if now - stamp < 5.0]
            tab.commands.clear()
            return commands

    def poll_snapshot(self) -> PlaybackSnapshot | None:
        with self._lock:
            tab = self._select(time.monotonic())
            return tab.snapshot if tab else None

    def list_players(self) -> list[str]:
        with self._lock:
            self._select(time.monotonic())
            return list(dict.fromkeys(tab.snapshot.track.player_name for tab in self._tabs.values()))

    def status(self) -> dict:
        with self._lock:
            tab = self._select(time.monotonic())
            snap = tab.snapshot if tab else None
            return {
                "connected": bool(tab), "listening": self._server is not None, "port": self.port,
                "active_tabs": len(self._tabs),
                "blocked_by_lock": self._blocked_by_lock, "selected_player": self._selected_player,
                "site": tab.site if tab else "",
                "player_name": snap.track.player_name if snap else "",
                "title": snap.track.title if snap else "", "artist": snap.track.artist if snap else "",
                "is_playing": snap.is_playing if snap else False,
                "position_ms": snap.position_ms if snap else 0,
            }

    def send_command(self, command: str) -> bool:
        command = {"toggle": "play_pause", "prev": "previous"}.get(command, command)
        if command not in ("play_pause", "play", "pause", "next", "previous"):
            return False
        with self._lock:
            now = time.monotonic()
            tab = self._select(now)
            if tab is None:
                return False
            tab.commands.append((now, command))
            return True


_LAN_NETWORKS = tuple(IPv4Network(cidr) for cidr in ("10.0.0.0/8", "192.168.0.0/16", "172.16.0.0/12"))


def _allowed_origin(origin: str) -> bool:
    if not origin:
        return True
    if not re.fullmatch(r"[a-zA-Z-]+://(?:[a-zA-Z0-9._~-]+|\[[0-9a-fA-F:]+\])(?::[0-9]{1,5})?", origin):
        return False
    try:
        parts = urlsplit(origin)
        if not parts.hostname or parts.port == 0:
            return False
        if parts.scheme == "http":
            host = parts.hostname
            if host in ("localhost", "127.0.0.1"):
                return True
            if host.endswith(".local"):
                return len(host) <= 253 and bool(re.fullmatch(
                    r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+local", host,
                ))
            address = IPv4Address(host)
            return any(address in network for network in _LAN_NETWORKS)
        return parts.scheme in ("https", "chrome-extension", "moz-extension", "edge-extension",
                                "safari-web-extension")
    except ValueError:
        return False


class _WebServer(ThreadingHTTPServer):
    bridge: WebCompanionBridge
    daemon_threads = True
    allow_reuse_address = sys.platform != "win32"

    def get_request(self):
        sock, address = super().get_request()
        sock.settimeout(4.0)
        return sock, address


class _WebHandler(BaseHTTPRequestHandler):
    server: _WebServer
    _origin: str | None = None

    def log_message(self, *args):
        pass  # Avoid logging browsing activity.

    def _reply(self, status: int, data: dict | None = None) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8") if data is not None else b""
        self.send_response(status)
        if self._origin is not None:
            self.send_header("Access-Control-Allow-Origin", self._origin or "*")
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Wuxian-Web-Bridge")
            self.send_header("Access-Control-Allow-Private-Network", "true")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _authorize(self) -> bool:
        port = self.server.server_port
        hosts = self.headers.get_all("Host", [])
        origins = self.headers.get_all("Origin", [])
        if (len(hosts) != 1 or hosts[0].lower() not in (f"127.0.0.1:{port}", f"localhost:{port}")
                or len(origins) > 1 or not _allowed_origin(self.headers.get("Origin", ""))):
            self._reply(403)
            return False
        self._origin = self.headers.get("Origin", "")
        if (self.command != "OPTIONS" and not (self.command == "GET" and self.path == _PREFIX + "ping")
                and self.headers.get_all("X-Wuxian-Web-Bridge", []) != [_PROTOCOL]):
            self._reply(403)
            return False
        return True

    def do_OPTIONS(self):
        if self._authorize():
            self._reply(204)

    def do_GET(self):
        if not self._authorize():
            return
        if self.path == _PREFIX + "ping":
            self._reply(200, {"ok": True, "app": APP_EN_NAME, "version": APP_VERSION,
                              "protocol": _PROTOCOL, "port": self.server.server_port})
        elif self.path == _PREFIX + "status":
            self._reply(200, self.server.bridge.status())
        else:
            self._reply(404)

    def do_POST(self):
        if not self._authorize():
            return
        closing = self.path == _PREFIX + "close"
        if not closing and self.path != _PREFIX + "state":
            return self._reply(404)
        if "Transfer-Encoding" in self.headers:
            return self._reply(400)
        lengths = self.headers.get_all("Content-Length", [])
        if not lengths:
            return self._reply(411)
        if len(lengths) != 1 or not re.fullmatch(r"[0-9]+", lengths[0]):
            return self._reply(400)
        if len(lengths[0]) > 9 or int(lengths[0]) > _MAX_BODY:
            return self._reply(413)
        size = int(lengths[0])
        types = self.headers.get_all("Content-Type", [])
        mime = self.headers.get("Content-Type", "").partition(";")[0].strip().lower()
        if len(types) != 1 or (mime != "application/json" and not (closing and mime == "text/plain")):
            return self._reply(415)
        try:
            raw = self.rfile.read(size)
            if len(raw) != size:
                return self._reply(400)
            text = raw.decode("utf-8").strip()
            if mime == "text/plain" and not text.startswith("{"):
                data = {"tab_id": text}
            else:
                data = json.loads(text)
            if not isinstance(data, dict):
                return self._reply(400)
            commands = self.server.bridge._receive(self.server, data, closing)
        except (ValueError, RecursionError, TimeoutError):
            return self._reply(400)
        self._reply(200, {"ok": True, "accepted": True, "commands": commands,
                          **self.server.bridge.lock_state()})


def resolve_web_companion_dir(source_dir=None) -> Path:
    if source_dir is not None:
        candidates = [Path(source_dir)]
    else:
        candidates = []
        if getattr(sys, "_MEIPASS", None):
            candidates.append(Path(sys._MEIPASS) / "web_companion")
        candidates.extend((Path(sys.executable).parent / "web_companion",
                           Path(__file__).resolve().parents[2] / "web_companion"))
    for path in candidates:
        if path.is_dir():
            return path
    raise FileNotFoundError("Web companion bundle missing")


def export_web_userscript(dest: str | Path, source_dir=None, *, overwrite=True) -> Path:
    root = resolve_web_companion_dir(source_dir)
    source = next((p for p in sorted(root.glob("*.user.js")) if p.is_file()), None)
    if source is None:
        raise FileNotFoundError("Web companion userscript missing")
    target = Path(dest)
    if target.is_dir() or not target.name.lower().endswith(".user.js"):
        target /= source.name
    target.parent.mkdir(parents=True, exist_ok=True)
    if source.resolve() == target.resolve():
        return target
    if overwrite:
        _atomic_write(target, source.read_bytes())
    else:
        with source.open("rb") as src, target.open("xb") as dst:
            shutil.copyfileobj(src, dst)
    return target


def export_web_extension(dest_dir: str | Path, source_dir=None, *, overwrite=True) -> Path:
    source = resolve_web_companion_dir(source_dir) / "browser-extension"
    target = Path(dest_dir)
    if target.name != "WuxianLyric-WebExtension" and not (target / "manifest.json").is_file():
        target /= "WuxianLyric-WebExtension"
    if not source.is_dir():
        raise FileNotFoundError("Web companion extension missing")
    if source.resolve() in target.resolve().parents:
        raise ValueError("Cannot export inside the extension source")
    if source.resolve() != target.resolve():
        shutil.copytree(source, target, dirs_exist_ok=overwrite)
        # Keep default manifest.json strictly Chromium MV3 (zero load errors/warnings on Chrome/Edge),
        # and also emit a ready-to-swap manifest.firefox.json for Firefox MV3.
        manifest_path = target / "manifest.json"
        if manifest_path.is_file():
            manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
            background = manifest.get("background", {})
            worker = background.get("service_worker")
            if isinstance(worker, str) and worker:
                firefox_manifest = {
                    **manifest,
                    "background": {"scripts": [worker]},
                    "browser_specific_settings": {
                        "gecko": {
                            "id": "web-companion@wuxianlyric.aiwuxian.cc",
                            "strict_min_version": "109.0",
                        }
                    },
                }
                data = json.dumps(firefox_manifest, ensure_ascii=False, indent=2) + "\n"
                _atomic_write(target / "manifest.firefox.json", data.encode("utf-8"))
    return target
