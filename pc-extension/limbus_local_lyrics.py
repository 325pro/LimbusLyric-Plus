"""Local lyric-file normalization with no Qt/network dependencies.

Outputs the host's Enhanced-LRC form so the mature renderer can consume local LRC,
YRC, QRC, KRC, WebVTT and TTML without adding another runtime data path.
"""
from __future__ import annotations

import base64
import html
import re
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path

_KRC_KEY = bytes([
    0x40, 0x47, 0x61, 0x77, 0x5E, 0x32, 0x74, 0x47,
    0x51, 0x36, 0x31, 0x2D, 0xCE, 0xD2, 0x6E, 0x69,
])
_YRC_LINE_RE = re.compile(r"^\s*\[(\d+)\s*,\s*(\d+)\s*\](.*)$")
_YRC_WORD_RE = re.compile(r"\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)(.*?)(?=\(\s*\d+\s*,\s*\d+\s*,\s*\d+\s*\)|$)")
_KRC_LINE_RE = re.compile(r"^\[(\d+)\s*,\s*(\d+)\](.*)$")
_KRC_WORD_RE = re.compile(r"<(\d+)\s*,\s*(\d+)\s*,\s*[^>]*>([^<]*)")
_QRC_WORD_MARK_RE = re.compile(r"\(\s*(\d+)\s*,\s*(\d+)\s*\)")
_VTT_CUE_RE = re.compile(r"^\s*((?:\d{1,2}:)?\d{1,2}:\d{2}(?:\.\d{1,3})?)\s*-->\s*((?:\d{1,2}:)?\d{1,2}:\d{2}(?:\.\d{1,3})?)")
_VTT_INLINE_RE = re.compile(r"<(\d{1,2}:\d{2}(?:\.\d{1,3})?|\d{1,2}:\d{2}:\d{2}(?:\.\d{1,3})?)>")
_TTML_TIMED_TAGS = frozenset({"span", "ruby", "rb"})
# A compressed KRC payload can legitimately hold several megabytes of text, but a corrupt
# or hostile file must not be able to expand without bound inside the worker.
_MAX_INPUT_BYTES = 16 * 1024 * 1024
_KRC_MAX_OUTPUT_BYTES = 16 * 1024 * 1024
_KRC_XOR_CHUNK_BYTES = 1 << 20


def _fmt(ms: int) -> str:
    ms = max(0, int(ms))
    minute, rem = divmod(ms, 60000)
    second, milli = divmod(rem, 1000)
    return f"{minute:02d}:{second:02d}.{milli:03d}"


_LRC_LINE_TIMES = re.compile(r"^(?:\s*\[\d{1,3}:\d{1,2}(?:[.:]\d{1,3})?\])+")
_LRC_LINE_TIME = re.compile(r"\[(\d{1,3}):(\d{1,2})(?:([.:])(\d{1,3}))?\]")
_INLINE_TIME = re.compile(r"<\d{1,3}:\d{1,2}(?:[.:]\d{1,3})?>")
_SINGER = r"(?:[男女合](?:[声聲]|唱)?|[男女]主唱|male|female|duet|both)"
_BRACKETED_SINGER = rf"(?:\[{_SINGER}\]|【{_SINGER}】|（{_SINGER}）|\({_SINGER}\))"
_DUET_PREFIX = re.compile(rf"^(?:{_SINGER}\s*[:：]|{_BRACKETED_SINGER}\s*[:：]?)", re.I)
_DUET_LABEL = re.compile(rf"^(?:{_SINGER}|{_BRACKETED_SINGER})\s*[:：]?$", re.I)
_CONTINUATION_CREDIT = re.compile(
    r"^(?:词|詞|曲|作词|作詞|作曲|编曲|編曲|演唱|制作|製作|混音|录音|錄音)\s*[:：]")


def _duet_text(text):
    return _INLINE_TIME.sub("", text).strip()


