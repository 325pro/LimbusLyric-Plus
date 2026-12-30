"""Synchronous provider I/O for worker threads. Cache immutable rows, never a caller's list."""
from __future__ import annotations

import base64
import html
import json
import logging
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass, replace
from typing import Callable, Iterable
from urllib.parse import urlsplit

import requests

from .. import network
from ..models import ParsedLyric, TrackInfo
from .lyric_parser import merge_translation_strict, normalize_text, parse_lyric, parse_lrc

PROVIDERS = ("netease", "qq", "kugou", "lrclib")
_NET = "https://music.163.com/api"
_QQ = "https://c.y.qq.com"
_KG = "https://krcs.kugou.com"
_ERRORS = (requests.RequestException, OSError, ValueError, OverflowError, KeyError, TypeError, AttributeError)
_log = logging.getLogger(__name__)


_BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
               "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def _request_json(method: str, url: str, **kwargs):
    """Only domestic lyric services prefer a direct connection. Keep TLS defaults on both paths."""
    host = urlsplit(url).hostname or ""
    referer = ""
    if host == "music.163.com":
        referer = "https://music.163.com/"
    elif host == "y.qq.com" or host.endswith(".y.qq.com"):
        referer = "https://y.qq.com/"
    elif host == "kugou.com" or host.endswith(".kugou.com"):
        referer = "https://www.kugou.com/"

    options = dict(timeout=(3, 6), **kwargs)
    if referer:
        options["headers"] = {"User-Agent": _BROWSER_UA, "Referer": referer,
                              "Accept": "application/json, text/plain, */*"}
        try:
            response = network.request_with_proxy_fallback(
                method, url, proxies={"http": "", "https": "", "all": ""}, **options,
            )
        except (requests.RequestException, OSError):
            response = network.request_with_proxy_fallback(method, url, **options)
    else:
        response = network.request_with_proxy_fallback(method, url, **options)
    response.raise_for_status()
    try:
        return response.json()
    except ValueError:
        # Some QQ gateways still wrap format=json in a callback.
        match = re.fullmatch(r"\s*[\w.]+\s*\((.*)\)\s*;?\s*", response.text, re.S)
        if not match:
            raise
        return json.loads(match[1])


def _get(url: str, *, preferred: Callable[[], dict | None] | None = None, **params):
    """One provider lookup. Try the optional modern endpoint before the legacy GET."""
    if preferred is not None:
        try:
            result = preferred()
            if result:
                return result
        except _ERRORS:
            _log.debug("Preferred search unavailable for %s", urlsplit(url).hostname)
    return _request_json("GET", url, params=params)


def _decode(data: str) -> str:
    if not data or data == "null":
        return ""
    text = data.strip()
    if not text.startswith(("[", "<", "{")):
        try:
            text = base64.b64decode("".join(text.split()), validate=True).decode("utf-8-sig")
        except (ValueError, UnicodeError):
            return ""
    return html.unescape(text) if "LyricContent=" not in text else text


def _names(artists) -> str:
    if isinstance(artists, str):
        return artists
    return " / ".join(str(a.get("name", "") if isinstance(a, dict) else a) for a in artists or [])


def _artist_tokens(value: str) -> set[str]:
    return set(filter(None, map(normalize_text, re.split(r"[/、,，;；&]|\s+(?:feat\.?|ft\.?)\s+", value, flags=re.I))))


def score_candidate(track: TrackInfo, title: str, artist: str, duration_ms: int = 0,
                    album: str = "") -> int:
    """Negative scores are ineligible, even if no other candidate was returned."""
    wanted, found = normalize_text(track.title), normalize_text(title)
    if not wanted or not found:
        return -1
    if wanted == found:
        score = 70
    elif min(len(wanted), len(found)) >= 2 and (wanted in found or found in wanted):
        variants = ("live", "remix", "cover", "acoustic", "instrumental", "伴奏", "翻唱", "现场", "纯音乐")
        if any((v in wanted) != (v in found) for v in variants):
            return -1
        score = 45
    else:
        return -1
    if track.artist and artist:
        if normalize_text(track.artist) == normalize_text(artist):
            score += 35
        elif _artist_tokens(track.artist) & _artist_tokens(artist):
            score += 26
        else:
            return -1
    elif track.artist:
        score -= 15
    if track.duration_ms > 0 and duration_ms > 0:
        delta = abs(track.duration_ms - duration_ms)
        if delta > max(6000, track.duration_ms * .025):
            return -1
        score += 20 if delta <= 2000 else 8
    if track.album and normalize_text(track.album) == normalize_text(album):
        score += 8
    return score if score >= 55 else -1


