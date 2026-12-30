"""Monotonic playback interpolation. Use one engine per player, shared by its three surfaces."""
from __future__ import annotations

import math
import re
import time
from bisect import bisect_right
from dataclasses import dataclass, replace
from typing import Callable, Mapping

from ..models import (ALL_BILINGUAL_MODES, ALL_OVERLAY_MODES, ActiveLyricFrame,
                      LyricLine, OverlayModeId, ParsedLyric, PlaybackSnapshot, TrackInfo)
from .lyric_parser import normalize_text

LyricDocument = ParsedLyric

_INTRO_WINDOW_MS = 25_000
_INTRO_HEADER_MIN_LEAD_MS = 2_500

# Strict structured credit matchers (P1-07): require tag at line/field start followed by
# explicit delimiter (: / ： / - / — / /) or structured English "X by" so natural lyrics like
# "鼓起勇气向前走", "吉他声在风里", "封面上的回忆" are NEVER stripped!
_STRUCT_CREDIT_PREFIX = r"(?:^|[\s/·\|、，,;；])"
_ALL_CREDIT_TAGS = (
    r"作词|作曲|填词|编曲|混音|调校|调教|调混|母带|和声(?:编写|编唱)?|"
    r"演唱|歌手|主唱|制作人|制作|出品|统筹|监制|吉他|贝斯|鼓手?|弦乐|录音|"
    r"企划|策划|文案|封面|曲绘|美工|PV|OP|SP|词\s*/?\s*曲|词|曲|"
    r"Lyricist|Composer|Arranger|Producer|Vocal(?:s)?|Guitar|Bass|Drums|Mastering|Mixing"
)
_ENGLISH_BY_TAGS = r"(?:Lyrics|Music|Words|Arranged|Mixed|Mastered|Produced|Written|Performed|Sung)\s+by\b"

_INTRO_CREDIT_RE = re.compile(
    rf"(?i)(?:{_STRUCT_CREDIT_PREFIX}(?:{_ALL_CREDIT_TAGS})\s*[:：\-—/]|{_STRUCT_CREDIT_PREFIX}{_ENGLISH_BY_TAGS})"
)

_CORE_CREDIT_TAGS = r"作词|填词|作曲|词\s*/?\s*曲|词|曲|演唱|歌手|主唱|Lyricist|Composer|Vocal(?:s)?"
_CORE_ENGLISH_BY_TAGS = r"(?:Lyrics|Music|Words|Written|Performed|Sung)\s+by\b"

_CORE_CREDIT_RE = re.compile(
    rf"(?i)(?:{_STRUCT_CREDIT_PREFIX}(?:{_CORE_CREDIT_TAGS})\s*[:：\-—/]|{_STRUCT_CREDIT_PREFIX}{_CORE_ENGLISH_BY_TAGS})"
)


def _with_original_index(line: LyricLine, original_index: int | None) -> LyricLine:
    """Return a copy of `line` carrying non-invasive `original_index` metadata (P1-02)."""
    cloned = replace(line)
    if original_index is not None and original_index >= 0:
        object.__setattr__(cloned, "original_index", int(original_index))
    return cloned


def _preserve_original_index(src: LyricLine | None, dst: LyricLine | None) -> LyricLine | None:
    if src is not None and dst is not None and hasattr(src, "original_index"):
        object.__setattr__(dst, "original_index", getattr(src, "original_index"))
    return dst


def _is_title_intro_line(text: str, track: TrackInfo | None) -> bool:
    if track is None or not track.is_valid:
        return False
    norm_line = normalize_text(text)
    if not norm_line:
        return False
    norm_title = normalize_text(track.title)
    norm_artist = normalize_text(track.artist)
    if norm_title and norm_line == norm_title:
        return True
    if norm_title and norm_artist and norm_line in (
        norm_title + norm_artist,
        norm_artist + norm_title,
    ):
        return True
    return False