def preserve_duet_lrc(text):
    """Attach a standalone singer label's continuation before the host filters rows."""
    if not isinstance(text, str) or not text:
        return text
    original = text.splitlines()
    rows = []
    pending = None
    for raw in original:
        line = raw.strip().lstrip("\ufeff")
        match = _LRC_LINE_TIMES.match(line)
        if match:
            tags, body = match.group(), line[match.end():]
            plain = _duet_text(body)
            if (pending is not None and pending[0] == tags
                    and plain and not _DUET_LABEL.fullmatch(plain)
                    and not _DUET_PREFIX.match(plain)
                    and not _CONTINUATION_CREDIT.match(plain)):
                # The continuation may carry its own word clocks. A label clock is
                # unnecessary here and could interfere with its first sung token.
                existing = rows[-1].strip().lstrip("\ufeff")[len(tags):]
                prefix = pending[1] if _DUET_LABEL.fullmatch(_duet_text(existing)) else existing
                rows[-1] = tags + prefix + " " + body.lstrip()
                pending = None
                continue
            pending = (tags, plain) if _DUET_LABEL.fullmatch(plain) else None
        elif (pending is not None and line and not line.startswith("[")
              and not _DUET_PREFIX.match(line) and not _DUET_LABEL.fullmatch(line)
              and not _CONTINUATION_CREDIT.match(line)):
            existing = rows[-1].strip().lstrip("\ufeff")[len(pending[0]):]
            if _DUET_LABEL.fullmatch(_duet_text(existing)):
                rows[-1] = pending[0] + pending[1] + " " + line
            else:
                rows[-1] += " " + line
            continue
        else:
            pending = None
        rows.append(raw)

    previous = None
    for index, raw in enumerate(rows):
        match = _LRC_LINE_TIMES.match(raw.strip().lstrip("\ufeff"))
        if not match:
            continue
        tags = match.group()
        body = _duet_text(raw.strip().lstrip("\ufeff")[match.end():])
        clocks = list(_LRC_LINE_TIME.finditer(tags))
        starts = [
            (int(clock[1]) * 60 + int(clock[2])) * 1000
            + int((clock[4] or "").ljust(3, "0"))
            for clock in clocks
        ]
        if not starts or not body:
            continue
        is_duet = bool(_DUET_PREFIX.match(body) or _DUET_LABEL.fullmatch(body))
        original_start = start = starts[0]
        if previous and (is_duet or previous[2]) and body != previous[3]:
            if (original_start > previous[0] - 85 and start < previous[1] + 85
                    and not _CONTINUATION_CREDIT.match(body)):
                shift = previous[1] + 85 - start
                replacements = iter(f"[{_fmt(value + shift)}]" for value in starts)
                clean = raw.strip().lstrip("\ufeff")
                rows[index] = _LRC_LINE_TIME.sub(lambda _: next(replacements), tags) + clean[match.end():]
                start += shift
        previous = (original_start, start, is_duet or start != original_start, body)
    return text if rows == original else "\n".join(rows)


def complete_duet_text(word_text, full_text):
    """Recover full SPlayer lyric text when its word array contains only a label."""
    label = str(word_text or "").strip()
    full = str(full_text or "").strip()
    if not full or not _DUET_LABEL.fullmatch(label) or _DUET_LABEL.fullmatch(full):
        return ""
    if _DUET_PREFIX.match(full) or _DUET_LABEL.fullmatch(full.splitlines()[0].strip()):
        return full
    return (label if label.endswith((":", "：")) else label + "：") + " " + full


def _clock_ms(value: str):
    s = str(value or "").strip()
    if not s:
        return None
    try:
        if s.endswith("ms"):
            return max(0, int(round(float(s[:-2]))))
        if s.endswith("s"):
            return max(0, int(round(float(s[:-1]) * 1000.0)))
        parts = s.replace(",", ".").split(":")
        if len(parts) == 3:
            h, m, sec = int(parts[0]), int(parts[1]), float(parts[2])
        elif len(parts) == 2:
            h, m, sec = 0, int(parts[0]), float(parts[1])
        else:
            return None
        return max(0, int(round((h * 3600 + m * 60 + sec) * 1000.0)))
    except Exception:
        return None