@dataclass(frozen=True)
class _Candidate:
    data: dict
    title: str
    artist: str
    duration: int
    album: str = ""


def _netease_cloud_search(params: dict) -> dict | None:
    response = _request_json("POST", _NET + "/cloudsearch/pc", data=params)
    songs = (response.get("result") or {}).get("songs")
    if response.get("code") in (200, "200") and isinstance(songs, list) and songs:
        return response
    return None


def _qq_desktop_search(query: str) -> dict | None:
    response = _request_json("POST", "https://u.y.qq.com/cgi-bin/musicu.fcg", json={
        "comm": {"ct": 11, "cv": "1003006"},
        "req_1": {
            "module": "music.search.SearchCgiService",
            "method": "DoSearchForQQMusicDesktop",
            "param": {"num_per_page": 12, "page_num": 1, "query": query, "search_type": 0},
        },
    })
    result = response.get("req_1") or response.get("req") or response
    if any(part.get("code", 0) not in (0, "0", 200, "200") for part in (response, result)):
        return None
    data = result.get("data") or {}
    body = data.get("body") or data
    songs = (body.get("song") or {}).get("list")
    # Normalize the envelope only. Keep nested album details for cover lookup.
    return {"data": body} if isinstance(songs, list) and songs else None


def _kugou_text(value: str) -> str:
    return re.sub(r"</?em\b[^>]*>", "", html.unescape(value or ""), flags=re.I).strip()


def _search(source: str, track: TrackInfo) -> list[_Candidate]:
    query = f"{track.title} {track.artist}".strip()
    if source == "netease":
        params = dict(s=query, type=1, offset=0, limit=12)
        data = _get(_NET + "/search/get/web", preferred=lambda: _netease_cloud_search(params), **params)
        rows = (data.get("result") or {}).get("songs") or []
    elif source == "qq":
        data = _get(_QQ + "/soso/fcgi-bin/client_search_cp", preferred=lambda: _qq_desktop_search(query),
                    w=query, format="json", n=12, p=1)
        rows = data.get("data", {}).get("song", {}).get("list") or []
    elif source == "kugou":
        data = _get("https://songsearch.kugou.com/song_search_v2", keyword=query, page=1, pagesize=12)
        results = data.get("data") or {}
        rows = results.get("lists") or results.get("info") or []
    else:
        rows = _get("https://lrclib.net/api/search", q=query)
    ranked = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        try:
            if source == "netease":
                candidate = _Candidate(item, item["name"], _names(item.get("artists") or item.get("ar")),
                                       int(item.get("duration") or item.get("dt") or 0),
                                       (item.get("album") or item.get("al") or {}).get("name", ""))
            elif source == "qq":
                title = item.get("name") or item.get("title") or item.get("songname")
                mid = item.get("mid") or item.get("songmid")
                if not title or not mid:
                    continue
                album = (item.get("album") or {}).get("name") or item.get("albumname", "")
                candidate = _Candidate(dict(item, songmid=mid), title, _names(item.get("singer")),
                                       int(item.get("interval") or 0) * 1000, album)
            elif source == "kugou":
                file_hash = item.get("FileHash") or item.get("hash")
                if not file_hash:
                    continue
                title = item.get("SongName") or item.get("songname") or item["filename"].split(" - ")[-1]
                artist = item.get("SingerName") or item.get("singername")
                duration = item.get("Duration") or item.get("duration") or 0
                album = item.get("AlbumName") or item.get("album_name")
                candidate = _Candidate(dict(item, hash=file_hash), _kugou_text(title), _kugou_text(artist),
                                       round(float(duration) * 1000), _kugou_text(album))
            else:
                candidate = _Candidate(item, item.get("trackName") or item["name"], item.get("artistName", ""),
                                       round(float(item.get("duration") or 0) * 1000), item.get("albumName", ""))
            score = score_candidate(track, candidate.title, candidate.artist, candidate.duration, candidate.album)
            if score >= 0:
                ranked.append((score, candidate))
        except _ERRORS:
            continue
    return [c for _, c in sorted(ranked, key=lambda pair: -pair[0])]