def filter_lyric_document_for_intro_mode(
    doc: LyricDocument | None,
    mode: str,
    track: TrackInfo | None = None,
) -> LyricDocument | None:
    """Return a copy of `doc` with leading intro/credit lines filtered per `mode`.

    Never mutates the input `ParsedLyric` / `LyricDocument`.
    Preserves each kept line's original index from `doc.lines` via both
    `line.original_index` and `filtered.line_index_map` (`filtered_idx -> raw_idx`).
    """
    if doc is None or not doc.lines:
        return doc
    norm_mode = str(mode or "full").strip().lower()
    raw_lines = list(doc.lines)

    def _build_filtered(pairs: list[tuple[int | None, LyricLine]]) -> LyricDocument:
        out_lines: list[LyricLine] = []
        index_map: dict[int, int] = {}
        for new_idx, (orig_idx, line) in enumerate(pairs):
            out_lines.append(_with_original_index(line, orig_idx))
            if orig_idx is not None and orig_idx >= 0:
                index_map[new_idx] = int(orig_idx)
        res = replace(
            doc,
            lines=out_lines,
            has_translation=any(row.translation for row in out_lines),
            is_word_by_word=any(row.words for row in out_lines),
        )
        object.__setattr__(res, "line_index_map", index_map)
        return res

    if norm_mode not in ("full", "title_artist", "title_credits", "title", "body") or norm_mode == "full":
        return _build_filtered([(i, ln) for i, ln in enumerate(raw_lines)])

    leading_kinds: list[tuple[int, str]] = []  # (index, "title" | "core" | "minor")
    first_body_idx = len(raw_lines)

    for idx, line in enumerate(raw_lines):
        if line.start_ms > _INTRO_WINDOW_MS:
            first_body_idx = idx
            break
        txt = line.text.strip()
        if _is_title_intro_line(txt, track):
            leading_kinds.append((idx, "title"))
        elif _INTRO_CREDIT_RE.search(txt):
            kind = "core" if _CORE_CREDIT_RE.search(txt) else "minor"
            leading_kinds.append((idx, kind))
        else:
            first_body_idx = idx
            break

    # Safety guard: never strip the entire song or alter songs with no leading intro metadata
    if first_body_idx == 0 or first_body_idx >= len(raw_lines):
        return _build_filtered([(i, ln) for i, ln in enumerate(raw_lines)])

    body_pairs: list[tuple[int | None, LyricLine]] = [
        (i, raw_lines[i]) for i in range(first_body_idx, len(raw_lines))
    ]
    if norm_mode == "body":
        return _build_filtered(body_pairs)
    if norm_mode == "title_credits":
        kept_intro: list[tuple[int | None, LyricLine]] = [
            (i, raw_lines[i]) for i, kind in leading_kinds if kind in ("title", "core")
        ]
        return _build_filtered(kept_intro + body_pairs)

    # "title_artist" or "title"
    first_body_start = raw_lines[first_body_idx].start_ms
    if first_body_start >= _INTRO_HEADER_MIN_LEAD_MS and track is not None and track.is_valid:
        if norm_mode == "title_artist" and track.artist.strip():
            header_text = f"{track.title.strip()} - {track.artist.strip()}"
        else:
            header_text = track.title.strip()
        header_start = max(0, min(raw_lines[0].start_ms, first_body_start - _INTRO_HEADER_MIN_LEAD_MS))
        header_line = LyricLine(
            start_ms=header_start,
            end_ms=first_body_start,
            text=header_text,
            translation="",
            romanization="",
            words=(),
            is_background=False,
        )
        return _build_filtered([(None, header_line)] + body_pairs)
    return _build_filtered(body_pairs)


def _position(snapshot: PlaybackSnapshot, now: float) -> int:
    elapsed = max(0.0, now - snapshot.sampled_monotonic)
    rate = snapshot.playback_rate
    delta = elapsed * rate if snapshot.is_playing and math.isfinite(rate) and rate > 0 else 0.0
    value = max(0, snapshot.position_ms + round(1000 * delta))
    return min(value, snapshot.track.duration_ms) if snapshot.track.duration_ms > 0 else value


def _project(line: LyricLine | None, display: str) -> LyricLine | None:
    if line is None:
        return None
    target = line.translation.strip()
    if display == "translation" and target and target != line.text.strip():
        # Original syllable boundaries are not translation timings.
        projected = replace(line, text=target, translation="", romanization="", words=())
    else:
        projected = replace(line, translation=target if display == "bilingual" and target != line.text.strip() else "")
    return _preserve_original_index(line, projected)


def _progress(line: LyricLine | None, position: int) -> float:
    if not line or position <= line.start_ms:
        return 0.0
    if line.words:
        total = sum(len(word.text) for word in line.words)
        if total:
            done = sum(len(word.text) * min(1.0, max(0.0, (position - word.start_ms) /
                       max(1, word.end_ms - word.start_ms))) for word in line.words)
            return done / total
    return min(1.0, (position - line.start_ms) / max(1, line.end_ms - line.start_ms))


@dataclass
class _Cursor:
    index: int
    since: float
    offset: int