def _bomless_utf16_encoding(data: bytes):
    """Detect BOM-less UTF-16 from its NUL-byte distribution.

    ASCII-heavy UTF-16 text puts a zero in every other byte, which no UTF-8/GB18030
    payload produces at that density.  Returns ``"utf-16-le"``/``"utf-16-be"`` or ``None``.
    Odd-length payloads are not valid UTF-16 and are left to the generic fallbacks.
    """
    if len(data) < 4 or len(data) % 2:
        return None
    sample = data[:8192]
    half = len(sample) // 2
    if half <= 0:
        return None
    even_zero_ratio = sample[0::2].count(0) / half
    odd_zero_ratio = sample[1::2].count(0) / half
    if odd_zero_ratio >= 0.2 and even_zero_ratio <= 0.02:
        return "utf-16-le"
    if even_zero_ratio >= 0.2 and odd_zero_ratio <= 0.02:
        return "utf-16-be"
    return None


def _decode_text(data: bytes) -> str:
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig", errors="replace")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    # Check BOM-less UTF-16 before GB18030: an ASCII-heavy UTF-16 file is otherwise
    # accepted by GB18030 and surfaces as NUL-laced mojibake.
    utf16 = _bomless_utf16_encoding(data)
    if utf16:
        try:
            text = data.decode(utf16)
            if "\x00" not in text:
                return text
        except Exception:
            pass
    for enc in ("utf-8", "gb18030", "utf-16-le", "utf-16-be"):
        try:
            text = data.decode(enc)
            if text.count("\x00") <= max(2, len(text) // 30):
                return text
        except Exception:
            pass
    return data.decode("utf-8", errors="replace")


def _krc_xor(data: bytes) -> bytes:
    """XOR a KRC payload with the repeating 16-byte key.

    Big-integer XOR runs in C on 1 MiB chunks, avoiding a multi-million-iteration Python
    generator for large files while keeping peak temporary memory bounded.
    """
    if not data:
        return b""
    out = bytearray(len(data))
    key = _KRC_KEY
    key_len = len(key)
    offset = 0
    while offset < len(data):
        end = min(len(data), offset + _KRC_XOR_CHUNK_BYTES)
        block = data[offset:end]
        shift = offset % key_len
        if shift:
            rotated = key[shift:] + key[:shift]
        else:
            rotated = key
        stream = (rotated * (len(block) // key_len + 1))[:len(block)]
        out[offset:end] = (
            int.from_bytes(block, "big") ^ int.from_bytes(stream, "big")
        ).to_bytes(len(block), "big")
        offset = end
    return bytes(out)


def _decode_krc_blob(data: bytes) -> str:
    if not data.startswith(b"krc1"):
        return _decode_text(data)
    payload = _krc_xor(data[4:])
    decompressor = zlib.decompressobj()
    out = decompressor.decompress(payload, _KRC_MAX_OUTPUT_BYTES)
    # ``max_length`` may stop mid-stream, so drain trailer bytes with a one-byte
    # allowance: any further output means the payload exceeded the cap.
    while decompressor.unconsumed_tail:
        pending = decompressor.unconsumed_tail
        if decompressor.decompress(pending, 1):
            raise ValueError(
                f"KRC 解压结果超过 {_KRC_MAX_OUTPUT_BYTES} 字节上限"
            )
        if decompressor.unconsumed_tail == pending:
            # No forward progress (corrupt stream): fail closed instead of spinning.
            break
    if not decompressor.eof:
        raise ValueError("KRC 压缩数据不完整或已损坏")
    return out.decode("utf-8", errors="replace")


def _strip_control(text: str) -> str:
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", html.unescape(str(text or "")))


def _yrc(text: str) -> str:
    out = []
    for raw in str(text or "").replace("\r", "").split("\n"):
        m = _YRC_LINE_RE.match(raw.strip("\ufeff "))
        if not m:
            out.append(raw)
            continue
        line_start = int(m.group(1))
        body = m.group(3)
        marks = list(_YRC_WORD_RE.finditer(body))
        prefix = _strip_control(body[:marks[0].start()] if marks else body)
        parts = [prefix] if prefix.strip() else []
        for wm in marks:
            start = int(wm.group(1)); dur = max(0, int(wm.group(2))); token = _strip_control(wm.group(4))
            if token:
                parts.append(f"<{_fmt(start)}>{token}<{_fmt(start + dur)}>")
        if parts:
            out.append(f"[{_fmt(line_start)}]" + "".join(parts))
    combined = preserve_duet_lrc("\n".join(out))
    return "\n".join(
        row for row in combined.splitlines() if _LRC_LINE_TIMES.match(row.strip())
    )


def _krc(text: str) -> str:
    out = []
    for raw in str(text or "").replace("\r", "").split("\n"):
        m = _KRC_LINE_RE.match(raw.strip("\ufeff "))
        if not m:
            continue
        line_start = int(m.group(1)); parts = []
        for wm in _KRC_WORD_RE.finditer(m.group(3) or ""):
            rel = max(0, int(wm.group(1))); dur = max(0, int(wm.group(2))); token = _strip_control(wm.group(3))
            if token:
                start = line_start + rel
                parts.append(f"<{_fmt(start)}>{token}<{_fmt(start + dur)}>")
        if parts:
            out.append(f"[{_fmt(line_start)}]" + "".join(parts))
    return "\n".join(out).strip()


def _extract_qrc(text: str) -> str:
    raw = str(text or "").lstrip("\ufeff").strip()
    if "LyricContent=" in raw:
        m = re.search(r"<Lyric_1\b[^>]*\bLyricContent\s*=\s*([\"'])(.*?)\1", raw, re.S | re.I)
        if not m:
            return ""
        raw = html.unescape(m.group(2) or "").replace("&#xA;", "\n").replace("&#10;", "\n")
    out = []
    for row in raw.replace("\r", "").split("\n"):
        m = _YRC_LINE_RE.match(row.strip("\ufeff "))
        if not m:
            continue
        line_start = int(m.group(1)); body = m.group(3) or ""; cursor = 0; parts = []
        for wm in _QRC_WORD_MARK_RE.finditer(body):
            token = _strip_control(body[cursor:wm.start()]); cursor = wm.end()
            if token:
                start = max(0, int(wm.group(1))); dur = max(0, int(wm.group(2)))
                parts.append(f"<{_fmt(start)}>{token}<{_fmt(start + dur)}>")
        if parts:
            out.append(f"[{_fmt(line_start)}]" + "".join(parts))
    return "\n".join(out).strip()


def _vtt(text: str) -> str:
    rows = str(text or "").replace("\r", "").split("\n")
    out = []; i = 0
    while i < len(rows):
        m = _VTT_CUE_RE.match(rows[i])
        if not m:
            i += 1; continue
        start = _clock_ms(m.group(1)); end = _clock_ms(m.group(2)); i += 1
        body = []
        while i < len(rows) and rows[i].strip():
            body.append(rows[i].strip()); i += 1
        raw = " ".join(body).strip()
        raw = re.sub(r"</?c(?:\.[^>]*)?>", "", raw)
        if start is None or not raw:
            continue
        inline = list(_VTT_INLINE_RE.finditer(raw))
        if inline:
            plain_parts = []; parts = []; cursor = 0; active = start
            for mark in inline:
                segment = _strip_control(re.sub(r"<[^>]+>", "", raw[cursor:mark.start()]))
                if segment:
                    parts.append(f"<{_fmt(active)}>{segment}")
                active = _clock_ms(mark.group(1)) or active
                cursor = mark.end()
            segment = _strip_control(re.sub(r"<[^>]+>", "", raw[cursor:]))
            if segment:
                parts.append(f"<{_fmt(active)}>{segment}")
            if end is not None and parts:
                parts.append(f"<{_fmt(end)}>")
            plain = "".join(parts)
            if plain:
                out.append(f"[{_fmt(start)}]{plain}")
        else:
            clean = _strip_control(re.sub(r"<[^>]+>", "", raw)).strip()
            if clean:
                out.append(f"[{_fmt(start)}]{clean}")
    return "\n".join(out).strip()


def _local_name(tag: str) -> str:
    return str(tag or "").split("}")[-1].lower()


def _ttml_role(node):
    return node.get('{http://www.w3.org/ns/ttml#metadata}role', node.get('role', ''))


def _ttml_annotation(node):
    # Keep word spans together, but collect nested translations/romanizations
    # separately. A following tail still belongs to its parent vocal.
    groups = [[]]
    stack = [(node, groups[0])]
    while stack:
        item, group = stack.pop()
        if isinstance(item, str):
            group.append(item)
            continue
        if item is not node and _ttml_role(item) in ('x-translation', 'x-roman'):
            group = []
            groups.append(group)
        if item.text:
            group.append(item.text)
        for child in reversed(item):
            if child.tail:
                stack.append((child.tail, group))
            stack.append((child, group))
    labels = (_strip_control(''.join(parts)).strip() for parts in groups)
    return ' / '.join(label for label in labels if label)


def _ttml(text: str) -> str:
    try:
        root = ET.fromstring(str(text or ""))
    except Exception:
        return ""
    nodes = list(root.iter())
    local_names = {id(node): _local_name(node.tag) for node in nodes}
    timed = {
        id(node) for node in nodes
        if local_names[id(node)] in _TTML_TIMED_TAGS
        and (node.attrib.get("begin") or node.attrib.get("end"))
    }
    out = []
    for p in nodes:
        if local_names[id(p)] != "p":
            continue
        start = _clock_ms(p.attrib.get("begin", "")); end = _clock_ms(p.attrib.get("end", ""))
        if start is None:
            continue
        # Prefer leaf timed spans anywhere below <p>.  Apple-Music-like TTML and other
        # exporters may wrap timed spans in styling/role containers; limiting this to direct
        # children silently loses their word timing.  Leaf selection avoids duplicating text
        # from a timed parent and its timed children.
        parts = []
        annotations = []
        has_timing = False
        # Walk text, children and tails in reading order. A timed wrapper with timed
        # descendants supplies a clock for its own text without duplicating their text.
        stack = [(p, start, end, False)]
        while stack:
            node, inherited_start, inherited_end, is_text = stack.pop()
            if is_text:
                parts.append(node)
                continue
            node_id = id(node)
            role = _ttml_role(node)
            if node is not p and role in ('x-translation', 'x-roman', 'x-bg'):
                label = _ttml_annotation(node)
                if label:
                    annotations.append(('和声：' if role == 'x-bg' else '') + label)
                continue
            own_start = _clock_ms(node.attrib.get("begin", "")) if node_id in timed else None
            own_end = _clock_ms(node.attrib.get("end", "")) if node_id in timed else None
            if own_start is not None or own_end is not None:
                has_timing = True
                inherited_start = own_start if own_start is not None else inherited_start
                inherited_end = own_end
                parts.append(f"<{_fmt(inherited_start)}>")
                if inherited_end is not None:
                    stack.append((f"<{_fmt(inherited_end)}>", None, None, True))
            if local_names[node_id] == "br":
                parts.append(" ")
            for child in reversed(node):
                if child.tail:
                    stack.append((_strip_control(child.tail), None, None, True))
                stack.append((child, inherited_start, inherited_end, False))
            if node.text:
                parts.append(_strip_control(node.text))
        if not has_timing:
            parts = ["".join(parts).strip()]
        if _duet_text("".join(parts)):
            if end is not None and not any(part == f"<{_fmt(end)}>" for part in parts[-2:]):
                # End marker is harmless for line-only TTML and useful for precise spans.
                if any(part.startswith("<") for part in parts):
                    parts.append(f"<{_fmt(end)}>")
            # The desktop editor imports one Enhanced-LRC line per timestamp.
            # Keep annotations separate from the timed original without merging duplicate timestamps.
            suffix = ''.join(' / ' + label for label in annotations)
            out.append(f"[{_fmt(start)}]" + "".join(parts) + suffix)
        elif annotations:
            out.append(f"[{_fmt(start)}]" + ' / '.join(annotations))
    return "\n".join(out).strip()


def normalize_local_lyric_bytes(data: bytes, filename: str = ""):
    if len(data or b"") > _MAX_INPUT_BYTES:
        raise ValueError(f"歌词文件超过 {_MAX_INPUT_BYTES} 字节上限")
    data = bytes(data or b"")
    name = str(filename or "")
    ext = Path(name).suffix.lower()
    if ext in {"", ".krc"} and data.startswith(b"krc1"):
        raw = _decode_krc_blob(data)
        fmt = "krc"
    else:
        raw = _decode_text(data)
        fmt = ext.lstrip(".") or "text"
    probe = raw.lstrip("\ufeff \t\r\n")
    if not ext and fmt == "text":
        if probe.startswith("WEBVTT"):
            fmt = "vtt"
        elif probe.startswith("<") and ("<tt" in probe[:500] or ":tt" in probe[:500]):
            fmt = "ttml"
        elif "<Lyric_1" in probe or "LyricContent=" in probe:
            fmt = "qrc"
        else:
            for row in probe.splitlines():
                match = _YRC_LINE_RE.match(row)
                if not match:
                    continue
                body = match.group(3)
                if _YRC_WORD_RE.search(body):
                    fmt = "yrc"
                    break
                if _KRC_WORD_RE.search(body):
                    fmt = "krc"
                    break
    precise = False
    normalized = ""
    if fmt in {"yrc"}:
        normalized = _yrc(raw); precise = bool(re.search(r"<\d+:\d{2}\.\d{3}>", normalized))
    elif fmt in {"krc"}:
        normalized = _krc(raw); precise = bool(normalized)
    elif fmt in {"qrc"}:
        normalized = _extract_qrc(raw); precise = bool(normalized)
    elif fmt in {"vtt", "webvtt"}:
        normalized = _vtt(raw); precise = bool(re.search(r"<\d{1,3}:\d{2}\.\d{3}>", normalized))
    elif fmt in {"ttml", "xml"}:
        normalized = _ttml(raw); precise = bool(re.search(r"<\d+:\d{2}\.\d{3}>", normalized))
    else:
        normalized = raw.strip(); fmt = fmt if fmt not in {"text", "txt"} else "lrc"
        precise = bool(re.search(r"<\s*\d{1,3}:\d{1,2}(?:\.\d{1,3})?\s*>", normalized))
    normalized = preserve_duet_lrc(normalized)
    if not normalized.strip():
        raise ValueError(f"无法从 {fmt or 'unknown'} 文件解析出歌词")
    return {
        "text": normalized.strip(),
        "format": fmt,
        "precise": bool(precise),
        "source_name": Path(name).name if name else "",
        "bytes": len(data or b""),
    }


def normalize_local_lyric_file(path):
    p = Path(path)
    with p.open("rb") as handle:
        data = handle.read(_MAX_INPUT_BYTES + 1)
    return normalize_local_lyric_bytes(data, p.name)