def _payload(source, item, track, prefer_wbw):
    row = item.data
    if source == "netease":
        params = dict(os="pc", id=row["id"], lv=-1, tv=-1, yv=-1, ytv=-1)
        endpoints = ("/song/lyric/v1", "/song/lyric") if prefer_wbw else ("/song/lyric",)
        for endpoint in endpoints:
            try:
                data = _get(_NET + endpoint, **params)
                lrc = (data.get("lrc") or {}).get("lyric") or ""
                trans = (data.get("tlyric") or {}).get("lyric") or ""
                yrc = (data.get("yrc") or {}).get("lyric")
                if prefer_wbw and yrc:
                    timed_trans = (data.get("ytlrc") or {}).get("lyric") or ""
                    yield yrc, timed_trans.strip() or trans, False, lrc
                if lrc or (data.get("nolyric") and endpoint == endpoints[-1]):
                    yield lrc, trans, bool(data.get("nolyric"))
            except _ERRORS:
                _log.debug("NetEase lyric endpoint %s unavailable", endpoint)
    elif source == "qq":
        data = _get(_QQ + "/lyric/fcgi-bin/fcg_query_lyric_new.fcg",
                    songmid=row.get("songmid") or row["mid"], format="json", nobase64=0)
        trans = _decode(data.get("trans"))
        if prefer_wbw and data.get("qrc"):
            yield _decode(data["qrc"]), trans, False, _decode(data.get("lyric"))
        yield _decode(data.get("lyric")), trans, False
    elif source == "kugou":
        found = _get(_KG + "/search", ver=1, man="yes", client="pc", duration=item.duration,
                     keyword=f"{item.title} {item.artist}".strip(), hash=row["hash"])
        for option in (found.get("candidates") or [])[:3]:
            if score_candidate(track, option.get("song") or item.title, option.get("singer") or item.artist,
                               int(option.get("duration") or item.duration)) < 0:
                continue
            data = _get(_KG + "/download", ver=1, client="pc", id=option["id"],
                        accesskey=option["accesskey"], fmt="lrc", charset="utf8")
            yield _decode(data.get("content")), "", False
    else:
        yield row.get("syncedLyrics") or "", "", bool(row.get("instrumental"))


def _direct_candidate(source: str, track: TrackInfo) -> _Candidate | None:
    if source != track.source_platform or not track.track_id:
        return None
    track_id = str(track.track_id)
    if source == "netease" and re.fullmatch(r"[0-9]+", track_id):
        row = {"id": track_id}
    elif source == "qq" and re.fullmatch(r"[A-Za-z0-9]{10,20}", track_id):
        row = {"songmid": track_id}
    else:
        return None
    return _Candidate(row, track.title, track.artist, track.duration_ms, track.album)


def _fetch_candidate(source: str, candidate: _Candidate, track: TrackInfo,
                     prefer_wbw: bool, show: bool) -> ParsedLyric | None:
    try:
        for main, trans, instrumental, *reference in _payload(source, candidate, track, prefer_wbw):
            parsed = parse_lyric(main or "", provider=source, track_key=track.identity_key,
                                 show_vocalizations=show)
            if not parsed.lines:
                if instrumental or parsed.is_instrumental:
                    return replace(parsed, is_instrumental=True)
                continue
            if trans:
                translations = parse_lrc(trans, bilingual=False).lines
                if reference and reference[0]:
                    # Bind a plain translation to its original from the same provider response.
                    # The karaoke version may be slightly retimed or have different wording.
                    originals = parse_lrc(reference[0], bilingual=False).lines
                    by_start = {}
                    for row in originals:
                        by_start.setdefault(row.start_ms, []).append(row)
                    translations = [replace(by_start[row.start_ms][0], translation=row.text)
                                    if len(by_start.get(row.start_ms, ())) == 1 else row
                                    for row in translations]
                parsed = merge_translation_strict(parsed, translations, parsed.body_sha256, track.identity_key)
            return parsed
    except _ERRORS:
        _log.debug("Skipping unavailable %s candidate", source)
    return None