class PlaybackClockEngine:
    def __init__(self, *, min_stay_ms: int = 0, pause_hide_enabled: bool = True,
                 pause_hide_seconds: float = 45, clock: Callable[[], float] = time.monotonic):
        self.clock = clock
        self.min_stay_ms = min_stay_ms
        self.pause_hide_enabled = pause_hide_enabled
        self.pause_hide_seconds = pause_hide_seconds
        self._snapshot = None
        self._anchor = PlaybackSnapshot()
        self._pause_since = None
        self._cursors: dict[str, _Cursor] = {}
        self._timelines = {}
        self.seek_detected = False
        self._seek_serial: int = 0
        self._mode_seek_serial: dict[str, int] = {}
        self._last_raw_pos_ms: int | None = None

    def update(self, snapshot: PlaybackSnapshot, *, now: float | None = None,
               seek: bool = False) -> int:
        """Feed the latest player sample. Reusing a sample across renders never re-anchors it."""
        now = self.clock() if now is None else now
        if snapshot == self._snapshot and not seek:
            return self.position_ms(now)
        previous = self._anchor
        changed = (self._snapshot is None or snapshot.track.identity_key != previous.track.identity_key
                   or snapshot.source_backend != previous.source_backend)
        stamp = min(snapshot.sampled_monotonic, now) if snapshot.sampled_monotonic > 0 else now
        if not changed and not seek and stamp < previous.sampled_monotonic:
            return self.position_ms(now)
        raw_pos = snapshot.position_ms
        prev_raw = None if changed else self._last_raw_pos_ms
        predicted = _position(previous, stamp)
        error = raw_pos - predicted
        if seek:
            self.seek_detected = True
        elif changed or prev_raw is None:
            self.seek_detected = False
        elif raw_pos == prev_raw:
            # P2-04: Coarse/low-precision players repeatedly sending the identical raw timestamp
            # while wall-clock interpolation advances must NEVER trigger a false seek.
            self.seek_detected = False
        else:
            self.seek_detected = (
                raw_pos < prev_raw - 250
                or error > 900
                or error < -900
            )
        if self.seek_detected:
            self._seek_serial += 1
        elif changed:
            # New track start is not a seek; sync mode serials so no stale seek edge fires on Track B.
            for m in ALL_OVERLAY_MODES:
                self._mode_seek_serial[m] = self._seek_serial
        if changed or self.seek_detected:
            self._cursors.clear()
        if snapshot.is_playing:
            self._pause_since = None
        elif changed or self._pause_since is None:
            self._pause_since = stamp
        anchor = raw_pos
        if not changed and not self.seek_detected:
            if raw_pos == prev_raw == 0 and snapshot.track.duration_ms == 0:
                # With no timeline, the previous sample's playing state determines
                # elapsed time up to this edge, including the instant of pausing.
                anchor = max(predicted, 0)
            elif previous.is_playing and snapshot.is_playing:
                # Ignore a small negative quantization error from a coarser player clock.
                anchor = max(predicted, anchor)
        self._last_raw_pos_ms = raw_pos
        self._snapshot = snapshot
        self._anchor = replace(snapshot, sampled_monotonic=stamp, position_ms=anchor)
        return self.position_ms(now)

    def position_ms(self, now: float | None = None) -> int:
        return _position(self._anchor, self.clock() if now is None else now)

    def clear_playback(self) -> None:
        """Reset all playback interpolation state, pause timers, and per-mode lyric cursors."""
        self._snapshot = None
        self._anchor = PlaybackSnapshot()
        self._pause_since = None
        self._cursors.clear()
        self._timelines.clear()
        self.seek_detected = False
        self._seek_serial = 0
        self._mode_seek_serial.clear()
        self._last_raw_pos_ms = None

    def paused_hidden(self, now: float | None = None, *, enabled=None, seconds=None) -> bool:
        if self._pause_since is None or not (self.pause_hide_enabled if enabled is None else enabled):
            return False
        timeout = max(0.0, min(300.0, float(self.pause_hide_seconds if seconds is None else seconds)))
        return (self.clock() if now is None else now) - self._pause_since >= timeout

    def build_mode_frame(self, mode: OverlayModeId, snapshot: PlaybackSnapshot, lyric: ParsedLyric | None,
                         cover_bytes: bytes, mode_cfg: Mapping, lyric_revision: int,
                         climax_energy: float) -> ActiveLyricFrame:
        if mode not in ALL_OVERLAY_MODES:
            raise ValueError(f"Unknown overlay {mode!r}")
        now = self.clock()
        position = self.update(snapshot, now=now)
        mode_seek = self._mode_seek_serial.get(mode, 0) != self._seek_serial
        self._mode_seek_serial[mode] = self._seek_serial
        display = mode_cfg.get("bilingual_mode", "bilingual")
        if display not in ALL_BILINGUAL_MODES:
            display = "bilingual"
        identity = self._anchor.track.identity_key
        if lyric and "|" in lyric.source_track_id and lyric.source_track_id != identity:
            # A late worker result cannot project lyrics for the previous song.
            lyric = None
        lines = lyric.lines if lyric else []
        cached = self._timelines.get(mode)
        binding = (identity, lyric_revision, lyric.body_sha256 if lyric else "")
        if cached and cached[0] is lyric and cached[1] == binding and len(lines) == len(cached[2]):
            starts = cached[2]
        else:
            starts = [line.start_ms for line in lines]
            if not cached or cached[1] != binding or cached[2] != starts:
                self._cursors.pop(mode, None)
            self._timelines[mode] = (lyric, binding, starts)
        offsets = mode_cfg.get("track_offsets_ms") or {}
        offset = int(mode_cfg.get("offset_ms", mode_cfg.get("global_offset_ms", 0) + offsets.get(identity, 0)))
        at = position + offset
        index = bisect_right(starts, at) - 1
        # Co-timed backing vocals must not replace a lead at its onset.
        while index > 0 and starts[index - 1] == starts[index]:
            index -= 1
        cursor = self._cursors.get(mode)
        # Prevent small forward-playback clock jitter from rewinding the active line backwards.
        if (
            not mode_seek
            and not self.seek_detected
            and self._anchor.is_playing
            and cursor is not None
            and cursor.offset == offset
            and 0 <= index < cursor.index
            and cursor.index < len(lines)
        ):
            index = cursor.index
        stay = max(0, int(mode_cfg.get("min_stay_ms", self.min_stay_ms)))
        if cursor and cursor.offset == offset and 0 <= cursor.index < index and (now - cursor.since) * 1000 < stay:
            index = cursor.index
        if not cursor or index != cursor.index or cursor.offset != offset:
            self._cursors[mode] = _Cursor(index, now, offset)
        current = _project(lines[index], display) if index >= 0 else None
        if current is not None and index >= 0:
            index_map = getattr(lyric, "line_index_map", None) if lyric is not None else None
            if isinstance(index_map, dict):
                mapped = index_map.get(index)
                if mapped is not None and mapped >= 0:
                    object.__setattr__(current, "original_index", int(mapped))
            elif not hasattr(current, "original_index"):
                object.__setattr__(current, "original_index", int(index))
        following = bisect_right(starts, starts[index]) if index >= 0 else 0
        if current and following > index + 1:
            backing = [_project(row, display) for row in lines[index + 1:following] if row.is_background]
            if backing:
                merged_current = replace(
                    current,
                    text=" ".join([current.text] + [row.text for row in backing]),
                    translation=" ".join(filter(None, [current.translation] + [row.translation for row in backing])),
                )
                current = _preserve_original_index(current, merged_current)
        upcoming = _project(lines[following], display) if following < len(lines) else None

        # P2-05: Instrumental / no-lyric song header card for initial `instrumental_card_hold_sec`
        # Only render when lyric resolution has completed (`lyric is not None`), never while loading (`None`).
        if lyric is not None and not lines and current is None:
            hold_sec = max(0.0, float(mode_cfg.get("instrumental_card_hold_sec", 0) or 0))
            if (
                hold_sec > 0.0
                and self._anchor.is_playing
                and self._anchor.track.is_valid
                and position <= round(hold_sec * 1000.0)
            ):
                card_title = self._anchor.track.title.strip()
                card_artist = self._anchor.track.artist.strip()
                current = LyricLine(
                    start_ms=0,
                    end_ms=round(hold_sec * 1000.0),
                    text=card_title,
                    translation=card_artist,
                )
                index = 0

        hidden = self.paused_hidden(now, enabled=mode_cfg.get("pause_hide_enabled"),
                                    seconds=mode_cfg.get("pause_hide_seconds"))
        return ActiveLyricFrame(
            mode=mode, track=self._anchor.track, position_ms=position, is_playing=self._anchor.is_playing,
            paused_hidden=hidden, line_index=index, current_line=current, next_line=upcoming,
            primary_text=current.text if current else "", secondary_text=current.translation if current else "",
            words=current.words if current else (), word_progress=_progress(current, at),
            bilingual_mode=display, climax_energy=max(0.0, min(1.0, climax_energy)),
            cover_bytes=cover_bytes or b"", lyric_revision=lyric_revision, lyric_position_ms=at,
            seek_detected=mode_seek,
        )


def build_mode_frame(mode: OverlayModeId, snapshot: PlaybackSnapshot, lyric: ParsedLyric | None,
                     cover_bytes: bytes, mode_cfg: Mapping, lyric_revision: int,
                     climax_energy: float) -> ActiveLyricFrame:
    """One-shot projection. For continuous rendering use the engine method or pass mode_cfg['clock_engine']."""
    engine = mode_cfg.get("clock_engine") or PlaybackClockEngine()
    return engine.build_mode_frame(mode, snapshot, lyric, cover_bytes, mode_cfg, lyric_revision, climax_energy)
