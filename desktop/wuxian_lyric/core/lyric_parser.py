"""Timed lyrics and copy-on-write alignment. All timestamps are absolute milliseconds."""
from __future__ import annotations

import hashlib
import html
import re
import unicodedata
import xml.etree.ElementTree as ET
from bisect import bisect_right
from dataclasses import replace
from typing import Iterable

from ..models import LyricLine, LyricWord, ParsedLyric

_CLOCK = r"(?:\d{1,4}:)?\d{1,5}:\d{1,2}(?:[.:,]\d{1,6})?"
_STAMP = re.compile(r"\[(" + _CLOCK + r")\]")
_INLINE = re.compile(r"<(" + _CLOCK + r")>")
_ROW = re.compile(r"\[(\d{1,10}),\s*(\d{1,10})\](.*)")
_TOKEN = re.compile(r"\((\d{1,10}),\s*(\d{1,10})(?:,\s*(-?\d+))?\)")
_INSTRUMENTAL = re.compile(
    r"^(?:纯音乐(?:[,，]?\s*请欣赏)?|此歌曲为没有填词的纯音乐[,，]?请您欣赏|"
    r"此歌曲为纯音乐[,，]?请您欣赏|instrumental|music only)[。.!！ ]*$", re.I
)


def normalize_text(text: str) -> str:
    value = unicodedata.normalize("NFKC", text).casefold()
    return "".join(c for c in value if unicodedata.category(c)[0] not in "PZC" and not c.isspace())


def _ms(value: str) -> int:
    value = value.strip().replace(",", ".")
    if value.endswith("ms"):
        return round(float(value[:-2]))
    if value.endswith("s"):
        return round(float(value[:-1]) * 1000)
    total = 0.0
    for part in value.split(":"):
        total = total * 60 + float(part)
    return round(total * 1000)


def _lrc_ms(value: str) -> int:
    if value.count(":") == 2 and "." not in value:
        value = ".".join(value.rsplit(":", 1))
    return _ms(value)


def compute_lyric_body_sha256(body: ParsedLyric | Iterable[LyricLine] | str) -> str:
    """Fingerprint ordered primary text only, independent of timing tags and translations."""
    if isinstance(body, str):
        parsed = parse_lyric(body)
        if parsed.lines:
            return parsed.body_sha256
        texts = body.splitlines()
    else:
        lines = body.lines if isinstance(body, ParsedLyric) else body
        texts = (line.text for line in lines)
    normalized = "\n".join(filter(None, map(normalize_text, texts)))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _translation(original: str, translated: str) -> str:
    key = normalize_text(translated)
    return translated.strip() if key and key != normalize_text(original) else ""


def _finish(lines: Iterable[LyricLine], raw: str = "", provider: str = "",
            track_key: str = "", show_vocalizations: bool = True) -> ParsedLyric:
    ordered = sorted((line for line in lines if line.text.strip() and
                      (show_vocalizations or not line.is_background)),
                     key=lambda line: (line.start_ms, line.is_background))
    starts = sorted({line.start_ms for line in ordered})
    output = []
    seen = set()
    for line in ordered:
        text = line.text.strip()
        key = (line.start_ms, text, line.is_background)
        if key in seen:
            continue
        seen.add(key)
        pos = bisect_right(starts, line.start_ms)
        default_end = starts[pos] if pos < len(starts) else line.start_ms + 5000
        end = line.end_ms if line.end_ms > line.start_ms else default_end
        words = tuple(replace(w, end_ms=max(w.start_ms + 1, w.end_ms if w.end_ms > w.start_ms else end))
                      for w in line.words if w.text)
        end = max(end, max((w.end_ms for w in words), default=end))
        output.append(replace(line, text=text, end_ms=end, words=words,
                              translation=_translation(text, line.translation)))
    instrumental = bool(output) and all(_INSTRUMENTAL.fullmatch(row.text) for row in output)
    if instrumental:
        output.clear()
    translated = any(line.translation for line in output)
    return ParsedLyric(lines=output, provider=provider, translation_provider=provider if translated else "",
                       is_word_by_word=any(line.words for line in output), is_instrumental=instrumental,
                       has_translation=translated, body_sha256=compute_lyric_body_sha256(output),
                       raw_lrc=raw, source_track_id=track_key)