def _fetch(source: str, track: TrackInfo, prefer_wbw: bool, show: bool) -> ParsedLyric | None:
    direct = _direct_candidate(source, track)
    fallback = None
    if direct is not None:
        fallback = _fetch_candidate(source, direct, track, prefer_wbw, show)
        if fallback and fallback.lines:
            return fallback

    # Search only after an unavailable or lyric-less ID, without retrying that same recording.
    for candidate in _search(source, track)[:3]:
        if direct and all(str(candidate.data.get(key)) == value for key, value in direct.data.items()):
            continue
        parsed = _fetch_candidate(source, candidate, track, prefer_wbw, show)
        if parsed is not None:
            return parsed
    return fallback


def fetch_fallback_cover_url(track: TrackInfo, order: Iterable[str] = ("netease", "qq")) -> str:
    """Only return a ranked match. Download bytes through network.fetch_remote_cover_bytes."""
    if not track.is_valid:
        return ""
    for source in order:
        if source not in ("netease", "qq"):
            continue
        try:
            for item in _search(source, track)[:2]:
                row = item.data
                if source == "qq":
                    mid = row.get("albummid") or (row.get("album") or {}).get("mid")
                    if mid and re.fullmatch(r"[a-zA-Z0-9]+", mid):
                        return f"https://y.gtimg.cn/music/photo_new/T002R500x500M000{mid}.jpg"
                else:
                    album = row.get("album") or row.get("al") or {}
                    url = album.get("picUrl") or row.get("picUrl")
                    if not url and row.get("id"):
                        details = _get(_NET + "/song/detail", ids=json.dumps([row["id"]]), id=row["id"])
                        for song in details.get("songs", []):
                            if str(song.get("id")) == str(row["id"]):
                                url = (song.get("album") or song.get("al") or {}).get("picUrl")
                                break
                    if url and urlsplit(url).scheme in ("http", "https"):
                        return url
        except _ERRORS:
            continue
    return ""


def _copy(value: ParsedLyric) -> ParsedLyric:
    return replace(value, lines=list(value.lines))


class LyricProviderEngine:
    def __init__(self, cache_size: int = 128):
        self._cache = OrderedDict()
        self._lock = threading.RLock()
        self._capacity = max(0, int(cache_size))
        self._generation = 0

    def clear_cache(self) -> None:
        with self._lock:
            self._cache.clear()
            self._generation += 1

    def search(self, track: TrackInfo, mode: str = "mixed", order: Iterable[str] = PROVIDERS,
               prefer_wbw: bool = True, show_vocalizations: bool = True,
               single_provider: str = "", *, force: bool = False) -> ParsedLyric | None:
        if not track.is_valid:
            return None
        if mode not in ("mixed", "single"):
            raise ValueError("Expected mixed or single")
        if isinstance(order, str):
            order = order.split(",")
        sources = tuple(dict.fromkeys(s.strip() for s in order if s.strip() in PROVIDERS))
        if mode == "single":
            chosen = single_provider or next(iter(sources), "netease")
            if chosen not in PROVIDERS:
                raise ValueError("Unknown lyric provider")
            sources = (chosen,)
        key = (track.source_platform, track.player_id, track.identity_key, mode, sources,
               prefer_wbw, show_vocalizations)
        with self._lock:
            generation = self._generation
            if not force and key in self._cache:
                self._cache.move_to_end(key)
                return _copy(self._cache[key])
        best = None
        for source in sources:
            try:
                result = _fetch(source, track, prefer_wbw, show_vocalizations)
            except _ERRORS:
                _log.debug("Provider %s unavailable", source)
                continue
            if result is None:
                continue
            if best is None or (best.is_instrumental and result.lines) or result.is_word_by_word:
                best = result
            if result.lines and (not prefer_wbw or result.is_word_by_word):
                break
        if best is not None and self._capacity:
            with self._lock:
                if generation == self._generation:
                    self._cache[key] = _copy(best)
                    self._cache.move_to_end(key)
                    while len(self._cache) > self._capacity:
                        self._cache.popitem(last=False)
        return best

    def find(self, track: TrackInfo, settings: dict, *, force: bool = False) -> ParsedLyric | None:
        cfg = settings.get("lyrics", settings)
        return self.search(track, cfg.get("provider_mode", "mixed"), cfg.get("provider_order", PROVIDERS),
                           cfg.get("prefer_word_by_word", True), cfg.get("show_vocalizations", True),
                           cfg.get("single_provider", "netease"), force=force)

    fetch_fallback_cover_url = staticmethod(fetch_fallback_cover_url)
