"""Manual overrides and lossless, non-destructive SPlayer sidecars."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Iterable

from ..config import get_local_lyrics_dir
from ..models import ParsedLyric, TrackInfo
from .lyric_parser import normalize_text, parse_lyric

_LOCK = threading.RLock()
_FORMATS = (".ttml", ".lrc", ".yrc", ".qrc")


def _hash(blob: bytes) -> str:
    return hashlib.sha256(blob).hexdigest()


def _atomic_write(path: Path, blob: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(blob)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _decode(blob: bytes) -> str:
    if blob.startswith((b"\xff\xfe", b"\xfe\xff")):
        return blob.decode("utf-16")
    try:
        return blob.decode("utf-8-sig")
    except UnicodeError:
        return blob.decode("gb18030")


def _stamp(ms: int) -> str:
    minute, rest = divmod(max(0, ms), 60000)
    return f"{minute:02d}:{rest // 1000:02d}.{rest % 1000:03d}"


def _single(text: str) -> str:
    return " ".join(text.splitlines()).strip()


def to_lrc(lyric: ParsedLyric, track: TrackInfo | None = None) -> str:
    rows = []
    if track:
        rows.extend((f"[ti:{_single(track.title)}]", f"[ar:{_single(track.artist)}]"))
    for line in lyric.lines:
        stamp = f"[{_stamp(line.start_ms)}]"
        text = _single(line.text)
        if line.words and "".join(w.text for w in line.words).strip() == text:
            text = "".join(f"<{_stamp(w.start_ms)}>{w.text}<{_stamp(w.end_ms)}>" for w in line.words)
        rows.append(stamp + text)
        if line.translation and normalize_text(line.translation) != normalize_text(line.text):
            rows.append(stamp + _single(line.translation))
    return "\n".join(rows) + "\n"


def to_ttml(lyric: ParsedLyric) -> str:
    root = ET.Element("tt", {"xmlns": "http://www.w3.org/ns/ttml",
                             "xmlns:ttm": "http://www.w3.org/ns/ttml#metadata"})
    div = ET.SubElement(ET.SubElement(root, "body"), "div")
    for line in lyric.lines:
        p = ET.SubElement(div, "p", begin=f"{line.start_ms}ms", end=f"{line.end_ms}ms")
        if line.is_background:
            p.set("ttm:role", "x-bg")
        if line.words and "".join(w.text for w in line.words).strip() == line.text.strip():
            for word in line.words:
                ET.SubElement(p, "span", begin=f"{word.start_ms}ms", end=f"{word.end_ms}ms").text = word.text
        else:
            p.text = line.text
        for role, value in (("x-translation", line.translation), ("x-roman", line.romanization)):
            if value:
                ET.SubElement(p, "span", {"ttm:role": role}).text = value
    return ET.tostring(root, encoding="unicode")


def _key(track: TrackInfo | str) -> str:
    key = track.identity_key if isinstance(track, TrackInfo) else track
    if not key or (isinstance(track, TrackInfo) and not track.is_valid):
        raise ValueError("A track identity is required")
    return key


def _override(track: TrackInfo | str) -> Path:
    return get_local_lyrics_dir() / (_hash(_key(track).encode()) + ".lrc")


def save_local_lyrics(track: TrackInfo | str, lyric: str | ParsedLyric) -> Path:
    raw = lyric if isinstance(lyric, str) else to_lrc(lyric, track if isinstance(track, TrackInfo) else None)
    parsed = parse_lyric(raw)
    if not parsed.lines and not parsed.is_instrumental:
        raise ValueError("No timed lyric lines")
    path = _override(track)
    with _LOCK:
        _atomic_write(path, raw.encode("utf-8"))
    return path


def load_local_lyrics(track: TrackInfo | str, *, show_vocalizations: bool = True) -> ParsedLyric | None:
    try:
        raw = _override(track).read_bytes().decode("utf-8-sig")
    except FileNotFoundError:
        return None
    return parse_lyric(raw, provider="manual", track_key=_key(track), show_vocalizations=show_vocalizations)


def restore_online_lyrics(track: TrackInfo | str) -> bool:
    """Remove only the manual override. Never delete a repo file or audio sidecar."""
    with _LOCK:
        try:
            _override(track).unlink()
        except FileNotFoundError:
            return False
        return True


def _filename(value: str) -> str:
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", value).strip(" .") or "lyrics"
    if re.match(r"^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", value, re.I):
        value = "_" + value
    return value.encode()[:180].decode("utf-8", "ignore").rstrip(" .")


def scan_local_lyrics(track: TrackInfo, local_repo_dirs: Iterable[str | Path] = ()) -> list[Path]:
    """Audio sibling first, then exact artist/title and bare-title matches in configured roots."""
    if not track.is_valid:
        return []
    title, artist = normalize_text(track.title), normalize_text(track.artist)
    audio = Path(track.local_audio_path).expanduser() if track.local_audio_path else None
    stem = normalize_text(audio.stem) if audio else ""
    roots = [Path(p).expanduser() for p in local_repo_dirs if p]
    candidates = {}
    def consider(path, rank, sibling=False):
        ext = path.suffix.lower()
        if ext not in _FORMATS or path.is_symlink() or not path.is_file():
            return
        name = normalize_text(path.stem)
        if stem and name == stem:
            quality = 0 if sibling else 1
        elif artist and name in {artist + title, title + artist}:
            quality = 2
        elif title and name == title:
            quality = 3
        else:
            return
        candidates.setdefault(path, (quality, rank, _FORMATS.index(ext), str(path)))

    if audio and audio.is_absolute() and audio.parent.is_dir():
        for path in audio.parent.glob("*"):
            consider(path, -1, True)
    for rank, root in enumerate(roots):
        if root.is_dir():
            for path in root.rglob("*"):
                consider(path, rank)
    return sorted(candidates, key=candidates.get)


def find_local_lyrics(track: TrackInfo, local_repo_dirs: Iterable[str | Path] = (),
                      *, show_vocalizations: bool = True) -> ParsedLyric | None:
    manual = load_local_lyrics(track, show_vocalizations=show_vocalizations)
    if manual:
        return manual
    for path in scan_local_lyrics(track, local_repo_dirs):
        try:
            if path.stat().st_size > 8 * 1024 * 1024:
                continue
            raw = _decode(path.read_bytes())
            artist = re.search(r"(?im)^\s*\[ar:([^\]]+)\]", raw)
            if artist and track.artist and normalize_text(artist[1]) != normalize_text(track.artist):
                continue
            lyric = parse_lyric(raw, provider="local", track_key=track.identity_key,
                                show_vocalizations=show_vocalizations)
            if lyric.lines or lyric.is_instrumental:
                return lyric
        except (OSError, ValueError):
            continue
    return None


def writeback_splayer_lyrics(track: TrackInfo, lyric: ParsedLyric | str | bytes,
                             directory: str | Path | None = None, *, format: str = "auto",
                             local_repo_dirs: Iterable[str | Path] = ()) -> Path:
    """Pass original bytes for byte-exact export. Reuse only a registered, identical file.

    Exclusive creation protects originals even if another app edits them during export.
    Changed versions get a sibling, including changes to previously managed lyrics.
    """
    key = _key(track)
    audio = Path(track.local_audio_path).expanduser() if track.local_audio_path else None
    if directory is not None:
        target = Path(directory).expanduser()
    elif audio and audio.is_absolute() and audio.is_file():
        target = audio.parent
    else:
        target = next((Path(p) for p in local_repo_dirs if p and Path(p).is_dir()),
                      get_local_lyrics_dir() / "splayer")
    title = f"{track.artist} - {track.title}" if track.artist else track.title
    stem = _filename(audio.stem if audio and target == audio.parent else title)
    original = lyric.raw_lrc if isinstance(lyric, ParsedLyric) else lyric
    raw = _decode(original) if isinstance(original, bytes) else original
    ext = "ttml" if re.search(r"<(?:[\w.-]+:)?tt(?:\s|>)", raw, re.I) else "lrc"
    parsed = lyric if isinstance(lyric, ParsedLyric) else parse_lyric(raw)
    if not parsed.lines and not (parsed.is_instrumental and raw):
        raise ValueError("Empty lyric")
    if format == "auto":
        format = "ttml" if ext == "ttml" or any(r.romanization or r.is_background for r in parsed.lines) else "lrc"
    if format not in ("ttml", "lrc"):
        raise ValueError("Expected lrc or ttml")
    preserve = raw and format == ext and not re.search(r"(?m)^\[\d+,\d+\]|LyricContent\s*=", raw)
    if preserve and isinstance(lyric, ParsedLyric):
        preserve = parse_lyric(raw).lines == parsed.lines
    if preserve:
        blob = original if isinstance(original, bytes) else raw.encode()
    else:
        blob = (to_ttml(parsed) if format == "ttml" else to_lrc(parsed, track)).encode()
    target.mkdir(parents=True, exist_ok=True)
    registry = get_local_lyrics_dir() / "splayer_writebacks.json"
    record = {"track": _hash(key.encode()), "sha256": _hash(blob)}
    with _LOCK:
        try:
            records = json.loads(registry.read_text(encoding="utf-8-sig"))
            if not isinstance(records, dict):
                raise ValueError("Invalid writeback registry")
        except FileNotFoundError:
            records = {}
        for number in range(10000):
            suffix = f".wuxian-{number}" if number else ""
            path = target / f"{stem}{suffix}.{format}"
            name = os.path.normcase(str(path.absolute()))
            try:
                with path.open("xb") as f:
                    f.write(blob)
            except FileExistsError:
                if (records.get(name) == record and not path.is_symlink() and path.is_file()
                        and path.stat().st_size == len(blob) and path.read_bytes() == blob):
                    return path
                continue
            records[name] = record
            _atomic_write(registry, json.dumps(records, ensure_ascii=False, indent=2).encode())
            return path
    raise FileExistsError("No unused sidecar name")