def merge_translation_strict(primary: ParsedLyric, trans_lines: list[LyricLine],
                             expected_body_sha256: str = "", expected_track_key: str = "") -> ParsedLyric:
    """Return a new track. A paired row carries original in text and target in translation.

    source_track_id binds parsed data to the playback identity_key. A translation-only
    row (text only) is usable at an exact timestamp only. Reserve exact matches first.
    """
    digest = compute_lyric_body_sha256(primary)
    result = replace(primary, lines=list(primary.lines))
    if ((expected_body_sha256 and digest != expected_body_sha256)
            or (primary.body_sha256 and digest != primary.body_sha256)
            or (expected_track_key and primary.source_track_id != expected_track_key)):
        return result
    by_time = {}
    for i, line in enumerate(primary.lines):
        by_time.setdefault((line.start_ms, line.is_background), []).append(i)
    taken = set()
    for nearby in (False, True):
        if nearby and not expected_track_key:
            break
        for trans in trans_lines:
            paired = bool(trans.translation.strip())
            original = normalize_text(trans.text) if paired else ""
            if paired and trans.text.strip() and not original:
                continue
            if nearby and not original:
                continue
            target = trans.translation if paired else trans.text
            exact = by_time.get((trans.start_ms, trans.is_background), [])
            if nearby and exact:
                continue
            indices = exact if not nearby else (
                i for delta in range(-120, 121)
                for i in by_time.get((trans.start_ms + delta, trans.is_background), ())
            )
            matches = sorted((abs(primary.lines[i].start_ms - trans.start_ms), i)
                             for i in indices if not original or
                             normalize_text(primary.lines[i].text) == original)
            if not matches or (len(matches) > 1 and matches[0][0] == matches[1][0]):
                continue
            i = matches[0][1]
            line = primary.lines[i]
            value = _translation(line.text, target)
            if value and i not in taken and not _translation(line.text, line.translation):
                result.lines[i] = replace(line, translation=value)
                taken.add(i)
    result.has_translation = any(line.translation for line in result.lines)
    result.body_sha256 = digest
    if result.has_translation and not result.translation_provider:
        result.translation_provider = primary.provider
    return result


def _karaoke(start: int, duration: int, body: str) -> LyricLine:
    marks = list(_TOKEN.finditer(body))
    prefix = bool(marks and (marks[0][3] is not None or not body[:marks[0].start()].strip()))
    words = []
    for i, mark in enumerate(marks):
        if prefix:  # NetEase YRC
            token = body[mark.end():marks[i + 1].start() if i + 1 < len(marks) else None]
        else:  # QQ QRC
            token = body[marks[i - 1].end() if i else 0:mark.start()]
        at = int(mark[1])
        if token:
            words.append(LyricWord(at, at + int(mark[2]), token))
    if words and words[0].start_ms < start and words[-1].start_ms < duration:
        words = [replace(w, start_ms=w.start_ms + start, end_ms=w.end_ms + start) for w in words]
    return LyricLine(start, start + duration, _TOKEN.sub("", body), words=tuple(words))


def _standard(start: int, body: str, shift: int) -> LyricLine:
    marks = list(_INLINE.finditer(body))
    if not marks:
        if _TOKEN.search(body):
            return _karaoke(start, 0, body)
        return LyricLine(start, 0, body)
    words = []
    at, pos = start, 0
    for mark in marks:
        token = body[pos:mark.start()]
        end = _lrc_ms(mark[1]) + shift
        if token:
            words.append(LyricWord(at, end, token))
        at, pos = end, mark.end()
    if body[pos:]:
        words.append(LyricWord(at, 0, body[pos:]))
    return LyricLine(start, at if pos == len(body) else 0, _INLINE.sub("", body), words=tuple(words))


def parse_lrc(raw: str, *, provider: str = "", track_key: str = "",
              show_vocalizations: bool = True, bilingual: bool = True) -> ParsedLyric:
    """Parse mixed LRC, enhanced LRC, YRC and plain/XML QRC."""
    data = raw.lstrip("\ufeff")
    content = re.search(r'\bLyricContent\s*=\s*(["\x27])(.*?)\1', data, re.I | re.S)
    if content:
        data = html.unescape(content[2])
    offset = re.search(r"\[offset:\s*([+-]?\d{1,9})\s*\]", data, re.I)
    shift = int(offset[1]) if offset else 0
    rows = []
    for row in data.splitlines():
        row = row.strip()
        timed = _ROW.fullmatch(row)
        if timed:
            rows.append(_karaoke(int(timed[1]), int(timed[2]), timed[3]))
            continue
        stamps = []
        while match := _STAMP.match(row):
            stamps.append(_lrc_ms(match[1]))
            row = row[match.end():].lstrip()
        for start in stamps:
            rows.append(_standard(start, row, start - stamps[0]))
    grouped = {}
    for row in rows:
        if not row.text.strip():
            continue
        if shift:
            row = replace(row, start_ms=max(0, row.start_ms + shift),
                          end_ms=row.end_ms + shift if row.end_ms else 0,
                          words=tuple(LyricWord(max(0, w.start_ms + shift),
                                                w.end_ms + shift if w.end_ms else 0, w.text)
                                      for w in row.words))
        key = row.start_ms
        lead = grouped.get(key)
        if lead is None:
            grouped[key] = row
        elif normalize_text(lead.text) == normalize_text(row.text):
            if row.words and not lead.words:
                grouped[key] = replace(row, translation=lead.translation)
        elif bilingual and not lead.translation:
            grouped[key] = replace(lead, translation=row.text.strip())
        elif not bilingual:
            grouped[(key, len(grouped))] = row
    parsed = _finish(grouped.values(), raw, provider, track_key, show_vocalizations)
    if not parsed.lines and _INSTRUMENTAL.fullmatch(data.strip()):
        parsed.is_instrumental = True
    return parsed


def _attr(node: ET.Element, name: str) -> str:
    return next((v for k, v in node.attrib.items() if k.rsplit("}", 1)[-1] == name), "")


def _time(node: ET.Element, name: str, default: int) -> int:
    value = _attr(node, name)
    try:
        return max(0, _ms(value)) if value else default
    except (ValueError, OverflowError):
        return default


def parse_ttml(raw: str, *, show_vocalizations: bool = True, provider: str = "",
               track_key: str = "") -> ParsedLyric:
    if re.search(r"<!DOCTYPE|<!ENTITY", raw, re.I):
        raise ValueError("Unsupported TTML declarations")
    try:
        root = ET.fromstring(raw.lstrip("\ufeff \r\n\t"))
    except ET.ParseError as exc:
        raise ValueError("Invalid TTML") from exc
    rows = []
    backgrounds = {"x-bg", "bg", "background", "x-background", "x-vocalization", "vocalization"}
    annotations = {"x-translation": "translation", "translation": "translation",
                   "x-roman": "romanization", "x-romanization": "romanization"}

    def vocal(node, parent_start, parent_end, bg, level):
        parts, words = [], []
        notes = {"translation": [], "romanization": []}
        begin = _time(node, "begin", parent_start)
        end = _time(node, "end", begin + _time(node, "dur", 0) if _attr(node, "dur") else parent_end)

        def visit(item, at, until, timed, depth):
            if depth > 80:
                raise ValueError("TTML nesting too deep")
            def add(text):
                if not text or (not text.strip() and "\n" in text):
                    return
                parts.append(text)
                if timed and text.strip():
                    words.append(LyricWord(at, until, text))
                elif words and text.isspace():
                    words[-1] = replace(words[-1], text=words[-1].text + text)

            add(item.text)
            for child in item:
                role = _attr(child, "role").casefold()
                if role in backgrounds:
                    if show_vocalizations:
                        vocal(child, at, until, True, depth + 1)
                elif role in annotations:
                    notes[annotations[role]].append("".join(child.itertext()).strip())
                elif child.tag.rsplit("}", 1)[-1] == "br":
                    add(" ")
                else:
                    start = _time(child, "begin", at)
                    stop = _time(child, "end", start + _time(child, "dur", 0)
                                 if _attr(child, "dur") else until)
                    visit(child, start, stop, timed or bool(_attr(child, "begin")), depth + 1)
                add(child.tail)

        visit(node, begin, end, False, level)
        text = "".join(parts).strip()
        if text:
            if words and not _attr(node, "begin"):
                begin = words[0].start_ms
            rows.append(LyricLine(begin, end, text, " ".join(notes["translation"]),
                                  " ".join(notes["romanization"]), tuple(words), bg))

    for node in root.iter():
        if node.tag.rsplit("}", 1)[-1] == "p":
            bg = _attr(node, "role").casefold() in backgrounds
            if show_vocalizations or not bg:
                vocal(node, 0, 0, bg, 0)
    return _finish(rows, raw, provider, track_key, show_vocalizations)


def _format_lrc_timestamp(ms: int) -> str:
    minute, rest = divmod(max(0, int(ms)), 60000)
    return f"{minute:02d}:{rest // 1000:02d}.{rest % 1000:03d}"


def serialize_parsed_lyric_to_lrc(
    lyric: ParsedLyric,
    *,
    include_word_timings: bool = False,
) -> str:
    """Serialize a ParsedLyric to standard LRC preserving merged bilingual translations.

    Emits paired `[mm:ss.xxx]original` + `[mm:ss.xxx]translation` rows that round-trip
    cleanly through `parse_lrc()` / `parse_lyric()`.
    """
    if not lyric or not lyric.lines:
        return lyric.raw_lrc if (lyric and lyric.raw_lrc) else ""
    rows: list[str] = []
    for line in lyric.lines:
        text = " ".join(line.text.splitlines()).strip()
        if not text:
            continue
        stamp = f"[{_format_lrc_timestamp(line.start_ms)}]"
        if (
            include_word_timings
            and line.words
            and "".join(w.text for w in line.words).strip() == text
        ):
            body = "".join(
                f"<{_format_lrc_timestamp(w.start_ms)}>{w.text}<{_format_lrc_timestamp(w.end_ms)}>"
                for w in line.words
            )
        else:
            body = text
        rows.append(f"{stamp}{body}")
        trans = " ".join(line.translation.splitlines()).strip()
        if trans and normalize_text(trans) != normalize_text(text):
            rows.append(f"{stamp}{trans}")
    return ("\n".join(rows) + "\n") if rows else ""


def parse_lyric(raw: str, *, provider: str = "", track_key: str = "",
                show_vocalizations: bool = True) -> ParsedLyric:
    parser = parse_ttml if re.search(r"<(?:[\w.-]+:)?tt(?:\s|>)", raw, re.I) else parse_lrc
    return parser(raw, provider=provider, track_key=track_key, show_vocalizations=show_vocalizations)
